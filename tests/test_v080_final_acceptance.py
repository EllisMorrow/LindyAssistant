"""Final v0.8.0 acceptance tests (pure stdlib, strictly isolated temp dirs).

Covers:
1. QuickKV Decimal preflight validation ("" unset bounds, Option.category skip,
   validation_authority="lindy_preflight_hint" propagated through writer).
2. structured-backup export/restore drill (excludes config/caches, tamper rejection
   with zero partial writes, conservative merge preserving newer assets and higher
   ledger rank, prevents duplicate re-write after restore, invalidates research cache).
3. All 6 same-Markdown-file concurrency & crash recovery scenarios (2-process
   distinct events, 2-process identical event_id, external edit conflict via
   expected_file_sha256, crash after write before ledger, crash at index_pending,
   and manual content preservation).
4. Disabled-mode zero-overhead compatibility.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import resolve_paths
from lindy_assistant.resume import build_dynamic_resume
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.store import open_store
from lindy_assistant.structured import (
    CaptureEvent,
    QuickKVCatalogCache,
    StructuredConfig,
    capture_structured_event,
    export_structured_assets,
    extension_dir,
    restore_structured_assets,
    save_structured_config,
    suggest_quickkv_candidates,
    validate_against_catalog,
)
from lindy_assistant.structured.quickkv_client import _group_values
from lindy_assistant.structured.writer import _load_ledger, _save_ledger


class TestV080FinalAcceptance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_root = self.root / "data"
        self.vault = self.root / "vault"
        (self.vault / "journals").mkdir(parents=True, exist_ok=True)
        self.data_root.mkdir(parents=True, exist_ok=True)
        self.paths = resolve_paths(data_root_override=self.data_root)
        self.ext = extension_dir(self.paths)
        self.gid = "finacc01"
        save_persisted_rules(self.data_root, self.gid, ScopeRules(core_pages=["2026_12_27"]))
        self.cfg = StructuredConfig(
            mode="full",
            allowed_graphs=[self.gid],
            write_mode="explicit_file",
            write_template="journals/2026_12_27.md",
            quickkv_mode="offline",
        )
        save_structured_config(self.paths, self.cfg)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_quickkv_decimal_empty_bounds_category_skip_and_authority(self) -> None:
        cache = QuickKVCatalogCache(
            available=True,
            catalog_digest="dig-1",
            version="2.1.1",
            groups=[
                {
                    "id": "g_num_unset",
                    "name": "备注值",
                    "kind": "value",
                    "numeric": {"minimum": "", "maximum": "", "step": "", "unit": "元"},
                    "options": [],
                },
                {
                    "id": "g_num_bound",
                    "name": "数量",
                    "kind": "value",
                    "numeric": {"minimum": "0.5", "maximum": "10", "step": "0.5", "unit": "kg"},
                    "options": [],
                },
                {
                    "id": "g_cat",
                    "name": "天气",
                    "kind": "modifier",
                    "options": [
                        {"id": "c1", "text": "基础分类", "category": True, "definition": "不应被选为值"},
                        {"id": "o1", "text": "晴天", "category": False, "definition": "无降水"},
                        {"id": "o2", "text": "雨天", "category": False, "definition": "有降水"},
                    ],
                },
            ],
            modules=[],
        )
        # Category header excluded from _group_values and suggest_quickkv_candidates
        self.assertEqual(_group_values(cache.groups[2]), ["晴天", "雨天"])
        sug = suggest_quickkv_candidates(cache, "天气")
        self.assertEqual(sug["groups"][0]["sample_values"], ["晴天", "雨天"])
        self.assertEqual(sug["groups"][0]["total_values"], 2)

        # Empty-string bounds treated as unset (never throws InvalidOperation/ValueError)
        ok_unset = validate_against_catalog(cache, fields={"备注值": "任意文本"})
        self.assertTrue(ok_unset["checked"])
        self.assertTrue(ok_unset["valid"])
        self.assertEqual(ok_unset["validation_authority"], "lindy_preflight_hint")

        # Valid Decimal step + unit stripping
        ok_num = validate_against_catalog(cache, fields={"数量": "2.5kg"})
        self.assertTrue(ok_num["valid"])

        # Invalid Decimal bounds & step
        bad_num = validate_against_catalog(cache, fields={"数量": "0.3kg"})
        self.assertFalse(bad_num["valid"])
        self.assertTrue(any("numeric_below_min" in x for x in bad_num["issues"]))
        bad_step = validate_against_catalog(cache, fields={"数量": "1.2kg"})
        self.assertFalse(bad_step["valid"])
        self.assertTrue(any("numeric_step_mismatch" in x for x in bad_step["issues"]))

        # Writer propagates validation_authority honestly
        (self.ext / "qkv_catalog_cache.json").write_text(json.dumps(cache.to_dict(), ensure_ascii=False), encoding="utf-8")
        ev = CaptureEvent(event_id="ev-auth-1", main_term="买菜", fields={"天气": "雨天", "数量": "2.0kg"})
        dry = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev, dry_run=True)
        self.assertEqual(dry["validation_authority"], "lindy_preflight_hint")
        res = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev)
        self.assertEqual(res["validation_authority"], "lindy_preflight_hint")
        self.assertEqual(_load_ledger(self.ext, self.gid)["ev-auth-1"]["validation_authority"], "lindy_preflight_hint")

    def test_02_backup_export_restore_tamper_and_conservative_merge(self) -> None:
        # Seed durable assets + rebuildable caches + config.json
        (self.ext / "studies.json").write_text(
            json.dumps({
                "s1": {"study_id": "s1", "updated_at": "2026-12-01T00:00:00+00:00", "query_def": {"key": "A"}},
                "s2": {"study_id": "s2", "updated_at": "2026-12-10T00:00:00+00:00", "query_def": {"key": "OLD"}},
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        _save_ledger(self.ext, self.gid, {
            "ev-hist": {"state": "indexed", "content_sha256": "aaa111", "target_rel_path": "journals/2026_12_27.md"},
            "ev-up": {"state": "verified", "content_sha256": "bbb222", "target_rel_path": "journals/2026_12_27.md"},
        })
        (self.ext / f"evidence_links_{self.gid}.json").write_text(
            json.dumps({"k1": [{"study_def": {"k": 1}, "verified_at": "2026-12-05T00:00:00+00:00", "stats": {"n": 3}}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        # Rebuildable caches (must NOT be exported)
        (self.ext / "research_cache.json").write_text('{"stale": true}', encoding="utf-8")
        (self.ext / "qkv_catalog_cache.json").write_text('{"cached": true}', encoding="utf-8")
        (self.ext / f"engine_index_{self.gid}.sqlite3").write_bytes(b"sqlite-dummy")
        (self.ext / f"scope_allowlist_{self.gid}.txt").write_text("a.md\n", encoding="utf-8")

        archive = self.root / "assets.zip"
        exp = export_structured_assets(self.ext, archive)
        self.assertTrue(exp["ok"])
        self.assertEqual(sorted(exp["files"]), [
            f"capture_ledger_{self.gid}.json",
            f"evidence_links_{self.gid}.json",
            "studies.json",
        ])
        with zipfile.ZipFile(archive, "r") as zf:
            names = set(zf.namelist())
        self.assertNotIn("config.json", names)
        self.assertNotIn("research_cache.json", names)
        self.assertNotIn("qkv_catalog_cache.json", names)
        self.assertNotIn(f"engine_index_{self.gid}.sqlite3", names)

        # Target env has NEWER s2, higher-rank ev-up=indexed, a DIFFERENT config.json, and a live research_cache.json
        target = self.root / "target_ext"
        target.mkdir()
        orig_cfg = '{"mode":"read_only","allowed_graphs":["other"]}'
        (target / "config.json").write_text(orig_cfg, encoding="utf-8")
        (target / "studies.json").write_text(
            json.dumps({"s2": {"study_id": "s2", "updated_at": "2026-12-20T00:00:00+00:00", "query_def": {"key": "NEWER"}}}, ensure_ascii=False),
            encoding="utf-8",
        )
        _save_ledger(target, self.gid, {"ev-up": {"state": "indexed", "content_sha256": "bbb222"}})
        (target / f"evidence_links_{self.gid}.json").write_text(
            json.dumps({"k1": [{"study_def": {"k": 1}, "verified_at": "2026-12-22T00:00:00+00:00", "stats": {"n": 9}}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (target / "research_cache.json").write_text('{"old_stats": 1}', encoding="utf-8")

        # Tampered archive must fail with zero partial writes!
        bad_zip = self.root / "tampered.zip"
        with zipfile.ZipFile(archive, "r") as zin, zipfile.ZipFile(bad_zip, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "studies.json":
                    data = b'{"s1": {"study_id": "tampered"}}'
                zout.writestr(item, data)
        bad_res = restore_structured_assets(bad_zip, target)
        self.assertFalse(bad_res["ok"])
        self.assertIn("checksum_mismatch", bad_res["error"])
        # Verify nothing changed on disk
        self.assertNotIn("ev-hist", _load_ledger(target, self.gid))
        self.assertTrue((target / "research_cache.json").is_file())

        # Valid conservative merge-restore
        res = restore_structured_assets(archive, target)
        self.assertTrue(res["ok"])
        self.assertFalse(res["permissions_inherited"])
        self.assertTrue(res["cache_recheck_required"])
        # config.json untouched (permissions never inherited)
        self.assertEqual((target / "config.json").read_text(encoding="utf-8"), orig_cfg)
        # research_cache invalidated
        self.assertFalse((target / "research_cache.json").exists())
        # s1 added, newer s2 preserved
        studies = json.loads((target / "studies.json").read_text(encoding="utf-8"))
        self.assertIn("s1", studies)
        self.assertEqual(studies["s2"]["query_def"]["key"], "NEWER")
        # ev-hist added, higher-rank ev-up=indexed preserved
        ledger = _load_ledger(target, self.gid)
        self.assertEqual(ledger["ev-hist"]["state"], "indexed")
        self.assertEqual(ledger["ev-up"]["state"], "indexed")
        # newer evidence kept
        evl = json.loads((target / f"evidence_links_{self.gid}.json").read_text(encoding="utf-8"))
        self.assertEqual(evl["k1"][0]["stats"]["n"], 9)

        # CLI round-trip check
        cli_zip = self.root / "cli_assets.zip"
        run = subprocess.run(
            [sys.executable, str(REPO_ROOT / "LindyAssistant" / "run_lindy.py"),
             "structured-backup", "export", "--archive", str(cli_zip),
             "--data-root", str(self.data_root), "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        self.assertTrue(json.loads(run.stdout)["ok"])

    def test_03_same_file_concurrency_and_crash_recovery_six_scenarios(self) -> None:
        journal = self.vault / "journals" / "2026_12_27.md"
        manual_header = "# 2026-12-27\n- 人工记录：早上喝茶\n  id:: manual-uuid-001\n"
        journal.write_text(manual_header, encoding="utf-8")

        worker_code = (
            "import json, sys\n"
            f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
            "from pathlib import Path\n"
            "from lindy_assistant.structured import CaptureEvent, StructuredConfig, capture_structured_event\n"
            "eid, val = sys.argv[1], sys.argv[2]\n"
            f"cfg = StructuredConfig(mode='full', allowed_graphs=[{self.gid!r}], write_mode='explicit_file', write_template='journals/2026_12_27.md', quickkv_mode='offline')\n"
            "ev = CaptureEvent(event_id=eid, main_term='并发', fields={'项': val})\n"
            f"r = capture_structured_event(vault_root=Path({str(self.vault)!r}), ext_dir=Path({str(self.ext)!r}), graph_id={self.gid!r}, cfg=cfg, event=ev)\n"
            "print(json.dumps(r, ensure_ascii=False))\n"
        )

        # (a) Two processes appending DIFFERENT events to the SAME journal file
        p1 = subprocess.Popen([sys.executable, "-c", worker_code, "conc-diff-1", "甲"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        p2 = subprocess.Popen([sys.executable, "-c", worker_code, "conc-diff-2", "乙"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        o1, e1 = p1.communicate(timeout=15)
        o2, e2 = p2.communicate(timeout=15)
        self.assertEqual(p1.returncode, 0, e1)
        self.assertEqual(p2.returncode, 0, e2)
        self.assertTrue(json.loads(o1)["ok"] and json.loads(o2)["ok"])
        txt = journal.read_text(encoding="utf-8")
        self.assertIn("conc-diff-1", txt)
        self.assertIn("conc-diff-2", txt)
        # (f) Manual prose & UUID preserved intact
        self.assertIn("人工记录：早上喝茶", txt)
        self.assertIn("id:: manual-uuid-001", txt)

        # (b) Two processes submitting the EXACT SAME event_id simultaneously -> exactly 1 written!
        p3 = subprocess.Popen([sys.executable, "-c", worker_code, "conc-same-1", "同"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        p4 = subprocess.Popen([sys.executable, "-c", worker_code, "conc-same-1", "同"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        o3, e3 = p3.communicate(timeout=15)
        o4, e4 = p4.communicate(timeout=15)
        self.assertEqual(p3.returncode, 0, e3)
        self.assertEqual(p4.returncode, 0, e4)
        r3, r4 = json.loads(o3), json.loads(o4)
        self.assertTrue(r3["ok"] and r4["ok"])
        self.assertEqual(sum(1 for r in (r3, r4) if r.get("duplicate_prevented")), 1)
        self.assertEqual(journal.read_text(encoding="utf-8").count("lindy-event-id:: conc-same-1"), 1)

        # (c) Concurrent external edit conflict via optimistic expected_file_sha256
        stale_sha = hashlib.sha256(journal.read_bytes()).hexdigest()
        journal.write_text(journal.read_text(encoding="utf-8") + "- Tine 外部编辑\n", encoding="utf-8")
        ext_ev = CaptureEvent(event_id="ev-ext-1", main_term="冲突测试", fields={"k": "v"}, expected_file_sha256=stale_sha)
        cr = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ext_ev)
        self.assertFalse(cr["ok"])
        self.assertEqual(cr["state"], "conflict")
        self.assertEqual(cr["error"], "file_modified_concurrently")
        self.assertIn("Tine 外部编辑", journal.read_text(encoding="utf-8"))

        # (d) Crash after file write BEFORE ledger update -> retry recovers ledger without duplicating
        journal.write_text(
            journal.read_text(encoding="utf-8") + "- 崩溃前写入\n  lindy-event-id:: ev-crash-ledger\n",
            encoding="utf-8",
        )
        led_before = _load_ledger(self.ext, self.gid)
        self.assertNotIn("ev-crash-ledger", led_before)
        rec = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg,
            event=CaptureEvent(event_id="ev-crash-ledger", main_term="崩溃前写入", fields={}),
        )
        self.assertTrue(rec["ok"])
        self.assertTrue(rec["duplicate_prevented"])
        self.assertEqual(rec["state"], "verified")
        self.assertEqual(journal.read_text(encoding="utf-8").count("lindy-event-id:: ev-crash-ledger"), 1)
        self.assertEqual(_load_ledger(self.ext, self.gid)["ev-crash-ledger"]["state"], "verified")

        # (e) Crash after write+ledger BEFORE engine index (`index_pending`) -> retry indexes ONLY
        ev_idx = CaptureEvent(event_id="ev-crash-idx", main_term="待索引", fields={"a": "1"})
        r_fail = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev_idx,
            index_callback=lambda _p: (False, "simulated_index_crash"),
        )
        self.assertTrue(r_fail["ok"])
        self.assertEqual(r_fail["state"], "index_pending")
        idx_calls = []
        r_ok = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev_idx,
            index_callback=lambda p: (idx_calls.append(p) or True, ""),
        )
        self.assertTrue(r_ok["ok"])
        self.assertTrue(r_ok["duplicate_prevented"])
        self.assertEqual(r_ok["state"], "indexed")
        self.assertEqual(len(idx_calls), 1)
        self.assertEqual(journal.read_text(encoding="utf-8").count("lindy-event-id:: ev-crash-idx"), 1)

    def test_04_disabled_mode_zero_overhead(self) -> None:
        dis_root = self.root / "disabled_data"
        dis_root.mkdir()
        dis_paths = resolve_paths(data_root_override=dis_root)
        conn = open_store(dis_paths.state_db)
        try:
            res = build_dynamic_resume(conn, dis_paths, self.gid, ScopeRules())
        finally:
            conn.close()
        self.assertNotIn("structured_research", res)
        self.assertFalse((dis_root / "structured_research").exists())

    def test_05_time_prefix_guard_auto_reorder_and_conflict_rejection(self) -> None:
        from lindy_assistant.structured.quickkv_client import render_kv_line

        # QuickKV native Token.render syntax (`-` between modifiers, `+` between roles)
        self.assertEqual(
            render_kv_line({"强度": "强"}, main_term="观察主词", prefixes=["前置", "强化"], suffixes=["后缀甲"]),
            ["- 前置-强化+观察主词+后缀甲 强度：强"],
        )
        # Multi-value uses native `、`, preserving `/` inside paths/URLs
        self.assertEqual(
            render_kv_line({"形态": ["窄空", "底部"], "路径": "a/b/c"}),
            ["- 形态：窄空、底部 路径：a/b/c"],
        )
        # Time prefix with timestamp stays strictly separated at line head before native token
        self.assertEqual(
            render_kv_line({"强度": "强"}, main_term="B时间-0930 观察主词", prefixes=["前置", "强化"], suffixes=["后缀甲"]),
            ["- B时间-0930 前置-强化+观察主词+后缀甲 强度：强"],
        )
        # Time prefix without timestamp stays strictly separated at line head
        self.assertEqual(
            render_kv_line({"强度": "强"}, main_term="B时间-观察主词", prefixes=["前置", "强化"]),
            ["- B时间- 前置-强化+观察主词 强度：强"],
        )
        # Ambiguous: both main_term and prefixes carry time prefixes -> rejected cleanly
        bad_dual = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg,
            event=CaptureEvent(event_id="ev-tp-conflict", main_term="B时间-0930 观察主词", prefixes=["A时间-"], fields={"强度": "强"}),
        )
        self.assertFalse(bad_dual["ok"])
        self.assertEqual(bad_dual["state"], "failed")
        self.assertIn("conflicting_time_prefixes", bad_dual["error"])

        # Ambiguous: time prefix buried after ordinary prefix -> rejected cleanly
        bad_buried = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg,
            event=CaptureEvent(event_id="ev-tp-buried", main_term="观察主词", prefixes=["前置", "B时间-"], fields={"强度": "强"}),
        )
        self.assertFalse(bad_buried["ok"])
        self.assertEqual(bad_buried["state"], "failed")
        self.assertIn("ambiguous_time_prefix_position", bad_buried["error"])

    def test_06_event_id_resolved_from_source_and_no_silent_overwrite(self) -> None:
        from lindy_assistant.structured.research import _stats_for_records

        md = (
            "- 观察 天气：晴 分数：8\n"
            "  lindy-event-id:: real-ev-1\n"
            "- 观察复盘 天气：晴 分数：9\n"
            "  lindy-event-id:: real-ev-1\n"
            "- 观察二 天气：晴 分数：6\n"
            "  lindy-event-id:: real-ev-2\n"
        )
        (self.vault / "journals" / "2026_12_27.md").write_text(md, encoding="utf-8")
        # Simulate real lindy-engine rows where `lindy-event-id::` is ignored as a Logseq property!
        r_a = {"relative_path": "journals/2026_12_27.md", "source_line": "1-2", "record_uid": "u1",
               "record_values": [{"key_name": "天气", "value_name": "晴"}, {"key_name": "分数", "value_name": "8"}]}
        r_b = {"relative_path": "journals/2026_12_27.md", "source_line": "3-4", "record_uid": "u2",
               "record_values": [{"key_name": "天气", "value_name": "晴"}, {"key_name": "分数", "value_name": "9"}]}
        r_c = {"relative_path": "journals/2026_12_27.md", "source_line": "5-6", "record_uid": "u3",
               "record_values": [{"key_name": "天气", "value_name": "晴"}, {"key_name": "分数", "value_name": "6"}]}

        # 1. Default `strict`: order-independent & refuses silent overwrite across ALL permutations!
        for perm in ([r_a, r_b, r_c], [r_b, r_a, r_c], [r_c, r_b, r_a]):
            stats = _stats_for_records(
                perm, outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]),
            )
            self.assertEqual(stats["associated_record_count"], 3)
            self.assertEqual(stats["distinct_event_count"], 2)
            self.assertEqual(stats["multi_record_event_count"], 1)
            self.assertEqual(stats["ambiguous_event_count"], 1)
            self.assertEqual(stats["event_aggregation_policy"], "strict")
            self.assertEqual(stats["aggregation_status"], "ambiguous_multi_record_events")
            self.assertEqual(stats["identity_precision"], "explicit_event_id")
            self.assertEqual(stats["numeric_mean"], 6.0)  # ONLY unambiguous real-ev-2!
            self.assertEqual(stats["ambiguous_events"][0]["distinct_values"], ["8", "9"])

        # 2. Explicit order-independent numeric policies
        for pol, exp_mean in (("mean", 7.25), ("min", 7.0), ("max", 7.5), ("sum", 11.5)):
            s1 = _stats_for_records([r_a, r_b, r_c], outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]), event_aggregation=pol)
            s2 = _stats_for_records([r_b, r_a, r_c], outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]), event_aggregation=pol)
            self.assertEqual(s1["numeric_mean"], exp_mean, pol)
            self.assertEqual(s2["numeric_mean"], exp_mean, pol)
            self.assertEqual(s1["ambiguous_event_count"], 0)
            self.assertEqual(s1["aggregation_status"], "aggregated_by_policy")

        # 3. `latest`/`first` without timestamps -> deterministic location sort + explicit order_fallback_used flag
        s_lat = _stats_for_records([r_b, r_a, r_c], outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]), event_aggregation="latest")
        self.assertEqual(s_lat["numeric_mean"], 7.5)
        self.assertTrue(s_lat["order_fallback_used"])
        s_fst = _stats_for_records([r_b, r_a, r_c], outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]), event_aggregation="first")
        self.assertEqual(s_fst["numeric_mean"], 7.0)
        self.assertTrue(s_fst["order_fallback_used"])

        # 4. Identical duplicate values deduplicate cleanly without ambiguity
        r_a_dup = dict(r_a, source_line="3-4", record_uid="u2_dup")
        s_dup = _stats_for_records([r_a, r_a_dup, r_c], outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]))
        self.assertEqual(s_dup["ambiguous_event_count"], 0)
        self.assertEqual(s_dup["aggregation_status"], "exact")
        self.assertEqual(s_dup["numeric_mean"], 7.0)

        # 5. Explicit timestamps override line order for `latest`/`first`
        rt1 = dict(r_a, effective_timestamp="2026-12-27T10:00:00")  # later timestamp on earlier line!
        rt2 = dict(r_b, effective_timestamp="2026-12-27T09:00:00")
        s_ts = _stats_for_records([rt2, rt1, r_c], outcome_key="分数", vault_root=self.vault, rules=ScopeRules(core_pages=["2026_12_27"]), event_aggregation="latest")
        self.assertEqual(s_ts["numeric_mean"], 7.0)  # (8 + 6) / 2
        self.assertFalse(s_ts["order_fallback_used"])

    def test_07_p0_batch_children_ordered_fields_and_disk_reconcile(self) -> None:
        from lindy_assistant.structured.cli_handlers import _load_events_file
        from lindy_assistant.structured.quickkv_client import render_kv_line

        # Combo key + combo value + native `、` multi-value + intact `/` path
        line = render_kv_line([
            {
                "key": {"main": "行动", "prefixes": ["优先", "远程"], "suffixes": ["待确认", "复查"]},
                "values": [{"main": "核对", "prefixes": ["优先"], "suffixes": ["复查"]}, "整理"],
            },
            {"key": "路径", "values": ["a/b/c"]},
        ], time_prefix="B时间-0930")
        self.assertEqual(line, ["- B时间-0930 优先-远程+行动+待确认-复查：优先+核对+复查、整理 路径：a/b/c"])

        # _load_events_file preserves children & ordered_fields, rejects unknown & garbage
        good = self.root / "good_batch.json"
        good.write_text(json.dumps([{
            "event_id": "b-hier-1",
            "main_term": "主记录",
            "fields": {"方向": "上行"},
            "children": [{"fields": {"结果": "通过"}}],
        }], ensure_ascii=False), encoding="utf-8")
        evs = _load_events_file(str(good))
        self.assertEqual(len(evs), 1)
        self.assertEqual(len(evs[0].children), 1)

        bad_u = self.root / "bad_u.json"
        bad_u.write_text(json.dumps([{"fields": {"a": 1}, "extra_unknown": True}]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unknown_event_fields"):
            _load_events_file(str(bad_u))

        bad_e = self.root / "bad_e.json"
        bad_e.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "empty_events_batch"):
            _load_events_file(str(bad_e))

        # Retry reconciles against disk (detects manual deletion/edit!)
        ev = CaptureEvent(event_id="ev-disk-rec", main_term="核验", fields={"值": "1"})
        capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev)
        r_same = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev)
        self.assertEqual(r_same["disk_state"], "present_matched")
        jpath = self.vault / "journals" / "2026_12_27.md"
        jpath.write_text(jpath.read_text(encoding="utf-8") + "\n- 人工补注\n", encoding="utf-8")
        r_mod = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev)
        self.assertEqual(r_mod["disk_state"], "modified_on_disk")
        jpath.unlink()
        r_del = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev)
        self.assertFalse(r_del["ok"])
        self.assertEqual(r_del["disk_state"], "deleted_on_disk")

    def test_08_visibility_core_prefixes_schema_and_source_root_guard(self) -> None:
        from lindy_assistant.scope import ScopeRules, classify_page
        from lindy_assistant.structured.engine_client import EngineResult
        from lindy_assistant.structured.research import run_structured_research

        # 1. `catalog_only` target -> dry_run warns, write returns `written_not_queryable` (NEVER fake `indexed`!)
        strict_rules = ScopeRules(core_pages=["allowed_only"], exclude_prefixes=["Private/"])
        ev_cat = CaptureEvent(
            event_id="ev-cat-only",
            target_rel_path="journals/2026_12_28.md",
            main_term="日记记录",
            fields={"项": "测试"},
        )
        dry = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg,
            event=ev_cat, dry_run=True, rules=strict_rules,
        )
        self.assertEqual(dry["research_visibility"], "catalog_only_not_queryable")
        wr = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg,
            event=ev_cat, index_callback=lambda _p: (True, ""), rules=strict_rules,
        )
        self.assertTrue(wr["ok"])
        self.assertEqual(wr["state"], "written_not_queryable")
        self.assertEqual(wr["research_visibility"], "catalog_only_not_queryable")

        # 2. Recurring `core_prefixes` works across 2026/2027/2028+, while `exclude_prefixes` ALWAYS wins!
        rec_rules = ScopeRules(core_prefixes=["journals/"], exclude_prefixes=["Private/"])
        self.assertEqual(classify_page("journals/2027_01_01.md", rec_rules), "core")
        self.assertEqual(classify_page("journals/2028_12_31.md", rec_rules), "core")
        self.assertEqual(classify_page("Private/2027_01_01.md", rec_rules), "exclude")
        self.assertEqual(classify_page("pages/unlisted.md", rec_rules), "catalog_only")

        # 3. Post-query defense-in-depth blocks rogue out-of-vault-root rows BEFORE aggregation!
        class RogueEngine:
            def is_configured(self) -> bool:
                return True
            def query_all(self, *_args, **_kwargs) -> EngineResult:
                return EngineResult(ok=True, data={
                    "rows": [{"source_path": str(self.other_root / "pages" / "leak.md"), "record_values": [{"key_name": "k", "value_name": "9999"}]}],
                    "total": 1, "truncated": False, "pages_fetched": 1,
                })
        rogue = RogueEngine()
        rogue.other_root = self.root / "other_vault"  # type: ignore[attr-defined]
        db_dummy = self.ext / f"engine_index_{self.gid}.sqlite3"
        db_dummy.write_bytes(b"sqlite-dummy")
        res_leak = run_structured_research(
            engine=rogue,  # type: ignore[arg-type]
            db_path=db_dummy, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=strict_rules, cfg=self.cfg,
            query_def={"mode": "query", "key": "k", "outcome_key": "k"},
            refresh=True,
        )
        self.assertFalse(res_leak["ok"])
        self.assertIn("source_root_violation", res_leak["error"])

        # 4. `structured-status --schema --json` returns concise actionable examples!
        run = subprocess.run(
            [sys.executable, str(REPO_ROOT / "LindyAssistant" / "run_lindy.py"),
             "structured-status", "--schema", "--data-root", str(self.data_root), "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        sj = json.loads(run.stdout)
        self.assertIn("capture_event_example", sj["schema"])
        self.assertIn("compare_research_example", sj["schema"])

    def test_09_structured_dir_discovery_verify_callback_and_no_fake_full(self) -> None:
        from lindy_assistant.structured.engine_client import collect_allowed_rel_paths

        # 1. `structured/` discovered ONLY when explicitly granted via `core_prefixes`,
        #    while `Private/`, `.git/`, and dot-dirs stay strictly excluded!
        sdir = self.vault / "structured"
        sdir.mkdir(exist_ok=True)
        (sdir / "2026_12_28.md").write_text("- 测试\n", encoding="utf-8")
        (sdir / ".hidden.md").write_text("- 隐藏\n", encoding="utf-8")
        pdir = self.vault / "Private"
        pdir.mkdir(exist_ok=True)
        (pdir / "secret.md").write_text("- 秘密\n", encoding="utf-8")
        (self.vault / "structured" / "Private").mkdir(exist_ok=True)
        (self.vault / "structured" / "Private" / "leak.md").write_text("- 泄漏\n", encoding="utf-8")

        # Without core_prefixes -> structured/ NOT discovered (default unchanged!)
        rel_none = collect_allowed_rel_paths(self.vault, ScopeRules(core_pages=["other"], exclude_prefixes=["Private/"]))
        self.assertEqual(rel_none, [])

        # With core_prefixes=["structured/"] -> structured/2026_12_28.md discovered, hidden & Private blocked!
        rel_ok = collect_allowed_rel_paths(
            self.vault, ScopeRules(core_prefixes=["structured/"], exclude_prefixes=["Private/"]),
        )
        self.assertEqual(rel_ok, ["structured/2026_12_28.md"])

        # 2. Failed verify_queryable_callback -> NEVER stamps `indexed`!
        rules_s = ScopeRules(core_prefixes=["structured/"], exclude_prefixes=["Private/"])
        ev_vq = CaptureEvent(event_id="ev-vq-fail", target_rel_path="structured/2026_12_28.md", main_term="项", fields={"v": "1"})
        res_vq = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev_vq,
            index_callback=lambda _p: (True, ""),
            verify_queryable_callback=lambda _p, _r, _e: (False, "allowlist_missing:structured/2026_12_28.md"),
            rules=rules_s,
        )
        self.assertTrue(res_vq["ok"])
        self.assertEqual(res_vq["state"], "written_not_queryable")
        self.assertEqual(res_vq["research_visibility"], "not_verified_in_index")
        self.assertIn("allowlist_missing", res_vq["visibility_reason"])

        # 3. Event with structured roles (prefixes/suffixes) but unverified QuickKV -> NEVER `validated_full`!
        ev_role = CaptureEvent(event_id="ev-role-unver", target_rel_path="structured/role.md", main_term="行动", prefixes=["优先"], suffixes=["复查"], fields={"评": "1"})
        res_role = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=ev_role,
            rules=rules_s,
        )
        self.assertNotEqual(res_role["validation_status"], "validated_full")
        self.assertEqual(res_role["role_validation_status"], "unverified_roles")

        # 4. `structured-status --discover --json` returns non-empty modules + separated categories!
        (self.ext / "qkv_catalog_cache.json").write_text(json.dumps({
            "available": True, "catalog_digest": "d1", "version": "2.1.2",
            "groups": [{"id": "g1", "name": "常规分类", "kind": "ordinary", "options": [
                {"id": "c1", "text": "动作类", "category": True},
                {"id": "o1", "text": "整理", "category": False, "parent": "c1"},
            ]}],
            "modules": [
                {"id": "m_empty", "name": "空模块", "groups": []},
                {"id": "m_real", "name": "综合研究", "groups": ["g1"]},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        dr = subprocess.run(
            [sys.executable, str(REPO_ROOT / "LindyAssistant" / "run_lindy.py"),
             "structured-status", "--discover", "--data-root", str(self.data_root), "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(dr.returncode, 0, dr.stderr)
        dj = json.loads(dr.stdout)
        self.assertEqual(dj["quickkv_candidates"]["modules"][0]["name"], "综合研究")
        self.assertEqual(dj["quickkv_candidates"]["groups"][0]["sample_values"], ["整理"])
        self.assertEqual(dj["quickkv_candidates"]["groups"][0]["categories"], ["动作类"])


if __name__ == "__main__":
    unittest.main()
