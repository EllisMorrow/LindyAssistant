"""P2.1 authoritative knowledge loop acceptance tests (formal CLI + real SQLite)."""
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


def run_p2_1_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p21_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"

        # Graph A
        ga = tmp_path / "graph_A"
        pa = ga / "pages"
        pa.mkdir(parents=True)
        (pa / "A.md").write_text("- 入口\n  - {{embed ((77777777-7777-7777-7777-777777777777))}}\n  - [[Secret]]\n", encoding="utf-8")
        (pa / "Secret.md").write_text("- SECRET_EXCL\n", encoding="utf-8")

        rules_a_path = tmp_path / "rules_a.json"
        rules_a = {"core_pages": ["A", "B"], "exclude_pages": ["Secret"]}
        rules_a_path.write_text(json.dumps(rules_a), encoding="utf-8")

        gid_a = compute_graph_id(ga)

        # 1. Missing ref recovery: Scan 1 -> A is partial & waits on 77777777-...
        rc1, _ = run_cli("scan", "--graph", str(ga), "--rules", str(rules_a_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        comp1 = conn.execute("SELECT completeness FROM catalog_state WHERE graph_id=? AND page='A'", (gid_a,)).fetchone()[0]
        unres1 = conn.execute("SELECT missing_ref FROM unresolved_refs WHERE graph_id=? AND src_page='A'", (gid_a,)).fetchall()
        conn.close()
        checks["missing_ref_initially_partial"] = (rc1 == 0 and comp1 == "partial" and ("77777777-7777-7777-7777-777777777777",) in unres1)

        # Add B.md containing the missing UUID -> Scan 2 auto-recovers A!
        (pa / "B.md").write_text("- 目标原则\n  id:: 77777777-7777-7777-7777-777777777777\n", encoding="utf-8")
        rc2, _ = run_cli("scan", "--graph", str(ga), "--rules", str(rules_a_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        comp2 = conn.execute("SELECT completeness FROM catalog_state WHERE graph_id=? AND page='A'", (gid_a,)).fetchone()[0]
        deps2 = conn.execute("SELECT src_page, dst_page FROM dependencies WHERE graph_id=?", (gid_a,)).fetchall()
        conn.close()
        checks["missing_ref_auto_recovers_on_scan"] = (rc2 == 0 and comp2 == "complete" and ("A", "B") in deps2)

        # 2. Discover hides excluded page even when passed in --core!
        rc_d, disc = run_cli(
            "discover", "--graph", str(ga), "--core", "A", "Secret",
            "--rules", str(rules_a_path), "--data-root", str(data_root), "--json",
        )
        checks["discover_hides_excluded_in_core_echo"] = (
            rc_d == 0 and "Secret" not in disc.get("core_pages", [])
            and all(c["page"] != "Secret" for c in disc.get("candidates", []))
        )

        # 3. Ingest L2 item from B & verify automatic stale on edit + Markdown sync!
        conn = open_store(data_root / "state.db")
        fp_b_now = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='B'", (gid_a,)).fetchone()[0]
        conn.close()
        rc_i, _ = run_cli(
            "ingest", "--graph", str(ga), "--topic", "T", "--title", "Shared",
            "--content", "来自B的原则", "--kind", "user_principle", "--source-page", "B",
            "--source-fp", fp_b_now, "--user-approved",
            "--data-root", str(data_root), "--json",
        )
        topic_hash = hashlib.sha256("T".encode("utf-8")).hexdigest()[:8]
        md_a = data_root / "knowledge" / f"L2-{gid_a}-{topic_hash}.md"
        checks["ingest_and_md_created"] = (rc_i == 0 and md_a.exists() and "(active)" in md_a.read_text(encoding="utf-8"))

        # Multi-graph isolation: Graph B saves same topic T + title Shared
        gb = tmp_path / "graph_B"
        (gb / "pages").mkdir(parents=True)
        (gb / "pages" / "B.md").write_text("- graph B B\n", encoding="utf-8")
        rules_b_path = tmp_path / "rules_b.json"
        rules_b_path.write_text(json.dumps({"core_pages": ["B"]}), encoding="utf-8")
        run_cli("scan", "--graph", str(gb), "--rules", str(rules_b_path), "--data-root", str(data_root), "--json")
        gid_b = compute_graph_id(gb)
        conn = open_store(data_root / "state.db")
        fp_gb_b = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='B'", (gid_b,)).fetchone()[0]
        conn.close()
        run_cli(
            "ingest", "--graph", str(gb), "--topic", "T", "--title", "Shared",
            "--content", "来自图谱B", "--kind", "user_principle", "--source-page", "B",
            "--source-fp", fp_gb_b, "--user-approved",
            "--data-root", str(data_root), "--json",
        )

        # Modify B in Graph A -> run formal scan -> Graph A L2 becomes stale AND Markdown syncs, Graph B stays active!
        b_path = pa / "B.md"
        b_path.write_text("- 目标原则已修改\n  id:: 77777777-7777-7777-7777-777777777777\n", encoding="utf-8")
        run_cli("scan", "--graph", str(ga), "--rules", str(rules_a_path), "--data-root", str(data_root), "--json")
        _, rec_a = run_cli("recall", "--graph", str(ga), "--topic", "T", "--data-root", str(data_root), "--json")
        _, rec_b = run_cli("recall", "--graph", str(gb), "--topic", "T", "--data-root", str(data_root), "--json")
        checks["scan_auto_stales_l2_and_syncs_md"] = (rec_a["count"] == 0 and "(stale)" in md_a.read_text(encoding="utf-8"))
        checks["multi_graph_knowledge_isolated"] = (rec_b["count"] == 1 and rec_b["items"][0]["content"] == "来自图谱B")

        # 4. Manual correction protection against experience & forged manual_correction
        conn = open_store(data_root / "state.db")
        fp_b_after = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='B'", (gid_a,)).fetchone()[0]
        conn.close()
        run_cli(
            "correct", "--graph", str(ga), "--topic", "T", "--title", "关键纠偏",
            "--content", "人工纠正内容", "--source-page", "B", "--data-root", str(data_root), "--json",
        )
        rc_exp, exp_out = run_cli(
            "ingest", "--graph", str(ga), "--topic", "T", "--title", "关键纠偏",
            "--content", "普通经验试图覆盖", "--kind", "experience", "--source-page", "B",
            "--source-fp", fp_b_after, "--data-root", str(data_root), "--json",
        )
        rc_forg, forg_out = run_cli(
            "ingest", "--graph", str(ga), "--topic", "T", "--title", "伪造纠偏",
            "--content", "伪造", "--kind", "manual_correction", "--source-page", "B",
            "--source-fp", fp_b_after, "--data-root", str(data_root), "--json",
        )
        _, rec_corr = run_cli("recall", "--graph", str(ga), "--topic", "T", "--query", "关键纠偏", "--data-root", str(data_root), "--json")
        checks["experience_cannot_overwrite_correction"] = (
            rc_exp == 2 and exp_out["result"] == "protected_by_manual_correction"
            and rec_corr["count"] == 1 and rec_corr["items"][0]["content"] == "人工纠正内容"
        )
        checks["forged_manual_correction_rejected"] = (rc_forg == 2 and forg_out["result"] == "forbidden_kind_for_auto_ingest")

        # 5. Exclude B -> manual correction becomes isolated & excluded from recall (redacted MD)!
        rules_a = {"core_pages": ["A"], "exclude_pages": ["Secret", "B"]}
        rules_a_path.write_text(json.dumps(rules_a), encoding="utf-8")
        run_cli("scan", "--graph", str(ga), "--rules", str(rules_a_path), "--data-root", str(data_root), "--json")
        _, rec_after_excl = run_cli("recall", "--graph", str(ga), "--topic", "T", "--data-root", str(data_root), "--json")
        checks["exclude_isolates_l2_from_recall"] = (
            rec_after_excl["count"] == 0 and "已隔离受限条目数" in md_a.read_text(encoding="utf-8")
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_1_tests()
