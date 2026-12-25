"""Isolated pure-stdlib tests for v0.3.37 semantic productization (all 12 scenarios).

Never downloads real models, never touches formal DB/model, uses local HTTP mock server & temp dirs.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import resolve_paths
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.semantic import (
    MODEL_DOWNLOAD_SOURCES,
    MODEL_SPECS,
    ModelFileSpec,
    ModelSpec,
    compute_install_prompt_info,
    compute_semantic_allowed_ids,
    compute_semantic_fact_hashes,
    ensure_semantic_index_synced,
    get_semantic_status,
    install_model,
    search_semantic_vectors,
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
    )
    payload = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout + r.stderr}
    return r.returncode, payload


def _unit_vec(vals: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [v / n for v in vals]


def _make_mock_spec(payloads: dict[str, bytes]) -> ModelSpec:
    files = tuple(
        ModelFileSpec(
            rel_path=rel,
            url_path=rel,
            expected_bytes=len(data),
            sha256_prefix=hashlib.sha256(data).hexdigest(),
        )
        for rel, data in payloads.items()
    )
    return ModelSpec(
        model_id="mock-m",
        hf_repo="mock/m",
        hf_revision="0000",
        license_note="MIT",
        dim=3,
        max_seq_len=64,
        pooling="cls",
        query_prefix="",
        passage_prefix="",
        recommended_min_score=0.5,
        files=files,
    )


def test_no_model_prompt_cooldown_decline_and_sources() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        data = root / "data"
        data.mkdir()
        env_x = {"LINDY_MODEL_ROOT": str(root / "empty_models")}

        # 1. Clean no-model install: status & resume work normally and surface prompt
        rc_s, st = _cli(data, "status", env_extra=env_x)
        assert rc_s == 0 and st["semantic_status"] == "not_installed"
        ip = st.get("semantic_install_prompt")
        assert isinstance(ip, dict) and ip["should_prompt"] is True and ip["recommended_model"] == "bge-m3"
        assert "558" in ip["message"] or "586" in ip["message"]

        # 2. Ignoring prompt does NOT block base workflow
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "Guide.md").write_text("- Keep soil airy.\n", encoding="utf-8")
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["Guide"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "G", "--path", str(notes), "--default", env_extra=env_x)[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p), env_extra=env_x)[0] == 0
        assert _cli(data, "scan", env_extra=env_x)[0] == 0

        rc_r, res = _cli(data, "resume", "--mode", "daily", env_extra=env_x)
        assert rc_r == 0 and res.get("semantic_install_prompt", {}).get("should_prompt") is True

        # 3. Snooze cooldown suppresses prompt without permanently dismissing
        rc_sn, sn = _cli(data, "semantic-decline", "--snooze-days", "7", env_extra=env_x)
        assert rc_sn == 0 and sn["ok"] is True
        _, st_sn = _cli(data, "status", env_extra=env_x)
        assert "semantic_install_prompt" not in st_sn
        _, sst_sn = _cli(data, "semantic-status", env_extra=env_x)
        assert sst_sn["install_prompt"]["reason"] == "cooldown"

        # 4. Permanent decline suppresses prompt; --reset restores it
        assert _cli(data, "semantic-decline", env_extra=env_x)[0] == 0
        _, sst_d = _cli(data, "semantic-status", env_extra=env_x)
        assert sst_d["install_prompt"]["reason"] == "dismissed"
        assert _cli(data, "semantic-decline", "--reset", env_extra=env_x)[0] == 0
        _, sst_re = _cli(data, "semantic-status", env_extra=env_x)
        assert sst_re["install_prompt"]["should_prompt"] is True

        # 5. Unauthorized / unverified source download MUST be rejected
        rc_no, r_no = _cli(data, "semantic-install", "--model", "bge-m3", env_extra=env_x)
        assert rc_no == 2 and r_no["error"] == "explicit_download_approval_required"
        rc_bad, r_bad = _cli(data, "semantic-install", "--model", "bge-m3", "--source", "unverified-mirror", "--approve-download", env_extra=env_x)
        assert rc_bad == 2 and "unknown_or_unverified_source" in r_bad["error"]

        # 6. Verified source metadata is honest (1 official HF + verified CN mirrors)
        bge_srcs = {s.source_id: s.kind for s in MODEL_DOWNLOAD_SOURCES["bge-m3"]}
        assert bge_srcs["huggingface"] == "official"
        assert bge_srcs["modelscope"] == "mirror_cn"
        assert bge_srcs["hf-mirror"] == "mirror_cn"

        # 7. Already-installed status does NOT prompt
        ip_done = compute_install_prompt_info(status="ready", enabled=True, prompt_dismissed=False, last_shown_at=None)
        assert ip_done["should_prompt"] is False and ip_done["reason"] == "already_installed"


def test_mock_mirror_resume_retry_tamper_and_skip_redownload() -> None:
    payloads = {
        "onnx/model_int8.onnx": b"MOCK-ONNX-WEIGHTS-" * 20,
        "tokenizer.json": b'{"tok": true}',
    }
    mock_spec = _make_mock_spec(payloads)
    hits: dict[str, int] = {}
    mode = {"tamper": False, "fail_once": True}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            rel = self.path.lstrip("/")
            hits[rel] = hits.get(rel, 0) + 1
            if mode["fail_once"] and rel == "onnx/model_int8.onnx" and hits[rel] == 1:
                self.send_response(500)
                self.end_headers()
                return
            data = payloads.get(rel)
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            if mode["tamper"] and rel == "tokenizer.json":
                data = b'{"tok":  000}'  # Same byte length (13B), tampered content -> must trip SHA-256!
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                start = int(rng.split("=")[1].split("-")[0])
                chunk = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(MODEL_SPECS, {"mock-m": mock_spec}, clear=False), mock.patch.dict(os.environ, {"LINDY_MODEL_ROOT": str(Path(td) / "models")}):
            paths = resolve_paths(data_root_override=Path(td) / "data")
            base_url = f"http://127.0.0.1:{port}"

            # Tampered mirror file rejected and .part cleaned
            mode["tamper"] = True
            mode["fail_once"] = False
            ok_bad, res_bad = install_model(paths, "mock-m", approve_download=True, base_url_override=base_url)
            assert not ok_bad and "download_sha256_mismatch" in str(res_bad.get("error"))
            assert not (Path(td) / "models" / "mock-m" / "tokenizer.json.part").exists()

            # Pre-seed partial .part in a fresh model root + transient HTTP 500 -> retry + HTTP 206 resume succeeds!
            with mock.patch.dict(os.environ, {"LINDY_MODEL_ROOT": str(Path(td) / "models_resume")}):
                mode["tamper"] = False
                mode["fail_once"] = True
                hits.clear()
                part_p = Path(td) / "models_resume" / "mock-m" / "onnx" / "model_int8.onnx.part"
                part_p.parent.mkdir(parents=True, exist_ok=True)
                part_p.write_bytes(payloads["onnx/model_int8.onnx"][:50])
                ok_dl, res_dl = install_model(paths, "mock-m", approve_download=True, base_url_override=base_url)
                assert ok_dl and res_dl["already_installed"] is False
                assert hits["onnx/model_int8.onnx"] >= 2

                # Repeat install short-circuits with ZERO network requests!
                hits.clear()
                ok_skip, res_skip = install_model(paths, "mock-m", approve_download=True, base_url_override=base_url)
                assert ok_skip and res_skip["already_installed"] is True and hits == {}
    finally:
        srv.shutdown()
        srv.server_close()


def test_auto_incremental_sync_revise_retract_revoke_multiagent_and_partial() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "Ops.md").write_text("- Cache stampede note.\n", encoding="utf-8")
        data = root / "data"
        data.mkdir()
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["Ops"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "Eng", "--path", str(notes), "--default")[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p))[0] == 0
        assert _cli(data, "scan")[0] == 0

        paths = resolve_paths(data_root_override=data)
        conn = open_store(paths.state_db)
        try:
            gid = conn.execute("SELECT graph_id FROM catalog_state LIMIT 1").fetchone()[0]
            fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE page='Ops'").fetchone()[0]
            encode_calls: list[int] = []

            def fake_embed(texts: list[str]) -> list[list[float]]:
                encode_calls.append(len(texts))
                out = []
                for tx in texts:
                    if "缓存击穿" in tx:
                        out.append(_unit_vec([1.0, 0.0, 0.0]))
                    elif "连接池" in tx:
                        out.append(_unit_vec([0.0, 1.0, 0.0]))
                    else:
                        out.append(_unit_vec([0.0, 0.0, 1.0]))
                return out

            # Agent A adds note item -> auto-sync encodes 1 item
            _, i1 = _cli(data, "ingest", "--source-page", "Ops", "--source-fp", fp,
                         "--topic", "Eng", "--title", "缓存击穿防护", "--content", "缓存击穿用 singleflight。",
                         "--kind", "candidate", "--agent", "Agent-A")
            k1 = i1["result"]
            s1 = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", embed_passages_fn=fake_embed)
            assert s1["encoded_items"] == 1 and len(encode_calls) == 1

            # Steady-state second sync makes ZERO embedder calls!
            s1b = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", embed_passages_fn=fake_embed)
            assert s1b["encoded_items"] == 0 and len(encode_calls) == 1

            # Agent B adds dialogue candidate -> next sync picks it up automatically
            _, i2 = _cli(data, "ingest", "--dialogue-source", "--dialogue-basis", "user_statement",
                         "--topic", "Eng", "--title", "连接池经验", "--content", "连接池上限别设太大。",
                         "--kind", "candidate", "--agent", "Agent-B")
            k2 = i2["result"]
            s2 = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", embed_passages_fn=fake_embed)
            assert s2["encoded_items"] == 1 and len(encode_calls) == 2

            # Revision replaces old vector so old query stops hitting k1!
            assert _cli(data, "ingest", "--source-page", "Ops", "--source-fp", fp,
                        "--topic", "Eng", "--title", "其他经验", "--content", "完全不同的主题内容。",
                        "--kind", "candidate", "--revise-id", k1, "--expected-rev", "1")[0] == 0
            # Before sync, fact_hash check skips stale k1 vector!
            allowed = compute_semantic_allowed_ids(conn, gid, ScopeRules(core_pages=["Ops"]), include_candidates=True)
            hashes = compute_semantic_fact_hashes(conn, gid, allowed)
            _, hits_pre, _ = search_semantic_vectors(
                vector_db_path(paths, gid), _unit_vec([1.0, 0.0, 0.0]), allowed,
                expected_instance_id=json.loads((data / "instance.json").read_text())["instance_id"],
                expected_graph_id=gid, expected_model_id="bge-m3", min_score=0.5, expected_fact_hashes=hashes,
            )
            assert all(kid != k1 for kid, _ in hits_pre)
            # After auto-sync, k1 vector is updated and still does not hit old query
            s3 = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", embed_passages_fn=fake_embed)
            assert s3["encoded_items"] == 1
            _, hits_post, _ = search_semantic_vectors(
                vector_db_path(paths, gid), _unit_vec([1.0, 0.0, 0.0]), allowed,
                expected_instance_id=json.loads((data / "instance.json").read_text())["instance_id"],
                expected_graph_id=gid, expected_model_id="bge-m3", min_score=0.5,
            )
            assert all(kid != k1 for kid, _ in hits_post)

            # Retract purges k2 in pure SQLite (ZERO model calls!)
            calls_before_ret = len(encode_calls)
            assert _cli(data, "retract", "--id", k2, "--expected-rev", "1", "--reason", "done")[0] == 0
            s4 = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", embed_passages_fn=fake_embed)
            assert s4["removed_items"] == 1 and s4["encoded_items"] == 0 and len(encode_calls) == calls_before_ret

            # Permission revoke hides k1 before scoring
            save_persisted_rules(data, gid, ScopeRules(core_pages=[], exclude_pages=["Ops"]))
            allowed_rev = compute_semantic_allowed_ids(conn, gid, ScopeRules(core_pages=[], exclude_pages=["Ops"]), include_candidates=True)
            assert k1 not in allowed_rev

            # Bounded partial sync (max_items_per_sync=1) when >1 new items exist
            for n in range(2):
                _cli(data, "ingest", "--dialogue-source", "--dialogue-basis", "user_statement",
                     "--topic", "Batch", "--title", f"批量{n}", "--content", f"连接池 batch {n}", "--kind", "candidate")
            s5 = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", max_items_per_sync=1, embed_passages_fn=fake_embed)
            assert s5["encoded_items"] == 1 and s5["partial"] is True and s5["remaining_items"] == 1
            s6 = ensure_semantic_index_synced(conn, paths, gid, model_id="bge-m3", max_items_per_sync=1, embed_passages_fn=fake_embed)
            assert s6["encoded_items"] == 1 and s6["partial"] is False and s6["remaining_items"] == 0

            # Model switch triggers auto-reset and re-indexes incompatibly stored vectors (k1 + 2 batch items = 3)
            s_sw = ensure_semantic_index_synced(conn, paths, gid, model_id="multilingual-e5-base", embed_passages_fn=fake_embed)
            assert s_sw["meta_reset"] is True and s_sw["encoded_items"] == 3
            assert k1 not in compute_semantic_allowed_ids(conn, gid, ScopeRules(core_pages=[], exclude_pages=["Ops"]), include_candidates=True)
        finally:
            conn.close()


def test_privacy_check_blocks_model_and_venv_artifacts() -> None:
    import scripts.privacy_check as pc
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        subprocess.check_call(["git", "init", "-q", str(repo)])
        (repo / "m.onnx").write_bytes(b"weights")
        (repo / "a.part").write_bytes(b"tmp")
        (repo / ".worker_abc.json").write_text("{}", encoding="utf-8")
        (repo / ".venv" / "Scripts").mkdir(parents=True)
        (repo / ".venv" / "Scripts" / "python.exe").write_bytes(b"x")
        subprocess.check_call(["git", "-C", str(repo), "add", "-f", "m.onnx", "a.part", ".worker_abc.json", ".venv/Scripts/python.exe"])
        findings = pc.scan(repo, "staged")
        assert len(findings) == 4, findings


def test_recall_first_tail_pruning_and_compact_resume() -> None:
    from lindy_assistant.resume import build_dynamic_resume
    from lindy_assistant.semantic import prune_semantic_tail

    # 1. No anchor (<0.65): keep ALL hits >= 0.50 (protects weak/English/colloquial recall!)
    low_hits = [("a", 0.54), ("b", 0.51), ("c", 0.501)]
    assert prune_semantic_tail(low_hits, set(), min_score=0.50, anchor_score=0.65, max_drop=0.12) == low_hits

    # 2. Strong anchor (>=0.65): prune ONLY weak semantic-only tail, NEVER keyword hits!
    hi_hits = [("top", 0.72), ("mid", 0.62), ("weak_kw", 0.51), ("weak_sem", 0.52)]
    pruned = [k for k, _ in prune_semantic_tail(hi_hits, {"weak_kw"}, min_score=0.50, anchor_score=0.65, max_drop=0.12)]
    assert pruned == ["top", "mid", "weak_kw"], pruned

    # 3. Restricted historical checkpoints must NOT crowd out maps or recent revisions in daily resume!
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "Core.md").write_text("- Core note.\n", encoding="utf-8")
        (notes / "pages" / "Secret.md").write_text("- Hidden note.\n", encoding="utf-8")
        data = root / "data"
        data.mkdir()
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["Core"], "progressive_pages": [], "exclude_pages": ["Secret"], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "G", "--path", str(notes), "--default")[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p))[0] == 0
        assert _cli(data, "scan")[0] == 0
        conn = open_store(data / "state.db")
        try:
            fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE page='Core'").fetchone()[0]
            gid = conn.execute("SELECT graph_id FROM catalog_state WHERE page='Core'").fetchone()[0]
            assert _cli(data, "ingest", "--source-page", "Core", "--source-fp", fp, "--topic", "MapTopic", "--title", "体系地图一", "--content", "总纲", "--kind", "candidate", "--unverified-notes", "layer:map")[0] == 0
            assert _cli(data, "ingest", "--source-page", "Core", "--source-fp", fp, "--topic", "CaseTopic", "--title", "关键案例", "--content", "案例", "--kind", "candidate", "--exceptions", "例外A", "--unverified-notes", "layer:case")[0] == 0
            # Create 4 restricted checkpoints referencing excluded Secret page
            for idx in range(4):
                assert _cli(data, "task-save", "--task-id", f"old-task-{idx}", "--goal", "hidden goal text " * 6, "--pending", "Secret", "--next-step", "hidden next")[0] == 0
            res = build_dynamic_resume(conn, resolve_paths(data_root_override=data), gid, ScopeRules(core_pages=["Core"], exclude_pages=["Secret"]), mode="daily", max_chars=1800)
            assert res["budget"]["budget_exceeded"] is False
            assert len(res["maps"]) >= 1, res
            assert len(res["active_tasks"]) <= 2
            assert all(t.get("restricted") is True and "goal" not in t for t in res["active_tasks"])
            assert "hidden goal text" not in json.dumps(res, ensure_ascii=False)
        finally:
            conn.close()


if __name__ == "__main__":
    test_no_model_prompt_cooldown_decline_and_sources()
    test_mock_mirror_resume_retry_tamper_and_skip_redownload()
    test_auto_incremental_sync_revise_retract_revoke_multiagent_and_partial()
    test_privacy_check_blocks_model_and_venv_artifacts()
    test_recall_first_tail_pruning_and_compact_resume()
    print("PASS: test_semantic_productization (5/5)")
