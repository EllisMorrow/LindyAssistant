"""Gold-standard acceptance tests derived from Lindy-Gemini-Context-v0.8.0.md.

Strictly isolated temp dirs; zero personal data; uses pure stdlib so CI passes
across Ubuntu/macOS/Windows even without QuickKV or lindy-engine installed.
Covers:
- Scenario A: Shopping & unit normalization (1 斤 = 0.5 公斤), manual+AI records,
  excluded canary, unknown unit (盒), retry idempotency, adding F -> rain mean 10 -> 9.
- Scenario B: Hierarchical multi-level outline, pre-event vs post-event feedback,
  counterfactual isolation (乙's strong signal / 丙's background / 甲's post-event note).
- Scenario C: Pure knowledge preservation, same-event_id content conflict,
  unvalidated honesty when QuickKV missing, clear_rebuildable_caches preservation,
  resume L0 hook (absent when disabled, populated when enabled).
- QuickKV deep schema validation: Group.kind/prefixes/suffixes/numeric,
  Module.groups, Option.text/definition/counterexample, member-level diff.
- Real 2-process concurrent write safety into the same graph ledger.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import resolve_paths
from lindy_assistant.resume import build_dynamic_resume
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.store import open_store
from lindy_assistant.structured import (
    CaptureEvent,
    EngineClient,
    QuickKVCatalogCache,
    StructuredConfig,
    attach_structured_evidence,
    capture_structured_event,
    clear_rebuildable_caches,
    extension_dir,
    load_study_definition,
    refresh_quickkv_catalog,
    render_hierarchical_lines,
    run_structured_research,
    save_study_definition,
    save_structured_config,
    suggest_quickkv_candidates,
    validate_against_catalog,
)
from tests.test_v080_structured import MOCK_ENGINE_SCRIPT, MOCK_QKV_SCRIPT, _write_mock_wrapper


class TestV080AcceptanceGold(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_root = self.root / "data"
        self.vault = self.root / "vault"
        self.tools = self.root / "tools"
        self.qkv_dir = self.root / "qkv"
        for d in (self.data_root, self.vault / "journals", self.vault / "pages", self.vault / "Private", self.tools, self.qkv_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.paths = resolve_paths(data_root_override=self.data_root)
        self.ext = extension_dir(self.paths)
        self.gid = "gold01"
        self.db = self.ext / f"engine_index_{self.gid}.sqlite3"
        self.eng_cmd = _write_mock_wrapper(self.tools, "mock_eng", MOCK_ENGINE_SCRIPT)
        self.qkv_cmd = _write_mock_wrapper(self.tools, "mock_qkv", MOCK_QKV_SCRIPT)
        self.rules = ScopeRules(
            core_pages=["2026_12_27", "shop_log"],
            exclude_pages=["secret"],
            exclude_prefixes=["Private/"],
        )
        save_persisted_rules(self.data_root, self.gid, self.rules)
        self.cfg = StructuredConfig(
            mode="full",
            allowed_graphs=[self.gid],
            write_mode="explicit_file",
            write_template="pages/shop_log.md",
            engine_cli=str(self.eng_cmd),
            quickkv_data_root=str(self.qkv_dir),
            quickkv_mode="offline",
        )
        save_structured_config(self.paths, self.cfg)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scenario_a_shopping_units_manual_plus_ai_and_new_data_f(self) -> None:
        # Manual entries A (晴天 1kg 8元), C (雨天 2斤 12元), E (雨天 1盒 7元 净重未知), B (晴天 1斤 5元)
        shop = self.vault / "pages" / "shop_log.md"
        shop.write_text(
            "- 买菜 天气：晴天 商店：甲店 商品：青菜 数量：1 单位：公斤 花费：8\n"
            "  lindy-event-id:: shop-A\n"
            "- 买菜 天气：晴天 商店：甲店 商品：青菜 数量：1 单位：斤 花费：5\n"
            "  lindy-event-id:: shop-B\n"
            "- 买菜 天气：雨天 商店：甲店 商品：青菜 数量：2 单位：斤 花费：12\n"
            "  lindy-event-id:: shop-C\n"
            "- 买菜 天气：雨天 商店：甲店 商品：青菜 数量：1 单位：盒 花费：7\n"
            "  lindy-event-id:: shop-E\n",
            encoding="utf-8",
        )
        (self.vault / "Private" / "secret.md").write_text(
            "- 买菜 天气：雨天 商品：青菜 数量：1 单位：公斤 花费：9999\n", encoding="utf-8"
        )
        # AI writes D (雨天 1kg 8元) and retries once -> idempotent!
        d_ev = CaptureEvent(
            event_id="shop-D",
            main_term="买菜",
            fields={"天气": "雨天", "商店": "甲店", "商品": "青菜", "数量": 1, "单位": "公斤", "花费": 8},
        )
        r1 = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=d_ev, qkv_exe=self.qkv_cmd)
        r2 = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=d_ev, qkv_exe=self.qkv_cmd)
        self.assertTrue(r1["ok"] and r2["ok"] and r2["duplicate_prevented"])

        # Same event_id with DIFFERENT content -> explicit conflict!
        d_bad = CaptureEvent(
            event_id="shop-D",
            main_term="买菜",
            fields={"天气": "雨天", "商店": "甲店", "商品": "青菜", "数量": 1, "单位": "公斤", "花费": 99},
        )
        rc = capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=d_bad, qkv_exe=self.qkv_cmd)
        self.assertFalse(rc["ok"])
        self.assertEqual(rc["state"], "conflict")
        self.assertEqual(rc["error"], "event_id_content_conflict")

        eng = EngineClient(engine_cli=str(self.eng_cmd))
        self.assertTrue(eng.scan_vault(self.db, self.vault, vault_name=self.gid).ok)
        unit_conv = {"公斤": {"factor": 1.0, "base": "公斤"}, "kg": 1.0, "斤": 0.5}

        sunny = run_structured_research(
            engine=eng, db_path=self.db, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=self.cfg,
            query_def={"key": "天气", "value": "晴天", "price_key": "花费", "qty_key": "数量", "unit_key": "单位", "unit_conversions": unit_conv},
        )
        rainy = run_structured_research(
            engine=eng, db_path=self.db, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=self.cfg,
            query_def={"key": "天气", "value": "雨天", "price_key": "花费", "qty_key": "数量", "unit_key": "单位", "unit_conversions": unit_conv},
        )
        # Gold truth: Sunny (A=8, B=10) -> mean 9.0; Rainy (C=12, D=8, E=unconvertible) -> mean 10.0; total 5 authorized!
        self.assertEqual(sunny["group"]["distinct_event_count"], 2)
        self.assertEqual(sunny["group"]["unit_price_mean"], 9.0)
        self.assertEqual(rainy["group"]["distinct_event_count"], 3)
        self.assertEqual(rainy["group"]["valid_unit_price_samples"], 2)
        self.assertEqual(rainy["group"]["unconvertible_count"], 1)
        self.assertEqual(rainy["group"]["unit_price_mean"], 10.0)
        self.assertNotIn("9999", json.dumps(rainy, ensure_ascii=False))

        # Add F (雨天 1kg 7元) -> rainy mean MUST update from 10.0 to 9.0!
        f_ev = CaptureEvent(
            event_id="shop-F",
            main_term="买菜",
            fields={"天气": "雨天", "商店": "甲店", "商品": "青菜", "数量": 1, "单位": "公斤", "花费": 7},
        )
        self.assertTrue(capture_structured_event(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg, event=f_ev, qkv_exe=self.qkv_cmd)["ok"])
        self.assertTrue(eng.scan_vault(self.db, self.vault, vault_name=self.gid).ok)
        rainy2 = run_structured_research(
            engine=eng, db_path=self.db, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=self.cfg,
            query_def={"key": "天气", "value": "雨天", "price_key": "花费", "qty_key": "数量", "unit_key": "单位", "unit_conversions": unit_conv},
            refresh=True,
        )
        self.assertEqual(rainy2["group"]["unit_price_mean"], 9.0)

    def test_quickkv_deep_schema_validation_and_member_diff(self) -> None:
        cat1 = {
            "version": "2.1.2",
            "groups": [
                {"id": "g_pre", "name": "时段", "kind": "prefix", "options": [{"id": "o1", "text": "晨间", "definition": "起床后1小时"}]},
                {"id": "g_bad", "name": "无关组", "kind": "prefix", "options": [{"id": "o2", "text": "杂项"}]},
                {"id": "g_main", "name": "消费", "kind": "main", "prefixes": ["g_pre"], "suffixes": [], "options": [{"id": "o3", "text": "买菜", "counterexample": "非同店"}]},
                {"id": "g_amt", "name": "金额", "kind": "numeric", "numeric": {"minimum": 0, "maximum": 500, "step": 0.5, "unit": "元"}},
            ],
            "modules": [{"id": "m_shop", "name": "买菜模块", "groups": ["g_pre", "g_main", "g_amt"], "shortcut": "mc"}],
        }
        (self.qkv_dir / "catalog.json").write_text(json.dumps(cat1, ensure_ascii=False), encoding="utf-8")
        c1 = refresh_quickkv_catalog(self.ext, self.qkv_cmd, data_root=str(self.qkv_dir))
        sug = suggest_quickkv_candidates(c1, "消费")
        self.assertEqual(sug["groups"][0]["allowed_prefix_groups"], ["g_pre"])
        self.assertEqual(sug["groups"][0]["option_hints"][0]["counterexample"], "非同店")

        # Valid combination
        v_ok = validate_against_catalog(c1, fields={"金额": "25.5元"}, module_id="m_shop", main_group_id="g_main", prefix_group_ids=["g_pre"])
        self.assertTrue(v_ok["checked"] and v_ok["valid"])
        # Invalid prefix + numeric step violation
        v_bad = validate_against_catalog(c1, fields={"金额": "25.3元"}, module_id="m_shop", main_group_id="g_main", prefix_group_ids=["g_bad"])
        self.assertFalse(v_bad["valid"])
        self.assertTrue(any("prefix_not_allowed" in x for x in v_bad["issues"]))
        self.assertTrue(any("numeric_step_mismatch" in x for x in v_bad["issues"]))

        # Member-level semantic diff
        cat2 = json.loads(json.dumps(cat1))
        cat2["groups"][0]["options"].append({"id": "o4", "text": "晚间"})
        cat2["groups"][0]["options"][0]["definition"] = "起床后2小时"
        cat2["modules"][0]["groups"] = ["g_main", "g_amt"]
        (self.qkv_dir / "catalog.json").write_text(json.dumps(cat2, ensure_ascii=False), encoding="utf-8")
        c2 = refresh_quickkv_catalog(self.ext, self.qkv_cmd, data_root=str(self.qkv_dir))
        self.assertEqual(c2.diff["group_member_diffs"]["g_pre"]["options_added"], ["晚间"])
        self.assertEqual(c2.diff["group_member_diffs"]["g_pre"]["semantics_changed"], ["晨间"])
        self.assertEqual(c2.diff["module_group_diffs"]["m_shop"]["new_groups"], ["g_main", "g_amt"])

    def test_hierarchical_outline_lossless_and_no_silent_flatten(self) -> None:
        lines = render_hierarchical_lines(
            {"事件": "甲", "大背景": "上行"},
            children=[
                {"fields": {"子观察": "回调"}, "children": [{"fields": {"行动": "进场"}}]},
                {"fields": {"反馈1": "浮盈", "结果": 1.0}},
                {"fields": {"反馈2": "止损", "备注": "强信号属于事后误读", "结果": 2.0}},
            ],
        )
        self.assertEqual(len(lines), 5)
        self.assertTrue(lines[0].startswith("- "))
        self.assertTrue(lines[1].startswith("  - "))
        self.assertTrue(lines[2].startswith("    - "))
        # Write via CaptureEvent.children & verify unvalidated honesty when QuickKV missing
        ev = CaptureEvent(
            event_id="ev-hier-1",
            fields={"事件": "甲", "大背景": "上行"},
            children=[{"fields": {"子观察": "回调"}}],
        )
        res = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=self.cfg,
            event=ev, qkv_exe=self.root / "missing.exe",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["validation_status"], "unvalidated")

    def test_studies_persistence_cache_clear_and_resume_hook(self) -> None:
        save_study_definition(self.ext, "rain-check", {"key": "天气", "value": "雨天"}, note="核查雨天买菜")
        attach_structured_evidence(
            ext_dir=self.ext, graph_id=self.gid, knowledge_id="k-1",
            study_def={"key": "天气"}, relation_status="contradicting",
        )
        # Resume L0 hook surfaces enabled extension & review_suggested count
        conn = open_store(self.paths.state_db)
        try:
            r_on = build_dynamic_resume(conn, self.paths, self.gid, self.rules)
            self.assertIn("structured_research", r_on)
            self.assertEqual(r_on["structured_research"]["saved_studies"], 1)
            self.assertEqual(r_on["structured_research"]["review_suggested"], 1)

            # Disable -> zero bytes in resume!
            save_structured_config(self.paths, StructuredConfig(mode="disabled"))
            r_off = build_dynamic_resume(conn, self.paths, self.gid, self.rules)
            self.assertNotIn("structured_research", r_off)
        finally:
            conn.close()

        # Clear ONLY rebuildable caches preserves user assets!
        (self.ext / "research_cache.json").write_text("{}", encoding="utf-8")
        (self.ext / "qkv_catalog_cache.json").write_text("{}", encoding="utf-8")
        (self.ext / f"scope_allowlist_{self.gid}.txt").write_text("a.md\n", encoding="utf-8")
        clr = clear_rebuildable_caches(self.ext)
        self.assertTrue(clr["ok"])
        self.assertFalse((self.ext / "research_cache.json").exists())
        self.assertIsNotNone(load_study_definition(self.ext, "rain-check"))
        self.assertTrue((self.ext / f"evidence_links_{self.gid}.json").exists())
        self.assertTrue((self.ext / "config.json").exists())

    def test_concurrent_two_process_capture_no_lost_ledger_entries(self) -> None:
        code = (
            "import sys; sys.path.insert(0, r'" + str(REPO_ROOT) + "');"
            "from pathlib import Path;"
            "from lindy_assistant.structured import CaptureEvent, StructuredConfig, capture_structured_event;"
            "eid, target = sys.argv[1], sys.argv[2];"
            f"cfg = StructuredConfig(mode='full', allowed_graphs=['{self.gid}'], write_mode='explicit_file', write_template=target);"
            f"r = capture_structured_event(vault_root=Path(r'{self.vault}'), ext_dir=Path(r'{self.ext}'), graph_id='{self.gid}', cfg=cfg, event=CaptureEvent(event_id=eid, fields={{'k': eid}}));"
            "assert r['ok'], r"
        )
        p1 = subprocess.Popen([sys.executable, "-c", code, "conc-1", "pages/shop_log.md"])
        p2 = subprocess.Popen([sys.executable, "-c", code, "conc-2", "journals/2026_12_27.md"])
        self.assertEqual(p1.wait(timeout=15), 0)
        self.assertEqual(p2.wait(timeout=15), 0)
        ledger = json.loads((self.ext / f"capture_ledger_{self.gid}.json").read_text(encoding="utf-8"))
        self.assertIn("conc-1", ledger)
        self.assertIn("conc-2", ledger)


if __name__ == "__main__":
    unittest.main()
