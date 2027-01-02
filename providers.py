from __future__ import annotations

import json
import math
import os
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

AGY_INSTALL_CMD = "irm https://antigravity.google/cli/install.ps1 | iex"
AI_STUDIO_URL = "https://aistudio.google.com/"
GEMINI_APP_HOME_URL = "https://gemini.google.com/app"
GEMINI_APP_USAGE_URL = "https://gemini.google.com/usage"
GEMINI_APP_AUTO_SYNC_URL = "https://gemini.google.com/usage#qm_auto_sync=1"
GEMINI_APP_CLOSE_ON_SYNC_URL = "https://gemini.google.com/usage#qm_close_on_sync=1"
AGY_CLI_DOCS_URL = "https://antigravity.google/product/antigravity-cli"
ANTIGRAVITY_HOME_URL = "https://antigravity.google/"
CODEX_WEB_URL = "https://chatgpt.com/codex"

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
    source: str = "antigravity"  # "antigravity" | "gemini_app" | "codex" | "custom"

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


def detect_codex_path(override: str = "") -> str:
    if override:
        p = Path(override)
        if p.is_file():
            return str(p)
        return shutil.which(override) or ""
    found = shutil.which("codex")
    if found or os.name != "nt":
        return found or ""

    # Explorer and startup shortcuts may not inherit the desktop app's PATH.
    # Collect all installed OpenAI.Codex_* MSIX packages and pick the highest version.
    import winreg
    packages = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    candidates: list[tuple[tuple[int, ...], str]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, packages) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, i)
                if not name.startswith("OpenAI.Codex_"):
                    continue
                with winreg.OpenKey(key, name) as package:
                    root = winreg.QueryValueEx(package, "PackageRootFolder")[0]
                exe = Path(root) / "app" / "resources" / "codex.exe"
                if exe.is_file():
                    ver_str = name.split("_", 2)[1] if "_" in name else ""
                    ver_tuple = tuple(int(part) for part in ver_str.split(".") if part.isdigit())
                    candidates.append((ver_tuple, str(exe)))
    except OSError:
        pass
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]
    return ""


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


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Terminate a subprocess cleanly, killing the entire child tree for Windows .cmd/.bat shims."""
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    is_batch = bool(getattr(proc, "_qm_is_batch", False))
    if is_batch and os.name == "nt" and getattr(proc, "pid", 0):
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
                timeout=3,
            )
        except Exception:
            pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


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
    is_batch = os.name == "nt" and bool(args) and str(args[0]).lower().endswith((".cmd", ".bat"))
    setattr(proc, "_qm_is_batch", is_batch)
    if proc_holder is not None:
        proc_holder.append(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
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
                            reset_text=str(b.get("resetText") or b.get("reset_text") or "")[:64],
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
    if any(
        k in low
        for k in (
            "eligibility check failed",
            'post "https://',
            'get "https://',
            "dial tcp",
            "connection reset",
            "i/o timeout",
            "context deadline exceeded",
            "tls:",
            "eof",
        )
    ):
        return "error", "网络或服务请求失败，将自动重试。"
    short = combined.splitlines()[0] if combined else "命令执行失败"
    return "error", short[:180]


def _sleep_cancellable(seconds: float, cancel_check: Optional[Callable[[], bool]]) -> bool:
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        if cancel_check is not None and cancel_check():
            return False
        time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    return not (cancel_check is not None and cancel_check())


def fetch_antigravity_usage(
    agy_override: str = "",
    timeout: int = 25,
    proc_holder: Optional[list[subprocess.Popen]] = None,
    retries: int = 1,
    cancel_check: Optional[Callable[[], bool]] = None,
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
    max_attempts = max(1, int(retries) + 1)

    for attempt in range(max_attempts):
        if cancel_check is not None and cancel_check():
            break
        if attempt > 0:
            if not _sleep_cancellable(1.2 * attempt, cancel_check):
                break
            now = datetime.now(timezone.utc)

        transient_fail = False
        for idx, cmd in enumerate(commands):
            try:
                proc = _run_silent(cmd, timeout=timeout, proc_holder=proc_holder)
            except subprocess.TimeoutExpired:
                last_err_status = "error"
                last_err_msg = f"查询超时（>{timeout}秒），稍后自动重试。"
                transient_fail = True
                break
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
                if err_status == "error":
                    transient_fail = True
                    break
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
                transient_fail = True
                break

            status_field = str(payload.get("status") or "").upper() if isinstance(payload, dict) else ""
            if status_field and status_field != "SUCCESS":
                err_status, err_msg = _classify_cli_error(
                    str(payload.get("error") or ""), json.dumps(payload, ensure_ascii=False)
                )
                last_err_status, last_err_msg = err_status, err_msg
                if err_status == "error":
                    transient_fail = True
                    break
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
                    fetched_at=datetime.now(timezone.utc),
                    source_path=agy_path,
                )
            if summary:
                return ProviderSnapshot(
                    status="summary",
                    summary_text=summary,
                    message="当前账号返回概括性配额摘要（如 Workspace / PAYG）。",
                    fetched_at=datetime.now(timezone.utc),
                    source_path=agy_path,
                )

            return ProviderSnapshot(
                status="error",
                message="已返回 JSON，但未包含可识别的配额分组。",
                fetched_at=now,
                source_path=agy_path,
            )

        if not transient_fail:
            break

    return ProviderSnapshot(
        status=last_err_status,
        message=last_err_msg,
        fetched_at=datetime.now(timezone.utc),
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


def _protocol_registered(scheme: str) -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme):
            return True
    except OSError:
        return False


def _detect_codex_package_family() -> str:
    if os.name != "nt":
        return ""
    import winreg
    packages = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    candidates: list[tuple[tuple[int, ...], str]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, packages) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, i)
                if not name.startswith("OpenAI.Codex_"):
                    continue
                parts = name.split("_")
                if len(parts) < 3:
                    continue
                ver_tuple = tuple(int(p) for p in parts[1].split(".") if p.isdigit())
                family = f"{parts[0]}_{parts[-1]}"
                candidates.append((ver_tuple, family))
    except OSError:
        return ""
    if not candidates:
        return ""
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def open_antigravity_app() -> bool:
    """Launch or focus the Antigravity desktop app, falling back to the web portal."""
    import webbrowser
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        appdata = os.environ.get("APPDATA", "")
        progdata = os.environ.get("PROGRAMDATA", "")
        candidates = [
            Path(local) / "Programs" / "antigravity" / "Antigravity.exe",
            Path(local) / "Programs" / "Antigravity" / "Antigravity.exe",
            Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Antigravity.lnk",
            Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Antigravity.lnk",
        ]
        for c in candidates:
            if c.is_file():
                try:
                    os.startfile(str(c))
                    return True
                except OSError:
                    pass
        if _protocol_registered("antigravity"):
            try:
                os.startfile("antigravity://")
                return True
            except OSError:
                pass
    webbrowser.open(ANTIGRAVITY_HOME_URL)
    return False


def _find_gemini_app_shortcut() -> Optional[Path]:
    if os.name != "nt":
        return None
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    preferred: list[Path] = []
    fallback: list[Path] = []
    for base in roots:
        if not base.is_dir():
            continue
        try:
            for lnk in base.rglob("*.lnk"):
                low = lnk.stem.lower()
                if "gemini" not in low or any(skip in low for skip in ("uninstall", "quota", "cli", "studio")):
                    continue
                if low in ("google gemini", "gemini"):
                    preferred.append(lnk)
                else:
                    fallback.append(lnk)
        except OSError:
            continue
    return (preferred or fallback)[0] if (preferred or fallback) else None


def open_gemini_app(preferred_browser: str = "") -> bool:
    """Launch the installed Gemini PWA / desktop app if present, otherwise open Gemini web home in Chrome/Edge."""
    import webbrowser
    if os.name == "nt":
        lnk = _find_gemini_app_shortcut()
        if lnk is not None:
            try:
                os.startfile(str(lnk))
                return True
            except OSError:
                pass
    _kind, exe = detect_chromium_browser(preferred_browser)
    if exe:
        try:
            subprocess.Popen(
                [exe, GEMINI_APP_HOME_URL],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            return True
        except OSError:
            pass
    webbrowser.open(GEMINI_APP_HOME_URL)
    return False


def _find_browser_exe(kind: str) -> str:
    if os.name != "nt":
        names = ("google-chrome", "chromium", "chromium-browser") if kind == "chrome" else ("microsoft-edge",)
        for n in names:
            found = shutil.which(n)
            if found:
                return found
        return ""
    pf = os.environ.get("ProgramFiles", "")
    pf86 = os.environ.get("ProgramFiles(x86)", "")
    local = os.environ.get("LOCALAPPDATA", "")
    if kind == "chrome":
        exe_name = "chrome.exe"
        candidates = [
            Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
    else:
        exe_name = "msedge.exe"
        candidates = [
            Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        ]
    for c in candidates:
        if c.is_file():
            return str(c)
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                    val = str(winreg.QueryValueEx(k, "")[0] or "").strip().strip('"')
                    if val and Path(val).is_file():
                        return val
            except OSError:
                continue
    except Exception:
        pass
    return shutil.which(exe_name) or ""


def detect_chromium_browser(preferred: str = "") -> tuple[str, str]:
    """Locate the Chromium browser hosting the companion extension (privacy-safe: never reads browser profiles)."""
    pref = (preferred or "").strip().lower()
    order: list[str] = []
    if pref in ("chrome", "edge"):
        order.append(pref)
    else:
        lnk = _find_gemini_app_shortcut()
        if lnk is not None:
            low_path = str(lnk).lower()
            if "chrome" in low_path:
                order.append("chrome")
            elif "edge" in low_path:
                order.append("edge")
    for kind in ("chrome", "edge"):
        if kind not in order:
            order.append(kind)
    for kind in order:
        exe = _find_browser_exe(kind)
        if exe:
            return kind, exe
    return "", ""


def is_chromium_browser_running(preferred: str = "") -> bool:
    """Fast Win32 process check (no subprocess) to see if the target Chromium browser is already running."""
    kind, exe = detect_chromium_browser(preferred)
    if not exe:
        return False
    target_name = Path(exe).name.lower()
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(wintypes.ULONG)),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return False
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
                while True:
                    if entry.szExeFile.lower() == target_name:
                        return True
                    if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                        break
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        return False
    return False


def _list_chromium_window_hwnds(include_hidden: bool = False) -> set[int]:
    if os.name != "nt":
        return set()
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnds: set[int] = set()
        cls_buf = ctypes.create_unicode_buffer(64)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            if include_hidden or user32.IsWindowVisible(hwnd):
                n = user32.GetClassNameW(hwnd, cls_buf, 64)
                if n > 0 and cls_buf.value == "Chrome_WidgetWin_1":
                    hwnds.add(int(hwnd))
            return True

        user32.EnumWindows(_enum_cb, 0)
        return hwnds
    except Exception:
        return set()


def _get_window_title(hwnd: int) -> str:
    if os.name != "nt" or not hwnd:
        return ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _is_usage_window_title(title: str) -> bool:
    s = (title or "").strip()
    low = s.lower()
    if not low:
        return False
    # Strict match for Gemini's /usage page title (e.g., "用量 - Google Chrome", "Usage - Google Chrome",
    # "用量限额 - Google Chrome", "Google Gemini - 用量"), avoiding unrelated pages like "API Usage".
    if s.startswith(("用量 - ", "用量限额", "Google Gemini - 用量")):
        return True
    if low.startswith(("usage - ", "usage limits", "google gemini - usage", "gemini - usage")):
        return True
    return "gemini" in low and ("用量" in s or "usage" in low)


class SilentSyncHandle:
    """Tracks ONLY the brand-new Chrome window created by silent sync so DWM transition
    animations are suppressed at creation, the window minimizes immediately without stealing
    focus, and ONLY that /usage window is closed afterward."""

    def __init__(self, existing_hwnds: set[int], prev_foreground: int = 0) -> None:
        self._existing = set(existing_hwnds)
        self._prev_fg = int(prev_foreground or 0)
        self._tracked: set[int] = set()
        self._dwm_disabled: set[int] = set()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _set_dwm_transitions_disabled(self, dwmapi, hwnd: int, disabled: bool) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            val = ctypes.c_int(1 if disabled else 0)
            # DWMWA_TRANSITIONS_FORCEDISABLED (3): 0.0ms non-blocking cross-process call that
            # suppresses Windows 11's 200ms DWM maximize/minimize fly-in animation.
            dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 3, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def start_minimize_watch(self, duration_sec: float = 5.0) -> None:
        if os.name != "nt":
            return

        def _watch() -> None:
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                dwmapi = ctypes.windll.dwmapi
                winmm = ctypes.windll.winmm
            except Exception:
                self._ready_event.set()
                return

            SWP_FLAGS = 0x4000 | 0x0002 | 0x0001 | 0x0010  # ASYNCWINDOWPOS | NOMOVE | NOSIZE | NOACTIVATE
            HWND_BOTTOM = wintypes.HWND(1)

            hi_res = False
            try:
                winmm.timeBeginPeriod(1)
                hi_res = True
            except Exception:
                pass

            self._ready_event.set()
            iconic_since: dict[int, float] = {}
            restored: set[int] = set()
            deadline = time.monotonic() + max(0.8, duration_sec)
            first_seen_at = 0.0
            try:
                while not self._stop_event.is_set() and time.monotonic() < deadline:
                    now = time.monotonic()
                    new_hwnds = _list_chromium_window_hwnds(include_hidden=True) - self._existing
                    if new_hwnds:
                        if first_seen_at == 0.0:
                            first_seen_at = now
                        with self._lock:
                            self._tracked.update(new_hwnds)
                        for hwnd in new_hwnds:
                            if hwnd not in self._dwm_disabled and hwnd not in restored:
                                self._set_dwm_transitions_disabled(dwmapi, hwnd, True)
                                with self._lock:
                                    self._dwm_disabled.add(hwnd)
                                try:
                                    # All non-blocking (0.0ms) so Chrome's UI thread minimizes at the front of its queue.
                                    user32.ShowWindowAsync(hwnd, 7)  # SW_SHOWMINNOACTIVE
                                    user32.SetWindowPos(wintypes.HWND(hwnd), HWND_BOTTOM, 0, 0, 0, 0, SWP_FLAGS)
                                except Exception:
                                    pass
                            try:
                                vis = bool(user32.IsWindowVisible(hwnd))
                                iconic = bool(user32.IsIconic(hwnd))
                                if vis and not iconic:
                                    user32.ShowWindowAsync(hwnd, 7)
                                    user32.SetWindowPos(wintypes.HWND(hwnd), HWND_BOTTOM, 0, 0, 0, 0, SWP_FLAGS)
                                    iconic_since.pop(hwnd, None)
                                elif vis and iconic:
                                    since = iconic_since.setdefault(hwnd, now)
                                    if hwnd not in restored and (now - since) >= 0.35:
                                        with self._lock:
                                            if hwnd in self._dwm_disabled:
                                                self._dwm_disabled.discard(hwnd)
                                        self._set_dwm_transitions_disabled(dwmapi, hwnd, False)
                                        restored.add(hwnd)
                                if self._prev_fg and int(user32.GetForegroundWindow()) == hwnd:
                                    if user32.IsWindow(self._prev_fg):
                                        user32.SetForegroundWindow(self._prev_fg)
                            except Exception:
                                pass
                        if (now - first_seen_at) >= 1.2 and all(
                            (h in restored) or (not user32.IsWindow(h)) for h in new_hwnds
                        ):
                            break
                    time.sleep(0.001)
            finally:
                with self._lock:
                    leftover = list(self._dwm_disabled)
                    self._dwm_disabled.clear()
                for hwnd in leftover:
                    try:
                        if user32.IsWindow(hwnd) and not user32.IsIconic(hwnd):
                            user32.ShowWindowAsync(hwnd, 7)
                    except Exception:
                        pass
                    self._set_dwm_transitions_disabled(dwmapi, hwnd, False)
                if hi_res:
                    try:
                        winmm.timeEndPeriod(1)
                    except Exception:
                        pass

        self._thread = threading.Thread(target=_watch, daemon=True)
        self._thread.start()
        self._ready_event.wait(0.25)

    def stop(self) -> None:
        self._stop_event.set()

    def close_if_still_usage_window(self) -> bool:
        """Fallback close for newly created /usage window if extension SW wasn't reloaded yet."""
        self._stop_event.set()
        if os.name != "nt":
            return False
        try:
            import ctypes
            user32 = ctypes.windll.user32
        except Exception:
            return False
        with self._lock:
            candidates = set(self._tracked)
        if not candidates:
            candidates = _list_chromium_window_hwnds() - self._existing
        closed = False
        for hwnd in candidates:
            try:
                if not user32.IsWindow(hwnd):
                    continue
                title = _get_window_title(hwnd)
                if _is_usage_window_title(title):
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                    closed = True
            except Exception:
                continue
        return closed


