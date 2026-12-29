from __future__ import annotations

import ctypes
import math
import os
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QVariantAnimation,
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
from PySide6.QtWidgets import QComboBox, QPushButton, QSlider, QWidget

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


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(round(a.red() + (b.red() - a.red()) * t)),
        int(round(a.green() + (b.green() - a.green()) * t)),
        int(round(a.blue() + (b.blue() - a.blue()) * t)),
        int(round(a.alpha() + (b.alpha() - a.alpha()) * t)),
    )


def quota_accent(percent: float, status: str = "ok", is_app: bool = False) -> QColor:
    if percent < 20.0:
        return COL_CRIMSON
    if is_app:
        # Keep Gemini App 5h and weekly rings unified in the same blue accent (even at 100%)
        return COL_APP_BLUE
    if percent >= 99.5:
        return COL_SLATE_FULL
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
    elif kind == "terminal":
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


def make_tray_icon(percent: Optional[float], status: str = "ok", is_app: bool = False) -> QIcon:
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
        arc_pen = QPen(quota_accent(percent, status, is_app=is_app), 7.0)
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


def _animate_float(owner, target_attr: str, start: float, end: float, duration: int = 200, curve=QEasingCurve.Type.OutCubic, on_change=None) -> QVariantAnimation:
    existing = getattr(owner, f"_{target_attr}_anim", None)
    if existing is not None:
        existing.stop()
    anim = QVariantAnimation(owner)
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
    setattr(owner, f"_{target_attr}_anim", anim)
    anim.start()
    return anim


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
            p.setBrush(QColor(255, 255, 255, int(round(68 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(130 * self._hover_t))), 1.0))
            p.drawRoundedRect(r, 7, 7)

        color = lerp_color(QColor("#535D6B"), COL_TEXT_PRIMARY, self._hover_t)
        scale = 1.0 - 0.12 * self._press_t
        c = QRectF(self.rect()).center()
        p.translate(c)
        if self._rotation:
            p.rotate(self._rotation)
        p.scale(scale, scale)
        p.translate(-c)

        pad = 4.5
        draw_vector_icon(p, self._icon_kind, QRectF(pad, pad, self.width() - pad * 2, self.height() - pad * 2), color, 1.45)
        p.end()


