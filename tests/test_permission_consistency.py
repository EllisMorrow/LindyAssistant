"""Phase 1 regression tests: unified permission loading, corrupt rules fail-closed,
no bypass via looser --rules, missing-after-configured detection, diagnostics & recovery (v0.3.29)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.checkpoints import save_checkpoint, show_checkpoint  # noqa: E402
from lindy_assistant.cues import set_knowledge_cues  # noqa: E402
from lindy_assistant.knowledge import KnowledgeItem, ingest_l2_item, render_l2_markdown  # noqa: E402
from lindy_assistant.paths import resolve_paths  # noqa: E402
from lindy_assistant.scope import RulesUnavailableError, ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout)


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-perm-") as td:
        r = Path(td)
        data = r / "data"
        data.mkdir()
        kdir = data / "knowledge"
        kdir.mkdir()
        rules_dir = data / "rules"
        rules_dir.mkdir()
        gdir = r / "graph"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "pages" / "Garden.md").write_text("- 盆栽根系缺氧\n", encoding="utf-8")

        gid = "permg1"
        (data / "graphs.json").write_text(json.dumps({
            "default_graph_id": gid,
            "graphs": [{
                "graph_id": gid, "name": "GardenGraph", "aliases": [],
                "path": str(gdir), "binding_verified": True, "page_count": 1,
            }],
        }), encoding="utf-8")

        valid_rules = {"core_pages": ["Garden"]}
        rules_file = rules_dir / f"{gid}.json"
        rules_file.write_text(json.dumps(valid_rules), encoding="utf-8")
        loose_file = r / "loose_rules.json"
        loose_file.write_text(json.dumps(valid_rules), encoding="utf-8")

        # Initial scan records non-empty rules_hash:<gid> and indexes Garden
        rc_sc, _ = _cli("scan", "--data-root", str(data))
        assert rc_sc == 0

        conn = open_store(data / "state.db")
        ok_in, kid = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="T", title="盆栽根系缺氧", content="盆底积水烂根",
                kind="experience", source_graph_id=gid, source_page="Garden",
                source_fingerprint=str(conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Garden'", (gid,)).fetchone()[0]),
            ),
            effective_rules=ScopeRules.from_dict(valid_rules),
        )
        assert ok_in
        ok_c, _ = set_knowledge_cues(conn, gid, kid, aliases=["Root hypoxia"], knowledge_dir=kdir)
        assert ok_c
        conn.close()

        # Save a checkpoint containing Garden
        paths = resolve_paths(str(data), trial=False)
        save_checkpoint(paths, "ckpt-perm", graph_id=gid, goal="perm test", completed_pages=["Garden"], pending_pages=[], next_step="test")

        # 1. Exact GPT repro: corrupt rules JSON to "{"
        rules_file.write_text("{", encoding="utf-8")
        rc_r1, j_r1 = _cli("recall", "--query", "盆栽根系缺氧", "--data-root", str(data))
        rc_r2, j_r2 = _cli("recall", "--compact", "--query", "Root hypoxia", "--data-root", str(data))
        rc_cl, j_cl = _cli("cue-list", "--id", kid, "--data-root", str(data))
        rc_cs, j_cs = _cli("cue-set", "--id", kid, "--expected-cue-rev", "1", "--alias", "X", "--data-root", str(data))
        rc_rd, j_rd = _cli("read", "--page", "Garden", "--data-root", str(data))
        rc_rb, j_rb = _cli("read-batch", "--pages", "Garden", "--data-root", str(data))
        rc_ds, j_ds = _cli("discover", "--core", "Garden", "--data-root", str(data))
        rc_sn, j_sn = _cli("scan", "--data-root", str(data))
        rc_in, j_in = _cli("ingest", "--topic", "T", "--title", "新", "--content", "新", "--kind", "candidate", "--dialogue-source", "--data-root", str(data))
        rc_cr, j_cr = _cli("correct", "--topic", "T", "--title", "纠", "--content", "纠", "--dialogue-source", "--data-root", str(data))
        rc_rt, j_rt = _cli("retract", "--id", kid, "--expected-rev", "1", "--reason", "r", "--data-root", str(data))
        rc_im, j_im = _cli("image-hash", "--page", "Garden", "--path", "x.png", "--data-root", str(data))
        checks["corrupt_json_blocks_all_protected_entries"] = all(
            rc == 2 and j.get("error") == "rules_unreadable" and not j.get("items") and not j.get("cues")
            for rc, j in (
                (rc_r1, j_r1), (rc_r2, j_r2), (rc_cl, j_cl), (rc_cs, j_cs),
                (rc_rd, j_rd), (rc_rb, j_rb), (rc_ds, j_ds), (rc_sn, j_sn),
                (rc_in, j_in), (rc_cr, j_cr), (rc_rt, j_rt), (rc_im, j_im),
            )
        )

        # 2. Looser temporary --rules MUST NOT bypass corrupt persisted rules
        rc_bl, j_bl = _cli("recall", "--query", "盆栽根系缺氧", "--rules", str(loose_file), "--data-root", str(data))
        rc_bl2, j_bl2 = _cli("read", "--page", "Garden", "--rules", str(loose_file), "--data-root", str(data))
        rc_bl3, j_bl3 = _cli("cue-list", "--id", kid, "--rules", str(loose_file), "--data-root", str(data))
        checks["looser_cli_rules_cannot_bypass_corrupt_persisted"] = all(
            rc == 2 and j.get("error") == "rules_unreadable"
            for rc, j in ((rc_bl, j_bl), (rc_bl2, j_bl2), (rc_bl3, j_bl3))
        )

        # 3. Invalid rule structure (string instead of list, non-string element, array root)
        struct_bad = True
        for payload in ('{"core_pages": "Garden"}', '{"exclude_pages": [123]}', '["Garden"]'):
            rules_file.write_text(payload, encoding="utf-8")
            rc_s, j_s = _cli("recall", "--query", "盆栽根系缺氧", "--data-root", str(data))
            if not (rc_s == 2 and j_s.get("error") == "rules_unreadable"):
                struct_bad = False
        checks["invalid_rules_structure_rejected"] = struct_bad

        # 4. Checkpoint redacts everything & render_l2_markdown raises on corrupt rules
        rules_file.write_text("{", encoding="utf-8")
        ck = show_checkpoint(paths, "ckpt-perm")
        md_raised = False
        conn_m = open_store(data / "state.db")
        try:
            render_l2_markdown(conn_m, kdir, gid, "T")
        except RulesUnavailableError:
            md_raised = True
        finally:
            conn_m.close()
        checks["checkpoint_and_render_fail_closed_on_corrupt_rules"] = (
            ck is not None
            and ck.get("rules_status") == "rules_unreadable"
            and ck.get("completed_pages") == []
            and ck.get("completed_fingerprints") == {}
            and md_raised
        )

        # 5. Diagnostics work honestly & rules-set repairs cleanly
        rc_rs, j_rs = _cli("rules-show", "--data-root", str(data))
        rc_dc, j_dc = _cli("doctor", "--data-root", str(data))
        rc_fix, j_fix = _cli("rules-set", "--rules", str(loose_file), "--data-root", str(data))
        rc_ok_rc, j_ok_rc = _cli("recall", "--compact", "--query", "Root hypoxia", "--data-root", str(data))
        rc_ok_dc, j_ok_dc = _cli("doctor", "--data-root", str(data))
        checks["diagnostics_and_repair_recovery"] = (
            rc_rs == 2 and j_rs.get("rules_status") == "rules_unreadable" and j_rs.get("configured") is True
            and rc_dc == 0 and j_dc.get("ok") is False and j_dc.get("default_graph_rules_status") == "rules_unreadable"
            and rc_fix == 0 and j_fix.get("ok") is True
            and rc_ok_rc == 0 and len(j_ok_rc.get("items", [])) == 1
            and rc_ok_dc == 0 and j_ok_dc.get("ok") is True and j_ok_dc.get("default_graph_rules_status") == "ok"
        )

        # 6. Deleting rules file AFTER non-empty rules_hash was recorded -> rules_missing_unexpectedly
        rules_file.unlink()
        rc_mr, j_mr = _cli("recall", "--query", "盆栽根系缺氧", "--data-root", str(data))
        rc_mcl, j_mcl = _cli("cue-list", "--id", kid, "--data-root", str(data))
        rc_mrs, j_mrs = _cli("rules-show", "--data-root", str(data))
        rc_mdc, j_mdc = _cli("doctor", "--data-root", str(data))
        # Restore rules via rules-set -> works again
        rc_rest, _ = _cli("rules-set", "--rules", str(loose_file), "--data-root", str(data))
        rc_after, j_after = _cli("recall", "--query", "盆栽根系缺氧", "--data-root", str(data))
        checks["unexpected_missing_rules_detected_and_recoverable"] = (
            rc_mr == 2 and j_mr.get("error") == "rules_missing_unexpectedly"
            and rc_mcl == 2 and j_mcl.get("error") == "rules_missing_unexpectedly"
            and rc_mrs == 2 and j_mrs.get("rules_status") == "rules_missing_unexpectedly"
            and rc_mdc == 0 and j_mdc.get("default_graph_rules_status") == "rules_missing_unexpectedly"
            and rc_rest == 0 and rc_after == 0 and len(j_after.get("items", [])) == 1
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
