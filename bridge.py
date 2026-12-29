from __future__ import annotations

import json
import math
import os
import re
import socket
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from config import DATA_DIR
from providers import ProviderSnapshot, QuotaBucket, QuotaGroup, _parse_iso_time

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 18765
CACHE_PATH = DATA_DIR / "gemini_app_usage.json"
MAX_BODY_BYTES = 16 * 1024

_RESET_NOISE_RE = re.compile(
    r"\s*(?:已使用|已用|剩余|used|remaining|\d{1,3}(?:\.\d+)?\s*%).*$",
    re.IGNORECASE,
)
_RESET_PREFIX_RE = re.compile(
    r"^(?:重置时间|重置于|刷新时间|刷新于|resets?(?:\s+at|\s+in)?|refreshes?(?:\s+at|\s+in)?)\s*[:：]?\s*(.+)$",
    re.IGNORECASE,
)
_ALLOWED_ORIGIN_PREFIXES = (
    "chrome-extension://",
    "edge-extension://",
    "moz-extension://",
    "http://127.0.0.1",
    "http://localhost",
)


def clean_reset_text(raw: str) -> str:
    """Strip trailing '已使用 0.5%' / 'used X%' clutter and tighten '重置时间：' prefix."""
    s = (raw or "").strip()
    if not s:
        return ""
    s = _RESET_NOISE_RE.sub("", s).strip(" ·|,.;:：-")
    m = _RESET_PREFIX_RE.match(s)
    if m:
        body = m.group(1).strip()
        if body:
            return f"{body} 重置"[:36]
    return s[:36]


def _parse_fraction(val) -> Optional[float]:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num > 1.0:
        return None
    return max(0.0, min(1.0, num))


def _parse_percent(val) -> Optional[float]:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return max(0.0, min(100.0, num)) / 100.0


def _is_origin_allowed(origin: Optional[str]) -> bool:
    if not origin:
        return True
    low = origin.strip().lower()
    return any(low.startswith(p) for p in _ALLOWED_ORIGIN_PREFIXES)


def parse_gemini_app_payload(raw: dict) -> Optional[ProviderSnapshot]:
    """Validate and convert visible-page usage snapshot from the optional companion extension."""
    if not isinstance(raw, dict):
        return None
    now = datetime.now(timezone.utc)
    fetched_at = _parse_iso_time(raw.get("updated_at")) or now

    buckets: list[QuotaBucket] = []
    raw_buckets = raw.get("buckets")
    if isinstance(raw_buckets, list):
        for b in raw_buckets[:6]:
            if not isinstance(b, dict):
                continue
            frac = _parse_fraction(b.get("remaining_fraction"))
            if frac is None and b.get("percent") is not None:
                frac = _parse_percent(b.get("percent"))
            if frac is None:
                continue
            win = str(b.get("window") or "custom")[:16]
            label = str(b.get("label") or win)[:24]
            reset_text = clean_reset_text(str(b.get("reset_text") or ""))
            rt = _parse_iso_time(b.get("reset_time"))
            buckets.append(
                QuotaBucket(
                    bucket_id=f"gapp-{win}",
                    display_name=label,
                    window=win,
                    remaining_fraction=frac,
                    reset_time=rt,
                    reset_text=reset_text,
                )
            )
    else:
        for win, frac_key, pct_key, rt_key, label in (
            ("5h", "five_hour_fraction", "five_hour_percent", "five_hour_reset", "5小时"),
            ("weekly", "weekly_fraction", "weekly_percent", "weekly_reset", "每周"),
        ):
            frac = _parse_fraction(raw.get(frac_key))
            if frac is None:
                frac = _parse_percent(raw.get(pct_key))
            if frac is not None:
                buckets.append(
                    QuotaBucket(
                        bucket_id=f"gapp-{win}",
                        display_name=label,
                        window=win,
                        remaining_fraction=frac,
                        reset_time=_parse_iso_time(raw.get(rt_key)),
                    )
                )

    if not buckets:
        return None

    order = {"5h": 0, "daily": 1, "weekly": 2}
    buckets.sort(key=lambda x: (order.get(x.window.lower(), 5), x.bucket_id))

    return ProviderSnapshot(
        status="ok",
        fetched_at=fetched_at,
        groups=[
            QuotaGroup(
                name="Gemini App",
                description="来自配套浏览器扩展同步的 gemini.google.com/usage 页面数据",
                buckets=buckets,
                source="gemini_app",
            )
        ],
    )


