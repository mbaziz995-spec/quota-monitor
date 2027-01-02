// Sends only locally parsed visible progress data from content.js to 127.0.0.1:18765.
// Uses continuous /events long-poll + 30s alarm fallback so both manual Refresh and periodic
// auto-refresh sync Gemini App silently without unexpected popups:
//   1. If an existing inactive /usage tab exists, silently reloads it to fetch fresh quota.
//   2. If a normal tabbed Chrome window exists (even minimized in the taskbar), creates an
//      inactive background tab (active: false) inside that window and closes ONLY that /usage tab.
//   3. If NO normal Chrome window exists (e.g. only Gemini PWA App is open or all Chrome windows
//      are closed):
//      - Periodic auto-refresh NEVER creates a new window (zero popups / zero flashes).
//      - Manual Refresh opens a temporary minimized window and closes ONLY that /usage tab.
const BASE = "http://127.0.0.1:18765";
const AUTO_SYNC_URL = "https://gemini.google.com/usage#qm_auto_sync=1";
const ALARM_NAME = "quota-monitor-health-poll";
const EXT_VERSION = chrome.runtime?.getManifest?.()?.version || "1.1.3";
const BROWSER_NAME = /\bEdg\//i.test(globalThis.navigator?.userAgent || "") ? "edge" : "chrome";

let silentSyncInFlight = false;
let creatingSilentTab = false;
let lastPeriodicTabSyncAt = 0;
let periodicFailStreak = 0;
let configuredIntervalSec = 60;
let eventsLoopRunning = false;
let lastHealthAt = 0;
let lastHealthData = null;
let refreshCheckChain = Promise.resolve();
let memState = { serverId: "", lastManualSeq: -1, lastRefreshSeq: -1 };
const autoSyncTabs = new Map(); // tabId -> { timer, synced, mode: "auto" | "close_on_sync" }