class ObsidianTooltip(QWidget):
    """Quay's dark obsidian pill tooltip with smooth slide + fade-in animation."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAutoFillBackground(False)
        self._title = ""
        self._detail = ""
        self._alpha_t = 0.0
        self._base_pos = QPoint(0, 0)
        self._slide_dir = 1

    def show_near(self, anchor_widget: QWidget, title: str, detail: str) -> None:
        self._title = title
        self._detail = detail
        t_font = make_ui_font(12)
        d_font = make_ui_font(12)
        tm = QFontMetrics(t_font)
        dm = QFontMetrics(d_font)
        tw = tm.horizontalAdvance(title)
        dw = dm.horizontalAdvance(detail) if detail else 0
        w = tw + (10 + dw if detail else 0) + 26
        h = 34
        self.resize(w, h)

        global_center = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() // 2, anchor_widget.height() // 2))
        screen = QGuiApplication.screenAt(global_center) or QGuiApplication.primaryScreen()
        rail_win = anchor_widget.window()
        left_x = rail_win.geometry().left() + SHADOW_PAD
        right_x = rail_win.geometry().right() - SHADOW_PAD
        if screen and right_x + 12 + w > screen.availableGeometry().right():
            pos_x = left_x - 10 - w
            self._slide_dir = -1
        else:
            pos_x = right_x + 10
            self._slide_dir = 1
        self._base_pos = QPoint(pos_x, global_center.y() - h // 2)
        self.move(self._base_pos.x() - self._slide_dir * 6, self._base_pos.y())
        self.show()
        disable_dwm_frame_and_corners(self)

        def _slide(val: float) -> None:
            dx = int(round((1.0 - val) * -6 * self._slide_dir))
            self.move(self._base_pos.x() + dx, self._base_pos.y())

        _animate_float(self, "_alpha_t", 0.0, 1.0, 160, QEasingCurve.Type.OutCubic, _slide)

    def hide_smooth(self) -> None:
        anim = getattr(self, "__alpha_t_anim", None)
        if anim is not None:
            anim.stop()
        if not self.isVisible():
            return
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(max(0.0, min(1.0, self._alpha_t)))
        p.setBrush(QColor("#1E2229"))
        p.setPen(QPen(QColor(255, 255, 255, 24), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 10, 10)

        t_font = make_ui_font(12)
        d_font = make_ui_font(12)
        tm = QFontMetrics(t_font)
        x = 13
        p.setFont(t_font)
        p.setPen(QColor("#FFFFFF"))
        tw = tm.horizontalAdvance(self._title) + 2
        p.drawText(QRect(x, 0, tw, self.height()), Qt.AlignmentFlag.AlignVCenter, self._title)
        x += tw + 8
        if self._detail:
            p.setFont(d_font)
            p.setPen(QColor("#A3AAB5"))
            p.drawText(QRect(x, 0, self.width() - x - 11, self.height()), Qt.AlignmentFlag.AlignVCenter, self._detail)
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
        self._subtitle = compact_subtitle(bucket) if show_reset else ""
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
        self._subtitle = compact_subtitle(bucket) if show_reset else ""
        self.setFixedHeight(50 if show_reset else 42)

        if abs(bucket.remaining_fraction - old_frac) > 0.002:
            _animate_float(self, "_display_frac", old_frac, bucket.remaining_fraction, 460, QEasingCurve.Type.OutCubic)
        if format_percent_text(old_val, self._decimal_mode) != format_percent_text(new_val, self._decimal_mode):
            self._start_roll(old_val, new_val)
        else:
            self.update()

    def update_countdown(self, now: datetime) -> None:
        if self._show_reset:
            self._subtitle = compact_subtitle(self._bucket, now)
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

        lift = -1.0 * self._hover_t
        ly = round(lift)
        if self._hover_t > 0.01:
            r = QRectF(0, 2 + ly, self.width(), self.height() - 4)
            # Frosted glass hover capsule — keeps coral glow & wallpaper softly visible
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, int(round(8 * self._hover_t))))
            p.drawRoundedRect(r.adjusted(0, 1.5, 0, 1.5), 13, 13)
            p.setBrush(QColor(255, 255, 255, int(round(78 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(145 * self._hover_t))), 1.0))
            p.drawRoundedRect(r, 13, 13)

        ring_sz = 32
        ry = round((self.height() - ring_sz) / 2.0 + ly)
        ring_rect = QRectF(8.5, ry + 0.5, ring_sz, ring_sz)
        track_pen = QPen(COL_RING_TRACK, 2.6)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(ring_rect)

        accent = quota_accent(self._bucket.percent, self._status, self._is_app)
        if self._display_frac > 0.004:
            arc_pen = QPen(accent, 2.6)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.drawArc(ring_rect, 90 * 16, int(-round(self._display_frac * 360 * 16)))

        ic_color = lerp_color(QColor("#2D333C"), QColor("#111418"), self._hover_t)
        draw_vector_icon(p, self._icon_kind, QRectF(17, ry + 9, 15, 15), ic_color, 1.35)

        # Clean Quay hierarchy inside compact 268px card: 13px title, 11px subtitle, 20px numeral, 12px unit
        text_x = 50
        num_area_w = 78 if self._decimal_mode else 58
        text_w = self.width() - text_x - num_area_w

        t_font = make_ui_font(13)
        p.setFont(t_font)
        p.setPen(COL_TEXT_PRIMARY)

        if self._show_reset and self._subtitle:
            p.drawText(QRect(text_x, 6 + ly, text_w, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)
            s_font = make_ui_font(11)
            p.setFont(s_font)
            p.setPen(QColor("#6E7785"))
            p.drawText(QRect(text_x, 26 + ly, text_w, 17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._subtitle)
        else:
            p.drawText(QRect(text_x, ly, text_w, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)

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
        if self._clickable:
            _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._clickable:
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
        if self._hover_t > 0.01:
            r = QRectF(2, 1, self.width() - 4, self.height() - 2)
            p.setBrush(QColor(255, 255, 255, int(round(72 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(135 * self._hover_t))), 1.0))
            p.drawRoundedRect(r, 10, 10)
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
        self._bucket = bucket
        self._icon_kind = icon_kind
        self._status = status
        self._is_app = is_app
        self._clickable = clickable
        self._hover_t = 0.0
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
        self._tip_detail = tip_detail
        self._status = status
        if abs(bucket.remaining_fraction - old_frac) > 0.002:
            _animate_float(self, "_display_frac", old_frac, bucket.remaining_fraction, 460, QEasingCurve.Type.OutCubic)
        else:
            self._display_frac = bucket.remaining_fraction

    def update_tip_detail(self, tip_detail: str) -> None:
        self._tip_detail = tip_detail

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 140)
        self._tooltip_mgr.show_near(self, self._tip_title, self._tip_detail)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 180)
        self._tooltip_mgr.hide_smooth()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self._tooltip_mgr.hide_smooth()
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hover_t > 0.01:
            r = QRectF(2, 2 - self._hover_t * 0.7, self.width() - 4, self.height() - 4)
            p.setBrush(QColor(255, 255, 255, int(round(78 * self._hover_t))))
            p.setPen(QPen(QColor(255, 255, 255, int(round(145 * self._hover_t))), 1.0))
            p.drawRoundedRect(r, 11, 11)

        dy = -self._hover_t * 0.6
        if self._bucket is not None:
            ring_rect = QRectF(5, 4 + dy, 30, 30)
            track_pen = QPen(COL_RING_TRACK, 2.4)
            track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(track_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring_rect)

            accent = quota_accent(self._bucket.percent, self._status, self._is_app)
            if self._display_frac > 0.005:
                arc_pen = QPen(accent, 2.4)
                arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(arc_pen)
                p.drawArc(ring_rect, 90 * 16, int(-round(self._display_frac * 360 * 16)))

            draw_vector_icon(p, self._icon_kind, QRectF(13.5, 12.5 + dy, 13, 13), QColor("#2D333C"), 1.3)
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


class ToggleSwitch(QWidget):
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
        off_col = QColor(15, 23, 42, 32)
        on_col = GLASS_ACCENT_FILL
        track_col = lerp_color(off_col, on_col, self._pos_t)
        border_col = lerp_color(QColor(15, 23, 42, 22), QColor(218, 86, 38, 120), self._pos_t)
        p.setPen(QPen(border_col, 1.0))
        p.setBrush(track_col)
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 9.5, 9.5)

        kx = 2.5 + self._pos_t * (self.width() - 20.0)
        knob = QRectF(kx, 2.5, 15.0, 15.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 24))
        p.drawEllipse(knob.translated(0, 1.0))
        p.setBrush(QColor(255, 255, 255, 238))
        p.setPen(QPen(QColor(255, 255, 255, 245), 0.8))
        p.drawEllipse(knob)
        p.end()


class SegmentedControl(QWidget):
    """Animated frosted-glass segmented control with sliding translucent glass pill."""

    changed = Signal(object)

    def __init__(self, options: list[tuple[object, str]], initial: object, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._options = options
        self._idx = 0
        for i, (val, _lbl) in enumerate(options):
            if val == initial:
                self._idx = i
                break
        self._slide_t = float(self._idx)
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def currentData(self):  # noqa: N802
        return self._options[self._idx][0]

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton and self._options:
            seg_w = self.width() / len(self._options)
            new_idx = max(0, min(len(self._options) - 1, int(event.position().x() // seg_w)))
            if new_idx != self._idx:
                self._idx = new_idx
                _animate_float(self, "_slide_t", self._slide_t, float(new_idx), 200, QEasingCurve.Type.OutCubic)
                self.changed.emit(self.currentData())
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

        f = make_ui_font(12)
        for i, (_val, lbl) in enumerate(self._options):
            active = i == self._idx
            p.setFont(f)
            p.setPen(COL_TEXT_PRIMARY if active else QColor("#647080"))
            p.drawText(QRectF(3.0 + i * seg_w, 0, seg_w, self.height()).toRect(), Qt.AlignmentFlag.AlignCenter, lbl)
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
        p.end()


class GlassChipToggle(QWidget):
    """Compact checkable frosted-glass pill toggle matching the coral/glass system."""

    toggled = Signal(bool)

    def __init__(self, text: str, checked: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._text = text
        self._checked = bool(checked)
        self._sel_t = 1.0 if self._checked else 0.0
        self._hover_t = 0.0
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

    def enterEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 1.0, 130)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        _animate_float(self, "_hover_t", self._hover_t, 0.0, 170)
        super().leaveEvent(event)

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
        on_bg = lerp_color(GLASS_ACCENT_SOFT, QColor(242, 110, 61, 48), self._hover_t)
        fill = lerp_color(off_bg, on_bg, self._sel_t)
        edge = lerp_color(GLASS_TRACK_BORDER, GLASS_ACCENT_SOFT_EDGE, self._sel_t)
        p.setBrush(fill)
        p.setPen(QPen(edge, 1.0))
        p.drawRoundedRect(r, 9.0, 9.0)

        txt_col = lerp_color(QColor("#647080"), GLASS_ACCENT_TEXT, self._sel_t)
        p.setFont(make_ui_font(12))
        p.setPen(txt_col)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)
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
        self._hover_idx: int = -1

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

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._hit_index(event.position())
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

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
        p.setFont(make_ui_font(12))
        for i, (it, r) in enumerate(zip(self._items, self._item_rects)):
            if it["type"] == "sep":
                p.setPen(QPen(COL_DIVIDER, 1.0))
                p.drawLine(QPointF(r.left(), r.top()), QPointF(r.right(), r.top()))
                continue
            hovered = i == self._hover_idx
            if hovered:
                p.setBrush(GLASS_BTN_FILL)
                p.setPen(QPen(GLASS_BTN_SPEC, 1.0))
                p.drawRoundedRect(r, 9.0, 9.0)
            ic_col = COL_TEXT_PRIMARY if hovered else QColor("#535D6B")
            draw_vector_icon(p, it["icon"], QRectF(r.left() + 9, r.center().y() - 7, 14, 14), ic_col, 1.45)
            p.setPen(COL_TEXT_PRIMARY if hovered else QColor("#252B33"))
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
        self._hover_idx = owner.currentIndex()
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

    def _hit(self, pos: QPointF) -> int:
        for i, r in enumerate(self._item_rects):
            if r.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._hit(event.position())
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._hit(event.position())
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
        if count > 0 and key == Qt.Key.Key_Down:
            self._hover_idx = (self._hover_idx + 1) % count
            self.update()
            event.accept()
            return
        if count > 0 and key == Qt.Key.Key_Up:
            self._hover_idx = (self._hover_idx - 1) % count if self._hover_idx >= 0 else count - 1
            self.update()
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
        p.setFont(make_ui_font(12))
        for i, r in enumerate(self._item_rects):
            hovered = i == self._hover_idx
            selected = i == cur
            if hovered or selected:
                fill = GLASS_BTN_FILL if hovered else QColor(255, 255, 255, 82)
                p.setBrush(fill)
                p.setPen(QPen(GLASS_BTN_SPEC if hovered else QColor(255, 255, 255, 140), 1.0))
                p.drawRoundedRect(r, 8.0, 8.0)
            if selected:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(COL_CORAL)
                p.drawEllipse(QPointF(r.left() + 12, r.center().y()), 3.0, 3.0)
            p.setPen(COL_TEXT_PRIMARY if (hovered or selected) else QColor("#374151"))
            p.drawText(
                QRect(int(r.left() + 23), int(r.top()), int(r.width() - 31), int(r.height())),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._owner.itemText(i),
            )
        p.end()


class GlassComboBox(QComboBox):
    """QComboBox with frosted-glass trigger, rotating chevron, and custom translucent glass popup."""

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

    def showPopup(self) -> None:  # noqa: N802
        if self._popup_open:
            self.hidePopup()
            return
        self._popup_open = True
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
        if self._popup_open or self.hasFocus():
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
        knob_r = 6.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 26))
        p.drawEllipse(QPointF(kx, cy + 1.0), knob_r, knob_r)
        p.setBrush(QColor(255, 255, 255, 245))
        p.setPen(QPen(COL_CORAL, 2.0))
        p.drawEllipse(QPointF(kx, cy), knob_r, knob_r)
        p.end()
