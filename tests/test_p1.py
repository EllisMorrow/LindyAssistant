"""P1 comprehensive regression, boundary, and scale test suite (pure Python stdlib).

Covers all GPT P0 audit findings and P1 acceptance checks using synthetic data only.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.fingerprint import compute_page_fingerprint
from lindy_assistant.parser import expand_text, parse_graph
from lindy_assistant.paths import resolve_paths
from lindy_assistant.scope import ScopeRules
from lindy_assistant.store import (
    compute_graph_id,
    get_manual_correction,
    invalidate_for_scope_change,
    open_store,
    save_manual_correction,
    should_distill,
    upsert_page_state,
)

SENTINEL_EXCL = "SENTINEL_EXCLUDE_NEVER_READ"
SENTINEL_CAT = "SENTINEL_CATALOG_ONLY_NEVER_EMBED"


def run_p1_tests() -> None:
    results: dict[str, bool] = {}
    metrics: dict[str, object] = {}

    # 1. Repo-interior rejection (mixed case)
    try:
        resolve_paths(data_root_override=REPO_ROOT / "BAD_DATA")
        results["reject_repo_interior"] = False
    except ValueError:
        results["reject_repo_interior"] = True

    with tempfile.TemporaryDirectory(prefix="lindy_p1_测试 空格_") as tmp:
        tmp_path = Path(tmp)
        paths = resolve_paths(data_root_override=tmp_path / "长期数据", cache_root_override=tmp_path / "缓存目录")
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        # GPT Bug 1: Deep outline (TOP -> CHILD -> FIRST) with mixed Tab/space indentation
        (pages / "核心原则.md").write_text(
            "- 入口引用普通块：((11111111-1111-1111-1111-111111111111))\n"
            "- 入口嵌入深层树：{{embed ((11111111-1111-1111-1111-111111111111))}}\n"
            "- 尝试嵌入仅目录：{{embed ((22222222-2222-2222-2222-222222222222))}}\n"
            "- 尝试嵌入已排除：{{embed ((33333333-3333-3333-3333-333333333333))}}\n",
            encoding="utf-8",
        )
        (pages / "深层规则.md").write_text(
            "- TOP\n"
            "  id:: 11111111-1111-1111-1111-111111111111\n"
            "\t- CHILD\n"
            "    - FIRST\n",
            encoding="utf-8",
        )
        (pages / "仅目录页.md").write_text(
            f"- {SENTINEL_CAT}\n  id:: 22222222-2222-2222-2222-222222222222\n",
            encoding="utf-8",
        )
        (pages / "敏感排除页.md").write_text(
            f"- {SENTINEL_EXCL}\n  id:: 33333333-3333-3333-3333-333333333333\n",
            encoding="utf-8",
        )

        rules = ScopeRules(
            core_pages=["核心原则"],
            progressive_pages=["深层规则"],
            catalog_only_pages=["仅目录页"],
            exclude_pages=["敏感排除页"],
        )

        g1 = parse_graph(graph, rules)
        expanded, deps, warnings = expand_text(g1.page_texts["核心原则"], g1.blocks_by_id)

        # Bug 1 assertions
        results["deep_grandchild_embedded"] = "FIRST" in expanded and "CHILD" in expanded
        # Plain ref vs embed distinction: first line must NOT include CHILD/FIRST
        first_line = expanded.splitlines()[0]
        results["plain_ref_no_descendants"] = "TOP" in first_line and "CHILD" not in first_line and "FIRST" not in first_line

        # Bug 2 assertions
        results["catalog_only_blocked"] = (
            "仅目录页" in g1.catalog
            and "仅目录页" in g1.catalog_only_pages
            and "仅目录页" not in g1.page_texts
            and SENTINEL_CAT not in expanded
        )
        results["exclude_blocked"] = (
            "敏感排除页" not in g1.catalog
            and "敏感排除页" in g1.excluded_pages
            and SENTINEL_EXCL not in expanded
        )

        fp1 = compute_page_fingerprint(g1.page_texts["核心原则"], deps, g1.blocks_by_id)

        # Modify grandchild FIRST -> SECOND
        deep_path = pages / "深层规则.md"
        deep_path.write_text(deep_path.read_text(encoding="utf-8").replace("FIRST", "SECOND"), encoding="utf-8")
        g2 = parse_graph(graph, rules)
        fp2 = compute_page_fingerprint(g2.page_texts["核心原则"], deps, g2.blocks_by_id)
        results["grandchild_edit_changes_fp"] = (fp1 != fp2)

        # Truncation & depth limit check
        long_text = "x" * 200
        _, _, trunc_warn = expand_text(long_text, {}, max_chars=50)
        results["truncation_warning"] = any(w.startswith("truncated:") for w in trunc_warn)

        # Cycle check
        (pages / "循环页.md").write_text(
            "- A\n  id:: aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa\n  - {{embed ((aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa))}}\n",
            encoding="utf-8",
        )
        rules_cyc = ScopeRules(core_pages=["循环页"])
        g_cyc = parse_graph(graph, rules_cyc)
        _, _, cyc_warn = expand_text("{{embed ((aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa))}}", g_cyc.blocks_by_id)
        results["cycle_warning"] = any(w.startswith("cycle:") for w in cyc_warn)

        # Store persistence, actual skip_if_unchanged, DB reopen, correction preservation, scope downgrade
        gid = compute_graph_id(graph)
        conn = open_store(paths.state_db)
        results["initial_should_distill"] = should_distill(conn, gid, "核心原则", fp2)
        upsert_page_state(conn, gid, "核心原则", "core", fp2, "fresh", "summary_v1")
        save_manual_correction(conn, gid, "核心原则", "人工纠正：保持耐心等待结构确认")
        results["unchanged_skips_task"] = not should_distill(conn, gid, "核心原则", fp2)
        conn.close()

        # Reopen DB after restart
        conn2 = open_store(paths.state_db)
        results["db_reopen_skips_unchanged"] = not should_distill(conn2, gid, "核心原则", fp2)
        upsert_page_state(conn2, gid, "核心原则", "core", "new_fp_999", "fresh", "summary_v2")
        results["correction_survives_reopen_and_update"] = (
            get_manual_correction(conn2, gid, "核心原则") == ("人工纠正：保持耐心等待结构确认", False)
        )
        invalidate_for_scope_change(conn2, gid, "核心原则", "catalog_only")
        row = conn2.execute(
            "SELECT status, machine_summary FROM catalog_state WHERE graph_id=? AND page=?",
            (gid, "核心原则"),
        ).fetchone()
        results["scope_downgrade_clears_summary"] = (row == ("catalog_only", None))
        conn2.close()

        # Sentinel check in raw SQLite bytes
        db_bytes = paths.state_db.read_bytes()
        results["sentinels_not_in_sqlite"] = (
            SENTINEL_EXCL.encode("utf-8") not in db_bytes
            and SENTINEL_CAT.encode("utf-8") not in db_bytes
        )

        # Scale benchmark: 1,000 synthetic pages
        scale_graph = tmp_path / "scale_graph"
        scale_pages = scale_graph / "pages"
        scale_pages.mkdir(parents=True)
        for i in range(1000):
            (scale_pages / f"note_{i:04d}.md").write_text(f"- 标题 {i}\n  - 内容 {i}\n", encoding="utf-8")
        scale_rules = ScopeRules(core_pages=[f"note_{i:04d}" for i in range(50)])
        t0 = time.perf_counter()
        sg = parse_graph(scale_graph, scale_rules)
        scan_ms = (time.perf_counter() - t0) * 1000
        metrics["scale_files"] = 1000
        metrics["scale_body_loaded"] = len(sg.page_texts)
        metrics["scale_catalog_only"] = len(sg.catalog_only_pages)
        metrics["scale_scan_ms"] = round(scan_ms, 2)
        results["scale_1000_scope_respected"] = (len(sg.page_texts) == 50 and len(sg.catalog_only_pages) == 950)

    all_ok = all(results.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": results, "metrics": metrics}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p1_tests()
