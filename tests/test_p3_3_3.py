"""P3.3.3 regression tests: manual correction revision protections (schema v8, zero private data)."""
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


def _db_snap(db_path: Path) -> tuple[list[tuple[str, int, str, str]], list[tuple[str, str, str]]]:
    conn = open_store(db_path)
    try:
        items = conn.execute(
            "SELECT knowledge_id, revision, status, content FROM knowledge_items ORDER BY knowledge_id"
        ).fetchall()
        srcs = conn.execute(
            "SELECT knowledge_id, source_page, role FROM knowledge_sources ORDER BY knowledge_id, role, source_page"
        ).fetchall()
        return [(r[0], int(r[1]), r[2], r[3]) for r in items], [(r[0], r[1], r[2]) for r in srcs]
    finally:
        conn.close()


def _md_concat(data_root: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((data_root / "knowledge").glob("L2-*.md")))


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_3_3_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph = root / "graph"
        (graph / "pages").mkdir(parents=True)

        blk_b = "11111111-1111-4111-8111-111111111111"
        blk_c = "22222222-2222-4222-8222-222222222222"
        (graph / "pages" / "MainP.md").write_text("- 主依据\n", encoding="utf-8")
        (graph / "pages" / "CondP.md").write_text(f"- 条件依据\n  id:: {blk_b}\n", encoding="utf-8")
        (graph / "pages" / "ExcP.md").write_text(f"- 例外依据\n  id:: {blk_c}\n", encoding="utf-8")
        (graph / "pages" / "OtherP.md").write_text("- 另一主来源\n", encoding="utf-8")
        (graph / "pages" / "SecretP.md").write_text("- SECRET\n", encoding="utf-8")

        rf = _write_json(root / "rules.json", {
            "core_pages": ["MainP", "CondP", "ExcP", "OtherP"],
            "exclude_pages": ["SecretP"],
        })
        run_cli("graph-add", "--path", str(graph), "--name", "G", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", rf, "--data-root", str(data_root), "--json")
        run_cli("scan", "--data-root", str(data_root), "--json")

        def _fp(pg: str) -> str:
            _, rd = run_cli("read", "--page", pg, "--data-root", str(data_root), "--json")
            return str(rd["fingerprint"])

        fp_main = _fp("MainP")
        fp_cond = _fp("CondP")
        fp_exc = _fp("ExcP")

        # Non-correction item to test type guard
        rc_nc, out_nc = run_cli(
            "ingest", "--topic", "T", "--title", "NormalExp",
            "--content", "普通经验", "--kind", "experience",
            "--source-page", "MainP", "--source-fp", fp_main,
            "--data-root", str(data_root), "--json",
        )
        assert rc_nc == 0
        normal_id = str(out_nc["result"])

        # 1. Create new manual correction (legacy compatible, NO expected_rev) with 2 supplemental evidence rows
        ev_two = _write_json(root / "ev_two.json", [
            {"page": "CondP", "block_id": blk_b, "fp": fp_cond, "role": "condition"},
            {"page": "ExcP", "block_id": blk_c, "fp": fp_exc, "role": "exception"},
        ])
        rc_new, out_new = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "初版人工纠正", "--source-page", "MainP",
            "--conditions", "条件A", "--exceptions", "例外B",
            "--supersedes-id", normal_id, "--evidence-file", ev_two,
            "--agent", "user", "--data-root", str(data_root), "--json",
        )
        assert rc_new == 0
        cid = str(out_new["knowledge_id"])
        snap_r1 = _db_snap(data_root / "state.db")
        md_r1 = _md_concat(data_root)
        checks["create_manual_correction_compat"] = (len(cid) == 36 and rc_new == 0)

        # 2. Missing --expected-rev rejected without mutating DB or MD
        rc_norev, out_norev = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "无版本覆盖", "--source-page", "MainP",
            "--revise-id", cid, "--data-root", str(data_root), "--json",
        )
        checks["correct_missing_expected_rev_rejected"] = (
            rc_norev == 2
            and out_norev.get("result") == "expected_rev_required_for_revision"
            and _db_snap(data_root / "state.db") == snap_r1
            and _md_concat(data_root) == md_r1
        )

        # 3. Stale --expected-rev rejected
        rc_stale, out_stale = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "过期版本覆盖", "--source-page", "MainP",
            "--revise-id", cid, "--expected-rev", "9", "--data-root", str(data_root), "--json",
        )
        checks["correct_stale_expected_rev_rejected"] = (
            rc_stale == 2
            and str(out_stale.get("result", "")).startswith("revision_conflict:")
            and _db_snap(data_root / "state.db") == snap_r1
        )

        # 4. Wrong target / nonexistent / short ID rejected cleanly
        rc_short, out_short = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "短ID", "--source-page", "MainP",
            "--revise-id", cid[:8], "--expected-rev", "1", "--data-root", str(data_root), "--json",
        )
        rc_miss, out_miss = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "不存在", "--source-page", "MainP",
            "--revise-id", "99999999-9999-4999-8999-999999999999", "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        rc_kind, out_kind = run_cli(
            "correct", "--topic", "T", "--title", "NormalExp",
            "--content", "改普通经验", "--source-page", "MainP",
            "--revise-id", normal_id, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        checks["correct_invalid_targets_rejected"] = (
            rc_short == 2 and out_short.get("result") == "revise_requires_full_id"
            and rc_miss == 2 and out_miss.get("result") == "revise_target_not_found"
            and rc_kind == 2 and out_kind.get("result") == "revise_target_is_not_manual_correction"
            and _db_snap(data_root / "state.db") == snap_r1
        )

        # 5. Primary change without explicit evidence rejected
        rc_pchg, out_pchg = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "换主来源未确认证据", "--source-page", "OtherP",
            "--revise-id", cid, "--expected-rev", "1", "--data-root", str(data_root), "--json",
        )
        checks["correct_primary_change_requires_explicit_evidence"] = (
            rc_pchg == 2
            and out_pchg.get("result") == "primary_changed_explicit_evidence_required"
            and _db_snap(data_root / "state.db") == snap_r1
        )

        # 6. GPT EXACT REPRO: revise content ONLY with valid expected_rev=1 -> preserves BOTH evidence, conditions, exceptions, supersedes_id!
        rc_ok, _ = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "修订后的人工纠正表述", "--source-page", "MainP",
            "--revise-id", cid, "--expected-rev", "1", "--agent", "user",
            "--data-root", str(data_root), "--json",
        )
        _, after_r2 = run_cli("recall", "--id", cid, "--data-root", str(data_root), "--json")
        it2 = after_r2["items"][0]
        checks["correct_omitted_fields_and_evidence_preserved"] = (
            rc_ok == 0
            and it2["revision"] == 2
            and it2["content"] == "修订后的人工纠正表述"
            and len(it2["evidence"]) == 2
            and {e["source_page"] for e in it2["evidence"]} == {"CondP", "ExcP"}
            and it2["conditions"] == ["条件A"]
            and it2["exceptions"] == ["例外B"]
            and it2["supersedes_id"] == normal_id
        )

        # 7. Concurrent dual-process revision on expected_rev=2 -> EXACTLY 1 wins!
        def _race(tag: str) -> tuple[int, dict[str, object]]:
            return run_cli(
                "correct", "--topic", "T", "--title", "KeyRule",
                "--content", f"并发人工纠正-{tag}", "--source-page", "MainP",
                "--revise-id", cid, "--expected-rev", "2", "--agent", tag,
                "--data-root", str(data_root), "--json",
            )
        with ThreadPoolExecutor(max_workers=2) as ex:
            res = list(ex.map(_race, ["u1", "u2"]))
        wins = [r for r in res if r[0] == 0]
        conflicts = [r for r in res if r[0] == 2 and str(r[1].get("result", "")).startswith("revision_conflict:")]
        _, after_r3 = run_cli("recall", "--id", cid, "--data-root", str(data_root), "--json")
        checks["correct_concurrent_revision_only_one_wins"] = (
            len(wins) == 1
            and len(conflicts) == 1
            and after_r3["items"][0]["revision"] == 3
            and len(after_r3["items"][0]["evidence"]) == 2
        )

        # 8. Explicit replace & explicit empty `--evidence-json "[]"`
        ev_one = _write_json(root / "ev_one.json", [{"page": "CondP", "block_id": blk_b, "fp": fp_cond, "role": "supporting"}])
        rc_rep, _ = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "显式替换证据", "--source-page", "MainP",
            "--evidence-file", ev_one,
            "--revise-id", cid, "--expected-rev", "3",
            "--data-root", str(data_root), "--json",
        )
        _, after_r4 = run_cli("recall", "--id", cid, "--data-root", str(data_root), "--json")
        rc_clr, _ = run_cli(
            "correct", "--topic", "T", "--title", "KeyRule",
            "--content", "显式清空证据", "--source-page", "MainP",
            "--evidence-json", "[]",
            "--revise-id", cid, "--expected-rev", "4",
            "--data-root", str(data_root), "--json",
        )
        _, after_r5 = run_cli("recall", "--id", cid, "--data-root", str(data_root), "--json")
        checks["correct_explicit_replace_and_clear_evidence"] = (
            rc_rep == 0 and len(after_r4["items"][0]["evidence"]) == 1 and after_r4["items"][0]["evidence"][0]["role"] == "supporting"
            and rc_clr == 0 and after_r5["items"][0]["evidence"] == []
            and after_r5["items"][0]["conditions"] == ["条件A"]
        )

        # 9. Revoking evidence isolates correction; revising isolated correction MUST be refused (no auto-resurrect!)
        rc_iso_new, out_iso_new = run_cli(
            "correct", "--topic", "T", "--title", "RevokedCorr",
            "--content", "待撤权纠正", "--source-page", "MainP",
            "--evidence-file", ev_two,
            "--data-root", str(data_root), "--json",
        )
        assert rc_iso_new == 0
        iso_id = str(out_iso_new["knowledge_id"])
        rf_rev = _write_json(root / "rules_rev.json", {
            "core_pages": ["MainP", "CondP", "OtherP"],
            "exclude_pages": ["SecretP", "ExcP"],
        })
        run_cli("rules-set", "--rules", rf_rev, "--data-root", str(data_root), "--json")
        rc_try_rev, out_try_rev = run_cli(
            "correct", "--topic", "T", "--title", "RevokedCorr",
            "--content", "试图复活", "--source-page", "MainP",
            "--revise-id", iso_id, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        # Even after relaxing rules back, previously excluded correction stays isolated!
        run_cli("rules-set", "--rules", rf, "--data-root", str(data_root), "--json")
        rc_still_iso, out_still_iso = run_cli(
            "correct", "--topic", "T", "--title", "RevokedCorr",
            "--content", "放宽后仍不应自动复活", "--source-page", "MainP",
            "--revise-id", iso_id, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        # Verify ingest still cannot overwrite active manual_correction
        rc_prot, out_prot = run_cli(
            "ingest", "--topic", "T", "--title", "KeyRule",
            "--content", "AI覆盖", "--kind", "experience",
            "--source-page", "MainP", "--source-fp", fp_main,
            "--revise-id", cid, "--expected-rev", "5",
            "--data-root", str(data_root), "--json",
        )
        checks["correct_isolated_no_resurrect_and_ai_protection"] = (
            rc_try_rev == 2 and out_try_rev.get("result") == "revise_target_isolated"
            and rc_still_iso == 2 and out_still_iso.get("result") == "revise_target_isolated"
            and rc_prot == 2 and out_prot.get("result") == "protected_by_manual_correction"
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({"ok": passed == len(checks), "passed": passed, "total": len(checks), "checks": checks}, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
