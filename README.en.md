# Quota Monitor

[简体中文](README.md) | **English**

A Windows floating widget and taskbar tray monitor for **Antigravity · Gemini**, **Gemini App** and **Codex** remaining quotas and reset times.

> Local CLIs handle their own authentication and network requests. The widget does not directly read login credentials, browser cookies or Codex conversation logs.

---

## Screenshots

| Expanded Card (all 3 providers, wave footer & hover pill) | Wave-Off Minimal Mode & 54px Rail |
| :---: | :---: |
| ![Expanded card](docs/screenshots/main-expanded.png) | ![Compact and rail](docs/screenshots/compact-and-rail.png) |

| Frosted-Glass Context Menu | Standalone Settings & Translucent Dropdown |
| :---: | :---: |
| ![Context menu](docs/screenshots/context-menu.png) | ![Settings dialog](docs/screenshots/settings.png) |

| Frosted-Glass Desktop Toasts (Low-Quota & Reset) | Transparent Tray Icons (Light & Dark Taskbars) |
| :---: | :---: |
| ![Frosted-glass desktop toasts](docs/screenshots/toasts.png) | ![Transparent tray icons](docs/screenshots/tray-icons.png) |

---

## Features

- **Quota Monitoring**
  - **Codex** uses [Codex App Server](https://learn.chatgpt.com/docs/app-server) over stdio to query `account/rateLimits/read`. It displays the remaining percentage and reset countdown for the Codex windows returned for your ChatGPT account.
  - **Antigravity · Gemini**: Silently executes the official `agy usage --json` every 60 seconds by default and displays `Gemini Models` 5-hour and weekly quotas (integer or `0.1%` precision).
  - **Gemini App**: Includes a loopback-only receiver on `127.0.0.1:18765` (with Windows `SO_EXCLUSIVEADDRUSE` exclusive binding, `Origin` / `application/json` validation, and atomic cache writes) paired with the optional unpacked Chrome / Edge MV3 extension [gemini-bridge-ext](gemini-bridge-ext).
- **Frosted-Glass UI & 240Hz Motion**
  - High-refresh animation engine (auto-adapting up to 240Hz) driving card morphs, show/hide/quit glides, Settings open/save/cancel transitions, sliding Tab focus rings, and toast notifications.
  - Frameless translucent glass widget with DWM border/corner removal and transparent-background quota-ring tray icons that automatically adapt to light/dark Windows taskbars.
  - **Zero-ghost stationary-canvas morph** between the expanded card and the `54px` vertical rail (quadrant-anchored with screen-bounds clamping and edge snapping).
  - Change-only odometer rolling numbers, smooth ring transitions, and a symmetric dual-arc refresh spinner that eases cleanly to rest.
  - Optional **wave footer toggle** (turning it off stops the wave animation timer completely when idle).
  - Matching frosted-glass right-click menu, smoothly animated Settings drawer, translucent glass dropdown popups, and unified glass controls.
- **Flexible Controls & Frosted Desktop Toasts**
  - Full rings share one slate blue color. Below 20% all rings are red. Otherwise AGY is coral, Gemini App is blue and Codex is teal.
  - Custom frosted-glass desktop notification cards (pause on hover, click to dismiss, upward stacking across all display modes):
    - **Low-quota alerts** with configurable threshold and hysteresis;
    - **Quota reset alerts** that notify strictly once per 5h or weekly cycle when restored to 100% or rolled into a new cycle.
  - Display modes: `Floating + Tray`, `Floating Only`, or `Tray Only`.
  - Configurable tray metric and rail ring selection (`both` / `min` / `5h` / `weekly`).
  - Individual toggles for Gemini App `5h`, `weekly`, and reset labels, low-quota/reset notifications, always-on-top, and launch on startup.

---

## Requirements

- **OS**: Windows 10 / 11 (UI works cross-platform; DWM borderless tweaks and startup shortcut helper are Windows-specific)
- **Python**: 3.10+ with `PySide6`
- **Optional**:
  - Codex Desktop App or CLI signed in with a ChatGPT account for Codex quota monitoring
  - [Antigravity CLI (`agy`)](https://antigravity.google/product/antigravity-cli) for Antigravity · Gemini real-time quotas
  - Chrome / Edge for the optional `gemini-bridge-ext` companion extension

---

## Installation & Quick Start

### Option A: Clone from GitHub (Recommended for Latest Updates)

```powershell
git clone https://github.com/mbaziz995-spec/quota-monitor.git
cd quota-monitor
pip install -r requirements.txt
```

### Option B: Download Release Archive

Grab the latest Windows archive from the [Releases](https://github.com/mbaziz995-spec/quota-monitor/releases) page, extract it, and install Python dependencies (`pip install -r requirements.txt`).

### Optional: Install & Sign In to Antigravity CLI

```powershell
irm https://antigravity.google/cli/install.ps1 | iex
agy
```

### Launch

- **Silent background launch (recommended)**: Double-click [launch_hidden.vbs](launch_hidden.vbs) (forwards CLI arguments and falls back to `python.exe` if `pythonw.exe` is not on `PATH`).
- **Batch launcher**: Double-click [launch.bat](launch.bat).
- **Command line**:

```powershell
python main.py                  # Default: floating + tray, refresh every 60s
python main.py --mode tray      # Mode override: both / floating / tray (applies live if already running)
python main.py --interval 120   # Interval override in seconds (min 15; applies live if already running)
```

### Optional: Show Codex limits

Sign in to Codex with ChatGPT. The monitor enables Codex by default when it detects the CLI and no preference has been saved. In Settings, choose the Codex switch, rail mode and tray metric. If detection fails, select the CLI executable in Advanced. For the Windows desktop app this is `app/resources/codex.exe` under the installation directory.

Codex refreshes independently of AGY. The current CLI reports integer percentages. This shows Codex limits, not API balances. The tray displays `--` if the selected window is unavailable or no reading has succeeded.

On transient errors, the widget retains the last successful reading in memory. An amber dot marks the rail ring and the tooltip shows the last successful time. The first network or login failure triggers one retry after five seconds, followed by the normal refresh schedule. Cached readings do not trigger low-quota or reset alerts. Disabling Codex, changing its CLI path or quitting clears the reading. After switching accounts, refresh and confirm the new reading.

### Optional: Enable Gemini App Sync Extension

> Google does not currently provide a public quota API for consumer `gemini.google.com` web/app usage. The companion extension only reads visible progress bars and reset text on your open `/usage` tab and posts them locally to `127.0.0.1:18765`.

1. Open `chrome://extensions` or `edge://extensions`
2. Enable **Developer mode** (top-right toggle)
3. Click **Load unpacked** and select the `gemini-bridge-ext` folder
4. Click **打开用量页 ↗** next to `Gemini App` in the widget (opens `https://gemini.google.com/usage` in the detected Chrome/Edge browser and auto-closes the usage tab after syncing)
5. The extension (`v1.1.1`) uses a `MutationObserver` + `/events` long-poll to track manual and periodic refreshes:
   - While the browser is running, it collects quota silently via an inactive `/usage` tab and closes only that tab (never interrupting active browsing or closing Gemini home/App);
   - When the browser has been closed for a long time, the widget launches a minimized browser window silently to sync and closes only the `/usage` window afterward;
   - Turning off "Show Gemini App quota" in Settings immediately disables background syncing.

All three providers share one caching policy: on transient failures or when Gemini App has not received a push for `max(3 min, 3× refresh interval)`, the widget and tray retain the last successful reading (marked with an amber dot on the rail and a cached timestamp in tooltips, without firing duplicate alerts). Antigravity (built-in retry + 10s / 25s retries) and Codex (5s retry) automatically recover from transient failures, and Gemini App applies exponential backoff on repeated failures. After updating the extension code, reload the unpacked extension in `chrome://extensions`.

---

## Usage

| Action | Behavior |
| :--- | :--- |
| Drag empty space | Move widget; clamped inside screen bounds with edge snapping and remembered position |
| Click Refresh icon (right of `Antigravity · Gemini`) | Refresh enabled AGY, Codex, and Gemini App providers simultaneously (with Chrome running, the extension opens an inactive `/usage` tab and closes it; with Chrome closed, the widget launches minimized Chrome silently and closes `/usage`). Hover for each provider's last success time and status |
| **Right-click** Refresh icon | Open frosted-glass menu: collapse to rail / open Settings / hide to tray / quit |
| **Right-click** rail (or double-click expanded header) | Smoothly expand/collapse between card and `54px` rail |
| Click `刷新用量页 ↗` on `Gemini App` row | Runs silent background sync (auto-closing `/usage`) when already signed in, or opens `/usage` in Chrome/Edge and closes it after syncing |
| Hover quota rows on the expanded panel | The highlight follows the pointer and the ring grows slightly. Usage stays inline. |
| Hover / Click rail rings | Hover to inspect provider, window, used/remaining %, and reset time; click any ring to launch Antigravity, Gemini App / web home, or Codex |
| Hover settings rows, segments or dropdown options | The highlight follows the pointer without changing the selection. |
| Click / double-click tray icon | Show or hide the floating widget |
| Right-click tray icon | Quick refresh, display mode switch, always-on-top, collapse/expand, Settings, or quit |

### Settings Overview

Use Tab to navigate (with a sliding focus ring), arrow keys for segmented controls, Space to toggle switches or expand advanced settings, and Enter on a closed dropdown to open it. Enter in a text field saves changes; Escape cancels. On small screens the form scrolls while Save stays visible.

- **Window & Refresh**: Display mode, refresh interval (`30s` / `1m` / `2m` / `5m` / `10m`, synced with the Gemini App extension; custom values edited in `data/config.json` are preserved), live glass opacity (shared across widget, Settings, menus, and dropdowns), wave footer toggle, tray metric (AGY / Gemini App / Codex), low-quota alert threshold, and **quota reset notification** toggle.
- **Quotas & Rail**: Rail ring selection for AGY, App, and Codex (`both` / `min` / `5h` / `weekly`), `0.1%` decimal precision for AGY, master toggle for Gemini App with individual toggle chips for `5h` / `weekly` / `reset time`, and Codex visibility toggle.
- **System & Advanced**: Always on top, launch on startup, optional Gemini CLI / AI Studio rows, and an expandable drawer for custom `agy` path, `Codex` path, and compatible JSON quota commands. Settings opens as a centered standalone frosted-glass window (staying on top when always-on-top is enabled).

---

## Project Structure

```text
quota-monitor/
├── main.py                # Entry point, single-instance lock, live CLI overrides, global font/tooltip
├── ui.py                  # Floating card, 240Hz morph animation, reset alerts, and system tray controller
├── widgets.py             # 240Hz animation engine, glass controls, rings, odometer roll, popups, toasts
├── settings_dialog.py     # Centered standalone frosted-glass Settings panel & animated drawer
├── providers.py           # Antigravity CLI, custom commands, app launchers & silent Chromium sync
├── codex_usage.py         # Async Codex stdio client and rate-limit parser
├── bridge.py              # Loopback 127.0.0.1:18765 exclusive server, /events long-poll & atomic cache
├── config.py              # AppConfig persistence & Windows startup shortcut helper
├── launch_hidden.vbs      # Windowless launcher (forwards args, python.exe fallback)
├── launch.bat             # Batch launcher
├── test_smoke.py          # Non-destructive smoke tests (bridge security, UI, animations)
├── test_regressions.py    # Comprehensive regression suite (Codex, 240Hz motion, resets, offline sync)
├── test_extension.py      # Extension DOM parser and auto-sync tests
├── requirements.txt       # Python dependency list
├── docs/screenshots/      # Showcase screenshots (sample data only)
└── gemini-bridge-ext/     # Optional Chrome / Edge MV3 local sync extension (v1.1.1)
```

User-specific files (`data/config.json` and `data/gemini_app_usage.json`) are excluded via `.gitignore`.

---

## Running Tests

```powershell
python test_smoke.py
python -m unittest -v test_regressions test_extension
```

The smoke suite uses a temporary directory and isolated test port `18791`, leaving your running instance and `data/` untouched.
The regression tests isolate configuration and startup paths. The extension tests use PySide6 QtWebEngine with local HTML fixtures and do not require a Google account.

---

## License

Released under the [MIT License](LICENSE).
