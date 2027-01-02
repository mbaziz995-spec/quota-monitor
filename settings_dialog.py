from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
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
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config import AppConfig, is_autostart_enabled, save_config, set_autostart
from widgets import (
    COL_TEXT_PRIMARY,
    CSS_FONT_STACK,
    SHADOW_PAD,
    CrispTextLabel,
    FocusRingOverlay,
    GlassButton,
    GlassChipToggle,
    GlassComboBox,
    GlassLineEdit,
    GlassSlider,
    HighRefreshAnimation,
    HoverSurface,
    ObsidianTooltip,
    SegmentedControl,
    ToggleSwitch,
    VectorIconButton,
    clamp_and_snap_pos,
    disable_dwm_frame_and_corners,
    draw_vector_icon,
    make_ui_font,
    lerp_color,
    new_animation,
    draw_keyboard_focus,
)

CTRL_W = 228


def _card_frame() -> HoverSurface:
    f = HoverSurface(settings=True)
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
    lay.setContentsMargins(14, 3, 14, 3)
    lay.setSpacing(10)

    txt = QVBoxLayout()
    txt.setContentsMargins(0, 0, 0, 0)
    txt.setSpacing(1)
    t_lbl = _row_label(title)
    t_lbl.setWordWrap(True)
    txt.addWidget(t_lbl)
    if subtitle:
        s_lbl = QLabel(subtitle)
        s_lbl.setFont(make_ui_font(12))
        s_lbl.setStyleSheet("color: #7D8796; background: transparent;")
        txt.addWidget(s_lbl)
    lay.addLayout(txt, 1)

    sw = ToggleSwitch(checked)
    sw.setAccessibleName(title)
    lay.addWidget(sw)
    return w, sw


def _control_row(title: str, control: QWidget) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(14, 3, 14, 3)
    lay.setSpacing(10)
    lay.addWidget(_row_label(title))
    lay.addStretch(1)
    control.setFixedWidth(CTRL_W)
    control.setAccessibleName(title)
    lay.addWidget(control)
    return w


