"""Integration tests for the desktop app. Never touch real settings, startup or quota data."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

import config
import ui
import widgets
from codex_usage import CodexQuery, parse_codex_limits, _rpc_error
from providers import GeminiCliStatus, ProviderSnapshot
from settings_dialog import SettingsDialog
from test_smoke import _make_sample_snaps, _pump


class RegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setFont(widgets.make_ui_font(12))

    def patched(self, obj, attr, value):
        change = patch.object(obj, attr, value)
        self.addCleanup(change.stop)
        return change.start()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.patched(config, "DATA_DIR", self.root)
        self.patched(config, "CONFIG_PATH", self.root / "config.json")
        self.startup = self.root / "QuotaMonitor.vbs"
        self.patched(config, "startup_shortcut_path", lambda: self.startup)
        self.agy, self.page, self.custom = _make_sample_snaps()
        self.cfg = config.AppConfig(
            display_mode="floating",
            show_wave_footer=False,
            show_codex=False,
            show_gemini_app=True,
        )
        self.patched(ui, "fetch_antigravity_usage", Mock(return_value=self.agy))
        self.patched(ui, "load_cached_gemini_app", lambda: None)
        self.bridge = Mock()
        self.bridge.start.return_value = True
        self.bridge.get_push_seq.return_value = 0
        self.bridge.get_last_browser.return_value = ""
        self.bridge.has_connected_extension.return_value = True
        self.bridge.has_sync_ack_for.return_value = False
        self.bridge.request_refresh.return_value = 1
        self.patched(ui, "GeminiAppBridgeServer", lambda cb: self.bridge)
        self.silent_launch = self.patched(ui, "launch_silent_gemini_usage_sync", Mock(return_value=True))
        self.browser_running = self.patched(ui, "is_chromium_browser_running", Mock(return_value=False))
        self.patched(ui, "is_fullscreen_app_active", Mock(return_value=False))
        self.patched(widgets, "is_fullscreen_app_active", Mock(return_value=False))

    def controller(self):
        c = ui.QuotaMonitorController(self.cfg)
        self.addCleanup(c.widget.deleteLater)
        self.addCleanup(c.widget.hide)
        self.addCleanup(c.tray.hide)
        self.addCleanup(c._shutdown)
        return c

    def dialog(self):
        dlg = SettingsDialog(self.cfg)
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        dlg.show()
        _pump(40)
        return dlg

    def test_config_bounds(self):
        cfg = config.AppConfig(window_x="120", window_y=-50, refresh_interval_sec=2592000).sanitize()
        self.assertEqual((cfg.window_x, cfg.window_y), (120, -50))
        timer = QTimer()
        timer.start(cfg.refresh_interval_sec * 1000)
        self.assertTrue(timer.isActive())
        cfg.window_x = "invalid"
        self.assertIsNone(cfg.sanitize().window_y)
        cfg.refresh_interval_sec = 0
        self.assertEqual(cfg.sanitize().refresh_interval_sec, 15)

    @staticmethod
    def codex(primary=25, weekly=0):
        return parse_codex_limits({"rateLimitsByLimitId": {"codex": {
            "primary": {"windowDurationMins": 300, "usedPercent": primary, "resetsAt": 1900000000},
            "secondary": {"windowDurationMins": 10080, "usedPercent": weekly},
        }}})

    def test_codex_windows_and_missing_data(self):
        snap = self.codex(100, 0)
        b, w = snap.groups[0].buckets
        self.assertEqual((b.window, b.percent, b.reset_time.timestamp()), ("5h", 0, 1900000000))
        self.assertEqual((w.window, w.percent, w.reset_time), ("weekly", 100, None))
        for invalid in (None, True, -1, 101, float("nan"), float("inf")):
            self.assertFalse(self.codex(invalid, invalid).groups)
        other = {"limitId": "other", "primary": {"usedPercent": 1}}
        self.assertFalse(parse_codex_limits({"rateLimits": other}).groups)
        payload = {"rateLimits": other, "rateLimitsByLimitId": {"codex": {
            "primary": {"usedPercent": 4, "windowDurationMins": 15}
        }}}
        short = parse_codex_limits(payload)
        self.assertEqual(widgets.short_window_label(short.groups[0].buckets[0]), "15分钟")
        self.assertIsNone(ui.pick_primary_percent(self.agy, self.page, "codex_5h", codex_snap=short))
        legacy = parse_codex_limits({"rateLimits": {"secondary": {"usedPercent": 20}}})
        self.assertEqual(ui.pick_primary_percent(None, None, "codex_min", codex_snap=legacy), 80)
        float_win = parse_codex_limits({"rateLimits": {"primary": {"usedPercent": 12, "windowDurationMins": 300.0}}})
        self.assertEqual(float_win.groups[0].buckets[0].window, "5h")

    def test_codex_settings_and_visibility(self):
        d = self.dialog()
        d.metric_combo.setCurrentIndex(d.metric_combo.findData("codex_weekly"))
        self.assertTrue(d.codex_sw.isChecked())
        QTest.keyClick(d.rail_codex_seg, Qt.Key.Key_Home)
        d._on_save()
        cfg = config.load_config()
        self.assertEqual((cfg.show_codex, cfg.tray_metric, cfg.rail_codex_metric), (True, "codex_weekly", "both"))
        cfg.show_codex = False
        self.assertNotIn("Codex", ui.build_tooltip(self.agy, self.page, None, cfg, self.codex()))
        self.assertEqual(cfg.sanitize().tray_metric, "gemini_min")
        c = self.controller()
        with patch.object(c._codex_query, "start") as start:
            c.cfg.show_codex = False
            c.refresh_now()
            _pump(60)
            start.assert_not_called()

    def test_codex_panel_tray_rail_and_alerts(self):
        self.cfg.show_codex = True
        self.cfg.tray_metric = "codex_min"
        c = self.controller()
        c._on_fetch_done(self.agy, None, None)
        with (
            patch.object(c._codex_query, "start"),
            patch.object(c._toasts, "show_toast") as notify,
        ):
            c._on_codex_done(self.codex(90, 0))
            c._on_codex_done(self.codex(92, 0))
            self.assertEqual(notify.call_count, 1)
            self.assertIn("Codex", notify.call_args.args[0])
            self.assertEqual(notify.call_args.kwargs.get("kind"), "low")
            self.assertIn("Codex 5小时:8% 每周:100%", c.tray.toolTip())
            row = c.widget._ring_rows[("codex", 0, 0, "codex-primary")]
            self.assertEqual(row._roll_to, 8)
            for kind, value in (("min", 8), ("5h", 8), ("weekly", 100)):
                self.assertEqual(ui.pick_primary_percent(self.agy, self.page, "codex_" + kind,
                                                        self.cfg, c._codex_snapshot), value)
            c.cfg.collapsed = True
            c._sync_ui()
            self.assertEqual(list(c.widget._rail_codex_items), ["codex-primary"])
            c._on_codex_done(self.codex(0, 55))
            self.assertEqual(list(c.widget._rail_codex_items), ["codex-secondary"])
            old = c.widget._rail_codex_items["codex-secondary"]
            stamp = c._codex_snapshot.fetched_at
            c._on_codex_done(ProviderSnapshot("error", "查询失败"))
            self.assertIs(old, c.widget._rail_codex_items["codex-secondary"])
            self.assertEqual(c._codex_snapshot.fetched_at, stamp)
            self.assertEqual(c._codex_snapshot.status, "cached")
            self.assertIn("上次数据", c.tray.toolTip())
            self.assertIn("上次数据", old._tip_detail)
            self.assertEqual(ui.pick_primary_percent(None, None, "codex_min", self.cfg, c._codex_snapshot), 45)
            c._on_codex_done(self.codex(0, 60))
            self.assertIs(old, c.widget._rail_codex_items["codex-secondary"])
            self.assertNotIn("上次数据", old._tip_detail)
            self.assertIn("已用 60% · 剩余 40%", old._tip_detail)
            self.assertTrue(c.widget._rail_items)

    def test_codex_retry_and_error_classification(self):
        self.cfg.show_codex = True
        c = self.controller()
        network = _rpc_error({"message": "error sending request for url (https://chatgpt.com/...)"})
        login = _rpc_error({"message": "HTTP 401 Unauthorized"})
        self.assertEqual(network.status, "error")
        self.assertEqual(login.status, "not_signed_in")
        self.assertEqual(_rpc_error({"code": 429}).status, "rate_limited")
        with patch.object(c._codex_query, "start") as start:
            c._on_codex_done(self.codex())
            row = c.widget._ring_rows[("codex", 0, 0, "codex-primary")]
            c._on_codex_done(login)
            self.assertTrue(c._codex_retry.isActive())
            self.assertIn("上次数据", row._subtitle)
            c._codex_retry.start(5)
            _pump(50)
            start.assert_called_once()
            c._on_codex_done(network)
            self.assertFalse(c._codex_retry.isActive())
            self.assertEqual(row._roll_to, 75)
            c._on_codex_done(self.codex(33))
            self.assertEqual(row._roll_to, 67)
            self.assertNotIn("上次数据", row._subtitle)
            c._on_codex_done(network)
            self.assertTrue(c._codex_retry.isActive())
            c._shutdown()
            self.assertFalse(c._codex_retry.isActive())

    def test_codex_query_failure_and_cancel(self):
        q = CodexQuery(self.app)
        self.addCleanup(q.deleteLater)
        self.addCleanup(q.stop)
        replies = []
        q.completed.connect(replies.append)
        q.start(str(self.root / "missing.exe"))
        self.assertEqual(replies.pop().status, "not_installed")
        with patch("codex_usage.detect_codex_path", return_value=str(self.root / "bad.exe")):
            q.start()
            _pump(80)
            self.assertFalse(q.active)
            self.assertEqual(replies.pop().status, "error")
        q.stop()

    @unittest.skipUnless(os.name == "nt", "Windows cmd shim test")
    def test_codex_query_no_trailing_newline(self):
        import sys
        fake_py = self.root / "fake_codex.py"
        fake_py.write_text(
            'import json, sys\n'
            'for line in sys.stdin:\n'
            '    msg = json.loads(line)\n'
            '    if msg.get("id") == 1:\n'
            '        sys.stdout.write(json.dumps({"id": 1, "result": {}}) + "\\n")\n'
            '        sys.stdout.flush()\n'
            '    elif msg.get("id") == 2:\n'
            '        sys.stdout.write(json.dumps({"id": 2, "result": {"rateLimits": {"primary": {"usedPercent": 30, "windowDurationMins": 300}}}}))\n'
            '        sys.stdout.flush()\n'
            '        break\n',
            encoding="utf-8",
        )
        fake_cmd = self.root / "codex.cmd"
        fake_cmd.write_text(f'@echo off\r\n"{sys.executable}" "{fake_py}" %*\r\n', encoding="utf-8")
        q = CodexQuery(self.app)
        self.addCleanup(q.deleteLater)
        self.addCleanup(q.stop)
        replies = []
        q.completed.connect(replies.append)
        q.start(str(fake_cmd))
        for _ in range(40):
            _pump(50)
            if replies:
                break
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0].status, "ok")
        self.assertEqual(replies[0].groups[0].buckets[0].percent, 70)

    def test_full_ring_consistency(self):
        for percent in (99.5, 100):
            for app, codex in ((False, False), (True, False), (False, True)):
                color = widgets.quota_accent(percent, is_app=app, is_codex=codex)
                self.assertEqual(color, widgets.COL_SLATE_FULL)
                img = widgets.make_tray_icon(percent, "ok", app, codex).pixmap(64, 64).toImage()
                self.assertEqual(img.pixelColor(32, 5), widgets.COL_SLATE_FULL)
        self.assertEqual(widgets.quota_accent(10, is_codex=True), widgets.COL_CRIMSON)
        self.assertEqual(widgets.quota_accent(77, is_codex=True), widgets.COL_CODEX)
        self.assertEqual(widgets.quota_accent(77, is_app=True), widgets.COL_APP_BLUE)

    @unittest.skipUnless(os.name == "nt", "Windows startup script")
    def test_startup_ownership(self):
        config.set_autostart(True)
        self.assertTrue(config.is_autostart_enabled())
        config.set_autostart(False)
        self.assertFalse(self.startup.exists())
        # Moving the app folder leaves an old QuotaMonitor.vbs pointing to the old path:
        # is_autostart_enabled() reports False, and set_autostart(True) safely updates it.
        self.startup.write_text(
            'Set ws = CreateObject("WScript.Shell")\nws.Run """C:\\OldDir\\launch_hidden.vbs""", 0, False\n',
            encoding="utf-16",
        )
        self.assertFalse(config.is_autostart_enabled())
        config.set_autostart(True)
        self.assertTrue(config.is_autostart_enabled())
        config.set_autostart(False)
        self.startup.write_text("unrelated", encoding="utf-8")
        self.dialog()._on_save()
        config.set_autostart(False)
        with self.assertRaises(FileExistsError):
            config.set_autostart(True)
        self.assertEqual(self.startup.read_text(encoding="utf-8"), "unrelated")

    def test_keyboard_save_interval_and_geometry(self):
        self.cfg.refresh_interval_sec = 45
        d = self.dialog()
        self.assertEqual(d.interval_seg.currentData(), 45)
        QTest.mouseClick(d.interval_seg, Qt.MouseButton.LeftButton, pos=QPoint(14, 12))
        QTest.keyClick(d.mode_seg, Qt.Key.Key_Left)
        self.assertEqual(d.mode_seg.currentData(), "both")
        QTest.keyClick(d.wave_sw, Qt.Key.Key_Space)
        QTest.keyClick(d.gapp_5h_sw, Qt.Key.Key_Space)
        QTest.keyClick(d._adv_hdr, Qt.Key.Key_Space)
        _pump(320)
        self.assertTrue(d._advanced_open)
        viewport = d._scroll.viewport()
        self.assertTrue(viewport.rect().contains(d.custom_cmd_edit.mapTo(viewport, d.custom_cmd_edit.rect().bottomRight())))
        self.assertLessEqual(d._form.width(), viewport.width())
        save = next(b for b in d.findChildren(QPushButton) if b.text() == "保存设置")
        self.assertTrue(save.isDefault())
        self.assertTrue(d.screen().availableGeometry().contains(save.mapToGlobal(save.rect().bottomRight())))
        d.custom_label_edit.setFocus()
        d.custom_label_edit.setText("New name")
        QTest.keyClick(d.custom_label_edit, Qt.Key.Key_Return)
        saved = config.load_config()
        self.assertEqual((saved.refresh_interval_sec, saved.custom_label), (30, "New name"))
        self.assertTrue(saved.show_wave_footer)
        self.assertFalse(saved.show_gapp_5h)

    def test_stale_cache_and_bridge_retry(self):
        self.cfg.tray_metric = "gapp_min"
        self.bridge.start.side_effect = [False, True]
        c = self.controller()
        self.assertIn("端口", c.tray.toolTip())
        with patch("ui.open_gemini_usage_page") as open_usage:
            c._handle_app_action()
            open_usage.assert_called_once_with("", close_on_sync=True)
        self.assertTrue(c._bridge_ready)
        c._on_bridge_update(self.page)
        self.assertIn("77%", c.tray.toolTip())
        self.page.fetched_at -= timedelta(days=3)
        c._tick_countdowns()
        # Unified 3-agent policy: stale Gemini App retains last reading with cached indicator.
        self.assertIn("77%", c.tray.toolTip())
        self.assertIn("上次数据", c.tray.toolTip())
        self.assertEqual(ui.pick_primary_percent(self.agy, self.page, "gapp_min", self.cfg), 77)
        self.page.fetched_at = datetime.now(timezone.utc)
        c._on_bridge_update(self.page)
        self.assertIn("77%", c.tray.toolTip())
        self.assertNotIn("上次数据", c.tray.toolTip())
        self.assertIn("Gemini App 页面采集", c.widget._refresh_btn.toolTip())

    def test_failed_query_does_not_refresh_last_success(self):
        c = self.controller()
        c._on_fetch_done(self.agy, None, None)
        later = self.agy.fetched_at + timedelta(minutes=10)
        c._on_fetch_done(ProviderSnapshot("error", "timeout", fetched_at=later), None, None)
        self.assertEqual(c._snapshot.fetched_at, self.agy.fetched_at)
        self.assertEqual(c._snapshot.status, "cached")
        self.assertTrue(c._agy_retry.isActive())
        self.assertIn("上次数据", c.tray.toolTip())
        self.assertIn("刷新失败", next(iter(c.widget._ring_rows.values()))._subtitle)
        self.assertAlmostEqual(ui.pick_primary_percent(c._snapshot, None, "gemini_min", self.cfg), 7.9, places=1)
        # Second consecutive failure arms 25s retry; third consecutive failure stops background retries.
        c._agy_retry.stop()
        c._on_fetch_done(ProviderSnapshot("error", "timeout2", fetched_at=later), None, None)
        self.assertTrue(c._agy_retry.isActive())
        c._agy_retry.stop()
        c._on_fetch_done(ProviderSnapshot("error", "timeout3", fetched_at=later), None, None)
        self.assertFalse(c._agy_retry.isActive())
        c._on_fetch_done(ProviderSnapshot("not_signed_in", "login"), None, None)
        self.assertFalse(c.widget._ring_rows)

    def test_tray_no_error_bleed_and_standalone_settings(self):
        self.cfg.tray_metric = "gapp_min"
        c = self.controller()
        c._snapshot = ProviderSnapshot("error", "boom")
        c._app_snapshot = None
        with patch("ui.make_tray_icon", wraps=widgets.make_tray_icon) as spy:
            c._sync_ui()
            self.assertEqual(spy.call_args.args[1], "ok")
        dlg = SettingsDialog(config.AppConfig(refresh_interval_sec=1200, agy_path="C:/agy.exe"))
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        dlg.show()
        _pump(80)
        self.assertTrue(bool(dlg.windowFlags() & Qt.WindowType.Window))
        self.assertEqual(dlg.agy_edit.height(), 30)
        self.assertIn("1200", dlg.interval_seg.toolTip())
        dlg.interval_seg._select(0)
        self.assertEqual(dlg.interval_seg.toolTip(), "")
        avail = dlg._resolve_screen().availableGeometry()
        self.assertLess(abs(dlg.geometry().center().x() - avail.center().x()), 24)
        self.assertLess(abs(dlg.geometry().center().y() - avail.center().y()), 24)

    def test_refresh_no_focus_and_settings_tab_focus_animation(self):
        c = self.controller()
        c._on_fetch_done(self.agy, None, None)
        self.assertEqual(c.widget._refresh_btn.focusPolicy(), Qt.FocusPolicy.NoFocus)

        # Manual refresh passes manual=True to bridge while refreshing AGY & Codex simultaneously
        self.cfg.show_codex = True
        with patch.object(c._codex_query, "start") as codex_start:
            c.refresh_now(manual=True)
            self.bridge.request_refresh.assert_called_with(manual=True)
            codex_start.assert_called_once()
        _pump(80)

        # Tab focus transitions animate smoothly via FocusRingOverlay and never flash on mouse click
        d = self.dialog()
        ring = d._focus_ring
        d.activateWindow()
        _pump(40)
        d.mode_seg.setFocus(Qt.FocusReason.TabFocusReason)
        _pump(220)
        self.assertAlmostEqual(ring._alpha, 1.0, places=2)
        y1 = ring._rect.y()
        d.interval_seg.setFocus(Qt.FocusReason.TabFocusReason)
        _pump(55)
        self.assertTrue(y1 < ring._rect.y() < ring._target_rect.y())
        _pump(180)
        self.assertAlmostEqual(ring._rect.y(), ring._target_rect.y(), delta=1.5)
        # Mouse focus fades ring out cleanly
        d.wave_sw.setFocus(Qt.FocusReason.MouseFocusReason)
        _pump(180)
        self.assertAlmostEqual(ring._alpha, 0.0, places=2)

    def test_rail_rings_launch_respective_apps(self):
        self.cfg.show_codex = True
        self.cfg.collapsed = True
        c = self.controller()
        c._on_fetch_done(self.agy, None, None)
        c._on_bridge_update(self.page)
        c._on_codex_done(self.codex())
        agy_item = next(iter(c.widget._rail_items.values()))
        app_item = next(iter(c.widget._rail_app_items.values()))
        codex_item = next(iter(c.widget._rail_codex_items.values()))
        self.assertTrue(agy_item._clickable and app_item._clickable and codex_item._clickable)
        with (
            patch("ui.open_antigravity_app") as open_agy,
            patch("ui.open_codex_app") as open_codex,
            patch("ui.open_gemini_app") as open_gemini,
        ):
            c.widget.antigravity_action_requested.disconnect()
            c.widget.codex_action_requested.disconnect()
            c.widget.antigravity_action_requested.connect(open_agy)
            c.widget.codex_action_requested.connect(open_codex)
            agy_item.clicked.emit()
            app_item.clicked.emit()
            codex_item.clicked.emit()
            open_agy.assert_called_once()
            open_gemini.assert_called_once()
            open_codex.assert_called_once()

    def test_high_refresh_animation_and_agy_internal_retry(self):
        # HighRefreshAnimation runs on shared up-to-240Hz clock and delivers smooth frames
        ticks = []
        anim = widgets.HighRefreshAnimation(self.app)
        self.addCleanup(anim.deleteLater)
        anim.setDuration(120)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.valueChanged.connect(ticks.append)
        anim.start()
        _pump(180)
        self.assertFalse(anim.isRunning())
        self.assertGreaterEqual(len(ticks), 6)
        self.assertEqual(ticks[-1], 1.0)

        # fetch_antigravity_usage silently retries transient network failure and succeeds without UI error
        import subprocess
        import providers
        ok_json = '{"status":"SUCCESS","command":{"data":{"groups":[{"name":"Gemini Models","buckets":[{"id":"gemini-5h","window":"5h","remaining_fraction":0.8}]}]}}}'
        calls = [
            subprocess.CompletedProcess(["agy"], 1, "", 'Error: Eligibility check failed: Post "https://daily-cloudcode-pa.googleapis.com": EOF'),
            subprocess.CompletedProcess(["agy"], 0, ok_json, ""),
        ]
        with (
            patch.object(providers, "detect_agy_path", return_value="agy.exe"),
            patch.object(providers, "_run_silent", side_effect=calls),
            patch.object(providers, "_sleep_cancellable", return_value=True),
        ):
            snap = providers.fetch_antigravity_usage(retries=2)
        self.assertEqual(snap.status, "ok")
        self.assertEqual(len(snap.groups), 1)

    def test_colliding_ids_labels_cli_and_summary(self):
        self.cfg.show_gemini_panel = True
        w = ui.QuotaFloatingWidget(self.cfg)
        self.addCleanup(w.deleteLater)
        self.custom.groups[0].buckets[0].bucket_id = "gemini-5h"
        w.update_data(self.agy, self.page, self.custom, None)
        self.agy.groups[0].buckets[0].remaining_fraction = .31
        w.update_data(self.agy, self.page, self.custom, None)
        self.assertEqual([row._roll_to for row in w._ring_rows.values()], [31, 8, 77, 100, 65])
        self.custom.groups[0].name = "renamed"
        cli = GeminiCliStatus(True, version="1.2")
        w.update_data(self.agy, self.page, self.custom, cli)
        self.assertTrue(any(row._title.startswith("renamed") for row in w._ring_rows.values()))
        self.assertIn("v1.2", [r._value for r in w.findChildren(widgets.UtilityRow)])
        for title in ("first", "second"):
            w.update_data(self.agy, self.page, ProviderSnapshot("summary", summary_text=title), cli)
            self.assertIn(title, [r.text() for r in w.findChildren(QLabel)])

    def test_filtered_empty_and_visible_tooltip(self):
        self.cfg.show_gapp_5h = False
        self.page.groups[0].buckets.pop()
        w = ui.QuotaFloatingWidget(self.cfg)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.show()
        w.update_data(self.agy, self.page, None, None)
        self.assertIn("尚未获取每周额度", [r.text() for r in w.findChildren(QLabel)])
        self.cfg.collapsed = True
        w.update_data(self.agy, self.page, None, None)
        item = w._rail_items["gemini-5h"]
        w._rail_tooltip.show_near(item, item._tip_title, item._tip_detail)
        self.agy.groups[0].buckets[0].remaining_fraction = .31
        w.update_data(self.agy, self.page, None, None)
        self.assertIn("已用 69% · 剩余 31%", w._rail_tooltip._detail)

    def test_rail_hover_motion_and_fast_switches(self):
        self.cfg.show_codex = self.cfg.collapsed = True
        self.cfg.rail_agy_metric = "min"
        self.cfg.agy_decimal_precision = True
        w = ui.QuotaFloatingWidget(self.cfg)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.update_data(self.agy, self.page, None, None, self.codex(35, 22))
        w.move(w.screen().availableGeometry().right() - w.width(), 140)
        w.show()
        _pump(90)
        tip = w._rail_tooltip
        agy, page, codex = (next(iter(items.values())) for items in
                           (w._rail_items, w._rail_app_items, w._rail_codex_items))

        def hover(target):
            pos = target.mapTo(w, target.rect().center()) if target else QPoint(2, 2)
            QTest.mouseMove(w.windowHandle(), pos)

        hover(None)
        _pump(40)
        hover(agy)
        _pump(55)
        self.assertTrue(0 < tip._alpha_t < 1)
        self.assertEqual(tip._title, "Antigravity · 每周")
        self.assertIn("已用 92.1% · 剩余 7.9%", tip._detail)
        _pump(190)
        previous_y = tip.y()
        hover(page)
        _pump(50)
        self.assertEqual(tip._title, "Gemini App · 5小时")
        self.assertIn("已用 23% · 剩余 77%", tip._detail)
        self.assertTrue(previous_y < tip.y() < tip._end_rect.y())
        self.assertEqual(tip._alpha_t, 1)
        for target in (codex, page, agy, None, codex):
            hover(target)
            _pump(25)
        _pump(220)
        self.assertIs(tip._anchor, codex)
        self.assertEqual(tip._title, "Codex · 5小时")
        self.assertIn("已用 35% · 剩余 65%", tip._detail)
        self.assertTrue(w.screen().availableGeometry().contains(tip.geometry()))
        hover(None)
        _pump(135)
        self.assertTrue(0 < tip._alpha_t < 1)
        hover(codex)
        _pump(220)
        self.assertTrue(tip.isVisible())
        self.assertEqual(tip._alpha_t, 1)
        hover(None)
        w.update_countdowns()
        _pump(280)
        self.assertFalse(tip.isVisible())
        self.assertIsNone(tip._anchor)
        self.assertEqual(tip.findChildren(widgets.HighRefreshAnimation), [tip._motion])

    @staticmethod
    def move_over(window, target=None, pos=None):
        point = target.mapTo(window, pos or target.rect().center()) if target else QPoint(2, 2)
        QTest.mouseMove(window.windowHandle(), point)

    def test_expanded_hover_switch_and_refresh(self):
        self.cfg.show_codex = self.cfg.show_gemini_panel = True
        self.cfg.collapsed = False
        w = ui.QuotaFloatingWidget(self.cfg)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.update_data(self.agy, self.page, None, None, self.codex())
        w.move(10, 10)
        w.show()
        _pump(90)
        tip, glow = w._rail_tooltip, w._content_host.highlight
        agy, page, codex = (next(row for key, row in w._ring_rows.items() if key[0] == source)
                            for source in ("gemini", "gemini_app", "codex"))
        self.move_over(w)
        _pump(50)
        self.move_over(w, agy)
        _pump(65)
        self.assertTrue(0 < glow.alpha < 1)
        self.assertFalse(tip.isVisible())
        _pump(190)
        y = glow.rect.y()
        self.move_over(w, page)
        _pump(55)
        self.assertTrue(y < glow.rect.y() < glow.target.y())
        self.assertFalse(tip.isVisible())
        for target in (codex, page, None, agy, codex):
            self.move_over(w, target)
            _pump(25)
        w.update_data(self.agy, self.page, None, None, self.codex(31))
        w.update_countdowns()
        _pump(215)
        self.assertEqual(glow.rect, glow.target)
        self.assertEqual(codex._roll_to, 69)
        self.assertEqual(codex._hover_t, 1)
        self.assertFalse(tip.isVisible())
        self.assertTrue(all(not row.toolTip() for row in w._ring_rows.values()))
        self.move_over(w, w._refresh_btn)
        _pump(215)
        self.assertGreater(tip.height(), 58)
        self.assertIn("Codex 最近成功", tip._detail)
        self.move_over(w, w.findChildren(widgets.UtilityRow)[-1])
        _pump(215)
        self.assertEqual(tip.height(), 36)
        self.move_over(w)
        _pump(260)
        self.assertFalse(tip.isVisible())
        self.assertEqual(glow.alpha, 0)

    def test_settings_hover_and_popup(self):
        d = self.dialog()
        seg = d.mode_seg
        glow = d._inner_cards[0].highlight
        self.move_over(d)
        _pump(60)
        self.move_over(d, seg, QPoint(15, 12))
        _pump(210)
        self.assertEqual(glow.alpha, 1)
        first = seg.highlight.rect.x()
        self.move_over(d, seg, QPoint(190, 12))
        _pump(55)
        self.assertTrue(first < seg.highlight.rect.x() < seg.highlight.target.x())
        self.assertEqual(seg.currentData(), self.cfg.display_mode)
        self.move_over(d, d.wave_sw)
        _pump(65)
        self.assertTrue(0 < d.wave_sw._hover_t < 1)
        self.assertTrue(0 < seg.highlight.alpha < 1)
        self.assertTrue(glow.rect.y() < glow.target.y())
        self.move_over(d, d.codex_sw)
        _pump(220)
        self.assertIs(d._tooltip._anchor, d.codex_sw)
        self.assertEqual(glow.alpha, 0)
        self.move_over(d, d.metric_combo)
        _pump(250)
        self.assertFalse(d._tooltip.isVisible())
        d.metric_combo.showPopup()
        popup = d.metric_combo._glass_popup
        _pump(230)
        self.assertEqual(glow.alpha, 0)
        start = d.metric_combo.currentIndex()
        QTest.mouseMove(popup.windowHandle(), popup._item_rects[1].center().toPoint())
        _pump(210)
        QTest.mouseMove(popup.windowHandle(), popup._item_rects[3].center().toPoint())
        _pump(65)
        self.assertTrue(popup._item_rects[1].y() < popup.highlight.rect.y() < popup._item_rects[3].y())
        QTest.keyClick(popup, Qt.Key.Key_Escape)
        _pump(230)
        self.assertEqual(d.metric_combo.currentIndex(), start)
        self.assertEqual(d.metric_combo._open_t, 0)

    def test_drawer_reversal_and_input_hover(self):
        d = self.dialog()
        height = d.height()
        for delay in (100, 55, 360):
            d._toggle_advanced()
            _pump(delay)
        limit = max(480, d._resolve_screen().availableGeometry().height() - 32)
        self.assertEqual(d.height(), min(limit, d._collapsed_height + d._adv_body.sizeHint().height()))
        d._scroll.ensureWidgetVisible(d.codex_edit)
        _pump(50)
        self.move_over(d)
        self.move_over(d, d.codex_edit)
        d.codex_edit.setFocus()
        _pump(230)
        self.assertEqual(d.codex_edit._hover_t, 1)
        self.assertEqual(d.codex_edit._focus_t, 1)
        d._adv_hdr.setFocus()
        self.move_over(d, d._adv_hdr)
        _pump(220)
        self.assertEqual(d.codex_edit._focus_t, 0)
        self.assertEqual(d.codex_edit._hover_t, 0)
        d._toggle_advanced()
        _pump(330)
        self.assertEqual(d.height(), height)
        self.assertFalse(d._adv_body.isVisible())

    def test_low_alert_hysteresis(self):
        c = self.controller()
        b = self.page.groups[0].buckets[0]
        with patch.object(c._toasts, "show_toast") as notify:
            for i, fraction in enumerate((.1, .1, .1, .21, .1, .6, .1)):
                b.remaining_fraction = fraction
                b.reset_text = f"Resets in {20-i} minutes"
                c._check_low_quota_alerts(self.page)
            low_calls = [call for call in notify.call_args_list if call.kwargs.get("kind") == "low"]
            self.assertEqual(len(low_calls), 2)

    def test_quit_never_shows_minimize_toast(self):
        self.cfg.display_mode = "both"
        c = self.controller()
        with (
            patch.object(c._toasts, "show_toast") as toast_spy,
            patch.object(c.tray, "showMessage") as tray_spy,
            patch.object(QApplication, "quit") as quit_app,
        ):
            c.quit_app(animated=True)
            self.assertTrue(c._quit_animating)
            self.assertIsNotNone(c.widget._vis_anim)
            _pump(240)
            # Simulate Qt closing the top-level widget during QApplication.quit()
            c.widget.close()
            quit_app.assert_called_once()
            toast_spy.assert_not_called()
            tray_spy.assert_not_called()

        # Conversely, hiding to tray (NOT quitting) animates out cleanly & shows the styled info toast once
        c2 = self.controller()
        orig_pos = c2.widget.pos()
        with (
            patch.object(c2._toasts, "show_toast") as toast_spy2,
            patch("ui.QSystemTrayIcon.isSystemTrayAvailable", return_value=True),
        ):
            c2.handle_widget_close()
            self.assertIsNotNone(c2.widget._vis_anim)
            _pump(240)
            self.assertFalse(c2.widget.isVisible())
            self.assertEqual(c2.widget.pos(), orig_pos)
            self.assertAlmostEqual(c2.widget.windowOpacity(), 1.0, places=2)
            # Restore from tray animates smoothly back to exact position
            c2.widget.animate_show()
            _pump(260)
            self.assertTrue(c2.widget.isVisible())
            self.assertEqual(c2.widget.pos(), orig_pos)
            self.assertAlmostEqual(c2.widget.windowOpacity(), 1.0, places=2)
            c2.handle_widget_close()
            _pump(240)
            info_calls = [call for call in toast_spy2.call_args_list if call.kwargs.get("kind") == "info"]
            self.assertEqual(len(info_calls), 1)

    def test_settings_open_save_cancel_240hz_animations(self):
        # 1. Open animation glides into place & reaches full opacity
        dlg = SettingsDialog(self.cfg)
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        dlg.show()
        self.assertIsNotNone(dlg._vis_anim)
        _pump(260)
        self.assertIsNone(dlg._vis_anim)
        self.assertAlmostEqual(dlg.windowOpacity(), 1.0, places=2)

        # 2. Cancel animation fades & glides smoothly before rejecting
        results = []
        dlg.finished.connect(results.append)
        dlg.reject()
        self.assertTrue(dlg._dismissing)
        self.assertIsNotNone(dlg._vis_anim)
        _pump(220)
        self.assertEqual(results, [int(SettingsDialog.DialogCode.Rejected)])
        self.assertFalse(dlg.isVisible())

        # 3. Save animation saves config immediately and glides upward before accepting
        dlg2 = SettingsDialog(self.cfg)
        self.addCleanup(dlg2.deleteLater)
        self.addCleanup(dlg2.close)
        dlg2.show()
        _pump(260)
        results2 = []
        dlg2.finished.connect(results2.append)
        dlg2._on_save()
        self.assertTrue(dlg2._dismissing)
        self.assertIsNotNone(dlg2._vis_anim)
        _pump(220)
        self.assertEqual(results2, [int(SettingsDialog.DialogCode.Accepted)])
        self.assertFalse(dlg2.isVisible())

    def test_quota_reset_notifications_once_per_cycle(self):
        self.cfg.notify_threshold = 0  # Isolate reset alerts from low alerts
        self.cfg.notify_reset = True
        c = self.controller()
        now = datetime.now(timezone.utc)
        b5 = self.agy.groups[0].buckets[0]
        bw = self.agy.groups[0].buckets[1]
        b5.remaining_fraction = 1.0
        bw.remaining_fraction = 1.0
        b5.reset_time = None
        bw.reset_time = None

        with patch.object(c._toasts, "show_toast") as notify:
            # 1. Initial observation already at 100% MUST NOT fire
            c._check_low_quota_alerts(self.agy)
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 0)

            # 2. Consumed then restored to 100%: fires ONCE, then stays silent at 100% across repeated polls
            b5.remaining_fraction = 0.72
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 0)
            b5.remaining_fraction = 1.0
            for _ in range(5):
                c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 1)
            self.assertEqual(notify.call_args.kwargs.get("kind"), "reset")
            self.assertIn("5小时", notify.call_args.args[0])
            self.assertEqual(notify.call_args.kwargs.get("badge_text"), "100%")

            # 3. 1% hysteresis: 99.6% -> 100% jitter must NOT re-trigger
            b5.remaining_fraction = 0.996
            c._check_low_quota_alerts(self.agy)
            b5.remaining_fraction = 1.0
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 1)

            # 4. Weekly bucket reset fires once and does not repeat while unused at 100%
            bw.remaining_fraction = 0.45
            c._check_low_quota_alerts(self.agy)
            bw.remaining_fraction = 1.0
            c._check_low_quota_alerts(self.agy)
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 2)
            self.assertIn("每周", notify.call_args.args[0])

            # 5. Mid-cycle reset where user immediately consumed 4% (15% -> 96% across elapsed reset_time)
            b5.remaining_fraction = 0.15
            b5.reset_time = now - timedelta(seconds=5)
            c._check_low_quota_alerts(self.agy)
            b5.remaining_fraction = 0.96
            b5.reset_time = now + timedelta(hours=5)
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 3)
            # Continuing down in same cycle must NOT fire again
            b5.remaining_fraction = 0.92
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 3)

            # 6. Disabling notify_reset suppresses reset toasts
            c.cfg.notify_reset = False
            b5.remaining_fraction = 0.50
            c._check_low_quota_alerts(self.agy)
            b5.remaining_fraction = 1.0
            c._check_low_quota_alerts(self.agy)
            self.assertEqual(notify.call_count, 3)

    def test_config_change_while_fetching(self):
        calls = []
        displayed = []
        started = threading.Event()
        resume = threading.Event()

        def fetch(path, **kwargs):
            calls.append(path)
            started.set()
            resume.wait(2)
            return ProviderSnapshot("error", path or "old")

        self.patched(ui, "fetch_antigravity_usage", fetch)
        c = self.controller()
        sync = c._sync_ui

        def record():
            if c._snapshot:
                displayed.append(c._snapshot.message)
            sync()

        self.patched(c, "_sync_ui", record)
        c.refresh_now()
        self.assertTrue(started.wait(1))

        def change_path():
            d = self.app.activeModalWidget()
            d.agy_edit.setText("new.exe")
            d._on_save()

        try:
            QTimer.singleShot(20, change_path)
            c.open_settings()
        finally:
            resume.set()
        for _ in range(50):
            _pump(20)
            if c._worker is None:
                break
        self.assertEqual(calls[:2], ["", "new.exe"])
        self.assertEqual(c._snapshot.message, "new.exe")
        self.assertNotIn("old", displayed)
        self.assertFalse(c.widget.findChildren(SettingsDialog))

    def test_silent_browser_fallback_when_chrome_closed(self):
        # 1. When extension is disconnected (Chrome closed), manual refresh triggers silent Chromium launch
        self.bridge.has_connected_extension.return_value = False
        self.bridge.get_last_browser.return_value = "chrome"
        c = self.controller()
        self.silent_launch.reset_mock()
        c.refresh_now(manual=True)
        _pump(350)
        self.silent_launch.assert_called_once_with("chrome")

        # 2. A fresh bridge push clears in-flight state and cancels pending silent launches
        c._on_bridge_update(self.page)
        self.assertFalse(c._silent_launch_in_flight)
        self.assertEqual(c._silent_launch_fail_streak, 0)

        # 3. When extension IS connected, manual refresh NEVER spawns a redundant Chrome process (zero flash)
        self.silent_launch.reset_mock()
        c._last_silent_launch_at = 0.0
        self.bridge.has_connected_extension.return_value = True
        self.bridge.has_sync_ack_for.return_value = False
        c.refresh_now(manual=True)
        self.assertFalse(c._silent_sync_timer.isActive())
        c._maybe_launch_silent_app_sync()
        self.silent_launch.assert_not_called()

        # 4. detect_chromium_browser honors preferred browser; silent sync uses normal window (never --app popup)
        import providers
        with (
            patch.object(providers, "_find_browser_exe", side_effect=lambda k: f"C:/{k}.exe"),
            patch.object(providers, "_list_chromium_window_hwnds", return_value=set()),
            patch.object(providers.SilentSyncHandle, "start_minimize_watch"),
            patch.object(providers.subprocess, "Popen") as popen,
        ):
            self.assertEqual(providers.detect_chromium_browser("edge"), ("edge", "C:/edge.exe"))
            self.assertEqual(providers.detect_chromium_browser("chrome"), ("chrome", "C:/chrome.exe"))
            self.assertTrue(providers.open_gemini_usage_page("chrome"))
            self.assertEqual(popen.call_args.args[0], ["C:/chrome.exe", providers.GEMINI_APP_CLOSE_ON_SYNC_URL])
            popen.reset_mock()
            handle = providers.launch_silent_gemini_usage_sync("chrome")
            self.assertIsInstance(handle, providers.SilentSyncHandle)
            cmd = popen.call_args.args[0]
            self.assertEqual(cmd[0], "C:/chrome.exe")
            self.assertIn("--new-window", cmd)
            self.assertIn("--start-minimized", cmd)
            self.assertIn(providers.GEMINI_APP_AUTO_SYNC_URL, cmd)
            self.assertFalse(any(arg.startswith("--app=") for arg in cmd))
            self.assertTrue(providers._is_usage_window_title("用量 - Google Chrome"))
            self.assertTrue(providers._is_usage_window_title("Usage - Google Chrome"))
            self.assertFalse(providers._is_usage_window_title("Google Gemini"))
            self.assertFalse(providers._is_usage_window_title("Google Gemini - Google Chrome"))

        # 5. Clicking "刷新用量页" when cached data exists runs silent sync (no visible window)
        self.silent_launch.reset_mock()
        c._last_silent_launch_at = 0.0
        self.bridge.has_connected_extension.return_value = False
        self.bridge.has_sync_ack_for.return_value = False
        c._handle_app_action()
        _pump(350)
        self.silent_launch.assert_called_once_with("chrome")

        # 6. Zero-popup policy: periodic auto-refresh NEVER cold-launches a Chrome window when Chrome is closed
        self.silent_launch.reset_mock()
        c._silent_launch_in_flight = False
        c._last_silent_launch_at = 0.0
        c._app_snapshot = self.page
        self.page.fetched_at = datetime.now(timezone.utc) - timedelta(seconds=self.cfg.refresh_interval_sec + 5)
        self.browser_running.return_value = False
        c.refresh_now(manual=False)
        _pump(700)
        self.silent_launch.assert_not_called()

        # 7. Zero-flash guard: when Chrome IS already running, periodic auto-refresh also NEVER spawns Popen
        self.silent_launch.reset_mock()
        c._silent_launch_in_flight = False
        c._last_silent_launch_at = 0.0
        self.browser_running.return_value = True
        c.refresh_now(manual=False)
        _pump(700)
        self.silent_launch.assert_not_called()

    def test_audit_bugfixes_and_usability(self):
        import bridge as bridge_mod
        import providers
        from PySide6.QtGui import QKeyEvent

        # 1. Config strips quotes on agy_path and resets gapp_min when show_gemini_app=False
        cfg = config.AppConfig(agy_path='  "C:/tools/agy.exe"  ', show_gemini_app=False, tray_metric="gapp_min").sanitize()
        self.assertEqual(cfg.agy_path, "C:/tools/agy.exe")
        self.assertEqual(cfg.tray_metric, "gemini_min")

        # 2. Bridge set_enabled(False) disables needs_sync and refresh_now skips Gemini App when disabled
        with tempfile.TemporaryDirectory() as td:
            srv = bridge_mod.GeminiAppBridgeServer(lambda _s: None, cache_path=Path(td) / "none.json")
            self.assertTrue(srv.get_health_payload()["enabled"])
            self.assertTrue(srv.get_health_payload()["needs_sync"])
            srv.set_enabled(False)
            self.assertFalse(srv.get_health_payload()["enabled"])
            self.assertFalse(srv.get_health_payload()["needs_sync"])

        self.cfg.show_gemini_app = False
        c = self.controller()
        self.bridge.request_refresh.reset_mock()
        c.refresh_now(manual=True)
        self.bridge.request_refresh.assert_not_called()

        # 3. _shutdown still executes cleanup even if quit_app already set _closing=True mid-animation
        c.widget.show()
        self.bridge.stop.reset_mock()
        with patch.object(QApplication, "quit"):
            c.quit_app(animated=True)
            self.assertTrue(c._closing)
            self.assertFalse(c._shutdown_done)
            c._shutdown()  # simulates OS aboutToQuit firing during 190ms hide animation
            self.assertTrue(c._shutdown_done)
            self.bridge.stop.assert_called_once()
            _pump(240)
            # _finalize calling _shutdown again must be idempotent
            self.bridge.stop.assert_called_once()

        # 4. Dual simultaneous QuotaToastCard enter + slide_to do not fight over coordinates
        self.cfg.show_gemini_app = True
        c2 = self.controller()
        t1 = c2._toasts.show_toast("A", "a", kind="low", duration_ms=4000)
        t2 = c2._toasts.show_toast("B", "b", kind="reset", duration_ms=4000)
        _pump(300)
        self.assertEqual(t1.pos().x(), t1._target_pos.x())
        self.assertEqual(t2.pos().x(), t2._target_pos.x())
        self.assertLess(t1.pos().y(), t2.pos().y())
        c2._toasts.close_all()

        # 5. Decimal light consumption (99.4% -> 100.0%) and Gemini App reset_text cycle rollover notify once
        c2._reset_states.clear()
        c2.cfg.notify_reset = True
        c2.cfg.agy_decimal_precision = True
        now = datetime.now(timezone.utc)
        b5 = self.agy.groups[0].buckets[0]
        b5.remaining_fraction = 1.0
        with patch.object(c2._toasts, "show_toast") as toast:
            c2._check_low_quota_alerts(self.agy)
            b5.remaining_fraction = 0.994
            c2._check_low_quota_alerts(self.agy)
            b5.remaining_fraction = 1.0
            c2._check_low_quota_alerts(self.agy)
            self.assertEqual(sum(1 for x in toast.call_args_list if x.kwargs.get("kind") == "reset"), 1)

            # Gemini App reset_text cycle rollover (60% "10:54 重置" -> 98% "15:54 重置")
            g5 = self.page.groups[0].buckets[0]
            g5.remaining_fraction = 0.60
            g5.reset_time = None
            g5.reset_text = "10:54 重置"
            c2._check_low_quota_alerts(self.page)
            g5.remaining_fraction = 0.98
            g5.reset_text = "15:54 重置"
            c2._check_low_quota_alerts(self.page)
            c2._check_low_quota_alerts(self.page)  # no duplicate
            self.assertEqual(sum(1 for x in toast.call_args_list if x.kwargs.get("kind") == "reset"), 2)

        # 6. SettingsDialog inherits always_on_top, syncs gapp_min, opens GlassComboBox on Enter, and animates closeEvent
        c2.cfg.always_on_top = True
        dlg = SettingsDialog(c2.cfg)
        self.assertTrue(bool(dlg.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        idx_gapp = dlg.metric_combo.findData("gapp_min")
        dlg.metric_combo.setCurrentIndex(idx_gapp)
        dlg.gapp_sw.setChecked(False)
        self.assertEqual(dlg.metric_combo.currentData(), "gemini_min")
        dlg.metric_combo.setCurrentIndex(idx_gapp)
        self.assertTrue(dlg.gapp_sw.isChecked())
        with patch.object(dlg.metric_combo, "showPopup") as show_pop:
            ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
            dlg.metric_combo.keyPressEvent(ev)
            show_pop.assert_called_once()
        dlg.show()
        _pump(260)
        dlg.close()
        self.assertTrue(dlg._dismissing)
        _pump(230)
        self.assertFalse(dlg.isVisible())
        dlg.deleteLater()

        # 7. Strict _is_usage_window_title rejects unrelated "API Usage" windows; open_gemini_app prefers Chrome
        self.assertTrue(providers._is_usage_window_title("用量 - Google Chrome"))
        self.assertTrue(providers._is_usage_window_title("Usage - Google Chrome"))
        self.assertFalse(providers._is_usage_window_title("OpenAI API Usage - Google Chrome"))
        self.assertFalse(providers._is_usage_window_title("Memory usage - Microsoft Edge"))
        with (
            patch.object(providers, "_find_gemini_app_shortcut", return_value=None),
            patch.object(providers, "detect_chromium_browser", return_value=("chrome", "C:/chrome.exe")),
            patch.object(providers.subprocess, "Popen") as popen,
        ):
            self.assertTrue(providers.open_gemini_app("chrome"))
            self.assertEqual(popen.call_args.args[0], ["C:/chrome.exe", providers.GEMINI_APP_HOME_URL])

    def test_fullscreen_app_yields_topmost(self):
        self.cfg.always_on_top = True
        with (
            patch.object(ui, "is_fullscreen_app_active", return_value=False) as fs_mock,
            patch.object(ui, "set_window_topmost", return_value=True) as top_mock,
        ):
            c = self.controller()
            self.assertTrue(c.widget._fullscreen_timer.isActive())
            self.assertFalse(c.widget._fullscreen_suppressed)

            # Entering fullscreen drops topmost and sends widget behind the fullscreen app
            fs_mock.return_value = True
            c.widget._check_fullscreen_topmost()
            self.assertTrue(c.widget._fullscreen_suppressed)
            top_mock.assert_called_with(c.widget, False, send_to_back=True)

            # Repeated ticks while still fullscreen do not spam SetWindowPos
            top_mock.reset_mock()
            c.widget._check_fullscreen_topmost()
            top_mock.assert_not_called()

            # Exiting fullscreen smoothly restores always-on-top
            fs_mock.return_value = False
            c.widget._check_fullscreen_topmost()
            self.assertFalse(c.widget._fullscreen_suppressed)
            top_mock.assert_called_once_with(c.widget, True)

            # Turning off always_on_top stops the fullscreen watch timer
            c.cfg.always_on_top = False
            c.widget.apply_window_flags()
            self.assertFalse(c.widget._fullscreen_timer.isActive())
            self.assertFalse(c.widget._fullscreen_suppressed)

        # Low/reset desktop toasts also avoid forcing WindowStaysOnTopHint over fullscreen apps
        with patch.object(widgets, "is_fullscreen_app_active", return_value=True):
            card = widgets.QuotaToastCard("低额度", "低于 20%", kind="low", host_widget=c.widget)
            self.assertFalse(card._topmost_enabled)
            self.assertFalse(bool(card.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
            card.deleteLater()

    def test_default_gemini_app_off_and_optional_antigravity(self):
        # 1. Fresh AppConfig defaults: Gemini App is OFF (experimental), Antigravity is ON
        fresh = config.AppConfig()
        self.assertFalse(fresh.show_gemini_app)
        self.assertTrue(fresh.show_antigravity)

        # 2. Disabling Antigravity sanitizes tray_metric cleanly to another enabled provider
        c_codex_only = config.AppConfig(
            show_antigravity=False, show_codex=True, show_gemini_app=False, tray_metric="gemini_5h"
        ).sanitize()
        self.assertEqual(c_codex_only.tray_metric, "codex_min")
        self.assertEqual(
            ui.pick_primary_percent(self.agy, self.page, c_codex_only.tray_metric, c_codex_only, self.codex(30, 10)),
            70,
        )
        self.assertNotIn("Antigravity", ui.build_tooltip(self.agy, self.page, None, c_codex_only, self.codex(30, 10)))

        c_app_only = config.AppConfig(
            show_antigravity=False, show_codex=False, show_gemini_app=True, tray_metric="gemini_min"
        ).sanitize()
        self.assertEqual(c_app_only.tray_metric, "gapp_min")
        self.assertEqual(ui.pick_primary_percent(self.agy, self.page, "gapp_min", c_app_only), 77)

        c_none = config.AppConfig(
            show_antigravity=False, show_codex=False, show_gemini_app=False, tray_metric="gemini_min"
        ).sanitize()
        self.assertIsNone(ui.pick_primary_percent(self.agy, self.page, "gemini_min", c_none, self.codex()))

        # 3. Expanded & rail UI without Antigravity keeps Refresh button accessible and skips AGY fetch/alerts
        self.cfg = config.AppConfig(
            display_mode="floating",
            show_wave_footer=False,
            show_antigravity=False,
            show_gemini_app=False,
            show_codex=True,
        )
        agy_fetch = self.patched(ui, "fetch_antigravity_usage", Mock(return_value=self.agy))
        c = self.controller()
        with patch.object(c._codex_query, "start") as codex_start:
            c.refresh_now(manual=True)
            _pump(80)
            agy_fetch.assert_not_called()
            codex_start.assert_called_once()
        c._on_codex_done(self.codex(25, 10))
        self.assertIsNotNone(c.widget._refresh_btn)
        self.assertFalse(any(k[0] == "gemini" for k in c.widget._ring_rows))
        self.assertTrue(any(k[0] == "codex" for k in c.widget._ring_rows))
        self.assertNotIn("Antigravity", c.widget._refresh_btn.toolTip())
        self.assertFalse(c._open_app_action.isVisible())

        # Alerts ignore Antigravity when show_antigravity is False
        with patch.object(c._toasts, "show_toast") as toast:
            c._check_low_quota_alerts(self.agy)
            toast.assert_not_called()

        # Rail mode with only Codex has NO leading divider before the first rail item
        c.cfg.collapsed = True
        c._sync_ui()
        self.assertFalse(c.widget._rail_items)
        self.assertTrue(c.widget._rail_codex_items)
        self.assertNotIsInstance(c.widget._content_lay.itemAt(0).widget(), widgets.HairlineDivider)

        # 4. Gemini App as topmost section (AGY off, App on) still mounts Refresh button cleanly
        c.cfg.collapsed = False
        c.cfg.show_gemini_app = True
        c.cfg.show_codex = False
        c._app_snapshot = self.page
        c._sync_ui()
        self.assertIsNotNone(c.widget._refresh_btn)
        self.assertTrue(any(k[0] == "gemini_app" for k in c.widget._ring_rows))

        # 5. All 3 providers disabled: still renders Refresh button, Settings shortcut, and rail icon
        c.cfg.show_gemini_app = False
        c._sync_ui()
        self.assertIsNotNone(c.widget._refresh_btn)
        self.assertIn("已关闭所有额度显示", c._menu_status_action.text())
        c.cfg.collapsed = True
        c._sync_ui()
        self.assertEqual(c.widget._content_lay.count(), 1)

        # 6. SettingsDialog toggles AGY cleanly, marks Gemini App experimental, and saves show_antigravity
        dlg = SettingsDialog(config.AppConfig(show_antigravity=True, show_codex=True, show_gemini_app=False))
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        self.assertTrue(dlg.agy_sw.isChecked())
        self.assertFalse(dlg.gapp_sw.isChecked())
        self.assertIn("实验性", dlg.gapp_sw.toolTip())
        dlg.agy_sw.setChecked(False)
        self.assertFalse(dlg.rail_agy_seg.isEnabled())
        self.assertFalse(dlg.prec_sw.isEnabled())
        self.assertEqual(dlg.metric_combo.currentData(), "codex_min")
        dlg._on_save()
        saved = config.load_config()
        self.assertFalse(saved.show_antigravity)
        self.assertFalse(saved.show_gemini_app)
        self.assertEqual(saved.tray_metric, "codex_min")

    def test_animation_cleanup_and_close(self):
        c = self.controller()
        for _ in range(30):
            widgets._animate_float(c.widget, "_test", 0, 1, 20)
        _pump(150)
        # The hover bubble owns one reusable animation, even when idle.
        self.assertEqual(c.widget.findChildren(widgets.HighRefreshAnimation), [c.widget._rail_tooltip._motion])
        with patch.object(QApplication, "quit") as quit_app:
            c.widget.close()
            quit_app.assert_called_once()
        self.assertFalse(c._refresh_timer.isActive())
        self.bridge.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
