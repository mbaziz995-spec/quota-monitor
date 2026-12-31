from __future__ import annotations

import atexit
import ctypes
import math
import os
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QComboBox, QFrame, QLineEdit, QPushButton, QScrollArea, QSlider, QWidget
from shiboken6 import isValid as _qt_is_valid

from bridge import clean_reset_text
from providers import ProviderSnapshot, QuotaBucket, format_countdown

UI_FAMILIES = ["Google Sans", "Source Han Sans SC", "思源黑体", "Noto Sans SC", "Segoe UI Variable Text", "Microsoft YaHei UI"]
NUM_FAMILIES = ["Google Sans", "Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", "Noto Sans SC", "Microsoft YaHei UI"]
CSS_FONT_STACK = '"Google Sans", "Source Han Sans SC", "Noto Sans SC", "Segoe UI Variable Text", "Microsoft YaHei UI"'


def make_ui_font(pixel_size: int) -> QFont:
    f = QFont()
    f.setFamilies(UI_FAMILIES)
    f.setPixelSize(int(pixel_size))
    f.setWeight(QFont.Weight.Normal)
    f.setHintingPreference(QFont.HintingPreference.PreferDefaultHinting)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias)
    return f


def make_num_font(pixel_size: int) -> QFont:
    f = QFont()
    f.setFamilies(NUM_FAMILIES)
    f.setPixelSize(int(pixel_size))
    f.setWeight(QFont.Weight.Normal)
    f.setHintingPreference(QFont.HintingPreference.PreferDefaultHinting)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias)
    return f

SHADOW_PAD = 12
EDGE_MARGIN = 6
SNAP_THRESHOLD = 28
CARD_RADIUS = 22
EXPANDED_CARD_W = 268
RAIL_CARD_W = 54
WAVE_FOOTER_H = 30

COL_TEXT_PRIMARY = QColor("#1A1D21")
COL_TEXT_SECONDARY = QColor("#747E8C")
COL_DIVIDER = QColor(15, 23, 42, 18)
COL_RING_TRACK = QColor(15, 23, 42, 22)
COL_CORAL = QColor("#F26E3D")
COL_CRIMSON = QColor("#DF453A")
COL_SLATE_FULL = QColor("#6E91AA")
COL_APP_BLUE = QColor("#4E7EF2")
COL_CODEX = QColor("#0F957D")
COL_WAVE_BACK = QColor(160, 182, 198, 108)
COL_WAVE_FRONT = QColor(134, 160, 180, 114)
COL_WAVE_CREST = QColor(255, 255, 255, 200)

# Unified translucent frosted-glass tokens shared by main card and Settings dialog
GLASS_TRACK_FILL = QColor(15, 23, 42, 16)
GLASS_TRACK_BORDER = QColor(15, 23, 42, 18)
GLASS_BTN_FILL = QColor(255, 255, 255, 136)
GLASS_BTN_HOVER = QColor(255, 255, 255, 174)
GLASS_BTN_PRESS = QColor(255, 255, 255, 96)
GLASS_BTN_EDGE = QColor(15, 23, 42, 26)
GLASS_BTN_SPEC = QColor(255, 255, 255, 205)
GLASS_ACCENT_FILL = QColor(242, 110, 61, 204)
GLASS_ACCENT_HOVER = QColor(235, 98, 48, 228)
GLASS_ACCENT_PRESS = QColor(218, 86, 38, 236)
GLASS_ACCENT_SOFT = QColor(242, 110, 61, 34)
GLASS_ACCENT_SOFT_EDGE = QColor(242, 110, 61, 118)
GLASS_ACCENT_TEXT = QColor("#C65022")
COL_FOCUS_GLOW = QColor(242, 110, 61, 46)
COL_FOCUS_RING = QColor(242, 110, 61, 186)


def clamp_and_snap_pos(
    x: int,
    y: int,
    w: int,
    h: int,
    snap: bool = False,
) -> tuple[int, int]:
    """Clamp the visible card strictly inside screen availableGeometry, and optionally snap near edges."""
    center = QPoint(x + w // 2, y + h // 2)
    screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
    if screen is None:
        return x, y
    avail = screen.availableGeometry()
    min_x = avail.left() + EDGE_MARGIN - SHADOW_PAD
    max_x = avail.right() - w + 1 + SHADOW_PAD - EDGE_MARGIN
    min_y = avail.top() + EDGE_MARGIN - SHADOW_PAD
    max_y = avail.bottom() - h + 1 + SHADOW_PAD - EDGE_MARGIN

    if max_x < min_x:
        tx = min_x
    else:
        tx = max(min_x, min(max_x, x))
    if max_y < min_y:
        ty = min_y
    else:
        ty = max(min_y, min(max_y, y))

    if snap:
        if abs(tx - min_x) <= SNAP_THRESHOLD:
            tx = min_x
        elif abs(max_x - tx) <= SNAP_THRESHOLD:
            tx = max_x
        if abs(ty - min_y) <= SNAP_THRESHOLD:
            ty = min_y
        elif abs(max_y - ty) <= SNAP_THRESHOLD:
            ty = max_y

    return int(tx), int(ty)


def format_percent_text(percent: float, decimal_mode: bool = False) -> str:
    val = max(0.0, min(100.0, float(percent)))
    if decimal_mode:
        return f"{round(val, 1):.1f}"
    return str(int(round(val)))


def disable_dwm_frame_and_corners(widget: QWidget) -> None:
    if os.name != "nt":
        return
    try:
        hwnd = int(widget.winId())
        dwmapi = ctypes.windll.dwmapi
        pref = ctypes.c_int(1)  # DWMWCP_DONOTROUND
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        color_none = ctypes.c_uint(0xFFFFFFFE)  # DWMWA_COLOR_NONE
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color_none), ctypes.sizeof(color_none))
    except Exception:
        pass


_IGNORED_FULLSCREEN_CLASSES = frozenset(
    {
        "progman",
        "workerw",
        "shell_traywnd",
        "shell_secondarytraywnd",
        "notifyiconoverflowwindow",
        "dv2controlhost",
        "topmostproxywindow",
        "foregroundstaging",
    }
)


if os.name == "nt":
    from ctypes import wintypes

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    _win_user32 = ctypes.windll.user32
    _win_user32.GetForegroundWindow.restype = wintypes.HWND
    _win_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _win_user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _win_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _win_user32.GetMonitorInfoW.restype = wintypes.BOOL
    _win_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _win_user32.GetWindowRect.restype = wintypes.BOOL
    _win_user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _win_user32.IsWindowVisible.restype = wintypes.BOOL
    _win_user32.IsIconic.argtypes = [wintypes.HWND]
    _win_user32.IsIconic.restype = wintypes.BOOL
    _win_user32.IsZoomed.argtypes = [wintypes.HWND]
    _win_user32.IsZoomed.restype = wintypes.BOOL
    _win_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _win_user32.GetWindowLongW.restype = wintypes.LONG
    _win_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _win_user32.GetClassNameW.restype = ctypes.c_int
    _win_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _win_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _win_user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _win_user32.SetWindowPos.restype = wintypes.BOOL


def _get_visible_window_rect(hwnd: int):
    rect = wintypes.RECT()
    try:
        # DWMWA_EXTENDED_FRAME_BOUNDS (9) excludes invisible 8px Windows 10/11 resize borders.
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(9),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return rect
    except Exception:
        pass
    if _win_user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return rect
    return None


def is_fullscreen_app_active(widget: Optional[QWidget] = None) -> bool:
    """Return True when another app is running fullscreen on the same monitor as *widget*."""
    if os.name != "nt":
        return False
    try:
        fg = _win_user32.GetForegroundWindow()
        if not fg:
            return False
        if not _win_user32.IsWindowVisible(fg) or _win_user32.IsIconic(fg):
            return False
        pid = wintypes.DWORD(0)
        _win_user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value == os.getpid():
            return False

        cls_buf = ctypes.create_unicode_buffer(128)
        n = _win_user32.GetClassNameW(fg, cls_buf, 128)
        cls_name = cls_buf.value.strip().lower() if n > 0 else ""
        if cls_name in _IGNORED_FULLSCREEN_CLASSES:
            return False

        fg_mon = _win_user32.MonitorFromWindow(fg, 2)  # MONITOR_DEFAULTTONEAREST
        if not fg_mon:
            return False
        if widget is not None and widget.isVisible():
            w_hwnd = int(widget.winId())
            if w_hwnd:
                w_mon = _win_user32.MonitorFromWindow(w_hwnd, 2)
                if w_mon and w_mon != fg_mon:
                    return False

        # 1. Official Windows Shell notification state (D3D fullscreen / presentation / fullscreen app)
        try:
            qstate = ctypes.c_int(0)
            if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(qstate)) == 0:
                if qstate.value in (2, 3, 4):  # QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE
                    return True
        except Exception:
            pass

        # 2. Visible window bounds vs full physical monitor rect (Chrome/Edge F11, web video, borderless games)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _win_user32.GetMonitorInfoW(fg_mon, ctypes.byref(mi)):
            return False
        rect = _get_visible_window_rect(fg)
        if rect is None:
            return False

        mon = mi.rcMonitor
        work = mi.rcWork
        covers_monitor = (
            rect.left <= mon.left + 2
            and rect.top <= mon.top + 2
            and rect.right >= mon.right - 2
            and rect.bottom >= mon.bottom - 2
        )
        if not covers_monitor:
            return False

        # When taskbar is auto-hidden (rcWork == rcMonitor), exclude normal maximized windows with standard caption.
        work_equals_monitor = (
            abs(work.left - mon.left) <= 2
            and abs(work.top - mon.top) <= 2
            and abs(work.right - mon.right) <= 2
            and abs(work.bottom - mon.bottom) <= 2
        )
        if work_equals_monitor:
            style = _win_user32.GetWindowLongW(fg, -16)  # GWL_STYLE
            if _win_user32.IsZoomed(fg) and (style & 0x00C00000) == 0x00C00000:  # WS_CAPTION
                return False
        return True
    except Exception:
        return False


def set_window_topmost(widget: QWidget, topmost: bool, send_to_back: bool = False) -> bool:
    """Update Win32 topmost Z-order in place without recreating HWND or stealing focus."""
    if os.name != "nt" or not widget.isVisible():
        return False
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        if topmost:
            return bool(_win_user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-1), 0, 0, 0, 0, flags))
        ok = bool(_win_user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-2), 0, 0, 0, 0, flags))
        if send_to_back:
            _win_user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(1), 0, 0, 0, 0, flags)
        return ok
    except Exception:
        return False


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(round(a.red() + (b.red() - a.red()) * t)),
        int(round(a.green() + (b.green() - a.green()) * t)),
        int(round(a.blue() + (b.blue() - a.blue()) * t)),
        int(round(a.alpha() + (b.alpha() - a.alpha()) * t)),
    )


def quota_accent(percent: float, status: str = "ok", is_app: bool = False, is_codex: bool = False) -> QColor:
    if percent < 20.0:
        return COL_CRIMSON
    if percent >= 99.5:
        return COL_SLATE_FULL
    if is_codex:
        return COL_CODEX
    if is_app:
        return COL_APP_BLUE
    return COL_CORAL


def short_window_label(bucket: QuotaBucket) -> str:
    w = (bucket.window or "").lower()
    bid = (bucket.bucket_id or "").lower()
    if w == "5h" or "5h" in bid:
        return "5小时"
    if w == "weekly" or "weekly" in bid:
        return "每周"
    if w == "daily" or "daily" in bid:
        return "每日"
    return bucket.short_window


def compact_subtitle(bucket: QuotaBucket, now: Optional[datetime] = None) -> str:
    if bucket.reset_time is not None:
        return format_countdown(bucket.reset_time, now)
    if bucket.reset_text:
        return clean_reset_text(bucket.reset_text)
    if (
        bucket.bucket_id.startswith("gapp-")
        and bucket.display_name
        and bucket.display_name not in ("5小时", "每周", "每日", bucket.window)
    ):
        return clean_reset_text(bucket.display_name)
    return "满额 · 未开始计时" if bucket.percent >= 99.5 else "已同步"


