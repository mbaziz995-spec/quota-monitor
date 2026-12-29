# Quota Monitor

**简体中文** | [English](README.en.md)

轻量级 Windows 桌面悬浮小窗 + 任务栏托盘插件，参照浅色磨砂玻璃侧边栏风格设计，用于实时监控 **Antigravity · Gemini** 与 **Gemini App**（`gemini.google.com/usage`）的剩余额度。

> 所有数据仅在本机获取与展示，不读取浏览器 Cookie、不调用私有接口、不上传任何外部服务器。

---

## 界面预览

| 展开主面板（磨砂波浪 + 悬停胶囊） | 无波浪极简模式 & 54px 收起竖条 |
| :---: | :---: |
| ![展开主面板](docs/screenshots/main-expanded.png) | ![无波浪与竖条模式](docs/screenshots/compact-and-rail.png) |

| 右键刷新图标弹出同材质菜单 | 设置面板与透明磨砂下拉菜单 |
| :---: | :---: |
| ![右键磨砂菜单](docs/screenshots/context-menu.png) | ![设置面板](docs/screenshots/settings.png) |

<p align="center">
  <img src="docs/screenshots/tray-icons.png" alt="透明底额度环托盘图标（自动适配浅/深色任务栏）" width="460" />
</p>

---

## 功能特性

- **双数据源实时监控**
  - **Antigravity · Gemini**：默认每 1 分钟静默调用官方 `agy usage --json`，仅显示 `Gemini Models` 的 5 小时限额与每周限额（可选整数或 `0.1%` 精度）。
  - **Gemini App**：内置仅监听本机回环地址 `127.0.0.1:18765` 的轻量接收器（启用 `SO_EXCLUSIVEADDRUSE` 独占绑定、`Origin` 与 `application/json` 校验及原子缓存），配合可选 Chrome / Edge MV3 扩展 [gemini-bridge-ext](gemini-bridge-ext) 读取可见用量页面。
- **磨砂玻璃交互与动效**
  - 无边框透明玻璃面板、自适应浅/深色任务栏的**透明底额度环托盘图标**。
  - **零残影静态画布变形**展开/收起（按屏幕象限智能锚定方向，自动限制在屏幕可用区内并吸边）。
  - 仅在额度变化时触发的数字滚动动画、圆环平滑过渡、对称双弧刷新旋转与平滑归位。
  - 可选关闭底部波浪（关闭后空闲自动停止波浪定时器，降低资源占用）。
  - 同材质右键菜单、设置页平滑折叠抽屉、透明磨砂下拉菜单及统一玻璃按钮控件。
- **灵活展示与提醒**
  - 支持 `悬浮+托盘` / `仅小窗` / `仅托盘` 三种显示模式。
  - 托盘数字与竖条显示环均支持自定义（两项 / 较少 / 5h / 周）。
  - 可单独控制 Gemini App 的 `5 小时` / `每周` / `重置时间` 显示项、低额度提醒阈值、始终置顶及开机自启。

---

## 环境要求

- **操作系统**：Windows 10 / 11（其他平台可运行界面，但 DWM 去边与开机自启仅在 Windows 生效）
- **Python**：3.10+（需安装 `PySide6`）
- **可选依赖**：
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
python main.py --mode tray      # 指定模式：both / floating / tray
python main.py --interval 120   # 覆盖刷新间隔（秒，最小 15）
```

### 4. （可选）启用 Gemini App 额度同步扩展

> Google 目前未向个人 `gemini.google.com` 网页/App 提供公开配额 API，本扩展仅读取你已打开的 `/usage` 页面上的可见进度条与重置时间文字，并发送到本机 `127.0.0.1:18765`。

1. 在 Chrome 或 Edge 打开 `chrome://extensions` 或 `edge://extensions`
2. 开启右上角 **开发者模式**
3. 点击 **加载已解压的扩展程序**，选择本项目中的 `gemini-bridge-ext` 文件夹
4. 打开小组件，点击 `Gemini App` 同行的 **刷新用量页 ↗**（访问 `https://gemini.google.com/usage`）
5. 页面打开后约 2.5 秒自动推送（慢加载会在 6 秒补试一次），之后每 60 秒自动同步；点击小组件右上角刷新按钮也会触发同步；点击浏览器扩展图标可手动同步。

