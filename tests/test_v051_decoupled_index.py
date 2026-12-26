"""Comprehensive real-world acceptance suite for Lindy Assistant v0.5.1.

Covers decoupled local relation-index authorization vs AI body-reading permission,
proactive `read` relation hints on empty/stub/alias pages, fast 13k scandir incremental
maintenance, strict `--read-only`, revocation cleanup, cross-agent index sharing,
and zero impact on v0.4.1 knowledge reliability (`state.db`).

All data is strictly fictional and runs in fully isolated temp directories.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import ensure_dirs, resolve_paths
from lindy_assistant.relation_index import (
    RelationIndexPolicy,
    build_or_update_relation_index,
    get_relation_index_status,
    load_relation_policy,
    open_relation_db,
    query_block_context,
    query_tag,
    query_target_overview,
    query_unlinked_mentions,
    relation_db_path,
)
from lindy_assistant.scope import ScopeRules, save_persisted_rules


def _iso_env(root: Path, agent: str = "codex") -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["APPDATA"] = str(root / "appdata")
    env["LOCALAPPDATA"] = str(root / "localappdata")
    env["HOME"] = str(root / "home")
    env["LINDY_AGENT"] = agent
    return env


def _cli(data_root: Path, env: dict[str, str], cmd: str, *args: str) -> tuple[int, dict]:
    cp = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", cmd, "--data-root", str(data_root), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    out = json.loads(cp.stdout) if cp.stdout.strip().startswith("{") else {"raw": cp.stdout, "err": cp.stderr}
    return cp.returncode, out


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_v051_accept_") as td:
        root = Path(td)
        vault = root / "vault"
        pages = vault / "pages"
        (pages / "sub").mkdir(parents=True)
        data_root = root / "data"
        env_codex = _iso_env(root, "codex")
        env_agy = _iso_env(root, "antigravity")

        # Build fictional vault with empty stub, unlisted alias owner, explicit catalog_only, excluded secret, and tag hub
        (pages / "CoreA.md").write_text(
            "title:: Core Astronomy\n\n- Core note references [[XYZ_TERM]] and [[BotanyTag]]\n",
            encoding="utf-8",
        )
        (pages / "XYZ_TERM.md").write_text("", encoding="utf-8")
        (pages / "RealOwnerB.md").write_text(
            "title:: Real Owner B\n"
            "alias:: XYZ_TERM, OldNick\n"
            "tags:: BotanyTag\n"
            "private_note:: CUSTOM_HEADER_SHOULD_NOT_LEAK_888\n\n"
            "- Detailed notes SECRET_BODY_SHOULD_NOT_LEAK_777 #BotanyTag [[SecretDiary]] [[HIDDEN_TARGET_XYZ#Secret Heading]]\n",
            encoding="utf-8",
        )
        (pages / "ExplicitLock.md").write_text(
            "alias:: SharedBridge, SecretBridge\n"
            "tags:: LockTag\n\n"
            "- Locked body LOCKED_SENTINEL_555\n",
            encoding="utf-8",
        )
        (pages / "PeerC.md").write_text(
            "alias:: SecretBridge\n\n- Peer C body PEER_C_BODY\n",
            encoding="utf-8",
        )
        (pages / "SecretDiary.md").write_text(
            "alias:: DiaryAlias\n\n- Diary body EXCLUDE_SENTINEL_999\n",
            encoding="utf-8",
        )
        (pages / "BotanyTag.md").write_text("", encoding="utf-8")
        (pages / "DupTopic.md").write_text("- Main dup\n", encoding="utf-8")
        (pages / "sub" / "DupTopic.md").write_text("- Sub dup\n", encoding="utf-8")

        # Register graph & initial rules (ONLY CoreA, XYZ_TERM, BotanyTag are body-authorized!)
        rc_ga, out_ga = _cli(data_root, env_codex, "graph-add", "--path", str(vault), "--name", "AcceptVault", "--default", "--json")
        gid = str(out_ga.get("graph_id") or (out_ga.get("graph") or {}).get("graph_id") or "")
        init_rules = {
            "core_pages": ["CoreA"],
            "progressive_pages": ["XYZ_TERM", "BotanyTag", "DupTopic"],
            "catalog_only_pages": ["ExplicitLock"],
            "exclude_pages": ["SecretDiary"],
        }
        rules_file = root / "rules.json"
        rules_file.write_text(json.dumps(init_rules), encoding="utf-8")
        rc_rs0, _ = _cli(data_root, env_codex, "rules-set", "--rules", str(rules_file), "--json")
        assert rc_rs0 == 0
        rc_sc0, _ = _cli(data_root, env_codex, "scan", "--json")
        assert rc_sc0 == 0

        # Save a real candidate knowledge item tied to CoreA to verify v0.4.1 reliability untouched
        rc_r, out_r = _cli(data_root, env_codex, "read", "--page", "CoreA", "--no-expand", "--json")
        core_fp = str(out_r.get("primary_fingerprint", ""))
        rc_ing, out_ing = _cli(
            data_root, env_codex, "ingest",
            "--topic", "Astro", "--title", "Core observation",
            "--content", "Verify alias resolution cleanly", "--kind", "candidate",
            "--source-page", "CoreA", "--source-fp", core_fp, "--json",
        )
        kid = str(out_ing.get("knowledge_id") or out_ing.get("id") or out_ing.get("result") or "")
        checks["setup_and_candidate_saved"] = (rc_ga == 0 and rc_r == 0 and rc_ing == 0 and bool(kid))
        if not checks["setup_and_candidate_saved"]:
            print("SETUP_DEBUG:", json.dumps({"rc_ga": rc_ga, "rc_r": rc_r, "rc_ing": rc_ing, "out_ing": out_ing}, ensure_ascii=False))

        # 1. Default closed posture: building structure WITHOUT allow_non_excluded_index keeps RealOwnerB invisible!
        _cli(data_root, env_codex, "index-build", "--mode", "structure", "--set-mode", "--json")
        rc_q0, oq0 = _cli(data_root, env_codex, "index-query", "--target", "XYZ_TERM", "--read-only", "--json")
        checks["default_closed_keeps_unlisted_hidden"] = (
            rc_q0 == 0
            and all(m["page_key"] != "RealOwnerB" for m in oq0.get("matches", []))
        )

        # 2. Opt-in decoupled authorization: allow local structure indexing + metadata discovery (NO body read expansion!)
        rc_au, oau = _cli(
            data_root, env_codex, "index-auth",
            "--mode", "structure", "--allow-non-excluded-index", "--expose-metadata",
            "--cooldown-seconds", "60", "--rebuild", "--json",
        )
        checks["decoupled_auth_enabled"] = (
            rc_au == 0
            and oau["policy"]["allow_non_excluded_index"] is True
            and oau["policy"]["expose_indexed_metadata"] is True
        )

        # 3. RealOwnerB is discovered via alias XYZ_TERM, with ZERO body/custom-header leaks!
        rc_qb, oqb = _cli(data_root, env_codex, "index-query", "--target", "XYZ_TERM", "--read-only", "--json")
        qb_dump = json.dumps(oqb, ensure_ascii=False)
        b_match = next((m for m in oqb.get("matches", []) if m["page_key"] == "RealOwnerB"), None)
        checks["discover_unlisted_alias_owner_safely"] = (
            rc_qb == 0
            and b_match is not None
            and b_match.get("body_allowed") is False
            and b_match.get("discovery_only") is True
            and "SECRET_BODY_SHOULD_NOT_LEAK_777" not in qb_dump
            and "CUSTOM_HEADER_SHOULD_NOT_LEAK_888" not in qb_dump
            and "EXCLUDE_SENTINEL_999" not in qb_dump
            and "SecretDiary" not in qb_dump
        )

        # 4. Explicit catalog_only page (ExplicitLock) is NEVER indexed/exposed or used as bridge!
        rc_ql, oql = _cli(data_root, env_codex, "index-query", "--target", "SecretBridge", "--read-only", "--json")
        ql_dump = json.dumps(oql, ensure_ascii=False)
        checks["explicit_catalog_only_locked_no_bridge"] = (
            "ExplicitLock" not in ql_dump
            and "LOCKED_SENTINEL_555" not in ql_dump
            and "SharedBridge" not in ql_dump
        )

        # 5. Unauthorized body read on RealOwnerB is STILL DENIED; zero body sentinel leak!
        rc_rb, orb = _cli(data_root, env_codex, "read", "--page", "RealOwnerB", "--no-expand", "--read-only", "--json")
        checks["unlisted_body_read_still_denied"] = (
            rc_rb == 2
            and orb.get("error") == "body_access_denied"
            and "SECRET_BODY_SHOULD_NOT_LEAK_777" not in json.dumps(orb, ensure_ascii=False)
        )

        # 6. Proactive `read` on empty stub XYZ_TERM surfaces relation_hints automatically!
        rc_rs, ors = _cli(data_root, env_codex, "read", "--page", "XYZ_TERM", "--no-expand", "--read-only", "--json")
        rh = ors.get("relation_hints") or {}
        checks["read_empty_stub_emits_relation_hints"] = (
            rc_rs == 0
            and rh.get("is_empty") is True
            and rh.get("has_alias_owners") is True
            and any(a["page"] == "RealOwnerB" and a["body_allowed"] is False for a in rh.get("alias_owners", []))
            and "SECRET_BODY_SHOULD_NOT_LEAK_777" not in json.dumps(ors, ensure_ascii=False)
        )

        # 7. Empty tag hub BotanyTag discovers tagged blocks WITHOUT leaking unauthorized snippets!
        rc_tg, otg = _cli(data_root, env_codex, "index-query", "--tag", "BotanyTag", "--read-only", "--json")
        tg_dump = json.dumps(otg, ensure_ascii=False)
        b_tag_hit = next((h for h in otg.get("hits", []) if h["page_key"] == "RealOwnerB"), None)
        checks["empty_tag_hub_discovers_without_snippet_leak"] = (
            rc_tg == 0
            and b_tag_hit is not None
            and b_tag_hit.get("body_allowed") is False
            and b_tag_hit.get("snippet") == ""
            and "SECRET_BODY_SHOULD_NOT_LEAK_777" not in tg_dump
        )

        # 8. Strict `--read-only` NEVER modifies relations_<gid>.sqlite!
        paths_obj = resolve_paths(str(data_root))
        db_p = relation_db_path(paths_obj, gid)
        mt_before = db_p.stat().st_mtime_ns
        _cli(data_root, env_codex, "index-query", "--target", "NonExistentPage_RO", "--read-only", "--json")
        _cli(data_root, env_codex, "read", "--page", "CoreA", "--no-expand", "--read-only", "--json")
        checks["strict_read_only_zero_writes"] = (db_p.stat().st_mtime_ns == mt_before)

        # 9. Cross-agent shared index: fresh Antigravity process immediately sees alias discovery!
        rc_agy, oagy = _cli(data_root, env_agy, "index-query", "--target", "XYZ_TERM", "--read-only", "--json")
        checks["cross_agent_shared_index_no_prompt"] = (
            rc_agy == 0
            and any(m["page_key"] == "RealOwnerB" for m in oagy.get("matches", []))
        )

        # 10. Alias edit, delete old alias, rename/move, and create new page auto-refresh!
        (pages / "RealOwnerB.md").write_text(
            "title:: Real Owner B\nalias:: XYZ_RENAMED\ntags:: BotanyTag\n\n- Updated SECRET_BODY_SHOULD_NOT_LEAK_777\n",
            encoding="utf-8",
        )
        # Advance last_sweep_at beyond the 5s anti-thrash floor so target_missing_recheck triggers inside 60s cooldown
        rconn_t = open_relation_db(db_p, readonly=False)
        assert rconn_t is not None
        rconn_t.execute("INSERT OR REPLACE INTO rel_meta (key, value) VALUES ('last_sweep_at', ?)", (str(time.time() - 6.0),))
        rconn_t.commit()
        rconn_t.close()
        rc_rn, orn = _cli(data_root, env_agy, "index-query", "--target", "XYZ_RENAMED", "--json")
        rc_old, oold = _cli(data_root, env_agy, "index-query", "--target", "XYZ_TERM", "--read-only", "--json")
        checks["auto_refresh_alias_edit_and_drop_old"] = (
            rc_rn == 0
            and any(m["page_key"] == "RealOwnerB" for m in orn.get("matches", []))
            and all(m["page_key"] != "RealOwnerB" for m in oold.get("matches", []))
        )

        # 10b. Audit regressions (#1 insights/sub_target leak, #2 mode=catalog strip, #3 stale-policy race, #4 rules_unreadable)
        from lindy_assistant.relation_index import compute_policy_hash, maybe_auto_refresh_relation_index
        rconn_sub = open_relation_db(db_p, readonly=True)
        assert rconn_sub is not None
        # Ensure RealOwnerB refs stored zero sub_target anchors while unauthorized
        # (re-add hidden target line and rebuild under RealOwnerB unauthorized!)
        rconn_sub.close()
        (pages / "RealOwnerB.md").write_text(
            "title:: Real Owner B\nalias:: XYZ_RENAMED\ntags:: BotanyTag\n\n- Updated SECRET_BODY_SHOULD_NOT_LEAK_777 [[SecretDiary]] [[HIDDEN_TARGET_XYZ#Secret Heading]]\n",
            encoding="utf-8",
        )
        _cli(data_root, env_codex, "index-build", "--mode", "structure", "--json")
        rconn_sub2 = open_relation_db(db_p, readonly=True)
        assert rconn_sub2 is not None
        bad_sub = rconn_sub2.execute(
            "SELECT COUNT(*) FROM refs WHERE src_page_key = 'RealOwnerB' AND sub_target != ''"
        ).fetchone()[0]
        rconn_sub2.close()
        rc_ins, oins = _cli(data_root, env_codex, "index-query", "--insights", "--read-only", "--json")
        ins_dump = json.dumps(oins, ensure_ascii=False)
        checks["audit_insights_no_exclude_or_unauth_leak"] = (
            rc_ins == 0
            and bad_sub == 0
            and "SecretDiary" not in ins_dump
            and "HIDDEN_TARGET_XYZ" not in ins_dump
            and "Secret Heading" not in ins_dump
        )
        # Check #2: `--mode catalog` strips DB and blocks exposure immediately
        stale_pol_snapshot = load_relation_policy(paths_obj, gid)
        rc_mc, omc = _cli(data_root, env_codex, "index-auth", "--mode", "catalog", "--json")
        rconn_mc = open_relation_db(db_p, readonly=True)
        assert rconn_mc is not None
        b_lvl_mc = rconn_mc.execute("SELECT indexed_level FROM pages WHERE page_key = 'RealOwnerB'").fetchone()[0]
        rconn_mc.close()
        rc_q_mc, oq_mc = _cli(data_root, env_codex, "index-query", "--target", "XYZ_RENAMED", "--read-only", "--json")
        checks["audit_mode_catalog_strips_and_blocks"] = (
            rc_mc == 0 and b_lvl_mc == "catalog"
            and all(m["page_key"] != "RealOwnerB" for m in oq_mc.get("matches", []))
        )
        # Check #3: stale policy snapshot passed into auto-refresh NEVER re-populates revoked DB!
        stale_res = maybe_auto_refresh_relation_index(
            paths_obj, vault, gid, ScopeRules(core_pages=["CoreA"]), stale_pol_snapshot, target_hint="XYZ_RENAMED"
        )
        rconn_sr = open_relation_db(db_p, readonly=True)
        assert rconn_sr is not None
        b_lvl_sr = rconn_sr.execute("SELECT indexed_level FROM pages WHERE page_key = 'RealOwnerB'").fetchone()[0]
        rconn_sr.close()
        checks["audit_stale_policy_race_safe"] = (b_lvl_sr == "catalog" and stale_res.get("auto_refreshed") is False)
        # Check strict bool parsing & vault_format in compute_policy_hash
        checks["audit_strict_bool_and_vault_format_hash"] = (
            RelationIndexPolicy.from_dict({"allow_non_excluded_index": "false"}).allow_non_excluded_index is False
            and compute_policy_hash(ScopeRules(), RelationIndexPolicy(vault_format="logseq"))
            != compute_policy_hash(ScopeRules(), RelationIndexPolicy(vault_format="obsidian"))
        )
        # Re-enable decoupled structure mode so checks 11-14 run as designed
        _cli(
            data_root, env_codex, "index-auth",
            "--mode", "structure", "--allow-non-excluded-index", "--expose-metadata",
            "--cooldown-seconds", "60", "--rebuild", "--json",
        )

        # 11. Same-name collision triggers ambiguous refusal, while exact path works!
        rc_amb, oamb = _cli(data_root, env_codex, "read", "--page", "DupTopic", "--no-expand", "--read-only", "--json")
        checks["collision_ambiguous_refused"] = (rc_amb == 2 and oamb.get("status") == "ambiguous")

        # 12. User explicitly authorizes RealOwnerB -> body read now succeeds!
        auth_rules = dict(init_rules)
        auth_rules["progressive_pages"] = ["XYZ_TERM", "BotanyTag", "DupTopic", "RealOwnerB"]
        auth_rules_file = root / "rules_auth.json"
        auth_rules_file.write_text(json.dumps(auth_rules), encoding="utf-8")
        rc_rs1, _ = _cli(data_root, env_codex, "rules-set", "--rules", str(auth_rules_file), "--json")
        assert rc_rs1 == 0
        rc_rb2, orb2 = _cli(data_root, env_codex, "read", "--page", "RealOwnerB", "--no-expand", "--read-only", "--json")
        checks["body_read_allowed_after_user_auth"] = (
            rc_rb2 == 0 and "SECRET_BODY_SHOULD_NOT_LEAK_777" in str(orb2.get("expanded", ""))
        )

        # 13. Revoke `index-auth --revoke` immediately blocks & re-strips cache + NEVER marks candidate stale!
        _cli(data_root, env_codex, "index-auth", "--revoke", "--json")
        rc_rev_q, orev_q = _cli(data_root, env_codex, "index-query", "--target", "XYZ_RENAMED", "--read-only", "--json")
        # Also verify state.db candidate knowledge is still `candidate` (not stale!)
        sconn = sqlite3.connect(f"{paths_obj.state_db.resolve().as_uri()}?mode=ro", uri=True)
        try:
            krow = sconn.execute("SELECT status FROM knowledge_items WHERE knowledge_id = ?", (kid,)).fetchone()
            kst = krow[0] if krow else None
        finally:
            sconn.close()
        # Check PeerC (still unauthorized) has zero aliases/blocks left in SQLite after revoke
        rconn = open_relation_db(db_p, readonly=True)
        assert rconn is not None
        peerc_lvl = rconn.execute("SELECT indexed_level FROM pages WHERE page_key = 'PeerC'").fetchone()[0]
        peerc_al = rconn.execute("SELECT COUNT(*) FROM aliases WHERE page_key = 'PeerC'").fetchone()[0]
        rconn.close()
        checks["revoke_strips_cache_and_preserves_state_db"] = (
            peerc_lvl == "catalog"
            and peerc_al == 0
            and kst == "candidate"
            and orev_q.get("permission_boundary", {}).get("allow_non_excluded_index", False) is False
        )

        # 13b. Corrupt rules/<gid>.json -> index-auth --show MUST fail closed (no unfiltered raw counts!)
        rp_file = data_root / "rules" / f"{gid}.json"
        orig_rules_txt = rp_file.read_text(encoding="utf-8")
        rp_file.write_text("{", encoding="utf-8")
        rc_bad, obad = _cli(data_root, env_codex, "index-auth", "--show", "--json")
        rp_file.write_text(orig_rules_txt, encoding="utf-8")
        checks["audit_show_rules_unreadable_fail_closed"] = (
            rc_bad == 2
            and obad.get("index_status", {}).get("status") == "rules_unreadable"
            and obad.get("index_status", {}).get("total_indexed_pages") == 0
        )

        # 14. Purge deletes derived index cleanly without touching state.db!
        rc_pg, opg = _cli(data_root, env_codex, "index-auth", "--purge", "--json")
        checks["purge_cleans_cache_only"] = (
            rc_pg == 0 and opg.get("purge", {}).get("ok") is True and not db_p.exists() and paths_obj.state_db.exists()
        )

    # 15. 13,000-page decoupled split benchmark (50 body-authorized, 12,950 discovery-only!)
    bench: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="lindy_v051_13k_") as td:
        root = Path(td)
        g13 = root / "g13k"
        p13 = g13 / "pages"
        p13.mkdir(parents=True)
        n = 13000
        for i in range(n):
            nxt = (i + 1) % n
            extra = f"alias:: AL_{i}\ntags:: grp_{i % 20}\n\n" if (i % 10 == 0) else ""
            (p13 / f"note_{i:05d}.md").write_text(f"{extra}- Point {i} links [[note_{nxt:05d}]] #cat_{i % 50}\n", encoding="utf-8")
        paths13 = resolve_paths(str(root / "data"), cache_root_override=root / "cache")
        ensure_dirs(paths13)
        r_50 = ScopeRules(progressive_pages=[f"note_{i:05d}" for i in range(50)])
        pol13 = RelationIndexPolicy(
            index_mode="structure",
            allow_non_excluded_index=True,
            expose_indexed_metadata=True,
        )

        t0 = time.perf_counter()
        b1 = build_or_update_relation_index(paths13, g13, "g13k", r_50, index_mode="structure", policy=pol13)
        t_first = round((time.perf_counter() - t0) * 1000, 1)

        t0 = time.perf_counter()
        b2 = build_or_update_relation_index(paths13, g13, "g13k", r_50, index_mode="structure", policy=pol13)
        t_noop = round((time.perf_counter() - t0) * 1000, 1)

        (p13 / "note_00500.md").write_text("alias:: AL_500, AL_500_NEW\ntags:: grp_0\n\n- Edited [[note_00501]]\n", encoding="utf-8")
        t0 = time.perf_counter()
        b3 = build_or_update_relation_index(paths13, g13, "g13k", r_50, index_mode="structure", policy=pol13)
        t_one = round((time.perf_counter() - t0) * 1000, 1)

        t0 = time.perf_counter()
        qa = query_target_overview(paths13, "g13k", "AL_500_NEW", r_50, include_backlinks=True, policy=pol13)
        t_qa = round((time.perf_counter() - t0) * 1000, 2)

        t0 = time.perf_counter()
        qt = query_tag(paths13, "g13k", "cat_5", r_50, limit=20, policy=pol13)
        t_qt = round((time.perf_counter() - t0) * 1000, 2)

        bench = {
            "pages": n,
            "body_authorized": 50,
            "discovery_indexed": 12950,
            "first_build_ms": t_first,
            "noop_scan_ms": t_noop,
            "noop_fast_path": bool(b2.get("noop_fast_path")),
            "single_edit_ms": t_one,
            "single_edit_processed": b3["processed_count"],
            "query_alias_ms": t_qa,
            "query_tag_ms": t_qt,
            "db_mb": round(int(b1["db_bytes"]) / (1024 * 1024), 2),
            "llm_called": b1["llm_called"],
            "semantic_model_loaded": b1["semantic_model_loaded"],
        }
        m500 = (qa.get("matches") or [{}])[0]
        checks["bench_13k_decoupled_fast"] = (
            b1["total_indexed_pages"] == n
            and b2["processed_count"] == 0
            and b2.get("noop_fast_path") is True
            and b3["processed_count"] == 1
            and m500.get("page_key") == "note_00500"
            and m500.get("body_allowed") is False
            and m500.get("discovery_only") is True
            and qt["count"] == 20
            and all(h["snippet"] == "" or h["body_allowed"] for h in qt["hits"])
            and t_noop < 2000.0
            and t_qa < 150.0
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({
        "result": "PASS" if passed == len(checks) else "FAIL",
        "passed": f"{passed}/{len(checks)}",
        "checks": checks,
        "bench_13k_v051": bench,
    }, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
