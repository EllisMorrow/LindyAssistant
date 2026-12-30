"""Safe, idempotent, multi-mode Markdown structured-event writer.

Supports:
- Mode A (`journal`): daily notes, e.g. `journals/{year}_{month}_{day}.md`
- Mode B (`topic_prefix`): topic-prefixed notes, e.g. `pages/{topic}-{year}_{month}_{day}.md`
- Mode C (`explicit_file`): explicit target file (optional parent anchor line)
- Mode D (external ingress envelope): already-structured events processed with zero LLM tokens.

Write state machine (never confuses file write with engine indexing!):
  prepared -> validated -> written -> verified -> indexed | index_pending | conflict | failed
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..fsutil import atomic_write_json, atomic_write_text, file_lock
from ..admission import AdmissionPolicy
from .engine_client import admitted_source, normalize_rel_path, path_scope_state
from .config import StructuredConfig
from .quickkv_client import (
    compose_and_validate,
    load_quickkv_catalog_cache,
    render_hierarchical_lines,
    validate_against_catalog,
)

WRITE_STATES = (
    "prepared",
    "validated",
    "written",
    "verified",
    "indexed",
    "index_pending",
    "conflict",
    "failed",
)

_EVENT_ID_SAFE_RE = re.compile(r"[^A-Za-z0-9_.:-]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _detect_newline_and_bom(raw: bytes) -> tuple[bool, str]:
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if has_bom else raw
    nl = "\r\n" if b"\r\n" in body else "\n"
    return has_bom, nl


def _safe_rel_path(rel_str: str) -> str:
    return normalize_rel_path(rel_str)


@dataclass
class CaptureEvent:
    fields: dict[str, Any] = field(default_factory=dict)
    event_id: str = ""
    main_term: str = ""
    prefixes: list[str] = field(default_factory=list)
    suffixes: list[str] = field(default_factory=list)
    time_prefix: str = ""
    field_separator: str = " "
    ordered_fields: list[dict[str, Any]] | None = None
    note: str = ""
    topic: str = ""
    event_date: str = ""  # YYYY-MM-DD (defaults to UTC today when empty)
    target_rel_path: str = ""  # explicit override for Mode C
    anchor: str = ""  # optional parent heading/bullet text to append under
    source_kind: str = "structured_capture"  # or "external_event" / "manual_quickkv"
    expected_file_sha256: str = ""  # optional optimistic lock for concurrent edits
    domain: str = ""
    data_nature: str = "real"  # real | simulated | retrospective | synthetic
    # Optional hierarchical child observations / post-event feedbacks (lossless multi-level outline!)
    children: list[dict[str, Any]] = field(default_factory=list)
    module_id: str = ""
    main_group_id: str = ""
    prefix_group_ids: list[str] = field(default_factory=list)
    suffix_group_ids: list[str] = field(default_factory=list)

    def resolved_date(self) -> tuple[str, str, str]:
        if self.event_date:
            m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", self.event_date.strip())
            if not m:
                raise ValueError(f"invalid_event_date:{self.event_date}")
            return m.group(1), m.group(2), m.group(3)
        now = datetime.now(timezone.utc)
        return f"{now.year:04d}", f"{now.month:02d}", f"{now.day:02d}"

    def resolved_event_id(self, *, legacy: bool = False) -> str:
        if self.event_id.strip():
            event_id = self.event_id.strip()
            if len(event_id) > 120 or _EVENT_ID_SAFE_RE.search(event_id):
                raise ValueError("invalid_event_id")
            return event_id
        payload = {
            "main_term": self.main_term, "prefixes": self.prefixes, "suffixes": self.suffixes,
            "fields": self.fields, "note": self.note, "event_date": self.event_date,
            "topic": self.topic, "target": self.target_rel_path,
        }
        if not legacy:
            payload.update(
                fields=list(self.fields.items()), ordered_fields=self.ordered_fields,
                children=self.children, time_prefix=self.time_prefix, field_separator=self.field_separator,
                anchor=self.anchor, module_id=self.module_id,
                group_ids=[self.main_group_id, self.prefix_group_ids, self.suffix_group_ids],
                data_nature=self.data_nature, event_date="-".join(self.resolved_date()),
            )
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return "evt-" + hashlib.sha256(canonical).hexdigest()[:16 if legacy else 24]


def resolve_target_rel_path(cfg: StructuredConfig, event: CaptureEvent) -> str:
    if event.target_rel_path.strip():
        return _safe_rel_path(event.target_rel_path.strip())
    y, m, d = event.resolved_date()
    topic_clean = re.sub(r'[\\/:*?"<>|]+', "_", event.topic.strip()) or "记录"
    if cfg.write_mode == "explicit_file":
        return _safe_rel_path(cfg.write_template.format(year=y, month=m, day=d, topic=topic_clean))
    if cfg.write_mode == "topic_prefix":
        tpl = cfg.write_template if "{topic}" in cfg.write_template else "pages/{topic}-{year}_{month}_{day}.md"
        return _safe_rel_path(tpl.format(year=y, month=m, day=d, topic=topic_clean))
    # Default Mode A: daily journal
    tpl = cfg.write_template or "journals/{year}_{month}_{day}.md"
    return _safe_rel_path(tpl.format(year=y, month=m, day=d, topic=topic_clean))


def _ledger_path(ext_dir: Path, graph_id: str) -> Path:
    return ext_dir / f"capture_ledger_{graph_id}.json"


def _load_ledger(ext_dir: Path, graph_id: str) -> dict[str, dict[str, Any]]:
    fp = _ledger_path(ext_dir, graph_id)
    if not fp.exists():
        return {}
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_ledger(ext_dir: Path, graph_id: str, ledger: dict[str, dict[str, Any]]) -> None:
    ext_dir.mkdir(parents=True, exist_ok=True)
    fp = _ledger_path(ext_dir, graph_id)
    atomic_write_json(fp, ledger)


def _insert_block(existing_text: str, block_lines: list[str], *, anchor: str, nl: str) -> tuple[str, bool]:
    """Append block lines safely, preserving existing indentation/attributes/links.

    Returns (new_text, anchor_found). If anchor is empty, appends cleanly at EOF.
    If anchor is specified and found, appends as a child bullet under that block.
    """
    lines = existing_text.splitlines()
    if anchor:
        needle = anchor.strip()
        anchor_idx = -1
        anchor_indent = ""
        for i, line in enumerate(lines):
            stripped = line.lstrip(" \t")
            body = stripped[2:].strip() if stripped.startswith(("- ", "* ")) else stripped.strip()
            if body == needle or body.startswith(needle + " ") or (needle.startswith("#") and stripped.strip() == needle):
                anchor_idx = i
                anchor_indent = line[: len(line) - len(stripped)]
                break
        if anchor_idx != -1:
            unit = "\t" if "\t" in anchor_indent else "  "
            child_indent = anchor_indent + unit
            insert_at = anchor_idx + 1
            while insert_at < len(lines):
                ln = lines[insert_at]
                if not ln.strip():
                    break
                cur_ws = ln[: len(ln) - len(ln.lstrip(" \t"))]
                if len(cur_ws.expandtabs(2)) <= len(anchor_indent.expandtabs(2)):
                    break
                insert_at += 1
            indented = [child_indent + bl for bl in block_lines]
            new_lines = lines[:insert_at] + indented + lines[insert_at:]
            return nl.join(new_lines) + nl, True
        # Anchor missing: create anchor bullet at EOF cleanly and nest block underneath
        prefix_nl = nl if (existing_text and not existing_text.endswith(nl)) else ""
        sep = nl if existing_text.strip() else ""
        created = f"- {needle}" + nl + nl.join("  " + bl for bl in block_lines) + nl
        return existing_text + prefix_nl + sep + created, False

    if not existing_text:
        return nl.join(block_lines) + nl, True
    trailing = "" if existing_text.endswith(("\n", "\r\n")) else nl
    return existing_text + trailing + nl.join(block_lines) + nl, True


def _collect_expected_kv_pairs(
    fields_payload: dict[str, Any] | list[dict[str, Any]],
    children: list[dict[str, Any]] | None = None,
) -> tuple[list[tuple[str, list[str]]], int]:
    """Flatten expected (key_literal, [value_literals]) and node count for engine pre-parse verification."""
    pairs: list[tuple[str, list[str]]] = []
    nodes = 1

    def _tok_lit(spec: Any) -> str:
        if isinstance(spec, dict) and ("main" in spec or "prefixes" in spec or "suffixes" in spec):
            def _ct(x: Any) -> str:
                return str(x.get("text") if x.get("text") is not None else x.get("value", "")).strip() if isinstance(x, dict) else str(x or "").strip()
            pres = [_ct(p) for p in (spec.get("prefixes") or []) if _ct(p)]
            sufs = [_ct(s) for s in (spec.get("suffixes") or []) if _ct(s)]
            return "+".join(p for p in ("-".join(pres), _ct(spec.get("main")), "-".join(sufs)) if p)
        if isinstance(spec, dict) and ("text" in spec or "value" in spec):
            return str(spec.get("text") if spec.get("text") is not None else spec.get("value", "")).strip()
        if isinstance(spec, bool):
            return "是" if spec else "否"
        return str(spec).strip()

    items: list[tuple[Any, list[Any]]] = []
    if isinstance(fields_payload, dict):
        for k, v in fields_payload.items():
            items.append((k, v if isinstance(v, list) else ([v] if v is not None else [])))
    elif isinstance(fields_payload, list):
        for fobj in fields_payload:
            if isinstance(fobj, dict) and "key" in fobj:
                rv = fobj.get("values")
                vl = rv if isinstance(rv, list) else ([rv] if rv is not None else ([fobj["value"]] if "value" in fobj and fobj["value"] is not None else []))
                items.append((fobj["key"], vl))
    for k_spec, vlist in items:
        kl = _tok_lit(k_spec)
        vs = [_tok_lit(x) for x in vlist if x is not None and _tok_lit(x) != ""]
        if kl and vs:
            pairs.append((kl, vs))

    for ch in (children or []):
        if isinstance(ch, dict):
            cf = ch.get("ordered_fields") if ch.get("ordered_fields") is not None else (ch.get("fields") or {})
            cp, cn = _collect_expected_kv_pairs(cf, ch.get("children") or [])
            pairs.extend(cp)
            nodes += cn
    return pairs, nodes


def verify_semantic_fidelity(
    fields_payload: dict[str, Any] | list[dict[str, Any]],
    children: list[dict[str, Any]] | None,
    parsed_records: list[dict[str, Any]],
    *,
    expected_token_ok: bool = True,
    expected_node_lines: list[int] | None = None,
    draft_lines: list[str] | None = None,
    root_time_prefix: str = "",
    native_tokens: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify exact semantic preservation across ALL 6 corruption classes (never trusts ok:true alone!).

    Checks:
    1. Every expected (key, value) pair (including 2nd+ multi-values) exists in parsed records.
    2. Every child node's KV pairs appear in a record that ALSO carries its expected parent's
       KV pairs in its own lineage/context (catches deleted child, changed indent, AND feedback
       moved to a sibling event!).
    3. Timestamp inheritance: if a node specifies a 14-digit `时间` value, descendant records
       must carry an `effective_timestamp` matching that timestamp (unless overridden locally).
    4. Combo-token roles: honors `expected_token_ok` from QuickKV native verification.
    """
    def _tok_lit(spec: Any) -> str:
        if isinstance(spec, dict) and ("main" in spec or "prefixes" in spec or "suffixes" in spec):
            def _ct(x: Any) -> str:
                return str(x.get("text") if x.get("text") is not None else x.get("value", "")).strip() if isinstance(x, dict) else str(x or "").strip()
            pres = [_ct(p) for p in (spec.get("prefixes") or []) if _ct(p)]
            sufs = [_ct(s) for s in (spec.get("suffixes") or []) if _ct(s)]
            return "+".join(p for p in ("-".join(pres), _ct(spec.get("main")), "-".join(sufs)) if p)
        if isinstance(spec, dict) and ("text" in spec or "value" in spec):
            return str(spec.get("text") if spec.get("text") is not None else spec.get("value", "")).strip()
        if isinstance(spec, bool):
            return "是" if spec else "否"
        return str(spec).strip()

    native_literals = {token["path"]: token["literal"] for token in (native_tokens or [])
                       if isinstance(token, dict) and "path" in token and "literal" in token}

    def _node_pairs(fp: dict[str, Any] | list[dict[str, Any]], native_path: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        items: list[tuple[Any, list[Any]]] = []
        if isinstance(fp, dict):
            for k, v in fp.items():
                items.append((k, v if isinstance(v, list) else ([v] if v is not None else [])))
        elif isinstance(fp, list):
            for fobj in fp:
                if isinstance(fobj, dict) and "key" in fobj:
                    rv = fobj.get("values")
                    vl = rv if isinstance(rv, list) else ([rv] if rv is not None else ([fobj["value"]] if "value" in fobj and fobj["value"] is not None else []))
                    items.append((fobj["key"], vl))
        for index, (k_spec, vlist) in enumerate(items):
            field_path = f"{native_path}.fields[{index}]"
            kl = native_literals.get(f"{field_path}.key", _tok_lit(k_spec))
            for value_index, x in enumerate(vlist):
                if x is None:
                    continue
                vl = native_literals.get(f"{field_path}.values[{value_index}]", _tok_lit(x))
                if kl and vl != "":
                    out.append((kl, vl))
        return out

    # Index each parsed record's full (key -> set(values)), effective_timestamp, and line bounds
    rec_views: list[tuple[dict[str, set[str]], str]] = []
    global_pairs: dict[str, set[str]] = {}
    positioned_views: list[tuple[dict[int, Counter], tuple[int, ...], str]] = []
    parents: dict[int, int | None] = {}
    outline: list[tuple[int, int]] = []
    for line_no, raw in enumerate(draft_lines or [], 1):
        if not re.match(r"^[ \t]*[-*+]\s", raw):
            continue
        leading = raw[:len(raw) - len(raw.lstrip(" \t"))]
        indent = leading.count(" ") + 4 * leading.count("\t")
        while outline and outline[-1][0] >= indent:
            outline.pop()
        parents[line_no] = outline[-1][1] if outline else None
        outline.append((indent, line_no))
    pairs_by_line: dict[int, Counter] = {}
    times_by_line: dict[int, set[str]] = {}
    for r in parsed_records:
        if not isinstance(r, dict):
            continue
        rmap: dict[str, set[str]] = {}
        record_pairs: dict[int, Counter] = {}
        for v in (r.get("values") or r.get("record_values") or []):
            if isinstance(v, dict):
                kn = str(v.get("key_name") or "").strip()
                vn = str(v.get("value_name") or "").strip()
                if kn:
                    rmap.setdefault(kn, set()).add(vn)
                    global_pairs.setdefault(kn, set()).add(vn)
                    line = v.get("node_line")
                    if isinstance(line, int):
                        record_pairs.setdefault(line, Counter())[(kn, vn)] += 1
        for line, pairs in record_pairs.items():
            pairs_by_line[line] = pairs_by_line.get(line, Counter()) | pairs
        for node in r.get("lineage_json") or []:
            if isinstance(node, dict) and node.get("effective_timestamp"):
                times_by_line.setdefault(node.get("line_no"), set()).add(str(node["effective_timestamp"]))
        ctx_j = r.get("context_json") if isinstance(r.get("context_json"), dict) else {}
        eff_ts = str(r.get("effective_timestamp") or ctx_j.get("effective_timestamp") or "").strip()
        rec_views.append((rmap, eff_ts))
        lineage = tuple(node["line_no"] for node in (r.get("lineage_json") or [])
                        if isinstance(node, dict) and isinstance(node.get("line_no"), int))
        positioned_views.append((record_pairs, lineage, eff_ts))

    missing_pairs: list[str] = []
    broken_ancestry: list[str] = []
    broken_timestamps: list[str] = []
    remaining_lines = iter(expected_node_lines or [])
    used_legacy_views: Counter = Counter()

    def _walk(
        fp: dict[str, Any] | list[dict[str, Any]],
        chs: list[dict[str, Any]] | None,
        ancestor_pairs: list[tuple[str, str]],
        inherited_ts: str,
        path_label: str,
        time_prefix: str = "",
        expected_path: tuple[tuple[int | None, Counter], ...] = (),
    ) -> None:
        here = _node_pairs(fp, path_label.replace("root", "items[0].nodes[0]", 1))
        local_ts = inherited_ts
        explicit_time = re.search(r"(?<!\d)\d{14}(?!\d)", time_prefix)
        if explicit_time:
            local_ts = explicit_time.group()
        line = next(remaining_lines, None) if expected_node_lines is not None else None
        for kl, vl in here:
            if vl not in global_pairs.get(kl, set()):
                missing_pairs.append(f"{path_label}:{kl}:{vl}")
            if kl.endswith("时间") and re.fullmatch(r"\d{14}", vl):
                local_ts = vl
        if expected_node_lines is not None and here:
            wrong_counts = Counter(here) - pairs_by_line.get(line, Counter())
            missing_pairs.extend(f"{path_label}:{key}:{value}" for key, value in wrong_counts.elements())
        elif here:
            signature = tuple(sorted(here))
            used_legacy_views[signature] += 1
            matching_records = sum(all(vl in rmap.get(kl, set()) for kl, vl in here) for rmap, _ in rec_views)
            if used_legacy_views[signature] > matching_records:
                broken_ancestry.append(f"{path_label}:missing_distinct_occurrence")
        path = (*expected_path, (line, Counter(here)))
        if expected_node_lines is not None:
            required_lines = tuple(node_line for node_line, _ in path)
            if draft_lines is not None:
                outline_ok = line in parents and (not expected_path or parents[line] == expected_path[-1][0])
            else:
                outline_ok = line is not None
            def matches_positioned(view):
                pairs, lineage, _ = view
                if any(expected - pairs.get(node_line, Counter()) for node_line, expected in path):
                    return False
                # The engine can absorb same-scope nodes. Their precise field origins
                # and the draft outline support those nodes when lineage omits them.
                observed = tuple(node_line for node_line in required_lines if node_line in lineage)
                required = observed if draft_lines is not None else required_lines
                return bool(required) and any(
                    lineage[i:i + len(required)] == required for i in range(len(lineage))
                )
            matches = [view for view in positioned_views if matches_positioned(view)] if here else []
            if not outline_ok or (here and expected_path and not matches):
                broken_ancestry.append(f"{path_label}:expected_event_lineage")
        # Verify ancestry co-occurrence: if both ancestor_pairs and here are non-empty,
        # at least one parsed record MUST contain ALL of here AND ALL of ancestor_pairs!
        req_chain = ancestor_pairs + here
        if expected_node_lines is None and here and ancestor_pairs:
            matched_chain = any(
                all(vl in rmap.get(kl, set()) for kl, vl in req_chain)
                for rmap, _ in rec_views
            )
            if not matched_chain:
                broken_ancestry.append(f"{path_label}:expected_under={ancestor_pairs}->got_missing")
        # Verify timestamp inheritance when a 14-digit stamp was inherited
        if here and local_ts:
            matched_ts = any(
                all(vl in rmap.get(kl, set()) for kl, vl in here)
                and (eff_ts == local_ts)
                for rmap, eff_ts in rec_views
            )
            if expected_node_lines is not None:
                matched_ts = times_by_line[line] == {local_ts} if line in times_by_line else any(
                    eff_ts == local_ts for _, _, eff_ts in matches
                )
            # Only flag if the timestamp existed on disk (not a missing-pair duplicate error)
            if not matched_ts and not any(m.startswith(f"{path_label}:") for m in missing_pairs):
                broken_timestamps.append(f"{path_label}:expected_ts={local_ts}")
        for idx, ch in enumerate(chs or []):
            if isinstance(ch, dict):
                cf = ch.get("ordered_fields") if ch.get("ordered_fields") is not None else (ch.get("fields") or {})
                _walk(cf, ch.get("children") or [], req_chain, local_ts, f"{path_label}.children[{idx}]", str(ch.get("time_prefix") or ""), path)

    _walk(fields_payload, children, [], "", "root", root_time_prefix)

    ok = expected_token_ok and not missing_pairs and not broken_ancestry and not broken_timestamps
    return {
        "ok": ok,
        "status": "passed" if ok else "failed",
        "record_count": len(rec_views),
        "missing_pairs": missing_pairs,
        "broken_ancestry": broken_ancestry,
        "broken_timestamps": broken_timestamps,
        "token_roles_ok": expected_token_ok,
    }


def _target_research_visibility(rel_path: str, rules: Any | None) -> tuple[str, str]:
    """Return `(research_visibility, reason)` for a target vault-relative path."""
    if rules is None:
        return "unknown_rules", ""
    state = path_scope_state(rel_path, rules)
    if state == "excluded":
        return "excluded", "target_page_is_excluded_by_scope_rules"
    if state == "readable":
        return "queryable", ""
    return "catalog_only_not_queryable", "target_page_is_catalog_only_grant_body_or_use_authorized_structured_page"


def _finish_index(record, target_file, rel_path, event_id, visibility, reason, index_callback, verify_callback):
    if index_callback is None:
        record["state"] = "index_pending" if visibility in ("queryable", "unknown_rules") else "written_not_queryable"
        return "", visibility, reason
    try:
        ok, error = index_callback(target_file)
    except Exception as exc:
        ok, error = False, str(exc)
    if not ok:
        record.update(state="index_pending", index_error=error)
        return error, visibility, reason
    if visibility not in ("queryable", "unknown_rules"):
        record.update(state="written_not_queryable", visibility_reason=reason)
        return "", visibility, reason
    if verify_callback is not None:
        try:
            ok, error = verify_callback(target_file, rel_path, event_id)
        except Exception as exc:
            ok, error = False, str(exc)
        if not ok:
            reason = error or "post_write_query_check_failed"
            record.update(state="written_not_queryable", visibility_reason=reason)
            return reason, "not_verified_in_index", reason
    record.update(state="indexed", indexed_at=_utc_now())
    record.pop("index_error", None)
    return "", visibility, reason


def capture_structured_event(
    *,
    vault_root: Path,
    ext_dir: Path,
    graph_id: str,
    cfg: StructuredConfig,
    event: CaptureEvent,
    qkv_exe: Path | None = None,
    dry_run: bool = False,
    index_callback: Any | None = None,
    verify_queryable_callback: Any | None = None,
    engine_client: Any | None = None,
    rules: Any | None = None,
    admission_policy: AdmissionPolicy | None = None,
) -> dict[str, Any]:
    """Validate, idempotently write, read-back verify, and optionally index one event.

    Single, batch, dry-run, and real commit all share the SAME native rendering,
    token verification, anchor check, conflict check, and engine pre-parse pipeline!
    """
    if not cfg.can_capture:
        return {
            "ok": False,
            "state": "failed",
            "error": "structured_capture_not_enabled",
        }
    if not cfg.allows_graph(graph_id):
        return {
            "ok": False,
            "state": "failed",
            "error": f"graph_not_authorized_for_extension:{graph_id}",
        }

    try:
        event_id = event.resolved_event_id()
        rel_path = resolve_target_rel_path(cfg, event)
    except ValueError as exc:
        return {"ok": False, "state": "failed", "error": str(exc)}

    try:
        target_file = admitted_source(vault_root, rel_path, admission_policy)
        scope_state = path_scope_state(rel_path, rules) if rules is not None else "readable"
    except (OSError, ValueError) as exc:
        return {"ok": False, "state": "failed", "event_id": event_id, "error": str(exc)}
    if scope_state in ("excluded", "catalog") or (scope_state == "ungranted" and target_file.exists()):
        return {"ok": False, "state": "failed", "event_id": event_id, "error": "target_write_scope_denied"}

    # Step 1: Prepare unified field payload (dict OR ordered_fields preserving duplicate/combo keys!)
    if event.ordered_fields is not None:
        fields_payload: dict[str, Any] | list[dict[str, Any]] = list(event.ordered_fields)
        fields_for_cat: dict[str, Any] = {}
        for fobj in fields_payload:
            if isinstance(fobj, dict) and isinstance(fobj.get("key"), str):
                vs = fobj.get("values")
                if isinstance(vs, list) and len(vs) == 1:
                    fields_for_cat[fobj["key"]] = vs[0]
        if event.data_nature and event.data_nature != "real" and not any(isinstance(f, dict) and f.get("key") == "数据性质" for f in fields_payload):
            fields_payload.append({"key": "数据性质", "values": [event.data_nature]})
    else:
        fields_dict = dict(event.fields)
        if event.data_nature and event.data_nature != "real" and "数据性质" not in fields_dict:
            fields_dict["数据性质"] = event.data_nature
        fields_payload = fields_dict
        fields_for_cat = fields_dict

    # Step 2: Native QuickKV compose + full token-level recognize verification (NEVER skips children!)
    composed = compose_and_validate(
        qkv_exe,
        fields_payload,
        main_term=event.main_term,
        prefixes=event.prefixes,
        suffixes=event.suffixes,
        time_prefix=event.time_prefix,
        note=event.note,
        children=event.children or None,
        module_id=event.module_id,
        field_separator=event.field_separator,
        main_group_id=event.main_group_id,
        prefix_group_ids=event.prefix_group_ids,
        suffix_group_ids=event.suffix_group_ids,
        data_root=cfg.quickkv_data_root,
        mode=cfg.quickkv_mode,
    )
    if not composed.get("ok"):
        return {
            "ok": False,
            "state": "failed",
            "event_id": event_id,
            "error": composed.get("error", "compose_failed"),
        }

    # Check QuickKV catalog composition constraints when cache is available (preflight hint only!)
    qcache = load_quickkv_catalog_cache(ext_dir)
    cat_check = validate_against_catalog(
        qcache,
        fields=fields_for_cat,
        module_id=event.module_id,
        main_group_id=event.main_group_id,
        prefix_group_ids=event.prefix_group_ids,
        suffix_group_ids=event.suffix_group_ids,
    )
    if cat_check["checked"] and not cat_check["valid"] and composed.get("composer_source") != "quickkv_native_compose":
        return {
            "ok": False,
            "state": "failed",
            "event_id": event_id,
            "error": "quickkv_catalog_validation_failed",
            "validation_issues": cat_check["issues"],
            "validation_authority": cat_check.get("validation_authority", "lindy_preflight_hint"),
        }

    qkv_vstatus = str(composed.get("verification_status") or "render_only")
    if qkv_vstatus == "blocked":
        return {
            "ok": False,
            "state": "failed",
            "event_id": event_id,
            "error": "quickkv_token_verification_blocked",
            "token_verification": composed.get("token_verification"),
        }

    block_lines = list(composed["lines"])
    content_sha256 = hashlib.sha256("\n".join(block_lines).encode("utf-8")).hexdigest()[:16]
    if not event.event_id.strip():
        # Preserve retries from the old hash format only when the receipt proves
        # that the prior event had the same rendered content and destination.
        prior_id = event.resolved_event_id(legacy=True)
        prior = _load_ledger(ext_dir, graph_id).get(prior_id, {})
        if prior.get("target_rel_path") == rel_path and prior.get("content_sha256") == content_sha256:
            event_id = prior_id
    # Attach stable event id as Logseq-style inline property on the head block for idempotency & dedup
    if block_lines:
        block_lines.insert(1, f"  lindy-event-id:: {event_id}")

    # Step 3: Shared file context, anchor check, and engine pre-parse (for BOTH dry_run AND real commit!)
    def _event_id_present_on_disk(text: str, eid: str) -> bool:
        return re.search(rf"^[ \t]*lindy-event-id::[ \t]*{re.escape(eid)}[ \t\r]*$", text, re.MULTILINE) is not None

    def _event_block_matches(text: str) -> bool:
        lines = text.splitlines()
        marker = f"lindy-event-id:: {event_id}"
        locations = [index for index, line in enumerate(lines) if line.strip() == marker]
        if len(locations) != 1 or locations[0] == 0:
            return False
        start = locations[0] - 1
        indent = lines[start][:len(lines[start]) - len(lines[start].lstrip(" \t"))]
        return lines[start:start + len(block_lines)] == [indent + line for line in block_lines]

    def _run_engine_preparse(draft_text: str) -> dict[str, Any]:
        if engine_client is None or not hasattr(engine_client, "parse_markdown") or not engine_client.is_configured():
            return {"status": "not_run", "missing_pairs": [], "broken_ancestry": [], "broken_timestamps": []}
        pres = engine_client.parse_markdown(draft_text, source_path=rel_path)
        if not pres.ok or not pres.data:
            return {"status": "failed", "error": pres.error, "missing_pairs": [], "broken_ancestry": [], "broken_timestamps": []}
        recs = pres.data.get("records") if isinstance(pres.data.get("records"), list) else []
        draft_lines = draft_text.splitlines()
        marker = f"lindy-event-id:: {event_id}"
        markers = [index for index, text in enumerate(draft_lines) if text.strip() == marker]
        if len(markers) != 1 or markers[0] == 0:
            return {"status": "failed", "error": "event_marker_missing_or_ambiguous"}
        start = markers[0] - 1
        node_lines = [index + 1 for index in range(start, min(len(draft_lines), start + len(block_lines)))
                      if re.match(r"^[ 	]*[-*+]\s", draft_lines[index])]
        sem = verify_semantic_fidelity(
            fields_payload,
            event.children or None,
            recs,
            expected_token_ok=qkv_vstatus not in ("blocked", "warning"),
            expected_node_lines=node_lines,
            draft_lines=draft_lines,
            root_time_prefix=event.time_prefix,
            native_tokens=composed.get("expected_tokens"),
        )
        sem["time_prefix_fingerprint"] = pres.data.get("time_prefix_fingerprint", "")
        return sem

    validation_authority = str(cat_check.get("validation_authority") or "none")
    composer_source = str(composed.get("composer_source") or "lindy_compat_renderer")
    anchor = event.anchor.strip() or cfg.default_anchor.strip()
    research_visibility, visibility_reason = _target_research_visibility(rel_path, rules)

    if dry_run:
        existed = target_file.exists()
        text_body = ""
        nl = "\n"
        conflict_err = ""
        already_on_disk = False
        if existed:
            raw_bytes = target_file.read_bytes()
            cur_sha = _sha256_bytes(raw_bytes)
            if event.expected_file_sha256 and event.expected_file_sha256 != cur_sha:
                conflict_err = "file_modified_concurrently"
            has_bom, nl = _detect_newline_and_bom(raw_bytes)
            text_body = (raw_bytes[3:] if has_bom else raw_bytes).decode("utf-8", errors="replace")
            already_on_disk = _event_id_present_on_disk(text_body, event_id)
        with file_lock(_ledger_path(ext_dir, graph_id).with_suffix(".lock")):
            prev = _load_ledger(ext_dir, graph_id).get(event_id)
        if prev is not None and str(prev.get("content_sha256", "")) not in ("", content_sha256):
            conflict_err = conflict_err or "event_id_content_conflict"
        preview_text, anchor_found = _insert_block(text_body, block_lines, anchor=anchor, nl=nl)
        eparse = _run_engine_preparse(preview_text)
        ver_dict = composed.get("token_verification") if isinstance(composed.get("token_verification"), dict) else {}
        role_exp = int(ver_dict.get("role_expected_count", 0))
        ver_cnt = int(ver_dict.get("verified_count", ver_dict.get("recovered_count", 0)))
        has_event_roles = bool(
            event.prefixes or event.suffixes
            or any(isinstance(ch, dict) and (ch.get("prefixes") or ch.get("suffixes")) for ch in (event.children or []))
            or (isinstance(fields_payload, list) and any(
                isinstance(f, dict) and (
                    (isinstance(f.get("key"), dict) and ("prefixes" in f["key"] or "suffixes" in f["key"] or "main" in f["key"]))
                    or any(isinstance(v, dict) and ("prefixes" in v or "suffixes" in v or "main" in v) for v in (f.get("values") or []))
                )
                for f in fields_payload
            ))
        )
        roles_fully_verified = (qkv_vstatus == "verified" and role_exp > 0 and ver_cnt == role_exp)
        if eparse["status"] == "passed" and (roles_fully_verified or (not has_event_roles and qkv_vstatus == "plain_ok")):
            validation_status = "validated_full"
        elif qkv_vstatus in ("verified", "plain_ok", "warning") or eparse["status"] == "passed":
            validation_status = "validated_partial"
        else:
            validation_status = "unvalidated"
        if conflict_err:
            return {
                "ok": False,
                "state": "conflict",
                "dry_run": True,
                "event_id": event_id,
                "error": conflict_err,
                "target_rel_path": rel_path,
                "anchor_found": anchor_found if anchor else True,
            }
        return {
            "ok": eparse["status"] != "failed",
            "state": "ready_to_commit" if eparse["status"] != "failed" else "blocked",
            "dry_run": True,
            "event_id": event_id,
            "content_sha256": content_sha256,
            "target_rel_path": rel_path,
            "anchor_found": anchor_found if anchor else True,
            "already_on_disk": already_on_disk,
            "research_visibility": research_visibility,
            "visibility_reason": visibility_reason,
            "validated_by": composed["validated_by"],
            "composer_source": composer_source,
            "validation_status": validation_status,
            "validation_authority": validation_authority,
            "verification": {
                "quickkv": qkv_vstatus,
                "catalog_preflight": "passed" if cat_check.get("checked") and cat_check.get("valid") else "not_run",
                "engine_parse": eparse,
            },
            "token_verification": composed.get("token_verification"),
            "rendered": "\n".join(block_lines),
            "warning": composed.get("warning", ""),
        }

    lock_path = ext_dir / f"write_{hashlib.sha256(str(target_file).encode('utf-8')).hexdigest()[:16]}.lock"
    ledger_lock = _ledger_path(ext_dir, graph_id).with_suffix(".lock")
    ext_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(lock_path):
        try:
            admitted_source(vault_root, rel_path, admission_policy)
            if scope_state == "ungranted" and target_file.exists():
                return {"ok": False, "state": "failed", "event_id": event_id, "error": "target_write_scope_denied"}
        except (OSError, ValueError) as exc:
            return {"ok": False, "state": "failed", "event_id": event_id, "error": str(exc)}
        with file_lock(ledger_lock):
            ledger = _load_ledger(ext_dir, graph_id)
            prev = ledger.get(event_id)
        if prev is not None and prev.get("state") in ("written", "verified", "indexed", "index_pending", "written_not_queryable"):
            # Same event_id with DIFFERENT content -> explicit conflict (never silently drop edits!)
            prev_csha = str(prev.get("content_sha256", ""))
            if (prev_csha and prev_csha != content_sha256) or prev.get("target_rel_path") != rel_path:
                return {
                    "ok": False,
                    "state": "conflict",
                    "event_id": event_id,
                    "error": "event_id_content_conflict",
                    "existing_content_sha256": prev_csha,
                    "incoming_content_sha256": content_sha256,
                    "target_rel_path": prev.get("target_rel_path", rel_path),
                }
            # Reconcile ledger state against ACTUAL disk content (detect manual edit/deletion!)
            disk_state = "deleted_on_disk"
            same_block = False
            if target_file.is_file():
                try:
                    raw_now = target_file.read_bytes()
                    txt_now = (raw_now[3:] if raw_now.startswith(b"\xef\xbb\xbf") else raw_now).decode("utf-8", errors="replace")
                    same_block = _event_block_matches(txt_now)
                    if same_block:
                        disk_state = "present_matched" if prev.get("file_sha256") == _sha256_bytes(raw_now) else "modified_on_disk"
                    elif _event_id_present_on_disk(txt_now, event_id):
                        disk_state = "modified_on_disk"
                except OSError:
                    disk_state = "unreadable_on_disk"

            # Idempotent retry: NEVER duplicate the record!
            if prev.get("state") in ("index_pending", "verified", "written_not_queryable") and index_callback is not None and same_block:
                idx_err, vis_now, vis_reason_now = _finish_index(
                    prev, target_file, rel_path, event_id, research_visibility, visibility_reason,
                    index_callback, verify_queryable_callback,
                )
                with file_lock(ledger_lock):
                    ledger = _load_ledger(ext_dir, graph_id)
                    ledger[event_id] = prev
                    _save_ledger(ext_dir, graph_id, ledger)
                return {
                    "ok": True, "duplicate_prevented": True, "disk_state": disk_state,
                    "event_id": event_id, "state": prev["state"], "target_rel_path": rel_path,
                    "index_error": idx_err, "research_visibility": vis_now, "visibility_reason": vis_reason_now,
                }
            return {
                "ok": same_block,
                "duplicate_prevented": True,
                "disk_state": disk_state,
                "event_id": event_id,
                "state": prev["state"],
                "target_rel_path": prev.get("target_rel_path", rel_path),
                "written_at": prev.get("written_at", ""),
            }

        # Read existing file safely (preserve BOM, newline, indentation, links, IDs)
        existed = target_file.exists()
        if existed:
            raw_bytes = target_file.read_bytes()
            cur_sha = _sha256_bytes(raw_bytes)
            if event.expected_file_sha256 and event.expected_file_sha256 != cur_sha:
                return {
                    "ok": False,
                    "state": "conflict",
                    "event_id": event_id,
                    "error": "file_modified_concurrently",
                    "expected_sha256": event.expected_file_sha256,
                    "actual_sha256": cur_sha,
                }
            has_bom, nl = _detect_newline_and_bom(raw_bytes)
            try:
                text_body = (raw_bytes[3:] if has_bom else raw_bytes).decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                return {
                    "ok": False,
                    "state": "failed",
                    "event_id": event_id,
                    "error": "non_utf8_target_file",
                }
            # Full-line on-disk idempotency check (prevents ev-1 colliding with ev-10!)
            if _event_id_present_on_disk(text_body, event_id):
                if not _event_block_matches(text_body):
                    return {"ok": False, "state": "conflict", "event_id": event_id, "error": "event_id_content_conflict"}
                with file_lock(ledger_lock):
                    ledger = _load_ledger(ext_dir, graph_id)
                    ledger[event_id] = {
                        "state": "verified",
                        "target_rel_path": rel_path,
                        "file_sha256": cur_sha,
                        "content_sha256": content_sha256,
                        "written_at": _utc_now(),
                        "validated_by": composed["validated_by"],
                        "source_kind": event.source_kind,
                    }
                    _save_ledger(ext_dir, graph_id, ledger)
                return {
                    "ok": True,
                    "duplicate_prevented": True,
                    "disk_state": "present_matched",
                    "event_id": event_id,
                    "state": "verified",
                    "target_rel_path": rel_path,
                }
        else:
            has_bom, nl = False, "\n"
            text_body = ""

        new_text, anchor_found = _insert_block(text_body, block_lines, anchor=anchor, nl=nl)
        # Pre-parse final bytes with real lindy-engine BEFORE writing to disk!
        eparse = _run_engine_preparse(new_text)
        if eparse["status"] == "failed":
            return {
                "ok": False,
                "state": "failed",
                "event_id": event_id,
                "error": "engine_preparse_semantic_mismatch",
                "engine_parse": eparse,
            }
        # Honest validation_status: NEVER stamp validated_full when structured roles are unverified!
        ver_dict = composed.get("token_verification") if isinstance(composed.get("token_verification"), dict) else {}
        role_exp = int(ver_dict.get("role_expected_count", 0))
        ver_cnt = int(ver_dict.get("verified_count", ver_dict.get("recovered_count", 0)))
        has_event_roles = bool(
            event.prefixes or event.suffixes
            or any(isinstance(ch, dict) and (ch.get("prefixes") or ch.get("suffixes")) for ch in (event.children or []))
            or (isinstance(fields_payload, list) and any(
                isinstance(f, dict) and (
                    (isinstance(f.get("key"), dict) and ("prefixes" in f["key"] or "suffixes" in f["key"] or "main" in f["key"]))
                    or any(isinstance(v, dict) and ("prefixes" in v or "suffixes" in v or "main" in v) for v in (f.get("values") or []))
                )
                for f in fields_payload
            ))
        )
        roles_fully_verified = (qkv_vstatus == "verified" and role_exp > 0 and ver_cnt == role_exp)
        if eparse["status"] == "passed" and (roles_fully_verified or (not has_event_roles and qkv_vstatus == "plain_ok")):
            validation_status = "validated_full"
        elif qkv_vstatus in ("verified", "plain_ok", "warning") or eparse["status"] == "passed":
            validation_status = "validated_partial"
        else:
            validation_status = "unvalidated"
        role_validation_status = (
            "verified" if roles_fully_verified
            else ("unverified_roles" if has_event_roles else ("not_applicable_plain" if qkv_vstatus == "plain_ok" else qkv_vstatus))
        )

        out_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + new_text.encode("utf-8")

        tmp_path = None
        try:
            admitted_source(vault_root, rel_path, admission_policy)
            target_file.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=f".{target_file.name}.", suffix=".lindy.tmp", dir=target_file.parent)
            tmp_path = Path(name)
            with os.fdopen(fd, "wb") as fh:
                fh.write(out_bytes)
                fh.flush()
                os.fsync(fh.fileno())
            admitted_source(vault_root, rel_path, admission_policy)
            if target_file.exists() != existed or (existed and target_file.read_bytes() != raw_bytes):
                return {"ok": False, "state": "conflict", "event_id": event_id, "error": "file_modified_concurrently"}
            os.replace(tmp_path, target_file)
        except (OSError, ValueError) as exc:
            return {
                "ok": False, "state": "failed", "event_id": event_id,
                "error": f"write_failed:{exc.__class__.__name__}",
            }
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

        # Full-line read-back verify
        verify_bytes = target_file.read_bytes()
        verify_sha = _sha256_bytes(verify_bytes)
        verify_text = (verify_bytes[3:] if verify_bytes.startswith(b"\xef\xbb\xbf") else verify_bytes).decode("utf-8", errors="replace")
        if verify_bytes != out_bytes or not _event_block_matches(verify_text):
            return {
                "ok": False,
                "state": "failed",
                "event_id": event_id,
                "error": "readback_verification_failed",
            }

        record: dict[str, Any] = {
            "state": "verified",
            "target_rel_path": rel_path,
            "file_sha256": verify_sha,
            "content_sha256": content_sha256,
            "written_at": _utc_now(),
            "validated_by": composed["validated_by"],
            "composer_source": composer_source,
            "validation_status": validation_status,
            "validation_authority": validation_authority,
            "source_kind": event.source_kind,
            "anchor_found": anchor_found if anchor else True,
            "domain": event.domain,
            "data_nature": event.data_nature,
        }
        # Persist `verified` under graph ledger lock BEFORE indexing so crashes never duplicate!
        with file_lock(ledger_lock):
            ledger = _load_ledger(ext_dir, graph_id)
            ledger[event_id] = record
            _save_ledger(ext_dir, graph_id, ledger)

        idx_err, vis_now, vis_reason_now = _finish_index(
            record, target_file, rel_path, event_id, research_visibility, visibility_reason,
            index_callback, verify_queryable_callback,
        )
        record["role_validation_status"] = role_validation_status
        with file_lock(ledger_lock):
            ledger = _load_ledger(ext_dir, graph_id)
            ledger[event_id] = record
            _save_ledger(ext_dir, graph_id, ledger)

    return {
        "ok": True,
        "event_id": event_id,
        "state": record["state"],
        "research_visibility": vis_now,
        "visibility_reason": vis_reason_now,
        "format_status": "passed",
        "role_validation_status": role_validation_status,
        "engine_parse_status": eparse["status"],
        "target_rel_path": rel_path,
        "file_sha256": verify_sha,
        "content_sha256": content_sha256,
        "validated_by": composed["validated_by"],
        "composer_source": composer_source,
        "validation_status": validation_status,
        "validation_authority": validation_authority,
        "anchor_found": record["anchor_found"],
        "duplicate_prevented": False,
        "warning": composed.get("warning", "") or idx_err,
    }


