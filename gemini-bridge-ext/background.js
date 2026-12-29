// Sends only locally parsed visible progress data from content.js to 127.0.0.1:18765.
// Also forwards refresh_seq checks so clicking Refresh in the desktop widget syncs Gemini App promptly.
const BASE = "http://127.0.0.1:18765";

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || (sender && sender.id && sender.id !== chrome.runtime.id)) return;
  if (msg.type === "PUSH_USAGE" && msg.payload) {
    fetch(`${BASE}/gemini-app-usage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(msg.payload),
    })
      .then((res) => res.json().then((data) => sendResponse({ ok: res.ok, data })))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }
  if (msg.type === "CHECK_REFRESH") {
    fetch(`${BASE}/health`)
      .then((res) => res.json().then((data) => sendResponse({ ok: res.ok, data })))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }
});
