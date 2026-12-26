"""Comprehensive synthetic tests for v0.5.0 multi-format Markdown parsing & local relation index.

All data is strictly fictional (gardening, baking, ops, electronics) and runs in fully isolated
temp directories with isolated APPDATA/LOCALAPPDATA/HOME/data_root/cache_root.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.md_parse import (
    detect_vault_format,
    parse_document,
    parse_header_metadata,
    split_property_values,
    walk_vault_files,
)
from lindy_assistant.paths import ensure_dirs, resolve_paths
from lindy_assistant.relation_index import (
    build_or_update_relation_index,
    get_relation_index_status,
    open_relation_db,
    query_block_context,
    query_insights,
    query_tag,
    query_target_overview,
    query_unlinked_mentions,
    relation_db_path,
)
from lindy_assistant.scope import ScopeRules


def _iso_env(root: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["APPDATA"] = str(root / "appdata")
    env["LOCALAPPDATA"] = str(root / "localappdata")
    env["HOME"] = str(root / "home")
    return env


def _cli(data_root: Path, env: dict[str, str], cmd: str, *args: str) -> tuple[int, dict]:
    cp = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", cmd, "--data-root", str(data_root), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    out = json.loads(cp.stdout) if cp.stdout.strip().startswith("{") else {"raw": cp.stdout, "err": cp.stderr}
    return cp.returncode, out


def run_tests() -> None:
    checks: dict[str, bool] = {}

    # 1. Property value splitting (English/Chinese commas, quotes, [[...]], trailing commas)
    sv = split_property_values('Alpha, Beta，第三个名称，"Quoted, Name", [[Bracket, Alias]], ')
    checks["split_props_en_zh_quotes_brackets"] = (
        sv == ["Alpha", "Beta", "第三个名称", "Quoted, Name", "Bracket, Alias"]
    )

    # 2. Code-fence / inline-code / URL / hex-color / heading exclusion
    code_sample = (
        "title:: Demo Page\n"
        "aliases:: DemoAlias\n\n"
        "# Heading Not A Tag\n"
        "- Valid #GardenTag #[[Multi Word]] #trade/risk\n"
        "- Bad #1984 #00ffff #fff http://example.com/a#frag `[[FakeLink]] #FakeTag`\n"
        "- Block prop below:\n"
        "  alias:: NotAPageAlias\n"
        "```python\n"
        "alias:: CodeFenceFake\n"
        "[[CodeFenceLink]] #CodeTag\n"
        "```\n"
        "~~~\n"
        "[[TildeFenceLink]] #TildeTag\n"
        "~~~\n"
        "- Reference [ref link][r1]\n\n"
        "[r1]: ./Target.md\n"
    )
    doc = parse_document(code_sample)
    tag_norms = {t.tag_norm for t in doc.tags}
    ref_norms = {r.target_norm for r in doc.refs}
    alias_raws = [a[0] for a in doc.header.aliases]
    checks["code_fence_and_false_tag_exclusion"] = (
        alias_raws == ["DemoAlias"]
        and "gardentag" in tag_norms
        and "multi word" in tag_norms
        and "trade/risk" in tag_norms
        and "1984" not in tag_norms
        and "00ffff" not in tag_norms
        and "fff" not in tag_norms
        and "frag" not in tag_norms
        and "faketag" not in tag_norms
        and "codetag" not in tag_norms
        and "tildetag" not in tag_norms
        and "fakelink" not in ref_norms
        and "codefencelink" not in ref_norms
        and "tildefencelink" not in ref_norms
        and "./target.md" in ref_norms
    )

    # 3. Obsidian YAML frontmatter + embeds + trailing ^block-id + callouts + strikethrough
    obs_sample = (
        "---\n"
        "title: Sourdough Guide\n"
        "aliases:\n"
        "  - Bread Starter\n"
        "  - 酸面团指南\n"
        "tags:\n"
        "  - baking/fermentation\n"
        "  - kitchen\n"
        "---\n"
        "> [!NOTE] Key Tip\n"
        "- Primary proof rule ^proof-1\n"
        "  - ~~Old wrong temp~~\n"
        "  - Correct temp 24C\n"
        "- See [[Flour Types|Flour]] and [[Oven#Preheat]] and ![[crumb.png|400]]\n"
    )
    odoc = parse_document(obs_sample)
    checks["obsidian_yaml_and_syntax"] = (
        odoc.header.page_format == "obsidian"
        and odoc.header.title == "Sourdough Guide"
        and [a[0] for a in odoc.header.aliases] == ["Bread Starter", "酸面团指南"]
        and any(b.block_id == "proof-1" and b.block_id_kind == "obsidian" for b in odoc.blocks)
        and any(b.is_struck for b in odoc.blocks)
        and any(r.ref_kind == "image" and r.raw_target == "crumb.png" and r.display_text == "400" for r in odoc.refs)
        and any(r.ref_kind == "wikilink" and r.raw_target == "Flour Types" and r.display_text == "Flour" for r in odoc.refs)
        and any(r.ref_kind == "wikilink" and r.raw_target == "Oven" and r.sub_target == "Preheat" for r in odoc.refs)
    )

    # 4. Logseq DB-only graph explicit rejection
    with tempfile.TemporaryDirectory(prefix="lindy_v050_db_") as td:
        db_g = Path(td) / "logseq_db"
        db_g.mkdir()
        (db_g / "db.sqlite").write_bytes(b"SQLite format 3\x00")
        checks["logseq_db_explicit_unsupported"] = (detect_vault_format(db_g) == "logseq_db_unsupported")

    # 5. End-to-end mixed-format vault tests (Logseq + Tine + Obsidian + generic MD)
    with tempfile.TemporaryDirectory(prefix="lindy_v050_e2e_") as td:
        root = Path(td)
        env = _iso_env(root)
        data = root / "data"
        vault = root / "vault"
        (vault / "pages" / "sub").mkdir(parents=True)
        (vault / "journals").mkdir(parents=True)
        (vault / "assets").mkdir(parents=True)
        (vault / "assets" / "leaf.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        # Alias cases:
        #   Watering.md declares alias:: 浇水, WTR
        #   浇水.md exists as EMPTY file (stub!)
        #   WTR.md does NOT exist
        #   Cycle: CycA -> CycB -> CycC -> CycA
        #   Ambiguous alias: Amb1 & Amb2 both declare alias:: SharedNick
        #   Excluded secret page: SecretDiary.md (must NEVER appear anywhere!)
        #   Catalog-only page: PrivateDraft.md (must NEVER leak body/snippets!)
        (vault / "pages" / "Watering.md").write_text(
            "alias:: 浇水, WTR，\n"
            "tags:: 园艺, 植物/护理\n\n"
            "- Root watering principle\n"
            "  id:: 11111111-1111-4111-8111-111111111111\n"
            "  - Indoor soggy soil means stop watering\n"
            "  - ![leaf](../assets/leaf.png)\n"
            "- Plain link to [[SoilMix]] and {{embed [[MissingTarget]]}}\n"
            "- Nested link [[sub/DeepNote]]\n",
            encoding="utf-8",
        )
        (vault / "pages" / "浇水.md").write_text("", encoding="utf-8")
        (vault / "pages" / "SoilMix.md").write_text(
            "- Drainage first #植物/土壤\n"
            "- Mentions WTR principle without brackets\n",
            encoding="utf-8",
        )
        (vault / "pages" / "sub" / "DeepNote.md").write_text(
            "---\ntitle: Deep Note\naliases:\n  - DN\ntags:\n  - 植物/深层\n---\n"
            "- Back to ((11111111-1111-4111-8111-111111111111))\n"
            "- Also links [[浇水]]\n",
            encoding="utf-8",
        )
        (vault / "pages" / "CycA.md").write_text("alias:: CycB\n\n- A body\n", encoding="utf-8")
        (vault / "pages" / "CycB.md").write_text("alias:: CycC\n\n- B body\n", encoding="utf-8")
        (vault / "pages" / "CycC.md").write_text("alias:: CycA\n\n- C body\n", encoding="utf-8")
        (vault / "pages" / "Amb1.md").write_text("alias:: SharedNick\n\n- Amb1 body\n", encoding="utf-8")
        (vault / "pages" / "Amb2.md").write_text("alias:: SharedNick\n\n- Amb2 body\n", encoding="utf-8")
        (vault / "pages" / "TagHub.md").write_text("tags:: 植物\n\n- Short hub\n", encoding="utf-8")
        (vault / "pages" / "Orphan.md").write_text("- Isolated note with zero links\n", encoding="utf-8")
        (vault / "pages" / "SecretDiary.md").write_text(
            "alias:: WTR, SecretAlias\ntags:: secret_tag, 植物\n\n- SECRET_SENTINEL_999 [[Watering]]\n",
            encoding="utf-8",
        )
        (vault / "pages" / "PrivateDraft.md").write_text(
            "alias:: DraftAlias\ntags:: 植物\n\n- PRIVATE_DRAFT_SENTINEL_888 [[Watering]]\n",
            encoding="utf-8",
        )
        (vault / "journals" / "2026_12_01.md").write_text(
            "- Today checked [[Watering]] after rain #植物/护理\n",
            encoding="utf-8",
        )

        # Register graph via CLI
        rc, ga = _cli(data, env, "graph-add", "--name", "garden", "--path", str(vault))
        assert rc == 0, ga
        gid = ga["graph"]["graph_id"]
        paths = resolve_paths(str(data), cache_root_override=root / "cache")
        ensure_dirs(paths)

        rules = ScopeRules(
            exclude_pages=["SecretDiary"],
            core_pages=["Watering", "SoilMix", "DeepNote", "TagHub"],
            progressive_pages=["浇水", "CycA", "CycB", "CycC", "Amb1", "Amb2", "Orphan", "journals/2026_12_01"],
            catalog_only_pages=["PrivateDraft"],
        )
        # Write rules to disk
        from lindy_assistant.scope import save_persisted_rules
        save_persisted_rules(data, gid, rules)

        # 5a. Build metadata-only mode first (must NOT populate refs/blocks or leak excluded counts)
        res_m = build_or_update_relation_index(paths, vault, gid, rules, index_mode="metadata")
        checks["metadata_mode_no_refs_and_excludes_secret"] = (
            res_m["ok"] is True
            and res_m["ref_count"] == 0
            and "excluded_skipped" not in res_m
        )

        # 5b. Upgrade to structure mode (full local extraction)
        res_s = build_or_update_relation_index(paths, vault, gid, rules, index_mode="structure")
        checks["structure_mode_built_zero_llm"] = (
            res_s["ok"] is True
            and res_s["llm_called"] is False
            and res_s["semantic_model_loaded"] is False
            and "excluded_skipped" not in res_s
        )

        # 5c. Repeat incremental build is idempotent (0 processed, all skipped unchanged)
        res_i = build_or_update_relation_index(paths, vault, gid, rules, index_mode="structure")
        checks["incremental_scan_idempotent"] = (
            res_i["processed_count"] == 0 and res_i["skipped_unchanged"] == res_s["total_indexed_pages"]
        )

        # 5d. Alias resolution: missing WTR -> Watering; empty stub 浇水 -> returns BOTH 浇水 and Watering!
        ov_wtr = query_target_overview(paths, gid, "WTR", rules, include_backlinks=True)
        ov_zh = query_target_overview(paths, gid, "浇水", rules, include_backlinks=True)
        ov_amb = query_target_overview(paths, gid, "SharedNick", rules)
        ov_cyc = query_target_overview(paths, gid, "CycA", rules)
        checks["alias_missing_stub_ambig_cycle"] = (
            ov_wtr["resolution"] == "alias_unique"
            and [m["page_key"] for m in ov_wtr["matches"]] == ["Watering"]
            and ov_zh["resolution"] == "stub_plus_alias_owners"
            and {m["page_key"] for m in ov_zh["matches"]} == {"浇水", "Watering"}
            and ov_amb["resolution"] == "alias_ambiguous"
            and {m["page_key"] for m in ov_amb["matches"]} == {"Amb1", "Amb2"}
            and {p["page_key"] for p in (ov_cyc["matches"] + ov_cyc["alias_group_peers"])} == {"CycA", "CycB", "CycC"}
        )

        # 5e. Privacy: SecretDiary & PrivateDraft body/snippets/aliases NEVER leak!
        db_dump = json.dumps([ov_wtr, ov_zh, ov_amb], ensure_ascii=False)
        rc_sec = query_target_overview(paths, gid, "SecretAlias", rules)
        tag_priv = query_tag(paths, gid, "植物", rules, include_children=True)
        tag_dump = json.dumps(tag_priv, ensure_ascii=False)
        checks["privacy_exclude_and_catalog_only_strict"] = (
            "SECRET_SENTINEL_999" not in db_dump
            and "SecretDiary" not in db_dump
            and rc_sec["resolution"] == "not_found"
            and "PRIVATE_DRAFT_SENTINEL_888" not in tag_dump
            and "SECRET_SENTINEL_999" not in tag_dump
            and all(h["page_key"] != "PrivateDraft" and h["page_key"] != "SecretDiary" for h in tag_priv["hits"])
        )

        # 5f. Nested tags & tag hub discovery
        checks["nested_tags_and_children"] = (
            tag_priv["count"] >= 4 and tag_priv["unique_pages"] >= 3
            and query_tag(paths, gid, "植物", rules, include_children=False)["unique_pages"] < tag_priv["unique_pages"]
        )

        # 5g. Unlinked mentions (strict word boundary + excludes explicit links + excludes private!)
        um = query_unlinked_mentions(paths, vault, gid, "WTR", rules)
        um_short = query_unlinked_mentions(paths, vault, gid, "水", rules)
        checks["unlinked_mentions_safe"] = (
            any(m["page_key"] == "SoilMix" for m in um["mentions"])
            and all(m["page_key"] not in ("SecretDiary", "PrivateDraft", "Watering") for m in um["mentions"])
            and um_short["count"] == 0 and um_short.get("warning") == "term_too_short_for_unlinked_mentions"
        )

        # 5h. Discovery insights (orphan, alias stub, unresolved)
        ins = query_insights(paths, gid, rules)
        checks["insights_discovery"] = (
            "Orphan" in ins["orphans"]
            and any(u["target"] == "MissingTarget" for u in ins["unresolved_refs"])
        )

        # 5i. Block context with parent/child/image status
        ctx = query_block_context(paths, vault, gid, "Watering", rules, block_id="11111111-1111-4111-8111-111111111111")
        checks["block_context_and_image_status"] = (
            ctx["ok"] is True
            and len(ctx["children"]) >= 2
            and any(a["is_image"] and a["status"] == "located" for a in ctx["attachments"])
        )

        # 5j. Live alias deletion & stub->content transition updates index cleanly
        (vault / "pages" / "浇水.md").write_text("- Now has real content\n", encoding="utf-8")
        (vault / "pages" / "Watering.md").write_text("- Removed alias WTR\n", encoding="utf-8")
        build_or_update_relation_index(paths, vault, gid, rules, index_mode="structure", force_recheck=True)
        ov_wtr_after = query_target_overview(paths, gid, "WTR", rules)
        ov_zh_after = query_target_overview(paths, gid, "浇水", rules)
        checks["alias_delete_and_stub_fill_update"] = (
            ov_wtr_after["resolution"] == "not_found"
            and ov_zh_after["matches"][0]["is_empty"] is False
        )

        # 5k. Corrupt relation index DB cleanly rebuilds without touching state.db
        db_p = relation_db_path(paths, gid)
        db_p.write_bytes(b"CORRUPT_NOT_SQLITE")
        st_corrupt = get_relation_index_status(paths, gid, rules)
        res_rec = build_or_update_relation_index(paths, vault, gid, rules, index_mode="structure")
        checks["corrupt_index_recovers_cleanly"] = (
            st_corrupt["status"] == "corrupt" and res_rec["ok"] is True
        )

        # 5l. Revocation immediately hides previously indexed page even before rebuild!
        tighter = ScopeRules(
            exclude_pages=["SecretDiary", "SoilMix"],
            core_pages=["Watering", "DeepNote", "TagHub"],
            progressive_pages=["浇水", "CycA", "CycB", "CycC", "Amb1", "Amb2", "Orphan", "journals/2026_12_01"],
            catalog_only_pages=["PrivateDraft"],
        )
        ov_rev = query_target_overview(paths, gid, "SoilMix", tighter)
        checks["live_revocation_blocks_without_rebuild"] = (ov_rev["resolution"] == "not_found")

        # 5m. CLI end-to-end (isolated cache_root via config.json)
        (data / "config.json").write_text(json.dumps({"cache_root": str(root / "cache")}), encoding="utf-8")
        rc_b, ob = _cli(data, env, "index-build", "--graph", gid, "--mode", "structure", "--set-mode")
        rc_s, os_ = _cli(data, env, "index-status", "--graph", gid)
        rc_q, oq = _cli(data, env, "index-query", "--graph", gid, "--target", "CycA")
        rc_p, op = _cli(data, env, "index-prefer", "--graph", gid, "--alias", "SharedNick", "--page", "Amb1")
        checks["cli_index_commands_ok"] = (
            rc_b == 0 and ob.get("ok") is True
            and rc_s == 0 and os_.get("index_mode") == "structure"
            and rc_q == 0 and oq.get("resolution") in ("exact_with_group_peers", "stub_plus_alias_owners")
            and rc_p == 0 and op.get("preferred_pages", {}).get("sharednick") == "Amb1"
        )

    # 5b. Regression checks for independent security & parser audit (v0.5.0)
    with tempfile.TemporaryDirectory(prefix="lindy_v050_audit_") as td:
        from lindy_assistant.relation_index import _page_visible_for_rules

        aroot = Path(td)
        ag = aroot / "vault"
        (ag / "pages" / "private").mkdir(parents=True)
        (ag / "pages" / "sub").mkdir(parents=True)
        (ag / "pages" / "Alpha.md").write_text(
            "alias:: SharedX\n\n- Alpha body with `SharedTerm` and https://example.com/SharedTerm\n"
            "- Nested link [[SharedTerm|disp]] #SharedTerm\n"
            "<!-- multi\n[[SharedTerm]] SharedTerm\n-->\n"
            "\t```python\n\t[[FakeTabLink]] #FakeTabTag SharedTerm\n\t```\n",
            encoding="utf-8",
        )
        (ag / "pages" / "BridgeH.md").write_text("alias:: SharedX, SharedY\n\n- Bridge body\n", encoding="utf-8")
        (ag / "pages" / "Beta.md").write_text("alias:: SharedY\n\n- Beta body\n", encoding="utf-8")
        (ag / "pages" / "CatOnly.md").write_text(
            "alias:: CatSecretAlias\ntags:: cat_secret_tag\ncustom_note:: private_header_val\n\n- Cat body\n",
            encoding="utf-8",
        )
        (ag / "pages" / "Dup.md").write_text("- Auth dup\n", encoding="utf-8")
        (ag / "pages" / "sub" / "Dup.md").write_text("- Secret dup\n", encoding="utf-8")
        (ag / "pages" / "private" / "Note.md").write_text("- Unlisted subdir note\n", encoding="utf-8")
        (ag / "pages" / "Note.md").write_text("- Authorized note\n", encoding="utf-8")

        apaths = resolve_paths(str(aroot / "data"), cache_root_override=aroot / "cache#hash%dir")
        ensure_dirs(apaths)
        arules = ScopeRules(
            progressive_pages=["Alpha", "Beta", "Dup", "Note"],
            catalog_only_pages=["CatOnly", "private/Note"],
            exclude_pages=["sub/Dup"],
        )
        ab_cat = build_or_update_relation_index(apaths, ag, "ag1", arules, index_mode="structure")
        aconn = open_relation_db(relation_db_path(apaths, "ag1"), readonly=True)
        assert aconn is not None
        cat_props = aconn.execute("SELECT COUNT(*) FROM page_props WHERE page_key = 'CatOnly'").fetchone()[0]
        cat_aliases = aconn.execute("SELECT COUNT(*) FROM aliases WHERE page_key = 'CatOnly'").fetchone()[0]
        cat_tags = aconn.execute("SELECT COUNT(*) FROM tags WHERE page_key = 'CatOnly'").fetchone()[0]
        dup_keys = [r[0] for r in aconn.execute("SELECT page_key FROM pages WHERE stem = 'Dup'").fetchall()]
        aconn.close()

        # Bug #2: catalog_only stores ZERO headers/props/aliases/tags
        q_cat = query_target_overview(apaths, "ag1", "CatSecretAlias", arules)
        checks["audit_catalog_only_zero_header_leak"] = (
            cat_props == 0 and cat_aliases == 0 and cat_tags == 0 and q_cat["resolution"] == "not_found"
        )

        # Bug #1: NO indirect bridging via catalog_only OR downgraded-exclude page
        arules_with_bridge = ScopeRules(progressive_pages=["Alpha", "BridgeH", "Beta"])
        build_or_update_relation_index(apaths, ag, "ag2", arules_with_bridge, index_mode="structure")
        arules_drop_bridge = ScopeRules(progressive_pages=["Alpha", "Beta"], exclude_pages=["BridgeH"])
        q_bridge_excl = query_target_overview(apaths, "ag2", "Alpha", arules_drop_bridge)
        q_bridge_cat = query_target_overview(apaths, "ag1", "Alpha", arules)
        checks["audit_no_alias_bridge_via_hidden"] = (
            "Beta" not in [p["page_key"] for p in q_bridge_excl.get("alias_group_peers", [])]
            and "sharedy" not in q_bridge_excl.get("aliases", [])
            and "BridgeH" not in [p["page_key"] for p in q_bridge_cat.get("alias_group_peers", [])]
            and "Beta" not in [p["page_key"] for p in q_bridge_cat.get("alias_group_peers", [])]
        )

        # Bug #3: explicit catalog_only & unlisted subdir NEVER silently upgrade via stem
        checks["audit_strict_path_vs_stem_scope"] = (
            _page_visible_for_rules("private/Note", "Note", ScopeRules(catalog_only_pages=["private/Note"], progressive_pages=["Note"])) == "catalog_only"
            and _page_visible_for_rules("private/Note", "Note", ScopeRules(progressive_pages=["Note"])) == "catalog_only"
            and _page_visible_for_rules("Note", "Note", ScopeRules(progressive_pages=["Note"])) == "progressive"
        )

        # Bug #4: live-filtered index-status counts & zero exclude collision oracle (Bug #5)
        st_drop = get_relation_index_status(apaths, "ag2", rules=arules_drop_bridge)
        # 8 files total: sub/Dup is excluded at walk time; BridgeH is downgraded to exclude live -> 7 visible pages
        # Only `Note` + `private/Note` collide (1 collision); `Dup` must NOT collide with excluded `sub/Dup`!
        checks["audit_status_filtered_and_no_excl_oracle"] = (
            st_drop["rules_changed_since_build"] is True
            and st_drop["total_indexed_pages"] == 7
            and st_drop["alias_count"] == 2
            and ab_cat["collision_count"] == 1
            and dup_keys == ["Dup"]
            and "excluded_skipped" not in ab_cat
        )

        # Bug #6: unlinked mentions skip inline code, URLs, wikilink displays, tags, HTML comments & tab code fences
        qm_masked = query_unlinked_mentions(apaths, ag, "ag1", "SharedTerm", arules)
        checks["audit_mentions_mask_code_urls_comments"] = (qm_masked["count"] == 0)

        # Bug #7: BOM, YAML quoted comma, flow-list inline comment, tab prop, tab fence, escaped table pipe, multiline comment
        bom_yaml = (
            "\ufeff---\n"
            "title: BOM Test\n"
            'aliases: "Foo, Bar"\n'
            "tags: [t1, t2] # trailing comment\n"
            "---\n"
            "- Table cell [[TblPage\\|TblDisp]]\n"
            "<!-- multi\n[[CommentLink]] #CommentTag\n-->\n"
            "\t```python\n\t[[FakeTabLink]] #FakeTabTag\n\t```\n"
        )
        bdoc = parse_document(bom_yaml)
        bt_hdr = parse_header_metadata("\talias:: TabAlias\n\n- body\n")
        brefs = {r.target_norm for r in bdoc.refs}
        btags = {t.tag_norm for t in bdoc.tags}
        checks["audit_parser_bom_yaml_tabs_comments_pipe"] = (
            bdoc.header.title == "BOM Test"
            and [a[0] for a in bdoc.header.aliases] == ["Foo, Bar"]
            and "t1" in btags and "t2" in btags
            and "tblpage" in brefs
            and "commentlink" not in brefs and "commenttag" not in btags
            and "faketablink" not in brefs and "faketabtag" not in btags
            and [a[0] for a in bt_hdr.aliases] == ["TabAlias"]
        )

        # Bug #8: URI `#` / `%` path status works + mid-file corrupt SQLite recovers cleanly on rebuild
        hash_st = get_relation_index_status(apaths, "ag1", rules=arules)
        db_corrupt = relation_db_path(apaths, "ag2")
        raw_b = bytearray(db_corrupt.read_bytes())
        if len(raw_b) > 8256:
            raw_b[8192:8256] = b"\xff" * 64
            db_corrupt.write_bytes(bytes(raw_b))
        rebuilt = build_or_update_relation_index(apaths, ag, "ag2", arules_drop_bridge, index_mode="structure")
        checks["audit_hash_path_and_midfile_corrupt_recovery"] = (
            hash_st["status"] == "ok"
            and rebuilt["ok"] is True
            and rebuilt["total_indexed_pages"] == 7
        )

    # 6. 13,000-page synthetic benchmark (isolated temp dir)
    bench: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="lindy_v050_13k_") as td:
        root = Path(td)
        g13 = root / "g13k"
        p13 = g13 / "pages"
        p13.mkdir(parents=True)
        n_pages = 13000
        for i in range(n_pages):
            nxt = (i + 1) % n_pages
            extra = f"alias:: AL_{i}\ntags:: grp_{i % 20}\n\n" if (i % 10 == 0) else ""
            (p13 / f"note_{i:05d}.md").write_text(
                f"{extra}- Point {i} links [[note_{nxt:05d}]] #cat_{i % 50}\n",
                encoding="utf-8",
            )
        paths13 = resolve_paths(str(root / "data"), cache_root_override=root / "cache")
        ensure_dirs(paths13)
        # Authorize subset for structure query timing (all catalog-visible, 13k full structure index!)
        r13 = ScopeRules(progressive_pages=[f"note_{i:05d}" for i in range(n_pages)])

        t0 = time.perf_counter()
        b1 = build_or_update_relation_index(paths13, g13, "g13k", r13, index_mode="structure")
        t_first = round((time.perf_counter() - t0) * 1000, 1)

        t0 = time.perf_counter()
        b2 = build_or_update_relation_index(paths13, g13, "g13k", r13, index_mode="structure")
        t_noop = round((time.perf_counter() - t0) * 1000, 1)

        # Modify 1 single file
        (p13 / "note_00010.md").write_text("alias:: AL_10, AL_10_NEW\ntags:: grp_10\n\n- Updated [[note_00011]]\n", encoding="utf-8")
        t0 = time.perf_counter()
        b3 = build_or_update_relation_index(paths13, g13, "g13k", r13, index_mode="structure")
        t_one = round((time.perf_counter() - t0) * 1000, 1)

        # Query alias overview & tag query latency
        t0 = time.perf_counter()
        qa = query_target_overview(paths13, "g13k", "AL_10_NEW", r13, include_backlinks=True)
        t_q_alias = round((time.perf_counter() - t0) * 1000, 2)

        t0 = time.perf_counter()
        qt = query_tag(paths13, "g13k", "cat_5", r13, limit=20)
        t_q_tag = round((time.perf_counter() - t0) * 1000, 2)

        bench = {
            "pages": n_pages,
            "first_build_ms": t_first,
            "noop_scan_ms": t_noop,
            "single_edit_ms": t_one,
            "single_edit_processed": b3["processed_count"],
            "query_alias_ms": t_q_alias,
            "query_tag_ms": t_q_tag,
            "alias_return_chars": len(json.dumps(qa, ensure_ascii=False)),
            "db_mb": round(int(b1["db_bytes"]) / (1024 * 1024), 2),
            "llm_called": b1["llm_called"],
            "semantic_model_loaded": b1["semantic_model_loaded"],
        }
        checks["bench_13k_ok"] = (
            b1["total_indexed_pages"] == n_pages
            and b2["processed_count"] == 0
            and b3["processed_count"] == 1
            and qa["resolution"] == "alias_unique"
            and qt["count"] == 20
            and t_q_alias < 250.0
            and t_q_tag < 250.0
        )

    passed = sum(1 for v in checks.values() if v)
    print(json.dumps({
        "result": "PASS" if passed == len(checks) else "FAIL",
        "passed": f"{passed}/{len(checks)}",
        "checks": checks,
        "bench_13k": bench,
    }, ensure_ascii=False, indent=2))
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
