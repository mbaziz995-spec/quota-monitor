const statusEl = document.getElementById("status");
document.getElementById("syncBtn").addEventListener("click", async () => {
  statusEl.textContent = "正在读取当前页面…";
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.url || !/^https:\/\/gemini\.google\.com\/(?:u\/\d+\/)?usage\/?(?:[?#]|$)/i.test(tab.url)) {
    statusEl.textContent = "请先切换到 gemini.google.com/usage 标签页。";
    return;
  }
  chrome.tabs.sendMessage(tab.id, { type: "MANUAL_SYNC" }, (res) => {
    if (chrome.runtime.lastError || !res) {
      statusEl.textContent = "未能读取页面，请刷新该标签页后重试。";
      return;
    }
    if (res.notUsagePage) {
      statusEl.textContent = "请先打开 gemini.google.com/usage 页面再同步。";
      return;
    }
    const n = res.payload?.buckets?.length || 0;
    if (n === 0) {
      statusEl.textContent = "页面上暂未识别到进度条（确认已在“用量限额”页面）。";
      return;
    }
    if (res.resp?.ok) {
      const names = res.payload.buckets.map((b) => `${b.label} ${Math.round(b.remaining_fraction * 100)}%`).join(" · ");
      statusEl.textContent = `已同步 ${n} 项：\n${names}`;
    } else {
      statusEl.textContent = "未连接到桌面小组件（确认 Quota 已启动）。";
    }
  });
});
