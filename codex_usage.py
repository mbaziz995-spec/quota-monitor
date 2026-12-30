"""Read the Codex CLI's ChatGPT rate limits over its local stdio protocol."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from providers import ProviderSnapshot, QuotaBucket, QuotaGroup, detect_codex_path


def parse_codex_limits(result: dict) -> ProviderSnapshot:
    """Use only the Codex pool. Other metered features have separate allowances."""
    by_id = result.get("rateLimitsByLimitId")
    limits = by_id.get("codex") if isinstance(by_id, dict) else None
    if not isinstance(limits, dict):
        limits = result.get("rateLimits")
    if not isinstance(limits, dict) or limits.get("limitId") not in (None, "codex"):
        return ProviderSnapshot("error", "未返回 Codex 额度，请检查登录方式。")

    now = datetime.now(timezone.utc)
    buckets = []
    for key, fallback in (("primary", "主要"), ("secondary", "次要")):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        used = window.get("usedPercent")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            continue
        minutes = window.get("windowDurationMins")
        if type(minutes) is float and math.isfinite(minutes) and minutes.is_integer():
            minutes = int(minutes)
        if type(minutes) is not int or minutes <= 0:
            period, label = key, fallback
        elif minutes == 10080:
            period, label = "weekly", "每周"
        elif minutes == 1440:
            period, label = "daily", "每日"
        elif minutes % 60 == 0:
            period, label = f"{minutes // 60}h", f"{minutes // 60}小时"
        else:
            period, label = f"{minutes}m", f"{minutes}分钟"
        ts = window.get("resetsAt")
        reset = None
        if type(ts) in (int, float) and 0 < ts < 253402300800:
            try:
                reset = datetime.fromtimestamp(ts, timezone.utc)
            except (ValueError, OverflowError, OSError):
                pass
        buckets.append(QuotaBucket(
            f"codex-{key}", label, period, (100 - used) / 100, reset,
            reset_text="" if reset else "重置时间未知",
        ))
    if not buckets:
        return ProviderSnapshot("error", "当前账号未返回可用的额度窗口。")
    buckets.sort(key=lambda b: {"5h": 0, "weekly": 2}.get(b.window, 1))
    group = QuotaGroup("Codex", source="codex", buckets=buckets)
    return ProviderSnapshot("ok", groups=[group], fetched_at=now)


def _rpc_error(error) -> ProviderSnapshot:
    # Avoid forwarding raw CLI messages, which may include account information.
    msg = str(error.get("message", "") if isinstance(error, dict) else error).lower()
    code = error.get("code") if isinstance(error, dict) else None
    # A network error often includes a chatgpt.com URL. A hostname is not an auth failure.
    if code == 429 or "too many requests" in msg or re.search(r"\b429\b", msg):
        return ProviderSnapshot("rate_limited", "查询过于频繁，稍后自动刷新。")
    if code == 401 or re.search(r"\b401\b|\bunauthori[sz]ed\b|\bunauthenticated\b", msg) or any(
        word in msg for word in (
            "not logged in", "not signed in", "login required", "please sign in", "please log in",
            "requires chatgpt auth", "requires chatgpt login", "only available for chatgpt",
            "api key mode", "api key authentication", "authentication required",
        )
    ):
        return ProviderSnapshot("not_signed_in", "请检查 Codex 的 ChatGPT 登录状态。")
    if code == -32601 or "method not found" in msg:
        return ProviderSnapshot("unsupported", "当前 Codex 版本不支持额度查询，请更新。")
    return ProviderSnapshot("error", "Codex 额度查询失败，请检查登录或网络。")


class CodexQuery(QObject):
    """One nonblocking request at a time, independent of the AGY worker."""

    completed = Signal(object)

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self.proc = QProcess(self)
        self.proc.setStandardErrorFile(QProcess.nullDevice())
        self.proc.started.connect(self._initialize)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.errorOccurred.connect(self._error)
        self.proc.finished.connect(self._finished)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)
        self.active = False
        self._reply: Optional[ProviderSnapshot] = None
        self._initialized = False
        self._is_batch = False

    def start(self, path: str = "") -> None:
        if self.active:
            return
        exe = detect_codex_path(path)
        if not exe:
            self.completed.emit(ProviderSnapshot("not_installed", "未找到 Codex，请在高级设置中指定 CLI 路径。"))
            return
        self.active = True
        self._reply = None
        self._initialized = False
        self._is_batch = os.name == "nt" and exe.lower().endswith((".cmd", ".bat"))
        self.timer.start(15000)
        self.proc.start(exe, ["app-server"])

    def _send(self, msg: dict) -> None:
        self.proc.write((json.dumps(msg) + "\n").encode("utf-8"))

    def _initialize(self) -> None:
        self._send({"method": "initialize", "id": 1, "params": {
            "clientInfo": {"name": "quota_monitor", "title": "Quota Monitor", "version": "1.0"}
        }})

    def _process_line(self, line: bytes) -> None:
        if not self.active or self._reply is not None or not line.strip():
            return
        try:
            msg = json.loads(line)
        except (ValueError, UnicodeError):
            return
        if not isinstance(msg, dict) or msg.get("id") != (2 if self._initialized else 1):
            return
        if "error" in msg:
            self._reply = _rpc_error(msg["error"])
        elif not isinstance(msg.get("result"), dict):
            return
        elif not self._initialized:
            self._initialized = True
            self._send({"method": "initialized", "params": {}})
            self._send({"method": "account/rateLimits/read", "id": 2})
            return
        else:
            self._reply = parse_codex_limits(msg["result"])
        self.proc.closeWriteChannel()
        self.timer.start(1000)  # Give the CLI time to exit after EOF.

    def _read(self) -> None:
        while self.proc.canReadLine():
            self._process_line(bytes(self.proc.readLine()))

    def _kill_process(self) -> None:
        if self.proc.state() == QProcess.ProcessState.NotRunning:
            return
        pid = self.proc.processId()
        if self._is_batch and pid > 0 and os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=0x08000000,
                    timeout=3,
                )
            except Exception:
                pass
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()

    def _error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._finished()

    def _finished(self) -> None:
        if not self.active:
            return
        self._read()
        # Drain any trailing JSON-RPC message that ended at EOF without a trailing newline.
        tail = bytes(self.proc.readAllStandardOutput())
        if tail:
            for line in tail.splitlines():
                self._process_line(line)
        self.active = False
        self.timer.stop()
        self.completed.emit(self._reply or ProviderSnapshot("error", "无法读取 Codex，请检查 CLI 路径和版本。"))

    def _timeout(self) -> None:
        if self.active:
            self._reply = self._reply or ProviderSnapshot("error", "Codex 查询超时，请稍后重试。")
            self._kill_process()

    def stop(self) -> None:
        self.active = False
        self.timer.stop()
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self._kill_process()
            self.proc.waitForFinished(1000)
