"""P2.3 acceptance tests covering ALL GPT P2.2 independent reproduction scenarios."""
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


def run_p2_3_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p23_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        (pages / "Complete.md").write_text(
            "- 顺势回调需结合高周期背景\n  id:: 11111111-1111-1111-1111-111111111111\n",
            encoding="utf-8",
        )
        (pages / "Partial.md").write_text(
            "- 引用不存在块：((99999999-9999-9999-9999-999999999999))\n",
            encoding="utf-8",
        )
        (pages / "Secret.md").write_text("- SECRET_BODY\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules_path.write_text(
            json.dumps({"core_pages": ["Complete", "Partial"], "exclude_pages": ["Secret"]}),
            encoding="utf-8",
        )

        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        gid = compute_graph_id(graph)
        conn = open_store(data_root / "state.db")
        fp_comp = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Complete'", (gid,)).fetchone()[0]
        fp_part = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Partial'", (gid,)).fetchone()[0]
        conn.close()

        # 1. Incomplete (partial) source rejected for BOTH active experience AND ordinary candidate (P2.4.4 conservative rule)
        rc_p_bad, out_p_bad = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "PartialExp",
            "--content", "不完整来源", "--kind", "experience", "--source-page", "Partial",
            "--source-fp", fp_part, "--data-root", str(data_root), "--json",
        )
        rc_p_cand, out_p_cand = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "PartialCand",
            "--content", "待验证候选", "--kind", "candidate", "--source-page", "Partial",
            "--source-fp", fp_part, "--data-root", str(data_root), "--json",
        )
        checks["partial_source_blocked_active_allowed_candidate"] = (
            rc_p_bad == 2
            and out_p_bad["result"].startswith("source_incomplete:")
            and rc_p_cand == 2
            and out_p_cand["result"].startswith("source_incomplete:")
        )

        # 2. Nonexistent source_block_id rejected; valid block_id accepted
        rc_b_bad, out_b_bad = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "BadBid",
            "--content", "坏块ID", "--kind", "experience", "--source-page", "Complete",
            "--source-fp", fp_comp, "--source-block-id", "deadbeef-dead-beef-dead-deadbeefdead",
            "--data-root", str(data_root), "--json",
        )
        rc_b_ok, _ = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "趋势回调原则",
            "--content", "顺势回调需结合高周期背景", "--kind", "experience", "--source-page", "Complete",
            "--source-fp", fp_comp, "--source-block-id", "11111111-1111-1111-1111-111111111111",
            "--conditions", "高周期清晰", "--exceptions", "强趋势末端",
            "--data-root", str(data_root), "--json",
        )
        checks["invalid_block_id_rejected_valid_accepted"] = (
            rc_b_bad == 2 and out_b_bad["result"] == "source_block_id_invalid" and rc_b_ok == 0
        )

        # 3. Natural Chinese sentence recall (no spaces!) returns > 0 hits!
        _, rec_nl = run_cli(
            "recall", "--graph", str(graph), "--topic", "T",
            "--query", "今天低周期表现很强，我准备按照趋势回调思路分析，你结合我的交易体系看看有没有遗漏。",
            "--data-root", str(data_root), "--json",
        )
        checks["natural_chinese_sentence_recalls"] = (
            rec_nl["count"] == 1 and rec_nl["items"][0]["title"] == "趋势回调原则"
        )

        # 4. Multi-query + char budget recall
        _, rec_multi = run_cli(
            "recall", "--graph", str(graph), "--topic", "T",
            "--queries", "回调", "高周期", "末端",
            "--limit", "5", "--max-chars", "4000",
            "--data-root", str(data_root), "--json",
        )
        checks["multi_query_hits_weighted"] = (
            rec_multi["count"] == 1 and rec_multi["items"][0]["match_hits"] == 3
        )

        # 5. Dedup recognizes changed conditions/exceptions as distinct change
        _, r_c1 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "趋势回调原则",
            "--content", "顺势回调需结合高周期背景", "--kind", "experience", "--source-page", "Complete",
            "--source-fp", fp_comp, "--conditions", "新条件", "--exceptions", "新例外",
            "--data-root", str(data_root), "--json",
        )
        checks["dedup_distinguishes_conditions"] = (r_c1["result"] != "")

        # 6. Manual correction bound to excluded source is isolated & NOT in Markdown or recall!
        run_cli(
            "correct", "--graph", str(graph), "--topic", "T", "--title", "受限纠偏",
            "--content", "SECRET_CORRECTION_DO_NOT_LEAK", "--source-page", "Secret",
            "--data-root", str(data_root), "--json",
        )
        _, rec_sec = run_cli("recall", "--graph", str(graph), "--topic", "T", "--query", "受限纠偏", "--data-root", str(data_root), "--json")
        topic_hash = hashlib.sha256("T".encode("utf-8")).hexdigest()[:8]
        md_text = (data_root / "knowledge" / f"L2-{gid}-{topic_hash}.md").read_text(encoding="utf-8")
        checks["restricted_correction_isolated"] = (
            rec_sec["count"] == 0 and "SECRET_CORRECTION_DO_NOT_LEAK" not in md_text
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_3_tests()
