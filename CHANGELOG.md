[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# Changelog

## v0.11.0

- **Personal Knowledge Association & Application** (cross-domain, cross-agent, pure Python stdlib, `schema v11` unchanged, zero new mandatory dependencies).
- Added opt-in context enrichment (`recall --id <ID...> --with-context [--max-neighbors 5] [--max-context-chars 1600]`): inherits Logseq/Tine outline parents (`parent_line_no` + `src_line`/`src_block_id`) and Markdown `heading_path`, returns live-authorized 1-hop neighbors with adaptive hub filtering, honestly falls back on large pages without block IDs (`page_only_no_block_id`), deduplicates shared neighbors across items, and reports `base_chars`, `context_chars`, `returned_chars_total`, and `context_truncated` inside `budget`.
- Added ultra-compact domain map & actionable user thinking anchors (`recall --topic <T> --nav --brief`): separates `knowledge_map` (`trunks`/`corrections`/`gaps`) from `thinking_anchors` enriched with verified `when`/`limit`/`how` clauses (excludes AI candidate inferences; single-pass link loading).
- Added cross-source concept links sidecar (`<data_root>/concept_links/<graph_id>.json`) with `link-set`, `link-list`, and `link-remove` CLI commands, directional incoming role views (`rel_view`, e.g., `counterexample_of`, `limit_of`, `correction_of`), live bidirectional permission checks, corrupt/mismatched `graph_id` overwrite refusal, and full `backup.py` export/verify/restore support (backward-compatible with older backups).
- Added optional, domain-neutral `priority_prefs` (`item_priorities`, direct authorized `source_block` markers, block `tags`, damped immediate parent marker, neutral review-only tags, bounded re-ranking with `manual_correction` supremacy, and pre-truncation pool) plus read-only on-demand `priority-discover` candidate marker scanning (never writes weights automatically).
- Added conservative, non-self-reinforcing structural importance hints (excludes retracted/stale/superseded/revoked items, ignores retrieval counts/recency/`ai_candidate` links, and collapses unverified `__dialogue__` links into a single conservative bucket).
- Tightened `LindyAssistant/SKILL.md` routing and stop discipline, and added `LEARNING_GUIDE` §13 (observable `phenomenon_cue` quality, optional research-process notes, six-dimension importance discipline, and grounded pushback).

## v0.10.0

- Added optional, zero-dependency Windows background window capture CLI (`tools/window_capture/cli.py`, Win32 `PrintWindow` + built-in `gdiplus.dll`) supporting single-shot multi-pane OpenBar composite screenshots (`standard` 1920 PNG, `hd` 2560 PNG, `raw`, and native-pixel `region` crop) without changing focus, cursor, clipboard, or window state. No desktop-capture fallback; returns `platform_unsupported` on non-Windows hosts.
- Added compact low-token capture output by default (~303 chars vs. ~931 chars with `--verbose`), opportunistic TTL temp cleanup (default 120 min, no background daemon), local pre-scale privacy masking (`--mask`, `--privacy-config`), and fail-closed `--privacy-profile chart-only` guard. Masks do not auto-detect all sensitive UI.
- Added optional, stateless, read-only OpenBar market-bar CLI (`tools/openbar_bars.py`, pure stdlib, loopback-only bypassing system proxies) with lossless decimal compact CSV, objective bar anatomy metrics (no trading signals, no approximate EMA, `null` `elapsed_pct` for non-24/7 sessions), and fail-closed replay boundary guards (including excluding in-progress higher-timeframe bars spanning past `replay.until`).
- Updated `LindyAssistant/SKILL.md` with a concise visual-first routing rule so routine chart checks go straight to one screenshot and image read without unnecessary DB `scan`, recall, or OpenBar API calls.
- Schema remains `v11`; zero changes to `lindy_assistant/` core, zero new mandatory dependencies.

## v0.9.0

- Added topic-based semantic navigation (`recall --nav` / `--overview --topic`) with experience series, branch counts, deduplicated summaries, 1-hop authorized related topics, and 3-layer topic-scoped learning boundaries (`evidence` / `gaps` / `understanding: unverified_by_program`), keeping simple single-point lookups lightweight.
- Added bounded, live-permission-filtered bidirectional evolution tracing (`recall --id <ID...> --trace-chain [--max-hops]`) with `queried`/`chain_tail` distinctions, cycle safety, and silent stops at restricted nodes (zero side-channel leak).
- Added explicit read-only historical recall (`recall --include-superseded`) returning authorized `status='superseded'` items in a separate `superseded` partition without reviving or mixing them into active results.
- Hardened QuickKV data-root isolation across `qkv-search` (new `--quickkv-data-root` and `--mode` flags, honoring `structured_research/config.json`), `tool-status --deep`, and `structured/quickkv_client.py` with fail-closed validation and response `profile.root` verification to prevent unintended fallback to an active desktop instance.
- Fixed `checkpoint_pending_overlap`, cross-topic `read_coverage_pages_known`, stale `primary_fp` checks, prefix-collision disambiguation on `--trace-chain`, and unenabled-graph `structured_evidence` sidecar exposure. No schema migration (`v11`), no new core dependencies.

## v0.8.1

- Report parent-chain truncation and withhold incomplete statistics and comparisons.
- Bind capture verification to the current event node and lineage.
- Separate match ratios from classified success rates.

## v0.8.0

- Added opt-in structured research with native QuickKV templates, Markdown capture, Lindy Engine queries and sidecar evidence links.
- Hardened scope, denominators, event identity, read-back and index freshness. The core store remains on schema v11.
