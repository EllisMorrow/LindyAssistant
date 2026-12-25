"""Reproducible, fully anonymized synthetic retrieval benchmark tool (stdlib only).

Measures hot recall P50/P95 (adequate sample count), cold CLI latency, SQL query counts,
Python tracemalloc peak AND process RSS separately, DB size, single write / revise / retract,
FTS5 index build/rebuild, and high-invalid-ratio scenarios.

Usage:
    python scripts/bench_retrieval.py --scales 1000,10000,50000,100000
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
import tracemalloc
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.knowledge import (  # noqa: E402
    KnowledgeItem,
    ingest_l2_item,
    recall_knowledge_compact_with_budget,
    retract_knowledge_item,
)
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.search_index import rebuild_fts_index  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402

DOMAINS = ["园艺", "烘焙", "编程", "财务", "阅读", "健康", "摄影", "时间管理"]
TERMS = ["排水", "积水", "发酵", "温度", "索引", "并发", "缓存", "复盘", "边界", "反例", "光照", "湿度", "止损", "风险", "回归"]


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def _process_rss_mb() -> float | None:
    """Best-effort current process RSS in MB (stdlib only, cross-platform)."""
    if sys.platform == "win32":
        try:
            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            fn = k32.K32GetProcessMemoryInfo
            fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
            fn.restype = ctypes.c_int
            if fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024 * 1024), 2)
        except Exception:
            return None
        return None
    try:
        import resource
        ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round((ru / (1024 * 1024)) if sys.platform == "darwin" else (ru / 1024), 2)
    except Exception:
        return None


def _seed_synthetic_db(root: Path, n_items: int, *, invalid_ratio: float = 0.0, cue_density: float = 0.0) -> tuple[Path, Path, str, str, str, str, ScopeRules]:
    gdir = root / "graph"
    (gdir / "pages").mkdir(parents=True, exist_ok=True)
    n_pages = max(20, min(200, n_items // 50))
    page_names = [f"Note_{i:04d}" for i in range(n_pages)]
    for pn in page_names:
        (gdir / "pages" / f"{pn}.md").write_text(f"- {pn} 合成正文\n", encoding="utf-8")

    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    db_path = data / "state.db"
    gid = "benchgraph01"
    (data / "graphs.json").write_text(
        json.dumps(
            {
                "default_graph_id": gid,
                "graphs": [
                    {
                        "graph_id": gid,
                        "name": "bench",
                        "aliases": [],
                        "path": str(gdir),
                        "binding_verified": True,
                        "page_count": n_pages,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rules_dir = data / "rules"
    rules_dir.mkdir(exist_ok=True)
    rules_obj = {"core_pages": page_names}
    (rules_dir / f"{gid}.json").write_text(json.dumps(rules_obj, ensure_ascii=False), encoding="utf-8")
    rules = ScopeRules.from_dict(rules_obj)

    conn = open_store(db_path)
    rng = random.Random(42 + n_items)
    conn.execute("BEGIN")
    conn.executemany(
        "INSERT OR REPLACE INTO catalog_state (graph_id, page, scope_state, mtime_ns, size_bytes, fingerprint, primary_fingerprint, status, completeness) VALUES (?,?,?,?,?,?,?,?,?)",
        [(gid, pn, "core", 1000, 100, f"fp_{pn}", f"pfp_{pn}", "fresh", "complete") for pn in page_names],
    )
    ki_rows = []
    ks_rows = []
    kc_rows = []
    kcm_rows = []
    sample_id = ""
    rare_needle = f"RARE_NEEDLE_{n_items // 2}"
    cue_only_query = "wet_soil_symptom_bench"
    cue_step = int(round(1.0 / cue_density)) if cue_density > 0 else 0
    cue_target_idx = (n_items // 2) if cue_density > 0 else -1
    cue_count = 0
    for i in range(n_items):
        kid = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        if not sample_id:
            sample_id = kid
        dom = DOMAINS[i % len(DOMAINS)]
        t1 = TERMS[i % len(TERMS)]
        t2 = TERMS[(i * 7 + 3) % len(TERMS)]
        layer = "case" if (i % 5 == 0) else ("map" if (i % 20 == 0) else "judgment")
        kind = "manual_correction" if (i % 100 == 0) else "candidate"
        if invalid_ratio > 0 and (i % int(round(1.0 / invalid_ratio)) == 0):
            st = rng.choice(["withdrawn", "isolated", "stale", "superseded"])
        else:
            st = "active" if kind == "manual_correction" else "candidate"
        pn = page_names[i % n_pages]
        extra_tag = f" {rare_needle}" if i == n_items // 2 else ""
        sym_tag = " C++ >=50%" if (i % 200 == 7) else ""
        ki_rows.append(
            (
                kid, gid, f"{dom}-{layer}", f"{dom}{t1}方法#{i}",
                f"在{dom}场景中遇到{t1}与{t2}问题时，先核验实际条件与反例#{i}{extra_tag}{sym_tag}，不可盲目套用默认结论。",
                kind, st,
                json.dumps([f"{dom}背景条件{i % 7}"], ensure_ascii=False),
                json.dumps([f"极端{t2}例外{i % 5}"], ensure_ascii=False),
                "2026-12-24T00:00:00+00:00", "bench", "bench", "2026-12-24T00:00:00+00:00",
                1, "", "full", json.dumps([f"layer:{layer}"], ensure_ascii=False),
            )
        )
        ks_rows.append((kid, gid, pn, "", f"fp_{pn}", "primary"))
        if cue_step > 0 and (i % cue_step == 0 or i == cue_target_idx):
            dom_en = ["garden", "baking", "coding", "finance", "reading", "health", "photo", "timing"][i % 8]
            phen_txt = f"{cue_only_query} 表面正常但实际出现异常征兆{i % 13}" if i == cue_target_idx else f"明明按常规处理却仍反复出现{t1}现象{i % 29}"
            alias_txt = f"{dom_en}_term_{i % 50}"
            kc_rows.append((str(uuid.uuid4()), kid, gid, "alias", alias_txt, alias_txt.lower(), "benchhash", "active", "2026-12-24T00:00:00+00:00", "bench", 1))
            kc_rows.append((str(uuid.uuid4()), kid, gid, "phenomenon_cue", phen_txt, phen_txt.lower(), "benchhash", "active", "2026-12-24T00:00:00+00:00", "bench", 1))
            kc_rows.append((str(uuid.uuid4()), kid, gid, "confusable", f"易混概念{t2}", f"易混概念{t2}".lower(), "benchhash", "active", "2026-12-24T00:00:00+00:00", "bench", 1))
            kcm_rows.append((kid, gid, 1, "2026-12-24T00:00:00+00:00"))
            cue_count += 3
    conn.executemany(
        """INSERT INTO knowledge_items
           (knowledge_id, graph_id, topic, title, content, kind, status, conditions_json, exceptions_json,
            created_at, created_by, updated_by, updated_at, revision, supersedes_id, evidence_scope, unverified_notes_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ki_rows,
    )
    conn.executemany(
        "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) VALUES (?,?,?,?,?,?)",
        ks_rows,
    )
    if kc_rows:
        conn.executemany(
            "INSERT INTO knowledge_cues (cue_id, knowledge_id, graph_id, cue_kind, cue_text, cue_norm, fact_hash, status, created_at, created_by, cue_rev) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            kc_rows,
        )
        conn.executemany(
            "INSERT INTO knowledge_cue_meta (knowledge_id, graph_id, cue_rev, updated_at) VALUES (?,?,?,?)",
            kcm_rows,
        )
    conn.commit()
    conn.close()
    return data, db_path, gid, sample_id, rare_needle, (cue_only_query if cue_count else ""), rules


