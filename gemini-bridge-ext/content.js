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

  function periodText(text) {
    // Durations in a reset label do not describe the quota window.
    return text
      .replace(/(?:resets?|refresh(?:es)?)\s+in\s+(?:(?:\d+|five)\s*(?:weeks?|days?|hours?|hrs?|h|minutes?|mins?|m)\s*)+/gi, "")
      .replace(/(?:(?:\d+|五)\s*(?:周|天|小时|分钟|分)\s*)+后\s*(?:重置|刷新)/g, "")
      .replace(/(?:剩余时间|距离重置)\s*[:：]?\s*(?:\d+\s*(?:周|天|小时|分钟|分)\s*)+/g, "");
  }

  function visible(el) {
    if (el.getAttribute("aria-hidden") === "true") return false;
    if (el.closest?.('[hidden],[aria-hidden="true"]')) return false;
    if (el.getClientRects && !el.getClientRects().length) return false;
    if (typeof getComputedStyle !== "undefined") {
      if (getComputedStyle(el).visibility !== "visible") return false;
      for (let node = el; node; node = node.parentElement) {
        if (getComputedStyle(node).opacity === "0") return false;
      }
    }
    return true;
  }

  // Associate direction with the percentage, not with the time left in a window.
  function readPercent(text, barPct = null) {
    const match = /(\d{1,3}(?:\.\d+)?)\s*%/.exec(text);
    if (!match) {
      if (barPct === null) return null;
      return /已使用|已用|\bused\b/i.test(text) ? 100 - barPct : barPct;
    }
    const value = Number(match[1]);
    if (value > 100) return null;
    const before = text.slice(0, match.index).replace(/[\s:：]+$/, "");
    const after = text.slice(match.index + match[0].length).trimStart();
    const used = /(?:已使用|已用|\bused)$/i.test(before) || /^(?:已使用|已用|used\b)/i.test(after);
    const remaining = /(?:剩余|\bremaining|\bleft)$/i.test(before) ||
      /^(?:剩余(?!\s*时间)|(?:remaining|left)\b(?!\s+time))/i.test(after);
    if (used && remaining) return null;
    const result = used ? 100 - value : value;
    // A progress bar can show either the consumed or the remaining part.
    if (barPct !== null && Math.min(Math.abs(barPct - value), Math.abs(barPct + value - 100)) > 1) {
      return null;
    }
    return result;
  }

  function findCardText(el) {
    let cur = el;
    let best = "";
    for (let i = 0; i < 6 && cur && cur.parentElement; i++) {
      cur = cur.parentElement;
      const txt = (cur.innerText || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length > 260) break;
      // NEVER climb into a shared parent holding BOTH 5h ("当前用量") AND weekly ("每周限额")!
      const period = periodText(txt);
      if (RE_5H.test(period) && RE_WEEKLY.test(period)) break;
      best = txt;
      if (/\d{1,3}(?:\.\d+)?\s*%/.test(txt) && detectWindow(period)) {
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
    const relative = text.match(/(?:(?:\d+|五)\s*(?:周|天|小时|分钟|分)\s*)+后\s*(?:重置|刷新)/);
    if (relative) return relative[0].replace(/\s+/g, "").slice(0, 36);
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
    if (!visible(bar)) return;
    const native = bar.tagName === "PROGRESS";
    const rawNow = bar.getAttribute("aria-valuenow") ?? bar.getAttribute("value");
    const rawMax = bar.getAttribute("aria-valuemax") ?? bar.getAttribute("max") ?? (native ? "1" : "100");
    if (rawNow === null) return;
    const now = native ? (bar.value ?? parseFloat(rawNow)) : parseFloat(rawNow);
    const max = native ? (bar.max ?? parseFloat(rawMax)) : parseFloat(rawMax);
    if (!Number.isFinite(now) || !Number.isFinite(max) || max <= 0) return;

    const ctx = findCardText(bar);
    if (!ctx) return;
    const detected = detectWindow(periodText(ctx));
    if (!detected) return;
    const pctRaw = Math.max(0, Math.min(100, (now / max) * 100));
    const remainingPct = readPercent(ctx, pctRaw);
    if (remainingPct === null) {
      byWindow.add(detected.win); // Avoid silently accepting conflicting text in pass 2.
      return;
    }
    addBucket(detected.win, detected.label, remainingPct, extractResetText(ctx));
  });

  // Pass 2: Always scan visible lines for ANY missing window (catches Gemini's "当前用量" card!)
  const bodyText = (document.body?.innerText || "").slice(0, 6000);
  const lines = bodyText.split(/\n+/).map((s) => s.trim()).filter(Boolean);
  for (let i = 0; i < lines.length; i++) {
    const header = lines[i];
    // Skip page title / settings headers that aren't quota cards
    if (/^(?:用量限额|用量设置|额外用量)$/.test(header)) continue;
    const period = periodText(header);
    const is5hLine = RE_5H.test(period);
    const isWeeklyLine = RE_WEEKLY.test(period);
    if (!is5hLine && !isWeeklyLine) continue;
    if (is5hLine && isWeeklyLine) continue;

    const targetWin = is5hLine ? "5h" : "weekly";
    if (byWindow.has(targetWin)) continue;

    const chunkLines = [header];
    for (let j = i + 1; j < Math.min(lines.length, i + 5); j++) {
      const next = lines[j];
      // Stop before the next card or promo banner
      const nextPeriod = periodText(next);
      if (RE_5H.test(nextPeriod) || RE_WEEKLY.test(nextPeriod) || /^(?:用量设置|额外用量|使用\s*AI\s*Ultra)/i.test(next)) {
        break;
      }
      chunkLines.push(next);
    }
    const chunk = chunkLines.join(" ");
    const remainingPct = readPercent(chunk);
    if (remainingPct === null) continue;
    addBucket(targetWin, is5hLine ? "5小时" : "每周", remainingPct, extractResetText(chunk));
  }

  const order = { "5h": 0, daily: 1, weekly: 2 };
  buckets.sort((a, b) => (order[a.window] ?? 5) - (order[b.window] ?? 5));

  return { updated_at: new Date().toISOString(), buckets };
}

