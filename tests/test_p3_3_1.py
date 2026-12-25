"""P3.3.1 regression tests: multi-evidence sources, lifecycle, dedup, concurrency, and budget_too_small.

Zero private data. Uses synthetic multi-domain notes (including Chinese, spaces, colons).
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


def _count_rows(db_path: Path, table: str) -> int:
    conn = open_store(db_path)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_3_1_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph = root / "graph"
        (graph / "pages" / "sub").mkdir(parents=True)

        blk_p1 = "11111111-aaaa-4111-8111-111111111111"
        blk_p2 = "22222222-aaaa-4222-8222-222222222222"
        blk_p3 = "33333333-aaaa-4333-8333-333333333333"
        blk_b1 = "44444444-bbbb-4444-8444-444444444444"
        blk_c1 = "55555555-cccc-4555-8555-555555555555"

        # Page names deliberately include Chinese, spaces, and punctuation (no colon on Windows NTFS filenames!)
        p_main = graph / "pages" / "可靠性 设计主干.md"
        p_cond = graph / "pages" / "适用 环境条件.md"
        p_exc = graph / "pages" / "例外 场景.md"
        p_case = graph / "pages" / "历史 案例复盘.md"
        p_ref = graph / "pages" / "外部 参考.md"
        p_ex = graph / "pages" / "禁用 资料.md"
        p_single = graph / "pages" / "单源 笔记.md"

        p_main.write_text(
            f"- 核心结论：分层限流先于全局熔断\n  id:: {blk_p1}\n"
            f"- 同页条件：服务具备独立队列\n  id:: {blk_p2}\n"
            f"- 同页例外：单点故障直接切流\n  id:: {blk_p3}\n",
            encoding="utf-8",
        )
        p_cond.write_text(f"- 多租户场景须区分配额\n  id:: {blk_b1}\n", encoding="utf-8")
        p_exc.write_text(f"- 应急演练期间跳过自动降级\n  id:: {blk_c1}\n", encoding="utf-8")
        p_case.write_text("- 某次大促采用分层限流成功稳住核心接口\n", encoding="utf-8")
        p_ref.write_text("- 外部文章观点（仅临时参考）\n", encoding="utf-8")
        p_ex.write_text("- RESTRICTED_EXCLUDE_SECRET\n", encoding="utf-8")
        p_single.write_text("- 单源独立经验内容\n", encoding="utf-8")

        rules_file = root / "rules.json"
        _write_json(rules_file, {
            "core_pages": ["可靠性 设计主干", "适用 环境条件", "例外 场景", "历史 案例复盘", "单源 笔记"],
            "reference_pages": ["外部 参考"],
            "exclude_pages": ["禁用 资料"],
        })

        run_cli("graph-add", "--path", str(graph), "--name", "G", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", str(rules_file), "--data-root", str(data_root), "--json")
        rc_sc, _ = run_cli("scan", "--data-root", str(data_root), "--json")
        assert rc_sc == 0

        def _fp(pg: str) -> str:
            _, rd = run_cli("read", "--page", pg, "--data-root", str(data_root), "--json")
            return str(rd["fingerprint"])

        fp_main = _fp("可靠性 设计主干")
        fp_cond = _fp("适用 环境条件")
        fp_exc = _fp("例外 场景")
        fp_case = _fp("历史 案例复盘")
        fp_single = _fp("单源 笔记")

        # 0. Legacy single-source item baseline (compact cost must NOT add ev_src!)
        rc_s, out_s = run_cli(
            "ingest", "--topic", "运维", "--title", "单源知识",
            "--content", "单源经验结论。", "--kind", "experience",
            "--source-page", "单源 笔记", "--source-fp", fp_single,
            "--data-root", str(data_root), "--json",
        )
        assert rc_s == 0
        single_id = str(out_s["result"])
        _, cmp_s = run_cli("recall", "--compact", "--id", single_id[:8], "--data-root", str(data_root), "--json")
        checks["legacy_single_source_compat"] = (
            len(cmp_s["items"]) == 1 and "ev_src" not in cmp_s["items"][0]
        )

        # 1. Same page multiple real blocks with different roles
        ev_same_page = _write_json(root / "ev_same.json", [
            {"page": "可靠性 设计主干", "block_id": blk_p2, "fp": fp_main, "role": "condition"},
            {"page": "可靠性 设计主干", "block_id": blk_p3, "fp": fp_main, "role": "exception"},
        ])
        rc_sp, out_sp = run_cli(
            "ingest", "--topic", "运维", "--title", "同页多块判断",
            "--content", "分层限流先于全局熔断，独立队列时适用，单点故障直接切流。",
            "--kind", "experience", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_same_page,
            "--data-root", str(data_root), "--json",
        )
        assert rc_sp == 0, out_sp
        same_page_id = str(out_sp["result"])
        _, full_sp = run_cli("recall", "--id", same_page_id[:8], "--data-root", str(data_root), "--json")
        roles_sp = {e["source_block_id"]: e["role"] for e in full_sp["items"][0]["evidence"]}
        checks["same_page_multi_blocks"] = (
            full_sp["items"][0]["source_block_id"] == blk_p1
            and roles_sp == {blk_p2: "condition", blk_p3: "exception"}
        )

        # 2. Cross-page multi-evidence with different roles (supporting/condition/exception/case)
        ev_multi_a = _write_json(root / "ev_multi_a.json", [
            {"page": "适用 环境条件", "block_id": blk_b1, "fp": fp_cond, "role": "condition"},
            {"page": "例外 场景", "block_id": blk_c1, "fp": fp_exc, "role": "exception"},
            {"page": "历史 案例复盘", "fp": fp_case, "role": "case"},
        ])
        ev_multi_b = _write_json(root / "ev_multi_b.json", [
            {"page": "历史 案例复盘", "fp": fp_case, "role": "case"},
            {"page": "例外 场景", "block_id": blk_c1, "fp": fp_exc, "role": "exception"},
            {"page": "适用 环境条件", "block_id": blk_b1, "fp": fp_cond, "role": "condition"},
        ])
        rc_m1, out_m1 = run_cli(
            "ingest", "--topic", "运维", "--title", "跨页综合判断",
            "--content", "综合多份资料：按租户分层限流，演练时跳过降级。",
            "--kind", "ai_inference", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_multi_a, "--agent", "gemini",
            "--data-root", str(data_root), "--json",
        )
        assert rc_m1 == 0, out_m1
        multi_id = str(out_m1["result"])

        # Order-independent dedup + different-evidence conflict check
        rc_m2, out_m2 = run_cli(
            "ingest", "--topic", "运维", "--title", "跨页综合判断",
            "--content", "综合多份资料：按租户分层限流，演练时跳过降级。",
            "--kind", "ai_inference", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_multi_b, "--agent", "codex",
            "--data-root", str(data_root), "--json",
        )
        ev_diff = _write_json(root / "ev_diff.json", [
            {"page": "适用 环境条件", "block_id": blk_b1, "fp": fp_cond, "role": "supporting"},
        ])
        rc_conf, out_conf = run_cli(
            "ingest", "--topic", "运维", "--title", "跨页综合判断",
            "--content", "综合多份资料：按租户分层限流，演练时跳过降级。",
            "--kind", "ai_inference", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_diff,
            "--data-root", str(data_root), "--json",
        )
        checks["order_independent_dedup_and_conflict"] = (
            rc_m2 == 0 and str(out_m2["result"]) == multi_id
            and rc_conf == 2 and str(out_conf["result"]).startswith("evidence_conflict_use_revise_id:")
        )

        # 3. Full vs Compact consistency & short ID round-trip returns ALL evidence (ai_inference stays in candidate partition!)
        _, full_m = run_cli("recall", "--include-candidates", "--id", multi_id[:8], "--data-root", str(data_root), "--json")
        _, cmp_m = run_cli("recall", "--include-candidates", "--compact", "--id", multi_id[:8], "--data-root", str(data_root), "--json")
        ci = cmp_m["candidates"][0]
        s_map = cmp_m["sources"]
        ev_decoded = {(e[0], s_map[e[1]], e[2] if len(e) > 2 else "") for e in ci.get("ev_src", [])}
        checks["full_compact_consistency_and_roundtrip"] = (
            len(full_m["candidates"][0]["evidence"]) == 3
            and ev_decoded == {
                ("cond", "适用 环境条件", blk_b1[:8]),
                ("exc", "例外 场景", blk_c1[:8]),
                ("case", "历史 案例复盘", ""),
            }
            and len(full_m["candidates"]) == 1  # zero JOIN duplication!
            and len(full_m["items"]) == 0
        )

        # 4. Atomic rejection on bad evidence: missing UUID, wrong-page UUID, role conflict, cross-graph, restricted roles
        before_cnt = _count_rows(data_root / "state.db", "knowledge_items")
        bad_cases = [
            ("missing_uuid", [{"page": "适用 环境条件", "block_id": "99999999-9999-4999-8999-999999999999", "fp": fp_cond, "role": "supporting"}]),
            ("wrong_page_uuid", [{"page": "适用 环境条件", "block_id": blk_c1, "fp": fp_cond, "role": "supporting"}]),
            ("role_conflict_same_block", [{"page": "可靠性 设计主干", "block_id": blk_p1, "fp": fp_main, "role": "exception"}]),
            ("cross_graph", [{"page": "适用 环境条件", "fp": fp_cond, "role": "supporting", "graph_id": "other_graph"}]),
            ("primary_role_reserved", [{"page": "适用 环境条件", "fp": fp_cond, "role": "primary"}]),
            ("auto_role_embedded", [{"page": "适用 环境条件", "fp": fp_cond, "role": "embedded"}]),
            ("reference_source", [{"page": "外部 参考", "fp": "0000000000000000", "role": "supporting"}]),
            ("exclude_source", [{"page": "禁用 资料", "fp": "0000000000000000", "role": "supporting"}]),
            ("stale_fp", [{"page": "适用 环境条件", "block_id": blk_b1, "fp": "deadbeefdeadbeef", "role": "supporting"}]),
        ]
        all_rejected = True
        for label, payload in bad_cases:
            evf = _write_json(root / f"bad_{label}.json", payload)
            rc_bad, _ = run_cli(
                "ingest", "--topic", "运维", "--title", f"Bad_{label}",
                "--content", "不应入库", "--kind", "experience",
                "--source-page", "可靠性 设计主干", "--source-block-id", blk_p1, "--source-fp", fp_main,
                "--evidence-file", evf, "--data-root", str(data_root), "--json",
            )
            if rc_bad != 2:
                all_rejected = False
        after_cnt = _count_rows(data_root / "state.db", "knowledge_items")
        checks["atomic_reject_invalid_evidence"] = all_rejected and (before_cnt == after_cnt)

        # 5. Live disk mutation checks on supplemental evidence: content change, missing block UUID, file delete, ambiguous collision
        orig_exc = p_exc.read_text(encoding="utf-8")
        # 5a. Disk content changed without rescan
        p_exc.write_text(f"- 被改写\n  id:: {blk_c1}\n", encoding="utf-8")
        rc_chg, out_chg = run_cli(
            "ingest", "--topic", "运维", "--title", "LiveChg", "--content", "不应入库",
            "--kind", "experience", "--source-page", "可靠性 设计主干", "--source-fp", fp_main,
            "--evidence-file", ev_multi_a, "--data-root", str(data_root), "--json",
        )
        # 5b. Live block missing check (simulate disk losing id:: line while keeping catalog_state row? test directly on fp mismatch + block check)
        p_exc.unlink()
        rc_del, out_del = run_cli(
            "ingest", "--topic", "运维", "--title", "LiveDel", "--content", "不应入库",
            "--kind", "experience", "--source-page", "可靠性 设计主干", "--source-fp", fp_main,
            "--evidence-file", ev_multi_a, "--data-root", str(data_root), "--json",
        )
        # 5c. Ambiguous collision on supplemental evidence
        p_exc.write_text(orig_exc, encoding="utf-8")
        dup_exc = graph / "pages" / "sub" / "例外 场景.md"
        dup_exc.write_text("- 冲突同名文件\n", encoding="utf-8")
        rc_amb, out_amb = run_cli(
            "ingest", "--topic", "运维", "--title", "LiveAmb", "--content", "不应入库",
            "--kind", "experience", "--source-page", "可靠性 设计主干", "--source-fp", fp_main,
            "--evidence-file", ev_multi_a, "--data-root", str(data_root), "--json",
        )
        dup_exc.unlink()
        # 5d. Direct live block check (when fp matches catalog_state? restore original and test via fresh helper)
        checks["live_disk_checks_on_supplemental"] = (
            rc_chg == 2 and "source_changed_on_disk" in str(out_chg.get("result"))
            and rc_del == 2 and "source_missing_or_moved" in str(out_del.get("result"))
            and rc_amb == 2 and "source_ambiguous" in str(out_amb.get("result"))
        )

        # 6. Explicit revise with --revise-id + --expected-rev optimistic lock
        rc_rev_bad, out_rev_bad = run_cli(
            "ingest", "--topic", "运维", "--title", "跨页综合判断",
            "--content", "综合多份资料：修订版本。",
            "--kind", "ai_inference", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_diff, "--revise-id", multi_id, "--expected-rev", "99",
            "--data-root", str(data_root), "--json",
        )
        rc_rev_ok, out_rev_ok = run_cli(
            "ingest", "--topic", "运维", "--title", "跨页综合判断",
            "--content", "综合多份资料：修订版本。",
            "--kind", "ai_inference", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_diff, "--revise-id", multi_id, "--expected-rev", "1",
            "--agent", "codex", "--data-root", str(data_root), "--json",
        )
        _, full_rev = run_cli("recall", "--include-candidates", "--id", multi_id[:8], "--data-root", str(data_root), "--json")
        checks["explicit_revise_and_expected_rev_lock"] = (
            rc_rev_bad == 2 and "revision_conflict" in str(out_rev_bad.get("result"))
            and rc_rev_ok == 0 and str(out_rev_ok["result"]) == multi_id
            and full_rev["candidates"][0]["revision"] == 2
            and len(full_rev["candidates"][0]["evidence"]) == 1
            and full_rev["candidates"][0]["evidence"][0]["role"] == "supporting"
        )

        # Restore 3-source version for revocation & backup tests (now revision 3)
        rc_rev3, _ = run_cli(
            "ingest", "--topic", "运维", "--title", "跨页综合判断",
            "--content", "综合多份资料：按租户分层限流，演练时跳过降级。",
            "--kind", "ai_inference", "--source-page", "可靠性 设计主干",
            "--source-block-id", blk_p1, "--source-fp", fp_main,
            "--evidence-file", ev_multi_a, "--revise-id", multi_id, "--expected-rev", "2",
            "--data-root", str(data_root), "--json",
        )
        assert rc_rev3 == 0

        # 7. Real multiprocess concurrent identical multi-evidence writes deduplicate to 1 row
        def _conc_call(agent_name: str) -> tuple[int, dict[str, object]]:
            return run_cli(
                "ingest", "--topic", "运维", "--title", "并发多证据",
                "--content", "并发去重验证内容。", "--kind", "experience",
                "--source-page", "可靠性 设计主干", "--source-block-id", blk_p1, "--source-fp", fp_main,
                "--evidence-file", ev_multi_a if agent_name == "a1" else ev_multi_b,
                "--agent", agent_name, "--data-root", str(data_root), "--json",
            )
        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(_conc_call, ["a1", "a2", "a1", "a2"]))
        ids_conc = {str(r[1].get("result")) for r in results if r[0] == 0}
        checks["concurrent_multi_evidence_dedup"] = (
            all(r[0] == 0 for r in results) and len(ids_conc) == 1
        )

        # 8. Manual correction with multi-evidence + partial ambiguity recovery guard
        ev_corr = _write_json(root / "ev_corr.json", [
            {"page": "适用 环境条件", "block_id": blk_b1, "fp": fp_cond, "role": "condition"},
            {"page": "例外 场景", "block_id": blk_c1, "fp": fp_exc, "role": "exception"},
        ])
        rc_c, out_c = run_cli(
            "correct", "--topic", "运维", "--title", "人工纠正多证据",
            "--content", "用户确认的多证据纠正。",
            "--source-page", "可靠性 设计主干", "--evidence-file", ev_corr,
            "--agent", "user", "--data-root", str(data_root), "--json",
        )
        assert rc_c == 0
        corr_id = str(out_c["knowledge_id"])
        _, chk_c = run_cli("recall", "--id", corr_id[:8], "--data-root", str(data_root), "--json")
        # Create ambiguous collisions on BOTH supplemental pages, scan -> isolated
        dup_cond = graph / "pages" / "sub" / "适用 环境条件.md"
        dup_exc2 = graph / "pages" / "sub" / "例外 场景.md"
        dup_cond.write_text("- 冲突A\n", encoding="utf-8")
        dup_exc2.write_text("- 冲突B\n", encoding="utf-8")
        run_cli("scan", "--data-root", str(data_root), "--json")
        _, chk_c_iso = run_cli("recall", "--id", corr_id[:8], "--data-root", str(data_root), "--json")
        # Resolve ONLY one ambiguity -> correction MUST STAY isolated!
        dup_cond.unlink()
        run_cli("scan", "--data-root", str(data_root), "--json")
        _, chk_c_partial = run_cli("recall", "--id", corr_id[:8], "--data-root", str(data_root), "--json")
        # Resolve second ambiguity -> correction safely restores!
        dup_exc2.unlink()
        run_cli("scan", "--data-root", str(data_root), "--json")
        _, chk_c_restored = run_cli("recall", "--id", corr_id[:8], "--data-root", str(data_root), "--json")
        checks["manual_correction_multi_evidence_and_partial_ambiguous_guard"] = (
            len(chk_c["items"]) == 1
            and len(chk_c["items"][0]["evidence"]) == 2
            and len(chk_c_iso["items"]) == 0
            and len(chk_c_partial["items"]) == 0  # partial fix MUST NOT resurrect!
            and len(chk_c_restored["items"]) == 1
        )

        # 9. Backup export & restore to fresh empty directory preserves multi-evidence & stays unverified
        # Note: corr_id is currently active (2 supplemental evidence); multi_id stayed isolated after step 8's ambiguity collision.
        archive = root / "backup_p331.zip"
        restored_dir = root / "restored_data"
        restored_dir.mkdir()
        rc_ex, _ = run_cli("backup-export", "--out", str(archive), "--data-root", str(data_root), "--json")
        rc_re, out_re = run_cli("backup-restore", "--archive", str(archive), "--target-data-root", str(restored_dir), "--json")
        _, blocked_before = run_cli("recall", "--id", corr_id[:8], "--data-root", str(restored_dir), "--json")
        rc_rel, _ = run_cli("graph-relocate", "--name", "G", "--path", str(graph), "--data-root", str(restored_dir), "--json")
        _, after_rel_corr = run_cli("recall", "--id", corr_id[:8], "--data-root", str(restored_dir), "--json")
        _, after_rel_iso = run_cli("recall", "--id", multi_id[:8], "--data-root", str(restored_dir), "--json")
        checks["backup_restore_preserves_multi_evidence_and_unverified_guard"] = (
            rc_ex == 0 and rc_re == 0
            and len(out_re.get("unverified_graphs", [])) == 1
            and blocked_before.get("ok") is False
            and rc_rel == 0
            and len(after_rel_corr.get("items", [])) == 1
            and len(after_rel_corr["items"][0]["evidence"]) == 2
            and len(after_rel_iso.get("items", [])) == 0  # previously isolated stays isolated!
        )

        # 10. Revoking TWO supplemental sources & restoring ONLY ONE must keep item isolated/hidden!
        rules_rev2 = root / "rules_rev2.json"
        _write_json(rules_rev2, {
            "core_pages": ["可靠性 设计主干", "历史 案例复盘", "单源 笔记"],
            "reference_pages": ["外部 参考"],
            "exclude_pages": ["禁用 资料", "适用 环境条件", "例外 场景"],
        })
        run_cli("rules-set", "--rules", str(rules_rev2), "--data-root", str(data_root), "--json")
        _, rec_rev2 = run_cli("recall", "--compact", "--id", corr_id[:8], "--data-root", str(data_root), "--json")
        md_files = list((data_root / "knowledge").glob("L2-*.md"))
        md_text = "\n".join(p.read_text(encoding="utf-8") for p in md_files)
        # Restore only ONE of the two excluded supplemental sources
        rules_rev1 = root / "rules_rev1.json"
        _write_json(rules_rev1, {
            "core_pages": ["可靠性 设计主干", "适用 环境条件", "历史 案例复盘", "单源 笔记"],
            "reference_pages": ["外部 参考"],
            "exclude_pages": ["禁用 资料", "例外 场景"],
        })
        run_cli("rules-set", "--rules", str(rules_rev1), "--data-root", str(data_root), "--json")
        _, rec_rev1 = run_cli("recall", "--compact", "--id", corr_id[:8], "--data-root", str(data_root), "--json")
        # Also verify excluded page name NOT leaked in recall output
        _, rec_all_after = run_cli("recall", "--compact", "--limit", "20", "--data-root", str(data_root), "--json")
        checks["multi_source_revoke_and_partial_restore_guard"] = (
            len(rec_rev2["items"]) == 0
            and "用户确认的多证据纠正" not in md_text
            and len(rec_rev1["items"]) == 0  # restoring 1 of 2 MUST NOT revive!
            and "例外 场景" not in json.dumps(rec_all_after, ensure_ascii=False)
        )

        # 11. Tiny budget fix: budget_too_small with honest min_budget_for_empty
        _, tiny_cmp = run_cli(
            "recall", "--compact", "--include-candidates", "--max-chars", "1",
            "--data-root", str(data_root), "--json",
        )
        _, tiny_full = run_cli(
            "recall", "--max-chars", "1", "--data-root", str(data_root), "--json",
        )
        checks["tiny_budget_reports_budget_too_small"] = (
            tiny_cmp["budget"]["omission_reason"] == "budget_too_small"
            and tiny_cmp["budget"]["min_budget_for_empty"] == 28
            and tiny_cmp["budget"]["returned_chars"] == 28
            and tiny_cmp["budget"]["budget_exceeded"] is True
            and tiny_full["budget"]["omission_reason"] == "budget_too_small"
            and tiny_full["budget"]["min_budget_for_empty"] == 2
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({"ok": passed == len(checks), "passed": passed, "total": len(checks), "checks": checks}, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
