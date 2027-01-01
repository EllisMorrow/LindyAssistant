[English](WINDOW-CAPTURE.md) · [简体中文](WINDOW-CAPTURE.zh-CN.md)

# External Window Capture (Optional, Windows-Only)

> **Boundary**: `tools/window_capture/` is an **optional, standalone, zero-dependency** companion CLI for capturing a single composite screenshot of a live desktop window (such as multi-pane charting apps like OpenBar) on demand.
> - **Visual-first, zero API coupling**: Routine chart checks need **only** one screenshot—do **not** depend on or call OpenBar HTTP/MCP endpoints (`chart_list`, `chart_state`, `drawing_list`, `chart_bars`, `replay_state`). For on-demand exact numbers, see the separate optional tool [OPENBAR-BARS.md](OPENBAR-BARS.md).
> - **Zero impact on core**: Does **not** modify `lindy_assistant/`, `state.db`, OpenBar, or OpenBar MCP.
> - **Zero extra pip dependencies**: Uses only Python 3.10+ stdlib, Win32 `PrintWindow` (`ctypes`), and built-in Windows `gdiplus.dll`.
> - **Cross-platform safe**: On macOS/Linux, commands return structured `{ "ok": false, "error": "platform_unsupported" }` without loading Windows DLLs.
> - **No background daemon**: Runs only when invoked, uses a short-lived worker subprocess for hard timeout enforcement, and exits immediately.

---

## 1. Three-Tier On-Demand Workflow

| Tier | When to Use | Action |
|---|---|---|
| **1. Routine visual read** *(default)* | "Check the chart", "What's happening on screen?" | **1 call**: `capture --app openbar --mode standard --json` → read returned image path once → answer. No DB `scan`, no chart API/MCP calls. |
| **2. Visual detail** | User asks for HD/zoom, or key details are hard to read | `capture --mode hd` (2560 PNG) or `--mode region --region x0,y0,x1,y1` (cropped from native raw pixels, never upscaled). |
| **3. Exact numeric data** | Explicit numbers, ratios, verification, or batch stats | Call separate optional [`tools/openbar_bars.py`](OPENBAR-BARS.md) (or small-`limit` MCP tool). Do not run automatically after screenshots. |

---

## 2. Architecture

| Module | Responsibility |
|---|---|
| `tools/window_capture/win_capture.py` | Generic Windows window discovery, Per-Monitor DPI Awareness V2, physical pixel `ClientRect` / `DwmGetWindowAttribute` bounds, background `PrintWindow` capture (`PW_CLIENTONLY \| PW_RENDERFULLCONTENT`), black/blank/edge-truncation checks, and hard subprocess timeout guard. Never falls back to full-desktop capture. |
| `tools/window_capture/openbar.py` | OpenBar window identification and unambiguous target selection (refuses to guess when multiple OpenBar windows exist). Assumes no fixed pane count, symbol, timeframe, or layout. |
| `tools/window_capture/image_ops.py` | Local privacy masking (`mask_regions`), raw-pixel cropping, high-quality bicubic scaling, PNG/JPEG encoding via built-in `gdiplus.dll`, atomic writes, unique temp filenames, and strict TTL-based cleanup. |
| `tools/window_capture/cli.py` | Standalone CLI entry (zero `PYTHONPATH` required). **Compact low-token JSON by default** (~250 chars; zero Base64); pass `--verbose` for full window/timing diagnostics. |

---

## 3. Modes & Compact Output

| Mode | Default Max Width | Format | Typical Use |
|---|---:|---|---|
| `standard` *(default)* | `1920` px | PNG | Routine multi-pane analysis — single optimized composite image |
| `hd` | `2560` px | PNG | When the user requests HD or fine details in dense panes are borderline |
| `raw` | native (`None`) | PNG | Full 1:1 native pixel fidelity when explicitly needed |
| `region` | `1920` px *(never upscales)* | PNG | Crop one pane or sub-region (`--region x0,y0,x1,y1`) directly from the original raw frame |

Default compact JSON returns only essential keys: `ok`, `mode`, `path`, `format`, `width`, `height`, `captured_at`, `time_basis` (`"local_clock_only"`), optional `masked`, and minimal `notes`. Pass `--verbose` when debugging window rects, DPI, or timing.

---

## 4. Commands & Privacy Controls

```powershell
# Probe platform support and detect OpenBar windows (no capture)
python "<REPO_ROOT>/tools/window_capture/cli.py" probe --json

# Routine visual capture (compact output)
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --json

# Full diagnostics when troubleshooting
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --verbose --json

# Crop directly from raw 4K frame (ratio 0..1 default, or --region-unit px)
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode region --region 0,0,0.5,0.5 --json

# Local privacy masking (solid fill applied on raw pixels before scaling; repeatable)
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --mask 0,0,1,0.04 --json

# Require configured crop/mask rules before releasing chart-only capture
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app openbar --mode standard --privacy-profile chart-only --privacy-config "<DATA_ROOT>/window_capture_privacy.json" --json

# Generic window capture
python "<REPO_ROOT>/tools/window_capture/cli.py" capture --app window --process MyApp --mode standard --json

# Manually clean expired managed temp captures
python "<REPO_ROOT>/tools/window_capture/cli.py" cleanup --ttl-minutes 120 --json
```

Privacy config JSON format (store **outside** Git repos, e.g., `<DATA_ROOT>/window_capture_privacy.json`):
```json
{
  "openbar": {
    "region_unit": "ratio",
    "crop_region": "0.02,0.06,1,0.97",
    "mask_regions": ["0.17,0.45,0.34,0.49"]
  }
}
```
- `--privacy-profile chart-only` fails closed (`privacy_profile_unconfigured`) when no `--region`, `--mask`, or `--privacy-config` is supplied, preventing accidental release of unmasked full windows when only chart content is authorized.
- `--privacy-profile full-window` *(default)* keeps the entire target client area without fragile hard-coded pixel cuts and notes `"may_include_tabs_or_overlays"` when unmasked.

| Authorization Case | Required Handling |
|---|---|
| User authorized full target window | `--privacy-profile full-window` (keeps client area; notes tabs/overlays may appear) |
| User authorized chart area only | `--privacy-profile chart-only` plus `--region`, `--mask`, or `--privacy-config` |
| Local privacy masks configured | Applied on raw pixels before resizing; never uploaded by this tool |
| Privacy boundary cannot be determined | Fail closed (`privacy_profile_unconfigured`); **do not** claim automatic detection of all sensitive UI |

---

## 5. Safety, Temp Lifecycle & Known Limits

- **Non-invasive & no desktop capture**: Never switches foreground focus, moves the cursor, touches the clipboard, restores minimized windows, or falls back to desktop DC `BitBlt`.
- **Honest timestamps**: `captured_at` (`"time_basis": "local_clock_only"`) is local clock time, **not** market candle time or replay time.
- **Temp cleanup policy (no daemon)**: Captures go to `<SYSTEM_TEMP>/lindy_window_capture/` with unique `lwc_<app>_<mode>_<UTC_TS>_<hex8>.<ext>` names. Expired files (default >120 min) matching that strict pattern are deleted **opportunistically on subsequent captures** or via manual `cleanup`—there is **no** background timer process.
- **Limits**: Minimized windows return `window_minimized`; multiple OpenBar windows return `ambiguous_target_window`; keep personal symbols, knowledge IDs, and local paths in out-of-repo `<DATA_ROOT>/USER_TOOLS.md`, never in public `SKILL.md`.
