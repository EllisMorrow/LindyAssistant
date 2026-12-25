"""Regression tests for Phase 2 cognitive-inheritance refinements (v0.3.35, synthetic only).

Covers:
1. L1 index cards (`recall --cards`) expose revision `r` so same-count in-place revisions are visible.
2. Stage-C loose natural-sentence fallback filters grammatical CJK stop bigrams so unrelated long
   questions do not collide with conversational `phenomenon_cue` entries while domain terms still hit.
3. Substantive parent revision marks cues `stale` (safety invariant preserved).
4. Normalized checkpoint placement (`open_questions` vs `pending_pages`) preserves free text without
   weakening unauthorized-page protection.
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

from lindy_assistant.checkpoints import save_checkpoint, show_checkpoint
from lindy_assistant.paths import resolve_paths
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.search_index import build_fts_match_expressions
from lindy_assistant.store import open_store

RUN_LINDY = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _cli(data_root: Path, *args: str) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["APPDATA"] = str(data_root.parent / "_app")
    env["LOCALAPPDATA"] = str(data_root.parent / "_app")
    r = subprocess.run(
        [sys.executable, str(RUN_LINDY), *args, "--data-root", str(data_root), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    payload = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout + r.stderr}
    return r.returncode, payload


def test_stage_c_filters_filler_bigrams() -> None:
    _, _, loose = build_fts_match_expressions(["我最近经常容易觉得哪几个选项还是太贵了应该怎么挑选"])
    for filler in ('"哪几"', '"容易"', '"还是"', '"应该"', '"觉得"', '"怎么"'):
        assert filler not in loose, f"Filler bigram should be filtered from Stage C: {filler} in {loose}"
    # Real domain-bearing bigram remains intact
    assert '"选项"' in loose or '"挑选"' in loose, f"Expected domain bigram in {loose}"


def test_cards_revision_cue_stale_and_irrel_cue_guard() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        notes = root / "notes"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "SoilGuide.md").write_text(
            "- Drainage beats extra watering when leaves turn yellow.\n", encoding="utf-8"
        )
        data = root / "data"
        data.mkdir()
        rules_path = root / "rules.json"
        rules_path.write_text(
            json.dumps({"core_pages": ["SoilGuide"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}),
            encoding="utf-8",
        )

        rc, _ = _cli(data, "graph-add", "--name", "Garden", "--path", str(notes), "--default")
        assert rc == 0
        rc, _ = _cli(data, "rules-set", "--rules", str(rules_path))
        assert rc == 0
        rc, _ = _cli(data, "scan")
        assert rc == 0

        conn = open_store(data / "state.db")
        fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE page = 'SoilGuide'").fetchone()[0]
        conn.close()

        rc, ing = _cli(
            data,
            "ingest",
            "--source-page", "SoilGuide",
            "--source-fp", fp,
            "--topic", "园艺",
            "--title", "排水不良导致黄叶",
            "--content", "叶片发黄先查盆底积水，不要盲目加肥浇水。",
            "--kind", "candidate",
            "--conditions", "盆土长期潮湿",
            "--exceptions", "土壤干透且暴晒除外",
            "--unverified-notes", "layer:judgment",
            "--phenomenon-cues", "植物叶片发黄应该怎么处理哪几种容易烂根还是缺水",
        )
        assert rc == 0, ing
        kid = ing["result"]

        # Unrelated long sentence sharing only grammatical filler bigrams ("哪几", "容易", "还是", "怎么")
        rc, irrel = _cli(
            data, "recall", "--cards", "--include-candidates", "--limit", "5", "--max-chars", "2000",
            "--query", "家里无线路由器信号不稳定应该买哪几种容易穿墙的型号还是换光纤怎么选",
        )
        assert rc == 0, irrel
        assert len(irrel.get("candidates", [])) == 0, f"Unexpected false positive on unrelated query: {irrel}"

        # Real domain query still hits
        rc, hit = _cli(
            data, "recall", "--cards", "--include-candidates", "--limit", "5", "--max-chars", "2000",
            "--query", "盆栽叶片发黄积水",
        )
        assert rc == 0, hit
        cards = hit.get("candidates", [])
        assert len(cards) == 1 and cards[0]["r"] == 1, f"Expected rev=1 in card: {cards}"

        # Same-count in-place substantive revision bumps `r` to 2 and marks cue stale
        rc, rev = _cli(
            data,
            "ingest",
            "--source-page", "SoilGuide",
            "--source-fp", fp,
            "--topic", "园艺",
            "--title", "排水不良导致黄叶",
            "--content", "叶片发黄先查盆底积水，不要盲目加肥浇水。",
            "--kind", "candidate",
            "--revise-id", kid,
            "--expected-rev", "1",
            "--conditions", "盆土长期潮湿",
            "--exceptions", "土壤干透且暴晒除外", "刚换盆服盆期除外",
            "--unverified-notes", "layer:judgment",
        )
        assert rc == 0, rev

        rc, hit2 = _cli(data, "recall", "--cards", "--include-candidates", "--limit", "5", "--max-chars", "2000")
        assert rc == 0, hit2
        cards2 = hit2.get("candidates", [])
        assert len(cards2) == 1 and cards2[0]["r"] == 2, f"Expected same-count revision r=2 in card: {cards2}"

        rc, cl_active = _cli(data, "cue-list", "--id", kid)
        rc2, cl_all = _cli(data, "cue-list", "--id", kid, "--include-stale")
        assert rc == 0 and cl_active["count"] == 0, f"Cue should be stale after substantive revision: {cl_active}"
        assert rc2 == 0 and cl_all["count"] == 1, f"Stale cue should remain auditable: {cl_all}"


def test_checkpoint_open_questions_vs_unauthorized_pending_page() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        data = root / "data"
        paths = resolve_paths(data_root_override=data)
        paths.data_root.mkdir(parents=True)
        gid = "abc123def456"
        rules = ScopeRules(core_pages=["AuthorizedPage"])
        save_persisted_rules(paths.data_root, gid, rules)
        conn = open_store(paths.state_db)
        try:
            # Normalized checkpoint: real authorized page in completed_pages, notes in open_questions
            ok, _ = save_checkpoint(
                paths,
                "norm-cp",
                graph_id=gid,
                goal="Normal readable goal",
                completed_pages=["AuthorizedPage"],
                open_questions=["Check image detail", "Consider requesting NextPage"],
                next_step="Continue review",
            )
            assert ok
            shown = show_checkpoint(paths, "norm-cp", conn=conn)
            assert shown is not None
            assert not shown.get("restricted_free_text")
            assert shown["goal"] == "Normal readable goal"
            assert len(shown["open_questions"]) == 2

            # Putting an unauthorized / non-page string in pending_pages keeps fail-closed protection
            ok2, _ = save_checkpoint(
                paths,
                "locked-cp",
                graph_id=gid,
                goal="Should stay hidden",
                completed_pages=["AuthorizedPage"],
                pending_pages=["UnlistedOrNoteText"],
                next_step="Hidden next",
            )
            assert ok2
            shown2 = show_checkpoint(paths, "locked-cp", conn=conn)
            assert shown2 is not None
            assert shown2.get("restricted_free_text") is True
            assert shown2["goal"] == "[restricted_free_text]"
        finally:
            conn.close()


if __name__ == "__main__":
    test_stage_c_filters_filler_bigrams()
    test_cards_revision_cue_stale_and_irrel_cue_guard()
    test_checkpoint_open_questions_vs_unauthorized_pending_page()
    print("PASS: test_phase2_cognitive_inheritance (3/3)")
