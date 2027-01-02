# Quota Monitor

**简体中文** | [English](README.en.md)

Windows 桌面悬浮小窗与任务栏托盘工具，用于查看 **Antigravity · Gemini**、**Gemini App** 和 **Codex** 的剩余额度及重置时间。

> 小窗通过本机 CLI 查询额度，登录和联网由对应的 CLI 处理。小窗不直接读取登录凭据、浏览器 Cookie 或 Codex 会话记录。

---

## 界面预览

| 展开主面板（三端额度 + 磨砂波浪与悬停胶囊） | 无波浪极简模式 & 54px 收起竖条 |
| :---: | :---: |
| ![展开主面板](docs/screenshots/main-expanded.png) | ![无波浪与竖条模式](docs/screenshots/compact-and-rail.png) |

| 右键刷新图标弹出同材质菜单 | 独立磨砂设置面板与透明下拉菜单 |
| :---: | :---: |
| ![右键磨砂菜单](docs/screenshots/context-menu.png) | ![设置面板](docs/screenshots/settings.png) |

| 磨砂玻璃桌面提醒卡片（低额度 & 重置提醒） | 透明底额度环托盘图标（自适应浅/深色任务栏） |
| :---: | :---: |
| ![磨砂桌面提醒卡片](docs/screenshots/toasts.png) | ![透明底额度环托盘图标](docs/screenshots/tray-icons.png) |

---

## 功能特性