function isUsagePage() {
  return /^\/(?:u\/\d+\/)?usage\/?$/i.test(location.pathname);
}

function hasAutoSyncMarker() {
  return /[?#&]qm_auto_sync=1(?:&|$)/i.test(location.href);
}

function hasCloseOnSyncMarker() {
  return /[?#&]qm_close_on_sync=1(?:&|$)/i.test(location.href);
}

let pageAutoSync = isUsagePage() && hasAutoSyncMarker();
let pageCloseOnSync = isUsagePage() && hasCloseOnSyncMarker();

function pushNow(onSuccess) {
  if (!isUsagePage()) return false;
  const payload = extractVisibleUsage();
  if (payload.buckets.length > 0) {
    const url = location.href;
    const autoSync = pageAutoSync || hasAutoSyncMarker();
    const closeOnSync = autoSync || pageCloseOnSync || hasCloseOnSyncMarker();
    chrome.runtime.sendMessage({ type: "PUSH_USAGE", payload, autoSync, closeOnSync }, (res) => {
      if (!chrome.runtime.lastError && res?.ok && location.href === url) onSuccess?.();
    });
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
  let lastPushAt = 0;
  let syncIntervalMs = 60000;
  let retryTimers = [];
  let mutationDebounce = null;
  let domObserver = null;
  let autoCloseTimer = null;

  function clearRetryTimers() {
    for (const id of retryTimers) clearTimeout(id);
    retryTimers = [];
    if (mutationDebounce) {
      clearTimeout(mutationDebounce);
      mutationDebounce = null;
    }
    if (domObserver) {
      domObserver.disconnect();
      domObserver = null;
    }
    if (autoCloseTimer) {
      clearTimeout(autoCloseTimer);
      autoCloseTimer = null;
    }
  }

  function markPushed() {
    pushedForPage = true;
    lastPushAt = Date.now();
    if (domObserver) {
      domObserver.disconnect();
      domObserver = null;
    }
    if (autoCloseTimer) {
      clearTimeout(autoCloseTimer);
      autoCloseTimer = null;
    }
  }

  function scheduleInitialPush() {
    clearRetryTimers();
    pushedForPage = false;
    if (!isUsagePage()) return;
    const isAuto = pageAutoSync || hasAutoSyncMarker();
    // Observe SPA DOM rendering so slow cold starts push the instant quota cards appear.
    if (typeof MutationObserver !== "undefined" && document.body) {
      domObserver = new MutationObserver(() => {
        if (pushedForPage || !isUsagePage()) return;
        if (mutationDebounce) return;
        mutationDebounce = setTimeout(() => {
          mutationDebounce = null;
          if (!pushedForPage) pushNow(markPushed);
        }, 300);
      });
      domObserver.observe(document.body, { childList: true, subtree: true, characterData: true });
    }
    // Keep 2500ms and 6000ms checkpoints plus extended cold-start retries up to 16s.
    const delays = isAuto ? [800, 2500, 6000, 10000, 15000] : [2500, 6000, 11000, 16000];
    for (const ms of delays) {
      retryTimers.push(
        setTimeout(() => {
          if (!pushedForPage) pushNow(markPushed);
        }, ms)
      );
    }
    if (isAuto) {
      autoCloseTimer = setTimeout(() => {
        if (!pushedForPage) {
          chrome.runtime.sendMessage({ type: "CLOSE_SELF_TAB" }, () => {});
        }
      }, 21000);
    }
  }

  function checkRouteChange() {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      if (!isUsagePage()) {
        // Clear one-shot sync markers once the tab leaves /usage so future manual visits aren't auto-closed.
        pageAutoSync = false;
        pageCloseOnSync = false;
      } else {
        pageAutoSync = hasAutoSyncMarker();
        pageCloseOnSync = hasCloseOnSyncMarker();
      }
      scheduleInitialPush();
    }
  }

  function syncOnFocus() {
    checkRouteChange();
    if (!isUsagePage()) return;
    if (document.visibilityState === "visible" && Date.now() - lastPushAt >= 10000) {
      pushNow(markPushed);
    }
  }

  function pollRefreshStatus() {
    chrome.runtime.sendMessage({ type: "CHECK_REFRESH" }, (res) => {
      if (chrome.runtime.lastError || !res || !res.ok) return;
      if (!isUsagePage() || res.data?.enabled === false) return;
      const cfgSec = Number(res.data?.refresh_interval_sec);
      if (Number.isFinite(cfgSec) && cfgSec >= 15) {
        syncIntervalMs = cfgSec * 1000;
      }
      const seq = Number(res.data?.refresh_seq ?? 0);
      if (lastRefreshSeq === -1) {
        lastRefreshSeq = seq;
      } else if (seq !== lastRefreshSeq) {
        lastRefreshSeq = seq;
        pushNow(markPushed);
        return;
      }
      if (Date.now() - lastPushAt >= syncIntervalMs) {
        pushNow(markPushed);
      }
    });
  }

  scheduleInitialPush();
  window.addEventListener("popstate", checkRouteChange);
  document.addEventListener?.("visibilitychange", syncOnFocus);
  window.addEventListener("focus", syncOnFocus);
  // Lightweight SPA route watcher (local only); only poll background health on /usage every 15s.
  let tickCount = 0;
  setInterval(() => {
    checkRouteChange();
    tickCount += 1;
    if (isUsagePage() && tickCount % 5 === 0) {
      pollRefreshStatus();
    }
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
      const autoSync = pageAutoSync || hasAutoSyncMarker();
      const closeOnSync = autoSync || pageCloseOnSync || hasCloseOnSyncMarker();
      chrome.runtime.sendMessage({ type: "PUSH_USAGE", payload, autoSync, closeOnSync }, (resp) => {
        if (resp && resp.ok) markPushed();
        sendResponse({ payload, resp });
      });
      return true;
    }
  });
}
