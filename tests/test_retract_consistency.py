"""Comprehensive regression tests for withdrawn consistency (v0.3.19, schema v9)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))
from lindy_assistant.knowledge import render_l2_markdown  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    out = json.loads(p.stdout) if p.stdout.strip() else {"stderr": p.stderr}
    return p.returncode, out


def _all_md_text(kdir: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(kdir.glob("L2-*.md")))


def run_retract_consistency_tests() -> None:
    checks: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="lindy-retcon-") as td:
        root = Path(td)
        gdir = root / "graph"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "assets").mkdir(parents=True)
        img_file = gdir / "assets" / "chart_secret_99.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"IMGDATA_V1_UNIQUE_1234")
        note_a = gdir / "pages" / "NoteA.md"
        note_a.write_text("- 笔记正文内容A\n![fig](../assets/chart_secret_99.png)\n", encoding="utf-8")
        note_b = gdir / "pages" / "NoteB.md"
        note_b.write_text("- 笔记正文内容B\n", encoding="utf-8")
        rules_base = root / "rules_base.json"
        rules_base.write_text(json.dumps({"core_pages": ["NoteA", "NoteB"]}, ensure_ascii=False), encoding="utf-8")
        rules_excl = root / "rules_excl.json"
        rules_excl.write_text(json.dumps({"core_pages": ["NoteB"], "exclude_pages": ["NoteA"]}, ensure_ascii=False), encoding="utf-8")

        data = root / "data"
        kdir = data / "knowledge"
        _, ga = run_cli("graph-add", "--path", str(gdir), "--name", "demo", "--default", "--data-root", str(data))
        gid = str(ga["graph"]["graph_id"])
        run_cli("rules-set", "--rules", str(rules_base), "--data-root", str(data))
        run_cli("scan", "--data-root", str(data))
        _, ra = run_cli("read", "--page", "NoteA", "--no-expand", "--data-root", str(data))
        _, rb = run_cli("read", "--page", "NoteB", "--no-expand", "--data-root", str(data))
        _, ih = run_cli("image-hash", "--page", "NoteA", "--path", "../assets/chart_secret_99.png", "--data-root", str(data))
        fp_a, fp_b, img_hash = str(ra["primary_fingerprint"]), str(rb["primary_fingerprint"]), str(ih["content_hash"])

        # 1. Mixed topic: normal dialogue + withdrawn-only secrets
        _, o_keep = run_cli(
            "ingest", "--topic", "混合主题", "--title", "保留正常标题", "--content", "正常保留正文KEEP_OK",
            "--kind", "candidate", "--dialogue-source", "--data-root", str(data),
        )
        _, o_wd_dlg = run_cli(
            "ingest", "--topic", "混合主题", "--title", "撤回对话标题WD_TITLE",
            "--content", "撤回对话正文WD_BODY", "--kind", "candidate", "--dialogue-source",
            "--dialogue-context", "撤回上下文WD_CTX",
            "--conditions", "撤回条件WD_COND", "--exceptions", "撤回例外WD_EXC",
            "--data-root", str(data),
        )
        wd_dlg_id = str(o_wd_dlg["result"])

        # 2. Only-withdrawn topic (formal user_principle)
        _, o_wd_formal = run_cli(
            "ingest", "--topic", "纯撤回正式", "--title", "正式撤回标题WD_FORMAL",
            "--content", "正式撤回正文WD_FORMAL_BODY", "--kind", "user_principle",
            "--dialogue-source", "--dialogue-basis", "user_approved", "--user-approved",
            "--data-root", str(data),
        )
        wd_formal_id = str(o_wd_formal["result"])

        # 3. Manual correction retract
        _, o_wd_corr = run_cli(
            "correct", "--topic", "纯撤回纠正", "--title", "纠正撤回标题WD_CORR",
            "--content", "纠正撤回正文WD_CORR_BODY", "--dialogue-source",
            "--data-root", str(data),
        )
        wd_corr_id = str(o_wd_corr["knowledge_id"])

        # 4. Note-source + image-evidence retract
        img_ev = json.dumps([{"path": "../assets/chart_secret_99.png", "sha256": img_hash, "source_page": "NoteA"}], ensure_ascii=False)
        _, o_wd_img = run_cli(
            "ingest", "--topic", "图文撤回主题", "--title", "图文撤回标题WD_IMG",
            "--content", "图文撤回正文WD_IMG_BODY", "--kind", "candidate",
            "--source-page", "NoteA", "--source-fp", fp_a, "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", img_ev, "--data-root", str(data),
        )
        wd_img_id = str(o_wd_img["result"])

        # Execute retracts with sensitive reasons
        assert run_cli("retract", "--id", wd_dlg_id, "--expected-rev", "1", "--reason", "敏感理由WD_REASON1", "--data-root", str(data))[0] == 0
        assert run_cli("retract", "--id", wd_formal_id, "--expected-rev", "1", "--reason", "敏感理由WD_REASON2", "--data-root", str(data))[0] == 0
        assert run_cli("retract", "--id", wd_corr_id, "--expected-rev", "1", "--reason", "敏感理由WD_REASON3", "--data-root", str(data))[0] == 0
        assert run_cli("retract", "--id", wd_img_id, "--expected-rev", "1", "--reason", "敏感理由WD_REASON4", "--data-root", str(data))[0] == 0

        # Verify ZERO leaks across ALL L2-*.md files while normal item stays intact
        md_all = _all_md_text(kdir)
        leaked_tokens = [
            "WD_TITLE", "WD_BODY", "WD_CTX", "WD_COND", "WD_EXC", "WD_REASON",
            "WD_FORMAL", "WD_CORR", "WD_IMG", "chart_secret_99.png", img_hash[:12],
        ]
        checks["markdown_zero_leak_all_types_and_normal_kept"] = (
            "KEEP_OK" in md_all
            and "已撤回条目数：1" in md_all
            and all(tok not in md_all for tok in leaked_tokens)
        )

        # Explicit re-render must stay completely redacted
        conn = open_store(data / "state.db")
        for tp in ("混合主题", "纯撤回正式", "纯撤回纠正", "图文撤回主题"):
            render_l2_markdown(conn, kdir, gid, tp)
        conn.close()
        md_rerender = _all_md_text(kdir)
        checks["explicit_rerender_stays_redacted"] = (
            "KEEP_OK" in md_rerender and all(tok not in md_rerender for tok in leaked_tokens)
        )

        # P1 #2: Ordinary ingest/correct revision MUST refuse withdrawn without touching DB or rev
        rc_rev_dlg, o_rev_dlg = run_cli(
            "ingest", "--topic", "混合主题", "--title", "撤回对话标题WD_TITLE", "--content", "试图复活",
            "--kind", "candidate", "--dialogue-source", "--revise-id", wd_dlg_id, "--expected-rev", "2",
            "--data-root", str(data),
        )
        rc_rev_f, o_rev_f = run_cli(
            "ingest", "--topic", "纯撤回正式", "--title", "正式撤回标题WD_FORMAL", "--content", "试图复活",
            "--kind", "user_principle", "--dialogue-source", "--user-approved",
            "--revise-id", wd_formal_id, "--expected-rev", "2", "--data-root", str(data),
        )
        rc_rev_c, o_rev_c = run_cli(
            "correct", "--topic", "纯撤回纠正", "--title", "纠正撤回标题WD_CORR", "--content", "试图复活",
            "--dialogue-source", "--revise-id", wd_corr_id, "--expected-rev", "2",
            "--data-root", str(data),
        )
        _, o_after_rev = run_cli("recall", "--include-candidates", "--data-root", str(data))
        c_chk = sqlite3.connect(data / "state.db")
        st_rows = c_chk.execute(
            "SELECT knowledge_id, status, revision FROM knowledge_items WHERE knowledge_id IN (?,?,?,?)",
            (wd_dlg_id, wd_formal_id, wd_corr_id, wd_img_id),
        ).fetchall()
        c_chk.close()
        checks["revise_refused_with_no_mutation"] = (
            rc_rev_dlg == 2 and o_rev_dlg.get("result") == "revise_target_withdrawn"
            and rc_rev_f == 2 and o_rev_f.get("result") == "revise_target_withdrawn"
            and rc_rev_c == 2 and o_rev_c.get("result") == "revise_target_withdrawn"
            and all(st == "withdrawn" and rev == 2 for _, st, rev in st_rows)
            and len(o_after_rev.get("candidates") or []) == 1  # only o_keep
        )

        # Boundary #12: Exact re-ingest of withdrawn item must NOT auto-recreate
        rc_re, o_re = run_cli(
            "ingest", "--topic", "混合主题", "--title", "撤回对话标题WD_TITLE",
            "--content", "撤回对话正文WD_BODY", "--kind", "candidate", "--dialogue-source",
            "--data-root", str(data),
        )
        checks["exact_reingest_of_withdrawn_blocked"] = (
            rc_re == 2 and str(o_re.get("result", "")).startswith("previously_withdrawn_do_not_auto_recreate:")
        )

        # Source edit / missing / restore + image replace / delete / restore + rules exclude / relax
        orig_note = note_a.read_bytes()
        orig_img = img_file.read_bytes()
        note_a.write_text("- 笔记修改\n![fig](../assets/chart_secret_99.png)\n", encoding="utf-8")
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"REPLACED_IMAGE_5678")
        run_cli("scan", "--recheck-images", "--data-root", str(data))
        note_a.unlink()
        img_file.unlink()
        run_cli("scan", "--recheck-images", "--data-root", str(data))
        note_a.write_bytes(orig_note)
        img_file.write_bytes(orig_img)
        run_cli("scan", "--recheck-images", "--data-root", str(data))
        run_cli("rules-set", "--rules", str(rules_excl), "--data-root", str(data))
        run_cli("rules-set", "--rules", str(rules_base), "--data-root", str(data))
        run_cli("scan", "--recheck-images", "--data-root", str(data))
        c_chk2 = sqlite3.connect(data / "state.db")
        st_after_churn = c_chk2.execute(
            "SELECT status FROM knowledge_items WHERE knowledge_id = ?", (wd_img_id,)
        ).fetchone()
        c_chk2.close()
        checks["source_image_rules_churn_never_resurrects_withdrawn"] = (
            st_after_churn == ("withdrawn",)
            and all(tok not in _all_md_text(kdir) for tok in leaked_tokens)
        )

        # Backup export -> verify -> restore -> relocate stays withdrawn & redacted in restored Markdown
        bkp = root / "bkp.zip"
        rst = root / "restored"
        assert run_cli("backup-export", "--out", str(bkp), "--data-root", str(data))[0] == 0
        assert run_cli("backup-verify", "--archive", str(bkp))[0] == 0
        assert run_cli("backup-restore", "--archive", str(bkp), "--target-data-root", str(rst))[0] == 0
        assert run_cli("graph-relocate", "--name", "demo", "--path", str(gdir), "--data-root", str(rst))[0] == 0
        _, o_rst_rec = run_cli("recall", "--include-candidates", "--data-root", str(rst))
        rst_md = _all_md_text(rst / "knowledge")
        c_rst = sqlite3.connect(rst / "state.db")
        rst_wd = c_rst.execute(
            "SELECT status FROM knowledge_items WHERE knowledge_id IN (?,?,?,?)",
            (wd_dlg_id, wd_formal_id, wd_corr_id, wd_img_id),
        ).fetchall()
        c_rst.close()
        checks["backup_restore_keeps_withdrawn_redacted"] = (
            len(rst_wd) == 4 and all(r == ("withdrawn",) for r in rst_wd)
            and len(o_rst_rec.get("candidates") or []) == 1
            and "KEEP_OK" in rst_md
            and all(tok not in rst_md for tok in leaked_tokens)
        )

        # Sanity: untouched NoteB item remains normal
        _, o_nb = run_cli(
            "ingest", "--topic", "NoteB主题", "--title", "正常B", "--content", "正常B正文",
            "--kind", "candidate", "--source-page", "NoteB", "--source-fp", fp_b, "--data-root", str(data),
        )
        checks["normal_note_flow_unaffected"] = (bool(o_nb.get("ok")) is True and bool(o_keep.get("ok")) is True)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_retract_consistency_tests()
