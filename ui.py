from __future__ import annotations

import math
import os
import webbrowser
from datetime import datetime, timezone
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
    QVariantAnimation,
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
from config import APP_DIR, AppConfig, save_config
from providers import (
    AGY_INSTALL_CMD,
    AI_STUDIO_URL,
    GEMINI_APP_USAGE_URL,
    GeminiCliStatus,
    ProviderSnapshot,
    QuotaBucket,
    check_gemini_cli_status,
    fetch_antigravity_usage,
    fetch_custom_usage,
)
from settings_dialog import SettingsDialog
from widgets import (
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
    ObsidianTooltip,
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
    is_bucket_5h,
    is_bucket_weekly,
    make_tray_icon,
    short_window_label,
)

EXT_DIR = APP_DIR / "gemini-bridge-ext"


def pick_primary_percent(
    snapshot: Optional[ProviderSnapshot],
    gemini_app_snap: Optional[ProviderSnapshot] = None,
    metric: str = "gemini_min",
    cfg: Optional[AppConfig] = None,
) -> Optional[float]:
    gemini_groups = filter_gemini_groups(snapshot)
    gemini_buckets = [b for g in gemini_groups for b in g.buckets]

    def _visible_app_buckets() -> list[QuotaBucket]:
        if cfg is not None and not cfg.show_gemini_app:
            return []
        if not (gemini_app_snap and gemini_app_snap.groups):
            return []
        return _filter_app_buckets([b for g in gemini_app_snap.groups for b in g.buckets], cfg)

    if metric == "gapp_min":
        app_buckets = _visible_app_buckets()
        if app_buckets:
            return min(b.percent for b in app_buckets)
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
    return None


