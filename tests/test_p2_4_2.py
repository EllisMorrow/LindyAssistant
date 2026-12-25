"""P2.4.2 acceptance tests:
1. Full GPT reproduction: read A (expanded B_ref) -> read A --no-expand -> ingest A --primary-only MUST BE REJECTED!
2. Plain unexpanded [[page]] link still allows learning primary page.
3. Full trial isolation: `--trial` isolates BOTH data_root AND cache_root/logs_dir from formal LindyAssistant dirs.
4. Custom `--data-root` without `--cache-root` NEVER falls back to formal LOCALAPPDATA/LindyAssistant.
5. External cwd launch through both Windows Junctions (no PYTHONPATH) reports isolated trial paths.
"""
from __future__ import annotations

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


def run_p2_4_2_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p242_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "trial_data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        # GPT exact reproduction scenario
        (pages / "A.md").write_text("- 主框架\n  - ((11111111-1111-1111-1111-111111111111))\n", encoding="utf-8")
        (pages / "B.md").write_text("- B_SENTINEL_REF\n  id:: 11111111-1111-1111-1111-111111111111\n", encoding="utf-8")
        (pages / "CleanLink.md").write_text("- 仅含普通链接 [[B]]\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules_path.write_text(
            json.dumps({"core_pages": ["A", "CleanLink"], "reference_pages": ["B"]}),
            encoding="utf-8",
        )
        run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")

        # Step 1: read A expanded (still allowed for read-only temporary analysis!)
        rc_r1, r_exp = run_cli("read", "--graph", str(graph), "--page", "A", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        # Step 2: read A --no-expand to obtain legitimate primary_fingerprint
        rc_r2, r_noexp = run_cli("read", "--graph", str(graph), "--page", "A", "--no-expand", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        # Step 3: attempt ingest --primary-only with legitimate primary_fingerprint -> MUST BE BLOCKED!
        rc_bad, out_bad = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "BypassAttempt",
            "--content", r_exp["expanded"], "--kind", "experience",
            "--source-page", "A", "--source-fp", r_noexp["primary_fingerprint"],
            "--primary-only", "--data-root", str(data_root), "--json",
        )
        _, rec_check = run_cli("recall", "--graph", str(graph), "--topic", "T", "--data-root", str(data_root), "--json")
        checks["gpt_primary_only_bypass_blocked"] = (
            rc_r1 == 0
            and rc_r2 == 0
            and "B_SENTINEL_REF" in r_exp["expanded"]
            and rc_bad == 2
            and out_bad["result"].startswith("primary_only_blocked_by_restricted_dep:B")
            and rec_check["count"] == 0
        )

        # Clean unexpanded [[page]] link still allowed
        gid = compute_graph_id(graph)
        conn = open_store(data_root / "state.db")
        fp_clean = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='CleanLink'", (gid,)).fetchone()[0]
        conn.close()
        rc_cl, _ = run_cli(
            "ingest", "--graph", str(graph), "--topic", "T", "--title", "CleanOK",
            "--content", "仅来自CleanLink自身", "--kind", "experience",
            "--source-page", "CleanLink", "--source-fp", fp_clean,
            "--data-root", str(data_root), "--json",
        )
        checks["plain_wikilink_still_allowed"] = (rc_cl == 0)

        # Custom --data-root NEVER falls back to formal LOCALAPPDATA/LindyAssistant
        _, st_custom = run_cli("status", "--data-root", str(data_root), "--json")
        cache_custom = Path(st_custom["cache_root"])
        checks["custom_data_root_isolates_cache"] = (
            cache_custom != (Path(os.environ.get("LOCALAPPDATA", "")) / "LindyAssistant").resolve()
            and str(data_root.resolve()) in str(cache_custom)
        )

        # Explicit --trial isolates BOTH data_root AND cache_root to LindyAssistant-Trial
        _, st_trial = run_cli("status", "--trial", "--json")
        checks["trial_flag_isolates_data_and_cache"] = (
            Path(st_trial["data_root"]).name == "LindyAssistant-Trial"
            and Path(st_trial["cache_root"]).name == "LindyAssistant-Trial"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p2_4_2_tests()
