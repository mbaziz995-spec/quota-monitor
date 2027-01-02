from __future__ import annotations

import math
import os
import time
import webbrowser
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QGuiApplication,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from bridge import GeminiAppBridgeServer, load_cached_gemini_app
from codex_usage import CodexQuery
from config import APP_DIR, AppConfig, save_config
from providers import (
    AGY_INSTALL_CMD,
    AI_STUDIO_URL,
    GEMINI_APP_USAGE_URL,
    GeminiCliStatus,
    ProviderSnapshot,
    QuotaBucket,
    SilentSyncHandle,
    check_gemini_cli_status,
    fetch_antigravity_usage,
    fetch_custom_usage,
    is_chromium_browser_running,
    kill_process_tree,
    launch_silent_gemini_usage_sync,
    open_antigravity_app,
    open_codex_app,
    open_gemini_app,
    open_gemini_usage_page,
)
from settings_dialog import SettingsDialog
from widgets import (
    _WIN_TIMER_SCOPE,
    CARD_RADIUS,
    COL_TEXT_SECONDARY,
    COL_WAVE_BACK,
    COL_WAVE_CREST,
    COL_WAVE_FRONT,
    CSS_FONT_STACK,
    EXPANDED_CARD_W,
    RAIL_CARD_W,
    SHADOW_PAD,
    WAVE_FOOTER_H,
    CrispTextLabel,
    GlassButton,
    GlassContextMenu,
    HairlineDivider,
    HighRefreshAnimation,
    HoverSurface,
    ObsidianTooltip,
    QuotaToastManager,
    RailItemWidget,
    RingQuotaRow,
    SectionActionHeader,
    UtilityRow,
    VectorIconButton,
    clamp_and_snap_pos,
    compact_subtitle,
    disable_dwm_frame_and_corners,
    filter_gemini_groups,
    format_percent_text,
    frame_interval_ms,
    is_bucket_5h,
    is_bucket_weekly,
    is_fullscreen_app_active,
    make_tray_icon,
    new_animation,
    set_window_topmost,
    short_window_label,
)

EXT_DIR = APP_DIR / "gemini-bridge-ext"
APP_STALE_SEC = 180  # Minimum staleness window; scales with refresh_interval_sec.
ROW_SOURCES = ("gemini", "gemini_app", "codex", "custom")


def _time_label(ts: datetime) -> str:
    return ts.astimezone().strftime("%m-%d %H:%M:%S")


def _app_stale_sec(cfg: Optional[AppConfig] = None) -> int:
    interval = cfg.refresh_interval_sec if cfg is not None else 60
    return max(APP_STALE_SEC, interval * 3)


def _app_view(
    snap: Optional[ProviderSnapshot],
    listening: bool = True,
    cfg: Optional[AppConfig] = None,
) -> Optional[ProviderSnapshot]:
    """Keep the last successful snapshot visible across all agents, marking offline/stale as cached."""
    ts = snap.fetched_at if snap else None
    if not listening:
        if snap and snap.groups:
            return replace(snap, status="cached", message="本机同步端口不可用，点击重试")
        return ProviderSnapshot("offline", "本机同步端口不可用，点击重试", fetched_at=ts)
    if snap and snap.groups:
        age = (datetime.now(timezone.utc) - ts).total_seconds() if ts else float("inf")
        if age >= _app_stale_sec(cfg) or age < -60:
            return replace(snap, status="cached", message="数据较旧，请打开用量页同步")
    return snap


def _app_notice(snap: Optional[ProviderSnapshot], cfg: Optional[AppConfig]) -> str:
    if snap and snap.groups:
        if not _filter_app_buckets(snap.groups[0].buckets, cfg):
            period = "每周" if cfg and cfg.show_gapp_weekly else "5 小时"
            return f"尚未获取{period}额度"
        return ""
    if snap and snap.message:
        return snap.message
    return "未同步"


def pick_primary_percent(
    snapshot: Optional[ProviderSnapshot],
    gemini_app_snap: Optional[ProviderSnapshot] = None,
    metric: str = "gemini_min",
    cfg: Optional[AppConfig] = None,
    codex_snap: Optional[ProviderSnapshot] = None,
) -> Optional[float]:
    if metric.startswith("codex_"):
        if (cfg and not cfg.show_codex) or not codex_snap or codex_snap.status not in ("ok", "cached"):
            return None
        period = metric.removeprefix("codex_")
        return min((b.percent for g in codex_snap.groups for b in g.buckets
                    if period == "min" or b.window == period), default=None)
    gemini_app_snap = _app_view(gemini_app_snap, cfg=cfg)
    agy_enabled = cfg is None or cfg.show_antigravity
    gemini_groups = filter_gemini_groups(snapshot) if agy_enabled else []
    gemini_usable = bool(gemini_groups and snapshot and snapshot.status in ("ok", "cached"))
    gemini_buckets = [b for g in gemini_groups for b in g.buckets] if gemini_usable else []

    def _visible_app_buckets() -> list[QuotaBucket]:
        if cfg is not None and not cfg.show_gemini_app:
            return []
        if not (gemini_app_snap and gemini_app_snap.groups and gemini_app_snap.status in ("ok", "cached")):
            return []
        return _filter_app_buckets([b for g in gemini_app_snap.groups for b in g.buckets], cfg)

    if metric == "gapp_min":
        app_buckets = _visible_app_buckets()
        if app_buckets:
            return min(b.percent for b in app_buckets)
        if cfg is None or cfg.show_gemini_app:
            return None
    if metric == "gemini_5h":
        for b in gemini_buckets:
            if is_bucket_5h(b):
                return b.percent
    if metric == "gemini_weekly":
        for b in gemini_buckets:
            if is_bucket_weekly(b):
                return b.percent
    if gemini_buckets:
        return min(b.percent for b in gemini_buckets)
    app_buckets = _visible_app_buckets()
    if app_buckets:
        return min(b.percent for b in app_buckets)
    if not agy_enabled and cfg is not None and cfg.show_codex and codex_snap and codex_snap.status in ("ok", "cached"):
        codex_buckets = [b for g in codex_snap.groups for b in g.buckets]
        if codex_buckets:
            return min(b.percent for b in codex_buckets)
    return None


def build_tooltip(
    agy_snap: Optional[ProviderSnapshot],
    app_snap: Optional[ProviderSnapshot],
    custom_snap: Optional[ProviderSnapshot],
    cfg: Optional[AppConfig] = None,
    codex_snap: Optional[ProviderSnapshot] = None,
) -> str:
    lines: list[str] = ["额度监控"]
    if cfg is None or cfg.show_antigravity:
        gem_groups = filter_gemini_groups(agy_snap)
        if gem_groups:
            prec = bool(cfg and cfg.agy_decimal_precision)
            parts = [f"{short_window_label(b)}:{format_percent_text(b.percent, prec)}%" for b in gem_groups[0].buckets[:2]]
            suffix = "" if agy_snap.status == "ok" else "（上次数据）"
            lines.append("Antigravity " + " ".join(parts) + suffix)
        elif agy_snap and agy_snap.message:
            lines.append("Antigravity " + agy_snap.message[:26])

    if cfg is None or cfg.show_gemini_app:
        app_snap = _app_view(app_snap, cfg=cfg)
        notice = _app_notice(app_snap, cfg)
        if notice:
            lines.append("Gemini App " + notice)
        elif app_snap and app_snap.groups:
            filtered = _filter_app_buckets(app_snap.groups[0].buckets, cfg)
            if filtered:
                parts = [f"{short_window_label(b)}:{int(round(b.percent))}%" for b in filtered[:2]]
                suffix = "（上次数据）" if app_snap.status == "cached" else ""
                lines.append("Gemini App " + " ".join(parts) + suffix)

    if (cfg and cfg.show_codex) or (cfg is None and codex_snap):
        if codex_snap and codex_snap.groups:
            parts = [f"{short_window_label(b)}:{round(b.percent)}%" for b in codex_snap.groups[0].buckets]
            suffix = "（上次数据）" if codex_snap.status == "cached" else ""
            lines.append("Codex " + " ".join(parts) + suffix)
        else:
            lines.append("Codex " + (codex_snap.message[:30] if codex_snap else "读取中…"))

    if custom_snap and custom_snap.groups:
        parts = [f"{short_window_label(b)}:{int(round(b.percent))}%" for b in custom_snap.groups[0].buckets[:2]]
        lines.append("自 " + " ".join(parts))
    return "\n".join(lines)[:124]


def _filter_app_buckets(buckets: list[QuotaBucket], cfg: Optional[AppConfig]) -> list[QuotaBucket]:
    if cfg is None:
        return list(buckets)
    out = []
    for b in buckets:
        if is_bucket_5h(b):
            if cfg.show_gapp_5h:
                out.append(b)
        elif is_bucket_weekly(b):
            if cfg.show_gapp_weekly:
                out.append(b)
        else:
            out.append(b)
    return out


def _select_rail_buckets(buckets: list[QuotaBucket], mode: str) -> list[QuotaBucket]:
    if not buckets:
        return []
    if mode == "both":
        return list(buckets[:2])
    if mode == "5h":
        found = [b for b in buckets if is_bucket_5h(b)]
        return found[:1] if found else [min(buckets, key=lambda x: x.percent)]
    if mode == "weekly":
        found = [b for b in buckets if is_bucket_weekly(b)]
        return found[:1] if found else [min(buckets, key=lambda x: x.percent)]
    # "min": show the single bucket with the lowest remaining quota
    return [min(buckets, key=lambda x: x.percent)]


class FetchWorker(QThread):
    finished_fetch = Signal(object, object, object)

    def __init__(
        self,
        agy_override: str,
        custom_cmd: str,
        custom_label: str,
        check_gemini: bool,
        parent: Optional[QObject] = None,
        fetch_agy: bool = True,
    ) -> None:
        super().__init__(parent)
        self._agy_override = agy_override
        self._custom_cmd = custom_cmd
        self._custom_label = custom_label
        self._check_gemini = check_gemini
        self._fetch_agy = fetch_agy
        self.query_version = 0
        self._cancelled = False
        self._procs: list = []

    def cancel(self) -> None:
        self._cancelled = True
        for proc in list(self._procs):
            try:
                kill_process_tree(proc)
            except Exception:
                pass

    def run(self) -> None:
        if self._cancelled:
            return
        agy_snap = None
        if self._fetch_agy:
            agy_snap = fetch_antigravity_usage(
                self._agy_override,
                proc_holder=self._procs,
                cancel_check=lambda: self._cancelled,
            )
        if self._cancelled:
            return
        custom_snap = None
        if self._custom_cmd:
            custom_snap = fetch_custom_usage(self._custom_cmd, self._custom_label, proc_holder=self._procs)
        if self._cancelled:
            return
        gemini_status = check_gemini_cli_status(proc_holder=self._procs) if self._check_gemini else None
        if not self._cancelled:
            self.finished_fetch.emit(agy_snap, custom_snap, gemini_status)


