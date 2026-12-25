"""P1-B regression tests: sparse retrieval cues (alias / phenomenon_cue / confusable),
noise & secret filtering, cue_rev concurrency, fact-hash staleness, scoped query_aliases,
host AI multi-query semantic bridge fusion, v9->v10 migration, backup/restore durability,
local FTS5 rebuild, safe degradation without FTS5, and CLI smoke (v0.3.26)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant import search_index  # noqa: E402
from lindy_assistant.backup import export_backup, restore_backup  # noqa: E402
from lindy_assistant.cues import (  # noqa: E402
    CUE_META_UNAVAILABLE_ERR,
    CueMetaUnavailableError,
    get_current_cue_rev,
    list_knowledge_cues,
    list_knowledge_cues_checked,
    resolve_scoped_aliases,
    set_knowledge_cues,
)
from lindy_assistant.knowledge import (  # noqa: E402
    DIALOGUE_SOURCE_PAGE,
    EvidenceSource,
    KnowledgeItem,
    ingest_l2_item,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
    retract_knowledge_item,
    sync_rules_revocation,
)
from lindy_assistant.paths import ensure_dirs, resolve_paths  # noqa: E402
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-p1b-") as td:
        r = Path(td)
        data = r / "data"
        data.mkdir()
        kdir = data / "knowledge"
        kdir.mkdir()
        db = data / "state.db"
        conn = open_store(db)
        gid = "p1bg01"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "园艺笔记", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "敏感笔记", "exclude", 1, 10, "fp2", "pfp2", "fresh", "complete", None, None))
        conn.commit()
        rules = ScopeRules.from_dict({"core_pages": ["园艺笔记"], "exclude_pages": ["敏感笔记"]})

        # 1. Create canonical gardening item + competing item
        ok1, kid_hyp = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="园艺-根系", title="盆栽根系缺氧",
                content="盆底长期积水会导致根部无法呼吸并出现烂根风险。",
                kind="experience", source_graph_id=gid, source_page="园艺笔记", source_fingerprint="fp1",
            ),
            effective_rules=rules,
        )
        ok2, kid_dry = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="园艺-根系", title="盆栽长期缺水",
                content="土壤干透发白时植物叶片会因失水下垂。",
                kind="experience", source_graph_id=gid, source_page="园艺笔记", source_fingerprint="fp1",
            ),
            effective_rules=rules,
        )
        assert ok1 and ok2

        # 2. Set three distinct cue types + verify dedup + generic noise filtered + fact revision untouched!
        ok_c, res_c = set_knowledge_cues(
            conn, gid, kid_hyp,
            aliases=["根部缺氧", "Root hypoxia", "root hypoxia", "问题", "x"],
            phenomenon_cues=["土一直很湿，叶子却开始发黄", "Leaves wilt despite wet soil"],
            confusables=["缺水", "营养缺乏"],
            agent="test",
            effective_rules=rules,
        )
        fact_rev_after = conn.execute("SELECT revision FROM knowledge_items WHERE knowledge_id=?", (kid_hyp,)).fetchone()[0]
        checks["cues_stored_deduped_and_fact_rev_untouched"] = (
            ok_c
            and res_c["cue_rev"] == 1
            and res_c["updated_kinds"] == {"alias": 2, "phenomenon_cue": 2, "confusable": 2}
            and len(res_c["rejected"]) == 2
            and fact_rev_after == 1
        )

        # Secret rejection
        ok_sec, res_sec = set_knowledge_cues(
            conn, gid, kid_dry,
            aliases=["sk-1234567890abcdefghijklmnop"],
        )
        checks["cue_secret_rejected"] = (not ok_sec and "secret" in str(res_sec.get("error")))

        # Optimistic cue_rev conflict protection
        ok_conf, res_conf = set_knowledge_cues(conn, gid, kid_hyp, aliases=["根部窒息"], expected_cue_rev=0, effective_rules=rules)
        ok_norev, res_norev = set_knowledge_cues(conn, gid, kid_hyp, aliases=["根部窒息"], effective_rules=rules)
        checks["cue_rev_concurrency_protected"] = (
            not ok_conf
            and "cue_rev_conflict" in str(res_conf.get("error"))
            and not ok_norev
            and "expected_cue_rev_required" in str(res_norev.get("error"))
        )

        # 3. alias matches directly; phenomenon_cue recalls on zero-literal-overlap (CN & EN); confusable NEVER boosts!
        p_al, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules)
        p_ph_cn, _ = recall_knowledge_compact_with_budget(conn, gid, query="土一直很湿叶子却发黄", effective_rules=rules)
        p_ph_en, _ = recall_knowledge_compact_with_budget(conn, gid, query="Leaves wilt despite wet soil", effective_rules=rules)
        p_cf, _ = recall_knowledge_compact_with_budget(conn, gid, query="缺水", effective_rules=rules)
        # Default recall omits explain fields (zero token bloat); explain=True adds why + cf!
        p_def, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules, explain=False)
        p_exp, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules, explain=True)
        checks["alias_phenomenon_hit_confusable_isolated_and_explain_opt_in"] = (
            [it["t"] for it in p_al["items"]] == ["盆栽根系缺氧"]
            and any(it["t"] == "盆栽根系缺氧" for it in p_ph_cn["items"])
            and [it["t"] for it in p_ph_en["items"]] == ["盆栽根系缺氧"]
            and [it["t"] for it in p_cf["items"]] == ["盆栽长期缺水"]
            and "why" not in p_def["items"][0]
            and "cf" not in p_def["items"][0]
            and p_exp["items"][0].get("why") == "alias"
            and "缺水" in (p_exp["items"][0].get("cf") or [])
        )

        # 4. Ranking: direct title hit beats alias/phenomenon cue hit
        p_rank, _ = recall_knowledge_compact_with_budget(conn, gid, query="盆栽根系缺氧", effective_rules=rules)
        checks["direct_title_beats_cue"] = (p_rank["items"][0]["t"] == "盆栽根系缺氧")

        # 5. Substantive fact edit marks cues stale (timestamp-only touch keeps them active!)
        conn.execute("UPDATE knowledge_items SET updated_at='2026-12-25T00:00:00+00:00' WHERE knowledge_id=?", (kid_hyp,))
        conn.commit()
        cues_ts = list_knowledge_cues(conn, gid, kid_hyp, effective_rules=rules)
        ok_rev, _ = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="园艺-根系", title="盆栽根系缺氧",
                content="更新后的结论：需结合根系颜色与气味综合判断，不只看盆底积水。",
                kind="experience", source_graph_id=gid, source_page="园艺笔记", source_fingerprint="fp1",
                knowledge_id=kid_hyp, expected_rev=1,
            ),
            effective_rules=rules,
        )
        cues_after_edit_active = list_knowledge_cues(conn, gid, kid_hyp, include_stale=False, effective_rules=rules)
        cues_after_edit_all = list_knowledge_cues(conn, gid, kid_hyp, include_stale=True, effective_rules=rules)
        p_stale_cue, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules)
        checks["fact_edit_stales_cues_timestamp_keeps_active"] = (
            len(cues_ts) == 6
            and ok_rev
            and len(cues_after_edit_active) == 0
            and len(cues_after_edit_all) == 6
            and all(c["status"] == "stale" for c in cues_after_edit_all)
            and len(p_stale_cue["items"]) == 0
        )

        # Re-establish fresh cue on rev=2, then test pure local FTS5 rebuild & withdrawn purge
        ok_c2, _ = set_knowledge_cues(conn, gid, kid_hyp, aliases=["Root hypoxia"], expected_cue_rev=1, agent="test", effective_rules=rules)
        conn.execute("DELETE FROM knowledge_fts")
        conn.execute("DELETE FROM meta WHERE key='fts_built'")
        conn.commit()
        search_index.rebuild_fts_index(conn, commit=True)
        p_rb, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules)
        # Safe degradation without FTS5 still finds alias cues!
        orig_cache = search_index._FTS5_AVAILABLE_CACHE.get("global")
        try:
            search_index._FTS5_AVAILABLE_CACHE["global"] = False
            p_fb, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules)
        finally:
            if orig_cache is None:
                search_index._FTS5_AVAILABLE_CACHE.pop("global", None)
            else:
                search_index._FTS5_AVAILABLE_CACHE["global"] = orig_cache
        # Backup export & restore preserves durable cues!
        paths = resolve_paths(str(data), trial=False)
        ensure_dirs(paths)
        (data / "config.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "query_aliases": {
                        "模型": {
                            "global": [],
                            "topics": {
                                "编程": ["数据模型"],
                                "心理": ["认知模型"],
                            },
                        },
                        "缓酵": ["冷藏发酵"],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        # Withdraw kid_hyp -> cues MUST NOT leak from recall or FTS5
        ok_wd, _ = retract_knowledge_item(conn, kdir, gid, kid_hyp, 2, reason="测试撤回", effective_rules=rules)
        p_wd, _ = recall_knowledge_compact_with_budget(conn, gid, query="Root hypoxia", effective_rules=rules)
        ok_cue_wd, _ = set_knowledge_cues(conn, gid, kid_hyp, aliases=["复活测试"], expected_cue_rev=2, effective_rules=rules)
        conn.close()

        checks["rebuild_degrade_and_withdrawn_cue_protection"] = (
            ok_c2
            and len(p_rb["items"]) == 1
            and len(p_fb["items"]) == 1
            and ok_wd
            and len(p_wd["items"]) == 0
            and not ok_cue_wd
        )

        # 6. Scoped query_aliases: zero recursion, zero cross-domain leakage
        raw_al = {
            "模型": {"global": ["通用框架"], "topics": {"编程": ["数据模型"], "心理": ["认知模型"]}},
            "数据模型": ["关系模式"],  # MUST NOT chain from 模型 -> 数据模型 -> 关系模式!
        }
        r_prog = resolve_scoped_aliases(raw_al, topic="编程-后端")
        r_psy = resolve_scoped_aliases(raw_al, topic="心理")
        r_none = resolve_scoped_aliases(raw_al, topic=None)
        checks["scoped_aliases_no_leak_no_recursion"] = (
            "数据模型" in r_prog.get("模型", [])
            and "认知模型" not in r_prog.get("模型", [])
            and "关系模式" not in r_prog.get("模型", [])
            and "认知模型" in r_psy.get("模型", [])
            and "数据模型" not in r_psy.get("模型", [])
            and r_none.get("模型") == ["通用框架"]
        )

        # 7. Host AI multi-query semantic bridge: synonymous rewrites do NOT inflate score over direct match
        conn = open_store(db)
        _, kid_direct = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="编程-后端", title="缓存失效策略",
                content="缓存失效策略需考虑并发击穿。",
                kind="experience", source_graph_id=gid, source_page="园艺笔记", source_fingerprint="fp1",
            ),
            effective_rules=rules,
        )
        set_knowledge_cues(conn, gid, kid_direct, aliases=["cache invalidation", "缓存过期"], agent="test", effective_rules=rules)
        p_mq, _ = recall_knowledge_compact_with_budget(
            conn, gid,
            queries=["缓存失效", "cache invalidation", "缓存过期"],
            effective_rules=rules,
            explain=True,
        )
        # Single-item direct vs multi-query cap verification via _score_item_fields_ex
        from lindy_assistant.knowledge import _extract_query_spec, _score_item_fields_ex  # noqa: E402
        s_one, _, _ = _score_item_fields_ex(
            *_extract_query_spec(["缓存失效"]),
            topic="T", title="缓存失效", content="正文", conditions=[], exceptions=[],
            source_page="P", all_source_names="P", kind="experience", layer="judgment",
            prefer_layer=None, intent_layer="",
            alias_cues=["cache invalidation", "缓存过期", "cache expiry"],
        )
        mq_list = ["缓存失效", "cache invalidation", "缓存过期", "cache expiry"]
        s_syn, _, _ = _score_item_fields_ex(
            *_extract_query_spec(mq_list),
            topic="T", title="缓存失效", content="正文", conditions=[], exceptions=[],
            source_page="P", all_source_names="P", kind="experience", layer="judgment",
            prefer_layer=None, intent_layer="",
            alias_cues=["cache invalidation", "缓存过期", "cache expiry"],
            per_query_specs=[_extract_query_spec([q]) for q in mq_list],
        )
        checks["multi_query_fusion_bounded_no_inflation"] = (
            len(p_mq["items"]) == 1
            and p_mq["items"][0]["t"] == "缓存失效策略"
            and (s_syn - s_one) <= 1.51
        )
        conn.close()

        # 8. Backup export/restore preserves knowledge_cues AND scoped query_aliases
        arc = r / "backup_p1b.zip"
        export_backup(paths, arc, include_query_aliases=True)
        rest_dir = r / "restored"
        ok_rst, _ = restore_backup(arc, rest_dir)
        rc = open_store(rest_dir / "state.db")
        rest_cues = list_knowledge_cues(rc, gid, kid_direct, effective_rules=rules)
        rc.close()
        rest_cfg = json.loads((rest_dir / "config.json").read_text(encoding="utf-8"))
        checks["backup_preserves_cues_and_scoped_aliases"] = (
            ok_rst
            and len(rest_cues) == 2
            and "topics" in rest_cfg["query_aliases"]["模型"]
            and rest_cfg["query_aliases"]["缓酵"] == ["冷藏发酵"]
        )

        # 9. Legacy v9 DB auto-upgrades to v10 with .bak-v9 backup & existing knowledge intact
        v9_db = r / "legacy_v9.db"
        c9 = sqlite3.connect(v9_db)
        c9.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c9.execute("INSERT INTO meta VALUES ('schema_version', '9')")
        c9.execute("CREATE TABLE knowledge_items (knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]', exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'unknown', updated_by TEXT NOT NULL DEFAULT 'unknown', updated_at TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, supersedes_id TEXT NOT NULL DEFAULT '', evidence_scope TEXT NOT NULL DEFAULT 'full', unverified_notes_json TEXT NOT NULL DEFAULT '[]')")
        c9.execute("INSERT INTO knowledge_items VALUES ('11111111-1111-4111-8111-111111111111','g9','T','OldV9','Body','experience','active','[]','[]','2026','a','a','2026',1,'','full','[]')")
        c9.commit()
        c9.close()
        c10 = open_store(v9_db)
        ver10 = int(c10.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0])
        has_kc = c10.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='knowledge_cues'").fetchone() is not None
        kept_title = c10.execute("SELECT title FROM knowledge_items").fetchone()[0]
        c10.close()
        checks["v9_to_v10_migration_with_backup"] = (
            ver10 >= 10 and has_kc and kept_title == "OldV9" and v9_db.with_suffix(".db.bak-v9").exists()
        )

        # 10. CLI smoke: cue-set, cue-list, recall --explain
        gdir = r / "graph"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "pages" / "园艺笔记.md").write_text("- 测试\n", encoding="utf-8")
        subprocess.run([sys.executable, str(LAUNCHER), "graph-add", "--path", str(gdir), "--name", "G", "--default", "--data-root", str(data), "--json"], capture_output=True)
        # Re-register under matching graph_id via direct graphs.json for smoke
        (data / "graphs.json").write_text(json.dumps({"default_graph_id": gid, "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(gdir), "binding_verified": True, "page_count": 1}]}), encoding="utf-8")
        (data / "rules").mkdir(exist_ok=True)
        (data / "rules" / f"{gid}.json").write_text(json.dumps({"core_pages": ["园艺笔记"], "exclude_pages": ["敏感笔记"]}), encoding="utf-8")
        r_cs = subprocess.run([sys.executable, str(LAUNCHER), "cue-set", "--id", kid_direct, "--expected-cue-rev", "1", "--alias", "cache invalidation", "缓存失效术语", "--confusable", "内存泄漏", "--data-root", str(data), "--json"], capture_output=True, text=True, encoding="utf-8")
        r_cl = subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", kid_direct, "--data-root", str(data), "--json"], capture_output=True, text=True, encoding="utf-8")
        r_re = subprocess.run([sys.executable, str(LAUNCHER), "recall", "--compact", "--query", "cache invalidation", "--explain", "--data-root", str(data), "--json"], capture_output=True, text=True, encoding="utf-8")
        cs_j = json.loads(r_cs.stdout)
        cl_j = json.loads(r_cl.stdout)
        re_j = json.loads(r_re.stdout)
        checks["cli_cue_set_list_and_recall_explain"] = (
            r_cs.returncode == 0
            and cs_j.get("ok") is True
            and r_cl.returncode == 0
            and cl_j.get("count") == 3
            and r_re.returncode == 0
            and len(re_j.get("items") or []) == 1
            and re_j["items"][0].get("why") == "alias"
            and "内存泄漏" in (re_j["items"][0].get("cf") or [])
        )

        # 11. v0.3.27 regression: withdrawn & dynamic revocation & all states enforced on ALL cue entry points
        c11_data = r / "c11_data"
        c11_data.mkdir()
        c11_kdir = c11_data / "knowledge"
        c11_kdir.mkdir()
        c11_gdir = r / "c11_graph"
        (c11_gdir / "pages").mkdir(parents=True)
        for pn in ("P1", "P2", "Sec"):
            (c11_gdir / "pages" / f"{pn}.md").write_text(f"- {pn}\n", encoding="utf-8")
        gid11 = "p1bsec11"
        (c11_data / "graphs.json").write_text(json.dumps({"default_graph_id": gid11, "graphs": [{"graph_id": gid11, "name": "G11", "aliases": [], "path": str(c11_gdir), "binding_verified": True, "page_count": 3}]}), encoding="utf-8")
        (c11_data / "rules").mkdir()
        base_rules_11 = {"core_pages": ["P1", "P2"], "exclude_pages": ["Sec"]}
        (c11_data / "rules" / f"{gid11}.json").write_text(json.dumps(base_rules_11), encoding="utf-8")
        c11 = open_store(c11_data / "state.db")
        for pn in ("P1", "P2"):
            c11.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid11, pn, "core", 1, 10, f"fp_{pn}", f"pfp_{pn}", "fresh", "complete", None, None))
        c11.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid11, "Sec", "exclude", 1, 10, "fp_Sec", "pfp_Sec", "fresh", "complete", None, None))
        c11.commit()
        r11_obj = ScopeRules.from_dict(base_rules_11)

        _, k_wd = ingest_l2_item(c11, c11_kdir, KnowledgeItem(topic="T", title="待撤回", content="内容A", kind="experience", source_graph_id=gid11, source_page="P1", source_fingerprint="fp_P1"), effective_rules=r11_obj)
        set_knowledge_cues(c11, gid11, k_wd, aliases=["撤回别名"], confusables=["易混W"], effective_rules=r11_obj)
        retract_knowledge_item(c11, c11_kdir, gid11, k_wd, 1, reason="已撤回", effective_rules=r11_obj)

        _, k_dyn = ingest_l2_item(c11, c11_kdir, KnowledgeItem(topic="T", title="动态撤权", content="内容B", kind="experience", source_graph_id=gid11, source_page="P1", source_fingerprint="fp_P1"), effective_rules=r11_obj)
        set_knowledge_cues(c11, gid11, k_dyn, aliases=["动态别名"], confusables=["易混D"], effective_rules=r11_obj)

        _, k_multi = ingest_l2_item(c11, c11_kdir, KnowledgeItem(topic="T", title="多来源项", content="内容M", kind="experience", source_graph_id=gid11, source_page="P1", source_fingerprint="fp_P1", evidence=[EvidenceSource(page="P2", fingerprint="fp_P2", role="supporting")]), effective_rules=r11_obj)
        set_knowledge_cues(c11, gid11, k_multi, aliases=["多源别名"], effective_rules=r11_obj)

        _, k_dlg = ingest_l2_item(c11, c11_kdir, KnowledgeItem(topic="T", title="对话项", content="内容Dlg", kind="experience", source_graph_id=gid11, source_page=DIALOGUE_SOURCE_PAGE, source_fingerprint="dlg:0123456789abcdef"), effective_rules=r11_obj)
        set_knowledge_cues(c11, gid11, k_dlg, aliases=["对话别名"], effective_rules=r11_obj)

        k_mc = record_manual_correction(c11, c11_kdir, gid11, "T", "纠偏项", "纠正内容", "P1", source_fingerprint="fp_P1", effective_rules=r11_obj)
        set_knowledge_cues(c11, gid11, k_mc, aliases=["纠偏别名"], effective_rules=r11_obj)

        _, k_iso = ingest_l2_item(c11, c11_kdir, KnowledgeItem(topic="T", title="隔离项", content="内容Iso", kind="experience", source_graph_id=gid11, source_page="P2", source_fingerprint="fp_P2"), effective_rules=r11_obj)
        set_knowledge_cues(c11, gid11, k_iso, aliases=["隔离别名"], effective_rules=r11_obj)
        sync_rules_revocation(c11, c11_kdir, gid11, ScopeRules.from_dict({"core_pages": ["P1"], "exclude_pages": ["Sec", "P2"]}))

        # Verify withdrawn + isolated + cross-graph blocked on Python API even with include_stale=True
        ok_wd_l, err_wd_l, cues_wd_l = list_knowledge_cues_checked(c11, gid11, k_wd, include_stale=True, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_iso_l, _, cues_iso_l = list_knowledge_cues_checked(c11, gid11, k_iso, include_stale=True, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_xg_l, _, _ = list_knowledge_cues_checked(c11, "other_gid", k_dyn, include_stale=True, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_xg_s, _ = set_knowledge_cues(c11, "other_gid", k_dyn, aliases=["跨图"], knowledge_dir=c11_kdir, effective_rules=r11_obj)

        # Verify multi-source partial revocation + dynamic exclude + catalog_only (NO scan!)
        p2_excl = ScopeRules.from_dict({"core_pages": ["P1"], "exclude_pages": ["Sec", "P2"]})
        ok_ms_rev, _, _ = list_knowledge_cues_checked(c11, gid11, k_multi, include_stale=True, knowledge_dir=c11_kdir, effective_rules=p2_excl)
        p1_cat = ScopeRules.from_dict({"core_pages": ["P2"], "catalog_only_pages": ["P1"], "exclude_pages": ["Sec"]})
        ok_cat_l, _, _ = list_knowledge_cues_checked(c11, gid11, k_dyn, include_stale=True, knowledge_dir=c11_kdir, effective_rules=p1_cat)
        ok_cat_s, _ = set_knowledge_cues(c11, gid11, k_dyn, aliases=["目录态"], expected_cue_rev=1, knowledge_dir=c11_kdir, effective_rules=p1_cat)
        dlg_excl = ScopeRules.from_dict({"core_pages": ["P1", "P2"], "exclude_pages": ["Sec", DIALOGUE_SOURCE_PAGE]})
        ok_dlg_l, _, _ = list_knowledge_cues_checked(c11, gid11, k_dlg, include_stale=True, knowledge_dir=c11_kdir, effective_rules=dlg_excl)
        ok_mc_excl, _, _ = list_knowledge_cues_checked(c11, gid11, k_mc, include_stale=True, knowledge_dir=c11_kdir, effective_rules=p1_cat)

        # Verify stale / read_failed source: normal cue-list & cue-set blocked, include-stale allowed if authorized; manual_correction stays accessible!
        c11.execute("UPDATE catalog_state SET status='read_failed', last_error='file_missing' WHERE graph_id=? AND page='P1'", (gid11,))
        c11.commit()
        ok_rf_norm, _, _ = list_knowledge_cues_checked(c11, gid11, k_dyn, include_stale=False, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_rf_stale, _, cues_rf_stale = list_knowledge_cues_checked(c11, gid11, k_dyn, include_stale=True, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_rf_set, _ = set_knowledge_cues(c11, gid11, k_dyn, aliases=["失联写入"], expected_cue_rev=1, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_mc_rf, _, cues_mc_rf = list_knowledge_cues_checked(c11, gid11, k_mc, include_stale=False, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        c11.execute("UPDATE catalog_state SET status='fresh', last_error=NULL WHERE graph_id=? AND page='P1'", (gid11,))
        c11.commit()

        # Verify inline correct on excluded page creates isolated correction & refuses attaching cues
        k_iso_mc = record_manual_correction(c11, c11_kdir, gid11, "T", "受限纠偏", "秘", "Sec", effective_rules=r11_obj)
        ok_inline_iso, _ = set_knowledge_cues(c11, gid11, k_iso_mc, aliases=["不可写"], knowledge_dir=c11_kdir, effective_rules=r11_obj)

        # Superseded: cue-list --include-stale allowed when authorized, cue-set rejected
        c11.execute("UPDATE knowledge_items SET status='superseded' WHERE knowledge_id=?", (k_dyn,))
        c11.commit()
        ok_sup_norm, _, _ = list_knowledge_cues_checked(c11, gid11, k_dyn, include_stale=False, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_sup_stale, _, cues_sup_stale = list_knowledge_cues_checked(c11, gid11, k_dyn, include_stale=True, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_sup_set, _ = set_knowledge_cues(c11, gid11, k_dyn, aliases=["已替代写入"], expected_cue_rev=1, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        c11.execute("UPDATE knowledge_items SET status='active' WHERE knowledge_id=?", (k_dyn,))
        c11.commit()
        c11.close()

        # CLI verification: withdrawn cue-list & dynamic rule revocation WITHOUT scan!
        cli_wd = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_wd, "--include-stale", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        (c11_data / "rules" / f"{gid11}.json").write_text(json.dumps({"core_pages": ["P2"], "exclude_pages": ["Sec", "P1"]}), encoding="utf-8")
        cli_dyn_l = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_dyn, "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        cli_dyn_ls = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_dyn, "--include-stale", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        cli_dyn_s = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-set", "--id", k_dyn, "--expected-cue-rev", "1", "--alias", "越权写", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        (c11_data / "rules" / f"{gid11}.json").write_text(json.dumps(base_rules_11), encoding="utf-8")

        checks["all_cue_entry_points_enforce_visibility_and_revocation"] = (
            not ok_wd_l and err_wd_l == "knowledge_not_accessible" and cues_wd_l == []
            and not ok_iso_l and cues_iso_l == []
            and not ok_xg_l and not ok_xg_s
            and not ok_ms_rev
            and not ok_cat_l and not ok_cat_s
            and not ok_dlg_l and not ok_mc_excl
            and not ok_rf_norm and ok_rf_stale and len(cues_rf_stale) == 2 and not ok_rf_set
            and ok_mc_rf and len(cues_mc_rf) == 1
            and not ok_inline_iso
            and not ok_sup_norm and ok_sup_stale and len(cues_sup_stale) == 2 and not ok_sup_set
            and cli_wd.get("ok") is False and cli_wd.get("count") == 0
            and cli_dyn_l.get("ok") is False and cli_dyn_l.get("count") == 0
            and cli_dyn_ls.get("ok") is False and cli_dyn_ls.get("count") == 0
            and cli_dyn_s.get("ok") is False
        )

        # 12. v0.3.27 regression: monotonic cue_rev across clear-all, partial clear, consecutive clear, re-add, backup, & v10->v11 migration
        c12 = open_store(c11_data / "state.db")
        _, k_rev = ingest_l2_item(c12, c11_kdir, KnowledgeItem(topic="T", title="版本连续", content="正文V", kind="experience", source_graph_id=gid11, source_page="P1", source_fingerprint="fp_P1"), effective_rules=r11_obj)
        ok_rv1, rv1 = set_knowledge_cues(c12, gid11, k_rev, aliases=["微喷灌溉"], confusables=["滴灌"], expected_cue_rev=0, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_rv2, rv2 = set_knowledge_cues(c12, gid11, k_rev, aliases=[], confusables=[], expected_cue_rev=1, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        rev_after_clr = get_current_cue_rev(c12, gid11, k_rev)
        ok_stale_0, err_stale_0 = set_knowledge_cues(c12, gid11, k_rev, aliases=["过时0"], expected_cue_rev=0, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_stale_1, _ = set_knowledge_cues(c12, gid11, k_rev, aliases=["过时1"], expected_cue_rev=1, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_rv3, rv3 = set_knowledge_cues(c12, gid11, k_rev, aliases=[], expected_cue_rev=2, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        ok_rv4, rv4 = set_knowledge_cues(c12, gid11, k_rev, aliases=["恢复新词"], expected_cue_rev=3, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        fact_rev_unchanged = c12.execute("SELECT revision FROM knowledge_items WHERE knowledge_id=?", (k_rev,)).fetchone()[0]
        # Clear all again before backup to prove empty-cue rev=5 survives backup/restore!
        ok_rv5, rv5 = set_knowledge_cues(c12, gid11, k_rev, aliases=[], expected_cue_rev=4, knowledge_dir=c11_kdir, effective_rules=r11_obj)
        c12.close()

        bkp_12 = r / "bkp_v11.zip"
        export_backup(resolve_paths(str(c11_data), trial=False), bkp_12)
        rst_12 = r / "rst_v11"
        ok_rst_12, _ = restore_backup(bkp_12, rst_12)
        rc12 = open_store(rst_12 / "state.db")
        restored_cue_rev = get_current_cue_rev(rc12, gid11, k_rev)
        rc12.close()

        # v10 -> v11 migration backfills knowledge_cue_meta and creates .bak-v10
        v10_db = r / "legacy_v10.db"
        cv10 = sqlite3.connect(v10_db)
        cv10.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        cv10.execute("INSERT INTO meta VALUES ('schema_version', '10')")
        cv10.execute("CREATE TABLE knowledge_items (knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]', exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'unknown', updated_by TEXT NOT NULL DEFAULT 'unknown', updated_at TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, supersedes_id TEXT NOT NULL DEFAULT '', evidence_scope TEXT NOT NULL DEFAULT 'full', unverified_notes_json TEXT NOT NULL DEFAULT '[]')")
        cv10.execute("CREATE TABLE knowledge_cues (cue_id TEXT PRIMARY KEY, knowledge_id TEXT NOT NULL, graph_id TEXT NOT NULL, cue_kind TEXT NOT NULL, cue_text TEXT NOT NULL, cue_norm TEXT NOT NULL, fact_hash TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'unknown', cue_rev INTEGER NOT NULL DEFAULT 1, UNIQUE (knowledge_id, cue_kind, cue_norm))")
        cv10.execute("INSERT INTO knowledge_cues VALUES ('c1','22222222-2222-4222-8222-222222222222','g10','alias','词','词','h','active','2026','a',7)")
        cv10.commit()
        cv10.close()
        cv11 = open_store(v10_db)
        ver11 = int(cv11.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0])
        bf_rev = get_current_cue_rev(cv11, "g10", "22222222-2222-4222-8222-222222222222")
        cv11.close()

        checks["monotonic_cue_rev_clear_backup_and_v10_migration"] = (
            ok_rv1 and rv1["cue_rev"] == 1
            and ok_rv2 and rv2["cue_rev"] == 2
            and rev_after_clr == 2
            and not ok_stale_0 and "cue_rev_conflict" in str(err_stale_0.get("error"))
            and not ok_stale_1
            and ok_rv3 and rv3["cue_rev"] == 3
            and ok_rv4 and rv4["cue_rev"] == 4
            and fact_rev_unchanged == 1
            and ok_rv5 and rv5["cue_rev"] == 5
            and ok_rst_12 and restored_cue_rev == 5
            and ver11 == 11 and bf_rev == 7 and v10_db.with_suffix(".db.bak-v10").exists()
        )

        # 13. v0.3.28 closure: Python API auto-enforces live persisted rules without optional args & fails closed
        p13_rules = {"core_pages": ["P1", "P2"], "exclude_pages": ["Sec"]}
        (c11_data / "rules" / f"{gid11}.json").write_text(json.dumps(p13_rules), encoding="utf-8")
        c13 = open_store(c11_data / "state.db")
        _, k_p13 = ingest_l2_item(c13, c11_kdir, KnowledgeItem(topic="T", title="API实时鉴权", content="正文13", kind="experience", source_graph_id=gid11, source_page="P1", source_fingerprint="fp_P1"), effective_rules=ScopeRules.from_dict(p13_rules))
        ok_p13_set0, res_p13_set0 = set_knowledge_cues(c13, gid11, k_p13, aliases=["API别名"], expected_cue_rev=0)
        # Revoke P1 dynamically WITHOUT scan
        (c11_data / "rules" / f"{gid11}.json").write_text(json.dumps({"core_pages": ["P2"], "exclude_pages": ["Sec", "P1"]}), encoding="utf-8")
        py_list_rev = list_knowledge_cues(c13, gid11, k_p13)
        py_list_st_ok, py_list_st_err, py_list_st_cues = list_knowledge_cues_checked(c13, gid11, k_p13, include_stale=True)
        py_set_rev_ok, py_set_rev_res = set_knowledge_cues(c13, gid11, k_p13, aliases=["越权"], expected_cue_rev=1)
        # Even passing stale looser effective_rules without knowledge_dir MUST merge persisted exclude!
        py_list_stale_arg = list_knowledge_cues(c13, gid11, k_p13, effective_rules=ScopeRules.from_dict(p13_rules))
        py_set_stale_arg, _ = set_knowledge_cues(c13, gid11, k_p13, aliases=["旧规则绕过"], expected_cue_rev=1, effective_rules=ScopeRules.from_dict(p13_rules))
        # Corrupt persisted rules MUST fail closed
        (c11_data / "rules" / f"{gid11}.json").write_text("{broken json", encoding="utf-8")
        py_corr_ok, py_corr_err, _ = list_knowledge_cues_checked(c13, gid11, k_p13)
        cli_corr = subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_p13, "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8")
        cli_corr_j = json.loads(cli_corr.stdout)
        # Restore valid rules
        (c11_data / "rules" / f"{gid11}.json").write_text(json.dumps(p13_rules), encoding="utf-8")
        c13.close()
        # In-memory DB without effective_rules MUST fail closed with permission_context_required
        mem = open_store(r / "detached_no_rules.db")
        mem_ok, mem_err, _ = list_knowledge_cues_checked(mem, "no_rules_gid", k_p13)
        mem_set_ok, mem_set_res = set_knowledge_cues(mem, "no_rules_gid", k_p13, aliases=["无权限上下文"])
        mem.close()
        mem_ram = sqlite3.connect(":memory:")
        ram_ok, ram_err, _ = list_knowledge_cues_checked(mem_ram, "ram_gid", k_p13)
        mem_ram.close()
        checks["python_api_dynamic_rules_and_fail_closed"] = (
            ok_p13_set0 and res_p13_set0["cue_rev"] == 1
            and py_list_rev == []
            and not py_list_st_ok and py_list_st_err == "knowledge_not_accessible" and py_list_st_cues == []
            and not py_set_rev_ok and py_set_rev_res.get("error") == "knowledge_not_accessible"
            and py_list_stale_arg == [] and not py_set_stale_arg
            and not py_corr_ok and py_corr_err == "rules_unreadable"
            and cli_corr.returncode == 2 and cli_corr_j.get("error") == "rules_unreadable"
            and not mem_ok and mem_err == "permission_context_required"
            and not mem_set_ok and mem_set_res.get("error") == "permission_context_required"
            and not ram_ok and ram_err == "permission_context_required"
        )

        # 14. v0.3.28 closure: cue-list top-level cue_rev (empty/cleared/partial/denied) + ingest/correct partial failure (rc=3)
        c14 = open_store(c11_data / "state.db")
        _, k_clrev = ingest_l2_item(c14, c11_kdir, KnowledgeItem(topic="T", title="顶层版本", content="内容14", kind="experience", source_graph_id=gid11, source_page="P1", source_fingerprint="fp_P1"), effective_rules=ScopeRules.from_dict(p13_rules))
        c14.close()
        cl_0 = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_clrev, "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        subprocess.run([sys.executable, str(LAUNCHER), "cue-set", "--id", k_clrev, "--expected-cue-rev", "0", "--alias", "词一", "--confusable", "混一", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8")
        subprocess.run([sys.executable, str(LAUNCHER), "cue-set", "--id", k_clrev, "--expected-cue-rev", "1", "--alias", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8")
        cl_2 = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_clrev, "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        subprocess.run([sys.executable, str(LAUNCHER), "cue-set", "--id", k_clrev, "--expected-cue-rev", "2", "--confusable", "混二", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8")
        cl_3 = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_clrev, "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        # Denied response MUST NOT leak cue_rev
        cl_den = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_wd, "--include-stale", "--data-root", str(c11_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        # Inline cue failure (secret-like alias) on ingest & correct returns rc=3, partial=True, fact_saved=True
        p_ing_part = subprocess.run([
            sys.executable, str(LAUNCHER), "ingest",
            "--topic", "T", "--title", "部分成功I", "--content", "事实内容I", "--kind", "candidate",
            "--dialogue-source", "--dialogue-basis", "user_statement",
            "--alias-cues", "sk-1234567890abcdefghijklmnop",
            "--data-root", str(c11_data), "--json",
        ], capture_output=True, text=True, encoding="utf-8")
        ing_part_j = json.loads(p_ing_part.stdout)
        p_cor_part = subprocess.run([
            sys.executable, str(LAUNCHER), "correct",
            "--topic", "T", "--title", "部分成功C", "--content", "纠正内容C",
            "--dialogue-source",
            "--alias-cues", "sk-1234567890abcdefghijklmnop",
            "--data-root", str(c11_data), "--json",
        ], capture_output=True, text=True, encoding="utf-8")
        cor_part_j = json.loads(p_cor_part.stdout)
        checks["cue_list_top_level_rev_and_inline_partial_success"] = (
            cl_0.get("ok") is True and cl_0.get("cue_rev") == 0 and cl_0.get("count") == 0
            and cl_2.get("ok") is True and cl_2.get("cue_rev") == 2 and cl_2.get("count") == 1
            and cl_3.get("ok") is True and cl_3.get("cue_rev") == 3 and cl_3.get("count") == 1
            and cl_den.get("ok") is False and "cue_rev" not in cl_den
            and p_ing_part.returncode == 3 and ing_part_j.get("ok") is False and ing_part_j.get("partial") is True and ing_part_j.get("fact_saved") is True
            and p_cor_part.returncode == 3 and cor_part_j.get("ok") is False and cor_part_j.get("partial") is True and cor_part_j.get("fact_saved") is True
        )

        # 15. v0.3.28 closure: DROP TABLE knowledge_cue_meta on already-v11 DB is diagnosed & write-blocked (no fake 0 rollback!)
        bkp_15 = r / "bkp_before_drop.zip"
        export_backup(resolve_paths(str(c11_data), trial=False), bkp_15)
        drop_data = r / "drop_data"
        import shutil
        shutil.copytree(c11_data, drop_data)
        subprocess.run([sys.executable, str(LAUNCHER), "cue-set", "--id", k_clrev, "--expected-cue-rev", "3", "--confusable", "--data-root", str(drop_data), "--json"], capture_output=True, text=True, encoding="utf-8")
        raw_d = sqlite3.connect(drop_data / "state.db")
        raw_d.execute("DROP TABLE knowledge_cue_meta")
        raw_d.commit()
        raw_d.close()
        cd = open_store(drop_data / "state.db")
        raised_err = False
        try:
            get_current_cue_rev(cd, gid11, k_clrev)
        except CueMetaUnavailableError:
            raised_err = True
        ok_dw, res_dw = set_knowledge_cues(cd, gid11, k_clrev, aliases=["回退写"], expected_cue_rev=0, knowledge_dir=drop_data / "knowledge")
        corrupt_flag = cd.execute("SELECT value FROM meta WHERE key='cue_meta_corrupt'").fetchone()
        cd.close()
        cl_drop = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "cue-list", "--id", k_clrev, "--data-root", str(drop_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        doc_drop = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "doctor", "--data-root", str(drop_data), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        # Restore from intact backup -> health & exact cue_rev=3 restored!
        rst_15 = r / "rst_15"
        ok_r15, _ = restore_backup(bkp_15, rst_15)
        rc15 = open_store(rst_15 / "state.db")
        rev_r15 = get_current_cue_rev(rc15, gid11, k_clrev)
        rc15.close()
        doc_r15 = json.loads(subprocess.run([sys.executable, str(LAUNCHER), "doctor", "--data-root", str(rst_15), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
        checks["cue_meta_drop_diagnosed_and_write_blocked"] = (
            raised_err
            and not ok_dw and res_dw.get("error") == CUE_META_UNAVAILABLE_ERR
            and corrupt_flag is not None and corrupt_flag[0] == "missing_table"
            and cl_drop.get("ok") is True and cl_drop.get("cue_rev") is None and cl_drop.get("cue_meta_status") == "unavailable"
            and doc_drop.get("cue_meta_healthy") is False
            and ok_r15 and rev_r15 == 3 and doc_r15.get("cue_meta_healthy") is True
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
