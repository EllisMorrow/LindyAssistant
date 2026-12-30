"""CLI subcommand registration and dispatch for optional structured research.

Kept in its own module so core `__main__.py` stays tiny and untouched when the
extension is disabled. All 6 commands share a consistent L0/L1/L2/L3 JSON output
and strict pre-query permission intersection.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from ..admission import load_admission_policy
from ..graphs import resolve_graph_arg
from ..paths import resolve_paths
from ..scope import ScopeRules, load_persisted_rules_checked
from ..tools import get_tool_path
from .backup_assets import export_structured_assets, restore_structured_assets
from .config import (
    STRUCTURED_MODES,
    WRITE_MODES,
    StructuredConfig,
    extension_dir,
    load_structured_config,
    resolve_engine_db_path,
    save_structured_config,
)
from .engine_client import (
    EngineClient,
    admitted_source,
    build_scope_filter_args,
    collect_allowed_rel_paths,
    compute_index_digest,
    write_scope_manifest,
)
from .evidence import (
    attach_structured_evidence,
    check_evidence_freshness,
    list_structured_evidence,
    suggest_old_knowledge_links,
)
from .quickkv_client import (
    load_quickkv_catalog_cache,
    refresh_quickkv_catalog,
    suggest_quickkv_candidates,
    discover_quickkv_templates,
    QuickKVCatalogCache,
)
from .research import (
    clear_rebuildable_caches,
    format_research_layer,
    load_study_definition,
    run_structured_research,
    save_study_definition,
)
from .writer import CaptureEvent, capture_structured_batch, capture_structured_event

STRUCTURED_COMMANDS = (
    "structured-status",
    "structured-config",
    "structured-capture",
    "structured-research",
    "structured-evidence",
    "structured-refresh",
    "structured-cache",
    "structured-backup",
)


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data-root", default=None)
    p.add_argument("--trial", action="store_true")
    p.add_argument("--json", action="store_true")


def register_structured_subparsers(sub: argparse._SubParsersAction) -> None:
    p_st = sub.add_parser("structured-status", help="Read-only status of the optional structured-research extension.")
    p_st.add_argument("--graph", default=None)
    p_st.add_argument("--query", default="", help="Optional term to filter QuickKV candidate glossary locally.")
    p_st.add_argument("--template-id", default="", help="Fetch one committed QuickKV snippet by stable ID.")
    p_st.add_argument("--discover", action="store_true", help="Compact 1-call overview of QuickKV modules, groups, roles, values (excluding categories), and numeric constraints.")
    p_st.add_argument("--limit", type=int, default=12, help="Max groups/modules returned by --discover/--query.")
    p_st.add_argument("--deep", action="store_true", help="Probe QuickKV and engine CLI capabilities.")
    p_st.add_argument("--schema", action="store_true", help="Emit concise JSON schemas and minimal examples (zero doc lookup needed).")
    _add_common_flags(p_st)

    p_cfg = sub.add_parser("structured-config", help="Configure optional structured-research extension (default: disabled).")
    p_cfg.add_argument("--graph", default=None)
    p_cfg.add_argument("--template-topic", default=None)
    p_cfg.add_argument("--template-id", default=None)
    p_cfg.add_argument("--mode", choices=STRUCTURED_MODES, default=None)
    p_cfg.add_argument("--allow-graph", action="append", default=None, help="Authorize a graph_id (repeatable).")
    p_cfg.add_argument("--clear-graphs", action="store_true")
    p_cfg.add_argument("--allow-prefix", action="append", default=None, help="Restrict to filename prefix (repeatable).")
    p_cfg.add_argument("--write-mode", choices=WRITE_MODES, default=None)
    p_cfg.add_argument("--write-template", default=None)
    p_cfg.add_argument("--default-anchor", default=None)
    p_cfg.add_argument("--engine-db", default=None)
    p_cfg.add_argument("--engine-cli", default=None)
    p_cfg.add_argument("--engine-python", default=None)
    p_cfg.add_argument("--quickkv-data-root", default=None)
    p_cfg.add_argument("--quickkv-mode", choices=("auto", "ipc", "offline"), default=None)
    p_cfg.add_argument("--allow-quickkv-write", choices=("true", "false"), default=None)
    p_cfg.add_argument("--allow-engine-query", choices=("true", "false"), default=None)
    p_cfg.add_argument("--private-adapter", default=None)
    _add_common_flags(p_cfg)

    p_cap = sub.add_parser("structured-capture", help="Safely validate and append structured Markdown events.")
    p_cap.add_argument("--graph", default=None)
    p_cap.add_argument("--event-id", default="")
    p_cap.add_argument("--main-term", default="")
    p_cap.add_argument("--time-prefix", default="", help="Optional leading time prefix separated from business tokens.")
    p_cap.add_argument("--prefix", action="append", default=[])
    p_cap.add_argument("--suffix", action="append", default=[])
    p_cap.add_argument("--fields-json", default="{}")
    p_cap.add_argument("--ordered-fields-json", default="", help="Optional ordered [{key, values}] array (supports combo keys & duplicate keys).")
    p_cap.add_argument("--children-json", default="", help="Optional nested child nodes JSON array (arbitrary outline depth).")
    p_cap.add_argument("--field-separator", default=" ")
    p_cap.add_argument("--module-id", default="")
    p_cap.add_argument("--note", default="")
    p_cap.add_argument("--topic", default="")
    p_cap.add_argument("--event-date", default="", help="YYYY-MM-DD")
    p_cap.add_argument("--target", default="", help="Explicit vault-relative target path (Mode C).")
    p_cap.add_argument("--anchor", default="", help="Optional parent heading/bullet to append under.")
    p_cap.add_argument("--data-nature", default="real", choices=("real", "simulated", "retrospective", "synthetic"))
    p_cap.add_argument("--source-kind", default="structured_capture")
    p_cap.add_argument("--expected-sha256", default="")
    p_cap.add_argument("--domain", default="")
    p_cap.add_argument("--events-file", default="", help="Batch JSON/JSONL file of structured events (zero-LLM path).")
    p_cap.add_argument("--dry-run", action="store_true")
    p_cap.add_argument("--skip-index", action="store_true")
    _add_common_flags(p_cap)

    p_res = sub.add_parser("structured-research", help="Run scoped quantitative research via standalone engine CLI.")
    p_res.add_argument("--graph", default=None)
    p_res.add_argument("--mode", choices=("auto", "query", "parent", "cross"), default="auto")
    p_res.add_argument("--key", default="")
    p_res.add_argument("--value", default="")
    p_res.add_argument("--same-item", action="store_true")
    p_res.add_argument("--parent", default="")
    p_res.add_argument("--child", default="")
    p_res.add_argument("--conditions-json", default="")
    p_res.add_argument("--x", default="")
    p_res.add_argument("--y", default="")
    p_res.add_argument("--outcome-key", default="")
    p_res.add_argument("--positive-values", default="", help="Comma-separated matching values. Add negative_values in --query-json for a classified success rate.")
    p_res.add_argument("--start", default="")
    p_res.add_argument("--end", default="")
    p_res.add_argument("--query-json", default="", help="Full study query definition JSON object.")
    p_res.add_argument("--compare-json", default="", help="Optional multi-group comparison JSON array sharing unit/outcome rules (single-call batch).")
    p_res.add_argument("--research-kind", choices=("exploratory", "confirmatory"), default="exploratory")
    p_res.add_argument("--no-baseline", action="store_true")
    p_res.add_argument("--level", type=int, choices=(0, 1, 2, 3), default=1)
    p_res.add_argument("--save-study", default="", help="Persist this query definition under a reusable study_id.")
    p_res.add_argument("--study-id", default="", help="Re-run a previously saved study definition.")
    p_res.add_argument("--refresh", action="store_true")
    p_res.add_argument("--no-scan", action="store_true")
    _add_common_flags(p_res)

    p_cache = sub.add_parser("structured-cache", help="Manage ONLY rebuildable structured-research caches (never deletes user assets).")
    p_cache.add_argument("action", choices=("clear",))
    _add_common_flags(p_cache)

    p_bak = sub.add_parser("structured-backup", help="Backup/restore ONLY non-rebuildable structured assets (excludes config/permissions/caches).")
    p_bak.add_argument("action", choices=("export", "restore"))
    p_bak.add_argument("--archive", required=True)
    _add_common_flags(p_bak)

    p_ev = sub.add_parser("structured-evidence", help="Manage sidecar structured-evidence links without mutating core knowledge validity.")
    p_ev.add_argument("action", choices=("attach", "list", "check", "suggest-old"))
    p_ev.add_argument("--graph", default=None)
    p_ev.add_argument("--id", default="", help="Full knowledge_id.")
    p_ev.add_argument("--study-json", default="{}")
    p_ev.add_argument("--stats-json", default="{}")
    p_ev.add_argument("--event-refs", default="", help="Comma-separated event IDs.")
    p_ev.add_argument("--counterexample-refs", default="", help="Comma-separated counterexample refs.")
    p_ev.add_argument("--variables", default="", help="Comma-separated variable names.")
    p_ev.add_argument("--relation-status", choices=("supporting", "mixed", "contradicting"), default="supporting")
    p_ev.add_argument("--limit", type=int, default=20)
    _add_common_flags(p_ev)

    p_ref = sub.add_parser("structured-refresh", help="Refresh QuickKV catalog diff, engine index, and evidence freshness.")
    p_ref.add_argument("--graph", default=None)
    p_ref.add_argument("--skip-quickkv", action="store_true")
    p_ref.add_argument("--skip-scan", action="store_true")
    _add_common_flags(p_ref)


def _emit(obj: dict[str, Any], rc: int = 0) -> int:
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return rc


def _make_engine_client(paths: Any, cfg: StructuredConfig) -> EngineClient:
    engine_root = get_tool_path(paths, "lindy_engine")
    return EngineClient(
        engine_root=engine_root,
        engine_cli=cfg.engine_cli,
        engine_python=cfg.engine_python,
    )


def _load_graph_and_rules(paths: Any, graph_arg: str | None) -> tuple[str | None, Path | None, ScopeRules, str]:
    gpath, gid, err = resolve_graph_arg(paths, graph_arg)
    if err or not gid or not gpath:
        return None, None, ScopeRules(), err or "graph_not_found"
    rules, rstatus = load_persisted_rules_checked(paths.data_root, gid)
    if rstatus not in ("ok", "missing"):
        return gid, gpath, ScopeRules(), f"rules_unavailable:{rstatus}"
    return gid, gpath, rules if rules is not None else ScopeRules(), ""


_ALLOWED_EVENT_KEYS = {
    "fields", "ordered_fields", "event_id", "main_term", "prefixes", "suffixes",
    "time_prefix", "note", "topic", "event_date", "target_rel_path", "target",
    "anchor", "source_kind", "expected_file_sha256", "domain", "data_nature",
    "children", "field_separator", "module_id", "main_group_id", "prefix_group_ids", "suffix_group_ids",
}


def _load_events_file(path_str: str) -> list[CaptureEvent]:
    fp = Path(path_str)
    text = fp.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("empty_events_file")
    raw_items: list[Any] = []
    if text.startswith("["):
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            raise ValueError("events_file_root_must_be_array")
        raw_items = parsed
    else:
        for line in text.splitlines():
            ln = line.strip()
            if ln:
                raw_items.append(json.loads(ln))
    if not raw_items:
        raise ValueError("empty_events_batch")

    events: list[CaptureEvent] = []
    for idx, obj in enumerate(raw_items):
        if not isinstance(obj, dict):
            raise ValueError(f"event_item_not_object:{idx}")
        unknown = sorted(set(obj.keys()) - _ALLOWED_EVENT_KEYS)
        if unknown:
            raise ValueError(f"unknown_event_fields:{idx}:{','.join(unknown)}")
        fields = obj.get("fields", {})
        if not isinstance(fields, dict):
            raise ValueError(f"event_fields_must_be_object:{idx}")
        ordered_fields = obj.get("ordered_fields")
        if ordered_fields is not None and not isinstance(ordered_fields, list):
            raise ValueError(f"event_ordered_fields_must_be_array:{idx}")
        children = obj.get("children") or []
        if not isinstance(children, list):
            raise ValueError(f"event_children_must_be_array:{idx}")
        events.append(CaptureEvent(
            fields=fields,
            ordered_fields=ordered_fields,
            event_id=str(obj.get("event_id", "")),
            main_term=str(obj.get("main_term", "")),
            field_separator=str(obj.get("field_separator") or " "),
            time_prefix=str(obj.get("time_prefix", "")),
            prefixes=list(obj.get("prefixes") or []),
            suffixes=list(obj.get("suffixes") or []),
            note=str(obj.get("note", "")),
            topic=str(obj.get("topic", "")),
            event_date=str(obj.get("event_date", "")),
            target_rel_path=str(obj.get("target_rel_path", obj.get("target", ""))),
            anchor=str(obj.get("anchor", "")),
            source_kind=str(obj.get("source_kind", "external_event")),
            expected_file_sha256=str(obj.get("expected_file_sha256", "")),
            domain=str(obj.get("domain", "")),
            data_nature=str(obj.get("data_nature", "real")),
            children=children,
            module_id=str(obj.get("module_id", "")),
            main_group_id=str(obj.get("main_group_id", "")),
            prefix_group_ids=list(obj.get("prefix_group_ids") or []),
            suffix_group_ids=list(obj.get("suffix_group_ids") or []),
        ))
    return events


def dispatch_structured_command(args: argparse.Namespace) -> int:
    paths = resolve_paths(data_root_override=args.data_root, trial=args.trial)
    ext = extension_dir(paths)
    cfg = load_structured_config(paths)
    cmd = args.cmd

    if cmd == "structured-cache":
        return _emit(clear_rebuildable_caches(ext), 0)

    if cmd == "structured-backup":
        if args.action == "export":
            out = export_structured_assets(ext, Path(args.archive))
        else:
            out = restore_structured_assets(Path(args.archive), ext)
        return _emit(out, 0 if out.get("ok") else 2)

    if cmd == "structured-status":
        qkv_exe = get_tool_path(paths, "quickkv")
        engine = _make_engine_client(paths, cfg)
        qcache = load_quickkv_catalog_cache(ext)
        payload: dict[str, Any] = {
            "ok": True,
            "mode": cfg.mode,
            "enabled": cfg.is_enabled,
            "can_query": cfg.can_query,
            "can_capture": cfg.can_capture,
            "allowed_graphs": cfg.allowed_graphs,
            "allowed_prefixes": cfg.allowed_prefixes,
            "write_mode": cfg.write_mode,
            "write_template": cfg.write_template,
            "allow_quickkv_write": cfg.allow_quickkv_write,
            "quickkv_configured": bool(qkv_exe and qkv_exe.exists()),
            "quickkv_catalog_digest": qcache.catalog_digest,
            "quickkv_groups": len(qcache.groups),
            "quickkv_modules": len(qcache.modules),
            "engine_configured": engine.is_configured(),
            "extension_dir_exists": ext.exists(),
        }
        if args.deep:
            ecaps = engine.capabilities(refresh=True)
            payload["engine_capabilities"] = ecaps.data if ecaps.ok else {"error": ecaps.error}
        if args.query or args.discover:
            cand = suggest_quickkv_candidates(qcache, args.query or "", limit=max(1, args.limit))
            cand["freshness"] = "cached" if qcache.available else "unavailable"
            if args.discover:
                # Prioritize non-empty modules so AI immediately sees active modules without calling QuickKV CLI!
                cand["modules"].sort(key=lambda m: (0 if m.get("groups") else 1, -m.get("score", 0), m.get("name", "")))
            payload["quickkv_candidates"] = cand
        if cfg.is_enabled and (args.query or args.template_id or args.discover):
            gid, _, _, gerr = _load_graph_and_rules(paths, args.graph)
            if not gerr and gid and cfg.allows_graph(gid):
                bound_id = cfg.template_topics.get(gid, {}).get(args.query.strip().casefold(), "")
                templates = discover_quickkv_templates(
                    qkv_exe, query=args.query, template_id=args.template_id or bound_id,
                    limit=args.limit, data_root=cfg.quickkv_data_root, mode=cfg.quickkv_mode,
                )
                if "groups" in templates and "modules" in templates:
                    live = QuickKVCatalogCache(available=True, groups=templates.pop("groups"),
                                               modules=templates.pop("modules"), catalog_digest=templates["digest"])
                    payload["quickkv_candidates"] = {
                        **suggest_quickkv_candidates(live, "", limit=max(1, args.limit)),
                        "freshness": "live_committed",
                    }
                payload["quickkv_templates"] = templates
        if args.schema:
            payload["schema"] = {
                "capture_event_example": {
                    "event_id": "evt-001",
                    "target": "pages/structured_log.md",
                    "time_prefix": "B时间-0930",
                    "ordered_fields": [
                        {
                            "key": {"main": "行动", "prefixes": ["优先"], "suffixes": ["待确认"]},
                            "values": [{"main": "核对", "prefixes": ["远程"]}, "整理"],
                        },
                        {"key": "评分", "values": ["8.5分"]},
                    ],
                    "children": [{"fields": {"反馈": ["回落", "恢复"]}}],
                },
                "compare_research_example": {
                    "query_json": {
                        "mode": "query",
                        "key": "天气",
                        "price_key": "花费",
                        "qty_key": "数量",
                        "unit_key": "单位",
                        "unit_conversions": {"斤": 0.5, "公斤": 1},
                        "event_aggregation": "strict",
                    },
                    "compare_json": [
                        {"label": "晴天", "value": "晴天"},
                        {"label": "雨天", "value": "雨天"},
                    ],
                },
                "parent_multi_condition_example": [
                    {"text": "上行", "mode": "exact", "target": "value"},
                    {"text": "窄空通道", "mode": "exact", "target": "value"},
                    {"text": "延续", "mode": "exact", "target": "value"},
                ],
                "notes": [
                    "Multi-value delimiter is native Chinese comma `、`; `/` inside paths is preserved.",
                    "Categories (`category: true`) are headers, NOT selectable values.",
                    "event_aggregation defaults to `strict` (never silently overwrites conflicting values); options: strict|mean|min|max|sum|first|latest.",
                    "Existing targets require body scope. Explicit catalog-only and excluded targets reject capture.",
                    "All structured queries bind strictly to `--vault-root` (zero cross-vault leakage).",
                ],
            }
        return _emit(payload, 0)

    if cmd == "structured-config":
        if args.mode is not None:
            cfg.mode = args.mode
        if args.clear_graphs:
            cfg.allowed_graphs = []
        if args.allow_graph:
            cfg.allowed_graphs = sorted(set(cfg.allowed_graphs + [g.strip() for g in args.allow_graph if g.strip()]))
        if args.allow_prefix is not None:
            cfg.allowed_prefixes = sorted(set(p.strip() for p in args.allow_prefix if p.strip()))
        if args.write_mode is not None:
            cfg.write_mode = args.write_mode
        if args.write_template is not None:
            cfg.write_template = args.write_template
        if args.default_anchor is not None:
            cfg.default_anchor = args.default_anchor
        if args.engine_db is not None:
            cfg.engine_db_path = args.engine_db
        if args.engine_cli is not None:
            cfg.engine_cli = args.engine_cli
        if args.engine_python is not None:
            cfg.engine_python = args.engine_python
        if args.quickkv_data_root is not None:
            cfg.quickkv_data_root = args.quickkv_data_root
        if args.quickkv_mode is not None:
            cfg.quickkv_mode = args.quickkv_mode
        if args.allow_quickkv_write is not None:
            cfg.allow_quickkv_write = args.allow_quickkv_write == "true"
        if args.allow_engine_query is not None:
            cfg.allow_engine_query = args.allow_engine_query == "true"
        if args.private_adapter is not None:
            cfg.private_adapter = args.private_adapter
        if args.template_topic is not None or args.template_id is not None:
            gid, _, _, gerr = _load_graph_and_rules(paths, args.graph)
            topic = (args.template_topic or "").strip().casefold()
            if gerr or not gid or not cfg.allows_graph(gid) or not topic or args.template_id is None:
                return _emit({"ok": False, "error": "template_binding_requires_authorized_graph_topic_and_id"}, 2)
            bindings = cfg.template_topics.setdefault(gid, {})
            if args.template_id.strip():
                bindings[topic] = args.template_id.strip()
            else:
                bindings.pop(topic, None)
        try:
            saved = save_structured_config(paths, cfg)
        except ValueError as exc:
            return _emit({"ok": False, "error": str(exc)}, 2)
        return _emit({"ok": True, "config_path": str(saved), "config": cfg.to_dict()}, 0)

    gid, gpath, rules, gerr = _load_graph_and_rules(paths, getattr(args, "graph", None))
    if gerr or not gid or not gpath:
        return _emit({"ok": False, "error": gerr}, 2)

    adm_policy = load_admission_policy(paths, gid)
    qkv_exe = get_tool_path(paths, "quickkv")
    engine = _make_engine_client(paths, cfg)
    db_path = resolve_engine_db_path(paths, cfg, gid)

    scanned_sources: set[str] | None = None

    def _run_scoped_scan() -> Any:
        nonlocal scanned_sources
        exc_dirs = [p.strip("/\\") for p in rules.exclude_prefixes if p.strip("/\\") and "/" not in p.strip("/\\")]
        allowed_rel = collect_allowed_rel_paths(gpath, rules, extra_prefixes=cfg.allowed_prefixes, policy=adm_policy)
        mf = write_scope_manifest(ext, gid, allowed_rel)
        result = engine.scan_vault(
            db_path, gpath, vault_name=gid,
            prefixes=cfg.allowed_prefixes or None,
            exclude_dirs=exc_dirs or None,
            include_paths_file=mf,
        )
        scanned_sources = set(allowed_rel) if result.ok else None
        return result

    def _make_index_callback() -> Any | None:
        if getattr(args, "skip_index", False) or not engine.is_configured():
            return None
        def _cb(_written_file: Path) -> tuple[bool, str]:
            sres = _run_scoped_scan()
            return sres.ok, sres.error
        return _cb

    def _make_verify_queryable_callback() -> Any | None:
        if getattr(args, "skip_index", False) or not engine.is_configured():
            return None
        def _vq(written_file: Path, rel_path: str, event_id: str) -> tuple[bool, str]:
            if scanned_sources is None or rel_path not in scanned_sources:
                return False, "event_source_outside_research_scope"
            caps = engine.capabilities()
            if not caps.ok or "scoped_node_lookup" not in (caps.data or {}).get("capabilities", []):
                return False, "engine_scoped_node_lookup_unsupported"
            source = admitted_source(gpath, rel_path, adm_policy)
            if source != written_file:
                return False, "event_source_changed"
            raw = source.read_bytes()
            lines = raw.decode("utf-8-sig").splitlines()
            marker = f"lindy-event-id:: {event_id}"
            matches = [index for index, line in enumerate(lines) if line.strip() == marker]
            if len(matches) != 1 or matches[0] < 1:
                return False, "event_marker_missing_or_ambiguous"
            node_line = matches[0]
            manifest = write_scope_manifest(ext, gid, [rel_path])
            chk = engine.query_all(
                db_path, "query", ["--node-line", str(node_line), "--source-hash", hashlib.sha1(raw).hexdigest()],
                ["--vault-root", str(gpath.resolve()), "--include-paths-file", str(manifest)],
                max_rows=1,
            )
            if not chk.ok or not (chk.data and chk.data.get("rows")):
                return False, "event_node_not_found_in_scoped_index"
            return True, ""
        return _vq

    if cmd == "structured-capture":
        if args.events_file:
            try:
                events = _load_events_file(args.events_file)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                return _emit({"ok": False, "error": f"invalid_events_file:{exc}"}, 2)
            out = capture_structured_batch(
                vault_root=gpath,
                ext_dir=ext,
                graph_id=gid,
                cfg=cfg,
                events=events,
                qkv_exe=qkv_exe,
                dry_run=args.dry_run,
                index_callback=None if args.dry_run else _make_index_callback(),
                verify_queryable_callback=None if args.dry_run else _make_verify_queryable_callback(),
                engine_client=engine,
                rules=rules,
                admission_policy=adm_policy,
            )
            return _emit(out, 0 if out.get("ok") else 2)
        try:
            fields = json.loads(args.fields_json) if args.fields_json else {}
            if not isinstance(fields, dict):
                raise ValueError("fields_json_must_be_object")
            ordered_fields = json.loads(args.ordered_fields_json) if args.ordered_fields_json else None
            if ordered_fields is not None and not isinstance(ordered_fields, list):
                raise ValueError("ordered_fields_json_must_be_array")
            children = json.loads(args.children_json) if args.children_json else []
            if not isinstance(children, list):
                raise ValueError("children_json_must_be_array")
        except (json.JSONDecodeError, ValueError) as exc:
            return _emit({"ok": False, "error": f"invalid_fields_json:{exc}"}, 2)
        ev = CaptureEvent(
            fields=fields,
            ordered_fields=ordered_fields,
            event_id=args.event_id,
            main_term=args.main_term,
            time_prefix=args.time_prefix,
            field_separator=args.field_separator,
            module_id=args.module_id,
            prefixes=list(args.prefix or []),
            suffixes=list(args.suffix or []),
            note=args.note,
            topic=args.topic,
            event_date=args.event_date,
            target_rel_path=args.target,
            anchor=args.anchor,
            source_kind=args.source_kind,
            expected_file_sha256=args.expected_sha256,
            domain=args.domain,
            data_nature=args.data_nature,
            children=children,
        )
        out = capture_structured_event(
            vault_root=gpath,
            ext_dir=ext,
            graph_id=gid,
            cfg=cfg,
            event=ev,
            qkv_exe=qkv_exe,
            dry_run=args.dry_run,
            index_callback=None if args.dry_run else _make_index_callback(),
            verify_queryable_callback=None if args.dry_run else _make_verify_queryable_callback(),
            engine_client=engine,
            rules=rules,
            admission_policy=adm_policy,
        )
        rc = 0 if out.get("ok") else (4 if out.get("state") == "conflict" else 2)
        return _emit(out, rc)

    if cmd == "structured-research":
        if not args.no_scan and cfg.can_query and cfg.allows_graph(gid) and engine.is_configured() and not db_path.is_file():
            sres_init = _run_scoped_scan()
            if not sres_init.ok:
                return _emit({"ok": False, "error": f"initial_scan_failed:{sres_init.error}"}, 2)
        if args.compare_json:
            try:
                base_q = json.loads(args.query_json) if args.query_json else {}
                comp_list = json.loads(args.compare_json)
                if not isinstance(base_q, dict) or not isinstance(comp_list, list) or not comp_list:
                    raise ValueError("compare_json_must_be_non_empty_array")
            except (json.JSONDecodeError, ValueError) as exc:
                return _emit({"ok": False, "error": f"invalid_compare_json:{exc}"}, 2)
            qcache = load_quickkv_catalog_cache(ext)
            groups_out = []
            all_ok = True
            for item in comp_list:
                if not isinstance(item, dict):
                    return _emit({"ok": False, "error": "compare_item_must_be_object"}, 2)
                merged_q = {**base_q, **item}
                label = str(merged_q.pop("label", "") or f"{merged_q.get('key', '')}={merged_q.get('value', '')}")
                full_r = run_structured_research(
                    engine=engine, db_path=db_path, vault_root=gpath, ext_dir=ext,
                    graph_id=gid, rules=rules, cfg=cfg, query_def=merged_q,
                    qkv_catalog_digest=qcache.catalog_digest, refresh=args.refresh, admission_policy=adm_policy,
                )
                if not full_r.get("ok"):
                    all_ok = False
                groups_out.append({"label": label, "result": format_research_layer(full_r, level=args.level)})
            incomplete = not all_ok or any(group["result"].get("truncated") for group in groups_out)
            return _emit({
                "ok": all_ok, "mode": "compare", "groups": groups_out,
                "comparison_status": "withheld_incomplete_group" if incomplete else "complete_groups",
            }, 0 if all_ok else 2)
        if args.study_id:
            saved = load_study_definition(ext, args.study_id)
            if not saved:
                return _emit({"ok": False, "error": f"study_not_found:{args.study_id}"}, 2)
            qdef = dict(saved.get("query_def") or {})
        elif args.query_json:
            try:
                qdef = json.loads(args.query_json)
                if not isinstance(qdef, dict):
                    raise ValueError("query_json_must_be_object")
            except (json.JSONDecodeError, ValueError) as exc:
                return _emit({"ok": False, "error": f"invalid_query_json:{exc}"}, 2)
        else:
            qdef = {
                "mode": args.mode,
                "key": args.key,
                "value": args.value,
                "same_item": args.same_item,
                "parent": args.parent,
                "child": args.child,
                "x": args.x,
                "y": args.y,
                "outcome_key": args.outcome_key,
                "positive_values": [v.strip() for v in args.positive_values.split(",") if v.strip()],
                "start": args.start,
                "end": args.end,
                "research_kind": args.research_kind,
                "compare_baseline": not args.no_baseline,
            }
            if args.conditions_json:
                try:
                    qdef["conditions"] = json.loads(args.conditions_json)
                except json.JSONDecodeError as exc:
                    return _emit({"ok": False, "error": f"invalid_conditions_json:{exc}"}, 2)
        if args.save_study:
            save_study_definition(ext, args.save_study, qdef)
        qcache = load_quickkv_catalog_cache(ext)
        full_res = run_structured_research(
            engine=engine,
            db_path=db_path,
            vault_root=gpath,
            ext_dir=ext,
            graph_id=gid,
            rules=rules,
            cfg=cfg,
            query_def=qdef,
            qkv_catalog_digest=qcache.catalog_digest,
            refresh=args.refresh,
            admission_policy=adm_policy,
        )
        return _emit(format_research_layer(full_res, level=args.level), 0 if full_res.get("ok") else 2)

    if cmd == "structured-evidence":
        qcache = load_quickkv_catalog_cache(ext)
        idx_dig = compute_index_digest(db_path)
        if args.action == "attach":
            try:
                study = json.loads(args.study_json) if args.study_json else {}
                stats = json.loads(args.stats_json) if args.stats_json else {}
            except json.JSONDecodeError as exc:
                return _emit({"ok": False, "error": f"invalid_json:{exc}"}, 2)
            out = attach_structured_evidence(
                ext_dir=ext,
                graph_id=gid,
                knowledge_id=args.id,
                study_def=study,
                stats_summary=stats,
                event_refs=[x.strip() for x in args.event_refs.split(",") if x.strip()],
                counterexample_refs=[x.strip() for x in args.counterexample_refs.split(",") if x.strip()],
                index_digest=idx_dig,
                qkv_catalog_digest=qcache.catalog_digest,
                variables=[x.strip() for x in args.variables.split(",") if x.strip()],
                relation_status=args.relation_status,
            )
            return _emit(out, 0 if out.get("ok") else 2)
        if args.action == "list":
            return _emit(list_structured_evidence(ext, gid, knowledge_id=args.id), 0)
        if args.action == "check":
            return _emit(check_evidence_freshness(
                ext_dir=ext,
                graph_id=gid,
                current_index_digest=idx_dig,
                current_qkv_digest=qcache.catalog_digest,
            ), 0)
        # suggest-old
        if not cfg.is_enabled or not cfg.allows_graph(gid):
            return _emit({"ok": False, "error": f"graph_not_authorized_for_extension:{gid}"}, 2)
        avail_keys: list[str] = []
        if db_path.is_file() and cfg.can_query and engine.is_configured():
            sargs = build_scope_filter_args(
                gpath, rules, extra_prefixes=cfg.allowed_prefixes,
                manifest_dir=ext, graph_id=gid, policy=adm_policy,
            )
            kres = engine.query_all(db_path, "keys", [], sargs)
            if kres.ok and kres.data:
                avail_keys = [str(k) for k in kres.data.get("rows", [])]
        if not paths.state_db.is_file():
            return _emit({"ok": False, "error": "state_db_not_initialized"}, 2)
        conn = sqlite3.connect(paths.state_db.resolve().as_uri() + "?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON;")
        try:
            out = suggest_old_knowledge_links(conn, gid, ext, available_keys=avail_keys, limit=args.limit)
        finally:
            conn.close()
        return _emit(out, 0)

    if cmd == "structured-refresh":
        result: dict[str, Any] = {"ok": True, "status": "ok", "graph_id": gid, "mode": cfg.mode}
        failed_stages: list[str] = []
        if not args.skip_quickkv:
            qc = refresh_quickkv_catalog(
                ext, qkv_exe, data_root=cfg.quickkv_data_root, mode=cfg.quickkv_mode
            )
            result["quickkv"] = {
                "available": qc.available,
                "version": qc.version,
                "catalog_digest": qc.catalog_digest,
                "previous_digest": qc.previous_digest,
                "diff": qc.diff,
                "warning": qc.warning,
            }
            if not qc.available and qkv_exe and qkv_exe.exists():
                failed_stages.append("quickkv")
        if not args.skip_scan and cfg.can_query and cfg.allows_graph(gid) and engine.is_configured():
            sres = _run_scoped_scan()
            result["engine_scan"] = {"ok": sres.ok, "error": sres.error}
            if not sres.ok:
                failed_stages.append("engine_scan")
        qcache = load_quickkv_catalog_cache(ext)
        result["evidence_freshness"] = check_evidence_freshness(
            ext_dir=ext,
            graph_id=gid,
            current_index_digest=compute_index_digest(db_path),
            current_qkv_digest=qcache.catalog_digest,
        )
        if failed_stages:
            result["ok"] = False
            result["status"] = "partial_failure"
            result["failed_stages"] = failed_stages
            return _emit(result, 2)
        return _emit(result, 0)

    return _emit({"ok": False, "error": f"unknown_structured_command:{cmd}"}, 2)
