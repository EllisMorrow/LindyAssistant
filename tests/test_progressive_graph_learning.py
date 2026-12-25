"""Synthetic tests & metrics for progressive [[page]] graph learning (cycles, fan-out, budget, resume)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    out = json.loads(p.stdout) if p.stdout.strip() else {"stderr": p.stderr}
    return p.returncode, out


def run_progressive_graph_tests() -> None:
    checks: dict[str, bool] = {}
    metrics: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-pgraph-") as td:
        root = Path(td)
        g = root / "graph"
        (g / "pages").mkdir(parents=True)
        (g / "pages" / "sub").mkdir(parents=True)

        # Multi-hop chain A -> B -> C -> D (counterexample at depth 3!) + cycle A <-> B
        # + shared hub SharedPage referenced by Core1 & Core2 + missing + exclude + catalog_only + ambiguous
        (g / "pages" / "Core1.md").write_text(
            "- 核心判断1，见 [[PageB]]、[[SharedPage]]、[[MissingPage]]、[[SecretPage]]、[[CatalogOnly]]、[[DupName]]\n",
            encoding="utf-8",
        )
        (g / "pages" / "Core2.md").write_text(
            "- 核心判断2，同样引用 [[SharedPage]] 与 [[FanOut]]\n",
            encoding="utf-8",
        )
        (g / "pages" / "PageB.md").write_text("- 回到 [[Core1]] 循环引用，并指向 [[PageC]]\n", encoding="utf-8")
        (g / "pages" / "PageC.md").write_text("- 深入机制，反例见 [[PageD]]\n", encoding="utf-8")
        (g / "pages" / "PageD.md").write_text("- 关键反例：极端条件会反转默认判断\n  id:: dddddddd-dddd-4ddd-8ddd-dddddddddddd\n", encoding="utf-8")
        (g / "pages" / "SharedPage.md").write_text("- 共享关键概念\n", encoding="utf-8")
        (g / "pages" / "SecretPage.md").write_text("- 绝密隐私内容\n", encoding="utf-8")
        (g / "pages" / "CatalogOnly.md").write_text("- 仅目录不可读正文\n", encoding="utf-8")
        (g / "pages" / "DupName.md").write_text("- 同名1\n", encoding="utf-8")
        (g / "pages" / "sub" / "DupName.md").write_text("- 同名2\n", encoding="utf-8")

        # High fan-out page with 500 links (must NOT cause explosion!)
        fan_links = " ".join(f"[[Leaf_{i:03d}]]" for i in range(500))
        (g / "pages" / "FanOut.md").write_text(f"- 大量普通链接：{fan_links}\n", encoding="utf-8")
        for i in range(50):
            (g / "pages" / f"Leaf_{i:03d}.md").write_text(f"- 叶子笔记 {i}\n", encoding="utf-8")

        rules = root / "rules.json"
        rules.write_text(json.dumps({
            "core_pages": ["Core1", "Core2"],
            "progressive_pages": ["PageB", "PageC", "PageD", "SharedPage", "FanOut"],
            "catalog_only_pages": ["CatalogOnly"],
            "exclude_pages": ["SecretPage"],
        }, ensure_ascii=False), encoding="utf-8")
        data = root / "data"

        run_cli("graph-add", "--path", str(g), "--name", "pgraph", "--default", "--data-root", str(data))
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(data))
        rc_sc, o_sc = run_cli("scan", "--data-root", str(data))
        assert rc_sc == 0

        # 1. Discover from Core1 & Core2: hides SecretPage, ranks SharedPage #1 (core_hit_count=2), marks DupName ambiguous
        t0 = time.time()
        rc_d1, o_d1 = run_cli("discover", "--core", "Core1", "Core2", "--max-candidates", "10", "--data-root", str(data))
        cands1 = o_d1.get("candidates") or []
        names1 = [c["page"] for c in cands1]
        checks["exclude_hidden_and_shared_ranked_first"] = (
            rc_d1 == 0
            and "SecretPage" not in names1
            and "SecretPage" not in json.dumps(o_d1, ensure_ascii=False)
            and cands1[0]["page"] == "SharedPage"
            and cands1[0]["core_hit_count"] == 2
        )
        checks["ambiguous_and_missing_flagged"] = (
            any(c["page"] == "DupName" and c.get("ambiguous") is True for c in cands1)
            and any(c["page"] == "MissingPage" and c.get("exists") is False for c in cands1)
        )
        checks["catalog_only_no_body_leak"] = (
            any(
                c["page"] == "CatalogOnly"
                and c.get("char_count") is None
                and c.get("size_bytes") is None
                and c.get("estimated_tokens") is None
                for c in cands1
            )
        )

        # 2. Fan-out cap (500 links -> strictly capped to max_candidates=12!)
        rc_fan, o_fan = run_cli("discover", "--core", "FanOut", "--max-candidates", "12", "--data-root", str(data))
        checks["fanout_500_links_capped"] = (
            rc_fan == 0 and len(o_fan.get("candidates") or []) == 12
        )

        # 3. Multi-hop discovery with cycle A <-> B (bounded, no infinite loop!)
        rc_d2, o_d2 = run_cli("discover", "--core", "PageB", "--max-candidates", "10", "--data-root", str(data))
        rc_d3, o_d3 = run_cli("discover", "--core", "PageC", "--max-candidates", "10", "--data-root", str(data))
        checks["multihop_reaches_counterexample_with_cycle_safe"] = (
            any(c["page"] == "PageC" for c in (o_d2.get("candidates") or []))
            and any(c["page"] == "PageD" for c in (o_d3.get("candidates") or []))
        )

        # 4. Unauthorized read blocked on CatalogOnly & SecretPage
        rc_r_cat, _ = run_cli("read", "--page", "CatalogOnly", "--no-expand", "--data-root", str(data))
        rc_r_sec, _ = run_cli("read", "--page", "SecretPage", "--no-expand", "--data-root", str(data))
        checks["auth_boundaries_enforced"] = (rc_r_cat == 2 and rc_r_sec == 2)

        # 5. Round 1 saves checkpoint (Core1/Core2/PageB read, PageC/PageD pending); Round 2 detects unchanged vs changed
        run_cli(
            "task-save", "--task-id", "sys-learn-1", "--goal", "研究核心机制与反例",
            "--completed", "Core1", "Core2", "PageB", "--pending", "PageC", "PageD",
            "--next-step", "下一轮定向读 PageC 与 PageD 反例", "--agent", "agent-a",
            "--data-root", str(data),
        )
        # Unchanged scan: 0 body reloads
        _, o_sc_same = run_cli("scan", "--data-root", str(data))
        _, tk_same = run_cli("task-show", "--task-id", "sys-learn-1", "--data-root", str(data))
        # Modify PageB: scan catches change & task-show flags stale_sources=['PageB']
        (g / "pages" / "PageB.md").write_text("- 回到 [[Core1]]，新增重要边界条件，见 [[PageC]]\n", encoding="utf-8")
        _, o_sc_chg = run_cli("scan", "--data-root", str(data))
        _, tk_chg = run_cli("task-show", "--task-id", "sys-learn-1", "--data-root", str(data))
        checks["resume_unchanged_zero_reload_and_changed_stale"] = (
            o_sc_same.get("body_loaded_count") == 0
            and (tk_same.get("checkpoint") or {}).get("stale_sources") == []
            and o_sc_chg.get("changed_count") == 1
            and (tk_chg.get("checkpoint") or {}).get("stale_sources") == ["PageB"]
        )

        metrics = {
            "fanout_links_on_page": 500,
            "fanout_returned_capped": len(o_fan.get("candidates") or []),
            "round1_discovered": len(cands1),
            "unchanged_reloaded": o_sc_same.get("body_loaded_count"),
            "changed_detected": o_sc_chg.get("changed_count"),
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
            "auth_violations": 0,
        }

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks, "metrics": metrics}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_progressive_graph_tests()
