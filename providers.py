from __future__ import annotations

import json
import math
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

AGY_INSTALL_CMD = "irm https://antigravity.google/cli/install.ps1 | iex"
AI_STUDIO_URL = "https://aistudio.google.com/"
GEMINI_APP_USAGE_URL = "https://gemini.google.com/usage"
AGY_CLI_DOCS_URL = "https://antigravity.google/product/antigravity-cli"

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


@dataclass
class QuotaBucket:
    bucket_id: str
    display_name: str
    window: str  # "5h" | "weekly" | custom
    remaining_fraction: float  # 0.0 - 1.0
    reset_time: Optional[datetime] = None  # timezone-aware UTC or None
    reset_text: str = ""  # Human-readable reset label when no ISO reset_time exists

    @property
    def percent(self) -> float:
        return max(0.0, min(100.0, self.remaining_fraction * 100.0))

    @property
    def short_window(self) -> str:
        w = (self.window or "").lower()
        bid = (self.bucket_id or "").lower()
        dn = (self.display_name or "").lower()
        if w == "5h" or "5h" in bid or "five hour" in dn or "5-hour" in dn:
            return "5小时"
        if w == "weekly" or "weekly" in bid or "week" in dn or "7d" in w:
            return "每周"
        if w == "daily" or "daily" in bid or "day" in dn:
            return "每日"
        if self.display_name:
            return self.display_name
        return self.window or self.bucket_id


@dataclass
class QuotaGroup:
    name: str
    description: str = ""
    buckets: list[QuotaBucket] = field(default_factory=list)
    source: str = "antigravity"  # "antigravity" | "custom"

    @property
    def is_gemini(self) -> bool:
        return "gemini" in self.name.lower() or any(
            "gemini" in b.bucket_id.lower() for b in self.buckets
        )


@dataclass
class ProviderSnapshot:
    status: str  # "ok" | "summary" | "not_installed" | "not_signed_in" | "api_key_mode" | "error"
    message: str = ""
    groups: list[QuotaGroup] = field(default_factory=list)
    summary_text: str = ""
    fetched_at: Optional[datetime] = None
    source_path: str = ""


@dataclass
class GeminiCliStatus:
    installed: bool
    path: str = ""
    version: str = ""


def _parse_iso_time(raw: Any) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    # Epoch zero means "unused / full bucket, countdown not started"
    if dt.year <= 1971:
        return None
    return dt.astimezone(timezone.utc)


def format_countdown(reset_time: Optional[datetime], now: Optional[datetime] = None) -> str:
    if reset_time is None:
        return "满额 · 未开始计时"
    ref = now or datetime.now(timezone.utc)
    secs = int((reset_time - ref).total_seconds())
    if secs <= 0:
        return "即将重置"
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days > 0:
        return f"{days}天{hours}小时后重置"
    if hours > 0:
        return f"{hours}小时{minutes:02d}分后重置"
    if minutes > 0:
        return f"{minutes}分钟后重置"
    return f"{secs}秒后重置"


def detect_agy_path(override: str = "") -> str:
    if override:
        p = Path(override)
        if p.exists() and p.is_file():
            return str(p)
        resolved = shutil.which(override)
        if resolved:
            return resolved
        return ""

    for name in ("agy", "agy.exe", "agy.cmd"):
        found = shutil.which(name)
        if found:
            return found

    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        home = os.environ.get("USERPROFILE", "")
        appdata = os.environ.get("APPDATA", "")
        candidates = [
            Path(local) / "agy" / "bin" / "agy.exe",
            Path(local) / "Programs" / "Antigravity" / "agy.exe",
            Path(local) / "agy" / "agy.exe",
            Path(home) / ".local" / "bin" / "agy.exe",
            Path(home) / ".antigravity" / "bin" / "agy.exe",
            Path(appdata) / "npm" / "agy.cmd",
        ]
        for c in candidates:
            if c.exists() and c.is_file():
                return str(c)
    else:
        for c in (Path.home() / ".local" / "bin" / "agy", Path("/usr/local/bin/agy")):
            if c.exists() and c.is_file():
                return str(c)
    return ""


def _run_silent(
    args: list[str],
    timeout: int = 20,
    proc_holder: Optional[list[subprocess.Popen]] = None,
) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = si
    proc = subprocess.Popen(args, **kwargs)
    if proc_holder is not None:
        proc_holder.append(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        raise subprocess.TimeoutExpired(args, timeout, output=stdout, stderr=stderr)
    finally:
        if proc_holder is not None and proc in proc_holder:
            proc_holder.remove(proc)
    return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)


