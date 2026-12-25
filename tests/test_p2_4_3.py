"""P2.4.3 regression test: exact GPT repeated-scan indirect permission reproduction + restart + re-authorize."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import compute_graph_id, open_store


def run_cli(*args: str) -> tuple[int, dict]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p2_4_3_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p243_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "trial_data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        # 1. A (core) plain-refs B (initially reference)
        (pages / "A.md").write_text("- 主框架\n  - ((11111111-1111-1111-1111-111111111111))\n", encoding="utf-8")
        (pages / "B.md").write_text("- B_SENTINEL_SECRET\n  id:: 11111111-1111-1111-1111-111111111111\n", encoding="utf-8")
        rules_path = tmp_path / "rules.json"
        rules_path.write_text(json.dumps({"core_pages": ["A"], "reference_pages": ["B"]}), encoding="utf-8")

        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        _, r_exp = run_cli("read", "--graph", str(graph), "--page", "A", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        _, r_noexp = run_cli("read", "--graph", str(graph), "--page", "A", "--no-expand", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        pfp = r_noexp["primary_fingerprint"]

        # While B is reference: --primary-only MUST fail
        rc0, out0 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "Leak0",
            "--content", r_exp["expanded"], "--kind", "experience",
            "--source-page", "A", "--source-fp", pfp, "--primary-only",
            "--data-root", str(data_root), "--json",
        )
        checks["blocked_while_b_reference"] = (rc0 == 2 and "restricted_dep" in out0["result"])

        # Change B to exclude
        rules_path.write_text(json.dumps({"core_pages": ["A"], "exclude_pages": ["B"]}), encoding="utf-8")

        # Scan 1 -> MUST fail (A is stale / partial)
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        rc1, out1 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "Leak1",
            "--content", r_exp["expanded"], "--kind", "experience",
            "--source-page", "A", "--source-fp", pfp, "--primary-only",
            "--data-root", str(data_root), "--json",
        )
        checks["blocked_after_scan_1"] = (rc1 == 2)

        # Scan 2 -> MUST STILL fail (A is partial; previously bypassed here!)
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        rc2, out2 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "Leak2",
            "--content", r_exp["expanded"], "--kind", "experience",
            "--source-page", "A", "--source-fp", pfp, "--primary-only",
            "--data-root", str(data_root), "--json",
        )
        checks["blocked_after_scan_2"] = (rc2 == 2 and ("incomplete" in out2["result"] or "unresolved" in out2["result"]))

        # Scan 3 + DB reopen (simulated restart) -> MUST STILL fail!
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        gid = compute_graph_id(graph)
        fp_a_now, comp = conn.execute("SELECT fingerprint, completeness FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        conn.close()
        rc3, out3 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "Leak3",
            "--content", r_exp["expanded"], "--kind", "experience",
            "--source-page", "A", "--source-fp", pfp, "--primary-only",
            "--data-root", str(data_root), "--json",
        )
        # Candidate WITH --primary-only MUST be blocked
        rc_cand, _ = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "LeakCand",
            "--content", r_exp["expanded"], "--kind", "candidate",
            "--source-page", "A", "--source-fp", pfp, "--primary-only",
            "--data-root", str(data_root), "--json",
        )
        # Ordinary candidate WITHOUT --primary-only using normal expanded fingerprint MUST ALSO be blocked!
        rc_ord_cand, out_ord_cand = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "LeakOrdCand",
            "--content", r_exp["expanded"], "--kind", "candidate",
            "--source-page", "A", "--source-fp", fp_a_now,
            "--data-root", str(data_root), "--json",
        )
        _, rec = run_cli("recall", "--graph", str(graph), "--topic", "T", "--data-root", str(data_root), "--json")
        db_bytes = (data_root / "state.db").read_bytes()
        knowledge_dir = data_root / "knowledge"
        md_leaked = any("B_SENTINEL_SECRET" in p.read_text(encoding="utf-8") for p in knowledge_dir.glob("*.md")) if knowledge_dir.exists() else False
        checks["blocked_after_scan_3_and_restart"] = (
            comp == "partial"
            and rc3 == 2
            and rc_cand == 2
            and rc_ord_cand == 2
            and ("incomplete" in out_ord_cand["result"] or "unresolved" in out_ord_cand["result"])
            and rec["count"] == 0
            and b"B_SENTINEL_SECRET" not in db_bytes
            and not md_leaked
        )

        # Re-authorize B as progressive -> scan -> A becomes complete -> normal ingest succeeds!
        rules_path.write_text(json.dumps({"core_pages": ["A"], "progressive_pages": ["B"]}), encoding="utf-8")
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        row_a = conn.execute("SELECT fingerprint, completeness FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        conn.close()
        rc_ok, _ = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "AuthorizedOK",
            "--content", "授权后内容", "--kind", "experience",
            "--source-page", "A", "--source-fp", row_a[0],
            "--data-root", str(data_root), "--json",
        )
        checks["reauthorize_restores_complete_and_allows_ingest"] = (row_a[1] == "complete" and rc_ok == 0)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_4_3_tests()
