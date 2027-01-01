"""Generic Windows window discovery and background PrintWindow capture (pure stdlib + ctypes).

Zero external dependencies, zero desktop-capture fallback, zero modification of target window state,
foreground focus, cursor position, or clipboard.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002

DWMWA_EXTENDED_FRAME_BOUNDS = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MONITOR_DEFAULTTONEAREST = 2
GR_GDIOBJECTS = 0
GR_USEROBJECTS = 1
DIB_RGB_COLORS = 0
BI_RGB = 0
MAX_CAPTURE_DIMENSION = 16384


class CaptureError(RuntimeError):
    """Structured capture error carrying a machine-readable error code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def to_dict(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "width": self.width,
            "height": self.height,
        }


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    process_name: str
    class_name: str
    title: str
    window_rect: Rect
    client_rect: Rect
    dwm_rect: Rect
    client_origin_x: int
    client_origin_y: int
    dpi: int
    scale_pct: int
    is_visible: bool
    is_minimized: bool
    is_maximized: bool
    is_foreground: bool
    monitor_rect: Rect | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "pid": self.pid,
            "process_name": self.process_name,
            "class_name": self.class_name,
            "title": self.title,
            "window_rect": self.window_rect.to_dict(),
            "client_rect": self.client_rect.to_dict(),
            "dwm_rect": self.dwm_rect.to_dict(),
            "client_origin": {"x": self.client_origin_x, "y": self.client_origin_y},
            "dpi": self.dpi,
            "scale_pct": self.scale_pct,
            "is_visible": self.is_visible,
            "is_minimized": self.is_minimized,
            "is_maximized": self.is_maximized,
            "is_foreground": self.is_foreground,
            "monitor_rect": self.monitor_rect.to_dict() if self.monitor_rect else None,
        }


@dataclass
class PixelFrame:
    width: int
    height: int
    bgra: bytes
    capture_method: str
    capture_ms: float
    pixel_stats: dict[str, Any]
    warnings: list[str]


def is_windows() -> bool:
    return sys.platform == "win32"


def ensure_windows() -> None:
    if not is_windows():
        raise CaptureError(
            "platform_unsupported",
            f"Windows window capture is unavailable on platform '{sys.platform}'.",
            {"platform": sys.platform},
        )


def _setup_win32() -> tuple[Any, Any, Any, Any, Any, Any]:
    ensure_windows()
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    dwmapi = ctypes.windll.dwmapi
    psapi = ctypes.windll.psapi

    # Configure pointer-sized return/arg types explicitly for 64-bit safety.
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    user32.GetGuiResources.restype = wintypes.DWORD

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    return user32, gdi32, kernel32, dwmapi, psapi, wintypes


def set_dpi_awareness() -> str:
    """Enable per-monitor DPI awareness V2 so Win32 coordinates use physical pixels."""
    if not is_windows():
        return "not_windows"
    user32 = ctypes.windll.user32
    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = ctypes.c_int
        if fn(ctypes.c_void_p(-4)):
            return "per_monitor_v2"
    except (AttributeError, OSError):
        pass
    try:
        shcore = ctypes.windll.shcore
        res = shcore.SetProcessDpiAwareness(2)
        if res == 0:
            return "per_monitor_v1"
    except (AttributeError, OSError):
        pass
    try:
        if user32.SetProcessDPIAware():
            return "system_aware"
    except (AttributeError, OSError):
        pass
    return "unknown"


def _get_process_name(kernel32: Any, wintypes: Any, pid: int) -> str:
    if pid <= 0:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _get_window_dpi(user32: Any, hwnd: int) -> int:
    try:
        fn = user32.GetDpiForWindow
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = ctypes.c_uint
        dpi = int(fn(hwnd))
        if dpi > 0:
            return dpi
    except (AttributeError, OSError):
        pass
    hdc = user32.GetDC(0)
    try:
        return int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)) or 96  # LOGPIXELSX
    finally:
        user32.ReleaseDC(0, hdc)


def _get_monitor_rect(user32: Any, wintypes: Any, hwnd: int) -> Rect | None:
    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    return Rect(int(r.left), int(r.top), int(r.right), int(r.bottom))