def filter_gemini_groups(snapshot: Optional[ProviderSnapshot]):
    if not snapshot or not snapshot.groups:
        return []
    return [g for g in snapshot.groups if g.is_gemini]


def is_bucket_5h(b: QuotaBucket) -> bool:
    return (b.window or "").lower() == "5h" or "5h" in (b.bucket_id or "").lower()


def is_bucket_weekly(b: QuotaBucket) -> bool:
    return (b.window or "").lower() == "weekly" or "weekly" in (b.bucket_id or "").lower()


def draw_vector_icon(p: QPainter, kind: str, rect: QRectF, color: QColor, width: float = 1.45) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    cx, cy = rect.center().x(), rect.center().y()
    s = min(rect.width(), rect.height()) / 16.0

    def pt(x: float, y: float) -> QPointF:
        return QPointF(cx + x * s, cy + y * s)

    if kind == "sidebar":
        p.drawRoundedRect(QRectF(cx - 5.5 * s, cy - 5 * s, 11 * s, 10 * s), 2.2 * s, 2.2 * s)
        p.drawLine(pt(-2 * s, -5 * s), pt(-2 * s, 5 * s))
    elif kind == "refresh":
        # Symmetric dual-arc Lucide-style refresh-cw icon (rotates cleanly around center)
        r = 4.7 * s
        arc_r = QRectF(cx - r, cy - r, r * 2, r * 2)
        p.drawArc(arc_r, 32 * 16, 128 * 16)
        p.drawArc(arc_r, 212 * 16, 128 * 16)
        r1 = math.radians(32)
        e1x, e1y = cx + r * math.cos(r1), cy - r * math.sin(r1)
        c1 = QPainterPath()
        c1.moveTo(QPointF(e1x - 0.2 * s, e1y - 2.9 * s))
        c1.lineTo(QPointF(e1x, e1y))
        c1.lineTo(QPointF(e1x - 2.9 * s, e1y - 0.2 * s))
        p.drawPath(c1)
        r2 = math.radians(212)
        e2x, e2y = cx + r * math.cos(r2), cy - r * math.sin(r2)
        c2 = QPainterPath()
        c2.moveTo(QPointF(e2x + 0.2 * s, e2y + 2.9 * s))
        c2.lineTo(QPointF(e2x, e2y))
        c2.lineTo(QPointF(e2x + 2.9 * s, e2y + 0.2 * s))
        p.drawPath(c2)
    elif kind == "settings":
        for y, xoff in ((-4.2, -2.0), (0.0, 2.1), (4.2, -1.2)):
            p.drawLine(pt(-5.2, y), pt(xoff - 1.5, y))
            p.drawLine(pt(xoff + 1.5, y), pt(5.2, y))
            p.drawEllipse(pt(xoff, y), 1.45 * s, 1.45 * s)
    elif kind == "close":
        p.drawLine(pt(-3.6, -3.6), pt(3.6, 3.6))
        p.drawLine(pt(3.6, -3.6), pt(-3.6, 3.6))
    elif kind == "chevron_down":
        path = QPainterPath()
        path.moveTo(pt(-3.5, -1.6))
        path.lineTo(pt(0, 2.0))
        path.lineTo(pt(3.5, -1.6))
        p.drawPath(path)
    elif kind == "chevron_right":
        path = QPainterPath()
        path.moveTo(pt(-1.6, -3.5))
        path.lineTo(pt(2.0, 0))
        path.lineTo(pt(-1.6, 3.5))
        p.drawPath(path)
    elif kind == "gemini":
        path = QPainterPath()
        path.moveTo(pt(0, -5.2))
        path.quadTo(pt(0.7, -0.7), pt(5.2, 0))
        path.quadTo(pt(0.7, 0.7), pt(0, 5.2))
        path.quadTo(pt(-0.7, 0.7), pt(-5.2, 0))
        path.quadTo(pt(-0.7, -0.7), pt(0, -5.2))
        p.drawPath(path)
    elif kind == "gemini_app":
        p.drawRoundedRect(QRectF(cx - 5.2 * s, cy - 4.5 * s, 10.4 * s, 8.2 * s), 2.8 * s, 2.8 * s)
        tail = QPainterPath()
        tail.moveTo(pt(-2.2, 3.7))
        tail.lineTo(pt(-3.8, 5.7))
        tail.lineTo(pt(0.4, 3.7))
        p.drawPath(tail)
        star = QPainterPath()
        star.moveTo(pt(0, -2.6))
        star.quadTo(pt(0.35, -0.75), pt(2.2, -0.4))
        star.quadTo(pt(0.35, -0.05), pt(0, 1.8))
        star.quadTo(pt(-0.35, -0.05), pt(-2.2, -0.4))
        star.quadTo(pt(-0.35, -0.75), pt(0, -2.6))
        p.drawPath(star)
    elif kind == "custom":
        p.drawEllipse(pt(0, 0), 4.5 * s, 4.5 * s)
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(pt(0, 0), 1.4 * s, 1.4 * s)
    elif kind in ("terminal", "codex"):
        path = QPainterPath()
        path.moveTo(pt(-4.2, -3.2))
        path.lineTo(pt(-0.8, 0))
        path.lineTo(pt(-4.2, 3.2))
        p.drawPath(path)
        p.drawLine(pt(0.6, 3.2), pt(4.6, 3.2))
    elif kind == "external":
        p.drawLine(pt(-3.5, 3.5), pt(3.5, -3.5))
        p.drawLine(pt(-0.5, -3.5), pt(3.5, -3.5))
        p.drawLine(pt(3.5, -3.5), pt(3.5, 0.5))
    elif kind == "folder":
        path = QPainterPath()
        path.moveTo(pt(-5.2, -3.4))
        path.lineTo(pt(-1.4, -3.4))
        path.lineTo(pt(-0.2, -1.8))
        path.lineTo(pt(5.2, -1.8))
        path.lineTo(pt(5.2, 4.0))
        path.lineTo(pt(-5.2, 4.0))
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "alert":
        p.drawEllipse(pt(0, 0), 5.0 * s, 5.0 * s)
        p.drawLine(pt(0, -2.5), pt(0, 0.7))
        p.drawPoint(pt(0, 2.9))
    p.restore()


_TASKBAR_THEME_CACHE: tuple[float, bool] = (0.0, True)


def _is_light_taskbar() -> bool:
    global _TASKBAR_THEME_CACHE
    if os.name != "nt":
        return True
    now_ts = time.monotonic()
    cached_ts, cached_val = _TASKBAR_THEME_CACHE
    if now_ts - cached_ts < 5.0:
        return cached_val
    val_bool = cached_val
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            val, _ = winreg.QueryValueEx(k, "SystemUsesLightTheme")
            val_bool = bool(val)
    except Exception:
        val_bool = True
    _TASKBAR_THEME_CACHE = (now_ts, val_bool)
    return val_bool


def make_tray_icon(percent: Optional[float], status: str = "ok", is_app: bool = False, is_codex: bool = False) -> QIcon:
    """Transparent-background quota ring + centered numeral (auto-contrasts light/dark taskbar)."""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    light_bar = _is_light_taskbar()
    ring_rect = QRectF(5, 5, size - 10, size - 10)
    track_col = QColor(15, 23, 42, 56) if light_bar else QColor(255, 255, 255, 68)
    track_pen = QPen(track_col, 7.0)
    track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(track_pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(ring_rect)

    fg_default = COL_TEXT_PRIMARY if light_bar else QColor("#F8FAFC")
    if percent is not None:
        arc_pen = QPen(quota_accent(percent, status, is_app, is_codex), 7.0)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        span = int(-round((max(0.0, min(100.0, percent)) / 100.0) * 360 * 16))
        if abs(span) > 0:
            p.drawArc(ring_rect, 90 * 16, span)
        label = "100" if percent >= 99.5 else f"{int(round(percent))}"
        font_px = 20 if len(label) == 3 else 27
        text_color = COL_CRIMSON if percent < 20 else fg_default
    else:
        label = "--"
        font_px = 24
        text_color = QColor("#535D6B") if light_bar else QColor("#CBD5E1")

    font = make_num_font(font_px)
    p.setFont(font)
    p.setPen(text_color)
    p.drawText(QRect(0, 1, size, size), Qt.AlignmentFlag.AlignCenter, label)

    if status in ("error", "not_signed_in"):
        p.setPen(QPen(QColor("#FFFFFF") if light_bar else QColor("#1E2229"), 2))
        p.setBrush(COL_CRIMSON)
        p.drawEllipse(QRectF(size - 15, 2, 12, 12))

    p.end()
    return QIcon(pm)


MAX_ANIMATION_HZ = 240.0


def target_refresh_hz() -> float:
    """Detect the highest attached monitor refresh rate, capped at 240Hz."""
    hz = 60.0
    try:
        screens = QGuiApplication.screens()
        if screens:
            hz = max((float(s.refreshRate()) for s in screens if s.refreshRate() and s.refreshRate() > 0), default=60.0)
        else:
            primary = QGuiApplication.primaryScreen()
            if primary and primary.refreshRate() > 0:
                hz = float(primary.refreshRate())
    except Exception:
        hz = 60.0
    return max(60.0, min(MAX_ANIMATION_HZ, hz))


def frame_interval_ms() -> int:
    return max(4, int(round(1000.0 / target_refresh_hz())))


class _HighResTimerScope:
    """Refcounted 1ms Windows multimedia timer resolution ONLY while animations are running."""

    def __init__(self) -> None:
        self._count = 0
        atexit.register(self.release_all)

    def acquire(self) -> None:
        if os.name != "nt":
            return
        if self._count == 0:
            try:
                ctypes.windll.winmm.timeBeginPeriod(1)
            except Exception:
                return
        self._count += 1

    def release(self) -> None:
        if os.name != "nt" or self._count <= 0:
            return
        self._count -= 1
        if self._count == 0:
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass

    def release_all(self) -> None:
        if os.name != "nt" or self._count <= 0:
            return
        self._count = 0
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass


_WIN_TIMER_SCOPE = _HighResTimerScope()


class _FrameClock(QObject):
    """Single shared high-refresh (up to 240Hz) frame clock for all animations."""

    def __init__(self) -> None:
        super().__init__()
        self._anims: list["HighRefreshAnimation"] = []
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    def add(self, anim: "HighRefreshAnimation") -> None:
        if anim not in self._anims:
            self._anims.append(anim)
        if not self._timer.isActive():
            _WIN_TIMER_SCOPE.acquire()
            self._timer.start(frame_interval_ms())

    def remove(self, anim: "HighRefreshAnimation") -> None:
        try:
            self._anims.remove(anim)
        except ValueError:
            pass
        if not self._anims and self._timer.isActive():
            self._timer.stop()
            _WIN_TIMER_SCOPE.release()

    def _tick(self) -> None:
        if not self._anims:
            self._timer.stop()
            _WIN_TIMER_SCOPE.release()
            return
        now = time.perf_counter()
        for anim in list(self._anims):
            if not _qt_is_valid(anim):
                self.remove(anim)
                continue
            if anim._running:
                try:
                    anim._advance(now)
                except RuntimeError:
                    anim._running = False
                    self.remove(anim)
        if not self._anims and self._timer.isActive():
            self._timer.stop()
            _WIN_TIMER_SCOPE.release()


_FRAME_CLOCK: Optional[_FrameClock] = None


def _get_frame_clock() -> _FrameClock:
    global _FRAME_CLOCK
    if _FRAME_CLOCK is None:
        _FRAME_CLOCK = _FrameClock()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(_WIN_TIMER_SCOPE.release_all)
    return _FRAME_CLOCK


class HighRefreshAnimation(QObject):
    """Drop-in QVariantAnimation replacement driven by a shared up-to-240Hz PreciseTimer clock."""

    valueChanged = Signal(object)
    finished = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._duration_ms = 200
        self._start_val = 0.0
        self._end_val = 1.0
        self._easing = QEasingCurve(QEasingCurve.Type.OutCubic)
        self._running = False
        self._start_t = 0.0
        self.destroyed.connect(self._on_destroyed)

    def _on_destroyed(self) -> None:
        self._running = False
        if _FRAME_CLOCK is not None:
            _FRAME_CLOCK.remove(self)

    def setDuration(self, ms: int) -> None:  # noqa: N802
        self._duration_ms = max(0, int(ms))

    def setStartValue(self, val: float) -> None:  # noqa: N802
        self._start_val = float(val)

    def setEndValue(self, val: float) -> None:  # noqa: N802
        self._end_val = float(val)

    def setEasingCurve(self, curve) -> None:  # noqa: N802
        self._easing = curve if isinstance(curve, QEasingCurve) else QEasingCurve(curve)

    def isRunning(self) -> bool:  # noqa: N802
        return self._running

    def start(self) -> None:
        if self._duration_ms <= 0:
            self._running = False
            _get_frame_clock().remove(self)
            self.valueChanged.emit(self._end_val)
            self.finished.emit()
            return
        self._start_t = time.perf_counter()
        self._running = True
        _get_frame_clock().add(self)

    def stop(self) -> None:
        if self._running:
            self._running = False
            if _FRAME_CLOCK is not None:
                _FRAME_CLOCK.remove(self)

    def _advance(self, now: float) -> None:
        if not self._running:
            return
        dur_s = max(1e-6, self._duration_ms / 1000.0)
        progress = min(1.0, max(0.0, (now - self._start_t) / dur_s))
        eased = self._easing.valueForProgress(progress)
        val = self._start_val + (self._end_val - self._start_val) * eased
        self.valueChanged.emit(val)
        if progress >= 1.0 and self._running:
            self._running = False
            if _FRAME_CLOCK is not None:
                _FRAME_CLOCK.remove(self)
            self.finished.emit()


def new_animation(owner, slot: str) -> HighRefreshAnimation:
    """Keep at most one live 240Hz-capable animation per property, including interrupted runs."""
    existing = getattr(owner, slot, None)
    if existing is not None:
        existing.stop()
        existing.deleteLater()
    anim = HighRefreshAnimation(owner)
    setattr(owner, slot, anim)

    def release():
        if getattr(owner, slot, None) is anim:
            setattr(owner, slot, None)
        anim.deleteLater()

    anim.finished.connect(release)
    return anim


def _animate_float(owner, target_attr: str, start: float, end: float, duration: int = 200, curve=QEasingCurve.Type.OutCubic, on_change=None) -> HighRefreshAnimation:
    anim = new_animation(owner, f"_{target_attr}_anim")
    anim.setDuration(duration)
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.setEasingCurve(curve)

    def _step(val) -> None:
        setattr(owner, target_attr, float(val))
        if on_change is not None:
            on_change(float(val))
        owner.update()

    anim.valueChanged.connect(_step)
    anim.start()
    return anim


class HoverHighlight:
    """One interruptible highlight per group, independent of the selected item."""

    def __init__(self, owner: QWidget) -> None:
        self.owner = owner
        self.rect = QRectF()
        self.alpha = 0.0
        self.target = QRectF()

    def move_to(self, rect: Optional[QRectF]) -> None:
        target = QRectF(rect) if rect else QRectF()
        if self.target == target:
            return
        self.target = target
        entering = not target.isEmpty()
        if entering and self.alpha < 0.01:
            self.rect = target.adjusted(3, 1, -3, -1)
        start, opacity = self.rect, self.alpha
        end = target if entering else start.adjusted(3, 1, -3, -1)
        anim = new_animation(self.owner, "_highlight_anim")
        anim.setDuration(165 if entering else 185)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic if entering else QEasingCurve.Type.InOutQuad)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)

        def step(t):
            self.rect = QRectF(start.topLeft() * (1 - t) + end.topLeft() * t,
                               start.bottomRight() * (1 - t) + end.bottomRight() * t)
            self.alpha = opacity + (float(entering) - opacity) * t
            self.owner.update()

        anim.valueChanged.connect(step)
        anim.start()

    def paint(self, p: QPainter, radius: float, fill: QColor = GLASS_BTN_FILL,
              edge: QColor = GLASS_BTN_SPEC) -> None:
        if self.alpha < 0.001:
            return
        p.save()
        p.setOpacity(p.opacity() * self.alpha)
        p.setBrush(fill)
        p.setPen(QPen(edge, 1.0))
        p.drawRoundedRect(self.rect, radius, radius)
        p.restore()