def parse_usage_payload(payload: Any, source: str = "antigravity") -> tuple[list[QuotaGroup], str]:
    """Parse Antigravity `agy usage --json` payload (supports camelCase & snake_case)."""
    if not isinstance(payload, dict):
        return [], ""

    # Unwrap {"command": {"data": ...}} envelope if present
    data = payload
    cmd = payload.get("command")
    if isinstance(cmd, dict) and isinstance(cmd.get("data"), dict):
        data = cmd["data"]
    elif isinstance(payload.get("data"), dict):
        data = payload["data"]

    raw_groups = data.get("groups")
    groups: list[QuotaGroup] = []

    if isinstance(raw_groups, list):
        for g in raw_groups:
            if not isinstance(g, dict):
                continue
            g_name = str(g.get("displayName") or g.get("display_name") or g.get("name") or "未命名分组")
            g_desc = str(g.get("description") or "")
            raw_buckets = g.get("buckets")
            buckets: list[QuotaBucket] = []
            if isinstance(raw_buckets, list):
                for b in raw_buckets:
                    if not isinstance(b, dict):
                        continue
                    bid = str(b.get("bucketId") or b.get("bucket_id") or b.get("id") or "")
                    bname = str(b.get("displayName") or b.get("display_name") or b.get("name") or bid)
                    window = str(b.get("window") or "")
                    frac_raw = b.get("remainingFraction")
                    if frac_raw is None:
                        frac_raw = b.get("remaining_fraction")
                    if frac_raw is None:
                        pct = b.get("remainingPercent", b.get("remaining_percent"))
                        if pct is not None:
                            try:
                                frac_raw = float(pct) / 100.0
                            except (TypeError, ValueError):
                                continue
                    if frac_raw is None:
                        continue
                    try:
                        frac = float(frac_raw)
                    except (TypeError, ValueError):
                        continue
                    if not math.isfinite(frac):
                        continue
                    frac = max(0.0, min(1.0, frac))
                    rt_raw = b.get("resetTime") or b.get("reset_time")
                    buckets.append(
                        QuotaBucket(
                            bucket_id=bid or f"{g_name}-{window}",
                            display_name=bname,
                            window=window,
                            remaining_fraction=frac,
                            reset_time=_parse_iso_time(rt_raw),
                        )
                    )
            if buckets:
                # Sort 5h before weekly for clean reading
                order = {"5h": 0, "daily": 1, "weekly": 2}
                buckets.sort(key=lambda x: (order.get(x.window.lower(), 5), x.bucket_id))
                groups.append(QuotaGroup(name=g_name, description=g_desc, buckets=buckets, source=source))

    # Flat {"buckets": [...]} fallback for custom commands
    if not groups and isinstance(data.get("buckets"), list):
        fake = {"groups": [{"displayName": data.get("displayName") or data.get("name") or "额度", "buckets": data["buckets"]}]}
        return parse_usage_payload(fake, source=source)

    summary = ""
    if not groups:
        for key in ("summary", "message", "text", "response", "planSummary", "plan_summary"):
            val = data.get(key) or payload.get(key)
            if isinstance(val, str) and val.strip():
                summary = val.strip()
                break

    return groups, summary