def inspect_window(hwnd: int) -> WindowInfo | None:
    """Inspect a single Win32 window handle without modifying its state."""
    user32, _, kernel32, dwmapi, _, wintypes = _setup_win32()
    set_dpi_awareness()
    if not user32.IsWindow(hwnd):
        return None

    pid_dw = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
    pid = int(pid_dw.value)

    tlen = user32.GetWindowTextLengthW(hwnd)
    tbuf = ctypes.create_unicode_buffer(max(1, tlen + 1))
    user32.GetWindowTextW(hwnd, tbuf, len(tbuf))

    cbuf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cbuf, len(cbuf))

    wr = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    wrect = Rect(int(wr.left), int(wr.top), int(wr.right), int(wr.bottom))

    cr = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(cr))
    crect = Rect(int(cr.left), int(cr.top), int(cr.right), int(cr.bottom))

    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))

    er = wintypes.RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(er),
        ctypes.sizeof(er),
    )
    if hr == 0:
        drect = Rect(int(er.left), int(er.top), int(er.right), int(er.bottom))
    else:
        drect = wrect

    dpi = _get_window_dpi(user32, hwnd)
    fg_hwnd = user32.GetForegroundWindow() or 0

    return WindowInfo(
        hwnd=int(hwnd),
        pid=pid,
        process_name=_get_process_name(kernel32, wintypes, pid),
        class_name=cbuf.value,
        title=tbuf.value,
        window_rect=wrect,
        client_rect=crect,
        dwm_rect=drect,
        client_origin_x=int(pt.x),
        client_origin_y=int(pt.y),
        dpi=dpi,
        scale_pct=round(dpi * 100 / 96),
        is_visible=bool(user32.IsWindowVisible(hwnd)),
        is_minimized=bool(user32.IsIconic(hwnd)),
        is_maximized=bool(user32.IsZoomed(hwnd)),
        is_foreground=(int(fg_hwnd) == int(hwnd)),
        monitor_rect=_get_monitor_rect(user32, wintypes, hwnd),
    )


def list_windows(
    *,
    include_hidden: bool = False,
    process_filter: str | None = None,
    title_contains: str | None = None,
    class_filter: str | None = None,
    pid_filter: int | None = None,
    hwnd_filter: int | None = None,
    min_width: int = 0,
    min_height: int = 0,
) -> list[WindowInfo]:
    """Enumerate top-level windows matching optional filters."""
    user32, _, _, _, _, wintypes = _setup_win32()
    set_dpi_awareness()
    results: list[WindowInfo] = []

    if hwnd_filter is not None:
        info = inspect_window(hwnd_filter)
        if info is not None and (include_hidden or info.is_visible):
            results.append(info)
        return _filter_windows(
            results,
            process_filter=process_filter,
            title_contains=title_contains,
            class_filter=class_filter,
            pid_filter=pid_filter,
            min_width=min_width,
            min_height=min_height,
        )

    handles: list[int] = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if include_hidden or user32.IsWindowVisible(hwnd):
            handles.append(int(hwnd))
        return True

    user32.EnumWindows(EnumProc(_callback), 0)
    for hwnd in handles:
        info = inspect_window(hwnd)
        if info is not None:
            results.append(info)

    return _filter_windows(
        results,
        process_filter=process_filter,
        title_contains=title_contains,
        class_filter=class_filter,
        pid_filter=pid_filter,
        min_width=min_width,
        min_height=min_height,
    )


def _filter_windows(
    windows: list[WindowInfo],
    *,
    process_filter: str | None = None,
    title_contains: str | None = None,
    class_filter: str | None = None,
    pid_filter: int | None = None,
    min_width: int = 0,
    min_height: int = 0,
) -> list[WindowInfo]:
    out: list[WindowInfo] = []
    proc_norm = process_filter.lower().removesuffix(".exe") if process_filter else None
    title_norm = title_contains.lower() if title_contains else None
    cls_norm = class_filter.lower() if class_filter else None
    for w in windows:
        if pid_filter is not None and w.pid != pid_filter:
            continue
        if proc_norm is not None:
            wp = w.process_name.lower().removesuffix(".exe")
            if wp != proc_norm:
                continue
        if title_norm is not None and title_norm not in w.title.lower():
            continue
        if cls_norm is not None and w.class_name.lower() != cls_norm:
            continue
        if min_width > 0 and max(w.client_rect.width, w.window_rect.width) < min_width:
            continue
        if min_height > 0 and max(w.client_rect.height, w.window_rect.height) < min_height:
            continue
        out.append(w)
    return out


