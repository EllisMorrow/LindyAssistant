"""Cross-platform synthetic tests for tools/window_capture (no OpenBar or live GUI required)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.window_capture import cli as wc_cli
from tools.window_capture import image_ops, openbar, win_capture


def _make_win(
    *,
    hwnd: int = 1001,
    pid: int = 2002,
    process_name: str = "OpenBar.exe",
    class_name: str = "MyGoWindow",
    title: str = "OpenBar",
    w: int = 3840,
    h: int = 2088,
    dpi: int = 144,
    is_visible: bool = True,
    is_minimized: bool = False,
    is_maximized: bool = True,
    is_foreground: bool = False,
) -> win_capture.WindowInfo:
    return win_capture.WindowInfo(
        hwnd=hwnd,
        pid=pid,
        process_name=process_name,
        class_name=class_name,
        title=title,
        window_rect=win_capture.Rect(-11, -11, w + 11, h + 11),
        client_rect=win_capture.Rect(0, 0, w, h),
        dwm_rect=win_capture.Rect(0, 0, w, h),
        client_origin_x=0,
        client_origin_y=0,
        dpi=dpi,
        scale_pct=round(dpi * 100 / 96),
        is_visible=is_visible,
        is_minimized=is_minimized,
        is_maximized=is_maximized,
        is_foreground=is_foreground,
        monitor_rect=win_capture.Rect(0, 0, 3840, 2160),
    )


class TestWindowCaptureCore(unittest.TestCase):
    def test_compute_scaled_size_preserves_ratio_and_never_upscales(self) -> None:
        self.assertEqual(image_ops.compute_scaled_size(3840, 2088, max_width=1920), (1920, 1044))
        self.assertEqual(image_ops.compute_scaled_size(3840, 2088, max_width=2560), (2560, 1392))
        self.assertEqual(image_ops.compute_scaled_size(3840, 2088, max_width=1400), (1400, 761))
        # Never upscale smaller regions
        self.assertEqual(image_ops.compute_scaled_size(960, 522, max_width=1920), (960, 522))
        self.assertEqual(image_ops.compute_scaled_size(3840, 2088, max_height=1044), (1920, 1044))

    def test_parse_region_ratio_and_px_and_errors(self) -> None:
        self.assertEqual(image_ops.parse_region("0,0,0.5,0.5", 3840, 2088, unit="ratio"), (0, 0, 1920, 1044))
        self.assertEqual(image_ops.parse_region("100,200,500,600", 3840, 2088, unit="px"), (100, 200, 400, 400))
        with self.assertRaises(win_capture.CaptureError) as ctx1:
            image_ops.parse_region("0.5,0,0.5,1", 3840, 2088, unit="ratio")
        self.assertEqual(ctx1.exception.code, "invalid_region")
        with self.assertRaises(win_capture.CaptureError) as ctx2:
            image_ops.parse_region("0,0,4000,1000", 3840, 2088, unit="px")
        self.assertEqual(ctx2.exception.code, "invalid_region")
        with self.assertRaises(win_capture.CaptureError) as ctx3:
            image_ops.parse_region("0,0,10,10", 3840, 2088, unit="px")
        self.assertEqual(ctx3.exception.code, "invalid_region")

    def test_analyze_bgra_pixels_detects_blank_black_and_edge_truncation(self) -> None:
        w, h = 64, 64
        # Pure black buffer
        black = bytes(w * h * 4)
        st_black = win_capture.analyze_bgra_pixels(black, w, h)
        self.assertTrue(st_black["is_blank_or_black"])

        # Uniform solid color buffer (e.g. blank theme background)
        solid = bytes([30, 25, 20, 255] * (w * h))
        st_solid = win_capture.analyze_bgra_pixels(solid, w, h)
        self.assertTrue(st_solid["is_blank_or_black"])

        # Rich buffer with valid edges
        rich = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                off = (y * w + x) * 4
                rich[off : off + 4] = bytes([(x * 4) % 256, (y * 4) % 256, ((x + y) * 3) % 256 or 10, 255])
        st_rich = win_capture.analyze_bgra_pixels(bytes(rich), w, h)
        self.assertFalse(st_rich["is_blank_or_black"])
        self.assertFalse(st_rich["edge_truncated_suspect"])

        # Truncated right edge (last 4 px pure black)
        trunc = bytearray(rich)
        for y in range(h):
            for x in range(w - 4, w):
                off = (y * w + x) * 4
                trunc[off : off + 4] = b"\x00\x00\x00\xff"
        st_trunc = win_capture.analyze_bgra_pixels(bytes(trunc), w, h)
        self.assertFalse(st_trunc["is_blank_or_black"])
        self.assertTrue(st_trunc["edge_truncated_suspect"])

    def test_crop_bgra_exact_bounds(self) -> None:
        src = bytearray()
        for y in range(4):
            for x in range(4):
                src.extend([x, y, 99, 255])
        cropped = win_capture._crop_bgra(bytes(src), 4, 4, 1, 2, 2, 2)
        self.assertEqual(len(cropped), 2 * 2 * 4)
        # First pixel should be (x=1, y=2)
        self.assertEqual(list(cropped[:4]), [1, 2, 99, 255])
        # Last pixel should be (x=2, y=3)
        self.assertEqual(list(cropped[-4:]), [2, 3, 99, 255])

    def test_cleanup_managed_temp_dir_strict_pattern_and_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            old_managed = d / "lwc_openbar_standard_20250101T000000_deadbeef.png"
            fresh_managed = d / "lwc_openbar_standard_20270101T000000_cafebabe.png"
            foreign_file = d / "user_important.png"
            old_managed.write_bytes(b"old")
            fresh_managed.write_bytes(b"new")
            foreign_file.write_bytes(b"keep")
            # Age old_managed by 3 hours
            old_ts = time.time() - 3 * 3600
            os.utime(old_managed, (old_ts, old_ts))
            os.utime(foreign_file, (old_ts, old_ts))

            res = image_ops.cleanup_managed_temp_dir(d, ttl_minutes=120)
            self.assertEqual(res["deleted_count"], 1)
            self.assertFalse(old_managed.exists())
            self.assertTrue(fresh_managed.exists())
            self.assertTrue(foreign_file.exists())

    def test_unique_output_filenames_never_collide(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            names = {image_ops.make_output_path(d, "openbar", "standard", "png").name for _ in range(50)}
            self.assertEqual(len(names), 50)
            for name in names:
                self.assertRegex(name, image_ops.MANAGED_FILE_RE)

    def test_openbar_disambiguation_and_not_found(self) -> None:
        with mock.patch("tools.window_capture.openbar.list_windows", return_value=[]):
            with self.assertRaises(win_capture.CaptureError) as ctx:
                openbar.select_openbar_window()
            self.assertEqual(ctx.exception.code, "window_not_found")

        w1 = _make_win(hwnd=101, pid=1, title="OpenBar - Tab A")
        w2 = _make_win(hwnd=102, pid=2, title="OpenBar - Tab B")
        with mock.patch("tools.window_capture.openbar.list_windows", return_value=[w1, w2]):
            with self.assertRaises(win_capture.CaptureError) as ctx:
                openbar.select_openbar_window()
            self.assertEqual(ctx.exception.code, "ambiguous_target_window")
            self.assertEqual(len(ctx.exception.details["candidates"]), 2)

        with mock.patch("tools.window_capture.openbar.list_windows", return_value=[w2]):
            chosen = openbar.select_openbar_window(hwnd=102)
            self.assertEqual(chosen.hwnd, 102)

    def test_non_windows_platform_guard(self) -> None:
        with mock.patch.object(sys, "platform", "linux"):
            self.assertFalse(win_capture.is_windows())
            with self.assertRaises(win_capture.CaptureError) as ctx:
                win_capture.ensure_windows()
            self.assertEqual(ctx.exception.code, "platform_unsupported")
            res = wc_cli._cmd_probe(mock.MagicMock())
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"], "platform_unsupported")

    def test_subprocess_timeout_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sleeper = Path(td) / "hang_worker.py"
            sleeper.write_text("import time; time.sleep(5)\n", encoding="utf-8")
            with self.assertRaises(win_capture.CaptureError) as ctx:
                win_capture.run_capture_subprocess(sleeper, [], timeout_seconds=0.5)
            self.assertEqual(ctx.exception.code, "capture_timeout")

    def test_cli_direct_execution_probe_and_errors(self) -> None:
        cli_path = REPO_ROOT / "tools" / "window_capture" / "cli.py"
        cp = subprocess.run([sys.executable, str(cli_path), "probe", "--json"], capture_output=True, text=True)
        payload = json.loads(cp.stdout)
        if sys.platform == "win32":
            self.assertEqual(cp.returncode, 0)
            self.assertTrue(payload["ok"])
            self.assertFalse(payload["external_pip_deps"])
        else:
            self.assertNotEqual(cp.returncode, 0)
            self.assertEqual(payload["error"], "platform_unsupported")

        # Invalid hwnd on Windows returns structured error
        if sys.platform == "win32":
            cp2 = subprocess.run(
                [sys.executable, str(cli_path), "capture", "--app", "window", "--hwnd", "999999999", "--json"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(cp2.returncode, 0)
            p2 = json.loads(cp2.stdout)
            self.assertFalse(p2["ok"])
            self.assertEqual(p2["error"], "window_not_found")

    @unittest.skipUnless(sys.platform == "win32", "Windows GDI+ write test")
    def test_gdiplus_write_failure_and_valid_save(self) -> None:
        w, h = 64, 32
        buf = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                off = (y * w + x) * 4
                buf[off : off + 4] = bytes([(x * 3) % 256, (y * 7) % 256, 120, 255])

        with tempfile.TemporaryDirectory() as td:
            out_png = Path(td) / "out.png"
            res = image_ops.process_and_save_bgra(bytes(buf), w, h, out_png, fmt="png", max_width=32)
            self.assertEqual((res["width"], res["height"]), (32, 16))
            self.assertTrue(out_png.exists())
            self.assertGreater(res["file_bytes"], 100)

            out_jpg = Path(td) / "out.jpg"
            res_j = image_ops.process_and_save_bgra(bytes(buf), w, h, out_jpg, fmt="jpeg", quality=85)
            self.assertEqual((res_j["width"], res_j["height"]), (64, 32))
            self.assertTrue(out_jpg.exists())
            self.assertGreater(res_j["file_bytes"], 100)

            out_jpg_low = Path(td) / "out_low.jpg"
            out_jpg_hi = Path(td) / "out_hi.jpg"
            res_low = image_ops.process_and_save_bgra(bytes(buf), w, h, out_jpg_low, fmt="jpeg", quality=20)
            res_hi = image_ops.process_and_save_bgra(bytes(buf), w, h, out_jpg_hi, fmt="jpeg", quality=95)
            self.assertLess(res_low["file_bytes"], res_hi["file_bytes"])

            # Privacy mask applied on raw buffer before save
            m_rect = image_ops.parse_mask_region("0,0,0.5,0.5", w, h, unit="ratio")
            masked = image_ops.apply_privacy_masks_bgra(bytes(buf), w, h, [m_rect], fill_bgr=(10, 20, 30))
            self.assertEqual(list(masked[:4]), [10, 20, 30, 255])
            # Unmasked bottom-right pixel stays untouched
            br_off = ((h - 1) * w + (w - 1)) * 4
            self.assertEqual(list(masked[br_off : br_off + 4]), list(buf[br_off : br_off + 4]))

            # Write failure: target path is an existing directory
            bad_target = Path(td) / "is_a_dir"
            bad_target.mkdir()
            with self.assertRaises(win_capture.CaptureError) as ctx:
                image_ops.process_and_save_bgra(bytes(buf), w, h, bad_target, fmt="png")
            self.assertEqual(ctx.exception.code, "write_failed")

    def test_privacy_profile_and_config_loading(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "privacy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "openbar": {
                            "region_unit": "ratio",
                            "crop_region": "0.02,0.06,1,0.97",
                            "mask_regions": ["0.1,0.2,0.3,0.4"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            loaded = wc_cli._load_privacy_config(str(cfg), "openbar")
            self.assertEqual(loaded["crop_region"], "0.02,0.06,1,0.97")
            self.assertEqual(loaded["mask_regions"], ["0.1,0.2,0.3,0.4"])

        # Missing config file raises structured error
        with self.assertRaises(win_capture.CaptureError) as ctx:
            wc_cli._load_privacy_config(str(Path(REPO_ROOT) / "nonexistent_privacy.json"), "openbar")
        self.assertEqual(ctx.exception.code, "privacy_config_not_found")

        # Invalid mask region raises structured error
        with self.assertRaises(win_capture.CaptureError) as ctx2:
            image_ops.parse_mask_region("0.8,0,0.2,1", 100, 100, unit="ratio")
        self.assertEqual(ctx2.exception.code, "invalid_mask")

        # chart-only profile refuses unconfigured full-window capture on Windows
        if sys.platform == "win32":
            cli_path = REPO_ROOT / "tools" / "window_capture" / "cli.py"
            cp = subprocess.run(
                [sys.executable, str(cli_path), "capture", "--app", "openbar", "--privacy-profile", "chart-only", "--json"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(cp.returncode, 0)
            data = json.loads(cp.stdout)
            self.assertEqual(data["error"], "privacy_profile_unconfigured")

    def test_compact_vs_verbose_cli_output(self) -> None:
        fake_info = _make_win()
        fake_frame = win_capture.PixelFrame(
            width=3840,
            height=2088,
            bgra=bytes([50, 60, 70, 255] * 16),
            capture_method="printwindow_client_fullcontent",
            capture_ms=42.0,
            pixel_stats={"is_blank_or_black": False},
            warnings=[],
        )
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "x.png"
            fake_saved = {
                "path": str(out_file),
                "format": "png",
                "width": 1920,
                "height": 1044,
                "crop_rect": {"left": 0, "top": 0, "width": 3840, "height": 2088},
                "file_bytes": 123456,
                "encode_ms": 100.0,
                "masked_count": 1,
            }
            with (
                mock.patch.object(wc_cli, "ensure_windows"),
                mock.patch.object(wc_cli, "select_openbar_window", return_value=fake_info),
                mock.patch.object(wc_cli, "capture_window_direct", return_value=(fake_info, fake_frame)),
                mock.patch.object(wc_cli, "process_and_save_bgra", return_value=fake_saved),
            ):
                base_args = wc_cli.build_parser().parse_args(
                    ["capture", "--app", "openbar", "--out-file", str(out_file), "--mask", "0,0,1,0.04", "--in-process", "--json"]
                )
                compact = wc_cli._execute_capture_in_process(base_args)
                self.assertTrue(compact["ok"])
                self.assertEqual(compact["masked"], 1)
                self.assertNotIn("window", compact)
                self.assertNotIn("printwindow_ms", compact)

                verb_args = wc_cli.build_parser().parse_args(
                    ["capture", "--app", "openbar", "--out-file", str(out_file), "--mask", "0,0,1,0.04", "--verbose", "--in-process", "--json"]
                )
                verbose = wc_cli._execute_capture_in_process(verb_args)
                self.assertIn("window", verbose)
                self.assertIn("printwindow_ms", verbose)
                self.assertLess(len(json.dumps(compact)), len(json.dumps(verbose)))


if __name__ == "__main__":
    unittest.main()
