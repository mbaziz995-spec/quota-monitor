from __future__ import annotations

import argparse
import json
import sys

from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from config import VALID_MODES, load_config, save_config
from ui import QuotaMonitorController
from widgets import make_ui_font

INSTANCE_KEY = "QuotaMonitor_Antigravity_SingleInstance_v1"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Antigravity / Gemini 桌面额度监控")
    p.add_argument("--mode", choices=VALID_MODES, help="覆盖显示模式: both / floating / tray")
    p.add_argument("--interval", type=int, help="覆盖刷新间隔（秒）")
    return p.parse_args()


def _notify_existing_instance(args: argparse.Namespace) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(200):
        payload = {"action": "SHOW"}
        if args.mode:
            payload["mode"] = args.mode
        if args.interval is not None:
            payload["interval"] = max(15, args.interval)
        sock.write(json.dumps(payload).encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(200)
        sock.disconnectFromServer()
        return True
    return False


def main() -> int:
    args = parse_args()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("AI 额度监控")
    app.setFont(make_ui_font(12))
    app.setStyleSheet(
        """
        QToolTip {
            background-color: #1E2229;
            color: #F8FAFC;
            border: 1px solid rgba(255, 255, 255, 0.12);
            border-radius: 7px;
            padding: 5px 9px;
            font-family: "Google Sans", "Source Han Sans SC", "Noto Sans SC", "Segoe UI", "Microsoft YaHei UI";
            font-size: 12px;
            font-weight: 400;
        }
        """
    )

    if _notify_existing_instance(args):
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer()
    server.listen(INSTANCE_KEY)

    cfg = load_config()
    changed = False
    if args.mode:
        cfg.display_mode = args.mode
        changed = True
    if args.interval is not None:
        cfg.refresh_interval_sec = max(15, args.interval)
        changed = True
    if changed:
        save_config(cfg)

    controller = QuotaMonitorController(cfg)

    def _on_new_conn() -> None:
        conn = server.nextPendingConnection()
        raw = b""
        if conn:
            conn.waitForReadyRead(150)
            raw = bytes(conn.readAll())
            conn.close()
        msg = {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
            if isinstance(parsed, dict):
                msg = parsed
        except Exception:
            msg = {}
        mode = msg.get("mode")
        interval = msg.get("interval")
        changed_live = False
        if isinstance(interval, int):
            controller.cfg.refresh_interval_sec = max(15, interval)
            controller._restart_timer()
            changed_live = True
        if mode in VALID_MODES:
            controller.cfg.display_mode = mode
            controller.apply_display_mode(mode)
            changed_live = True
        if changed_live:
            save_config(controller.cfg)
        if mode != "tray":
            controller.widget.animate_show()

    server.newConnection.connect(_on_new_conn)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
