// Parses ONLY visible text and progress bars rendered on the user's open gemini.google.com/usage page.
// Does NOT read cookies, call private APIs, or send data anywhere outside 127.0.0.1:18765.

function extractVisibleUsage() {
  const buckets = [];
  const byWindow = new Set();

  function cleanResetText(raw) {
    if (!raw) return "";
    let s = raw.replace(/\s*(?:已使用|已用|剩余|used|remaining|\d{1,3}(?:\.\d+)?\s*%).*$/i, "");
    s = s.trim().replace(/[·|,.;:：-]+$/g, "").trim();
    const m = s.match(/^(?:重置时间|重置于|刷新时间|刷新于|resets?(?:\s+at|\s+in)?|refreshes?(?:\s+at|\s+in)?)\s*[:：]?\s*(.+)$/i);
    if (m && m[1]) {
      return `${m[1].trim()} 重置`.slice(0, 36);
    }
    return s.slice(0, 36);
  }

  const RE_5H = /(?:5[\s-]*(?:hour|hr|h)|five[\s-]*hour|5\s*小时|五\s*小时|当前\s*(?:用量|限额|窗口|会话)|current\s*(?:usage|session|window|limit))/i;
  const RE_WEEKLY = /(?:weekly|week|7[\s-]*day|每\s*周|周\s*限|7\s*天)/i;
  const RE_DAILY = /(?:daily|24\s*h|每\s*日|今日)/i;

  function findCardText(el) {
    let cur = el;
    let best = "";
    for (let i = 0; i < 6 && cur && cur.parentElement; i++) {
      cur = cur.parentElement;
      const txt = (cur.innerText || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length > 260) break;
      // NEVER climb into a shared parent holding BOTH 5h ("当前用量") AND weekly ("每周限额")!
      if (RE_5H.test(txt) && RE_WEEKLY.test(txt)) break;
      best = txt;
      if (/\d{1,3}(?:\.\d+)?\s*%/.test(txt) && (RE_5H.test(txt) || RE_WEEKLY.test(txt) || RE_DAILY.test(txt))) {
        return txt;
      }
    }
    return best;
  }

  function detectWindow(text) {
    if (RE_5H.test(text) && !RE_WEEKLY.test(text)) return { win: "5h", label: "5小时" };
    if (RE_WEEKLY.test(text) && !RE_5H.test(text)) return { win: "weekly", label: "每周" };
    if (RE_DAILY.test(text)) return { win: "daily", label: "每日" };
    return null;
  }

  function extractResetText(text) {
    const m = text.match(/(?:resets?|refresh(?:es)?|重置时间|重置于|重置|刷新时间|刷新)\s*[:：]?\s*[^。.·|]{0,32}/i);
    return m ? cleanResetText(m[0]) : "";
  }

  function addBucket(win, label, remainingPct, resetText) {
    if (!win || byWindow.has(win)) return;
    byWindow.add(win);
    buckets.push({
      window: win,
      label,
      remaining_fraction: Math.max(0, Math.min(100, remainingPct)) / 100,
      reset_text: cleanResetText(resetText),
    });
  }

  // Pass 1: Standard ARIA / native progress bars (strictly scoped to one card)
  const bars = Array.from(document.querySelectorAll('[role="progressbar"], progress, [aria-valuenow]'));
  bars.forEach((bar) => {
    const rawNow = bar.getAttribute("aria-valuenow") ?? bar.getAttribute("value");
    const rawMax = bar.getAttribute("aria-valuemax") ?? bar.getAttribute("max") ?? "100";
    if (rawNow === null) return;
    const now = parseFloat(rawNow);
    const max = parseFloat(rawMax) || 100;
    if (!Number.isFinite(now) || max <= 0) return;

    const ctx = findCardText(bar);
    if (!ctx) return;
    const detected = detectWindow(ctx);
    if (!detected) return;
    const pctRaw = Math.max(0, Math.min(100, (now / max) * 100));
    const isUsed = /(?:已使用|已用|used)/i.test(ctx) && !/(?:剩余|remaining|left)/i.test(ctx);
    const remainingPct = isUsed ? 100 - pctRaw : pctRaw;
    addBucket(detected.win, detected.label, remainingPct, extractResetText(ctx));
  });

  // Pass 2: Always scan visible lines for ANY missing window (catches Gemini's "当前用量" card!)
  const bodyText = (document.body?.innerText || "").slice(0, 6000);
  const lines = bodyText.split(/\n+/).map((s) => s.trim()).filter(Boolean);
  for (let i = 0; i < lines.length; i++) {
    const header = lines[i];
    // Skip page title / settings headers that aren't quota cards
    if (/^(?:用量限额|用量设置|额外用量)$/.test(header)) continue;
    const is5hLine = RE_5H.test(header);
    const isWeeklyLine = RE_WEEKLY.test(header);
    if (!is5hLine && !isWeeklyLine) continue;
    if (is5hLine && isWeeklyLine) continue;

    const targetWin = is5hLine ? "5h" : "weekly";
    if (byWindow.has(targetWin)) continue;

    const chunkLines = [header];
    for (let j = i + 1; j < Math.min(lines.length, i + 5); j++) {
      const next = lines[j];
      // Stop before the next card or promo banner
      if (RE_5H.test(next) || RE_WEEKLY.test(next) || /^(?:用量设置|额外用量|使用\s*AI\s*Ultra)/i.test(next)) {
        break;
      }
      chunkLines.push(next);
    }
    const chunk = chunkLines.join(" ");
    const pm = chunk.match(/(\d{1,3}(?:\.\d+)?)\s*%/);
    if (!pm) continue;
    const num = Math.max(0, Math.min(100, parseFloat(pm[1])));
    const isUsed = /(?:已使用|已用|used)/i.test(chunk) && !/(?:剩余|remaining|left)/i.test(chunk);
    const remainingPct = isUsed ? 100 - num : num;
    addBucket(targetWin, is5hLine ? "5小时" : "每周", remainingPct, extractResetText(chunk));
  }

  const order = { "5h": 0, daily: 1, weekly: 2 };
  buckets.sort((a, b) => (order[a.window] ?? 5) - (order[b.window] ?? 5));

  return { updated_at: new Date().toISOString(), buckets };
}

