from __future__ import annotations

import json
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge import (
    GeminiAppBridgeServer,
    _parse_fraction,
    _parse_percent,
    clean_reset_text,
    load_cached_gemini_app,
    parse_gemini_app_payload,
)
from config import AppConfig
from providers import ProviderSnapshot, QuotaBucket, QuotaGroup, parse_usage_payload
from settings_dialog import SettingsDialog
from ui import QuotaFloatingWidget, build_tooltip, pick_primary_percent
from widgets import (
    GlassChipToggle,
    GlassContextMenu,
    ToggleSwitch,
    compact_subtitle,
    make_tray_icon,
)


def _pump(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _make_sample_snaps():
    now = datetime.now(timezone.utc)
    agy = ProviderSnapshot(
        status="ok",
        fetched_at=now,
        groups=[
            QuotaGroup(
                name="Gemini Models",
                buckets=[
                    QuotaBucket("gemini-5h", "5小时", "5h", 0.856, now + timedelta(hours=3, minutes=4)),
                    QuotaBucket("gemini-weekly", "每周", "weekly", 0.079, now + timedelta(hours=11, minutes=49)),
                ],
                source="antigravity",
            ),
            QuotaGroup(
                name="Claude & GPT models",
                buckets=[
                    QuotaBucket("3p-5h", "5小时", "5h", 0.5, now + timedelta(hours=2)),
                ],
                source="antigravity",
            ),
        ],
    )
    app_snap = ProviderSnapshot(
        status="ok",
        fetched_at=now,
        groups=[
            QuotaGroup(
                name="Gemini App",
                buckets=[
                    QuotaBucket("gapp-5h", "5小时", "5h", 0.77, None, reset_text="23:54 重置"),
                    QuotaBucket("gapp-weekly", "每周", "weekly", 1.0, None, reset_text="1月4日19:54 重置"),
                ],
                source="gemini_app",
            )
        ],
    )
    custom = ProviderSnapshot(
        status="ok",
        fetched_at=now,
        groups=[
            QuotaGroup(
                name="自定义",
                buckets=[QuotaBucket("custom-1", "API", "daily", 0.65, None, reset_text="明日重置")],
                source="custom",
            )
        ],
    )
    return agy, app_snap, custom


def test_providers_and_bridge() -> None:
    # 1) parse_usage_payload preserves 0.0 and supports snake_case & camelCase
    groups, _ = parse_usage_payload(
        {
            "groups": [
                {
                    "display_name": "Gemini Models",
                    "buckets": [
                        {"bucket_id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.0},
                        {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.856},
                    ],
                }
            ]
        }
    )
    assert len(groups) == 1 and [b.window for b in groups[0].buckets] == ["5h", "weekly"]
    assert groups[0].buckets[1].percent == 0.0

    # 2) clean_reset_text strips decimals properly
    assert clean_reset_text("重置时间：23:54 5.5% 已用") == "23:54 重置"
    assert clean_reset_text("重置时间：1月4日19:54 已使用 100%") == "1月4日19:54 重置"

    # 3) percent=1 MUST be 1.0%, NOT 100.0%; NaN / Inf MUST be rejected
    p1 = parse_gemini_app_payload({"buckets": [{"window": "5h", "percent": 1}]})
    assert p1 is not None and abs(p1.groups[0].buckets[0].percent - 1.0) < 1e-6
    assert _parse_fraction(float("nan")) is None
    assert _parse_fraction(float("inf")) is None
    assert _parse_fraction(float("-inf")) is None
    assert _parse_percent(float("nan")) is None
    assert _parse_percent(float("inf")) is None
    g_nan, _ = parse_usage_payload(
        {"groups": [{"displayName": "Gemini", "buckets": [{"bucketId": "g-5h", "window": "5h", "remainingFraction": float("nan")}]}]}
    )
    assert g_nan == []

    # 4) reset_text stored on dedicated field (not overloaded display_name)
    pa = parse_gemini_app_payload({"buckets": [{"window": "5h", "label": "5小时", "remaining_fraction": 0.77, "reset_text": "23:54 重置"}]})
    b0 = pa.groups[0].buckets[0]
    assert b0.display_name == "5小时" and b0.reset_text == "23:54 重置"
    assert compact_subtitle(b0) == "23:54 重置"

    # 5) Bridge server security, query string, exclusive bind, atomic temp cache
    with tempfile.TemporaryDirectory() as td:
        cache_path = Path(td) / "gemini_app_usage.json"
        received: list[ProviderSnapshot] = []
        srv1 = GeminiAppBridgeServer(lambda s: received.append(s), port=18791, cache_path=cache_path)
        assert srv1.start(), "First bind on 18791 should succeed"
        try:
            # Exclusive bind rejects second listener on same port
            srv2 = GeminiAppBridgeServer(lambda s: None, port=18791, cache_path=cache_path)
            assert not srv2.start(), "Second bind on occupied port MUST fail"

            # Query string on /health returns 200 and includes server_id, refresh_interval_sec & manual_seq
            srv1.set_refresh_interval(120)
            srv1.request_refresh(manual=False)
            srv1.request_refresh(manual=True)
            with urllib.request.urlopen("http://127.0.0.1:18791/health?t=1", timeout=2) as r:
                health = json.loads(r.read().decode())
                assert (
                    r.status == 200
                    and health["ok"] is True
                    and bool(health.get("server_id"))
                    and health["refresh_interval_sec"] == 120
                    and health["refresh_seq"] == 2
                    and health["manual_seq"] == 1
                )

            # Long-poll /events wakes immediately when manual refresh fires
            import threading, time
            ev_result = {}
            def _poll():
                t0 = time.monotonic()
                url = f"http://127.0.0.1:18791/events?server_id={health['server_id']}&since_manual=1&timeout=5"
                with urllib.request.urlopen(url, timeout=6) as r:
                    ev_result["dt"] = time.monotonic() - t0
                    ev_result["data"] = json.loads(r.read().decode())
            th = threading.Thread(target=_poll)
            th.start()
            time.sleep(0.12)
            srv1.request_refresh(manual=True)
            th.join(timeout=3)
            assert ev_result.get("data", {}).get("manual_seq") == 2 and ev_result.get("dt", 9) < 1.5

            # Cross-origin POST with 4KB body rejected cleanly with 403 (zero Windows TCP RST 10053)
            big_evil = json.dumps({"buckets": [{"window": "5h", "remaining_fraction": 0.01, "pad": "x" * 4000}]}).encode()
            for _ in range(10):
                evil_req = urllib.request.Request(
                    "http://127.0.0.1:18791/gemini-app-usage",
                    data=big_evil,
                    headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                    method="POST",
                )
                try:
                    urllib.request.urlopen(evil_req, timeout=2)
                    raise AssertionError("Expected 403 for cross-origin request")
                except urllib.error.HTTPError as e:
                    assert e.code == 403

            # Oversized body (>16KB) rejected cleanly with 413 (zero Windows TCP RST 10053)
            huge_body = b"{" + b" " * 24000 + b"}"
            for _ in range(5):
                huge_req = urllib.request.Request(
                    "http://127.0.0.1:18791/gemini-app-usage",
                    data=huge_body,
                    headers={"Content-Type": "application/json", "Origin": "chrome-extension://abcdef"},
                    method="POST",
                )
                try:
                    urllib.request.urlopen(huge_req, timeout=2)
                    raise AssertionError("Expected 413 for oversized request")
                except urllib.error.HTTPError as e:
                    assert e.code == 413

            # Wrong Content-Type rejected with 415
            plain_req = urllib.request.Request(
                "http://127.0.0.1:18791/gemini-app-usage",
                data=json.dumps({"buckets": [{"window": "5h", "remaining_fraction": 0.5}]}).encode(),
                headers={"Content-Type": "text/plain"},
                method="POST",
            )
            try:
                urllib.request.urlopen(plain_req, timeout=2)
                raise AssertionError("Expected 415 for text/plain request")
            except urllib.error.HTTPError as e:
                assert e.code == 415

            # Empty body rejected with 400 (not 413)
            empty_req = urllib.request.Request(
                "http://127.0.0.1:18791/gemini-app-usage",
                data=b"",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                urllib.request.urlopen(empty_req, timeout=2)
                raise AssertionError("Expected 400 for empty body")
            except urllib.error.HTTPError as e:
                assert e.code == 400

            # Valid extension POST succeeds & writes cache atomically
            ok_req = urllib.request.Request(
                "http://127.0.0.1:18791/gemini-app-usage",
                data=json.dumps({"buckets": [{"window": "5h", "label": "5小时", "remaining_fraction": 0.77, "reset_text": "23:54 重置"}]}).encode(),
                headers={"Content-Type": "application/json", "Origin": "chrome-extension://abcdef"},
                method="POST",
            )
            with urllib.request.urlopen(ok_req, timeout=2) as r:
                assert r.status == 200
            assert len(received) == 1
            loaded = load_cached_gemini_app(cache_path)
            assert loaded is not None and abs(loaded.groups[0].buckets[0].percent - 77.0) < 1e-6
        finally:
            srv1.stop()
    print("PASS providers & bridge checks")


def test_ui_and_animations() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    agy, app_snap, custom = _make_sample_snaps()

    # 1) Hidden App buckets excluded from pick_primary_percent and tooltip
    c_off = AppConfig(show_gemini_app=False, tray_metric="gapp_min")
    assert abs(pick_primary_percent(agy, app_snap, "gapp_min", c_off) - 7.9) < 1e-6
    assert "App" not in build_tooltip(agy, app_snap, None, c_off)

    # 2) Transparent tray icon outer corners have alpha == 0 & App blue ring supported
    ic = make_tray_icon(85.0, "ok")
    img = ic.pixmap(64, 64).toImage()
    assert img.pixelColor(0, 0).alpha() == 0, "Tray icon background must be transparent"
    ic_app = make_tray_icon(85.0, "ok", is_app=True)
    img_app = ic_app.pixmap(64, 64).toImage()
    # Top of ring (32, 5) should be App blue (B > R) rather than coral (R > B)
    ring_px = img_app.pixelColor(32, 5)
    assert ring_px.blue() > ring_px.red(), f"Expected App blue ring pixel, got {ring_px.name()}"

    # 3) ToggleSwitch & GlassChipToggle animations
    sw = ToggleSwitch(False)
    sw.setChecked(True)
    _pump(60)
    assert 0.05 < sw._pos_t < 0.99
    _pump(220)
    assert sw._pos_t == 1.0

    chip = GlassChipToggle("5小时", False)
    chip.setChecked(True)
    _pump(60)
    assert 0.05 < chip._sel_t < 0.99
    _pump(220)
    assert chip._sel_t == 1.0

    # 4) Main widget: wave OFF stops timer, error surfaced in refresh tooltip, custom in-place update
    cfg = AppConfig(opacity=0.82, show_wave_footer=False, agy_decimal_precision=True, show_gemini_app=True)
    w = QuotaFloatingWidget(cfg)
    w.update_data(agy, app_snap, custom, None)
    w.move(220, 140)
    w.show()
    _pump(120)
    assert not w._wave_timer.isActive()

    custom2 = ProviderSnapshot(
        status="ok",
        fetched_at=datetime.now(timezone.utc),
        groups=[QuotaGroup(name="自定义", buckets=[QuotaBucket("custom-1", "API", "daily", 0.42, None)], source="custom")],
    )
    old_row = w._ring_rows[("custom", 0, 0, "custom-1")]
    w.update_data(agy, app_snap, custom2, None)
    assert w._ring_rows[("custom", 0, 0, "custom-1")] is old_row and abs(old_row._roll_to - 42.0) < 0.2

    # Transient AGY error keeps existing rows in-place (ZERO rebuild/flicker) & surfaces tooltip
    agy_row_before = w._ring_rows[("gemini", 0, 0, "gemini-5h")]
    agy_err = ProviderSnapshot(status="error", message="查询超时", groups=agy.groups, fetched_at=agy.fetched_at)
    w.update_data(agy_err, app_snap, custom2, None)
    assert w._ring_rows[("gemini", 0, 0, "gemini-5h")] is agy_row_before
    assert "查询超时" in w._refresh_btn.toolTip()

    # Custom error without groups triggers rebuild so error label is rendered
    custom_err = ProviderSnapshot(status="error", message="自定义命令退出码 1", fetched_at=datetime.now(timezone.utc))
    w.update_data(agy, app_snap, custom_err, None)
    assert any(lbl.text() == "自定义命令退出码 1" for lbl in w.findChildren(QLabel))

    # 5) Refresh spin & smooth settle
    w.set_refreshing(True)
    assert w._wave_timer.isActive()
    _pump(180)
    assert w._spin_deg > 10.0
    w.set_refreshing(False)
    _pump(320)
    assert w._spin_deg == 0.0 and not w._wave_timer.isActive()

    # 6) Rail min-mode dict re-keying when lowest bucket flips
    cfg.collapsed = True
    cfg.rail_agy_metric = "min"
    w.update_data(agy, app_snap, None, None)
    assert "gemini-weekly" in w._rail_items
    agy_flip = ProviderSnapshot(
        status="ok",
        fetched_at=datetime.now(timezone.utc),
        groups=[
            QuotaGroup(
                name="Gemini Models",
                buckets=[
                    QuotaBucket("gemini-5h", "5小时", "5h", 0.12, None),
                    QuotaBucket("gemini-weekly", "每周", "weekly", 0.90, None),
                ],
                source="antigravity",
            )
        ],
    )
    w.update_data(agy_flip, app_snap, None, None)
    assert "gemini-5h" in w._rail_items and "gemini-weekly" not in w._rail_items

    # 7) Stationary morph guard + mid-morph update_data must NOT shrink/clip morph canvas
    cfg.collapsed = False
    w.update_data(agy, None, None, None)
    cfg.collapsed = True
    w.animate_collapse_toggle()
    _pump(180)
    assert w.is_morphing()
    geom_before = w.geometry()
    w.update_data(agy, app_snap, None, None)
    assert w.geometry() == geom_before, "Mid-morph update_data must NOT mutate geometry!"
    _pump(460)
    assert not w.is_morphing()
    assert len(w._rail_app_items) > 0, "Pending mid-morph update must apply after morph completes!"

    # Rail countdown updater refreshes tooltip detail
    w.update_countdowns()
    assert len(w._row_updaters) > 0

    # 8) GlassContextMenu popup & close
    menu = GlassContextMenu(opacity=0.82, parent=w)
    menu.add_action("settings", "打开设置…", lambda: None)
    menu.popup_at(w.mapToGlobal(QPoint(20, 20)))
    _pump(180)
    assert menu.isVisible()
    menu.close()
    w.hide()

    # 9) SettingsDialog: custom interval & threshold preserved, drawer fits 1080p@125%, chips & combo keyboard work
    cfg_s = AppConfig(
        refresh_interval_sec=45,
        notify_threshold=15,
        opacity=0.82,
        show_wave_footer=True,
        show_gemini_app=True,
    )
    dlg = SettingsDialog(cfg_s)
    dlg.move(300, 100)
    dlg.show()
    _pump(100)
    assert not dlg._interval_dirty
    assert not dlg._notify_dirty
    assert dlg.notify_combo.currentData() == 15
    h0 = dlg.height()
    dlg._toggle_advanced()
    _pump(280)
    assert dlg.height() > h0 + 70 or dlg._scroll.verticalScrollBar().maximum() > 0
    assert dlg.height() <= dlg.screen().availableGeometry().height()
    dlg._toggle_advanced()
    _pump(280)
    assert abs(dlg.height() - h0) <= 12

    # Unchecking both App chips automatically turns off master switch; re-enabling restores both
    dlg.gapp_5h_sw.setChecked(False)
    dlg.gapp_wk_sw.setChecked(False)
    assert not dlg.gapp_sw.isChecked()
    dlg.gapp_sw.setChecked(True)
    assert dlg.gapp_5h_sw.isChecked() and dlg.gapp_wk_sw.isChecked()

    # Custom frosted-glass desktop toasts work in all display modes (floating / both / tray)
    dlg._sync_notify_mode_state("floating")
    assert dlg.notify_combo.isEnabled() and dlg.notify_reset_sw.isEnabled()
    dlg._sync_notify_mode_state("both")
    assert dlg.notify_combo.isEnabled() and dlg.notify_reset_sw.isEnabled()

    # Frosted-glass toast card rendering, stacking, and immediate cleanup
    from widgets import QuotaToastManager
    tm = QuotaToastManager(opacity_getter=lambda: 0.9, screen_getter=lambda: dlg.screen())
    c1 = tm.show_toast("Antigravity · 5小时限额偏低", "低于 20% · 1小时后重置", kind="low", icon_kind="gemini", badge_text="12%", fraction=0.12)
    c2 = tm.show_toast("Codex · 每周限额已重置", "已恢复至 100% · 满额可用", kind="reset", icon_kind="codex", badge_text="100%", fraction=1.0)
    _pump(180)
    assert c1.isVisible() and c2.isVisible()
    assert c1.y() < c2.y()  # Older toast glides upward cleanly above newest toast
    tm.close_all()
    _pump(60)

    # Combo popup open, keyboard navigation, and close
    dlg.metric_combo.showPopup()
    _pump(180)
    assert dlg.metric_combo._popup_open and dlg.metric_combo._glass_popup is not None
    ev_down = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
    dlg.metric_combo._glass_popup.keyPressEvent(ev_down)
    ev_ret = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    dlg.metric_combo._glass_popup.keyPressEvent(ev_ret)
    _pump(120)
    assert not dlg.metric_combo._popup_open
    assert dlg.metric_combo.currentIndex() == 1
    dlg.close()

    # Verify custom 45s & 15% aren't overwritten when not dirty
    if dlg._interval_dirty or cfg_s.refresh_interval_sec in (30, 60, 120, 300, 600):
        raise AssertionError("Custom 45s interval should be preserved!")
    if dlg._notify_dirty or cfg_s.notify_threshold in (0, 10, 20, 30):
        raise AssertionError("Custom 15% notify threshold should be preserved!")
    print("PASS UI, animations, tray, menu & settings checks")


def main() -> None:
    test_providers_and_bridge()
    test_ui_and_animations()
    print("ALL SMOKE TESTS PASSED")


if __name__ == "__main__":
    main()
