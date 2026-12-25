"""P3.3.4 regression tests: topic-change Markdown cleanup & isolated supersede guard (zero private data)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"

sys.path.insert(0, str(REPO_ROOT))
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


def _write_json(path: Path, obj: object) -> str:
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _topic_md(data_root: Path, graph_id: str, topic: str) -> str:
    h = hashlib.sha256(topic.encode("utf-8")).hexdigest()[:8]
    p = data_root / "knowledge" / f"L2-{graph_id}-{h}.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _status(data_root: Path, kid: str) -> str:
    conn = open_store(data_root / "state.db")
    try:
        row = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id = ?", (kid,)).fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_3_4_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph = root / "graph"
        (graph / "pages").mkdir(parents=True)

        (graph / "pages" / "CorrP.md").write_text("- 纠正源正文\n", encoding="utf-8")
        (graph / "pages" / "IngP.md").write_text("- 普通源正文\n", encoding="utf-8")
        (graph / "pages" / "IsoP.md").write_text("- 待隔离源正文\n", encoding="utf-8")
        (graph / "pages" / "ActiveP.md").write_text("- 正常替代源正文\n", encoding="utf-8")

        rf_all = _write_json(root / "rules_all.json", {
            "core_pages": ["CorrP", "IngP", "IsoP", "ActiveP"],
        })
        run_cli("graph-add", "--path", str(graph), "--name", "G", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", rf_all, "--data-root", str(data_root), "--json")
        _, sc = run_cli("scan", "--data-root", str(data_root), "--json")
        gid = str(sc["graph_id"])

        def _fp(pg: str) -> str:
            _, rd = run_cli("read", "--page", pg, "--data-root", str(data_root), "--json")
            return str(rd["fingerprint"])

        fp_ing = _fp("IngP")
        fp_iso = _fp("IsoP")
        fp_act = _fp("ActiveP")

        # 1. Manual correction topic change clears old empty topic MD (before & after revocation!)
        rc_c1, out_c1 = run_cli(
            "correct", "--topic", "OldCorrTopic", "--title", "CorrMove",
            "--content", "CORR_SECRET_BODY_ALPHA", "--source-page", "CorrP",
            "--data-root", str(data_root), "--json",
        )
        assert rc_c1 == 0
        cid = str(out_c1["knowledge_id"])
        assert "CORR_SECRET_BODY_ALPHA" in _topic_md(data_root, gid, "OldCorrTopic")

        rc_c2, _ = run_cli(
            "correct", "--topic", "NewCorrTopic", "--title", "CorrMove",
            "--content", "CORR_SECRET_BODY_ALPHA", "--source-page", "CorrP",
            "--revise-id", cid, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        assert rc_c2 == 0
        old_md_after_move = _topic_md(data_root, gid, "OldCorrTopic")
        new_md_after_move = _topic_md(data_root, gid, "NewCorrTopic")

        rf_rev_corr = _write_json(root / "rules_rev_corr.json", {
            "core_pages": ["IngP", "IsoP", "ActiveP"],
            "exclude_pages": ["CorrP"],
        })
        run_cli("rules-set", "--rules", rf_rev_corr, "--data-root", str(data_root), "--json")
        old_md_after_rev = _topic_md(data_root, gid, "OldCorrTopic")
        new_md_after_rev = _topic_md(data_root, gid, "NewCorrTopic")
        checks["correct_topic_change_clears_old_md"] = (
            "CORR_SECRET_BODY_ALPHA" not in old_md_after_move
            and "CORR_SECRET_BODY_ALPHA" in new_md_after_move
            and "CORR_SECRET_BODY_ALPHA" not in old_md_after_rev
            and "CORR_SECRET_BODY_ALPHA" not in new_md_after_rev
            and _status(data_root, cid) == "isolated"
        )

        # 2. Ordinary knowledge (ingest --revise-id) topic change clears old empty topic MD (before & after revocation!)
        rc_i1, out_i1 = run_cli(
            "ingest", "--topic", "OldIngTopic", "--title", "IngMove",
            "--content", "ING_SECRET_BODY_BETA", "--kind", "experience",
            "--source-page", "IngP", "--source-fp", fp_ing,
            "--data-root", str(data_root), "--json",
        )
        assert rc_i1 == 0
        iid = str(out_i1["result"])
        assert "ING_SECRET_BODY_BETA" in _topic_md(data_root, gid, "OldIngTopic")

        rc_i2, _ = run_cli(
            "ingest", "--topic", "NewIngTopic", "--title", "IngMove",
            "--content", "ING_SECRET_BODY_BETA", "--kind", "experience",
            "--source-page", "IngP", "--source-fp", fp_ing,
            "--revise-id", iid, "--expected-rev", "1",
            "--data-root", str(data_root), "--json",
        )
        assert rc_i2 == 0
        old_ing_move = _topic_md(data_root, gid, "OldIngTopic")
        new_ing_move = _topic_md(data_root, gid, "NewIngTopic")

        rf_rev_ing = _write_json(root / "rules_rev_ing.json", {
            "core_pages": ["IsoP", "ActiveP"],
            "exclude_pages": ["CorrP", "IngP"],
        })
        run_cli("rules-set", "--rules", rf_rev_ing, "--data-root", str(data_root), "--json")
        old_ing_rev = _topic_md(data_root, gid, "OldIngTopic")
        new_ing_rev = _topic_md(data_root, gid, "NewIngTopic")
        checks["ingest_topic_change_clears_old_md"] = (
            "ING_SECRET_BODY_BETA" not in old_ing_move
            and "ING_SECRET_BODY_BETA" in new_ing_move
            and "ING_SECRET_BODY_BETA" not in old_ing_rev
            and "ING_SECRET_BODY_BETA" not in new_ing_rev
            and _status(data_root, iid) == "isolated"
        )

        # 3. GPT EXACT P1 #2: isolated item targeted by correct --supersedes-id (CREATE & REVISE paths)
        rc_iso, out_iso = run_cli(
            "ingest", "--topic", "IsoTopic", "--title", "IsoItem",
            "--content", "ISO_SECRET_BODY_GAMMA", "--kind", "experience",
            "--source-page", "IsoP", "--source-fp", fp_iso,
            "--data-root", str(data_root), "--json",
        )
        assert rc_iso == 0
        iso_id = str(out_iso["result"])

        rf_rev_iso = _write_json(root / "rules_rev_iso.json", {
            "core_pages": ["ActiveP"],
            "exclude_pages": ["CorrP", "IngP", "IsoP"],
        })
        run_cli("rules-set", "--rules", rf_rev_iso, "--data-root", str(data_root), "--json")
        assert _status(data_root, iso_id) == "isolated"
        assert "ISO_SECRET_BODY_GAMMA" not in _topic_md(data_root, gid, "IsoTopic")

        # Relax rules back (isolated item MUST remain isolated!)
        run_cli("rules-set", "--rules", rf_all, "--data-root", str(data_root), "--json")
        assert _status(data_root, iso_id) == "isolated"
        assert "ISO_SECRET_BODY_GAMMA" not in _topic_md(data_root, gid, "IsoTopic")

        # Path A: NEW manual correction pointing --supersedes-id at isolated item
        rc_nc_sup, out_nc_sup = run_cli(
            "correct", "--topic", "SupTopic", "--title", "NewCorrSup",
            "--content", "新人工纠正", "--source-page", "ActiveP",
            "--supersedes-id", iso_id, "--data-root", str(data_root), "--json",
        )
        assert rc_nc_sup == 0
        sup_corr_id = str(out_nc_sup["knowledge_id"])
        st_after_create = _status(data_root, iso_id)
        md_after_create = _topic_md(data_root, gid, "IsoTopic")

        # Path B: REVISE existing manual correction pointing --supersedes-id at isolated item
        rc_rv_sup, _ = run_cli(
            "correct", "--topic", "SupTopic", "--title", "NewCorrSup",
            "--content", "修订人工纠正", "--source-page", "ActiveP",
            "--revise-id", sup_corr_id, "--expected-rev", "1",
            "--supersedes-id", iso_id, "--data-root", str(data_root), "--json",
        )
        assert rc_rv_sup == 0
        st_after_revise = _status(data_root, iso_id)
        md_after_revise = _topic_md(data_root, gid, "IsoTopic")
        checks["isolated_not_resurrected_by_supersedes_create_or_revise"] = (
            st_after_create == "isolated"
            and "ISO_SECRET_BODY_GAMMA" not in md_after_create
            and st_after_revise == "isolated"
            and "ISO_SECRET_BODY_GAMMA" not in md_after_revise
        )

        # 4. Active item superseded across topics still transitions to `superseded` and re-renders its topic MD
        rc_act, out_act = run_cli(
            "ingest", "--topic", "OtherActTopic", "--title", "ActItem",
            "--content", "ACTIVE_ITEM_DELTA", "--kind", "experience",
            "--source-page", "ActiveP", "--source-fp", fp_act,
            "--data-root", str(data_root), "--json",
        )
        assert rc_act == 0
        act_id = str(out_act["result"])
        rc_sup_act, _ = run_cli(
            "correct", "--topic", "SupTopic", "--title", "SupActiveCorr",
            "--content", "替代正常知识", "--source-page", "ActiveP",
            "--supersedes-id", act_id, "--data-root", str(data_root), "--json",
        )
        assert rc_sup_act == 0
        act_md = _topic_md(data_root, gid, "OtherActTopic")
        checks["active_item_supersede_still_works_and_renders"] = (
            _status(data_root, act_id) == "superseded"
            and "(superseded)" in act_md
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({"ok": passed == len(checks), "passed": passed, "total": len(checks), "checks": checks}, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
