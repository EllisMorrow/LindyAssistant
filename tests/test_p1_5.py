"""P1.5 comprehensive regression, CLI closed-loop, and scale benchmarks."""
from __future__ import annotations

import json
import sqlite3
import subprocess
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
    open_store,
    save_manual_correction,
    upsert_page_state,
)


def run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p1_5_tests() -> None:
    checks: dict[str, bool] = {}
    metrics: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p15_测试 空格_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "长期数据"
        paths = resolve_paths(data_root_override=data_root, cache_root_override=tmp_path / "缓存")
        graph = tmp_path / "graph"
        pages = graph / "pages"
        journals = graph / "journals"
        pages.mkdir(parents=True)
        journals.mkdir(parents=True)

        # 1. GPT critical bug: multi-line continuation text on embedded block
        (pages / "A.md").write_text(
            "- 入口引用\n  - {{embed ((11111111-1111-1111-1111-111111111111))}}\n"
            "  - {{embed [[B]]}}\n",
            encoding="utf-8",
        )
        (pages / "B.md").write_text(
            "- rule\n"
            "  id:: 11111111-1111-1111-1111-111111111111\n"
            "  FIRST\n"
            "  - {{embed ((22222222-2222-2222-2222-222222222222))}}\n",
            encoding="utf-8",
        )
        (pages / "C.md").write_text(
            "- leaf\n"
            "  id:: 22222222-2222-2222-2222-222222222222\n"
            "  - CHILD\n"
            "    - GRAND_ONE\n",
            encoding="utf-8",
        )
        (journals / "2026_12_23.md").write_text("- 今日日志观察\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules_data = {"core_pages": ["A", "B", "C", "journals/2026_12_23"]}
        rules_path.write_text(json.dumps(rules_data, ensure_ascii=False), encoding="utf-8")

        # Initial parse & continuation check
        g1 = parse_graph(graph, ScopeRules.from_dict(rules_data))
        exp1, deps1, _ = expand_text(g1.page_texts["A"], g1.blocks_by_id, g1.page_texts)
        fp1 = compute_page_fingerprint(g1.page_texts["A"], deps1, g1.blocks_by_id, g1.page_texts)
        checks["multiline_continuation_read"] = "FIRST" in exp1
        checks["page_embed_read"] = "[PAGE_EMBED from B]" in exp1
        checks["journal_loaded"] = "journals/2026_12_23" in g1.page_texts

        # Modify continuation line FIRST -> SECOND
        b_path = pages / "B.md"
        b_path.write_text(b_path.read_text(encoding="utf-8").replace("FIRST", "SECOND"), encoding="utf-8")
        g2 = parse_graph(graph, ScopeRules.from_dict(rules_data))
        exp2, deps2, _ = expand_text(g2.page_texts["A"], g2.blocks_by_id, g2.page_texts)
        fp2 = compute_page_fingerprint(g2.page_texts["A"], deps2, g2.blocks_by_id, g2.page_texts)
        checks["multiline_edit_changes_output_and_fp"] = ("SECOND" in exp2 and "FIRST" not in exp2 and fp1 != fp2)

        # 2. Formal CLI scan + transitive reverse-dependency invalidation on scope downgrade
        rc, out_scan = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        checks["cli_scan_ok"] = (rc == 0 and out_scan.get("ok") is True and out_scan.get("body_loaded_count") == 4)

        conn = open_store(paths.state_db)
        gid = compute_graph_id(graph)
        # Mark A, B, C as fresh with machine summaries + manual correction on C
        upsert_page_state(conn, gid, "A", "core", fp2, "fresh", "summary_A_with_C")
        upsert_page_state(conn, gid, "B", "core", "fp_b", "fresh", "summary_B_with_C")
        upsert_page_state(conn, gid, "C", "core", "fp_c", "fresh", "summary_C_secret")
        save_manual_correction(conn, gid, "C", "C的人工纠正")
        conn.close()

        # Downgrade C to exclude and re-run formal CLI scan
        rules_data["exclude_pages"] = ["C"]
        rules_path.write_text(json.dumps(rules_data, ensure_ascii=False), encoding="utf-8")
        rc2, out_scan2 = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(paths.state_db)
        row_c = conn.execute("SELECT status FROM catalog_state WHERE graph_id=? AND page='C'", (gid,)).fetchone()
        row_b = conn.execute("SELECT status, machine_summary FROM catalog_state WHERE graph_id=? AND page='B'", (gid,)).fetchone()
        row_a = conn.execute("SELECT status, machine_summary FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        corr_c = get_manual_correction(conn, gid, "C")
        conn.close()

        checks["cli_downgrade_purges_c"] = (rc2 == 0 and row_c is None and out_scan2.get("invalidated_count", 0) >= 1)
        checks["cli_downgrade_invalidates_direct_dep_b"] = (row_b == ("stale", None))
        checks["cli_downgrade_invalidates_transitive_dep_a"] = (row_a == ("stale", None))
        checks["correction_preserved_and_isolated"] = (corr_c == ("C的人工纠正", True))

        # 3. Multi-graph same-name page isolation
        graph2 = tmp_path / "graph2"
        (graph2 / "pages").mkdir(parents=True)
        (graph2 / "pages" / "A.md").write_text("- graph2 A\n", encoding="utf-8")
        gid2 = compute_graph_id(graph2)
        conn = open_store(paths.state_db)
        upsert_page_state(conn, gid2, "A", "core", "fp_g2_a", "fresh", "summary_g2_A")
        row_g1_a = conn.execute("SELECT machine_summary FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        row_g2_a = conn.execute("SELECT machine_summary FROM catalog_state WHERE graph_id=? AND page='A'", (gid2,)).fetchone()
        conn.close()
        checks["multi_graph_isolation"] = (row_g1_a == (None,) and row_g2_a == ("summary_g2_A",))

        # 4. Invalid graph path rejected without crashing or wiping DB
        rc_bad, bad_out = run_cli("scan", "--graph", str(tmp_path / "nonexistent_graph"), "--data-root", str(data_root), "--json")
        checks["invalid_graph_rejected"] = (rc_bad == 2 and bad_out.get("ok") is False)

        # 5. Future schema_version safely refused
        fut_db = tmp_path / "future.db"
        fconn = sqlite3.connect(fut_db)
        fconn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        fconn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '999')")
        fconn.commit()
        fconn.close()
        try:
            open_store(fut_db)
            checks["future_schema_refused"] = False
        except RuntimeError:
            checks["future_schema_refused"] = True

        # 6. Duplicate block UUID warning
        (pages / "Dup.md").write_text("- x\n  id:: dddddddd-dddd-dddd-dddd-dddddddddddd\n- y\n  id:: dddddddd-dddd-dddd-dddd-dddddddddddd\n", encoding="utf-8")
        g_dup = parse_graph(graph, ScopeRules(core_pages=["Dup"]))
        checks["duplicate_id_warning"] = any(w.startswith("duplicate_id:") for w in g_dup.warnings)

        # 7. Scale benchmarks: 1,000 and 10,000 synthetic files
        for count in (1000, 10000):
            s_graph = tmp_path / f"scale_{count}"
            s_pages = s_graph / "pages"
            s_pages.mkdir(parents=True)
            for i in range(count):
                (s_pages / f"n_{i:05d}.md").write_text(f"- t {i}\n  - c {i}\n", encoding="utf-8")
            s_rules = ScopeRules(core_pages=[f"n_{i:05d}" for i in range(50)])
            t0 = time.perf_counter()
            sg = parse_graph(s_graph, s_rules)
            ms = round((time.perf_counter() - t0) * 1000, 2)
            metrics[f"scale_{count}_ms"] = ms
            metrics[f"scale_{count}_body_loaded"] = len(sg.page_texts)
            metrics[f"scale_{count}_catalog_only"] = len(sg.catalog_only_pages)
            checks[f"scale_{count}_respected"] = (len(sg.page_texts) == 50 and len(sg.catalog_only_pages) == count - 50)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks, "metrics": metrics}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p1_5_tests()
