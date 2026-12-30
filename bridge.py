from __future__ import annotations

import json
import math
import os
import re
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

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


def load_cached_updated_at(cache_path: Path = CACHE_PATH) -> Optional[datetime]:
    if not cache_path.exists():
        return None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return _parse_iso_time(raw.get("updated_at"))
    except Exception:
        pass
    return None


def load_cached_browser(cache_path: Path = CACHE_PATH) -> str:
    if not cache_path.exists():
        return ""
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            b = str(raw.get("browser") or "").strip().lower()
            if b in ("chrome", "edge"):
                return b
    except Exception:
        pass
    return ""


def load_cached_gemini_app(cache_path: Path = CACHE_PATH) -> Optional[ProviderSnapshot]:
    if not cache_path.exists():
        return None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not _parse_iso_time(raw.get("updated_at")):
            return None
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


class _ExclusiveHTTPServer(ThreadingMixIn, HTTPServer):
    allow_reuse_address = False
    daemon_threads = True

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
        refresh_interval_sec: int = 60,
    ) -> None:
        self._on_update = on_update
        self._port = port
        self._cache_path = cache_path
        self._server_id = uuid.uuid4().hex[:8]
        self._refresh_seq = 0
        self._manual_seq = 0
        self._push_seq = 0
        self._refresh_interval_sec = max(15, int(refresh_interval_sec))
        self._enabled = True
        self._active_event_clients = 0
        self._last_ext_seen = 0.0
        self._last_sync_ack_seq = 0
        self._last_browser = load_cached_browser(cache_path)
        self._last_ext_version = ""
        self._last_push_utc: Optional[datetime] = load_cached_updated_at(cache_path)
        self._stopping = False
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._httpd: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def set_refresh_interval(self, seconds: int) -> None:
        with self._cond:
            self._refresh_interval_sec = max(15, int(seconds))

    def set_enabled(self, enabled: bool) -> None:
        with self._cond:
            val = bool(enabled)
            if self._enabled != val:
                self._enabled = val
                self._cond.notify_all()

    def is_enabled(self) -> bool:
        with self._cond:
            return self._enabled

    def get_refresh_interval(self) -> int:
        with self._cond:
            return self._refresh_interval_sec

    def request_refresh(self, manual: bool = False) -> int:
        with self._cond:
            self._refresh_seq += 1
            if manual:
                self._manual_seq += 1
            self._cond.notify_all()
            return self._refresh_seq

    def get_refresh_seq(self) -> int:
        with self._cond:
            return self._refresh_seq

    def get_manual_seq(self) -> int:
        with self._cond:
            return self._manual_seq

    def get_push_seq(self) -> int:
        with self._cond:
            return self._push_seq

    def get_last_browser(self) -> str:
        with self._cond:
            return self._last_browser

    def get_ext_version(self) -> str:
        with self._cond:
            return self._last_ext_version

    def has_connected_extension(self, recent_sec: float = 12.0) -> bool:
        with self._cond:
            if self._active_event_clients > 0:
                return True
            if self._last_ext_seen <= 0.0:
                return False
            return (time.monotonic() - self._last_ext_seen) <= recent_sec

    def has_sync_ack_for(self, req_seq: int) -> bool:
        with self._cond:
            return self._last_sync_ack_seq >= req_seq

    def _needs_sync_locked(self) -> bool:
        if not self._enabled:
            return False
        if self._last_push_utc is None:
            return True
        age = (datetime.now(timezone.utc) - self._last_push_utc).total_seconds()
        return age >= max(30, self._refresh_interval_sec - 10) or age < -60

    def _record_client_hint(
        self,
        browser: str = "",
        syncing: bool = False,
        is_ext: bool = False,
        ext_version: str = "",
    ) -> None:
        b = (browser or "").strip().lower()
        ver = (ext_version or "").strip()[:16]
        with self._cond:
            if b in ("chrome", "edge"):
                self._last_browser = b
                is_ext = True
            if ver:
                self._last_ext_version = ver
                is_ext = True
            if is_ext or syncing:
                self._last_ext_seen = time.monotonic()
            if syncing:
                self._last_sync_ack_seq = max(self._last_sync_ack_seq, self._refresh_seq)

    def _record_push(
        self,
        browser: str = "",
        ext_version: str = "",
        fetched_at: Optional[datetime] = None,
    ) -> None:
        b = (browser or "").strip().lower()
        ver = (ext_version or "").strip()[:16]
        with self._cond:
            self._push_seq += 1
            self._last_ext_seen = time.monotonic()
            self._last_sync_ack_seq = max(self._last_sync_ack_seq, self._refresh_seq)
            self._last_push_utc = fetched_at or datetime.now(timezone.utc)
            if b in ("chrome", "edge"):
                self._last_browser = b
            if ver:
                self._last_ext_version = ver

    def get_health_payload(self) -> dict:
        with self._cond:
            return {
                "ok": True,
                "service": "quota-monitor",
                "server_id": self._server_id,
                "enabled": self._enabled,
                "refresh_seq": self._refresh_seq,
                "manual_seq": self._manual_seq,
                "refresh_interval_sec": self._refresh_interval_sec,
                "needs_sync": self._needs_sync_locked(),
            }

    def wait_for_manual_event(
        self,
        client_server_id: str,
        since_manual: int,
        timeout_sec: float = 20.0,
        since_refresh: Optional[int] = None,
    ) -> dict:
        timeout = max(0.2, min(20.0, float(timeout_sec)))
        deadline = time.monotonic() + timeout
        with self._cond:
            self._active_event_clients += 1
            self._last_ext_seen = time.monotonic()
            try:
                while not self._stopping:
                    same_server = not client_server_id or client_server_id == self._server_id
                    manual_unchanged = self._manual_seq <= since_manual
                    refresh_unchanged = since_refresh is None or self._refresh_seq <= since_refresh
                    if not (same_server and manual_unchanged and refresh_unchanged):
                        break
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._cond.wait(timeout=rem)
            finally:
                self._active_event_clients = max(0, self._active_event_clients - 1)
                self._last_ext_seen = time.monotonic()
            return {
                "ok": True,
                "service": "quota-monitor",
                "server_id": self._server_id,
                "enabled": self._enabled,
                "refresh_seq": self._refresh_seq,
                "manual_seq": self._manual_seq,
                "refresh_interval_sec": self._refresh_interval_sec,
                "needs_sync": self._needs_sync_locked(),
            }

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
                parsed = urlparse(self.path)
                route = parsed.path
                qs = parse_qs(parsed.query)
                browser = (qs.get("browser") or [""])[0]
                ext_ver = (qs.get("v") or [""])[0]
                origin = (self.headers.get("Origin") or "").lower()
                is_ext = origin.startswith(("chrome-extension://", "edge-extension://", "moz-extension://"))
                if route == "/health":
                    syncing = (qs.get("syncing") or ["0"])[0] == "1"
                    if browser or ext_ver or syncing or is_ext:
                        server_ref._record_client_hint(
                            browser=browser, syncing=syncing, is_ext=is_ext, ext_version=ext_ver
                        )
                    self._send_json(200, server_ref.get_health_payload())
                    return
                if route == "/events":
                    server_ref._record_client_hint(browser=browser, is_ext=True, ext_version=ext_ver)
                    client_sid = (qs.get("server_id") or [""])[0]
                    try:
                        since_manual = int((qs.get("since_manual") or ["0"])[0])
                    except ValueError:
                        since_manual = 0
                    since_refresh: Optional[int] = None
                    if "since_refresh" in qs:
                        try:
                            since_refresh = int(qs["since_refresh"][0])
                        except ValueError:
                            since_refresh = 0
                    try:
                        timeout_s = float((qs.get("timeout") or ["20"])[0])
                    except ValueError:
                        timeout_s = 20.0
                    self.connection.settimeout(max(5.0, min(25.0, timeout_s + 5.0)))
                    payload = server_ref.wait_for_manual_event(
                        client_sid, since_manual, timeout_s, since_refresh=since_refresh
                    )
                    try:
                        self._send_json(200, payload, close_conn=True)
                    except OSError:
                        pass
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
                browser = str(raw.get("browser") or "").strip().lower()
                ext_ver = str(raw.get("ext_version") or "").strip()[:16]
                if browser not in ("chrome", "edge"):
                    browser = server_ref.get_last_browser()
                if browser in ("chrome", "edge"):
                    to_save["browser"] = browser
                server_ref._record_push(browser=browser, ext_version=ext_ver, fetched_at=snap.fetched_at)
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
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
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
