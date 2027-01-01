"""GDI+ image cropping, high-quality scaling, PNG/JPEG encoding, and safe temp-file management.

Uses built-in Windows gdiplus.dll via ctypes (zero pip dependencies).
Only cleans up expired temporary files matching this tool's strict filename pattern inside its own temp dir.
"""
from __future__ import annotations

import ctypes
import os
import re
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .win_capture import CaptureError, ensure_windows

PIXEL_FORMAT_32BPP_RGB = 0x00022009
INTERPOLATION_HIGH_QUALITY_BICUBIC = 7
PIXEL_OFFSET_HIGH_QUALITY = 4
SMOOTHING_HIGH_QUALITY = 4
UNIT_PIXEL = 2
ENCODER_PARAM_TYPE_LONG = 4

DEFAULT_TEMP_DIR_NAME = "lindy_window_capture"
DEFAULT_TTL_MINUTES = 120
MANAGED_FILE_RE = re.compile(r"^lwc_[a-z0-9_-]+_\d{8}T\d{6}_[0-9a-f]{8}\.(png|jpg|jpeg)$")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", ctypes.c_int),
        ("SuppressExternalCodecs", ctypes.c_int),
    ]


class _EncoderParameter(ctypes.Structure):
    _fields_ = [
        ("Guid", _GUID),
        ("NumberOfValues", ctypes.c_ulong),
        ("Type", ctypes.c_ulong),
        ("Value", ctypes.c_void_p),
    ]


class _EncoderParameters(ctypes.Structure):
    _fields_ = [
        ("Count", ctypes.c_uint),
        ("Parameter", _EncoderParameter * 1),
    ]