def load_cached_gemini_app(cache_path: Path = CACHE_PATH) -> Optional[ProviderSnapshot]:
    if not cache_path.exists():
        return None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        return parse_gemini_app_payload(raw)
    except Exception:
        return None


def save_cached_gemini_app(raw: dict, cache_path: Path = CACHE_PATH) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, cache_path)
    except Exception:
        pass


class _ExclusiveHTTPServer(HTTPServer):
    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class GeminiAppBridgeServer:
    """Loopback-only HTTP receiver (127.0.0.1:18765) for optional browser extension sync."""

    def __init__(
        self,
        on_update: Callable[[ProviderSnapshot], None],
        port: int = BRIDGE_PORT,
        cache_path: Path = CACHE_PATH,
    ) -> None:
        self._on_update = on_update
        self._port = port
        self._cache_path = cache_path
        self._refresh_seq = 0
        self._lock = threading.Lock()
        self._httpd: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def request_refresh(self) -> int:
        with self._lock:
            self._refresh_seq += 1
            return self._refresh_seq

    def get_refresh_seq(self) -> int:
        with self._lock:
            return self._refresh_seq

    def start(self) -> bool:
        callback = self._on_update
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5.0

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def _drain_unread_body(self, max_drain: int = 256 * 1024) -> None:
                """Drain unread request bytes before early error replies to prevent Windows TCP RST (10053)."""
                try:
                    raw_len = self.headers.get("Content-Length")
                    if not raw_len:
                        return
                    remaining = min(max(0, int(raw_len)), max_drain)
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 16384))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                except Exception:
                    pass

            def _send_json(self, code: int, obj: dict, close_conn: bool = False) -> None:
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                if close_conn:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.wfile.flush()

            def do_GET(self) -> None:  # noqa: N802
                route = urlparse(self.path).path
                if route == "/health":
                    self._send_json(200, {
                        "ok": True,
                        "service": "quota-monitor",
                        "refresh_seq": server_ref.get_refresh_seq(),
                    })
                    return
                self._send_json(404, {"ok": False})

            def do_POST(self) -> None:  # noqa: N802
                route = urlparse(self.path).path
                if route != "/gemini-app-usage":
                    self._drain_unread_body()
                    self._send_json(404, {"ok": False}, close_conn=True)
                    return
                if not _is_origin_allowed(self.headers.get("Origin")):
                    self._drain_unread_body()
                    self._send_json(403, {"ok": False, "error": "origin not allowed"}, close_conn=True)
                    return
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    self._drain_unread_body()
                    self._send_json(415, {"ok": False, "error": "content-type must be application/json"}, close_conn=True)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad length"}, close_conn=True)
                    return
                if length <= 0:
                    self._send_json(400, {"ok": False, "error": "empty body"}, close_conn=True)
                    return
                if length > MAX_BODY_BYTES:
                    self._drain_unread_body()
                    self._send_json(413, {"ok": False, "error": "payload too large"}, close_conn=True)
                    return
                try:
                    body = self.rfile.read(length)
                    raw = json.loads(body.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"ok": False, "error": "invalid json"}, close_conn=True)
                    return
                snap = parse_gemini_app_payload(raw)
                if snap is None:
                    self._send_json(400, {"ok": False, "error": "no recognized quota buckets"}, close_conn=True)
                    return
                to_save = dict(raw)
                to_save["updated_at"] = snap.fetched_at.isoformat() if snap.fetched_at else datetime.now(timezone.utc).isoformat()
                save_cached_gemini_app(to_save, server_ref._cache_path)
                callback(snap)
                self._send_json(200, {"ok": True, "buckets": len(snap.groups[0].buckets)})

        try:
            self._httpd = _ExclusiveHTTPServer((BRIDGE_HOST, self._port), Handler)
        except OSError:
            return False

        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
