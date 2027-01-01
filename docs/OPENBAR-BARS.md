[English](OPENBAR-BARS.md) · [简体中文](OPENBAR-BARS.zh-CN.md)

# OpenBar Bar Compactor & Objective Metrics (`tools/openbar_bars.py`)

> **Boundary**: Optional, stateless, read-only companion CLI for **on-demand exact market numbers**.
> - **Visual-first rule**: Routine chart checks should use [`tools/window_capture/cli.py`](WINDOW-CAPTURE.md) alone—do **not** invoke this tool unless exact numbers, objective ratios, batch multi-pane data, or verification are actually needed.
> - **Decoupled**: Zero dependency on `tools/window_capture/`, `lindy_assistant/` core, or OpenBar MCP.
> - **Zero pip deps / zero daemon / zero persistent cache**: Pure Python 3.10+ stdlib. Exits immediately after printing compact output.

---

## 1. Security & Replay-Safety Rules

1. **Loopback-only HTTP**: Accepts only `http://127.0.0.1`, `localhost`, or `::1` via `--base-url` or `OPENBAR_API_BASE` (default `http://127.0.0.1:19836`). Rejects non-loopback hosts and embedded credentials.
2. **Read-only tool allowlist**: Calls only `replay_state`, `chart_state`, `chart_list`, `chart_bars`, and `history_bars`. Never calls write, trade, account, order, or alert endpoints. Never switches UI panes.
3. **Auth hygiene**: Optional Bearer token is read solely from `OPENBAR_API_KEY` env var and is never printed or logged.
4. **Fail-closed replay protection**:
   - Every invocation queries `replay_state` **first**; unreachable/malformed responses abort immediately.
   - During replay (`active: true`):
     - Requires a valid integer `until` cutoff (`replay_anchor_unavailable` otherwise).
     - Never reads `chart_state.lastPrice` (documented to leak live prices during replay).
     - Active chart uses `chart_bars`, then double-checks no returned bar opens past `until`.
     - Non-active panes / explicit `--symbol` + `--interval` / `--all-panes` pass `end <= until` to `history_bars` **and strictly exclude any bar whose interval window spans past `until`** (e.g., a 30m bar `10:00–10:30` when replay is at `10:15`), preventing future H/L/C/V leakage.
   - Batch mode (`--all-panes`) queries `replay_state` **before and after** fetching all panes; if `active`, `until`, or open panes change mid-batch, it aborts with `context_changed_during_batch`.

---

## 2. Modes & Commands

```powershell
# Compact lossless CSV (active chart, default limit=20)
python "<REPO_ROOT>/tools/openbar_bars.py" --mode csv --limit 20

# Objective bar anatomy summary (zero trading signals, zero EMA approx)
python "<REPO_ROOT>/tools/openbar_bars.py" --mode summary --rvol-window 20

# Explicit symbol/interval or multi-pane batch (no UI pane switching)
python "<REPO_ROOT>/tools/openbar_bars.py" --symbol BTCUSDT --interval 5m --limit 10 --mode csv
python "<REPO_ROOT>/tools/openbar_bars.py" --all-panes --limit 5 --mode csv

# Historical time range (Unix ms or ISO 8601 with timezone)
python "<REPO_ROOT>/tools/openbar_bars.py" --symbol BTCUSDT --interval 30m --start 2027-01-01T00:00:00+08:00 --limit 50 --mode csv

# Machine-readable JSON output
python "<REPO_ROOT>/tools/openbar_bars.py" --mode json --limit 10
```

---

## 3. Data & Objective Metrics Guarantees

- **Lossless precision**: Preserves original decimal digits of `O,H,L,C,V` (never forces 2-decimal rounding).
- **Explicit provenance**: Header records `symbol`, `interval`, `src`, `tz`, `n`, `truncated`, `replay`, `last_state`, and optional `replay_until`. Never claims "last N bars" equals "currently visible on screen".
- **No public 140-bar cap**: Default `--limit` is `20` (legal range `1..5000`). Personal upper limits belong in out-of-repo `<DATA_ROOT>/USER_TOOLS.md`.
- **Objective math only (`--mode summary`)**: `range`, `body`, `upper_wick`, `lower_wick`, `body_pct`, `close_pos_pct`, `window_high`, `window_low`, `avg_vol_closed`, and `rvol` against prior `N` **closed** bars.
  - Zero-range bars return `body_pct: null`, `close_pos_pct: null`.
  - Zero/missing volume or insufficient baseline handles `null` honestly with `rvol_sample_n`.
  - Unclosed/unknown last bars set `rvol: null` and `rvol_comparable: false` (never compares partial live volume directly against full closed bars).
  - `elapsed_pct` is computed **only** for known 24/7 continuous crypto pairs on fixed numeric intervals (`s/m/h/d`). Futures with lunch breaks/night sessions (e.g., `DCE:`, `SHFE:`, `CZCE:`, `INE:`, `CFFEX:`), equities, and variable-duration intervals return `elapsed_pct: null` (`elapsed_basis: "unknown_session_schedule"`).

---

## 4. Failure & Degradation

If OpenBar is closed, Local API is disabled, or a request times out, the CLI exits non-zero with a structured error (`openbar_unreachable`, `openbar_http_error`, `malformed_response`, `replay_anchor_unavailable`, `context_changed_during_batch`, `non_loopback_forbidden`). It never auto-starts OpenBar, modifies settings, or falls back silently to live data.
