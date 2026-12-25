"""Regression tests: read-only query commands must not initialize uninitialized data_root."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {"stderr": proc.stderr}
    return proc.returncode, out


def run_query_no_init_tests() -> None:
    checks: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="lindy-qnoinit-") as td:
        root = Path(td)
        queries = [
            ("status", ["status"], 0),
            ("doctor", ["doctor"], 0),
            ("graph-list", ["graph-list"], 0),
            ("tool-status", ["tool-status"], 0),
            ("rules-show", ["rules-show"], 2),
            ("task-list", ["task-list"], 0),
            ("task-show", ["task-show", "--task-id", "t1"], 4),
            ("recall", ["recall", "--queries", "浇水"], 2),
        ]

        # 1. missing_dir: NONE of the query commands create data_root or any file inside it
        missing_ok = True
        for name, cmd, expected_rc in queries:
            d = root / f"missing_{name}"
            rc, out = run_cli(*cmd, "--data-root", str(d))
            if not (
                rc == expected_rc
                and not d.exists()
                and out.get("initialized") is False
                and out.get("env_state") == "missing_dir"
                and bool(out.get("hint"))
            ):
                missing_ok = False
                print(f"FAIL missing_{name}: rc={rc} exists={d.exists()} out={out}")
        checks["missing_dir_zero_writes"] = missing_ok

        # 2. empty_dir: stays completely empty
        empty_ok = True
        for name, cmd, expected_rc in queries:
            d = root / f"empty_{name}"
            d.mkdir()
            rc, out = run_cli(*cmd, "--data-root", str(d))
            if not (
                rc == expected_rc
                and list(d.iterdir()) == []
                and out.get("initialized") is False
                and out.get("env_state") == "empty_dir"
            ):
                empty_ok = False
                print(f"FAIL empty_{name}: rc={rc} entries={list(d.iterdir())} out={out}")
        checks["empty_dir_zero_writes"] = empty_ok

        # 3. config_only_no_db (including registered graph without scan yet): recall must NOT create state.db
        gdir = root / "示例图谱 含空格"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "pages" / "测试页.md").write_text("- 示例正文\n", encoding="utf-8")

        d_cfg = root / "cfg_only"
        d_cfg.mkdir()
        (d_cfg / "config.json").write_text("{}", encoding="utf-8")
        rc_s, out_s = run_cli("status", "--data-root", str(d_cfg))
        rc_gl, out_gl = run_cli("graph-list", "--data-root", str(d_cfg))
        checks["config_only_detected_without_db"] = (
            rc_s == 0
            and out_s.get("initialized") is False
            and out_s.get("env_state") == "config_only_no_db"
            and rc_gl == 0
            and out_gl.get("env_state") == "config_only_no_db"
            and not (d_cfg / "state.db").exists()
            and not (d_cfg / "instance.json").exists()
        )

        # Register graph via explicit write command (creates instance.json & graphs.json, NOT state.db)
        rc_add, _ = run_cli("graph-add", "--path", str(gdir), "--name", "demo", "--default", "--data-root", str(d_cfg))
        rc_rec_pre, out_rec_pre = run_cli("recall", "--queries", "示例", "--data-root", str(d_cfg))
        rc_rec_cmp, out_rec_cmp = run_cli("recall", "--compact", "--queries", "示例", "--include-candidates", "--data-root", str(d_cfg))
        checks["graph_added_recall_no_db_create"] = (
            rc_add == 0
            and (d_cfg / "instance.json").is_file()
            and not (d_cfg / "state.db").exists()
            and rc_rec_pre == 0
            and out_rec_pre.get("initialized") is False
            and out_rec_pre.get("env_state") == "config_only_no_db"
            and rc_rec_cmp == 0
            and out_rec_cmp.get("mode") == "compact"
            and not (d_cfg / "state.db").exists()
        )

        # 4. Write command scan initializes cleanly -> status becomes initialized
        rules_file = root / "rules.json"
        rules_file.write_text(json.dumps({"core_pages": ["测试页"]}, ensure_ascii=False), encoding="utf-8")
        run_cli("rules-set", "--rules", str(rules_file), "--data-root", str(d_cfg))
        rc_sc, _ = run_cli("scan", "--data-root", str(d_cfg))
        rc_st_ok, out_st_ok = run_cli("status", "--data-root", str(d_cfg))
        rc_doc_ok, out_doc_ok = run_cli("doctor", "--data-root", str(d_cfg))
        checks["initialized_after_scan"] = (
            rc_sc == 0
            and (d_cfg / "state.db").is_file()
            and rc_st_ok == 0
            and out_st_ok.get("ok") is True
            and out_st_ok.get("initialized") is True
            and out_st_ok.get("env_state") == "initialized"
            and rc_doc_ok == 0
            and out_doc_ok.get("env_state") == "initialized"
        )

        # 5. db_corrupt detected safely without overwriting
        d_bad = root / "corrupt_db"
        d_bad.mkdir()
        bad_db = d_bad / "state.db"
        bad_db.write_bytes(b"not a sqlite database")
        rc_b_st, out_b_st = run_cli("status", "--data-root", str(d_bad))
        rc_b_doc, out_b_doc = run_cli("doctor", "--data-root", str(d_bad))
        rc_b_rec, out_b_rec = run_cli("recall", "--queries", "x", "--data-root", str(d_bad))
        rc_b_ts, out_b_ts = run_cli("task-show", "--task-id", "t1", "--data-root", str(d_bad))
        checks["db_corrupt_detected_and_preserved"] = (
            rc_b_st == 2 and out_b_st.get("ok") is False and out_b_st.get("env_state") == "db_corrupt"
            and rc_b_doc == 2 and out_b_doc.get("ok") is False and out_b_doc.get("env_state") == "db_corrupt"
            and rc_b_rec == 2 and out_b_rec.get("status") == "db_corrupt"
            and rc_b_ts == 2 and out_b_ts.get("status") == "db_corrupt"
            and bad_db.read_bytes() == b"not a sqlite database"
        )

        # 6. unverified_restore detected accurately via status/doctor
        bkp = root / "bkp.zip"
        d_rst = root / "restored"
        run_cli("backup-export", "--out", str(bkp), "--data-root", str(d_cfg))
        rc_rst, _ = run_cli("backup-restore", "--archive", str(bkp), "--target-data-root", str(d_rst))
        rc_r_st, out_r_st = run_cli("status", "--data-root", str(d_rst))
        rc_r_doc, out_r_doc = run_cli("doctor", "--data-root", str(d_rst))
        checks["unverified_restore_detected"] = (
            rc_rst == 0
            and rc_r_st == 0 and out_r_st.get("initialized") is True and out_r_st.get("env_state") == "unverified_restore"
            and rc_r_doc == 0 and out_r_doc.get("env_state") == "unverified_restore"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_query_no_init_tests()
