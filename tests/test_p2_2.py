"""P2.2 acceptance tests covering ALL GPT P2.1 independent reproduction scenarios."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import compute_graph_id, open_store


def run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p2_2_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p22_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        (pages / "A.md").write_text("- 顺势回调需结合高周期背景\n", encoding="utf-8")
        (pages / "B.md").write_text("- SECRET_B_BODY\n", encoding="utf-8")
        (pages / "Ref.md").write_text("- 外部参考书观点\n", encoding="utf-8")
        rules_path = tmp_path / "rules.json"
        rules_path.write_text(
            json.dumps({"core_pages": ["A"], "exclude_pages": ["B"], "reference_pages": ["Ref"]}),
            encoding="utf-8",
        )

        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        gid = compute_graph_id(graph)
        conn = open_store(data_root / "state.db")
        fp_a = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()[0]
        conn.close()

        # 1. Excluded source rejected
        rc1, r1 = run_cli("ingest", "--graph", str(graph), "--topic", "T", "--title", "Bad1", "--content", "x", "--kind", "experience", "--source-page", "B", "--source-fp", "any", "--data-root", str(data_root), "--json")
        checks["excluded_source_rejected"] = (rc1 == 2 and r1["result"] == "source_missing_or_excluded")

        # 2. Absent source rejected
        rc2, r2 = run_cli("ingest", "--graph", str(graph), "--topic", "T", "--title", "Bad2", "--content", "x", "--kind", "experience", "--source-page", "ABSENT", "--source-fp", "any", "--data-root", str(data_root), "--json")
        checks["absent_source_rejected"] = (rc2 == 2 and r2["result"] == "source_missing_or_excluded")

        # 3. Wrong fingerprint rejected
        rc3, r3 = run_cli("ingest", "--graph", str(graph), "--topic", "T", "--title", "Bad3", "--content", "x", "--kind", "experience", "--source-page", "A", "--source-fp", "wrong", "--data-root", str(data_root), "--json")
        checks["wrong_fingerprint_rejected"] = (rc3 == 2 and r3["result"] == "source_fingerprint_mismatch")

        # 4. Auto ingest user_principle without --user-approved rejected
        rc4, r4 = run_cli("ingest", "--graph", str(graph), "--topic", "T", "--title", "Bad4", "--content", "x", "--kind", "user_principle", "--source-page", "A", "--source-fp", fp_a, "--data-root", str(data_root), "--json")
        checks["auto_user_principle_rejected"] = (rc4 == 2 and r4["result"] == "user_principle_requires_explicit_approval")

        # 5. Reference source rejected for distillation
        rc5, r5 = run_cli("ingest", "--graph", str(graph), "--topic", "T", "--title", "Bad5", "--content", "x", "--kind", "experience", "--source-page", "Ref", "--source-fp", "any", "--data-root", str(data_root), "--json")
        checks["reference_source_rejected"] = (rc5 == 2 and "reference" in r5["result"])

        # 6. Valid ingest WITH conditions & exceptions + dedup
        rc6, r6 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "趋势回调",
            "--content", "FIRST", "--kind", "user_principle", "--source-page", "A",
            "--source-fp", fp_a, "--user-approved",
            "--conditions", "高周期结构清晰", "--exceptions", "末端强趋势回调",
            "--data-root", str(data_root), "--json",
        )
        rc6_dup, r6_dup = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "趋势回调",
            "--content", "FIRST", "--kind", "user_principle", "--source-page", "A",
            "--source-fp", fp_a, "--user-approved",
            "--conditions", "高周期结构清晰", "--exceptions", "末端强趋势回调",
            "--data-root", str(data_root), "--json",
        )
        checks["valid_ingest_and_dedup"] = (rc6 == 0 and rc6_dup == 0 and r6["result"] == r6_dup["result"])

        # 7. Recall returns conditions & exceptions
        _, rec1 = run_cli("recall", "--graph", str(graph), "--topic", "T", "--query", "高周期", "--data-root", str(data_root), "--json")
        checks["recall_returns_conditions_exceptions"] = (
            rec1["count"] == 1
            and rec1["items"][0]["conditions"] == ["高周期结构清晰"]
            and rec1["items"][0]["exceptions"] == ["末端强趋势回调"]
        )

        # 8. Manual correction supersedes old principle (recall returns ONLY REVISED, not FIRST!)
        run_cli(
            "correct", "--graph", str(graph), "--topic", "T", "--title", "趋势回调",
            "--content", "REVISED", "--source-page", "A",
            "--supersedes-id", r6["result"],
            "--data-root", str(data_root), "--json",
        )
        _, rec2 = run_cli("recall", "--graph", str(graph), "--topic", "T", "--data-root", str(data_root), "--json")
        checks["correction_supersedes_old_principle"] = (
            rec2["count"] == 1 and rec2["items"][0]["content"] == "REVISED" and rec2["items"][0]["kind"] == "manual_correction"
        )

        # 9. Corrupt source -> read_failed -> recall blocks non-correction knowledge
        run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "经验一条",
            "--content", "可失效经验", "--kind", "experience", "--source-page", "A",
            "--source-fp", fp_a, "--data-root", str(data_root), "--json",
        )
        (pages / "A.md").write_bytes(b"\xff\xfeinvalid")
        rc_fail, fail_out = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        _, rec_fail = run_cli("recall", "--graph", str(graph), "--topic", "T", "--query", "可失效经验", "--data-root", str(data_root), "--json")
        checks["read_failed_blocks_recall"] = (rc_fail == 3 and fail_out["status"] == "partial" and rec_fail["count"] == 0)

        # 10. Exclude source -> derived Markdown does NOT leak isolated body text!
        (pages / "A.md").write_text("- 恢复\n", encoding="utf-8")
        rules_path.write_text(json.dumps({"exclude_pages": ["A", "B"], "reference_pages": ["Ref"]}), encoding="utf-8")
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        topic_hash = hashlib.sha256("T".encode("utf-8")).hexdigest()[:8]
        md_text = (data_root / "knowledge" / f"L2-{gid}-{topic_hash}.md").read_text(encoding="utf-8")
        checks["isolated_md_redacts_body"] = ("可失效经验" not in md_text and "REVISED" not in md_text and "已隔离受限条目数" in md_text)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_2_tests()
