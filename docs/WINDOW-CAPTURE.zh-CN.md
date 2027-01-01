[English](WINDOW-CAPTURE.md) · [简体中文](WINDOW-CAPTURE.zh-CN.md)

# 外置窗口视觉捕获（可选，仅 Windows）

> **边界说明**：`tools/window_capture/` 是一个**可选、独立、零额外依赖**的配套 CLI，用于按需一次捕获实时桌面窗口（如 OpenBar 等多周期行情软件）的单张合图。
> - **视觉优先、与 API 零耦合**：日常看盘**只需**一张截图，**不**依赖也不调用 OpenBar HTTP/MCP（如 `chart_list`、`chart_state`、`drawing_list`、`chart_bars`、`replay_state`）。需要精确数值时请按需使用独立可选工具 [OPENBAR-BARS.zh-CN.md](OPENBAR-BARS.zh-CN.md)。
> - **对核心零侵入**：不修改 `lindy_assistant/`、`state.db`、OpenBar 或 OpenBar MCP。
> - **零 pip 依赖**：仅使用 Python 3.10+ 标准库、Win32 `PrintWindow`（`ctypes`）及 Windows 系统内置 `gdiplus.dll`。
> - **跨平台安全**：在 macOS / Linux 上明确返回 `{ "ok": false, "error": "platform_unsupported" }`，不会加载 Windows DLL。
> - **无常驻进程**：按需启动，使用短生命周期子进程强制执行超时保护，完成后立即退出。

---

## 1. 三层按需工作流

| 层级 | 触发时机 | 执行方式 |
|---|---|---|
| **第一层：普通视觉读取** *(默认)* | “看一下盘面”“现在行情怎么样” | **1 次调用**：`capture --app openbar --mode standard --json` → 读图一次 → 直接回答。不跑知识库 `scan`，不调行情 API/MCP。 |
| **第二层：视觉细节补充** | 用户要求高清/局部放大，或关键细节看不清 | `--mode hd`（2560 PNG）或 `--mode region --region x0,y0,x1,y1`（从原始 4K 帧裁剪，绝不放大）。 |
| **第三层：精确行情数据** | 用户明确要数字、客观比例、核验或批量统计 | 按需调用独立可选 [`tools/openbar_bars.py`](OPENBAR-BARS.zh-CN.md)（或小 `limit` MCP 工具）。截图成功后不自动跟进调用。 |

---

## 2. 架构

| 模块 | 职责 |
|---|---|
| `tools/window_capture/win_capture.py` | 通用 Windows 窗口枚举、Per-Monitor DPI Awareness V2、真实物理像素 `ClientRect` / `DwmGetWindowAttribute` 边界、后台 `PrintWindow` 捕获（`PW_CLIENTONLY \| PW_RENDERFULLCONTENT`）、黑图/空图/边缘截断检测及子进程硬超时保护。禁止静默回退为全桌面截图。 |
| `tools/window_capture/openbar.py` | OpenBar 目标窗口识别与唯一性校验（多个 OpenBar 窗口并存时拒绝随意猜测）。不硬编码窗格数量、品种、周期或布局。 |
| `tools/window_capture/image_ops.py` | 本机隐私遮挡（`mask_regions`）、原始像素局部裁剪、双三次缩放、系统内置 `gdiplus.dll` PNG/JPEG 编码、原子写入、并发唯一文件名及严格 TTL 清理。 |
| `tools/window_capture/cli.py` | 独立 CLI 入口（无需 `PYTHONPATH`）。**默认精简低 Token JSON**（~250 字符，零 Base64）；排查问题时传 `--verbose` 获取完整诊断。 |

---

## 3. 模式与精简返回

| 模式 | 默认最大宽度 | 格式 | 适用场景 |
|---|---:|---|---|
| `standard` *(默认)* | `1920` px | PNG | 日常多周期分析，默认只交付一张优化后的合图 |
| `hd` | `2560` px | PNG | 用户明确要求高清，或密集窗格细节处于边界可读状态时 |
| `raw` | 原始尺寸 (`None`) | PNG | 显式需要 1:1 原始像素时 |
| `region` | `1920` px *(绝不放大)* | PNG | 直接从原始全分辨率帧裁剪指定窗格或区域（`--region x0,y0,x1,y1`） |