class QuotaFloatingWidget(QWidget):
    """Minimal Quay light frosted glass widget with full Quay motion language:
    - No top 'Quota' title; Refresh icon aligned with 'Antigravity · Gemini'
    - Optional rippling slate-blue liquid wave cap (no text, icon, or time)
    - Smooth animated expand <-> 54px vertical rail morph (quadrant-anchored)
    - Animated ring growth, odometer rolling numerals, and frosted hover pills
    """

    refresh_requested = Signal()
    antigravity_action_requested = Signal()
    app_action_requested = Signal()
    gemini_home_requested = Signal()
    codex_action_requested = Signal()
    settings_requested = Signal()
    collapse_toggled = Signal()
    close_requested = Signal()
    quit_requested = Signal()
    position_changed = Signal(int, int)

    def __init__(self, cfg: AppConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._drag_offset: Optional[QPoint] = None
        self._snapshot: Optional[ProviderSnapshot] = None
        self._app_snapshot: Optional[ProviderSnapshot] = None
        self._codex_snapshot: Optional[ProviderSnapshot] = None
        self._custom_snapshot: Optional[ProviderSnapshot] = None
        self._gemini_status: Optional[GeminiCliStatus] = None
        self._refreshing = False
        self._phase = 0.0
        self._spin_deg = 0.0
        self._last_fracs: dict[tuple, float] = {}
        self._row_updaters: list = []
        self._refresh_btn: Optional[VectorIconButton] = None
        self._rail_tooltip = ObsidianTooltip(self)
        self._morph_anim: Optional[HighRefreshAnimation] = None
        self._fade_anim: Optional[HighRefreshAnimation] = None
        self._snap_anim: Optional[HighRefreshAnimation] = None
        self._spin_settle_anim: Optional[HighRefreshAnimation] = None
        self._vis_anim: Optional[HighRefreshAnimation] = None
        self._vis_anchor_pos: Optional[QPoint] = None
        self._vis_hiding = False
        self._anim_card_rect: Optional[QRectF] = None
        self._pending_rebuild = False
        self._layout_key: Optional[tuple] = None
        self._ring_rows: dict[tuple, RingQuotaRow] = {}
        self._rail_items: dict[str, RailItemWidget] = {}
        self._rail_app_items: dict[str, RailItemWidget] = {}
        self._rail_codex_items: dict[str, RailItemWidget] = {}

        self.setStyleSheet(
            f"""
            QWidget {{
                font-family: {CSS_FONT_STACK};
                font-size: 12px;
                font-weight: 400;
                color: #1A1D21;
                background: transparent;
            }}
            """
        )

        self._outer = QVBoxLayout(self)
        self._outer.setSpacing(0)

        self._content_host = HoverSurface()
        self._content_lay = QVBoxLayout(self._content_host)
        self._content_lay.setContentsMargins(0, 0, 0, 0)
        self._content_lay.setSpacing(2)
        self._outer.addWidget(self._content_host)

        self._wave_timer = QTimer(self)
        self._wave_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._wave_timer.timeout.connect(self._tick_animation)
        self._wave_timer_hi_res = False
        self._last_wave_t = time.perf_counter()

        self._fullscreen_suppressed = False
        self._fullscreen_timer = QTimer(self)
        self._fullscreen_timer.timeout.connect(self._check_fullscreen_topmost)

        self.apply_window_flags()
        self.rebuild(force=True)
        self._restore_position()

    def _sync_fullscreen_guard(self) -> None:
        if os.name == "nt" and self._cfg.always_on_top and self.isVisible():
            if not self._fullscreen_timer.isActive():
                self._fullscreen_timer.start(400)
        else:
            if self._fullscreen_timer.isActive():
                self._fullscreen_timer.stop()
            self._fullscreen_suppressed = False

    def _check_fullscreen_topmost(self) -> None:
        if not self._cfg.always_on_top or not self.isVisible() or self._vis_hiding:
            self._fullscreen_suppressed = False
            return
        fs_active = is_fullscreen_app_active(self)
        if fs_active and not self._fullscreen_suppressed:
            self._fullscreen_suppressed = True
            self._rail_tooltip.hide()
            set_window_topmost(self, False, send_to_back=True)
        elif not fs_active and self._fullscreen_suppressed:
            self._fullscreen_suppressed = False
            set_window_topmost(self, True)

    def _sync_wave_timer(self) -> None:
        need = self._refreshing or self._cfg.show_wave_footer
        if need and self.isVisible():
            interval = frame_interval_ms()
            if not self._wave_timer.isActive() or self._wave_timer.interval() != interval:
                if not self._wave_timer_hi_res:
                    _WIN_TIMER_SCOPE.acquire()
                    self._wave_timer_hi_res = True
                self._last_wave_t = time.perf_counter()
                self._wave_timer.start(interval)
        else:
            if self._wave_timer.isActive():
                self._wave_timer.stop()
            if self._wave_timer_hi_res:
                self._wave_timer_hi_res = False
                _WIN_TIMER_SCOPE.release()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        disable_dwm_frame_and_corners(self)
        self._sync_wave_timer()
        self._sync_fullscreen_guard()
        self._check_fullscreen_topmost()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._rail_tooltip.hide()
        if self._wave_timer.isActive():
            self._wave_timer.stop()
        if self._wave_timer_hi_res:
            self._wave_timer_hi_res = False
            _WIN_TIMER_SCOPE.release()
        if self._fullscreen_timer.isActive():
            self._fullscreen_timer.stop()
        self._fullscreen_suppressed = False
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        if self._cfg.display_mode != "floating" and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.close_requested.emit()
            return
        event.accept()
        self.close_requested.emit()

    def _card_rect(self) -> QRectF:
        if self._anim_card_rect is not None:
            return self._anim_card_rect
        return QRectF(
            SHADOW_PAD,
            SHADOW_PAD,
            self.width() - SHADOW_PAD * 2,
            self.height() - SHADOW_PAD * 2,
        )

    def _tick_animation(self) -> None:
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_wave_t))
        self._last_wave_t = now
        card = self._card_rect()
        if self._refreshing:
            self._spin_deg = (self._spin_deg + 360.0 * dt) % 360.0
            if self._refresh_btn is not None:
                self._refresh_btn.set_rotation(self._spin_deg)
        if not self._cfg.show_wave_footer:
            return
        self._phase += 1.65 * dt
        if self._anim_card_rect is not None:
            return
        wave_top = int(card.bottom() - WAVE_FOOTER_H - 12)
        self.update(0, max(0, wave_top), self.width(), self.height() - max(0, wave_top))

    def apply_window_flags(self) -> None:
        self._fullscreen_suppressed = False
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.Tool
        )
        if self._cfg.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        if was_visible:
            self.show()
            disable_dwm_frame_and_corners(self)
        self._sync_fullscreen_guard()
        self._check_fullscreen_topmost()
        self.update()

    def _restore_position(self) -> None:
        if self._cfg.window_x is not None and self._cfg.window_y is not None:
            cx, cy = clamp_and_snap_pos(self._cfg.window_x, self._cfg.window_y, self.width(), self.height(), snap=False)
            self.move(cx, cy)
            return
        screen = QGuiApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            cx, cy = clamp_and_snap_pos(geo.right() - self.width(), geo.top() + 24, self.width(), self.height(), snap=True)
            self.move(cx, cy)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        card = self._card_rect()
        op = max(0.65, min(1.0, self._cfg.opacity))

        for spread, alpha, dy in (
            (9, 4, 4),
            (6, 7, 3),
            (3.5, 10, 2),
            (1.5, 12, 1),
        ):
            sr = card.adjusted(-spread, -spread + dy, spread, spread + dy)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(sr, CARD_RADIUS + spread * 0.45, CARD_RADIUS + spread * 0.45)

        clip = QPainterPath()
        clip.addRoundedRect(card, CARD_RADIUS, CARD_RADIUS)
        p.save()
        p.setClipPath(clip)

        base = QLinearGradient(card.topLeft(), card.bottomLeft())
        base.setColorAt(0.0, QColor(248, 250, 252, int(round(245 * op))))
        base.setColorAt(0.55, QColor(244, 247, 250, int(round(240 * op))))
        base.setColorAt(1.0, QColor(232, 239, 245, int(round(242 * op))))
        p.fillPath(clip, base)

        glow_center = QPointF(card.right() + (18 if not self._cfg.collapsed else 8), card.top() + card.height() * 0.56)
        glow_r = card.width() * (0.95 if not self._cfg.collapsed else 1.6)
        glow = QRadialGradient(glow_center, glow_r)
        glow.setColorAt(0.0, QColor(250, 138, 92, int(round(94 * op))))
        glow.setColorAt(0.45, QColor(250, 174, 138, int(round(44 * op))))
        glow.setColorAt(1.0, QColor(250, 174, 138, 0))
        p.fillRect(card, glow)

        cool = QRadialGradient(QPointF(card.left() + 10, card.bottom() - 28), card.width() * 0.9)
        cool.setColorAt(0.0, QColor(175, 198, 214, int(round(48 * op))))
        cool.setColorAt(1.0, QColor(175, 198, 214, 0))
        p.fillRect(card, cool)

        # Pure minimal liquid wave cap (optional via show_wave_footer)
        if self._cfg.show_wave_footer:
            self._paint_tide_wave(p, card)
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 225), 1.3))
        p.drawRoundedRect(card.adjusted(0.8, 0.8, -0.8, -0.8), CARD_RADIUS - 0.8, CARD_RADIUS - 0.8)
        p.setPen(QPen(QColor(15, 23, 42, 24), 1.0))
        p.drawRoundedRect(card, CARD_RADIUS, CARD_RADIUS)
        p.end()

    def _paint_tide_wave(self, p: QPainter, card: QRectF) -> None:
        h_wave = WAVE_FOOTER_H if card.width() > 120 else 28
        base_y = card.bottom() - h_wave + 4
        amp = 2.6 if card.width() > 120 else 1.8
        steps = 36

        back = QPainterPath()
        back.moveTo(card.left(), card.bottom() + 2)
        for i in range(steps + 1):
            t = i / steps
            x = card.left() + t * card.width()
            y = base_y + 1.5 + math.sin(t * math.pi * 2.0 + self._phase * 0.8 + 1.3) * (amp * 0.85)
            back.lineTo(x, y)
        back.lineTo(card.right(), card.bottom() + 2)
        back.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(COL_WAVE_BACK)
        p.drawPath(back)

        crest = QPainterPath()
        front = QPainterPath()
        front.moveTo(card.left(), card.bottom() + 2)
        for i in range(steps + 1):
            t = i / steps
            x = card.left() + t * card.width()
            y = base_y + 3.0 + math.sin(t * math.pi * 1.9 + self._phase) * amp
            front.lineTo(x, y)
            if i == 0:
                crest.moveTo(x, y)
            else:
                crest.lineTo(x, y)
        front.lineTo(card.right(), card.bottom() + 2)
        front.closeSubpath()
        p.setBrush(COL_WAVE_FRONT)
        p.drawPath(front)

        p.setPen(QPen(COL_WAVE_CREST, 1.35))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(crest)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._snap_anim is not None:
                self._snap_anim.stop()
            if self._vis_anim is not None:
                self._clear_vis_anim()
                self.setWindowOpacity(1.0)
                self._vis_anchor_pos = None
                self._vis_hiding = False
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._rail_tooltip.hide()
            raw = event.globalPosition().toPoint() - self._drag_offset
            cx, cy = clamp_and_snap_pos(raw.x(), raw.y(), self.width(), self.height(), snap=False)
            self.move(cx, cy)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton and self._cfg.collapsed:
            self.collapse_toggled.emit()
            event.accept()
            return
        if self._drag_offset is not None:
            self._drag_offset = None
            cur_x, cur_y = self.x(), self.y()
            tx, ty = clamp_and_snap_pos(cur_x, cur_y, self.width(), self.height(), snap=True)
            if tx != cur_x or ty != cur_y:
                anim = new_animation(self, "_snap_anim")
                anim.setDuration(150)
                anim.setStartValue(0.0)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.valueChanged.connect(
                    lambda t: self.move(
                        int(round(cur_x + (tx - cur_x) * float(t))),
                        int(round(cur_y + (ty - cur_y) * float(t))),
                    )
                )
                anim.finished.connect(lambda: self.position_changed.emit(self.x(), self.y()))
                anim.start()
            else:
                self.position_changed.emit(cur_x, cur_y)
            event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= SHADOW_PAD + 40:
            self.collapse_toggled.emit()
            event.accept()

    def is_morphing(self) -> bool:
        return self._anim_card_rect is not None

    def _clear_vis_anim(self) -> None:
        if self._vis_anim is not None:
            self._vis_anim.stop()
            self._vis_anim.deleteLater()
            self._vis_anim = None

    def animate_show(self, duration_ms: int = 220, dy: int = 12) -> None:
        """240Hz smooth float-in + fade when restoring the floating widget from tray."""
        self._clear_vis_anim()
        anchor = QPoint(self._vis_anchor_pos) if self._vis_anchor_pos is not None else self.pos()
        self._vis_anchor_pos = QPoint(anchor)
        self._vis_hiding = False
        if not self.isVisible():
            start_pos = QPoint(anchor.x(), anchor.y() + dy)
            start_op = 0.0
            self.move(start_pos)
            self.setWindowOpacity(0.0)
            self.show()
        else:
            start_pos = self.pos()
            start_op = self.windowOpacity()
        self.raise_()

        anim = new_animation(self, "_vis_anim")
        anim.setDuration(duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(val: float) -> None:
            t = float(val)
            self.setWindowOpacity(max(0.0, min(1.0, start_op + (1.0 - start_op) * t)))
            self.move(
                int(round(start_pos.x() + (anchor.x() - start_pos.x()) * t)),
                int(round(start_pos.y() + (anchor.y() - start_pos.y()) * t)),
            )

        def _done() -> None:
            self.setWindowOpacity(1.0)
            self.move(anchor)
            self._vis_anchor_pos = None
            self._clear_vis_anim()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        anim.start()

    def animate_hide(self, duration_ms: int = 190, dy: int = 12, on_done=None) -> None:
        """240Hz smooth fade + descend when hiding to tray or exiting (restores exact position after hide)."""
        self._rail_tooltip.hide()
        if self._morph_anim is not None or self._fade_anim is not None or self._anim_card_rect is not None:
            if self._morph_anim is not None:
                self._morph_anim.stop()
                self._morph_anim.deleteLater()
                self._morph_anim = None
            if self._fade_anim is not None:
                self._fade_anim.stop()
                self._fade_anim.deleteLater()
                self._fade_anim = None
            self._anim_card_rect = None
            self._content_host.setGraphicsEffect(None)
            self._content_host.setVisible(True)
            self.rebuild(force=True)
        if not self.isVisible():
            self._clear_vis_anim()
            self._vis_hiding = False
            if callable(on_done):
                on_done()
            return
        self._clear_vis_anim()
        anchor = QPoint(self._vis_anchor_pos) if self._vis_anchor_pos is not None else self.pos()
        self._vis_anchor_pos = QPoint(anchor)
        self._vis_hiding = True
        start_pos = self.pos()
        end_pos = QPoint(anchor.x(), anchor.y() + dy)
        start_op = self.windowOpacity()

        anim = new_animation(self, "_vis_anim")
        anim.setDuration(duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InCubic)

        def _step(val: float) -> None:
            t = float(val)
            self.setWindowOpacity(max(0.0, min(1.0, start_op * (1.0 - t))))
            self.move(
                int(round(start_pos.x() + (end_pos.x() - start_pos.x()) * t)),
                int(round(start_pos.y() + (end_pos.y() - start_pos.y()) * t)),
            )

        def _done() -> None:
            self.hide()
            self.move(anchor)
            self.setWindowOpacity(1.0)
            self._vis_anchor_pos = None
            self._vis_hiding = False
            self._clear_vis_anim()
            if callable(on_done):
                on_done()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        anim.start()

    def set_refreshing(self, refreshing: bool) -> None:
        if self._spin_settle_anim is not None:
            self._spin_settle_anim.stop()
            self._spin_settle_anim.deleteLater()
            self._spin_settle_anim = None
        self._refreshing = refreshing
        self._sync_wave_timer()
        if not refreshing and self._spin_deg > 0.5:
            # Ease symmetrically to next 180° multiple (matches dual-arc refresh icon!)
            start = self._spin_deg
            target = ((int(start) // 180) + 1) * 180.0
            anim = new_animation(self, "_spin_settle_anim")
            anim.setDuration(260)
            anim.setStartValue(start)
            anim.setEndValue(target)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)

            def _step(deg) -> None:
                self._spin_deg = float(deg) % 360.0
                if self._refresh_btn is not None:
                    self._refresh_btn.set_rotation(self._spin_deg)

            def _done() -> None:
                self._spin_deg = 0.0
                if self._refresh_btn is not None:
                    self._refresh_btn.set_rotation(0.0)

            anim.valueChanged.connect(_step)
            anim.finished.connect(_done)
            anim.start()
        elif not refreshing:
            self._spin_deg = 0.0
            if self._refresh_btn is not None:
                self._refresh_btn.set_rotation(0.0)

    def _show_refresh_context_menu(self, global_pos: QPoint) -> None:
        self._rail_tooltip.hide()
        menu = GlassContextMenu(opacity=self._cfg.opacity, parent=self)
        menu.add_action("sidebar", "收起为竖条", self.collapse_toggled.emit)
        menu.add_action("settings", "打开设置…", self.settings_requested.emit)
        menu.add_separator()
        if self._cfg.display_mode != "floating" and QSystemTrayIcon.isSystemTrayAvailable():
            menu.add_action("close", "隐藏到托盘", self.close_requested.emit)
        menu.add_action("close", "退出", self.quit_requested.emit)
        menu.popup_at(global_pos)

    def _build_refresh_tooltip(self) -> str:
        lines: list[str] = ["点击同步刷新（右键更多选项）"]
        if self._cfg.show_antigravity:
            if self._snapshot and self._snapshot.fetched_at and (self._snapshot.groups or self._snapshot.status == "summary"):
                lines.append(f"Antigravity 最近成功：{_time_label(self._snapshot.fetched_at)}")
                if self._snapshot.status not in ("ok", "summary", "init", "") and self._snapshot.message:
                    lines.append(f"Antigravity 显示上次数据：{self._snapshot.message[:60]}")
            elif self._snapshot and self._snapshot.status not in ("ok", "summary", "init", "") and self._snapshot.message:
                lines.append(f"Antigravity 异常：{self._snapshot.message[:60]}")
        if self._cfg.show_gemini_app:
            if self._app_snapshot and self._app_snapshot.fetched_at:
                lines.append(f"Gemini App 页面采集：{_time_label(self._app_snapshot.fetched_at)}")
                if self._app_snapshot.status == "cached" and self._app_snapshot.message:
                    lines.append(f"Gemini App 显示上次数据：{self._app_snapshot.message[:60]}")
            notice = _app_notice(self._app_snapshot, self._cfg)
            if notice:
                lines.append("Gemini App " + notice)
        if self._cfg.show_codex:
            snap = self._codex_snapshot
            if snap and snap.fetched_at:
                lines.append(f"Codex 最近成功：{_time_label(snap.fetched_at)}")
                if snap.status == "cached":
                    lines.append(f"Codex 显示上次数据：{snap.message}")
            else:
                lines.append("Codex " + (snap.message if snap else "读取中…"))
        return "\n".join(lines)

    def _update_refresh_tooltip(self) -> None:
        if self._refresh_btn is not None:
            self._refresh_btn.setToolTip(self._build_refresh_tooltip())

    def _row_specs(self, source: str):
        if source == "gemini":
            groups = filter_gemini_groups(self._snapshot) if self._cfg.show_antigravity else []
        elif source == "gemini_app":
            groups = self._app_snapshot.groups if self._app_snapshot and self._cfg.show_gemini_app else []
        elif source == "codex":
            groups = self._codex_snapshot.groups if self._codex_snapshot and self._cfg.show_codex else []
        else:
            groups = self._custom_snapshot.groups if self._custom_snapshot else []
        for gi, group in enumerate(groups):
            buckets = _filter_app_buckets(group.buckets, self._cfg) if source == "gemini_app" else group.buckets
            for bi, bucket in enumerate(buckets):
                # Source + group + position disambiguate even duplicate or generated IDs.
                key = (source, gi, bi, bucket.bucket_id)
                label = short_window_label(bucket)
                title = f"{group.name} · {label}" if source == "custom" else f"{label}限额"
                yield key, bucket, title

    def _sync_rows(self, source: str, create: bool) -> None:
        is_app = source == "gemini_app"
        reset = not is_app or self._cfg.show_gapp_reset
        decimal = source == "gemini" and self._cfg.agy_decimal_precision
        snap = {"gemini": self._snapshot, "gemini_app": self._app_snapshot, "codex": self._codex_snapshot}.get(source)
        status = snap.status if snap else "ok"
        for key, bucket, title in self._row_specs(source):
            if create:
                row = RingQuotaRow(bucket, source, status, title, is_app=is_app, show_reset=reset,
                                   decimal_mode=decimal, start_fraction=self._last_fracs.get(key))
                self._ring_rows[key] = row
                self._content_lay.addWidget(row)
                self._row_updaters.append(row.update_countdown)
            else:
                self._ring_rows[key].set_bucket(bucket, status, reset, decimal_mode=decimal)
            self._last_fracs[key] = bucket.remaining_fraction

    def _compute_layout_key(self) -> tuple:
        cfg = self._cfg
        agy = self._snapshot
        custom = self._custom_snapshot
        cli = self._gemini_status
        return (
            cfg.collapsed, cfg.show_wave_footer, cfg.show_antigravity, cfg.rail_agy_metric, cfg.rail_gapp_metric,
            cfg.agy_decimal_precision, cfg.show_gemini_app, cfg.show_gapp_5h, cfg.show_gapp_weekly,
            cfg.show_gapp_reset, cfg.show_gemini_panel,
            cfg.show_codex, cfg.rail_codex_metric,
            self._codex_snapshot.message if cfg.show_codex and self._codex_snapshot and not self._codex_snapshot.groups else "",
            (cli.installed, cli.version) if cfg.show_gemini_panel and cli else None,
            (agy.status, agy.message, agy.summary_text) if cfg.show_antigravity and agy and not filter_gemini_groups(agy) else None,
            (custom.status, custom.message, custom.summary_text) if custom else None,
            _app_notice(self._app_snapshot, cfg) if cfg.show_gemini_app else None,
            tuple((key, title) for source in ROW_SOURCES
                  for key, _, title in self._row_specs(source)),
        )

    def update_data(
        self,
        agy_snap: Optional[ProviderSnapshot],
        app_snap: Optional[ProviderSnapshot],
        custom_snap: Optional[ProviderSnapshot],
        gemini_status: Optional[GeminiCliStatus],
        codex_snap: Optional[ProviderSnapshot] = None,
    ) -> None:
        self._snapshot = agy_snap
        self._codex_snapshot = codex_snap
        self._app_snapshot = _app_view(app_snap, cfg=self._cfg)
        self._custom_snapshot = custom_snap
        self._gemini_status = gemini_status

        if self.is_morphing():
            self._pending_rebuild = True
            return

        # In-place animated update for BOTH expanded and collapsed rail modes -> ZERO flicker on refresh!
        new_key = self._compute_layout_key()
        if new_key == self._layout_key:
            if not self._cfg.collapsed:
                for source in ROW_SOURCES:
                    self._sync_rows(source, create=False)
                self._update_refresh_tooltip()
                return
            self._sync_rail(create=False)
            return

        self.rebuild(force=True)

    def update_countdowns(self) -> None:
        now = datetime.now(timezone.utc)
        for fn in self._row_updaters:
            fn(now)

    def animate_collapse_toggle(self, on_done=None) -> None:
        """Zero-ghost stationary-canvas morph anchored by screen quadrant (left/right & top/bottom)."""
        self._rail_tooltip.hide()
        if self._morph_anim is not None:
            self._morph_anim.stop()
        if self._fade_anim is not None:
            self._fade_anim.stop()

        start_x, start_y = self.x(), self.y()
        start_w, start_h = self.width(), self.height()

        center = QPoint(start_x + start_w // 2, start_y + start_h // 2)
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            anchor_to_right = center.x() >= avail.center().x()
            anchor_to_bottom = center.y() >= avail.center().y()
        else:
            avail = None
            anchor_to_right = True
            anchor_to_bottom = False

        anchor_left = start_x
        anchor_right = start_x + start_w
        anchor_top = start_y
        anchor_bottom = start_y + start_h

        def _compute_target_origin(tw: int, th: int) -> tuple[int, int]:
            tx = (anchor_right - tw) if anchor_to_right else anchor_left
            ty = (anchor_bottom - th) if anchor_to_bottom else anchor_top
            return clamp_and_snap_pos(tx, ty, tw, th, snap=False)

        fade_fx = QGraphicsOpacityEffect(self._content_host)
        fade_fx.setOpacity(1.0)
        self._content_host.setGraphicsEffect(fade_fx)

        fade_out = new_animation(self, "_fade_anim")
        fade_out.setDuration(85)
        fade_out.setStartValue(1.0)
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.Type.OutQuad)
        fade_out.valueChanged.connect(lambda v: fade_fx.setOpacity(float(v)))

        def _after_fade_out() -> None:
            self._content_host.setVisible(False)
            self._content_host.setGraphicsEffect(None)

            self.rebuild(force=True, skip_size=True)
            target_w = (RAIL_CARD_W if self._cfg.collapsed else EXPANDED_CARD_W) + SHADOW_PAD * 2
            m = self._outer.contentsMargins()
            self._content_lay.activate()
            target_h = self._content_lay.sizeHint().height() + m.top() + m.bottom()
            end_x, end_y = _compute_target_origin(target_w, target_h)

            # Union bounding rect so the OS HWND stays 100% STATIONARY during the morph -> ZERO ghosting!
            u_left = min(start_x, end_x)
            u_top = min(start_y, end_y)
            u_right = max(start_x + start_w, end_x + target_w)
            u_bottom = max(start_y + start_h, end_y + target_h)

            start_card = QRectF(
                start_x - u_left + SHADOW_PAD,
                start_y - u_top + SHADOW_PAD,
                start_w - SHADOW_PAD * 2,
                start_h - SHADOW_PAD * 2,
            )
            end_card = QRectF(
                end_x - u_left + SHADOW_PAD,
                end_y - u_top + SHADOW_PAD,
                target_w - SHADOW_PAD * 2,
                target_h - SHADOW_PAD * 2,
            )

            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self._anim_card_rect = QRectF(start_card)
            self.setGeometry(u_left, u_top, u_right - u_left, u_bottom - u_top)
            self.update()

            morph = new_animation(self, "_morph_anim")
            morph.setDuration(280)
            morph.setStartValue(0.0)
            morph.setEndValue(1.0)
            morph.setEasingCurve(QEasingCurve.Type.InOutCubic)

            def _step(t: float) -> None:
                self._anim_card_rect = QRectF(
                    start_card.x() + (end_card.x() - start_card.x()) * t,
                    start_card.y() + (end_card.y() - start_card.y()) * t,
                    start_card.width() + (end_card.width() - start_card.width()) * t,
                    start_card.height() + (end_card.height() - start_card.height()) * t,
                )
                self.update()

            def _done() -> None:
                self._anim_card_rect = None
                self.setGeometry(end_x, end_y, target_w, target_h)
                self.setFixedWidth(target_w)
                self._content_host.setVisible(True)
                self._content_lay.activate()
                self._outer.activate()
                self.update()

                if self._pending_rebuild:
                    self._pending_rebuild = False
                    self.update_data(self._snapshot, self._app_snapshot, self._custom_snapshot,
                                     self._gemini_status, self._codex_snapshot)

                in_fx = QGraphicsOpacityEffect(self._content_host)
                in_fx.setOpacity(0.0)
                self._content_host.setGraphicsEffect(in_fx)

                fade_in = new_animation(self, "_fade_anim")
                fade_in.setDuration(170)
                fade_in.setStartValue(0.0)
                fade_in.setEndValue(1.0)
                fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)
                fade_in.valueChanged.connect(lambda v: in_fx.setOpacity(float(v)))

                def _clear_fx() -> None:
                    self._content_host.setGraphicsEffect(None)
                    if on_done is not None:
                        on_done(self.x(), self.y())

                fade_in.finished.connect(_clear_fx)
                fade_in.start()

            morph.valueChanged.connect(_step)
            morph.finished.connect(_done)
            morph.start()

        fade_out.finished.connect(_after_fade_out)
        fade_out.start()

    def _clear_content(self) -> None:
        self._rail_tooltip.hide()
        self._row_updaters.clear()
        self._ring_rows.clear()
        self._rail_items.clear()
        self._rail_app_items.clear()
        self._rail_codex_items.clear()
        self._refresh_btn = None
        while self._content_lay.count():
            item = self._content_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _copy_install_cmd(self) -> None:
        QApplication.clipboard().setText(AGY_INSTALL_CMD)

    def _open_ext_dir(self) -> None:
        if os.name == "nt" and EXT_DIR.exists():
            os.startfile(str(EXT_DIR))
        else:
            webbrowser.open(GEMINI_APP_USAGE_URL)

    def _rebuild_rail(self) -> None:
        bot_pad = 28 if self._cfg.show_wave_footer else 10
        self._outer.setContentsMargins(SHADOW_PAD + 7, SHADOW_PAD + 10, SHADOW_PAD + 7, SHADOW_PAD + bot_pad)
        self._content_lay.setSpacing(5)
        self.setToolTip("")

        self._sync_rail(create=True)

    def _sync_rail(self, create: bool) -> None:
        cfg = self._cfg
        rendered_any = False
        if cfg.show_antigravity:
            groups = filter_gemini_groups(self._snapshot)
            self._rail_section("gemini", "Antigravity", self._rail_items, self._snapshot,
                               groups[0].buckets if groups else [], cfg.rail_agy_metric, create,
                               add_divider=False)
            rendered_any = True
        if cfg.show_gemini_app and (cfg.show_gapp_5h or cfg.show_gapp_weekly):
            app = self._app_snapshot
            buckets = _filter_app_buckets(app.groups[0].buckets, cfg) if app and app.groups else []
            self._rail_section("gemini_app", "Gemini App", self._rail_app_items, app,
                               buckets, cfg.rail_gapp_metric, create, add_divider=rendered_any)
            rendered_any = True
        if cfg.show_codex:
            codex = self._codex_snapshot
            buckets = codex.groups[0].buckets if codex and codex.groups else []
            self._rail_section("codex", "Codex", self._rail_codex_items, codex,
                               buckets, cfg.rail_codex_metric, create, add_divider=rendered_any)
            rendered_any = True
        if not rendered_any and create:
            item = RailItemWidget(
                self._rail_tooltip,
                "额度监控",
                "已关闭所有额度显示 · 点击打开设置",
                icon_kind="settings",
                clickable=True,
            )
            item.clicked.connect(self.settings_requested.emit)
            self._content_lay.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)

    def _rail_section(self, source: str, name: str, items: dict[str, RailItemWidget],
                      snap: Optional[ProviderSnapshot], buckets: list[QuotaBucket],
                      mode: str, create: bool, add_divider: bool = False) -> None:
        is_app = source == "gemini_app"
        if create and add_divider:
            self._content_lay.addWidget(HairlineDivider())
        if not buckets:
            if create:
                if is_app:
                    if snap and snap.status == "offline":
                        notice = "本机同步端口不可用 · 点击重试并打开 Gemini"
                    else:
                        notice = f"{_app_notice(snap, self._cfg)} · 点击打开 Gemini"
                else:
                    notice = (snap.message[:42] if snap and snap.message else "等待数据") + " · 点击展开"
                item = RailItemWidget(self._rail_tooltip, name, notice,
                                      icon_kind=source if is_app else "alert", clickable=True)
                if is_app:
                    item.clicked.connect(self.gemini_home_requested.emit)
                else:
                    item.clicked.connect(self.collapse_toggled.emit)
                self._content_lay.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)
            return

        decimal = source == "gemini" and self._cfg.agy_decimal_precision
        show_reset = not is_app or self._cfg.show_gapp_reset

        def detail(bucket: QuotaBucket, now=None) -> str:
            remaining = format_percent_text(bucket.percent, decimal)
            used = format_percent_text(100 - float(remaining), decimal)
            usage = f"已用 {used}% · 剩余 {remaining}%"
            if snap and snap.status != "ok":
                stamp = _time_label(snap.fetched_at) if snap.fetched_at else ""
                suffix = f"上次数据 {stamp}".rstrip()
                if is_app:
                    suffix += " · 点击打开 Gemini"
                return f"{usage} · {suffix}"
            return f"{usage} · {compact_subtitle(bucket, now)}" if show_reset else usage

        status = snap.status if snap else "ok"
        selected = _select_rail_buckets(buckets, mode)
        for bucket in selected:
            label = f"{name} · {short_window_label(bucket)}"
            key = ("rail", source, bucket.bucket_id)
            if create:
                item = RailItemWidget(
                    self._rail_tooltip, label, detail(bucket), bucket=bucket, icon_kind=source,
                    is_app=is_app, clickable=True, status=status,
                    start_fraction=self._last_fracs.get(key, bucket.remaining_fraction),
                )
                if source == "gemini":
                    item.clicked.connect(self.antigravity_action_requested.emit)
                elif is_app:
                    item.clicked.connect(self.gemini_home_requested.emit)
                elif source == "codex":
                    item.clicked.connect(self.codex_action_requested.emit)
                item.update_tip_detail(detail(bucket))
                self._content_lay.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)
            else:
                item = items.get(bucket.bucket_id)
                if item is None and len(selected) == len(items) == 1:
                    # The minimum can switch windows without changing the layout.
                    _, item = items.popitem()
                if item is None:
                    continue
                item.set_bucket(bucket, label, detail(bucket), status)
            if show_reset:
                item.detail_formatter = detail
                if create:
                    self._row_updaters.append(item.update_countdown)
            items[bucket.bucket_id] = item
            self._last_fracs[key] = bucket.remaining_fraction

    def _create_refresh_button(self) -> VectorIconButton:
        btn = VectorIconButton("refresh", self._build_refresh_tooltip(), size=22)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        btn.customContextMenuRequested.connect(
            lambda pos: self._show_refresh_context_menu(btn.mapToGlobal(pos))
        )
        btn.clicked.connect(self.refresh_requested.emit)
        self._refresh_btn = btn
        return btn

    def _make_top_header_with_refresh(self, left_widget: QWidget) -> QWidget:
        hdr = QWidget()
        hdr.setFixedHeight(24)
        h_lay = QHBoxLayout(hdr)
        h_lay.setContentsMargins(0, 0, 2, 0)
        h_lay.setSpacing(4)
        h_lay.addWidget(left_widget, 1)
        h_lay.addWidget(self._create_refresh_button(), 0, Qt.AlignmentFlag.AlignVCenter)
        return hdr

    def _rebuild_expanded(self) -> None:
        bot_pad = (WAVE_FOOTER_H + 6) if self._cfg.show_wave_footer else 10
        self._outer.setContentsMargins(SHADOW_PAD + 11, SHADOW_PAD + 11, SHADOW_PAD + 11, SHADOW_PAD + bot_pad)
        self._content_lay.setSpacing(2)
        self.setToolTip("")

        first_section = True

        # Section 1: Antigravity · Gemini (optional via show_antigravity)
        if self._cfg.show_antigravity:
            self._content_lay.addWidget(
                self._make_top_header_with_refresh(
                    CrispTextLabel("Antigravity · Gemini", pixel_size=12, color="#7D8796", height=24, left_pad=9)
                )
            )
            first_section = False

            snap = self._snapshot
            gem_groups = filter_gemini_groups(snap)

            if gem_groups:
                self._sync_rows("gemini", create=True)
            elif snap and snap.status == "not_installed":
                box = QWidget()
                b_lay = QVBoxLayout(box)
                b_lay.setContentsMargins(8, 6, 8, 10)
                b_lay.setSpacing(8)
                msg = QLabel("未检测到 Antigravity CLI (agy)。安装并登录后自动显示 Gemini 额度。")
                msg.setWordWrap(True)
                msg.setStyleSheet("color: #4B5563; font-size: 12px;")
                b_lay.addWidget(msg)
                btns = QHBoxLayout()
                btns.setSpacing(8)
                cp = GlassButton("复制安装命令", variant="accent", height=30, min_width=102, radius=9.0)
                cp.clicked.connect(self._copy_install_cmd)
                btns.addWidget(cp)
                btns.addStretch()
                b_lay.addLayout(btns)
                self._content_lay.addWidget(box)
            elif snap and snap.status == "summary":
                lbl = QLabel(snap.summary_text)
                lbl.setWordWrap(True)
                lbl.setStyleSheet("color: #374151; font-size: 12px; padding: 6px 8px 10px 8px;")
                self._content_lay.addWidget(lbl)
            elif snap:
                box = QWidget()
                b_lay = QVBoxLayout(box)
                b_lay.setContentsMargins(8, 4, 8, 8)
                b_lay.setSpacing(6)
                lbl = QLabel(snap.message or "暂时无法获取额度")
                lbl.setWordWrap(True)
                lbl.setStyleSheet("color: #C0392B; font-size: 12px;")
                b_lay.addWidget(lbl)
                self._content_lay.addWidget(box)
            else:
                self._content_lay.addWidget(
                    CrispTextLabel("正在读取实时额度…", pixel_size=12, color="#7B8492", height=28, left_pad=9)
                )

        # Section 2: Gemini App (experimental, disabled by default)
        if self._cfg.show_gemini_app and (self._cfg.show_gapp_5h or self._cfg.show_gapp_weekly):
            if not first_section:
                self._content_lay.addWidget(HairlineDivider())
            has_app_data = bool(self._app_snapshot and self._app_snapshot.groups)
            gapp_hdr = SectionActionHeader(
                "Gemini App",
                "刷新用量页" if has_app_data else "打开用量页",
                tooltip=(
                    "静默刷新 Gemini App 额度，获取读数后自动关闭用量页"
                    if has_app_data
                    else "在浏览器打开 gemini.google.com/usage 并在同步后自动关闭"
                ),
                accent=QColor("#7D8796"),
            )
            gapp_hdr.clicked.connect(self.app_action_requested.emit)
            if first_section:
                self._content_lay.addWidget(self._make_top_header_with_refresh(gapp_hdr))
                first_section = False
            else:
                self._content_lay.addWidget(gapp_hdr)

            notice = _app_notice(self._app_snapshot, self._cfg)
            if has_app_data and not notice:
                self._sync_rows("gemini_app", create=True)
            elif self._app_snapshot and notice:
                msg = QLabel(notice)
                msg.setWordWrap(True)
                msg.setStyleSheet("color: #9A421D; padding: 3px 8px;")
                self._content_lay.addWidget(msg)
            else:
                ext_row = UtilityRow(
                    "folder",
                    "配套浏览器扩展",
                    "打开目录",
                    tooltip="加载 gemini-bridge-ext 到 Chrome/Edge，打开 /usage 后自动同步",
                    clickable=True,
                    accent_color=COL_TEXT_SECONDARY,
                )
                ext_row.clicked.connect(self._open_ext_dir)
                self._content_lay.addWidget(ext_row)

        if self._cfg.show_codex:
            if not first_section:
                self._content_lay.addWidget(HairlineDivider())
            codex_lbl = CrispTextLabel("Codex", pixel_size=12, color="#7D8796", height=24, left_pad=9)
            if first_section:
                self._content_lay.addWidget(self._make_top_header_with_refresh(codex_lbl))
                first_section = False
            else:
                self._content_lay.addWidget(codex_lbl)
            if self._codex_snapshot and self._codex_snapshot.groups:
                self._sync_rows("codex", create=True)
            else:
                msg = QLabel(self._codex_snapshot.message if self._codex_snapshot else "正在读取 Codex 额度…")
                msg.setWordWrap(True)
                color = "#9A421D" if self._codex_snapshot else "#7B8492"
                msg.setStyleSheet(f"color: {color}; padding: 3px 8px;")
                self._content_lay.addWidget(msg)

        if first_section:
            # All 3 built-in providers disabled: preserve Refresh/Menu header and easy Settings entry
            self._content_lay.addWidget(
                self._make_top_header_with_refresh(
                    CrispTextLabel("额度监控", pixel_size=12, color="#7D8796", height=24, left_pad=9)
                )
            )
            if not self._custom_snapshot and not self._cfg.show_gemini_panel:
                empty_row = UtilityRow(
                    "settings",
                    "已关闭所有额度显示",
                    "打开设置",
                    tooltip="点击或右键刷新图标打开设置以启用额度来源",
                    clickable=True,
                    accent_color=COL_TEXT_SECONDARY,
                )
                empty_row.clicked.connect(self.settings_requested.emit)
                self._content_lay.addWidget(empty_row)

        # Optional custom JSON groups
        if self._custom_snapshot:
            self._content_lay.addWidget(HairlineDivider())
            if self._custom_snapshot.groups:
                self._sync_rows("custom", create=True)
            elif self._custom_snapshot.summary_text:
                summary = QLabel(self._custom_snapshot.summary_text)
                summary.setTextFormat(Qt.TextFormat.PlainText)
                summary.setWordWrap(True)
                summary.setStyleSheet("color: #374151; padding: 2px 8px;")
                self._content_lay.addWidget(summary)
            elif self._custom_snapshot.message:
                err = QLabel(self._custom_snapshot.message)
                err.setWordWrap(True)
                err.setStyleSheet("color: #C0392B; font-size: 12px; padding: 2px 8px;")
                self._content_lay.addWidget(err)

        # Optional Gemini CLI / AI Studio footer rows
        if self._cfg.show_gemini_panel:
            self._content_lay.addWidget(HairlineDivider())
            if self._gemini_status is None:
                ver_txt, gem_tip = "检测中…", "正在检测 Gemini CLI"
            elif self._gemini_status.installed:
                ver_txt = f"v{self._gemini_status.version}" if self._gemini_status.version else "已安装"
                gem_tip = "企业 Gemini Code Assist 请在终端使用 /stats model。"
            else:
                ver_txt = "未安装"
                gem_tip = "未检测到独立的 gemini CLI"
            self._content_lay.addWidget(UtilityRow("terminal", "Gemini CLI", ver_txt, tooltip=gem_tip, clickable=False))
            studio_row = UtilityRow("external", "AI Studio", "打开", tooltip="在浏览器打开 Google AI Studio", clickable=True)
            studio_row.clicked.connect(lambda: webbrowser.open(AI_STUDIO_URL))
            self._content_lay.addWidget(studio_row)

        for control in self._content_host.findChildren(QWidget):
            if isinstance(control, (RingQuotaRow, UtilityRow)):
                self._content_host.watch_row(control)
            if control.toolTip():
                self._rail_tooltip.bind(control)

    def rebuild(self, force: bool = False, skip_size: bool = False) -> None:
        self._layout_key = self._compute_layout_key()
        self._clear_content()
        if self._cfg.collapsed:
            self._rebuild_rail()
        else:
            self._rebuild_expanded()
        if not skip_size:
            target_w = (RAIL_CARD_W if self._cfg.collapsed else EXPANDED_CARD_W) + SHADOW_PAD * 2
            self.setFixedWidth(target_w)
            self._content_lay.activate()
            self._outer.activate()
            self.resize(target_w, self._outer.sizeHint().height())
            self.adjustSize()
            if self.isVisible():
                cx, cy = clamp_and_snap_pos(self.x(), self.y(), self.width(), self.height(), snap=False)
                if cx != self.x() or cy != self.y():
                    self.move(cx, cy)
        self._sync_wave_timer()
        self.update()


