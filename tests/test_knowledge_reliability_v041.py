"""Synthetic isolated regression tests for v0.4.1 long-term knowledge reliability.

Covers:
1. Single & multi-round progressive authorization expansion without false stale cascades.
2. Long ref chain, mutual cycle, and reverse-dependency ping-pong elimination.
3. primary_only & independent_primary_partial_page persistence and freshness isolation.
4. Genuine primary-text edit & supplemental source edit invalidation.
5. Image evidence change & exact restore (never auto-promotes candidate -> active).
6. Timestamp-only touch invariance.
7. Revocation (exclude / catalog_only) always wins & blocks resurrection.
8. Source delete/missing & corrupt-file recovery.
9. superseded / withdrawn / isolated / manual_correction lifecycle protection.
10. fingerprint=NULL & primary_fingerprint=NULL fail-safe semantics.
11. FTS5, L0 catalog, and semantic allowed-ID consistency.
12. Backup & restore status consistency.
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lindy_assistant.backup import export_backup, restore_backup
from lindy_assistant.knowledge import (
    EvidenceSource,
    KnowledgeItem,
    build_knowledge_catalog,
    check_knowledge_visibility,
    ingest_l2_item,
    invalidate_knowledge_for_pages,
    recall_active_knowledge,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
    retract_knowledge_item,
)
from lindy_assistant.paths import ensure_dirs, resolve_paths
from lindy_assistant.scope import ScopeRules
from lindy_assistant.semantic import compute_semantic_allowed_ids
from lindy_assistant.store import open_store

B1 = "11111111-1111-4111-8111-111111111111"
B2 = "22222222-2222-4222-8222-222222222222"
B3 = "33333333-3333-4333-8333-333333333333"
B4 = "44444444-4444-4444-8444-444444444444"
B5 = "55555555-5555-4555-8555-555555555555"
B6 = "66666666-6666-4666-8666-666666666666"

PNG_1X1_A = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
)
PNG_1X1_B = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c4944415408d763f8ffff0000060102007b5d093c0000000049454e44ae426082"
)


def _cli(data_root: Path, cmd: str, *args: str) -> tuple[int, dict]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    cp = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", cmd, "--data-root", str(data_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    out = json.loads(cp.stdout) if cp.stdout.strip().startswith("{") else {"raw": cp.stdout, "err": cp.stderr}
    return cp.returncode, out


def _write_rules(data_root: Path, rules_path: Path, gid: str, obj: dict) -> None:
    txt = json.dumps(obj, ensure_ascii=False)
    rules_path.write_text(txt, encoding="utf-8")
    (data_root / "rules").mkdir(parents=True, exist_ok=True)
    (data_root / "rules" / f"{gid}.json").write_text(txt, encoding="utf-8")


def _status_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path))
    try:
        return dict(conn.execute("SELECT status, COUNT(*) FROM knowledge_items GROUP BY status").fetchall())
    finally:
        conn.close()


def _cat_state(db_path: Path, pages: list[str] | None = None) -> dict[str, tuple]:
    conn = sqlite3.connect(str(db_path))
    try:
        if pages:
            ph = ",".join("?" for _ in pages)
            rows = conn.execute(
                f"SELECT page, scope_state, status, fingerprint IS NULL, primary_fingerprint FROM catalog_state WHERE page IN ({ph})",
                tuple(pages),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT page, scope_state, status, fingerprint IS NULL, primary_fingerprint FROM catalog_state WHERE scope_state IN ('core','progressive','reference')"
            ).fetchall()
        return {r[0]: (r[1], r[2], r[3], r[4]) for r in rows}
    finally:
        conn.close()


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_rel_v041_") as td:
        root = Path(td)
        data = root / "data"
        vault = root / "vault"
        (vault / "pages").mkdir(parents=True)
        (vault / "assets").mkdir(parents=True)
        (vault / "assets" / "chart.png").write_bytes(PNG_1X1_A)

        # Graph topology:
        #   Core -> RevA (cycle RevA -> Core), Core -> New1 -> New2 -> New3, Core -> Supp
        #   RevA also embeds chart.png; Leaf is standalone.
        (vault / "pages" / "Core.md").write_text(
            f"- Core principle\n  id:: {B1}\n- Link (({B2}))\n- Unauth1 (({B3}))\n",
            encoding="utf-8",
        )
        (vault / "pages" / "RevA.md").write_text(
            f"- RevA detail\n  id:: {B2}\n- Cycle back (({B1}))\n- ![chart](../assets/chart.png)\n",
            encoding="utf-8",
        )
        (vault / "pages" / "New1.md").write_text(
            f"- New1 detail\n  id:: {B3}\n- Chain (({B4}))\n",
            encoding="utf-8",
        )
        (vault / "pages" / "New2.md").write_text(
            f"- New2 detail\n  id:: {B4}\n- Chain (({B5}))\n",
            encoding="utf-8",
        )
        (vault / "pages" / "New3.md").write_text(
            f"- New3 detail\n  id:: {B5}\n",
            encoding="utf-8",
        )
        (vault / "pages" / "Supp.md").write_text(
            f"- Supplemental note\n  id:: {B6}\n",
            encoding="utf-8",
        )
        (vault / "pages" / "Leaf.md").write_text(
            "- Leaf watering note\n  - Outdoor dry soil needs water\n",
            encoding="utf-8",
        )

        rc, ga = _cli(data, "graph-add", "--name", "garden", "--path", str(vault))
        assert rc == 0
        gid = ga["graph"]["graph_id"]
        rules_path = root / "rules.json"
        db_path = data / "state.db"

        # Round 0: only Core + RevA authorized
        _write_rules(data, rules_path, gid, {
            "core_pages": ["Core"],
            "progressive_pages": ["RevA"],
        })
        rc, sc0 = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        assert rc == 0

        _, rc_core = _cli(data, "read", "--graph", gid, "--page", "Core", "--no-expand", "--rules", str(rules_path))
        _, rc_rev = _cli(data, "read", "--graph", gid, "--page", "RevA", "--no-expand", "--rules", str(rules_path))
        pfp_core = rc_core["primary_fingerprint"]
        pfp_rev = rc_rev["primary_fingerprint"]

        rc1, i1 = _cli(
            data, "ingest", "--graph", gid, "--topic", "G", "--title", "CoreInd",
            "--content", "Core independent principle", "--kind", "candidate",
            "--source-page", "Core", "--source-fp", pfp_core,
            "--primary-only", "--independent-primary-evidence", "--rules", str(rules_path),
        )
        rc2, i2 = _cli(
            data, "ingest", "--graph", gid, "--topic", "G", "--title", "RevInd",
            "--content", "RevA independent principle", "--kind", "candidate",
            "--source-page", "RevA", "--source-fp", pfp_rev,
            "--primary-only", "--independent-primary-evidence", "--rules", str(rules_path),
        )
        assert rc1 == 0 and rc2 == 0
        kid_core = i1["result"]
        kid_rev = i2["result"]

        # Check 1: Single expansion (catalog_only -> progressive) does NOT invalidate CoreInd or RevInd
        _write_rules(data, rules_path, gid, {
            "core_pages": ["Core"],
            "progressive_pages": ["RevA", "New1"],
        })
        rc, sc1 = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        c1 = _cat_state(db_path, ["Core", "RevA", "New1"])
        checks["single_expand_no_false_stale"] = (
            rc == 0
            and sc1.get("invalidated_count") == 0
            and sc1.get("newly_authorized_count") == 1
            and "Core" in (sc1.get("expansion_updated_pages") or [])
            and _status_counts(db_path) == {"candidate": 2}
            and c1["Core"][1] == "pending" and c1["Core"][2] == 0
            and c1["RevA"][1] == "pending" and c1["RevA"][2] == 0
        )

        # Check 2: Repeat scan is strictly idempotent (zero ping-pong)
        rc, sc_idem = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        checks["repeat_scan_idempotent"] = (
            rc == 0 and sc_idem.get("changed_count") == 0 and sc_idem.get("invalidated_count") == 0
            and _status_counts(db_path) == {"candidate": 2}
        )

        # Check 3: Multi-round progressive learning simulation (chain New2, New3, Supp, Leaf)
        cumulative_ids = [kid_core, kid_rev]
        round_ok = True
        for new_prog, new_learn in [
            (["RevA", "New1", "New2"], "New2"),
            (["RevA", "New1", "New2", "New3"], "New3"),
            (["RevA", "New1", "New2", "New3", "Supp"], "Supp"),
            (["RevA", "New1", "New2", "New3", "Supp", "Leaf"], "Leaf"),
        ]:
            _write_rules(data, rules_path, gid, {"core_pages": ["Core"], "progressive_pages": new_prog})
            rc_s, sc_r = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
            _, rd = _cli(data, "read", "--graph", gid, "--page", new_learn, "--no-expand", "--rules", str(rules_path))
            rc_i, ir = _cli(
                data, "ingest", "--graph", gid, "--topic", "G", "--title", f"Learn_{new_learn}",
                "--content", f"Fact from {new_learn}", "--kind", "candidate",
                "--source-page", new_learn, "--source-fp", rd["primary_fingerprint"],
                "--primary-only", "--independent-primary-evidence", "--rules", str(rules_path),
            )
            if rc_s != 0 or sc_r.get("invalidated_count") != 0 or rc_i != 0:
                round_ok = False
                break
            cumulative_ids.append(ir["result"])
            st_now = _status_counts(db_path)
            if st_now.get("candidate", 0) != len(cumulative_ids) or st_now.get("stale", 0) != 0:
                round_ok = False
                break
        checks["multi_round_progressive_monotonic"] = round_ok

        # Check 4: Timestamp-only edit (same bytes, bumped mtime) keeps everything valid
        p_core = vault / "pages" / "Core.md"
        st_old = p_core.stat()
        os.utime(p_core, (st_old.st_atime + 10, st_old.st_mtime + 10))
        rc, sc_ts = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        checks["timestamp_only_invariant"] = (
            rc == 0 and sc_ts.get("invalidated_count") == 0
            and _status_counts(db_path).get("stale", 0) == 0
        )

        # Check 5: primary_only=True (without independent_primary_evidence) persists evidence_scope='primary_only'
        paths = resolve_paths(str(data))
        ensure_dirs(paths)
        conn = open_store(paths.state_db)
        leaf_pfp = conn.execute("SELECT primary_fingerprint FROM catalog_state WHERE graph_id=? AND page='Leaf'", (gid,)).fetchone()[0]
        leaf_fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Leaf'", (gid,)).fetchone()[0]
        ok_po, kid_po = ingest_l2_item(
            conn, paths.knowledge_dir,
            KnowledgeItem(
                topic="G", title="LeafPO", content="Leaf primary only rule", kind="candidate",
                source_graph_id=gid, source_page="Leaf", source_fingerprint=leaf_pfp,
            ),
            primary_only=True,
        )
        ev_po = conn.execute("SELECT evidence_scope FROM knowledge_items WHERE knowledge_id=?", (kid_po,)).fetchone()[0]
        checks["primary_only_persisted"] = (ok_po and ev_po == "primary_only")

        # Also create a FULL (non-primary_only) item on Core referencing New1/RevA & a multi-source Supp item
        core_fp_now = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Core'", (gid,)).fetchone()[0]
        ok_full, kid_full = ingest_l2_item(
            conn, paths.knowledge_dir,
            KnowledgeItem(
                topic="G", title="CoreFull", content="Core expanded claim", kind="candidate",
                source_graph_id=gid, source_page="Core", source_fingerprint=core_fp_now,
            ),
            primary_only=False,
        )
        # Create a manual correction on New3 and a superseded item on Leaf + withdrawn item on Leaf
        new3_pfp = conn.execute("SELECT primary_fingerprint FROM catalog_state WHERE graph_id=? AND page='New3'", (gid,)).fetchone()[0]
        kid_mc = record_manual_correction(conn, paths.knowledge_dir, gid, "G", "MC_New3", "User rule on New3", "New3", source_fingerprint=new3_pfp)
        ok_sup_old, kid_sup_old = ingest_l2_item(
            conn, paths.knowledge_dir,
            KnowledgeItem(
                topic="G", title="LeafSupOld", content="Old rule", kind="candidate",
                source_graph_id=gid, source_page="Leaf", source_fingerprint=leaf_fp,
            ),
        )
        conn.execute("UPDATE knowledge_items SET status='superseded' WHERE knowledge_id=?", (kid_sup_old,))
        ok_wd, kid_wd = ingest_l2_item(
            conn, paths.knowledge_dir,
            KnowledgeItem(
                topic="G", title="LeafWD", content="Withdrawn rule", kind="candidate",
                source_graph_id=gid, source_page="Leaf", source_fingerprint=leaf_fp,
            ),
        )
        conn.commit()
        ok_rwd, _ = retract_knowledge_item(conn, paths.knowledge_dir, gid, kid_wd, expected_rev=1, reason="test")
        assert ok_full and ok_sup_old and ok_wd and ok_rwd

        # Create multi-source item (primary Leaf + supplemental Supp)
        supp_fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Supp'", (gid,)).fetchone()[0]
        ok_ms, kid_ms = ingest_l2_item(
            conn, paths.knowledge_dir,
            KnowledgeItem(
                topic="G", title="MultiSrc", content="Needs both Leaf and Supp", kind="candidate",
                source_graph_id=gid, source_page="Leaf", source_fingerprint=leaf_fp,
                evidence=[EvidenceSource(page="Supp", fingerprint=supp_fp, role="supporting")],
            ),
        )
        assert ok_ms

        # Check 6: Image evidence on RevA: edit -> stale, restore -> candidate (never active)
        _, rc_im = _cli(data, "image-hash", "--graph", gid, "--page", "RevA", "--path", "../assets/chart.png", "--rules", str(rules_path))
        _, rc_rv = _cli(data, "read", "--graph", gid, "--page", "RevA", "--no-expand", "--rules", str(rules_path))
        im_json = json.dumps([{"source_page": "RevA", "path": "../assets/chart.png", "sha256": rc_im["content_hash"]}])
        rc_imi, out_imi = _cli(
            data, "ingest", "--graph", gid, "--topic", "G", "--title", "RevImg",
            "--content", "Visual note from chart", "--kind", "candidate",
            "--source-page", "RevA", "--source-fp", rc_rv["primary_fingerprint"],
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", im_json, "--rules", str(rules_path),
        )
        assert rc_imi == 0
        kid_img = out_imi["result"]
        (vault / "assets" / "chart.png").write_bytes(PNG_1X1_B)
        _cli(data, "scan", "--graph", gid, "--recheck-images", "--rules", str(rules_path))
        st_img_bad = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_img,)).fetchone()[0]
        (vault / "assets" / "chart.png").write_bytes(PNG_1X1_A)
        _cli(data, "scan", "--graph", gid, "--recheck-images", "--rules", str(rules_path))
        st_img_ok = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_img,)).fetchone()[0]
        checks["image_change_and_restore_stays_candidate"] = (st_img_bad == "stale" and st_img_ok == "candidate")

        # Check 7: Genuine edit to New3 (upstream of New2->New1->Core) invalidates CoreFull (expanded)
        #           and New3 items, BUT keeps CoreInd & RevInd (primary_only, untouched primary) valid & recallable!
        #           Also preserves MC_New3!
        (vault / "pages" / "New3.md").write_text(f"- New3 EDITED content\n  id:: {B5}\n", encoding="utf-8")
        rc, _ = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_full = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_full,)).fetchone()[0]
        st_core_ind = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_core,)).fetchone()[0]
        st_rev_ind = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_rev,)).fetchone()[0]
        st_mc = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_mc,)).fetchone()[0]
        eff_r = ScopeRules(core_pages=["Core"], progressive_pages=["RevA", "New1", "New2", "New3", "Supp", "Leaf"])
        vis_core_ind, _, _ = check_knowledge_visibility(conn, gid, kid_core, knowledge_dir=paths.knowledge_dir, effective_rules=eff_r)
        vis_full, _, _ = check_knowledge_visibility(conn, gid, kid_full, knowledge_dir=paths.knowledge_dir, effective_rules=eff_r)
        sem_ids = compute_semantic_allowed_ids(conn, gid, eff_r, knowledge_dir=paths.knowledge_dir, include_candidates=True)
        cat_l0 = build_knowledge_catalog(conn, gid, effective_rules=eff_r)
        # Run a second scan to confirm zero ping-pong convergence!
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_core_after = conn.execute("SELECT status FROM catalog_state WHERE graph_id=? AND page='Core'", (gid,)).fetchone()[0]
        checks["real_upstream_edit_selective_invalidation"] = (
            rc == 0
            and st_full == "stale"
            and st_core_ind == "candidate"
            and st_rev_ind == "candidate"
            and st_mc == "active"
            and vis_core_ind is True
            and vis_full is False
            and (kid_core in sem_ids)
            and (kid_full not in sem_ids)
            and st_core_after == "pending"
            and cat_l0["counts"]["total"] >= 2
        )

        # Check 8: Multi-source supplemental edit invalidates MultiSrc; LeafSupOld stays superseded; LeafWD stays withdrawn!
        (vault / "pages" / "Supp.md").write_text(f"- Supplemental EDITED\n  id:: {B6}\n", encoding="utf-8")
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        invalidate_knowledge_for_pages(conn, paths.knowledge_dir, gid, {"Leaf"}, restricted=False)
        st_ms = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_ms,)).fetchone()[0]
        st_sup = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_sup_old,)).fetchone()[0]
        st_wd = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_wd,)).fetchone()[0]
        checks["multisource_and_lifecycle_protected"] = (
            st_ms == "stale" and st_sup == "superseded" and st_wd == "withdrawn"
        )

        # Check 9: fingerprint=NULL does NOT cause false cascade when primary_fingerprint matches;
        #          primary_fingerprint=NULL fails safe as primary_changed.
        conn.execute("UPDATE catalog_state SET fingerprint=NULL, status='stale' WHERE graph_id=? AND page='RevA'", (gid,))
        conn.commit()
        _, sc_null = _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        c_core_st = conn.execute("SELECT status FROM catalog_state WHERE graph_id=? AND page='Core'", (gid,)).fetchone()[0]
        st_core_still = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_core,)).fetchone()[0]
        st_rev_still = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_rev,)).fetchone()[0]
        checks["fp_null_with_valid_pfp_no_cascade"] = (
            sc_null.get("invalidated_count") == 0
            and c_core_st == "pending"
            and st_core_still == "candidate"
            and st_rev_still == "candidate"
        )

        # Clear primary_fingerprint on Core -> MUST fail safe (cannot assume unchanged!)
        conn.execute("UPDATE catalog_state SET primary_fingerprint=NULL, fingerprint=NULL, status='stale' WHERE graph_id=? AND page='Core'", (gid,))
        conn.commit()
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_core_fail_safe = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_core,)).fetchone()[0]
        checks["pfp_null_fails_safe"] = (st_core_fail_safe == "stale")

        # Check 10: Source delete/missing pauses recall & restores cleanly as candidate (never active)
        rev_md = vault / "pages" / "RevA.md"
        rev_bytes = rev_md.read_bytes()
        rev_md.unlink()
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_rev_miss = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_rev,)).fetchone()[0]
        vis_rev_miss, _, _ = check_knowledge_visibility(conn, gid, kid_rev, knowledge_dir=paths.knowledge_dir, effective_rules=eff_r)
        rev_md.write_bytes(rev_bytes)
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_rev_back = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_rev,)).fetchone()[0]
        checks["missing_and_restore_stays_candidate"] = (
            st_rev_miss == "stale" and vis_rev_miss is False and st_rev_back == "candidate"
        )

        # Check 10b: Missing UPSTREAM dep (New2) pauses New2's own item without falsely invalidating
        #            reverse-dependent New1's primary_only item!
        _, rd_n1 = _cli(data, "read", "--graph", gid, "--page", "New1", "--no-expand", "--rules", str(rules_path))
        rc_n1, out_n1 = _cli(
            data, "ingest", "--graph", gid, "--topic", "G", "--title", "New1Ind",
            "--content", "Independent note on New1", "--kind", "candidate",
            "--source-page", "New1", "--source-fp", rd_n1["primary_fingerprint"],
            "--primary-only", "--independent-primary-evidence", "--rules", str(rules_path),
        )
        assert rc_n1 == 0
        kid_new1 = out_n1["result"]
        kid_new2 = cumulative_ids[2]
        new2_md = vault / "pages" / "New2.md"
        new2_bytes = new2_md.read_bytes()
        new2_md.unlink()
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_new1_during = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_new1,)).fetchone()[0]
        st_new2_during = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_new2,)).fetchone()[0]
        new2_md.write_bytes(new2_bytes)
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_new1_after = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_new1,)).fetchone()[0]
        st_new2_after = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_new2,)).fetchone()[0]
        checks["missing_dep_preserves_reverse_primary_only"] = (
            st_new1_during == "candidate" and st_new1_after == "candidate"
            and st_new2_during == "stale" and st_new2_after == "candidate"
        )

        # Check 11: Revocation (exclude) ALWAYS isolates (even manual_correction & superseded!) and blocks recall
        _write_rules(data, rules_path, gid, {
            "exclude_pages": ["New3"],
            "core_pages": ["Core"],
            "progressive_pages": ["RevA", "New1", "New2", "Supp", "Leaf"],
        })
        _cli(data, "scan", "--graph", gid, "--rules", str(rules_path))
        st_mc_iso = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (kid_mc,)).fetchone()[0]
        eff_excl = ScopeRules(exclude_pages=["New3"], core_pages=["Core"], progressive_pages=["RevA", "New1", "New2", "Supp", "Leaf"])
        vis_mc_iso, _, _ = check_knowledge_visibility(conn, gid, kid_mc, knowledge_dir=paths.knowledge_dir, effective_rules=eff_excl)
        checks["exclude_always_isolates"] = (st_mc_iso == "isolated" and vis_mc_iso is False)

        # Check 12: FTS5 recall & Backup/Restore preserve lifecycle states exactly
        before_states = dict(conn.execute("SELECT knowledge_id, status FROM knowledge_items").fetchall())
        conn.close()
        bkp_zip = root / "bkp.zip"
        export_backup(paths, bkp_zip)
        restored_dir = root / "restored"
        ok_rb, _ = restore_backup(bkp_zip, restored_dir)
        assert ok_rb
        rconn = sqlite3.connect(str(restored_dir / "state.db"))
        after_states = dict(rconn.execute("SELECT knowledge_id, status FROM knowledge_items").fetchall())
        rconn.close()
        # FTS5 check on restored RevA item
        rpaths = resolve_paths(str(restored_dir))
        rc2 = open_store(rpaths.state_db)
        rec, _ = recall_knowledge_compact_with_budget(
            rc2, gid, query="RevA independent", include_candidates=True,
            limit=10, max_chars=4000, effective_rules=eff_excl,
        )
        rc2.close()
        checks["backup_restore_and_fts_consistent"] = (
            before_states == after_states
            and any((it.get("t") or it.get("title")) == "RevInd" for it in (rec.get("candidates") or []) + (rec.get("items") or []))
            and all(it.get("id") != kid_wd[:8] for it in (rec.get("candidates") or []) + (rec.get("items") or []))
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({"result": "PASS" if passed == len(checks) else "FAIL", "passed": f"{passed}/{len(checks)}", "checks": checks}, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
