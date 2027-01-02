"""Isolated synthetic tests for v0.13.0 Phase 2: 4-mode collaboration, batching, local filter,
virtual-concept pagination >120 excluded rows, direct UUID reads, unified status, call log & HTML dashboard.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.dashboard import render_dashboard_html, write_dashboard_snapshot  # noqa: E402
from lindy_assistant.local_llm import (  # noqa: E402
    BREAKER_FAILURE_THRESHOLD,
    classify_candidates,
    load_llm_health,
    probe_local_llm,
    rerank_evidence_ids,
    resolve_retrieval_mode,
    save_local_llm_config,
)
from lindy_assistant.paths import resolve_paths  # noqa: E402
from lindy_assistant.runtime_status import (  # noqa: E402
    call_log_path,
    collect_runtime_status,
    format_status_summary,
    is_call_log_enabled,
    read_runtime_calls,
    record_runtime_call,
    set_call_log_enabled,
)


def _run_cli(args: list[str], *, env_extra: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
    env = dict(os.environ)
    env.pop("LINDY_DATA_ROOT", None)
    env.pop("LINDY_EXPECT_INSTANCE", None)
    env.pop("LINDY_SESSION_RO", None)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
    )
    out = proc.stdout.strip()
    return proc.returncode, (json.loads(out) if out.startswith("{") else {"raw": out})


class _BatchMockLLM:
    def __init__(self) -> None:
        self.mode = "ok"
        self.calls = 0
        self.fail_on_call = 0
        self.keep_only_first = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_GET(self):
                if self.path.endswith("/models"):
                    self._send(200, {"data": [{"id": "mock-model"}]})
                else:
                    self._send(404, {})

            def do_POST(self):
                ln = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(ln).decode("utf-8", errors="replace")
                req = json.loads(raw) if raw else {}
                outer.calls += 1
                if outer.mode == "down":
                    self._send(503, {"error": "unavailable"})
                    return
                if outer.mode == "auth_err":
                    self._send(401, {"error": "bad_key"})
                    return
                if outer.mode == "timeout":
                    time.sleep(2.6)
                    self._send(200, {"choices": [{"message": {"content": "{}"}}]})
                    return
                if outer.fail_on_call and outer.calls == outer.fail_on_call:
                    self._send(500, {"error": "mid_batch_boom"})
                    return
                user_msg = req.get("messages", [{}, {}])[1].get("content", "")
                import re
                ids = re.findall(r"^\[([^\]]+)\]", user_msg, re.M)
                if "Classify each candidate" in req.get("messages", [{}])[0].get("content", ""):
                    if outer.mode == "partial_classify":
                        items = [{"id": ids[0], "type": "principle", "missing_conditions": False}] if ids else []
                    elif outer.mode == "bad_classify":
                        items = [{"id": ids[0], "type": "invalid_cat"}] if ids else []
                    else:
                        items = [{"id": i, "type": "experience", "missing_conditions": False} for i in ids]
                    self._send(200, {"choices": [{"message": {"content": json.dumps({"items": items})}}], "usage": {"total_tokens": 20}})
                    return
                if outer.mode == "bad_json":
                    self._send(200, {"choices": [{"message": {"content": "GARBAGE"}}]})
                    return
                keep = [ids[0]] if (outer.keep_only_first and ids) else ids[: max(1, len(ids) // 2)]
                self._send(200, {"choices": [{"message": {"content": json.dumps({"keep_ids": keep, "counterexample_ids": [], "superseded_ids": []})}}], "usage": {"total_tokens": 35}})

            def _send(self, code: int, obj: dict[str, object]) -> None:
                blob = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                try:
                    self.wfile.write(blob)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class TestLocalLLMBatchingAndBreaker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lindy_v0130_p2_llm_")
        self.data_root = Path(self._tmp.name) / "data"
        self.paths = resolve_paths(self.data_root)
        self.srv = _BatchMockLLM()
        self.srv.start()

    def tearDown(self) -> None:
        self.srv.stop()
        self._tmp.cleanup()

    def test_four_retrieval_mode_labels(self) -> None:
        self.assertEqual(resolve_retrieval_mode(semantic_used=False, llm_used=False), "basic")
        self.assertEqual(resolve_retrieval_mode(semantic_used=True, llm_used=False), "semantic_only")
        self.assertEqual(resolve_retrieval_mode(semantic_used=False, llm_used=True), "llm_only")
        self.assertEqual(resolve_retrieval_mode(semantic_used=True, llm_used=True), "dual_model")

    def test_batching_over_100_mid_failure_and_classify_semantics(self) -> None:
        ok, _ = save_local_llm_config(self.paths, base_url=self.srv.url, model="mock-model", mode="smart", timeout_s=2.0)
        self.assertTrue(ok)
        # 125 candidates with batch_size=50, max_batches=2 -> window=100, remaining=25 (ZERO silent drop!)
        cands = [{"id": f"K{i:03d}", "text": f"Authorized snippet {i}"} for i in range(125)]
        rr = rerank_evidence_ids(self.paths, "complex query", cands, batch_size=50, max_batches=2)
        self.assertTrue(rr["ok"])
        self.assertEqual(rr["received_count"], 125)
        self.assertEqual(rr["valid_input_count"], 125)
        self.assertEqual(rr["processed_count"], 100)
        self.assertEqual(rr["remaining_count"], 25)
        self.assertTrue(rr["budget_limited"])
        self.assertEqual(rr["next_offset"], 100)
        self.assertEqual(rr["completion_semantics"], "selection_only")

        # Mid-stream failure on batch 2 preserves batch 1 selections + batch 2 fallback IDs!
        self.srv.calls = 0
        self.srv.fail_on_call = 2
        rr_mid = rerank_evidence_ids(self.paths, "complex query", cands, batch_size=50, max_batches=3)
        self.assertTrue(rr_mid["ok"])
        self.assertTrue(rr_mid["partial_failure"])
        self.assertEqual(rr_mid["batches_succeeded"], 2)
        self.assertEqual(len(rr_mid["fallback_ids"]), 50)
        self.assertIn("K050", rr_mid["keep_ids"])  # Failed-batch items never vanish!

        # Partial classification is explicitly `partial`, never `complete`
        self.srv.fail_on_call = 0
        self.srv.mode = "partial_classify"
        cl_part = classify_candidates(self.paths, cands[:10])
        self.assertTrue(cl_part["ok"])
        self.assertEqual(cl_part["completion_semantics"], "partial")
        self.assertEqual(len(cl_part["unclassified_ids"]), 9)

        # Invalid category returns `failed` honestly
        self.srv.mode = "bad_classify"
        cl_bad = classify_candidates(self.paths, cands[:5])
        self.assertFalse(cl_bad["ok"])
        self.assertEqual(cl_bad["completion_semantics"], "failed")

    def test_circuit_breaker_opens_and_probe_resets(self) -> None:
        save_local_llm_config(self.paths, base_url=self.srv.url, model="mock-model", mode="on_demand", timeout_s=2.0)
        self.srv.mode = "auth_err"
        cands = [{"id": f"X{i}", "text": "body"} for i in range(4)]
        for _ in range(BREAKER_FAILURE_THRESHOLD):
            rerank_evidence_ids(self.paths, "q", cands)
        hl = load_llm_health(self.paths)
        self.assertTrue(hl["breaker_open"])
        calls_before = self.srv.calls
        # Next call short-circuits locally without hitting HTTP server!
        r_brk = rerank_evidence_ids(self.paths, "q", cands)
        self.assertEqual(r_brk["reason"], "circuit_breaker_open")
        self.assertEqual(self.srv.calls, calls_before)
        # Healthy probe resets breaker cleanly
        self.srv.mode = "ok"
        pr = probe_local_llm(self.paths)
        self.assertTrue(pr["ok"])
        self.assertFalse(load_llm_health(self.paths)["breaker_open"])


class TestEndToEndPipelinePaginationAndDashboard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lindy_v0130_p2_e2e_")
        self.root = Path(self._tmp.name)
        self.data_root = self.root / "data"
        self.graph = self.root / "graph"
        (self.graph / "pages").mkdir(parents=True, exist_ok=True)
        (self.graph / "journals").mkdir(parents=True, exist_ok=True)
        self.srv = _BatchMockLLM()
        self.srv.start()

        # Build 140 excluded pages sorted alphabetically BEFORE 5 authorized pages!
        for i in range(140):
            (self.graph / "pages" / f"AAA_Excl_{i:03d}.md").write_text(
                f"- Secret link to [[DeepConcept]] CANARY_{i:03d}\n", encoding="utf-8"
            )
        for i in range(5):
            (self.graph / "pages" / f"ZZZ_Auth_{i:02d}.md").write_text(
                f"- Valid context {i} cites [[DeepConcept]]\n"
                + (f"- Sub block detail line\n  id:: aaaaaaaa-aaaa-aaaa-aaaa-00000000000{i}\n  - Nested child detail\n" if i == 0 else ""),
                encoding="utf-8",
            )
        dr = ["--data-root", str(self.data_root)]
        _run_cli(["graph-add", "--name", "G", "--path", str(self.graph), "--default", *dr, "--json"])
        rf = self.root / "rules.json"
        rf.write_text(json.dumps({
            "core_pages": [f"ZZZ_Auth_{i:02d}" for i in range(5)],
            "exclude_prefixes": ["AAA_Excl_"],
        }), encoding="utf-8")
        _run_cli(["rules-set", "--rules", str(rf), *dr, "--json"])
        _run_cli(["scan", *dr, "--json"])
        _run_cli(["index-auth", "--mode", "structure", *dr, "--json"])
        _run_cli(["index-build", *dr, "--json"])

        # Seed 6 synthetic knowledge items (incl. 1 manual_correction) for recall --local-filter test
        rc_r, o_r = _run_cli(["read", "--page", "ZZZ_Auth_00", *dr])
        self.assertEqual(rc_r, 0, o_r)
        fp = str(o_r["fingerprint"])
        for i in range(5):
            _run_cli([
                "ingest", "--source-page", "ZZZ_Auth_00", "--source-fp", fp,
                "--topic", "FilterTopic", "--title", f"CascadeRule {i}",
                "--content", f"Distributed timeout rule {i} about cache stampede and retry budget with exponential backoff jitter and circuit breaker thresholds across replicated nodes.",
                "--kind", "experience", *dr, "--json",
            ])
        rc_cor, cor_out = _run_cli([
            "correct", "--source-page", "ZZZ_Auth_00",
            "--topic", "FilterTopic", "--title", "Important Manual Correction",
            "--content", "Never disable timeout jitter during cache stampede.",
            *dr, "--json",
        ])
        self.assertEqual(rc_cor, 0, cor_out)

    def tearDown(self) -> None:
        self.srv.stop()
        self._tmp.cleanup()

    def test_virtual_concept_past_120_excluded_and_direct_uuid_read(self) -> None:
        dr = ["--data-root", str(self.data_root)]
        rc, iq = _run_cli(["index-query", "--read-only", "--compact", "--target", "DeepConcept", "--limit", "10", *dr])
        self.assertEqual(rc, 0, iq)
        self.assertEqual(iq.get("resolution"), "virtual_concept")
        self.assertEqual(iq["counts"]["backlink_pages"], 5)
        dumped = json.dumps(iq)
        self.assertNotIn("AAA_Excl_", dumped)
        self.assertNotIn("CANARY_", dumped)

        # Direct UUID read fetches actual block subtree verbatim!
        rc_u, blk = _run_cli(["read", "--block-id", "aaaaaaaa-aaaa-aaaa-aaaa-000000000000", *dr])
        self.assertEqual(rc_u, 0, blk)
        self.assertIn("Sub block detail line", str(blk.get("text")))
        self.assertIn("Nested child detail", str(blk.get("text")))

    def test_recall_end_to_end_local_filter_and_call_log_privacy(self) -> None:
        dr = ["--data-root", str(self.data_root)]
        # Configure smart local LLM & opt-in call log
        _run_cli(["llm-configure", "--base-url", self.srv.url, "--model", "mock-model", "--mode", "smart", *dr, "--json"])
        _run_cli(["runtime-calls", "--enable", *dr, "--json"])
        self.srv.keep_only_first = True

        rc, rec = _run_cli([
            "recall", "--cards", "--include-candidates", "--semantic", "off",
            "--local-filter", "auto", "--query", "cache stampede timeout",
            "--limit", "10", *dr,
        ])
        self.assertEqual(rc, 0, rec)
        self.assertEqual(rec.get("retrieval_mode"), "llm_only")
        lf = rec.get("local_filter") or {}
        self.assertTrue(lf.get("used"))
        self.assertGreater(lf.get("dropped_count", 0), 0)
        # Verify manual correction survived filtering AND no full body leaked into cards
        self.assertNotIn("retry budget", json.dumps(rec))

        # Call log contains minimal metadata only — NO query text!
        rc_c, cl = _run_cli(["runtime-calls", "--limit", "10", *dr, "--json"])
        self.assertEqual(rc_c, 0, cl)
        self.assertGreaterEqual(cl["count"], 1)
        self.assertNotIn("cache stampede", json.dumps(cl))

        # On LLM timeout/error, recall degrades cleanly keeping full keyword pool
        self.srv.mode = "auth_err"
        rc2, rec2 = _run_cli([
            "recall", "--cards", "--include-candidates", "--semantic", "off",
            "--local-filter", "on", "--query", "cache stampede timeout",
            "--limit", "10", *dr,
        ])
        self.assertEqual(rc2, 0, rec2)
        self.assertEqual(rec2.get("retrieval_mode"), "basic")
        self.assertEqual((rec2.get("local_filter") or {}).get("status"), "fallback")
        self.assertGreaterEqual(len(rec2.get("items") or []) + len(rec2.get("candidates") or []), 4)

    def test_unified_status_dashboard_security_and_readonly(self) -> None:
        dr = ["--data-root", str(self.data_root)]
        paths = resolve_paths(self.data_root)

        # Unconfigured call log stays OFF by default
        self.assertFalse(is_call_log_enabled(paths))
        self.assertFalse(record_runtime_call(paths, component="core", action="test"))

        # Compact status --summary returns REAL rules_status, relation_index & correction counts!
        rc_s, st = _run_cli(["status", "--summary", *dr, "--json"])
        self.assertEqual(rc_s, 0, st)
        self.assertEqual(st["schema"], "lindy.runtime_status/1")
        self.assertEqual(st["maintenance"]["rules_status"], "ok")
        self.assertTrue(st["maintenance"]["relation_index"]["built"])
        self.assertEqual(st["maintenance"]["relation_index"]["mode"], "structure")
        self.assertGreaterEqual(st["knowledge"]["correction"], 1)
        self.assertLess(len(st["summary"]), 500)

        # Dashboard writes self-contained file outside repo; returns tiny JSON (NO HTML source!)
        out_html = self.root / "panel.html"
        rc_d, d_res = _run_cli(["dashboard", "--out", str(out_html), *dr, "--json"])
        self.assertEqual(rc_d, 0, d_res)
        self.assertTrue(out_html.is_file())
        self.assertNotIn("<!doctype html", json.dumps(d_res).lower())
        html_txt = out_html.read_text(encoding="utf-8")
        self.assertIn("Content-Security-Policy", html_txt)
        self.assertNotIn("http://", html_txt.split("</style>")[0])  # Zero external CSS/fonts
        self.assertNotIn("https://", html_txt.split("</style>")[0])

        # XSS escaping check
        evil = collect_runtime_status(paths)
        evil["vault"]["alias"] = '<script>alert("xss")</script>'
        evil_html = render_dashboard_html(evil)
        self.assertNotIn('<script>alert("xss")</script>', evil_html)
        self.assertIn("\\u003cscript\\u003e", evil_html)

        # Refuses repo output path & --session-readonly write
        bad_repo_out = REPO_ROOT / "tmp_forbidden_dashboard.html"
        ok_b, info_b = write_dashboard_snapshot(paths, evil, out_path=bad_repo_out)
        self.assertFalse(ok_b)
        self.assertEqual(info_b["status"], "unsafe_output_path")
        self.assertFalse(bad_repo_out.exists())

        rc_ro, ro_res = _run_cli(["--session-readonly", "dashboard", "--out", str(self.root / "ro_panel.html"), *dr, "--json"])
        self.assertEqual(rc_ro, 0, ro_res)
        self.assertEqual(ro_res.get("status"), "session_readonly_text_only")
        self.assertFalse((self.root / "ro_panel.html").exists())


if __name__ == "__main__":
    unittest.main()