function isUsagePage() {
  return /\/usage(\/|$|\?)/i.test(location.pathname + location.search);
}

function pushNow() {
  if (!isUsagePage()) return false;
  const payload = extractVisibleUsage();
  if (payload.buckets.length > 0) {
    chrome.runtime.sendMessage({ type: "PUSH_USAGE", payload }, () => {});
    return true;
  }
  return false;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { extractVisibleUsage };
} else {
  let lastRefreshSeq = -1;
  let lastUrl = location.href;
  let pushedForPage = false;
  let retryTimer1 = null;
  let retryTimer2 = null;

  function scheduleInitialPush() {
    clearTimeout(retryTimer1);
    clearTimeout(retryTimer2);
    pushedForPage = false;
    if (!isUsagePage()) return;
    retryTimer1 = setTimeout(() => {
      if (pushNow()) pushedForPage = true;
    }, 2500);
    // One-shot retry ONLY if initial push did not find buckets yet (slow SPA render)
    retryTimer2 = setTimeout(() => {
      if (!pushedForPage && pushNow()) pushedForPage = true;
    }, 6000);
  }

  function checkRouteChange() {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      scheduleInitialPush();
    }
  }

  scheduleInitialPush();
  window.addEventListener("popstate", checkRouteChange);
  setInterval(pushNow, 60000);
  // Check SPA navigation + desktop widget Refresh button (lightweight loopback ping every 3s on /usage)
  setInterval(() => {
    checkRouteChange();
    if (!isUsagePage()) return;
    chrome.runtime.sendMessage({ type: "CHECK_REFRESH" }, (res) => {
      if (chrome.runtime.lastError || !res || !res.ok) return;
      const seq = Number(res.data?.refresh_seq ?? 0);
      if (lastRefreshSeq === -1) {
        lastRefreshSeq = seq;
      } else if (seq !== lastRefreshSeq) {
        lastRefreshSeq = seq;
        if (pushNow()) pushedForPage = true;
      }
    });
  }, 3000);

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "MANUAL_SYNC") {
      if (!isUsagePage()) {
        sendResponse({ notUsagePage: true, payload: { buckets: [] } });
        return true;
      }
      const payload = extractVisibleUsage();
      if (payload.buckets.length === 0) {
        sendResponse({ payload, resp: null });
        return true;
      }
      chrome.runtime.sendMessage({ type: "PUSH_USAGE", payload }, (resp) => {
        if (resp && resp.ok) pushedForPage = true;
        sendResponse({ payload, resp });
      });
      return true;
    }
  });
}
