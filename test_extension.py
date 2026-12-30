"""Run the unmodified content script on local HTML using PySide6's Chromium engine."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication

SCRIPT = (Path(__file__).parent / "gemini-bridge-ext" / "content.js").read_text(encoding="utf-8")
FIXTURES = [
    ("<div>当前用量<br>已用 23%<progress value='23' max='100'></progress><br>剩余时间 3 小时</div>", {"5h": 77}),
    ("<div>Current session<br>23% used<br>3 hours left</div>", {"5h": 77}),
    ("<div>当前用量 已使用 23%<progress value='0.23'></progress></div>", {"5h": 77}),
    ("<div style='display:none'>每周限额 剩余 44%<progress value='44' max='100'></progress></div>"
     "<div>每周限额 剩余 81%<progress value='81' max='100'></progress></div>", {"weekly": 81}),
    ("<div>当前用量 已使用 23%<progress value='23' max='100'></progress></div>"
     "<div>每周限额 剩余 81%<progress value='81' max='100'></progress></div>", {"5h": 77, "weekly": 81}),
    ("<div>每周限额<br>已用 9%<br>重置时间：1月4日 23:00</div>", {"weekly": 91}),
    ("<div>5-hour limit<br>0% remaining</div><div>Weekly limit<br>100% left</div>", {"5h": 0, "weekly": 100}),
    ("<div>当前用量 已用 23%<progress value='0.6'></progress></div>", {}),
    ("<div>Weekly limit 23% used. Resets in 5 hours</div>", {"weekly": 77}),
    ("<div>每周限额 已用 23%，5 小时后重置</div>", {"weekly": 77}),
    ("<div>当前用量<br>已使用 23%<br>3小时26分后重置</div><div>每周限额<br>已使用 5%<br>2天4小时后重置</div>", {"5h": 77, "weekly": 95}),
]


class ExtensionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.profile = QWebEngineProfile()
        cls.page = QWebEnginePage(cls.profile)
        loop = QEventLoop()
        cls.page.loadFinished.connect(loop.quit)
        cls.page.setHtml("<!doctype html><body></body>")
        QTimer.singleShot(10000, loop.quit)
        loop.exec()

    @classmethod
    def tearDownClass(cls):
        del cls.page
        del cls.profile

    def run_js(self, code):
        loop = QEventLoop()
        output = []

        def done(result):
            output.append(result)
            loop.quit()

        self.page.runJavaScript(code, done)
        QTimer.singleShot(10000, loop.quit)
        loop.exec()
        self.assertTrue(output and output[0], "No result from content script")
        return json.loads(output[0])

    def test_visible_percentages(self):
        html = json.dumps([case for case, _ in FIXTURES])
        result = self.run_js("(()=>{const module={exports:{}};\n" + SCRIPT + "\n"
                             "return JSON.stringify(" + html + """.map(html=>{
            document.body.innerHTML=html;
            return Object.fromEntries(extractVisibleUsage().buckets.map(
                b=>[b.window,Math.round(b.remaining_fraction*10000)/100]));
        }));})()""")
        self.assertEqual(len(result), len(FIXTURES))
        for (case, expected), actual in zip(FIXTURES, result):
            with self.subTest(case=case):
                self.assertEqual(actual, expected)

    def test_compound_chinese_reset_text(self):
        result = self.run_js("(()=>{const module={exports:{}};\n" + SCRIPT + """
            document.body.innerHTML='<div>当前用量<br>已使用 23%<br>3小时26分后重置</div><div>每周限额<br>已使用 5%<br>2天4小时后重置</div>';
            return JSON.stringify(Object.fromEntries(extractVisibleUsage().buckets.map(b=>[b.window,b.reset_text])));
        })()""")
        self.assertEqual(result, {"5h": "3小时26分后重置", "weekly": "2天4小时后重置"})

    def test_routes_and_retry(self):
        result = self.run_js("""(()=>{
            const location = new URL('https://gemini.google.com/u/0/usage');
            const timers={}, messages=[];
            const setTimeout=(fn,ms)=>{timers[ms]=fn}, clearTimeout=()=>{}, setInterval=()=>{};
            const window={addEventListener(){}};
            const chrome={runtime:{onMessage:{addListener(){}},sendMessage(msg,cb){
                messages.push(msg.type); cb({ok:false});
            }}};
            document.body.innerHTML='<div>当前用量 剩余 55%</div>';
        """ + SCRIPT + """
            timers[2500]();
            timers[6000]();
            location.pathname='/app';
            location.search='?next=/usage';
            return JSON.stringify([messages,isUsagePage()]);
        })()""")
        self.assertEqual(result, [["PUSH_USAGE", "PUSH_USAGE"], False])

    def test_auto_sync_mutation_observer_and_timeout(self):
        result = self.run_js("""(()=>{
            const location = new URL('https://gemini.google.com/usage#qm_auto_sync=1');
            const timers={}, messages=[];
            let obsCb = null;
            class MutationObserver {
                constructor(cb){ obsCb = cb; }
                observe(){}
                disconnect(){}
            }
            const setTimeout=(fn,ms)=>{timers[ms]=fn; return ms;}, clearTimeout=()=>{}, setInterval=()=>{};
            const window={addEventListener(){}};
            const chrome={runtime:{onMessage:{addListener(){}},sendMessage(msg,cb){
                messages.push([msg.type, Boolean(msg.autoSync), Boolean(msg.closeOnSync), msg.payload?.buckets?.length ?? 0]);
                cb({ok:true});
            }}};
            document.body.innerHTML='<div>加载中…</div>';
        """ + SCRIPT + """
            document.body.innerHTML='<div>当前用量<br>已使用 20%</div><div>每周限额<br>已使用 5%</div>';
            obsCb();
            timers[300]();
            return JSON.stringify(messages);
        })()""")
        self.assertEqual(result, [["PUSH_USAGE", True, True, 2]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