_PNG_CLSID = _GUID(0x557CF406, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
_JPEG_CLSID = _GUID(0x557CF401, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
# DEFINE_GUID(EncoderQuality, 0x1d5be4b5, 0xfa4a, 0x452d, 0x9c, 0xdd, 0x5d, 0xb3, 0x51, 0x05, 0xe7, 0xeb)
_ENCODER_QUALITY = _GUID(
    0x1D5BE4B5, 0xFA4A, 0x452D, (ctypes.c_ubyte * 8)(0x9C, 0xDD, 0x5D, 0xB3, 0x51, 0x05, 0xE7, 0xEB)
)


def parse_region(
    spec: str,
    src_width: int,
    src_height: int,
    *,
    unit: str = "ratio",
) -> tuple[int, int, int, int]:
    """Parse 'x0,y0,x1,y1' into clamped pixel (left, top, width, height) from original frame."""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise CaptureError("invalid_region", "Region must be formatted as x0,y0,x1,y1.")
    try:
        vals = [float(p) for p in parts]
    except ValueError as exc:
        raise CaptureError("invalid_region", "Region values must be numeric.") from exc

    x0, y0, x1, y1 = vals
    if unit == "ratio":
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise CaptureError("invalid_region", "Ratio region requires 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1.")
        left = int(round(x0 * src_width))
        top = int(round(y0 * src_height))
        right = int(round(x1 * src_width))
        bottom = int(round(y1 * src_height))
    elif unit == "px":
        left = int(round(x0))
        top = int(round(y0))
        right = int(round(x1))
        bottom = int(round(y1))
        if not (0 <= left < right <= src_width and 0 <= top < bottom <= src_height):
            raise CaptureError(
                "invalid_region",
                f"Pixel region {left},{top},{right},{bottom} is outside {src_width}x{src_height}.",
            )
    else:
        raise CaptureError("invalid_region_unit", f"Unsupported region unit '{unit}'. Use 'ratio' or 'px'.")

    cw, ch = right - left, bottom - top
    if cw < 16 or ch < 16:
        raise CaptureError("invalid_region", f"Cropped region {cw}x{ch} is too small (minimum 16x16).")
    return left, top, cw, ch


def compute_scaled_size(
    src_w: int,
    src_h: int,
    *,
    max_width: int | None = None,
    max_height: int | None = None,
) -> tuple[int, int]:
    """Compute aspect-ratio-preserving target dimensions without ever upscaling."""
    scale = 1.0
    if max_width is not None and max_width > 0 and src_w > max_width:
        scale = min(scale, max_width / src_w)
    if max_height is not None and max_height > 0 and src_h > max_height:
        scale = min(scale, max_height / src_h)
    dst_w = max(1, int(round(src_w * scale)))
    dst_h = max(1, int(round(src_h * scale)))
    return dst_w, dst_h


def get_default_temp_dir() -> Path:
    return Path(tempfile.gettempdir()) / DEFAULT_TEMP_DIR_NAME


def make_output_path(
    out_dir: Path,
    app: str,
    mode: str,
    fmt: str,
) -> Path:
    safe_app = re.sub(r"[^a-z0-9_-]", "_", app.lower())[:24] or "win"
    safe_mode = re.sub(r"[^a-z0-9_-]", "_", mode.lower())[:16] or "std"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    ext = "jpg" if fmt.lower() in {"jpg", "jpeg"} else "png"
    uid = uuid.uuid4().hex[:8]
    return out_dir / f"lwc_{safe_app}_{safe_mode}_{ts}_{uid}.{ext}"


def cleanup_managed_temp_dir(
    temp_dir: Path | None = None,
    *,
    ttl_minutes: float = DEFAULT_TTL_MINUTES,
) -> dict[str, Any]:
    """Delete ONLY expired files matching MANAGED_FILE_RE inside the tool's temp dir."""
    target = temp_dir if temp_dir is not None else get_default_temp_dir()
    if not target.exists() or not target.is_dir():
        return {"dir": str(target), "deleted_count": 0, "deleted_bytes": 0, "skipped_count": 0}
    if target.is_symlink():
        return {"dir": str(target), "deleted_count": 0, "deleted_bytes": 0, "skipped_count": 0, "skipped_reason": "symlink_dir"}

    cutoff = time.time() - max(0.0, ttl_minutes) * 60.0
    deleted = 0
    deleted_bytes = 0
    skipped = 0
    for entry in target.iterdir():
        try:
            if entry.is_symlink() or not entry.is_file():
                skipped += 1
                continue
            if not MANAGED_FILE_RE.match(entry.name):
                skipped += 1
                continue
            st = entry.stat()
            if st.st_mtime < cutoff:
                entry.unlink()
                deleted += 1
                deleted_bytes += st.st_size
        except OSError:
            skipped += 1
    return {
        "dir": str(target),
        "deleted_count": deleted,
        "deleted_bytes": deleted_bytes,
        "skipped_count": skipped,
        "ttl_minutes": ttl_minutes,
    }


def _configure_gdiplus() -> Any:
    ensure_windows()
    gp = ctypes.windll.gdiplus
    gp.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_GdiplusStartupInput), ctypes.c_void_p]
    gp.GdiplusStartup.restype = ctypes.c_int
    gp.GdiplusShutdown.argtypes = [ctypes.c_size_t]
    gp.GdiplusShutdown.restype = None

    gp.GdipCreateBitmapFromScan0.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    gp.GdipCreateBitmapFromScan0.restype = ctypes.c_int
    gp.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gp.GdipGetImageGraphicsContext.restype = ctypes.c_int
    gp.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
    gp.GdipDeleteGraphics.restype = ctypes.c_int
    gp.GdipDisposeImage.argtypes = [ctypes.c_void_p]
    gp.GdipDisposeImage.restype = ctypes.c_int
    gp.GdipSetInterpolationMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gp.GdipSetInterpolationMode.restype = ctypes.c_int
    gp.GdipSetPixelOffsetMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gp.GdipSetPixelOffsetMode.restype = ctypes.c_int
    gp.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gp.GdipSetSmoothingMode.restype = ctypes.c_int
    gp.GdipCreateSolidFill.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    gp.GdipCreateSolidFill.restype = ctypes.c_int
    gp.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
    gp.GdipDeleteBrush.restype = ctypes.c_int
    gp.GdipFillRectangleI.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
    ]
    gp.GdipFillRectangleI.restype = ctypes.c_int
    gp.GdipDrawImageRectRectI.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    gp.GdipDrawImageRectRectI.restype = ctypes.c_int
    gp.GdipSaveImageToFile.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(_GUID), ctypes.c_void_p]
    gp.GdipSaveImageToFile.restype = ctypes.c_int
    return gp