---

## 使用方法

| 操作 | 效果 |
| :--- | :--- |
| 按住空白处拖动 | 移动悬浮小窗，自动限制在屏内并在靠近边缘时吸附，位置自动记忆 |
| 点击 `Antigravity · Gemini` 右侧刷新图标 | 同步刷新 AGY 额度并通知扩展推送 Gemini App；悬停显示合并同步时间（若异常会提示原因） |
| **右键** 刷新图标 | 打开磨砂玻璃菜单：`收起为竖条` / `打开设置…` / `隐藏到托盘`（或 `退出`） |
| **右键** 竖条空白处（或双击顶部） | 在展开面板与 `54px` 极简竖条之间平滑切换 |
| 点击 `Gemini App` 同行「刷新用量页 ↗」 | 在默认浏览器打开 `https://gemini.google.com/usage` |
| 悬停竖条上的圆环 | 弹出深色气泡查看具体剩余百分比与重置时间 |
| 单击 / 双击托盘图标 | 显示或隐藏桌面悬浮小窗 |
| 右键托盘图标 | 快速刷新、切换显示模式、切换置顶、折叠/展开、打开设置或退出 |

### 设置项说明

- **窗口与刷新**：显示模式、刷新间隔（`30s` / `1分` / `2分` / `5分` / `10分`；手动写入 `data/config.json` 的自定义间隔只要不在界面改动也会保留）、玻璃透明度（主面板、设置页、菜单与下拉弹窗实时联动）、显示底部波浪、托盘数字来源、低额度提醒阈值。
- **额度与竖条显示**：AGY / App 收起竖条展示环策略（`两项` / `较少` / `5h` / `周`）、`AGY 精确到 0.1%`、显示 Gemini App 额度开关及 `5 小时` / `每周` / `重置时间` 独立切换标签。
- **系统与高级**：始终置顶、开机自动启动、显示 Gemini CLI / AI Studio 行，以及可展开的 `agy 路径` 与自定义兼容 JSON 查询命令配置。

---

## 项目结构

```text
quota-monitor/
├── main.py                # 入口、单实例锁、CLI 参数与全局字体/Tooltip
├── ui.py                  # 主悬浮小窗、动画变形与系统托盘控制器
├── widgets.py             # 自定义磨砂玻璃控件、圆环、滚动数字、弹窗与矢量图标
├── settings_dialog.py     # 无边框磨砂玻璃设置面板与动画抽屉
├── providers.py           # Antigravity CLI (agy)、自定义命令与 Gemini CLI 检测
├── bridge.py              # 本机 127.0.0.1:18765 独占接收器与原子缓存
├── config.py              # AppConfig 持久化与 Windows 开机自启脚本管理
├── launch_hidden.vbs      # 无黑框静默启动脚本
├── launch.bat             # 批处理启动脚本
├── test_smoke.py          # 非破坏性回归测试（桥接安全、解析、UI 与动画）
├── requirements.txt       # Python 依赖清单
├── docs/screenshots/      # README 展示截图（均为示例数值）
└── gemini-bridge-ext/     # 可选 Chrome / Edge MV3 本地同步扩展
```

本地个人配置 `data/config.json` 与缓存 `data/gemini_app_usage.json` 已加入 `.gitignore`，不会被提交。

---

## 运行自检测试

```powershell
python test_smoke.py
```

测试使用临时目录与 `18791` 测试端口，不会影响正在运行的实例或你的 `data/` 配置。

---

## 许可证

基于 [MIT License](LICENSE) 开源。
