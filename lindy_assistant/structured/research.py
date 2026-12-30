"""Local quantitative research orchestration, event deduplication, and versioned cache.

Key statistical reliability guarantees:
- Distinguishes chain_count, associated_record_count, distinct_event_count,
  total_samples, valid_outcome_samples, missing, zero, not_applicable,
  negation, and unknown values.
- Never silently treats missing/unknown/N/A as zero.
- Never treats correlation as causation; marks small samples explicitly.
- Cache key captures graph, scope, query definition, index digest, parser
  version, QuickKV catalog digest, date range, and unit basis.
- Layered output (L0 / L1 / L2 / L3) minimizes tokens without dropping
  conditions, exceptions, counterexamples, caveats, or source locations.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..fsutil import atomic_write_json, file_lock
from ..admission import AdmissionPolicy
from ..scope import ScopeRules, compute_rules_hash
from .config import StructuredConfig
from .engine_client import (
    EngineClient, admitted_source, build_scope_filter_args, collect_allowed_rel_paths,
    compute_index_digest, path_scope_state, write_scope_manifest,
)

PARSER_SCHEMA_VERSION = "5"
SUPPORTED_EVENT_AGGREGATIONS = ("strict", "mean", "min", "max", "sum", "first", "latest")
_MISSING_MARKERS = {"", "未填", "缺失", "missing", "none", "null", "暂无", "无数据", "-", "—"}
_UNKNOWN_MARKERS = {"未知", "unknown", "?", "？", "待定", "不确定"}
_PENDING_MARKERS = {"待跟踪", "待完成", "待反馈", "pending", "in progress"}
_NA_MARKERS = {"不适用", "n/a", "n / a", "na", "not_applicable", "not applicable", "不涉及"}
_NEGATION_PREFIXES = ("不", "无", "未", "非", "禁", "避免", "没有", "not ", "no ", "never ")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_short(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _classify_value(val: str) -> str:
    s = val.strip()
    sl = s.casefold()
    if sl in _PENDING_MARKERS:
        return "pending"
    if sl in _NA_MARKERS:
        return "not_applicable"
    if sl in _UNKNOWN_MARKERS:
        return "unknown"
    if sl in _MISSING_MARKERS:
        return "missing"
    num = _parse_numeric(s)
    if num is not None:
        return "zero" if num == 0.0 else "numeric"
    if sl in ("0", "零"):
        return "zero"
    return "categorical"


def _parse_numeric(val: str) -> float | None:
    s = val.strip().rstrip("%").strip()
    try:
        number = float(s)
        return number if math.isfinite(number) else None
    except ValueError:
        return None


_EVENT_ID_LINE_RE = re.compile(r"^[ \t]*lindy-event-id::[ \t]*(\S+)[ \t\r]*$")


def _parse_source_line_range(val: Any) -> tuple[int, int]:
    if isinstance(val, int) and val > 0:
        return val, val
    s = str(val or "").strip()
    if not s:
        return 0, 0
    if "-" in s:
        parts = s.split("-", 1)
        try:
            a, b = int(parts[0].strip()), int(parts[1].strip())
            if a > 0 and b >= a:
                return a, b
        except ValueError:
            return 0, 0
    try:
        n = int(s)
        return (n, n) if n > 0 else (0, 0)
    except ValueError:
        return 0, 0


_BULLET_LINE_RE = re.compile(r"^[ \t]*[-*+][ \t]+")


def _path_body_allowed(rel: str, rules: ScopeRules | None) -> bool:
    try:
        return rules is None or path_scope_state(rel, rules) == "readable"
    except ValueError:
        return False


def _read_direct_node_event_id(lines: list[str], start: int, end: int) -> str:
    """Read `lindy-event-id::` belonging directly to the node starting at `start` (1-indexed).

    Stops at the first nested child bullet after `start` (or dedent past `end`) so a parent
    range never steals a child node's explicit event ID.
    """
    if start <= 0 or start > len(lines):
        return ""
    head = lines[start - 1]
    head = head.expandtabs(2)
    head_indent = len(head) - len(head.lstrip(" "))
    m_head = _EVENT_ID_LINE_RE.match(head)
    if m_head:
        return m_head.group(1).strip()
    hi = min(len(lines), max(start, end) + 1)
    for idx in range(start, hi):
        raw = lines[idx]
        if not raw.strip():
            continue
        expanded = raw.expandtabs(2)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if indent <= head_indent:
            break
        if _BULLET_LINE_RE.match(raw):
            break
        m = _EVENT_ID_LINE_RE.match(raw)
        if m:
            return m.group(1).strip()
    return ""


def _load_authorized_source_lines(
    rec: dict[str, Any],
    *,
    vault_root: Path | None,
    rules: ScopeRules | None,
    file_cache: dict[str, list[str] | None],
    admission_policy: AdmissionPolicy | None = None,
    allowed_relative: set[str] | None = None,
) -> tuple[str, list[str] | None]:
    if vault_root is None:
        return "", None
    rel = str(rec.get("relative_path") or "").replace("\\", "/").strip()
    if not rel:
        return "", None
    if (allowed_relative is not None and rel not in allowed_relative) or not _path_body_allowed(rel, rules):
        return rel, None
    if rel not in file_cache:
        try:
            fp = admitted_source(vault_root, rel, admission_policy)
            file_cache[rel] = fp.read_text(encoding="utf-8", errors="replace").splitlines() if fp.is_file() else None
        except (OSError, ValueError):
            file_cache[rel] = None
    return rel, file_cache.get(rel)


def _lookup_event_id_from_source(
    rec: dict[str, Any],
    *,
    vault_root: Path | None,
    rules: ScopeRules | None,
    file_cache: dict[str, list[str] | None],
) -> str:
    """Read direct node `lindy-event-id::` property from an authorized Markdown file.

    `lindy-engine` intentionally treats `key:: value` as ignored Logseq properties
    (not KV pairs), so real-engine query rows do not expose `lindy-event-id` inside
    `record_values`. Resolving it here keeps `lindy-engine` untouched and preserves
    exact event deduplication in real 3-project usage.
    """
    _, lines = _load_authorized_source_lines(rec, vault_root=vault_root, rules=rules, file_cache=file_cache)
    if not lines:
        return ""
    start, end = _parse_source_line_range(rec.get("source_line"))
    return _read_direct_node_event_id(lines, start, end)


def _lookup_enclosing_event_id(
    rec: dict[str, Any],
    *,
    lines: list[str] | None,
) -> tuple[str, int]:
    """Find nearest ancestor node_line (< own start) carrying its own direct `lindy-event-id::`.

    Returned strictly as lineage/container metadata; NEVER blindly propagated as a child's own ID.
    """
    if not lines:
        return "", 0
    start, _ = _parse_source_line_range(rec.get("source_line"))
    if start <= 1:
        return "", 0
    anc_lines: list[int] = []
    if start <= len(lines):
        cur_indent = len(lines[start - 1].expandtabs(2)) - len(lines[start - 1].expandtabs(2).lstrip(" "))
        for line_no in range(start - 1, 0, -1):
            raw = lines[line_no - 1]
            if not _BULLET_LINE_RE.match(raw):
                continue
            expanded = raw.expandtabs(2)
            indent = len(expanded) - len(expanded.lstrip(" "))
            if indent < cur_indent:
                anc_lines.append(line_no)
                cur_indent = indent
                if indent == 0:
                    break
    for nl in anc_lines:
        eid = _read_direct_node_event_id(lines, nl, nl)
        if eid:
            return eid, nl
    return "", 0


def _resolve_event_identity(
    rec: dict[str, Any],
    *,
    vault_root: Path | None = None,
    rules: ScopeRules | None = None,
    file_cache: dict[str, list[str] | None] | None = None,
    admission_policy: AdmissionPolicy | None = None,
    allowed_relative: set[str] | None = None,
) -> dict[str, Any]:
    """Resolve explicit own event ID vs enclosing ancestor ID vs honest UID/location fallback."""
    cache = file_cache if file_cache is not None else {}
    own_id = ""
    own_source = ""
    start, end = _parse_source_line_range(rec.get("source_line"))
    for item in rec.get("record_values", []) or []:
        if start and item.get("node_line") and item["node_line"] != start:
            continue
        k = str(item.get("key_name", "")).strip().lower()
        if k == "lindy-event-id":
            v = str(item.get("value_name", "")).strip()
            if v:
                own_id = v
                own_source = "own_record_value"
                break

    lines: list[str] | None = None
    if vault_root is not None:
        _, lines = _load_authorized_source_lines(
            rec, vault_root=vault_root, rules=rules, file_cache=cache,
            admission_policy=admission_policy, allowed_relative=allowed_relative,
        )
        if not own_id and lines:
            src_eid = _read_direct_node_event_id(lines, start, end)
            if src_eid:
                own_id = src_eid
                own_source = "own_source_property"

    anc_id, anc_line = _lookup_enclosing_event_id(rec, lines=lines) if lines else ("", 0)
    enclosing_key = f"ev:{anc_id}" if anc_id else ""

    if own_id:
        return {
            "identity_key": f"ev:{own_id}",
            "is_explicit": True,
            "identity_source": own_source,
            "enclosing_event_id": enclosing_key,
            "enclosing_event_line": anc_line,
        }

    uid = str(rec.get("record_uid", "")).strip()
    if uid:
        return {
            "identity_key": f"uid:{uid}",
            "is_explicit": False,
            "identity_source": "ancestor_only_unpropagated" if enclosing_key else "uid_proxy",
            "enclosing_event_id": enclosing_key,
            "enclosing_event_line": anc_line,
        }
    return {
        "identity_key": f"loc:{rec.get('source_path', '')}:{rec.get('source_line', rec.get('source_line_start', 0))}",
        "is_explicit": False,
        "identity_source": "ancestor_only_unpropagated" if enclosing_key else "location_proxy",
        "enclosing_event_id": enclosing_key,
        "enclosing_event_line": anc_line,
    }


def _event_identity(
    rec: dict[str, Any],
    *,
    vault_root: Path | None = None,
    rules: ScopeRules | None = None,
    file_cache: dict[str, list[str] | None] | None = None,
) -> tuple[str, bool]:
    """Return (identity_key, is_explicit_id). Never merges unrelated legacy records lacking IDs."""
    info = _resolve_event_identity(rec, vault_root=vault_root, rules=rules, file_cache=file_cache)
    return str(info["identity_key"]), bool(info["is_explicit"])


def _extract_outcome_entries(rec: dict[str, Any], outcome_key: str) -> list[dict[str, Any]]:
    if not outcome_key:
        return []
    out: list[dict[str, Any]] = []
    ok_cf = outcome_key.casefold()
    for item in rec.get("record_values", []) or []:
        if str(item.get("key_name", "")).strip().casefold() == ok_cf:
            entry: dict[str, Any] = {"value": str(item.get("value_name", "")).strip()}
            lvl = str(item.get("level_name") or "").strip()
            nl = item.get("node_line")
            if lvl:
                entry["level"] = lvl
            if isinstance(nl, int) and nl > 0:
                entry["line"] = nl
            out.append(entry)
    return out


def _extract_outcome_values(rec: dict[str, Any], outcome_key: str) -> list[str]:
    return [e["value"] for e in _extract_outcome_entries(rec, outcome_key)]


def _compute_unit_price(
    rec: dict[str, Any],
    *,
    price_key: str,
    qty_key: str,
    unit_key: str,
    unit_conversions: dict[str, Any],
) -> tuple[float | None, str]:
    """Compute normalized unit price strictly from caller-supplied conversion factors."""
    fields = [set(_extract_outcome_values(rec, key)) for key in (price_key, qty_key, unit_key)]
    if any(len(values) > 1 for values in fields):
        return None, "ambiguous_unit_price_fields"
    p_raw, q_raw, u_raw = (next(iter(values), "") for values in fields)
    p_num = _parse_numeric(p_raw)
    q_num = _parse_numeric(q_raw)
    if p_num is None or q_num is None or q_num <= 0:
        return None, "missing_price_or_qty"
    spec = None
    for k, v in unit_conversions.items():
        if k.strip().casefold() == u_raw.strip().casefold():
            spec = v
            break
    if isinstance(spec, (int, float)):
        factor = float(spec)
    elif isinstance(spec, dict) and spec.get("factor") is not None:
        factor = float(spec["factor"])
    else:
        return None, f"unconvertible_unit:{u_raw or 'empty'}"
    if not math.isfinite(factor) or factor <= 0:
        return None, "invalid_unit_factor"
    denominator = q_num * factor
    if not math.isfinite(denominator) or denominator <= 0:
        return None, "invalid_unit_denominator"
    result = p_num / denominator
    return (round(result, 4), "ok") if math.isfinite(result) else (None, "invalid_unit_price")


def _studies_file(ext_dir: Path) -> Path:
    return ext_dir / "studies.json"


def save_study_definition(ext_dir: Path, study_id: str, query_def: dict[str, Any], *, note: str = "") -> Path:
    """Persist a reusable named study definition (user asset, separate from rebuildable cache)."""
    sid = study_id.strip()
    if not sid:
        raise ValueError("study_id_required")
    ext_dir.mkdir(parents=True, exist_ok=True)
    fp = _studies_file(ext_dir)
    with file_lock(fp.with_suffix(".lock")):
        data = json.loads(fp.read_text(encoding="utf-8")) if fp.exists() else {}
        if not isinstance(data, dict):
            data = {}
        data[sid] = {
            "study_id": sid,
            "query_def": query_def,
            "note": note,
            "updated_at": _utc_now(),
        }
        atomic_write_json(fp, data)
    return fp


def load_study_definition(ext_dir: Path, study_id: str) -> dict[str, Any] | None:
    fp = _studies_file(ext_dir)
    if not fp.exists():
        return None
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        entry = data.get(study_id.strip()) if isinstance(data, dict) else None
        return entry if isinstance(entry, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def clear_rebuildable_caches(ext_dir: Path) -> dict[str, Any]:
    """Delete ONLY rebuildable caches; preserves config.json, studies.json, ledgers, and evidence links."""
    removed: list[str] = []
    if ext_dir.is_dir():
        for name in ("research_cache.json", "qkv_catalog_cache.json"):
            fp = ext_dir / name
            if fp.is_file():
                fp.unlink()
                removed.append(name)
        for pattern in ("scope_allowlist_*.txt", "index_snapshot_*.json"):
            for path in ext_dir.glob(pattern):
                path.unlink()
                removed.append(path.name)
    return {
        "ok": True,
        "removed": sorted(removed),
        "preserved": ["config.json", "studies.json", "capture_ledger_*.json", "evidence_links_*.json"],
    }


def _compute_cache_file(ext_dir: Path) -> Path:
    return ext_dir / "research_cache.json"


def _load_cache(ext_dir: Path) -> dict[str, Any]:
    fp = _compute_cache_file(ext_dir)
    if not fp.exists():
        return {}
    try:
        obj = json.loads(fp.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_cache(ext_dir: Path, cache: dict[str, Any]) -> None:
    ext_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(_compute_cache_file(ext_dir), cache)


def _record_sort_key(rec: dict[str, Any]) -> tuple[int, str, str, int, str]:
    """Deterministic sort key for `first`/`latest` (never trusts DB traversal order).

    Returns `(has_timestamp_flag, timestamp_iso_or_raw, relative_path, start_line, record_uid)`.
    """
    ts = str(
        rec.get("effective_timestamp")
        or (rec.get("context_json") if isinstance(rec.get("context_json"), dict) else {}).get("effective_timestamp")
        or ""
    ).strip()
    rel = str(rec.get("relative_path") or "").replace("\\", "/").strip()
    start_line, _ = _parse_source_line_range(rec.get("source_line"))
    uid = str(rec.get("record_uid") or "").strip()
    return (1 if ts else 0, ts, rel, start_line, uid)


def _stats_for_records(
    records: list[dict[str, Any]],
    *,
    outcome_key: str = "",
    positive_values: list[str] | None = None,
    price_key: str = "",
    qty_key: str = "",
    unit_key: str = "",
    unit_conversions: dict[str, Any] | None = None,
    vault_root: Path | None = None,
    rules: ScopeRules | None = None,
    event_aggregation: str = "strict",
    outcome_level: str = "",
    negative_values: list[str] | None = None,
    unit_basis: str = "distinct_event",
    event_unit_key: str = "",
    event_unit_level: str = "",
    admission_policy: AdmissionPolicy | None = None,
    allowed_relative: set[str] | None = None,
) -> dict[str, Any]:
    policy = (event_aggregation or "strict").strip().lower()
    if policy == "auto":
        policy = "strict"
    if policy not in SUPPORTED_EVENT_AGGREGATIONS:
        raise ValueError(f"invalid_event_aggregation:{policy}")

    if unit_basis not in ("distinct_event", "record", "enclosing_event", "field"):
        raise ValueError("invalid_unit_basis")
    if unit_basis == "field" and not event_unit_key:
        raise ValueError("event_unit_key_required")

    groups_by_event: dict[str, list[dict[str, Any]]] = {}
    explicit_id_files: dict[str, set[str]] = {}
    enclosing_event_ids: set[str] = set()
    explicit_count = 0
    ancestor_only_count = 0
    fallback_count = 0
    file_cache: dict[str, list[str] | None] = {}
    unresolved_unit_count = 0
    for rec in records:
        info = _resolve_event_identity(
            rec, vault_root=vault_root, rules=rules, file_cache=file_cache,
            admission_policy=admission_policy, allowed_relative=allowed_relative,
        )
        eid = str(info["identity_key"])
        is_explicit = bool(info["is_explicit"])
        enc_id = str(info.get("enclosing_event_id") or "")
        if enc_id:
            enclosing_event_ids.add(enc_id)
        rel_norm = str(rec.get("relative_path") or "").replace("\\", "/").strip()
        if is_explicit and rel_norm:
            explicit_id_files.setdefault(eid, set()).add(rel_norm)
        if unit_basis == "field":
            unit_ids = {entry["value"] for entry in _extract_outcome_entries(rec, event_unit_key)
                        if entry["value"] and _classify_value(entry["value"]) not in
                        ("missing", "unknown", "pending", "not_applicable")
                        and (not event_unit_level or entry.get("level") == event_unit_level)}
            if len(unit_ids) != 1:
                unresolved_unit_count += 1
                continue
            eid = next(iter(unit_ids))
        elif unit_basis == "record":
            eid = str(rec.get("record_uid") or rec.get("record_id") or f"{rel_norm}:{rec.get('source_line')}")
        elif unit_basis == "enclosing_event":
            if not enc_id and not is_explicit:
                unresolved_unit_count += 1
                continue
            eid = f"{rel_norm}::{enc_id or eid}"
        if eid not in groups_by_event:
            groups_by_event[eid] = []
            if is_explicit:
                explicit_count += 1
            elif info.get("identity_source") == "ancestor_only_unpropagated":
                ancestor_only_count += 1
            else:
                fallback_count += 1
        groups_by_event[eid].append(rec)

    cross_file_conflicts = [
        {"event_id": eid, "files": sorted(files)}
        for eid, files in sorted(explicit_id_files.items())
        if len(files) > 1
    ]

    if explicit_count > 0 and fallback_count == 0 and ancestor_only_count == 0:
        identity_precision = "explicit_event_id"
        denominator_basis = "explicit_event_id"
    elif explicit_count > 0 and (fallback_count > 0 or ancestor_only_count > 0):
        identity_precision = "mixed"
        denominator_basis = "mixed_with_uid_proxy"
    elif ancestor_only_count > 0 and fallback_count == 0:
        identity_precision = "ancestor_scoped_only"
        denominator_basis = "record_uid_proxy_with_enclosing_event"
    elif ancestor_only_count > 0 and fallback_count > 0:
        identity_precision = "mixed_unverified"
        denominator_basis = "record_uid_proxy_not_proven_events"
    elif fallback_count > 0:
        identity_precision = "location_or_uid_fallback"
        denominator_basis = "record_uid_proxy_not_proven_events"
    else:
        identity_precision = "none"
        denominator_basis = "none"

    if unit_basis != "distinct_event":
        identity_precision = denominator_basis = unit_basis

    outcome_cats: Counter[str] = Counter()
    numeric_vals: list[float] = []
    unit_prices: list[float] = []
    unconvertible_count = 0
    missing_count = 0
    zero_count = 0
    unknown_count = 0
    pending_count = 0
    unclassified_count = 0
    success_denominator = 0
    na_count = 0
    negation_count = 0
    valid_count = 0
    positive_count = 0
    pos_set = {v.strip().casefold() for v in (positive_values or []) if v.strip()}

    neg_set = {v.strip().casefold() for v in (negative_values or []) if v.strip()}
    if neg_set and not pos_set:
        raise ValueError("negative_values_require_positive_values")
    if pos_set & neg_set:
        raise ValueError("overlapping_positive_and_negative_values")

    multi_record_event_count = 0
    ambiguous_events: list[dict[str, Any]] = []
    used_location_fallback_for_order = False
    aggregated_by_policy = False
    same_key_multi_level_count = 0

    examples: list[dict[str, Any]] = []
    counterexamples: list[dict[str, Any]] = []
    use_unit_price = bool(price_key and qty_key and unit_key and unit_conversions)

    def _agg_nums(vals: list[float]) -> float:
        if policy == "mean":
            return sum(vals) / len(vals)
        if policy == "min":
            return min(vals)
        if policy == "max":
            return max(vals)
        return sum(vals)  # "sum"

    # Iterate sorted by event_id so output order is 100% independent of input record order!
    for eid in sorted(groups_by_event.keys()):
        erecs = groups_by_event[eid]
        if len(erecs) > 1:
            multi_record_event_count += 1
        rep_rec = sorted(erecs, key=_record_sort_key)[0]

        if use_unit_price:
            up_pairs: list[tuple[float, dict[str, Any]]] = []
            for r in erecs:
                up, reason = _compute_unit_price(
                    r, price_key=price_key, qty_key=qty_key, unit_key=unit_key,
                    unit_conversions=unit_conversions or {},
                )
                if reason == "ambiguous_unit_price_fields":
                    ambiguous_events.append({"event_id": eid, "metric": "unit_price", "reason": reason})
                    up_pairs.clear()
                    break
                if up is not None:
                    up_pairs.append((up, r))
            if not up_pairs:
                unconvertible_count += 1
            else:
                distinct_ups = sorted({p[0] for p in up_pairs})
                chosen_up: float | None = None
                if len(distinct_ups) == 1:
                    chosen_up = distinct_ups[0]
                elif policy == "strict":
                    ambiguous_events.append({
                        "event_id": eid,
                        "metric": "unit_price",
                        "record_count": len(erecs),
                        "distinct_values": [str(x) for x in distinct_ups[:6]],
                    })
                elif policy in ("mean", "min", "max", "sum"):
                    chosen_up = _agg_nums([p[0] for p in up_pairs])
                    aggregated_by_policy = True
                else:  # first / latest
                    ordered = sorted(up_pairs, key=lambda pr: _record_sort_key(pr[1]))
                    has_ts = all(_record_sort_key(pr[1])[0] == 1 for pr in ordered)
                    if not has_ts:
                        used_location_fallback_for_order = True
                    chosen_up = ordered[0][0] if policy == "first" else ordered[-1][0]
                    aggregated_by_policy = True
                if chosen_up is not None:
                    unit_prices.append(round(chosen_up, 4))
                    if len(examples) < 5:
                        examples.append({
                            "event_id": eid,
                            "unit_price": round(chosen_up, 4),
                            "relative_path": rep_rec.get("relative_path", ""),
                            "source_line": rep_rec.get("source_line", 0),
                        })
            if not outcome_key:
                continue

        if not outcome_key:
            continue

        # Collect per-record outcome values (each record contributes its last local value for outcome_key).
        # Also detect same-named keys present at multiple outline levels so parent/child scores are never confused.
        rec_vals: list[tuple[str, dict[str, Any]]] = []
        rec_field_levels: list[dict[str, Any]] = []
        for r in erecs:
            entries = _extract_outcome_entries(r, outcome_key)
            if outcome_level:
                entries = [e for e in entries if e.get("level") == outcome_level]
            if entries:
                distinct_locs = {(e.get("level", ""), e.get("line", 0)) for e in entries}
                if len(distinct_locs) > 1:
                    same_key_multi_level_count += 1
                    rec_field_levels = entries
                if len({e["value"] for e in entries}) > 1:
                    rec_field_levels = entries
                rec_vals.extend((value, r) for value in dict.fromkeys(e["value"] for e in entries))
        if any(
            len({entry["value"] for entry in _extract_outcome_entries(r, outcome_key)
                 if not outcome_level or entry.get("level") == outcome_level}) > 1
            for r in erecs
        ):
            ambiguous_events.append({"event_id": eid, "metric": outcome_key, "reason": "multiple_values_in_record",
                                     "field_levels": rec_field_levels[:6]})
            continue
        if not rec_vals:
            missing_count += 1
            continue

        distinct_raw = sorted({rv[0] for rv in rec_vals})
        chosen_val: str | None = None
        chosen_num_override: float | None = None

        if len(distinct_raw) == 1:
            chosen_val = distinct_raw[0]
        elif policy == "strict":
            # Multiple differing values under one event_id without explicit policy:
            # refuse silent overwrite so research stats never depend on traversal order!
            ambiguous_events.append({
                "event_id": eid,
                "metric": outcome_key,
                "record_count": len(erecs),
                "distinct_values": distinct_raw[:6],
            })
            continue
        elif policy in ("mean", "min", "max", "sum"):
            parsed_nums = [_parse_numeric(rv[0]) for rv in rec_vals]
            if any(n is None for n in parsed_nums):
                ambiguous_events.append({
                    "event_id": eid,
                    "metric": outcome_key,
                    "record_count": len(erecs),
                    "distinct_values": distinct_raw[:6],
                    "reason": "non_numeric_values_for_numeric_policy",
                })
                continue
            chosen_num_override = round(_agg_nums([float(n) for n in parsed_nums if n is not None]), 4)
            chosen_val = str(chosen_num_override)
            aggregated_by_policy = True
        else:  # first / latest (deterministic sort key!)
            ordered_rv = sorted(rec_vals, key=lambda pair: _record_sort_key(pair[1]))
            has_ts = all(_record_sort_key(pair[1])[0] == 1 for pair in ordered_rv)
            if not has_ts:
                used_location_fallback_for_order = True
            chosen_val, rep_rec = ordered_rv[0] if policy == "first" else ordered_rv[-1]
            aggregated_by_policy = True

        if chosen_val is None:
            continue

        if chosen_num_override is not None:
            valid_count += 1
            if pos_set:
                if not neg_set or chosen_val.casefold() in pos_set | neg_set:
                    success_denominator += 1
                else:
                    unclassified_count += 1
            if chosen_num_override == 0.0:
                zero_count += 1
            numeric_vals.append(chosen_num_override)
            if pos_set and chosen_val.casefold() in pos_set:
                positive_count += 1
            elif not pos_set and chosen_num_override > 0:
                positive_count += 1
            elif not pos_set and chosen_num_override < 0:
                counterexamples.append({
                    "event_id": eid,
                    "outcome": chosen_val,
                    "relative_path": rep_rec.get("relative_path", ""),
                    "source_line": rep_rec.get("source_line", 0),
                })
            if len(examples) < 5:
                examples.append({
                    "event_id": eid,
                    "outcome": chosen_val,
                    "relative_path": rep_rec.get("relative_path", ""),
                    "source_line": rep_rec.get("source_line", 0),
                })
            continue

        val = chosen_val
        kind = _classify_value(val)
        if kind not in ("missing", "unknown", "pending", "not_applicable") and pos_set:
            if not neg_set or val.casefold() in pos_set | neg_set:
                success_denominator += 1
            else:
                unclassified_count += 1
        if kind == "pending":
            pending_count += 1
        elif kind == "missing":
            missing_count += 1
        elif kind == "unknown":
            unknown_count += 1
        elif kind == "not_applicable":
            na_count += 1
        elif kind == "zero":
            zero_count += 1
            valid_count += 1
            numeric_vals.append(0.0)
            outcome_cats[val] += 1
            if pos_set and val.casefold() in pos_set:
                positive_count += 1
        elif kind == "numeric":
            num = _parse_numeric(val)
            valid_count += 1
            if num is not None:
                numeric_vals.append(num)
                if pos_set and val.casefold() in pos_set:
                    positive_count += 1
                elif not pos_set and num > 0:
                    positive_count += 1
                elif not pos_set and num < 0:
                    counterexamples.append({
                        "event_id": eid,
                        "outcome": val,
                        "relative_path": rep_rec.get("relative_path", ""),
                        "source_line": rep_rec.get("source_line", 0),
                    })
        else:
            valid_count += 1
            outcome_cats[val] += 1
            if val.casefold().startswith(_NEGATION_PREFIXES):
                negation_count += 1
            is_pos = (val.casefold() in pos_set) if pos_set else False
            if is_pos:
                positive_count += 1
            elif val.casefold() in neg_set:
                counterexamples.append({
                    "event_id": eid,
                    "outcome": val,
                    "relative_path": rep_rec.get("relative_path", ""),
                    "source_line": rep_rec.get("source_line", 0),
                })

        if len(examples) < 5:
            ex_item: dict[str, Any] = {
                "event_id": eid,
                "outcome": val,
                "relative_path": rep_rec.get("relative_path", ""),
                "source_line": rep_rec.get("source_line", 0),
            }
            if rec_field_levels:
                ex_item["field_levels"] = rec_field_levels
            examples.append(ex_item)

    if ambiguous_events:
        aggregation_status = "ambiguous_multi_record_events"
    elif aggregated_by_policy:
        aggregation_status = "aggregated_by_policy"
    else:
        aggregation_status = "exact"

    summary: dict[str, Any] = {
        "associated_record_count": len(records),
        "distinct_event_count": len(groups_by_event),
        "unresolved_unit_count": unresolved_unit_count,
        "unit_basis": unit_basis,
        "multi_record_event_count": multi_record_event_count,
        "ambiguous_event_count": len({event["event_id"] for event in ambiguous_events}),
        "ambiguous_events": ambiguous_events[:5],
        "event_aggregation_policy": policy,
        "aggregation_status": aggregation_status,
        "order_fallback_used": used_location_fallback_for_order,
        "identity_precision": identity_precision,
        "denominator_basis": denominator_basis,
        "distinct_enclosing_event_count": len(enclosing_event_ids),
        "enclosing_event_ids": sorted(enclosing_event_ids)[:10],
        "ancestor_only_record_count": ancestor_only_count,
        "duplicate_id_across_files_count": len(cross_file_conflicts),
        "cross_file_event_id_conflicts": cross_file_conflicts[:5],
        "same_key_multi_level_count": same_key_multi_level_count,
        "valid_outcome_samples": valid_count,
        "valid_unit_price_samples": len(unit_prices),
        "valid_numeric_samples": len(numeric_vals),
        "pending_count": pending_count,
        "unclassified_count": unclassified_count,
        "missing_count": missing_count,
        "zero_count": zero_count,
        "unknown_count": unknown_count,
        "not_applicable_count": na_count,
        "negation_count": negation_count,
        "unconvertible_count": unconvertible_count,
        "outcome_distribution": dict(outcome_cats.most_common(12)),
        "examples": examples,
        "counterexamples": counterexamples[:5],
    }
    if neg_set:
        summary.update(success_samples=positive_count, failure_samples=success_denominator - positive_count)
    if unit_prices:
        summary["unit_price_mean"] = round(sum(unit_prices) / len(unit_prices), 4)
        summary["unit_price_min"] = min(unit_prices)
        summary["unit_price_max"] = max(unit_prices)
    if numeric_vals:
        summary["numeric_mean"] = round(sum(numeric_vals) / len(numeric_vals), 4)
        summary["numeric_min"] = min(numeric_vals)
        summary["numeric_max"] = max(numeric_vals)
    if pos_set:
        metric = "success_rate" if neg_set else "match_ratio"
        summary[f"{metric}_samples"] = success_denominator
        if success_denominator:
            summary[metric] = round(positive_count / success_denominator, 4)
    elif numeric_vals:
        summary["numeric_positive_ratio"] = round(positive_count / len(numeric_vals), 4)
    return summary


def run_structured_research(
    *,
    engine: EngineClient,
    db_path: Path,
    vault_root: Path,
    ext_dir: Path,
    graph_id: str,
    rules: ScopeRules,
    cfg: StructuredConfig,
    query_def: dict[str, Any],
    qkv_catalog_digest: str = "",
    refresh: bool = False,
    admission_policy: AdmissionPolicy | None = None,
) -> dict[str, Any]:
    """Execute a scoped, deduplicated, cached quantitative research query."""
    if not cfg.can_query:
        return {"ok": False, "error": "structured_query_not_enabled"}
    if not cfg.allows_graph(graph_id):
        return {"ok": False, "error": f"graph_not_authorized_for_extension:{graph_id}"}
    mode = str(query_def.get("mode") or "auto")
    if mode == "auto":
        if query_def.get("x") and query_def.get("y"):
            mode = "cross"
        elif query_def.get("conditions") or (query_def.get("parent") and query_def.get("child")):
            mode = "parent"
        else:
            mode = "query"

    uses_chain_query = mode == "parent" and isinstance(query_def.get("conditions"), list) and bool(query_def["conditions"])
    if uses_chain_query:
        caps = engine.capabilities()
        if not caps.ok or "parent_chain_truncation" not in (caps.data or {}).get("capabilities", []):
            return {"ok": False, "error": "engine_parent_chain_truncation_unsupported"}

    allowed_rel = collect_allowed_rel_paths(
        vault_root, rules, extra_prefixes=cfg.allowed_prefixes, policy=admission_policy,
    )
    scope_args = build_scope_filter_args(
        vault_root, rules, extra_prefixes=cfg.allowed_prefixes, manifest_dir=ext_dir,
        graph_id=graph_id, allowed_rel=allowed_rel,
    )
    def source_snapshot() -> dict[str, list[int]]:
        entries = {}
        for rel in allowed_rel:
            info = admitted_source(vault_root, rel, admission_policy).lstat()
            entries[rel] = [info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino]
        return entries

    try:
        sources = source_snapshot()
        engine_signature = engine.executable_signature() if isinstance(engine, EngineClient) else []
    except (OSError, ValueError):
        return {"ok": False, "error": "source_scope_changed_retry"}
    source_digest = _sha256_short(sources)
    scope_hash = compute_rules_hash(rules) + ":" + _sha256_short(cfg.allowed_prefixes) + ":" + _sha256_short(allowed_rel)
    index_digest = compute_index_digest(db_path)
    sync_key = _sha256_short([graph_id, str(vault_root.resolve()), str(db_path.resolve())])
    sync_file = ext_dir / f"index_snapshot_{sync_key}.json"
    if isinstance(engine, EngineClient):
        with file_lock(sync_file.with_suffix(".lock")):
            index_digest = compute_index_digest(db_path)
            try:
                synced = json.loads(sync_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                synced = {}
            expected = {"sources": sources, "db": index_digest, "engine": engine_signature}
            if not index_digest or synced != expected:
                manifest = Path(scope_args[scope_args.index("--include-paths-file") + 1])
                changed_manifest = None
                if (index_digest and isinstance(synced, dict) and synced.get("db") == index_digest
                        and synced.get("engine") == engine_signature and isinstance(synced.get("sources"), dict)):
                    caps = engine.capabilities()
                    if caps.ok and "incremental_scope_scan" in (caps.data or {}).get("capabilities", []):
                        changed = [rel for rel, info in sources.items() if synced["sources"].get(rel) != info]
                        changed_manifest = write_scope_manifest(ext_dir, f"{graph_id}_changed", changed)
                scan = engine.scan_vault(
                    db_path, vault_root, vault_name=graph_id, include_paths_file=manifest, changed_paths_file=changed_manifest,
                )
                if not scan.ok:
                    return {"ok": False, "error": scan.error or "source_reindex_failed"}
                try:
                    if source_snapshot() != sources:
                        return {"ok": False, "error": "source_changed_during_index_retry"}
                except (OSError, ValueError):
                    return {"ok": False, "error": "source_scope_changed_retry"}
                index_digest = compute_index_digest(db_path)
                atomic_write_json(sync_file, {**expected, "db": index_digest})
    if not db_path.is_file():
        return {"ok": False, "error": "engine_index_not_found"}

    unit_basis = str(query_def.get("unit_basis") or "distinct_event")
    query_hash = _sha256_short(query_def)
    cache_key = _sha256_short({
        "graph_id": graph_id,
        "vault_root": str(vault_root.resolve()),
        "scope_hash": scope_hash,
        "query_hash": query_hash,
        "source_digest": source_digest,
        "db_path": str(db_path.resolve()),
        "engine_signature": engine_signature,
        "index_digest": index_digest,
        "parser_version": PARSER_SCHEMA_VERSION,
        "qkv_catalog_digest": qkv_catalog_digest,
        "start": query_def.get("start", ""),
        "end": query_def.get("end", ""),
        "unit_basis": unit_basis,
    })

    if not refresh:
        cache = _load_cache(ext_dir)
        hit = cache.get(cache_key)
        if isinstance(hit, dict):
            fresh_enough = True
            if cfg.cache_ttl_seconds > 0 and hit.get("computed_at"):
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(hit["computed_at"]))).total_seconds()
                    if age > cfg.cache_ttl_seconds:
                        fresh_enough = False
                except ValueError:
                    fresh_enough = False
            if fresh_enough:
                res = dict(hit)
                res["cache_hit"] = True
                return res

    start = str(query_def.get("start") or "").strip()
    end = str(query_def.get("end") or "").strip()
    date_args: list[str] = []
    if start:
        date_args.extend(["--start", start])
    if end:
        date_args.extend(["--end", end])

    outcome_key = str(query_def.get("outcome_key") or "").strip()
    pos_vals = [str(v) for v in (query_def.get("positive_values") or []) if str(v).strip()]
    negatives = [str(v) for v in (query_def.get("negative_values") or []) if str(v).strip()]
    outcome_level = str(query_def.get("outcome_level") or "")
    event_unit_key = str(query_def.get("event_unit_key") or "").strip()
    unit_level = str(query_def.get("event_unit_level") or "").strip()
    allowed_relative = set(allowed_rel)
    allowed_paths = {str(vault_root.resolve() / rel) for rel in allowed_rel}

    def _verify_rows_inside_vault_root(rows_to_check: list[dict[str, Any]]) -> str | None:
        import os as _os
        norm_root = _os.path.normcase(_os.path.normpath(str(vault_root.resolve())))
        root_prefix = norm_root.rstrip("\\/") + _os.sep
        authorized = {_os.path.normcase(p) for p in allowed_paths}
        def _resolve_sp(raw_sp: str) -> str:
            p = Path(raw_sp)
            full = p.resolve() if p.is_absolute() else (vault_root / p).resolve()
            return _os.path.normcase(_os.path.normpath(str(full)))
        for r in rows_to_check:
            if not isinstance(r, dict):
                return "invalid_engine_source_row"
            sp = str(r.get("source_path") or "").strip()
            if not sp:
                if mode != "cross":
                    return "engine_source_missing"
                # Cross rows may carry nested `sources` instead of top-level `source_path`
                srcs = r.get("sources")
                if isinstance(srcs, list):
                    for s in srcs:
                        if isinstance(s, dict) and s.get("source_path"):
                            nsp = _resolve_sp(str(s["source_path"]))
                            if not nsp.startswith(root_prefix):
                                return "source_root_violation"
                            if nsp not in authorized:
                                return "source_scope_violation"
                continue
            nsp = _resolve_sp(sp)
            if not nsp.startswith(root_prefix):
                return "source_root_violation"
            if nsp not in authorized:
                return "source_scope_violation"
        return None

    if mode == "cross":
        x_key = str(query_def["x"])
        y_key = str(query_def["y"])
        eres = engine.query_all(db_path, "cross", ["--x", x_key, "--y", y_key, *date_args], scope_args)
        if not eres.ok or not eres.data:
            return {"ok": False, "error": eres.error}
        rows = eres.data.get("rows", [])
        viol = _verify_rows_inside_vault_root(rows)
        if viol:
            return {"ok": False, "error": viol}
        payload = {
            "ok": True,
            "study_type": "cross",
            "research_kind": str(query_def.get("research_kind") or "exploratory"),
            "graph_id": graph_id,
            "query_def": query_def,
            "cache_key": cache_key,
            "cache_hit": False,
            "index_digest": index_digest,
            "scope_hash": scope_hash,
            "qkv_catalog_digest": qkv_catalog_digest,
            "computed_at": _utc_now(),
            "truncated": bool(eres.data.get("truncated", False)),
            "records_with_both_values": int(eres.data.get("records_with_both_values", 0)),
            "rows": rows,
            "caveats": [
                "descriptive_association_not_causation",
                "cross_counts_records_per_value_pair_not_independent_events",
            ],
        }
    elif mode == "parent":
        conds = query_def.get("conditions")
        p_args: list[str] = list(date_args)
        if isinstance(conds, list) and conds:
            p_args.extend(["--conditions-json", json.dumps(conds, ensure_ascii=False)])
        else:
            p_args.extend(["--parent", str(query_def.get("parent", "")), "--child", str(query_def.get("child", ""))])
        eres = engine.query_all(db_path, "parent", p_args, scope_args)
        if not eres.ok or not eres.data:
            return {"ok": False, "error": eres.error}
        rows = eres.data.get("rows", [])
        viol = _verify_rows_inside_vault_root(rows)
        if viol:
            return {"ok": False, "error": viol}
        assoc_count = int(eres.data.get("associated_record_count", len({r.get("record_id") for r in rows})))
        payload = {
            "ok": True,
            "study_type": "parent",
            "research_kind": str(query_def.get("research_kind") or "exploratory"),
            "graph_id": graph_id,
            "query_def": query_def,
            "cache_key": cache_key,
            "cache_hit": False,
            "index_digest": index_digest,
            "scope_hash": scope_hash,
            "qkv_catalog_digest": qkv_catalog_digest,
            "computed_at": _utc_now(),
            "chain_count": int(eres.data.get("chain_count", len(rows))),
            "associated_record_count": assoc_count,
            "distinct_source_files": int(eres.data.get("distinct_source_files", len({r.get("source_path") for r in rows}))),
            "truncated": bool(eres.data.get("truncated", False)),
            "sample_chains": rows[:10],
            "caveats": ["chain_count_differs_from_independent_events", "descriptive_association_not_causation"],
        }
        if assoc_count < 20:
            payload["caveats"].append("small_sample_n_lt_20")
    else:
        key_q = str(query_def.get("key") or "").strip()
        val_q = str(query_def.get("value") or "").strip()
        q_args: list[str] = list(date_args)
        if key_q:
            q_args.extend(["--key", key_q])
        if val_q:
            q_args.extend(["--value", val_q])
        if query_def.get("same_item"):
            q_args.append("--same-item")
        eres = engine.query_all(db_path, "query", q_args, scope_args)
        if not eres.ok or not eres.data:
            return {"ok": False, "error": eres.error}
        group_recs = eres.data.get("rows", [])
        viol = _verify_rows_inside_vault_root(group_recs)
        if viol:
            return {"ok": False, "error": viol}
        if eres.data.get("truncated"):
            payload = {
                "ok": True, "study_type": "query", "cache_hit": False, "computed_at": _utc_now(),
                "truncated": True, "returned_row_count": len(group_recs), "caveats": [],
            }
        else:
            price_key = str(query_def.get("price_key") or "").strip()
            qty_key = str(query_def.get("qty_key") or "").strip()
            unit_key = str(query_def.get("unit_key") or "").strip()
            unit_conv = query_def.get("unit_conversions") if isinstance(query_def.get("unit_conversions"), dict) else None
            event_agg = str(query_def.get("event_aggregation") or "strict")
            try:
                group_stats = _stats_for_records(
                    group_recs, outcome_key=outcome_key, positive_values=pos_vals,
                    price_key=price_key, qty_key=qty_key, unit_key=unit_key, unit_conversions=unit_conv,
                    vault_root=vault_root, rules=rules, event_aggregation=event_agg,
                    outcome_level=outcome_level, negative_values=negatives,
                    unit_basis=unit_basis, event_unit_key=event_unit_key, event_unit_level=unit_level,
                    admission_policy=admission_policy, allowed_relative=allowed_relative,
                )
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

            # Optional baseline comparison against all scoped records having outcome_key
            baseline_stats: dict[str, Any] | None = None
            baseline_delta: dict[str, Any] | None = None
            baseline_truncated = False
            if outcome_key and query_def.get("compare_baseline", True):
                bres = engine.query_all(db_path, "query", ["--key", outcome_key, *date_args], scope_args)
                baseline_truncated = bool(bres.ok and bres.data and bres.data.get("truncated"))
                if bres.ok and bres.data and not baseline_truncated:
                    viol = _verify_rows_inside_vault_root(bres.data.get("rows", []))
                    if viol:
                        return {"ok": False, "error": viol}
                    baseline_stats = _stats_for_records(
                        bres.data.get("rows", []), outcome_key=outcome_key, positive_values=pos_vals,
                        price_key=price_key, qty_key=qty_key, unit_key=unit_key, unit_conversions=unit_conv,
                        vault_root=vault_root, rules=rules, event_aggregation=event_agg,
                        outcome_level=outcome_level, negative_values=negatives,
                        unit_basis=unit_basis, event_unit_key=event_unit_key, event_unit_level=unit_level,
                        admission_policy=admission_policy, allowed_relative=allowed_relative,
                    )
                    baseline_delta = {}
                    for metric in ("success_rate", "match_ratio", "numeric_positive_ratio", "numeric_mean"):
                        if metric in group_stats and metric in baseline_stats:
                            baseline_delta[f"{metric}_delta"] = round(group_stats[metric] - baseline_stats[metric], 4)

            caveats = ["descriptive_association_not_causation"]
            if outcome_key and query_def.get("compare_baseline", True) and baseline_stats is None:
                caveats.append("baseline_unavailable_or_truncated")
            if group_stats["unresolved_unit_count"]:
                caveats.append("records_excluded_unresolved_research_unit")
            if group_stats["identity_precision"] in ("location_or_uid_fallback", "mixed", "ancestor_scoped_only", "mixed_unverified"):
                caveats.append("unverified_event_identity_uid_fallback_not_exact_events")
            if group_stats.get("ancestor_only_record_count", 0) > 0:
                caveats.append("ancestor_event_id_not_propagated_to_children")
            if group_stats.get("duplicate_id_across_files_count", 0) > 0:
                caveats.append("duplicate_event_id_across_sources")
            if group_stats.get("same_key_multi_level_count", 0) > 0:
                caveats.append("same_key_present_at_multiple_levels")
            if group_stats["ambiguous_event_count"] > 0:
                caveats.append("ambiguous_multi_record_events_specify_policy")
            if group_stats["order_fallback_used"]:
                caveats.append("aggregation_order_without_timestamp_used_location")
            if group_stats["distinct_event_count"] < 5:
                caveats.append("very_small_sample_n_lt_5")
            elif group_stats["distinct_event_count"] < 20:
                caveats.append("small_sample_n_lt_20")
            if group_stats["missing_count"] > 0 or group_stats["unknown_count"] > 0:
                caveats.append("contains_missing_or_unknown_outcomes")

            payload = {
                "ok": True,
                "study_type": "query",
                "research_kind": str(query_def.get("research_kind") or "exploratory"),
                "graph_id": graph_id,
                "query_def": query_def,
                "cache_key": cache_key,
                "cache_hit": False,
                "index_digest": index_digest,
                "scope_hash": scope_hash,
                "qkv_catalog_digest": qkv_catalog_digest,
                "computed_at": _utc_now(),
                "truncated": bool(eres.data.get("truncated", False)),
                "pages_fetched": int(eres.data.get("pages_fetched", 1)),
                "group": group_stats,
                "baseline": baseline_stats,
                "baseline_delta": baseline_delta,
                "baseline_truncated": baseline_truncated,
                "caveats": caveats,
            }

    if payload["truncated"]:
        payload["statistics_status"] = "withheld_incomplete_result"
        payload["caveats"].append("incomplete_result_do_not_compute_statistics")
        if mode == "parent":
            payload["observed_chain_count"] = len(rows)
            for key in ("chain_count", "associated_record_count", "distinct_source_files"):
                payload.pop(key, None)
        elif mode == "cross":
            payload.pop("records_with_both_values", None)
            payload["observed_pair_count"] = len(rows)
            payload.pop("rows", None)

    try:
        if source_snapshot() != sources or compute_index_digest(db_path) != index_digest:
            return {"ok": False, "error": "source_or_index_changed_during_query_retry"}
    except (OSError, ValueError):
        return {"ok": False, "error": "source_scope_changed_retry"}

    # Save versioned cache
    ext_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(_compute_cache_file(ext_dir).with_suffix(".lock")):
        cache = _load_cache(ext_dir)
        cache[cache_key] = payload
        # Cap cache size conservatively to prevent unbounded growth
        if len(cache) > 200:
            oldest_keys = sorted(cache.keys(), key=lambda k: str(cache[k].get("computed_at", "")))[:50]
            for ok_k in oldest_keys:
                cache.pop(ok_k, None)
        _save_cache(ext_dir, cache)

    return payload


def format_research_layer(result: dict[str, Any], *, level: int = 1) -> dict[str, Any]:
    """Return token-compact L0 / L1 / L2 / L3 view without dropping caveats, counts, or negations."""
    if not result.get("ok"):
        return result
    if level >= 3:
        return result

    base: dict[str, Any] = {
        "ok": True,
        "level": f"L{level}",
        "study_type": result.get("study_type"),
        "research_kind": result.get("research_kind"),
        "cache_hit": result.get("cache_hit", False),
        "computed_at": result.get("computed_at", ""),
        "truncated": result.get("truncated", False),
        "caveats": result.get("caveats", []),
    }
    if result.get("truncated"):
        base["statistics_status"] = result["statistics_status"]
        for key in ("observed_chain_count", "observed_pair_count", "returned_row_count"):
            if key in result:
                base[key] = result[key]
        if level >= 2 and "sample_chains" in result:
            base["sample_chains"] = result["sample_chains"][:5]
        return base
    if result.get("study_type") == "query":
        if result.get("baseline_truncated"):
            base["baseline_truncated"] = True
        g = result.get("group", {})
        base["distinct_event_count"] = g.get("distinct_event_count", 0)
        base["associated_record_count"] = g.get("associated_record_count", 0)
        base["valid_outcome_samples"] = g.get("valid_outcome_samples", 0)
        for key in ("valid_unit_price_samples", "valid_numeric_samples", "success_rate_samples", "match_ratio_samples",
                    "pending_count", "unclassified_count", "unresolved_unit_count",
                    "success_samples", "failure_samples"):
            if g.get(key) or (key in ("success_samples", "failure_samples") and key in g):
                base[key] = g[key]
        if "match_ratio_samples" in g:
            base["rate_kind"] = "match_ratio"
        elif "success_rate_samples" in g:
            base["rate_kind"] = "success_rate"
        if level == 0:
            return base
        base["missing_count"] = g.get("missing_count", 0)
        base["zero_count"] = g.get("zero_count", 0)
        base["unknown_count"] = g.get("unknown_count", 0)
        base["not_applicable_count"] = g.get("not_applicable_count", 0)
        base["negation_count"] = g.get("negation_count", 0)
        base["unconvertible_count"] = g.get("unconvertible_count", 0)
        base["identity_precision"] = g.get("identity_precision", "none")
        base["denominator_basis"] = g.get("denominator_basis", "none")
        for opt_k in ("distinct_enclosing_event_count", "duplicate_id_across_files_count", "same_key_multi_level_count"):
            if g.get(opt_k, 0) > 0:
                base[opt_k] = g[opt_k]
        base["event_aggregation_policy"] = g.get("event_aggregation_policy", "strict")
        base["aggregation_status"] = g.get("aggregation_status", "exact")
        base["multi_record_event_count"] = g.get("multi_record_event_count", 0)
        base["ambiguous_event_count"] = g.get("ambiguous_event_count", 0)
        if g.get("ambiguous_events") and level >= 2:
            base["ambiguous_events"] = g["ambiguous_events"]
        for k in ("success_rate", "match_ratio", "numeric_positive_ratio", "numeric_mean", "numeric_min", "numeric_max", "unit_price_mean", "unit_price_min", "unit_price_max"):
            if k in g:
                base[k] = g[k]
        if result.get("baseline_delta"):
            base["baseline_delta"] = result["baseline_delta"]
        if level == 2:
            base["outcome_distribution"] = g.get("outcome_distribution", {})
            base["examples"] = g.get("examples", [])
            base["counterexamples"] = g.get("counterexamples", [])
        return base

    if result.get("study_type") == "parent":
        base["chain_count"] = result.get("chain_count", 0)
        base["associated_record_count"] = result.get("associated_record_count", 0)
        base["distinct_source_files"] = result.get("distinct_source_files", 0)
        if level >= 2:
            base["sample_chains"] = result.get("sample_chains", [])[:5]
        return base

    # cross
    rows = result.get("rows", [])
    base["records_with_both_values"] = result.get("records_with_both_values", 0)
    base["pair_count"] = len(rows)
    if level == 1:
        base["top_rows"] = rows[:10]
    elif level == 2:
        base["top_rows"] = rows[:25]
    return base