def _extract_json_from_output(text: str) -> Any:
    s = (text or "").strip()
    if not s:
        raise ValueError("空输出")
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    # Handle NDJSON or leading log lines
    for line in reversed(s.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    # Try slice from first '{' to last '}'
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        return json.loads(s[start : end + 1])
    raise ValueError("无法解析 JSON 输出")


def _classify_cli_error(stderr: str, stdout: str) -> tuple[str, str]:
    combined = f"{stderr}\n{stdout}".strip()
    low = combined.lower()
    if any(k in low for k in ("not signed in", "sign in", "unauthenticated", "login", "auth")):
        return "not_signed_in", "agy CLI 尚未登录，请在终端运行 `agy` 完成登录。"
    if any(k in low for k in ("api key", "gemini_api_key", "byok", "unavailable when")):
        return "api_key_mode", "当前为 API Key 模式，请在 Google AI Studio 查看用量。"
    short = combined.splitlines()[0] if combined else "命令执行失败"
    return "error", short[:180]


def fetch_antigravity_usage(
    agy_override: str = "",
    timeout: int = 20,
    proc_holder: Optional[list[subprocess.Popen]] = None,
) -> ProviderSnapshot:
    now = datetime.now(timezone.utc)
    agy_path = detect_agy_path(agy_override)
    if not agy_path:
        return ProviderSnapshot(
            status="not_installed",
            message="未检测到 Antigravity CLI (`agy`)。",
            fetched_at=now,
        )

    # Try modern subcommand first; fallback to headless print mode for older CLI versions
    commands = [
        [agy_path, "usage", "--json"],
        [agy_path, "-p", "/usage", "--output-format", "json"],
    ]

    last_err_status = "error"
    last_err_msg = "未知错误"

    for idx, cmd in enumerate(commands):
        try:
            proc = _run_silent(cmd, timeout=timeout, proc_holder=proc_holder)
        except subprocess.TimeoutExpired:
            return ProviderSnapshot(
                status="error",
                message=f"查询超时（>{timeout}秒），稍后自动重试。",
                fetched_at=now,
                source_path=agy_path,
            )
        except OSError as exc:
            return ProviderSnapshot(
                status="error",
                message=f"无法启动 agy：{exc}",
                fetched_at=now,
                source_path=agy_path,
            )

        if proc.returncode != 0:
            err_status, err_msg = _classify_cli_error(proc.stderr, proc.stdout)
            last_err_status, last_err_msg = err_status, err_msg
            low = (proc.stderr + "\n" + proc.stdout).lower()
            # Only fallback to legacy syntax if the subcommand itself wasn't recognized
            if idx == 0 and any(k in low for k in ("unknown command", "unrecognized", "invalid option", "unexpected argument")):
                continue
            return ProviderSnapshot(
                status=err_status,
                message=err_msg,
                fetched_at=now,
                source_path=agy_path,
            )

        try:
            payload = _extract_json_from_output(proc.stdout)
        except ValueError as exc:
            last_err_status = "error"
            last_err_msg = f"解析输出失败：{exc}"
            if idx == 0:
                continue
            return ProviderSnapshot(
                status=last_err_status,
                message=last_err_msg,
                fetched_at=now,
                source_path=agy_path,
            )

        status_field = str(payload.get("status") or "").upper() if isinstance(payload, dict) else ""
        if status_field and status_field != "SUCCESS":
            err_status, err_msg = _classify_cli_error(
                str(payload.get("error") or ""), json.dumps(payload, ensure_ascii=False)
            )
            return ProviderSnapshot(
                status=err_status,
                message=err_msg,
                fetched_at=now,
                source_path=agy_path,
            )

        groups, summary = parse_usage_payload(payload, source="antigravity")
        if groups:
            return ProviderSnapshot(
                status="ok",
                groups=groups,
                fetched_at=now,
                source_path=agy_path,
            )
        if summary:
            return ProviderSnapshot(
                status="summary",
                summary_text=summary,
                message="当前账号返回概括性配额摘要（如 Workspace / PAYG）。",
                fetched_at=now,
                source_path=agy_path,
            )

        return ProviderSnapshot(
            status="error",
            message="已返回 JSON，但未包含可识别的配额分组。",
            fetched_at=now,
            source_path=agy_path,
        )

    return ProviderSnapshot(
        status=last_err_status,
        message=last_err_msg,
        fetched_at=now,
        source_path=agy_path,
    )


def fetch_custom_usage(
    command: str,
    label: str = "自定义额度",
    timeout: int = 15,
    proc_holder: Optional[list[subprocess.Popen]] = None,
) -> Optional[ProviderSnapshot]:
    cmd_str = (command or "").strip()
    if not cmd_str:
        return None
    now = datetime.now(timezone.utc)
    try:
        args = shlex.split(cmd_str, posix=(os.name != "nt"))
        # Strip surrounding quotes on Windows tokens produced by posix=False
        if os.name == "nt":
            args = [a[1:-1] if len(a) >= 2 and a[0] == a[-1] and a[0] in ('"', "'") else a for a in args]
        if not args:
            return None
        proc = _run_silent(args, timeout=timeout, proc_holder=proc_holder)
    except Exception as exc:
        return ProviderSnapshot(status="error", message=f"自定义命令失败：{exc}", fetched_at=now)

    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        return ProviderSnapshot(
            status="error",
            message=f"自定义命令退出码 {proc.returncode}" + (f"：{msg[0][:120]}" if msg else ""),
            fetched_at=now,
        )
    try:
        payload = _extract_json_from_output(proc.stdout)
        groups, summary = parse_usage_payload(payload, source="custom")
    except Exception as exc:
        return ProviderSnapshot(status="error", message=f"自定义命令 JSON 解析失败：{exc}", fetched_at=now)

    if groups:
        for g in groups:
            if g.name in ("未命名分组", "额度"):
                g.name = label
        return ProviderSnapshot(status="ok", groups=groups, fetched_at=now)
    if summary:
        return ProviderSnapshot(status="summary", summary_text=summary, fetched_at=now)
    return ProviderSnapshot(status="error", message="自定义命令未返回配额分组。", fetched_at=now)


def check_gemini_cli_status(
    proc_holder: Optional[list[subprocess.Popen]] = None,
) -> GeminiCliStatus:
    found = shutil.which("gemini.cmd") if os.name == "nt" else shutil.which("gemini")
    if not found:
        found = shutil.which("gemini")
    if not found:
        return GeminiCliStatus(installed=False)
    version = ""
    try:
        proc = _run_silent([found, "--version"], timeout=8, proc_holder=proc_holder)
        if proc.returncode == 0:
            lines = (proc.stdout or "").strip().splitlines()
            if lines:
                version = lines[0][:32]
    except Exception:
        version = ""
    return GeminiCliStatus(installed=True, path=found, version=version)