def open_gemini_usage_page(preferred_browser: str = "", close_on_sync: bool = True) -> bool:
    """Open gemini.google.com/usage visibly in the browser that hosts gemini-bridge-ext."""
    import webbrowser
    url = GEMINI_APP_CLOSE_ON_SYNC_URL if close_on_sync else GEMINI_APP_USAGE_URL
    _kind, exe = detect_chromium_browser(preferred_browser)
    if exe:
        try:
            subprocess.Popen(
                [exe, url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            return True
        except OSError:
            pass
    webbrowser.open(url)
    return False


def launch_silent_gemini_usage_sync(preferred_browser: str = "") -> Optional[SilentSyncHandle]:
    """Launch a minimized normal browser window for auto-sync when the browser/extension is offline.

    Never opens a frameless --app popup dialog; uses a normal minimized window inside the user's
    signed-in browser & companion extension, and closes ONLY that /usage window after pushing quota.
    """
    _kind, exe = detect_chromium_browser(preferred_browser)
    if not exe:
        return None
    existing_hwnds = _list_chromium_window_hwnds(include_hidden=True)
    prev_fg = 0
    if os.name == "nt":
        try:
            import ctypes
            prev_fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        except Exception:
            prev_fg = 0
    args = [
        exe,
        "--new-window",
        "--no-first-run",
        "--no-default-browser-check",
        "--start-minimized",
        GEMINI_APP_AUTO_SYNC_URL,
    ]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7  # SW_SHOWMINNOACTIVE: minimized, never steals focus
        kwargs["startupinfo"] = si
    handle = SilentSyncHandle(existing_hwnds, prev_foreground=prev_fg)
    handle.start_minimize_watch()
    try:
        subprocess.Popen(args, **kwargs)
    except OSError:
        handle.stop()
        return None
    return handle


def open_codex_app() -> bool:
    """Launch or focus the Codex desktop app (MSIX/protocol/shortcut), falling back to web."""
    import webbrowser
    if os.name == "nt":
        family = _detect_codex_package_family()
        if family:
            try:
                os.startfile(f"shell:AppsFolder\\{family}!App")
                return True
            except OSError:
                pass
        if _protocol_registered("codex"):
            try:
                os.startfile("codex://")
                return True
            except OSError:
                pass
        appdata = os.environ.get("APPDATA", "")
        progdata = os.environ.get("PROGRAMDATA", "")
        for base in (appdata, progdata):
            lnk = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Codex.lnk"
            if lnk.is_file():
                try:
                    os.startfile(str(lnk))
                    return True
                except OSError:
                    pass
    webbrowser.open(CODEX_WEB_URL)
    return False
