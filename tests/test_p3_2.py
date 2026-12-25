"""P3.2 regression tests: independent primary-evidence candidates, candidate recall partition,
scan self-poisoning stale fix, PageIndex caching, and read-batch (zero private data).
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import open_store


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_2_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph = root / "graph"
        (graph / "pages" / "sub").mkdir(parents=True)

        # PageA: core, contains unresolved ref + image + embeds PageB (core)
        (graph / "pages" / "PageA.md").write_text(
            "- Core A independent rule\n  - {{embed ((22222222-2222-2222-2222-222222222222))}}\n  - ((99999999-9999-9999-9999-999999999999))\n  - ![img](../assets/chart.png)\n",
            encoding="utf-8",
        )
        # PageB: core, referenced by PageA
        (graph / "pages" / "PageB.md").write_text(
            "- Core B\n  id:: 22222222-2222-2222-2222-222222222222\n  - B text\n",
            encoding="utf-8",
        )
        # PageR: core, embeds RefOnly (reference) -> MUST block even independent-primary-evidence!
        (graph / "pages" / "PageR.md").write_text(
            "- Core R\n  - ((33333333-3333-3333-3333-333333333333))\n",
            encoding="utf-8",
        )
        (graph / "pages" / "RefOnly.md").write_text(
            "- REF_SECRET\n  id:: 33333333-3333-3333-3333-333333333333\n",
            encoding="utf-8",
        )
        # Clean page for normal formal item
        (graph / "pages" / "sub" / "CleanSub.md").write_text("- Clean independent note\n", encoding="utf-8")

        rules_file = root / "rules.json"
        rules_file.write_text(
            json.dumps({
                "core_pages": ["PageA", "PageB", "PageR", "CleanSub"],
                "reference_pages": ["RefOnly"],
            }),
            encoding="utf-8",
        )

        run_cli("graph-add", "--path", str(graph), "--name", "G", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", str(rules_file), "--data-root", str(data_root), "--json")
        rc_s1, s1 = run_cli("scan", "--data-root", str(data_root), "--json")

        # Edit PageB & re-scan: PageA depends on PageB and IS re-read in Pass 2/3 -> must NOT become self-poisoned `stale`!
        (graph / "pages" / "PageB.md").write_text(
            "- Core B updated\n  id:: 22222222-2222-2222-2222-222222222222\n  - B text v2\n",
            encoding="utf-8",
        )
        (graph / "pages" / "PageA.md").write_text(
            "- Core A independent rule v2\n  - {{embed ((22222222-2222-2222-2222-222222222222))}}\n  - ((99999999-9999-9999-9999-999999999999))\n  - ![img](../assets/chart.png)\n",
            encoding="utf-8",
        )
        run_cli("scan", "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        gid = str(s1["graph_id"])
        st_a = conn.execute("SELECT status, primary_fingerprint, completeness FROM catalog_state WHERE graph_id=? AND page='PageA'", (gid,)).fetchone()
        conn.close()
        checks["scan_does_not_self_poison_reread_dependent_stale"] = (
            rc_s1 == 0 and st_a is not None and st_a[0] == "pending" and st_a[2] == "partial"
        )

        # Read uses cached index cleanly
        _, rd_a = run_cli("read", "--page", "PageA", "--no-expand", "--data-root", str(data_root), "--json")
        pfp_a = str(rd_a["primary_fingerprint"])
        _, rd_r = run_cli("read", "--page", "PageR", "--no-expand", "--data-root", str(data_root), "--json")
        pfp_r = str(rd_r["primary_fingerprint"])
        _, rd_c = run_cli("read", "--page", "CleanSub", "--no-expand", "--data-root", str(data_root), "--json")
        pfp_c = str(rd_c["primary_fingerprint"])
        checks["read_uses_page_index_cache"] = (rd_a.get("index_source") == "cache" and rd_c.get("index_source") == "cache")

        # read-batch reads multiple pages in one process with cached index
        rc_rb, rb_out = run_cli("read-batch", "--pages", "PageA", "CleanSub", "RefOnly", "--no-expand", "--data-root", str(data_root), "--json")
        rb_map = {r["page"]: r for r in (rb_out.get("results") or [])}
        checks["read_batch_works_and_preserves_scope"] = (
            rc_rb == 0
            and rb_out.get("index_source") == "cache"
            and rb_map["PageA"]["ok"] is True
            and rb_map["CleanSub"]["ok"] is True
            and rb_map["RefOnly"]["ok"] is True
        )

        # Add duplicate PageA in sub/ -> --fresh-index detects collision immediately!
        dup_a = graph / "pages" / "sub" / "PageA.md"
        dup_a.write_text("- Duplicate\n", encoding="utf-8")
        rc_fr, out_fr = run_cli("read", "--page", "PageA", "--fresh-index", "--no-expand", "--data-root", str(data_root), "--json")
        dup_a.unlink()
        run_cli("read", "--page", "PageA", "--fresh-index", "--no-expand", "--data-root", str(data_root), "--json")
        checks["fresh_index_detects_collision"] = (rc_fr == 2 and out_fr.get("status") == "ambiguous")

        # Strictly blocked WITHOUT --independent-primary-evidence
        rc_blk1, out_blk1 = run_cli(
            "ingest", "--topic", "T", "--title", "CandA", "--content", "Should fail without flag",
            "--kind", "candidate", "--source-page", "PageA", "--source-fp", pfp_a,
            "--primary-only", "--data-root", str(data_root), "--json",
        )
        # Strictly blocked for non-candidate (`experience`) EVEN WITH flag
        rc_blk2, _ = run_cli(
            "ingest", "--topic", "T", "--title", "ExpA", "--content", "Should fail non-candidate",
            "--kind", "experience", "--source-page", "PageA", "--source-fp", pfp_a,
            "--primary-only", "--independent-primary-evidence", "--data-root", str(data_root), "--json",
        )
        # Strictly blocked if content contains expanded marker
        rc_blk3, out_blk3 = run_cli(
            "ingest", "--topic", "T", "--title", "LeakedMarker", "--content", "Contains [REF from Other] leak",
            "--kind", "candidate", "--source-page", "PageA", "--source-fp", pfp_a,
            "--primary-only", "--independent-primary-evidence", "--data-root", str(data_root), "--json",
        )
        # Strictly blocked if known `reference` dependency exists (PageR -> RefOnly)
        rc_blk4, out_blk4 = run_cli(
            "ingest", "--topic", "T", "--title", "RefDep", "--content", "PageR claim",
            "--kind", "candidate", "--source-page", "PageR", "--source-fp", pfp_r,
            "--primary-only", "--independent-primary-evidence", "--data-root", str(data_root), "--json",
        )
        # Strictly blocked on wrong fingerprint
        rc_blk5, _ = run_cli(
            "ingest", "--topic", "T", "--title", "BadFP", "--content", "Wrong fp",
            "--kind", "candidate", "--source-page", "PageA", "--source-fp", "0000000000000000",
            "--primary-only", "--independent-primary-evidence", "--data-root", str(data_root), "--json",
        )
        checks["hard_boundaries_enforced"] = (
            rc_blk1 == 2 and "incomplete" in str(out_blk1.get("result", ""))
            and rc_blk2 == 2
            and rc_blk3 == 2 and "expanded_markers" in str(out_blk3.get("result", ""))
            and rc_blk4 == 2 and "restricted_dep" in str(out_blk4.get("result", ""))
            and rc_blk5 == 2
        )

        # Controlled independent primary-evidence candidate succeeds on PageA!
        rc_ok1, ok1 = run_cli(
            "ingest", "--topic", "T", "--title", "CandA", "--content", "Independent primary rule from A",
            "--kind", "candidate", "--source-page", "PageA", "--source-fp", pfp_a,
            "--primary-only", "--independent-primary-evidence",
            "--unverified-notes", "images_unread:1",
            "--agent", "gemini", "--data-root", str(data_root), "--json",
        )
        # Duplicate submit by codex is idempotent!
        rc_ok2, ok2 = run_cli(
            "ingest", "--topic", "T", "--title", "CandA", "--content", "Independent primary rule from A",
            "--kind", "candidate", "--source-page", "PageA", "--source-fp", pfp_a,
            "--primary-only", "--independent-primary-evidence",
            "--unverified-notes", "images_unread:1",
            "--agent", "codex", "--data-root", str(data_root), "--json",
        )
        # Also write one formal experience on CleanSub
        run_cli(
            "ingest", "--topic", "T", "--title", "FormalClean", "--content", "Formal clean item",
            "--kind", "experience", "--source-page", "CleanSub", "--source-fp", pfp_c,
            "--agent", "gemini", "--data-root", str(data_root), "--json",
        )

        # Default recall MUST NOT include candidate; --include-candidates MUST partition cleanly!
        _, rec_def = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        _, rec_inc = run_cli("recall", "--topic", "T", "--include-candidates", "--data-root", str(data_root), "--json")
        _, rec_only = run_cli("recall", "--topic", "T", "--candidates-only", "--data-root", str(data_root), "--json")
        cand_list = rec_inc.get("candidates") or []
        checks["candidate_persist_idempotent_and_recall_partitioned"] = (
            rc_ok1 == 0
            and rc_ok2 == 0
            and ok1.get("result") == ok2.get("result")
            and rec_def.get("count") == 1
            and "candidates" not in rec_def
            and rec_inc.get("count") == 1
            and rec_inc.get("candidate_count") == 1
            and cand_list[0].get("evidence_scope") == "independent_primary_partial_page"
            and cand_list[0].get("created_by") == "gemini"
            and "images_unread:1" in (cand_list[0].get("unverified_notes") or [])
            and any("unresolved_refs_not_used" in n for n in (cand_list[0].get("unverified_notes") or []))
            and rec_only.get("count") == 0
            and rec_only.get("candidate_count") == 1
        )

        # Revoking PageA hides candidate from BOTH recall --include-candidates AND L2 Markdown!
        rules_excl = root / "rules_excl.json"
        rules_excl.write_text(json.dumps({"core_pages": ["CleanSub"], "exclude_pages": ["PageA"]}), encoding="utf-8")
        run_cli("rules-set", "--rules", str(rules_excl), "--data-root", str(data_root), "--json")
        _, rec_rev = run_cli("recall", "--topic", "T", "--include-candidates", "--data-root", str(data_root), "--json")
        l2_txt = "\n".join(p.read_text(encoding="utf-8") for p in (data_root / "knowledge").glob("L2-*.md"))
        checks["revocation_hides_candidate_everywhere"] = (
            rec_rev.get("candidate_count") == 0
            and "Independent primary rule from A" not in l2_txt
        )

        # Legacy v7 -> v8 migration adds columns & creates .bak-v7
        v7_db = root / "legacy_v7.db"
        c7 = sqlite3.connect(v7_db)
        c7.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c7.execute("INSERT INTO meta VALUES ('schema_version', '7')")
        c7.execute(
            """CREATE TABLE knowledge_items (
                knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL,
                title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL,
                status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]',
                exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL,
                created_by TEXT NOT NULL DEFAULT 'unknown', updated_by TEXT NOT NULL DEFAULT 'unknown',
                updated_at TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1,
                supersedes_id TEXT NOT NULL DEFAULT ''
            )"""
        )
        c7.execute("INSERT INTO knowledge_items VALUES ('k7','g1','T','Old','Body','experience','active','[]','[]','2026-01-01','gemini','gemini','2026-01-01',1,'')")
        c7.commit()
        c7.close()
        c8 = open_store(v7_db)
        ver = c8.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        row_v8 = c8.execute("SELECT evidence_scope, unverified_notes_json FROM knowledge_items WHERE knowledge_id='k7'").fetchone()
        c8.close()
        checks["v7_to_v8_migration_with_backup"] = (
            int(ver) >= 8
            and row_v8 == ("full", "[]")
            and v7_db.with_suffix(".db.bak-v7").exists()
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