function isAutoSyncUrl(url) {
  return typeof url === "string" && /[?#&]qm_auto_sync=1(?:&|$)/i.test(url);
}

function isCloseOnSyncUrl(url) {
  return typeof url === "string" && /[?#&]qm_close_on_sync=1(?:&|$)/i.test(url);
}

function isUsageUrl(url) {
  return typeof url === "string" && /^https:\/\/gemini\.google\.com\/(?:u\/\d+\/)?usage\/?(?:[?#]|$)/i.test(url);
}

async function getSeqState() {
  try {
    if (chrome.storage?.session) {
      const data = await chrome.storage.session.get(["serverId", "lastManualSeq", "lastRefreshSeq"]);
      if (typeof data.lastManualSeq === "number") {
        memState = {
          serverId: typeof data.serverId === "string" ? data.serverId : "",
          lastManualSeq: data.lastManualSeq,
          lastRefreshSeq: typeof data.lastRefreshSeq === "number" ? data.lastRefreshSeq : -1,
        };
        return memState;
      }
    }
  } catch (_) {}
  return memState;
}

async function setSeqState(serverId, lastManualSeq, lastRefreshSeq) {
  memState = {
    serverId: String(serverId || ""),
    lastManualSeq: Number(lastManualSeq),
    lastRefreshSeq: Number(lastRefreshSeq),
  };
  try {
    if (chrome.storage?.session) {
      await chrome.storage.session.set(memState);
    }
  } catch (_) {}
}

function sendTabSync(tabId) {
  return new Promise((resolve) => {
    try {
      chrome.tabs.sendMessage(tabId, { type: "MANUAL_SYNC" }, (res) => {
        if (chrome.runtime.lastError || !res) {
          resolve(null);
          return;
        }
        resolve(res);
      });
    } catch (_) {
      resolve(null);
    }
  });
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function waitForTabComplete(tabId, timeoutMs = 12000) {
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(onUpdated);
      chrome.tabs.onRemoved.removeListener(onRemoved);
      resolve();
    };
    const onUpdated = (id, info) => {
      if (id === tabId && info.status === "complete") finish();
    };
    const onRemoved = (id) => {
      if (id === tabId) finish();
    };
    const timer = setTimeout(finish, timeoutMs);
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.onRemoved.addListener(onRemoved);
  });
}

async function closeUsageTabOnly(tabId) {
  if (tabId == null) return;
  const entry = autoSyncTabs.get(tabId);
  if (entry?.timer) clearTimeout(entry.timer);
  autoSyncTabs.delete(tabId);
  // Safety check: if the user navigated this tab away from /usage (e.g., to Gemini home), NEVER close it!
  if (chrome.tabs?.get) {
    try {
      const tab = await chrome.tabs.get(tabId);
      const curUrl = tab?.url || tab?.pendingUrl || "";
      if (curUrl && !isUsageUrl(curUrl) && !curUrl.startsWith("about:")) {
        return;
      }
    } catch (_) {
      return; // Tab already closed
    }
  }
  try {
    await chrome.tabs.remove(tabId);
  } catch (_) {}
}

async function minimizeIfStandaloneAutoSyncWindow(tab) {
  if (!tab?.windowId || !chrome.windows?.get || !chrome.windows?.update) return;
  try {
    const win = await chrome.windows.get(tab.windowId, { populate: true });
    if (win && (win.tabs?.length || 0) <= 1 && win.state !== "minimized") {
      await chrome.windows.update(tab.windowId, { state: "minimized", focused: false });
    }
  } catch (_) {}
}

function trackManagedUsageTab(tab, mode = "auto") {
  const tabId = tab?.id;
  if (tabId == null || autoSyncTabs.has(tabId)) return;
  const entry = { synced: false, timer: null, mode };
  if (mode === "auto") {
    // Safety net: never leave a silent auto-sync window/tab open indefinitely (e.g., if signed out).
    entry.timer = setTimeout(() => {
      closeUsageTabOnly(tabId);
    }, 28000);
    minimizeIfStandaloneAutoSyncWindow(tab);
  }
  autoSyncTabs.set(tabId, entry);
  if (mode === "auto") {
    // Backup poller in case content.js MutationObserver misses initial render.
    (async () => {
      await waitForTabComplete(tabId, 12000);
      for (const waitMs of [1200, 2000, 3000, 4000, 5000]) {
        if (!autoSyncTabs.has(tabId) || autoSyncTabs.get(tabId)?.synced) return;
        await delay(waitMs);
        if (!autoSyncTabs.has(tabId) || autoSyncTabs.get(tabId)?.synced) return;
        const res = await sendTabSync(tabId);
        if (res && !res.notUsagePage && res.payload?.buckets?.length > 0 && res.resp?.ok) {
          await closeUsageTabOnly(tabId);
          return;
        }
      }
    })();
  }
}

async function scanExistingAutoSyncTabs() {
  try {
    const tabs = await chrome.tabs.query({ url: ["https://gemini.google.com/*"] });
    for (const tab of tabs) {
      if (isAutoSyncUrl(tab.url) || isAutoSyncUrl(tab.pendingUrl)) {
        trackManagedUsageTab(tab, "auto");
      } else if (isCloseOnSyncUrl(tab.url) || isCloseOnSyncUrl(tab.pendingUrl)) {
        trackManagedUsageTab(tab, "close_on_sync");
      }
    }
  } catch (_) {}
}

async function pollTabUntilSynced(tabId, waits = [1000, 1800, 2500, 3500, 4500]) {
  for (const waitMs of waits) {
    await delay(waitMs);
    const res = await sendTabSync(tabId);
    if (res && !res.notUsagePage && res.payload?.buckets?.length > 0 && res.resp?.ok) {
      return true;
    }
  }
  return false;
}

async function syncViaExistingUsageTabs(reloadFirst = true, isManual = false) {
  try {
    const tabs = await chrome.tabs.query({
      url: ["https://gemini.google.com/usage*", "https://gemini.google.com/u/*/usage*"],
    });
    for (const tab of tabs) {
      if (!tab.id || autoSyncTabs.has(tab.id)) continue;
      // Never forcefully reload a /usage tab while the user is actively viewing it during periodic auto-sync.
      if (!isManual && tab.active) continue;
      if (reloadFirst) {
        try {
          const loaded = waitForTabComplete(tab.id, 12000);
          await chrome.tabs.reload(tab.id);
          await loaded;
          if (await pollTabUntilSynced(tab.id, [900, 1600, 2500, 3500])) {
            return true;
          }
          continue;
        } catch (_) {}
      }
      const res = await sendTabSync(tab.id);
      if (res && !res.notUsagePage && res.payload?.buckets?.length > 0 && res.resp?.ok) {
        return true;
      }
    }
  } catch (_) {}
  return false;
}

async function findNormalBrowserWindow() {
  if (!chrome.windows?.getAll) return null;
  try {
    const wins = await chrome.windows.getAll({ windowTypes: ["normal"] });
    if (!Array.isArray(wins) || wins.length === 0) return null;
    // Prefer a currently focused or non-minimized normal window, else any normal window.
    return wins.find((w) => w.focused) || wins.find((w) => w.state !== "minimized") || wins[0];
  } catch (_) {
    return null;
  }
}

async function syncViaSilentBackgroundTab(isManual = false) {
  let tabId = null;
  let createdWindowId = null;
  try {
    const normalWin = await findNormalBrowserWindow();
    if (!normalWin && !isManual) {
      // Zero-popup policy: never create a brand-new Chrome window during automatic periodic refresh
      // (creating a top-level Chrome window from 0 normal windows always flashes/pops up on Windows 11).
      return "no_normal_window";
    }
    creatingSilentTab = true;
    try {
      if (normalWin && normalWin.id != null) {
        // Silent inactive background tab inside existing normal Chrome window (even if minimized).
        const created = await chrome.tabs.create({
          windowId: normalWin.id,
          url: AUTO_SYNC_URL,
          active: false,
        });
        tabId = created?.id ?? null;
      } else if (chrome.windows?.create) {
        // Manual refresh only when 0 normal Chrome windows exist: open temporary window and auto-close.
        const win = await chrome.windows.create({
          url: AUTO_SYNC_URL,
          type: "normal",
          focused: false,
          state: "minimized",
        });
        createdWindowId = win?.id ?? null;
        tabId = win?.tabs?.[0]?.id ?? null;
      } else {
        const created = await chrome.tabs.create({ url: AUTO_SYNC_URL, active: false });
        tabId = created?.id ?? null;
      }
    } finally {
      creatingSilentTab = false;
    }
    if (!tabId) return false;
    const prev = autoSyncTabs.get(tabId);
    if (prev?.timer) clearTimeout(prev.timer);
    const entry = { synced: false, timer: null, mode: "auto" };
    autoSyncTabs.set(tabId, entry);
    await waitForTabComplete(tabId, 12000);
    for (const waitMs of [900, 1600, 2500, 3500, 4500]) {
      if (entry.synced || !autoSyncTabs.has(tabId)) return true;
      await delay(waitMs);
      if (entry.synced || !autoSyncTabs.has(tabId)) return true;
      const res = await sendTabSync(tabId);
      if (res && !res.notUsagePage && res.payload?.buckets?.length > 0 && res.resp?.ok) {
        return true;
      }
    }
    return false;
  } catch (_) {
    return false;
  } finally {
    if (tabId !== null) {
      await closeUsageTabOnly(tabId);
    } else if (createdWindowId !== null && chrome.windows?.remove) {
      try {
        await chrome.windows.remove(createdWindowId);
      } catch (_) {}
    }
  }
}

function sendSyncAck() {
  fetch(`${BASE}/health?browser=${encodeURIComponent(BROWSER_NAME)}&v=${encodeURIComponent(EXT_VERSION)}&syncing=1`).catch(() => {});
}

function getPeriodicCooldownMs() {
  const baseMs = Math.max(30000, (Math.max(15, configuredIntervalSec) - 5) * 1000);
  if (periodicFailStreak <= 0) return baseMs;
  if (periodicFailStreak === 1) return Math.max(120000, baseMs);
  if (periodicFailStreak === 2) return 300000;
  return 600000;
}

async function runSilentSync(isManual) {
  if (silentSyncInFlight || autoSyncTabs.size > 0) {
    sendSyncAck();
    return;
  }
  if (!isManual && Date.now() - lastPeriodicTabSyncAt < getPeriodicCooldownMs()) {
    return;
  }
  silentSyncInFlight = true;
  if (!isManual) lastPeriodicTabSyncAt = Date.now();
  sendSyncAck();
  let synced = false;
  let skippedNoWindow = false;
  try {
    // First try reloading & reading an existing inactive /usage tab; otherwise open & close a silent tab.
    synced = await syncViaExistingUsageTabs(true, isManual);
    if (!synced) {
      const tabResult = await syncViaSilentBackgroundTab(isManual);
      if (tabResult === "no_normal_window") {
        skippedNoWindow = true;
      } else {
        synced = Boolean(tabResult);
      }
    }
    if (synced) {
      periodicFailStreak = 0;
    } else if (!isManual && !skippedNoWindow) {
      periodicFailStreak += 1;
    }
  } finally {
    silentSyncInFlight = false;
  }
}

function handleRefreshIfNeeded(healthData) {
  const run = async () => {
    const cfgSec = Number(healthData?.refresh_interval_sec);
    if (Number.isFinite(cfgSec) && cfgSec >= 15) {
      configuredIntervalSec = cfgSec;
    }
    if (healthData?.enabled === false) {
      return;
    }
    const manualSeq = Number(healthData?.manual_seq ?? 0);
    const refreshSeq = Number(healthData?.refresh_seq ?? 0);
    const serverId = String(healthData?.server_id || "");
    const needsSync = Boolean(healthData?.needs_sync);
    if (!Number.isFinite(manualSeq) || !Number.isFinite(refreshSeq)) return;
    const state = await getSeqState();

    const restarted = Boolean(serverId && state.serverId && serverId !== state.serverId);
    const uninitialized = state.lastManualSeq === -1;

    if (restarted || uninitialized) {
      await setSeqState(serverId, manualSeq, refreshSeq);
      if (manualSeq > 0) {
        await runSilentSync(true);
      } else if (needsSync) {
        await runSilentSync(false);
      }
      return;
    }

    const manualChanged = manualSeq > state.lastManualSeq;
    const refreshChanged = state.lastRefreshSeq >= 0 && refreshSeq > state.lastRefreshSeq;
    if (!manualChanged && !refreshChanged) {
      if (state.lastRefreshSeq < 0) {
        await setSeqState(serverId || state.serverId, state.lastManualSeq, refreshSeq);
      }
      if (needsSync) {
        await runSilentSync(false);
      }
      return;
    }

    await setSeqState(serverId || state.serverId, Math.max(state.lastManualSeq, manualSeq), Math.max(state.lastRefreshSeq, refreshSeq));
    await runSilentSync(manualChanged);
  };
  refreshCheckChain = refreshCheckChain.then(run, run);
  return refreshCheckChain;
}

async function fetchBridgeHealth() {
  try {
    const res = await fetch(`${BASE}/health?browser=${encodeURIComponent(BROWSER_NAME)}&v=${encodeURIComponent(EXT_VERSION)}`);
    if (!res.ok) return { ok: false };
    const data = await res.json();
    lastHealthAt = Date.now();
    lastHealthData = data;
    await handleRefreshIfNeeded(data);
    startEventsLoop();
    return { ok: true, data };
  } catch (_) {
    return { ok: false };
  }
}

async function startEventsLoop() {
  if (eventsLoopRunning) return;
  eventsLoopRunning = true;
  try {
    while (true) {
      const state = await getSeqState();
      const sinceManual = state.lastManualSeq >= 0 ? state.lastManualSeq : 0;
      const sinceRefresh = state.lastRefreshSeq >= 0 ? state.lastRefreshSeq : 0;
      const qs = new URLSearchParams({
        browser: BROWSER_NAME,
        v: EXT_VERSION,
        server_id: state.serverId || "",
        since_manual: String(sinceManual),
        since_refresh: String(sinceRefresh),
        timeout: "20",
      });
      let ctrl = null;
      let timer = null;
      if (typeof AbortController !== "undefined") {
        ctrl = new AbortController();
        timer = setTimeout(() => ctrl.abort(), 28000);
      }
      let res;
      try {
        res = await fetch(`${BASE}/events?${qs.toString()}`, ctrl ? { signal: ctrl.signal } : undefined);
      } finally {
        if (timer) clearTimeout(timer);
      }
      if (!res.ok) break;
      const data = await res.json();
      lastHealthAt = Date.now();
      lastHealthData = data;
      await handleRefreshIfNeeded(data);
    }
  } catch (_) {
    // Desktop widget offline or SW suspended; alarm or next content ping will resume.
  } finally {
    eventsLoopRunning = false;
  }
}

function ensureAlarm() {
  try {
    chrome.alarms?.create(ALARM_NAME, { periodInMinutes: 0.5 });
  } catch (_) {}
}

chrome.tabs?.onCreated?.addListener((tab) => {
  if (creatingSilentTab) return;
  if (isAutoSyncUrl(tab?.url) || isAutoSyncUrl(tab?.pendingUrl)) {
    trackManagedUsageTab(tab, "auto");
  } else if (isCloseOnSyncUrl(tab?.url) || isCloseOnSyncUrl(tab?.pendingUrl)) {
    trackManagedUsageTab(tab, "close_on_sync");
  }
});

chrome.tabs?.onUpdated?.addListener((tabId, changeInfo, tab) => {
  if (creatingSilentTab || autoSyncTabs.has(tabId)) return;
  if (isAutoSyncUrl(changeInfo?.url) || isAutoSyncUrl(tab?.url) || isAutoSyncUrl(tab?.pendingUrl)) {
    trackManagedUsageTab(tab || { id: tabId }, "auto");
  } else if (isCloseOnSyncUrl(changeInfo?.url) || isCloseOnSyncUrl(tab?.url) || isCloseOnSyncUrl(tab?.pendingUrl)) {
    trackManagedUsageTab(tab || { id: tabId }, "close_on_sync");
  }
});

chrome.tabs?.onRemoved?.addListener((tabId) => {
  const entry = autoSyncTabs.get(tabId);
  if (entry?.timer) clearTimeout(entry.timer);
  autoSyncTabs.delete(tabId);
});

chrome.windows?.onCreated?.addListener((win) => {
  if (win?.type === "normal") {
    // Catch up silently in a background tab as soon as the user opens a normal Chrome window.
    lastPeriodicTabSyncAt = 0;
    setTimeout(() => fetchBridgeHealth(), 800);
  }
});

async function initExtension() {
  ensureAlarm();
  await scanExistingAutoSyncTabs();
  await fetchBridgeHealth();
}

chrome.runtime.onInstalled?.addListener(() => {
  initExtension();
});
chrome.runtime.onStartup?.addListener(() => {
  initExtension();
});
chrome.alarms?.onAlarm?.addListener((alarm) => {
  if (alarm?.name === ALARM_NAME) {
    fetchBridgeHealth();
  }
});
initExtension();

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || (sender && sender.id && sender.id !== chrome.runtime.id)) return;
  if (msg.type === "PUSH_USAGE" && msg.payload) {
    const body = { ...msg.payload, browser: BROWSER_NAME, ext_version: EXT_VERSION };
    fetch(`${BASE}/gemini-app-usage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
      .then((res) =>
        res.json().then((data) => {
          const ok = res.ok;
          if (ok) periodicFailStreak = 0;
          const tabId = sender?.tab?.id;
          const shouldClose = Boolean(msg.autoSync || msg.closeOnSync || (tabId != null && autoSyncTabs.has(tabId)));
          if (ok && tabId != null && shouldClose) {
            const entry = autoSyncTabs.get(tabId);
            if (entry) entry.synced = true;
            setTimeout(() => closeUsageTabOnly(tabId), 120);
          }
          sendResponse({ ok, data });
        })
      )
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }
  if (msg.type === "CLOSE_SELF_TAB") {
    const tabId = sender?.tab?.id;
    if (tabId != null) {
      closeUsageTabOnly(tabId);
    }
    sendResponse({ ok: true });
    return true;
  }
  if (msg.type === "CHECK_REFRESH") {
    if (eventsLoopRunning && lastHealthData && Date.now() - lastHealthAt < 10000) {
      sendResponse({ ok: true, data: lastHealthData });
      return true;
    }
    fetchBridgeHealth().then((result) => sendResponse(result));
    return true;
  }
});
