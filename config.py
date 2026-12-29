from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"

VALID_MODES = ("both", "floating", "tray")
VALID_INTERVALS = (30, 60, 120, 300, 600)
VALID_TRAY_METRICS = ("gemini_min", "gemini_5h", "gemini_weekly", "gapp_min")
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
    show_gemini_app: bool = True
    show_gapp_5h: bool = True
    show_gapp_weekly: bool = True
    show_gapp_reset: bool = True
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
        try:
            self.refresh_interval_sec = int(self.refresh_interval_sec)
        except (TypeError, ValueError):
            self.refresh_interval_sec = 60
        if self.refresh_interval_sec < 15:
            self.refresh_interval_sec = 15
        try:
            self.opacity = max(0.65, min(1.0, float(self.opacity)))
        except (TypeError, ValueError):
            self.opacity = 0.96
        try:
            self.notify_threshold = max(0, min(90, int(self.notify_threshold)))
        except (TypeError, ValueError):
            self.notify_threshold = 20
        self.always_on_top = bool(self.always_on_top)
        self.show_wave_footer = bool(self.show_wave_footer)
        self.collapsed = bool(self.collapsed)
        self.show_gemini_app = bool(self.show_gemini_app)
        self.show_gapp_5h = bool(self.show_gapp_5h)
        self.show_gapp_weekly = bool(self.show_gapp_weekly)
        self.show_gapp_reset = bool(self.show_gapp_reset)
        self.agy_decimal_precision = bool(self.agy_decimal_precision)
        self.show_gemini_panel = bool(self.show_gemini_panel)
        self.agy_path = str(self.agy_path or "").strip()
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


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    target = startup_shortcut_path()
    if not target.exists():
        return False
    try:
        raw = target.read_bytes()
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            content = raw.decode("utf-16", errors="ignore")
        else:
            content = raw.decode("utf-8", errors="ignore")
        expected = str((APP_DIR / "launch_hidden.vbs").resolve()).lower()
        return expected in content.lower()
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    if os.name != "nt":
        return
    target = startup_shortcut_path()
    if enabled:
        launcher = (APP_DIR / "launch_hidden.vbs").resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        escaped = str(launcher).replace('"', '""')
        vbs = (
            'Set ws = CreateObject("WScript.Shell")\r\n'
            f'ws.Run """{escaped}""", 0, False\r\n'
        )
        # UTF-16 LE with BOM ensures wscript.exe handles Chinese / non-ASCII paths cleanly
        target.write_text(vbs, encoding="utf-16")
    else:
        if target.exists():
            target.unlink()