class _DrawerHeaderButton(QWidget):
    """Unified frosted-glass full-width collapsible section trigger with rotating chevron."""

    def __init__(self, text: str, expanded: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._text = text
        self._expanded = expanded
        self._on_click = on_click
        self._rot = 90.0 if expanded else 0.0
        self._rot_anim: Optional[HighRefreshAnimation] = None
        self.setFixedHeight(30)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        anim = new_animation(self, "_rot_anim")
        anim.setDuration(200)
        anim.setStartValue(self._rot)
        anim.setEndValue(90.0 if expanded else 0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(lambda v: (setattr(self, "_rot", float(v)), self.update()))
        anim.start()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._on_click()
            event.accept()
            return
        super().keyPressEvent(event)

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
        p.setFont(make_ui_font(12))
        p.setPen(lerp_color(QColor("#4B5563"), COL_TEXT_PRIMARY, self._rot / 90))
        p.drawText(QRect(14, 0, self.width() - 46, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)
        cr = QRectF(self.width() - 28, (self.height() - 12) / 2.0, 12, 12)
        p.save()
        p.translate(cr.center())
        p.rotate(self._rot)
        p.translate(-cr.center())
        draw_vector_icon(p, "chevron_right", cr, QColor("#5F6977"), 1.5)
        p.restore()
        draw_keyboard_focus(self, p, radius=9.0)
        p.end()


class SettingsDialog(QDialog):
    """Centered standalone frameless Quay frosted-glass Settings window."""

    def __init__(self, cfg: AppConfig, parent: Optional[QWidget] = None, target_screen=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._target_screen = target_screen
        self._preview_opacity = max(0.65, min(1.0, cfg.opacity))
        self._inner_cards: list[HoverSurface] = []
        self._drag_offset: Optional[QPoint] = None
        self._advanced_open = bool(cfg.agy_path or cfg.custom_command or cfg.codex_path)
        self._adv_anim: Optional[HighRefreshAnimation] = None
        self._vis_anim: Optional[HighRefreshAnimation] = None
        self._centered_once = False
        self._entered_once = False
        self._dismissing = False
        self._syncing_provider_toggles = False

        self.setWindowTitle("Quota Monitor · 设置")
        flags = (
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if cfg.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFixedWidth(456 + SHADOW_PAD * 2)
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
                background: transparent;
                color: #1A1D21;
                border: 1px solid transparent;
                border-radius: 9px;
                padding: 4px 10px;
                font-size: 12px;
                font-weight: 400;
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(SHADOW_PAD + 16, SHADOW_PAD + 10, SHADOW_PAD + 16, SHADOW_PAD + 11)
        root.setSpacing(5)

        # Header
        hdr = QHBoxLayout()
        hdr.setContentsMargins(4, 0, 0, 2)
        hdr.setSpacing(8)
        icon_holder = QWidget()
        icon_holder.setFixedSize(18, 18)

        def _paint_hdr_ic(_ev) -> None:
            p = QPainter(icon_holder)
            draw_vector_icon(p, "settings", QRectF(1, 1, 16, 16), COL_TEXT_PRIMARY, 1.5)
            p.end()

        icon_holder.paintEvent = _paint_hdr_ic
        hdr.addWidget(icon_holder)
        hdr.addWidget(CrispTextLabel("设置", pixel_size=15, color="#181C21", height=24, left_pad=0), 1)
        close_btn = VectorIconButton("close", "关闭", size=24)
        close_btn.setAutoDefault(False)
        close_btn.clicked.connect(self.reject)
        hdr.addWidget(close_btn)
        root.addLayout(hdr)

        self._shell = root
        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            """
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical {
                background: transparent;
                width: 6px;
                margin: 4px 0px 4px 0px;
            }
            QScrollBar::handle:vertical {
                background: rgba(15, 23, 42, 0.18);
                border-radius: 3px;
                min-height: 28px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(242, 110, 61, 0.48);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: transparent;
                height: 0px;
            }
            """
        )
        self._scroll.viewport().setAutoFillBackground(False)
        self._form = QWidget()
        self._form.setMinimumWidth(1)
        self._scroll.setWidget(self._form)
        self._form.setAutoFillBackground(False)
        self._shell.addWidget(self._scroll, 1)
        root = QVBoxLayout(self._form)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        root.setContentsMargins(0, 0, 2, 0)
        root.setSpacing(4)

        # Card 1: 窗口与刷新 (all controls aligned to 228px column)
        root.addSpacing(1)
        root.addWidget(CrispTextLabel("窗口与刷新", pixel_size=12, color="#7D8796", height=16, left_pad=8))
        card1 = _card_frame()
        self._inner_cards.append(card1)
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(0, 1, 0, 1)
        c1.setSpacing(0)

        self.mode_seg = SegmentedControl(
            [("both", "悬浮+托盘"), ("floating", "仅小窗"), ("tray", "仅托盘")],
            cfg.display_mode,
        )
        c1.addWidget(_control_row("显示模式", self.mode_seg))
        c1.addWidget(_sep_line())

        intervals = [(30, "30s"), (60, "1分"), (120, "2分"), (300, "5分"), (600, "10分")]
        interval = cfg.refresh_interval_sec
        self._custom_long_interval = interval if interval >= 1000 else None
        if interval not in dict(intervals):
            intervals.append((interval, f"{interval}s" if interval < 1000 else "其他"))
        self.interval_seg = SegmentedControl(intervals, interval)
        self._sync_interval_tooltip(interval)
        self._interval_dirty = False
        self.interval_seg.changed.connect(self._on_interval_changed)
        c1.addWidget(_control_row("刷新间隔", self.interval_seg))
        c1.addWidget(_sep_line())

        op_wrap = QWidget()
        op_lay = QHBoxLayout(op_wrap)
        op_lay.setContentsMargins(0, 0, 0, 0)
        op_lay.setSpacing(10)
        self.opacity_slider = GlassSlider()
        self.opacity_slider.setAccessibleName("玻璃透明度")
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
        self.metric_combo.addItem("Codex 最低", "codex_min")
        self.metric_combo.addItem("Codex 5小时", "codex_5h")
        self.metric_combo.addItem("Codex 每周", "codex_weekly")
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
        c1.addWidget(_sep_line())

        r_reset, self.notify_reset_sw = _switch_row("额度重置提醒", "", cfg.notify_reset)
        self.notify_reset_sw.setToolTip("5小时或每周额度重置（恢复至 100%）时每周期提醒一次")
        c1.addWidget(r_reset)
        self.mode_seg.changed.connect(self._sync_notify_mode_state)
        self._sync_notify_mode_state(cfg.display_mode)
        root.addWidget(card1)

        # Card 2: 额度与竖条显示 (grouped cleanly by provider: Antigravity, Codex, Gemini App)
        root.addSpacing(2)
        root.addWidget(CrispTextLabel("额度与竖条显示", pixel_size=12, color="#7D8796", height=16, left_pad=8))
        card2 = _card_frame()
        self._inner_cards.append(card2)
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(0, 1, 0, 1)
        c2.setSpacing(0)

        r_agy, self.agy_sw = _switch_row("显示 Antigravity 额度", "", cfg.show_antigravity)
        self.agy_sw.setToolTip("通过本机 Antigravity CLI (agy) 查询 Gemini 模型剩余额度")
        c2.addWidget(r_agy)
        c2.addWidget(_sep_line())

        self.rail_agy_seg = SegmentedControl(
            [("both", "两项"), ("min", "较少"), ("5h", "5h"), ("weekly", "周")],
            cfg.rail_agy_metric,
        )
        c2.addWidget(_control_row("AGY 竖条环", self.rail_agy_seg))
        c2.addWidget(_sep_line())

        r_prec, self.prec_sw = _switch_row("AGY 精确到 0.1%", "", cfg.agy_decimal_precision)
        c2.addWidget(r_prec)
        c2.addWidget(_sep_line())

        r_codex, self.codex_sw = _switch_row("显示 Codex 额度", "", cfg.show_codex)
        self.codex_sw.setToolTip("通过本机 Codex CLI 查询当前 ChatGPT 账号的剩余额度")
        c2.addWidget(r_codex)
        c2.addWidget(_sep_line())

        self.rail_codex_seg = SegmentedControl(
            [("both", "两项"), ("min", "较少"), ("5h", "5h"), ("weekly", "周")],
            cfg.rail_codex_metric,
        )
        c2.addWidget(_control_row("Codex 竖条环", self.rail_codex_seg))
        c2.addWidget(_sep_line())

        r_main, self.gapp_sw = _switch_row("显示 Gemini App 额度（实验性）", "", cfg.show_gemini_app)
        self.gapp_sw.setToolTip("实验性功能：通过浏览器扩展读取可见用量页，不保证不出现不可预知的问题")
        c2.addWidget(r_main)
        c2.addWidget(_sep_line())

        self.rail_gapp_seg = SegmentedControl(
            [("both", "两项"), ("min", "较少"), ("5h", "5h"), ("weekly", "周")],
            cfg.rail_gapp_metric,
        )
        c2.addWidget(_control_row("App 竖条环", self.rail_gapp_seg))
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

        self.agy_sw.toggled.connect(self._sync_agy_state)
        self.codex_sw.toggled.connect(self._sync_codex_state)
        self.gapp_sw.toggled.connect(self._sync_gapp_sub_state)
        self.gapp_5h_sw.toggled.connect(self._on_gapp_chip_toggled)
        self.gapp_wk_sw.toggled.connect(self._on_gapp_chip_toggled)
        self.metric_combo.currentIndexChanged.connect(self._on_tray_metric_changed)
        self._sync_agy_state(cfg.show_antigravity)
        self._sync_codex_state(cfg.show_codex)
        self._sync_gapp_sub_state(cfg.show_gemini_app)
        root.addWidget(card2)

        # Card 3: 系统与高级 (clean single card including integrated collapsible advanced drawer)
        root.addSpacing(2)
        root.addWidget(CrispTextLabel("系统与高级", pixel_size=12, color="#7D8796", height=16, left_pad=8))
        card3 = _card_frame()
        self._inner_cards.append(card3)
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(0, 1, 0, 1)
        c3.setSpacing(0)

        r_top, self.top_sw = _switch_row("悬浮小窗始终置顶", "", cfg.always_on_top)
        c3.addWidget(r_top)
        c3.addWidget(_sep_line())
        self._initial_auto = is_autostart_enabled()
        r_auto, self.auto_sw = _switch_row("开机自动启动", "", self._initial_auto)
        c3.addWidget(r_auto)
        c3.addWidget(_sep_line())
        r_cli, self.cli_sw = _switch_row("显示 Gemini CLI / AI Studio 行", "", cfg.show_gemini_panel)
        c3.addWidget(r_cli)
        c3.addWidget(_sep_line())

        self._adv_hdr = _DrawerHeaderButton("高级：CLI 路径与自定义命令", self._advanced_open, self._toggle_advanced)
        c3.addWidget(self._adv_hdr)

        self._adv_body = QWidget()
        # Clip the fields as a group instead of squeezing the rows during a reveal.
        reveal = QVBoxLayout(self._adv_body)
        reveal.setContentsMargins(0, 0, 0, 0)
        fields = QWidget()
        reveal.addWidget(fields, 0, Qt.AlignmentFlag.AlignTop)
        ca = QVBoxLayout(fields)
        ca.setContentsMargins(14, 4, 14, 10)
        ca.setSpacing(6)

        agy_row = QHBoxLayout()
        agy_row.setSpacing(8)
        al = _row_label("agy 路径")
        al.setFixedWidth(70)
        self.agy_edit = GlassLineEdit(cfg.agy_path)
        self.agy_edit.setFixedHeight(30)
        self.agy_edit.setPlaceholderText("留空自动检测 agy.exe")
        br = GlassButton("浏览", variant="neutral", height=30, min_width=64, radius=9.0)
        br.setAutoDefault(False)
        br.clicked.connect(self._browse_agy)
        agy_row.addWidget(al)
        agy_row.addWidget(self.agy_edit, 1)
        agy_row.addWidget(br)
        ca.addLayout(agy_row)

        codex_row = QHBoxLayout()
        codex_row.setSpacing(8)
        codex_label = _row_label("Codex 路径")
        codex_label.setFixedWidth(70)
        self.codex_edit = GlassLineEdit(cfg.codex_path)
        self.codex_edit.setFixedHeight(30)
        self.codex_edit.setPlaceholderText("留空自动检测 Codex CLI")
        browse_codex = GlassButton("浏览", variant="neutral", height=30, min_width=64, radius=9.0)
        browse_codex.setAutoDefault(False)
        browse_codex.clicked.connect(self._browse_codex)
        codex_row.addWidget(codex_label)
        codex_row.addWidget(self.codex_edit, 1)
        codex_row.addWidget(browse_codex)
        ca.addLayout(codex_row)

        cl_row = QHBoxLayout()
        cl_row.setSpacing(8)
        cll = _row_label("自定义名")
        cll.setFixedWidth(70)
        self.custom_label_edit = GlassLineEdit(cfg.custom_label)
        self.custom_label_edit.setFixedHeight(30)
        self.custom_label_edit.setPlaceholderText("例如：API 脚本")
        cl_row.addWidget(cll)
        cl_row.addWidget(self.custom_label_edit, 1)
        ca.addLayout(cl_row)

        cc_row = QHBoxLayout()
        cc_row.setSpacing(8)
        ccl = _row_label("查询命令")
        ccl.setFixedWidth(70)
        self.custom_cmd_edit = GlassLineEdit(cfg.custom_command)
        self.custom_cmd_edit.setFixedHeight(30)
        self.custom_cmd_edit.setPlaceholderText("可选：输出兼容 JSON 的命令")
        cc_row.addWidget(ccl)
        cc_row.addWidget(self.custom_cmd_edit, 1)
        ca.addLayout(cc_row)

        fields.setFixedHeight(ca.sizeHint().height())
        self._adv_body.setFixedHeight(fields.height() if self._advanced_open else 0)
        self._adv_body.setVisible(self._advanced_open)
        c3.addWidget(self._adv_body)
        root.addWidget(card3)

        # Unified frosted-glass footer buttons
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.addStretch()
        cancel_btn = GlassButton("取消", variant="neutral", height=34, min_width=92, radius=10.0)
        cancel_btn.setAutoDefault(False)
        cancel_btn.clicked.connect(self.reject)
        save_btn = GlassButton("保存设置", variant="accent", height=34, min_width=108, radius=10.0)
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addSpacing(8)
        btn_row.addWidget(save_btn)
        self._shell.addLayout(btn_row)

        for card in self._inner_cards:
            for index in range(card.layout().count()):
                row = card.layout().itemAt(index).widget()
                if row is not self._adv_body and row.maximumHeight() > 1:
                    card.watch_row(row)
            # A popup grabs the pointer and can suppress the row's leave event.
            for combo in card.findChildren(GlassComboBox):
                combo.popupOpened.connect(card.clear_hover)
        self._tooltip = ObsidianTooltip(self)
        for control in (close_btn, self.agy_sw, self.codex_sw, self.gapp_sw, self._notify_row, self.notify_reset_sw, self.interval_seg):
            self._tooltip.bind(control)
        self._scroll.verticalScrollBar().valueChanged.connect(self._tooltip.hide)

        # Smooth gliding keyboard focus ring across all Tab-focusable controls
        self._focus_ring = FocusRingOverlay(self, self._scroll)
        focus_targets = [
            (close_btn, 7.0),
            (self.mode_seg, 10.0),
            (self.interval_seg, 10.0),
            (self.opacity_slider, 9.0),
            (self.wave_sw, 9.5),
            (self.metric_combo, 9.0),
            (self.notify_combo, 9.0),
            (self.notify_reset_sw, 9.5),
            (self.agy_sw, 9.5),
            (self.rail_agy_seg, 10.0),
            (self.prec_sw, 9.5),
            (self.codex_sw, 9.5),
            (self.rail_codex_seg, 10.0),
            (self.gapp_sw, 9.5),
            (self.rail_gapp_seg, 10.0),
            (self.gapp_5h_sw, 9.0),
            (self.gapp_wk_sw, 9.0),
            (self.gapp_rt_sw, 9.0),
            (self.top_sw, 9.5),
            (self.auto_sw, 9.5),
            (self.cli_sw, 9.5),
            (self._adv_hdr, 9.0),
            (self.agy_edit, 9.0),
            (br, 9.0),
            (self.codex_edit, 9.0),
            (browse_codex, 9.0),
            (self.custom_label_edit, 9.0),
            (self.custom_cmd_edit, 9.0),
            (cancel_btn, 10.0),
            (save_btn, 10.0),
        ]
        for ctrl, rad in focus_targets:
            self._focus_ring.watch(ctrl, radius=rad)
        for combo in (self.metric_combo, self.notify_combo):
            combo.popupOpened.connect(self._focus_ring.clear)
        self._focus_ring.raise_()

        self._apply_card_opacity()
        self._fit_height()

    def _preferred_height(self) -> int:
        self._form.layout().activate()
        self._shell.activate()
        frame = self._shell.sizeHint().height() - self._scroll.sizeHint().height()
        return frame + self._form.sizeHint().height()

    def _resolve_screen(self):
        return (
            self._target_screen
            or QGuiApplication.screenAt(self.frameGeometry().center())
            or self.screen()
            or QGuiApplication.screenAt(QCursor.pos())
            or QGuiApplication.primaryScreen()
        )

    def _fit_height(self) -> None:
        wanted = self._preferred_height()
        self._collapsed_height = wanted - self._adv_body.height()
        screen = self._resolve_screen()
        limit = max(480, screen.availableGeometry().height() - 32) if screen else wanted
        self.setFixedHeight(min(wanted, limit))

    def _center_on_screen(self) -> None:
        screen = self._resolve_screen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        tx = avail.left() + (avail.width() - self.width()) // 2
        ty = avail.top() + (avail.height() - self.height()) // 2
        cx, cy = clamp_and_snap_pos(tx, ty, self.width(), self.height(), snap=False)
        self.move(cx, cy)

    def _apply_card_opacity(self) -> None:
        card_a = int(round(218 * (0.62 + 0.38 * self._preview_opacity)))
        qss = (
            f"QFrame#GroupCard {{ background-color: rgba(255, 255, 255, {card_a}); "
            "border: 1px solid rgba(255, 255, 255, 195); border-radius: 14px; }"
        )
        for c in self._inner_cards:
            c.setStyleSheet(qss)

    def _clear_vis_anim(self) -> None:
        if self._vis_anim is not None:
            self._vis_anim.stop()
            self._vis_anim.deleteLater()
            self._vis_anim = None

    def _animate_enter(self) -> None:
        """240Hz smooth float-in + fade when opening the Settings window."""
        self._clear_vis_anim()
        target = self.pos()
        start = QPoint(target.x(), target.y() + 14)
        self.move(start)
        self.setWindowOpacity(0.0)
        anim = new_animation(self, "_vis_anim")
        anim.setDuration(220)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(val: float) -> None:
            t = float(val)
            self.setWindowOpacity(max(0.0, min(1.0, t)))
            self.move(
                target.x(),
                int(round(start.y() + (target.y() - start.y()) * t)),
            )

        def _done() -> None:
            self.setWindowOpacity(1.0)
            self.move(target)
            self._clear_vis_anim()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        anim.start()

    def _finish_animated(self, code: int) -> None:
        """240Hz smooth fade + directional glide on Save (lift up) or Cancel (settle down)."""
        if self._dismissing:
            return
        self._dismissing = True
        self._tooltip.hide()
        self._focus_ring.clear()
        if not self.isVisible():
            self._clear_vis_anim()
            super().done(code)
            return
        self._clear_vis_anim()
        start = self.pos()
        start_op = self.windowOpacity()
        dy = -10 if code == int(QDialog.DialogCode.Accepted) else 12
        end = QPoint(start.x(), start.y() + dy)

        anim = new_animation(self, "_vis_anim")
        anim.setDuration(175)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InCubic)

        def _step(val: float) -> None:
            t = float(val)
            self.setWindowOpacity(max(0.0, min(1.0, start_op * (1.0 - t))))
            self.move(start.x(), int(round(start.y() + (end.y() - start.y()) * t)))

        def _done() -> None:
            self._clear_vis_anim()
            QDialog.done(self, code)

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        anim.start()

    def reject(self) -> None:
        self._finish_animated(int(QDialog.DialogCode.Rejected))

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._dismissing and self.isVisible():
            event.ignore()
            self.reject()
            return
        self._clear_vis_anim()
        self._tooltip.hide()
        super().closeEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        disable_dwm_frame_and_corners(self)
        self._fit_height()
        if not self._centered_once and not self.testAttribute(Qt.WidgetAttribute.WA_Moved):
            self._center_on_screen()
        else:
            cx, cy = clamp_and_snap_pos(self.x(), self.y(), self.width(), self.height(), snap=False)
            if cx != self.x() or cy != self.y():
                self.move(cx, cy)
        self._centered_once = True
        if not self._entered_once:
            self._entered_once = True
            self._animate_enter()

    def hideEvent(self, event):
        self._tooltip.hide()
        super().hideEvent(event)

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
        if self._dismissing:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= SHADOW_PAD + 48:
            if self._vis_anim is not None:
                self._clear_vis_anim()
                self.setWindowOpacity(1.0)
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

    def _sync_interval_tooltip(self, value: object) -> None:
        if self._custom_long_interval is not None and value == self._custom_long_interval:
            self.interval_seg.setToolTip(f"其他 = {self._custom_long_interval} 秒")
        else:
            self.interval_seg.setToolTip("")

    def _on_interval_changed(self, value: object) -> None:
        self._interval_dirty = True
        self._sync_interval_tooltip(value)

    def _on_opacity_changed(self, value: int) -> None:
        self.opacity_lbl.setText(f"{value}%")
        self._preview_opacity = max(0.65, min(1.0, value / 100.0))
        self._apply_card_opacity()
        self.update()

    def _sync_notify_mode_state(self, mode: object) -> None:
        # Custom frosted-glass desktop toasts work in all display modes (both / floating / tray).
        self.notify_combo.setEnabled(True)
        self.notify_reset_sw.setEnabled(True)
        self._notify_row.setToolTip("")
        self.notify_combo.update()

    def _pick_enabled_tray_metric(self) -> str:
        if self.agy_sw.isChecked():
            return "gemini_min"
        if self.codex_sw.isChecked():
            return "codex_min"
        if self.gapp_sw.isChecked():
            return "gapp_min"
        return "gemini_min"

    def _set_fallback_tray_metric(self) -> None:
        self._syncing_provider_toggles = True
        try:
            idx = self.metric_combo.findData(self._pick_enabled_tray_metric())
            if idx >= 0:
                self.metric_combo.setCurrentIndex(idx)
        finally:
            self._syncing_provider_toggles = False

    def _sync_agy_state(self, enabled: bool) -> None:
        for w in (self.rail_agy_seg, self.prec_sw):
            w.setEnabled(enabled)
            w.update()
        if not enabled and str(self.metric_combo.currentData()).startswith("gemini_"):
            self._set_fallback_tray_metric()

    def _on_gapp_chip_toggled(self, _checked: bool) -> None:
        if self.gapp_sw.isChecked() and not self.gapp_5h_sw.isChecked() and not self.gapp_wk_sw.isChecked():
            self.gapp_sw.setChecked(False)

    def _sync_codex_state(self, enabled: bool) -> None:
        self.rail_codex_seg.setEnabled(enabled)
        self.rail_codex_seg.update()
        if not enabled and str(self.metric_combo.currentData()).startswith("codex_"):
            self._set_fallback_tray_metric()

    def _on_tray_metric_changed(self, _index: int) -> None:
        if self._syncing_provider_toggles:
            return
        metric = str(self.metric_combo.currentData())
        if metric.startswith("gemini_"):
            self.agy_sw.setChecked(True)
        elif metric.startswith("codex_"):
            self.codex_sw.setChecked(True)
        elif metric == "gapp_min":
            self.gapp_sw.setChecked(True)

    def _sync_gapp_sub_state(self, enabled: bool) -> None:
        if enabled and not self.gapp_5h_sw.isChecked() and not self.gapp_wk_sw.isChecked():
            self.gapp_5h_sw.setChecked(True)
            self.gapp_wk_sw.setChecked(True)
        if not enabled and str(self.metric_combo.currentData()) == "gapp_min":
            self._set_fallback_tray_metric()
        for w in (self.gapp_5h_sw, self.gapp_wk_sw, self.gapp_rt_sw, self._gapp_chips_row):
            w.setEnabled(enabled)
            w.update()
        if hasattr(self, "rail_gapp_seg"):
            self.rail_gapp_seg.setEnabled(enabled)
            self.rail_gapp_seg.update()

    def _toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        self._adv_hdr.set_expanded(self._advanced_open)
        target_body_h = self._adv_body.sizeHint().height() if self._advanced_open else 0
        start_body_h = self._adv_body.height()
        # The scroll area's size hint lags by a layout pass during resize. Use
        # one baseline for the whole animation, including interrupted reveals.
        base_height = self._collapsed_height
        screen = self._resolve_screen()
        limit = max(480, screen.availableGeometry().height() - 32) if screen else (base_height + target_body_h)
        if self._advanced_open:
            self._adv_body.setVisible(True)

        anim = new_animation(self, "_adv_anim")
        anim.setDuration(260)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def _step(val: float) -> None:
            t = float(val)
            bh = int(round(start_body_h + (target_body_h - start_body_h) * t))
            self._adv_body.setFixedHeight(bh)
            self._adv_body.parentWidget().layout().activate()
            self._form.layout().activate()
            self.setFixedHeight(min(limit, base_height + bh))
            self.move(*clamp_and_snap_pos(self.x(), self.y(), self.width(), self.height()))
            if self._advanced_open and base_height + bh > limit:
                bar = self._scroll.verticalScrollBar()
                bar.setValue(bar.maximum())

        def _done() -> None:
            self._adv_body.setFixedHeight(target_body_h)
            self._adv_body.setVisible(self._advanced_open)
            self.setFixedHeight(min(limit, base_height + target_body_h))
            if self._advanced_open:
                bar = self._scroll.verticalScrollBar()
                bar.setValue(bar.maximum())
            cx, cy = clamp_and_snap_pos(self.x(), self.y(), self.width(), self.height(), snap=False)
            if cx != self.x() or cy != self.y():
                self.move(cx, cy)
            self.update()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        anim.start()

    def _browse_agy(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 agy CLI 可执行文件", "", "Executable (*.exe *.cmd);;All Files (*)"
        )
        if path:
            self.agy_edit.setText(path)
            self.agy_sw.setChecked(True)

    def _browse_codex(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 Codex CLI 可执行文件", "", "Executable (*.exe *.cmd);;All Files (*)"
        )
        if path:
            self.codex_edit.setText(path)
            self.codex_sw.setChecked(True)

    def _on_save(self) -> None:
        if self._dismissing:
            return
        self._cfg.display_mode = str(self.mode_seg.currentData())
        self._cfg.refresh_interval_sec = int(self.interval_seg.currentData())
        self._cfg.tray_metric = str(self.metric_combo.currentData())
        self._cfg.rail_agy_metric = str(self.rail_agy_seg.currentData())
        self._cfg.rail_gapp_metric = str(self.rail_gapp_seg.currentData())
        self._cfg.rail_codex_metric = str(self.rail_codex_seg.currentData())
        self._cfg.show_antigravity = self.agy_sw.isChecked()
        self._cfg.show_codex = self.codex_sw.isChecked()
        self._cfg.codex_path = self.codex_edit.text().strip()
        self._cfg.opacity = self.opacity_slider.value() / 100.0
        self._cfg.show_wave_footer = self.wave_sw.isChecked()
        if self._notify_dirty or self._cfg.notify_threshold in (0, 10, 20, 30):
            self._cfg.notify_threshold = int(self.notify_combo.currentData())
        self._cfg.notify_reset = self.notify_reset_sw.isChecked()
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
            if self.auto_sw.isChecked() != self._initial_auto:
                set_autostart(self.auto_sw.isChecked())
        except OSError as exc:
            QMessageBox.warning(self, "提示", f"设置开机自启失败：{exc}")
        self._finish_animated(int(QDialog.DialogCode.Accepted))
