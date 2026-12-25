"""P2.0 minimal guided knowledge learning end-to-end test (migrated to authoritative SQLite API)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.knowledge import (
    KnowledgeItem,
    ingest_l2_item,
    invalidate_knowledge_for_pages,
    recall_active_knowledge,
    record_manual_correction,
    write_l1_topic_map,
)
from lindy_assistant.paths import ensure_dirs, resolve_paths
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


def run_p2_0_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p20_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"
        paths = resolve_paths(data_root_override=data_root, cache_root_override=tmp_path / "cache")
        ensure_dirs(paths)

        graph = tmp_path / "trading_sample"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        (pages / "趋势回调主框架.md").write_text(
            "- 只在高周期结构清晰时考虑顺势回调\n"
            "- 关联：[[止损与仓位]]\n"
            "- 参考块：((11111111-1111-1111-1111-111111111111))\n"
            "- 不可见排除：[[私人账本]]\n",
            encoding="utf-8",
        )
        (pages / "关键位与突破.md").write_text("- 假突破失败后的反手需要量价配合\n", encoding="utf-8")
        (pages / "复盘清单.md").write_text("- 区分事前预计与事后反馈\n", encoding="utf-8")
        (pages / "止损与仓位.md").write_text("- 单笔风险不超过固定上限\n", encoding="utf-8")
        (pages / "震荡例外经验.md").write_text(
            "- 窄幅震荡区间的第一次突破大概率失败\n  id:: 11111111-1111-1111-1111-111111111111\n",
            encoding="utf-8",
        )
        (pages / "私人账本.md").write_text("- SECRET_LEDGER_DO_NOT_SHOW\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules_data = {
            "core_pages": ["趋势回调主框架", "关键位与突破", "复盘清单"],
            "progressive_pages": ["止损与仓位", "震荡例外经验"],
            "exclude_pages": ["私人账本"],
        }
        rules_path.write_text(json.dumps(rules_data, ensure_ascii=False), encoding="utf-8")

        rc_s, _ = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        rc_d, disc = run_cli(
            "discover",
            "--graph", str(graph),
            "--core", "趋势回调主框架", "关键位与突破", "复盘清单",
            "--rules", str(rules_path),
            "--data-root", str(data_root),
            "--json",
        )
        cand_names = [c["page"] for c in disc.get("candidates", [])]
        checks["discover_finds_linked_notes"] = (
            rc_s == 0 and rc_d == 0 and "止损与仓位" in cand_names and "震荡例外经验" in cand_names
        )
        checks["discover_hides_excluded_note"] = ("私人账本" not in cand_names)
        checks["discover_has_token_estimate"] = (disc.get("estimated_total_tokens", 0) > 0)

        gid = compute_graph_id(graph)
        l1_path = write_l1_topic_map(paths.knowledge_dir, gid, "交易框架", rules_data["core_pages"], cand_names)
        checks["l1_topic_map_written"] = l1_path.exists() and "震荡例外经验" in l1_path.read_text(encoding="utf-8")

        conn = open_store(paths.state_db)
        fp_core = conn.execute(
            "SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='趋势回调主框架'", (gid,)
        ).fetchone()[0]
        ok_p, _ = ingest_l2_item(
            conn,
            paths.knowledge_dir,
            KnowledgeItem(
                topic="交易框架",
                title="顺势回调前提",
                content="高周期结构清晰时才考虑顺势回调。",
                kind="user_principle",
                source_graph_id=gid,
                source_page="趋势回调主框架",
                source_fingerprint=fp_core,
                conditions=["高周期方向明确"],
                exceptions=["窄幅震荡区间第一次突破"],
            ),
            user_approved=True,
        )
        record_manual_correction(
            conn, paths.knowledge_dir, gid, "交易框架", "人工纠偏：假突破过滤",
            "无量假突破不得追单。", "趋势回调主框架", source_fingerprint=fp_core,
        )
        ok_ai, _ = ingest_l2_item(
            conn,
            paths.knowledge_dir,
            KnowledgeItem(
                topic="交易框架",
                title="人工纠偏：假突破过滤",
                content="AI 猜测",
                kind="ai_inference",
                source_graph_id=gid,
                source_page="趋势回调主框架",
                source_fingerprint=fp_core,
            ),
        )
        checks["ai_cannot_overwrite_user_principle"] = (ok_p is True and ok_ai is False)

        invalidate_knowledge_for_pages(conn, paths.knowledge_dir, gid, {"趋势回调主框架"}, restricted=False)
        recalled = recall_active_knowledge(conn, gid, topic="交易框架")
        conn.close()
        checks["source_edit_stales_l2_but_keeps_correction"] = (
            len(recalled) == 1 and recalled[0]["kind"] == "manual_correction"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_0_tests()
