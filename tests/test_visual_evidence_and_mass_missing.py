"""Regression tests for persistent mass-missing protection, read_failed MD sync,
and minimal learned image evidence tracking (schema v9).

Zero private data; uses fictional synthetic images and temp directories only.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))
from lindy_assistant.store import open_store  # noqa: E402


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(tempfile.gettempdir()),
        env=env,
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def _fake_png(tag: bytes) -> bytes:
    """Minimal fake PNG header + fixed-length payload for synthetic tests."""
    return b"\x89PNG\r\n\x1a\n" + tag.ljust(24, b"0")


def _status_map(data_root: Path) -> dict[str, tuple[str, int]]:
    conn = sqlite3.connect(data_root / "state.db")
    rows = conn.execute("SELECT title, status, revision FROM knowledge_items").fetchall()
    conn.close()
    return {r[0]: (r[1], r[2]) for r in rows}


def _md_text(data_root: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in (data_root / "knowledge").glob("L2-*.md"))


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_vis_ev_") as tmp:
        root = Path(tmp)
        d = root / "data"
        g = root / "graph"
        (g / "pages").mkdir(parents=True)
        (g / "assets").mkdir(parents=True)

        # Fictional images
        img1 = g / "assets" / "chart1.png"
        img2 = g / "assets" / "chart2.png"
        img_unlearned = g / "assets" / "unused.png"
        non_img = g / "assets" / "notes.txt"
        outside_img = root / "outside.png"
        img1.write_bytes(_fake_png(b"CHART_ONE_V1"))
        img2.write_bytes(_fake_png(b"CHART_TWO_V1"))
        img_unlearned.write_bytes(_fake_png(b"NEVER_TOUCH"))
        non_img.write_text("not an image", encoding="utf-8")
        outside_img.write_bytes(_fake_png(b"OUTSIDE"))

        # Pages (6 core + 1 catalog_only + 1 exclude)
        (g / "pages" / "P1.md").write_text(
            "- P1\n  id:: 11111111-1111-4111-8111-111111111111\n  - 排水图示\n  - ![c1](../assets/chart1.png)\n  - ![c2](../assets/chart2.png)\n",
            encoding="utf-8",
        )
        (g / "pages" / "P2.md").write_text(
            "- P2\n  id:: 22222222-2222-4222-8222-222222222222\n  - 纯文字规则\n",
            encoding="utf-8",
        )
        for nm in ("P3", "P4", "P5", "P6"):
            (g / "pages" / f"{nm}.md").write_text(f"- {nm}\n  - body {nm}\n", encoding="utf-8")
        (g / "pages" / "CatOnly.md").write_text("- CATALOG_ONLY\n", encoding="utf-8")
        (g / "pages" / "Excl.md").write_text("- EXCLUDED_SECRET\n", encoding="utf-8")

        rules = root / "rules.json"
        rules.write_text(
            json.dumps({
                "core_pages": ["P1", "P2", "P3", "P4", "P5", "P6"],
                "catalog_only_pages": ["CatOnly"],
                "exclude_pages": ["Excl"],
            }),
            encoding="utf-8",
        )
        _, add = run_cli("graph-add", "--path", str(g), "--name", "G", "--default", "--data-root", str(d), "--json")
        orig_gid = str((add.get("graph") or {}).get("graph_id", ""))
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(d), "--json")
        run_cli("scan", "--data-root", str(d), "--json")

        fp1 = str(run_cli("read", "--page", "P1", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))
        fp2 = str(run_cli("read", "--page", "P2", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))

        # --- PART 1: Persistent mass-missing protection ---
        bak = root / "bak"
        bak.mkdir()
        for nm in ("P2", "P3", "P4", "P5", "P6"):
            shutil.move(str(g / "pages" / f"{nm}.md"), str(bak / f"{nm}.md"))
        # Scan 1, 2, 3 while 5/6 STILL missing
        rc_m1, o_m1 = run_cli("scan", "--data-root", str(d), "--json")
        rc_m2, o_m2 = run_cli("scan", "--data-root", str(d), "--json")
        rc_m3, o_m3 = run_cli("scan", "--data-root", str(d), "--json")
        # Partial restore: restore 2 (3/6 = 50% still missing -> STILL partial!)
        for nm in ("P5", "P6"):
            shutil.move(str(bak / f"{nm}.md"), str(g / "pages" / f"{nm}.md"))
        rc_mp, o_mp = run_cli("scan", "--data-root", str(d), "--json")
        # Restore 1 more (2/6 = 33% missing -> exits mass_missing, emits page_missing)
        shutil.move(str(bak / "P4.md"), str(g / "pages" / "P4.md"))
        rc_m2left, o_m2left = run_cli("scan", "--data-root", str(d), "--json")
        # Restore remaining 2 -> healthy ok
        for nm in ("P2", "P3"):
            shutil.move(str(bak / f"{nm}.md"), str(g / "pages" / f"{nm}.md"))
        rc_mall, o_mall = run_cli("scan", "--data-root", str(d), "--json")
        checks["persistent_mass_missing_scans_1_2_3_partial_and_full_restore"] = (
            all(rc == 3 and o.get("status") == "partial" and o.get("missing_count") == 5
                and any("mass_missing_detected:5/6" in w for w in (o.get("warnings") or []))
                for rc, o in [(rc_m1, o_m1), (rc_m2, o_m2), (rc_m3, o_m3)])
            and rc_mp == 3
            and o_mp.get("missing_count") == 3
            and any("mass_missing_detected:3/6" in w for w in (o_mp.get("warnings") or []))
            and rc_m2left == 0
            and o_m2left.get("missing_count") == 2
            and not any("mass_missing_detected" in w for w in (o_m2left.get("warnings") or []))
            and rc_mall == 0
            and o_mall.get("status") == "ok"
            and o_mall.get("missing_count") == 0
        )

        # Gradual disappearance (1, 2, then 3 of 6 -> triggers on 3rd!)
        shutil.move(str(g / "pages" / "P4.md"), str(bak / "P4.md"))
        rc_g1, _ = run_cli("scan", "--data-root", str(d), "--json")
        shutil.move(str(g / "pages" / "P5.md"), str(bak / "P5.md"))
        rc_g2, _ = run_cli("scan", "--data-root", str(d), "--json")
        shutil.move(str(g / "pages" / "P6.md"), str(bak / "P6.md"))
        rc_g3, o_g3 = run_cli("scan", "--data-root", str(d), "--json")
        for nm in ("P4", "P5", "P6"):
            shutil.move(str(bak / f"{nm}.md"), str(g / "pages" / f"{nm}.md"))
        # Delete CatOnly too: must NOT count as body missing!
        cat_bak = bak / "CatOnly.md"
        shutil.move(str(g / "pages" / "CatOnly.md"), str(cat_bak))
        rc_cat, o_cat = run_cli("scan", "--data-root", str(d), "--json")
        shutil.move(str(cat_bak), str(g / "pages" / "CatOnly.md"))
        run_cli("scan", "--data-root", str(d), "--json")
        checks["gradual_mass_missing_and_catalog_only_excluded"] = (
            rc_g1 == 0 and rc_g2 == 0 and rc_g3 == 3
            and any("mass_missing_detected:3/6" in w for w in (o_g3.get("warnings") or []))
            and rc_cat == 0 and o_cat.get("missing_count") == 0
        )

        # --- PART 2: Learned image evidence tracking (18 scenarios) ---
        rc_h1, o_h1 = run_cli("image-hash", "--page", "P1", "--path", "../assets/chart1.png", "--data-root", str(d), "--json")
        rc_h2, o_h2 = run_cli("image-hash", "--page", "P1", "--path", "../assets/chart2.png", "--data-root", str(d), "--json")
        h1 = str(o_h1.get("content_hash", ""))
        h2 = str(o_h2.get("content_hash", ""))

        # 16. Reject unsafe/invalid image targets & missing/mismatched sha256
        rc_url, _ = run_cli("image-hash", "--page", "P1", "--path", "https://example.com/a.png", "--data-root", str(d), "--json")
        rc_abs, _ = run_cli("image-hash", "--page", "P1", "--path", str(img1), "--data-root", str(d), "--json")
        rc_esc, _ = run_cli("image-hash", "--page", "P1", "--path", "../../outside.png", "--data-root", str(d), "--json")
        rc_non, _ = run_cli("image-hash", "--page", "P1", "--path", "../assets/notes.txt", "--data-root", str(d), "--json")
        rc_unref, _ = run_cli("image-hash", "--page", "P1", "--path", "../assets/unused.png", "--data-root", str(d), "--json")
        sym_ok = False
        sym_path = g / "assets" / "sym_link.png"
        try:
            os.symlink(str(outside_img), str(sym_path))
            rc_sym, _ = run_cli("image-hash", "--page", "P1", "--path", "../assets/sym_link.png", "--data-root", str(d), "--json")
            sym_ok = (rc_sym == 2)
            sym_path.unlink()
        except OSError:
            sym_ok = True  # Windows without symlink privilege

        rc_nohash, o_nohash = run_cli(
            "ingest", "--topic", "T", "--title", "BadImg1", "--content", "x", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/chart1.png"}]),
            "--data-root", str(d), "--json",
        )
        rc_badhash, o_badhash = run_cli(
            "ingest", "--topic", "T", "--title", "BadImg2", "--content", "x", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/chart1.png", "sha256": "0" * 64}]),
            "--data-root", str(d), "--json",
        )
        checks["reject_unsafe_paths_non_image_unref_and_bad_hashes"] = (
            rc_h1 == 0 and rc_h2 == 0 and len(h1) == 64 and len(h2) == 64
            and rc_url == 2 and rc_abs == 2 and rc_esc == 2 and rc_non == 2 and rc_unref == 2 and sym_ok
            and rc_nohash == 2 and o_nohash.get("result") == "image_hash_required_from_read"
            and rc_badhash == 2 and "image_changed_since_read" in str(o_badhash.get("result"))
        )

        # 1, 2, 3, 4: Ingest pure text K_TEXT, multi-image K_MULTI (chart1+chart2), shared-image K_SHARE (chart1)
        _, i_txt = run_cli(
            "ingest", "--topic", "T", "--title", "K_TEXT", "--content", "纯文字规则。", "--kind", "experience",
            "--source-page", "P2", "--source-block-id", "22222222-2222-4222-8222-222222222222", "--source-fp", fp2,
            "--data-root", str(d), "--json",
        )
        _, i_multi = run_cli(
            "ingest", "--topic", "T", "--title", "K_MULTI", "--content", "双图判断。", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([
                {"path": "../assets/chart1.png", "sha256": h1},
                {"path": "../assets/chart2.png", "sha256": h2},
            ]),
            "--data-root", str(d), "--json",
        )
        kid_multi = str(i_multi.get("result", ""))
        _, i_share = run_cli(
            "ingest", "--topic", "T", "--title", "K_SHARE", "--content", "单图判断。", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/chart1.png", "sha256": h1}]),
            "--data-root", str(d), "--json",
        )
        kid_share = str(i_share.get("result", ""))

        # 18. Recall full & compact carry image evidence metadata honestly without claiming live_verified
        _, rec_full = run_cli("recall", "--topic", "T", "--include-candidates", "--data-root", str(d), "--json")
        _, rec_cmp = run_cli("recall", "--topic", "T", "--include-candidates", "--compact", "--data-root", str(d), "--json")
        multi_full = next((x for x in (rec_full.get("candidates") or []) if x["title"] == "K_MULTI"), {})
        text_full = next((x for x in (rec_full.get("items") or []) if x["title"] == "K_TEXT"), {})
        multi_cmp = next((x for x in (rec_cmp.get("candidates") or []) if x["t"] == "K_MULTI"), {})
        checks["ingest_recall_full_compact_and_pure_text_unaffected"] = (
            i_txt.get("ok") is True and bool(kid_multi) and bool(kid_share)
            and len(multi_full.get("image_evidence") or []) == 2
            and multi_full.get("image_evidence_verification") == "last_verified_metadata"
            and "image_evidence" not in text_full
            and len(multi_cmp.get("img") or []) == 2
        )

        # 17. Normal scan does NOT hash unchanged tracked or unlearned images (tracked_files==2, hashed_files==0)
        _, sc_idle = run_cli("scan", "--data-root", str(d), "--json")
        checks["normal_scan_zero_unnecessary_hashing"] = (
            (sc_idle.get("image_check") or {}).get("tracked_files") == 2
            and (sc_idle.get("image_check") or {}).get("hashed_files") == 0
        )

        # 5. mtime changed, content identical -> dedup hash once, NO stale, NO revision bump!
        fut = time.time() + 120
        os.utime(img1, (fut, fut))
        _, sc_mt = run_cli("scan", "--data-root", str(d), "--json")
        st_mt = _status_map(d)
        checks["image_mtime_only_no_stale_no_rev_bump_deduped"] = (
            (sc_mt.get("image_check") or {}).get("hashed_files") == 1
            and (sc_mt.get("image_check") or {}).get("mtime_only_files") == 1
            and st_mt["K_MULTI"] == ("candidate", 1)
            and st_mt["K_SHARE"] == ("candidate", 1)
        )

        # 7. Same size + exact same st_mtime_ns stealth swap on chart2 -> normal skips, --recheck-images catches!
        st2 = img2.stat()
        img2.write_bytes(_fake_png(b"CHART_TWO_V2"))
        os.utime(img2, ns=(st2.st_atime_ns, st2.st_mtime_ns))
        _, sc_st_norm = run_cli("scan", "--data-root", str(d), "--json")
        _, sc_st_rechk = run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        st_sw = _status_map(d)
        checks["stealth_image_swap_caught_by_recheck_images"] = (
            (sc_st_norm.get("image_check") or {}).get("hashed_files") == 0
            and _status_map(d)["K_MULTI"][0] in ("candidate", "stale")
            and (sc_st_rechk.get("image_check") or {}).get("changed_files") == 1
            and st_sw["K_MULTI"] == ("stale", 1)
            and st_sw["K_SHARE"] == ("candidate", 1)  # unaffected!
            and st_sw["K_TEXT"] == ("active", 1)      # unaffected!
        )
        # Restore chart2 back to V1 and recheck -> K_MULTI recovers to candidate!
        img2.write_bytes(_fake_png(b"CHART_TWO_V1"))
        run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        checks["image_restored_original_recovers_candidate"] = (_status_map(d)["K_MULTI"] == ("candidate", 1))

        # 8 & 9 & 11. Delete chart1 -> both K_MULTI & K_SHARE pause; restore different -> stays stale; restore V1 -> recovers!
        img1_bak = root / "chart1_bak.png"
        shutil.move(str(img1), str(img1_bak))
        run_cli("scan", "--data-root", str(d), "--json")
        st_del = _status_map(d)
        img1.write_bytes(_fake_png(b"CHART_ONE_DIFFERENT"))
        run_cli("scan", "--data-root", str(d), "--json")
        st_diff = _status_map(d)
        shutil.move(str(img1_bak), str(img1))
        run_cli("scan", "--data-root", str(d), "--json")
        st_back = _status_map(d)
        checks["image_delete_diff_restore_and_exact_recovery"] = (
            st_del["K_MULTI"][0] == "stale" and st_del["K_SHARE"][0] == "stale"
            and st_diff["K_MULTI"][0] == "stale" and st_diff["K_SHARE"][0] == "stale"
            and st_back["K_MULTI"] == ("candidate", 1) and st_back["K_SHARE"] == ("candidate", 1)
        )

        # 14. Knowledge revision preserves omitted image evidence; explicit [] clears; missing expected_rev rejected!
        rc_norev, _ = run_cli(
            "ingest", "--topic", "T", "--title", "K_SHARE", "--content", "修订无版本号", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--revise-id", kid_share, "--data-root", str(d), "--json",
        )
        rc_keep, _ = run_cli(
            "ingest", "--topic", "T", "--title", "K_SHARE", "--content", "修订保留图片", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--revise-id", kid_share, "--expected-rev", "1", "--data-root", str(d), "--json",
        )
        _, rec_kept = run_cli("recall", "--include-candidates", "--id", kid_share, "--data-root", str(d), "--json")
        kept_imgs = (rec_kept.get("candidates") or [{}])[0].get("image_evidence") or []
        rc_clr, _ = run_cli(
            "ingest", "--topic", "T", "--title", "K_SHARE", "--content", "修订清空图片", "--kind", "candidate",
            "--source-page", "P1", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp1,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", "[]",
            "--revise-id", kid_share, "--expected-rev", "2", "--data-root", str(d), "--json",
        )
        _, rec_clrd = run_cli("recall", "--include-candidates", "--id", kid_share, "--data-root", str(d), "--json")
        checks["revision_preserves_or_clears_image_evidence"] = (
            rc_norev == 2 and rc_keep == 0 and len(kept_imgs) == 1
            and rc_clr == 0 and "image_evidence" not in (rec_clrd.get("candidates") or [{}])[0]
        )

        # 15. Backup export has NO raw PNG inside ZIP; restore + relocate preserves relative image evidence!
        z_p = root / "vis_bkp.zip"
        run_cli("backup-export", "--out", str(z_p), "--data-root", str(d), "--json")
        with zipfile.ZipFile(z_p, "r") as zf:
            has_png = any(n.lower().endswith(".png") for n in zf.namelist())
        d_new = root / "data_new"
        run_cli("backup-restore", "--archive", str(z_p), "--target-data-root", str(d_new), "--json")
        g_moved = root / "graph_moved"
        shutil.move(str(g), str(g_moved))
        run_cli("graph-relocate", "--name", "G", "--path", str(g_moved), "--data-root", str(d_new), "--json")
        _, rec_migr = run_cli("recall", "--include-candidates", "--id", kid_multi, "--data-root", str(d_new), "--json")
        migr_imgs = (rec_migr.get("candidates") or [{}])[0].get("image_evidence") or []
        checks["backup_excludes_raw_images_and_relocate_preserves_refs"] = (
            not has_png
            and len(migr_imgs) == 2
            and all(im["relative_path"].startswith("assets/") for im in migr_imgs)
        )

        # 10 & 12. Revoke P1 -> K_MULTI isolated; relax rule -> NEVER resurrects!
        rules_no_p1 = root / "rules_no_p1.json"
        rules_no_p1.write_text(json.dumps({"core_pages": ["P2", "P3", "P4", "P5", "P6"], "exclude_pages": ["P1", "Excl"]}), encoding="utf-8")
        run_cli("rules-set", "--rules", str(rules_no_p1), "--data-root", str(d_new), "--json")
        st_iso = _status_map(d_new)
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(d_new), "--json")
        run_cli("scan", "--recheck-images", "--data-root", str(d_new), "--json")
        checks["revoked_image_page_stays_permanently_isolated"] = (
            st_iso["K_MULTI"][0] == "isolated" and _status_map(d_new)["K_MULTI"][0] == "isolated"
        )

        # read_failed derived Markdown sync check on P2
        p2_path = g_moved / "pages" / "P2.md"
        p2_bak = p2_path.read_bytes()
        p2_path.write_bytes(b"\xff\xfe\x00bad")
        run_cli("scan", "--data-root", str(d_new), "--json")
        md_rf = _md_text(d_new)
        checks["read_failed_derived_markdown_warns_immediately"] = (
            "read_failed" in md_rf and "暂不可核验" in md_rf
        )
        p2_path.write_bytes(p2_bak)

        # 19. Legacy v8 -> v9 migration creates .bak-v8 and preserves rows
        v8_db = root / "legacy_v8.db"
        c8 = sqlite3.connect(v8_db)
        c8.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c8.execute("INSERT INTO meta VALUES ('schema_version', '8')")
        c8.execute("CREATE TABLE knowledge_items (knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]', exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'unknown', updated_by TEXT NOT NULL DEFAULT 'unknown', updated_at TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, supersedes_id TEXT NOT NULL DEFAULT '', evidence_scope TEXT NOT NULL DEFAULT 'full', unverified_notes_json TEXT NOT NULL DEFAULT '[]')")
        c8.execute("INSERT INTO knowledge_items VALUES ('k8','g1','T','V8','Body','experience','active','[]','[]','2026-01-01','a','a','2026-01-01',1,'','full','[]')")
        c8.commit(); c8.close()
        c9 = open_store(v8_db)
        ver9 = int(c9.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0])
        has_tbl = c9.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_evidence'").fetchone() is not None
        kept_k8 = c9.execute("SELECT title FROM knowledge_items WHERE knowledge_id='k8'").fetchone()
        c9.close()
        checks["v8_to_v9_migration_backup_and_preserve"] = (
            ver9 >= 9 and has_tbl and kept_k8 == ("V8",) and v8_db.with_suffix(".db.bak-v8").exists()
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
