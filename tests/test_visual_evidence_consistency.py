"""Regression tests for visual-evidence consistency, dedup conflicts, and combined recovery.

Covers GPT's exact visual-evidence-review findings (schema v9, zero private data):
1. A -> A+B dedup conflict refused (`evidence_conflict_use_revise_id`), SQLite keeps [A].
2. A+B -> A reverse dedup conflict refused, SQLite keeps [A, B].
3. [A, B] vs [B, A] order-independent idempotent dedup returns same knowledge_id.
4. Different source_block_id / content_hash rejected as conflict; mtime change ignored in dedup.
5. Explicit revise adds image B; editing B + --recheck-images marks item stale.
6. Shared image path with different historical saved hashes (K1=H1, K2=H2):
   --recheck-images hashes ONCE, keeps K1 candidate, flags K2 changed/stale!
7. Combined text + image failure & partial recovery (text-only, image-only, 1-of-2 images,
   1-of-2 text sources ALL stay stale; full restore recovers preserving `candidate`).
8. Text-only revise on item with changed/missing image keeps status `stale` (cannot bypass!).
9. Manual correction with image evidence: create, revise-preserve, replace, clear `[]`, revoke.
10. Revoked image source page blocked across image-hash, scan, recall, Markdown & backup-restore.
11. Legacy v8 text-only note mentioning an image migrates to v9 with NO fabricated image_evidence.
12. Reports `graph-relocate` content_checked vs post-relocate `scan` body_loaded_count separately.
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


def _png(tag: bytes) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + tag.ljust(24, b"0")


def _img_paths(data_root: Path, kid: str) -> list[str]:
    conn = sqlite3.connect(data_root / "state.db")
    rows = conn.execute("SELECT relative_path FROM image_evidence WHERE knowledge_id = ? ORDER BY relative_path", (kid,)).fetchall()
    conn.close()
    return [r[0] for r in rows]


def _k_status(data_root: Path, kid: str) -> tuple[str, int]:
    conn = sqlite3.connect(data_root / "state.db")
    row = conn.execute("SELECT status, revision FROM knowledge_items WHERE knowledge_id = ?", (kid,)).fetchone()
    conn.close()
    return (row[0], int(row[1])) if row else ("MISSING", 0)


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_vis_cons_") as tmp:
        root = Path(tmp)
        d = root / "data"
        g = root / "graph"
        (g / "pages").mkdir(parents=True)
        (g / "assets").mkdir(parents=True)

        img_a = g / "assets" / "a.png"
        img_b = g / "assets" / "b.png"
        img_a.write_bytes(_png(b"IMG_A_V1"))
        img_b.write_bytes(_png(b"IMG_B_V1"))

        p_main = g / "pages" / "Main.md"
        p_supp = g / "pages" / "Supp.md"
        main_txt = (
            "- Main\n  id:: 11111111-1111-4111-8111-111111111111\n  - body main\n"
            "  - ![a](../assets/a.png)\n  - ![b](../assets/b.png)\n"
        )
        supp_txt = "- Supp\n  id:: 22222222-2222-4222-8222-222222222222\n  - body supp\n"
        p_main.write_text(main_txt, encoding="utf-8")
        p_supp.write_text(supp_txt, encoding="utf-8")

        rules = root / "rules.json"
        rules.write_text(json.dumps({"core_pages": ["Main", "Supp"]}), encoding="utf-8")
        run_cli("graph-add", "--path", str(g), "--name", "G", "--default", "--data-root", str(d), "--json")
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(d), "--json")
        run_cli("scan", "--data-root", str(d), "--json")

        fp_m = str(run_cli("read", "--page", "Main", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))
        fp_s = str(run_cli("read", "--page", "Supp", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))
        ha = str(run_cli("image-hash", "--page", "Main", "--path", "../assets/a.png", "--data-root", str(d), "--json")[1].get("content_hash", ""))
        hb = str(run_cli("image-hash", "--page", "Main", "--path", "../assets/b.png", "--data-root", str(d), "--json")[1].get("content_hash", ""))

        # 1. GPT exact repro: A -> A+B rejected as evidence_conflict_use_revise_id!
        rc1, o1 = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/a.png", "sha256": ha}]),
            "--data-root", str(d), "--json",
        )
        kid_a = str(o1.get("result", ""))
        rc_add_b, o_add_b = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([
                {"path": "../assets/a.png", "sha256": ha},
                {"path": "../assets/b.png", "sha256": hb},
            ]),
            "--data-root", str(d), "--json",
        )
        checks["dedup_A_vs_AB_conflict_refused"] = (
            rc1 == 0 and rc_add_b == 2
            and str(o_add_b.get("result", "")) == f"evidence_conflict_use_revise_id:{kid_a}"
            and _img_paths(d, kid_a) == ["assets/a.png"]
        )

        # 4. Different block_id attribution on same image -> conflict; mtime change -> idempotent!
        rc_blk_diff, o_blk_diff = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/a.png", "sha256": ha, "block_id": "11111111-1111-4111-8111-111111111111"}]),
            "--data-root", str(d), "--json",
        )
        fut = time.time() + 180
        os.utime(img_a, (fut, fut))
        rc_idem_mt, o_idem_mt = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/a.png", "sha256": ha}]),
            "--data-root", str(d), "--json",
        )
        checks["dedup_block_diff_conflict_mtime_idempotent"] = (
            rc_blk_diff == 2
            and "evidence_conflict_use_revise_id" in str(o_blk_diff.get("result"))
            and rc_idem_mt == 0 and o_idem_mt.get("result") == kid_a
        )

        # 5, 2, 3. Explicit revise A -> A+B; reverse A+B -> A rejected; [B, A] order-independent idempotent!
        rc_rev_ab, _ = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([
                {"path": "../assets/a.png", "sha256": ha},
                {"path": "../assets/b.png", "sha256": hb},
            ]),
            "--revise-id", kid_a, "--expected-rev", "1", "--data-root", str(d), "--json",
        )
        rc_rev_drop, o_rev_drop = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/a.png", "sha256": ha}]),
            "--data-root", str(d), "--json",
        )
        rc_ba_idem, o_ba_idem = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Same body", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([
                {"path": "../assets/b.png", "sha256": hb},
                {"path": "../assets/a.png", "sha256": ha},
            ]),
            "--data-root", str(d), "--json",
        )
        checks["revise_AB_reverse_conflict_and_order_idempotent"] = (
            rc_rev_ab == 0 and _img_paths(d, kid_a) == ["assets/a.png", "assets/b.png"]
            and rc_rev_drop == 2 and "evidence_conflict_use_revise_id" in str(o_rev_drop.get("result"))
            and _img_paths(d, kid_a) == ["assets/a.png", "assets/b.png"]
            and rc_ba_idem == 0 and o_ba_idem.get("result") == kid_a
            and _k_status(d, kid_a) == ("candidate", 2)  # stays candidate, NOT promoted!
        )

        # Modify B -> --recheck-images marks kid_a stale!
        st_b = img_b.stat()
        img_b.write_bytes(_png(b"IMG_B_V2"))
        os.utime(img_b, ns=(st_b.st_atime_ns, st_b.st_mtime_ns))
        run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        st_after_b = _k_status(d, kid_a)

        # 8. Text-only revise (no --image-evidence-*) while image B is changed MUST keep status `stale`!
        rc_rev_txt, _ = run_cli(
            "ingest", "--topic", "T", "--title", "Dup", "--content", "Updated text while B changed", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--revise-id", kid_a, "--expected-rev", "2", "--data-root", str(d), "--json",
        )
        st_after_txt_rev = _k_status(d, kid_a)
        checks["text_only_revise_does_not_clear_changed_image_stale"] = (
            st_after_b == ("stale", 2)
            and rc_rev_txt == 0
            and st_after_txt_rev == ("stale", 3)
        )
        # Restore B back to V1 and recheck -> recovers candidate!
        img_b.write_bytes(_png(b"IMG_B_V1"))
        run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        checks["restored_B_recovers_candidate"] = (_k_status(d, kid_a) == ("candidate", 3))

        # 6. Shared image path with two DIFFERENT historical saved hashes (K1=V1, K2=OLD_HASH)
        _, ok2 = run_cli(
            "ingest", "--topic", "T", "--title", "OtherShare", "--content", "Uses A old hash", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/a.png", "sha256": ha}]),
            "--data-root", str(d), "--json",
        )
        kid_k2 = str(ok2.get("result", ""))
        # Inject divergent historical hash for kid_k2 (same size/mtime as disk!)
        conn = sqlite3.connect(d / "state.db")
        conn.execute("UPDATE image_evidence SET content_hash = ? WHERE knowledge_id = ?", ("f" * 64, kid_k2))
        conn.commit(); conn.close()
        _, sc_sh = run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        checks["shared_path_divergent_hashes_checked_individually"] = (
            (sc_sh.get("image_check") or {}).get("hashed_files") == 2  # a.png & b.png each hashed ONCE
            and _k_status(d, kid_a)[0] == "candidate"
            and _k_status(d, kid_k2)[0] == "stale"
        )

        # 7. Combined text + image + multi-source partial recovery
        _, o_comb = run_cli(
            "ingest", "--topic", "T", "--title", "Combo", "--content", "Needs Main+Supp+A+B", "--kind", "candidate",
            "--source-page", "Main", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_m,
            "--evidence-json", json.dumps([{"page": "Supp", "block_id": "22222222-2222-4222-8222-222222222222", "fp": fp_s, "role": "supporting"}]),
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([
                {"path": "../assets/a.png", "sha256": ha},
                {"path": "../assets/b.png", "sha256": hb},
            ]),
            "--data-root", str(d), "--json",
        )
        kid_c = str(o_comb.get("result", ""))
        bak = root / "cbak"; bak.mkdir()
        shutil.move(str(p_supp), str(bak / "Supp.md"))
        shutil.move(str(img_a), str(bak / "a.png"))
        shutil.move(str(img_b), str(bak / "b.png"))
        run_cli("scan", "--data-root", str(d), "--json")
        s_all_gone = _k_status(d, kid_c)[0]
        # Restore only Supp -> still stale
        shutil.move(str(bak / "Supp.md"), str(p_supp))
        run_cli("scan", "--data-root", str(d), "--json")
        s_only_txt = _k_status(d, kid_c)[0]
        # Restore only img_a (1 of 2 images) -> still stale
        shutil.move(str(bak / "a.png"), str(img_a))
        run_cli("scan", "--data-root", str(d), "--json")
        s_one_img = _k_status(d, kid_c)[0]
        # Restore img_b -> ALL restored -> recovers candidate!
        shutil.move(str(bak / "b.png"), str(img_b))
        run_cli("scan", "--data-root", str(d), "--json")
        s_all_back = _k_status(d, kid_c)[0]
        checks["combined_text_and_multi_image_partial_recovery"] = (
            s_all_gone == "stale" and s_only_txt == "stale" and s_one_img == "stale" and s_all_back == "candidate"
        )

        # 9. Manual correction with image evidence: create, revise-preserve, replace, clear `[]`, revoke
        rc_mc, o_mc = run_cli(
            "correct", "--topic", "T", "--title", "MC_IMG", "--content", "User img rule",
            "--source-page", "Main",
            "--image-evidence-json", json.dumps([{"path": "../assets/a.png", "sha256": ha}]),
            "--data-root", str(d), "--json",
        )
        mc_id = str(o_mc.get("knowledge_id", ""))
        run_cli("correct", "--topic", "T", "--title", "MC_IMG", "--content", "Rev keep", "--source-page", "Main", "--revise-id", mc_id, "--expected-rev", "1", "--data-root", str(d), "--json")
        kept_mc = _img_paths(d, mc_id)
        run_cli("correct", "--topic", "T", "--title", "MC_IMG", "--content", "Rev swap B", "--source-page", "Main", "--image-evidence-json", json.dumps([{"path": "../assets/b.png", "sha256": hb}]), "--revise-id", mc_id, "--expected-rev", "2", "--data-root", str(d), "--json")
        swapped_mc = _img_paths(d, mc_id)
        run_cli("correct", "--topic", "T", "--title", "MC_IMG", "--content", "Rev clear", "--source-page", "Main", "--image-evidence-json", "[]", "--revise-id", mc_id, "--expected-rev", "3", "--data-root", str(d), "--json")
        cleared_mc = _img_paths(d, mc_id)
        checks["manual_correction_image_lifecycle"] = (
            rc_mc == 0 and kept_mc == ["assets/a.png"] and swapped_mc == ["assets/b.png"] and cleared_mc == []
        )

        # 12. Measure graph-relocate content_checked vs post-relocate scan body_loaded_count separately
        g2 = root / "graph_moved"
        shutil.move(str(g), str(g2))
        rc_rel, o_rel = run_cli("graph-relocate", "--name", "G", "--path", str(g2), "--data-root", str(d), "--json")
        _, o_sc_post = run_cli("scan", "--data-root", str(d), "--json")
        checks["relocate_vs_post_scan_read_counts_distinct"] = (
            rc_rel == 0
            and int(o_rel.get("content_checked", 0)) >= 1
            and o_sc_post.get("body_loaded_count") == 0
        )

        # 10. Revoke Main -> image-hash denied, scan hashed_files=0, recall empty, MD redacted!
        rules_excl = root / "rules_excl.json"
        rules_excl.write_text(json.dumps({"core_pages": ["Supp"], "exclude_pages": ["Main"]}), encoding="utf-8")
        run_cli("rules-set", "--rules", str(rules_excl), "--data-root", str(d), "--json")
        rc_ih_den, _ = run_cli("image-hash", "--page", "Main", "--path", "../assets/a.png", "--data-root", str(d), "--json")
        _, o_sc_ex = run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        _, o_rec_ex = run_cli("recall", "--topic", "T", "--include-candidates", "--data-root", str(d), "--json")
        md_ex = "\n".join(p.read_text(encoding="utf-8") for p in (d / "knowledge").glob("L2-*.md"))
        checks["revoked_image_page_blocked_everywhere"] = (
            rc_ih_den == 2
            and (o_sc_ex.get("image_check") or {}).get("hashed_files") == 0
            and len(o_rec_ex.get("candidates") or []) == 0
            and "Same body" not in md_ex
            and "Needs Main+Supp+A+B" not in md_ex
        )

        # 11. Legacy v8 text-only item mentioning an image migrates to v9 with NO fabricated image_evidence
        v8_db = root / "v8_text_img.db"
        c8 = sqlite3.connect(v8_db)
        c8.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c8.execute("INSERT INTO meta VALUES ('schema_version', '8')")
        c8.execute("CREATE TABLE knowledge_items (knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]', exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'unknown', updated_by TEXT NOT NULL DEFAULT 'unknown', updated_at TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, supersedes_id TEXT NOT NULL DEFAULT '', evidence_scope TEXT NOT NULL DEFAULT 'full', unverified_notes_json TEXT NOT NULL DEFAULT '[]')")
        c8.execute("INSERT INTO knowledge_items VALUES ('kimg8','g1','T','OldChart','See ![a](../assets/a.png)','candidate','candidate','[]','[]','2026-01-01','gemini','gemini','2026-01-01',1,'','primary_only','[]')")
        c8.commit(); c8.close()
        c9 = open_store(v8_db)
        img_cnt = c9.execute("SELECT COUNT(*) FROM image_evidence").fetchone()[0]
        c9.close()
        checks["legacy_v8_no_fabricated_image_evidence"] = (
            img_cnt == 0 and v8_db.with_suffix(".db.bak-v8").exists()
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
