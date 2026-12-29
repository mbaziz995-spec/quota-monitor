from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from config import AppConfig, is_autostart_enabled, save_config, set_autostart
from widgets import (
    COL_TEXT_PRIMARY,
    CSS_FONT_STACK,
    SHADOW_PAD,
    CrispTextLabel,
    GlassButton,
    GlassChipToggle,
    GlassComboBox,
    GlassSlider,
    SegmentedControl,
    ToggleSwitch,
    VectorIconButton,
    clamp_and_snap_pos,
    disable_dwm_frame_and_corners,
    draw_vector_icon,
    make_ui_font,
)

CTRL_W = 212


def _card_frame() -> QFrame:
    f = QFrame()
    f.setObjectName("GroupCard")
    return f


def _sep_line() -> QWidget:
    wrap = QWidget()
    wrap.setFixedHeight(1)
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(14, 0, 14, 0)
    lay.setSpacing(0)
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet("background-color: rgba(15, 23, 42, 0.06); border: none;")
    lay.addWidget(line)
    return wrap


def _row_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setFont(make_ui_font(12))
    lbl.setStyleSheet("color: #1A1D21; background: transparent;")
    return lbl


def _switch_row(title: str, subtitle: str, checked: bool) -> tuple[QWidget, ToggleSwitch]:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(12, 4, 12, 4)
    lay.setSpacing(10)

    txt = QVBoxLayout()
    txt.setContentsMargins(0, 0, 0, 0)
    txt.setSpacing(1)
    t_lbl = _row_label(title)
    txt.addWidget(t_lbl)
    if subtitle:
        s_lbl = QLabel(subtitle)
        s_lbl.setFont(make_ui_font(12))
        s_lbl.setStyleSheet("color: #7D8796; background: transparent;")
        txt.addWidget(s_lbl)
    lay.addLayout(txt, 1)

    sw = ToggleSwitch(checked)
    lay.addWidget(sw)
    return w, sw


def _control_row(title: str, control: QWidget) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(12, 3, 12, 3)
    lay.setSpacing(10)
    lay.addWidget(_row_label(title))
    lay.addStretch(1)
    control.setFixedWidth(CTRL_W)
    lay.addWidget(control)
    return w


