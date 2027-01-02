[English](EXTERNAL-TOOLS.md) · [简体中文](EXTERNAL-TOOLS.zh-CN.md)

# External Tools & Official Sources

> **Core rule**: Lindy Assistant only **requires Python 3.10+ and its built-in SQLite**. Everything else is an **optional enhancement**. With zero external tools configured, `doctor --json` still exits `0` with `"ok": true`.

## 1. Tool Matrix

| Tool | Tier | License / Availability | Official Source | Platforms | Network / Egress |
|---|---|---|---|---|---|
| **Python 3.10+** | **Required** | Open source | [python.org/downloads](https://www.python.org/downloads/) | Windows / macOS / Linux | Local runtime |
| **SQLite (`sqlite3`)** | **Required** | Public domain | [sqlite.org](https://www.sqlite.org/) (bundled with Python) | Cross-platform | Local file DB |
| **Git** | **Optional** (clone/update) | Open source | [git-scm.com](https://git-scm.com/) (not needed for ZIP installs) | Cross-platform | Only on fetch/push |
| **Tine** (Logseq-compatible desktop/CLI) | **Optional** | Open source (`AGPL-3.0`) | [github.com/martinkoutecky/tine](https://github.com/martinkoutecky/tine) · [Releases](https://github.com/martinkoutecky/tine/releases) | Desktop & mobile (see upstream) | Local-first; check upstream docs |
| **Caelune / Caelune-MCP** | **Optional** | Open source (`MIT`) | [github.com/EllisMorrow/Caelune](https://github.com/EllisMorrow/Caelune) | Windows desktop + read-only MCP Server | Local index; check upstream for first-run model download |
| **QuickKV** | **Optional** | Open source (`MIT`) | [github.com/EllisMorrow/QuickKV](https://github.com/EllisMorrow/QuickKV) | Windows (see upstream) | Local IPC / glossary |
| **Custom research CLI** (compat slot `lindy_engine`) | **Optional** | User-supplied | No public download (reserved compat slot) | Environment-dependent | Zero impact when unconfigured |

## 2. Integration, Verification & Fallback

### Tine (`tine`)
- **Wired in CLI**: Read-only `tine` CLI (`tine.cli/1`) for `page show` (`read --reader tine` / `auto` fallback) and `tine-doctor`.
- **Available upstream (orchestrate directly as needed)**: `search`, `query` (incl. `--tql`), `refs [--block]`, `block show`, `journal`, `page current`, `pages`.
- **Setup**: `tool-locate --tool tine` → `tool-set --tool tine --path "<TINE_EXE>"` → `tool-status --deep`.
- **Fallback**: `read --reader auto` falls back to local Markdown (desktop handle inheritance can cause `tine-doctor` to time out after 5s without breaking `page show` or fallback).

### Caelune / Caelune-MCP (`caelune`)
- **Wired in CLI**: `graph-list --discover --probe-caelune` calls read-only `cli status --json` to detect indexed graphs (cold start may take tens of seconds).
- **Available upstream (orchestrate directly as needed)**: stdio MCP Server + read-only CLI (`cli query --mode hybrid|lexical --family markdown|pdf|tika --threshold --directory --document-id`, `cli find`, `cli read <ref> --before/--after`).
- **Setup**: `tool-set --tool caelune --path "<CAELUNE_MCP_EXE>"` → `tool-status`.
- **Fallback**: Register graph paths directly via `graph-add`.

### QuickKV (`quickkv`)
- **Wired in CLI**: `qkv-search --query <TERM>` (enforces `--read-only --json`) for personal abbreviations, aliases, and key-value definitions.
- **Setup**: `tool-set --tool quickkv --path "<QUICKKV_EXE>"` → `tool-status --deep` → `qkv-search --query "<TERM>"`.
- **Fallback**: Returns `quickkv_unavailable` with no core impact; configure `query_aliases` in `<data_root>/config.json` instead.

### Custom Research CLI (Compat Slot `lindy_engine`)
- Reserved `lindy_engine_root` slot for user-owned matrix/KV/regex research CLIs. Omitted from `config.example.json`; zero impact when absent. Declare usage conventions in an out-of-repo `USER_TOOLS.md`.

## 3. Diagnostic Output

With no `config.json` and zero optional tools installed, `doctor --json` exits `0` with `"ok": true` and reports each unconfigured tool as `"configured": false, "available": false` (never as a failed Lindy Assistant install).

## 4. External Tool Authorization Rules (Mandatory)

> [!IMPORTANT]
> **Lindy Assistant scope rules do NOT constrain external Tine, Caelune, QuickKV, or third-party MCP/CLIs.** "Read-only" does **not** mean authorized to read all private data.

Before calling any external tool, the host agent must:
1. **Confirm scope**: Match the target tool's search scope against the pages/directories authorized for the task.
2. **Constrain before querying**: Pass directory, document ID, graph, or family filters (e.g., `--document-id`, `--directory`, `--family`).
3. **Never filter after full-store retrieval**: Do not pull everything and ask the model to ignore restricted hits.
4. **Zero restricted leakage**: Keep unauthorized bodies, titles, snippets, and attachments out of model context and derived files.
5. **Fall back or pause**: If a tool cannot restrict scope reliably, use Lindy Assistant's controlled `read`/`read-batch` or pause for approval.
6. **Respect scope in aggregates**: Frequency counts and cross-tabs must also stay within authorized scope.
7. **Avoid double counting**: Multiple tools hitting the same source document or event count as one evidence source.

## 5. Note Format Compatibility & File Maintenance

| Note Layout | Supported | Limits |
|---|---|---|
| **Logseq / Tine graph** | Subdir page locator, ambiguous-page block, `[[Page]]` links, `id::` block UUIDs, block refs/embeds, Logseq image paths | Read-only CLI/file access; desktop handle inheritance may trigger `tine-doctor` 5s timeout (`status --deep` performs layered `--version` + `doctor` + lightweight `refs` capability probe and reports `tine.cli/1` fallback `source_status` cleanly) |
| **Plain Markdown (inside a graph)** | Only `.md` files under `<GRAPH_DIR>/pages/` or `<GRAPH_DIR>/journals/` (nested subdirs, spaces, non-ASCII names, headings, standard Markdown images, content fingerprints) | Flat arbitrary folders (e.g., `Notes/`) are not supported; never invent `--source-block-id` without Logseq UUIDs |
| **External PDFs / papers / web pages** | Search/read via external tools like Caelune-MCP within authorized scope | Storage still requires a valid graph source page; `external_reference` cannot bind standalone external files |

- **Whole-graph move**: Run `graph-relocate --name <NAME> --path <NEW_DIR>` and `scan --recheck-images` (do not blindly add `--force` on `identity_mismatch`).
- **Page rename / split / move**: Preserve `id::` UUIDs, then run `scan` to detect missing old sources and new pages (new pages default to `catalog_only` until explicitly authorized).

## 6. Third-Party Licenses

External tools (e.g., Tine `AGPL-3.0`, Caelune `MIT`, QuickKV `MIT`) are not bundled in this repository; follow each project's own license when installing and using them.