def parse_mask_region(
    spec: str,
    src_width: int,
    src_height: int,
    *,
    unit: str = "ratio",
) -> tuple[int, int, int, int]:
    """Parse a privacy mask region 'x0,y0,x1,y1' into clamped pixel (left, top, width, height)."""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise CaptureError("invalid_mask", "Mask region must be formatted as x0,y0,x1,y1.")
    try:
        x0, y0, x1, y1 = [float(p) for p in parts]
    except ValueError as exc:
        raise CaptureError("invalid_mask", "Mask region values must be numeric.") from exc

    if unit == "ratio":
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise CaptureError("invalid_mask", "Ratio mask requires 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1.")
        left = int(round(x0 * src_width))
        top = int(round(y0 * src_height))
        right = int(round(x1 * src_width))
        bottom = int(round(y1 * src_height))
    elif unit == "px":
        left = int(round(x0))
        top = int(round(y0))
        right = int(round(x1))
        bottom = int(round(y1))
        if not (0 <= left < right <= src_width and 0 <= top < bottom <= src_height):
            raise CaptureError(
                "invalid_mask",
                f"Pixel mask {left},{top},{right},{bottom} is outside {src_width}x{src_height}.",
            )
    else:
        raise CaptureError("invalid_region_unit", f"Unsupported mask unit '{unit}'. Use 'ratio' or 'px'.")
    return left, top, max(1, right - left), max(1, bottom - top)


def apply_privacy_masks_bgra(
    bgra: bytes,
    src_w: int,
    src_h: int,
    mask_rects: list[tuple[int, int, int, int]],
    *,
    fill_bgr: tuple[int, int, int] = (24, 24, 28),
) -> bytes:
    """Apply solid opaque privacy masks directly on a raw 32bpp BGRA buffer (cross-platform, zero deps)."""
    if not mask_rects:
        return bgra
    out = bytearray(bgra)
    fill_px = bytes((fill_bgr[0], fill_bgr[1], fill_bgr[2], 255))
    stride = src_w * 4
    for left, top, mw, mh in mask_rects:
        x0 = max(0, min(left, src_w))
        y0 = max(0, min(top, src_h))
        x1 = max(x0, min(left + mw, src_w))
        y1 = max(y0, min(top + mh, src_h))
        row_bytes = fill_px * (x1 - x0)
        if not row_bytes:
            continue
        for y in range(y0, y1):
            off = y * stride + x0 * 4
            out[off : off + len(row_bytes)] = row_bytes
    return bytes(out)