class HoverSurface(QFrame):
    """Draw behind child rows so moving the highlight never changes hit areas."""

    def __init__(self, settings=False):
        super().__init__()
        self._settings = settings
        self.highlight = HoverHighlight(self)
        self._active_row = None

    def watch_row(self, row):
        row.installEventFilter(self)

    def clear_hover(self):
        self._active_row = None
        self.highlight.move_to(None)

    def leaveEvent(self, event):
        self.clear_hover()
        super().leaveEvent(event)

    def eventFilter(self, row, event):
        kind = event.type()
        if kind == QEvent.Type.Enter or (kind in (QEvent.Type.Resize, QEvent.Type.Move)
                                         and row is self._active_row):
            if row.isEnabled():
                self._active_row = row
                inset = 5 if self._settings else 1
                self.highlight.move_to(QRectF(row.geometry()).adjusted(inset, 1, -inset, -1))
        elif row is self._active_row and kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.EnabledChange):
            self.clear_hover()
        return super().eventFilter(row, event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._settings:
            self.highlight.paint(p, 9, QColor(84, 114, 151, 22), QColor(84, 114, 151, 20))
        else:
            self.highlight.paint(p, 12, QColor(255, 255, 255, 120), QColor(255, 255, 255, 200))
        p.end()


class VectorIconButton(QPushButton):
    def __init__(self, icon_kind: str, tooltip: str, size: int = 24, parent: Optional[QWidget] = None) -> None:
        super().__init__("", parent)
        self._icon_kind = icon_kind
        self._hover_t = 0.0
        self._press_t = 0.0
        self._rotation = 0.0
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setFlat(True)

    def set_rotation(self, deg: float) -> None:
        self._rotation = deg
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 180)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_press_t", self._press_t, 1.0, 70)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_press_t", self._press_t, 0.0, 130)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hover_t > 0.01:
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            # Subtle translucent glass tint — never flat opaque white!
            p.setBrush(QColor(255, 255, 255, int(round(155 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(130 * self._hover_t))), 1.0))
            p.drawRoundedRect(r, 7, 7)

        color = lerp_color(QColor("#535D6B"), COL_TEXT_PRIMARY, self._hover_t)
        scale = 1.0 + 0.10 * self._hover_t - 0.15 * self._press_t
        c = QRectF(self.rect()).center()
        p.translate(c)
        if self._rotation:
            p.rotate(self._rotation)
        p.scale(scale, scale)
        p.translate(-c)

        pad = 4.5
        draw_vector_icon(p, self._icon_kind, QRectF(pad, pad, self.width() - pad * 2, self.height() - pad * 2), color, 1.45)
        draw_keyboard_focus(self, p, radius=7.0)
        p.end()


