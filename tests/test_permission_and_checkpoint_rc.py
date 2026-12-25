"""Stage 1 regression tests: permission ceiling merge_rules matrix & checkpoint privacy consistency (v0.3.33)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.checkpoints import list_checkpoints, save_checkpoint, show_checkpoint  # noqa: E402
from lindy_assistant.knowledge import KnowledgeItem, ingest_l2_item, retract_knowledge_item  # noqa: E402
from lindy_assistant.paths import resolve_paths  # noqa: E402
from lindy_assistant.scope import ScopeRules, classify_page, merge_rules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def run_tests() -> None:
    checks: dict[str, bool] = {}

    # 1. merge_rules permission ceiling matrix (persisted base ALWAYS caps caller extra!)
    p_removed = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P2"], "exclude_pages": ["Sec"]}),
        ScopeRules.from_dict({"core_pages": ["P1", "P2"]}),
    )
    p_downgraded_ref = merge_rules(
        ScopeRules.from_dict({"reference_pages": ["P1"], "core_pages": ["P2"]}),
        ScopeRules.from_dict({"core_pages": ["P1", "P2"]}),
    )
    p_downgraded_cat = merge_rules(
        ScopeRules.from_dict({"catalog_only_pages": ["P1"], "core_pages": ["P2"]}),
        ScopeRules.from_dict({"core_pages": ["P1", "P2"]}),
    )
    p_prog_cap = merge_rules(
        ScopeRules.from_dict({"progressive_pages": ["P1"]}),
        ScopeRules.from_dict({"core_pages": ["P1"]}),
    )
    p_sparse_excl = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P1", "P2"]}),
        ScopeRules.from_dict({"exclude_pages": ["P2"]}),
    )
    p_explicit_empty = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P1", "P2"]}),
        ScopeRules.from_dict({"core_pages": []}),
    )
    checks["merge_rules_ceiling_matrix"] = (
        classify_page("P1", p_removed) == "catalog_only"
        and classify_page("P2", p_removed) == "core"
        and classify_page("P1", p_downgraded_ref) == "reference"
        and classify_page("P1", p_downgraded_cat) == "catalog_only"
        and classify_page("P1", p_prog_cap) == "progressive"
        and classify_page("P1", p_sparse_excl) == "core"
        and classify_page("P2", p_sparse_excl) == "exclude"
        and classify_page("P1", p_explicit_empty) == "catalog_only"
        and classify_page("P2", p_explicit_empty) == "catalog_only"
    )

    with tempfile.TemporaryDirectory(prefix="lindy-rc-perm-") as td:
        r = Path(td)
        data = r / "data"; data.mkdir()
        kdir = data / "knowledge"; kdir.mkdir()
        rdir = data / "rules"; rdir.mkdir()
        gid = "rcperm1"
        base_r = {"core_pages": ["P1", "P2"], "exclude_pages": ["Sec"]}
        (rdir / f"{gid}.json").write_text(json.dumps(base_r), encoding="utf-8")

        conn = open_store(data / "state.db")
        for pn in ("P1", "P2"):
            conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, pn, "core", 1, 10, f"fp_{pn}", f"pfp_{pn}", "fresh", "complete", None, None))
        conn.execute("INSERT INTO meta VALUES (?, ?)", (f"rules_persisted:{gid}", "abc123"))
        conn.commit()
        _, k1 = ingest_l2_item(conn, kdir, KnowledgeItem(topic="T", title="安全条目", content="P1内容", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp_P1"), effective_rules=ScopeRules.from_dict(base_r))
        _, k2 = ingest_l2_item(conn, kdir, KnowledgeItem(topic="T", title="即将撤权条目", content="P2秘密", kind="experience", source_graph_id=gid, source_page="P2", source_fingerprint="fp_P2"), effective_rules=ScopeRules.from_dict(base_r))
        _, k_wd = ingest_l2_item(conn, kdir, KnowledgeItem(topic="T", title="撤回条目", content="已撤回", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp_P1"), effective_rules=ScopeRules.from_dict(base_r))
        retract_knowledge_item(conn, kdir, gid, k_wd, 1, reason="done", effective_rules=ScopeRules.from_dict(base_r))

        paths = resolve_paths(str(data), trial=False)
        save_checkpoint(
            paths, "cp-mix", graph_id=gid,
            goal="混合研究包含P2内部代号SECRET_GOAL",
            topic="MIXED_TOPIC",
            completed_pages=["P1", "P2"],
            pending_pages=[],
            knowledge_ids=[k1, k2, k_wd],
            open_questions=["P2里的敏感问题SECRET_Q"],
            constraints=["P2里的限制SECRET_C"],
            next_step="继续分析SECRET_NEXT",
            completed_fingerprints={"P1": "fp_P1", "P2": "fp_P2"},
        )

        # Revoke P2 dynamically WITHOUT scan; pass old looser effective_rules to verify persisted ceiling wins!
        (rdir / f"{gid}.json").write_text(json.dumps({"core_pages": ["P1"], "exclude_pages": ["Sec", "P2"]}), encoding="utf-8")
        shown = show_checkpoint(paths, "cp-mix", conn=conn, effective_rules=ScopeRules.from_dict(base_r))
        listed = list_checkpoints(paths, graph_id=gid, conn=conn, effective_rules=ScopeRules.from_dict(base_r))
        raw_shown = json.dumps(shown, ensure_ascii=False)
        raw_listed = json.dumps(listed, ensure_ascii=False)
        raw_disk = (data / "checkpoints" / "cp-mix.json").read_text(encoding="utf-8")

        checks["checkpoint_show_and_list_hide_revoked_and_free_text"] = (
            shown is not None
            and shown.get("knowledge_ids") == [k1]
            and shown.get("completed_pages") == ["P1"]
            and shown.get("restricted_free_text") is True
            and shown.get("goal") == "[restricted_free_text]"
            and shown.get("open_questions") == []
            and shown.get("constraints") == []
            and "SECRET_" not in raw_shown
            and len(listed) == 1
            and listed[0].get("restricted_free_text") is True
            and "SECRET_" not in raw_listed
            # Raw file on disk stays untouched!
            and "SECRET_GOAL" in raw_disk
        )

        # Corrupt & unexpectedly missing rules fail closed on BOTH show and list
        (rdir / f"{gid}.json").write_text("{", encoding="utf-8")
        sh_bad = show_checkpoint(paths, "cp-mix", conn=conn)
        ls_bad = list_checkpoints(paths, graph_id=gid, conn=conn)
        (rdir / f"{gid}.json").unlink()
        sh_miss = show_checkpoint(paths, "cp-mix", conn=conn)
        ls_miss = list_checkpoints(paths, graph_id=gid, conn=conn)
        conn.close()

        checks["checkpoint_corrupt_and_missing_rules_fail_closed"] = (
            sh_bad is not None and sh_bad.get("rules_status") == "rules_unreadable" and sh_bad.get("knowledge_ids") == [] and "SECRET_" not in json.dumps(sh_bad, ensure_ascii=False)
            and ls_bad[0].get("rules_status") == "rules_unreadable" and "SECRET_" not in json.dumps(ls_bad, ensure_ascii=False)
            and sh_miss is not None and sh_miss.get("rules_status") == "rules_missing_unexpectedly" and sh_miss.get("knowledge_ids") == [] and "SECRET_" not in json.dumps(sh_miss, ensure_ascii=False)
            and ls_miss[0].get("rules_status") == "rules_missing_unexpectedly" and "SECRET_" not in json.dumps(ls_miss, ensure_ascii=False)
        )

        # Old Agent passing stale core_pages via CLI --rules CANNOT escalate removed page!
        gdir = r / "graph"; (gdir / "pages").mkdir(parents=True)
        (gdir / "pages" / "P1.md").write_text("- P1\n", encoding="utf-8")
        (gdir / "pages" / "P2.md").write_text("- P2\n", encoding="utf-8")
        (data / "graphs.json").write_text(json.dumps({"default_graph_id": gid, "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(gdir), "binding_verified": True, "page_count": 2}]}), encoding="utf-8")
        (rdir / f"{gid}.json").write_text(json.dumps({"core_pages": ["P1"]}), encoding="utf-8")
        old_cli_r = r / "old_rules.json"
        old_cli_r.write_text(json.dumps({"core_pages": ["P1", "P2"]}), encoding="utf-8")
        p_esc = subprocess.run([sys.executable, str(LAUNCHER), "read", "--page", "P2", "--rules", str(old_cli_r), "--data-root", str(data), "--json"], capture_output=True, text=True, encoding="utf-8")
        p_esc_rc = subprocess.run([sys.executable, str(LAUNCHER), "recall", "--compact", "--query", "P2秘密", "--rules", str(old_cli_r), "--data-root", str(data), "--json"], capture_output=True, text=True, encoding="utf-8")
        checks["cli_old_rules_cannot_escalate_removed_core"] = (
            p_esc.returncode == 2 and json.loads(p_esc.stdout).get("error") == "body_access_denied"
            and len(json.loads(p_esc_rc.stdout).get("items", [])) == 0
        )

    print(json.dumps({"result": "PASS" if all(checks.values()) else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