def build_tooltip(
    agy_snap: Optional[ProviderSnapshot],
    app_snap: Optional[ProviderSnapshot],
    custom_snap: Optional[ProviderSnapshot],
    cfg: Optional[AppConfig] = None,
) -> str:
    lines: list[str] = ["额度监控"]
    gem_groups = filter_gemini_groups(agy_snap)
    if gem_groups:
        prec = bool(cfg and cfg.agy_decimal_precision)
        parts = [f"{short_window_label(b)}:{format_percent_text(b.percent, prec)}%" for b in gem_groups[0].buckets[:2]]
        lines.append("AGY " + " ".join(parts))
    elif agy_snap and agy_snap.message:
        lines.append("AGY " + agy_snap.message[:36])

    if cfg is None or cfg.show_gemini_app:
        if app_snap and app_snap.groups:
            filtered = _filter_app_buckets(app_snap.groups[0].buckets, cfg)
            if filtered:
                parts = [f"{short_window_label(b)}:{int(round(b.percent))}%" for b in filtered[:2]]
                lines.append("App " + " ".join(parts))
        else:
            lines.append("App 未同步")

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
    ) -> None:
        super().__init__(parent)
        self._agy_override = agy_override
        self._custom_cmd = custom_cmd
        self._custom_label = custom_label
        self._check_gemini = check_gemini
        self._cancelled = False
        self._procs: list = []

    def cancel(self) -> None:
        self._cancelled = True
        for proc in list(self._procs):
            try:
                proc.terminate()
            except Exception:
                pass

    def run(self) -> None:
        if self._cancelled:
            return
        agy_snap = fetch_antigravity_usage(self._agy_override, proc_holder=self._procs)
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
    settings_requested = Signal()
    collapse_toggled = Signal()
    close_requested = Signal()
    position_changed = Signal(int, int)

    def __init__(self, cfg: AppConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._drag_offset: Optional[QPoint] = None
        self._snapshot: Optional[ProviderSnapshot] = None
        self._app_snapshot: Optional[ProviderSnapshot] = None
        self._custom_snapshot: Optional[ProviderSnapshot] = None
        self._gemini_status: Optional[GeminiCliStatus] = None
        self._refreshing = False
        self._phase = 0.0
        self._spin_deg = 0.0
        self._last_fracs: dict[str, float] = {}
        self._row_updaters: list = []
        self._refresh_btn: Optional[VectorIconButton] = None
        self._rail_tooltip = ObsidianTooltip()
        self._morph_anim: Optional[QVariantAnimation] = None
        self._fade_anim: Optional[QVariantAnimation] = None
        self._snap_anim: Optional[QVariantAnimation] = None
        self._spin_settle_anim: Optional[QVariantAnimation] = None
        self._anim_card_rect: Optional[QRectF] = None
        self._pending_rebuild = False
        self._layout_key: Optional[tuple] = None
        self._ring_rows: dict[str, RingQuotaRow] = {}
        self._rail_items: dict[str, RailItemWidget] = {}
        self._rail_app_items: dict[str, RailItemWidget] = {}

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

        self._content_host = QWidget()
        self._content_lay = QVBoxLayout(self._content_host)
        self._content_lay.setContentsMargins(0, 0, 0, 0)
        self._content_lay.setSpacing(2)
        self._outer.addWidget(self._content_host)

        self._wave_timer = QTimer(self)
        self._wave_timer.timeout.connect(self._tick_animation)

        self.apply_window_flags()
        self.rebuild(force=True)
        self._restore_position()

    def _sync_wave_timer(self) -> None:
        need = self._refreshing or self._cfg.show_wave_footer
        if need and self.isVisible():
            interval = 32 if self._refreshing else 45
            if not self._wave_timer.isActive() or self._wave_timer.interval() != interval:
                self._wave_timer.start(interval)
        else:
            self._wave_timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        disable_dwm_frame_and_corners(self)
        self._sync_wave_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._rail_tooltip.hide()
        self._wave_timer.stop()
        super().hideEvent(event)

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
        card = self._card_rect()
        if self._refreshing:
            self._spin_deg = (self._spin_deg + 11.5) % 360.0
            if self._refresh_btn is not None:
                self._refresh_btn.set_rotation(self._spin_deg)
        if not self._cfg.show_wave_footer:
            return
        self._phase += 0.075
        if self._anim_card_rect is not None:
            return
        wave_top = int(card.bottom() - WAVE_FOOTER_H - 12)
        self.update(0, max(0, wave_top), self.width(), self.height() - max(0, wave_top))

    def apply_window_flags(self) -> None:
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
                anim = QVariantAnimation(self)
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
                self._snap_anim = anim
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

    def set_refreshing(self, refreshing: bool) -> None:
        if self._spin_settle_anim is not None:
            self._spin_settle_anim.stop()
            self._spin_settle_anim = None
        self._refreshing = refreshing
        self._sync_wave_timer()
        if not refreshing and self._spin_deg > 0.5:
            # Ease symmetrically to next 180° multiple (matches dual-arc refresh icon!)
            start = self._spin_deg
            target = ((int(start) // 180) + 1) * 180.0
            anim = QVariantAnimation(self)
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
                self._spin_settle_anim = None

            anim.valueChanged.connect(_step)
            anim.finished.connect(_done)
            self._spin_settle_anim = anim
            anim.start()
        elif not refreshing:
            self._spin_deg = 0.0
            if self._refresh_btn is not None:
                self._refresh_btn.set_rotation(0.0)

    def _show_refresh_context_menu(self, global_pos: QPoint) -> None:
        menu = GlassContextMenu(opacity=self._cfg.opacity, parent=self)
        menu.add_action("sidebar", "收起为竖条", self.collapse_toggled.emit)
        menu.add_action("settings", "打开设置…", self.settings_requested.emit)
        menu.add_separator()
        close_label = "退出" if self._cfg.display_mode == "floating" else "隐藏到托盘"
        menu.add_action("close", close_label, self.close_requested.emit)
        menu.popup_at(global_pos)

    def _build_refresh_tooltip(self) -> str:
        lines: list[str] = ["点击同步刷新（右键更多选项）"]
        times: list[datetime] = []
        if self._snapshot and self._snapshot.fetched_at:
            times.append(self._snapshot.fetched_at)
        if self._cfg.show_gemini_app and self._app_snapshot and self._app_snapshot.fetched_at:
            times.append(self._app_snapshot.fetched_at)
        if times:
            latest = max(times).astimezone().strftime("%H:%M:%S")
            if self._cfg.show_gemini_app and not (self._app_snapshot and self._app_snapshot.fetched_at):
                lines.append(f"最近同步：{latest}（App 尚未同步）")
            else:
                lines.append(f"最近同步：{latest}")
        else:
            lines.append("最近同步：等待中")
        if self._snapshot and self._snapshot.status not in ("ok", "init", "") and self._snapshot.message:
            lines.append(f"上次刷新异常：{self._snapshot.message[:60]}")
        return "\n".join(lines)

    def _update_refresh_tooltip(self) -> None:
        if self._refresh_btn is not None:
            self._refresh_btn.setToolTip(self._build_refresh_tooltip())

    def _compute_layout_key(self) -> tuple:
        gem_groups = filter_gemini_groups(self._snapshot)
        gem_ids = tuple(b.bucket_id for g in gem_groups for b in g.buckets)
        agy_mode = "groups" if gem_groups else (self._snapshot.status if self._snapshot else "init")
        agy_err_msg = "" if gem_groups else (self._snapshot.message if self._snapshot else "")
        app_ids: tuple = ()
        if self._cfg.show_gemini_app and self._app_snapshot and self._app_snapshot.groups:
            app_ids = tuple(b.bucket_id for b in _filter_app_buckets(self._app_snapshot.groups[0].buckets, self._cfg))
        cust_ids = tuple(b.bucket_id for g in (self._custom_snapshot.groups if self._custom_snapshot else []) for b in g.buckets)
        cust_err_msg = "" if (self._custom_snapshot and self._custom_snapshot.groups) else (self._custom_snapshot.message if self._custom_snapshot else "")
        return (
            self._cfg.collapsed,
            self._cfg.show_wave_footer,
            agy_mode,
            agy_err_msg,
            gem_ids,
            self._cfg.show_gemini_app,
            app_ids,
            self._cfg.show_gapp_reset,
            self._cfg.rail_agy_metric,
            self._cfg.rail_gapp_metric,
            self._cfg.agy_decimal_precision,
            self._cfg.show_gemini_panel,
            cust_ids,
            cust_err_msg,
        )

    def update_data(
        self,
        agy_snap: Optional[ProviderSnapshot],
        app_snap: Optional[ProviderSnapshot],
        custom_snap: Optional[ProviderSnapshot],
        gemini_status: Optional[GeminiCliStatus],
    ) -> None:
        self._snapshot = agy_snap
        self._app_snapshot = app_snap
        self._custom_snapshot = custom_snap
        self._gemini_status = gemini_status

        if self.is_morphing():
            self._pending_rebuild = True
            return

        # In-place animated update for BOTH expanded and collapsed rail modes -> ZERO flicker on refresh!
        new_key = self._compute_layout_key()
        if new_key == self._layout_key:
            gem_groups = filter_gemini_groups(agy_snap)
            st = agy_snap.status if agy_snap else "ok"
            if not self._cfg.collapsed and self._ring_rows:
                for g in gem_groups:
                    for b in g.buckets:
                        row = self._ring_rows.get(b.bucket_id)
                        if row is not None:
                            row.set_bucket(b, st, True, decimal_mode=self._cfg.agy_decimal_precision)
                            self._last_fracs[b.bucket_id] = b.remaining_fraction
                if self._cfg.show_gemini_app and app_snap and app_snap.groups:
                    for b in _filter_app_buckets(app_snap.groups[0].buckets, self._cfg):
                        row = self._ring_rows.get(b.bucket_id)
                        if row is not None:
                            row.set_bucket(b, app_snap.status, self._cfg.show_gapp_reset, decimal_mode=False)
                            self._last_fracs[b.bucket_id] = b.remaining_fraction
                if custom_snap and custom_snap.groups:
                    for g in custom_snap.groups:
                        for b in g.buckets:
                            row = self._ring_rows.get(b.bucket_id)
                            if row is not None:
                                row.set_bucket(b, "ok", True, decimal_mode=False)
                                self._last_fracs[b.bucket_id] = b.remaining_fraction
                self._update_refresh_tooltip()
                return
            if self._cfg.collapsed and self._rail_items:
                for g in gem_groups:
                    sel = _select_rail_buckets(g.buckets, self._cfg.rail_agy_metric)
                    for b in sel:
                        item = self._rail_items.get(b.bucket_id)
                        if item is None and self._cfg.rail_agy_metric == "min" and len(self._rail_items) == 1:
                            old_key = next(iter(self._rail_items))
                            item = self._rail_items.pop(old_key)
                            self._rail_items[b.bucket_id] = item
                        if item is not None:
                            lbl = f"AGY · {short_window_label(b)}"
                            pct_str = format_percent_text(b.percent, self._cfg.agy_decimal_precision)
                            detail = f"{pct_str}% · {compact_subtitle(b)}"
                            item.set_bucket(b, lbl, detail, st)
                            self._last_fracs[b.bucket_id] = b.remaining_fraction
                if self._rail_app_items and self._cfg.show_gemini_app and app_snap and app_snap.groups:
                    filtered = _filter_app_buckets(app_snap.groups[0].buckets, self._cfg)
                    selected = _select_rail_buckets(filtered, self._cfg.rail_gapp_metric)
                    for b in selected:
                        item = self._rail_app_items.get(b.bucket_id)
                        if item is None and self._cfg.rail_gapp_metric == "min" and len(self._rail_app_items) == 1:
                            old_key = next(iter(self._rail_app_items))
                            item = self._rail_app_items.pop(old_key)
                            self._rail_app_items[b.bucket_id] = item
                        if item is not None:
                            lbl = f"App · {short_window_label(b)}"
                            detail = f"{int(round(b.percent))}% · {compact_subtitle(b)}" if self._cfg.show_gapp_reset else f"{int(round(b.percent))}%"
                            item.set_bucket(b, lbl, detail, app_snap.status)
                            self._last_fracs[f"rail-{b.bucket_id}"] = b.remaining_fraction
                return

        self.rebuild(force=True)

    def update_countdowns(self) -> None:
        now = datetime.now(timezone.utc)
        for fn in self._row_updaters:
            fn(now)

    def animate_collapse_toggle(self, on_done=None) -> None:
        """Zero-ghost stationary-canvas morph anchored by screen quadrant (left/right & top/bottom)."""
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

        fade_out = QVariantAnimation(self)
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

            morph = QVariantAnimation(self)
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
                    self.update_data(self._snapshot, self._app_snapshot, self._custom_snapshot, self._gemini_status)

                in_fx = QGraphicsOpacityEffect(self._content_host)
                in_fx.setOpacity(0.0)
                self._content_host.setGraphicsEffect(in_fx)

                fade_in = QVariantAnimation(self)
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
                self._fade_anim = fade_in
                fade_in.start()

            morph.valueChanged.connect(_step)
            morph.finished.connect(_done)
            self._morph_anim = morph
            morph.start()

        fade_out.finished.connect(_after_fade_out)
        self._fade_anim = fade_out
        fade_out.start()

    def _clear_content(self) -> None:
        self._rail_tooltip.hide()
        self._row_updaters.clear()
        self._ring_rows.clear()
        self._rail_items.clear()
        self._rail_app_items.clear()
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

        # Note: Expand & Settings buttons intentionally hidden in collapsed rail mode

        gem_groups = filter_gemini_groups(self._snapshot)
        st = self._snapshot.status if self._snapshot else "ok"
        if gem_groups:
            for b in _select_rail_buckets(gem_groups[0].buckets, self._cfg.rail_agy_metric):
                lbl = f"AGY · {short_window_label(b)}"
                pct_str = format_percent_text(b.percent, self._cfg.agy_decimal_precision)
                detail = f"{pct_str}% · {compact_subtitle(b)}"
                start = self._last_fracs.get(b.bucket_id, b.remaining_fraction)
                item = RailItemWidget(self._rail_tooltip, lbl, detail, bucket=b, icon_kind="gemini", status=st, start_fraction=start)
                self._last_fracs[b.bucket_id] = b.remaining_fraction
                self._rail_items[b.bucket_id] = item
                self._row_updaters.append(
                    lambda now, it=item: it.update_tip_detail(
                        f"{format_percent_text(it._bucket.percent, self._cfg.agy_decimal_precision)}% · {compact_subtitle(it._bucket, now)}"
                    )
                    if it._bucket is not None
                    else None
                )
                self._content_lay.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)
        else:
            item = RailItemWidget(
                self._rail_tooltip,
                "未连接 agy" if st == "not_installed" else "等待数据",
                "点击展开查看详情",
                icon_kind="alert",
                clickable=True,
            )
            item.clicked.connect(self.collapse_toggled.emit)
            self._content_lay.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)

        if self._cfg.show_gemini_app and (self._cfg.show_gapp_5h or self._cfg.show_gapp_weekly):
            self._content_lay.addWidget(HairlineDivider())
            if self._app_snapshot and self._app_snapshot.groups:
                filtered = _filter_app_buckets(self._app_snapshot.groups[0].buckets, self._cfg)
                selected = _select_rail_buckets(filtered, self._cfg.rail_gapp_metric)
                for b in selected:
                    lbl = f"App · {short_window_label(b)}"
                    detail = f"{int(round(b.percent))}% · {compact_subtitle(b)}" if self._cfg.show_gapp_reset else f"{int(round(b.percent))}%"
                    start = self._last_fracs.get(f"rail-{b.bucket_id}", b.remaining_fraction)
                    app_item = RailItemWidget(
                        self._rail_tooltip,
                        lbl,
                        detail,
                        bucket=b,
                        icon_kind="gemini_app",
                        status=self._app_snapshot.status,
                        is_app=True,
                        clickable=True,
                        start_fraction=start,
                    )
                    self._last_fracs[f"rail-{b.bucket_id}"] = b.remaining_fraction
                    self._rail_app_items[b.bucket_id] = app_item
                    app_item.clicked.connect(lambda: webbrowser.open(GEMINI_APP_USAGE_URL))
                    self._content_lay.addWidget(app_item, 0, Qt.AlignmentFlag.AlignCenter)
            else:
                app_item = RailItemWidget(
                    self._rail_tooltip,
                    "Gemini App",
                    "未同步 · 点击打开用量页",
                    icon_kind="gemini_app",
                    clickable=True,
                )
                app_item.clicked.connect(lambda: webbrowser.open(GEMINI_APP_USAGE_URL))
                self._content_lay.addWidget(app_item, 0, Qt.AlignmentFlag.AlignCenter)
        # Note: Settings button intentionally hidden in collapsed rail mode

    def _rebuild_expanded(self) -> None:
        bot_pad = (WAVE_FOOTER_H + 6) if self._cfg.show_wave_footer else 10
        self._outer.setContentsMargins(SHADOW_PAD + 11, SHADOW_PAD + 11, SHADOW_PAD + 11, SHADOW_PAD + bot_pad)
        self._content_lay.setSpacing(2)
        self.setToolTip("")

        # Section 1 header: 'Antigravity · Gemini' aligned on the exact same row as Refresh icon (right-click Refresh for menu)
        hdr1 = QWidget()
        hdr1.setFixedHeight(24)
        h_lay = QHBoxLayout(hdr1)
        h_lay.setContentsMargins(0, 0, 2, 0)
        h_lay.setSpacing(4)
        h_lay.addWidget(
            CrispTextLabel("Antigravity · Gemini", pixel_size=12, color="#7D8796", height=24, left_pad=9),
            1,
        )

        self._refresh_btn = VectorIconButton("refresh", self._build_refresh_tooltip(), size=22)
        self._refresh_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._refresh_btn.customContextMenuRequested.connect(
            lambda pos: self._show_refresh_context_menu(self._refresh_btn.mapToGlobal(pos))
        )
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        h_lay.addWidget(self._refresh_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._content_lay.addWidget(hdr1)

        snap = self._snapshot
        st = snap.status if snap else "ok"
        gem_groups = filter_gemini_groups(snap)

        if gem_groups:
            for g in gem_groups:
                for b in g.buckets:
                    start = self._last_fracs.get(b.bucket_id)
                    row = RingQuotaRow(
                        b,
                        "gemini",
                        st,
                        f"{short_window_label(b)}限额",
                        is_app=False,
                        show_reset=True,
                        decimal_mode=self._cfg.agy_decimal_precision,
                        start_fraction=start,
                    )
                    self._last_fracs[b.bucket_id] = b.remaining_fraction
                    self._ring_rows[b.bucket_id] = row
                    self._content_lay.addWidget(row)
                    self._row_updaters.append(row.update_countdown)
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

        # Section 2: Gemini App (inline '刷新用量页 ↗' right on the header row; NO bottom sync row!)
        if self._cfg.show_gemini_app and (self._cfg.show_gapp_5h or self._cfg.show_gapp_weekly):
            self._content_lay.addWidget(HairlineDivider())
            has_app_data = bool(self._app_snapshot and self._app_snapshot.groups)
            gapp_hdr = SectionActionHeader(
                "Gemini App",
                "刷新用量页" if has_app_data else "打开用量页",
                tooltip="打开 gemini.google.com/usage",
                accent=QColor("#7D8796"),
            )
            gapp_hdr.clicked.connect(lambda: webbrowser.open(GEMINI_APP_USAGE_URL))
            self._content_lay.addWidget(gapp_hdr)

            if has_app_data:
                filtered = _filter_app_buckets(self._app_snapshot.groups[0].buckets, self._cfg)
                for b in filtered:
                    start = self._last_fracs.get(b.bucket_id)
                    row = RingQuotaRow(
                        b,
                        "gemini_app",
                        self._app_snapshot.status,
                        f"{short_window_label(b)}限额",
                        is_app=True,
                        show_reset=self._cfg.show_gapp_reset,
                        start_fraction=start,
                    )
                    self._last_fracs[b.bucket_id] = b.remaining_fraction
                    self._ring_rows[b.bucket_id] = row
                    self._content_lay.addWidget(row)
                    self._row_updaters.append(row.update_countdown)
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

        # Optional custom JSON groups
        if self._custom_snapshot:
            self._content_lay.addWidget(HairlineDivider())
            if self._custom_snapshot.groups:
                for g in self._custom_snapshot.groups:
                    for b in g.buckets:
                        start = self._last_fracs.get(b.bucket_id)
                        row = RingQuotaRow(b, "custom", "ok", f"{g.name} · {short_window_label(b)}", is_app=False, show_reset=True, start_fraction=start)
                        self._last_fracs[b.bucket_id] = b.remaining_fraction
                        self._ring_rows[b.bucket_id] = row
                        self._content_lay.addWidget(row)
                        self._row_updaters.append(row.update_countdown)
            elif self._custom_snapshot.message:
                err = QLabel(self._custom_snapshot.message)
                err.setWordWrap(True)
                err.setStyleSheet("color: #C0392B; font-size: 12px; padding: 2px 8px;")
                self._content_lay.addWidget(err)

        # Optional Gemini CLI / AI Studio footer rows
        if self._cfg.show_gemini_panel:
            self._content_lay.addWidget(HairlineDivider())
            if self._gemini_status and self._gemini_status.installed:
                ver_txt = f"v{self._gemini_status.version}" if self._gemini_status.version else "已安装"
                gem_tip = "企业 Gemini Code Assist 请在终端使用 /stats model。"
            else:
                ver_txt = "未安装"
                gem_tip = "未检测到独立的 gemini CLI"
            self._content_lay.addWidget(UtilityRow("terminal", "Gemini CLI", ver_txt, tooltip=gem_tip, clickable=False))
            studio_row = UtilityRow("external", "AI Studio", "打开", tooltip="在浏览器打开 Google AI Studio", clickable=True)
            studio_row.clicked.connect(lambda: webbrowser.open(AI_STUDIO_URL))
            self._content_lay.addWidget(studio_row)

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
        self.cfg = cfg
        self._snapshot: Optional[ProviderSnapshot] = None
        self._app_snapshot: Optional[ProviderSnapshot] = load_cached_gemini_app()
        self._custom_snapshot: Optional[ProviderSnapshot] = None
        self._gemini_status: Optional[GeminiCliStatus] = None
        self._worker: Optional[FetchWorker] = None
        self._notified_keys: set[str] = set()
        self._gemini_checked = False
        self._tray_hint_shown = False

        self.widget = QuotaFloatingWidget(self.cfg)
        self.widget.refresh_requested.connect(self.refresh_now)
        self.widget.settings_requested.connect(self.open_settings)
        self.widget.collapse_toggled.connect(self.toggle_collapse)
        self.widget.close_requested.connect(self.handle_widget_close)
        self.widget.position_changed.connect(self._save_position)

        self.tray = QSystemTrayIcon(make_tray_icon(None, "ok"), self)
        self.tray.activated.connect(self._on_tray_activated)
        self._build_tray_menu()

        self._bridge_received.connect(self._on_bridge_update)
        self._bridge = GeminiAppBridgeServer(lambda snap: self._bridge_received.emit(snap))
        self._bridge.start()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self.refresh_now)
        self._countdown_timer = QTimer(self)
        self._countdown_timer.timeout.connect(self.widget.update_countdowns)
        self._countdown_timer.start(30_000)

        self.apply_display_mode(self.cfg.display_mode)
        self._sync_ui()
        self._restart_timer()
        QTimer.singleShot(250, self.refresh_now)

    def _shutdown(self) -> None:
        self._refresh_timer.stop()
        self._countdown_timer.stop()
        self._bridge.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)

    def _on_bridge_update(self, snap: ProviderSnapshot) -> None:
        self._app_snapshot = snap
        self._sync_ui()
        self._check_low_quota_alerts(snap)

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
        refresh_act.triggered.connect(self.refresh_now)
        menu.addAction(refresh_act)

        open_app_act = QAction("打开 Gemini App 用量页", menu)
        open_app_act.triggered.connect(lambda: webbrowser.open(GEMINI_APP_USAGE_URL))
        menu.addAction(open_app_act)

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
        quit_act.triggered.connect(QApplication.quit)
        menu.addAction(quit_act)

        self.tray.setContextMenu(menu)

    def _restart_timer(self) -> None:
        self._refresh_timer.stop()
        self._refresh_timer.start(self.cfg.refresh_interval_sec * 1000)

    def _set_mode_and_save(self, mode: str) -> None:
        self.cfg.display_mode = mode
        save_config(self.cfg)
        self.apply_display_mode(mode)

    def apply_display_mode(self, mode: str) -> None:
        if mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)
        tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        if mode == "floating":
            self.widget.show()
            self.tray.hide()
        elif mode == "tray" and tray_available:
            self.widget.hide()
            self.tray.show()
        else:
            self.widget.show()
            if tray_available:
                self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.widget.isVisible():
                self.widget.hide()
            else:
                self.widget.show()
                self.widget.raise_()

    def refresh_now(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        # Signal browser extension to immediately sync Gemini App alongside agy!
        self._bridge.request_refresh()
        self.widget.set_refreshing(True)
        need_gemini = self.cfg.show_gemini_panel and not self._gemini_checked
        worker = FetchWorker(
            self.cfg.agy_path,
            self.cfg.custom_command,
            self.cfg.custom_label,
            need_gemini,
            self,
        )

        def _cleanup_worker(w: FetchWorker = worker) -> None:
            if self._worker is w:
                self._worker = None
            w.deleteLater()

        worker.finished_fetch.connect(self._on_fetch_done)
        worker.finished.connect(_cleanup_worker)
        self._worker = worker
        worker.start()

    def _on_fetch_done(
        self,
        agy_snap: ProviderSnapshot,
        custom_snap: Optional[ProviderSnapshot],
        gemini_status: Optional[GeminiCliStatus],
    ) -> None:
        self.widget.set_refreshing(False)
        if gemini_status is not None:
            self._gemini_status = gemini_status
            self._gemini_checked = True

        if agy_snap.status == "ok" or not (self._snapshot and self._snapshot.groups):
            self._snapshot = agy_snap
        else:
            self._snapshot.status = agy_snap.status
            self._snapshot.message = agy_snap.message
            self._snapshot.fetched_at = agy_snap.fetched_at

        self._custom_snapshot = custom_snap
        self._sync_ui()
        self._check_low_quota_alerts(agy_snap)

    def _check_low_quota_alerts(self, snap: ProviderSnapshot) -> None:
        threshold = self.cfg.notify_threshold
        if threshold <= 0 or snap.status != "ok" or not self.tray.isVisible():
            return
        for g in snap.groups:
            if not g.is_gemini and g.source != "gemini_app":
                continue
            if g.source == "gemini_app":
                if not self.cfg.show_gemini_app:
                    continue
                buckets = _filter_app_buckets(g.buckets, self.cfg)
            else:
                buckets = g.buckets
            for b in buckets:
                prefix = f"{b.bucket_id}:"
                if b.percent >= threshold + 2.0:
                    self._notified_keys = {k for k in self._notified_keys if not k.startswith(prefix)}
                    continue
                if b.percent < threshold:
                    rt_key = b.reset_time.isoformat() if b.reset_time else (b.reset_text or "none")
                    key = f"{prefix}{rt_key}"
                    if key not in self._notified_keys:
                        self._notified_keys.add(key)
                        use_dec = self.cfg.agy_decimal_precision and g.source != "gemini_app"
                        pct_txt = format_percent_text(b.percent, use_dec)
                        self.tray.showMessage(
                            "Quota 额度提醒",
                            f"{g.name} · {short_window_label(b)} 剩余 {pct_txt}%（{compact_subtitle(b)}）",
                            QSystemTrayIcon.MessageIcon.Warning,
                            5000,
                        )

    def _sync_ui(self) -> None:
        self.widget.update_data(
            self._snapshot,
            self._app_snapshot,
            self._custom_snapshot,
            self._gemini_status,
        )
        pct = pick_primary_percent(self._snapshot, self._app_snapshot, self.cfg.tray_metric, self.cfg)
        st = self._snapshot.status if self._snapshot else "ok"
        gem_has_buckets = any(g.buckets for g in filter_gemini_groups(self._snapshot))
        app_visible = (
            self.cfg.show_gemini_app
            and bool(self._app_snapshot and self._app_snapshot.groups)
            and bool(_filter_app_buckets(self._app_snapshot.groups[0].buckets, self.cfg))
        )
        showing_app = app_visible and (self.cfg.tray_metric == "gapp_min" or not gem_has_buckets)
        self.tray.setIcon(make_tray_icon(pct, st, is_app=showing_app))
        self.tray.setToolTip(build_tooltip(self._snapshot, self._app_snapshot, self._custom_snapshot, self.cfg))

        if self._snapshot and self._snapshot.fetched_at:
            t = self._snapshot.fetched_at.astimezone().strftime("%H:%M:%S")
            suffix = "（异常）" if self._snapshot.status not in ("ok", "init", "") else ""
            self._menu_status_action.setText(f"上次更新：{t}{suffix}")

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
        if self.cfg.display_mode == "floating" or not QSystemTrayIcon.isSystemTrayAvailable():
            QApplication.quit()
        else:
            self.widget.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    "Quota 额度监控",
                    "已隐藏到任务栏托盘，单击托盘图标可重新显示。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )

    def _save_position(self, x: int, y: int) -> None:
        self.cfg.window_x = x
        self.cfg.window_y = y
        save_config(self.cfg)

    def open_settings(self) -> None:
        old_interval = self.cfg.refresh_interval_sec
        old_mode = self.cfg.display_mode
        old_agy = self.cfg.agy_path
        old_cmd = self.cfg.custom_command
        old_label = self.cfg.custom_label
        dlg = SettingsDialog(self.cfg, self.widget if self.widget.isVisible() else None)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._top_action.setChecked(self.cfg.always_on_top)
            self.widget.apply_window_flags()
            self._sync_ui()
            self.widget.update()
            if self.cfg.display_mode != old_mode:
                self.apply_display_mode(self.cfg.display_mode)
            if self.cfg.refresh_interval_sec != old_interval:
                self._restart_timer()
            need_refresh = (
                self.cfg.agy_path != old_agy
                or self.cfg.custom_command != old_cmd
                or (bool(self.cfg.custom_command) and self.cfg.custom_label != old_label)
                or (self.cfg.show_gemini_panel and not self._gemini_checked)
            )
            if need_refresh:
                if self.cfg.agy_path != old_agy:
                    self._gemini_checked = False
                self.refresh_now()