class ObsidianTooltip(QWidget):
    """One input-transparent bubble follows the current target, even across gaps."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._anchor = None
        self._title = self._detail = ""
        self._previous = None
        self._alpha_t = 0.0
        self._mix = 1.0
        self._slide_dir = 1
        self._exiting = False
        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.timeout.connect(self._fade_out)
        self._motion = HighRefreshAnimation(self)
        self._motion.setStartValue(0.0)
        self._motion.setEndValue(1.0)
        self._motion.valueChanged.connect(self._step)
        self._motion.finished.connect(self._done)

    def bind(self, widget: QWidget) -> None:
        """Use the control's existing tooltip text, including live status updates."""
        widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind == QEvent.Type.ToolTip:
            return True
        if kind in (QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
            if widget is self._anchor:
                self.hide()
        elif kind == QEvent.Type.Leave:
            self.hide_smooth(widget)
        elif kind in (QEvent.Type.Enter, QEvent.Type.ToolTipChange) or (
                kind == QEvent.Type.MouseMove and isinstance(widget, SectionActionHeader)):
            if kind != QEvent.Type.ToolTipChange and isinstance(widget, SectionActionHeader):
                if not widget._compute_action_rect().contains(event.position()):
                    if not self._leave_timer.isActive() and not self._exiting:
                        self.hide_smooth(widget)
                    return False
            title, _, detail = widget.toolTip().partition("\n")
            if not title:
                self.hide_smooth(widget)
            elif kind == QEvent.Type.ToolTipChange:
                self.refresh_for(widget, title, detail)
            elif widget.isVisible() and not QGuiApplication.mouseButtons():
                self.show_near(widget, title, detail)
        return super().eventFilter(widget, event)

    def _target_rect(self, anchor: QWidget) -> QRect:
        origin = anchor.mapToGlobal(anchor.rect().center())
        screen = QGuiApplication.screenAt(origin) or anchor.screen()
        avail = screen.availableGeometry().adjusted(5, 5, -5, -5)
        card = anchor.window().geometry().adjusted(SHADOW_PAD, 0, -SHADOW_PAD, 0)
        left_room = card.left() - avail.left() - 10
        right_room = avail.right() - card.right() - 10
        # Keep the same side across rows, even when the detail length changes.
        self._slide_dir = 1 if right_room >= left_room else -1
        lines = self._detail.splitlines()
        fm = QFontMetrics(make_ui_font(12))
        width = max(238 if lines else 72, QFontMetrics(make_ui_font(13)).horizontalAdvance(self._title) + 30,
                    max((fm.horizontalAdvance(line) for line in lines), default=0) + 30)
        width = min(width, max(1, left_room, right_room))
        height = 36 + 22 * len(lines)
        x = card.right() + 10 if self._slide_dir == 1 else card.left() - width - 10
        y = max(avail.top(), min(origin.y() - height // 2, avail.bottom() - height + 1))
        return QRect(x, y, width, height)

    def _animate(self, target: QRect, exiting: bool, duration: int) -> None:
        self._motion.stop()
        self._exiting = exiting
        self._start_rect, self._end_rect = self.geometry(), target
        self._start_alpha = self._alpha_t
        self._motion.setDuration(duration)
        self._motion.setEasingCurve(QEasingCurve.Type.InQuad if exiting else QEasingCurve.Type.OutCubic)
        self._motion.start()

    def _step(self, t: float) -> None:
        a, b = self._start_rect, self._end_rect
        self.setGeometry(round(a.x() + (b.x() - a.x()) * t), round(a.y() + (b.y() - a.y()) * t),
                         round(a.width() + (b.width() - a.width()) * t),
                         round(a.height() + (b.height() - a.height()) * t))
        self._alpha_t = self._start_alpha + ((0 if self._exiting else 1) - self._start_alpha) * t
        if self._previous:
            self._mix = t
        self.update()

    def _done(self) -> None:
        self._previous = None
        self._mix = 1.0
        if self._exiting:
            self.hide()

    def show_near(self, anchor_widget: QWidget, title: str, detail: str) -> None:
        self._leave_timer.stop()
        visible = self.isVisible()
        same = visible and self._anchor is anchor_widget
        if same and not self._exiting and (title, detail) == (self._title, self._detail):
            return
        if visible and not same:
            if not self._previous or self._mix >= 0.5:
                self._previous = (self._title, self._detail)
            self._mix = 0.0
        self._anchor = anchor_widget
        self._title, self._detail = title, detail
        target = self._target_rect(anchor_widget)
        if not visible:
            self._alpha_t = 0.0
            self.setGeometry(target.translated(-self._slide_dir * 8, 0))
            self.show()
            disable_dwm_frame_and_corners(self)
        elif same and not self._exiting and target == self._end_rect:
            # Countdown or quota update. Keep any running transition intact.
            self.update()
            return
        self._animate(target, False, 165 if visible else 185)

    def hide_smooth(self, anchor: Optional[QWidget] = None) -> None:
        if self.isVisible() and (anchor is None or anchor is self._anchor):
            self._leave_timer.start(65)

    def _fade_out(self) -> None:
        self._previous = None
        self._mix = 1.0
        self._animate(self.geometry().translated(-self._slide_dir * 7, 0), True, 145)

    def hideEvent(self, event) -> None:
        self._leave_timer.stop()
        self._motion.stop()
        self._anchor = self._previous = None
        self._exiting = False
        self._alpha_t = 0.0
        self._mix = 1.0
        super().hideEvent(event)

    def refresh_for(self, anchor: QWidget, title: str, detail: str) -> None:
        if self._anchor is anchor and self.isVisible() and not self._exiting and not self._leave_timer.isActive():
            self.show_near(anchor, title, detail)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(self._alpha_t)
        p.setBrush(QColor("#1E2229"))
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

        def text_pair(title: str, detail: str, opacity: float, dy: int) -> None:
            p.setOpacity(self._alpha_t * opacity)
            for i, label in enumerate([title, *detail.splitlines()]):
                y = 7 + i * 22
                size, color = (12, "#C0CAD8") if i else (13, "#FFFFFF")
                font = make_ui_font(size)
                p.setFont(font)
                p.setPen(QColor(color))
                rect = QRect(14, y + dy, self.width() - 28, 21)
                text = QFontMetrics(font).elidedText(label, Qt.TextElideMode.ElideRight, rect.width())
                p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

        if self._previous:
            text_pair(*self._previous, max(0.0, 1 - self._mix * 2), -round(5 * self._mix))
        text_pair(self._title, self._detail, max(0.0, (self._mix - 0.35) / 0.65), round(5 * (1 - self._mix)))
        p.end()


def draw_odometer_number(
    p: QPainter,
    rect: QRectF,
    from_val: float,
    to_val: float,
    roll_t: float,
    rolling: bool,
    font: QFont,
    color: QColor,
    decimal_mode: bool = False,
) -> None:
    """Clean odometer roll — supports integer mode ('86') and 0.1% precision ('85.6').
    ONLY renders two moving values while actively transitioning."""
    p.save()
    p.setFont(font)
    p.setPen(color)
    p.setClipRect(rect)

    to_txt = format_percent_text(to_val, decimal_mode)
    from_txt = format_percent_text(from_val, decimal_mode)
    if not rolling or from_txt == to_txt or roll_t >= 0.995:
        p.drawText(rect.toRect(), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, to_txt)
        p.restore()
        return

    t = max(0.0, min(1.0, roll_t))
    h = rect.height()
    direction = 1.0 if to_val < from_val else -1.0
    offset = int(round(t * h * 0.92 * direction))

    p.setOpacity(1.0 - t)
    p.drawText(rect.toRect().translated(0, offset), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, from_txt)
    p.setOpacity(t)
    p.drawText(rect.toRect().translated(0, offset - int(round(h * 0.92 * direction))), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, to_txt)
    p.restore()


class RingQuotaRow(QWidget):
    """Animated circular progress ring + frosted glass hover pill + true change-only odometer roll."""

    def __init__(
        self,
        bucket: QuotaBucket,
        icon_kind: str,
        status: str,
        title: str,
        is_app: bool = False,
        show_reset: bool = True,
        decimal_mode: bool = False,
        start_fraction: Optional[float] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._bucket = bucket
        self._icon_kind = icon_kind
        self._status = status
        self._is_app = is_app
        self._show_reset = show_reset
        self._decimal_mode = decimal_mode
        self._title = title
        self._subtitle = self._reset_label()
        self._hover_t = 0.0

        target_frac = bucket.remaining_fraction
        target_val = round(bucket.percent, 1) if decimal_mode else float(int(round(bucket.percent)))
        init_frac = target_frac if start_fraction is None else start_fraction
        init_pct = max(0.0, min(100.0, init_frac * 100.0))
        init_val = round(init_pct, 1) if decimal_mode else float(int(round(init_pct)))

        self._display_frac = init_frac
        self._roll_from = init_val
        self._roll_to = target_val
        self._roll_t = 1.0
        self._rolling = False

        self.setFixedHeight(50 if show_reset else 42)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        if abs(target_frac - init_frac) > 0.002:
            _animate_float(self, "_display_frac", init_frac, target_frac, 460, QEasingCurve.Type.OutCubic)
        if format_percent_text(init_val, decimal_mode) != format_percent_text(target_val, decimal_mode):
            self._start_roll(init_val, target_val)

    def _start_roll(self, from_val: float, to_val: float) -> None:
        self._roll_from = from_val
        self._roll_to = to_val
        self._roll_t = 0.0
        self._rolling = True
        anim = _animate_float(self, "_roll_t", 0.0, 1.0, 380, QEasingCurve.Type.OutCubic)

        def _finish() -> None:
            self._rolling = False
            self._roll_from = self._roll_to
            self._roll_t = 1.0
            self.update()

        anim.finished.connect(_finish)

    def set_bucket(self, bucket: QuotaBucket, status: str, show_reset: bool, decimal_mode: Optional[bool] = None) -> None:
        if decimal_mode is not None:
            self._decimal_mode = decimal_mode
        old_frac = self._display_frac
        old_val = self._roll_to
        new_val = round(bucket.percent, 1) if self._decimal_mode else float(int(round(bucket.percent)))

        self._bucket = bucket
        self._status = status
        self._show_reset = show_reset
        self._subtitle = self._reset_label()
        self.setFixedHeight(50 if show_reset else 42)

        if abs(bucket.remaining_fraction - old_frac) > 0.002:
            _animate_float(self, "_display_frac", old_frac, bucket.remaining_fraction, 460, QEasingCurve.Type.OutCubic)
        if format_percent_text(old_val, self._decimal_mode) != format_percent_text(new_val, self._decimal_mode):
            self._start_roll(old_val, new_val)
        else:
            self.update()

    def _reset_label(self, now=None) -> str:
        if self._status != "ok":
            return "上次采集 · 数据较旧" if self._is_app else "刷新失败 · 上次数据"
        return compact_subtitle(self._bucket, now) if self._show_reset else ""

    def update_countdown(self, now: datetime) -> None:
        if self._show_reset:
            self._subtitle = self._reset_label(now)
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 150, QEasingCurve.Type.OutCubic)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 210, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        ly = -round(self._hover_t)
        ring_sz = 32
        ry = round((self.height() - ring_sz) / 2.0 + ly)
        ring_rect = QRectF(8.5, ry + 0.5, ring_sz, ring_sz)
        p.save()
        p.translate(ring_rect.center())
        scale = 1 + 0.07 * self._hover_t
        p.scale(scale, scale)
        p.translate(-ring_rect.center())
        track_pen = QPen(COL_RING_TRACK, 2.6)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(ring_rect)

        accent = quota_accent(self._bucket.percent, self._status, self._is_app, self._icon_kind == "codex")
        if self._display_frac > 0.004:
            arc_pen = QPen(accent, 2.6)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.drawArc(ring_rect, 90 * 16, int(-round(self._display_frac * 360 * 16)))

        ic_color = lerp_color(QColor("#2D333C"), QColor("#111418"), self._hover_t)
        draw_vector_icon(p, self._icon_kind, QRectF(17, ry + 9, 15, 15), ic_color, 1.35)
        p.restore()

        # Clean Quay hierarchy inside compact 268px card: 13px title, 11px subtitle, 20px numeral, 12px unit
        text_x = 50
        num_area_w = 78 if self._decimal_mode else 58
        text_w = max(24, self.width() - text_x - num_area_w)

        t_font = make_ui_font(13)
        p.setFont(t_font)
        p.setPen(COL_TEXT_PRIMARY)
        title_elided = QFontMetrics(t_font).elidedText(self._title, Qt.TextElideMode.ElideRight, text_w)

        if self._show_reset and self._subtitle:
            p.drawText(QRect(text_x, 6 + ly, text_w, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_elided)
            s_font = make_ui_font(11)
            p.setFont(s_font)
            p.setPen(QColor("#6E7785"))
            sub_elided = QFontMetrics(s_font).elidedText(self._subtitle, Qt.TextElideMode.ElideRight, text_w)
            p.drawText(QRect(text_x, 26 + ly, text_w, 17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_elided)
        else:
            p.drawText(QRect(text_x, ly, text_w, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_elided)

        n_font = make_num_font(20)
        u_font = make_num_font(12)

        p.setFont(u_font)
        p.setPen(QColor("#828C9B"))
        p.drawText(QRect(self.width() - 20, 2 + ly, 13, self.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "%")

        num_color = COL_CRIMSON if self._bucket.percent < 20.0 else QColor("#1F242B")
        num_w = 56 if self._decimal_mode else 40
        ny = round((self.height() - 28) / 2.0) + ly
        draw_odometer_number(
            p,
            QRectF(self.width() - 22 - num_w, ny, num_w, 28),
            self._roll_from,
            self._roll_to,
            self._roll_t,
            self._rolling,
            n_font,
            num_color,
            decimal_mode=self._decimal_mode,
        )
        p.end()


class UtilityRow(QWidget):
    clicked = Signal()

    def __init__(
        self,
        icon_kind: str,
        label: str,
        value: str,
        tooltip: str = "",
        clickable: bool = False,
        accent_color: Optional[QColor] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._icon_kind = icon_kind
        self._label = label
        self._value = value
        self._clickable = clickable
        self._accent = accent_color or (COL_CORAL if clickable else COL_TEXT_SECONDARY)
        self._hover_t = 0.0
        self.setFixedHeight(31)
        if tooltip:
            self.setToolTip(tooltip)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 190)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.translate(1.5 * self._hover_t, 0)
        draw_vector_icon(p, self._icon_kind, QRectF(7, 8, 15, 15), lerp_color(QColor("#4E5866"), QColor("#1A1D21"), self._hover_t), 1.4)

        l_font = make_ui_font(12)
        p.setFont(l_font)
        p.setPen(QColor("#1F242B"))
        p.drawText(QRect(28, 0, self.width() - 102, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label)

        v_font = make_num_font(12) if self._value.startswith("v") else make_ui_font(12)
        p.setFont(v_font)
        p.setPen(self._accent)
        p.drawText(QRect(self.width() - 88, 0, 78, self.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._value)
        p.end()


class CrispTextLabel(QWidget):
    def __init__(
        self,
        text: str,
        pixel_size: int = 12,
        color: str = "#848D9A",
        height: int = 22,
        left_pad: int = 8,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._pixel_size = int(pixel_size)
        self._color = QColor(color)
        self._left_pad = int(left_pad)
        self.setFixedHeight(height)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        f = make_ui_font(self._pixel_size)
        p.setFont(f)
        p.setPen(self._color)
        p.drawText(
            QRect(self._left_pad, 0, self.width() - self._left_pad, self.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._text,
        )
        p.end()


class SectionActionHeader(QWidget):
    """Section caption with an inline frosted-glass clickable action pill (e.g. 'Gemini App' + '刷新用量页 ↗')."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        action_text: str,
        tooltip: str = "",
        accent: QColor = COL_APP_BLUE,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._action_text = action_text
        self._accent = accent
        self._hover_t = 0.0
        self._hovered = False
        self._action_rect = QRectF()
        self.setFixedHeight(24)
        self.setMouseTracking(True)
        if tooltip:
            self.setToolTip(tooltip)

    def _compute_action_rect(self) -> QRectF:
        af = make_ui_font(11)
        tw = QFontMetrics(af).horizontalAdvance(self._action_text)
        w = tw + 24
        return QRectF(self.width() - w - 2, 2, w, self.height() - 4)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        ar = self._compute_action_rect()
        over = ar.contains(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
        if over != self._hovered:
            self._hovered = over
            _animate_float(self, "_hover_t", self._hover_t, 1.0 if over else 0.0, 130 if over else 170)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if self._hovered or self._hover_t > 0.01:
            self._hovered = False
            _animate_float(self, "_hover_t", self._hover_t, 0.0, 170)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._compute_action_rect().contains(event.position()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        tf = make_ui_font(12)
        p.setFont(tf)
        p.setPen(QColor("#7D8796"))
        p.drawText(QRect(9, 0, self.width() - 120, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)

        ar = self._compute_action_rect()
        self._action_rect = ar
        if self._hover_t > 0.01:
            p.setBrush(QColor(255, 255, 255, int(round(78 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(145 * self._hover_t))), 1.0))
            p.drawRoundedRect(ar, 7, 7)

        af = make_ui_font(11)
        p.setFont(af)
        fg = lerp_color(self._accent, QColor("#4A5462"), self._hover_t)
        p.setPen(fg)
        p.drawText(ar.adjusted(6, 0, -15, 0).toRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._action_text)
        draw_vector_icon(p, "external", QRectF(ar.right() - 14, ar.center().y() - 5, 10, 10), fg, 1.35)
        p.end()


class RailItemWidget(QWidget):
    clicked = Signal()

    def __init__(
        self,
        tooltip_mgr: ObsidianTooltip,
        tip_title: str,
        tip_detail: str,
        bucket: Optional[QuotaBucket] = None,
        icon_kind: str = "gemini",
        status: str = "ok",
        is_app: bool = False,
        clickable: bool = False,
        start_fraction: float = 0.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._tooltip_mgr = tooltip_mgr
        self._tip_title = tip_title
        self._tip_detail = tip_detail
        self.detail_formatter = None
        self._bucket = bucket
        self._icon_kind = icon_kind
        self._status = status
        self._is_app = is_app
        self._clickable = clickable
        self._hover_t = 0.0
        self._press_global: Optional[QPoint] = None
        self._display_frac = start_fraction if bucket is not None else 0.0
        self.setFixedSize(40, 38)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        if bucket is not None:
            if abs(bucket.remaining_fraction - self._display_frac) > 0.002:
                _animate_float(self, "_display_frac", self._display_frac, bucket.remaining_fraction, 460, QEasingCurve.Type.OutCubic)
            else:
                self._display_frac = bucket.remaining_fraction

    def set_bucket(self, bucket: QuotaBucket, tip_title: str, tip_detail: str, status: str) -> None:
        old_frac = self._display_frac
        self._bucket = bucket
        self._tip_title = tip_title
        self._status = status
        self.update_tip_detail(tip_detail)
        if abs(bucket.remaining_fraction - old_frac) > 0.002:
            _animate_float(self, "_display_frac", old_frac, bucket.remaining_fraction, 460, QEasingCurve.Type.OutCubic)
        else:
            self._display_frac = bucket.remaining_fraction
            self.update()

    def update_tip_detail(self, tip_detail: str) -> None:
        self._tip_detail = tip_detail
        self._tooltip_mgr.refresh_for(self, self._tip_title, self._tip_detail)

    def update_countdown(self, now: datetime) -> None:
        if self._bucket and self.detail_formatter:
            self.update_tip_detail(self.detail_formatter(self._bucket, now))

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        self._tooltip_mgr.show_near(self, self._tip_title, self._tip_detail)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 180)
        self._tooltip_mgr.hide_smooth(self)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        press = self._press_global
        self._press_global = None
        was_click = (
            self._clickable
            and event.button() == Qt.MouseButton.LeftButton
            and press is not None
            and (event.globalPosition().toPoint() - press).manhattanLength() <= 6
            and self.rect().contains(event.position().toPoint())
        )
        super().mouseReleaseEvent(event)
        if was_click:
            self._tooltip_mgr.hide_smooth(self)
            self.clicked.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hover_t > 0.01:
            r = QRectF(2, 2 - self._hover_t * 0.7, self.width() - 4, self.height() - 4)
            p.setBrush(QColor(255, 255, 255, int(round(78 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(145 * self._hover_t))), 1.0))
            p.drawRoundedRect(r, 11, 11)

        dy = -self._hover_t
        p.translate(20, 19)
        scale = 1.0 + self._hover_t * 0.055
        p.scale(scale, scale)
        p.translate(-20, -19)
        if self._bucket is not None:
            ring_rect = QRectF(5, 4 + dy, 30, 30)
            track_pen = QPen(COL_RING_TRACK, 2.4)
            track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(track_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring_rect)

            accent = quota_accent(self._bucket.percent, self._status, self._is_app, self._icon_kind == "codex")
            if self._display_frac > 0.005:
                arc_pen = QPen(accent, 2.4)
                arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(arc_pen)
                p.drawArc(ring_rect, 90 * 16, int(-round(self._display_frac * 360 * 16)))

            draw_vector_icon(p, self._icon_kind, QRectF(13.5, 12.5 + dy, 13, 13), QColor("#2D333C"), 1.3)
            if self._status != "ok":
                p.setBrush(QColor("#E79626"))
                p.setPen(QPen(QColor("#FFFFFF"), 1.2))
                p.drawEllipse(QPointF(31, 8 + dy), 3.4, 3.4)
        else:
            draw_vector_icon(p, self._icon_kind, QRectF(12, 11 + dy, 16, 16), QColor("#3A4350"), 1.45)
        p.end()


class HairlineDivider(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(9)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setPen(QPen(COL_DIVIDER, 1))
        y = self.height() // 2
        p.drawLine(8, y, self.width() - 8, y)
        p.end()


def draw_keyboard_focus(widget: QWidget, painter: QPainter, radius: float = 8.5) -> None:
    if widget.property("_overlay_focus"):
        return
    if widget.hasFocus():
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        rect = QRectF(widget.rect()).adjusted(1.2, 1.2, -1.2, -1.2)
        painter.setPen(QPen(COL_FOCUS_GLOW, 2.8))
        painter.drawRoundedRect(rect, radius, radius)
        painter.setPen(QPen(COL_FOCUS_RING, 1.35))
        painter.drawRoundedRect(rect, radius, radius)
        painter.restore()


class FocusRingOverlay(QWidget):
    """Smooth gliding coral focus ring for keyboard Tab navigation (never flashes on mouse click)."""

    def __init__(self, host: QWidget, scroll_area: Optional[QScrollArea] = None) -> None:
        super().__init__(host)
        self._host = host
        self._scroll = scroll_area
        self._target: Optional[QWidget] = None
        self._radii: dict[QWidget, float] = {}
        self._rect = QRectF()
        self._target_rect = QRectF()
        self._radius = 9.0
        self._target_radius = 9.0
        self._alpha = 0.0
        self._anim: Optional[HighRefreshAnimation] = None
        self._active = False

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(host.rect())
        host.installEventFilter(self)
        if scroll_area is not None:
            scroll_area.verticalScrollBar().valueChanged.connect(self._sync_to_target)

    def watch(self, widget: QWidget, radius: float = 9.0) -> None:
        widget.setProperty("_overlay_focus", True)
        self._radii[widget] = radius
        widget.installEventFilter(self)

    def _in_scroll(self, widget: QWidget) -> bool:
        return self._scroll is not None and self._scroll.viewport().isAncestorOf(widget)

    def _widget_rect(self, widget: QWidget) -> QRectF:
        tl = widget.mapTo(self._host, QPoint(0, 0))
        return QRectF(tl.x(), tl.y(), widget.width(), widget.height()).adjusted(0.8, 0.8, -0.8, -0.8)

    def _sync_to_target(self) -> None:
        if not self._active or self._target is None or not self._target.isVisible():
            return
        r = self._widget_rect(self._target)
        self._rect = r
        self._target_rect = r
        self.update()

    def _animate_to(self, target_rect: QRectF, target_radius: float, target_alpha: float, duration: int) -> None:
        entering = target_alpha > 0.5
        if entering and self._alpha < 0.01:
            self._rect = target_rect.adjusted(3.0, 2.0, -3.0, -2.0)
            self._radius = target_radius
        start_rect = QRectF(self._rect)
        start_radius = self._radius
        start_alpha = self._alpha
        end_rect = target_rect if entering else start_rect.adjusted(2.0, 1.5, -2.0, -1.5)
        self._target_rect = target_rect
        self._target_radius = target_radius

        anim = new_animation(self, "_anim")
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic if entering else QEasingCurve.Type.InOutQuad)

        def _step(val: float) -> None:
            t = float(val)
            self._rect = QRectF(
                start_rect.x() + (end_rect.x() - start_rect.x()) * t,
                start_rect.y() + (end_rect.y() - start_rect.y()) * t,
                start_rect.width() + (end_rect.width() - start_rect.width()) * t,
                start_rect.height() + (end_rect.height() - start_rect.height()) * t,
            )
            self._radius = start_radius + (target_radius - start_radius) * t
            self._alpha = start_alpha + (target_alpha - start_alpha) * t
            self.update()

        anim.valueChanged.connect(_step)
        anim.start()

    def clear(self, immediate: bool = False) -> None:
        self._active = False
        self._target = None
        if immediate:
            if self._anim is not None:
                self._anim.stop()
            self._alpha = 0.0
            self.update()
            return
        if self._alpha > 0.01:
            self._animate_to(self._rect, self._radius, 0.0, 130)

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if obj is self._host:
            if kind == QEvent.Type.Resize:
                self.setGeometry(self._host.rect())
                self.raise_()
                self._sync_to_target()
            elif kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
                self.clear(immediate=True)
            return super().eventFilter(obj, event)

        if kind == QEvent.Type.FocusIn and obj in self._radii:
            reason = event.reason()
            if reason in (
                Qt.FocusReason.TabFocusReason,
                Qt.FocusReason.BacktabFocusReason,
                Qt.FocusReason.ShortcutFocusReason,
            ):
                if self._in_scroll(obj) and self._scroll is not None:
                    self._scroll.ensureWidgetVisible(obj, 12, 18)
                self._target = obj
                self._active = True
                self.raise_()
                self._animate_to(self._widget_rect(obj), self._radii[obj], 1.0, 185)
            else:
                self.clear()
        elif kind == QEvent.Type.FocusOut and obj is self._target:
            def _check_still_focused() -> None:
                cur = QApplication.focusWidget()
                if cur is None or cur not in self._radii:
                    self.clear()
            QTimer.singleShot(0, _check_still_focused)
        elif kind in (QEvent.Type.Move, QEvent.Type.Resize) and obj is self._target and self._active:
            self._sync_to_target()
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._alpha < 0.005 or self._rect.isEmpty():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._target is not None and self._in_scroll(self._target) and self._scroll is not None:
            vp = self._scroll.viewport()
            tl = vp.mapTo(self._host, QPoint(0, 0))
            p.setClipRect(QRectF(tl.x() - 2, tl.y() - 2, vp.width() + 4, vp.height() + 4))
        p.setOpacity(max(0.0, min(1.0, self._alpha)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(COL_FOCUS_GLOW, 3.0))
        p.drawRoundedRect(self._rect, self._radius, self._radius)
        p.setPen(QPen(COL_FOCUS_RING, 1.4))
        p.drawRoundedRect(self._rect, self._radius, self._radius)
        p.end()


class GlassLineEdit(QLineEdit):
    """Animate only the background, leaving text, caret and IME to Qt."""

    def __init__(self, text):
        super().__init__(text)
        self._hover_t = self._focus_t = 0.0

    def enterEvent(self, event):
        _animate_float(self, "_hover_t", self._hover_t, 1, 145)
        super().enterEvent(event)

    def leaveEvent(self, event):
        _animate_float(self, "_hover_t", self._hover_t, 0, 180)
        super().leaveEvent(event)

    def focusInEvent(self, event):
        _animate_float(self, "_focus_t", self._focus_t, 1, 150)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        _animate_float(self, "_focus_t", self._focus_t, 0, 175)
        super().focusOutEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = lerp_color(GLASS_BTN_EDGE, QColor(83, 110, 147, 145), self._hover_t)
        p.setPen(QPen(lerp_color(edge, GLASS_ACCENT_FILL, self._focus_t), 1.0))
        p.setBrush(QColor(255, 255, 255, round(98 + 90 * max(self._hover_t, self._focus_t))))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 9, 9)
        p.end()
        super().paintEvent(event)


class _KeyboardToggle(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover_t = 0.0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def enterEvent(self, event):
        if self.isEnabled():
            _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 180)
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange:
            _animate_float(self, "_hover_t", self._hover_t, float(self.isEnabled() and self.underMouse()), 150)
        super().changeEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Enter, Qt.Key.Key_Return):
            if not event.isAutoRepeat():
                self.setChecked(not self.isChecked())
            event.accept()
            return
        super().keyPressEvent(event)


class ToggleSwitch(_KeyboardToggle):
    """Smooth Quay / iOS style animated pill toggle switch."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos_t = 1.0 if self._checked else 0.0
        self.setFixedSize(36, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:  # noqa: N802
        return self._checked

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        val = bool(checked)
        if val == self._checked:
            return
        self._checked = val
        _animate_float(self, "_pos_t", self._pos_t, 1.0 if val else 0.0, 180, QEasingCurve.Type.OutCubic)
        self.toggled.emit(val)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        op = 1.0 if self.isEnabled() else 0.42
        p.setOpacity(op)
        off_col = lerp_color(QColor(15, 23, 42, 32), QColor(70, 95, 125, 88), self._hover_t)
        on_col = lerp_color(GLASS_ACCENT_FILL, GLASS_ACCENT_HOVER, self._hover_t)
        track_col = lerp_color(off_col, on_col, self._pos_t)
        border_col = lerp_color(QColor(15, 23, 42, 22), QColor(218, 86, 38, 120), self._pos_t)
        p.setPen(QPen(border_col, 1.0))
        p.setBrush(track_col)
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 9.5, 9.5)

        kx = 2.5 + self._pos_t * (self.width() - 20.0)
        grow = 0.85 * self._hover_t
        knob = QRectF(kx, 2.5, 15.0, 15.0).adjusted(-grow, -grow, grow, grow)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 24))
        p.drawEllipse(knob.translated(0, 1.0))
        p.setBrush(QColor(255, 255, 255, 238))
        p.setPen(QPen(QColor(255, 255, 255, 245), 0.8))
        p.drawEllipse(knob)
        draw_keyboard_focus(self, p, radius=9.5)
        p.end()


class SegmentedControl(QWidget):
    """Animated frosted-glass segmented control with sliding translucent glass pill."""

    changed = Signal(object)

    def __init__(self, options: list[tuple[object, str]], initial: object, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._options = options
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._idx = 0
        for i, (val, _lbl) in enumerate(options):
            if val == initial:
                self._idx = i
                break
        self._slide_t = float(self._idx)
        self.highlight = HoverHighlight(self)
        self.setMouseTracking(True)
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def currentData(self):  # noqa: N802
        return self._options[self._idx][0]

    def _select(self, index: int) -> None:
        if self._idx != index:
            self._idx = index
            _animate_float(self, "_slide_t", self._slide_t, float(index), 200)
            self.changed.emit(self.currentData())

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
            index = {Qt.Key.Key_Left: self._idx - 1, Qt.Key.Key_Right: self._idx + 1,
                     Qt.Key.Key_Home: 0, Qt.Key.Key_End: len(self._options) - 1}[key]
            self._select(max(0, min(len(self._options) - 1, index)))
            event.accept()
            return
        super().keyPressEvent(event)

    def _index_at(self, x):
        width = max(1.0, self.width() - 6.0) / len(self._options)
        return max(0, min(len(self._options) - 1, int((x - 3) // width)))

    def _hover_at(self, pos):
        if self.isEnabled() and self._options and self.rect().contains(pos.toPoint()):
            width = (self.width() - 6.0) / len(self._options)
            x = 3 + self._index_at(pos.x()) * width
            self.highlight.move_to(QRectF(x, 3, width, self.height() - 6))
        else:
            self.highlight.move_to(None)

    def enterEvent(self, event):
        self._hover_at(event.position())
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        self._hover_at(event.position())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.highlight.move_to(None)
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self.highlight.move_to(None)
        super().changeEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton and self._options:
            if self.rect().contains(event.position().toPoint()):
                self._select(self._index_at(event.position().x()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.42)
        n = max(1, len(self._options))
        seg_w = (self.width() - 6.0) / n

        p.setPen(QPen(GLASS_TRACK_BORDER, 1.0))
        p.setBrush(GLASS_TRACK_FILL)
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 10, 10)

        pill = QRectF(3.0 + self._slide_t * seg_w, 3.0, seg_w, self.height() - 6.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 14))
        p.drawRoundedRect(pill.translated(0, 1.0), 7.5, 7.5)
        p.setBrush(QColor(255, 255, 255, 198))
        p.setPen(QPen(GLASS_BTN_SPEC, 1.0))
        p.drawRoundedRect(pill, 7.5, 7.5)
        self.highlight.paint(p, 7.5, QColor(103, 133, 168, 32), QColor(84, 114, 151, 65))

        f = make_ui_font(12)
        for i, (_val, lbl) in enumerate(self._options):
            p.setFont(f)
            p.setPen(lerp_color(COL_TEXT_PRIMARY, QColor("#647080"), abs(i - self._slide_t)))
            p.drawText(QRectF(3.0 + i * seg_w, 0, seg_w, self.height()).toRect(), Qt.AlignmentFlag.AlignCenter, lbl)
        draw_keyboard_focus(self, p, radius=10.0)
        p.end()


class GlassButton(QPushButton):
    """Unified frosted-glass button shared across Settings and main widget.
    variant: 'neutral' (frosted white glass), 'accent' (frosted coral glass), 'ghost' (subtle row trigger).
    """

    def __init__(
        self,
        text: str,
        variant: str = "neutral",
        height: int = 32,
        min_width: int = 0,
        radius: float = 10.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(text, parent)
        self._variant = variant
        self._radius = radius
        self._hover_t = 0.0
        self._press_t = 0.0
        self.setFixedHeight(height)
        if min_width > 0:
            self.setMinimumWidth(min_width)
        self.setFont(make_ui_font(12))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 180)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_press_t", self._press_t, 1.0, 70)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_press_t", self._press_t, 0.0, 130)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.45)

        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        if self._variant == "accent":
            fill = lerp_color(GLASS_ACCENT_FILL, GLASS_ACCENT_HOVER, self._hover_t)
            fill = lerp_color(fill, GLASS_ACCENT_PRESS, self._press_t)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(242, 110, 61, 24))
            p.drawRoundedRect(r.translated(0, 1.5), self._radius, self._radius)
            p.setBrush(fill)
            p.setPen(QPen(QColor(218, 86, 38, 128), 1.0))
            p.drawRoundedRect(r, self._radius, self._radius)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 96), 1.0))
            p.drawRoundedRect(r.adjusted(1.0, 1.0, -1.0, -1.0), self._radius - 1.0, self._radius - 1.0)
            p.setPen(QColor("#FFFFFF"))
        else:
            fill = lerp_color(GLASS_BTN_FILL, GLASS_BTN_HOVER, self._hover_t)
            fill = lerp_color(fill, GLASS_BTN_PRESS, self._press_t)
            edge = lerp_color(GLASS_BTN_EDGE, QColor(15, 23, 42, 34), self._hover_t)
            p.setBrush(fill)
            p.setPen(QPen(edge, 1.0))
            p.drawRoundedRect(r, self._radius, self._radius)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, int(round(145 + 60 * self._hover_t))), 1.0))
            p.drawRoundedRect(r.adjusted(1.0, 1.0, -1.0, -1.0), self._radius - 1.0, self._radius - 1.0)
            p.setPen(lerp_color(QColor("#374151"), COL_TEXT_PRIMARY, self._hover_t))

        p.setFont(make_ui_font(12))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        draw_keyboard_focus(self, p, radius=self._radius)
        p.end()


class GlassChipToggle(_KeyboardToggle):
    """Compact checkable frosted-glass pill toggle matching the coral/glass system."""

    toggled = Signal(bool)

    def __init__(self, text: str, checked: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._text = text
        self.setAccessibleName(text)
        self._checked = bool(checked)
        self._sel_t = 1.0 if self._checked else 0.0
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:  # noqa: N802
        return self._checked

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        val = bool(checked)
        if val == self._checked:
            return
        self._checked = val
        _animate_float(self, "_sel_t", self._sel_t, 1.0 if val else 0.0, 180, QEasingCurve.Type.OutCubic)
        self.toggled.emit(val)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.42)

        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        off_bg = lerp_color(GLASS_TRACK_FILL, QColor(255, 255, 255, 92), self._hover_t)
        on_bg = lerp_color(GLASS_ACCENT_SOFT, QColor(242, 110, 61, 70), self._hover_t)
        fill = lerp_color(off_bg, on_bg, self._sel_t)
        edge = lerp_color(GLASS_TRACK_BORDER, GLASS_ACCENT_SOFT_EDGE, self._sel_t)
        p.setBrush(fill)
        p.setPen(QPen(edge, 1.0))
        p.drawRoundedRect(r, 9.0, 9.0)

        txt_col = lerp_color(QColor("#647080"), GLASS_ACCENT_TEXT, self._sel_t)
        p.setFont(make_ui_font(12))
        p.setPen(txt_col)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)
        draw_keyboard_focus(self, p, radius=9.0)
        p.end()


class _GlassPopupBase(QWidget):
    """Shared frameless translucent frosted-glass popup shell (shadow, gradient, glow, border, entrance anim)."""

    def __init__(self, opacity: float = 0.88, radius: float = 14.0, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setAutoFillBackground(False)
        self.setMouseTracking(True)
        self._opacity = max(0.65, min(1.0, float(opacity)))
        self._pad = 10
        self._radius = radius
        self._alpha_t = 0.0
        self._base_pos = QPoint(0, 0)
        self._hover_idx = -1
        self.highlight = HoverHighlight(self)

    def _hover_item(self, index: int):
        self._hover_idx = index
        self.highlight.move_to(self._item_rects[index] if index >= 0 else None)
        self.setCursor(Qt.CursorShape.PointingHandCursor if index >= 0 else Qt.CursorShape.ArrowCursor)

    def mouseMoveEvent(self, event):
        idx = self._hit_index(event.position())
        if idx != self._hover_idx:
            self._hover_item(idx)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_item(-1)
        super().leaveEvent(event)

    def _clamp_and_show(self, x: int, y: int, anchor: QPoint, flip_up_y: Optional[int] = None) -> None:
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if y + self.height() - self._pad > avail.bottom():
                y = flip_up_y if flip_up_y is not None else (anchor.y() - self.height() + self._pad - 4)
            if x + self.width() - self._pad > avail.right():
                x = avail.right() - self.width() + self._pad - 4
            if x + self._pad < avail.left():
                x = avail.left() - self._pad + 4
            if y + self._pad < avail.top():
                y = avail.top() - self._pad + 4
        self._base_pos = QPoint(x, y)
        self.move(x, y - 4)
        self.show()
        disable_dwm_frame_and_corners(self)

        def _enter(val: float) -> None:
            self.move(self._base_pos.x(), self._base_pos.y() - int(round((1.0 - val) * 4)))

        _animate_float(self, "_alpha_t", 0.0, 1.0, 140, QEasingCurve.Type.OutCubic, _enter)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        disable_dwm_frame_and_corners(self)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def _paint_glass_shell(self, p: QPainter) -> None:
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(max(0.0, min(1.0, self._alpha_t)))

        pad = self._pad
        card = QRectF(pad, pad, self.width() - pad * 2, self.height() - pad * 2)
        for spread, alpha, dy in ((7, 6, 3), (4.5, 9, 2), (2.2, 12, 1)):
            sr = card.adjusted(-spread, -spread + dy, spread, spread + dy)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(sr, self._radius + spread * 0.4, self._radius + spread * 0.4)

        clip = QPainterPath()
        clip.addRoundedRect(card, self._radius, self._radius)
        p.save()
        p.setClipPath(clip)

        op = 0.42 + 0.58 * self._opacity
        base = QLinearGradient(card.topLeft(), card.bottomLeft())
        base.setColorAt(0.0, QColor(248, 250, 252, int(round(248 * op))))
        base.setColorAt(1.0, QColor(236, 241, 247, int(round(248 * op))))
        p.fillPath(clip, base)

        glow = QRadialGradient(QPointF(card.right() + 12, card.top() + card.height() * 0.45), card.width() * 0.95)
        glow.setColorAt(0.0, QColor(250, 142, 98, int(round(68 * op))))
        glow.setColorAt(1.0, QColor(250, 174, 138, 0))
        p.fillRect(card, glow)
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 228), 1.2))
        p.drawRoundedRect(card.adjusted(0.6, 0.6, -0.6, -0.6), self._radius - 0.6, self._radius - 0.6)
        p.setPen(QPen(QColor(15, 23, 42, 24), 1.0))
        p.drawRoundedRect(card, self._radius, self._radius)


