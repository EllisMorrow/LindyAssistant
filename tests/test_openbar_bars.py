"""Cross-platform synthetic tests for tools/openbar_bars.py (security, precision, metrics, replay safety)."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import openbar_bars as ob

TZ8 = timezone(timedelta(hours=8))


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


class _FakeClient:
    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        self.calls.append((name, args))
        val = self.responses[name]
        if callable(val):
            return val(args)
        if isinstance(val, list):
            return val.pop(0)
        return val


class TestOpenBarBarsCore(unittest.TestCase):
    def test_loopback_validation_and_tool_allowlist(self) -> None:
        self.assertEqual(ob.validate_loopback_base_url("http://127.0.0.1:19836"), "http://127.0.0.1:19836")
        self.assertEqual(ob.validate_loopback_base_url("http://localhost:19836/"), "http://localhost:19836")
        for bad in ["http://example.com:19836", "https://127.0.0.1:19836", "http://user:pass@127.0.0.1:19836", "http://203.0.113.10:19836"]:
            with self.assertRaises(ob.BarToolError):
                ob.validate_loopback_base_url(bad)

        client = ob.OpenBarReadOnlyClient("http://127.0.0.1:19836")
        for forbidden in ["chart_update", "alert_create", "drawing_delete", "pine_write", "replay_start"]:
            with self.assertRaises(ob.BarToolError) as ctx:
                client.call_tool(forbidden, {})
            self.assertEqual(ctx.exception.code, "tool_not_allowed")

    def test_lossless_precision_csv_and_time_range(self) -> None:
        t0 = _ms("2027-01-01T10:00:00+08:00")
        bars = [
            {"t": t0, "o": 0.00001234, "h": 0.000013, "l": 0.00001199, "c": 0.0000125, "v": 123456.789},
            {"t": t0 + 300_000, "o": 0.0000125, "h": 0.000014, "l": 0.0000125, "c": 0.0000135, "v": 200000},
        ]
        series = {
            "symbol": "SHIBUSDT",
            "interval": "5m",
            "source": "chart_bars",
            "truncated": False,
            "replay_active": False,
            "replay_until": None,
            "last_state": "forming",
            "last_elapsed_pct": 40.0,
            "bars": bars,
            "notes": [],
        }
        csv_text = ob.render_compact_csv(series, TZ8, "UTC+8")
        self.assertIn("0.00001234", csv_text)
        self.assertIn("123456.789", csv_text)
        self.assertIn("last_state=forming", csv_text)
        self.assertIn("last_elapsed=40.0%", csv_text)
        self.assertNotIn("visible", csv_text.lower())

    def test_objective_metrics_hand_verified_and_edge_cases(self) -> None:
        t0 = _ms("2027-01-01T10:00:00+08:00")
        # 3 closed bars + 1 forming bar
        bars = [
            {"t": t0, "o": 100.0, "h": 110.0, "l": 95.0, "c": 105.0, "v": 100.0},
            {"t": t0 + 300_000, "o": 105.0, "h": 120.0, "l": 100.0, "c": 115.0, "v": 200.0},
            {"t": t0 + 600_000, "o": 115.0, "h": 125.0, "l": 105.0, "c": 120.0, "v": 300.0},
            {"t": t0 + 900_000, "o": 120.0, "h": 122.0, "l": 118.0, "c": 121.0, "v": 25.0},
        ]
        s = {
            "symbol": "BTCUSDT",
            "interval": "5m",
            "source": "chart_bars",
            "replay_active": False,
            "replay_until": None,
            "last_state": "forming",
            "last_elapsed_pct": 25.0,
            "elapsed_basis": "continuous_24x7_fixed_interval",
            "bars": bars,
            "notes": [],
        }
        sm = ob.summarize_series(s, rvol_window=2)
        # Forming bar MUST NOT produce a misleading comparable rvol
        self.assertIsNone(sm["last"]["rvol"])
        self.assertFalse(sm["last"]["rvol_comparable"])
        # prev_closed (115 -> 120, H=125, L=105, V=300; prior 2 avg vol = (100+200)/2 = 150)
        pc = sm["prev_closed"]
        self.assertEqual(pc["range"], 20.0)
        self.assertEqual(pc["body"], 5.0)
        self.assertEqual(pc["upper_wick"], 5.0)
        self.assertEqual(pc["lower_wick"], 10.0)
        self.assertEqual(pc["body_pct"], 25.0)
        self.assertEqual(pc["close_pos_pct"], 75.0)
        self.assertEqual(pc["rvol"], 2.0)
        self.assertTrue(pc["rvol_comparable"])

        # Zero range + zero volume edge case
        z = ob.compute_objective_bar_metrics(
            {"t": t0, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 0.0},
            avg_vol_closed=0.0,
            state="closed",
            elapsed_pct=100.0,
            vol_sample_n=5,
        )
        self.assertIsNone(z["body_pct"])
        self.assertIsNone(z["close_pos_pct"])
        self.assertIsNone(z["rvol"])
        self.assertFalse(z["rvol_comparable"])

    def test_chinese_futures_never_fabricates_elapsed_pct(self) -> None:
        t0 = _ms("2027-01-01T11:15:00+08:00")
        now_ms = _ms("2027-01-01T13:35:00+08:00")  # after lunch break
        state, pct, basis = ob._assess_last_bar_state(t0, "DCE:v", "30m", now_ms, replay_active=False, replay_until_ms=None)
        self.assertEqual(state, "unknown")
        self.assertIsNone(pct)
        self.assertEqual(basis, "unknown_session_schedule")

    def test_replay_future_request_blocked(self) -> None:
        anchor = _ms("2027-01-01T10:15:00+08:00")
        fc = _FakeClient({"replay_state": {"active": True, "until": anchor, "charts": []}})
        with self.assertRaises(ob.BarToolError) as ctx:
            ob.fetch_series(fc, symbol="BTCUSDT", interval="5m", start_ms=anchor + 60_000)
        self.assertEqual(ctx.exception.code, "replay_future_requested")

    def test_replay_mid_bar_higher_timeframe_excluded(self) -> None:
        # Replay anchor at 10:15. The 30m bar [10:00, 10:30) MUST be excluded (contains 10:15..10:30 future data)!
        anchor = _ms("2027-01-01T10:15:00+08:00")
        bars_30m = [
            {"t": _ms("2027-01-01T09:00:00+08:00"), "o": 1, "h": 2, "l": 1, "c": 2, "v": 10},
            {"t": _ms("2027-01-01T09:30:00+08:00"), "o": 2, "h": 3, "l": 2, "c": 3, "v": 20},
            {"t": _ms("2027-01-01T10:00:00+08:00"), "o": 3, "h": 999, "l": 0, "c": 888, "v": 99999},  # spans past 10:15!
        ]
        fc = _FakeClient(
            {
                "replay_state": {"active": True, "until": anchor, "charts": []},
                "history_bars": {"symbol": "BTCUSDT", "interval": "30m", "source": "Binance", "bars": bars_30m},
            }
        )
        res = ob.fetch_series(fc, symbol="BTCUSDT", interval="30m", limit=5)
        self.assertEqual(res["count"], 2)
        self.assertEqual(res["bars"][-1]["t"], _ms("2027-01-01T09:30:00+08:00"))
        self.assertIn("replay_in_progress_bar_excluded:1", res["notes"])
        # Ensure history_bars call capped `end` at anchor
        hist_call = [a for n, a in fc.calls if n == "history_bars"][0]
        self.assertEqual(hist_call["end"], anchor)

    def test_replay_missing_anchor_fails_closed(self) -> None:
        fc = _FakeClient({"replay_state": {"active": True, "charts": []}})
        with self.assertRaises(ob.BarToolError) as ctx:
            ob.fetch_series(fc, limit=5)
        self.assertEqual(ctx.exception.code, "replay_anchor_unavailable")

    def test_replay_boundary_violation_on_active_chart_blocked(self) -> None:
        anchor = _ms("2027-01-01T10:15:00+08:00")
        fc = _FakeClient(
            {
                "replay_state": {"active": True, "until": anchor, "charts": []},
                "chart_bars": {
                    "symbol": "BTCUSDT",
                    "interval": "5m",
                    "bars": [{"t": anchor + 300_000, "o": 1, "h": 2, "l": 1, "c": 2, "v": 10}],
                },
            }
        )
        with self.assertRaises(ob.BarToolError) as ctx:
            ob.fetch_series(fc, limit=5)
        self.assertEqual(ctx.exception.code, "replay_boundary_violation")

    def test_batch_aborts_if_replay_steps_back_or_changes_mid_batch(self) -> None:
        t1 = _ms("2027-01-01T10:15:00+08:00")
        t2 = _ms("2027-01-01T10:10:00+08:00")  # stepped backward!
        charts = [
            {"id": 1, "symbol": "BTCUSDT", "interval": "5m", "active": True, "role": "lead"},
            {"id": 2, "symbol": "BTCUSDT", "interval": "30m", "active": False, "role": "following"},
        ]
        fc = _FakeClient(
            {
                "replay_state": [
                    {"active": True, "until": t1, "charts": charts},
                    {"active": True, "until": t2, "charts": charts},
                ],
                "chart_bars": {"symbol": "BTCUSDT", "interval": "5m", "bars": [{"t": t1 - 300_000, "o": 1, "h": 2, "l": 1, "c": 2, "v": 10}]},
                "history_bars": {"symbol": "BTCUSDT", "interval": "30m", "bars": [{"t": _ms("2027-01-01T09:30:00+08:00"), "o": 1, "h": 2, "l": 1, "c": 2, "v": 10}]},
            }
        )
        with self.assertRaises(ob.BarToolError) as ctx:
            ob.fetch_all_panes(fc, limit=5)
        self.assertEqual(ctx.exception.code, "context_changed_during_batch")

    def test_malformed_and_unordered_bars_rejected(self) -> None:
        t0 = _ms("2027-01-01T10:00:00+08:00")
        with self.assertRaises(ob.BarToolError) as ctx1:
            ob._validate_and_normalize_bars([{"t": t0 + 300_000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}, {"t": t0, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}])
        self.assertEqual(ctx1.exception.code, "invalid_bar_order")
        with self.assertRaises(ob.BarToolError) as ctx2:
            ob._validate_and_normalize_bars([{"t": t0, "o": 1, "h": 1, "l": 1, "c": 1}])  # missing v
        self.assertEqual(ctx2.exception.code, "malformed_response")

    def test_cli_against_local_mock_http_server_and_unreachable_port(self) -> None:
        t0 = _ms("2027-01-01T10:00:00+08:00")

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 0:
                    _ = self.rfile.read(length)
                if self.path == "/api/tools/replay_state":
                    body = {"active": False, "charts": [{"id": 1, "symbol": "BTCUSDT", "interval": "5m", "active": True, "role": "live"}]}
                elif self.path == "/api/tools/chart_bars":
                    body = {
                        "symbol": "BTCUSDT",
                        "interval": "5m",
                        "bars": [
                            {"t": t0, "o": 100.123, "h": 105.5, "l": 99.0, "c": 104.25, "v": 12.3456},
                            {"t": t0 + 300_000, "o": 104.25, "h": 106.0, "l": 103.0, "c": 105.0, "v": 8.0},
                        ],
                    }
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            cli = REPO_ROOT / "tools" / "openbar_bars.py"
            cp = subprocess.run(
                [sys.executable, str(cli), "--base-url", f"http://127.0.0.1:{port}", "--mode", "csv", "--limit", "2", "--tz", "UTC+8"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertIn("100.123", cp.stdout)
            self.assertIn("12.3456", cp.stdout)

            # Summary mode returns JSON cleanly
            cp2 = subprocess.run(
                [sys.executable, str(cli), "--base-url", f"http://127.0.0.1:{port}", "--mode", "summary", "--rvol-window", "1"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cp2.returncode, 0, cp2.stderr)
            p2 = json.loads(cp2.stdout)
            self.assertTrue(p2["ok"])
            self.assertEqual(p2["last"]["range"], 3.0)
        finally:
            srv.shutdown()
            srv.server_close()

        # Unreachable loopback port returns structured JSON error
        cli = REPO_ROOT / "tools" / "openbar_bars.py"
        cp3 = subprocess.run(
            [sys.executable, str(cli), "--base-url", "http://127.0.0.1:1", "--timeout", "0.6", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(cp3.returncode, 0)
        err3 = json.loads(cp3.stdout)
        self.assertFalse(err3["ok"])
        self.assertEqual(err3["error"], "openbar_unreachable")


if __name__ == "__main__":
    unittest.main()