def process_and_save_bgra(
    bgra: bytes,
    src_w: int,
    src_h: int,
    out_path: Path,
    *,
    fmt: str = "png",
    quality: int = 90,
    crop_rect: tuple[int, int, int, int] | None = None,
    mask_rects: list[tuple[int, int, int, int]] | None = None,
    max_width: int | None = None,
    max_height: int | None = None,
) -> dict[str, Any]:
    """Apply local privacy masks, crop from raw original BGRA buffer, scale smoothly, and atomically save PNG/JPEG."""
    gp = _configure_gdiplus()
    norm_fmt = "jpeg" if fmt.lower() in {"jpg", "jpeg"} else "png"
    if norm_fmt not in {"png", "jpeg"}:
        raise CaptureError("invalid_format", f"Unsupported image format '{fmt}'.")
    quality = max(1, min(100, int(quality)))

    if mask_rects:
        bgra = apply_privacy_masks_bgra(bgra, src_w, src_h, mask_rects)

    if crop_rect is not None:
        cx, cy, cw, ch = crop_rect
    else:
        cx, cy, cw, ch = 0, 0, src_w, src_h
    dst_w, dst_h = compute_scaled_size(cw, ch, max_width=max_width, max_height=max_height)

    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CaptureError("write_failed", f"Cannot create output directory: {exc}") from exc

    tmp_path = out_path.with_name(f".{out_path.name}.{uuid.uuid4().hex[:6]}.tmp")
    token = ctypes.c_size_t()
    startup_in = _GdiplusStartupInput(1, None, 0, 0)
    t0 = time.perf_counter()
    if gp.GdiplusStartup(ctypes.byref(token), ctypes.byref(startup_in), None) != 0:
        raise CaptureError("gdiplus_init_failed", "GdiplusStartup failed.")

    src_bmp = ctypes.c_void_p()
    dst_bmp = ctypes.c_void_p()
    gfx = ctypes.c_void_p()
    # Use a zero-copy ctypes view over immutable `bytes` to avoid 32 MB copies and ctypes.cast ref cycles.
    src_ptr = ctypes.c_char_p(bgra)
    try:
        st = gp.GdipCreateBitmapFromScan0(
            src_w,
            src_h,
            src_w * 4,
            PIXEL_FORMAT_32BPP_RGB,
            src_ptr,
            ctypes.byref(src_bmp),
        )
        if st != 0 or not src_bmp.value:
            raise CaptureError("gdiplus_error", f"GdipCreateBitmapFromScan0(src) failed with status {st}.")

        target_bmp = src_bmp
        if (cx, cy, cw, ch) != (0, 0, src_w, src_h) or (dst_w, dst_h) != (cw, ch):
            st = gp.GdipCreateBitmapFromScan0(
                dst_w,
                dst_h,
                0,
                PIXEL_FORMAT_32BPP_RGB,
                None,
                ctypes.byref(dst_bmp),
            )
            if st != 0 or not dst_bmp.value:
                raise CaptureError("gdiplus_error", f"GdipCreateBitmapFromScan0(dst) failed with status {st}.")
            st = gp.GdipGetImageGraphicsContext(dst_bmp, ctypes.byref(gfx))
            if st != 0 or not gfx.value:
                raise CaptureError("gdiplus_error", f"GdipGetImageGraphicsContext failed with status {st}.")
            gp.GdipSetInterpolationMode(gfx, INTERPOLATION_HIGH_QUALITY_BICUBIC)
            gp.GdipSetPixelOffsetMode(gfx, PIXEL_OFFSET_HIGH_QUALITY)
            gp.GdipSetSmoothingMode(gfx, SMOOTHING_HIGH_QUALITY)
            st = gp.GdipDrawImageRectRectI(
                gfx,
                src_bmp,
                0,
                0,
                dst_w,
                dst_h,
                cx,
                cy,
                cw,
                ch,
                UNIT_PIXEL,
                None,
                None,
                None,
            )
            if st != 0:
                raise CaptureError("gdiplus_error", f"GdipDrawImageRectRectI failed with status {st}.")
            target_bmp = dst_bmp

        if norm_fmt == "jpeg":
            q_val = ctypes.c_ulong(quality)
            params = _EncoderParameters()
            params.Count = 1
            params.Parameter[0].Guid = _ENCODER_QUALITY
            params.Parameter[0].NumberOfValues = 1
            params.Parameter[0].Type = ENCODER_PARAM_TYPE_LONG
            params.Parameter[0].Value = ctypes.addressof(q_val)
            st = gp.GdipSaveImageToFile(target_bmp, str(tmp_path), ctypes.byref(_JPEG_CLSID), ctypes.byref(params))
        else:
            st = gp.GdipSaveImageToFile(target_bmp, str(tmp_path), ctypes.byref(_PNG_CLSID), None)

        if st != 0:
            raise CaptureError("write_failed", f"GdipSaveImageToFile failed with status {st}.")
    finally:
        if gfx.value:
            gp.GdipDeleteGraphics(gfx)
        if dst_bmp.value:
            gp.GdipDisposeImage(dst_bmp)
        if src_bmp.value:
            gp.GdipDisposeImage(src_bmp)
        gp.GdiplusShutdown(token)

    try:
        file_bytes = tmp_path.stat().st_size
        if file_bytes <= 0:
            raise CaptureError("write_failed", "Saved image file is empty.")
        os.replace(tmp_path, out_path)
    except OSError as exc:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise CaptureError("write_failed", f"Failed to finalize image file: {exc}") from exc

    encode_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "path": str(out_path),
        "format": norm_fmt,
        "quality": quality if norm_fmt == "jpeg" else None,
        "width": dst_w,
        "height": dst_h,
        "crop_rect": {"left": cx, "top": cy, "width": cw, "height": ch},
        "file_bytes": file_bytes,
        "encode_ms": round(encode_ms, 2),
        "masked_count": len(mask_rects) if mask_rects else 0,
    }