class GlassContextMenu(_GlassPopupBase):
    """Frameless Quay frosted-glass popup menu matching the main card and Settings material."""

    def __init__(self, opacity: float = 0.88, parent: Optional[QWidget] = None) -> None:
        super().__init__(opacity=opacity, radius=14.0, parent=parent)
        self._items: list[dict] = []
        self._item_rects: list[Optional[QRectF]] = []

    def add_action(self, icon_kind: str, text: str, callback) -> None:
        self._items.append({"type": "action", "icon": icon_kind, "text": text, "cb": callback})

    def add_separator(self) -> None:
        self._items.append({"type": "sep"})

    def _layout_items(self) -> None:
        fm = QFontMetrics(make_ui_font(12))
        max_tw = max((fm.horizontalAdvance(it["text"]) for it in self._items if it["type"] == "action"), default=60)
        card_w = max(140, max_tw + 58)
        y = self._pad + 6
        self._item_rects = []
        for it in self._items:
            if it["type"] == "sep":
                self._item_rects.append(QRectF(self._pad + 12, y + 4, card_w - 24, 1))
                y += 9
            else:
                self._item_rects.append(QRectF(self._pad + 6, y, card_w - 12, 32))
                y += 34
        self.setFixedSize(card_w + self._pad * 2, y + self._pad + 4)

    def popup_at(self, global_pos: QPoint) -> None:
        self._layout_items()
        x = global_pos.x() - self._pad + 4
        y = global_pos.y() - self._pad + 4
        self._clamp_and_show(x, y, global_pos)

    def _hit_index(self, pos: QPointF) -> int:
        for i, (it, r) in enumerate(zip(self._items, self._item_rects)):
            if it["type"] == "action" and r is not None and r.contains(pos):
                return i
        return -1

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._hit_index(event.position())
            if idx >= 0:
                cb = self._items[idx]["cb"]
                self.close()
                if cb is not None:
                    cb()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        self._paint_glass_shell(p)
        self.highlight.paint(p, 9, QColor(255, 255, 255, 190))
        p.setFont(make_ui_font(12))
        for i, (it, r) in enumerate(zip(self._items, self._item_rects)):
            if it["type"] == "sep":
                p.setPen(QPen(COL_DIVIDER, 1.0))
                p.drawLine(QPointF(r.left(), r.top()), QPointF(r.right(), r.top()))
                continue
            strength = self.highlight.alpha * max(0, 1 - abs(self.highlight.rect.y() - r.y()) / r.height())
            ic_col = lerp_color(QColor("#535D6B"), COL_TEXT_PRIMARY, strength)
            draw_vector_icon(p, it["icon"], QRectF(r.left() + 9, r.center().y() - 7, 14, 14), ic_col, 1.45)
            p.setPen(lerp_color(QColor("#252B33"), COL_TEXT_PRIMARY, strength))
            p.drawText(
                QRect(int(r.left() + 31), int(r.top()), int(r.width() - 39), int(r.height())),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                it["text"],
            )
        p.end()


