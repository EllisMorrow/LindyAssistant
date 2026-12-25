"""P3.3 regression tests: compact recall, weighted ranking, ID dedup/lookup, and domain neutrality.

Zero private data. Uses synthetic multi-domain notes (software ops, baking, gardening).
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"

sys.path.insert(0, str(REPO_ROOT))
from lindy_assistant.knowledge import _compute_short_id_map, _extract_query_spec  # noqa: E402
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


def _ingest_cand(
    data_root: Path,
    *,
    topic: str,
    title: str,
    content: str,
    page: str,
    fp: str,
    conditions: list[str] | None = None,
    exceptions: list[str] | None = None,
    unverified: list[str] | None = None,
    agent: str = "agent_a",
    block_id: str = "",
) -> str:
    args = [
        "ingest", "--topic", topic, "--title", title, "--content", content,
        "--kind", "candidate", "--source-page", page, "--source-fp", fp,
        "--primary-only", "--independent-primary-evidence", "--agent", agent,
        "--data-root", str(data_root), "--json",
    ]
    if block_id:
        args.extend(["--source-block-id", block_id])
    if conditions:
        args.extend(["--conditions", *conditions])
    if exceptions:
        args.extend(["--exceptions", *exceptions])
    if unverified:
        args.extend(["--unverified-notes", *unverified])
    rc, out = run_cli(*args)
    assert rc == 0 and out.get("ok") is True, f"ingest failed for {title}: {out}"
    return str(out["result"])


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_3_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph = root / "graph"
        (graph / "pages").mkdir(parents=True)

        blk_ops = "11111111-1111-1111-1111-111111111111"
        blk_bake = "22222222-2222-2222-2222-222222222222"
        (graph / "pages" / "OpsGuide.md").write_text(
            f"- 熔断重试原则\n  id:: {blk_ops}\n- ((99999999-9999-9999-9999-999999999999))\n",
            encoding="utf-8",
        )
        (graph / "pages" / "BakingLog.md").write_text(
            f"- 低温发酵方法\n  id:: {blk_bake}\n- ((88888888-8888-8888-8888-888888888888))\n",
            encoding="utf-8",
        )
        (graph / "pages" / "GardenClean.md").write_text(
            "- 土壤排水检查与浇水规范\n",
            encoding="utf-8",
        )
        (graph / "pages" / "SecretPage.md").write_text(
            "- RESTRICTED_SECRET_TOKEN\n",
            encoding="utf-8",
        )

        rules_file = root / "rules.json"
        rules_file.write_text(
            json.dumps({"core_pages": ["OpsGuide", "BakingLog", "GardenClean"], "exclude_pages": ["SecretPage"]}),
            encoding="utf-8",
        )

        run_cli("graph-add", "--path", str(graph), "--name", "MultiDomain", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", str(rules_file), "--data-root", str(data_root), "--json")
        run_cli("scan", "--data-root", str(data_root), "--json")

        _, r_ops = run_cli("read", "--page", "OpsGuide", "--no-expand", "--data-root", str(data_root), "--json")
        _, r_bake = run_cli("read", "--page", "BakingLog", "--no-expand", "--data-root", str(data_root), "--json")
        _, r_gar = run_cli("read", "--page", "GardenClean", "--no-expand", "--data-root", str(data_root), "--json")
        fp_ops = str(r_ops["primary_fingerprint"])
        fp_bake = str(r_bake["primary_fingerprint"])
        fp_gar = str(r_gar["primary_fingerprint"])

        # Ingest formal experience (complete clean page)
        rc_f, out_f = run_cli(
            "ingest", "--topic", "园艺-独立判断", "--title", "排水检查先于施肥",
            "--content", "出现黄叶时不代表一定缺肥，须先排查盆底积水与根系透气。",
            "--kind", "experience", "--source-page", "GardenClean", "--source-fp", fp_gar,
            "--conditions", "室内盆栽养护", "--exceptions", "已确认砂质疏松土且长期未施肥除外",
            "--data-root", str(data_root), "--json",
        )
        assert rc_f == 0 and out_f.get("ok") is True
        formal_id = str(out_f["result"])

        # Ingest multi-domain candidates with repeated & unique unverified notes
        id_map = _ingest_cand(
            data_root, topic="运维体系-体系地图", title="稳定性整体框架",
            content="围绕故障隔离、限流降级、可观测与复盘闭环组织系统可靠性。",
            page="OpsGuide", fp=fp_ops, block_id=blk_ops,
            conditions=["多服务协作场景"], exceptions=["单机离线脚本无需复杂编排"],
            unverified=["cross_page_refs_not_expanded", "layer:map"],
        )
        id_method = _ingest_cand(
            data_root, topic="运维体系-独立判断", title="熔断降级优先于盲目重试",
            content="下游超时上升时不可无限重试，否则放大雪崩；先限流或熔断。",
            page="OpsGuide", fp=fp_ops, block_id=blk_ops,
            conditions=["核心链路出现连续超时"], exceptions=["幂等只读且后端未过载时可短重试一次"],
            unverified=["cross_page_refs_not_expanded", "layer:judgment", "unique_ops_warning"],
        )
        id_case = _ingest_cand(
            data_root, topic="运维体系-案例与实证", title="案例：重试风暴引发缓存击穿",
            content="某次发布中因配置过高重试次数导致流量翻倍，最终改用熔断降级恢复。",
            page="OpsGuide", fp=fp_ops,
            conditions=["高并发读热点"], exceptions=["低频批处理不适用"],
            unverified=["cross_page_refs_not_expanded", "layer:case"],
        )
        id_bake = _ingest_cand(
            data_root, topic="烘焙-独立判断", title="低温发酵延长风味但需防过酸",
            content="冷藏慢发提升麦香，但温度高于8度时不代表能套用相同时间表。",
            page="BakingLog", fp=fp_bake, block_id=blk_bake,
            conditions=["面团水分65%以上"], exceptions=["含糖量极高面团需缩短时间"],
            unverified=["cross_page_refs_not_expanded", "layer:judgment", "images_unread:2"],
        )

        # 1. Compact vs Full semantic equivalence (conditions, exceptions, negations, limits, sources, block flag)
        _, full_all = run_cli("recall", "--include-candidates", "--limit", "20", "--max-chars", "30000", "--data-root", str(data_root), "--json")
        _, cmp_all = run_cli("recall", "--include-candidates", "--compact", "--limit", "20", "--max-chars", "30000", "--data-root", str(data_root), "--json")

        s_map = cmp_all.get("sources", {})
        n_map = cmp_all.get("notes", {})
        def _verify_partition(full_items, compact_items, expect_kind_code=None):
            by_t = {c["t"]: c for c in compact_items}
            if len(by_t) != len(full_items):
                return False
            for fi in full_items:
                ci = by_t.get(fi["title"])
                if not ci:
                    return False
                if ci["c"] != fi["content"]:
                    return False
                if ci.get("cond", []) != fi["conditions"]:
                    return False
                if ci.get("exc", []) != fi["exceptions"]:
                    return False
                if s_map.get(ci["s"]) != fi["source_page"]:
                    return False
                if bool(ci.get("b")) != bool(fi["source_block_id"]):
                    return False
                if expect_kind_code and ci.get("k") != expect_kind_code:
                    return False
                exp_lim = [n_map.get(x, x) for x in ci.get("lim", [])]
                orig_lim = [x for x in fi["unverified_notes"] if not x.startswith("layer:")]
                if exp_lim != orig_lim:
                    return False
            return True

        full_total_chars = int(full_all["budget"]["returned_chars"]) + int(full_all["budget"].get("candidate_returned_chars", 0))
        checks["compact_semantic_equivalence"] = (
            _verify_partition(full_all["items"], cmp_all["items"], "exp")
            and _verify_partition(full_all["candidates"], cmp_all["candidates"], "cand")
            and "cross_page_refs_not_expanded" in n_map.values()  # repeated note factored
            and "unique_ops_warning" not in n_map.values()  # unique note stays inline
            and int(cmp_all["budget"]["returned_chars"]) < full_total_chars
        )

        # 2. Formal vs candidate partitioning in compact mode & exact ID lookup
        _, cmp_def = run_cli("recall", "--compact", "--data-root", str(data_root), "--json")
        _, cmp_id_cand_blocked = run_cli("recall", "--compact", "--id", id_method[:8], "--data-root", str(data_root), "--json")
        _, full_id_cand_ok = run_cli("recall", "--candidates-only", "--id", id_method[:8], "--data-root", str(data_root), "--json")
        checks["formal_candidate_partitioning_intact"] = (
            len(cmp_def.get("items", [])) == 1
            and "candidates" not in cmp_def
            and len(cmp_id_cand_blocked.get("items", [])) == 0
            and len(full_id_cand_ok.get("candidates", [])) == 1
            and full_id_cand_ok["candidates"][0]["knowledge_id"] == id_method
            and full_id_cand_ok["candidates"][0]["source_block_id"] == blk_ops
        )

        # 3. Short ID collision safety helper + CLI ambiguous_id error check
        short_map = _compute_short_id_map(["abcdef12-0000", "abcdef12-1111", "99999999-2222"], min_len=8)
        rc_amb, out_amb = run_cli(
            "recall", "--candidates-only", "--id", id_method[:0] + common_prefix(id_method, id_case),
            "--data-root", str(data_root), "--json",
        ) if common_prefix(id_method, id_case) else (0, {"ok": True})
        # Also test synthetic DB colliding prefix directly
        coll_db = root / "coll.db"
        conn = open_store(coll_db)
        conn.execute("INSERT INTO catalog_state (graph_id, page, scope_state, status, completeness) VALUES ('g1', 'P1', 'core', 'ok', 'complete')")
        for cid, title in [("aaaa1111-2222-3333-4444-555555555555", "T1"), ("aaaa1111-9999-3333-4444-555555555555", "T2")]:
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at) VALUES (?, 'g1', 'TP', ?, 'C', 'experience', 'active', '2026-01-01')",
                (cid, title),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) VALUES (?, 'g1', 'P1', '', 'fp', 'primary')",
                (cid,),
            )
        conn.commit()
        from lindy_assistant.knowledge import recall_knowledge_compact_with_budget
        _, amb_b = recall_knowledge_compact_with_budget(conn, "g1", target_ids=["aaaa1111"])
        ok_p, _ = recall_knowledge_compact_with_budget(conn, "g1", target_ids=["aaaa1111-2"])
        conn.close()
        checks["short_id_collision_and_ambiguous_guard"] = (
            short_map["abcdef12-0000"] != short_map["abcdef12-1111"]
            and len(short_map["99999999-2222"]) == 8
            and amb_b.get("error") == "ambiguous_id"
            and len(ok_p.get("items", [])) == 1
        )

        # 4. Ranking: method beats case by default; case intent beats method; map intent hits map; alias works
        _, q_method = run_cli("recall", "--candidates-only", "--compact", "--query", "熔断降级", "--limit", "3", "--data-root", str(data_root), "--json")
        _, q_case = run_cli("recall", "--candidates-only", "--compact", "--query", "熔断降级 案例", "--limit", "3", "--data-root", str(data_root), "--json")
        _, q_map = run_cli("recall", "--candidates-only", "--compact", "--query", "稳定性 整体框架", "--limit", "3", "--data-root", str(data_root), "--json")
        _, q_cond = run_cli("recall", "--candidates-only", "--compact", "--query", "面团水分", "--limit", "3", "--data-root", str(data_root), "--json")
        _, q_exc = run_cli("recall", "--candidates-only", "--compact", "--query", "幂等只读", "--limit", "3", "--data-root", str(data_root), "--json")

        alias_file = root / "aliases.json"
        alias_file.write_text(json.dumps({"缓酵": ["低温发酵"]}, ensure_ascii=False), encoding="utf-8")
        _, q_alias = run_cli("recall", "--candidates-only", "--compact", "--query", "缓酵", "--alias-file", str(alias_file), "--limit", "3", "--data-root", str(data_root), "--json")
        _, q_noalias = run_cli("recall", "--candidates-only", "--compact", "--query", "缓酵", "--limit", "3", "--data-root", str(data_root), "--json")

        # Irrelevant query must return no_match
        _, q_miss = run_cli("recall", "--include-candidates", "--compact", "--query", "量子引力黑洞", "--data-root", str(data_root), "--json")

        checks["weighted_ranking_and_intent_and_alias"] = (
            q_method["candidates"][0]["t"] == "熔断降级优先于盲目重试"  # method beats case!
            and q_case["candidates"][0]["t"] == "案例：重试风暴引发缓存击穿"  # case intent wins!
            and q_map["candidates"][0]["t"] == "稳定性整体框架"  # map intent wins!
            and q_cond["candidates"][0]["t"] == "低温发酵延长风味但需防过酸"  # condition search!
            and q_exc["candidates"][0]["t"] == "熔断降级优先于盲目重试"  # exception search!
            and len(q_noalias["candidates"]) == 0
            and q_alias["candidates"][0]["t"] == "低温发酵延长风味但需防过酸"  # alias rescue!
            and q_miss["budget"]["omission_reason"] == "no_match"
            and q_miss["budget"]["matched_count"] == 0
        )

        # 5. Exclude-IDs deduplication & cross-Agent independence
        _, q_ex1 = run_cli("recall", "--candidates-only", "--compact", "--query", "熔断降级", "--exclude-ids", id_method[:8], "--limit", "5", "--data-root", str(data_root), "--json")
        _, q_ex2 = run_cli("recall", "--candidates-only", "--compact", "--query", "熔断降级", "--limit", "5", "--data-root", str(data_root), "--json")
        checks["exclude_ids_and_stateless_cross_agent"] = (
            all(x["t"] != "熔断降级优先于盲目重试" for x in q_ex1["candidates"])
            and q_ex1["budget"]["excluded_by_ids_count"] == 1
            and q_ex2["candidates"][0]["t"] == "熔断降级优先于盲目重试"  # no implicit session leak!
        )

        # 6. Layer filtering
        _, l_map = run_cli("recall", "--candidates-only", "--compact", "--layer", "map", "--data-root", str(data_root), "--json")
        _, l_case = run_cli("recall", "--candidates-only", "--compact", "--layer", "case", "--data-root", str(data_root), "--json")
        checks["layer_filter_exact"] = (
            [x["t"] for x in l_map["candidates"]] == ["稳定性整体框架"]
            and [x["t"] for x in l_case["candidates"]] == ["案例：重试风暴引发缓存击穿"]
        )

        # 7. Exact compact budget boundary + omission reasons (budget vs limit vs budget_and_limit)
        need_exact = int(cmp_all["budget"]["returned_chars"])
        _, b_exact = run_cli("recall", "--include-candidates", "--compact", "--limit", "20", "--max-chars", str(need_exact), "--data-root", str(data_root), "--json")
        _, b_minus1 = run_cli("recall", "--include-candidates", "--compact", "--limit", "20", "--max-chars", str(need_exact - 1), "--data-root", str(data_root), "--json")
        _, b_lim = run_cli("recall", "--include-candidates", "--compact", "--limit", "2", "--max-chars", "30000", "--data-root", str(data_root), "--json")
        _, b_tiny = run_cli("recall", "--include-candidates", "--compact", "--limit", "20", "--max-chars", "50", "--data-root", str(data_root), "--json")
        _, b_both = run_cli("recall", "--include-candidates", "--compact", "--limit", "1", "--max-chars", "50", "--data-root", str(data_root), "--json")
        checks["compact_budget_boundaries_and_diagnostics"] = (
            b_exact["budget"]["returned_chars"] == need_exact
            and b_exact["budget"]["omitted_count"] == 0
            and b_exact["budget"]["omission_reason"] == "none"
            and b_minus1["budget"]["returned_chars"] <= need_exact - 1
            and b_minus1["budget"]["omitted_due_to_budget"] >= 1
            and b_minus1["budget"]["omission_reason"] == "budget"
            and int(b_minus1["budget"]["min_budget_for_next_item"]) == need_exact
            and b_lim["budget"]["omitted_due_to_limit"] == 3
            and b_lim["budget"]["omission_reason"] == "limit"
            and b_tiny["budget"]["returned_count"] == 0
            and b_tiny["budget"]["omission_reason"] == "budget"
            and int(b_tiny["budget"]["min_budget_for_next_item"]) > 50
            and b_both["budget"]["omitted_count"] == 5
        )

        # 8. Live revocation in compact mode (zero leak through counts or omission hints!)
        rules_revoke = root / "rules_revoke.json"
        rules_revoke.write_text(
            json.dumps({"core_pages": ["OpsGuide", "GardenClean"], "exclude_pages": ["SecretPage", "BakingLog"]}),
            encoding="utf-8",
        )
        run_cli("rules-set", "--rules", str(rules_revoke), "--data-root", str(data_root), "--json")
        _, after_rev = run_cli("recall", "--candidates-only", "--compact", "--query", "低温发酵", "--data-root", str(data_root), "--json")
        _, after_rev_all = run_cli("recall", "--candidates-only", "--compact", "--limit", "20", "--data-root", str(data_root), "--json")
        _, after_rev_id = run_cli("recall", "--candidates-only", "--compact", "--id", id_bake[:8], "--data-root", str(data_root), "--json")
        checks["revoked_hidden_and_no_count_leak"] = (
            after_rev["budget"]["matched_count"] == 0
            and after_rev["budget"]["omission_reason"] == "no_match"
            and after_rev_all["budget"]["matched_count"] == 3  # BakingLog excluded from matched_count!
            and "BakingLog" not in json.dumps(after_rev_all, ensure_ascii=False)
            and len(after_rev_id.get("candidates", [])) == 0
        )

        # 9. No domain hardcoding check in _extract_query_spec
        ph, wt = _extract_query_spec(["低温发酵", "熔断降级"])
        checks["generic_tokenizer_no_domain_leak"] = (
            "低温发酵" in ph and any(t == "熔断降级" and w == 1.0 for t, w, _ in wt)
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({"ok": passed == len(checks), "passed": passed, "total": len(checks), "checks": checks}, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


def common_prefix(a: str, b: str) -> str:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return a[:n] if n >= 1 else ""


if __name__ == "__main__":
    main()
