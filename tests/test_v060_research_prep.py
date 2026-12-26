"""Isolated regression tests for v0.6.0: logseq/bak skip, prep read-batch, incremental diff, boundary pagination & handoff."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from lindy_assistant import __version__ as LINDY_VERSION

RUN = str(pathlib.Path(__file__).resolve().parent.parent / "LindyAssistant" / "run_lindy.py")


def _png(path: pathlib.Path, color: bytes) -> None:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        c = ctype + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw = b"\x00" + color * 3
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _cli(args: list[str], data: pathlib.Path) -> tuple[int, dict]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    p = subprocess.run(
        ["python", RUN, *args, "--data-root", str(data)],
        capture_output=True, text=True, encoding="utf-8", env=env,
    )
    doc = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {"raw": p.stdout, "stderr": p.stderr}
    return p.returncode, doc


def _setup_vault(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, str, str]:
    vault = root / "vault"
    data = root / "data"
    pages = vault / "pages"
    bak = vault / "logseq" / "bak" / "pages" / "Watering"
    rec = vault / "logseq" / "recycle"
    assets = vault / "assets"
    for d in (pages, bak, rec, assets):
        d.mkdir(parents=True, exist_ok=True)

    _png(assets / "soil.png", b"\x11")
    shared_id = "11111111-2222-3333-4444-555555555555"

    (pages / "Watering.md").write_text(
        "alias:: WL, 浇水,\n"
        "- # Watering Core\n"
        "  - Check soil depth 3cm before watering.\n"
        f"    id:: {shared_id}\n"
        "  - Exception: wet root rot also wilts leaves.\n"
        "  - ![soil](../assets/soil.png)\n",
        encoding="utf-8",
    )
    # Logseq backups & recycle MUST be ignored (no fake alias/block ambiguity!)
    (bak / "2026-01-01T00_00_00Z.md").write_text(
        "alias:: WL, 浇水\n- Old backup snapshot\n" f"  id:: {shared_id}\n",
        encoding="utf-8",
    )
    (rec / "deleted.md").write_text("alias:: WL\n- Recycled\n", encoding="utf-8")

    (pages / "Drainage.md").write_text(
        "- # Drainage\n"
        f"  - Follow (({shared_id})) and add gravel.\n"
        "  - [[Watering]] [[WL]] [[RestrictedPage]]\n",
        encoding="utf-8",
    )
    (pages / "Checklist.md").write_text(
        "- # Checklist\n"
        f"  - Verify (({shared_id})) before acting.\n"
        "  - Special table:\n"
        "| Check | Rule |\n"
        "| --- | --- |\n"
        "| Soil | Dry 3cm |\n"
        "| Drain | Open hole |\n"
        "```python\n"
        "def check(dry):\n"
        "    return bool(dry)\n"
        "```\n",
        encoding="utf-8",
    )
    # Long 40-section note for incremental diff test
    long_lines = ["# Long Log"]
    for i in range(1, 41):
        long_lines.append(f"- Section {i}: normal observation temp 22C humidity 55%.")
        long_lines.append(f"  id:: 30000000-0000-0000-0000-{i:012d}")
    (pages / "LongLog.md").write_text("\n".join(long_lines) + "\n", encoding="utf-8")

    (pages / "RestrictedPage.md").write_text("- SECRET_CAT_ONLY_VALUE\n", encoding="utf-8")
    (pages / "SecretExcluded.md").write_text("- SECRET_EXCLUDED_VALUE\n", encoding="utf-8")
    (pages / "TargetCatOnly.md").write_text("alias:: CatAlias\n- SECRET_ALIAS_CAT_ONLY\n", encoding="utf-8")

    rc, _ = _cli(["graph-add", "--path", str(vault), "--name", "TestV060", "--default", "--json"], data)
    assert rc == 0
    rules_p = root / "rules.json"
    rules_p.write_text(json.dumps({
        "core_pages": ["Watering"],
        "progressive_pages": ["Drainage", "Checklist", "LongLog"],
        "reference_pages": [],
        "catalog_only_pages": ["RestrictedPage", "TargetCatOnly"],
        "exclude_pages": ["SecretExcluded"],
        "exclude_prefixes": [],
    }), encoding="utf-8")
    rc, _ = _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
    assert rc == 0
    _, gl = _cli(["graph-list", "--json"], data)
    gid = gl["graphs"][0]["graph_id"]
    rc, _ = _cli(["scan", "--json"], data)
    assert rc == 0
    rc, _ = _cli(["index-auth", "--graph", gid, "--mode", "structure", "--allow-non-excluded-index", "--expose-metadata", "--rebuild", "--json"], data)
    assert rc == 0
    return vault, data, gid, shared_id


def run_all() -> None:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="lindy_v060_"))
    try:
        vault, data, gid, shared_id = _setup_vault(tmp)
        rules_p = tmp / "rules.json"

        # 1. logseq/bak & logseq/recycle MUST NOT pollute index or cause false ambiguity!
        rc, st = _cli(["index-status", "--graph", gid, "--json"], data)
        assert rc == 0 and st["total_indexed_pages"] == 6, f"unexpected indexed pages: {st}"
        rc, iq = _cli(["index-query", "--read-only", "--target", "WL", "--compact", "--json"], data)
        assert rc == 0 and iq["resolution"] == "alias_unique", f"WL should be unique without logseq/bak: {iq}"
        assert "llm_called" not in iq and "auto_refresh" not in iq

        # 2. Legacy read-batch --mode raw backward compatibility
        rc, rb_raw = _cli(["read-batch", "--pages", "Watering", "Drainage", "--json"], data)
        assert rc == 0 and rb_raw["count"] == 2 and all("expanded" in r for r in rb_raw["results"])

        # 3. read-batch --mode deep --expand --resolve-aliases --compact (dedup aliases & shared UUID!)
        rc, rb_deep = _cli([
            "read-batch", "--pages", "Watering", "WL", "Drainage", "Checklist", "SecretExcluded", "CatAlias",
            "--mode", "deep", "--expand", "--resolve-aliases", "--compact", "--json",
        ], data)
        assert rc == 0
        raw_s = json.dumps(rb_deep, ensure_ascii=False)
        assert "SECRET_EXCLUDED_VALUE" not in raw_s
        assert "SECRET_ALIAS_CAT_ONLY" not in raw_s
        assert "SECRET_CAT_ONLY_VALUE" not in raw_s
        assert rb_deep["coverage"]["aliases_collapsed"] == 1
        assert shared_id in rb_deep["shared_blocks"]
        assert sorted(rb_deep["shared_blocks"][shared_id]["used_by"]) == ["Checklist", "Drainage"]
        # Watering body returned once with also_requested_as=["WL"]
        w_entries = [r for r in rb_deep["results"] if r.get("page") == "Watering"]
        assert len(w_entries) == 1 and w_entries[0]["also_requested_as"] == ["WL"]
        # Denied/alias-catonly honestly reported as restricted (explicit catalog_only never leaks target!)
        cat_entries = [r for r in rb_deep["results"] if r.get("page") == "CatAlias"]
        assert cat_entries and cat_entries[0]["status"] == "denied" and cat_entries[0]["body_allowed"] is False
        assert "TargetCatOnly" not in raw_s

        # 4. read-batch --mode overview & --mode focused
        rc, rb_ov = _cli(["read-batch", "--pages", "Watering", "Checklist", "--mode", "overview", "--compact", "--json"], data)
        assert rc == 0 and all("text" not in r and "outline" in r for r in rb_ov["results"])
        rc, rb_foc = _cli(["read-batch", "--pages", "Watering", "Checklist", "--mode", "focused", "--query", "root rot", "--compact", "--json"], data)
        assert rc == 0
        wf = next(r for r in rb_foc["results"] if r["page"] == "Watering")
        assert wf["completeness"] == "focused_sections" and any("root rot" in b["text"] for b in wf["matched_blocks"])

        # 5. Image evidence status reuse + change detection
        _, r_w = _cli(["read", "--page", "Watering", "--no-expand", "--compact", "--json"], data)
        fp_w = r_w["primary_fingerprint"]
        assert r_w["image_status"][0]["status"] == "unverified"
        _, ih = _cli(["image-hash", "--page", "Watering", "--path", "../assets/soil.png", "--json"], data)
        img_ev = json.dumps([{"source_page": "Watering", "path": "../assets/soil.png", "sha256": ih["content_hash"], "source_block_id": shared_id}])
        rc, ing = _cli(["ingest", "--topic", "T", "--title", "Rule", "--content", "Check dry soil 3cm", "--kind", "candidate", "--source-page", "Watering", "--source-fp", fp_w, "--source-block-id", shared_id, "--image-evidence-json", img_ev, "--json"], data)
        assert rc == 0
        _, r_w2 = _cli(["read", "--page", "Watering", "--no-expand", "--compact", "--json"], data)
        assert r_w2["image_status"][0]["status"] == "verified_unchanged"
        # Mutate image on disk -> must flip to changed_recheck!
        _png(vault / "assets" / "soil.png", b"\xfe")
        _, r_w3 = _cli(["read", "--page", "Watering", "--no-expand", "--compact", "--json"], data)
        assert r_w3["image_status"][0]["status"] == "changed_recheck"
        _png(vault / "assets" / "soil.png", b"\x11")

        # 6. Incremental coverage: first_read -> unchanged_skip -> local 1-line edit focused_blocks -> major edit full_fallback!
        cov_file = data / "cache" / f"read_coverage_{gid}.json"
        rc, inc1 = _cli(["read-batch", "--pages", "LongLog", "--mode", "incremental", "--compact", "--json"], data)
        assert rc == 0 and inc1["results"][0]["diff_mode"] == "first_read" and inc1["results"][0]["completeness"] == "primary_only"
        # Verify cache stores ZERO raw note text!
        cov_raw = cov_file.read_text(encoding="utf-8")
        assert "normal observation" not in cov_raw and "LongLog" in cov_raw
        # Second call unchanged -> unchanged_skip!
        rc, inc2 = _cli(["read-batch", "--pages", "LongLog", "--mode", "incremental", "--compact", "--json"], data)
        assert rc == 0 and inc2["results"][0]["completeness"] == "unchanged_skip" and "text" not in inc2["results"][0]
        # Local 1-section edit -> focused_blocks ONLY!
        ll = vault / "pages" / "LongLog.md"
        orig_ll = ll.read_text(encoding="utf-8")
        ll.write_text(orig_ll.replace("Section 25: normal observation", "Section 25: CHANGED_SPIDER_MITES"), encoding="utf-8")
        rc, inc3 = _cli(["read-batch", "--pages", "LongLog", "--mode", "incremental", "--compact", "--json"], data)
        r3 = inc3["results"][0]
        assert rc == 0 and r3["diff_mode"] == "focused_blocks" and len(r3["changed_blocks"]) == 1
        assert "CHANGED_SPIDER_MITES" in r3["changed_blocks"][0]["text"]
        assert "Section 1:" not in json.dumps(r3["changed_blocks"])
        # Major edit (>40% blocks changed) -> honest full_fallback!
        ll.write_text(orig_ll.replace("normal observation", "HEAVY_REWRITE"), encoding="utf-8")
        rc, inc4 = _cli(["read-batch", "--pages", "LongLog", "--mode", "incremental", "--compact", "--json"], data)
        assert rc == 0 and inc4["results"][0]["diff_mode"] == "full_fallback" and inc4["results"][0]["completeness"] == "primary_only"
        ll.write_text(orig_ll, encoding="utf-8")

        # 7. Boundary-safe pagination (never cuts mid-table or mid-code-fence under --compact!)
        rc, pg1 = _cli(["read", "--page", "Checklist", "--no-expand", "--compact", "--offset", "0", "--limit-chars", "120", "--json"], data)
        assert rc == 0 and pg1["chunk"]["has_more"] is True and pg1["chunk"]["next_offset"] > 0
        rc, pg2 = _cli(["read", "--page", "Checklist", "--no-expand", "--compact", "--offset", str(pg1["chunk"]["next_offset"]), "--limit-chars", "500", "--json"], data)
        assert rc == 0 and pg2["chunk"]["has_more"] is False
        # Verify full concatenation matches exact original text
        assert pg1["expanded"] + pg2["expanded"] == (vault / "pages" / "Checklist.md").read_text(encoding="utf-8").replace("\r\n", "\n")

        # 8. read-batch --max-chars + --cursor multi-page iteration
        rc, bp1 = _cli(["read-batch", "--pages", "Watering", "Drainage", "Checklist", "--mode", "deep", "--max-chars", "220", "--compact", "--json"], data)
        assert rc == 0 and bp1["has_more"] is True and bp1["next_cursor"]
        rc, bp2 = _cli(["read-batch", "--pages", "Watering", "Drainage", "Checklist", "--mode", "deep", "--max-chars", "5000", "--cursor", bp1["next_cursor"], "--compact", "--json"], data)
        assert rc == 0 and not bp2.get("has_more")

        # 9. read-batch --read-only does NOT write coverage cache!
        cov_file.unlink(missing_ok=True)
        rc, _ = _cli(["read-batch", "--pages", "Watering", "--mode", "incremental", "--read-only", "--compact", "--json"], data)
        assert rc == 0 and not cov_file.exists()

        # 10. Revocation immediately prunes coverage cache!
        _cli(["read-batch", "--pages", "Drainage", "--mode", "deep", "--compact", "--json"], data)
        assert "Drainage" in cov_file.read_text(encoding="utf-8")
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        rc, rev_rb = _cli(["read-batch", "--pages", "Watering", "Drainage", "--mode", "deep", "--compact", "--json"], data)
        assert rc == 0
        assert "add gravel" not in json.dumps(rev_rb)
        assert "Drainage" not in cov_file.read_text(encoding="utf-8")

        # 11. Single-call resume --mode daily --with-handoff (read-only!)
        rc_ts, _ = _cli(["task-save", "--task-id", "t-handoff", "--agent", "codex", "--goal", "Test handoff", "--completed", "Watering", "--pending", "Checklist", "--next-step", "Read Checklist", "--json"], data)
        assert rc_ts == 0
        rc, ho = _cli(["resume", "--mode", "daily", "--with-handoff", "--query", "soil", "--json"], data)
        assert rc == 0 and ho["ok"] is True and ho["mode"] == "handoff"
        assert ho["env"]["version"] == LINDY_VERSION
        assert ho["active_task"]["goal"] == "Test handoff"
        assert "resume" in ho and "key_items" in ho

        # 12. Uninitialized dir read-only check on read-batch & read (H2: zero cache/ writes!)
        uninit = tmp / "uninit"
        rc, _ = _cli(["read-batch", "--pages", "Watering", "--mode", "overview", "--read-only", "--compact", "--json"], uninit)
        assert not (uninit / "state.db").exists() and not (uninit / "cache").exists()
        # H2 also on `read --read-only` against existing vault with deleted cache
        pi_cache = data / "cache" / f"page_index_{gid}.json"
        pi_cache.unlink(missing_ok=True)
        rc, _ = _cli(["read", "--page", "Watering", "--read-only", "--no-expand", "--compact", "--json"], data)
        assert rc == 0 and not pi_cache.exists(), "H2: read --read-only must not write page_index cache"
        rc, _ = _cli(["read-batch", "--pages", "Watering", "--mode", "overview", "--read-only", "--compact", "--json"], data)
        assert rc == 0 and not pi_cache.exists(), "H2: read-batch --read-only must not write page_index cache"

        # 13. H1: denied page before large authorized page must NOT infinite-loop next_cursor="0:0"
        rc, h1 = _cli(["read-batch", "--pages", "SecretExcluded", "LongLog", "--mode", "deep", "--max-chars", "150", "--compact", "--json"], data)
        assert rc == 0 and h1.get("next_cursor") != "0:0", f"H1 cursor loop: {h1}"
        assert any(r.get("page") == "LongLog" for r in h1["results"])

        # 14. H3: partial_refs MUST NOT poison coverage cache as complete/unchanged_skip!
        (vault / "pages" / "RefFail.md").write_text("- Needs ((deadbeef-0000-0000-0000-000000000001))\n", encoding="utf-8")
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog", "RefFail"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        rc, pr1 = _cli(["read-batch", "--pages", "RefFail", "--mode", "incremental", "--expand", "--compact", "--json"], data)
        assert rc == 0 and pr1["results"][0]["completeness"] == "partial_refs"
        rc, pr2 = _cli(["read-batch", "--pages", "RefFail", "--mode", "incremental", "--expand", "--compact", "--json"], data)
        assert rc == 0 and pr2["results"][0]["completeness"] != "unchanged_skip", f"H3 poisoned cache: {pr2}"

        # 15. M6: resume --with-handoff on uninitialized dir (graph registered, no state.db yet) returns mode=handoff with env
        uninit_g = tmp / "uninit_g"
        uninit_g.mkdir(parents=True, exist_ok=True)
        shutil.copy2(data / "graphs.json", uninit_g / "graphs.json")
        rc, hu = _cli(["resume", "--mode", "daily", "--with-handoff", "--json"], uninit_g)
        assert rc == 0 and hu["mode"] == "handoff" and hu["initialized"] is False and "env" in hu and "path_exists" in hu["env"]
        assert "path_exists" in ho["env"] and "available" in ho["env"]

        # 16. M2 & L1: discover_depth=1 ignores code-fenced [[FakeLink]] & --expand matches uppercase UUID
        (vault / "pages" / "CodeRef.md").write_text(
            "```python\n# [[FakeInCodeBlock]]\n```\n- Real link: ((11111111-2222-3333-4444-555555555555))\n- Upper: ((AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE))\n",
            encoding="utf-8",
        )
        (vault / "pages" / "Watering.md").write_text(
            (vault / "pages" / "Watering.md").read_text(encoding="utf-8") + "\n- Target upper\n  id:: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n",
            encoding="utf-8",
        )
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog", "RefFail", "CodeRef", "FakeInCodeBlock"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        _cli(["scan", "--json"], data)
        rc, m2 = _cli(["read-batch", "--pages", "CodeRef", "--mode", "deep", "--discover-depth", "1", "--expand", "--compact", "--json"], data)
        assert rc == 0
        assert "FakeInCodeBlock" not in (m2.get("discovered_1hop_pages") or []), f"M2 leaked code-block link: {m2}"
        assert "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" in (m2.get("shared_blocks") or {}), f"L1 uppercase UUID miss: {m2}"

        # 17. v0.6.1 reliability: skip_warning (no distilled knowledge), goal_changed_reread, --force-full, --coverage-status
        rc, cs0 = _cli(["read-batch", "--pages", "CodeRef", "--coverage-status", "--json"], data)
        assert rc == 0 and cs0["mode"] == "coverage_status" and cs0["pages"][0]["cached"] is True
        rc, sk1 = _cli(["read-batch", "--pages", "CodeRef", "--mode", "incremental", "--compact", "--json"], data)
        assert rc == 0 and sk1["results"][0]["completeness"] == "unchanged_skip" and sk1["results"][0].get("skip_warning"), f"missing skip_warning: {sk1}"
        rc, gc1 = _cli(["read-batch", "--pages", "CodeRef", "--mode", "incremental", "--goal", "check drainage exception", "--compact", "--json"], data)
        assert rc == 0 and gc1["results"][0].get("diff_mode") == "goal_changed_reread" and "text" in gc1["results"][0], f"goal change failed: {gc1}"
        rc, ff1 = _cli(["read-batch", "--pages", "CodeRef", "--mode", "incremental", "--force-full", "--compact", "--json"], data)
        assert rc == 0 and "text" in ff1["results"][0] and ff1["results"][0]["completeness"] == "primary_only"

        # 18. v0.6.1 reliability: sensitive edit signals (negation/number/date) & reverify_image_relation + usage_contexts
        (vault / "pages" / "ImgFlip.md").write_text(
            "- # ImgFlip\n  - Caption: dry soil\n  - ![soil](../assets/soil.png)\n",
            encoding="utf-8",
        )
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog", "RefFail", "CodeRef", "ImgFlip"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        _cli(["scan", "--json"], data)
        _, r_if = _cli(["read", "--page", "ImgFlip", "--no-expand", "--json"], data)
        _, ih_if = _cli(["image-hash", "--page", "ImgFlip", "--path", "../assets/soil.png", "--json"], data)
        _cli(["ingest", "--topic", "ImgT", "--title", "ImgRule", "--content", "Dry soil pic.", "--kind", "candidate", "--source-page", "ImgFlip", "--source-fp", r_if["primary_fingerprint"], "--image-evidence-json", json.dumps([{"source_page": "ImgFlip", "path": "../assets/soil.png", "sha256": ih_if["content_hash"]}]), "--json"], data)
        # Prime coverage for LongLog with baseline, then edit with negation + number/date!
        _cli(["read-batch", "--pages", "LongLog", "ImgFlip", "--mode", "incremental", "--compact", "--json"], data)
        ll2 = vault / "pages" / "LongLog.md"
        orig_ll2 = ll2.read_text(encoding="utf-8")
        ll2.write_text(orig_ll2.replace("Section 25: normal observation temp 22C humidity 55%.", "Section 25: Do NOT repeat; wait 48 hours (2026-12-26)."), encoding="utf-8")
        rc, se = _cli(["read-batch", "--pages", "LongLog", "--mode", "incremental", "--compact", "--json"], data)
        rse = se["results"][0]
        assert rc == 0 and rse.get("recheck_required") is True and "negation_or_correction" in (rse.get("sensitive_signals") or [])
        ll2.write_text(orig_ll2, encoding="utf-8")
        # Flip caption around unchanged image -> must set reverify_image_relation!
        (vault / "pages" / "ImgFlip.md").write_text("- # ImgFlip\n  - Caption: WET ROOT ROT (opposite!)\n  - ![soil](../assets/soil.png)\n", encoding="utf-8")
        rc, ir = _cli(["read-batch", "--pages", "ImgFlip", "--mode", "incremental", "--compact", "--json"], data)
        assert rc == 0 and ir["results"][0].get("reverify_image_relation") is True, f"missing reverify_image_relation: {ir}"

        # 19. v0.6.1 reliability: shared_blocks preserves usage_contexts & revoked key pruned immediately on next call
        (vault / "pages" / "Ctx1.md").write_text("- Winter dormancy\n  - ((11111111-2222-3333-4444-555555555555))\n", encoding="utf-8")
        (vault / "pages" / "Ctx2.md").write_text("- Summer heatwave\n  - ((11111111-2222-3333-4444-555555555555))\n", encoding="utf-8")
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog", "RefFail", "CodeRef", "ImgFlip", "Ctx1", "Ctx2"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        _cli(["scan", "--json"], data)
        rc, uc = _cli(["read-batch", "--pages", "Ctx1", "Ctx2", "--mode", "deep", "--expand", "--compact", "--json"], data)
        uctxs = uc["shared_blocks"]["11111111-2222-3333-4444-555555555555"].get("usage_contexts", {})
        assert "Winter" in uctxs.get("Ctx1", "") and "Summer" in uctxs.get("Ctx2", ""), f"missing usage_contexts: {uctxs}"
        # Revoke Ctx1 -> next incremental call MUST prune Ctx1 from coverage cache on disk!
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog", "RefFail", "CodeRef", "ImgFlip", "Ctx2"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage", "Ctx1"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        _cli(["read-batch", "--pages", "Ctx1", "Ctx2", "--mode", "incremental", "--compact", "--json"], data)
        assert "Ctx1" not in json.loads(cov_file.read_text(encoding="utf-8"))["pages"]

        # 20. v0.6.1 reliability: partial chunk on a brand-new page MUST NOT persist complete=True
        (vault / "pages" / "BrandNewLong.md").write_text("\n".join(f"- Line {i}: detailed note text." for i in range(40)) + "\n", encoding="utf-8")
        rules_p.write_text(json.dumps({
            "core_pages": ["Watering"],
            "progressive_pages": ["Checklist", "LongLog", "RefFail", "CodeRef", "ImgFlip", "Ctx2", "BrandNewLong"],
            "reference_pages": [],
            "catalog_only_pages": ["RestrictedPage", "TargetCatOnly", "Drainage", "Ctx1"],
            "exclude_pages": ["SecretExcluded"],
            "exclude_prefixes": [],
        }), encoding="utf-8")
        _cli(["rules-set", "--rules", str(rules_p), "--json"], data)
        rc, bn = _cli(["read-batch", "--pages", "BrandNewLong", "--mode", "deep", "--max-chars", "180", "--compact", "--json"], data)
        assert rc == 0 and bn["results"][0]["completeness"] == "partial_chunk" and bn.get("has_more") is True
        assert "BrandNewLong" not in json.loads(cov_file.read_text(encoding="utf-8"))["pages"]

        print("PASS: test_v060_research_prep (20/20 assertions)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_all()