def _run_scale(n_items: int, *, hot_iters: int, cli_iters: int, invalid_ratio: float = 0.0, cue_density: float = 0.0) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix=f"lindy-bench-{n_items}-") as td:
        root = Path(td)
        data, db_path, gid, full_id, rare_needle, cue_only_q, rules = _seed_synthetic_db(
            root, n_items, invalid_ratio=invalid_ratio, cue_density=cue_density
        )
        conn = open_store(db_path)
        rebuild_info = rebuild_fts_index(conn, commit=True)

        cases = {
            "normal_kw": {"query": "排水 积水", "include_candidates": True},
            "broad_kw": {"query": "条件 反例", "include_candidates": True},
            "exact_term": {"query": rare_needle, "include_candidates": True},
            "symbol_kw": {"query": "C++ >=50%", "include_candidates": True},
            "no_result": {"query": "完全不存在的虚构词XYZ999", "include_candidates": True},
            "browse": {"query": None, "include_candidates": True},
            "by_full_id": {"target_ids": [full_id], "include_candidates": True},
            "by_short_id": {"target_ids": [full_id[:8]], "include_candidates": True},
        }
        if cue_only_q:
            cases["cue_only"] = {"query": cue_only_q, "include_candidates": True}
        hot: dict[str, dict[str, object]] = {}
        # Warm once outside timing
        for kw in cases.values():
            recall_knowledge_compact_with_budget(conn, gid, effective_rules=rules, limit=20, max_chars=8000, **kw)

        for name, kw in cases.items():
            times: list[float] = []
            # Uncontaminated timing (no tracemalloc / SQL trace)
            for _ in range(hot_iters):
                t0 = time.perf_counter()
                payload, info = recall_knowledge_compact_with_budget(conn, gid, effective_rules=rules, limit=20, max_chars=8000, **kw)
                times.append((time.perf_counter() - t0) * 1000.0)
            # Separate instrumentation pass for SQL count + tracemalloc peak
            sql_cnt = [0]
            conn.set_trace_callback(lambda _s: sql_cnt.__setitem__(0, sql_cnt[0] + 1))
            tracemalloc.start()
            recall_knowledge_compact_with_budget(conn, gid, effective_rules=rules, limit=20, max_chars=8000, **kw)
            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            conn.set_trace_callback(None)
            hot[name] = {
                "samples": len(times),
                "p50_ms": _pct(times, 50),
                "p95_ms": _pct(times, 95),
                "min_ms": round(min(times), 2),
                "max_ms": round(max(times), 2),
                "sql_count": sql_cnt[0],
                "returned": info.get("returned_count", 0),
                "capped": bool(info.get("candidate_pool_capped")),
                "py_peak_mb": round(peak_bytes / (1024 * 1024), 2),
            }

        # Single write / revise / retract timing
        t0 = time.perf_counter()
        ok_w, new_kid = ingest_l2_item(
            conn,
            data / "knowledge",
            KnowledgeItem(
                topic="园艺-judgment", title="基准写入", content="测量单条写入延迟",
                kind="candidate", source_graph_id=gid, source_page="Note_0000", source_fingerprint="fp_Note_0000",
            ),
            effective_rules=rules,
        )
        write_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t1 = time.perf_counter()
        ok_rv, _ = ingest_l2_item(
            conn,
            data / "knowledge",
            KnowledgeItem(
                topic="园艺-judgment", title="基准修订", content="测量单条修订延迟",
                kind="candidate", source_graph_id=gid, source_page="Note_0000", source_fingerprint="fp_Note_0000",
                knowledge_id=new_kid if ok_w else "", expected_rev=1,
            ),
            effective_rules=rules,
        )
        revise_ms = round((time.perf_counter() - t1) * 1000.0, 2)

        t2 = time.perf_counter()
        ok_rt, _ = retract_knowledge_item(conn, data / "knowledge", gid, new_kid, 2, reason="bench", effective_rules=rules)
        retract_ms = round((time.perf_counter() - t2) * 1000.0, 2)

        rss_mb = _process_rss_mb()
        db_bytes = sum(p.stat().st_size for p in data.glob("state.db*") if p.is_file())
        conn.close()

        cli_kw: list[float] = []
        cli_id: list[float] = []
        for _ in range(cli_iters):
            ta = time.perf_counter()
            subprocess.run(
                [sys.executable, str(LAUNCHER), "recall", "--compact", "--include-candidates", "--query", "排水 积水", "--data-root", str(data), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            cli_kw.append((time.perf_counter() - ta) * 1000.0)
            tb = time.perf_counter()
            subprocess.run(
                [sys.executable, str(LAUNCHER), "recall", "--compact", "--include-candidates", "--id", full_id, "--data-root", str(data), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            cli_id.append((time.perf_counter() - tb) * 1000.0)

        return {
            "n_items": n_items,
            "invalid_ratio": invalid_ratio,
            "cue_density": cue_density,
            "db_mb": round(db_bytes / (1024 * 1024), 2),
            "process_rss_mb": rss_mb,
            "fts_rebuild": rebuild_info,
            "single_write_ms": write_ms,
            "single_revise_ms": revise_ms,
            "single_retract_ms": retract_ms,
            "write_ok": ok_w and ok_rv and ok_rt,
            "hot": hot,
            "cli_kw_p50_ms": _pct(cli_kw, 50) if cli_kw else None,
            "cli_kw_p95_ms": _pct(cli_kw, 95) if cli_kw else None,
            "cli_id_p95_ms": _pct(cli_id, 95) if cli_id else None,
        }


def main() -> int:
    ap = argparse.ArgumentParser(description="Anonymized synthetic retrieval benchmark for Lindy Assistant.")
    ap.add_argument("--scales", default="1000,10000", help="Comma-separated item counts (e.g. 1000,10000,50000,100000).")
    ap.add_argument("--hot-iters", type=int, default=20, help="Measured hot iterations per query.")
    ap.add_argument("--cli-iters", type=int, default=5, help="Measured cold CLI iterations.")
    ap.add_argument("--include-invalid", action="store_true", help="Also run 10k with 50%% invalid/withdrawn/isolated rows.")
    ap.add_argument("--cue-densities", default="0", help="Comma-separated fraction of items with sparse cues (e.g. 0,0.2,0.5).")
    ap.add_argument("--out", default="", help="Optional path to save JSON report.")
    args = ap.parse_args()

    scales = [int(s.strip()) for s in args.scales.split(",") if s.strip()]
    densities = [float(x.strip()) for x in args.cue_densities.split(",") if x.strip()]
    report: dict[str, object] = {
        "env": {
            "os": platform.platform(),
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
        },
        "scales": [],
    }
    out_scales: list[dict[str, object]] = report["scales"]  # type: ignore[assignment]
    for n in scales:
        for dens in densities:
            sc = _run_scale(n, hot_iters=args.hot_iters, cli_iters=args.cli_iters, invalid_ratio=0.0, cue_density=dens)
            out_scales.append(sc)
            cue_p95 = sc["hot"]["cue_only"]["p95_ms"] if "cue_only" in sc["hot"] else None
            print(
                f"SCALE {n} cue_dens={dens}: rebuild={sc['fts_rebuild']['elapsed_ms']}ms "
                f"kw_p95={sc['hot']['normal_kw']['p95_ms']}ms cue_only_p95={cue_p95}ms "
                f"broad_p95={sc['hot']['broad_kw']['p95_ms']}ms "
                f"exact_p95={sc['hot']['exact_term']['p95_ms']}ms sym_p95={sc['hot']['symbol_kw']['p95_ms']}ms "
                f"miss_p95={sc['hot']['no_result']['p95_ms']}ms browse_p95={sc['hot']['browse']['p95_ms']}ms "
                f"id_p95={sc['hot']['by_full_id']['p95_ms']}ms "
                f"w/rv/rt={sc['single_write_ms']}/{sc['single_revise_ms']}/{sc['single_retract_ms']}ms "
                f"db={sc['db_mb']}MB rss={sc['process_rss_mb']}MB",
                flush=True,
            )
    if args.include_invalid:
        sc_inv = _run_scale(10_000, hot_iters=args.hot_iters, cli_iters=args.cli_iters, invalid_ratio=0.5)
        out_scales.append(sc_inv)
        print(
            f"SCALE 10000 (50% invalid): kw_p95={sc_inv['hot']['normal_kw']['p95_ms']}ms "
            f"broad_p95={sc_inv['hot']['broad_kw']['p95_ms']}ms "
            f"browse_p95={sc_inv['hot']['browse']['p95_ms']}ms "
            f"id_p95={sc_inv['hot']['by_full_id']['p95_ms']}ms db={sc_inv['db_mb']}MB",
            flush=True,
        )
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
