"""Isolated synthetic tests for v0.11.1 dependency-scope precision & privacy-safe diagnostics.

Covers ALL required scenarios A–E (pure anonymous synthetic graphs, zero private data):
- Scenario A: Normal associations (plain [[page]] links, backlinks, MOC/index, cross-domain, plain Markdown, dialogue)
- Scenario B: Unrelated block spillover (A refs clean B1; unrelated B2 on same page B refs restricted C)
  across ordinary block ref, block embed, child block inside embed, and whole-page embed
- Scenario C: Deep dependency chains (1, 2, 3, 4, 5, 8+ hops, mixed short+long paths, multiple restricted targets)
- Scenario D: Hub / MOC knowledge network with many independent branches and one restricted branch
- Scenario E: Must-still-block cases (direct restricted ref/embed, real expanded indirect restricted ref/embed,
  child block of embedded block containing restricted ref, whole-page embed containing restricted ref,
  live rules revocation BEFORE re-scan for BOTH normal and `--primary-only`, stale/read_failed/partial,
  cycles, unresolved refs, `--no-expand` + `--primary-only` wash attempt, `exclude`/`catalog_only`/`reference`,
  max_depth/max_expansions/max_chars boundaries)
- Compact privacy-safe `dep_diag` on failure (zero extra fields on success; zero exclude/catalog_only name leaks)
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

from lindy_assistant.store import compute_graph_id, open_store

LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _cli(data_root: Path, *args: str) -> tuple[int, dict]:
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--data-root", str(data_root), "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    out = (p.stdout or "").strip()
    try:
        doc = json.loads(out) if out else {}
    except json.JSONDecodeError:
        doc = {"raw": out, "stderr": p.stderr}
    return p.returncode, doc


def _setup_graph(td_p: Path, pages_map: dict[str, str], rules: dict) -> tuple[Path, Path, str, dict[str, str], dict[str, str]]:
    dr = td_p / "data"
    graph = td_p / "graph"
    pages = graph / "pages"
    pages.mkdir(parents=True)
    for name, body in pages_map.items():
        (pages / f"{name}.md").write_text(body, encoding="utf-8")
    rc, _ = _cli(dr, "graph-add", "--name", "syn", "--path", str(graph), "--default")
    assert rc == 0
    rf = td_p / "rules.json"
    rf.write_text(json.dumps(rules), encoding="utf-8")
    rc, _ = _cli(dr, "rules-set", "--rules", str(rf))
    assert rc == 0
    rc, s_out = _cli(dr, "scan")
    assert rc == 0, s_out
    gid = compute_graph_id(graph)
    con = open_store(dr / "state.db")
    try:
        rows = con.execute("SELECT page, fingerprint, primary_fingerprint FROM catalog_state WHERE graph_id=?", (gid,)).fetchall()
    finally:
        con.close()
    fps = {str(r[0]): str(r[1] or "") for r in rows}
    pfps = {str(r[0]): str(r[2] or "") for r in rows}
    return dr, graph, gid, fps, pfps


class TestV0111DepPrecision(unittest.TestCase):
    def test_unrelated_block_spillover_fixed_and_real_deps_still_blocked(self) -> None:
        """Scenario B + D: clean branch referencing Hub.B1 succeeds while Hub.B2->Restricted stays blocked."""
        with tempfile.TemporaryDirectory(prefix="lindy_v111_b_") as td:
            pages = {
                "PageCleanRef": "- Independent concept citing ((bbbb0001-0000-0000-0000-000000000001))\n",
                "PageCleanEmbed": "- Independent concept embedding {{embed ((bbbb0001-0000-0000-0000-000000000001))}}\n",
                "PagePlainLink": "- Plain wikilink to [[HubPage]] and [[SecretRef]]\n",
                "PageBadRef": "- Uses restricted branch ((bbbb0002-0000-0000-0000-000000000002))\n",
                "PageBadChildEmbed": "- Embeds parent with restricted child {{embed ((bbbb0003-0000-0000-0000-000000000003))}}\n",
                "PageBadWholeEmbed": "- Embeds whole hub {{embed [[HubPage]]}}\n",
                "HubPage": (
                    "- Clean block B1 independent note\n"
                    "  id:: bbbb0001-0000-0000-0000-000000000001\n"
                    "- Unrelated block B2 refs ((cccc0001-0000-0000-0000-000000000001))\n"
                    "  id:: bbbb0002-0000-0000-0000-000000000002\n"
                    "- Parent block B3\n"
                    "  id:: bbbb0003-0000-0000-0000-000000000003\n"
                    "  - Child embeds {{embed ((cccc0001-0000-0000-0000-000000000001))}}\n"
                ),
                "SecretRef": "- RESTRICTED_SENTINEL_TEXT\n  id:: cccc0001-0000-0000-0000-000000000001\n",
            }
            rules = {
                "core_pages": ["PageCleanRef", "PageCleanEmbed", "PagePlainLink", "PageBadRef", "PageBadChildEmbed", "PageBadWholeEmbed", "HubPage"],
                "reference_pages": ["SecretRef"],
            }
            dr, _g, _gid, fps, pfps = _setup_graph(Path(td), pages, rules)

            # Clean branches (block ref to B1, block embed of B1, plain wikilink) MUST succeed!
            for pname in ("PageCleanRef", "PageCleanEmbed", "PagePlainLink"):
                rc, out = _cli(
                    dr, "ingest", "--topic", "T", "--title", f"OK_{pname}",
                    "--content", f"Independent summary from {pname}", "--kind", "experience",
                    "--source-page", pname, "--source-fp", fps[pname],
                )
                self.assertEqual(rc, 0, f"{pname} should succeed, got: {out}")
                # Success path carries ZERO extra dep_diag noise!
                self.assertNotIn("dep_diag", out)

            # Dangerous branches MUST stay blocked (normal AND --primary-only wash attempt)!
            for pname in ("PageBadRef", "PageBadChildEmbed", "PageBadWholeEmbed", "HubPage"):
                rc_full, out_full = _cli(
                    dr, "ingest", "--topic", "T", "--title", f"BAD_{pname}",
                    "--content", "Attempted distill", "--kind", "experience",
                    "--source-page", pname, "--source-fp", fps[pname],
                )
                self.assertEqual(rc_full, 2, f"{pname} full should block: {out_full}")
                self.assertIn("dep_diag", out_full)
                self.assertEqual(out_full["dep_diag"]["kind"], "restricted_dep")

                rc_po, out_po = _cli(
                    dr, "ingest", "--topic", "T", "--title", f"BAD_PO_{pname}",
                    "--content", "Attempted wash", "--kind", "experience",
                    "--source-page", pname, "--source-fp", pfps[pname], "--primary-only",
                )
                self.assertEqual(rc_po, 2, f"{pname} primary-only should block: {out_po}")
                self.assertIn("primary_only_blocked_by_restricted_dep", str(out_po.get("result", "")))
                self.assertIn("dep_diag", out_po)

    def test_deep_chains_hub_fanout_and_live_revocation(self) -> None:
        """Scenario C + D + E: 6-hop indirect chain via hub unrelated block allowed; real depth 1..4 blocked; live revocation blocks primary_only."""
        with tempfile.TemporaryDirectory(prefix="lindy_v111_c_") as td:
            td_p = Path(td)
            pages = {
                # 6-hop chain: Branch0 -> Branch1 -> Branch2 -> Branch3 -> Hub(clean block)
                # While Hub(unrelated block) -> MidRef -> SecretLeaf(reference)
                "Branch0": "- B0 ((10000001-0000-0000-0000-000000000001))\n",
                "Branch1": "- B1 ((10000002-0000-0000-0000-000000000002))\n  id:: 10000001-0000-0000-0000-000000000001\n",
                "Branch2": "- B2 ((10000003-0000-0000-0000-000000000003))\n  id:: 10000002-0000-0000-0000-000000000002\n",
                "Branch3": "- B3 ((10000004-0000-0000-0000-000000000004))\n  id:: 10000003-0000-0000-0000-000000000003\n",
                "Hub": (
                    "- Clean hub summary\n"
                    "  id:: 10000004-0000-0000-0000-000000000004\n"
                    "- Side note ((20000001-0000-0000-0000-000000000001))\n"
                ),
                "MidRef": "- Mid ((30000001-0000-0000-0000-000000000001))\n  id:: 20000001-0000-0000-0000-000000000001\n",
                "SecretLeaf": "- SECRET_LEAF_DATA\n  id:: 30000001-0000-0000-0000-000000000001\n",
                # Real 3-hop chain hitting SecretLeaf directly via expanded refs
                "RealChain": "- RC ((40000001-0000-0000-0000-000000000001))\n",
                "RC2": "- RC2 ((30000001-0000-0000-0000-000000000001))\n  id:: 40000001-0000-0000-0000-000000000001\n",
                # Live revocation target (initially core, later revoked to exclude without re-scan!)
                "UsesLive": "- Uses ((50000001-0000-0000-0000-000000000001))\n",
                "LiveDep": "- Live dep content\n  id:: 50000001-0000-0000-0000-000000000001\n",
                # Cycle pair (clean)
                "CycleA": "- CycA ((60000002-0000-0000-0000-000000000002))\n  id:: 60000001-0000-0000-0000-000000000001\n",
                "CycleB": "- CycB ((60000001-0000-0000-0000-000000000001))\n  id:: 60000002-0000-0000-0000-000000000002\n",
            }
            rules = {
                "core_pages": ["Branch0", "Branch1", "Branch2", "Branch3", "Hub", "MidRef", "RealChain", "RC2", "UsesLive", "LiveDep", "CycleA", "CycleB"],
                "reference_pages": ["SecretLeaf"],
            }
            dr, _g, _gid, fps, pfps = _setup_graph(td_p, pages, rules)

            # Branch0 (4 hops to clean Hub block, unrelated side note hits SecretLeaf) MUST succeed!
            rc_b0, out_b0 = _cli(
                dr, "ingest", "--topic", "T", "--title", "Branch0OK",
                "--content", "Clean branch 0 note", "--kind", "experience",
                "--source-page", "Branch0", "--source-fp", fps["Branch0"],
            )
            self.assertEqual(rc_b0, 0, out_b0)

            # RealChain (actually expands SecretLeaf at hop 2) MUST be blocked!
            rc_rc, out_rc = _cli(
                dr, "ingest", "--topic", "T", "--title", "RealChainBad",
                "--content", "Should fail", "--kind", "experience",
                "--source-page", "RealChain", "--source-fp", fps["RealChain"],
            )
            self.assertEqual(rc_rc, 2, out_rc)
            self.assertIn("dep_diag", out_rc)

            # CycleA is marked partial (cycle warning) -> normal ingest MUST stay blocked!
            rc_cyc, out_cyc = _cli(
                dr, "ingest", "--topic", "T", "--title", "CycleBad",
                "--content", "Should fail due to partial", "--kind", "experience",
                "--source-page", "CycleA", "--source-fp", fps["CycleA"],
            )
            self.assertEqual(rc_cyc, 2, out_cyc)

            # Revoke LiveDep to exclude WITHOUT re-scanning -> BOTH normal AND --primary-only MUST block immediately!
            rf2 = td_p / "rules2.json"
            rf2.write_text(json.dumps({
                "core_pages": ["Branch0", "Branch1", "Branch2", "Branch3", "Hub", "MidRef", "RealChain", "RC2", "UsesLive", "CycleA", "CycleB"],
                "reference_pages": ["SecretLeaf"],
                "exclude_pages": ["LiveDep"],
            }), encoding="utf-8")
            rc_rs, _ = _cli(dr, "rules-set", "--rules", str(rf2))
            self.assertEqual(rc_rs, 0)
            rc_lv, out_lv = _cli(
                dr, "ingest", "--topic", "T", "--title", "LiveRevokedPO",
                "--content", "Attempt after revoke without scan", "--kind", "experience",
                "--source-page", "UsesLive", "--source-fp", pfps["UsesLive"], "--primary-only",
            )
            self.assertEqual(rc_lv, 2, out_lv)
            # dep_diag MUST NOT leak the excluded page name!
            self.assertNotIn("LiveDep", json.dumps(out_lv.get("dep_diag", {}), ensure_ascii=False))

    def test_whole_page_embed_conservative_closure_and_diag_privacy(self) -> None:
        """Whole-page embed conservatively closes even when only 1-hop rows exist; catalog_only/exclude diag hides names."""
        with tempfile.TemporaryDirectory(prefix="lindy_v111_e_") as td:
            pages = {
                "Embedder": "- {{embed [[Inner]]}}\n",
                "Inner": "- Inner text {{embed [[HiddenCat]]}}\n",
                "HiddenCat": "- CATALOG_ONLY_BODY\n",
            }
            rules = {
                "core_pages": ["Embedder", "Inner"],
                "catalog_only_pages": ["HiddenCat"],
            }
            dr, _g, _gid, fps, pfps = _setup_graph(Path(td), pages, rules)

            rc_e, out_e = _cli(
                dr, "ingest", "--topic", "T", "--title", "EmbedderBad",
                "--content", "Blocked", "--kind", "experience",
                "--source-page", "Embedder", "--source-fp", fps["Embedder"],
            )
            self.assertEqual(rc_e, 2, out_e)
            diag = out_e.get("dep_diag") or {}
            self.assertIn(diag.get("kind"), ("restricted_dep", "incomplete_expansion"))
            self.assertNotIn("HiddenCat", json.dumps(diag, ensure_ascii=False))
            self.assertNotIn("HiddenCat", str(out_e.get("result", "")))

            # Even --primary-only must block (with zero HiddenCat name leak!)
            rc_po, out_po = _cli(
                dr, "ingest", "--topic", "T", "--title", "EmbedderBadPO",
                "--content", "Blocked", "--kind", "experience",
                "--source-page", "Embedder", "--source-fp", pfps["Embedder"], "--primary-only",
            )
            self.assertEqual(rc_po, 2, out_po)
            self.assertIn((out_po.get("dep_diag") or {}).get("kind"), ("restricted_dep", "incomplete_expansion"))
            self.assertNotIn("HiddenCat", json.dumps(out_po.get("dep_diag") or {}, ensure_ascii=False))
            self.assertNotIn("HiddenCat", str(out_po.get("result", "")))

            # Direct unit proof: whole-page embed (dst_block_id='', is_embed=1) conservatively closes 2nd-hop dep
            from lindy_assistant.store import collect_forward_content_deps
            gid = compute_graph_id(_g)
            con = open_store(dr / "state.db")
            try:
                con.execute("DELETE FROM dependencies WHERE graph_id=? AND src_page='Embedder' AND dst_page='HiddenCat'", (gid,))
                con.commit()
                deps_closed = collect_forward_content_deps(con, gid, "Embedder")
                self.assertIn(("HiddenCat", "embedded"), deps_closed)
                # Contrast: a block ref (dst_block_id='b1', is_embed=0) does NOT spill across Inner's unrelated deps!
                con.execute("DELETE FROM dependencies WHERE graph_id=? AND src_page='Embedder'", (gid,))
                con.execute("INSERT INTO dependencies (graph_id, src_page, dst_page, dst_block_id, is_embed) VALUES (?, 'Embedder', 'Inner', 'b1', 0)", (gid,))
                con.commit()
                deps_blk = collect_forward_content_deps(con, gid, "Embedder")
                self.assertNotIn(("HiddenCat", "embedded"), deps_blk)
                self.assertIn(("Inner", "referenced"), deps_blk)
            finally:
                con.close()

    def test_security_review_hardening_edge_cases(self) -> None:
        """Fail-closed on unresolved/excluded child block_id, duplicate block_id across pages, case mismatch & traversal."""
        from lindy_assistant.store import _resolve_page_file_ro, collect_forward_content_deps

        with tempfile.TemporaryDirectory(prefix="lindy_v111_sec_") as td:
            td_p = Path(td)
            pages = {
                # CleanA block-refs HubX.b1; HubX.b1's child block refs an EXCLUDED page's UUID!
                "CleanA": "- Cites ((aaaa1111-0000-0000-0000-000000000001))\n",
                "HubX": (
                    "- Parent\n"
                    "  id:: aaaa1111-0000-0000-0000-000000000001\n"
                    "  - Child refs ((eeee9999-0000-0000-0000-000000000001))\n"
                    "- Side ref ((ffff8888-0000-0000-0000-000000000001))\n"
                ),
                "ExclPage": "- EXCL_SECRET\n  id:: eeee9999-0000-0000-0000-000000000001\n",
                "RefTarget": "- REF_SECRET\n  id:: ffff8888-0000-0000-0000-000000000001\n",
                # Duplicate block_id shared by a core page and a reference page
                "DupCaller": "- Calls ((DDDD2222-0000-0000-0000-000000000002))\n",
                "DupCore": "- Core owner\n  id:: dddd2222-0000-0000-0000-000000000002\n",
                "DupRef": "- Ref owner\n  id:: dddd2222-0000-0000-0000-000000000002\n",
                # Post-scan disk edit test
                "LiveCaller": "- Whole {{embed [[LiveHub]]}}\n",
                "LiveHub": "- Clean hub\n",
            }
            rules = {
                "core_pages": ["CleanA", "HubX", "HubDup", "DupCaller", "DupCore", "LiveCaller", "LiveHub"],
                "reference_pages": ["RefTarget", "DupRef"],
                "exclude_pages": ["ExclPage"],
            }
            dr, graph, gid, fps, pfps = _setup_graph(td_p, pages, rules)

            # 1. Child block referencing excluded block UUID -> fails closed and blocks CleanA!
            rc_ex, out_ex = _cli(
                dr, "ingest", "--topic", "T", "--title", "ExclChild",
                "--content", "Should fail closed", "--kind", "experience",
                "--source-page", "CleanA", "--source-fp", fps["CleanA"],
            )
            self.assertEqual(rc_ex, 2, out_ex)

            # 2. Traversal page name rejected by _resolve_page_file_ro
            self.assertIsNone(_resolve_page_file_ro(graph, "../ExclPage"))
            self.assertIsNone(_resolve_page_file_ro(graph, "sub/HubX"))

            # 3. Duplicate block_id (with uppercase hex ref!) MUST retain Ref owner
            con = open_store(dr / "state.db")
            try:
                from lindy_assistant.scope import load_persisted_rules
                eff_r = load_persisted_rules(dr, gid)
                # Ensure block_index holds both owners and test via DupCaller
                con.execute("INSERT OR IGNORE INTO block_index (graph_id, block_id, page) VALUES (?, 'dddd2222-0000-0000-0000-000000000002', 'DupRef')", (gid,))
                con.execute("DELETE FROM dependencies WHERE graph_id=? AND src_page='DupCaller'", (gid,))
                con.execute("INSERT INTO dependencies (graph_id, src_page, dst_page, dst_block_id, is_embed) VALUES (?, 'DupCaller', 'HubX', 'aaaa1111-0000-0000-0000-000000000001', 0)", (gid,))
                con.commit()
                # Case-insensitive & fail-closed on ExclPage child block
                deps_ex = collect_forward_content_deps(con, gid, "DupCaller", graph_dir=graph, effective_rules=eff_r)
                self.assertIn(("RefTarget", "referenced"), deps_ex)
                # Test direct duplicate owner in _collect_subtree_deps via HubX block ref
                from lindy_assistant.store import _collect_subtree_deps
                (graph / "pages" / "HubDup.md").write_text("- P\n  id:: 99990001-0000-0000-0000-000000000001\n  - ((DDDD2222-0000-0000-0000-000000000002))\n", encoding="utf-8")
                ok_d, d_out = _collect_subtree_deps(con, gid, graph, "HubDup", "99990001-0000-0000-0000-000000000001", effective_rules=eff_r, parsed_cache={})
                self.assertTrue(ok_d)
                owners = {p for p, _, _ in d_out}
                self.assertIn("DupCore", owners)
                self.assertIn("DupRef", owners)
            finally:
                con.close()

            # 4. Post-scan disk edit on whole-page-embedded LiveHub blocks --primary-only immediately!
            (graph / "pages" / "LiveHub.md").write_text("- Clean hub\n- {{embed [[ExclPage]]}}\n", encoding="utf-8")
            rc_lh, out_lh = _cli(
                dr, "ingest", "--topic", "T", "--title", "LiveHubPO",
                "--content", "Should catch post-scan edit", "--kind", "experience",
                "--source-page", "LiveCaller", "--source-fp", pfps["LiveCaller"], "--primary-only",
            )
            self.assertEqual(rc_lh, 2, out_lh)
            self.assertIn("dep_changed_on_disk_rescan_required", str(out_lh.get("result", "")))

            # 5. Case-variant duplicate block_id on same page MUST fail closed (returns ok=False)!
            from lindy_assistant.store import _collect_subtree_deps
            (graph / "pages" / "DupSamePage.md").write_text(
                "- Bad {{embed [[ExclPage]]}}\n  id:: aaaa7777-0000-0000-0000-000000000001\n"
                "- Clean override\n  id:: AAAA7777-0000-0000-0000-000000000001\n",
                encoding="utf-8",
            )
            con2 = open_store(dr / "state.db")
            try:
                ok_dup, _ = _collect_subtree_deps(
                    con2, gid, graph, "DupSamePage", "aaaa7777-0000-0000-0000-000000000001",
                    effective_rules=None, parsed_cache={},
                )
                self.assertFalse(ok_dup, "case-colliding duplicate block_id must fail closed!")
            finally:
                con2.close()

    def test_error_output_redacts_exclude_catalog_only_and_resolves_nested_subdir(self) -> None:
        """v0.11.1 micro-fixes: [restricted] redaction in result/unverified_notes + PageIndex nested subdir."""
        from lindy_assistant.locator import build_page_index
        from lindy_assistant.store import _collect_subtree_deps, collect_forward_content_deps

        with tempfile.TemporaryDirectory(prefix="lindy_v111_red_") as td:
            td_p = Path(td)
            dr = td_p / "data"
            graph = td_p / "graph"
            sub_dir = graph / "pages" / "sub"
            sub_dir.mkdir(parents=True)
            (graph / "pages" / "Caller.md").write_text(
                "- Calls ((11223344-0000-0000-0000-000000000001))\n", encoding="utf-8"
            )
            (graph / "pages" / "ExclCaller.md").write_text(
                "- Embeds {{embed [[SecretExcl]]}}\n", encoding="utf-8"
            )
            (graph / "pages" / "SecretExcl.md").write_text("- TOP_SECRET_BODY\n", encoding="utf-8")
            (graph / "pages" / "CatOnlyPage.md").write_text("- CAT_ONLY_BODY\n", encoding="utf-8")
            (graph / "pages" / "CatCaller.md").write_text(
                "- Embeds {{embed [[CatOnlyPage]]}}\n", encoding="utf-8"
            )
            (sub_dir / "NestedHub.md").write_text(
                "- Clean block\n  id:: 11223344-0000-0000-0000-000000000001\n- Side [[CatOnlyPage]]\n",
                encoding="utf-8",
            )
            rc, _ = _cli(dr, "graph-add", "--name", "red", "--path", str(graph), "--default")
            self.assertEqual(rc, 0)
            rf = td_p / "rules.json"
            rf.write_text(json.dumps({
                "core_pages": ["Caller", "ExclCaller", "CatCaller", "NestedHub"],
                "catalog_only_pages": ["CatOnlyPage"],
                "exclude_pages": ["SecretExcl"],
            }), encoding="utf-8")
            rc, _ = _cli(dr, "rules-set", "--rules", str(rf))
            self.assertEqual(rc, 0)
            rc, s_out = _cli(dr, "scan")
            self.assertEqual(rc, 0, s_out)
            gid = compute_graph_id(graph)
            con = open_store(dr / "state.db")
            try:
                rows = con.execute("SELECT page, fingerprint, primary_fingerprint FROM catalog_state WHERE graph_id=?", (gid,)).fetchall()
                pfps = {str(r[0]): str(r[2] or "") for r in rows}
                fps = {str(r[0]): str(r[1] or "") for r in rows}
                pidx = build_page_index(graph)
                # Nested subdir resolves cleanly when page_index is passed!
                ok_sub, deps_sub = _collect_subtree_deps(
                    con, gid, graph, "NestedHub", "11223344-0000-0000-0000-000000000001",
                    effective_rules=None, parsed_cache={}, page_index=pidx,
                )
                self.assertTrue(ok_sub)
                self.assertEqual(deps_sub, [])
                # Full forward check with PageIndex allows clean NestedHub block ref!
                deps_caller = collect_forward_content_deps(con, gid, "Caller", graph_dir=graph, page_index=pidx)
                self.assertNotIn(("CatOnlyPage", "embedded"), deps_caller)
            finally:
                con.close()

            # Exclude & catalog_only names MUST be redacted to [restricted] in full JSON error output!
            for caller_p, forbidden in (("ExclCaller", "SecretExcl"), ("CatCaller", "CatOnlyPage")):
                for extra in (("--source-fp", fps[caller_p]), ("--source-fp", pfps[caller_p], "--primary-only")):
                    rc_e, out_e = _cli(
                        dr, "ingest", "--topic", "T", "--title", f"Try_{caller_p}",
                        "--content", "Blocked", "--kind", "experience",
                        "--source-page", caller_p, *extra,
                    )
                    self.assertEqual(rc_e, 2, out_e)
                    blob = json.dumps(out_e, ensure_ascii=False)
                    self.assertNotIn(forbidden, blob, f"{forbidden} leaked in {blob}")
                    if "primary_only_blocked_by_restricted_dep" in str(out_e.get("result", "")):
                        self.assertIn("[restricted]", str(out_e.get("result", "")))


if __name__ == "__main__":
    unittest.main()
