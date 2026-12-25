"""Stage 2 regression tests: backup manifest/missing-rules safety & FTS5 stable fts_rowid_map identity (v0.3.33)."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.backup import export_backup, restore_backup, verify_backup  # noqa: E402
from lindy_assistant.knowledge import KnowledgeItem, ingest_l2_item, recall_knowledge_compact_with_budget  # noqa: E402
from lindy_assistant.paths import resolve_paths  # noqa: E402
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.search_index import FTS_INDEX_VERSION, ensure_fts_synced, rebuild_fts_index  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-rc-bkp-fts-") as td:
        r = Path(td)
        data = r / "data"; data.mkdir()
        kdir = data / "knowledge"; kdir.mkdir()
        rdir = data / "rules"; rdir.mkdir()
        gid = "bkpfts1"
        base_r = {"core_pages": ["P1"]}
        (rdir / f"{gid}.json").write_text(json.dumps(base_r), encoding="utf-8")
        rules = ScopeRules.from_dict(base_r)

        conn = open_store(data / "state.db")
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        conn.execute("INSERT INTO meta VALUES (?, ?)", (f"rules_persisted:{gid}", "h1"))
        conn.commit()

        _, k1 = ingest_l2_item(conn, kdir, KnowledgeItem(topic="T", title="甲苹果指南", content="甲内容ALPHA", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp1"), effective_rules=rules)
        _, k2 = ingest_l2_item(conn, kdir, KnowledgeItem(topic="T", title="乙香蕉指南", content="乙内容BETA", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp1"), effective_rules=rules)
        _, k3 = ingest_l2_item(conn, kdir, KnowledgeItem(topic="T", title="丙樱桃指南", content="丙内容GAMMA", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp1"), effective_rules=rules)
        conn.close()

        # 1. Backup manifest includes db_schema_version & rules_digests
        paths = resolve_paths(str(data), trial=False)
        bkp = r / "bkp.zip"
        export_backup(paths, bkp)
        ok_v, v_info = verify_backup(bkp)
        with zipfile.ZipFile(bkp, "r") as zf:
            mf = json.loads(zf.read("manifest.json").decode("utf-8"))
        checks["backup_manifest_has_db_schema_and_rules_digests"] = (
            ok_v and mf.get("db_schema_version") == 11 and f"rules/{gid}.json" in (mf.get("rules_digests") or {})
        )

        # 2. Restore blocks rendering when rules file is unexpectedly missing (rules_persisted recorded!)
        (rdir / f"{gid}.json").unlink()
        bkp_no_rules = r / "bkp_no_rules.zip"
        export_backup(paths, bkp_no_rules)
        rst_no_rules = r / "rst_no_rules"
        ok_rnr, rnr_info = restore_backup(bkp_no_rules, rst_no_rules)
        md_files = list((rst_no_rules / "knowledge").glob("*.md"))
        checks["restore_refuses_render_on_missing_persisted_rules"] = (
            not ok_rnr
            and any("rules_missing_unexpectedly" in str(e) for e in (rnr_info.get("errors") or []))
            and all("甲内容ALPHA" not in p.read_text(encoding="utf-8") for p in md_files)
        )

        # Restore rules back for FTS identity checks
        (rdir / f"{gid}.json").write_text(json.dumps(base_r), encoding="utf-8")

        # 3. FTS5 stable identity via fts_rowid_map survives VACUUM & adversarial rowid reassignment!
        c2 = open_store(data / "state.db")
        assert FTS_INDEX_VERSION == "4"
        rebuild_fts_index(c2, commit=True)
        rid_k3_before = c2.execute("SELECT fts_rowid FROM fts_rowid_map WHERE knowledge_id=?", (k3,)).fetchone()[0]
        # Delete k1 physically, run VACUUM, then manually reorder knowledge_items rowids in reverse!
        c2.execute("DELETE FROM knowledge_items WHERE knowledge_id=?", (k1,))
        c2.commit()
        ensure_fts_synced(c2)
        rid_k3_after_del = c2.execute("SELECT fts_rowid FROM fts_rowid_map WHERE knowledge_id=?", (k3,)).fetchone()[0]
        c2.execute("VACUUM")
        # Adversarial: copy knowledge_items rows in reversed order so SQLite rowid flips completely
        saved_rows = c2.execute("SELECT * FROM knowledge_items ORDER BY knowledge_id DESC").fetchall()
        c2.execute("DELETE FROM knowledge_items")
        c2.executemany("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", saved_rows)
        c2.commit()
        ensure_fts_synced(c2)
        # Verify returned title/content matches EXACT knowledge_id!
        p_b, _ = recall_knowledge_compact_with_budget(c2, gid, query="乙香蕉指南", effective_rules=rules)
        p_c, _ = recall_knowledge_compact_with_budget(c2, gid, query="丙樱桃指南", effective_rules=rules)
        p_a, _ = recall_knowledge_compact_with_budget(c2, gid, query="甲苹果指南", effective_rules=rules)
        checks["fts_stable_identity_vacuum_and_single_delete"] = (
            rid_k3_before == rid_k3_after_del  # O(log N) single delete did NOT trigger full rebuild!
            and len(p_a.get("items", [])) == 0
            and len(p_b.get("items", [])) == 1 and p_b["items"][0]["id"] == k2[:8] and "乙内容BETA" in p_b["items"][0]["c"]
            and len(p_c.get("items", [])) == 1 and p_c["items"][0]["id"] == k3[:8] and "丙内容GAMMA" in p_c["items"][0]["c"]
        )

        # 4. Dropping fts_rowid_map triggers auto-rebuild cleanly
        c2.execute("DROP TABLE fts_rowid_map")
        c2.commit()
        c2.close()
        c3 = open_store(data / "state.db")
        p_rec, _ = recall_knowledge_compact_with_budget(c3, gid, query="丙樱桃指南", effective_rules=rules)
        c3.close()
        checks["fts_rowid_map_drop_auto_rebuilds"] = (
            len(p_rec.get("items", [])) == 1 and p_rec["items"][0]["id"] == k3[:8]
        )

    print(json.dumps({"result": "PASS" if all(checks.values()) else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