默认精简 JSON 仅返回必要字段：`ok`、`mode`、`path`、`format`、`width`、`height`、`captured_at`、`time_basis`（`"local_clock_only"`）、可选 `masked` 与精简 `notes`。需要窗口坐标、DPI、耗时等明细时加 `--verbose`。

---

## 4. 常用命令与隐私保护

```powershell
# 探测平台支持与 OpenBar 窗口（不截图）
python "<REPO_ROOT>/tools/window_capture/cli.py" probe --json

# 日常视觉合图（精简输出）
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --json

# 排查问题时输出完整诊断字段
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --verbose --json

# 从原始 4K 帧直接裁剪局部区域（默认 0..1 比例，或加 --region-unit px）
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode region --region 0,0,0.5,0.5 --json

# 本机隐私遮挡（缩放前在原始像素上纯色抹除；可多次传入）
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --mask 0,0,1,0.04 --json

# 仅授权图表时使用 chart-only 守卫（未配置裁剪/遮挡规则将拒绝返回未遮挡全图）
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --privacy-profile chart-only --privacy-config "<DATA_ROOT>/window_capture_privacy.json" --json

# 通用窗口捕获
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app window --process MyApp --mode standard --json

# 手动清理本工具创建的过期临时截图
python "<REPO_ROOT>/tools/window_capture/cli.py" cleanup --ttl-minutes 120 --json
```

隐私配置 JSON 示例（存放在**仓库外**私人目录，如 `<DATA_ROOT>/window_capture_privacy.json`）：
```json
{
  "openbar": {
    "region_unit": "ratio",
    "crop_region": "0.02,0.06,1,0.97",
    "mask_regions": ["0.17,0.45,0.34,0.49"]
  }
}
```
- `--privacy-profile chart-only` 在未提供 `--region`、`--mask` 或 `--privacy-config` 时直接报错（`privacy_profile_unconfigured`），避免把可能包含账户/下单条的未遮挡全图误交给模型。
- `--privacy-profile full-window` *(默认)* 保留完整目标窗口客户区（不使用脆弱的固定像素硬裁切），未遮挡时在 `notes` 提示 `"may_include_tabs_or_overlays"`。

| 授权情形 | 处理方式 |
|---|---|
| 用户授权完整目标窗口 | `--privacy-profile full-window`（保留客户区，并在 `notes` 提示可能含标签栏或悬浮条） |
| 用户仅授权图表区域 | `--privacy-profile chart-only` 并配合 `--region`、`--mask` 或 `--privacy-config` |
| 已配置本机隐私遮挡 | 缩放前在原始像素上纯色抹除，本工具不外传图片 |
| 隐私区域无法可靠确定 | 直接拒绝返回未遮挡全图（`privacy_profile_unconfigured`）；**不声称**可自动识别所有敏感界面 |

---

## 5. 安全、临时文件生命周期与已知限制

- **无侵入、禁桌面截屏**：不切换前台焦点、不移动鼠标、不改动剪贴板、不自动恢复最小化窗口，绝不回退到桌面 DC `BitBlt`。
- **时间字段诚实区分**：`captured_at`（`"time_basis": "local_clock_only"`）仅表示本机截图时间，**不是**行情 K 线时间或回放时间。
- **TTL 清理机制（无后台定时器）**：默认写入 `<SYSTEM_TEMP>/lindy_window_capture/`，文件名采用并发安全的 `lwc_<app>_<mode>_<UTC_TS>_<hex8>.<ext>`。超过 TTL（默认 120 分钟）且严格匹配该命名规则的文件仅在**后续截图时机会性清理**，或通过手动 `cleanup` 子命令清理。
- **已知限制**：最小化窗口返回 `window_minimized`；多个 OpenBar 窗口返回 `ambiguous_target_window`；个人品种、知识 ID、本机路径应留在仓库外 `<DATA_ROOT>/USER_TOOLS.md`，勿写入公共 `SKILL.md`。
