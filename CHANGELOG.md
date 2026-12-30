[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# Changelog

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
