"""P2.4.1 regression tests: plain block ref indirect permissions, nested chains,
strict primary_only boundary, plain [[page]] link allowed, and noisy L2 retrieval ranking.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import compute_graph_id, open_store


def run_cli(*args: str, cwd: Path = REPO_ROOT) -> tuple[int, dict]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p2_4_1_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p241_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        # 1. Plain block ref ((uuid)) to reference B_ref
        (pages / "A_plain_ref.md").write_text("- 主框架\n  - ((11111111-1111-1111-1111-111111111111))\n", encoding="utf-8")
        (pages / "B_ref.md").write_text("- B_REF_SENTINEL\n  id:: 11111111-1111-1111-1111-111111111111\n", encoding="utf-8")

        # 2. Plain block ref to progressive B_prog (later excluded!)
        (pages / "A_ref_prog.md").write_text("- 联动规则\n  - ((22222222-2222-2222-2222-222222222222))\n", encoding="utf-8")
        (pages / "B_prog.md").write_text("- B_PROG_SENTINEL\n  id:: 22222222-2222-2222-2222-222222222222\n", encoding="utf-8")

        # 3. Plain ref nested with block embed: A_ref_emb -> B_mid -> C_ref (reference)
        (pages / "A_ref_emb.md").write_text("- 链路一\n  - ((33333333-3333-3333-3333-333333333333))\n", encoding="utf-8")
        (pages / "B_mid.md").write_text("- 中间块\n  id:: 33333333-3333-3333-3333-333333333333\n  - {{embed ((44444444-4444-4444-4444-444444444444))}}\n", encoding="utf-8")
        (pages / "C_ref.md").write_text("- C_NESTED_REF\n  id:: 44444444-4444-4444-4444-444444444444\n", encoding="utf-8")

        # 4. Page embed nested with plain ref: A_pe_ref -> [[B_pe_mid]] -> C_ref
        (pages / "A_pe_ref.md").write_text("- 链路二\n  - {{embed [[B_pe_mid]]}}\n", encoding="utf-8")
        (pages / "B_pe_mid.md").write_text("- 页面中继\n  - ((44444444-4444-4444-4444-444444444444))\n", encoding="utf-8")

        # 5. Plain unexpanded [[page]] link to reference/excluded page MUST still allow learning A!
        (pages / "A_wikilink.md").write_text("- 独立主观点，仅链接 [[B_ref]] 和 [[Secret]]\n", encoding="utf-8")
        (pages / "Secret.md").write_text("- SECRET_ONLY\n", encoding="utf-8")

        # 6. Noisy similar-keyword pool for lightweight retrieval ranking check
        (pages / "Target_note.md").write_text("- 高周期趋势回调需等待关键阻力确认\n", encoding="utf-8")
        (pages / "Noisy_note.md").write_text("- 健身回调休息周期与蛋白补充计划\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules = {
            "core_pages": ["A_plain_ref", "A_ref_prog", "A_ref_emb", "A_pe_ref", "A_wikilink", "Target_note", "Noisy_note"],
            "progressive_pages": ["B_prog", "B_mid", "B_pe_mid"],
            "reference_pages": ["B_ref", "C_ref"],
            "exclude_pages": ["Secret"],
        }
        rules_path.write_text(json.dumps(rules), encoding="utf-8")

        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        gid = compute_graph_id(graph)
        conn = open_store(data_root / "state.db")
        fps = dict(conn.execute("SELECT page, fingerprint FROM catalog_state WHERE graph_id=?", (gid,)).fetchall())
        conn.close()

        # Check 1: plain block ref to reference blocked
        rc1, out1 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "FromPlainRef",
            "--content", "B_REF_SENTINEL", "--kind", "experience",
            "--source-page", "A_plain_ref", "--source-fp", fps["A_plain_ref"],
            "--data-root", str(data_root), "--json",
        )
        checks["plain_block_ref_reference_blocked"] = (
            rc1 == 2 and "referenced_source_scope_not_distillable:B_ref" in out1["result"]
        )

        # Check 2: plain block ref to progressive records referenced dep, then excluding B_prog isolates & redacts MD
        rc2, out2 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "FromRefProg",
            "--content", "含B_PROG_SENTINEL的规则", "--kind", "experience",
            "--source-page", "A_ref_prog", "--source-fp", fps["A_ref_prog"],
            "--data-root", str(data_root), "--json",
        )
        rules["exclude_pages"].append("B_prog")
        rules["progressive_pages"].remove("B_prog")
        rules_path.write_text(json.dumps(rules), encoding="utf-8")
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        _, rec2 = run_cli("recall", "--graph", str(graph), "--topic", "T", "--query", "FromRefProg", "--data-root", str(data_root), "--json")
        md_t = (data_root / "knowledge" / f"L2-{gid}-{hashlib.sha256('T'.encode()).hexdigest()[:8]}.md").read_text(encoding="utf-8")
        checks["plain_block_ref_revoke_isolates_and_redacts"] = (
            rc2 == 0 and rec2["count"] == 0 and "B_PROG_SENTINEL" not in md_t and "已隔离受限条目数" in md_t
        )

        # Check 3: plain ref nested with block embed to reference blocked
        rc3, out3 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "Nested1",
            "--content", "C_NESTED_REF", "--kind", "experience",
            "--source-page", "A_ref_emb", "--source-fp", fps["A_ref_emb"],
            "--data-root", str(data_root), "--json",
        )
        checks["plain_ref_nested_embed_blocked"] = (
            rc3 == 2 and "C_ref" in out3["result"]
        )

        # Check 4: page embed nested with plain ref to reference blocked
        rc4, out4 = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "Nested2",
            "--content", "C_NESTED_REF", "--kind", "experience",
            "--source-page", "A_pe_ref", "--source-fp", fps["A_pe_ref"],
            "--data-root", str(data_root), "--json",
        )
        checks["page_embed_nested_plain_ref_blocked"] = (
            rc4 == 2 and "C_ref" in out4["result"]
        )

        # Check 5: plain [[page]] link still allows learning primary page
        rc5, _ = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "WikilinkOK",
            "--content", "独立主观点", "--kind", "experience",
            "--source-page", "A_wikilink", "--source-fp", fps["A_wikilink"],
            "--data-root", str(data_root), "--json",
        )
        checks["plain_wikilink_allows_primary_learning"] = (rc5 == 0)

        # Check 6: P2.4.2 conservative rule: --primary-only blocks expanded fp AND blocks restricted ref dep even with unexpanded fp!
        rc6_bad, out6_bad = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "BypassPO",
            "--content", "B_REF_SENTINEL", "--kind", "experience",
            "--source-page", "A_plain_ref", "--source-fp", fps["A_plain_ref"],
            "--primary-only", "--data-root", str(data_root), "--json",
        )
        _, raw_noexp = run_cli(
            "read", "--graph", str(graph), "--page", "A_plain_ref", "--no-expand",
            "--rules", str(rules_path), "--data-root", str(data_root), "--json",
        )
        rc6_blk, out6_blk = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "ValidPO",
            "--content", "主框架自身文本", "--kind", "experience",
            "--source-page", "A_plain_ref", "--source-fp", raw_noexp["primary_fingerprint"],
            "--primary-only", "--data-root", str(data_root), "--json",
        )
        checks["primary_only_enforces_unexpanded_fp"] = (
            rc6_bad == 2
            and out6_bad["result"] == "primary_only_requires_unexpanded_primary_fp"
            and "B_REF_SENTINEL" not in raw_noexp["expanded"]
            and rc6_blk == 2
            and out6_blk["result"].startswith("primary_only_blocked_by_restricted_dep:B_ref")
        )

        # Check 7: Noisy L2 pool ranking (similar-keyword irrelevant item ranks below exact trading rule)
        run_cli(
            "ingest", "--graph", str(graph), "--topic", "Mix", "--title", "高周期回调原则",
            "--content", "高周期趋势回调需等待关键阻力确认", "--kind", "experience",
            "--source-page", "Target_note", "--source-fp", fps["Target_note"],
            "--conditions", "高周期趋势清晰", "--exceptions", "关键阻力位",
            "--data-root", str(data_root), "--json",
        )
        run_cli(
            "ingest", "--graph", str(graph), "--topic", "Mix", "--title", "健身周期回调",
            "--content", "健身回调休息周期与蛋白补充计划", "--kind", "experience",
            "--source-page", "Noisy_note", "--source-fp", fps["Noisy_note"],
            "--data-root", str(data_root), "--json",
        )
        _, rec_mix = run_cli(
            "recall", "--graph", str(graph), "--topic", "Mix",
            "--queries", "周期", "回调", "阻力",
            "--data-root", str(data_root), "--json",
        )
        checks["noisy_l2_ranks_trading_rule_first"] = (
            rec_mix["count"] == 2
            and rec_mix["items"][0]["title"] == "高周期回调原则"
            and rec_mix["items"][0]["match_hits"] > rec_mix["items"][1]["match_hits"]
            and rec_mix["items"][0]["exceptions"] == ["关键阻力位"]
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_4_1_tests()