class _DrawerHeaderButton(QWidget):
    """Unified frosted-glass full-width collapsible section trigger with rotating chevron."""

    def __init__(self, text: str, expanded: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._text = text
        self._expanded = expanded
        self._on_click = on_click
        self._hover = False
        self._rot = 90.0 if expanded else 0.0
        self._rot_anim: Optional[QVariantAnimation] = None
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        if self._rot_anim is not None:
            self._rot_anim.stop()
        anim = QVariantAnimation(self)
        anim.setDuration(200)
        anim.setStartValue(self._rot)
        anim.setEndValue(90.0 if expanded else 0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(lambda v: (setattr(self, "_rot", float(v)), self.update()))
        self._rot_anim = anim
        anim.start()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        if self._hover:
            r = QRectF(6, 4, self.width() - 12, self.height() - 8)
            p.setBrush(QColor(255, 255, 255, 86))
            p.setPen(QPen(QColor(255, 255, 255, 155), 1.0))
            p.drawRoundedRect(r, 9, 9)
        p.setFont(make_ui_font(12))
        p.setPen(QColor("#1A1D21" if self._hover else "#4B5563"))
        p.drawText(QRect(14, 0, self.width() - 46, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)
        cr = QRectF(self.width() - 28, (self.height() - 12) / 2.0, 12, 12)
        p.save()
        p.translate(cr.center())
        p.rotate(self._rot)
        p.translate(-cr.center())
        draw_vector_icon(p, "chevron_right", cr, QColor("#5F6977"), 1.5)
        p.restore()
        p.end()


class SettingsDialog(QDialog):
    """Organized frameless Quay frosted-glass Settings panel with aligned 232px controls and unified glass buttons."""

    def __init__(self, cfg: AppConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._preview_opacity = max(0.65, min(1.0, cfg.opacity))
        self._inner_cards: list[QFrame] = []
        self._drag_offset: Optional[QPoint] = None
        self._advanced_open = bool(cfg.agy_path or cfg.custom_command)
        self._adv_anim: Optional[QVariantAnimation] = None

        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFixedWidth(416 + SHADOW_PAD * 2)
        self.setFont(make_ui_font(12))

        self.setStyleSheet(
            f"""
            QDialog {{
                font-family: {CSS_FONT_STACK};
                font-size: 12px;
                font-weight: 400;
                color: #1A1D21;
                background: transparent;
            }}
            QLabel {{ color: #1A1D21; font-size: 12px; font-weight: 400; background: transparent; }}
            QLineEdit {{
                background-color: rgba(255, 255, 255, 0.38);
                color: #1A1D21;
                border: 1px solid rgba(15, 23, 42, 0.10);
                border-radius: 9px;
                padding: 6px 10px;
                font-size: 12px;
                font-weight: 400;
            }}
            QLineEdit:hover {{
                background-color: rgba(255, 255, 255, 0.52);
                border-color: rgba(15, 23, 42, 0.16);
            }}
            QLineEdit:focus {{
                background-color: rgba(255, 255, 255, 0.68);
                border-color: rgba(242, 110, 61, 0.65);
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(SHADOW_PAD + 14, SHADOW_PAD + 8, SHADOW_PAD + 14, SHADOW_PAD + 10)
        root.setSpacing(4)

        # Header
        hdr = QHBoxLayout()
        hdr.setContentsMargins(4, 0, 0, 1)
        hdr.setSpacing(7)
        icon_holder = QWidget()
        icon_holder.setFixedSize(18, 18)

        def _paint_hdr_ic(_ev) -> None:
            p = QPainter(icon_holder)
            draw_vector_icon(p, "settings", QRectF(1, 1, 16, 16), COL_TEXT_PRIMARY, 1.5)
            p.end()

        icon_holder.paintEvent = _paint_hdr_ic
        hdr.addWidget(icon_holder)
        hdr.addWidget(CrispTextLabel("设置", pixel_size=14, color="#181C21", height=22, left_pad=0), 1)
        close_btn = VectorIconButton("close", "关闭", size=22)
        close_btn.clicked.connect(self.reject)
        hdr.addWidget(close_btn)
        root.addLayout(hdr)

        # Card 1: 窗口与刷新 (all controls aligned to 212px column)
        root.addSpacing(1)
        root.addWidget(CrispTextLabel("窗口与刷新", pixel_size=12, color="#7D8796", height=18, left_pad=8))
        card1 = _card_frame()
        self._inner_cards.append(card1)
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(0, 2, 0, 2)
        c1.setSpacing(0)

        self.mode_seg = SegmentedControl(
            [("both", "悬浮+托盘"), ("floating", "仅小窗"), ("tray", "仅托盘")],
            cfg.display_mode,
        )
        c1.addWidget(_control_row("显示模式", self.mode_seg))
        c1.addWidget(_sep_line())

        self.interval_seg = SegmentedControl(
            [(30, "30s"), (60, "1分"), (120, "2分"), (300, "5分"), (600, "10分")],
            cfg.refresh_interval_sec,
        )
        self._interval_dirty = False
        self.interval_seg.changed.connect(lambda _v: setattr(self, "_interval_dirty", True))
        c1.addWidget(_control_row("刷新间隔", self.interval_seg))
        c1.addWidget(_sep_line())

        op_wrap = QWidget()
        op_lay = QHBoxLayout(op_wrap)
        op_lay.setContentsMargins(0, 0, 0, 0)
        op_lay.setSpacing(10)
        self.opacity_slider = GlassSlider()
        self.opacity_slider.setRange(65, 100)
        self.opacity_slider.setValue(int(round(cfg.opacity * 100)))
        self.opacity_lbl = QLabel(f"{self.opacity_slider.value()}%")
        self.opacity_lbl.setFont(make_ui_font(12))
        self.opacity_lbl.setFixedWidth(36)
        self.opacity_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.opacity_lbl.setStyleSheet("color: #5F6977; background: transparent;")
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        op_lay.addWidget(self.opacity_slider, 1)
        op_lay.addWidget(self.opacity_lbl)
        c1.addWidget(_control_row("玻璃透明度", op_wrap))
        c1.addWidget(_sep_line())

        r_wave, self.wave_sw = _switch_row("显示底部波浪", "", cfg.show_wave_footer)
        c1.addWidget(r_wave)
        c1.addWidget(_sep_line())

        self.metric_combo = GlassComboBox(opacity_getter=lambda: self._preview_opacity)
        self.metric_combo.addItem("AGY Gemini 最低（推荐）", "gemini_min")
        self.metric_combo.addItem("AGY Gemini 5小时", "gemini_5h")
        self.metric_combo.addItem("AGY Gemini 每周", "gemini_weekly")
        self.metric_combo.addItem("Gemini App 最低", "gapp_min")
        self.metric_combo.setCurrentIndex(max(0, self.metric_combo.findData(cfg.tray_metric)))
        c1.addWidget(_control_row("托盘数字", self.metric_combo))
        c1.addWidget(_sep_line())

        self.notify_combo = GlassComboBox(opacity_getter=lambda: self._preview_opacity)
        for val, text in ((0, "关闭提醒"), (10, "低于 10% 提醒"), (20, "低于 20% 提醒"), (30, "低于 30% 提醒")):
            self.notify_combo.addItem(text, val)
        idx = self.notify_combo.findData(cfg.notify_threshold)
        self._notify_dirty = False
        if idx >= 0:
            self.notify_combo.setCurrentIndex(idx)
        else:
            self.notify_combo.addItem(f"低于 {cfg.notify_threshold}% 提醒", cfg.notify_threshold)
            self.notify_combo.setCurrentIndex(self.notify_combo.count() - 1)
        self.notify_combo.activated.connect(lambda _i: setattr(self, "_notify_dirty", True))
        self._notify_row = _control_row("低额度提醒", self.notify_combo)
        c1.addWidget(self._notify_row)
        self.mode_seg.changed.connect(self._sync_notify_mode_state)
        self._sync_notify_mode_state(cfg.display_mode)
        root.addWidget(card1)

        # Card 2: 额度与竖条显示 (cleanly groups AGY precision, Gemini App chips, and collapsed rail rings)
        root.addSpacing(3)
        root.addWidget(CrispTextLabel("额度与竖条显示", pixel_size=12, color="#7D8796", height=18, left_pad=8))
        card2 = _card_frame()
        self._inner_cards.append(card2)
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(0, 2, 0, 2)
        c2.setSpacing(0)

        self.rail_agy_seg = SegmentedControl(
            [("both", "两项"), ("min", "较少"), ("5h", "5h"), ("weekly", "周")],
            cfg.rail_agy_metric,
        )
        c2.addWidget(_control_row("AGY 竖条环", self.rail_agy_seg))
        c2.addWidget(_sep_line())

        self.rail_gapp_seg = SegmentedControl(
            [("both", "两项"), ("min", "较少"), ("5h", "5h"), ("weekly", "周")],
            cfg.rail_gapp_metric,
        )
        c2.addWidget(_control_row("App 竖条环", self.rail_gapp_seg))
        c2.addWidget(_sep_line())

        r_prec, self.prec_sw = _switch_row("AGY 精确到 0.1%", "", cfg.agy_decimal_precision)
        c2.addWidget(r_prec)
        c2.addWidget(_sep_line())

        r_main, self.gapp_sw = _switch_row("显示 Gemini App 额度", "", cfg.show_gemini_app)
        c2.addWidget(r_main)
        c2.addWidget(_sep_line())

        chips_wrap = QWidget()
        chips_lay = QHBoxLayout(chips_wrap)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(6)
        self.gapp_5h_sw = GlassChipToggle("5 小时", cfg.show_gapp_5h)
        self.gapp_wk_sw = GlassChipToggle("每周", cfg.show_gapp_weekly)
        self.gapp_rt_sw = GlassChipToggle("重置时间", cfg.show_gapp_reset)
        chips_lay.addWidget(self.gapp_5h_sw, 1)
        chips_lay.addWidget(self.gapp_wk_sw, 1)
        chips_lay.addWidget(self.gapp_rt_sw, 1)
        self._gapp_chips_row = _control_row("App 显示项", chips_wrap)
        c2.addWidget(self._gapp_chips_row)

        self.gapp_sw.toggled.connect(self._sync_gapp_sub_state)
        self.gapp_5h_sw.toggled.connect(self._on_gapp_chip_toggled)
        self.gapp_wk_sw.toggled.connect(self._on_gapp_chip_toggled)
        self._sync_gapp_sub_state(cfg.show_gemini_app)
        root.addWidget(card2)

        # Card 3: 系统与高级 (clean single card including integrated collapsible advanced drawer)
        root.addSpacing(3)
        root.addWidget(CrispTextLabel("系统与高级", pixel_size=12, color="#7D8796", height=18, left_pad=8))
        card3 = _card_frame()
        self._inner_cards.append(card3)
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(0, 2, 0, 2)
        c3.setSpacing(0)

        r_top, self.top_sw = _switch_row("悬浮小窗始终置顶", "", cfg.always_on_top)
        c3.addWidget(r_top)
        c3.addWidget(_sep_line())
        r_auto, self.auto_sw = _switch_row("开机自动启动", "", is_autostart_enabled())
        c3.addWidget(r_auto)
        c3.addWidget(_sep_line())
        r_cli, self.cli_sw = _switch_row("显示 Gemini CLI / AI Studio 行", "", cfg.show_gemini_panel)
        c3.addWidget(r_cli)
        c3.addWidget(_sep_line())

        self._adv_hdr = _DrawerHeaderButton("高级：agy 路径与自定义命令", self._advanced_open, self._toggle_advanced)
        c3.addWidget(self._adv_hdr)

        self._adv_body = QWidget()
        ca = QVBoxLayout(self._adv_body)
        ca.setContentsMargins(14, 2, 14, 8)
        ca.setSpacing(5)

        agy_row = QHBoxLayout()
        agy_row.setSpacing(8)
        al = _row_label("agy 路径")
        al.setFixedWidth(68)
        self.agy_edit = QLineEdit(cfg.agy_path)
        self.agy_edit.setFixedHeight(28)
        self.agy_edit.setPlaceholderText("留空自动检测 agy.exe")
        br = GlassButton("浏览", variant="neutral", height=28, min_width=64, radius=9.0)
        br.clicked.connect(self._browse_agy)
        agy_row.addWidget(al)
        agy_row.addWidget(self.agy_edit, 1)
        agy_row.addWidget(br)
        ca.addLayout(agy_row)

        cl_row = QHBoxLayout()
        cl_row.setSpacing(8)
        cll = _row_label("自定义名")
        cll.setFixedWidth(68)
        self.custom_label_edit = QLineEdit(cfg.custom_label)
        self.custom_label_edit.setFixedHeight(28)
        self.custom_label_edit.setPlaceholderText("例如：API 脚本")
        cl_row.addWidget(cll)
        cl_row.addWidget(self.custom_label_edit, 1)
        ca.addLayout(cl_row)

        cc_row = QHBoxLayout()
        cc_row.setSpacing(8)
        ccl = _row_label("查询命令")
        ccl.setFixedWidth(68)
        self.custom_cmd_edit = QLineEdit(cfg.custom_command)
        self.custom_cmd_edit.setFixedHeight(28)
        self.custom_cmd_edit.setPlaceholderText("可选：输出兼容 JSON 的命令")
        cc_row.addWidget(ccl)
        cc_row.addWidget(self.custom_cmd_edit, 1)
        ca.addLayout(cc_row)

        self._adv_body.setVisible(self._advanced_open)
        if not self._advanced_open:
            self._adv_body.setMaximumHeight(0)
        c3.addWidget(self._adv_body)
        root.addWidget(card3)

        # Unified frosted-glass footer buttons
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.addStretch()
        cancel_btn = GlassButton("取消", variant="neutral", height=32, min_width=86, radius=10.0)
        cancel_btn.clicked.connect(self.reject)
        save_btn = GlassButton("保存设置", variant="accent", height=32, min_width=102, radius=10.0)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addSpacing(8)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

        self.adjustSize()
        self._apply_card_opacity()

    def _apply_card_opacity(self) -> None:
        card_a = int(round(218 * (0.62 + 0.38 * self._preview_opacity)))
        qss = (
            f"QFrame#GroupCard {{ background-color: rgba(255, 255, 255, {card_a}); "
            "border: 1px solid rgba(255, 255, 255, 195); border-radius: 14px; }"
        )
        for c in self._inner_cards:
            c.setStyleSheet(qss)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        disable_dwm_frame_and_corners(self)
        cx, cy = clamp_and_snap_pos(self.x(), self.y(), self.width(), self.height(), snap=False)
        if cx != self.x() or cy != self.y():
            self.move(cx, cy)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        card = QRectF(SHADOW_PAD, SHADOW_PAD, self.width() - SHADOW_PAD * 2, self.height() - SHADOW_PAD * 2)
        for spread, alpha, dy in ((9, 5, 4), (6, 8, 3), (3, 10, 2), (1.2, 13, 1)):
            sr = card.adjusted(-spread, -spread + dy, spread, spread + dy)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(sr, 22 + spread * 0.4, 22 + spread * 0.4)

        clip = QPainterPath()
        clip.addRoundedRect(card, 22, 22)
        p.save()
        p.setClipPath(clip)

        op = self._preview_opacity
        base = QLinearGradient(card.topLeft(), card.bottomLeft())
        base.setColorAt(0.0, QColor(246, 248, 251, int(round(244 * op))))
        base.setColorAt(1.0, QColor(235, 240, 246, int(round(244 * op))))
        p.fillPath(clip, base)

        glow = QRadialGradient(QPointF(card.right() + 24, card.top() + card.height() * 0.35), card.width() * 0.72)
        glow.setColorAt(0.0, QColor(250, 142, 98, int(round(78 * op))))
        glow.setColorAt(0.55, QColor(250, 174, 138, int(round(32 * op))))
        glow.setColorAt(1.0, QColor(250, 174, 138, 0))
        p.fillRect(card, glow)

        cool = QRadialGradient(QPointF(card.left() + 20, card.bottom() - 40), card.width() * 0.78)
        cool.setColorAt(0.0, QColor(175, 198, 214, int(round(44 * op))))
        cool.setColorAt(1.0, QColor(175, 198, 214, 0))
        p.fillRect(card, cool)
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 232), 1.3))
        p.drawRoundedRect(card.adjusted(0.8, 0.8, -0.8, -0.8), 21.2, 21.2)
        p.setPen(QPen(QColor(15, 23, 42, 26), 1.0))
        p.drawRoundedRect(card, 22, 22)
        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= SHADOW_PAD + 48:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            raw = event.globalPosition().toPoint() - self._drag_offset
            cx, cy = clamp_and_snap_pos(raw.x(), raw.y(), self.width(), self.height(), snap=False)
            self.move(cx, cy)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def _on_opacity_changed(self, value: int) -> None:
        self.opacity_lbl.setText(f"{value}%")
        self._preview_opacity = max(0.65, min(1.0, value / 100.0))
        self._apply_card_opacity()
        self.update()

    def _sync_notify_mode_state(self, mode: object) -> None:
        has_tray = str(mode) != "floating"
        self.notify_combo.setEnabled(has_tray)
        self._notify_row.setToolTip("" if has_tray else "低额度系统通知仅在启用任务栏托盘时生效")
        self.notify_combo.update()

    def _on_gapp_chip_toggled(self, _checked: bool) -> None:
        if self.gapp_sw.isChecked() and not self.gapp_5h_sw.isChecked() and not self.gapp_wk_sw.isChecked():
            self.gapp_sw.setChecked(False)

    def _sync_gapp_sub_state(self, enabled: bool) -> None:
        if enabled and not self.gapp_5h_sw.isChecked() and not self.gapp_wk_sw.isChecked():
            self.gapp_5h_sw.setChecked(True)
            self.gapp_wk_sw.setChecked(True)
        for w in (self.gapp_5h_sw, self.gapp_wk_sw, self.gapp_rt_sw, self._gapp_chips_row):
            w.setEnabled(enabled)
            w.update()
        if hasattr(self, "rail_gapp_seg"):
            self.rail_gapp_seg.setEnabled(enabled)
            self.rail_gapp_seg.update()

    def _toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        self._adv_hdr.set_expanded(self._advanced_open)
        if self._adv_anim is not None:
            self._adv_anim.stop()

        target_body_h = self._adv_body.sizeHint().height() if self._advanced_open else 0
        start_body_h = self._adv_body.height() if self._adv_body.isVisible() else 0
        if self._advanced_open:
            self._adv_body.setVisible(True)
            self._adv_body.setMaximumHeight(start_body_h)

        start_dlg_h = self.height()
        base_dlg_h = start_dlg_h - start_body_h
        target_dlg_h = base_dlg_h + target_body_h
        start_x, start_y = self.x(), self.y()
        target_x, target_y = clamp_and_snap_pos(start_x, start_y, self.width(), target_dlg_h, snap=False)

        anim = QVariantAnimation(self)
        anim.setDuration(220)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def _step(val: float) -> None:
            t = float(val)
            bh = int(round(start_body_h + (target_body_h - start_body_h) * t))
            self._adv_body.setMaximumHeight(bh)
            self.setFixedHeight(int(round(start_dlg_h + (target_dlg_h - start_dlg_h) * t)))
            if target_y != start_y:
                self.move(target_x, int(round(start_y + (target_y - start_y) * t)))

        def _done() -> None:
            self._adv_body.setMaximumHeight(16777215 if self._advanced_open else 0)
            self._adv_body.setVisible(self._advanced_open)
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.layout().activate()
            self.resize(self.width(), target_dlg_h)
            cx, cy = clamp_and_snap_pos(self.x(), self.y(), self.width(), self.height(), snap=False)
            if cx != self.x() or cy != self.y():
                self.move(cx, cy)
            self._apply_card_opacity()
            self.update()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        self._adv_anim = anim
        anim.start()

    def _browse_agy(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 agy CLI 可执行文件", "", "Executable (*.exe *.cmd);;All Files (*)"
        )
        if path:
            self.agy_edit.setText(path)

    def _on_save(self) -> None:
        self._cfg.display_mode = str(self.mode_seg.currentData())
        if self._interval_dirty or self._cfg.refresh_interval_sec in (30, 60, 120, 300, 600):
            self._cfg.refresh_interval_sec = int(self.interval_seg.currentData())
        self._cfg.tray_metric = str(self.metric_combo.currentData())
        self._cfg.rail_agy_metric = str(self.rail_agy_seg.currentData())
        self._cfg.rail_gapp_metric = str(self.rail_gapp_seg.currentData())
        self._cfg.opacity = self.opacity_slider.value() / 100.0
        self._cfg.show_wave_footer = self.wave_sw.isChecked()
        if self._notify_dirty or self._cfg.notify_threshold in (0, 10, 20, 30):
            self._cfg.notify_threshold = int(self.notify_combo.currentData())
        self._cfg.show_gemini_app = self.gapp_sw.isChecked()
        self._cfg.show_gapp_5h = self.gapp_5h_sw.isChecked()
        self._cfg.show_gapp_weekly = self.gapp_wk_sw.isChecked()
        self._cfg.show_gapp_reset = self.gapp_rt_sw.isChecked()
        self._cfg.always_on_top = self.top_sw.isChecked()
        self._cfg.agy_decimal_precision = self.prec_sw.isChecked()
        self._cfg.show_gemini_panel = self.cli_sw.isChecked()
        self._cfg.agy_path = self.agy_edit.text().strip()
        self._cfg.custom_label = self.custom_label_edit.text().strip() or "自定义额度"
        self._cfg.custom_command = self.custom_cmd_edit.text().strip()
        self._cfg.sanitize()
        save_config(self._cfg)
        try:
            set_autostart(self.auto_sw.isChecked())
        except OSError as exc:
            QMessageBox.warning(self, "提示", f"设置开机自启失败：{exc}")
        self.accept()
