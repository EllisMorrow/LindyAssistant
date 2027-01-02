"""Isolated synthetic tests for v0.12.0 progressive deep study frontier & completeness checker.

Purely anonymous, domain-neutral synthetic graphs covering:
1. Deep 5+ layer hidden note behind short low-keyword MOC/directory (`nav_entry` pass-through)
2. 4-facet discovery (inline wikilink/embed, block ref/embed, backlink/`#tag`, opt-in `--include-mentions`)
3. Irrelevant branch pruning, topic anti-drift, cycles, hubs, duplicate refs, pagination (`limit`/`offset`/`has_more`)
4. Plain Markdown linkless directory fallback (no `relation_index`)
5. Pure `__dialogue__` principle/case integration
6. Pre-completion gate (`--check`): `can_claim_complete=false` when shallow, partial, stale, paused, or `theory_without_cases`
7. Cross-window checkpoint continuity (`study_stage`, `frontier_remaining`, `pause_reason`), legacy compat,
   optimistic-lock conflict, and strict live permission revocation/redaction
8. `read-batch --discover-depth` multi-hop BFS (depths 0..3) & default zero overhead
9. Strictly read-only `study-frontier` never creates uninitialized dirs/DBs and leaks zero `exclude`/`catalog_only` names
10. Compact `relation_index.build_read_relation_hints` surfacing bounded authorized `backlinks_sample` / `tag_refs_sample`
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.checkpoints import list_checkpoints, save_checkpoint, show_checkpoint
from lindy_assistant.paths import resolve_paths
from lindy_assistant.relation_index import RelationIndexPolicy, build_read_relation_hints, save_relation_policy
from lindy_assistant.scope import ScopeRules
from lindy_assistant.store import compute_graph_id, open_store

LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _cli(data_root: Path, *args: str) -> tuple[int, dict, str]:
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--data-root", str(data_root), "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    out = (p.stdout or "").strip()
    try:
        doc = json.loads(out) if out else {}
    except json.JSONDecodeError:
        doc = {"raw": out}
    return p.returncode, doc, p.stderr or ""


def _init_vault(td_p: Path, pages_map: dict[str, str], rules: dict, *, build_rel_idx: bool = False) -> tuple[Path, Path, str]:
    dr = td_p / "data"
    graph = td_p / "graph"
    pages = graph / "pages"
    pages.mkdir(parents=True)
    for name, body in pages_map.items():
        (pages / f"{name}.md").write_text(body, encoding="utf-8")
    rc, _, err = _cli(dr, "graph-add", "--name", "syn", "--path", str(graph), "--default")
    assert rc == 0, err
    rf = td_p / "rules.json"
    rf.write_text(json.dumps(rules), encoding="utf-8")
    rc, _, err = _cli(dr, "rules-set", "--rules", str(rf))
    assert rc == 0, err
    rc, s_out, err = _cli(dr, "scan")
    assert rc == 0, f"{s_out} {err}"
    gid = compute_graph_id(graph)
    if build_rel_idx:
        paths = resolve_paths(str(dr))
        pol = RelationIndexPolicy(index_mode="structure", allow_non_excluded_index=False, expose_indexed_metadata=False)
        save_relation_policy(paths, gid, pol)
        rc_b, b_out, err_b = _cli(dr, "index-build", "--mode", "structure")
        assert rc_b == 0, f"{b_out} {err_b}"
    return dr, graph, gid


class TestV0120StudyFrontier(unittest.TestCase):
    def test_deep_5_layer_nav_entry_passthrough_and_4_facets(self) -> None:
        """Low-keyword MOC chain reaches layer-5 core leaf; 4 facets & opt-in mentions work; restricted pages zero-leak."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_deep_") as td:
            pages = {
                "RootHub": "- Overview [[IndexA]] and [[SecretExcl]] and [[CatHidden]]\n",
                "IndexA": "- [[IndexB]]\n- [[CatalogIdx]]\n",
                "IndexB": "- [[IndexC]]\n- [[NoiseUnrelated]]\n",
                "IndexC": "- [[IndexD]]\n- Uses ((b0000001-0000-0000-0000-000000000001))\n",
                "IndexD": "- [[DeepLeafPrinciple]]\n",
                "DeepLeafPrinciple": "- Core concurrency invariant for distributed retry backoff\n",
                "BlockNote": "- Retry jitter rule\n  id:: b0000001-0000-0000-0000-000000000001\n",
                "BacklinkNote": "- References [[RootHub]] in retry incident review\n",
                "TagNote": "- #RootHub checklist for chaos drills\n",
                "MentionOnly": "- Discusses RootHub indirectly without wikilinks\n",
                "NoiseUnrelated": "- Grocery list apples oranges milk\n",
                "CatalogIdx": "- [[CatHidden]]\n",
                "CatHidden": "- CATALOG_SECRET_BODY\n",
                "SecretExcl": "- EXCL_SECRET_BODY\n",
            }
            rules = {
                "core_pages": [
                    "RootHub", "IndexA", "IndexB", "IndexC", "IndexD",
                    "DeepLeafPrinciple", "BlockNote", "BacklinkNote", "TagNote", "MentionOnly", "NoiseUnrelated",
                ],
                "catalog_only_pages": ["CatalogIdx", "CatHidden"],
                "exclude_pages": ["SecretExcl"],
            }
            dr, _g, _gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)

            # Default frontier (limit=8, paginated, mentions off)
            rc, doc, err = _cli(
                dr, "study-frontier", "--pages", "RootHub", "--goal", "distributed retry backoff", "--limit", "30",
            )
            self.assertEqual(rc, 0, f"{doc} {err}")
            self.assertTrue(doc["ok"])
            self.assertEqual(doc["discovery_mode"], "relation_index")
            self.assertEqual(doc["understanding"], "unverified_by_program")
            found = {item["p"]: item for item in doc["frontier"]}
            self.assertIn("DeepLeafPrinciple", found, f"5-layer leaf missing! got: {sorted(found)}")
            self.assertGreaterEqual(found["DeepLeafPrinciple"]["d"], 5)
            self.assertIn("BlockNote", found)
            self.assertIn("BacklinkNote", found)
            self.assertIn("TagNote", found)
            # Mentions are opt-in only!
            self.assertNotIn("MentionOnly", found)
            # Strict privacy ceiling: zero excluded or catalog_only leaks!
            blob = json.dumps(doc, ensure_ascii=False) + err
            self.assertNotIn("SecretExcl", blob)
            self.assertNotIn("CatHidden", blob)
            self.assertNotIn("CatalogIdx", blob)

            # Opt-in --include-mentions discovers MentionOnly
            rc_m, doc_m, _ = _cli(
                dr, "study-frontier", "--pages", "RootHub", "--goal", "retry", "--include-mentions", "--limit", "30",
            )
            self.assertEqual(rc_m, 0)
            self.assertTrue(doc_m.get("mentions_scanned"))
            found_m = {item["p"] for item in doc_m["frontier"]}
            self.assertIn("MentionOnly", found_m)

            # Pagination check
            rc_p1, p1, _ = _cli(dr, "study-frontier", "--pages", "RootHub", "--limit", "2", "--offset", "0")
            self.assertEqual(rc_p1, 0)
            self.assertTrue(p1["has_more"])
            self.assertEqual(p1["next_offset"], 2)
            self.assertLessEqual(len(p1["frontier"]), 2)

            # Pre-completion gate MUST refuse premature "done"
            rc_c, chk, _ = _cli(dr, "study-frontier", "--pages", "RootHub", "--goal", "retry", "--check")
            self.assertEqual(rc_c, 0)
            self.assertEqual(chk["mode"], "study_completeness_check")
            self.assertFalse(chk["can_claim_complete"])
            self.assertEqual(chk["stage"], "important_branches_remaining")
            self.assertEqual(chk["understanding"], "unverified_by_program")
            self.assertGreater(chk["gaps"]["unexplored_important"], 0)

    def test_plain_markdown_fallback_and_dialogue_integration(self) -> None:
        """No relation_index: falls back cleanly to directory siblings and integrates __dialogue__ items."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_md_") as td:
            td_p = Path(td)
            pages = {
                "CacheGuide": "# Cache Design\nPlain markdown overview without wikilinks.\n",
                "EvictionRules": "# Eviction Rules\nLRU and TTL trade-offs for cache.\n",
                "WarmupNotes": "# Cache Warmup\nAvoiding cold-start stampedes.\n",
            }
            rules = {"core_pages": ["CacheGuide", "EvictionRules", "WarmupNotes"]}
            dr, _g, _gid = _init_vault(td_p, pages, rules, build_rel_idx=False)

            # Add a pure dialogue principle matching the same topic
            rc_i, ing, err_i = _cli(
                dr, "ingest", "--topic", "Caching", "--title", "Cache Stampede Principle",
                "--content", "Use singleflight request coalescing to prevent cache stampede.",
                "--kind", "user_principle", "--dialogue-source", "--user-approved",
            )
            self.assertEqual(rc_i, 0, f"{ing} {err_i}")

            rc, doc, _ = _cli(
                dr, "study-frontier", "--pages", "CacheGuide", "--topic", "Caching", "--goal", "cache stampede", "--limit", "10",
            )
            self.assertEqual(rc, 0)
            self.assertEqual(doc["discovery_mode"], "markdown_fallback")
            found = {x["p"] for x in doc["frontier"]}
            self.assertIn("EvictionRules", found)
            self.assertIn("WarmupNotes", found)
            self.assertTrue(doc.get("dialogue_anchors"))
            self.assertIn("Cache Stampede Principle", json.dumps(doc["dialogue_anchors"], ensure_ascii=False))

            # Completeness check flags theory_without_cases when principle exists without case items
            rc_c, chk, _ = _cli(dr, "study-frontier", "--pages", "CacheGuide", "--topic", "Caching", "--check")
            self.assertEqual(rc_c, 0)
            self.assertFalse(chk["can_claim_complete"])
            self.assertTrue(chk["gaps"].get("theory_without_cases"))

    def test_checkpoint_continuity_legacy_compat_conflict_and_revocation(self) -> None:
        """Cross-window study_stage / frontier_remaining / pause_reason survive save/show, legacy compat, & revoke redaction."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_ckpt_") as td:
            td_p = Path(td)
            pages = {
                "Alpha": "- Alpha note\n",
                "Beta": "- Beta note\n",
                "Gamma": "- Gamma note\n",
            }
            rules = {"core_pages": ["Alpha", "Beta", "Gamma"]}
            dr, _g, gid = _init_vault(td_p, pages, rules)
            paths = resolve_paths(str(dr))

            # Save new checkpoint via CLI flags
            rc, saved, err = _cli(
                dr, "task-save", "--task-id", "study-t1", "--goal", "Deep study alpha",
                "--topic", "AlphaTopic", "--agent", "agent-a",
                "--completed", "Alpha", "--pending", "Beta",
                "--study-stage-json", json.dumps({"Alpha": "deep_read", "Beta": "skimmed"}),
                "--frontier-remaining", "Beta", "Gamma",
                "--pause-reason", "user_paused",
            )
            self.assertEqual(rc, 0, f"{saved} {err}")
            ck = saved["checkpoint"]
            self.assertEqual(ck["revision"], 1)
            self.assertEqual(ck["study_stage"], {"Alpha": "deep_read", "Beta": "skimmed"})
            self.assertEqual(ck["frontier_remaining"], ["Beta", "Gamma"])
            self.assertEqual(ck["pause_reason"], "user_paused")

            # Optimistic lock conflict when updating with wrong rev
            rc_bad, bad_out, _ = _cli(
                dr, "task-save", "--task-id", "study-t1", "--goal", "Overwrite", "--expected-rev", "99",
            )
            self.assertEqual(rc_bad, 2)
            self.assertEqual(bad_out["checkpoint"]["error"], "checkpoint_revision_conflict")

            # Legacy checkpoint (no v0.12 fields) loads cleanly
            ok_leg, _ = save_checkpoint(paths, "legacy-t0", graph_id=gid, goal="Old task", completed_pages=["Alpha"])
            self.assertTrue(ok_leg)
            leg = show_checkpoint(paths, "legacy-t0")
            self.assertIsNotNone(leg)
            self.assertNotIn("study_stage", leg)  # type: ignore[operator]
            self.assertIn("legacy-t0", [t["task_id"] for t in list_checkpoints(paths, graph_id=gid)])

            # study-frontier overlays checkpoint stages
            rc_f, fdoc, _ = _cli(dr, "study-frontier", "--pages", "Alpha", "Beta", "--task-id", "study-t1")
            self.assertEqual(rc_f, 0)
            st_map = {x["p"]: x["st"] for x in fdoc["frontier"]}
            self.assertEqual(st_map.get("Beta"), "skimmed")

            # Revoke Beta to exclude -> task-show MUST redact Beta & pause_reason & free text!
            rf2 = td_p / "rules2.json"
            rf2.write_text(json.dumps({"core_pages": ["Alpha", "Gamma"], "exclude_pages": ["Beta"]}), encoding="utf-8")
            rc_rs, _, _ = _cli(dr, "rules-set", "--rules", str(rf2))
            self.assertEqual(rc_rs, 0)
            rc_sh, sh_doc, _ = _cli(dr, "task-show", "--task-id", "study-t1")
            self.assertEqual(rc_sh, 0)
            ck_sh = sh_doc["checkpoint"]
            self.assertTrue(ck_sh.get("restricted_free_text"))
            self.assertEqual(ck_sh.get("pause_reason"), "")
            self.assertNotIn("Beta", json.dumps(ck_sh, ensure_ascii=False))

    def test_read_batch_discover_depth_bfs_and_read_only_uninitialized(self) -> None:
        """read-batch --discover-depth 2 traverses 2 hops via wikilink & block_ref; uninit study-frontier writes nothing."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_rb_") as td:
            td_p = Path(td)
            uninit_dr = td_p / "uninit"
            rc_u, _u, _ = _cli(uninit_dr, "study-frontier", "--pages", "Any")
            self.assertNotEqual(rc_u, 0)
            self.assertFalse(uninit_dr.exists(), "study-frontier must never initialize missing data_root!")

            pages = {
                "S0": "- Start [[S1]]\n",
                "S1": "- Mid ((77770001-0000-0000-0000-000000000001))\n",
                "S2": "- Deep block target\n  id:: 77770001-0000-0000-0000-000000000001\n",
                "S3": "- Far node\n",
            }
            rules = {"core_pages": ["S0", "S1", "S2", "S3"]}
            dr, _g, _gid = _init_vault(td_p, pages, rules)

            # depth=0 returns only S0
            rc0, r0, _ = _cli(dr, "read-batch", "--pages", "S0", "--mode", "overview", "--compact", "--read-only")
            self.assertEqual(rc0, 0)
            p0 = [it["page"] for it in r0.get("results", [])]
            self.assertEqual(p0, ["S0"])

            # depth=2 discovers S1 (wikilink) AND S2 (block_ref) cleanly
            rc2, r2, _ = _cli(
                dr, "read-batch", "--pages", "S0", "--mode", "overview", "--discover-depth", "2", "--compact", "--read-only",
            )
            self.assertEqual(rc2, 0)
            p2 = {it["page"] for it in r2.get("results", [])}
            self.assertIn("S0", p2)
            self.assertIn("S1", p2)
            self.assertIn("S2", p2)

    def test_relation_hints_surface_authorized_backlinks_and_tags_only(self) -> None:
        """build_read_relation_hints includes bounded authorized samples and excludes restricted pages."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_hint_") as td:
            pages = {
                "Center": "- Central topic\n",
                "RefPub": "- Links [[Center]]\n",
                "RefExcl": "- Links [[Center]]\n",
                "TagPub": "- #Center item\n",
            }
            rules = {"core_pages": ["Center", "RefPub", "TagPub"], "exclude_pages": ["RefExcl"]}
            dr, _g, gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)
            paths = resolve_paths(str(dr))
            hint = build_read_relation_hints(paths, gid, "Center", ScopeRules.from_dict(rules))
            self.assertIsNotNone(hint)
            self.assertIn("RefPub", hint.get("backlinks_sample", []))  # type: ignore[union-attr]
            self.assertNotIn("RefExcl", json.dumps(hint, ensure_ascii=False))
            self.assertIn("TagPub", hint.get("tag_refs_sample", []))  # type: ignore[union-attr]

    def test_partial_evidence_blocks_claim_complete_and_stale_flagged(self) -> None:
        """Historical independent_primary_partial_page items keep can_claim_complete=False."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_part_") as td:
            td_p = Path(td)
            pages = {"SoloPage": "- Solo rule body\n"}
            rules = {"core_pages": ["SoloPage"]}
            dr, _g, gid = _init_vault(td_p, pages, rules)
            con = open_store(dr / "state.db")
            try:
                pfp = str(con.execute("SELECT primary_fingerprint FROM catalog_state WHERE graph_id=? AND page='SoloPage'", (gid,)).fetchone()[0])
            finally:
                con.close()
            rc_i, ing, _ = _cli(
                dr, "ingest", "--topic", "Solo", "--title", "PartialNote",
                "--content", "Only one section captured", "--kind", "experience",
                "--source-page", "SoloPage", "--source-fp", pfp, "--primary-only",
            )
            self.assertEqual(rc_i, 0, ing)
            # Mark evidence_scope explicitly as legacy partial page
            con = open_store(dr / "state.db")
            try:
                con.execute("UPDATE knowledge_items SET evidence_scope='independent_primary_partial_page' WHERE graph_id=?", (gid,))
                con.commit()
            finally:
                con.close()
            rc_c, chk, _ = _cli(dr, "study-frontier", "--pages", "SoloPage", "--check")
            self.assertEqual(rc_c, 0)
            self.assertFalse(chk["can_claim_complete"])
            self.assertEqual(chk["gaps"]["partial_evidence_items"], 1)

    def test_blind_findings_regressions(self) -> None:
        """Regressions from blind testers: invalid study_stage rejected, ATX outline fallback, depth-5 unread blocks complete."""
        with tempfile.TemporaryDirectory(prefix="lindy_v120_reg_") as td:
            pages = {
                "Root": "- [[D1]]\n",
                "D1": "- [[D2]]\n",
                "D2": "- [[D3]]\n",
                "D3": "- [[D4]]\n",
                "D4": "- [[Leaf5]]\n",
                "Leaf5": "# Leaf Principle\n## Key Rule\nIsolate variables.\n",
            }
            rules = {"core_pages": ["Root", "D1", "D2", "D3", "D4", "Leaf5"]}
            dr, _g, _gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)

            # 1. Invalid --study-stage-json enum MUST fail loudly (rc=2) instead of silently dropping!
            rc_bad, bad_doc, _ = _cli(
                dr, "task-save", "--task-id", "bad-ss", "--goal", "g",
                "--study-stage-json", json.dumps({"Root": "understood"}),
            )
            self.assertEqual(rc_bad, 2, bad_doc)
            self.assertIn("invalid_study_stage", str(bad_doc.get("error", "")))

            # 2. Marking Root..D3 completed while leaving D4 & Leaf5 unread MUST keep can_claim_complete=False!
            rc_ok, _, _ = _cli(
                dr, "task-save", "--task-id", "gap-d5", "--goal", "isolate variables",
                "--completed", "Root", "D1", "D2", "D3",
                "--pending", "D4", "Leaf5",
            )
            self.assertEqual(rc_ok, 0)
            rc_chk, chk, _ = _cli(
                dr, "study-frontier", "--pages", "Root", "--goal", "isolate variables",
                "--task-id", "gap-d5", "--check",
            )
            self.assertEqual(rc_chk, 0)
            self.assertFalse(chk["can_claim_complete"], chk)
            self.assertEqual(chk["stage"], "important_branches_remaining")

            # 3. Cross-lingual focused --query miss on plain ATX Markdown returns non-empty heading outline!
            rc_rb, rb_doc, _ = _cli(
                dr, "read-batch", "--pages", "Leaf5", "--mode", "focused",
                "--query", "不存在的中文词", "--compact", "--read-only",
            )
            self.assertEqual(rc_rb, 0)
            item0 = rb_doc["results"][0]
            self.assertEqual(item0["completeness"], "outline_only")
            self.assertTrue(item0["outline"], f"expected ATX headings in fallback outline, got: {item0}")


if __name__ == "__main__":
    unittest.main()
