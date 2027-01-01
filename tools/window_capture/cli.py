"""Unified CLI for optional external window capture (zero PYTHONPATH required).

Visual-first, zero dependency on OpenBar HTTP/MCP, compact low-token output by default.

Usage:
  python tools/window_capture/cli.py probe --json
  python tools/window_capture/cli.py windows --app openbar --json
  python tools/window_capture/cli.py capture --app openbar --mode standard --json
  python tools/window_capture/cli.py capture --app openbar --mode hd --json
  python tools/window_capture/cli.py capture --app openbar --mode region --region 0,0,0.5,0.5 --json
  python tools/window_capture/cli.py cleanup --json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# Support direct execution (`python tools/window_capture/cli.py`) without PYTHONPATH
if __package__ in {None, ""}:
    _REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)

from tools.window_capture import __version__
from tools.window_capture.image_ops import (
    DEFAULT_TTL_MINUTES,
    cleanup_managed_temp_dir,
    get_default_temp_dir,
    make_output_path,
    parse_mask_region,
    parse_region,
    process_and_save_bgra,
)
from tools.window_capture.openbar import (
    MODE_PROFILES,
    find_openbar_windows,
    select_generic_window,
    select_openbar_window,
)
from tools.window_capture.win_capture import (
    CaptureError,
    capture_window_direct,
    ensure_windows,
    is_windows,
    list_windows,
    run_capture_subprocess,
    set_dpi_awareness,
)


def _emit(payload: dict[str, Any], *, as_json: bool = True) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        if payload.get("ok"):
            if "path" in payload:
                print(
                    f"OK {payload['width']}x{payload['height']} {payload['format']} "
                    f"-> {payload['path']}"
                )
            else:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR [{payload.get('error')}]: {payload.get('message')}", file=sys.stderr)


def _load_privacy_config(config_path: str | None, app: str) -> dict[str, Any]:
    """Load optional out-of-repo privacy config (crop_region / mask_regions / region_unit)."""
    if not config_path:
        return {}
    p = Path(config_path).expanduser()
    if not p.is_file():
        raise CaptureError("privacy_config_not_found", f"Privacy config file not found: {p}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CaptureError("privacy_config_invalid", f"Failed to parse privacy config: {exc}") from exc
    if not isinstance(raw, dict):
        raise CaptureError("privacy_config_invalid", "Privacy config must be a JSON object.")
    entry = raw.get(app) if isinstance(raw.get(app), dict) else raw
    if not isinstance(entry, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(entry.get("crop_region"), str) and entry["crop_region"].strip():
        out["crop_region"] = entry["crop_region"].strip()
    if isinstance(entry.get("region_unit"), str) and entry["region_unit"] in {"ratio", "px"}:
        out["region_unit"] = entry["region_unit"]
    masks = entry.get("mask_regions")
    if isinstance(masks, list):
        out["mask_regions"] = [str(m).strip() for m in masks if isinstance(m, str) and m.strip()]
    return out


def _cmd_probe(_args: argparse.Namespace) -> dict[str, Any]:
    if not is_windows():
        return {
            "ok": False,
            "error": "platform_unsupported",
            "message": f"Window capture requires Windows; current platform is '{sys.platform}'.",
            "platform": sys.platform,
            "version": __version__,
        }
    dpi_mode = set_dpi_awareness()
    openbar_wins = find_openbar_windows()
    return {
        "ok": True,
        "version": __version__,
        "platform": sys.platform,
        "dpi_awareness": dpi_mode,
        "capture_backend": "win32_printwindow",
        "image_backend": "windows_gdiplus",
        "external_pip_deps": False,
        "temp_cleanup_mode": "opportunistic_on_capture_or_manual_cleanup",
        "temp_dir": str(get_default_temp_dir()),
        "openbar_windows": [
            {
                "hwnd": w.hwnd,
                "pid": w.pid,
                "title": w.title,
                "client_size": f"{w.client_rect.width}x{w.client_rect.height}",
                "scale_pct": w.scale_pct,
                "is_minimized": w.is_minimized,
                "is_maximized": w.is_maximized,
                "is_foreground": w.is_foreground,
            }
            for w in openbar_wins
        ],
    }


def _cmd_windows(args: argparse.Namespace) -> dict[str, Any]:
    ensure_windows()
    if args.app == "openbar":
        wins = find_openbar_windows(hwnd=args.hwnd, pid=args.pid, title_contains=args.title)
    else:
        wins = list_windows(
            include_hidden=False,
            hwnd_filter=args.hwnd,
            pid_filter=args.pid,
            process_filter=args.process,
            title_contains=args.title,
            min_width=100 if args.hwnd is None else 0,
            min_height=80 if args.hwnd is None else 0,
        )
    return {
        "ok": True,
        "count": len(wins),
        "windows": [w.to_public_dict() for w in wins],
    }


def _execute_capture_in_process(args: argparse.Namespace) -> dict[str, Any]:
    ensure_windows()
    t_total = time.perf_counter()

    if args.mode == "region" and not args.region:
        raise CaptureError("missing_region", "--mode region requires --region x0,y0,x1,y1.")

    priv_cfg = _load_privacy_config(args.privacy_config, args.app)
    region_unit = args.region_unit or priv_cfg.get("region_unit", "ratio")
    cli_masks = list(args.mask or [])
    cfg_masks = list(priv_cfg.get("mask_regions") or [])
    effective_masks = cli_masks or cfg_masks
    effective_crop = args.region or priv_cfg.get("crop_region")

    # Enforce conservative chart-only guard: never silently return an unmasked full window
    # when the caller explicitly requested chart-only isolation without rules.
    if args.privacy_profile == "chart-only" and not effective_crop and not effective_masks:
        raise CaptureError(
            "privacy_profile_unconfigured",
            "chart-only profile requires --region, --mask, or --privacy-config; "
            "refusing to return an unmasked full window. Pass --privacy-profile full-window "
            "if the entire target window is authorized.",
        )

    if args.app == "openbar":
        target = select_openbar_window(hwnd=args.hwnd, pid=args.pid, title_contains=args.title)
    else:
        target = select_generic_window(
            hwnd=args.hwnd,
            pid=args.pid,
            process=args.process,
            title_contains=args.title,
        )

    info, frame = capture_window_direct(target.hwnd, area=args.area)

    profile = MODE_PROFILES[args.mode]
    fmt = (args.format or profile["format"]).lower()
    quality = args.quality if args.quality is not None else int(profile["quality"])
    max_width = args.max_width if args.max_width is not None else profile["max_width"]

    crop_rect = None
    crop_policy = f"full_{args.area}_area"
    if effective_crop:
        crop_rect = parse_region(effective_crop, frame.width, frame.height, unit=region_unit)
        crop_policy = "user_region" if args.region else "privacy_config_crop"

    mask_rects = [
        parse_mask_region(m, frame.width, frame.height, unit=region_unit)
        for m in effective_masks
    ]

    using_default_temp = args.out_dir is None
    out_dir = get_default_temp_dir() if using_default_temp else Path(args.out_dir).expanduser()
    if args.out_file:
        out_path = Path(args.out_file).expanduser()
    else:
        out_path = make_output_path(out_dir, args.app, args.mode, fmt)

    saved = process_and_save_bgra(
        frame.bgra,
        frame.width,
        frame.height,
        out_path,
        fmt=fmt,
        quality=quality,
        crop_rect=crop_rect,
        mask_rects=mask_rects or None,
        max_width=max_width,
        max_height=args.max_height,
    )

    cleaned = 0
    if using_default_temp and not args.no_cleanup:
        c_res = cleanup_managed_temp_dir(out_dir, ttl_minutes=args.keep_ttl_minutes)
        cleaned = int(c_res.get("deleted_count", 0))

    captured_at = datetime.now().astimezone().isoformat(timespec="seconds")
    total_ms = (time.perf_counter() - t_total) * 1000.0
    notes: list[str] = list(frame.warnings)
    if args.app == "openbar" and crop_policy == "full_client_area" and not mask_rects:
        notes.append("may_include_tabs_or_overlays")

    # Compact low-token output by default (~240-320 chars); full diagnostics behind --verbose.
    if not args.verbose:
        compact: dict[str, Any] = {
            "ok": True,
            "mode": args.mode,
            "path": saved["path"],
            "format": saved["format"],
            "width": saved["width"],
            "height": saved["height"],
            "captured_at": captured_at,
            "time_basis": "local_clock_only",
        }
        if mask_rects:
            compact["masked"] = len(mask_rects)
        if notes:
            compact["notes"] = notes
        return compact

    return {
        "ok": True,
        "app": args.app,
        "mode": args.mode,
        "path": saved["path"],
        "format": saved["format"],
        "width": saved["width"],
        "height": saved["height"],
        "source_width": frame.width,
        "source_height": frame.height,
        "file_bytes": saved["file_bytes"],
        "captured_at": captured_at,
        "time_basis": "local_capture_time_only",
        "capture_method": frame.capture_method,
        "privacy_profile": args.privacy_profile,
        "crop_policy": crop_policy,
        "crop_rect": saved["crop_rect"],
        "masked_count": len(mask_rects),
        "elapsed_ms": round(total_ms, 1),
        "printwindow_ms": frame.capture_ms,
        "encode_ms": saved["encode_ms"],
        "window": {
            "hwnd": info.hwnd,
            "pid": info.pid,
            "process_name": info.process_name,
            "title": info.title,
            "dpi": info.dpi,
            "scale_pct": info.scale_pct,
            "is_maximized": info.is_maximized,
            "is_foreground": info.is_foreground,
        },
        "temp_cleanup_mode": "opportunistic_on_capture_or_manual_cleanup",
        "temp_cleaned_count": cleaned,
        "notes": notes + ["captured_at_is_local_clock_not_market_or_replay_time"],
    }


def _cmd_capture(args: argparse.Namespace) -> dict[str, Any]:
    ensure_windows()
    if args.in_process or args.timeout <= 0:
        return _execute_capture_in_process(args)

    # Re-invoke self with --in-process so a hung target UI thread can be killed cleanly at timeout.
    worker_args = [
        "capture",
        "--app",
        args.app,
        "--mode",
        args.mode,
        "--area",
        args.area,
        "--privacy-profile",
        args.privacy_profile,
        "--keep-ttl-minutes",
        str(args.keep_ttl_minutes),
        "--in-process",
        "--json",
    ]
    if args.region_unit is not None:
        worker_args += ["--region-unit", args.region_unit]
    if args.hwnd is not None:
        worker_args += ["--hwnd", str(args.hwnd)]
    if args.pid is not None:
        worker_args += ["--pid", str(args.pid)]
    if args.process is not None:
        worker_args += ["--process", args.process]
    if args.title is not None:
        worker_args += ["--title", args.title]
    if args.region is not None:
        worker_args += ["--region", args.region]
    for m in args.mask or []:
        worker_args += ["--mask", m]
    if args.privacy_config is not None:
        worker_args += ["--privacy-config", args.privacy_config]
    if args.format is not None:
        worker_args += ["--format", args.format]
    if args.quality is not None:
        worker_args += ["--quality", str(args.quality)]
    if args.max_width is not None:
        worker_args += ["--max-width", str(args.max_width)]
    if args.max_height is not None:
        worker_args += ["--max-height", str(args.max_height)]
    if args.out_dir is not None:
        worker_args += ["--out-dir", args.out_dir]
    if args.out_file is not None:
        worker_args += ["--out-file", args.out_file]
    if args.no_cleanup:
        worker_args.append("--no-cleanup")
    if args.verbose:
        worker_args.append("--verbose")
    return run_capture_subprocess(Path(__file__).resolve(), worker_args, args.timeout)


def _cmd_cleanup(args: argparse.Namespace) -> dict[str, Any]:
    target = Path(args.dir).expanduser() if args.dir else get_default_temp_dir()
    res = cleanup_managed_temp_dir(target, ttl_minutes=args.ttl_minutes)
    return {"ok": True, **res}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="window_capture",
        description="Optional zero-dependency Windows background window capture CLI (PrintWindow + GDI+).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    sp_probe = sub.add_parser("probe", help="Check platform support and detect OpenBar windows without capturing.")
    sp_probe.add_argument("--json", action="store_true", help="Emit JSON output.")

    sp_win = sub.add_parser("windows", help="List matching visible windows (metadata only).")
    sp_win.add_argument("--app", choices=["openbar", "window"], default="openbar")
    sp_win.add_argument("--hwnd", type=int)
    sp_win.add_argument("--pid", type=int)
    sp_win.add_argument("--process")
    sp_win.add_argument("--title")
    sp_win.add_argument("--json", action="store_true")

    sp_cap = sub.add_parser("capture", help="Capture one target window image without activating it.")
    sp_cap.add_argument("--app", choices=["openbar", "window"], default="openbar")
    sp_cap.add_argument("--mode", choices=["standard", "hd", "region", "raw"], default="standard")
    sp_cap.add_argument("--area", choices=["client", "window"], default="client")
    sp_cap.add_argument("--hwnd", type=int)
    sp_cap.add_argument("--pid", type=int)
    sp_cap.add_argument("--process")
    sp_cap.add_argument("--title")
    sp_cap.add_argument("--region", help="Crop region x0,y0,x1,y1 from original full-res frame.")
    sp_cap.add_argument("--region-unit", choices=["ratio", "px"], default=None)
    sp_cap.add_argument("--mask", action="append", help="Privacy mask region x0,y0,x1,y1 (repeatable).")
    sp_cap.add_argument(
        "--privacy-profile",
        choices=["full-window", "chart-only"],
        default="full-window",
        help="chart-only refuses unmasked full-window output without --region/--mask/--privacy-config.",
    )
    sp_cap.add_argument("--privacy-config", help="Optional out-of-repo JSON file defining crop/mask rules.")
    sp_cap.add_argument("--format", choices=["png", "jpeg", "jpg"])
    sp_cap.add_argument("--quality", type=int, help="JPEG quality 1-100.")
    sp_cap.add_argument("--max-width", type=int)
    sp_cap.add_argument("--max-height", type=int)
    sp_cap.add_argument("--out-dir")
    sp_cap.add_argument("--out-file")
    sp_cap.add_argument("--timeout", type=float, default=10.0, help="Hard subprocess timeout in seconds.")
    sp_cap.add_argument("--keep-ttl-minutes", type=float, default=DEFAULT_TTL_MINUTES)
    sp_cap.add_argument("--no-cleanup", action="store_true")
    sp_cap.add_argument("--verbose", action="store_true", help="Include full window/timing diagnostics.")
    sp_cap.add_argument("--in-process", action="store_true", help=argparse.SUPPRESS)
    sp_cap.add_argument("--json", action="store_true")

    sp_clean = sub.add_parser("cleanup", help="Remove expired managed temp captures only.")
    sp_clean.add_argument("--dir")
    sp_clean.add_argument("--ttl-minutes", type=float, default=DEFAULT_TTL_MINUTES)
    sp_clean.add_argument("--json", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))
    try:
        if args.command == "probe":
            res = _cmd_probe(args)
        elif args.command == "windows":
            res = _cmd_windows(args)
        elif args.command == "capture":
            res = _cmd_capture(args)
        elif args.command == "cleanup":
            res = _cmd_cleanup(args)
        else:
            raise CaptureError("unknown_command", f"Unknown command: {args.command}")
        _emit(res, as_json=as_json)
        return 0 if res.get("ok") else 1
    except CaptureError as exc:
        _emit(
            {
                "ok": False,
                "error": exc.code,
                "message": exc.message,
                **({"details": exc.details} if exc.details else {}),
            },
            as_json=as_json,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