- **多数据源监控（均可自由开关）**
  - **Antigravity · Gemini**（默认开启，可在设置中关闭）：默认每 1 分钟静默调用官方 `agy usage --json`，仅显示 `Gemini Models` 的 5 小时限额与每周限额（可选整数或 `0.1%` 精度）。关闭后将停止后台轮询与提醒，顶部刷新按钮与右键菜单自动保留在最上方可见分组上。
  - **Codex**（检测到本机 CLI 时默认开启，可在设置中开关）：自动检测 Codex CLI 或 Windows 桌面版附带的 CLI。通过 [Codex App Server](https://learn.chatgpt.com/docs/app-server) 的 `account/rateLimits/read` 查询 ChatGPT 账号的 Codex 额度，按实际返回的窗口显示剩余百分比和重置倒计时。
  - **Gemini App（实验性功能，默认关闭）**：内置仅监听本机回环地址 `127.0.0.1:18765` 的轻量接收器（启用 `SO_EXCLUSIVEADDRUSE` 独占绑定、`Origin` 与 `application/json` 校验及原子缓存），配合可选 Chrome / Edge MV3 扩展 [gemini-bridge-ext](gemini-bridge-ext) 读取可见用量页面。

> [!WARNING]
> **关于 Gemini App 额度显示的实验性说明**：Gemini App 额度显示为**实验性功能**，**默认不开启**。由于 Google 未向个人 Gemini 网页/App 提供公开配额 API，该功能依赖浏览器扩展读取 `/usage` 页面的可见元素并受浏览器窗口机制、页面改版等因素影响，**不保证是否会出现不可预知的问题**（例如读数异常、同步中断或浏览器兼容问题）。如仅需监控 Antigravity 或 Codex，建议保持默认关闭状态。

- **磨砂玻璃交互、全屏自动让位与 240Hz 动效**
  - **全屏应用自动让位**：开启“悬浮小窗始终置顶”时，若当前显示器正在运行全屏游戏、全屏视频或演示文稿，悬浮小窗与桌面提醒卡片会自动让出置顶层级、不遮挡全屏画面，退出全屏后自动恢复置顶。
  - 全组件接入高刷帧时钟（自动适配显示器刷新率，最高 240Hz），覆盖展开/收起变形、悬浮窗隐藏/呼出、退出、设置打开/保存/取消、Tab 焦点滑动及通知卡片。
  - 无边框透明玻璃面板、自适应浅/深色任务栏的**透明底额度环托盘图标**。
  - **零残影静态画布变形**展开/收起（按屏幕象限智能锚定方向，自动限制在屏幕可用区内并吸边）。
  - 仅在额度变化时触发的数字滚动动画、圆环平滑过渡、对称双弧刷新旋转与平滑归位。
  - 可选关闭底部波浪（关闭后空闲自动停止波浪定时器，降低资源占用）。
  - 同材质右键菜单、设置页平滑折叠抽屉、透明磨砂下拉菜单及统一玻璃按钮控件。
- **灵活展示与磨砂桌面通知**
  - 所有来源满额时统一为蓝灰色，低于 20% 时为红色，其余状态下 AGY 为橙色、Gemini App 为蓝色、Codex 为青绿色。
  - 自绘磨砂玻璃桌面提醒卡片（支持悬停暂停、点击关闭与多条堆叠，适用于所有显示模式）：
    - **低额度提醒**：可自定义阈值，带迟滞防抖；
    - **额度重置提醒**：5 小时或每周限额重置（恢复至 100% 或跨周期恢复）时每周期仅提醒一次，不重复打扰。
  - 支持 `悬浮+托盘` / `仅小窗` / `仅托盘` 三种显示模式。
  - 托盘数字与竖条显示环均支持自定义（两项 / 较少 / 5h / 周）；关闭某个数据源后，托盘数字会自动切换到其余已启用的数据源。
  - 可自由开关 Antigravity、Codex、Gemini App 三个额度来源，并单独控制 Gemini App 的 `5 小时` / `每周` / `重置时间` 显示项、低额度/重置提醒开关、始终置顶及开机自启。

---

## 环境要求

- **操作系统**：Windows 10 / 11（其他平台可运行界面，但 DWM 去边与开机自启仅在 Windows 生效）
- **Python**：3.10+（需安装 `PySide6`）
- **可选依赖**：
  - Codex 桌面版或 CLI，使用 ChatGPT 账号登录后可查询 Codex 额度。
  - [Antigravity CLI (`agy`)](https://antigravity.google/product/antigravity-cli)：用于读取 Antigravity · Gemini 实时额度
  - Chrome / Edge 浏览器：用于加载可选扩展 `gemini-bridge-ext` 同步 Gemini App 额度

---

## 安装与启动

### 1. 克隆仓库并安装依赖

```powershell
git clone https://github.com/mbaziz995-spec/quota-monitor.git
cd quota-monitor
pip install -r requirements.txt
```

### 2. （可选）安装并登录 Antigravity CLI

```powershell
irm https://antigravity.google/cli/install.ps1 | iex
agy
```

### 3. 启动小组件

- **无黑框后台启动（推荐）**：双击 [launch_hidden.vbs](launch_hidden.vbs)（支持透传命令行参数，且在找不到 `pythonw.exe` 时自动回退 `python.exe`）
- **批处理启动**：双击 [launch.bat](launch.bat)
- **命令行启动**：

```powershell
python main.py                  # 正常启动（默认悬浮+托盘，每 60 秒刷新）
python main.py --mode tray      # 指定模式：both / floating / tray（若已有实例运行会直接生效）
python main.py --interval 120   # 覆盖刷新间隔（秒，最小 15，支持热更新运行中的实例）
```

### 4. （可选）显示 Codex 额度

首次检测到本机 Codex CLI 且未保存过开关偏好时，默认开启。右键刷新图标进入设置，可切换“显示 Codex 额度”，并选择竖条环和托盘数字。自动检测失败时，在高级设置中指定 CLI 的 `codex.exe` 路径。桌面版可选安装目录下的 `app/resources/codex.exe`，不要选择图形界面的启动程序。

查询独立于 AGY。当前 Codex CLI 的 `usedPercent` 为整数，按整百分比显示。此功能显示 Codex 限额，不显示 API 余额。指定周期不存在或从未成功查询时，托盘显示 `--`。

临时失败时，小窗在本次运行中保留上次成功读数，竖条用黄点标记，悬停可查看上次成功时间。首次网络或登录异常会在 5 秒后重试一次，后续按设定间隔刷新。旧数据不会触发低额度或重置提醒。关闭 Codex 显示、修改 CLI 路径或退出小窗会清除保留的读数。切换登录账号后请刷新，确认已取得新账号的额度。

### 5. （可选 · 实验性）启用 Gemini App 额度同步扩展

> [!WARNING]
> **实验性功能提醒**：Gemini App 额度显示**默认关闭**，属于**实验性功能**，**不保证是否会出现不可预知的问题**。Google 目前未向个人 `gemini.google.com` 网页/App 提供公开配额 API，本扩展仅读取你已打开的 `/usage` 页面上的可见进度条与重置时间文字并发送到本机 `127.0.0.1:18765`，可能因网页 DOM 改动、账号状态或浏览器策略差异出现异常。

1. 在 Chrome 或 Edge 打开 `chrome://extensions` 或 `edge://extensions`
2. 开启右上角 **开发者模式**
3. 点击 **加载已解压的扩展程序**，选择本项目中的 `gemini-bridge-ext` 文件夹
4. 右键悬浮窗右上角刷新图标打开 **设置**，开启 **显示 Gemini App 额度（实验性）** 并保存
5. 点击 `Gemini App` 同行的 **打开用量页 ↗**（首次同步会在对应 Chrome/Edge 打开 `https://gemini.google.com/usage`，同步完成后自动关闭用量页）
6. 扩展（`v1.1.3`）通过 `MutationObserver` + 长轮询 `/events` 实时监听小窗的刷新指令与刷新间隔：
   - 只要存在任意普通 Chrome/Edge 浏览器窗口（哪怕最小化在任务栏里），定时与手动刷新均通过后台非活动 `/usage` 标签页静默采集并自动关闭，**零弹窗、不打断当前浏览**（也不会关闭 Gemini 首页或 Gemini PWA 应用）；
   - 所有普通浏览器窗口全部关闭时（含仅打开独立 Gemini PWA 窗口时），定时刷新绝不弹出新窗口，保留上次额度并在重新打开浏览器后自动补采；仅手动点击刷新按钮 /「刷新用量页 ↗」时才会临时打开 `/usage` 采集后自动关闭；
   - 在设置中关闭「显示 Gemini App 额度（实验性）」后会立即停用后台同步，不再开关标签页。

三个数据源采用统一的容错与缓存策略：临时网络失败或 Gemini App 超过 `max(3 分钟, 3×刷新间隔)` 未收到新推送时，小窗与托盘统一保留上次成功读数（竖条显示琥珀色圆点、展开行标注上次数据、悬停显示上次成功时间，且不重复触发提醒）；Antigravity（内置重试 + 10 秒 / 25 秒两阶段补试）与 Codex（5 秒补试）均会在临时失败后自动重试，Gemini App 同步失败时按指数退避降低重试频率。更新扩展代码后，请在浏览器扩展管理页重新加载扩展。

---

## 使用方法

| 操作 | 效果 |
| :--- | :--- |
| 按住空白处拖动 | 移动悬浮小窗，自动限制在屏内并在靠近边缘时吸附，位置自动记忆 |
| 点击面板右上角刷新图标 | 同时刷新已启用的 AGY、Codex 与 Gemini App（有普通 Chrome 窗口时由扩展后台非活动标签页静默采集并关闭；无普通窗口时手动刷新可临时打开 `/usage` 采集后自动关闭）；悬停查看各来源时间与状态 |
| **右键** 刷新图标 | 打开磨砂玻璃菜单：`收起为竖条` / `打开设置…` / `隐藏到托盘` / `退出` |
| **右键** 竖条（或双击展开面板顶部） | 在展开面板与 `54px` 极简竖条之间平滑切换 |
| 点击 `Gemini App` 同行「刷新用量页 ↗」 | 已有登录态时触发静默后台采集并自动关闭 `/usage`；首次或同步失败时在浏览器打开 `/usage` 并于同步后自动关闭 |
| 悬停展开面板的额度行 | 行高亮平滑移动，圆环轻微放大，不重复弹出用量信息 |
| 悬停 / 点击竖条上的圆环 | 悬停平滑弹出完整额度与重置时间；单击对应圆环直接打开 Antigravity、Gemini 应用/首页或 Codex |
| 悬停设置项、分段选项或下拉菜单 | 高亮跟随鼠标移动，悬停不会改变已选值 |
| 单击 / 双击托盘图标 | 显示或隐藏桌面悬浮小窗 |
| 右键托盘图标 | 快速刷新、切换显示模式、切换置顶、折叠/展开、打开设置或退出 |

### 设置项说明

可使用 Tab 移动焦点（带滑动焦点环），左右方向键切换分段选项，空格切换开关或展开高级设置，焦点在下拉框上时按回车展开选项，在输入框内按回车保存，Esc 取消。小屏幕可滚动中间的设置内容，底部保存按钮固定可见。

- **窗口与刷新**：显示模式、刷新间隔（`30s` / `1分` / `2分` / `5分` / `10分`，并同步给 Gemini App 扩展；手动写入 `data/config.json` 的自定义间隔也会保留）、玻璃透明度（主面板、设置页、菜单与下拉弹窗实时联动）、显示底部波浪、托盘数字来源（支持 AGY / Gemini App / Codex）、低额度提醒阈值与**额度重置提醒**开关。
- **额度与竖条显示**：
  - **Antigravity**：`显示 Antigravity 额度` 开关（可选关闭，关闭后停止轮询并从面板/竖条/托盘移除）、`AGY 竖条环`（`两项` / `较少` / `5h` / `周`）、`AGY 精确到 0.1%`；
  - **Codex**：`显示 Codex 额度` 开关与 `Codex 竖条环`；
  - **Gemini App（实验性，默认关闭）**：`显示 Gemini App 额度（实验性）` 开关、`App 竖条环` 以及 `5 小时` / `每周` / `重置时间` 独立切换标签。
- **系统与高级**：始终置顶（运行全屏游戏/视频时自动让位，退出全屏后恢复）、开机自动启动、显示 Gemini CLI / AI Studio 行，以及可展开的 `agy 路径`、`Codex 路径` 与自定义兼容 JSON 查询命令配置。设置页在屏幕中部以独立磨砂窗口打开（开启置顶时同步置顶，避免被主窗遮挡）。

---

## 项目结构

```text
quota-monitor/
├── main.py                # 入口、单实例锁、CLI 参数透传与全局字体/Tooltip
├── ui.py                  # 主悬浮小窗、240Hz 动画变形、重置状态机与系统托盘控制器
├── widgets.py             # 240Hz 动画引擎、磨砂控件、圆环、滚动数字、弹窗与磨砂通知卡片
├── settings_dialog.py     # 独立无边框磨砂设置面板与动画抽屉
├── providers.py           # Antigravity CLI、自定义命令、应用启动与静默浏览器同步
├── codex_usage.py         # Codex 额度解析与异步 stdio 查询
├── bridge.py              # 本机 127.0.0.1:18765 独占接收器、/events 长轮询与原子缓存
├── config.py              # AppConfig 持久化与 Windows 开机自启脚本管理
├── launch_hidden.vbs      # 无黑框静默启动脚本
├── launch.bat             # 批处理启动脚本
├── test_smoke.py          # 非破坏性冒烟测试（桥接安全、解析、UI 与动画）
├── test_regressions.py    # 完整回归测试（Codex、240Hz 动效、重置提醒与离线同步）
├── test_extension.py      # 浏览器扩展 DOM 提取与自动同步测试
├── requirements.txt       # Python 依赖清单
├── docs/screenshots/      # README 展示截图（均为示例数值）
└── gemini-bridge-ext/     # 可选 Chrome / Edge MV3 本地同步扩展（v1.1.3）
```

本地个人配置 `data/config.json` 与缓存 `data/gemini_app_usage.json` 已加入 `.gitignore`，不会被提交。

---

## 运行自检测试

```powershell
python test_smoke.py
python -m unittest -v test_regressions test_extension
```

冒烟测试使用临时目录与 `18791` 测试端口。回归测试隔离配置和自启路径，扩展测试使用 PySide6 QtWebEngine 加载本地 HTML 样例，无需登录 Google。

---

## 许可证

基于 [MIT License](LICENSE) 开源。
