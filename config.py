from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from providers import detect_codex_path

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"

VALID_MODES = ("both", "floating", "tray")
VALID_INTERVALS = (30, 60, 120, 300, 600)
MAX_INTERVAL_SEC = (2**31 - 1) // 1000  # QTimer.start takes signed int milliseconds.
VALID_TRAY_METRICS = ("gemini_min", "gemini_5h", "gemini_weekly", "gapp_min",
                      "codex_min", "codex_5h", "codex_weekly")
VALID_RAIL_MODES = ("both", "min", "5h", "weekly")


@dataclass
class AppConfig:
    refresh_interval_sec: int = 60
    display_mode: str = "both"  # "both" | "floating" | "tray"
    always_on_top: bool = True
    opacity: float = 0.96
    show_wave_footer: bool = True
    collapsed: bool = False
    tray_metric: str = "gemini_min"
    notify_threshold: int = 20  # 0 disables notifications
    notify_reset: bool = True  # Notify once per cycle when 5h/weekly quota resets or returns to 100%
    show_antigravity: bool = True
    show_gemini_app: bool = False  # Experimental feature; disabled by default
    show_gapp_5h: bool = True
    show_gapp_weekly: bool = True
    show_gapp_reset: bool = True
    show_codex: bool = field(default_factory=lambda: bool(detect_codex_path()))
    codex_path: str = ""
    rail_codex_metric: str = "min"
    rail_agy_metric: str = "both"  # "both" | "min" | "5h" | "weekly"
    rail_gapp_metric: str = "min"  # "both" | "min" | "5h" | "weekly"
    agy_decimal_precision: bool = False
    show_gemini_panel: bool = False  # Optional Gemini CLI / AI Studio footer rows
    agy_path: str = ""
    custom_label: str = "自定义额度"
    custom_command: str = ""
    window_x: Optional[int] = None
    window_y: Optional[int] = None
    extra_notes: dict = field(default_factory=dict)

    def sanitize(self) -> "AppConfig":
        if self.display_mode not in VALID_MODES:
            self.display_mode = "both"
        if self.tray_metric not in VALID_TRAY_METRICS:
            self.tray_metric = "gemini_min"
        if self.rail_agy_metric not in VALID_RAIL_MODES:
            self.rail_agy_metric = "both"
        if self.rail_gapp_metric not in VALID_RAIL_MODES:
            self.rail_gapp_metric = "min"
        if self.rail_codex_metric not in VALID_RAIL_MODES:
            self.rail_codex_metric = "min"
        self.show_antigravity = bool(self.show_antigravity)
        self.show_codex = bool(self.show_codex)
        self.codex_path = str(self.codex_path or "").strip().strip('"')
        self.show_gemini_app = bool(self.show_gemini_app)

        def _fallback_metric() -> str:
            if self.show_antigravity:
                return "gemini_min"
            if self.show_codex:
                return "codex_min"
            if self.show_gemini_app:
                return "gapp_min"
            return "gemini_min"

        if not self.show_antigravity and self.tray_metric.startswith("gemini_"):
            self.tray_metric = _fallback_metric()
        if not self.show_codex and self.tray_metric.startswith("codex_"):
            self.tray_metric = _fallback_metric()
        if not self.show_gemini_app and self.tray_metric == "gapp_min":
            self.tray_metric = _fallback_metric()
        try:
            self.refresh_interval_sec = int(self.refresh_interval_sec)
        except (TypeError, ValueError, OverflowError):
            self.refresh_interval_sec = 60
        self.refresh_interval_sec = max(15, min(MAX_INTERVAL_SEC, self.refresh_interval_sec))
        try:
            x, y = int(self.window_x), int(self.window_y)
            if max(abs(x), abs(y)) > 2**30:
                raise ValueError
            self.window_x, self.window_y = x, y
        except (TypeError, ValueError, OverflowError):
            self.window_x = self.window_y = None
        try:
            self.opacity = max(0.65, min(1.0, float(self.opacity)))
        except (TypeError, ValueError):
            self.opacity = 0.96
        try:
            self.notify_threshold = max(0, min(90, int(self.notify_threshold)))
        except (TypeError, ValueError, OverflowError):
            self.notify_threshold = 20
        self.notify_reset = bool(self.notify_reset)
        self.always_on_top = bool(self.always_on_top)
        self.show_wave_footer = bool(self.show_wave_footer)
        self.collapsed = bool(self.collapsed)
        self.show_gapp_5h = bool(self.show_gapp_5h)
        self.show_gapp_weekly = bool(self.show_gapp_weekly)
        self.show_gapp_reset = bool(self.show_gapp_reset)
        self.agy_decimal_precision = bool(self.agy_decimal_precision)
        self.show_gemini_panel = bool(self.show_gemini_panel)
        self.agy_path = str(self.agy_path or "").strip().strip('"')
        self.custom_label = str(self.custom_label or "自定义额度").strip() or "自定义额度"
        self.custom_command = str(self.custom_command or "").strip()
        return self


def load_config() -> AppConfig:
    if not CONFIG_PATH.exists():
        return AppConfig()
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig()
        known = {k: v for k, v in raw.items() if k in AppConfig.__dataclass_fields__}
        return AppConfig(**known).sanitize()
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig) -> None:
    cfg.sanitize()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(asdict(cfg), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, CONFIG_PATH)


def startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "QuotaMonitor.vbs"


def _startup_script() -> str:
    launcher = str((APP_DIR / "launch_hidden.vbs").resolve()).replace('"', '""')
    return f'Set ws = CreateObject("WScript.Shell")\nws.Run """{launcher}""", 0, False\n'


def _read_startup_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8", errors="ignore")


def _is_managed_startup_script(content: str) -> bool:
    lines = [ln.strip() for ln in content.replace("\r", "").splitlines() if ln.strip()]
    if len(lines) != 2:
        return False
    return (
        lines[0].casefold() == 'set ws = createobject("wscript.shell")'
        and lines[1].casefold().startswith('ws.run """')
        and 'launch_hidden.vbs""", 0, false' in lines[1].casefold()
    )


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    target = startup_shortcut_path()
    if not target.exists():
        return False
    try:
        content = _read_startup_text(target)
        # Older versions wrote CRCRLF on Windows. Only report enabled when pointing to this directory.
        return content.replace("\r", "").strip().casefold() == _startup_script().strip().casefold()
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    if os.name != "nt":
        return
    target = startup_shortcut_path()
    if enabled and not is_autostart_enabled():
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            # Allow updating our own old QuotaMonitor.vbs after moving the app folder,
            # while refusing to overwrite unrelated user scripts.
            if not _is_managed_startup_script(_read_startup_text(target)):
                raise FileExistsError(f"已存在其他启动脚本，未覆盖 {target}")
            target.write_text(_startup_script(), encoding="utf-16")
            return
        try:
            with target.open("x", encoding="utf-16") as stream:
                stream.write(_startup_script())
        except FileExistsError as exc:
            raise FileExistsError(f"已存在其他启动脚本，未覆盖 {target}") from exc
    elif not enabled and is_autostart_enabled():
        target.unlink(missing_ok=True)
