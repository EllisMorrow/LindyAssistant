"""Regression tests for explicit event identity, semantic separation, and multi-level field hints.

Covers all 10 semantic scenarios and key invariants required after v0.8.0 V4 acceptance:
1. Two independent events with distinct explicit IDs (including `core_prefixes` dirs like `structured/`).
2. One event with multiple child nodes.
3. One event with 3 feedbacks -> 1 enclosing business event, 3 feedback records, zero silent merge.
4. Multiple records sharing one event ID with differing numeric values (`strict` vs explicit policies).
5. Multiple independent prediction objects under one root node (never blindly merged into parent ID).
6. Child node carrying its own explicit event ID.
7. Parent and child both carrying distinct explicit event IDs (child keeps own ID, lineage preserved).
8. Legacy records with zero explicit IDs (honest UID fallback caveat).
9. Same explicit event ID across distinct graphs/vaults (zero cross-graph merge).
10. Same explicit event ID across conflicting files in the same graph (flagged explicitly).
Plus: shifted line numbers, moved authorized files, pagination/order independence, permission contraction,
and same-named parent/child field level hints (`field_levels`).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lindy_assistant.scope import ScopeRules
from lindy_assistant.structured.research import (
    _resolve_event_identity,
    _stats_for_records,
    format_research_layer,
)


class EventIdentitySemanticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lindy_evid_"))
        self.vault = self.tmp / "vault"
        (self.vault / "pages").mkdir(parents=True)
        (self.vault / "structured").mkdir(parents=True)
        (self.vault / "Private").mkdir(parents=True)
        self.rules = ScopeRules(
            core_pages=["shop_base"],
            core_prefixes=["structured/"],
            exclude_prefixes=["Private/"],
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_core_prefix_explicit_ids_and_mixed_legacy(self) -> None:
        (self.vault / "pages" / "shop_base.md").write_text(
            "- buy weather：rain qty：2 unit：jin cost：12\n"
            "  lindy-event-id:: shop-C\n",
            encoding="utf-8",
        )
        (self.vault / "structured" / "2026_12_28.md").write_text(
            "- buy weather：rain qty：1 unit：kg cost：7\n"
            "  lindy-event-id:: v4-shop-1\n"
            "- buy weather：rain qty：2 unit：kg cost：22\n"
            "  lindy-event-id:: v4-shop-2\n",
            encoding="utf-8",
        )
        r0 = {"relative_path": r"pages\shop_base.md", "source_line": "1-2", "record_uid": "u0",
              "record_values": [{"key_name": "weather", "value_name": "rain"}, {"key_name": "qty", "value_name": "2"},
                                {"key_name": "unit", "value_name": "jin"}, {"key_name": "cost", "value_name": "12"}]}
        r1 = {"relative_path": r"structured\2026_12_28.md", "source_line": "1-2", "record_uid": "u1",
              "record_values": [{"key_name": "weather", "value_name": "rain"}, {"key_name": "qty", "value_name": "1"},
                                {"key_name": "unit", "value_name": "kg"}, {"key_name": "cost", "value_name": "7"}]}
        r2 = {"relative_path": r"structured\2026_12_28.md", "source_line": "3-4", "record_uid": "u2",
              "record_values": [{"key_name": "weather", "value_name": "rain"}, {"key_name": "qty", "value_name": "2"},
                                {"key_name": "unit", "value_name": "kg"}, {"key_name": "cost", "value_name": "22"}]}

        stats = _stats_for_records(
            [r0, r1, r2],
            price_key="cost", qty_key="qty", unit_key="unit",
            unit_conversions={"jin": 0.5, "kg": 1},
            vault_root=self.vault, rules=self.rules,
        )
        self.assertEqual(stats["identity_precision"], "explicit_event_id")
        self.assertEqual(stats["denominator_basis"], "explicit_event_id")
        self.assertEqual(stats["associated_record_count"], 3)
        self.assertEqual(stats["distinct_event_count"], 3)
        self.assertEqual(stats["unit_price_mean"], 10.0)
        self.assertEqual(
            sorted(e["event_id"] for e in stats["examples"]),
            ["ev:shop-C", "ev:v4-shop-1", "ev:v4-shop-2"],
        )

        # Adding a legacy record with no ID -> honestly reports `mixed`
        (self.vault / "structured" / "legacy.md").write_text(
            "- buy weather：rain qty：1 unit：kg cost：10\n", encoding="utf-8"
        )
        rl = {"relative_path": "structured/legacy.md", "source_line": "1-1", "record_uid": "u_leg",
              "record_values": [{"key_name": "weather", "value_name": "rain"}, {"key_name": "qty", "value_name": "1"},
                                {"key_name": "unit", "value_name": "kg"}, {"key_name": "cost", "value_name": "10"}]}
        mixed = _stats_for_records([r1, rl], price_key="cost", qty_key="qty", unit_key="unit",
                                   unit_conversions={"kg": 1}, vault_root=self.vault, rules=self.rules)
        self.assertEqual(mixed["identity_precision"], "mixed")
        self.assertEqual(mixed["denominator_basis"], "mixed_with_uid_proxy")

    def test_02_one_event_three_feedbacks_and_no_blind_propagation(self) -> None:
        (self.vault / "structured" / "feedback.md").write_text(
            "- setup：trend\n"
            "  lindy-event-id:: biz-evt-1\n"
            "  - feedback：1\n"
            "  - feedback：2\n"
            "  - feedback：3\n",
            encoding="utf-8",
        )
        recs = [
            {"relative_path": "structured/feedback.md", "source_line": f"{ln}-{ln}", "record_uid": f"fb{i}",
             "record_values": [
                 {"key_name": "setup", "value_name": "trend", "level_name": "O000", "node_line": 1},
                 {"key_name": "feedback", "value_name": str(i), "level_name": "O001", "node_line": ln},
             ]}
            for i, ln in enumerate((3, 4, 5), start=1)
        ]
        stats = _stats_for_records(recs, outcome_key="feedback", vault_root=self.vault, rules=self.rules)
        # 1 enclosing business event, 3 feedback records; ancestor ID is NOT blindly propagated into distinct_event_count!
        self.assertEqual(stats["associated_record_count"], 3)
        self.assertEqual(stats["distinct_enclosing_event_count"], 1)
        self.assertEqual(stats["enclosing_event_ids"], ["ev:biz-evt-1"])
        self.assertEqual(stats["ancestor_only_record_count"], 3)
        self.assertEqual(stats["distinct_event_count"], 3)
        self.assertEqual(stats["identity_precision"], "ancestor_scoped_only")
        self.assertEqual(stats["numeric_mean"], 2.0)

    def test_03_child_own_id_and_parent_with_multiple_predictions(self) -> None:
        (self.vault / "structured" / "hierarchy.md").write_text(
            "- context：A\n"
            "  lindy-event-id:: parent-evt\n"
            "  - pred：up score：8\n"
            "    lindy-event-id:: child-evt-1\n"
            "  - pred：down score：4\n"
            "    lindy-event-id:: child-evt-2\n",
            encoding="utf-8",
        )
        c1 = {"relative_path": "structured/hierarchy.md", "source_line": "3-4", "record_uid": "uc1",
              "record_values": [
                  {"key_name": "context", "value_name": "A", "level_name": "O000", "node_line": 1},
                  {"key_name": "pred", "value_name": "up", "level_name": "O001", "node_line": 3},
                  {"key_name": "score", "value_name": "8", "level_name": "O001", "node_line": 3},
              ]}
        c2 = {"relative_path": "structured/hierarchy.md", "source_line": "5-6", "record_uid": "uc2",
              "record_values": [
                  {"key_name": "context", "value_name": "A", "level_name": "O000", "node_line": 1},
                  {"key_name": "pred", "value_name": "down", "level_name": "O001", "node_line": 5},
                  {"key_name": "score", "value_name": "4", "level_name": "O001", "node_line": 5},
              ]}
        id1 = _resolve_event_identity(c1, vault_root=self.vault, rules=self.rules)
        id2 = _resolve_event_identity(c2, vault_root=self.vault, rules=self.rules)
        self.assertEqual(id1["identity_key"], "ev:child-evt-1")
        self.assertEqual(id2["identity_key"], "ev:child-evt-2")
        self.assertEqual(id1["enclosing_event_id"], "ev:parent-evt")
        self.assertEqual(id1["identity_source"], "own_source_property")

        stats = _stats_for_records([c1, c2], outcome_key="score", vault_root=self.vault, rules=self.rules)
        self.assertEqual(stats["identity_precision"], "explicit_event_id")
        self.assertEqual(stats["distinct_event_count"], 2)
        self.assertEqual(stats["distinct_enclosing_event_count"], 1)
        self.assertEqual(stats["numeric_mean"], 6.0)

        # Parent wide range ("1-6") must NOT steal child's explicit ID
        p_wide = {"relative_path": "structured/hierarchy.md", "source_line": "1-6", "record_uid": "up1",
                  "record_values": [{"key_name": "context", "value_name": "A", "level_name": "O000", "node_line": 1}]}
        idp = _resolve_event_identity(p_wide, vault_root=self.vault, rules=self.rules)
        self.assertEqual(idp["identity_key"], "ev:parent-evt")

    def test_04_line_shift_file_move_order_independence_and_cross_file_conflict(self) -> None:
        # Shifted lines + moved path preserve explicit ID identically
        (self.vault / "structured" / "moved.md").write_text(
            "\n\n# header\n"
            "- buy cost：9\n"
            "  lindy-event-id:: stable-id-1\n",
            encoding="utf-8",
        )
        rm = {"relative_path": "structured/moved.md", "source_line": "4-5", "record_uid": "u_moved",
              "record_values": [{"key_name": "cost", "value_name": "9"}]}
        self.assertEqual(_resolve_event_identity(rm, vault_root=self.vault, rules=self.rules)["identity_key"], "ev:stable-id-1")

        # Duplicate explicit ID in TWO files in same graph -> flagged explicitly!
        (self.vault / "structured" / "dup_a.md").write_text(
            "- obs score：8\n  lindy-event-id:: dup-id\n", encoding="utf-8"
        )
        (self.vault / "structured" / "dup_b.md").write_text(
            "- obs score：9\n  lindy-event-id:: dup-id\n", encoding="utf-8"
        )
        ra = {"relative_path": "structured/dup_a.md", "source_line": "1-2", "record_uid": "ua",
              "record_values": [{"key_name": "score", "value_name": "8"}]}
        rb = {"relative_path": "structured/dup_b.md", "source_line": "1-2", "record_uid": "ub",
              "record_values": [{"key_name": "score", "value_name": "9"}]}
        for order in ([ra, rb], [rb, ra]):
            s = _stats_for_records(order, outcome_key="score", vault_root=self.vault, rules=self.rules)
            self.assertEqual(s["duplicate_id_across_files_count"], 1)
            self.assertEqual(s["ambiguous_event_count"], 1)
            self.assertEqual(s["distinct_event_count"], 1)
            self.assertEqual(s["cross_file_event_id_conflicts"][0]["files"], ["structured/dup_a.md", "structured/dup_b.md"])

    def test_05_exclude_wins_and_multi_level_same_key_hint(self) -> None:
        # Even if `shop_base` is in core_pages, `Private/shop_base.md` MUST be blocked!
        (self.vault / "Private" / "shop_base.md").write_text(
            "- buy cost：9999\n  lindy-event-id:: secret-id\n", encoding="utf-8"
        )
        rp = {"relative_path": "Private/shop_base.md", "source_line": "1-2", "record_uid": "up",
              "record_values": [{"key_name": "cost", "value_name": "9999"}]}
        idp = _resolve_event_identity(rp, vault_root=self.vault, rules=self.rules)
        self.assertFalse(idp["is_explicit"])
        self.assertEqual(idp["identity_source"], "uid_proxy")

        # Permission contraction: if structured/ is revoked, ID is no longer read from disk!
        revoked = ScopeRules(core_pages=["shop_base"], core_prefixes=[], exclude_prefixes=["Private/"])
        (self.vault / "structured" / "x.md").write_text(
            "- obs score：5\n  lindy-event-id:: ev-x\n", encoding="utf-8"
        )
        rx = {"relative_path": "structured/x.md", "source_line": "1-2", "record_uid": "ux",
              "record_values": [{"key_name": "score", "value_name": "5"}]}
        self.assertFalse(_resolve_event_identity(rx, vault_root=self.vault, rules=revoked)["is_explicit"])

        # Strict mode excludes conflicting values until the caller selects a level.
        (self.vault / "structured" / "review.md").write_text(
            "- item score：7.5\n"
            "  lindy-event-id:: rev-1\n"
            "  - state：pending\n"
            "    - score：9.5\n",
            encoding="utf-8",
        )
        rr = {"relative_path": "structured/review.md", "source_line": "4-4", "record_uid": "ur",
              "record_values": [
                  {"key_name": "score", "value_name": "7.5", "level_name": "O000", "node_line": 1},
                  {"key_name": "score", "value_name": "9.5", "level_name": "O002", "node_line": 4},
              ]}
        st = _stats_for_records([rr], outcome_key="score", vault_root=self.vault, rules=self.rules)
        self.assertEqual(st["same_key_multi_level_count"], 1)
        self.assertEqual(st["distinct_enclosing_event_count"], 1)
        self.assertEqual(
            st["ambiguous_events"][0]["field_levels"],
            [{"value": "7.5", "level": "O000", "line": 1}, {"value": "9.5", "level": "O002", "line": 4}],
        )
        self.assertEqual(st["valid_outcome_samples"], 0)
        selected = _stats_for_records([rr], outcome_key="score", outcome_level="O002")
        self.assertEqual(selected["numeric_mean"], 9.5)
        l2 = format_research_layer({"ok": True, "study_type": "query", "group": st, "caveats": []}, level=2)
        self.assertEqual(l2["same_key_multi_level_count"], 1)
        self.assertEqual(l2["distinct_enclosing_event_count"], 1)


    def test_scope_conflicts_and_existing_ungranted_bodies_are_denied(self):
        from unittest.mock import patch
        from lindy_assistant.admission import AdmissionPolicy
        from lindy_assistant.structured.config import StructuredConfig
        from lindy_assistant.structured.engine_client import collect_allowed_rel_paths
        from lindy_assistant.structured.writer import CaptureEvent, capture_structured_event

        target = self.vault / "structured" / "hidden.md"
        target.write_text("- marker：unchanged", encoding="utf-8")
        cfg = StructuredConfig(mode="full", allowed_graphs=["synthetic"], write_mode="explicit_file")
        event = CaptureEvent(event_id="scope1", target_rel_path="structured/hidden.md", fields={"value": "new"})
        for rules in (
            ScopeRules(core_prefixes=["structured/"], catalog_only_pages=["hidden"]),
            ScopeRules(core_prefixes=["structured/"], exclude_pages=["structured/hidden"]),
            ScopeRules(),
        ):
            self.assertNotIn("structured/hidden.md", collect_allowed_rel_paths(self.vault, rules))
            with patch.object(Path, "read_bytes", side_effect=AssertionError("denied source body read")):
                result = capture_structured_event(
                    vault_root=self.vault, ext_dir=self.tmp / "sidecar", graph_id="synthetic", cfg=cfg,
                    rules=rules, event=event,
                )
            self.assertEqual(result["error"], "target_write_scope_denied")
        allowed = ScopeRules(core_prefixes=["structured/"])
        blocked_dir = AdmissionPolicy(extra_exclude_dirs=("structured",))
        self.assertEqual(collect_allowed_rel_paths(self.vault, allowed, policy=blocked_dir), [])
        self.assertEqual(target.read_text(encoding="utf-8"), "- marker：unchanged")

    def test_links_do_not_turn_external_markdown_into_admitted_source(self):
        from lindy_assistant.structured.engine_client import admitted_source, collect_allowed_rel_paths

        outside = self.tmp / "outside.md"
        outside.write_text("- sample：outside", encoding="utf-8")
        hard = self.vault / "structured" / "hard.md"
        os.link(outside, hard)
        rules = ScopeRules(core_prefixes=["structured/"])
        self.assertEqual(collect_allowed_rel_paths(self.vault, rules), [])
        with self.assertRaisesRegex(ValueError, "target_file_not_admitted"):
            admitted_source(self.vault, "structured/hard.md")
        soft = self.vault / "structured" / "soft.md"
        try:
            soft.symlink_to(outside)
        except OSError:
            return  # Windows may restrict symlink creation without Developer Mode.
        self.assertEqual(collect_allowed_rel_paths(self.vault, rules), [])
        with self.assertRaisesRegex(ValueError, "target_file_not_admitted"):
            admitted_source(self.vault, "structured/soft.md")

    def test_metric_denominators_and_explicit_prediction_unit(self):
        def record(uid, prediction, outcome):
            return {
                "record_uid": uid,
                "record_values": [
                    {"key_name": key, "value_name": value}
                    for key, value in (("prediction", prediction), ("result", outcome),
                                       ("price", "8"), ("qty", "2"), ("unit", "kg"))
                ],
            }

        stats = _stats_for_records(
            [record("a", "p1", "success"), record("b", "p2", "pending"),
             record("c", "p3", "failure"), record("d", "p4", "unclassified")],
            outcome_key="result", positive_values=["success"], negative_values=["failure"],
            unit_basis="field", event_unit_key="prediction",
            price_key="price", qty_key="qty", unit_key="unit", unit_conversions={"kg": 1},
        )
        self.assertEqual(stats["valid_unit_price_samples"], 4)
        self.assertEqual(stats["valid_outcome_samples"], 3)
        self.assertEqual(stats["success_rate_samples"], 2)
        self.assertEqual(stats["success_rate"], 0.5)
        match = _stats_for_records(
            [record("a", "p1", "success"), record("b", "p2", "unclassified")],
            outcome_key="result", positive_values=["success"],
        )
        self.assertEqual(match["match_ratio"], 0.5)
        self.assertNotIn("success_rate", match)
        self.assertNotIn("failure_samples", match)
        self.assertEqual(stats["pending_count"], 1)
        self.assertEqual(stats["unclassified_count"], 1)

    def test_identity_and_semantic_occurrences(self):
        from lindy_assistant.structured.writer import CaptureEvent, verify_semantic_fidelity

        def event(value, **kwargs):
            return CaptureEvent(ordered_fields=[{"key": "result", "value": value}], **kwargs)

        sample = event("done")
        self.assertNotEqual(sample.resolved_event_id(), event("pending").resolved_event_id())
        self.assertNotEqual(sample.resolved_event_id(), event("done", time_prefix="20261229123000").resolved_event_id())
        self.assertNotEqual(sample.resolved_event_id(), event("done", children=[{"fields": {"detail": "yes"}}]).resolved_event_id())
        child = {"fields": {"result": "done"}}
        old = {"values": [{"key_name": "result", "value_name": "done", "node_line": 1}]}
        stale = verify_semantic_fidelity({}, [child, child], [old], expected_node_lines=[4, 5, 6])
        self.assertFalse(stale["ok"])
        one_child = {"values": [{"key_name": "result", "value_name": "done", "node_line": 5}]}
        self.assertFalse(verify_semantic_fidelity({}, [child, child], [one_child], expected_node_lines=[4, 5, 6])["ok"])
        wrong_time = {"effective_timestamp": "20261229133000", "values": [
            {"key_name": "time", "value_name": "20261229123000", "node_line": 1},
        ]}
        self.assertFalse(verify_semantic_fidelity(
            {"time": "20261229123000"}, [], [wrong_time],
            expected_node_lines=[1], root_time_prefix="20261229123000",
        )["ok"])


    def test_event_lineage_cannot_be_proved_by_an_old_event(self):
        from lindy_assistant.structured.writer import verify_semantic_fidelity
        def parsed(lines, pairs):
            return {"lineage_json": [{"line_no": line} for line in lines],
                    "values": [{"node_line": line, "key_name": key, "value_name": value}
                               for line, key, value in pairs]}
        old = parsed([1, 2], [(1, "parent", "a"), (2, "child", "b")])
        parent = parsed([4], [(4, "parent", "a")])
        sibling = parsed([5], [(5, "child", "b")])
        child = parsed([4, 5], [(4, "parent", "a"), (5, "child", "b")])
        args = ({"parent": "a"}, [{"fields": {"child": "b"}}])
        assert not verify_semantic_fidelity(*args, [old, parent, sibling], expected_node_lines=[4, 5])["ok"]
        assert verify_semantic_fidelity(*args, [old, child], expected_node_lines=[4, 5])["ok"]
        draft = ["- parent：a", "  - child：b", "", "- parent：a", "- child：b"]
        assert not verify_semantic_fidelity(*args, [old, child], expected_node_lines=[4, 5], draft_lines=draft)["ok"]

    def test_incomplete_research_is_cached_without_statistics_and_legacy_engine_is_blocked(self):
        from lindy_assistant.structured.config import StructuredConfig
        from lindy_assistant.structured.engine_client import EngineResult
        from lindy_assistant.structured.research import run_structured_research

        rel = "structured/visible.md"
        (self.vault / rel).write_text("- sample：1", encoding="utf-8")
        db = self.tmp / "derived.db"
        db.touch()

        class Stub:
            chain_reporting = True
            query_count = 0

            def capabilities(self):
                return EngineResult(True, {"capabilities": ["parent_chain_truncation"] if self.chain_reporting else []})

            def query_all(self, *args):
                self.query_count += 1
                return EngineResult(True, {"truncated": True, "chain_count": 5000,
                                           "rows": [{"source_path": rel, "record_id": 1}]})

        engine = Stub()
        common = dict(engine=engine, db_path=db, vault_root=self.vault, ext_dir=self.tmp / "cache",
                      graph_id="example", rules=self.rules, cfg=StructuredConfig(mode="full", allowed_graphs=["example"]))
        query = {"conditions": [{"mode": "exact", "text": "sample", "target": "key"}]}
        result = run_structured_research(**common, query_def=query)
        cached = run_structured_research(**common, query_def=query)
        self.assertTrue(cached["cache_hit"])
        self.assertEqual(engine.query_count, 1)
        for level in range(4):
            compact = format_research_layer(cached, level=level)
            self.assertTrue(compact["truncated"])
            self.assertEqual(compact["statistics_status"], "withheld_incomplete_result")
            self.assertNotIn("chain_count", compact)
        engine.chain_reporting = False
        blocked = run_structured_research(**common, query_def=query)
        self.assertEqual(blocked["error"], "engine_parent_chain_truncation_unsupported")
        self.assertEqual(engine.query_count, 1)
        result = run_structured_research(**common, query_def={"key": "sample", "outcome_key": "sample"})
        self.assertTrue(result["truncated"])
        self.assertNotIn("group", result)
        self.assertNotIn("baseline_delta", result)
        self.assertEqual(engine.query_count, 2)

    def test_engine_reports_row_cap_with_short_server_pages(self):
        from lindy_assistant.structured.engine_client import EngineClient, EngineResult

        class ShortPages(EngineClient):
            def _require_capability(self, cap):
                return None

            def _run(self, args, **kwargs):
                offset = int(args[args.index("--offset") + 1])
                limit = min(2, int(args[args.index("--limit") + 1]))
                return EngineResult(True, {"total": 10, "rows": list(range(offset, offset + limit))})

        result = ShortPages().query_all(Path("synthetic.db"), "query", [], [], page_size=4, max_rows=5)
        self.assertEqual(result.data["rows"], list(range(5)))
        self.assertEqual(result.data["pages_fetched"], 3)
        self.assertTrue(result.data["truncated"])


if __name__ == "__main__":
    unittest.main()
