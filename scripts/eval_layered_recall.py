"""P1-C Layered Recall Evaluation & 10k/100k Statistical Benchmark (stdlib only, isolated temp DBs).

Explicitly distinguishes:
- Local deterministic program measurements (L0 catalog, L1 cards, L2 batch read, legacy compact).
- Pre-authored simulated host AI query rewrites (NOT live GUI LLM calls).
- Formal repeated-sampling P50/P95 (`n=30` hot iterations) vs quick smoke checks.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import eval_retrieval_quality as erq  # noqa: E402
from lindy_assistant.knowledge import (  # noqa: E402
    build_knowledge_catalog,
    recall_knowledge_cards_with_budget,
    recall_knowledge_compact_with_budget,
)
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.search_index import rebuild_fts_index  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _pct(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))
    return round(s[idx], 2)


def _rss_mb() -> float:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        h = k32.GetCurrentProcess()
        fn = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(h, ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024 * 1024), 2)
        return 0.0
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    except Exception:
        return 0.0


def _eval_budget_comparison() -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="lindy-eval-p1c-") as td:
        root = Path(td)
        db = root / "corpus.db"
        kdir = root / "knowledge"
        kdir.mkdir()
        gid = "evalp1c"
        rules = ScopeRules.from_dict({"core_pages": [f"{d}笔记" for d in erq.DOMAINS]})
        conn = open_store(db)
        ids, aliases_cfg = erq._seed_corpus(conn, kdir, gid, rules)
        all_q = erq._build_queries(ids)
        eval_q = [x for x in all_q if x["split"] == "eval"]

        # 1. Equal-budget comparison on browse (formal + candidates)
        budgets = [500, 1000, 2000, 4000]
        browse_cmp = []
        for b in budgets:
            p_old, bi_old = recall_knowledge_compact_with_budget(
                conn, gid, limit=50, max_chars=b, effective_rules=rules, include_candidates=True
            )
            p_crd, bi_crd = recall_knowledge_cards_with_budget(
                conn, gid, limit=50, max_chars=b, effective_rules=rules, include_candidates=True
            )
            browse_cmp.append({
                "max_chars": b,
                "compact_returned": bi_old["returned_count"],
                "compact_chars": bi_old["returned_chars"],
                "compact_omitted_corr": bi_old.get("omitted_corrections", 0),
                "compact_omitted_exc": bi_old.get("omitted_with_exceptions", 0),
                "cards_returned": bi_crd["returned_count"],
                "cards_chars": bi_crd["returned_chars"],
                "cards_omitted_corr": bi_crd.get("omitted_corrections", 0),
                "cards_omitted_exc": bi_crd.get("omitted_with_exceptions", 0),
                "coverage_ratio": round(bi_crd["returned_count"] / max(1, bi_old["returned_count"]), 2),
            })

        # 2. L0 catalog cost on 360-item corpus
        cat = build_knowledge_catalog(conn, gid, max_chars=1200, effective_rules=rules)

        # 3. Query-level comparison: compact vs L1 cards (using pre-authored simulated rewrites) + L1->L2 top-3 expand
        # Map short_id -> full_id via direct prefix check
        all_full = {r[0][:8]: r[0] for r in conn.execute("SELECT knowledge_id FROM knowledge_items WHERE graph_id=?", (gid,)).fetchall()}
        pos_q = [q for q in eval_q if q["targets"]]
        irr_q = [q for q in eval_q if not q["targets"]]
        hits_cmp, hits_crd, hits_l2 = 0, 0, 0
        chars_cmp_sum, chars_crd_sum, chars_l1l2_sum = 0, 0, 0
        irr_fp_crd = 0
        neg_total, neg_ok_l2 = 0, 0

        for q in pos_q:
            qs = list(q["rewrites"])
            tset = set(q["targets"])
            tp = q["topic"]
            p_old, bi_old = recall_knowledge_compact_with_budget(
                conn, gid, topic=tp, queries=qs, limit=10, max_chars=2000,
                effective_rules=rules, include_candidates=True, aliases=aliases_cfg,
            )
            p_crd, bi_crd = recall_knowledge_cards_with_budget(
                conn, gid, topic=tp, queries=qs, limit=10, max_chars=1000,
                effective_rules=rules, include_candidates=True, aliases=aliases_cfg,
            )
            chars_cmp_sum += int(bi_old["returned_chars"])
            chars_crd_sum += int(bi_crd["returned_chars"])

            old_all = list(p_old.get("items", [])) + list(p_old.get("candidates", []))
            crd_all = list(p_crd.get("items", [])) + list(p_crd.get("candidates", []))
            old_ids = {all_full.get(str(x["id"])[:8], "") for x in old_all}
            crd_ids = {all_full.get(str(x["id"])[:8], "") for x in crd_all}
            if old_ids & tset:
                hits_cmp += 1
            if crd_ids & tset:
                hits_crd += 1

            # Simulated L2 expand on top 3 cards only
            pick = [str(x["id"]) for x in crd_all[:3]]
            if pick:
                p_l2, bi_l2 = recall_knowledge_compact_with_budget(
                    conn, gid, target_ids=pick, limit=3, max_chars=2000,
                    effective_rules=rules, include_candidates=True,
                )
                l2_all = list(p_l2.get("items", [])) + list(p_l2.get("candidates", []))
                l2_ids = {all_full.get(str(x["id"])[:8], "") for x in l2_all}
                chars_l1l2_sum += int(bi_crd["returned_chars"]) + int(bi_l2["returned_chars"])
                if l2_ids & tset:
                    hits_l2 += 1
                if q["cat"] == "negation":
                    neg_total += 1
                    if l2_ids & tset:
                        neg_ok_l2 += 1
            else:
                chars_l1l2_sum += int(bi_crd["returned_chars"])
                if q["cat"] == "negation":
                    neg_total += 1

        for q in irr_q:
            p_crd, _ = recall_knowledge_cards_with_budget(
                conn, gid, queries=list(q["rewrites"]), limit=10, max_chars=1000,
                effective_rules=rules, include_candidates=True, aliases=aliases_cfg,
            )
            if p_crd.get("items") or p_crd.get("candidates"):
                irr_fp_crd += 1

        conn.close()
        return {
            "suite_kind": "dev_regression_suite_not_unseen_blind_test",
            "note_rewrites": "Uses pre-authored simulated host AI query rewrites, NOT live GUI LLM calls.",
            "l0_catalog_chars": cat["budget"]["returned_chars"],
            "l0_catalog_counts": cat["counts"],
            "equal_budget_browse": browse_cmp,
            "query_comparison_positive": {
                "positive_queries": len(pos_q),
                "compact_2k_hit": f"{hits_cmp}/{len(pos_q)}",
                "cards_1k_hit": f"{hits_crd}/{len(pos_q)}",
                "l1_plus_l2_top3_hit": f"{hits_l2}/{len(pos_q)}",
                "avg_chars_compact_2k": round(chars_cmp_sum / max(1, len(pos_q)), 1),
                "avg_chars_cards_1k": round(chars_crd_sum / max(1, len(pos_q)), 1),
                "avg_chars_l1_plus_l2_top3": round(chars_l1l2_sum / max(1, len(pos_q)), 1),
                "negation_l2_preserved": f"{neg_ok_l2}/{neg_total}",
                "irrelevant_fp_cards": f"{irr_fp_crd}/{len(irr_q)}",
            },
        }


def _seed_scale_db(db_path: Path, n_items: int, gid: str) -> tuple[list[str], ScopeRules]:
    conn = open_store(db_path)
    topics = [f"域{i % 10}-主题{i % 25}" for i in range(25)]
    pages = [f"笔记{i:02d}" for i in range(20)]
    rules = ScopeRules.from_dict({"core_pages": pages})
    conn.executemany(
        "INSERT OR REPLACE INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(gid, p, "core", 1, 100, f"fp_{p}", f"pfp_{p}", "fresh", "complete", None, None) for p in pages],
    )
    items_rows = []
    src_rows = []
    sample_ids: list[str] = []
    words = ("排水", "发酵", "索引", "缓存", "背光", "预算", "复盘", "睡眠", "节奏", "边界")
    for i in range(n_items):
        kid = f"{i:08x}-0000-4000-8000-{i:012x}"
        tp = topics[i % len(topics)]
        pg = pages[i % len(pages)]
        w = words[i % len(words)]
        is_corr = (i % 500 == 0)
        is_cand = (not is_corr) and (i % 3 == 0)
        kind = "manual_correction" if is_corr else ("candidate" if is_cand else "experience")
        status = "candidate" if is_cand else "active"
        cond = json.dumps(["条件A"]) if (i % 5 == 0) else "[]"
        exc = json.dumps(["例外B"]) if (i % 7 == 0) else "[]"
        items_rows.append((
            kid, gid, tp, f"{w}规则记录{i}", f"在{tp}下关于{w}的判断说明第{i}条。",
            kind, status, cond, exc,
            "2026-01-01T00:00:00+00:00", "bench", "bench", "2026-01-01T00:00:00+00:00",
            1, "", "full", "[]",
        ))
        src_rows.append((kid, gid, pg, "", f"fp_{pg}", "primary"))
        if len(sample_ids) < 3 and i % 11 == 0 and not is_cand:
            sample_ids.append(kid)
    conn.executemany("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", items_rows)
    conn.executemany("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", src_rows)
    conn.commit()
    rebuild_fts_index(conn, commit=True)
    conn.close()
    return sample_ids, rules


def _bench_scale(n_items: int, hot_iters: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix=f"lindy-bench-p1c-{n_items}-") as td:
        root = Path(td)
        db = root / "state.db"
        gid = f"b{n_items}"
        sample_ids, rules = _seed_scale_db(db, n_items, gid)

        # Warm up then measure n=hot_iters for statistical P50/P95
        conn = open_store(db)
        _ = build_knowledge_catalog(conn, gid, max_chars=1200, effective_rules=rules)
        _ = recall_knowledge_cards_with_budget(conn, gid, query="排水", limit=20, max_chars=2000, effective_rules=rules, include_candidates=True)
        _ = recall_knowledge_compact_with_budget(conn, gid, query="排水", limit=20, max_chars=8000, effective_rules=rules, include_candidates=True)
        _ = recall_knowledge_compact_with_budget(conn, gid, target_ids=sample_ids, limit=3, max_chars=8000, effective_rules=rules)

        def _measure(fn) -> dict[str, object]:
            times: list[float] = []
            tracemalloc.start()
            for _ in range(hot_iters):
                t0 = time.perf_counter()
                fn()
                times.append((time.perf_counter() - t0) * 1000.0)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            return {
                "samples": hot_iters,
                "p50_ms": _pct(times, 0.50),
                "p95_ms": _pct(times, 0.95),
                "min_ms": round(min(times), 2),
                "max_ms": round(max(times), 2),
                "py_peak_mb": round(peak / (1024 * 1024), 2),
            }

        res = {
            "n_items": n_items,
            "db_mb": round(db.stat().st_size / (1024 * 1024), 2),
            "process_rss_mb": _rss_mb(),
            "l0_catalog": _measure(lambda: build_knowledge_catalog(conn, gid, max_chars=1200, effective_rules=rules)),
            "l1_cards_kw": _measure(lambda: recall_knowledge_cards_with_budget(conn, gid, query="排水", limit=20, max_chars=2000, effective_rules=rules, include_candidates=True)),
            "l2_batch_3ids": _measure(lambda: recall_knowledge_compact_with_budget(conn, gid, target_ids=sample_ids, limit=3, max_chars=8000, effective_rules=rules)),
            "legacy_compact_kw": _measure(lambda: recall_knowledge_compact_with_budget(conn, gid, query="排水", limit=20, max_chars=8000, effective_rules=rules, include_candidates=True)),
        }
        conn.close()
        return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scales", default="10000,100000")
    ap.add_argument("--hot-iters", type=int, default=30)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    eval_part = _eval_budget_comparison()
    scales = [int(x.strip()) for x in args.scales.split(",") if x.strip()]
    bench_parts = [_bench_scale(s, args.hot_iters) for s in scales]
    report = {
        "env": {
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "sqlite": __import__("sqlite3").sqlite_version,
        },
        "sampling_kind": "statistical_repeated" if args.hot_iters >= 20 else "quick_spot_check",
        "hot_iters": args.hot_iters,
        "layered_eval": eval_part,
        "scale_benchmarks": bench_parts,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