class GlassComboPopup(_GlassPopupBase):
    """Frameless translucent frosted-glass dropdown popup matching Settings & main card material."""

    def __init__(self, owner: "GlassComboBox", opacity: float = 0.88) -> None:
        super().__init__(opacity=opacity, radius=12.0, parent=owner)
        self._owner = owner
        self._item_rects: list[QRectF] = []

    def popup_under(self, widget: QWidget) -> None:
        count = self._owner.count()
        fm = QFontMetrics(make_ui_font(12))
        max_tw = max((fm.horizontalAdvance(self._owner.itemText(i)) for i in range(count)), default=80)
        card_w = max(widget.width(), max_tw + 44)
        y = self._pad + 5
        self._item_rects = []
        for _ in range(count):
            self._item_rects.append(QRectF(self._pad + 5, y, card_w - 10, 30))
            y += 32
        self.setFixedSize(card_w + self._pad * 2, y + self._pad + 3)

        bl = widget.mapToGlobal(QPoint(0, widget.height()))
        tl = widget.mapToGlobal(QPoint(0, 0))
        self._clamp_and_show(
            bl.x() - self._pad,
            bl.y() - self._pad + 4,
            bl,
            flip_up_y=tl.y() - self.height() + self._pad - 4,
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        self._owner._on_popup_closed()
        super().closeEvent(event)

    def _hit_index(self, pos: QPointF) -> int:
        for i, r in enumerate(self._item_rects):
            if r.contains(pos):
                return i
        return -1

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._hit_index(event.position())
            if idx >= 0:
                self._owner.setCurrentIndex(idx)
                self._owner.activated.emit(idx)
                self.close()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        count = len(self._item_rects)
        key = event.key()
        if count > 0 and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            index = self._hover_idx if self._hover_idx >= 0 else self._owner.currentIndex()
            self._hover_item((index + (1 if key == Qt.Key.Key_Down else -1)) % count)
            event.accept()
            return
        if count > 0 and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            idx = self._hover_idx if 0 <= self._hover_idx < count else self._owner.currentIndex()
            if 0 <= idx < count:
                self._owner.setCurrentIndex(idx)
                self._owner.activated.emit(idx)
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        self._paint_glass_shell(p)
        cur = self._owner.currentIndex()
        self.highlight.paint(p, 8, QColor(255, 255, 255, 200))
        p.setFont(make_ui_font(12))
        for i, r in enumerate(self._item_rects):
            selected = i == cur
            if selected:
                p.setBrush(QColor(255, 255, 255, 82))
                p.setPen(QPen(QColor(255, 255, 255, 140), 1.0))
                p.drawRoundedRect(r, 8.0, 8.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(COL_CORAL)
                p.drawEllipse(QPointF(r.left() + 12, r.center().y()), 3.0, 3.0)
            p.setPen(COL_TEXT_PRIMARY if selected else QColor("#374151"))
            p.drawText(
                QRect(int(r.left() + 23), int(r.top()), int(r.width() - 31), int(r.height())),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._owner.itemText(i),
            )
        p.end()


class GlassComboBox(QComboBox):
    """QComboBox with frosted-glass trigger, rotating chevron, and custom translucent glass popup."""

    popupOpened = Signal()

    def __init__(self, parent: Optional[QWidget] = None, opacity_getter=None) -> None:
        super().__init__(parent)
        self._hover_t = 0.0
        self._open_t = 0.0
        self._popup_open = False
        self._closed_at = 0.0
        self._opacity_getter = opacity_getter
        self._glass_popup: Optional[GlassComboPopup] = None
        self.setFixedHeight(30)
        self.setFont(make_ui_font(12))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and (time.monotonic() - self._closed_at) < 0.25:
            event.accept()
            return
        super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self._popup_open:
            self.showPopup()
            event.accept()
            return
        super().keyPressEvent(event)

    def showPopup(self) -> None:  # noqa: N802
        if self._popup_open:
            self.hidePopup()
            return
        self._popup_open = True
        self.popupOpened.emit()
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 160)
        _animate_float(self, "_open_t", self._open_t, 1.0, 160, QEasingCurve.Type.OutCubic)
        op = float(self._opacity_getter()) if self._opacity_getter is not None else 0.88
        popup = GlassComboPopup(self, opacity=op)
        self._glass_popup = popup
        popup.popup_under(self)

    def hidePopup(self) -> None:  # noqa: N802
        if self._glass_popup is not None:
            self._glass_popup.close()
            self._glass_popup = None
        else:
            self._on_popup_closed()

    def _on_popup_closed(self) -> None:
        self._glass_popup = None
        self._popup_open = False
        self._closed_at = time.monotonic()
        _animate_float(self, "_open_t", self._open_t, 0.0, 160, QEasingCurve.Type.OutCubic)

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 130)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 170)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.45)

        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        fill = lerp_color(GLASS_BTN_FILL, GLASS_BTN_HOVER, max(self._hover_t, self._open_t * 0.7))
        edge = lerp_color(GLASS_BTN_EDGE, QColor(15, 23, 42, 34), self._hover_t)
        if self._popup_open or (self.hasFocus() and not self.property("_overlay_focus")):
            edge = QColor(242, 110, 61, 145)
        p.setBrush(fill)
        p.setPen(QPen(edge, 1.0))
        p.drawRoundedRect(r, 9.0, 9.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, int(round(140 + 55 * self._hover_t))), 1.0))
        p.drawRoundedRect(r.adjusted(1.0, 1.0, -1.0, -1.0), 8.0, 8.0)

        p.setFont(make_ui_font(12))
        p.setPen(COL_TEXT_PRIMARY)
        p.drawText(QRect(11, 0, self.width() - 34, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.currentText())

        cr = QRectF(self.width() - 22, (self.height() - 12) / 2.0, 12, 12)
        p.save()
        p.translate(cr.center())
        p.rotate(180.0 * self._open_t)
        p.translate(-cr.center())
        draw_vector_icon(p, "chevron_down", cr, QColor("#5F6977"), 1.5)
        p.restore()
        draw_keyboard_focus(self, p, radius=9.0)
        p.end()


class GlassSlider(QSlider):
    """Crisp custom-painted horizontal slider with translucent glass track and round pearl handle."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._hover_t = 0.0
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 130)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 170)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._set_from_pos(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._set_from_pos(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def _set_from_pos(self, x: float) -> None:
        pad = 8.0
        usable = max(1.0, self.width() - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / usable))
        val = int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))
        self.setValue(val)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pad = 8.0
        cy = self.height() / 2.0
        track_w = self.width() - pad * 2
        span = max(1, self.maximum() - self.minimum())
        ratio = (self.value() - self.minimum()) / span
        kx = pad + ratio * track_w

        # Recessed glass groove
        groove = QRectF(pad, cy - 2.5, track_w, 5.0)
        p.setPen(QPen(GLASS_TRACK_BORDER, 0.8))
        p.setBrush(GLASS_TRACK_FILL)
        p.drawRoundedRect(groove, 2.5, 2.5)

        # Frosted coral filled track
        if ratio > 0.001:
            fill = QRectF(pad, cy - 2.5, max(5.0, ratio * track_w), 5.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(GLASS_ACCENT_FILL)
            p.drawRoundedRect(fill, 2.5, 2.5)

        # Subtle hover halo
        if self._hover_t > 0.01:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(242, 110, 61, int(round(36 * self._hover_t))))
            p.drawEllipse(QPointF(kx, cy), 10.5, 10.5)

        # Crisp round glass pearl knob
        knob_r = 6.5 + 0.8 * self._hover_t
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 26))
        p.drawEllipse(QPointF(kx, cy + 1.0), knob_r, knob_r)
        p.setBrush(QColor(255, 255, 255, 245))
        p.setPen(QPen(COL_CORAL, 2.0))
        p.drawEllipse(QPointF(kx, cy), knob_r, knob_r)
        draw_keyboard_focus(self, p, radius=9.0)
        p.end()


COL_RESET_MINT = QColor("#0F957D")


class QuotaToastCard(QWidget):
    """Frameless Quay frosted-glass desktop notification card for low-quota, reset, and status hints."""

    dismissed = Signal(object)

    CARD_W = 312
    CARD_H = 74
    RADIUS = 18

    def __init__(
        self,
        title: str,
        subtitle: str,
        *,
        kind: str = "low",  # "low" | "reset" | "info"
        icon_kind: str = "gemini",
        badge_text: str = "",
        fraction: Optional[float] = None,
        opacity: float = 0.94,
        duration_ms: int = 5500,
        host_widget: Optional[QWidget] = None,
    ) -> None:
        super().__init__(None)
        self._title = title
        self._subtitle = subtitle
        self._kind = kind
        self._icon_kind = icon_kind
        self._badge_text = badge_text
        self._fraction = None if fraction is None else max(0.0, min(1.0, float(fraction)))
        self._card_opacity = max(0.75, min(1.0, float(opacity)))
        self._duration_ms = max(1800, int(duration_ms))
        self._remaining_ms = float(self._duration_ms)
        self._progress = 1.0
        self._alpha_t = 0.0
        self._hover_t = 0.0
        self._hovered = False
        self._closing = False
        self._target_pos = QPoint(0, 0)
        self._enter_dx = 0.0
        self._cur_y = 0.0
        self._enter_anim: Optional[HighRefreshAnimation] = None
        self._move_anim: Optional[HighRefreshAnimation] = None
        self._progress_anim: Optional[HighRefreshAnimation] = None
        self._progress_started_at = 0.0

        self._topmost_enabled = not (kind in ("low", "reset") and is_fullscreen_app_active(host_widget))
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if self._topmost_enabled:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAutoFillBackground(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.CARD_W + SHADOW_PAD * 2, self.CARD_H + SHADOW_PAD * 2)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        disable_dwm_frame_and_corners(self)
        if not self._topmost_enabled:
            set_window_topmost(self, False, send_to_back=True)

    def _apply_pos(self) -> None:
        self.move(int(round(self._target_pos.x() + self._enter_dx)), int(round(self._cur_y)))

    def show_at(self, pos: QPoint) -> None:
        self._target_pos = QPoint(pos)
        self._enter_dx = 26.0
        self._cur_y = float(pos.y())
        self._alpha_t = 0.0
        self._apply_pos()
        self.show()

        anim = new_animation(self, "_enter_anim")
        anim.setDuration(250)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(val: float) -> None:
            t = float(val)
            self._alpha_t = t
            self._enter_dx = 26.0 * (1.0 - t)
            self._apply_pos()
            self.update()

        anim.valueChanged.connect(_step)
        anim.start()
        self._start_countdown()

    def slide_to(self, pos: QPoint) -> None:
        self._target_pos = QPoint(pos)
        if self._closing:
            return
        start_y = self._cur_y if self._cur_y != 0.0 or self.y() == 0 else float(self.y())
        target_y = float(pos.y())
        if abs(start_y - target_y) < 0.5:
            self._cur_y = target_y
            self._apply_pos()
            return
        anim = new_animation(self, "_move_anim")
        anim.setDuration(220)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(val: float) -> None:
            t = float(val)
            self._cur_y = start_y + (target_y - start_y) * t
            self._apply_pos()

        anim.valueChanged.connect(_step)
        anim.start()

    def _start_countdown(self) -> None:
        if self._closing or self._hovered:
            return
        rem = max(80, int(round(self._remaining_ms)))
        start_p = max(0.0, min(1.0, self._remaining_ms / float(self._duration_ms)))
        self._progress_started_at = time.monotonic()
        anim = new_animation(self, "_progress_anim")
        anim.setDuration(rem)
        anim.setStartValue(start_p)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.Linear)

        def _step(val: float) -> None:
            self._progress = max(0.0, min(1.0, float(val)))
            self.update()

        anim.valueChanged.connect(_step)
        anim.finished.connect(self.dismiss)
        anim.start()

    def _pause_countdown(self) -> None:
        if self._progress_anim is not None and self._progress_anim.isRunning():
            elapsed_ms = (time.monotonic() - self._progress_started_at) * 1000.0
            self._remaining_ms = max(600.0, self._remaining_ms - elapsed_ms)
            self._progress_anim.stop()

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._progress_anim is not None:
            self._progress_anim.stop()
        if self._move_anim is not None:
            self._move_anim.stop()
        start_dx = self._enter_dx
        start_alpha = self._alpha_t
        anim = new_animation(self, "_enter_anim")
        anim.setDuration(190)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InCubic)

        def _step(val: float) -> None:
            t = float(val)
            self._alpha_t = max(0.0, start_alpha * (1.0 - t))
            self._enter_dx = start_dx + 18.0 * t
            self._apply_pos()
            self.update()

        def _done() -> None:
            self.hide()
            self.dismissed.emit(self)
            self.deleteLater()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        anim.start()

    def close_immediately(self) -> None:
        self._closing = True
        for name in ("_enter_anim", "_move_anim", "_progress_anim"):
            anim = getattr(self, name, None)
            if anim is not None:
                anim.stop()
        self.hide()
        self.deleteLater()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._pause_countdown()
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 170)
        self._start_countdown()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.dismiss()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(max(0.0, min(1.0, self._alpha_t)))

        card = QRectF(SHADOW_PAD, SHADOW_PAD, self.CARD_W, self.CARD_H)
        op = self._card_opacity
        if self._kind == "low":
            accent = COL_CRIMSON
            glow_rgb = (232, 82, 68)
            badge_bg = QColor(223, 69, 58, 22)
            badge_edge = QColor(223, 69, 58, 56)
            badge_fg = QColor("#C9352A")
        elif self._kind == "reset":
            accent = COL_RESET_MINT
            glow_rgb = (26, 166, 138)
            badge_bg = QColor(15, 149, 125, 22)
            badge_edge = QColor(15, 149, 125, 56)
            badge_fg = QColor("#0B7A66")
        else:
            accent = COL_SLATE_FULL
            glow_rgb = (110, 145, 170)
            badge_bg = QColor(110, 145, 170, 22)
            badge_edge = QColor(110, 145, 170, 52)
            badge_fg = QColor("#4A677D")

        # Soft multi-pass shadow matching main card
        for spread, alpha, dy in ((8, 4, 4), (5, 7, 3), (2.5, 10, 2), (1.0, 12, 1)):
            sr = card.adjusted(-spread, -spread + dy, spread, spread + dy)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(sr, self.RADIUS + spread * 0.4, self.RADIUS + spread * 0.4)

        clip = QPainterPath()
        clip.addRoundedRect(card, self.RADIUS, self.RADIUS)
        p.save()
        p.setClipPath(clip)

        # Frosted glass base surface
        base = QLinearGradient(card.topLeft(), card.bottomLeft())
        base.setColorAt(0.0, QColor(249, 251, 253, int(round(248 * op))))
        base.setColorAt(1.0, QColor(236, 241, 247, int(round(245 * op))))
        p.fillPath(clip, base)

        # Directional ambient accent glow
        glow = QRadialGradient(QPointF(card.left() + 34, card.center().y()), card.width() * 0.56)
        glow.setColorAt(0.0, QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], int(round(56 * op))))
        glow.setColorAt(0.6, QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], int(round(18 * op))))
        glow.setColorAt(1.0, QColor(glow_rgb[0], glow_rgb[1], glow_rgb[2], 0))
        p.fillRect(card, glow)

        # Left 3px accent bar indicator
        bar_rect = QRectF(card.left(), card.top() + 14, 3.0, card.height() - 28)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 195))
        p.drawRoundedRect(bar_rect, 1.5, 1.5)

        # Bottom 2px auto-dismiss progress hairline
        if self._progress > 0.005:
            prog_w = card.width() * self._progress
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 110))
            p.drawRect(QRectF(card.left(), card.bottom() - 2.0, prog_w, 2.0))
        p.restore()

        # Inner specular highlight + hairline glass border
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 232), 1.25))
        p.drawRoundedRect(card.adjusted(0.8, 0.8, -0.8, -0.8), self.RADIUS - 0.8, self.RADIUS - 0.8)
        edge_col = lerp_color(QColor(15, 23, 42, 26), QColor(accent.red(), accent.green(), accent.blue(), 86), 0.25 + 0.35 * self._hover_t)
        p.setPen(QPen(edge_col, 1.0))
        p.drawRoundedRect(card, self.RADIUS, self.RADIUS)

        # Left circular quota ring or icon medallion (36x36)
        ring_d = 36.0
        ring_rect = QRectF(card.left() + 15.0, card.center().y() - ring_d / 2.0, ring_d, ring_d)
        if self._fraction is not None:
            arc_r = ring_rect.adjusted(2.5, 2.5, -2.5, -2.5)
            p.setPen(QPen(COL_RING_TRACK, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(arc_r)
            span = int(round(-360.0 * 16.0 * self._fraction))
            if span != 0:
                p.setPen(QPen(accent, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(arc_r, 90 * 16, span)
            ic_rect = ring_rect.adjusted(10.0, 10.0, -10.0, -10.0)
            draw_vector_icon(p, self._icon_kind, ic_rect, COL_TEXT_PRIMARY, 1.45)
        else:
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 58), 1.0))
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 20))
            p.drawEllipse(ring_rect)
            ic_rect = ring_rect.adjusted(10.0, 10.0, -10.0, -10.0)
            draw_vector_icon(p, self._icon_kind, ic_rect, accent, 1.55)

        # Right percentage pill badge (when provided)
        right_reserved = 16.0
        if self._badge_text:
            num_font = make_num_font(12)
            p.setFont(num_font)
            fm_b = QFontMetrics(num_font)
            bw = max(44, fm_b.horizontalAdvance(self._badge_text) + 16)
            bh = 24
            badge_rect = QRectF(card.right() - 14.0 - bw, card.center().y() - bh / 2.0, bw, bh)
            p.setBrush(badge_bg)
            p.setPen(QPen(badge_edge, 1.0))
            p.drawRoundedRect(badge_rect, 8.0, 8.0)
            p.setPen(badge_fg)
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, self._badge_text)
            right_reserved = bw + 24.0

        # Hover subtle close X at top-right corner
        if self._hover_t > 0.02:
            cr = QRectF(card.right() - 18.0, card.top() + 7.0, 10.0, 10.0)
            draw_vector_icon(p, "close", cr, QColor(100, 112, 128, int(round(190 * self._hover_t))), 1.35)

        # Center 2-line crisp typography (strictly Weight.Normal / 400)
        text_left = int(round(ring_rect.right() + 12.0))
        text_w = max(80, int(round(card.right() - right_reserved - text_left)))
        title_font = make_ui_font(12)
        p.setFont(title_font)
        p.setPen(COL_TEXT_PRIMARY)
        fm_t = QFontMetrics(title_font)
        title_elided = fm_t.elidedText(self._title, Qt.TextElideMode.ElideRight, text_w)
        p.drawText(
            QRect(text_left, int(card.top() + 16), text_w, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title_elided,
        )

        sub_font = make_ui_font(11)
        p.setFont(sub_font)
        p.setPen(QColor("#647080"))
        fm_s = QFontMetrics(sub_font)
        sub_elided = fm_s.elidedText(self._subtitle, Qt.TextElideMode.ElideRight, text_w)
        p.drawText(
            QRect(text_left, int(card.top() + 38), text_w, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            sub_elided,
        )
        p.end()


class QuotaToastManager(QObject):
    """Stacks and animates frosted-glass QuotaToastCard alerts at the bottom-right of the screen."""

    MAX_VISIBLE = 4
    GAP = 8
    MARGIN = 14

    def __init__(self, opacity_getter, screen_getter=None, host_widget: Optional[QWidget] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._opacity_getter = opacity_getter
        self._screen_getter = screen_getter
        self._host_widget = host_widget
        self._cards: list[QuotaToastCard] = []

    def _resolve_avail(self) -> QRect:
        screen = self._screen_getter() if callable(self._screen_getter) else None
        screen = screen or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)

    def _slot_pos(self, index: int, card: QuotaToastCard) -> QPoint:
        avail = self._resolve_avail()
        x = avail.right() - card.width() + 1 + SHADOW_PAD - self.MARGIN
        step = card.CARD_H + self.GAP
        y = avail.bottom() - card.height() + 1 + SHADOW_PAD - self.MARGIN - index * step
        return QPoint(x, max(avail.top() - SHADOW_PAD + 8, y))

    def show_toast(
        self,
        title: str,
        subtitle: str,
        *,
        kind: str = "low",
        icon_kind: str = "gemini",
        badge_text: str = "",
        fraction: Optional[float] = None,
        duration_ms: int = 5500,
    ) -> QuotaToastCard:
        while len(self._cards) >= self.MAX_VISIBLE:
            oldest = self._cards.pop(0)
            oldest.dismiss()
        card = QuotaToastCard(
            title,
            subtitle,
            kind=kind,
            icon_kind=icon_kind,
            badge_text=badge_text,
            fraction=fraction,
            opacity=float(self._opacity_getter()),
            duration_ms=duration_ms,
            host_widget=self._host_widget,
        )
        card.dismissed.connect(self._on_card_dismissed)
        self._cards.append(card)
        # Newest card enters at bottom slot (index 0); older cards glide smoothly upward.
        ordered = list(reversed(self._cards))
        for idx, c in enumerate(ordered):
            pos = self._slot_pos(idx, c)
            if c is card:
                c.show_at(pos)
            else:
                c.slide_to(pos)
        return card

    def _on_card_dismissed(self, card: QuotaToastCard) -> None:
        if card in self._cards:
            self._cards.remove(card)
        for idx, c in enumerate(reversed(self._cards)):
            c.slide_to(self._slot_pos(idx, c))

    def close_all(self) -> None:
        cards = list(self._cards)
        self._cards.clear()
        for c in cards:
            c.close_immediately()