def capture_structured_batch(
    *,
    vault_root: Path,
    ext_dir: Path,
    graph_id: str,
    cfg: StructuredConfig,
    events: list[CaptureEvent],
    qkv_exe: Path | None = None,
    dry_run: bool = False,
    index_callback: Any | None = None,
    verify_queryable_callback: Any | None = None,
    engine_client: Any | None = None,
    rules: Any | None = None,
    admission_policy: AdmissionPolicy | None = None,
) -> dict[str, Any]:
    if not events:
        return {"ok": False, "error": "empty_events_batch", "total": 0, "succeeded": 0, "failed": 0, "results": []}
    results = [
        capture_structured_event(
            vault_root=vault_root,
            ext_dir=ext_dir,
            graph_id=graph_id,
            cfg=cfg,
            event=ev,
            qkv_exe=qkv_exe,
            dry_run=dry_run,
            index_callback=None,
            verify_queryable_callback=None,
            engine_client=engine_client,
            rules=rules,
            admission_policy=admission_policy,
        )
        for ev in events
    ]
    pending = [result for result in results if result.get("ok") and result.get("state") == "index_pending"]
    if pending and index_callback is not None and not dry_run:
        try:
            scan = index_callback(vault_root / pending[0]["target_rel_path"])
        except Exception as exc:
            scan = (False, str(exc))
        ledger_lock = _ledger_path(ext_dir, graph_id).with_suffix(".lock")
        for result in pending:
            rel = result["target_rel_path"]
            eid = result["event_id"]
            visibility, reason = _target_research_visibility(rel, rules)
            update = {}
            error, visibility, reason = _finish_index(
                update, vault_root.resolve() / rel, rel, eid, visibility, reason,
                lambda _: scan, verify_queryable_callback,
            )
            with file_lock(ledger_lock):
                ledger = _load_ledger(ext_dir, graph_id)
                if ledger.get(eid, {}).get("state") == "index_pending":
                    ledger[eid].update(update, research_visibility=visibility)
                    _save_ledger(ext_dir, graph_id, ledger)
            result.update(state=update["state"], research_visibility=visibility, visibility_reason=reason, index_error=error)

    succeeded = sum(1 for r in results if r.get("ok"))
    indexed_verified = sum(1 for r in results if r.get("ok") and r.get("state") == "indexed")
    written_not_queryable = sum(1 for r in results if r.get("ok") and r.get("state") == "written_not_queryable")
    index_pending = sum(1 for r in results if r.get("ok") and r.get("state") == "index_pending")
    duplicates = sum(1 for r in results if r.get("duplicate_prevented"))
    conflicts = sum(1 for r in results if r.get("state") == "conflict")
    failed = len(results) - succeeded
    return {
        "ok": failed == 0,
        "total": len(results),
        "succeeded": succeeded,
        "indexed_verified": indexed_verified,
        "written_not_queryable": written_not_queryable,
        "index_pending": index_pending,
        "duplicates_prevented": duplicates,
        "conflicts": conflicts,
        "failed": failed,
        "results": results,
    }