class QuotaMonitorController(QObject):
    _bridge_received = Signal(object)

    def __init__(self, cfg: AppConfig) -> None:
        super().__init__()
        self.cfg = cfg.sanitize()
        self._snapshot: Optional[ProviderSnapshot] = None
        self._app_snapshot: Optional[ProviderSnapshot] = load_cached_gemini_app()
        self._codex_snapshot: Optional[ProviderSnapshot] = None
        self._codex_query = CodexQuery(self)
        self._codex_query.completed.connect(self._on_codex_done)
        self._codex_retry = QTimer(self)
        self._codex_retry.setSingleShot(True)
        self._codex_retry.timeout.connect(self._retry_codex)
        self._codex_failures = 0
        self._agy_retry = QTimer(self)
        self._agy_retry.setSingleShot(True)
        self._agy_retry.timeout.connect(self._retry_agy)
        self._agy_failures = 0
        self._silent_sync_timer = QTimer(self)
        self._silent_sync_timer.setSingleShot(True)
        self._silent_sync_timer.timeout.connect(self._maybe_launch_silent_app_sync)
        self._silent_launch_timeout = QTimer(self)
        self._silent_launch_timeout.setSingleShot(True)
        self._silent_launch_timeout.timeout.connect(self._on_silent_launch_timeout)
        self._silent_close_timer = QTimer(self)
        self._silent_close_timer.setSingleShot(True)
        self._silent_close_timer.timeout.connect(self._close_tracked_usage_window)
        self._app_refresh_cap = QTimer(self)
        self._app_refresh_cap.setSingleShot(True)
        self._app_refresh_cap.timeout.connect(self._on_app_refresh_cap_timeout)
        self._silent_sync_handle: Optional[SilentSyncHandle] = None
        self._silent_pending_req_seq = 0
        self._silent_pending_push_seq = 0
        self._silent_pending_manual = False
        self._silent_launch_in_flight = False
        self._app_refreshing = False
        self._last_silent_launch_at = 0.0
        self._silent_launch_fail_streak = 0
        self._custom_snapshot: Optional[ProviderSnapshot] = None
        self._gemini_status: Optional[GeminiCliStatus] = None
        self._worker: Optional[FetchWorker] = None
        self._settings_dlg: Optional[SettingsDialog] = None
        self._notified_keys: dict[tuple, Optional[datetime]] = {}
        self._reset_states: dict[tuple, dict] = {}
        self._query_version = 0
        self._refresh_pending = False
        self._closing = False
        self._shutdown_done = False
        self._quit_animating = False
        self._initial_display_applied = False
        self._gemini_checked = False
        self._tray_hint_shown = False

        self.widget = QuotaFloatingWidget(self.cfg)
        self._toasts = QuotaToastManager(
            opacity_getter=lambda: self.cfg.opacity,
            screen_getter=lambda: self.widget.screen(),
            host_widget=self.widget,
            parent=self,
        )
        self.widget.refresh_requested.connect(lambda: self.refresh_now(manual=True))
        self.widget.antigravity_action_requested.connect(open_antigravity_app)
        self.widget.app_action_requested.connect(self._handle_app_action)
        self.widget.gemini_home_requested.connect(self._handle_gemini_home)
        self.widget.codex_action_requested.connect(open_codex_app)
        self.widget.settings_requested.connect(self.open_settings)
        self.widget.collapse_toggled.connect(self.toggle_collapse)
        self.widget.close_requested.connect(self.handle_widget_close)
        self.widget.quit_requested.connect(lambda: self.quit_app(animated=True))
        self.widget.position_changed.connect(self._save_position)

        self.tray = QSystemTrayIcon(make_tray_icon(None, "ok"), self)
        self.tray.activated.connect(self._on_tray_activated)
        self._build_tray_menu()

        self._bridge_received.connect(self._on_bridge_update)
        self._bridge = GeminiAppBridgeServer(lambda snap: self._bridge_received.emit(snap))
        self._bridge.set_refresh_interval(self.cfg.refresh_interval_sec)
        if hasattr(self._bridge, "set_enabled"):
            self._bridge.set_enabled(self.cfg.show_gemini_app)
        self._bridge_ready = self._bridge.start()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self.refresh_now)
        self._countdown_timer = QTimer(self)
        self._countdown_timer.timeout.connect(self._tick_countdowns)
        self._countdown_timer.start(30_000)

        self.apply_display_mode(self.cfg.display_mode)
        self._sync_ui()
        self._restart_timer()
        QTimer.singleShot(250, self.refresh_now)

    def _shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._closing = True
        self._refresh_timer.stop()
        self._countdown_timer.stop()
        self._agy_retry.stop()
        self._codex_retry.stop()
        self._silent_sync_timer.stop()
        self._silent_launch_timeout.stop()
        self._silent_close_timer.stop()
        self._app_refresh_cap.stop()
        self._app_refreshing = False
        self._toasts.close_all()
        if self._silent_sync_handle is not None:
            self._silent_sync_handle.stop()
            self._silent_sync_handle = None
        self._codex_query.stop()
        self._bridge.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)

    def quit_app(self, animated: bool = True) -> None:
        if self._quit_animating:
            return
        self._closing = True
        self._refresh_timer.stop()
        self._countdown_timer.stop()
        self._agy_retry.stop()
        self._codex_retry.stop()
        self._silent_sync_timer.stop()
        self._silent_launch_timeout.stop()
        self._silent_close_timer.stop()
        self._app_refresh_cap.stop()
        self._app_refreshing = False
        self._toasts.close_all()

        def _finalize() -> None:
            self._quit_animating = False
            self._shutdown()
            self.tray.hide()
            QApplication.quit()

        if animated and self.widget.isVisible():
            self._quit_animating = True
            self.widget.animate_hide(duration_ms=190, dy=10, on_done=_finalize)
            return
        _finalize()

    def _handle_app_action(self) -> None:
        if not self._bridge_ready:
            self._bridge_ready = self._bridge.start()
            if self._bridge_ready:
                self._bridge.set_refresh_interval(self.cfg.refresh_interval_sec)
            self._sync_ui()
        has_app_data = bool(self._app_snapshot and self._app_snapshot.groups)
        # When quota was already synced before (user signed in) and no recent silent failure,
        # clicking "刷新用量页" runs silent sync (auto-closing /usage) instead of opening a visible window.
        if self._bridge_ready and has_app_data and self._silent_launch_fail_streak == 0:
            push_seq_before = self._bridge_int("get_push_seq", 0)
            req_seq_raw = self._bridge.request_refresh(manual=True)
            req_seq = req_seq_raw if isinstance(req_seq_raw, int) and not isinstance(req_seq_raw, bool) else 0
            self._schedule_silent_app_sync(req_seq, push_seq_before, manual=True)
            return
        browser_hint = self._bridge.get_last_browser() if hasattr(self._bridge, "get_last_browser") else ""
        if not isinstance(browser_hint, str):
            browser_hint = ""
        open_gemini_usage_page(browser_hint, close_on_sync=True)

    def _handle_gemini_home(self) -> None:
        if not self._bridge_ready:
            self._bridge_ready = self._bridge.start()
            if self._bridge_ready:
                self._bridge.set_refresh_interval(self.cfg.refresh_interval_sec)
            self._sync_ui()
        open_gemini_app(self._bridge_str("get_last_browser", ""))

    def _close_tracked_usage_window(self) -> None:
        handle = self._silent_sync_handle
        self._silent_sync_handle = None
        if handle is not None:
            handle.close_if_still_usage_window()

    def _update_refresh_spinner(self) -> None:
        busy = self._worker is not None or self._codex_query.active or self._app_refreshing
        if not busy and self.widget._refreshing:
            self.widget.set_refreshing(False)

    def _on_app_refresh_cap_timeout(self) -> None:
        self._app_refreshing = False
        self._update_refresh_spinner()

    def _on_bridge_update(self, snap: ProviderSnapshot) -> None:
        if self._closing:
            return
        self._silent_sync_timer.stop()
        self._silent_launch_timeout.stop()
        self._app_refresh_cap.stop()
        self._app_refreshing = False
        self._silent_launch_in_flight = False
        self._silent_launch_fail_streak = 0
        if self._silent_sync_handle is not None:
            # Give the extension 600ms to close ONLY the /usage tab first; fallback closes our tracked /usage window.
            self._silent_close_timer.start(600)
        self._app_snapshot = snap
        self._sync_ui()
        self._update_refresh_spinner()
        if self.widget._app_snapshot and self.widget._app_snapshot.status == "ok":
            self._check_low_quota_alerts(snap)

    def _is_app_sync_due(self) -> bool:
        """True when Gemini App data is missing or has reached the configured refresh interval."""
        snap = self._app_snapshot
        if not snap or not snap.groups or not snap.fetched_at:
            return True
        age = (datetime.now(timezone.utc) - snap.fetched_at).total_seconds()
        due_sec = max(45, self.cfg.refresh_interval_sec - 10)
        return age >= due_sec or age < -60

    def _bridge_int(self, method: str, default: int = 0) -> int:
        fn = getattr(self._bridge, method, None)
        if callable(fn):
            val = fn()
            if isinstance(val, int) and not isinstance(val, bool):
                return val
        return default

    def _bridge_bool(self, method: str, *args, default: bool = False) -> bool:
        fn = getattr(self._bridge, method, None)
        if callable(fn):
            val = fn(*args)
            if isinstance(val, bool):
                return val
        return default

    def _bridge_str(self, method: str, default: str = "") -> str:
        fn = getattr(self._bridge, method, None)
        if callable(fn):
            val = fn()
            if isinstance(val, str):
                return val
        return default

    def _schedule_silent_app_sync(self, req_seq: int, push_seq_before: int, manual: bool) -> None:
        if not self.cfg.show_gemini_app or not self._bridge_ready:
            return
        # Zero-popup policy: periodic auto-refresh NEVER cold-launches a new Chrome window.
        # When any normal Chrome window is open (even minimized), the extension syncs via an
        # invisible background tab. Only explicit manual Refresh may launch Chrome when closed.
        if not manual:
            return
        connected = self._bridge_bool("has_connected_extension", default=False)
        browser_hint = self._bridge_str("get_last_browser", "")
        browser_running = is_chromium_browser_running(browser_hint)
        if connected:
            # Extension already has an active /events channel inside Chrome and will sync
            # via an inactive tab (or temporary window on manual refresh).
            return
        self._silent_pending_req_seq = req_seq
        self._silent_pending_push_seq = push_seq_before
        self._silent_pending_manual = True
        delay_ms = 4000 if browser_running else 250
        self._silent_sync_timer.start(delay_ms)

    def _maybe_launch_silent_app_sync(self) -> None:
        if self._closing or not self.cfg.show_gemini_app or not self._bridge_ready:
            return
        if not self._silent_pending_manual:
            return
        if self._bridge_int("get_push_seq", 0) > self._silent_pending_push_seq:
            return
        if self._bridge_bool("has_sync_ack_for", self._silent_pending_req_seq, default=False):
            return
        if self._bridge_bool("has_connected_extension", default=False):
            return
        if self._silent_launch_in_flight:
            return
        browser_hint = self._bridge_str("get_last_browser", "")
        now_mono = time.monotonic()
        if self._last_silent_launch_at > 0.0 and (now_mono - self._last_silent_launch_at) < 18.0:
            return
        handle = launch_silent_gemini_usage_sync(browser_hint)
        if handle:
            if self._silent_sync_handle is not None:
                self._silent_sync_handle.stop()
            self._silent_sync_handle = handle if isinstance(handle, SilentSyncHandle) else None
            self._last_silent_launch_at = now_mono
            self._silent_launch_in_flight = True
            self._silent_launch_timeout.start(35_000)

    def _on_silent_launch_timeout(self) -> None:
        self._silent_launch_in_flight = False
        self._app_refreshing = False
        self._app_refresh_cap.stop()
        self._silent_launch_fail_streak += 1
        self._close_tracked_usage_window()
        self._update_refresh_spinner()

    def _retry_agy(self) -> None:
        if self._closing or self._worker is not None or not self.cfg.show_antigravity:
            return
        need_gemini = self.cfg.show_gemini_panel and not self._gemini_checked
        worker = FetchWorker(
            self.cfg.agy_path,
            self.cfg.custom_command,
            self.cfg.custom_label,
            need_gemini,
            self,
            fetch_agy=True,
        )
        worker.query_version = self._query_version
        worker.finished_fetch.connect(self._on_fetch_done)
        worker.finished.connect(self._cleanup_worker)
        self._worker = worker
        worker.start()

    def _retry_codex(self) -> None:
        if not self._closing and self.cfg.show_codex:
            self._codex_query.start(self.cfg.codex_path)

    def _on_codex_done(self, snap: ProviderSnapshot) -> None:
        if self._closing or not self.cfg.show_codex:
            return
        self._codex_retry.stop()
        previous = self._codex_snapshot
        if snap.status == "ok":
            self._codex_failures = 0
            self._codex_snapshot = snap
        else:
            self._codex_failures += 1
            if self._codex_failures == 1 and snap.status in ("error", "not_signed_in"):
                self._codex_retry.start(5000)
            # Keep the previous successful reading in memory, including its timestamp.
            # Explicit path changes and disabling the provider clear this snapshot.
            if previous and previous.groups and snap.status in ("error", "rate_limited", "not_signed_in"):
                self._codex_snapshot = replace(previous, status="cached", message=snap.message)
            else:
                self._codex_snapshot = snap
        self._sync_ui()
        self._check_low_quota_alerts(snap)
        self._update_refresh_spinner()

    def _tick_countdowns(self) -> None:
        self.widget.update_countdowns()
        view = _app_view(self._app_snapshot, self._bridge_ready, self.cfg)
        if getattr(view, "status", None) != getattr(self.widget._app_snapshot, "status", None):
            self._sync_ui()

    def _build_tray_menu(self) -> None:
        menu = QMenu()
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: #F8FAFC;
                color: #1A1D21;
                border: 1px solid #D8DFE7;
                font-family: {CSS_FONT_STACK};
                font-size: 12px;
                font-weight: 400;
                padding: 5px;
            }}
            QMenu::item {{ padding: 5px 18px 5px 12px; border-radius: 6px; }}
            QMenu::item:selected {{ background-color: #FDECE5; color: #1A1D21; }}
            QMenu::separator {{ height: 1px; background: #E5E9F0; margin: 4px 8px; }}
            """
        )

        self._menu_status_action = QAction("等待刷新…", menu)
        self._menu_status_action.setEnabled(False)
        menu.addAction(self._menu_status_action)
        menu.addSeparator()

        refresh_act = QAction("立即刷新", menu)
        refresh_act.triggered.connect(lambda: self.refresh_now(manual=True))
        menu.addAction(refresh_act)

        self._open_app_action = QAction("打开 Gemini App 用量页", menu)
        self._open_app_action.triggered.connect(self._handle_app_action)
        self._open_app_action.setVisible(self.cfg.show_gemini_app)
        menu.addAction(self._open_app_action)

        mode_menu = menu.addMenu("显示模式")
        self._mode_group = QActionGroup(mode_menu)
        self._mode_actions: dict[str, QAction] = {}
        for mode, label in (
            ("both", "桌面悬浮小窗 + 任务栏托盘"),
            ("floating", "仅桌面悬浮小窗"),
            ("tray", "仅任务栏托盘"),
        ):
            act = QAction(label, mode_menu, checkable=True)
            act.setChecked(self.cfg.display_mode == mode)
            act.triggered.connect(lambda checked, m=mode: self._set_mode_and_save(m))
            self._mode_group.addAction(act)
            mode_menu.addAction(act)
            self._mode_actions[mode] = act

        self._top_action = QAction("小窗始终置顶", menu, checkable=True)
        self._top_action.setChecked(self.cfg.always_on_top)
        self._top_action.triggered.connect(self.toggle_always_on_top)
        menu.addAction(self._top_action)

        self._collapse_action = QAction("折叠 / 展开竖条", menu)
        self._collapse_action.triggered.connect(self.toggle_collapse)
        menu.addAction(self._collapse_action)

        menu.addSeparator()
        settings_act = QAction("设置…", menu)
        settings_act.triggered.connect(self.open_settings)
        menu.addAction(settings_act)

        quit_act = QAction("退出", menu)
        quit_act.triggered.connect(lambda: self.quit_app(animated=True))
        menu.addAction(quit_act)

        self.tray.setContextMenu(menu)

    def _restart_timer(self) -> None:
        self._refresh_timer.stop()
        self._bridge.set_refresh_interval(self.cfg.refresh_interval_sec)
        self._refresh_timer.start(self.cfg.refresh_interval_sec * 1000)

    def _set_mode_and_save(self, mode: str) -> None:
        self.cfg.display_mode = mode
        save_config(self.cfg)
        self.apply_display_mode(mode)

    def apply_display_mode(self, mode: str) -> None:
        if mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)
        tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        animate = self._initial_display_applied
        self._initial_display_applied = True
        if mode == "floating":
            if animate and not self.widget.isVisible():
                self.widget.animate_show()
            else:
                self.widget.show()
            self.tray.hide()
        elif mode == "tray" and tray_available:
            if animate and self.widget.isVisible():
                self.widget.animate_hide()
            else:
                self.widget.hide()
            self.tray.show()
        else:
            if animate and not self.widget.isVisible():
                self.widget.animate_show()
            else:
                self.widget.show()
            if tray_available:
                self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.widget.isVisible() and not self.widget._vis_hiding:
                self.widget.animate_hide()
            else:
                self.widget.animate_show()

    def refresh_now(self, manual: bool = False) -> None:
        if self._closing:
            return
        self._agy_retry.stop()
        if not self._bridge_ready:
            self._bridge_ready = self._bridge.start()
            if self._bridge_ready:
                self._bridge.set_refresh_interval(self.cfg.refresh_interval_sec)
            self._sync_ui()
        # Trigger enabled providers simultaneously: Gemini App (only when enabled), Codex, and Antigravity.
        if self.cfg.show_gemini_app and self._bridge_ready:
            push_seq_before = self._bridge_int("get_push_seq", 0)
            req_seq_raw = self._bridge.request_refresh(manual=manual)
            req_seq = req_seq_raw if isinstance(req_seq_raw, int) and not isinstance(req_seq_raw, bool) else 0
            self._schedule_silent_app_sync(req_seq, push_seq_before, manual=manual)
            if manual:
                self._app_refreshing = True
                self._app_refresh_cap.start(16_000)
        if self.cfg.show_codex:
            self._codex_retry.stop()
            self._codex_query.start(self.cfg.codex_path)
        need_gemini = self.cfg.show_gemini_panel and not self._gemini_checked
        need_worker = self.cfg.show_antigravity or bool(self.cfg.custom_command) or need_gemini
        if not need_worker:
            if self.cfg.show_codex or (self.cfg.show_gemini_app and manual):
                self.widget.set_refreshing(True)
            self._update_refresh_spinner()
            return
        if self._worker is not None:
            # Timer ticks during a slow query should not cause perpetual back-to-back work;
            # manual refresh still shows spinner feedback and schedules a fresh read once current worker finishes.
            if manual or self._worker.query_version != self._query_version:
                self._refresh_pending = True
            if manual:
                self.widget.set_refreshing(True)
            return
        self.widget.set_refreshing(True)
        worker = FetchWorker(
            self.cfg.agy_path,
            self.cfg.custom_command,
            self.cfg.custom_label,
            need_gemini,
            self,
            fetch_agy=self.cfg.show_antigravity,
        )

        worker.query_version = self._query_version
        worker.finished_fetch.connect(self._on_fetch_done)
        worker.finished.connect(self._cleanup_worker)
        self._worker = worker
        worker.start()

    def _cleanup_worker(self) -> None:
        worker = self._worker
        if worker is None:
            return
        self._worker = None
        worker.deleteLater()
        if self._refresh_pending and not self._closing:
            self._refresh_pending = False
            self.refresh_now()
        else:
            self._update_refresh_spinner()

    def _on_fetch_done(
        self,
        agy_snap: Optional[ProviderSnapshot],
        custom_snap: Optional[ProviderSnapshot],
        gemini_status: Optional[GeminiCliStatus],
    ) -> None:
        if self._closing or getattr(self.sender(), "query_version", self._query_version) != self._query_version:
            return
        if gemini_status is not None:
            self._gemini_status = gemini_status
            self._gemini_checked = True

        self._agy_retry.stop()
        if agy_snap is not None and self.cfg.show_antigravity:
            if agy_snap.status in ("ok", "summary"):
                self._agy_failures = 0
                self._snapshot = agy_snap
            elif agy_snap.status == "error":
                self._agy_failures += 1
                if self._agy_failures <= 2:
                    self._agy_retry.start(10000 if self._agy_failures == 1 else 25000)
                if self._snapshot and self._snapshot.groups:
                    # Retain the last successful reading uniformly across all three agents.
                    self._snapshot = replace(self._snapshot, status="cached", message=agy_snap.message)
                else:
                    self._snapshot = agy_snap
            else:
                self._agy_failures = 0
                self._snapshot = agy_snap

        self._custom_snapshot = custom_snap
        self._sync_ui()
        if agy_snap is not None and self.cfg.show_antigravity:
            self._check_low_quota_alerts(agy_snap)
        if not self._codex_query.active and not self._app_refreshing:
            self.widget.set_refreshing(False)

    def _check_low_quota_alerts(self, snap: ProviderSnapshot) -> None:
        if snap.status != "ok" or self._closing:
            return
        threshold = self.cfg.notify_threshold
        now = datetime.now(timezone.utc)
        for g in snap.groups:
            if g.source == "antigravity" and not self.cfg.show_antigravity:
                continue
            if g.source == "codex" and not self.cfg.show_codex:
                continue
            if not g.is_gemini and g.source not in ("gemini_app", "codex"):
                continue
            if g.source == "gemini_app":
                if not self.cfg.show_gemini_app:
                    continue
                buckets = _filter_app_buckets(g.buckets, self.cfg)
            else:
                buckets = g.buckets

            if g.source == "antigravity":
                provider_name, icon_kind = "Antigravity", "gemini"
            elif g.source == "gemini_app":
                provider_name, icon_kind = "Gemini App", "gemini_app"
            elif g.source == "codex":
                provider_name, icon_kind = "Codex", "codex"
            else:
                provider_name, icon_kind = g.name, "gemini"

            for b in buckets:
                key = (g.source, g.name, b.bucket_id, b.window)
                pct = b.percent
                use_dec = self.cfg.agy_decimal_precision and g.source == "antigravity"
                pct_txt = format_percent_text(pct, use_dec)
                win_lbl = short_window_label(b)

                # 1. Low-quota alert (with 2% hysteresis & once-per-cycle guard)
                if threshold > 0:
                    if pct >= threshold + 2.0:
                        self._notified_keys.pop(key, None)
                    elif pct < threshold:
                        last = self._notified_keys.get(key)
                        if key not in self._notified_keys or (last and b.reset_time and last <= now < b.reset_time):
                            self._notified_keys[key] = b.reset_time
                            sub = compact_subtitle(b, now)
                            detail = f"低于 {threshold}% · {sub}" if sub else f"剩余额度已低于 {threshold}%"
                            self._toasts.show_toast(
                                f"{provider_name} · {win_lbl}限额偏低",
                                detail,
                                kind="low",
                                icon_kind=icon_kind,
                                badge_text=f"{pct_txt}%",
                                fraction=b.remaining_fraction,
                                duration_ms=6000,
                            )

                # 2. Reset / restored-to-100% alert for 5h & weekly buckets (strictly once per cycle)
                if is_bucket_5h(b) or is_bucket_weekly(b):
                    consumed_thresh = 99.94 if use_dec else 99.0
                    full_thresh = 99.95 if use_dec else 99.5
                    cur_rt_text = (b.reset_text or "").strip() if b.reset_time is None else ""
                    st = self._reset_states.get(key)
                    if st is None:
                        # Initial observation baseline: never fire immediately on startup even if already 100%.
                        self._reset_states[key] = {
                            "prev_pct": pct,
                            "prev_reset_time": b.reset_time,
                            "prev_reset_text": cur_rt_text,
                            "was_consumed": pct <= consumed_thresh,
                            "reset_notified": pct >= full_thresh,
                            "notified_reset_time": b.reset_time if pct >= full_thresh else None,
                            "notified_reset_text": cur_rt_text if pct >= full_thresh else "",
                        }
                    else:
                        prev_pct = float(st["prev_pct"])
                        prev_rt = st["prev_reset_time"]
                        prev_rt_text = str(st.get("prev_reset_text") or "")
                        was_consumed = bool(st["was_consumed"])
                        reset_notified = bool(st["reset_notified"])
                        notified_rt = st["notified_reset_time"]
                        notified_rt_text = str(st.get("notified_reset_text") or "")

                        recovered_to_full = was_consumed and (not reset_notified) and pct >= full_thresh
                        cycle_rolled = (
                            was_consumed
                            and prev_rt is not None
                            and prev_rt <= now
                            and (b.reset_time is None or b.reset_time > prev_rt + timedelta(seconds=60))
                            and pct > prev_pct + 5.0
                            and (notified_rt is None or b.reset_time is None or b.reset_time != notified_rt)
                        )
                        text_cycle_rolled = (
                            was_consumed
                            and b.reset_time is None
                            and bool(prev_rt_text)
                            and bool(cur_rt_text)
                            and cur_rt_text != prev_rt_text
                            and pct > prev_pct + 5.0
                            and cur_rt_text != notified_rt_text
                        )
                        if recovered_to_full or cycle_rolled or text_cycle_rolled:
                            if self.cfg.notify_reset:
                                if pct >= full_thresh:
                                    detail = "已恢复至 100% · 满额可用"
                                    badge = "100%"
                                else:
                                    sub = compact_subtitle(b, now)
                                    detail = f"新周期已重置 · {sub}" if sub else "新周期额度已重置恢复"
                                    badge = f"{pct_txt}%"
                                self._toasts.show_toast(
                                    f"{provider_name} · {win_lbl}限额已重置",
                                    detail,
                                    kind="reset",
                                    icon_kind=icon_kind,
                                    badge_text=badge,
                                    fraction=b.remaining_fraction,
                                    duration_ms=5500,
                                )
                            st["reset_notified"] = True
                            st["was_consumed"] = False
                            st["notified_reset_time"] = b.reset_time
                            st["notified_reset_text"] = cur_rt_text
                        elif pct <= consumed_thresh:
                            # Re-arm only after real consumption below threshold (hysteresis prevents jitter).
                            st["was_consumed"] = True
                            st["reset_notified"] = False
                        st["prev_pct"] = pct
                        st["prev_reset_time"] = b.reset_time
                        st["prev_reset_text"] = cur_rt_text

    def _sync_ui(self) -> None:
        app_view = _app_view(self._app_snapshot, self._bridge_ready, self.cfg)
        self.widget.update_data(
            self._snapshot,
            app_view,
            self._custom_snapshot,
            self._gemini_status,
            self._codex_snapshot,
        )
        self._open_app_action.setVisible(self.cfg.show_gemini_app)
        pct = pick_primary_percent(self._snapshot, app_view, self.cfg.tray_metric, self.cfg, self._codex_snapshot)
        gem_has_buckets = self.cfg.show_antigravity and any(g.buckets for g in filter_gemini_groups(self._snapshot))
        showing_codex = self.cfg.show_codex and (
            self.cfg.tray_metric.startswith("codex_")
            or (not self.cfg.show_antigravity and not (self.cfg.show_gemini_app and app_view and app_view.groups))
        )
        showing_app = not showing_codex and self.cfg.show_gemini_app and (
            self.cfg.tray_metric == "gapp_min" or not gem_has_buckets
        )
        if showing_codex:
            st = "error" if self._codex_snapshot and self._codex_snapshot.status != "ok" else "ok"
        elif showing_app:
            st = "error" if app_view and app_view.status != "ok" else "ok"
        elif self.cfg.show_antigravity:
            st = "error" if self._snapshot and self._snapshot.status not in ("ok", "summary", "not_installed") else "ok"
        else:
            st = "ok"
        self.tray.setIcon(make_tray_icon(pct, st, is_app=showing_app, is_codex=showing_codex))
        self.tray.setToolTip(build_tooltip(self._snapshot, app_view, self._custom_snapshot, self.cfg,
                                           self._codex_snapshot))

        status: list[str] = []
        if self.cfg.show_antigravity:
            agy_st = "AGY 等待刷新"
            if self._snapshot:
                if self._snapshot.status == "cached" and self._snapshot.fetched_at:
                    agy_st = "AGY " + self._snapshot.fetched_at.astimezone().strftime("%H:%M:%S") + "（上次数据）"
                elif self._snapshot.status not in ("ok", "summary"):
                    agy_st = "AGY 更新异常"
                elif self._snapshot.fetched_at:
                    agy_st = "AGY " + self._snapshot.fetched_at.astimezone().strftime("%H:%M:%S")
            status.append(agy_st)
        if self.cfg.show_gemini_app:
            info = _app_notice(app_view, self.cfg)
            if not info and app_view and app_view.fetched_at:
                info = app_view.fetched_at.astimezone().strftime("%H:%M:%S")
                if app_view.status == "cached":
                    info += "（上次数据）"
            status.append("App " + info)
        if self.cfg.show_codex:
            snap = self._codex_snapshot
            info = "等待刷新" if snap is None else "更新异常"
            if snap and snap.fetched_at:
                info = snap.fetched_at.astimezone().strftime("%H:%M:%S")
                if snap.status == "cached":
                    info += "（上次数据）"
            status.append("Codex " + info)
        self._menu_status_action.setText(" · ".join(status) if status else "已关闭所有额度显示")

    def toggle_collapse(self) -> None:
        if self.widget.is_morphing():
            return
        self.cfg.collapsed = not self.cfg.collapsed
        save_config(self.cfg)
        self.widget.animate_collapse_toggle(on_done=self._save_position)

    def toggle_always_on_top(self) -> None:
        self.cfg.always_on_top = not self.cfg.always_on_top
        self._top_action.setChecked(self.cfg.always_on_top)
        save_config(self.cfg)
        self.widget.apply_window_flags()

    def handle_widget_close(self) -> None:
        if self._closing:
            return
        if self.cfg.display_mode == "floating" or not QSystemTrayIcon.isSystemTrayAvailable():
            self.quit_app(animated=False)
        else:
            self.widget.animate_hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._toasts.show_toast(
                    "已隐藏到任务栏托盘",
                    "单击托盘图标可重新显示悬浮窗",
                    kind="info",
                    icon_kind="gemini",
                    duration_ms=3200,
                )

    def _save_position(self, x: int, y: int) -> None:
        self.cfg.window_x = x
        self.cfg.window_y = y
        save_config(self.cfg)

    def open_settings(self) -> None:
        if self._settings_dlg is not None:
            self._settings_dlg.raise_()
            self._settings_dlg.activateWindow()
            return
        old_interval = self.cfg.refresh_interval_sec
        old_mode = self.cfg.display_mode
        old_agy_show = self.cfg.show_antigravity
        old_agy = self.cfg.agy_path
        old_cmd = self.cfg.custom_command
        old_label = self.cfg.custom_label
        old_panel = self.cfg.show_gemini_panel
        old_threshold = self.cfg.notify_threshold
        old_codex = self.cfg.show_codex, self.cfg.codex_path
        old_gapp = self.cfg.show_gemini_app
        dlg = SettingsDialog(self.cfg, None, target_screen=self.widget.screen())
        self._settings_dlg = dlg
        try:
            accepted = dlg.exec() == QDialog.DialogCode.Accepted
        finally:
            self._settings_dlg = None
            dlg.deleteLater()
        if accepted:
            if hasattr(self._bridge, "set_enabled"):
                self._bridge.set_enabled(self.cfg.show_gemini_app)
            if old_gapp and not self.cfg.show_gemini_app:
                self._silent_sync_timer.stop()
                self._silent_launch_timeout.stop()
                self._silent_close_timer.stop()
                self._app_refresh_cap.stop()
                self._app_refreshing = False
                self._silent_launch_in_flight = False
                if self._silent_sync_handle is not None:
                    self._silent_sync_handle.stop()
                    self._silent_sync_handle = None
                self._update_refresh_spinner()
            changed_codex = old_codex != (self.cfg.show_codex, self.cfg.codex_path)
            if changed_codex:
                self._codex_retry.stop()
                self._codex_failures = 0
                self._codex_query.stop()
                self._codex_snapshot = None
                self._notified_keys = {k: v for k, v in self._notified_keys.items() if k[0] != "codex"}
                self._reset_states = {k: v for k, v in self._reset_states.items() if k[0] != "codex"}
                self._update_refresh_spinner()
            changed_agy = (self.cfg.show_antigravity, self.cfg.agy_path) != (old_agy_show, old_agy)
            changed_custom = (self.cfg.custom_command, self.cfg.custom_label) != (old_cmd, old_label)
            if old_threshold != self.cfg.notify_threshold or changed_agy:
                self._notified_keys.clear()
            if changed_agy:
                self._reset_states = {k: v for k, v in self._reset_states.items() if k[0] != "antigravity"}
                self._agy_retry.stop()
                self._agy_failures = 0
                self._snapshot = None
            if changed_custom:
                self._custom_snapshot = None
            if self.cfg.show_gemini_panel != old_panel:
                self._gemini_checked = False
                self._gemini_status = None
            need_refresh = (
                (changed_agy and self.cfg.show_antigravity)
                or changed_custom
                or (self.cfg.show_gemini_panel and not self._gemini_checked)
            )
            if need_refresh or (changed_agy and not self.cfg.show_antigravity):
                self._query_version += 1
            self._top_action.setChecked(self.cfg.always_on_top)
            self.widget.apply_window_flags()
            self._sync_ui()
            self.widget.update()
            if self.cfg.display_mode != old_mode:
                self.apply_display_mode(self.cfg.display_mode)
            if self.cfg.refresh_interval_sec != old_interval:
                self._restart_timer()
            if need_refresh:
                self.refresh_now()
            else:
                if changed_codex and self.cfg.show_codex:
                    self.widget.set_refreshing(True)
                    self._codex_query.start(self.cfg.codex_path)
                if not old_gapp and self.cfg.show_gemini_app and self._bridge_ready:
                    self._bridge.request_refresh(manual=False)