def analyze_bgra_pixels(bgra: bytes, width: int, height: int, *, sample_target: int = 12000) -> dict[str, Any]:
    """Sample a captured BGRA buffer to detect black, blank, uniform, or edge-truncated images."""
    total_px = width * height
    if width <= 0 or height <= 0 or len(bgra) < total_px * 4:
        return {
            "valid_buffer": False,
            "non_black_ratio": 0.0,
            "unique_colors": 0,
            "mean_luma": 0.0,
            "right_edge_non_black": 0.0,
            "bottom_edge_non_black": 0.0,
            "is_blank_or_black": True,
            "edge_truncated_suspect": False,
        }

    step = max(1, total_px // max(1, sample_target))
    non_black = 0
    sampled = 0
    luma_sum = 0.0
    colors: set[int] = set()
    mv = memoryview(bgra)

    for idx in range(0, total_px, step):
        off = idx * 4
        b, g, r = mv[off], mv[off + 1], mv[off + 2]
        sampled += 1
        if b or g or r:
            non_black += 1
        luma_sum += 0.114 * b + 0.587 * g + 0.299 * r
        # Quantize slightly to avoid false positives from 1-bit dithering on blank canvases
        if len(colors) < 64:
            colors.add(((r >> 2) << 12) | ((g >> 2) << 6) | (b >> 2))

    # Inspect right edge strip (last 4 px) and bottom edge strip (last 4 px) for pure black dead bands
    right_samples = 0
    right_non_black = 0
    x_start = max(0, width - 4)
    y_step = max(1, height // 200)
    for y in range(0, height, y_step):
        for x in range(x_start, width):
            off = (y * width + x) * 4
            right_samples += 1
            if mv[off] or mv[off + 1] or mv[off + 2]:
                right_non_black += 1

    bottom_samples = 0
    bottom_non_black = 0
    y_start = max(0, height - 4)
    x_step = max(1, width // 200)
    for y in range(y_start, height):
        for x in range(0, width, x_step):
            off = (y * width + x) * 4
            bottom_samples += 1
            if mv[off] or mv[off + 1] or mv[off + 2]:
                bottom_non_black += 1

    non_black_ratio = non_black / sampled if sampled else 0.0
    right_ratio = right_non_black / right_samples if right_samples else 0.0
    bottom_ratio = bottom_non_black / bottom_samples if bottom_samples else 0.0
    is_blank = (non_black_ratio < 0.005) or (len(colors) <= 1)
    edge_suspect = (not is_blank) and (right_ratio == 0.0 or bottom_ratio == 0.0)

    return {
        "valid_buffer": True,
        "sampled_pixels": sampled,
        "non_black_ratio": round(non_black_ratio, 4),
        "unique_colors": len(colors),
        "mean_luma": round(luma_sum / sampled, 2) if sampled else 0.0,
        "right_edge_non_black": round(right_ratio, 4),
        "bottom_edge_non_black": round(bottom_ratio, 4),
        "is_blank_or_black": is_blank,
        "edge_truncated_suspect": edge_suspect,
    }


def _crop_bgra(bgra: bytes, src_w: int, src_h: int, left: int, top: int, width: int, height: int) -> bytes:
    """Crop a top-down 32bpp BGRA buffer to exact integer pixel bounds."""
    left = max(0, min(left, src_w))
    top = max(0, min(top, src_h))
    right = max(left, min(left + width, src_w))
    bottom = max(top, min(top + height, src_h))
    out_w = right - left
    out_h = bottom - top
    if out_w <= 0 or out_h <= 0:
        raise CaptureError("invalid_crop", "Computed crop bounds are empty.")
    stride_src = src_w * 4
    stride_dst = out_w * 4
    out = bytearray(stride_dst * out_h)
    mv_src = memoryview(bgra)
    mv_dst = memoryview(out)
    for row in range(out_h):
        s_off = (top + row) * stride_src + left * 4
        d_off = row * stride_dst
        mv_dst[d_off : d_off + stride_dst] = mv_src[s_off : s_off + stride_dst]
    return bytes(out)


def _print_window_to_bgra(
    user32: Any,
    gdi32: Any,
    wintypes: Any,
    hwnd: int,
    width: int,
    height: int,
    flags: int,
) -> tuple[bool, bytes, float]:
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    if width <= 0 or height <= 0 or width > MAX_CAPTURE_DIMENSION or height > MAX_CAPTURE_DIMENSION:
        raise CaptureError(
            "invalid_window_size",
            f"Window dimensions {width}x{height} are outside safe capture bounds.",
            {"width": width, "height": height},
        )

    sdc = user32.GetDC(0)
    if not sdc:
        raise CaptureError("dc_failed", "GetDC(0) returned NULL.")
    mdc = None
    hbmp = None
    old_obj = None
    try:
        mdc = gdi32.CreateCompatibleDC(sdc)
        if not mdc:
            raise CaptureError("dc_failed", "CreateCompatibleDC failed.")
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise CaptureError("bitmap_alloc_failed", f"CreateDIBSection failed for {width}x{height}.")

        old_obj = gdi32.SelectObject(mdc, hbmp)
        t0 = time.perf_counter()
        ok = bool(user32.PrintWindow(hwnd, mdc, flags))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        buf_size = width * height * 4
        raw = ctypes.string_at(bits.value, buf_size) if ok else b""
        return ok, raw, elapsed_ms
    finally:
        if mdc and old_obj:
            gdi32.SelectObject(mdc, old_obj)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if mdc:
            gdi32.DeleteDC(mdc)
        user32.ReleaseDC(0, sdc)


def capture_window_direct(hwnd: int, *, area: str = "client") -> tuple[WindowInfo, PixelFrame]:
    """Capture a specific window directly using PrintWindow without touching focus or desktop."""
    user32, gdi32, _, _, _, wintypes = _setup_win32()
    set_dpi_awareness()

    info = inspect_window(hwnd)
    if info is None:
        raise CaptureError("window_not_found", f"Window handle {hwnd} does not exist.")
    if not info.is_visible:
        raise CaptureError("window_hidden", f"Window {hwnd} is not visible.")
    if info.is_minimized:
        raise CaptureError(
            "window_minimized",
            f"Target window '{info.process_name}' (hwnd={hwnd}) is minimized. "
            "Restore it manually; this tool will not alter window state.",
            {"hwnd": hwnd, "pid": info.pid},
        )
    if area not in {"client", "window"}:
        raise CaptureError("invalid_area", f"Unsupported capture area '{area}'.")

    warnings: list[str] = []
    if area == "client":
        cw, ch = info.client_rect.width, info.client_rect.height
        if cw <= 0 or ch <= 0:
            raise CaptureError("invalid_window_size", f"Client area is empty ({cw}x{ch}).")
        ok, bgra, ms = _print_window_to_bgra(
            user32, gdi32, wintypes, hwnd, cw, ch, PW_CLIENTONLY | PW_RENDERFULLCONTENT
        )
        method = "printwindow_client_fullcontent"
        out_w, out_h = cw, ch
        stats = analyze_bgra_pixels(bgra, out_w, out_h) if ok else {"is_blank_or_black": True}

        if not ok or stats.get("is_blank_or_black"):
            # Fallback to full-window PrintWindow of the SAME hwnd (never desktop!) and crop client area.
            ww, wh = info.window_rect.width, info.window_rect.height
            if ww > 0 and wh > 0:
                ok2, bgra2, ms2 = _print_window_to_bgra(
                    user32, gdi32, wintypes, hwnd, ww, wh, PW_RENDERFULLCONTENT
                )
                if ok2:
                    ox = info.client_origin_x - info.window_rect.left
                    oy = info.client_origin_y - info.window_rect.top
                    if 0 <= ox and 0 <= oy and ox + cw <= ww and oy + ch <= wh:
                        cropped = _crop_bgra(bgra2, ww, wh, ox, oy, cw, ch)
                        stats2 = analyze_bgra_pixels(cropped, cw, ch)
                        if not stats2.get("is_blank_or_black"):
                            bgra, ms, stats = cropped, ms2, stats2
                            method = "printwindow_window_cropped_client"
                            warnings.append("client_flag_fallback_to_window_crop")
                        else:
                            stats = stats2
                    else:
                        warnings.append("client_offset_out_of_window_bounds")
    else:
        out_w, out_h = info.window_rect.width, info.window_rect.height
        ok, bgra, ms = _print_window_to_bgra(
            user32, gdi32, wintypes, hwnd, out_w, out_h, PW_RENDERFULLCONTENT
        )
        method = "printwindow_window_fullcontent"
        stats = analyze_bgra_pixels(bgra, out_w, out_h) if ok else {"is_blank_or_black": True}

    if not ok:
        raise CaptureError(
            "printwindow_failed",
            f"PrintWindow failed for hwnd={hwnd} ({info.process_name}).",
            {"hwnd": hwnd, "pid": info.pid, "method": method},
        )
    if stats.get("is_blank_or_black"):
        raise CaptureError(
            "blank_or_black_capture",
            f"Captured frame for hwnd={hwnd} is blank or nearly all black.",
            {"hwnd": hwnd, "pid": info.pid, "pixel_stats": stats},
        )
    if stats.get("edge_truncated_suspect"):
        warnings.append("edge_truncated_suspect")

    # Verify the window wasn't closed or minimized mid-capture
    if not user32.IsWindow(hwnd):
        raise CaptureError("window_closed_during_capture", "Target window closed during capture.")
    if user32.IsIconic(hwnd):
        raise CaptureError("window_minimized_during_capture", "Target window minimized during capture.")

    return info, PixelFrame(
        width=out_w,
        height=out_h,
        bgra=bgra,
        capture_method=method,
        capture_ms=round(ms, 2),
        pixel_stats=stats,
        warnings=warnings,
    )


def get_process_resource_stats() -> dict[str, int]:
    """Return current process GDI objects, USER objects, and working-set bytes (Windows)."""
    if not is_windows():
        return {}
    user32, _, kernel32, _, psapi, wintypes = _setup_win32()
    proc = kernel32.GetCurrentProcess()
    gdi_objs = int(user32.GetGuiResources(proc, GR_GDIOBJECTS))
    user_objs = int(user32.GetGuiResources(proc, GR_USEROBJECTS))

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    rss = 0
    if psapi.GetProcessMemoryInfo(proc, ctypes.byref(pmc), pmc.cb):
        rss = int(pmc.WorkingSetSize)
    return {"gdi_objects": gdi_objs, "user_objects": user_objs, "working_set_bytes": rss}


def run_capture_subprocess(
    cli_script: Path,
    args: list[str],
    timeout_seconds: float,
) -> dict[str, Any]:
    """Run a capture operation in a short-lived worker subprocess to enforce a hard kill timeout."""
    cmd = [sys.executable, str(cli_script), *args]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(0.5, timeout_seconds),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CaptureError(
            "capture_timeout",
            f"Window capture timed out after {timeout_seconds:.1f}s.",
            {"timeout_seconds": timeout_seconds},
        ) from exc

    raw = (proc.stdout or "").strip()
    if not raw:
        raise CaptureError(
            "worker_empty_output",
            f"Capture worker exited with code {proc.returncode} and empty output.",
            {"returncode": proc.returncode, "stderr": (proc.stderr or "")[:400]},
        )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CaptureError(
            "worker_invalid_json",
            "Capture worker returned malformed JSON.",
            {"returncode": proc.returncode, "snippet": raw[:300]},
        ) from exc
    if not isinstance(payload, dict):
        raise CaptureError("worker_invalid_json", "Capture worker returned non-object JSON.")
    return payload
