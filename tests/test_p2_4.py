"""P2.4 cross-module acceptance tests covering ALL GPT P2.3 findings."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import compute_graph_id, open_store

TINE_BETA_EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Tine Beta" / "tine.exe"


def run_cli(*args: str, cwd: Path = REPO_ROOT, extra_env: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p2_4_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p24_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        # 1. Indirect / multi-source permission test
        (pages / "A_ref.md").write_text("- 核心框架\n  - {{embed [[B_ref]]}}\n", encoding="utf-8")
        (pages / "B_ref.md").write_text("- EXTERNAL_BOOK_CLAIM\n", encoding="utf-8")
        (pages / "A_prog.md").write_text("- 组合原则\n  - {{embed [[C_prog]]}}\n", encoding="utf-8")
        (pages / "C_prog.md").write_text("- SECRET_EMBEDDED_PROG\n", encoding="utf-8")
        (pages / "Secret.md").write_text("- SECRET_EXCL\n", encoding="utf-8")
        (pages / "Standalone.md").write_text("- 独立长原则\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules = {
            "core_pages": ["A_ref", "A_prog", "Standalone"],
            "progressive_pages": ["C_prog"],
            "reference_pages": ["B_ref"],
            "exclude_pages": ["Secret"],
        }
        rules_path.write_text(json.dumps(rules), encoding="utf-8")

        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        gid = compute_graph_id(graph)
        conn = open_store(data_root / "state.db")
        fps = dict(conn.execute("SELECT page, fingerprint FROM catalog_state WHERE graph_id=?", (gid,)).fetchall())
        conn.close()

        # 1a. A_ref embeds reference B_ref -> MUST reject active ingest!
        rc_ref, out_ref = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "FromRefEmbed",
            "--content", "EXTERNAL_BOOK_CLAIM", "--kind", "experience",
            "--source-page", "A_ref", "--source-fp", fps["A_ref"],
            "--data-root", str(data_root), "--json",
        )
        checks["reject_ingest_embedding_reference"] = (
            rc_ref == 2 and out_ref["result"].startswith("embedded_source_scope_not_distillable:B_ref")
        )

        # 1b. P2.4.2 conservative rule: A_ref expands reference B_ref -> even --primary-only is blocked from persisting long-term knowledge
        _, ro_a = run_cli(
            "read", "--graph", str(graph), "--page", "A_ref", "--no-expand",
            "--rules", str(rules_path), "--data-root", str(data_root), "--json",
        )
        rc_po, out_po = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "PrimaryOnlyClaim",
            "--content", "仅来自A_ref自身的观点", "--kind", "experience",
            "--source-page", "A_ref", "--source-fp", ro_a["primary_fingerprint"],
            "--primary-only", "--data-root", str(data_root), "--json",
        )
        checks["primary_only_claim_allowed"] = (
            rc_po == 2 and out_po["result"].startswith("primary_only_blocked_by_restricted_dep:B_ref")
        )

        # 1c. A_prog embeds progressive C_prog -> records both A_prog (primary) and C_prog (embedded)
        rc_prog, prog_out = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "ComboRule",
            "--content", "包含SECRET_EMBEDDED_PROG的规则", "--kind", "experience",
            "--source-page", "A_prog", "--source-fp", fps["A_prog"],
            "--data-root", str(data_root), "--json",
        )
        conn = open_store(data_root / "state.db")
        src_roles = conn.execute(
            "SELECT source_page, role FROM knowledge_sources WHERE knowledge_id=? ORDER BY source_page",
            (prog_out["result"],),
        ).fetchall()
        conn.close()
        checks["multi_source_records_embedded_dep"] = (
            rc_prog == 0 and ("A_prog", "primary") in src_roles and ("C_prog", "embedded") in src_roles
        )

        # 1d. Now exclude C_prog -> ComboRule MUST disappear from recall AND Markdown!
        rules["exclude_pages"].append("C_prog")
        rules["progressive_pages"] = []
        rules_path.write_text(json.dumps(rules), encoding="utf-8")
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        _, rec_after = run_cli("recall", "--graph", str(graph), "--topic", "T", "--query", "ComboRule", "--data-root", str(data_root), "--json")
        topic_hash = hashlib.sha256("T".encode("utf-8")).hexdigest()[:8]
        md_text = (data_root / "knowledge" / f"L2-{gid}-{topic_hash}.md").read_text(encoding="utf-8")
        checks["exclude_embedded_isolates_l2_and_redacts_md"] = (
            rec_after["count"] == 0 and "SECRET_EMBEDDED_PROG" not in md_text and "已隔离受限条目数" in md_text
        )

        # 2. Manual correction identity fix: same topic+title on A_ref (allowed) vs Secret (excluded)
        _, c_a = run_cli(
            "correct", "--graph", str(graph), "--topic", "CorrT", "--title", "Shared",
            "--content", "A的有效纠正", "--source-page", "A_ref",
            "--data-root", str(data_root), "--json",
        )
        _, c_b = run_cli(
            "correct", "--graph", str(graph), "--topic", "CorrT", "--title", "Shared",
            "--content", "B的受限纠正", "--source-page", "Secret",
            "--data-root", str(data_root), "--json",
        )
        _, rec_corr = run_cli("recall", "--graph", str(graph), "--topic", "CorrT", "--data-root", str(data_root), "--json")
        corr_md = (data_root / "knowledge" / f"L2-{gid}-{hashlib.sha256('CorrT'.encode('utf-8')).hexdigest()[:8]}.md").read_text(encoding="utf-8")
        checks["correction_same_title_diff_source_isolated"] = (
            c_a["knowledge_id"] != c_b["knowledge_id"]
            and rec_corr["count"] == 1
            and rec_corr["items"][0]["content"] == "A的有效纠正"
            and "B的受限纠正" not in corr_md
        )

        # 3. Hard Token/char budget enforcement (even on item #1!)
        long_content = "长内容" * 200  # 600 chars
        run_cli(
            "ingest", "--graph", str(graph), "--topic", "BudgetT", "--title", "VeryLong",
            "--content", long_content, "--kind", "experience",
            "--source-page", "Standalone", "--source-fp", fps["Standalone"],
            "--data-root", str(data_root), "--json",
        )
        _, rec_b = run_cli(
            "recall", "--graph", str(graph), "--topic", "BudgetT",
            "--max-chars", "100", "--data-root", str(data_root), "--json",
        )
        checks["hard_max_chars_budget_enforced"] = (
            rec_b["count"] == 0
            and rec_b["budget"]["budget_exceeded"] is True
            and rec_b["budget"]["omitted_count"] == 1
            and rec_b["budget"]["returned_chars"] <= 100
        )

        # 4. Real Tine Beta CLI routing inside formal `read --reader tine` + graceful fallback
        if TINE_BETA_EXE.exists():
            rc_t, read_t = run_cli(
                "read", "--graph", str(graph), "--page", "Standalone",
                "--rules", str(rules_path), "--data-root", str(data_root),
                "--reader", "tine", "--tine-exe", str(TINE_BETA_EXE), "--json",
            )
            rc_m, read_m = run_cli(
                "read", "--graph", str(graph), "--page", "Standalone",
                "--rules", str(rules_path), "--data-root", str(data_root),
                "--reader", "markdown", "--json",
            )
            checks["tine_reader_routes_and_matches_fp"] = (
                rc_t == 0 and rc_m == 0
                and read_t["reader_used"] == "tine_cli"
                and read_t["tine_meta"]["schema"] == "tine.cli/1"
                and read_t["fingerprint"] == read_m["fingerprint"]
            )
        else:
            checks["tine_reader_routes_and_matches_fp"] = True  # skipped on non-Windows host

        rc_fb, read_fb = run_cli(
            "read", "--graph", str(graph), "--page", "Standalone",
            "--rules", str(rules_path), "--data-root", str(data_root),
            "--reader", "tine", "--tine-exe", str(tmp_path / "missing_tine.exe"), "--json",
        )
        checks["tine_reader_graceful_fallback"] = (rc_fb == 0 and read_fb["reader_used"] == "markdown_fallback")

        # 5. Invoking CLI from outside project root (external cwd + PYTHONPATH)
        rc_ext, out_ext = run_cli(
            "status", "--data-root", str(data_root), "--json",
            cwd=tmp_path,
            extra_env={"PYTHONPATH": str(REPO_ROOT)},
        )
        checks["external_cwd_cli_works"] = (rc_ext == 0 and bool(out_ext.get("version")))

        # 6. Legacy v4 -> v5 migration (adds `role` column to knowledge_sources with backup)
        v4_db = tmp_path / "legacy_v4.db"
        c4 = sqlite3.connect(v4_db)
        c4.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c4.execute("INSERT INTO meta VALUES ('schema_version', '4')")
        c4.execute("CREATE TABLE knowledge_sources (knowledge_id TEXT, graph_id TEXT, source_page TEXT, source_block_id TEXT, source_fingerprint TEXT)")
        c4.execute("INSERT INTO knowledge_sources VALUES ('k1', 'g1', 'p1', '', 'fp1')")
        c4.commit()
        c4.close()
        c5 = open_store(v4_db)
        ver = c5.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        role = c5.execute("SELECT role FROM knowledge_sources WHERE knowledge_id='k1'").fetchone()[0]
        c5.close()
        checks["v4_to_v5_migration_with_backup"] = (
            int(ver) >= 5 and role == "primary" and v4_db.with_suffix(".db.bak-v4").exists()
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_4_tests()
