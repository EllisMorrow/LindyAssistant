"""Isolated regression suite for v0.7.0 unified filesystem admission, cache invalidation & evidence_pack."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from lindy_assistant.admission import AdmissionPolicy, compute_admission_hash, is_page_name_admitted
from lindy_assistant.locator import build_page_index
from lindy_assistant.md_parse import walk_vault_files

RUN = str(pathlib.Path(__file__).resolve().parent.parent / "LindyAssistant" / "run_lindy.py")


def _cli(args: list[str], data: pathlib.Path) -> tuple[int, dict]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    p = subprocess.run(["python", RUN, *args, "--data-root", str(data)], capture_output=True, text=True, encoding="utf-8", env=env)
    doc = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {"raw": p.stdout, "stderr": p.stderr}
    return p.returncode, doc


def run_all() -> None:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="lindy_v070_"))
    try:
        # 1. Dot-prefixed vault root MUST work normally!
        vault = tmp / ".my-vault-root"
        data = tmp / "data"
        pages = vault / "pages"
        journals = vault / "journals"
        for d in (
            pages,
            journals,
            vault / ".git",
            vault / ".obsidian",
            vault / ".trash",
            vault / ".sync" / "Archive",
            vault / ".stfolder",
            vault / ".stversions",
            vault / ".vscode",
            vault / ".idea",
            vault / ".venv",
            vault / "__pycache__",
            vault / "node_modules",
            vault / ".well-known",
            vault / "logseq" / "bak" / "pages" / "Valid",
            vault / "logseq" / "recycle",
            vault / "logseq" / ".recycle",
            vault / "logseq" / "version-files",
            vault / "logseq" / ".tine-trash",
            pages / ".hidden_sub",
            pages / "archive",
            pages / "网页剪藏备份",
            pages / "nested_obs" / ".obsidian",
            vault / "custom_obs",
            vault / "my_notes",
        ):
            d.mkdir(parents=True, exist_ok=True)

        # Valid notes (including middle dots, archive/, and backup-themed legitimate names!)
        (pages / "Valid.md").write_text("- # Valid Core\n  - Rule: always check dry soil.\n  - [[v1.2]] [[备份策略]] [[旧版经验]] [[HistoryNote]]\n", encoding="utf-8")
        (pages / "v1.2.md").write_text("- Valid middle-dot filename.\n", encoding="utf-8")
        (pages / "备份策略.md").write_text("- Legitimate note about backup strategy.\n", encoding="utf-8")
        (pages / "旧版经验.md").write_text("- Legitimate historical experience note.\n", encoding="utf-8")
        (pages / "archive" / "HistoryNote.md").write_text("- Legitimate archived historical study.\n", encoding="utf-8")
        (pages / "网页剪藏备份" / "SavedArticle.md").write_text("- Suspect backup dir note (kept for user review, not auto-dropped).\n", encoding="utf-8")
        (pages / "nested_obs" / "NestedNote.md").write_text("- Note inside nested vault marker.\n", encoding="utf-8")
        (pages / "note.sync-conflict-20260101.md").write_text("- Sync conflict copy.\n", encoding="utf-8")
        (pages / "~$draft.md").write_text("- Temp file.\n", encoding="utf-8")
        # Large valid Markdown (>200 KB) — MUST NOT be excluded by size!
        (pages / "BigValid.md").write_text("# Big\n" + ("- Valid paragraph line for large note test.\n" * 6000), encoding="utf-8")
        # Binary disguised as `.md`
        (pages / "FakeBin.md").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRbinary")
        # Excluded private note
        (pages / "PrivateSecret.md").write_text("- EXCL_SECRET_MARKER\n", encoding="utf-8")
        # Journals
        (journals / "2026_12_26.md").write_text("- Journal entry.\n", encoding="utf-8")
        # Files that MUST be skipped by unified admission!
        (pages / ".hidden.md").write_text("- Hidden dot file.\n", encoding="utf-8")
        (pages / ".hidden_sub" / "SecretSub.md").write_text("- Inside dot dir.\n", encoding="utf-8")
        (pages / "nested_obs" / ".obsidian" / "ObsCfg.md").write_text("- Inside nested .obsidian.\n", encoding="utf-8")
        (vault / ".well-known" / "WK.md").write_text("- No longer exempted.\n", encoding="utf-8")
        (vault / ".git" / "Valid.md").write_text("- Inside .git.\n", encoding="utf-8")
        (vault / ".obsidian" / "Valid.md").write_text("- Inside .obsidian.\n", encoding="utf-8")
        (vault / ".sync" / "Archive" / "SyncOld.md").write_text("- Inside .sync.\n", encoding="utf-8")
        (vault / "logseq" / "bak" / "pages" / "Valid" / "2026-01-01.md").write_text("- Backup copy.\n", encoding="utf-8")
        (vault / "logseq" / "recycle" / "Rec.md").write_text("- Recycled.\n", encoding="utf-8")
        (vault / "logseq" / ".recycle" / "Rec2.md").write_text("- Dot recycled.\n", encoding="utf-8")
        (vault / "logseq" / "version-files" / "Ver.md").write_text("- Version file.\n", encoding="utf-8")
        (vault / "logseq" / ".tine-trash" / "TineDel.md").write_text("- Tine trash.\n", encoding="utf-8")
        (vault / "custom_obs" / "CustomCfg.md").write_text("- Custom obsidian cfg.\n", encoding="utf-8")
        (vault / "my_notes" / "CustomPage.md").write_text("- Inside custom extra_page_dirs.\n", encoding="utf-8")
        (vault / "logseq" / "config.edn").write_text("{}\n", encoding="utf-8")

        # Direct API consistency check: locator.build_page_index vs md_parse.walk_vault_files!
        pol_default = AdmissionPolicy()
        pi = build_page_index(vault, policy=pol_default)
        wk_logseq = walk_vault_files(vault, vault_format="logseq", policy=pol_default)
        wk = walk_vault_files(vault, vault_format="auto", policy=pol_default)
        pi_keys = set(pi.pages.keys())
        wk_logseq_keys = {vf.page_key for vf in wk_logseq.files}
        wk_keys = {vf.page_key for vf in wk.files}
        assert pi_keys == wk_logseq_keys, f"locator vs md_parse(logseq) mismatch! pi-wk={pi_keys-wk_logseq_keys} wk-pi={wk_logseq_keys-pi_keys}"
        assert pi_keys.issubset(wk_keys), f"mixed mode missed locator pages: {pi_keys-wk_keys}"
        # Valid notes admitted; internal/dot/bak/tine-trash/well-known skipped!
        for must_have in ("Valid", "v1.2", "备份策略", "旧版经验", "HistoryNote", "SavedArticle", "BigValid", "journals/2026_12_26"):
            assert must_have in pi_keys, f"missing valid note: {must_have}"
        for must_skip in (".hidden", "SecretSub", "ObsCfg", "WK", "2026-01-01", "Rec", "Rec2", "Ver", "TineDel", "SyncOld"):
            assert must_skip not in pi_keys and must_skip not in wk_keys, f"leaked skipped file: {must_skip}"
        assert "Valid" not in pi.collisions, "logseq/bak or .git/.obsidian caused false collision on Valid!"
        assert pi.admission_stats.suspect_conflict_files == 1
        assert pi.admission_stats.suspect_temp_files == 1
        assert any("nested_obs" in d for d in pi.admission_stats.suspect_nested_vaults)
        assert any("网页剪藏备份" in d for d in pi.admission_stats.suspect_backup_dirs)

        # CLI registration + strict read-only `scan --preview --details`
        rc, _ = _cli(["graph-add", "--path", str(vault), "--name", "AdmTest", "--default", "--json"], data)
        assert rc == 0
        _, gl = _cli(["graph-list", "--json"], data)
        gid = gl["graphs"][0]["graph_id"]
        rf = tmp / "rules.json"
        rf.write_text(json.dumps({
            "core_pages": ["Valid"],
            "progressive_pages": ["v1.2", "备份策略", "旧版经验", "HistoryNote", "BigValid", "FakeBin"],
            "reference_pages": [],
            "catalog_only_pages": [],
            "exclude_pages": ["PrivateSecret"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        rc, _ = _cli(["rules-set", "--rules", str(rf), "--json"], data)
        assert rc == 0
        # Ensure preview does NOT create state.db or page_index cache!
        rc, prev = _cli(["scan", "--preview", "--details", "--json"], data)
        assert rc == 0 and prev["mode"] == "scan_preview" and prev["read_only"] is True
        assert not (data / "state.db").exists() and not (data / "cache" / f"page_index_{gid}.json").exists()
        assert "PrivateSecret" not in json.dumps(prev, ensure_ascii=False)
        assert prev["admission"]["suspect_nested_vault_count"] >= 1
        assert prev["admission"]["suspect_backup_dir_count"] >= 1

        # Real scan handles binary disguised `.md` gracefully without crashing!
        rc, sc = _cli(["scan", "--json"], data)
        assert sc["failed_count"] >= 1 and any("binary_disguised_md" in w for w in sc["warnings"])
        assert "admission" in sc

        # Build relation index and confirm exact consistency + admission_stats persisted!
        rc, ia = _cli(["index-auth", "--graph", gid, "--mode", "structure", "--allow-non-excluded-index", "--expose-metadata", "--rebuild", "--json"], data)
        assert rc == 0 and ia["ok"] is True
        rc, ist = _cli(["index-status", "--graph", gid, "--json"], data)
        assert rc == 0 and ist["admission_stats"]["skipped_dirs_total"] >= 10
        assert ist["total_indexed_pages"] > 0

        # Tine external fallback guard blocks internal/dot paths!
        for blocked in (".obsidian/secret", "logseq/bak/pages/Valid/old", "logseq/.tine-trash/del", "pages/.hidden"):
            ok_adm, _ = is_page_name_admitted(blocked)
            assert not ok_adm, f"should block: {blocked}"
            rc_b, b_out = _cli(["read", "--page", blocked, "--reader", "auto", "--json"], data)
            assert rc_b == 2 and b_out.get("status") in ("denied", "denied_by_admission"), f"CLI bypass on {blocked}: {b_out}"

        # Custom admission_prefs: obsidian_config_dir, extra_page_dirs, keep_dirs CANNOT override .git!
        cfg_p = data / "config.json"
        cfg = json.loads(cfg_p.read_text(encoding="utf-8")) if cfg_p.exists() else {}
        cfg["admission_prefs"] = {
            gid: {
                "obsidian_config_dir": "custom_obs",
                "extra_page_dirs": ["my_notes"],
                "keep_dirs": [".git", "pages/.hidden_sub"],
            }
        }
        cfg_p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        # Cache hash mismatch forces auto-invalidation on next read/index-status!
        h_old = compute_admission_hash(pol_default, vault_format="logseq")
        pol_new = AdmissionPolicy(obsidian_config_dir="custom_obs", extra_page_dirs=("my_notes",), keep_dirs=(".git", "pages/.hidden_sub"))
        h_new = compute_admission_hash(pol_new, vault_format="logseq")
        assert h_old != h_new
        pi2 = build_page_index(vault, policy=pol_new)
        assert "CustomPage" in pi2.pages, "extra_page_dirs failed"
        assert "SecretSub" in pi2.pages, "keep_dirs failed on non-immutable dot dir"
        assert "CustomCfg" not in pi2.pages, "custom obsidian_config_dir failed"
        assert "Valid" not in pi2.collisions, "keep_dirs must NEVER override .git!"

        # Check index-status detects policy change immediately after admission_prefs edit!
        rc, ist2 = _cli(["index-status", "--graph", gid, "--json"], data)
        assert rc == 0 and ist2["rules_changed_since_build"] is True

        # Check evidence_pack in read-batch separates manual_corrections & existing_items!
        _, r_v = _cli(["read", "--page", "Valid", "--no-expand", "--json"], data)
        fp_v = r_v["primary_fingerprint"]
        _cli(["ingest", "--topic", "T", "--title", "Rule1", "--content", "Check dry soil.", "--kind", "candidate", "--source-page", "Valid", "--source-fp", fp_v, "--conditions", "dry", "--exceptions", "wet rot", "--json"], data)
        _cli(["correct", "--topic", "T", "--title", "Corr1", "--content", "Do not overwater.", "--source-page", "Valid", "--json"], data)
        rc, rb_ep = _cli(["read-batch", "--pages", "Valid", "--mode", "overview", "--compact", "--json"], data)
        assert rc == 0 and "evidence_pack" in rb_ep
        ep = rb_ep["evidence_pack"]
        assert len(ep.get("manual_corrections", [])) == 1 and len(ep.get("existing_items", [])) == 1
        # Audit #6: internal full_id MUST NOT leak in public existing_knowledge entries!
        for r_item in rb_ep.get("results", []):
            for ek_item in r_item.get("existing_knowledge", []):
                assert "full_id" not in ek_item, f"internal full_id leaked: {ek_item}"

        # Audit #1: excluded suspect backup dir MUST NOT leak in scan --preview --details or scan!
        excl_bak = pages / "ExcludeBackupDir备份"
        excl_bak.mkdir(parents=True, exist_ok=True)
        (excl_bak / "SecretLeak.md").write_text("- SUPER_SECRET_EXCLUDED\n", encoding="utf-8")
        rf2 = tmp / "rules2.json"
        rf2.write_text(json.dumps({
            "core_pages": ["Valid"],
            "progressive_pages": ["v1.2", "备份策略", "旧版经验", "HistoryNote", "BigValid", "FakeBin", "CustomPage"],
            "reference_pages": [],
            "catalog_only_pages": [],
            "exclude_pages": ["PrivateSecret", "SecretLeak"],
            "exclude_prefixes": ["pages/ExcludeBackupDir备份"],
        }), encoding="utf-8")
        rc, _ = _cli(["rules-set", "--rules", str(rf2), "--json"], data)
        assert rc == 0
        rc, prev2 = _cli(["scan", "--preview", "--details", "--json"], data)
        assert rc == 0
        prev2_dump = json.dumps(prev2, ensure_ascii=False)
        assert "ExcludeBackupDir备份" not in prev2_dump and "SecretLeak" not in prev2_dump, f"exclude leaked in preview: {prev2_dump}"
        # Run real scan after updating rules & admission_prefs so catalog_state registers CustomPage (and still hides excluded backup dir!)
        rc_sc2, sc2 = _cli(["scan", "--json"], data)
        assert rc_sc2 in (0, 3)
        sc2_dump = json.dumps(sc2, ensure_ascii=False)
        assert "ExcludeBackupDir备份" not in sc2_dump and "SecretLeak" not in sc2_dump, f"exclude leaked in scan: {sc2_dump}"

        # Audit #2: extra_page_dirs blocking .git & logseq/bak, and nested dir parity!
        nested_extra = vault / "sub" / "my_notes"
        nested_extra.mkdir(parents=True, exist_ok=True)
        (nested_extra / "NestedCustom.md").write_text("- Nested custom page.\n", encoding="utf-8")
        pol_hard = AdmissionPolicy(
            obsidian_config_dir="custom_obs",
            extra_page_dirs=(".git", "logseq/bak", "sub/my_notes"),
            extra_exclude_dirs=("pages/drop_zone",),
            keep_dirs=("bak", "logseq/bak", ".git", "pages/.hidden_sub"),
        )
        pi_h = build_page_index(vault, policy=pol_hard)
        wk_h = walk_vault_files(vault, vault_format="logseq", policy=pol_hard)
        assert "NestedCustom" in pi_h.pages and "NestedCustom" in {vf.page_key for vf in wk_h.files}, "nested extra_page_dirs failed"
        assert "2026-01-01" not in pi_h.pages and "2026-01-01" not in {vf.page_key for vf in wk_h.files}, "keep_dirs/extra_page_dirs bypassed logseq/bak!"
        assert "Valid" not in pi_h.collisions, "extra_page_dirs/keep_dirs bypassed .git!"

        # Audit #3: is_page_name_admitted hardening (URL-encoded, //, ___, whitespace, extra_exclude_dirs)
        for bad_name in (
            "%2egit/config",
            "logseq%2Fbak/old",
            "logseq___bak/old",
            "pages//.hidden",
            "  .obsidian/secret  ",
            "pages/drop_zone/inner",
        ):
            ok_b, rsn_b = is_page_name_admitted(bad_name, policy=pol_hard)
            assert not ok_b, f"admission bypass for {bad_name!r}: ok=True ({rsn_b})"

        # Audit #4: ingest --source-page CustomPage succeeds with extra_page_dirs!
        rc_r, r_cp = _cli(["read", "--page", "CustomPage", "--no-expand", "--json"], data)
        assert rc_r == 0 and r_cp.get("primary_fingerprint"), f"read CustomPage failed: {r_cp}"
        rc_i, i_cp = _cli([
            "ingest", "--topic", "T", "--title", "CustomRule",
            "--content", "From extra_page_dirs.", "--kind", "candidate",
            "--source-page", "CustomPage", "--source-fp", r_cp["primary_fingerprint"],
            "--json",
        ], data)
        assert rc_i == 0 and i_cp.get("ok") is True, f"ingest CustomPage failed: {i_cp}"

        # Audit #4b: maybe_auto_refresh_relation_index detects admission_prefs change even inside cooldown!
        from lindy_assistant.paths import resolve_paths
        from lindy_assistant.relation_index import maybe_auto_refresh_relation_index
        from lindy_assistant.scope import load_persisted_rules
        cfg_b = json.loads(cfg_p.read_text(encoding="utf-8"))
        cfg_b["admission_prefs"][gid]["extra_exclude_dirs"] = ["pages/drop_zone"]
        cfg_p.write_text(json.dumps(cfg_b, ensure_ascii=False), encoding="utf-8")
        p_obj = resolve_paths(str(data))
        eff_r2 = load_persisted_rules(p_obj.data_root, gid)
        assert eff_r2 is not None
        auto_res = maybe_auto_refresh_relation_index(p_obj, vault, gid, eff_r2)
        assert isinstance(auto_res, dict) and auto_res.get("auto_refreshed") is True, f"auto refresh missed admission policy change: {auto_res}"

        # Audit #6b: evidence_pack manual_correction before stale, >20 truncation, and current-chunk scoping!
        import sqlite3
        with sqlite3.connect(str(data / "state.db")) as conn_t:
            # Make Corr1 stale -> must STILL stay in manual_corrections with status='stale'!
            conn_t.execute("UPDATE knowledge_items SET status='stale' WHERE title='Corr1'")
            # Add 22 candidate items on Valid to trigger truncation (>20)!
            row_tpl = conn_t.execute(
                "SELECT graph_id, topic, content, kind, status, conditions_json, exceptions_json, created_at, updated_at, revision, evidence_scope FROM knowledge_items WHERE title='Rule1'"
            ).fetchone()
            src_tpl = conn_t.execute(
                "SELECT source_block_id, source_fingerprint FROM knowledge_sources WHERE source_page='Valid' LIMIT 1"
            ).fetchone()
            assert row_tpl is not None and src_tpl is not None
            for idx_k in range(22):
                kid_x = f"00000000-0000-0000-0000-000000000{idx_k:03d}"
                conn_t.execute(
                    "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, conditions_json, exceptions_json, created_at, updated_at, revision, evidence_scope) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (kid_x, row_tpl[0], row_tpl[1], f"BulkItem{idx_k}", row_tpl[2], row_tpl[3], row_tpl[4], row_tpl[5], row_tpl[6], row_tpl[7], row_tpl[8], row_tpl[9], row_tpl[10]),
                )
                conn_t.execute(
                    "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) VALUES (?,?,?,?,?,'primary')",
                    (kid_x, row_tpl[0], "Valid", src_tpl[0], src_tpl[1]),
                )
            # Mark HistoryNote stale in catalog_state & attach a candidate item to verify source_stale surfacing
            conn_t.execute("UPDATE catalog_state SET status='stale' WHERE graph_id=? AND page='HistoryNote'", (gid,))
            kid_st = "00000000-0000-0000-0000-000000000999"
            conn_t.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, conditions_json, exceptions_json, created_at, updated_at, revision, evidence_scope) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (kid_st, row_tpl[0], row_tpl[1], "HistoryStaleSrc", row_tpl[2], row_tpl[3], "candidate", row_tpl[5], row_tpl[6], row_tpl[7], row_tpl[8], row_tpl[9], row_tpl[10]),
            )
            conn_t.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) VALUES (?,?,?,?,?,'primary')",
                (kid_st, row_tpl[0], "HistoryNote", "", src_tpl[1]),
            )
            conn_t.commit()

        rc, rb_ep2 = _cli(["read-batch", "--pages", "Valid", "HistoryNote", "--mode", "overview", "--compact", "--json"], data)
        assert rc == 0 and "evidence_pack" in rb_ep2, f"evidence_pack missing: {rb_ep2}"
        ep2 = rb_ep2["evidence_pack"]
        assert len(ep2["manual_corrections"]) == 1 and ep2["manual_corrections"][0].get("status") == "stale", f"stale manual_correction mishandled: {ep2}"
        assert ep2.get("existing_items_truncated") is True and ep2.get("existing_items_total") == 23, f"truncation flag missing: {ep2}"
        assert any(it.get("title") == "HistoryStaleSrc" and it.get("source_stale") is True for it in ep2.get("stale_items", [])), f"catalog_state stale not surfaced: {ep2}"

        # Current-chunk scoping: requesting HistoryNote + Valid with small max-chars omits Valid -> Valid's items MUST NOT appear in chunk 1's evidence_pack!
        rc, rb_sc = _cli(["read-batch", "--pages", "HistoryNote", "Valid", "--mode", "overview", "--max-chars", "120", "--compact", "--json"], data)
        assert rc == 0
        if rb_sc.get("has_more"):
            emitted_p = {r.get("page") for r in rb_sc.get("results", [])}
            assert "Valid" not in emitted_p
            ep_sc = rb_sc.get("evidence_pack", {})
            assert not ep_sc.get("manual_corrections"), f"omitted page leaked into chunk evidence_pack: {ep_sc}"

        print("PASS: test_v070_admission (all assertions verified)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_all()
