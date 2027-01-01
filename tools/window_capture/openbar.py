"""OpenBar window adapter for the generic Windows window capture utility.

Does not modify OpenBar, call OpenBar MCP/HTTP endpoints, or assume a fixed pane count/symbol/layout.
"""
from __future__ import annotations

from typing import Any

from .win_capture import CaptureError, WindowInfo, list_windows

OPENBAR_PROCESS_NAMES = {"openbar.exe", "openbar"}
OPENBAR_MIN_WIDTH = 200
OPENBAR_MIN_HEIGHT = 150

# Conservative default profiles (tuned after 4K real-world visual quality benchmark; can be overridden via CLI).
MODE_PROFILES: dict[str, dict[str, Any]] = {
    "standard": {"max_width": 1920, "format": "png", "quality": 92},
    "hd": {"max_width": 2560, "format": "png", "quality": 95},
    "raw": {"max_width": None, "format": "png", "quality": 100},
    "region": {"max_width": 1920, "format": "png", "quality": 95},
}


def find_openbar_windows(
    *,
    hwnd: int | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
) -> list[WindowInfo]:
    """Find visible top-level OpenBar main windows."""
    candidates = list_windows(
        include_hidden=False,
        process_filter="OpenBar" if hwnd is None else None,
        title_contains=title_contains,
        pid_filter=pid,
        hwnd_filter=hwnd,
    )
    if hwnd is not None:
        return [
            w
            for w in candidates
            if (
                w.process_name.lower() in OPENBAR_PROCESS_NAMES
                or (not w.process_name and w.class_name == "MyGoWindow" and "openbar" in w.title.lower())
            )
        ]

    # Exclude tiny helper/popup windows belonging to OpenBar
    matched = [
        w
        for w in candidates
        if w.is_minimized or (w.window_rect.width >= OPENBAR_MIN_WIDTH and w.window_rect.height >= OPENBAR_MIN_HEIGHT)
    ]
    if not matched and not pid:
        # Fallback if QueryFullProcessImageNameW is denied by OS privilege boundary
        fallback = list_windows(
            include_hidden=False,
            class_filter="MyGoWindow",
            title_contains=title_contains or "OpenBar",
            min_width=OPENBAR_MIN_WIDTH,
            min_height=OPENBAR_MIN_HEIGHT,
        )
        matched = [w for w in fallback if not w.process_name]
    return matched


def select_openbar_window(
    *,
    hwnd: int | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
) -> WindowInfo:
    """Resolve an unambiguous OpenBar target window or raise a structured error."""
    matches = find_openbar_windows(hwnd=hwnd, pid=pid, title_contains=title_contains)
    if not matches:
        raise CaptureError(
            "window_not_found",
            "No matching OpenBar window was found. Make sure OpenBar is running.",
            {"app": "openbar", "hwnd": hwnd, "pid": pid, "title": title_contains},
        )
    if len(matches) > 1:
        raise CaptureError(
            "ambiguous_target_window",
            f"Found {len(matches)} OpenBar windows; specify --hwnd, --pid, or --title to disambiguate.",
            {
                "app": "openbar",
                "candidates": [
                    {
                        "hwnd": w.hwnd,
                        "pid": w.pid,
                        "title": w.title,
                        "size": f"{w.client_rect.width}x{w.client_rect.height}",
                        "is_foreground": w.is_foreground,
                        "is_minimized": w.is_minimized,
                    }
                    for w in matches
                ],
            },
        )
    return matches[0]


def select_generic_window(
    *,
    hwnd: int | None = None,
    pid: int | None = None,
    process: str | None = None,
    title_contains: str | None = None,
) -> WindowInfo:
    """Resolve an unambiguous generic window target."""
    if hwnd is None and pid is None and not process and not title_contains:
        raise CaptureError(
            "missing_target_selector",
            "Generic window capture requires at least one of --hwnd, --pid, --process, or --title.",
        )
    matches = list_windows(
        include_hidden=False,
        hwnd_filter=hwnd,
        pid_filter=pid,
        process_filter=process,
        title_contains=title_contains,
        min_width=100 if hwnd is None else 0,
        min_height=80 if hwnd is None else 0,
    )
    if not matches:
        raise CaptureError(
            "window_not_found",
            "No matching visible window was found.",
            {"hwnd": hwnd, "pid": pid, "process": process, "title": title_contains},
        )
    if len(matches) > 1:
        raise CaptureError(
            "ambiguous_target_window",
            f"Found {len(matches)} matching windows; specify --hwnd or --pid to disambiguate.",
            {
                "candidates": [
                    {
                        "hwnd": w.hwnd,
                        "pid": w.pid,
                        "process_name": w.process_name,
                        "title": w.title,
                        "size": f"{w.client_rect.width}x{w.client_rect.height}",
                        "is_foreground": w.is_foreground,
                        "is_minimized": w.is_minimized,
                    }
                    for w in matches
                ]
            },
        )
    return matches[0]
