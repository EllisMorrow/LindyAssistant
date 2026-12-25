"""P3.3.2 regression tests: knowledge revision consistency, mandatory expected_rev, and short-ID guard.

Zero private data. Uses isolated synthetic data and real concurrent subprocesses.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"

sys.path.insert(0, str(REPO_ROOT))
from lindy_assistant.store import open_store  # noqa: E402


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def _write_json(path: Path, obj: object) -> str:
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _db_snapshot(db_path: Path) -> tuple[int, list[tuple[str, int, str]]]:
    conn = open_store(db_path)
    try:
        rows = conn.execute(
            "SELECT knowledge_id, revision, content FROM knowledge_items ORDER BY knowledge_id"
        ).fetchall()
        return len(rows), [(r[0], int(r[1]), r[2]) for r in rows]
    finally:
        conn.close()


def _md_concat(data_root: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((data_root / "knowledge").glob("L2-*.md")))


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_3_2_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        data_other = root / "data_other"
        graph = root / "graph"
        graph2 = root / "graph2"
        (graph / "pages").mkdir(parents=True)
        (graph2 / "pages").mkdir(parents=True)

        blk_a1 = "11111111-1111-4111-8111-111111111111"
        blk_a2 = "22222222-2222-4222-8222-222222222222"
        blk_b1 = "33333333-3333-4333-8333-333333333333"

        p_a = graph / "pages" / "PageA.md"
        p_b = graph / "pages" / "PageB.md"
        p_s = graph / "pages" / "PageSingle.md"
        p_a.write_text(f"- 主论点\n  id:: {blk_a1}\n- 另一块\n  id:: {blk_a2}\n", encoding="utf-8")
        p_b.write_text(f"- 补充依据\n  id:: {blk_b1}\n", encoding="utf-8")
        p_s.write_text("- 单来源笔记\n", encoding="utf-8")

        (graph2 / "pages" / "OtherA.md").write_text("- 图谱2内容\n", encoding="utf-8")

        rf = _write_json(root / "rules.json", {"core_pages": ["PageA", "PageB", "PageSingle"]})
        rf2 = _write_json(root / "rules2.json", {"core_pages": ["OtherA"]})
        run_cli("graph-add", "--path", str(graph), "--name", "G1", "--default", "--data-root", str(data_root), "--json")
        run_cli("graph-add", "--path", str(graph2), "--name", "G2", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--graph", "G1", "--rules", rf, "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--graph", "G2", "--rules", rf2, "--data-root", str(data_root), "--json")
        run_cli("scan", "--graph", "G1", "--data-root", str(data_root), "--json")
        run_cli("scan", "--graph", "G2", "--data-root", str(data_root), "--json")

        def _fp(gname: str, pg: str) -> str:
            _, rd = run_cli("read", "--graph", gname, "--page", pg, "--data-root", str(data_root), "--json")
            return str(rd["fingerprint"])

        fp_a = _fp("G1", "PageA")
        fp_b = _fp("G1", "PageB")
        fp_s = _fp("G1", "PageSingle")
        fp_o = _fp("G2", "OtherA")

        ev_b = _write_json(root / "ev_b.json", [{"page": "PageB", "block_id": blk_b1, "fp": fp_b, "role": "supporting"}])

        # Create multi-evidence knowledge (rev 1 -> revise to rev 2)
        rc_c1, out_c1 = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "初版结论", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--conditions", "条件1", "--exceptions", "例外1",
            "--unverified-notes", "备注1",
            "--evidence-file", ev_b, "--agent", "gemini",
            "--data-root", str(data_root), "--json",
        )
        assert rc_c1 == 0
        kid = str(out_c1["result"])
        assert len(kid) == 36

        rc_r2, _ = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "第2版结论", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--revise-id", kid, "--expected-rev", "1", "--agent", "codex",
            "--data-root", str(data_root), "--json",
        )
        assert rc_r2 == 0
        snap_r2 = _db_snapshot(data_root / "state.db")
        md_r2 = _md_concat(data_root)

        # 1. GPT REPRO #1: omitting --expected-rev MUST be rejected & leave DB/MD untouched
        rc_norev, out_norev = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "无版本号覆盖", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--revise-id", kid, "--agent", "gemini",
            "--data-root", str(data_root), "--json",
        )
        checks["missing_expected_rev_rejected"] = (
            rc_norev == 2
            and out_norev.get("result") == "expected_rev_required_for_revision"
            and _db_snapshot(data_root / "state.db") == snap_r2
            and _md_concat(data_root) == md_r2
        )

        # 2. Stale --expected-rev rejected
        rc_stale, out_stale = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "旧版本覆盖", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--revise-id", kid, "--expected-rev", "1", "--agent", "gemini",
            "--data-root", str(data_root), "--json",
        )
        checks["stale_expected_rev_rejected"] = (
            rc_stale == 2
            and str(out_stale.get("result", "")).startswith("revision_conflict:")
            and _db_snapshot(data_root / "state.db") == snap_r2
        )

        # 3. Valid revise with omitted evidence/conditions/exceptions/notes PRESERVES all of them!
        _, after_r2 = run_cli("recall", "--graph", "G1", "--id", kid, "--data-root", str(data_root), "--json")
        item_r2 = after_r2["items"][0]
        checks["omitted_fields_preserved_on_revision"] = (
            item_r2["revision"] == 2
            and len(item_r2["evidence"]) == 1
            and item_r2["evidence"][0]["source_page"] == "PageB"
            and item_r2["conditions"] == ["条件1"]
            and item_r2["exceptions"] == ["例外1"]
            and item_r2["unverified_notes"] == ["备注1"]
        )

        # 4. Changing primary while omitting --evidence-* MUST fail (don't blindly inherit!)
        rc_pchg, out_pchg = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "改主来源未确认证据", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a2, "--source-fp", fp_a,
            "--revise-id", kid, "--expected-rev", "2",
            "--data-root", str(data_root), "--json",
        )
        checks["primary_change_requires_explicit_evidence"] = (
            rc_pchg == 2
            and out_pchg.get("result") == "primary_changed_explicit_evidence_required"
            and _db_snapshot(data_root / "state.db") == snap_r2
        )

        # 5. GPT REPRO #2: 8-char short ID passed to --revise-id MUST be rejected (NO 8-char row created!)
        short_id = kid[:8]
        rc_short, out_short = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "短ID修订", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--revise-id", short_id, "--expected-rev", "2",
            "--data-root", str(data_root), "--json",
        )
        checks["short_id_revise_rejected_no_new_row"] = (
            rc_short == 2
            and out_short.get("result") == "revise_requires_full_id"
            and _db_snapshot(data_root / "state.db") == snap_r2
            and _md_concat(data_root) == md_r2
        )

        # 6. Nonexistent full UUID rejected with zero new rows
        rc_miss, out_miss = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "Ghost",
            "--content", "幽灵修订", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--revise-id", "99999999-9999-4999-8999-999999999999", "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        checks["nonexistent_uuid_revise_rejected"] = (
            rc_miss == 2
            and out_miss.get("result") == "revise_target_not_found"
            and _db_snapshot(data_root / "state.db") == snap_r2
        )

        # 7. Ambiguous short ID prefix rejected without writing
        conn = open_store(data_root / "state.db")
        gid1 = conn.execute("SELECT DISTINCT graph_id FROM catalog_state WHERE page='PageA'").fetchone()[0]
        for amb_id in ("aaaa0000-1111-4111-8111-111111111111", "aaaa0000-2222-4222-8222-222222222222"):
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at) VALUES (?, ?, 'T', 'Amb', 'C', 'experience', 'active', '2026-01-01')",
                (amb_id, gid1),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) VALUES (?, ?, 'PageA', '', ?, 'primary')",
                (amb_id, gid1, fp_a),
            )
        conn.commit()
        conn.close()
        snap_amb = _db_snapshot(data_root / "state.db")
        rc_amb, out_amb = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "Amb",
            "--content", "歧义修订", "--kind", "experience",
            "--source-page", "PageA", "--source-fp", fp_a,
            "--revise-id", "aaaa0000", "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        checks["ambiguous_short_id_revise_rejected"] = (
            rc_amb == 2
            and out_amb.get("result") == "ambiguous_revise_id_use_full_id"
            and _db_snapshot(data_root / "state.db") == snap_amb
        )

        # 8. Two independent subprocesses simultaneously revising expected_rev=2 -> EXACTLY 1 wins!
        def _race_rev(label: str) -> tuple[int, dict[str, object]]:
            return run_cli(
                "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
                "--content", f"并发修订-{label}", "--kind", "experience",
                "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
                "--revise-id", kid, "--expected-rev", "2", "--agent", label,
                "--data-root", str(data_root), "--json",
            )
        with ThreadPoolExecutor(max_workers=2) as ex:
            res_race = list(ex.map(_race_rev, ["agent_gemini", "agent_codex"]))
        ok_race = [r for r in res_race if r[0] == 0]
        bad_race = [r for r in res_race if r[0] == 2 and str(r[1].get("result", "")).startswith("revision_conflict:")]
        _, after_r3 = run_cli("recall", "--graph", "G1", "--id", kid, "--data-root", str(data_root), "--json")
        checks["concurrent_revision_only_one_wins"] = (
            len(ok_race) == 1
            and len(bad_race) == 1
            and after_r3["items"][0]["revision"] == 3
            and len(after_r3["items"][0]["evidence"]) == 1  # winner preserved evidence!
        )

        # 9. Explicit empty `--evidence-json "[]"` intentionally clears supplemental evidence
        rc_clr, _ = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "MultiClaim",
            "--content", "显式清空补充证据", "--kind", "experience",
            "--source-page", "PageA", "--source-block-id", blk_a1, "--source-fp", fp_a,
            "--evidence-json", "[]",
            "--revise-id", kid, "--expected-rev", "3",
            "--data-root", str(data_root), "--json",
        )
        _, after_r4 = run_cli("recall", "--graph", "G1", "--id", kid, "--data-root", str(data_root), "--json")
        checks["explicit_empty_evidence_clears_supplemental"] = (
            rc_clr == 0
            and after_r4["items"][0]["revision"] == 4
            and after_r4["items"][0]["evidence"] == []
            and after_r4["items"][0]["conditions"] == ["条件1"]  # omitted conditions still preserved!
        )

        # 10. Cross-graph revise & manual correction protection & correct --revise-id guard
        rc_xg, out_xg = run_cli(
            "ingest", "--graph", "G2", "--topic", "T", "--title", "Cross",
            "--content", "跨图谱修订", "--kind", "experience",
            "--source-page", "OtherA", "--source-fp", fp_o,
            "--revise-id", kid, "--expected-rev", "4",
            "--data-root", str(data_root), "--json",
        )
        rc_mc, out_mc = run_cli(
            "correct", "--graph", "G1", "--topic", "T", "--title", "ManualFix",
            "--content", "人工纠正", "--source-page", "PageSingle",
            "--data-root", str(data_root), "--json",
        )
        assert rc_mc == 0
        mc_id = str(out_mc["knowledge_id"])
        rc_mc_ing, out_mc_ing = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "ManualFix",
            "--content", "AI试图修订人工纠正", "--kind", "experience",
            "--source-page", "PageSingle", "--source-fp", fp_s,
            "--revise-id", mc_id, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        rc_corr_short, out_corr_short = run_cli(
            "correct", "--graph", "G1", "--topic", "T", "--title", "ManualFix",
            "--content", "短ID纠正", "--source-page", "PageSingle",
            "--revise-id", mc_id[:8],
            "--data-root", str(data_root), "--json",
        )
        checks["cross_graph_and_manual_correction_guards"] = (
            rc_xg == 2 and out_xg.get("result") == "cross_graph_revision_forbidden"
            and rc_mc_ing == 2 and out_mc_ing.get("result") == "protected_by_manual_correction"
            and rc_corr_short == 2 and out_corr_short.get("result") == "revise_requires_full_id"
        )

        # 11. Historical single-source create & revise compatibility
        rc_ss1, out_ss1 = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "SingleLegacy",
            "--content", "单源v1", "--kind", "experience",
            "--source-page", "PageSingle", "--source-fp", fp_s,
            "--data-root", str(data_root), "--json",
        )
        ss_id = str(out_ss1["result"])
        rc_ss2, _ = run_cli(
            "ingest", "--graph", "G1", "--topic", "T", "--title", "SingleLegacy",
            "--content", "单源v2", "--kind", "experience",
            "--source-page", "PageSingle", "--source-fp", fp_s,
            "--revise-id", ss_id, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        _, ss_chk = run_cli("recall", "--graph", "G1", "--id", ss_id, "--data-root", str(data_root), "--json")
        checks["single_source_create_and_revise_compat"] = (
            rc_ss1 == 0 and rc_ss2 == 0
            and ss_chk["items"][0]["revision"] == 2
            and ss_chk["items"][0]["content"] == "单源v2"
            and ss_chk["items"][0]["evidence"] == []
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({"ok": passed == len(checks), "passed": passed, "total": len(checks), "checks": checks}, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
