# Quota Monitor

[简体中文](README.md) | **English**

A lightweight Windows desktop floating widget and taskbar tray monitor with a light frosted-glass aesthetic, built to track **Antigravity · Gemini** and **Gemini App** (`gemini.google.com/usage`) remaining quotas in real time.

> All data stays local. The app does **not** read browser cookies, probe private APIs, or send anything to external servers.

---

## Screenshots

| Expanded Card (wave footer & hover pill) | Wave-Off Minimal Mode & 54px Rail |
| :---: | :---: |
| ![Expanded card](docs/screenshots/main-expanded.png) | ![Compact and rail](docs/screenshots/compact-and-rail.png) |

| Frosted-Glass Context Menu | Settings & Translucent Dropdown |
| :---: | :---: |
| ![Context menu](docs/screenshots/context-menu.png) | ![Settings dialog](docs/screenshots/settings.png) |

<p align="center">
  <img src="docs/screenshots/tray-icons.png" alt="Transparent tray icons (auto-adapting to light/dark Windows taskbar)" width="460" />
</p>

---

## Features

- **Dual Quota Monitoring**
  - **Antigravity · Gemini**: Silently executes the official `agy usage --json` every 60 seconds by default and displays `Gemini Models` 5-hour and weekly quotas (integer or `0.1%` precision).
  - **Gemini App**: Includes a loopback-only receiver on `127.0.0.1:18765` (with Windows `SO_EXCLUSIVEADDRUSE` exclusive binding, `Origin` / `application/json` validation, and atomic cache writes) paired with the optional unpacked Chrome / Edge MV3 extension [gemini-bridge-ext](gemini-bridge-ext).
- **Frosted-Glass UI & Motion**
  - Frameless translucent glass widget with DWM border/corner removal and transparent-background quota-ring tray icons that automatically adapt to light/dark Windows taskbars.
  - **Zero-ghost stationary-canvas morph** between the expanded card and the `54px` vertical rail (quadrant-anchored with screen-bounds clamping and edge snapping).
  - Change-only odometer rolling numbers, smooth ring transitions, and a symmetric dual-arc refresh spinner that eases cleanly to rest.
  - Optional **wave footer toggle** (turning it off stops the wave animation timer completely when idle).
  - Matching frosted-glass right-click menu, smoothly animated Settings drawer, translucent glass dropdown popups, and unified glass controls.
- **Flexible Controls**
  - Display modes: `Floating + Tray`, `Floating Only`, or `Tray Only`.
  - Configurable tray metric and rail ring selection (`both` / `min` / `5h` / `weekly`).
  - Individual toggles for Gemini App `5h`, `weekly`, and reset labels, low-quota notifications, always-on-top, and launch on startup.

---

## Requirements

- **OS**: Windows 10 / 11 (UI works cross-platform; DWM borderless tweaks and startup shortcut helper are Windows-specific)
- **Python**: 3.10+ with `PySide6`
- **Optional**:
  - [Antigravity CLI (`agy`)](https://antigravity.google/product/antigravity-cli) for Antigravity · Gemini real-time quotas
  - Chrome / Edge for the optional `gemini-bridge-ext` companion extension

---

## Installation & Quick Start

### Option A: Download Release Archive

Grab `quota-monitor-v1.0.0-windows.zip` (and optionally `gemini-bridge-ext-v1.0.0.zip`) from the [Releases](https://github.com/mbaziz995-spec/quota-monitor/releases) page, extract it, and install Python dependencies:

```powershell
pip install -r requirements.txt
```

### Option B: Clone from GitHub

```powershell
git clone https://github.com/mbaziz995-spec/quota-monitor.git
cd quota-monitor
pip install -r requirements.txt
```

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
python main.py --mode tray      # Mode override: both / floating / tray
python main.py --interval 120   # Interval override in seconds (min 15)
```

### Optional: Enable Gemini App Sync Extension

> Google does not currently provide a public quota API for consumer `gemini.google.com` web/app usage. The companion extension only reads visible progress bars and reset text on your open `/usage` tab and posts them locally to `127.0.0.1:18765`.

1. Open `chrome://extensions` or `edge://extensions`
2. Enable **Developer mode** (top-right toggle)
3. Click **Load unpacked** and select the `gemini-bridge-ext` folder
4. Click **刷新用量页 ↗** next to `Gemini App` in the widget (opens `https://gemini.google.com/usage`)
5. The extension pushes automatically ~2.5s after page load (with a one-shot retry at 6s), then every 60s, or whenever you click the widget's Refresh button / the extension popup's manual sync button.

---

## Usage

| Action | Behavior |
| :--- | :--- |
| Drag empty space | Move widget; clamped inside screen bounds with edge snapping and remembered position |
| Click Refresh icon (right of `Antigravity · Gemini`) | Refresh AGY and signal the extension to sync Gemini App; hover for merged sync time and error details |
| **Right-click** Refresh icon | Open frosted-glass menu: collapse to rail / open Settings / hide to tray (or quit) |
| **Right-click** blank rail space (or double-click top) | Smoothly expand/collapse between card and `54px` rail |
| Click `刷新用量页 ↗` on `Gemini App` row | Open `https://gemini.google.com/usage` in default browser |
| Hover rail rings | Show dark obsidian pill tooltip with remaining percent and reset time |
| Click / double-click tray icon | Show or hide the floating widget |
| Right-click tray icon | Quick refresh, display mode switch, always-on-top, collapse/expand, Settings, or quit |

### Settings Overview

- **Window & Refresh**: Display mode, refresh interval (`30s` / `1m` / `2m` / `5m` / `10m`; custom values edited in `data/config.json` are preserved unless changed in the UI), live glass opacity (shared across widget, Settings, menus, and dropdowns), wave footer toggle, tray metric, and low-quota alert threshold.
- **Quotas & Rail**: Rail ring selection for AGY and App (`both` / `min` / `5h` / `weekly`), `0.1%` decimal precision for AGY, master toggle for Gemini App, and individual toggle chips for `5h` / `weekly` / `reset time`.
- **System & Advanced**: Always on top, launch on startup, optional Gemini CLI / AI Studio rows, and an expandable drawer for custom `agy` path and compatible JSON quota commands.

---

## Project Structure

```text
quota-monitor/
├── main.py                # Entry point, single-instance lock, CLI flags, global font/tooltip
├── ui.py                  # Floating card, morph animation, and system tray controller
├── widgets.py             # Custom glass controls, rings, odometer roll, popups, vector icons
├── settings_dialog.py     # Frameless frosted-glass Settings panel & animated drawer
├── providers.py           # Antigravity CLI (agy), custom command, and Gemini CLI detection
├── bridge.py              # Loopback 127.0.0.1:18765 exclusive server & atomic cache
├── config.py              # AppConfig persistence & Windows startup shortcut helper
├── launch_hidden.vbs      # Windowless launcher (forwards args, python.exe fallback)
├── launch.bat             # Batch launcher
├── test_smoke.py          # Non-destructive regression tests (bridge security, UI, animations)
├── requirements.txt       # Python dependency list
├── docs/screenshots/      # Showcase screenshots (sample data only)
└── gemini-bridge-ext/     # Optional Chrome / Edge MV3 local sync extension
```

User-specific files (`data/config.json` and `data/gemini_app_usage.json`) are excluded via `.gitignore`.

---

## Running Tests

```powershell
python test_smoke.py
```

The smoke suite uses a temporary directory and isolated test port `18791`, leaving your running instance and `data/` untouched.

---

## License

Released under the [MIT License](LICENSE).
