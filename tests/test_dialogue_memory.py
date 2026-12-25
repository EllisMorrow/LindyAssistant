"""Synthetic tests for native dialogue memory (--dialogue-source) and non-destructive retract (v0.3.18)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    out = json.loads(p.stdout) if p.stdout.strip() else {"stderr": p.stderr}
    return p.returncode, out


def run_dialogue_memory_tests() -> None:
    checks: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="lindy-dlg-") as td:
        root = Path(td)
        gdir = root / "graph"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "pages" / "参考页.md").write_text("- 示例参考正文\n", encoding="utf-8")
        (gdir / "pages" / "隐私页.md").write_text("- 绝密内容\n", encoding="utf-8")
        rules = root / "rules.json"
        rules.write_text(json.dumps({"core_pages": ["参考页"], "exclude_pages": ["隐私页"]}, ensure_ascii=False), encoding="utf-8")

        data = root / "data"
        run_cli("graph-add", "--path", str(gdir), "--name", "demo", "--default", "--data-root", str(data))
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(data))
        run_cli("scan", "--data-root", str(data))

        # 1. Mutual exclusion & safety guards
        rc_both, _ = run_cli("ingest", "--topic", "偏好", "--title", "T", "--content", "C", "--kind", "candidate", "--source-page", "参考页", "--dialogue-source", "--data-root", str(data))
        rc_none, _ = run_cli("ingest", "--topic", "偏好", "--title", "T", "--content", "C", "--kind", "candidate", "--data-root", str(data))
        rc_blk, _ = run_cli("ingest", "--topic", "偏好", "--title", "T", "--content", "C", "--kind", "candidate", "--dialogue-source", "--source-block-id", "11111111-1111-4111-8111-111111111111", "--data-root", str(data))
        rc_sec, o_sec = run_cli("ingest", "--topic", "偏好", "--title", "密钥", "--content", "api_key=ABCDEF1234567890XYZ", "--kind", "candidate", "--dialogue-source", "--data-root", str(data))
        checks["guards_and_secret_block"] = (
            rc_both == 2 and rc_none == 2 and rc_blk == 2
            and rc_sec == 2 and o_sec.get("result") == "dialogue_contains_secret_like_content"
        )

        # 2. Credibility guards: ai_inference cannot become experience; user_principle needs --user-approved
        rc_ai_bad, _ = run_cli(
            "ingest", "--topic", "研究", "--title", "AI猜测", "--content", "未经认可的猜测",
            "--kind", "experience", "--dialogue-source", "--dialogue-basis", "ai_inference",
            "--agent", "agent-a", "--data-root", str(data),
        )
        rc_ai_ok, o_ai_ok = run_cli(
            "ingest", "--topic", "研究", "--title", "AI猜测", "--content", "未经认可的猜测",
            "--kind", "candidate", "--dialogue-source", "--dialogue-basis", "ai_inference",
            "--dialogue-context", "2026-12-24 研究讨论", "--agent", "agent-a", "--data-root", str(data),
        )
        rc_up_bad, _ = run_cli(
            "ingest", "--topic", "原则", "--title", "显式原则", "--content", "先看证据再结论",
            "--kind", "user_principle", "--dialogue-source", "--dialogue-basis", "user_approved",
            "--data-root", str(data),
        )
        rc_up_ok, o_up_ok = run_cli(
            "ingest", "--topic", "原则", "--title", "显式原则", "--content", "先看证据再结论",
            "--kind", "user_principle", "--dialogue-source", "--dialogue-basis", "user_approved",
            "--user-approved", "--agent", "agent-a", "--data-root", str(data),
        )
        checks["credibility_guards"] = (
            rc_ai_bad == 2 and rc_ai_ok == 0 and rc_up_bad == 2 and rc_up_ok == 0
        )
        ai_id = str(o_ai_ok["result"])
        up_id = str(o_up_ok["result"])

        # 3. High-value user dialogue insight (no note source!) + dedup
        rc_d1, o_d1 = run_cli(
            "ingest", "--topic", "偏好", "--title", "偏好简洁汇报", "--content", "先说结论再给依据",
            "--kind", "candidate", "--dialogue-source", "--dialogue-basis", "user_statement",
            "--agent", "agent-a", "--data-root", str(data),
        )
        rc_d2, o_d2 = run_cli(
            "ingest", "--topic", "偏好", "--title", "偏好简洁汇报", "--content", "先说结论再给依据",
            "--kind", "candidate", "--dialogue-source", "--dialogue-basis", "user_statement",
            "--agent", "agent-b", "--data-root", str(data),
        )
        checks["dialogue_dedup_no_fake_page"] = (
            rc_d1 == 0 and rc_d2 == 0 and o_d1["result"] == o_d2["result"]
        )
        pref_id = str(o_d1["result"])

        # 4. Manual correction via --dialogue-source & protection from AI overwrite
        rc_c, o_c = run_cli(
            "correct", "--topic", "偏好", "--title", "偏好简洁汇报", "--content", "结论优先，关键风险不可省略",
            "--dialogue-source", "--agent", "owner", "--data-root", str(data),
        )
        rc_ow, o_ow = run_cli(
            "ingest", "--topic", "偏好", "--title", "偏好简洁汇报", "--content", "AI试图覆盖",
            "--kind", "experience", "--dialogue-source", "--agent", "agent-b", "--data-root", str(data),
        )
        checks["dialogue_correction_protected"] = (
            rc_c == 0 and rc_ow == 2 and o_ow.get("result") == "protected_by_manual_correction"
        )
        corr_id = str(o_c["knowledge_id"])

        # 5. Cross-process recall (compact & full) survives rules that don't exclude __dialogue__
        rc_rf, o_rf = run_cli("recall", "--include-candidates", "--data-root", str(data))
        rc_rc, o_rc = run_cli("recall", "--compact", "--include-candidates", "--data-root", str(data))
        all_items = (o_rf.get("items") or []) + (o_rf.get("candidates") or [])
        checks["fresh_recall_and_compact"] = (
            rc_rf == 0 and rc_rc == 0
            and any(x["knowledge_id"] == corr_id and x["source_page"] == "__dialogue__" for x in (o_rf.get("items") or []))
            and any(x["knowledge_id"] == up_id and x["evidence_scope"] == "dialogue_user_approved" for x in (o_rf.get("items") or []))
            and any(x["knowledge_id"] == ai_id and x["evidence_scope"] == "dialogue_ai_inference" for x in (o_rf.get("candidates") or []))
            and len(all_items) == 4
        )

        # 6. Revision with optimistic lock
        rc_rv_bad, _ = run_cli(
            "ingest", "--topic", "原则", "--title", "显式原则", "--content", "过期版本覆盖",
            "--kind", "user_principle", "--dialogue-source", "--user-approved",
            "--revise-id", up_id, "--expected-rev", "99", "--data-root", str(data),
        )
        rc_rv_ok, _ = run_cli(
            "ingest", "--topic", "原则", "--title", "显式原则", "--content", "先查证据和反例再结论",
            "--kind", "user_principle", "--dialogue-source", "--dialogue-basis", "user_approved",
            "--user-approved", "--revise-id", up_id, "--expected-rev", "1", "--data-root", str(data),
        )
        checks["dialogue_revision_lock"] = (rc_rv_bad == 2 and rc_rv_ok == 0)

        # 7. Non-destructive retract (short ID rejected, stale rev rejected, full ID + matching rev succeeds)
        rc_rt_short, _ = run_cli("retract", "--id", ai_id[:8], "--expected-rev", "1", "--data-root", str(data))
        rc_rt_stale, _ = run_cli("retract", "--id", ai_id, "--expected-rev", "99", "--data-root", str(data))
        rc_rt_ok, o_rt_ok = run_cli("retract", "--id", ai_id, "--expected-rev", "1", "--reason", "用户要求撤回", "--agent", "owner", "--data-root", str(data))
        _, o_after_rt = run_cli("recall", "--include-candidates", "--data-root", str(data))
        conn = sqlite3.connect(data / "state.db")
        st_row = conn.execute("SELECT status, revision FROM knowledge_items WHERE knowledge_id = ?", (ai_id,)).fetchone()
        conn.close()
        checks["retract_non_destructive"] = (
            rc_rt_short == 2 and rc_rt_stale == 2 and rc_rt_ok == 0
            and o_rt_ok.get("status") == "withdrawn"
            and st_row == ("withdrawn", 2)
            and all(x["knowledge_id"] != ai_id for x in (o_after_rt.get("candidates") or []))
        )

        # 8. Excluded note as supplemental evidence on dialogue item is blocked
        rc_ev_bad, _ = run_cli(
            "ingest", "--topic", "混合", "--title", "越权引用", "--content", "尝试附带隐私页",
            "--kind", "candidate", "--dialogue-source",
            "--evidence-json", json.dumps([{"page": "隐私页", "fp": "fake", "role": "supporting"}], ensure_ascii=False),
            "--data-root", str(data),
        )
        checks["dialogue_blocks_excluded_supp_evidence"] = (rc_ev_bad == 2)

        # 9. Backup export -> verify -> restore -> relocate preserves dialogue memories & withdrawn audit row
        bkp = root / "bkp.zip"
        rst = root / "restored"
        assert run_cli("backup-export", "--out", str(bkp), "--data-root", str(data))[0] == 0
        assert run_cli("backup-verify", "--archive", str(bkp))[0] == 0
        assert run_cli("backup-restore", "--archive", str(bkp), "--target-data-root", str(rst))[0] == 0
        assert run_cli("graph-relocate", "--name", "demo", "--path", str(gdir), "--data-root", str(rst))[0] == 0
        _, o_rst = run_cli("recall", "--include-candidates", "--data-root", str(rst))
        rst_conn = sqlite3.connect(rst / "state.db")
        rst_wd = rst_conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id = ?", (ai_id,)).fetchone()
        rst_conn.close()
        checks["backup_restore_preserves_dialogue"] = (
            len(o_rst.get("items") or []) == 2  # corr + up_id
            and any(x["knowledge_id"] == pref_id for x in (o_rst.get("candidates") or []))
            and rst_wd == ("withdrawn",)
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_dialogue_memory_tests()
