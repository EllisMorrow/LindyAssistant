"""Pure-stdlib regression tests for Gen-2 WP1 closures, WP4 resume/links, and WP2/WP3 semantic engine."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import resolve_paths
from lindy_assistant.resume import build_1hop_relations, build_dynamic_resume, compute_visible_state_token
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.search_index import build_fts_match_expressions
from lindy_assistant.semantic import (
    MODEL_SPECS,
    build_chunks_for_item,
    get_semantic_status,
    rrf_fuse,
    search_semantic_vectors,
    sync_semantic_index,
    vector_db_path,
)
from lindy_assistant.store import open_store

RUN_LINDY = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _cli(data_root: Path, *args: str, env_extra: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["APPDATA"] = str(data_root.parent / "_app")
    env["LOCALAPPDATA"] = str(data_root.parent / "_app")
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(
        [sys.executable, str(RUN_LINDY), *args, "--data-root", str(data_root), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    payload = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout + r.stderr}
    return r.returncode, payload


def _unit_vec(vals: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [v / n for v in vals]


def test_wp1_stage_c_preserves_negation_order_comparison() -> None:
    # Crucial logical terms MUST stay intact in Stage-C loose fallback!
    for term, must_keep in [
        ("参数校验失败之后不能自动重试必须先记录", ['"之后"', '"不能"', '"自动"', '"重试"']),
        ("在数据库迁移之前不要直接回滚容器镜像", ['"之前"', '"不要"', '"回滚"']),
        ("同样症状在不同条件下不是相同结论", ['"不同"', '"不是"']),
        ("没有幂等键时不会安全重试避免重复扣款", ['"没有"', '"不会"']),
        ("连接池太多或太少都会造成性能异常", ['"太多"', '"太少"']),
    ]:
        _, _, loose = build_fts_match_expressions([term])
        for tok in must_keep:
            assert tok in loose, f"Logical token {tok} stripped from {term!r}: {loose}"


def test_wp1_stale_cue_reported_on_revision() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "Playbook.md").write_text("- Do not retry 422 errors.\n", encoding="utf-8")
        data = root / "data"
        data.mkdir()
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["Playbook"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "Eng", "--path", str(notes), "--default")[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p))[0] == 0
        assert _cli(data, "scan")[0] == 0
        conn = open_store(data / "state.db")
        fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE page='Playbook'").fetchone()[0]
        conn.close()

        rc, ing = _cli(
            data, "ingest", "--source-page", "Playbook", "--source-fp", fp,
            "--topic", "Eng", "--title", "Retry rule", "--content", "Never retry 422 validation errors.",
            "--kind", "candidate", "--alias-cues", "http 422", "--phenomenon-cues", "validation retry loop",
        )
        assert rc == 0
        kid = ing["result"]
        rc2, rev = _cli(
            data, "ingest", "--source-page", "Playbook", "--source-fp", fp,
            "--topic", "Eng", "--title", "Retry rule", "--content", "Never retry 400 or 422 validation errors.",
            "--kind", "candidate", "--revise-id", kid, "--expected-rev", "1",
        )
        assert rc2 == 0, rev
        assert rev.get("stale_cues", {}).get("stale_count") == 2
        assert rev["stale_cues"]["cue_refresh_recommended"] is True
        assert rev["stale_cues"]["knowledge_id"] == kid


def test_wp4_resume_state_token_and_1hop_links() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "CacheGuide.md").write_text("- Use singleflight\n  id:: aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa\n", encoding="utf-8")
        (notes / "pages" / "SecretPage.md").write_text("- Confidential draft\n", encoding="utf-8")
        data = root / "data"
        data.mkdir()
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["CacheGuide", "SecretPage"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "Ops", "--path", str(notes), "--default")[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p))[0] == 0
        assert _cli(data, "scan")[0] == 0
        conn = open_store(data / "state.db")
        fps = {r[0]: r[1] for r in conn.execute("SELECT page, fingerprint FROM catalog_state").fetchall()}
        gid = conn.execute("SELECT graph_id FROM catalog_state LIMIT 1").fetchone()[0]
        conn.close()

        # Two items citing exact same (page, block UUID) -> must flag same_source_non_independent
        blk = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        _, i1 = _cli(data, "ingest", "--source-page", "CacheGuide", "--source-fp", fps["CacheGuide"],
                     "--source-block-id", blk, "--topic", "Caching", "--title", "Singleflight core",
                     "--content", "Use singleflight on hot key expiry.", "--kind", "candidate")
        _, i2 = _cli(data, "ingest", "--source-page", "CacheGuide", "--source-fp", fps["CacheGuide"],
                     "--source-block-id", blk, "--topic", "Caching", "--title", "Singleflight note",
                     "--content", "Same block recap.", "--kind", "candidate")
        _, sec = _cli(data, "ingest", "--source-page", "SecretPage", "--source-fp", fps["SecretPage"],
                      "--topic", "Private", "--title", "Secret item", "--content", "Secret body.", "--kind", "candidate")
        k1, k2 = i1["result"], i2["result"]

        # Daily resume works read-only with semantic_status=not_installed
        rc_r, res_daily = _cli(data, "resume", "--mode", "daily")
        assert rc_r == 0 and res_daily["ok"] is True
        assert res_daily["semantic_status"] == "not_installed"
        tok0 = res_daily["state_token"]
        assert tok0 and len(tok0) == 16

        # Same-count in-place revision MUST change state_token!
        rc_rv, res_rv = _cli(data, "ingest", "--source-page", "CacheGuide", "--source-fp", fps["CacheGuide"],
                             "--source-block-id", blk, "--topic", "Caching", "--title", "Singleflight core",
                             "--content", "Use singleflight on hot key expiry.", "--kind", "candidate",
                             "--exceptions", "Skip for unique random keys", "--revise-id", k1, "--expected-rev", "1")
        assert rc_rv == 0, res_rv
        _, res_after_rev = _cli(data, "resume", "--mode", "daily")
        assert res_after_rev["state_token"] != tok0, "state_token must detect same-count in-place revision!"
        tok1 = res_after_rev["state_token"]

        # Retract + replace (same count) MUST change state_token!
        assert _cli(data, "retract", "--id", k2, "--expected-rev", "1", "--reason", "dup")[0] == 0
        _, i3 = _cli(data, "ingest", "--source-page", "CacheGuide", "--source-fp", fps["CacheGuide"],
                     "--source-block-id", blk, "--topic", "Caching", "--title", "Singleflight replacement",
                     "--content", "Replacement recap.", "--kind", "candidate")
        assert i3.get("ok") is True or "result" in i3
        rc_corr, corr = _cli(data, "correct", "--source-page", "CacheGuide",
                             "--topic", "Caching", "--title", "Correction on TTL", "--content", "Add jitter to TTL.")
        assert rc_corr == 0 and "knowledge_id" in corr, corr
        _, res_after_swap = _cli(data, "resume", "--mode", "daily")
        assert res_after_swap["state_token"] != tok1, "state_token must detect retract+replace swap!"

        # Check 1-hop relations appear on recall --compact --id and never include withdrawn k2
        rc_exp, exp_d = _cli(data, "recall", "--compact", "--include-candidates", "--id", k1)
        assert rc_exp == 0
        rel_links = exp_d["candidates"][0]["rel"]["links"]
        rels_by_type = {x["rel"] for x in rel_links}
        assert "manual_correction" in rels_by_type
        assert "same_source_non_independent" in rels_by_type
        assert not any(x["id"] == k2[:8] for x in rel_links), "Withdrawn peer leaked into 1-hop rel!"

        # Excluding SecretPage changes visible token, and subsequent edits to already-excluded SecretPage do NOT!
        rules_excl = ScopeRules(core_pages=["CacheGuide"], exclude_pages=["SecretPage"])
        save_persisted_rules(data, gid, rules_excl)
        _, res_excl = _cli(data, "resume", "--mode", "deep")
        assert res_excl["state_token"] != res_after_swap["state_token"]
        assert all(m["t"] != "Secret item" for m in res_excl["principles_and_corrections"])
        assert all(t["tp"] != "Private" for t in res_excl["topics"])

        # L1 recall --cards attaches permission-checked f.corr / f.ss hints and exact returned_chars!
        rc_card, card_raw = _cli(data, "recall", "--cards", "--include-candidates", "--query", "singleflight")
        assert rc_card == 0 and card_raw["ok"] is True
        c_hit = next(c for c in card_raw["candidates"] if c["id"] == k1[:8])
        assert c_hit["f"].get("corr", 0) >= 1 and c_hit["f"].get("ss", 0) >= 1
        assert all(c["t"] != "Secret item" for c in card_raw["candidates"])
        exact_len = len(json.dumps(card_raw, ensure_ascii=False, separators=(",", ":")))
        assert card_raw["budget"]["returned_chars"] == exact_len, (card_raw["budget"]["returned_chars"], exact_len)


def test_wp1_stage_c_no_irrelevant_rebound_and_semantic_cli_contracts() -> None:
    # Irrelevant everyday queries must NOT collide with technical notes via negation/order bigrams.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "DbOps.md").write_text("- 数据库迁移之前不要直接回滚，没有备份不能执行太多变更。\n", encoding="utf-8")
        data = root / "data"
        data.mkdir()
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["DbOps"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "Ops2", "--path", str(notes), "--default")[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p))[0] == 0
        assert _cli(data, "scan")[0] == 0
        conn = open_store(data / "state.db")
        fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE page='DbOps'").fetchone()[0]
        conn.close()
        assert _cli(
            data, "ingest", "--source-page", "DbOps", "--source-fp", fp,
            "--topic", "Ops", "--title", "迁移前检查", "--content", "数据库迁移之前不要直接回滚，没有备份不能执行太多变更。",
            "--kind", "candidate",
        )[0] == 0
        for irrel_q in [
            "下班回家煮面条过冷水之前还是之后拌香油，是不是不能盖锅盖煮太多",
            "手机电池掉电太多，换电池之前要不要先把系统升到最新",
        ]:
            rc_q, q_res = _cli(data, "recall", "--cards", "--include-candidates", "--query", irrel_q)
            assert rc_q == 0 and q_res.get("candidates", []) == [], f"Unexpected rebound for {irrel_q!r}: {q_res}"
        # Real topical query with negation still hits cleanly
        rc_ok, ok_res = _cli(data, "recall", "--cards", "--include-candidates", "--query", "数据库迁移之前能不能直接回滚")
        assert rc_ok == 0 and len(ok_res.get("candidates", [])) == 1, ok_res

        # semantic-idle & semantic-unload contracts work cleanly without model installed
        rc_neg, _ = _cli(data, "semantic-idle", "--minutes", "-1")
        assert rc_neg == 2
        rc_id0, id0 = _cli(data, "semantic-idle", "--minutes", "0")
        assert rc_id0 == 0 and id0["idle_minutes"] == 0.0
        rc_unl, unl = _cli(data, "semantic-unload")
        assert rc_unl == 0 and unl["ok"] is True


def test_wp2_wp3_semantic_chunking_sync_auth_and_rrf() -> None:
    # 1. Structure-aware chunking never silently truncates trailing exceptions
    long_body = "核心流程步骤说明。" * 80
    chunks = build_chunks_for_item("标题", long_body, ["高并发前提"], ["参数错误422禁止重试"])
    assert len(chunks) >= 3
    assert any(role == "cond_exc" and "参数错误422禁止重试" in txt for _, role, txt in chunks)

    # 2. RRF fusion gives independent semantic-only hits real ranking power
    fused = rrf_fuse(["a", "b"], ["c", "b"])
    fused_ids = [x[0] for x in fused]
    assert fused_ids[0] == "b" and "a" in fused_ids and "c" in fused_ids
    src_map = {x[0]: x[2] for x in fused}
    assert src_map == {"a": "keyword", "b": "both", "c": "semantic"}

    # 3. Decline-no-nag + explicit approval required for install
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        data = root / "data"
        data.mkdir()
        rc_no, res_no = _cli(data, "semantic-install", "--model", "multilingual-e5-base")
        assert rc_no == 2 and res_no["error"] == "explicit_download_approval_required"
        rc_st, st = _cli(data, "semantic-status")
        assert rc_st == 0 and st["semantic_status"] == "not_installed" and st["prompt_dismissed"] is False
        assert _cli(data, "semantic-decline")[0] == 0
        assert _cli(data, "semantic-status")[1]["prompt_dismissed"] is True

        # 4. Sync, auth pre-filtering, empty-below-threshold, and corrupt DB degradation
        paths = resolve_paths(data_root_override=data)
        conn = open_store(paths.state_db)
        try:
            gid = "g-synth"
            for kid, title, body, st_val in [
                ("11111111-1111-1111-1111-111111111111", "缓存击穿", "singleflight", "candidate"),
                ("22222222-2222-2222-2222-222222222222", "保密条目", "secret", "candidate"),
            ]:
                conn.execute(
                    "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, conditions_json, exceptions_json, created_at, updated_at, revision) VALUES (?, ?, 'T', ?, ?, 'candidate', ?, '[]', '[]', '2026-01-01', '2026-01-01', 1)",
                    (kid, gid, title, body, st_val),
                )
            conn.commit()

            def fake_embed(texts: list[str]) -> list[list[float]]:
                return [_unit_vec([1.0, 0.0, 0.0]) if "缓存" in t else _unit_vec([0.0, 1.0, 0.0]) for t in texts]

            sync1 = sync_semantic_index(conn, paths, gid, model_id="multilingual-e5-base", embed_passages_fn=fake_embed, dim=3)
            assert sync1["ok"] is True and sync1["encoded_items"] == 2
            # Second sync encodes 0 unchanged items
            sync2 = sync_semantic_index(conn, paths, gid, model_id="multilingual-e5-base", embed_passages_fn=fake_embed, dim=3)
            assert sync2["encoded_items"] == 0

            vdb = vector_db_path(paths, gid)
            # Unauthorized secret excluded BEFORE top-K
            ok, hits, _ = search_semantic_vectors(
                vdb, _unit_vec([0.0, 1.0, 0.0]), {"11111111-1111-1111-1111-111111111111"},
                expected_instance_id="", expected_graph_id=gid, expected_model_id="multilingual-e5-base",
                min_score=0.5, top_k=5,
            )
            assert ok and hits == [], f"Unauthorized vector leaked or irrelevant hit returned: {hits}"

            # Withdrawn item purged on incremental sync
            conn.execute("UPDATE knowledge_items SET status='withdrawn' WHERE knowledge_id='22222222-2222-2222-2222-222222222222'")
            conn.commit()
            sync3 = sync_semantic_index(conn, paths, gid, model_id="multilingual-e5-base", embed_passages_fn=fake_embed, dim=3)
            assert sync3["removed_items"] == 1 and sync3["total_chunks"] == 1

            # Stale derived vector (mismatched fact_hash) is skipped automatically
            ok_st, hits_st, _ = search_semantic_vectors(
                vdb, _unit_vec([1.0, 0.0, 0.0]), {"11111111-1111-1111-1111-111111111111"},
                expected_instance_id="", expected_graph_id=gid, expected_model_id="multilingual-e5-base",
                min_score=0.5, top_k=5,
                expected_fact_hashes={"11111111-1111-1111-1111-111111111111": "deadbeef00000000"},
            )
            assert ok_st and hits_st == [], f"Stale derived vector should be skipped: {hits_st}"

            # Missing/broken runtime_python degrades status to deps_missing when deps absent
            m_fake = root / "models" / "bge-m3"
            (m_fake / "onnx").mkdir(parents=True)
            (m_fake / "onnx" / "model_int8.onnx").write_bytes(b"fake")
            (m_fake / "tokenizer.json").write_text("{}", encoding="utf-8")
            (data / "config.json").write_text(json.dumps({
                "semantic_enabled": True,
                "semantic_model": "bge-m3",
                "model_root": str(root / "models"),
                "semantic_runtime_python": str(root / "nonexistent_venv" / "python.exe"),
            }), encoding="utf-8")
            st_bad = get_semantic_status(paths)
            assert st_bad["semantic_status"] == "deps_missing" or st_bad["deps_ok"] is True
            assert st_bad["runtime_python_exists"] is False

            # Corrupt index degrades cleanly
            vdb.write_bytes(b"corrupt-bytes")
            ok_c, hits_c, reason_c = search_semantic_vectors(
                vdb, _unit_vec([1.0, 0.0, 0.0]), {"11111111-1111-1111-1111-111111111111"},
                expected_instance_id="", expected_graph_id=gid, expected_model_id="multilingual-e5-base",
            )
            assert not ok_c and hits_c == [] and reason_c == "index_corrupt"
        finally:
            conn.close()


if __name__ == "__main__":
    test_wp1_stage_c_preserves_negation_order_comparison()
    test_wp1_stale_cue_reported_on_revision()
    test_wp4_resume_state_token_and_1hop_links()
    test_wp2_wp3_semantic_chunking_sync_auth_and_rrf()
    test_wp1_stage_c_no_irrelevant_rebound_and_semantic_cli_contracts()
    print("PASS: test_gen2_wp1_wp4_semantic (5/5)")
