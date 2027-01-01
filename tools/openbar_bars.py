"""Optional stateless, read-only OpenBar market-bar compactor & objective metrics CLI.

Pure Python 3.10+ stdlib (zero pip deps, zero MCP server, zero daemon, zero persistent cache).
Completely decoupled from `tools/window_capture/` and `lindy_assistant/` core.

Security & Replay Safety:
- Connects ONLY to loopback HTTP origins (`127.0.0.1`, `localhost`, `::1`).
- Calls ONLY an explicit allowlist of read-only OpenBar tool endpoints.
- Never switches UI panes, modifies OpenBar state, or reads account/order endpoints.
- Never reads `chart_state.lastPrice` during replay.
- Always checks `replay_state` FIRST (fail-closed) and prevents `history_bars` future leakage,
  including excluding in-progress higher-timeframe bars whose close exceeds `replay.until`.
- Preserves exact raw price/volume decimal precision (no lossy rounding).
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

__version__ = "0.1.0"

DEFAULT_BASE_URL = "http://127.0.0.1:19836"
DEFAULT_TIMEOUT_S = 8.0
DEFAULT_LIMIT = 20
DEFAULT_RVOL_WINDOW = 20
MAX_LIMIT = 5000

READONLY_TOOLS = frozenset({"replay_state", "chart_state", "chart_list", "chart_bars", "history_bars"})

# Exchanges / prefixes with known trading breaks, lunch sessions, holidays, or non-24/7 schedules.
_NON_24X7_PREFIXES = (
    "DCE:",
    "SHFE:",
    "CZCE:",
    "INE:",
    "CFFEX:",
    "GFEX:",
    "SSE:",
    "SZSE:",
    "BSE:",
    "HKEX:",
    "HK:",
    "NASDAQ:",
    "NYSE:",
    "AMEX:",
    "ARCA:",
    "TSX:",
    "TSE:",
    "TWSE:",
    "TPEX:",
    "GPW:",
    "DSEBD:",
    "CME:",
    "COMEX:",
    "NYMEX:",
    "CBOT:",
    "ICE:",
    "OANDA:",
    "BIQUOTE:",
    "HIST:",
)

_CRYPTO_24X7_EXCHANGES = frozenset({"BINANCE", "BYBIT", "OKX", "BITGET", "GATE", "MEXC", "COINBASE", "KRAKEN"})
_FIXED_INTERVAL_RE = re.compile(r"^(\d+)([smhdw])$")
_INTERVAL_UNIT_MS = {
    "s": 1_000,
    "m": 60_000,
    "h": 3_600_000,
    "d": 86_400_000,
    "w": 604_800_000,
}


class BarToolError(RuntimeError):
    """Structured error carrying a machine-readable code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def validate_loopback_base_url(url: str) -> str:
    """Allow strictly loopback http:// origins so market queries never egress off-host."""
    raw = (url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http"}:
        raise BarToolError("invalid_base_url", f"Only local http:// loopback URLs are allowed (got scheme '{parsed.scheme}').")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise BarToolError("invalid_base_url", "Missing host in base URL.")
    is_loopback = host == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise BarToolError(
            "non_loopback_forbidden",
            f"Refusing non-loopback OpenBar API host '{host}'. This tool only talks to localhost.",
        )
    if parsed.username or parsed.password:
        raise BarToolError("invalid_base_url", "Credentials embedded in base URL are forbidden.")
    return f"{parsed.scheme}://{parsed.netloc}"


def interval_to_ms(interval: str) -> int | None:
    """Return fixed duration in ms for standard numeric intervals (s/m/h/d/w), else None."""
    m = _FIXED_INTERVAL_RE.match((interval or "").strip())
    if not m:
        return None
    count = int(m.group(1))
    unit = m.group(2)
    if count <= 0:
        return None
    return count * _INTERVAL_UNIT_MS[unit]


def is_known_24x7_continuous(symbol: str, interval: str) -> bool:
    """Conservatively check whether elapsed_pct can be computed without session-break distortion."""
    sym_u = (symbol or "").strip().upper()
    if not sym_u:
        return False
    for prefix in _NON_24X7_PREFIXES:
        if sym_u.startswith(prefix):
            return False
    if ":" in sym_u:
        exch = sym_u.split(":", 1)[0]
        if exch not in _CRYPTO_24X7_EXCHANGES:
            return False
    dur = interval_to_ms(interval)
    if dur is None or interval.strip().endswith(("w", "M")):
        return False
    return True


def parse_time_arg(raw: str | None) -> int | None:
    """Parse Unix ms integer or ISO 8601 datetime string into Unix ms."""
    if raw is None or not str(raw).strip():
        return None
    s = str(raw).strip()
    if re.fullmatch(r"\d+", s):
        val = int(s)
        if val <= 0:
            raise BarToolError("invalid_time", f"Timestamp must be positive: {s}")
        return val
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            raise BarToolError("invalid_time", f"ISO timestamp must include timezone offset: {s}")
        return int(dt.timestamp() * 1000)
    except ValueError as exc:
        raise BarToolError("invalid_time", f"Cannot parse time '{s}' (use Unix ms or ISO 8601 with TZ).") from exc


def format_exact_num(val: Any) -> str:
    """Format a number losslessly in plain decimal form (no rounding, no scientific notation)."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        s = format(Decimal(str(val)), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s or "0"
    return str(val)


def format_ts(ms: int, tz: timezone, *, include_date: bool = True) -> str:
    dt = datetime.fromtimestamp(ms / 1000.0, tz=tz)
    return dt.strftime("%m-%d %H:%M") if include_date else dt.strftime("%H:%M")


def parse_tz_offset(raw: str) -> tuple[timezone, str]:
    """Parse simple UTC±HH[:MM] or 'local' timezone label."""
    s = (raw or "local").strip()
    if s.lower() == "local":
        now_tz = datetime.now().astimezone().tzinfo
        offset = now_tz.utcoffset(datetime.now()) if now_tz else timedelta(0)
        offset = offset or timedelta(0)
        total_min = int(offset.total_seconds() // 60)
        sign = "+" if total_min >= 0 else "-"
        hh, mm = divmod(abs(total_min), 60)
        label = f"UTC{sign}{hh}" if mm == 0 else f"UTC{sign}{hh}:{mm:02d}"
        return timezone(offset), label
    m = re.fullmatch(r"UTC([+-])(\d{1,2})(?::?(\d{2}))?", s, re.IGNORECASE)
    if not m:
        raise BarToolError("invalid_timezone", f"Unsupported timezone '{raw}'. Use 'local', 'UTC+8', 'UTC+0', etc.")
    sign = 1 if m.group(1) == "+" else -1
    hh = int(m.group(2))
    mm = int(m.group(3) or 0)
    if hh > 14 or mm >= 60:
        raise BarToolError("invalid_timezone", f"Timezone offset out of range: '{raw}'.")
    label = f"UTC{m.group(1)}{hh}" if mm == 0 else f"UTC{m.group(1)}{hh}:{mm:02d}"
    return timezone(timedelta(hours=sign * hh, minutes=sign * mm)), label


class OpenBarReadOnlyClient:
    """Minimal loopback-only client over OpenBar's shared `/api/tools/{name}` HTTP endpoints."""

    def __init__(self, base_url: str, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self.base_url = validate_loopback_base_url(base_url)
        self.timeout_s = max(0.5, float(timeout_s))
        # Read optional API key from env only; never printed or included in errors.
        self._api_key = os.environ.get("OPENBAR_API_KEY", "").strip()

        # Bypass system/env HTTP proxies so loopback traffic never routes through an external proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if name not in READONLY_TOOLS:
            raise BarToolError("tool_not_allowed", f"Refusing non-allowlisted OpenBar tool '{name}'.")
        url = f"{self.base_url}/api/tools/{name}"
        body = json.dumps(arguments or {}, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with self._opener.open(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            msg = f"OpenBar HTTP {exc.code} on {name}"
            raise BarToolError("openbar_http_error", msg, {"status": exc.code, "tool": name}) from exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            raise BarToolError(
                "openbar_unreachable",
                f"Cannot reach local OpenBar API at {self.base_url} ({type(exc).__name__}). "
                "Verify OpenBar is running and Local API is enabled.",
            ) from exc
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BarToolError("malformed_response", f"OpenBar returned invalid JSON for {name}.") from exc
        if not isinstance(parsed, dict):
            raise BarToolError("malformed_response", f"OpenBar returned non-object JSON for {name}.")
        if parsed.get("error"):
            err = parsed["error"]
            if isinstance(err, dict):
                raise BarToolError(
                    str(err.get("code") or "openbar_tool_error"),
                    str(err.get("message") or f"OpenBar tool {name} returned an error."),
                    {"tool": name},
                )
            raise BarToolError("openbar_tool_error", str(err), {"tool": name})
        return parsed


def _validate_and_normalize_bars(raw_bars: Any) -> list[dict[str, Any]]:
    """Validate OHLCV bar objects strictly; keep original numeric values intact."""
    if not isinstance(raw_bars, list):
        raise BarToolError("malformed_response", "Missing or invalid 'bars' array.")
    out: list[dict[str, Any]] = []
    prev_t: int | None = None
    for idx, b in enumerate(raw_bars):
        if not isinstance(b, dict):
            raise BarToolError("malformed_response", f"Bar at index {idx} is not an object.")
        for k in ("t", "o", "h", "l", "c", "v"):
            if k not in b or b[k] is None or isinstance(b[k], bool):
                raise BarToolError("malformed_response", f"Bar at index {idx} missing valid '{k}'.")
        t_val = b["t"]
        if not isinstance(t_val, int) or t_val <= 0:
            raise BarToolError("invalid_bar_timestamp", f"Bar at index {idx} has invalid timestamp '{t_val}'.")
        if prev_t is not None and t_val <= prev_t:
            raise BarToolError(
                "invalid_bar_order",
                f"Bar timestamps are not strictly ascending at index {idx} ({prev_t} -> {t_val}).",
            )
        prev_t = t_val
        for k in ("o", "h", "l", "c", "v"):
            if not isinstance(b[k], (int, float)):
                raise BarToolError("malformed_response", f"Bar field '{k}' at index {idx} is not numeric.")
        out.append({"t": t_val, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]})
    return out


def _replay_snapshot_key(rep: dict[str, Any]) -> tuple[Any, ...]:
    charts = rep.get("charts") if isinstance(rep.get("charts"), list) else []
    pane_sig = tuple(
        (c.get("id"), c.get("symbol"), c.get("interval"), c.get("role"))
        for c in charts
        if isinstance(c, dict)
    )
    return (bool(rep.get("active")), rep.get("until"), pane_sig)


def _extract_replay_anchor_ms(rep: dict[str, Any]) -> int:
    until = rep.get("until")
    if isinstance(until, int) and until > 0:
        return until
    raise BarToolError(
        "replay_anchor_unavailable",
        "Replay mode is active, but replay_state did not provide a valid integer 'until' boundary. "
        "Refusing to query market bars without a provable cutoff.",
    )


def _assess_last_bar_state(
    bar_open_ms: int,
    symbol: str,
    interval: str,
    now_ms: int,
    *,
    replay_active: bool,
    replay_until_ms: int | None,
) -> tuple[str, float | None, str]:
    """Return (state, elapsed_pct_or_None, elapsed_basis). Never fabricates progress for break sessions."""
    dur = interval_to_ms(interval)
    if replay_active:
        if replay_until_ms is None or dur is None:
            return "unknown", None, "replay_unknown_duration"
        if not is_known_24x7_continuous(symbol, interval):
            if bar_open_ms + dur <= replay_until_ms:
                return "closed", None, "unknown_session_schedule"
            return "unknown", None, "unknown_session_schedule"
        if bar_open_ms + dur <= replay_until_ms:
            return "closed", 100.0, "continuous_24x7_fixed_interval"
        if bar_open_ms <= replay_until_ms < bar_open_ms + dur:
            pct = round(max(0.0, min(100.0, (replay_until_ms - bar_open_ms) / dur * 100.0)), 1)
            return "forming", pct, "continuous_24x7_fixed_interval"
        return "unknown", None, "anomaly_bar_after_anchor"

    if dur is None or not is_known_24x7_continuous(symbol, interval):
        return "unknown", None, "unknown_session_schedule"
    if bar_open_ms + dur <= now_ms:
        return "closed", 100.0, "continuous_24x7_fixed_interval"
    if bar_open_ms <= now_ms < bar_open_ms + dur:
        pct = round(max(0.0, min(100.0, (now_ms - bar_open_ms) / dur * 100.0)), 1)
        return "forming", pct, "continuous_24x7_fixed_interval"
    return "unknown", None, "anomaly_future_bar_open"


def _filter_bars_for_replay_history(
    bars: list[dict[str, Any]],
    interval: str,
    replay_until_ms: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Strictly exclude any history_bars candle that opens after OR spans past replay_until_ms.

    This prevents future H/L/C/V leakage when replay stops mid-bar (e.g. 10:15 inside 10:00-10:30).
    """
    dur = interval_to_ms(interval)
    if dur is None:
        raise BarToolError(
            "replay_unsupported_interval",
            f"Cannot prove closed-bar cutoff for variable-duration interval '{interval}' during replay.",
        )
    safe: list[dict[str, Any]] = []
    dropped_future = 0
    dropped_in_progress = 0
    for b in bars:
        t_open = b["t"]
        if t_open > replay_until_ms:
            dropped_future += 1
            continue
        if t_open + dur > replay_until_ms:
            dropped_in_progress += 1
            continue
        safe.append(b)
    notes: list[str] = []
    if dropped_future:
        notes.append(f"replay_dropped_future_bars:{dropped_future}")
    if dropped_in_progress:
        notes.append(f"replay_in_progress_bar_excluded:{dropped_in_progress}")
    return safe, notes


def fetch_series(
    client: OpenBarReadOnlyClient,
    *,
    symbol: str | None = None,
    interval: str | None = None,
    limit: int = DEFAULT_LIMIT,
    start_ms: int | None = None,
    end_ms: int | None = None,
    replay_state: dict[str, Any] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Fetch one validated OHLCV series respecting replay boundaries without touching UI."""
    if not (1 <= limit <= MAX_LIMIT):
        raise BarToolError("invalid_limit", f"--limit must be between 1 and {MAX_LIMIT}.")
    if start_ms is not None and end_ms is not None and start_ms > end_ms:
        raise BarToolError("invalid_time_range", "--start must be <= --end.")

    rep = replay_state if replay_state is not None else client.call_tool("replay_state", {})
    if not isinstance(rep.get("active"), bool):
        raise BarToolError("replay_state_invalid", "replay_state missing boolean 'active' field.")
    replay_active = bool(rep["active"])
    replay_until_ms = _extract_replay_anchor_ms(rep) if replay_active else None
    ref_now_ms = now_ms if now_ms is not None else int(time.time() * 1000)

    # Guard explicit future query in replay mode
    if replay_active and start_ms is not None and replay_until_ms is not None and start_ms > replay_until_ms:
        raise BarToolError(
            "replay_future_requested",
            f"Requested --start ({start_ms}) is after replay cutoff ({replay_until_ms}).",
        )

    use_active_chart = (symbol is None and interval is None and start_ms is None and end_ms is None)
    notes: list[str] = []
    source = "chart_bars"
    truncated = False
    complete = True

    if use_active_chart:
        raw = client.call_tool("chart_bars", {"limit": limit})
        sym = str(raw.get("symbol") or "")
        tf = str(raw.get("interval") or "")
        bars = _validate_and_normalize_bars(raw.get("bars"))
        # Secondary verification that OpenBar respected replay boundary
        if replay_active and replay_until_ms is not None:
            for b in bars:
                if b["t"] > replay_until_ms:
                    raise BarToolError(
                        "replay_boundary_violation",
                        f"chart_bars returned bar timestamp {b['t']} after replay cutoff {replay_until_ms}.",
                    )
        if len(bars) < limit:
            notes.append("fewer_bars_than_requested")
    else:
        source = "history_bars"
        args: dict[str, Any] = {"limit": limit}
        if symbol is not None:
            args["symbol"] = symbol
        if interval is not None:
            args["interval"] = interval
        if start_ms is not None:
            args["start"] = start_ms
        if replay_active and replay_until_ms is not None:
            # Cap end strictly at replay anchor and fetch 2 extra rows so excluding an in-progress bar keeps depth
            capped_end = min(end_ms, replay_until_ms) if end_ms is not None else replay_until_ms
            args["end"] = capped_end
            args["limit"] = min(MAX_LIMIT, limit + 2)
        elif end_ms is not None:
            args["end"] = end_ms

        raw = client.call_tool("history_bars", args)
        sym = str(raw.get("symbol") or symbol or "")
        tf = str(raw.get("interval") or interval or "")
        bars = _validate_and_normalize_bars(raw.get("bars"))
        if raw.get("source"):
            source = f"history_bars:{raw['source']}"
        if raw.get("reason") == "limit":
            truncated = True

        if replay_active and replay_until_ms is not None:
            bars, rep_notes = _filter_bars_for_replay_history(bars, tf, replay_until_ms)
            notes.extend(rep_notes)
            if len(bars) > limit:
                bars = bars[-limit:]
        elif len(bars) > limit:
            bars = bars[-limit:]

    if bars:
        last_state, elapsed_pct, elapsed_basis = _assess_last_bar_state(
            bars[-1]["t"],
            sym,
            tf,
            ref_now_ms,
            replay_active=replay_active,
            replay_until_ms=replay_until_ms,
        )
    else:
        last_state, elapsed_pct, elapsed_basis = "empty", None, "no_bars"
        complete = False

    return {
        "symbol": sym,
        "interval": tf,
        "source": source,
        "count": len(bars),
        "requested_limit": limit,
        "complete": complete,
        "truncated": truncated,
        "replay_active": replay_active,
        "replay_until": replay_until_ms,
        "last_state": last_state,
        "last_elapsed_pct": elapsed_pct,
        "elapsed_basis": elapsed_basis,
        "bars": bars,
        "notes": notes,
    }


def compute_objective_bar_metrics(
    bar: dict[str, Any],
    *,
    avg_vol_closed: float | None,
    state: str,
    elapsed_pct: float | None,
    vol_sample_n: int,
) -> dict[str, Any]:
    """Pure mathematical bar anatomy metrics. Zero trading signals or directional labels."""
    o, h, l, c, v = float(bar["o"]), float(bar["h"]), float(bar["l"]), float(bar["c"]), float(bar["v"])
    rng = h - l
    body = abs(c - o)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    if rng > 0:
        body_pct: float | None = round(body / rng * 100.0, 1)
        close_pos_pct: float | None = round((c - l) / rng * 100.0, 1)
    else:
        body_pct = None
        close_pos_pct = None

    rvol_comparable = (state == "closed") and (avg_vol_closed is not None) and (avg_vol_closed > 0)
    if avg_vol_closed is not None and avg_vol_closed > 0 and state == "closed":
        rvol: float | None = round(v / avg_vol_closed, 3)
    else:
        # Refuse to present an unclosed bar's partial volume divided by full-bar avg as comparable rvol.
        rvol = None

    return {
        "t": bar["t"],
        "state": state,
        "elapsed_pct": elapsed_pct,
        "o": bar["o"],
        "h": bar["h"],
        "l": bar["l"],
        "c": bar["c"],
        "v": bar["v"],
        "range": round(rng, 8),
        "body": round(body, 8),
        "upper_wick": round(upper_wick, 8),
        "lower_wick": round(lower_wick, 8),
        "body_pct": body_pct,
        "close_pos_pct": close_pos_pct,
        "rvol": rvol,
        "rvol_comparable": rvol_comparable,
        "rvol_sample_n": vol_sample_n,
    }


def summarize_series(series: dict[str, Any], *, rvol_window: int = DEFAULT_RVOL_WINDOW) -> dict[str, Any]:
    """Compute objective summary for latest bar, latest closed bar, and prior closed-bar window."""
    bars: list[dict[str, Any]] = series["bars"]
    if not bars:
        return {
            "symbol": series["symbol"],
            "interval": series["interval"],
            "source": series["source"],
            "replay_active": series["replay_active"],
            "replay_until": series["replay_until"],
            "bars_available": 0,
            "error": "no_bars",
            "notes": series["notes"],
        }

    last_state = series["last_state"]
    last_bar = bars[-1]
    if last_state == "closed":
        closed_pool = bars[:-1]
        prev_closed_bar = bars[-2] if len(bars) >= 2 else None
    else:
        # When last bar is forming or unknown, treat it as excluded from closed-bar baseline.
        closed_pool = bars[:-1]
        prev_closed_bar = bars[-2] if len(bars) >= 2 else None

    vol_window_bars = closed_pool[-rvol_window:] if rvol_window > 0 else []
    vol_sample_n = len(vol_window_bars)
    avg_vol_closed: float | None = None
    if vol_sample_n > 0:
        total_v = sum(float(b["v"]) for b in vol_window_bars)
        avg_vol_closed = total_v / vol_sample_n if total_v > 0 else 0.0

    # Prior closed baseline for `prev_closed_bar` (excludes prev_closed_bar itself)
    prev_pool = closed_pool[:-1][-rvol_window:] if len(closed_pool) >= 1 and rvol_window > 0 else []
    prev_avg_vol: float | None = None
    if prev_pool:
        pv_sum = sum(float(b["v"]) for b in prev_pool)
        prev_avg_vol = pv_sum / len(prev_pool) if pv_sum > 0 else 0.0

    win_bars = bars[-rvol_window:] if rvol_window > 0 else bars
    last_metrics = compute_objective_bar_metrics(
        last_bar,
        avg_vol_closed=avg_vol_closed,
        state=last_state,
        elapsed_pct=series["last_elapsed_pct"],
        vol_sample_n=vol_sample_n,
    )
    prev_metrics = (
        compute_objective_bar_metrics(
            prev_closed_bar,
            avg_vol_closed=prev_avg_vol,
            state="closed" if last_state in {"closed", "forming"} else "unknown",
            elapsed_pct=100.0 if (last_state in {"closed", "forming"} and series["elapsed_basis"] != "unknown_session_schedule") else None,
            vol_sample_n=len(prev_pool),
        )
        if prev_closed_bar is not None
        else None
    )

    notes = list(series["notes"])
    if last_state == "forming":
        notes.append("last_bar_forming_rvol_omitted_to_avoid_misleading_comparison")
    elif last_state == "unknown":
        notes.append("last_bar_close_state_unknown_rvol_omitted")
    if vol_sample_n < rvol_window:
        notes.append(f"rvol_sample_smaller_than_window:{vol_sample_n}/{rvol_window}")
    if avg_vol_closed == 0.0:
        notes.append("avg_vol_closed_is_zero")

    return {
        "symbol": series["symbol"],
        "interval": series["interval"],
        "source": series["source"],
        "replay_active": series["replay_active"],
        "replay_until": series["replay_until"],
        "bars_available": len(bars),
        "rvol_window": rvol_window,
        "elapsed_basis": series["elapsed_basis"],
        "window_high": max(b["h"] for b in win_bars),
        "window_low": min(b["l"] for b in win_bars),
        "avg_vol_closed": round(avg_vol_closed, 8) if avg_vol_closed is not None else None,
        "vol_sample_n": vol_sample_n,
        "last": last_metrics,
        "prev_closed": prev_metrics,
        "notes": notes,
    }


def render_compact_csv(series: dict[str, Any], tz: timezone, tz_label: str) -> str:
    """Render lossless compact CSV with explicit provenance header."""
    bars: list[dict[str, Any]] = series["bars"]
    hdr_parts = [
        series["symbol"],
        series["interval"],
        f"src={series['source']}",
        f"tz={tz_label}",
        f"n={len(bars)}",
        f"truncated={str(bool(series['truncated'])).lower()}",
        f"replay={str(bool(series['replay_active'])).lower()}",
        f"last_state={series['last_state']}",
    ]
    if series["last_elapsed_pct"] is not None:
        hdr_parts.append(f"last_elapsed={series['last_elapsed_pct']}%")
    if series["replay_active"] and series["replay_until"] is not None:
        hdr_parts.append(f"replay_until={format_ts(series['replay_until'], tz)}")
    lines = ["# " + " ".join(hdr_parts)]
    if series["notes"]:
        lines.append("# notes=" + ",".join(series["notes"]))
    lines.append("time,O,H,L,C,V")
    for b in bars:
        lines.append(
            f"{format_ts(b['t'], tz)},"
            f"{format_exact_num(b['o'])},{format_exact_num(b['h'])},"
            f"{format_exact_num(b['l'])},{format_exact_num(b['c'])},"
            f"{format_exact_num(b['v'])}"
        )
    return "\n".join(lines)


def fetch_all_panes(
    client: OpenBarReadOnlyClient,
    *,
    limit: int = DEFAULT_LIMIT,
) -> list[dict[str, Any]]:
    """Fetch all panes listed in `replay_state` without changing UI, enforcing batch consistency."""
    rep_before = client.call_tool("replay_state", {})
    if not isinstance(rep_before.get("active"), bool):
        raise BarToolError("replay_state_invalid", "replay_state missing boolean 'active' field.")
    charts = rep_before.get("charts")
    if not isinstance(charts, list) or not charts:
        raise BarToolError("no_charts_available", "replay_state returned no open chart panes.")

    now_ms = int(time.time() * 1000)
    results: list[dict[str, Any]] = []
    for ch in charts:
        if not isinstance(ch, dict):
            continue
        sym = str(ch.get("symbol") or "").strip()
        tf = str(ch.get("interval") or "").strip()
        if not sym or not tf:
            continue
        is_active = bool(ch.get("active"))
        if is_active:
            s = fetch_series(client, limit=limit, replay_state=rep_before, now_ms=now_ms)
        else:
            s = fetch_series(client, symbol=sym, interval=tf, limit=limit, replay_state=rep_before, now_ms=now_ms)
        s["pane_id"] = ch.get("id")
        s["pane_active"] = is_active
        results.append(s)

    rep_after = client.call_tool("replay_state", {})
    if _replay_snapshot_key(rep_before) != _replay_snapshot_key(rep_after):
        raise BarToolError(
            "context_changed_during_batch",
            "OpenBar symbol, interval, tab, or replay cutoff changed during batch fetch. "
            "Refusing to mix inconsistent timestamps.",
        )
    return results


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="openbar_bars",
        description="Optional stateless, read-only OpenBar bar compactor & objective metrics CLI.",
    )
    p.add_argument("--base-url", default=os.environ.get("OPENBAR_API_BASE", DEFAULT_BASE_URL))
    p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    p.add_argument("--mode", choices=["csv", "summary", "json"], default="csv")
    p.add_argument("--symbol", help="Explicit market symbol (uses history_bars with replay guard).")
    p.add_argument("--interval", help="Explicit interval such as 5m, 30m, 2h, 1d.")
    p.add_argument("--all-panes", action="store_true", help="Batch-fetch all open panes without switching UI.")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Number of newest bars (1..5000).")
    p.add_argument("--start", help="Inclusive start time (Unix ms or ISO 8601 with TZ).")
    p.add_argument("--end", help="Inclusive end time (Unix ms or ISO 8601 with TZ).")
    p.add_argument("--rvol-window", type=int, default=DEFAULT_RVOL_WINDOW, help="Closed-bar window for summary metrics.")
    p.add_argument("--tz", default="local", help="Output timezone label (e.g. local, UTC+8, UTC+0).")
    p.add_argument("--json", action="store_true", help="Wrap output/errors as JSON.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    want_json = bool(args.json or args.mode in {"summary", "json"})
    try:
        tz, tz_label = parse_tz_offset(args.tz)
        client = OpenBarReadOnlyClient(args.base_url, timeout_s=args.timeout)
        start_ms = parse_time_arg(args.start)
        end_ms = parse_time_arg(args.end)
        if args.all_panes and (args.symbol or args.interval or start_ms is not None or end_ms is not None):
            raise BarToolError("invalid_args", "--all-panes cannot be combined with --symbol/--interval/--start/--end.")
        if bool(args.symbol) != bool(args.interval):
            raise BarToolError("invalid_args", "Specify both --symbol and --interval together, or omit both for the active chart.")
        if args.rvol_window < 1 or args.rvol_window > MAX_LIMIT:
            raise BarToolError("invalid_args", f"--rvol-window must be between 1 and {MAX_LIMIT}.")

        # For summary mode, ensure enough bars are fetched to populate the requested rvol window + 2 bars.
        effective_limit = args.limit
        if args.mode == "summary":
            effective_limit = max(args.limit, min(MAX_LIMIT, args.rvol_window + 2))

        if args.all_panes:
            series_list = fetch_all_panes(client, limit=effective_limit)
        else:
            series_list = [
                fetch_series(
                    client,
                    symbol=args.symbol,
                    interval=args.interval,
                    limit=effective_limit,
                    start_ms=start_ms,
                    end_ms=end_ms,
                )
            ]

        if args.mode == "csv":
            blocks = [render_compact_csv(s, tz, tz_label) for s in series_list]
            if args.json:
                print(json.dumps({"ok": True, "format": "csv", "tz": tz_label, "data": "\n\n".join(blocks)}, ensure_ascii=False, separators=(",", ":")))
            else:
                print("\n\n".join(blocks))
            return 0

        if args.mode == "summary":
            summaries = [summarize_series(s, rvol_window=args.rvol_window) for s in series_list]
            payload = {"ok": True, "mode": "summary", "tz": tz_label, "series": summaries} if len(summaries) > 1 else {"ok": True, "mode": "summary", "tz": tz_label, **summaries[0]}
            print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            return 0

        payload = {"ok": True, "mode": "json", "tz": tz_label, "series": series_list} if len(series_list) > 1 else {"ok": True, "mode": "json", "tz": tz_label, **series_list[0]}
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        return 0
    except BarToolError as exc:
        err_obj = {"ok": False, "error": exc.code, "message": exc.message, **({"details": exc.details} if exc.details else {})}
        if want_json:
            print(json.dumps(err_obj, ensure_ascii=False, separators=(",", ":")))
        else:
            print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
