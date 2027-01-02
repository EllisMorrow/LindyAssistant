"""Unified lightweight JSON CLI for Lindy Assistant (P2.1 authoritative knowledge loop)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from . import __schema_version__, __version__
from .admission import is_page_name_admitted, load_admission_policy, looks_binary_file
from .adapters import quickkv as quickkv_adapter
from .adapters import tine as tine_adapter
from .backup import _scan_text_for_secrets, export_backup, restore_backup, verify_backup
from .checkpoints import list_checkpoints, save_checkpoint, show_checkpoint
from .cues import (
    get_current_cue_rev_safe,
    list_knowledge_cues_checked,
    set_knowledge_cues,
    snapshot_active_cue_count,
    summarize_stale_cues,
)
from .fingerprint import compute_page_fingerprint
from .fsutil import LockBusyError
from .images import (
    ImageEvidence,
    hash_authorized_image,
    hash_matches,
    verify_tracked_images_for_graph,
)
from .graphs import (
    discover_known_graphs,
    list_graphs,
    register_graph,
    relocate_graph,
    remove_graph,
    resolve_graph_arg,
    set_default_graph,
)
from .i18n import detect_lang, t as _t
from .knowledge import (
    DIALOGUE_BASIS_VALUES,
    DIALOGUE_SOURCE_PAGE,
    EvidenceSource,
    KnowledgeItem,
    ingest_l2_item,
    invalidate_knowledge_for_pages,
    is_dialogue_source,
    normalize_evidence_list,
    recall_active_knowledge_with_budget,
    build_knowledge_catalog,
    check_knowledge_visibility,
    recall_knowledge_cards_with_budget,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
    retract_knowledge_item,
    sync_rules_revocation,
)
from .locator import PageIndex, build_page_index, resolve_with_cache, save_page_index_cache
from .md_parse import VAULT_FORMATS, normalize_key
from .relation_index import (
    INDEX_MODES,
    RelationIndexPolicy,
    build_or_update_relation_index,
    build_read_relation_hints,
    get_relation_index_status,
    load_relation_policy,
    maybe_auto_refresh_relation_index,
    open_relation_db,
    purge_relation_index,
    query_block_context,
    query_insights,
    query_tag,
    query_target_overview,
    query_unlinked_mentions,
    relation_db_path,
    resolve_target_in_index,
    save_relation_policy,
)
from .parser import (
    BLOCK_EMBED_RE,
    PAGE_EMBED_RE,
    REF_RE,
    expand_text,
    extract_attachments,
    extract_outline_summary,
    parse_graph,
    parse_markdown_outline,
    summarize_warnings,
    validate_graph_dir,
)
from .paths import (
    REPO_ROOT,
    ensure_dirs,
    ensure_instance_id,
    inspect_env_state,
    load_vault_registry,
    read_instance_id,
    remove_vault_alias,
    resolve_paths,
    resolve_vault_alias,
    save_vault_alias,
    validate_instance_isolation,
)
from .resume import build_1hop_relations, build_dynamic_resume
from .search_index import count_fts_rows_readonly, is_fts5_available, rebuild_fts_index
from .semantic import (
    MODEL_SPECS,
    compute_semantic_allowed_ids,
    compute_semantic_fact_hashes,
    decline_semantic_prompt,
    encode_passages_smart,
    encode_queries_smart,
    ensure_semantic_index_synced,
    get_semantic_status,
    import_local_model,
    install_model,
    prune_semantic_tail,
    remove_installed_model,
    resolve_model_root,
    rrf_fuse,
    search_semantic_vectors,
    set_idle_minutes,
    switch_active_model,
    sync_semantic_index,
    vector_db_path,
    verify_installed_model,
)
from .semantic_worker import unload_worker
from .scope import (
    RulesUnavailableError,
    ScopeRules,
    can_catalog,
    can_read_body,
    classify_page,
    compute_rules_hash,
    graph_rules_path,
    has_unexpected_missing_rules,
    load_persisted_rules,
    load_persisted_rules_checked,
    merge_rules,
    rules_to_dict,
    save_persisted_rules,
)
from .store import (
    collect_reverse_dependents,
    compute_graph_id,
    find_sources_waiting_for,
    inspect_cue_meta_health,
    invalidate_for_scope_change,
    lookup_block_pages,
    mark_read_failed,
    open_store,
    replace_dependencies,
    replace_page_blocks,
    replace_unresolved_refs,
    upsert_page_state,
)
from .tools import get_tool_path, locate_tool_candidates, probe_tools, set_tool_path


def _completeness_from_warnings(warnings: list[str]) -> str:
    if any(w.startswith("truncated:") for w in warnings):
        return "truncated"
    if any(
        w.startswith(("unresolved_or_restricted", "max_depth", "expansion_budget_exceeded", "cycle", "ambiguous_page"))
        for w in warnings
    ):
        return "partial"
    return "complete"


def _load_missing_targets(
    page_index: PageIndex,
    rules: ScopeRules,
    conn,
    graph_id: str,
    seed_texts: dict[str, str],
    blocks_by_id: dict[str, object],
    warnings: list[str],
    max_extra_pages: int = 128,
) -> tuple[dict[str, str], dict[str, object]]:
    loaded_texts = dict(seed_texts)
    loaded_blocks = dict(blocks_by_id)
    frontier = list(seed_texts.values())
    extra_loaded = 0

    while frontier and extra_loaded < max_extra_pages:
        raw = frontier.pop()
        needed_bids = set(REF_RE.findall(raw)) | set(BLOCK_EMBED_RE.findall(raw))
        missing_bids = {bid for bid in needed_bids if bid not in loaded_blocks}
        needed_pages = {p.strip() for p in PAGE_EMBED_RE.findall(raw)}
        target_pages = {p for p in needed_pages if p not in loaded_texts}

        if missing_bids and conn is not None:
            target_pages.update(lookup_block_pages(conn, graph_id, missing_bids))

        for tpage in sorted(target_pages):
            if tpage in loaded_texts:
                continue
            tstate = classify_page(tpage, rules)
            if not can_read_body(tstate):
                continue
            tpath, terr = page_index.resolve(tpage)
            if terr == "ambiguous":
                warnings.append(f"ambiguous_page:{tpage}")
                continue
            if terr is not None or tpath is None:
                continue
            try:
                traw = tpath.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                warnings.append(f"read_error:{type(exc).__name__}")
                continue
            loaded_texts[tpage] = traw
            p_blocks, p_warn = parse_markdown_outline(tpage, traw)
            warnings.extend(p_warn)
            loaded_blocks.update(p_blocks)
            frontier.append(traw)
            extra_loaded += 1
            if extra_loaded >= max_extra_pages:
                break

    return loaded_texts, loaded_blocks


def _parse_evidence_args(evidence_json: str | None, evidence_file: str | None) -> tuple[bool, list[EvidenceSource] | None, str]:
    """Parse structured JSON supplemental evidence (supports Chinese, spaces, colons, slashes).

    Returns `None` when neither flag was passed (so revisions preserve existing evidence),
    and `[]` when the caller explicitly passed an empty JSON array (to clear evidence).
    """
    raw_text = ""
    if evidence_file is not None:
        try:
            raw_text = Path(evidence_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return False, None, f"invalid_evidence_file:{exc}"
    elif evidence_json is not None:
        raw_text = evidence_json
    else:
        return True, None, "ok"

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return False, None, f"invalid_evidence_json:{exc}"
    if not isinstance(parsed, list):
        return False, None, "evidence_json_must_be_list"

    out: list[EvidenceSource] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            return False, None, "evidence_entry_must_be_object"
        page = str(entry.get("page") or entry.get("source_page") or "").strip()
        block_id = str(entry.get("block_id") or entry.get("source_block_id") or "").strip()
        fp = str(entry.get("fp") or entry.get("fingerprint") or entry.get("source_fp") or entry.get("source_fingerprint") or "").strip()
        role = str(entry.get("role") or "supporting").strip().lower()
        ev_gid = str(entry.get("graph_id") or "").strip()
        out.append(EvidenceSource(page=page, fingerprint=fp, block_id=block_id, role=role, graph_id=ev_gid))
    return True, out, "ok"


def _parse_and_validate_image_evidence(
    graph_dir: Path,
    graph_id: str,
    cache_file: Path,
    default_source_page: str,
    rules: ScopeRules | None,
    img_json: str | None,
    img_file: str | None,
    *,
    admission_policy=None,
) -> tuple[bool, list[ImageEvidence] | None, str]:
    """Parse & strictly verify caller-declared image evidence (anti-blind-hash, link-checked)."""
    if img_file is not None:
        try:
            raw_text = Path(img_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return False, None, f"invalid_image_evidence_file:{exc}"
    elif img_json is not None:
        raw_text = img_json
    else:
        return True, None, "ok"

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return False, None, f"invalid_image_evidence_json:{exc}"
    if not isinstance(parsed, list):
        return False, None, "image_evidence_json_must_be_list"
    if not parsed:
        return True, [], "ok"

    idx, _ = resolve_with_cache(graph_dir, graph_id, cache_file, policy=admission_policy)
    out: list[ImageEvidence] = []
    seen_rel: set[str] = set()
    for entry in parsed:
        if not isinstance(entry, dict):
            return False, None, "image_evidence_entry_must_be_object"
        sp = str(entry.get("source_page") or entry.get("page") or default_source_page).strip()
        blk = str(entry.get("source_block_id") or entry.get("block_id") or "").strip()
        raw_path = str(entry.get("path") or entry.get("relative_path") or "").strip()
        expected_hash = str(entry.get("sha256") or entry.get("content_hash") or entry.get("hash") or "").strip()
        if not expected_hash:
            return False, None, "image_hash_required_from_read"
        if len(expected_hash) < 16:
            return False, None, "image_hash_too_short_min_16_hex"
        if rules is not None and not can_read_body(classify_page(sp, rules)):
            return False, None, f"image_source_page_revoked_by_rules:{sp}:{classify_page(sp, rules)}"
        p_path, p_err = idx.resolve(sp)
        if p_err == "ambiguous":
            return False, None, f"image_source_page_ambiguous:{sp}"
        if p_err is not None or p_path is None or not p_path.is_file():
            return False, None, f"image_source_page_missing:{sp}"
        try:
            page_text = p_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False, None, f"image_source_page_unreadable:{sp}"
        ok_im, info_im = hash_authorized_image(graph_dir, p_path, page_text, raw_path)
        if not ok_im:
            return False, None, str(info_im.get("error") or "image_invalid")
        actual_hash = str(info_im["content_hash"])
        if not hash_matches(expected_hash, actual_hash):
            return False, None, f"image_changed_since_read:{info_im['relative_path']}"
        rel_p = str(info_im["relative_path"])
        if rel_p in seen_rel:
            continue
        seen_rel.add(rel_p)
        out.append(
            ImageEvidence(
                source_page=sp,
                relative_path=rel_p,
                content_hash=actual_hash,
                source_block_id=blk,
                size_bytes=int(info_im["size_bytes"]),  # type: ignore[arg-type]
                mtime_ns=int(info_im["mtime_ns"]),  # type: ignore[arg-type]
                verified_at=str(info_im["verified_at"]),
                evidence_status="active",
            )
        )
    return True, out, "ok"


def _verify_live_source_freshness(
    graph_dir: Path,
    graph_id: str,
    cache_file: Path,
    source_page: str,
    conn,
    primary_only: bool,
    block_id: str = "",
    *,
    admission_policy=None,
    effective_rules: ScopeRules | None = None,
) -> tuple[bool, str]:
    """Verify the actual source file (and block UUID / direct deps) has not changed since last scan.

    Uses the dir_mtimes-validated PageIndex cache so normal checks avoid scanning the full graph.
    Only probes disk for pages already registered as distillable (`core`/`progressive`) in catalog_state
    so excluded/absent pages never trigger disk reads and keep their exact existing error semantics.
    """
    row = conn.execute(
        "SELECT scope_state, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page = ?",
        (graph_id, source_page),
    ).fetchone()
    if row is None or row[0] not in ("core", "progressive"):
        return True, "defer_to_validate_source"

    idx, _ = resolve_with_cache(graph_dir, graph_id, cache_file, page_name=source_page, policy=admission_policy)
    p_path, p_err = idx.resolve(source_page)
    if p_err == "ambiguous":
        return False, "source_ambiguous_rescan_required"
    if p_err is not None or p_path is None or not p_path.is_file():
        return False, "source_missing_or_moved_rescan_required"
    try:
        raw = p_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeDecodeError):
        return False, "source_read_failed_rescan_required"

    live_pfp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    if row[1] and live_pfp != row[1]:
        return False, "source_changed_on_disk_rescan_required"
    if block_id:
        in_idx = conn.execute(
            "SELECT 1 FROM block_index WHERE graph_id = ? AND block_id = ? AND page = ?",
            (graph_id, block_id, source_page),
        ).fetchone()
        if in_idx is None:
            return True, "defer_to_validate_source"
        import re as _re
        if not _re.search(rf"^\s*id::\s*{_re.escape(block_id)}\s*$", raw, _re.MULTILINE):
            return False, "source_block_missing_on_disk_rescan_required"

    from .store import collect_forward_content_deps
    dep_targets = sorted({
        dp for dp, _r in collect_forward_content_deps(
            conn, graph_id, source_page, graph_dir=graph_dir, effective_rules=effective_rules, page_index=idx,
        )
        if dp and dp != source_page
    })
    for dst_page in dep_targets:
        if effective_rules is not None and classify_page(dst_page, effective_rules) not in ("core", "progressive"):
            # Defer restricted-dep rejection to ingest_l2_item without reading restricted files.
            continue
        d_row = conn.execute(
            "SELECT scope_state, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page = ?",
            (graph_id, dst_page),
        ).fetchone()
        if d_row is None or str(d_row[0]) not in ("core", "progressive"):
            # Defer missing/restricted dep rejection to ingest_l2_item.
            continue
        d_path, d_err = idx.resolve(dst_page)
        if d_err == "ambiguous":
            return False, f"dep_ambiguous_rescan_required:{dst_page}"
        if d_err is not None or d_path is None or not d_path.is_file():
            return False, f"dep_missing_or_moved_rescan_required:{dst_page}"
        try:
            draw = d_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        except (OSError, UnicodeDecodeError):
            return False, f"dep_read_failed_rescan_required:{dst_page}"
        live_dpfp = hashlib.sha256(draw.encode("utf-8")).hexdigest()[:16]
        if d_row[1] and live_dpfp != d_row[1]:
            return False, f"dep_changed_on_disk_rescan_required:{dst_page}"

    return True, "ok"


def _filter_index_warnings(warnings: list[str], rules: ScopeRules) -> list[str]:
    """Never leak excluded page/dir names through index warnings."""
    safe: list[str] = []
    for w in warnings:
        if w.startswith(("ambiguous_page:", "link_dir_skipped:", "link_file_skipped:", "dir_cycle_skipped:")):
            parts = w.split(":", 2)
            if len(parts) >= 2 and not can_catalog(classify_page(parts[1], rules)):
                continue
        safe.append(w)
    return safe


def _env_mode(args) -> str:
    if getattr(args, "trial", False):
        return "trial"
    if getattr(args, "data_root", None):
        return "custom"
    return "formal"


def _resolve_agent(args) -> str:
    val = getattr(args, "agent", None) or os.environ.get("LINDY_AGENT") or "unknown"
    return str(val).strip() or "unknown"


def _load_effective_rules(paths, graph_id: str, cli_rules_path: str | None) -> tuple[ScopeRules, ScopeRules | None, ScopeRules | None]:
    """Return (effective_rules, persisted_rules, cli_rules) using most-restrictive-wins merge.

    Raises `RulesUnavailableError` whenever persisted rules exist but are unreadable/corrupt,
    or when an explicit `--rules` file cannot be read/validated. A looser `--rules` file NEVER
    bypasses corrupt persisted rules.
    """
    persisted, p_status = load_persisted_rules_checked(paths.data_root, graph_id)
    if p_status == "rules_unreadable":
        raise RulesUnavailableError("rules_unreadable")
    cli_rules: ScopeRules | None = None
    if cli_rules_path:
        try:
            cli_data = json.loads(Path(cli_rules_path).read_text(encoding="utf-8"))
            if not isinstance(cli_data, dict):
                raise ValueError("rules_root_must_be_object")
            cli_rules = ScopeRules.from_dict(cli_data)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise RulesUnavailableError("cli_rules_unreadable") from exc
    if persisted is not None and cli_rules is not None:
        return merge_rules(persisted, cli_rules), persisted, cli_rules
    if persisted is not None:
        return persisted, persisted, None
    if cli_rules is not None:
        return cli_rules, None, cli_rules
    return ScopeRules(), None, None


def _print_rules_missing_error(gid: str) -> int:
    print(json.dumps({
        "ok": False,
        "status": "rules_missing_unexpectedly",
        "error": "rules_missing_unexpectedly",
        "graph_id": gid,
        "count": 0,
        "items": [],
        "cues": [],
        "hint": "Persisted rules were previously configured (rules_persisted recorded) but the rules file is missing. Restore the rules file or run rules-set.",
    }, ensure_ascii=False))
    return 2


def _print_graph_error(err: str, paths) -> int:
    env = inspect_env_state(paths)
    payload: dict[str, object] = {
        "ok": False,
        "status": err,
        "error": err,
        "initialized": env["initialized"],
        "env_state": env["env_state"],
    }
    if err == "no_default_graph":
        payload["registered_graphs"] = list_graphs(paths)
        payload["hint"] = (
            str(env["hint"])
            if not env["initialized"] and env.get("hint")
            else "Register a graph with graph-add --path <GRAPH_DIR> --default or pass --graph <PATH_OR_NAME>."
        )
    elif err == "graph_binding_unverified":
        payload["registered_graphs"] = list_graphs(paths)
        payload["hint"] = "Restored graph identity is unverified. Run graph-relocate --name <NAME> --path <GRAPH_DIR> to verify before using."
    print(json.dumps(payload, ensure_ascii=False))
    return 2


def main(argv: list[str] | None = None) -> int:
    try:
        return _main_impl(argv)
    except RulesUnavailableError as exc:
        err_code = str(exc) or "rules_unreadable"
        print(json.dumps({
            "ok": False,
            "status": err_code,
            "error": err_code,
            "count": 0,
            "items": [],
            "cues": [],
            "hint": "Persisted or supplied scope rules cannot be read or failed validation. Repair via rules-set or restore from backup.",
        }, ensure_ascii=False))
        return 2


_WRITE_COMMANDS = frozenset({
    "graph-add", "graph-default", "graph-relocate", "graph-remove",
    "rules-set", "scan", "ingest", "correct", "retract",
    "cue-set", "link-set", "link-remove", "index-rebuild", "index-build",
    "index-auth", "index-prefer", "task-save", "backup-restore",
    "tool-set", "semantic-install", "semantic-import", "semantic-switch",
    "semantic-remove", "semantic-idle", "semantic-rebuild", "semantic-decline",
    "vault-add", "vault-init", "vault-remove", "backup-export",
    "llm-configure", "llm-mode", "llm-enable", "llm-disable", "llm-remove",
    "structured-config", "structured-refresh",
})


def _main_impl(argv: list[str] | None = None) -> int:
    # Extract optional global --lang / multi-vault guard flags early without breaking subcommand parsers.
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    cleaned_argv: list[str] = []
    explicit_lang: str | None = None
    explicit_vault: str | None = None
    expect_instance: str | None = os.environ.get("LINDY_EXPECT_INSTANCE", "").strip() or None
    no_create: bool = False
    session_ro: bool = os.environ.get("LINDY_SESSION_RO", "").strip() in ("1", "true", "yes")
    explicit_data_root_tok: str | None = None
    idx = 0
    while idx < len(raw_argv):
        tok = raw_argv[idx]
        if tok == "--lang" and idx + 1 < len(raw_argv):
            explicit_lang = raw_argv[idx + 1]
            idx += 2
            continue
        if tok.startswith("--lang="):
            explicit_lang = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok == "--vault" and idx + 1 < len(raw_argv):
            explicit_vault = raw_argv[idx + 1]
            idx += 2
            continue
        if tok.startswith("--vault="):
            explicit_vault = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok == "--expect-instance" and idx + 1 < len(raw_argv):
            expect_instance = raw_argv[idx + 1]
            idx += 2
            continue
        if tok.startswith("--expect-instance="):
            expect_instance = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok == "--no-create":
            no_create = True
            idx += 1
            continue
        if tok == "--session-readonly":
            session_ro = True
            idx += 1
            continue
        if tok == "--data-root" and idx + 1 < len(raw_argv):
            explicit_data_root_tok = raw_argv[idx + 1]
        elif tok.startswith("--data-root="):
            explicit_data_root_tok = tok.split("=", 1)[1]
        cleaned_argv.append(tok)
        idx += 1
    if explicit_lang:
        os.environ["LINDY_LANG"] = detect_lang(explicit_lang)
    argv = cleaned_argv

    # Resolve --vault alias into explicit --data-root (fail closed on unknown alias; never fall back to default!).
    if explicit_vault is not None:
        if explicit_data_root_tok is not None:
            print(json.dumps({"ok": False, "status": "conflicting_args", "error": "cannot_combine_vault_and_data_root"}, ensure_ascii=False))
            return 2
        v_path = resolve_vault_alias(explicit_vault)
        if v_path is None:
            print(json.dumps({"ok": False, "status": "not_found", "error": "vault_alias_not_found"}, ensure_ascii=False))
            return 2
        explicit_data_root_tok = str(v_path)
        argv = list(argv) + ["--data-root", str(v_path)]
        no_create = True
    parser = argparse.ArgumentParser(prog="lindy_assistant", description=_t("cli_description"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    def _add_data_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--data-root", default=None)
        p.add_argument("--trial", action="store_true")

    # v0.13.0: Multi-vault alias & instance management (switch vs explicit init)
    p_vlist = sub.add_parser("vault-list")
    p_vlist.add_argument("--json", action="store_true")

    p_vshow = sub.add_parser("vault-show")
    _add_data_args(p_vshow)
    p_vshow.add_argument("--json", action="store_true")

    p_vadd = sub.add_parser("vault-add")
    p_vadd.add_argument("--alias", required=True)
    p_vadd.add_argument("--path", required=True)
    p_vadd.add_argument("--json", action="store_true")

    p_vinit = sub.add_parser("vault-init")
    p_vinit.add_argument("--path", required=True)
    p_vinit.add_argument("--alias", default=None)
    p_vinit.add_argument("--json", action="store_true")

    p_vrm = sub.add_parser("vault-remove")
    p_vrm.add_argument("--alias", required=True)
    p_vrm.add_argument("--json", action="store_true")

    # v0.13.0: Optional, default-OFF, loopback-only OpenAI-compatible local LLM helper
    p_llm_st = sub.add_parser("llm-status")
    _add_data_args(p_llm_st)
    p_llm_st.add_argument("--json", action="store_true")

    p_llm_cfg = sub.add_parser("llm-configure")
    p_llm_cfg.add_argument("--base-url", required=True)
    p_llm_cfg.add_argument("--model", required=True)
    p_llm_cfg.add_argument("--api-key-env", default="", help="Environment variable name holding the key (never pass raw keys).")
    p_llm_cfg.add_argument("--timeout", type=float, default=45.0)
    p_llm_cfg.add_argument("--max-tokens", type=int, default=2048)
    p_llm_cfg.add_argument("--enable", action="store_true")
    p_llm_cfg.add_argument("--mode", choices=["off", "on_demand", "smart"], default=None)
    _add_data_args(p_llm_cfg)
    p_llm_cfg.add_argument("--json", action="store_true")

    p_llm_mode = sub.add_parser("llm-mode")
    p_llm_mode.add_argument("--mode", required=True, choices=["off", "on_demand", "smart"])
    _add_data_args(p_llm_mode)
    p_llm_mode.add_argument("--json", action="store_true")

    p_llm_en = sub.add_parser("llm-enable")
    _add_data_args(p_llm_en)
    p_llm_en.add_argument("--json", action="store_true")

    p_llm_dis = sub.add_parser("llm-disable")
    _add_data_args(p_llm_dis)
    p_llm_dis.add_argument("--json", action="store_true")

    p_llm_rm = sub.add_parser("llm-remove")
    _add_data_args(p_llm_rm)
    p_llm_rm.add_argument("--json", action="store_true")

    p_llm_pr = sub.add_parser("llm-probe")
    _add_data_args(p_llm_pr)
    p_llm_pr.add_argument("--json", action="store_true")

    p_llm_rr = sub.add_parser("llm-rerank")
    p_llm_rr.add_argument("--query", required=True)
    p_llm_rr.add_argument("--candidates-json", default=None)
    p_llm_rr.add_argument("--candidates-file", default=None)
    p_llm_rr.add_argument("--offset", type=int, default=0)
    p_llm_rr.add_argument("--batch-size", type=int, default=50)
    p_llm_rr.add_argument("--max-batches", type=int, default=4)
    _add_data_args(p_llm_rr)
    p_llm_rr.add_argument("--json", action="store_true")

    p_llm_cl = sub.add_parser("llm-classify")
    p_llm_cl.add_argument("--candidates-json", default=None)
    p_llm_cl.add_argument("--candidates-file", default=None)
    p_llm_cl.add_argument("--offset", type=int, default=0)
    p_llm_cl.add_argument("--batch-size", type=int, default=50)
    p_llm_cl.add_argument("--max-batches", type=int, default=4)
    _add_data_args(p_llm_cl)
    p_llm_cl.add_argument("--json", action="store_true")

    p_status = sub.add_parser("status")
    _add_data_args(p_status)
    p_status.add_argument("--deep", action="store_true")
    p_status.add_argument("--summary", action="store_true", help="Compact ~100-200 token chat summary via unified runtime status.")
    p_status.add_argument("--graph", default=None)
    p_status.add_argument("--json", action="store_true")

    p_dash = sub.add_parser("dashboard", help="Generate single-file local HTML control panel (no server, no CDN).")
    p_dash.add_argument("--graph", default=None)
    p_dash.add_argument("--out", default=None, help="Explicit output HTML path outside repo.")
    p_dash.add_argument("--open", action="store_true", help="Open generated HTML in the default browser via file:// URI.")
    p_dash.add_argument("--deep", action="store_true", help="Run deep external tool capability probes.")
    p_dash.add_argument("--with-memory", action="store_true", help="Also generate linked read-only Memory Browser HTML snapshot.")
    p_dash.add_argument("--clean-snapshots", action="store_true", help="Delete only ownership-verified snapshots for this instance in cache.")
    p_dash.add_argument("--dry-run", action="store_true", help="Preview --clean-snapshots without deleting any files.")
    p_dash.add_argument("--text", action="store_true", help="Print compact text summary instead of writing HTML.")
    _add_data_args(p_dash)
    p_dash.add_argument("--json", action="store_true")

    p_mem = sub.add_parser("memory", help="Generate read-only single-file local Memory Browser HTML (no server, no CDN).")
    p_mem.add_argument("--graph", default=None)
    p_mem.add_argument("--out", default=None, help="Explicit output HTML path outside repo.")
    p_mem.add_argument("--open", action="store_true", help="Open generated HTML in the default browser via file:// URI.")
    p_mem.add_argument("--topic", default="", help="Optional topic filter (applied in SQL before body load).")
    p_mem.add_argument("--status", default="", help="Optional status filter (current/all/formal/correction/candidate/needs_review/superseded/withdrawn).")
    p_mem.add_argument("--query", default="", help="Optional full-vault authorized SQL keyword search.")
    p_mem.add_argument("--before-cursor", dest="before_cursor", default="", help="Keyset cursor to load the next older history batch.")
    p_mem.add_argument("--max-items", type=int, default=2000, help="Max items per view (1..5000).")
    p_mem.add_argument("--clean-snapshots", action="store_true", help="Delete only ownership-verified snapshots for this instance in cache.")
    p_mem.add_argument("--dry-run", action="store_true", help="Preview --clean-snapshots without deleting any files.")
    _add_data_args(p_mem)
    p_mem.add_argument("--json", action="store_true")

    p_rcalls = sub.add_parser("runtime-calls", help="Read or toggle optional privacy-safe per-instance invocation log (default OFF).")
    p_rcalls.add_argument("--limit", type=int, default=40)
    p_rcalls.add_argument("--enable", action="store_true")
    p_rcalls.add_argument("--disable", action="store_true")
    _add_data_args(p_rcalls)
    p_rcalls.add_argument("--json", action="store_true")

    p_doctor = sub.add_parser("doctor")
    _add_data_args(p_doctor)
    p_doctor.add_argument("--deep", action="store_true")
    p_doctor.add_argument("--json", action="store_true")

    p_glist = sub.add_parser("graph-list")
    _add_data_args(p_glist)
    p_glist.add_argument("--discover", action="store_true")
    p_glist.add_argument("--probe-caelune", action="store_true")
    p_glist.add_argument("--json", action="store_true")

    p_gadd = sub.add_parser("graph-add")
    p_gadd.add_argument("--path", required=True)
    p_gadd.add_argument("--name", default=None)
    p_gadd.add_argument("--alias", nargs="*", default=[])
    p_gadd.add_argument("--default", action="store_true")
    _add_data_args(p_gadd)
    p_gadd.add_argument("--json", action="store_true")

    p_gdef = sub.add_parser("graph-default")
    p_gdef.add_argument("--name", required=True)
    _add_data_args(p_gdef)
    p_gdef.add_argument("--json", action="store_true")

    p_grem = sub.add_parser("graph-remove")
    p_grem.add_argument("--name", required=True)
    _add_data_args(p_grem)
    p_grem.add_argument("--json", action="store_true")

    p_grel = sub.add_parser("graph-relocate")
    p_grel.add_argument("--name", required=True)
    p_grel.add_argument("--path", required=True)
    p_grel.add_argument("--force", action="store_true")
    _add_data_args(p_grel)
    p_grel.add_argument("--json", action="store_true")

    p_tstatus = sub.add_parser("tool-status")
    _add_data_args(p_tstatus)
    p_tstatus.add_argument("--deep", action="store_true")
    p_tstatus.add_argument("--json", action="store_true")

    p_tset = sub.add_parser("tool-set")
    p_tset.add_argument("--tool", choices=["tine", "caelune", "lindy_engine", "quickkv"], required=True)
    p_tset.add_argument("--path", required=True)
    _add_data_args(p_tset)
    p_tset.add_argument("--json", action="store_true")

    p_tloc = sub.add_parser("tool-locate")
    p_tloc.add_argument("--tool", choices=["tine", "caelune", "lindy_engine", "quickkv"], required=True)
    _add_data_args(p_tloc)
    p_tloc.add_argument("--json", action="store_true")

    p_qkv = sub.add_parser("qkv-search")
    p_qkv.add_argument("--query", required=True)
    p_qkv.add_argument("--limit", type=int, default=10)
    p_qkv.add_argument("--quickkv-data-root", dest="quickkv_data_root", default=None, help="Explicit isolated QuickKV data root (overrides structured_research config).")
    p_qkv.add_argument("--mode", dest="quickkv_mode", choices=["auto", "ipc", "offline"], default=None, help="QuickKV execution mode.")
    _add_data_args(p_qkv)
    p_qkv.add_argument("--json", action="store_true")

    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--graph", default=None)
    p_scan.add_argument("--rules", default=None)
    _add_data_args(p_scan)
    p_scan.add_argument("--force-recheck", action="store_true")
    p_scan.add_argument("--recheck-images", action="store_true")
    p_scan.add_argument("--preview", action="store_true", help="Read-only admission health preview (zero DB/cache writes).")
    p_scan.add_argument("--details", action="store_true", help="Include non-excluded suspect dir paths in --preview.")
    p_scan.add_argument("--json", action="store_true")

    p_imgh = sub.add_parser("image-hash")
    p_imgh.add_argument("--graph", default=None)
    p_imgh.add_argument("--rules", default=None)
    p_imgh.add_argument("--page", required=True)
    p_imgh.add_argument("--path", required=True)
    _add_data_args(p_imgh)
    p_imgh.add_argument("--json", action="store_true")

    p_read = sub.add_parser("read")
    p_read.add_argument("--graph", default=None)
    p_read.add_argument("--page", default="", help="Page name to read (optional when --block-id is passed).")
    p_read.add_argument("--block-id", default=None, help="Directly read an authorized block UUID and its subtree.")
    p_read.add_argument("--rules", default=None)
    _add_data_args(p_read)
    p_read.add_argument("--reader", choices=["auto", "markdown", "tine"], default="auto")
    p_read.add_argument("--tine-exe", default=None)
    p_read.add_argument("--no-expand", action="store_true")
    p_read.add_argument("--outline", action="store_true")
    p_read.add_argument("--fresh-index", action="store_true")
    p_read.add_argument("--read-only", action="store_true", help="Disable auto incremental relation-index refresh on this read.")
    p_read.add_argument("--offset", type=int, default=0)
    p_read.add_argument("--limit-chars", type=int, default=0)
    p_read.add_argument("--compact", action="store_true", help="Compact AI-friendly output omitting empty defaults.")
    p_read.add_argument("--all-warnings", action="store_true", help="Return full uncollapsed warnings list even under --compact.")
    p_read.add_argument("--json", action="store_true")

    p_rbatch = sub.add_parser("read-batch")
    p_rbatch.add_argument("--graph", default=None)
    p_rbatch.add_argument("--pages", nargs="+", required=True)
    p_rbatch.add_argument("--rules", default=None)
    p_rbatch.add_argument("--mode", choices=["raw", "overview", "focused", "deep", "incremental"], default="raw", help="raw=legacy compat; overview|focused|deep|incremental=smart research prep.")
    p_rbatch.add_argument("--query", default="", help="Focus query terms for --mode focused.")
    p_rbatch.add_argument("--goal", default="", help="Optional research goal anchor hashed in coverage cache (goal changes trigger re-read).")
    p_rbatch.add_argument("--force-full", action="store_true", help="Force full authorized re-read ignoring incremental coverage cache.")
    p_rbatch.add_argument("--coverage-status", action="store_true", help="Read-only coverage status view without returning page bodies.")
    p_rbatch.add_argument("--expand", action="store_true", help="Expand referenced block UUIDs once across the batch (deduplicated).")
    p_rbatch.add_argument("--resolve-aliases", action="store_true", help="Resolve alias targets via relation index and collapse duplicate canonical pages.")
    p_rbatch.add_argument("--discover-depth", type=int, choices=[0, 1, 2, 3], default=0, help="Optional bounded multi-hop authorized discovery (wikilink, embed, block ref; capped by --max-pages).")
    p_rbatch.add_argument("--max-pages", type=int, default=20)
    p_rbatch.add_argument("--max-chars", type=int, default=0, help="Total body char budget with boundary-safe cursor pagination (0=unlimited).")
    p_rbatch.add_argument("--cursor", default=None, help="Pagination cursor returned as next_cursor by a prior call.")
    p_rbatch.add_argument("--compact", action="store_true", help="Compact AI-friendly output omitting repeated defaults.")
    p_rbatch.add_argument("--read-only", action="store_true", help="Disable coverage cache write and auto-refresh.")
    p_rbatch.add_argument("--no-expand", action="store_true")
    p_rbatch.add_argument("--outline", action="store_true")
    p_rbatch.add_argument("--fresh-index", action="store_true")
    _add_data_args(p_rbatch)
    p_rbatch.add_argument("--json", action="store_true")

    p_doc = sub.add_parser("tine-doctor")
    p_doc.add_argument("--tine-exe", required=True)
    p_doc.add_argument("--graph", required=True)
    p_doc.add_argument("--json", action="store_true")

    p_disc = sub.add_parser("discover")
    p_disc.add_argument("--graph", default=None)
    p_disc.add_argument("--core", nargs="+", required=True)
    p_disc.add_argument("--rules", default=None)
    _add_data_args(p_disc)
    p_disc.add_argument("--max-candidates", type=int, default=30)
    p_disc.add_argument("--json", action="store_true")

    p_ing = sub.add_parser("ingest")
    p_ing.add_argument("--graph", default=None)
    p_ing.add_argument("--rules", default=None)
    p_ing.add_argument("--agent", default=None)
    p_ing.add_argument("--topic", required=True)
    p_ing.add_argument("--title", required=True)
    p_ing.add_argument("--content", required=True)
    p_ing.add_argument("--kind", required=True)
    p_ing.add_argument("--source-page", default="")
    p_ing.add_argument("--dialogue-source", action="store_true")
    p_ing.add_argument("--dialogue-basis", default="user_statement", choices=list(DIALOGUE_BASIS_VALUES))
    p_ing.add_argument("--dialogue-context", default="")
    p_ing.add_argument("--source-block-id", default="")
    p_ing.add_argument("--source-fp", default="")
    p_ing.add_argument("--revise-id", default="")
    p_ing.add_argument("--expected-rev", type=int, default=None)
    p_ing.add_argument("--evidence-json", default=None)
    p_ing.add_argument("--evidence-file", default=None)
    p_ing.add_argument("--image-evidence-json", default=None)
    p_ing.add_argument("--image-evidence-file", default=None)
    p_ing.add_argument("--supersedes-id", default="")
    p_ing.add_argument("--conditions", nargs="*", default=None)
    p_ing.add_argument("--exceptions", nargs="*", default=None)
    p_ing.add_argument("--user-approved", action="store_true")
    p_ing.add_argument("--primary-only", action="store_true")
    p_ing.add_argument("--independent-primary-evidence", action="store_true")
    p_ing.add_argument("--unverified-notes", nargs="*", default=None)
    p_ing.add_argument("--alias-cues", nargs="*", default=None)
    p_ing.add_argument("--phenomenon-cues", nargs="*", default=None)
    p_ing.add_argument("--confusable-cues", nargs="*", default=None)
    _add_data_args(p_ing)
    p_ing.add_argument("--json", action="store_true")

    p_corr = sub.add_parser("correct")
    p_corr.add_argument("--graph", default=None)
    p_corr.add_argument("--rules", default=None)
    p_corr.add_argument("--agent", default=None)
    p_corr.add_argument("--topic", required=True)
    p_corr.add_argument("--title", required=True)
    p_corr.add_argument("--content", required=True)
    p_corr.add_argument("--source-page", default="")
    p_corr.add_argument("--dialogue-source", action="store_true")
    p_corr.add_argument("--evidence-json", default=None)
    p_corr.add_argument("--evidence-file", default=None)
    p_corr.add_argument("--image-evidence-json", default=None)
    p_corr.add_argument("--image-evidence-file", default=None)
    p_corr.add_argument("--supersedes-id", default=None)
    p_corr.add_argument("--revise-id", default=None)
    p_corr.add_argument("--expected-rev", type=int, default=None)
    p_corr.add_argument("--conditional", action="store_true")
    p_corr.add_argument("--conditions", nargs="*", default=None)
    p_corr.add_argument("--exceptions", nargs="*", default=None)
    p_corr.add_argument("--alias-cues", nargs="*", default=None)
    p_corr.add_argument("--phenomenon-cues", nargs="*", default=None)
    p_corr.add_argument("--confusable-cues", nargs="*", default=None)
    _add_data_args(p_corr)
    p_corr.add_argument("--json", action="store_true")

    p_ret = sub.add_parser("retract")
    p_ret.add_argument("--id", required=True)
    p_ret.add_argument("--expected-rev", type=int, required=True)
    p_ret.add_argument("--reason", default="")
    p_ret.add_argument("--graph", default=None)
    p_ret.add_argument("--rules", default=None)
    p_ret.add_argument("--agent", default=None)
    _add_data_args(p_ret)
    p_ret.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("recall")
    p_rec.add_argument("--graph", default=None)
    p_rec.add_argument("--rules", default=None)
    p_rec.add_argument("--topic", default=None)
    p_rec.add_argument("--query", default=None)
    p_rec.add_argument("--queries", nargs="*", default=[])
    p_rec.add_argument("--limit", type=int, default=20)
    p_rec.add_argument("--max-chars", type=int, default=None)
    p_rec.add_argument("--include-candidates", action="store_true")
    p_rec.add_argument("--candidates-only", action="store_true")
    p_rec.add_argument("--formal-only", action="store_true", help="Restrict recall/catalog/cards strictly to formal active knowledge (excludes candidates).")
    p_rec.add_argument("--compact", action="store_true")
    p_rec.add_argument("--catalog", action="store_true", help="L0 minimal personal knowledge catalog (awareness hint only, no body).")
    p_rec.add_argument("--cards", action="store_true", help="L1 low-cost index cards (no body snippets; expand selected IDs via --id).")
    p_rec.add_argument("--layer", "--layers", dest="layers", nargs="*", default=[])
    p_rec.add_argument("--prefer-layer", default=None, choices=["map", "judgment", "case"])
    p_rec.add_argument("--exclude-ids", nargs="*", default=[])
    p_rec.add_argument("--id", "--ids", dest="target_ids", nargs="*", default=[])
    p_rec.add_argument("--alias-file", default=None)
    p_rec.add_argument("--explain", action="store_true", help="Include match_tier and confusable hints (extra tokens).")
    p_rec.add_argument("--nav", "--overview", dest="nav", action="store_true", help="Semantic topic navigation and 3-layer topic-scoped learning boundary (requires --topic).")
    p_rec.add_argument("--brief", action="store_true", help="With --nav: emit ultra-compact domain knowledge map + user thinking anchors.")
    p_rec.add_argument("--with-context", dest="with_context", action="store_true", help="On --id expansion: attach bounded parent outline, 1-hop authorized neighbors, and concept links.")
    p_rec.add_argument("--max-neighbors", dest="max_neighbors", type=int, default=5, help="Max 1-hop neighbors per item for --with-context (0-12, default 5).")
    p_rec.add_argument("--max-context-chars", dest="max_context_chars", type=int, default=1600, help="Request-level total context budget in chars for --with-context (default 1600).")
    p_rec.add_argument("--trace-chain", dest="trace_chain", action="store_true", help="Attach bounded multi-step supersedes evolution chain on --id expansion.")
    p_rec.add_argument("--max-hops", dest="max_hops", type=int, default=10, help="Max hop depth per direction for --trace-chain (1-25, default 10).")
    p_rec.add_argument("--include-superseded", dest="include_superseded", action="store_true", help="Include authorized superseded history in a separate read-only `superseded` partition.")
    p_rec.add_argument("--semantic", default="auto", choices=["auto", "on", "off"], help="Optional offline semantic hybrid fusion (never downloads implicitly).")
    p_rec.add_argument("--local-filter", default="auto", choices=["off", "auto", "on"], help="Optional in-process local LLM evidence filtering (auto triggers only in smart mode).")
    _add_data_args(p_rec)
    p_rec.add_argument("--json", action="store_true")

    p_res = sub.add_parser("resume")
    p_res.add_argument("--mode", default="daily", choices=["daily", "deep"])
    p_res.add_argument("--max-chars", type=int, default=None)
    p_res.add_argument("--with-handoff", action="store_true", help="Single-call read-only handoff bundle (env + resume + active task + optional recall).")
    p_res.add_argument("--query", default="", help="Optional query to include compact matching items inside --with-handoff.")
    p_res.add_argument("--graph", default=None)
    p_res.add_argument("--rules", default=None)
    _add_data_args(p_res)
    p_res.add_argument("--json", action="store_true")

    p_sst = sub.add_parser("semantic-status")
    p_sst.add_argument("--graph", default=None)
    _add_data_args(p_sst)
    p_sst.add_argument("--json", action="store_true")

    p_sdec = sub.add_parser("semantic-decline")
    p_sdec.add_argument("--reset", action="store_true")
    p_sdec.add_argument("--snooze-days", type=float, default=None, help="Remind again after N days instead of dismissing permanently.")
    _add_data_args(p_sdec)
    p_sdec.add_argument("--json", action="store_true")

    p_sins = sub.add_parser("semantic-install")
    p_sins.add_argument("--model", required=True, choices=sorted(MODEL_SPECS))
    p_sins.add_argument("--source", default="huggingface", help="Verified source ID (e.g. huggingface, modelscope, hf-mirror).")
    p_sins.add_argument("--approve-download", action="store_true")
    _add_data_args(p_sins)
    p_sins.add_argument("--json", action="store_true")

    p_simp = sub.add_parser("semantic-import")
    p_simp.add_argument("--model", required=True, choices=sorted(MODEL_SPECS))
    p_simp.add_argument("--from-dir", required=True)
    _add_data_args(p_simp)
    p_simp.add_argument("--json", action="store_true")

    p_sver = sub.add_parser("semantic-verify")
    p_sver.add_argument("--model", required=True, choices=sorted(MODEL_SPECS))
    _add_data_args(p_sver)
    p_sver.add_argument("--json", action="store_true")

    p_ssw = sub.add_parser("semantic-switch")
    p_ssw.add_argument("--model", required=True, choices=sorted(MODEL_SPECS))
    p_ssw.add_argument("--disable", action="store_true")
    _add_data_args(p_ssw)
    p_ssw.add_argument("--json", action="store_true")

    p_srb = sub.add_parser("semantic-rebuild")
    p_srb.add_argument("--graph", default=None)
    p_srb.add_argument("--full", action="store_true")
    _add_data_args(p_srb)
    p_srb.add_argument("--json", action="store_true")

    p_srm = sub.add_parser("semantic-remove")
    p_srm.add_argument("--model", required=True, choices=sorted(MODEL_SPECS))
    _add_data_args(p_srm)
    p_srm.add_argument("--json", action="store_true")

    p_sidl = sub.add_parser("semantic-idle")
    p_sidl.add_argument("--minutes", type=float, required=True, help="Idle auto-release timeout in minutes (default 30; 0 disables residency).")
    _add_data_args(p_sidl)
    p_sidl.add_argument("--json", action="store_true")

    p_sunl = sub.add_parser("semantic-unload")
    p_sunl.add_argument("--model", default=None)
    _add_data_args(p_sunl)
    p_sunl.add_argument("--json", action="store_true")

    p_cset = sub.add_parser("cue-set")
    p_cset.add_argument("--id", required=True)
    p_cset.add_argument("--expected-cue-rev", type=int, default=None)
    p_cset.add_argument("--alias", nargs="*", default=None)
    p_cset.add_argument("--phenomenon", nargs="*", default=None)
    p_cset.add_argument("--confusable", nargs="*", default=None)
    p_cset.add_argument("--graph", default=None)
    p_cset.add_argument("--rules", default=None)
    p_cset.add_argument("--agent", default=None)
    _add_data_args(p_cset)
    p_cset.add_argument("--json", action="store_true")

    p_clist = sub.add_parser("cue-list")
    p_clist.add_argument("--id", required=True)
    p_clist.add_argument("--include-stale", action="store_true")
    p_clist.add_argument("--graph", default=None)
    p_clist.add_argument("--rules", default=None)
    _add_data_args(p_clist)
    p_clist.add_argument("--json", action="store_true")

    # v0.11.0: Cross-source concept links sidecar (zero DB schema bump)
    p_lset = sub.add_parser("link-set")
    p_lset.add_argument("--from", dest="from_id", required=True, help="Full 36-char source knowledge_id.")
    p_lset.add_argument("--to", dest="to_target", required=True, help="Target page name or full 36-char knowledge_id.")
    p_lset.add_argument("--role", default="related", help="background|premise|supplement|verify|limit|counterexample|correction|case|related")
    p_lset.add_argument("--basis", default="user_confirmed", help="user_confirmed|explicit_ref|case_evidence|ai_candidate")
    p_lset.add_argument("--note", default="")
    p_lset.add_argument("--graph", default=None)
    p_lset.add_argument("--rules", default=None)
    _add_data_args(p_lset)
    p_lset.add_argument("--json", action="store_true")

    p_llist = sub.add_parser("link-list")
    p_llist.add_argument("--id", required=True, help="Knowledge ID (full 36-char).")
    p_llist.add_argument("--graph", default=None)
    p_llist.add_argument("--rules", default=None)
    _add_data_args(p_llist)
    p_llist.add_argument("--json", action="store_true")

    p_lrem = sub.add_parser("link-remove")
    p_lrem.add_argument("--from", dest="from_id", required=True, help="Full 36-char source knowledge_id.")
    p_lrem.add_argument("--to", dest="to_target", required=True, help="Target page name or full 36-char knowledge_id.")
    p_lrem.add_argument("--graph", default=None)
    _add_data_args(p_lrem)
    p_lrem.add_argument("--json", action="store_true")

    p_pdisc = sub.add_parser("priority-discover")
    p_pdisc.add_argument("--graph", default=None)
    p_pdisc.add_argument("--rules", default=None)
    p_pdisc.add_argument("--max-items", type=int, default=300)
    _add_data_args(p_pdisc)
    p_pdisc.add_argument("--json", action="store_true")

    p_idxr = sub.add_parser("index-rebuild")
    p_idxr.add_argument("--graph", default=None)
    _add_data_args(p_idxr)
    p_idxr.add_argument("--json", action="store_true")

    # v0.5.0: Multi-format local rebuildable knowledge relation index
    p_ibld = sub.add_parser("index-build")
    p_ibld.add_argument("--graph", default=None)
    p_ibld.add_argument("--mode", choices=INDEX_MODES, default=None, help="catalog | metadata | structure (default: saved preference or catalog).")
    p_ibld.add_argument("--vault-format", choices=VAULT_FORMATS, default="auto")
    p_ibld.add_argument("--force-recheck", action="store_true", help="Re-read files even if mtime/size match.")
    p_ibld.add_argument("--full-rebuild", action="store_true", help="Recreate relations_<graph_id>.sqlite from scratch.")
    p_ibld.add_argument("--set-mode", action="store_true", help="Persist --mode as the graph's long-term indexing preference in config.json.")
    _add_data_args(p_ibld)
    p_ibld.add_argument("--json", action="store_true")

    p_ist = sub.add_parser("index-status")
    p_ist.add_argument("--graph", default=None)
    _add_data_args(p_ist)
    p_ist.add_argument("--json", action="store_true")

    p_iqry = sub.add_parser("index-query")
    p_iqry.add_argument("--graph", default=None)
    p_iqry.add_argument("--target", default=None, help="Page name, path, or alias for L1 overview.")
    p_iqry.add_argument("--tag", default=None, help="Query authorized pages/blocks for exact tag (add --include-children for nested tags).")
    p_iqry.add_argument("--include-children", action="store_true")
    p_iqry.add_argument("--mentions", default=None, help="On-demand unlinked mention scan over authorized body pages.")
    p_iqry.add_argument("--insights", action="store_true", help="Discover orphans, journal-only pages, stubs, image-heavy & unresolved refs.")
    p_iqry.add_argument("--context", action="store_true", help="Return heading path, parent chain, block, children & attachments.")
    p_iqry.add_argument("--page", default=None, help="Page name/path for --context.")
    p_iqry.add_argument("--line", type=int, default=None, help="Line number for --context.")
    p_iqry.add_argument("--block-id", default=None, help="UUID or Obsidian ^block-id for --context.")
    p_iqry.add_argument("--include-backlinks", action="store_true")
    p_iqry.add_argument("--include-neighbors", action="store_true")
    p_iqry.add_argument("--max-chars", type=int, default=1800)
    p_iqry.add_argument("--limit", type=int, default=30)
    p_iqry.add_argument("--offset", type=int, default=0, help="Pagination offset for virtual concept backlinks.")
    p_iqry.add_argument("--rules", default=None)
    p_iqry.add_argument("--read-only", action="store_true", help="Disable auto incremental refresh on this query.")
    p_iqry.add_argument("--compact", action="store_true", help="Compact AI-friendly output omitting empty defaults.")
    _add_data_args(p_iqry)
    p_iqry.add_argument("--json", action="store_true")

    # v0.12.0: Read-only multi-hop deep study frontier & completeness checker
    p_sfr = sub.add_parser("study-frontier")
    p_sfr.add_argument("--graph", default=None)
    p_sfr.add_argument("--topic", default="", help="Topic name to seed from matching authorized knowledge items.")
    p_sfr.add_argument("--pages", nargs="*", default=None, help="Explicit authorized seed page names.")
    p_sfr.add_argument("--goal", default="", help="Original study goal anchor for anti-drift relevance ranking.")
    p_sfr.add_argument("--task-id", default="", help="Optional task checkpoint ID to overlay prior study stages.")
    p_sfr.add_argument("--max-hops", type=int, default=8, help="Max BFS hop depth (1-15, default 8).")
    p_sfr.add_argument("--include-mentions", action="store_true", help="Opt-in bounded unlinked mention discovery on seed pages.")
    p_sfr.add_argument("--limit", type=int, default=8, help="Max frontier items per page (1-30, default 8).")
    p_sfr.add_argument("--offset", type=int, default=0, help="Pagination offset.")
    p_sfr.add_argument("--max-chars", type=int, default=1400, help="Char budget for emitted frontier slice.")
    p_sfr.add_argument("--check", action="store_true", help="Emit pre-completion completeness & gap summary instead of frontier list.")
    p_sfr.add_argument("--rules", default=None)
    _add_data_args(p_sfr)
    p_sfr.add_argument("--json", action="store_true")

    p_iauth = sub.add_parser("index-auth")
    p_iauth.add_argument("--graph", default=None)
    p_iauth.add_argument("--show", action="store_true", help="Read-only display of current relation-index authorization.")
    p_iauth.add_argument("--mode", choices=INDEX_MODES, default=None, help="Set index_mode: catalog | metadata | structure.")
    p_iauth.add_argument("--allow-non-excluded-index", action="store_true", help="Opt-in: allow local indexing of default-unlisted non-excluded pages (never widens AI body reads or explicit catalog_only_pages).")
    p_iauth.add_argument("--expose-metadata", action="store_true", help="Opt-in: expose title/aliases/tags/link counts (NO body/snippets) for discovery-indexed pages.")
    p_iauth.add_argument("--hide-metadata", action="store_true", help="Stop exposing metadata for discovery-indexed pages immediately.")
    p_iauth.add_argument("--revoke", action="store_true", help="Revoke non-excluded local indexing and metadata exposure immediately, downgrading to catalog.")
    p_iauth.add_argument("--purge", action="store_true", help="Delete derived relations_<graph_id>.sqlite cache files immediately.")
    p_iauth.add_argument("--rebuild", action="store_true", help="Immediately rebuild/re-strip the derived relation index after policy change.")
    p_iauth.add_argument("--vault-format", choices=VAULT_FORMATS, default=None)
    p_iauth.add_argument("--cooldown-seconds", type=float, default=None, help="Auto-refresh sweep cooldown seconds (default 10).")
    _add_data_args(p_iauth)
    p_iauth.add_argument("--json", action="store_true")

    p_iprf = sub.add_parser("index-prefer")
    p_iprf.add_argument("--graph", default=None)
    p_iprf.add_argument("--alias", default=None)
    p_iprf.add_argument("--page", default=None)
    p_iprf.add_argument("--clear", action="store_true")
    p_iprf.add_argument("--list", action="store_true")
    _add_data_args(p_iprf)
    p_iprf.add_argument("--json", action="store_true")

    # P3.1: Persistent per-graph scope rules
    p_rset = sub.add_parser("rules-set")
    p_rset.add_argument("--graph", default=None)
    p_rset.add_argument("--rules", required=True)
    _add_data_args(p_rset)
    p_rset.add_argument("--json", action="store_true")

    p_rshow = sub.add_parser("rules-show")
    p_rshow.add_argument("--graph", default=None)
    _add_data_args(p_rshow)
    p_rshow.add_argument("--json", action="store_true")

    # P3.1: Cross-Agent lightweight task checkpoints
    p_tsave = sub.add_parser("task-save")
    p_tsave.add_argument("--task-id", required=True)
    p_tsave.add_argument("--graph", default=None)
    p_tsave.add_argument("--goal", default="")
    p_tsave.add_argument("--topic", default="")
    p_tsave.add_argument("--status", default="in_progress")
    p_tsave.add_argument("--agent", default=None)
    p_tsave.add_argument("--completed", nargs="*", default=None)
    p_tsave.add_argument("--pending", nargs="*", default=None)
    p_tsave.add_argument("--knowledge-ids", nargs="*", default=None)
    p_tsave.add_argument("--open-questions", nargs="*", default=None)
    p_tsave.add_argument("--constraints", nargs="*", default=None)
    p_tsave.add_argument("--next-step", default="")
    p_tsave.add_argument("--study-stage-json", default=None, help="Optional JSON object mapping authorized page name to study stage (discovered|skimmed|partial|deep_read|distilled|verified|stale|paused|unknown_history).")
    p_tsave.add_argument("--frontier-remaining", nargs="*", default=None, help="Optional ordered list of remaining study frontier pages (cap 60).")
    p_tsave.add_argument("--pause-reason", default=None, help="Optional short reason when pausing deep study.")
    p_tsave.add_argument("--expected-rev", type=int, default=None)
    _add_data_args(p_tsave)
    p_tsave.add_argument("--json", action="store_true")

    p_tlist = sub.add_parser("task-list")
    p_tlist.add_argument("--graph", default=None)
    _add_data_args(p_tlist)
    p_tlist.add_argument("--json", action="store_true")

    p_tshow = sub.add_parser("task-show")
    p_tshow.add_argument("--task-id", required=True)
    p_tshow.add_argument("--graph", default=None)
    _add_data_args(p_tshow)
    p_tshow.add_argument("--json", action="store_true")

    # P3.1: Portable backup, verify & restore
    p_bexp = sub.add_parser("backup-export")
    p_bexp.add_argument("--out", required=True)
    p_bexp.add_argument("--include-query-aliases", action="store_true", help="Export only query_aliases from config.json (no tool paths or credentials).")
    p_bexp.add_argument("--include-user-tools", action="store_true", help="Opt-in export of USER_TOOLS.md after secret-pattern scan.")
    _add_data_args(p_bexp)
    p_bexp.add_argument("--json", action="store_true")

    p_bver = sub.add_parser("backup-verify")
    p_bver.add_argument("--archive", required=True)
    p_bver.add_argument("--json", action="store_true")

    p_brst = sub.add_parser("backup-restore")
    p_brst.add_argument("--archive", required=True)
    p_brst.add_argument("--target-data-root", required=True)
    p_brst.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    p_brst.add_argument("--json", action="store_true")

    from .structured.cli_handlers import STRUCTURED_COMMANDS, dispatch_structured_command, register_structured_subparsers
    register_structured_subparsers(sub)

    args = parser.parse_args(argv)

    # v0.13.0: Session-level read-only enforcement (blocks write commands across core & structured extensions).
    _ro_blocked = (
        args.cmd in _WRITE_COMMANDS
        or ("capture" in args.cmd or "write" in args.cmd or "set" in args.cmd or "init" in args.cmd)
        or (args.cmd == "structured-research" and (bool(getattr(args, "save_study", None)) or bool(getattr(args, "refresh", False))))
        or (args.cmd == "structured-evidence" and getattr(args, "action", "") != "list")
        or (args.cmd == "structured-cache" and getattr(args, "action", "") != "status")
        or (args.cmd == "structured-backup" and getattr(args, "action", "") != "verify")
        or (args.cmd == "runtime-calls" and (bool(getattr(args, "enable", False)) or bool(getattr(args, "disable", False))))
        or (args.cmd in ("dashboard", "memory") and bool(getattr(args, "clean_snapshots", False)) and not bool(getattr(args, "dry_run", False)))
    )
    if session_ro and _ro_blocked:
        print(json.dumps({"ok": False, "status": "session_readonly", "error": "session_readonly_mode", "cmd": args.cmd}, ensure_ascii=False))
        return 2
    if session_ro and hasattr(args, "read_only"):
        args.read_only = True

    # v0.13.0: Multi-vault isolation guard (prevents missing dir creation, graph-dir misuse, cache collisions & instance mismatch).
    if args.cmd not in ("vault-list", "vault-add", "vault-init", "vault-remove", "tine-doctor") and (
        explicit_data_root_tok is not None or expect_instance is not None or no_create or os.environ.get("LINDY_DATA_ROOT", "").strip()
    ):
        _dr_arg = getattr(args, "data_root", None)
        _tr_arg = bool(getattr(args, "trial", False))
        try:
            _chk_paths = resolve_paths(_dr_arg, trial=_tr_arg)
            _ok_iso, _iso_err = validate_instance_isolation(
                _chk_paths,
                expected_instance=expect_instance,
                no_create=no_create,
                data_root_explicit=(_dr_arg is not None or bool(os.environ.get("LINDY_DATA_ROOT", "").strip())),
            )
        except ValueError as _iso_exc:
            print(json.dumps({"ok": False, "status": "invalid_data_root", "error": str(_iso_exc)}, ensure_ascii=False))
            return 2
        if not _ok_iso:
            print(json.dumps({"ok": False, "status": _iso_err, "error": _iso_err}, ensure_ascii=False))
            return 2

    if args.cmd in STRUCTURED_COMMANDS:
        return dispatch_structured_command(args)

    # v0.13.0: Multi-vault alias & explicit init subcommands (never touch default bootstrap.json).
    if args.cmd == "vault-list":
        reg = load_vault_registry()
        items_vl = []
        for al, p_str in sorted(reg.items()):
            vp = Path(p_str)
            try:
                _inst_vl = read_instance_id(resolve_paths(vp)) if vp.is_dir() else None
            except ValueError:
                _inst_vl = None
            items_vl.append({
                "alias": al,
                "data_root": str(vp),
                "exists": vp.is_dir(),
                "initialized": (vp / "state.db").is_file() or (vp / "instance.json").is_file(),
                "instance_id": _inst_vl,
            })
        print(json.dumps({"ok": True, "vaults": items_vl}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "vault-show":
        _vs_paths = resolve_paths(args.data_root, trial=args.trial)
        _vs_reg = load_vault_registry()
        _vs_norm = os.path.normcase(str(_vs_paths.data_root.resolve()))
        _vs_alias = next(
            (k for k, v in _vs_reg.items() if os.path.normcase(str(Path(os.path.expandvars(v)).expanduser().resolve())) == _vs_norm),
            None,
        )
        _vs_env = inspect_env_state(_vs_paths)
        print(json.dumps({
            "ok": True,
            "alias": _vs_alias,
            "data_root": str(_vs_paths.data_root),
            "cache_root": str(_vs_paths.cache_root),
            "instance_id": read_instance_id(_vs_paths),
            "initialized": _vs_env["initialized"],
            "env_state": _vs_env["env_state"],
            "session_readonly": session_ro,
            "source": "explicit_or_vault" if (args.data_root is not None) else ("env_LINDY_DATA_ROOT" if os.environ.get("LINDY_DATA_ROOT", "").strip() else "default_bootstrap"),
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "vault-add":
        _va_p = Path(os.path.expandvars(args.path)).expanduser().resolve()
        if not _va_p.is_dir():
            print(json.dumps({"ok": False, "status": "not_found", "error": "vault_dir_not_found_use_vault_init_to_create"}, ensure_ascii=False))
            return 2
        _va_paths = resolve_paths(_va_p)
        _va_ok, _va_err = validate_instance_isolation(_va_paths, no_create=True, data_root_explicit=True)
        if not _va_ok:
            print(json.dumps({"ok": False, "status": _va_err, "error": _va_err}, ensure_ascii=False))
            return 2
        ok_sa, info_sa = save_vault_alias(args.alias, _va_p)
        print(json.dumps({"ok": ok_sa, **info_sa, "instance_id": read_instance_id(_va_paths)}, ensure_ascii=False, indent=2))
        return 0 if ok_sa else 2

    if args.cmd == "vault-init":
        _vi_p = Path(os.path.expandvars(args.path)).expanduser().resolve()
        try:
            _vi_paths = resolve_paths(_vi_p)
        except ValueError as _vi_exc:
            print(json.dumps({"ok": False, "status": "invalid_data_root", "error": str(_vi_exc)}, ensure_ascii=False))
            return 2
        if (_vi_paths.data_root / "instance.json").is_file() or _vi_paths.state_db.exists():
            print(json.dumps({"ok": False, "status": "vault_already_initialized", "error": "vault_already_initialized"}, ensure_ascii=False))
            return 2
        if _vi_paths.data_root.exists():
            try:
                _has_existing = any(_vi_paths.data_root.iterdir())
            except OSError:
                _has_existing = True
            if _has_existing:
                _vi_ok0, _vi_err0 = validate_instance_isolation(_vi_paths, no_create=False, data_root_explicit=True)
                if not _vi_ok0:
                    print(json.dumps({"ok": False, "status": _vi_err0, "error": _vi_err0}, ensure_ascii=False))
                    return 2
                print(json.dumps({"ok": False, "status": "vault_dir_not_empty", "error": "vault_dir_not_empty"}, ensure_ascii=False))
                return 2
        if args.alias is not None:
            _al_clean = str(args.alias).strip()
            if not _al_clean or "/" in _al_clean or "\\" in _al_clean or len(_al_clean) > 48:
                print(json.dumps({"ok": False, "status": "invalid_vault_alias", "error": "invalid_vault_alias"}, ensure_ascii=False))
                return 2
        _vi_ok, _vi_err = validate_instance_isolation(_vi_paths, no_create=False, data_root_explicit=True)
        if not _vi_ok:
            print(json.dumps({"ok": False, "status": _vi_err, "error": _vi_err}, ensure_ascii=False))
            return 2
        ensure_dirs(_vi_paths)
        _vi_inst = ensure_instance_id(_vi_paths)
        _vi_out: dict[str, object] = {"ok": True, "data_root": str(_vi_paths.data_root), "cache_root": str(_vi_paths.cache_root), "instance_id": _vi_inst}
        if args.alias:
            ok_al, info_al = save_vault_alias(args.alias, _vi_paths.data_root)
            if not ok_al:
                print(json.dumps({"ok": False, **info_al}, ensure_ascii=False))
                return 2
            _vi_out["alias"] = args.alias
        print(json.dumps(_vi_out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "vault-remove":
        removed = remove_vault_alias(args.alias)
        print(json.dumps({"ok": removed, "alias": args.alias, "removed": removed}, ensure_ascii=False))
        return 0 if removed else 4

    # v0.13.0: Optional, default-OFF, loopback-only local LLM helper subcommands
    if args.cmd in ("llm-status", "llm-configure", "llm-mode", "llm-enable", "llm-disable", "llm-remove", "llm-probe", "llm-rerank", "llm-classify"):
        from .local_llm import (
            classify_candidates,
            load_llm_health,
            load_local_llm_config,
            probe_local_llm,
            remove_local_llm_config,
            rerank_evidence_ids,
            save_local_llm_config,
            set_local_llm_enabled,
            set_local_llm_mode,
        )

        llm_paths = resolve_paths(args.data_root, trial=args.trial)
        if args.cmd == "llm-status":
            cfg_l = load_local_llm_config(llm_paths)
            hl_l = load_llm_health(llm_paths)
            print(json.dumps({"ok": True, **cfg_l, "health": hl_l}, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "llm-configure":
            ok_lc, info_lc = save_local_llm_config(
                llm_paths,
                base_url=args.base_url,
                model=args.model,
                api_key_env=args.api_key_env,
                enabled=bool(args.enable),
                mode=args.mode,
                timeout_s=float(args.timeout),
                max_tokens=int(args.max_tokens),
            )
            print(json.dumps({"ok": ok_lc, **info_lc}, ensure_ascii=False, indent=2))
            return 0 if ok_lc else 2
        if args.cmd == "llm-mode":
            ok_lm, info_lm = set_local_llm_mode(llm_paths, args.mode)
            print(json.dumps({"ok": ok_lm, **info_lm}, ensure_ascii=False, indent=2))
            return 0 if ok_lm else 2
        if args.cmd in ("llm-enable", "llm-disable"):
            ok_le, info_le = set_local_llm_enabled(llm_paths, args.cmd == "llm-enable")
            print(json.dumps({"ok": ok_le, **info_le}, ensure_ascii=False, indent=2))
            return 0 if ok_le else 2
        if args.cmd == "llm-remove":
            rem_llm = remove_local_llm_config(llm_paths)
            print(json.dumps({"ok": True, "removed": rem_llm}, ensure_ascii=False))
            return 0
        if args.cmd == "llm-probe":
            pr_llm = probe_local_llm(llm_paths, read_only=session_ro)
            print(json.dumps(pr_llm, ensure_ascii=False, indent=2))
            return 0 if pr_llm.get("ok") else 1

        # llm-rerank / llm-classify accept already-authorized JSON candidates (ZERO silent 50-item truncation!).
        raw_c_str: str | None = None
        if args.candidates_file is not None:
            try:
                raw_c_str = Path(args.candidates_file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                print(json.dumps({"ok": False, "error": f"invalid_candidates_file:{type(exc).__name__}"}, ensure_ascii=False))
                return 2
        elif args.candidates_json is not None:
            raw_c_str = args.candidates_json
        if raw_c_str is None:
            print(json.dumps({"ok": False, "error": "candidates_json_or_file_required"}, ensure_ascii=False))
            return 2
        try:
            parsed_c = json.loads(raw_c_str)
        except json.JSONDecodeError:
            print(json.dumps({"ok": False, "error": "invalid_candidates_json"}, ensure_ascii=False))
            return 2
        if not isinstance(parsed_c, list):
            print(json.dumps({"ok": False, "error": "candidates_must_be_list"}, ensure_ascii=False))
            return 2
        clean_cands = [
            {"id": str(item["id"]), "text": str(item.get("text") or "")}
            for item in parsed_c
            if isinstance(item, dict) and item.get("id")
        ]
        if args.cmd == "llm-rerank":
            rr_out = rerank_evidence_ids(
                llm_paths,
                args.query,
                clean_cands,
                offset=int(args.offset),
                batch_size=int(args.batch_size),
                max_batches=int(args.max_batches),
                read_only=session_ro,
            )
            print(json.dumps(rr_out, ensure_ascii=False, indent=2))
            return 0
        cl_out = classify_candidates(
            llm_paths,
            clean_cands,
            offset=int(args.offset),
            batch_size=int(args.batch_size),
            max_batches=int(args.max_batches),
            read_only=session_ro,
        )
        print(json.dumps(cl_out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "runtime-calls":
        from .runtime_status import read_runtime_calls, set_call_log_enabled

        rc_paths = resolve_paths(args.data_root, trial=args.trial)
        if args.enable and args.disable:
            print(json.dumps({"ok": False, "error": "choose_either_enable_or_disable"}, ensure_ascii=False))
            return 2
        if args.enable or args.disable:
            out_t = set_call_log_enabled(rc_paths, bool(args.enable))
            print(json.dumps(out_t, ensure_ascii=False, indent=2))
            return 0
        print(json.dumps({"ok": True, **read_runtime_calls(rc_paths, limit=int(args.limit))}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "memory":
        import webbrowser
        from .memory_browser import (
            clean_owned_snapshots,
            collect_memory_snapshot,
            default_memory_path,
            write_memory_browser,
        )

        m_paths = resolve_paths(args.data_root, trial=args.trial)
        if getattr(args, "clean_snapshots", False):
            res_cl = clean_owned_snapshots(m_paths, dry_run=bool(getattr(args, "dry_run", False)))
            print(json.dumps(res_cl, ensure_ascii=False))
            return 0 if res_cl.get("ok") else 2
        m_lang = os.environ.get("LINDY_LANG", "zh-CN")
        snap_m = collect_memory_snapshot(
            m_paths,
            graph_arg=args.graph,
            topic_filter=str(args.topic or ""),
            status_filter=str(args.status or ""),
            query_text=str(getattr(args, "query", "") or ""),
            before_cursor=str(getattr(args, "before_cursor", "") or ""),
            max_items=int(args.max_items),
        )
        if snap_m.get("error") in ("invalid_cursor", "graph_not_found", "rules_unreadable", "rules_missing_unexpectedly"):
            print(json.dumps({"ok": False, "status": snap_m["error"], "error": snap_m["error"]}, ensure_ascii=False))
            return 2
        if session_ro:
            cnt = snap_m["counts"]
            print(json.dumps({
                "ok": bool(snap_m.get("available")),
                "status": "session_readonly_text_only",
                "available": bool(snap_m.get("available")),
                "error": snap_m.get("error", ""),
                "counts": cnt,
                "truncated": bool(snap_m.get("truncated")),
                "summary": (
                    f"memory current={cnt['current_total']} "
                    f"(formal={cnt['formal']} [excl_corr={cnt['formal_excl_correction']}, corr={cnt['correction']}], "
                    f"cand={cnt['candidate']}) topics={cnt['topics']} review={cnt['needs_review']}"
                ),
            }, ensure_ascii=False))
            return 0
        out_mp = Path(args.out) if args.out else default_memory_path(m_paths, str(snap_m.get("instance_short") or "default"))
        # Link back to sibling dashboard_<inst>.html if it already exists
        from .dashboard import default_dashboard_path
        dash_cand = Path(os.path.abspath(out_mp)).parent / default_dashboard_path(m_paths, {"vault": {"instance_short": snap_m.get("instance_short") or "default"}}).name
        if dash_cand.is_file():
            snap_m["dashboard_href"] = dash_cand.name
        ok_m, info_m = write_memory_browser(m_paths, snap_m, out_path=out_mp, default_lang=m_lang, session_ro=session_ro)
        if not ok_m:
            print(json.dumps({"ok": False, **info_m}, ensure_ascii=False))
            return 2
        opened_m = False
        if args.open:
            try:
                opened_m = bool(webbrowser.open(Path(str(info_m["path"])).resolve().as_uri()))
            except Exception:
                opened_m = False
        print(json.dumps({"ok": True, **info_m, "counts": snap_m["counts"], "opened": opened_m}, ensure_ascii=False))
        return 0

    if args.cmd == "dashboard":
        import webbrowser
        from .dashboard import default_dashboard_path, write_dashboard_snapshot
        from .memory_browser import (
            clean_owned_snapshots,
            collect_memory_snapshot,
            default_memory_path,
            write_memory_browser,
        )
        from .runtime_status import collect_runtime_status, format_status_summary

        d_paths = resolve_paths(args.data_root, trial=args.trial)
        if getattr(args, "clean_snapshots", False):
            res_cl = clean_owned_snapshots(d_paths, dry_run=bool(getattr(args, "dry_run", False)))
            print(json.dumps(res_cl, ensure_ascii=False))
            return 0 if res_cl.get("ok") else 2
        d_src = "explicit_or_vault" if (args.data_root is not None) else ("env_LINDY_DATA_ROOT" if os.environ.get("LINDY_DATA_ROOT", "").strip() else "default_bootstrap")
        d_lang = os.environ.get("LINDY_LANG", "zh-CN")
        want_html = (not args.text) and (not session_ro)
        snap = collect_runtime_status(
            d_paths,
            graph_arg=args.graph,
            session_ro=session_ro,
            deep_probe=bool(args.deep),
            source_label=d_src,
            include_full_paths=want_html,
        )
        if args.text:
            txt_s = format_status_summary(snap, lang=d_lang)
            if args.json:
                print(json.dumps({"ok": True, "mode": "text", "health": snap["health"], "summary": txt_s}, ensure_ascii=False))
            else:
                print(txt_s)
            return 0
        if session_ro:
            txt_s = format_status_summary(snap, lang=d_lang)
            print(json.dumps({"ok": True, "status": "session_readonly_text_only", "health": snap["health"], "summary": txt_s}, ensure_ascii=False))
            return 0
        out_p = Path(args.out) if args.out else default_dashboard_path(d_paths, snap)
        out_p_abs = Path(os.path.abspath(out_p.expanduser()))
        mem_href = ""
        mem_info: dict[str, object] | None = None
        if getattr(args, "with_memory", False):
            from .dashboard import verify_snapshot_ownership
            from .memory_browser import _validate_safe_out_path

            # Preflight BOTH target safety/ownership AND memory snapshot health before ANY write!
            res_dp, err_dp = _validate_safe_out_path(out_p_abs, REPO_ROOT)
            if err_dp or res_dp is None:
                print(json.dumps({"ok": False, "status": "unsafe_output_path", "error": err_dp or "unsafe_output_path"}, ensure_ascii=False))
                return 2
            full_inst_d = read_instance_id(d_paths) or ""
            inst_s = str(snap.get("vault", {}).get("instance_short") or (full_inst_d[:8] if full_inst_d else "uninit"))
            if res_dp.exists():
                ok_do, why_do, _st_do = verify_snapshot_ownership(
                    res_dp,
                    expected_inst_short=inst_s,
                    expected_full_instance_id=full_inst_d,
                    expected_kind="dashboard",
                )
                if not ok_do:
                    print(json.dumps({"ok": False, "status": "unsafe_output_path", "error": "refuse_overwrite_unowned_file", "reason": why_do}, ensure_ascii=False))
                    return 2
            mem_out = (out_p_abs.parent / default_memory_path(d_paths, inst_s).name) if args.out else default_memory_path(d_paths, inst_s)
            snap_m = collect_memory_snapshot(
                d_paths,
                graph_arg=args.graph,
                dashboard_href=out_p_abs.name,
            )
            if snap_m.get("error") in ("invalid_cursor", "graph_not_found", "rules_unreadable", "rules_missing_unexpectedly"):
                print(json.dumps({"ok": False, "status": snap_m["error"], "error": snap_m["error"]}, ensure_ascii=False))
                return 2
            ok_m, info_m = write_memory_browser(d_paths, snap_m, out_path=mem_out, default_lang=d_lang, session_ro=session_ro)
            if not ok_m:
                print(json.dumps({"ok": False, **info_m}, ensure_ascii=False))
                return 2
            mem_href = Path(str(info_m["path"])).name
            mem_info = info_m
        else:
            existing_mem = default_memory_path(d_paths, str(snap.get("vault", {}).get("instance_short") or "default"))
            if Path(os.path.abspath(existing_mem)).parent == out_p_abs.parent and existing_mem.is_file():
                mem_href = existing_mem.name
        ok_d, info_d = write_dashboard_snapshot(
            d_paths, snap, out_path=out_p, default_lang=d_lang, memory_href=mem_href, session_ro=session_ro
        )
        if not ok_d:
            print(json.dumps({"ok": False, **info_d}, ensure_ascii=False))
            return 2
        opened = False
        if args.open:
            try:
                opened = bool(webbrowser.open(Path(str(info_d["path"])).resolve().as_uri()))
            except Exception:
                opened = False
        resp_d: dict[str, object] = {"ok": True, **info_d, "opened": opened}
        if mem_info is not None:
            resp_d["memory_path"] = mem_info.get("path")
            resp_d["memory_bytes"] = mem_info.get("bytes")
            resp_d["memory_item_count"] = mem_info.get("item_count")
            resp_d["memory_truncated"] = mem_info.get("truncated")
        print(json.dumps(resp_d, ensure_ascii=False))
        return 0

    if args.cmd == "status":
        paths = resolve_paths(args.data_root, trial=args.trial)
        if getattr(args, "summary", False):
            from .runtime_status import collect_runtime_status, format_status_summary

            s_src = "explicit_or_vault" if (args.data_root is not None) else ("env_LINDY_DATA_ROOT" if os.environ.get("LINDY_DATA_ROOT", "").strip() else "default_bootstrap")
            snap_s = collect_runtime_status(paths, graph_arg=args.graph, session_ro=session_ro, deep_probe=bool(args.deep), source_label=s_src)
            txt_s = format_status_summary(snap_s, lang=os.environ.get("LINDY_LANG", "zh-CN"))
            if args.json:
                print(json.dumps({"ok": snap_s["health"] != "error", "summary": txt_s, **snap_s}, ensure_ascii=False))
            else:
                print(txt_s)
            return 0
        env = inspect_env_state(paths)
        instance_id = env["instance_id"]
        glist = list_graphs(paths)
        if args.graph:
            default_graph = next((g for g in glist if g.get("name") == args.graph or g.get("graph_id") == args.graph), None)
            if default_graph is None:
                print(json.dumps({"ok": False, "status": "graph_not_found", "error": "graph_not_found", "graph": args.graph}, ensure_ascii=False))
                return 2
        else:
            default_graph = next((g for g in glist if g.get("is_default")), None)
        raw_tools = probe_tools(paths, deep=args.deep)
        if args.deep:
            tools_out = raw_tools
        else:
            tools_out = {
                "config_exists": raw_tools["config_exists"],
                **{
                    k: {"configured": v["configured"], "available": v["available"]}
                    for k, v in raw_tools.items()
                    if isinstance(v, dict)
                },
            }
        is_corrupt = env["env_state"] == "db_corrupt"
        sem_st_obj = get_semantic_status(paths, str(default_graph["graph_id"]) if (default_graph and default_graph.get("graph_id")) else None)
        out_st: dict[str, object] = {
            "ok": not is_corrupt,
            "initialized": env["initialized"],
            "env_state": env["env_state"],
            "state_db_exists": env["state_db_exists"],
            "version": __version__,
            "schema_version": __schema_version__,
            "instance_id": instance_id,
            "env_mode": _env_mode(args),
            "data_root": str(paths.data_root),
            "cache_root": str(paths.cache_root),
            "state_db": str(paths.state_db),
            "default_graph": default_graph,
            "registered_graph_count": len(glist),
            "semantic_status": sem_st_obj["semantic_status"],
            "tools": tools_out,
        }
        ip = sem_st_obj.get("install_prompt")
        if isinstance(ip, dict) and ip.get("should_prompt"):
            out_st["semantic_install_prompt"] = ip
        if default_graph and default_graph.get("graph_id"):
            from .runtime_status import _safe_knowledge_counts
            import sqlite3 as _st_sqlite

            dgid = str(default_graph["graph_id"])
            rel_rules, rel_r_st = load_persisted_rules_checked(paths.data_root, dgid)
            _rules_bad = rel_r_st == "rules_unreadable"
            _rules_err = "rules_unreadable" if _rules_bad else ""
            if rel_r_st == "missing" and paths.state_db.is_file():
                _rconn = None
                try:
                    _rconn = _st_sqlite.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                    if has_unexpected_missing_rules(_rconn, dgid):
                        _rules_bad = True
                        _rules_err = "rules_missing_unexpectedly"
                except _st_sqlite.Error:
                    pass
                finally:
                    if _rconn is not None:
                        _rconn.close()
            out_st["knowledge"] = _safe_knowledge_counts(
                paths,
                dgid,
                effective_rules=rel_rules,
                rules_unreadable=_rules_bad,
                rules_error=_rules_err,
            )
            if rel_r_st == "rules_unreadable":
                out_st["relation_index"] = {
                    "exists": True,
                    "status": "rules_unreadable",
                    "index_mode": "unknown",
                    "total_indexed_pages": 0,
                    "needs_rebuild": False,
                }
            else:
                rel_pol = load_relation_policy(paths, dgid)
                rel_st = get_relation_index_status(paths, dgid, rules=rel_rules, policy=rel_pol)
                out_st["relation_index"] = {
                    "exists": rel_st.get("exists", False),
                    "status": rel_st.get("status"),
                    "index_mode": rel_st.get("index_mode"),
                    "total_indexed_pages": rel_st.get("total_indexed_pages", 0),
                    "body_authorized_pages": rel_st.get("body_authorized_pages", 0),
                    "discovery_indexed_pages": rel_st.get("discovery_indexed_pages", 0),
                    "needs_rebuild": rel_st.get("needs_rebuild", False),
                    "rules_changed_since_build": rel_st.get("rules_changed_since_build", False),
                }
        if env.get("hint"):
            out_st["hint"] = env["hint"]
        print(json.dumps(out_st, ensure_ascii=False))
        return 2 if is_corrupt else 0

    if args.cmd == "doctor":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        instance_id = env["instance_id"]
        glist = list_graphs(paths)
        default_graph = next((g for g in glist if g.get("is_default")), None)
        skill_path = REPO_ROOT / "LindyAssistant" / "SKILL.md"
        tine_graph = Path(str(default_graph["path"])) if (default_graph and default_graph.get("available")) else None
        tools_info = probe_tools(paths, deep=args.deep, tine_doctor_graph=tine_graph)
        dg_rules_configured = False
        dg_rules_status = "not_configured"
        if default_graph and default_graph.get("graph_id"):
            _, r_st = load_persisted_rules_checked(paths.data_root, str(default_graph["graph_id"]))
            dg_rules_status = r_st
            dg_rules_configured = r_st in ("ok", "rules_unreadable")
        is_corrupt = env["env_state"] == "db_corrupt"
        fts5_ok = is_fts5_available()
        fts_count: int | None = None
        cue_meta_healthy: bool | None = None
        cue_meta_status = "not_initialized"
        if env["state_db_exists"] and not is_corrupt:
            import sqlite3 as _sqlite3
            try:
                ro_conn = _sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                try:
                    fts_count = count_fts_rows_readonly(ro_conn)
                    cue_meta_healthy, cue_meta_status = inspect_cue_meta_health(ro_conn)
                    if dg_rules_status == "missing" and default_graph and default_graph.get("graph_id"):
                        if has_unexpected_missing_rules(ro_conn, str(default_graph["graph_id"])):
                            dg_rules_status = "rules_missing_unexpectedly"
                finally:
                    ro_conn.close()
            except _sqlite3.Error:
                fts_count = None
                cue_meta_healthy = False
                cue_meta_status = "db_read_error"
        rules_broken = dg_rules_status in ("rules_unreadable", "rules_missing_unexpectedly")
        out_doc: dict[str, object] = {
            "ok": skill_path.is_file() and not is_corrupt and not rules_broken,
            "initialized": env["initialized"],
            "env_state": env["env_state"],
            "version": __version__,
            "schema_version": __schema_version__,
            "instance_id": instance_id,
            "env_mode": _env_mode(args),
            "skill_path": str(skill_path),
            "skill_exists": skill_path.is_file(),
            "data_root": str(paths.data_root),
            "cache_root": str(paths.cache_root),
            "default_graph_rules_configured": dg_rules_configured,
            "default_graph_rules_status": dg_rules_status,
            "state_db_exists": env["state_db_exists"],
            "fts5_available": fts5_ok,
            "fts_indexed_count": fts_count,
            "cue_meta_healthy": cue_meta_healthy,
            "semantic": get_semantic_status(paths, str(default_graph["graph_id"]) if (default_graph and default_graph.get("graph_id")) else None),
            "cue_meta_status": cue_meta_status,
            "default_graph": default_graph,
            "graphs": glist,
            "tools": tools_info,
        }
        if env.get("hint"):
            out_doc["hint"] = env["hint"]
        print(json.dumps(out_doc, ensure_ascii=False, indent=2))
        if is_corrupt:
            return 2
        return 0 if skill_path.is_file() else 1

    if args.cmd == "graph-list":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        out: dict[str, object] = {
            "ok": True,
            "initialized": env["initialized"],
            "env_state": env["env_state"],
            "graphs": list_graphs(paths),
        }
        if env.get("hint"):
            out["hint"] = env["hint"]
        if args.discover:
            out["discovered_candidates"] = discover_known_graphs(paths, probe_caelune=args.probe_caelune)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "graph-add":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        ensure_instance_id(paths)
        try:
            entry = register_graph(paths, Path(args.path), name=args.name, aliases=args.alias, set_default=args.default)
        except (FileNotFoundError, ValueError) as exc:
            print(json.dumps({"ok": False, "status": "invalid_graph", "error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps({"ok": True, "graph": entry}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "graph-default":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        entry = set_default_graph(paths, args.name)
        if entry is None:
            print(json.dumps({"ok": False, "status": "not_found", "error": f"graph_not_registered:{args.name}"}, ensure_ascii=False))
            return 2
        print(json.dumps({"ok": True, "default_graph": entry}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "graph-remove":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        entry = remove_graph(paths, args.name)
        if entry is None:
            print(json.dumps({"ok": False, "status": "not_found", "error": f"graph_not_registered:{args.name}"}, ensure_ascii=False))
            return 2
        print(json.dumps({"ok": True, "removed": entry.get("name"), "graph_id": entry.get("graph_id")}, ensure_ascii=False))
        return 0

    if args.cmd == "graph-relocate":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        try:
            ok, info = relocate_graph(paths, args.name, Path(args.path), force=args.force)
        except (FileNotFoundError, ValueError) as exc:
            print(json.dumps({"ok": False, "status": "invalid_graph", "error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps({"ok": ok, **info}, ensure_ascii=False, indent=2))
        return 0 if ok else 2

    if args.cmd == "tool-status":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        out_ts: dict[str, object] = {
            "ok": True,
            "initialized": env["initialized"],
            "env_state": env["env_state"],
            "tools": probe_tools(paths, deep=args.deep),
        }
        if env.get("hint"):
            out_ts["hint"] = env["hint"]
        print(json.dumps(out_ts, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "tool-set":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        ok, info = set_tool_path(paths, args.tool, Path(args.path))
        print(json.dumps({"ok": ok, **info}, ensure_ascii=False, indent=2))
        return 0 if ok else 2

    if args.cmd == "tool-locate":
        cands = locate_tool_candidates(args.tool)
        print(json.dumps({"ok": True, "tool": args.tool, "candidates": cands}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "qkv-search":
        paths = resolve_paths(args.data_root, trial=args.trial)
        qkv_path = get_tool_path(paths, "quickkv")
        if qkv_path is None or not qkv_path.exists():
            print(json.dumps({"ok": False, "status": "quickkv_unavailable", "error": "quickkv_not_configured_or_missing"}, ensure_ascii=False))
            return 2
        q_root = ""
        q_mode: str | None = args.quickkv_mode
        if args.quickkv_data_root is not None:
            q_root = args.quickkv_data_root
        else:
            from .tools import _load_structured_qkv_isolation
            cfg_root, cfg_mode, cfg_err = _load_structured_qkv_isolation(paths)
            if cfg_err is not None:
                print(json.dumps({"ok": False, "status": "quickkv_isolation_error", "error": cfg_err}, ensure_ascii=False))
                return 2
            q_root = cfg_root
            if q_mode is None:
                q_mode = cfg_mode
        qres = quickkv_adapter.search(qkv_path, args.query, limit=args.limit, data_root=q_root, mode=q_mode)
        err_rc = 2 if (qres.warning and (
            qres.warning.startswith("invalid_quickkv_")
            or qres.warning.startswith("quickkv_data_root_")
        )) else 1
        print(json.dumps({
            "ok": qres.ok,
            "returncode": qres.returncode,
            "timed_out": qres.timed_out,
            "warning": qres.warning,
            "result": qres.data,
        }, ensure_ascii=False, indent=2))
        return 0 if qres.ok else err_rc

    if args.cmd == "scan":
        paths = resolve_paths(args.data_root, trial=args.trial)
        if not args.preview:
            ensure_dirs(paths)
        graph_dir, graph_id, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or graph_id is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        try:
            validate_graph_dir(graph_dir)
        except (FileNotFoundError, ValueError) as exc:
            print(json.dumps({"ok": False, "status": "invalid_graph", "error": str(exc)}, ensure_ascii=False))
            return 2

        rules, persisted_scan_r, _ = _load_effective_rules(paths, graph_id, args.rules)
        adm_pol = load_admission_policy(paths, graph_id)

        def _is_scan_excl(rel_p: str, stem_p: str) -> bool:
            norm_rel = rel_p.replace("\\", "/").strip("/")
            return (not can_catalog(classify_page(norm_rel, rules))) or (not can_catalog(classify_page(stem_p, rules)))

        page_index = build_page_index(graph_dir, policy=adm_pol, is_excluded_fn=_is_scan_excl)
        if args.preview:
            adm_stats = page_index.admission_stats
            vis_pages = [p for p in page_index.pages if can_catalog(classify_page(p, rules))]
            vis_coll = [p for p in page_index.collisions if can_catalog(classify_page(p, rules))]
            prev_out: dict[str, object] = {
                "ok": True,
                "mode": "scan_preview",
                "read_only": True,
                "graph_id": graph_id,
                "valid_pages": len(vis_pages),
                "collision_count": len(vis_coll),
                "admission_hash": page_index.admission_hash,
                "admission": adm_stats.to_compact_dict(),
            }
            if args.details:
                def _safe_dirs(lst: list[str]) -> list[str]:
                    out_sd: list[str] = []
                    for d in lst:
                        d_norm = d.replace("\\", "/").strip("/")
                        if _is_scan_excl(d_norm, d_norm.rsplit("/", 1)[-1]):
                            continue
                        out_sd.append(d)
                    return out_sd[:50]
                prev_out["suspect_dirs"] = {
                    "backup_like": _safe_dirs(adm_stats.suspect_backup_dirs),
                    "nested_vaults": _safe_dirs(adm_stats.suspect_nested_vaults),
                    "ai_export_or_derived": _safe_dirs(adm_stats.suspect_ai_export_dirs),
                }
            print(json.dumps(prev_out, ensure_ascii=False, indent=2))
            return 0
        conn = open_store(paths.state_db)
        save_page_index_cache(paths.cache_root / f"page_index_{graph_id}.json", graph_id, page_index)
        cur_rules_hash = compute_rules_hash(rules)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (f"rules_hash:{graph_id}", cur_rules_hash))
        if persisted_scan_r is not None:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (f"rules_persisted:{graph_id}", compute_rules_hash(persisted_scan_r)),
            )

        existing = {
            row[0]: {
                "scope_state": row[1],
                "mtime_ns": row[2],
                "size_bytes": row[3],
                "fingerprint": row[4],
                "primary_fingerprint": row[5],
                "status": row[6],
                "last_error": row[7],
            }
            for row in conn.execute(
                "SELECT page, scope_state, mtime_ns, size_bytes, fingerprint, primary_fingerprint, status, last_error FROM catalog_state WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()
        }

        discovered_count = 0
        body_loaded_count = 0
        unchanged_count = 0
        changed_count = 0
        failed_count = 0
        invalidated_pages: set[str] = set()
        restricted_pages: set[str] = set()
        warnings: list[str] = _filter_index_warnings(list(page_index.warnings), rules)

        current_files = page_index.sorted_items()
        current_catalog_names: set[str] = set()
        excluded_names: set[str] = set()
        ambiguous_names: set[str] = set(page_index.collisions.keys())
        restored_from_ambiguous: set[str] = set()
        missing_pages: set[str] = set()
        restored_from_missing_exact: set[str] = set()
        restored_from_missing_primary_exact: set[str] = set()
        mass_missing_triggered = False
        stale_extra_pages: set[str] = set()
        missing_rev_dep_pages: set[str] = set()
        read_failed_pages: set[str] = set()

        # Pass 0: Ambiguous (same-name collision) pages — exclude ALWAYS wins; otherwise pause & isolate!
        for amb_name in sorted(ambiguous_names):
            amb_state = classify_page(amb_name, rules)
            if not can_catalog(amb_state):
                excluded_names.add(amb_name)
                deps = invalidate_for_scope_change(conn, graph_id, amb_name, "exclude", commit=False)
                invalidated_pages.add(amb_name)
                restricted_pages.add(amb_name)
                invalidated_pages.update(deps)
                for d in deps:
                    if d in existing:
                        existing[d]["status"] = "stale"
                        existing[d]["fingerprint"] = None
            else:
                deps = invalidate_for_scope_change(conn, graph_id, amb_name, "catalog_only", commit=False)
                conn.execute(
                    "UPDATE catalog_state SET last_error = 'ambiguous_page' WHERE graph_id = ? AND page = ?",
                    (graph_id, amb_name),
                )
                invalidated_pages.add(amb_name)
                restricted_pages.add(amb_name)
                invalidated_pages.update(deps)
                for d in deps:
                    if d in existing:
                        existing[d]["status"] = "stale"
                        existing[d]["fingerprint"] = None

        # Pass 1: handle exclusions and deletions first
        for name, md in current_files:
            state = classify_page(name, rules)
            if not can_catalog(state):
                excluded_names.add(name)
                if name in existing:
                    deps = invalidate_for_scope_change(conn, graph_id, name, "exclude", commit=False)
                    invalidated_pages.add(name)
                    restricted_pages.add(name)
                    invalidated_pages.update(deps)
                    for d in deps:
                        if d in existing:
                            existing[d]["status"] = "stale"
                            existing[d]["fingerprint"] = None
                continue
            discovered_count += 1
            current_catalog_names.add(name)

        absent_unexcluded = {
            p
            for p in existing
            if p not in current_catalog_names and p not in excluded_names and p not in ambiguous_names
        }
        for old_page in sorted(absent_unexcluded):
            if not can_catalog(classify_page(old_page, rules)):
                # Explicit exclude rule -> permanently isolate & wipe catalog metadata
                deps = invalidate_for_scope_change(conn, graph_id, old_page, "exclude", commit=False)
                invalidated_pages.add(old_page)
                restricted_pages.add(old_page)
                invalidated_pages.update(deps)
                for d in deps:
                    if d in existing:
                        existing[d]["status"] = "stale"
                        existing[d]["fingerprint"] = None
            elif existing[old_page]["scope_state"] == "catalog_only":
                # Transient or deleted catalog_only page has no body/knowledge/corrections -> drop cleanly
                conn.execute("DELETE FROM catalog_state WHERE graph_id = ? AND page = ?", (graph_id, old_page))
                conn.execute("DELETE FROM block_index WHERE graph_id = ? AND page = ?", (graph_id, old_page))
                conn.execute("DELETE FROM unresolved_refs WHERE graph_id = ? AND src_page = ?", (graph_id, old_page))
                conn.execute("DELETE FROM dependencies WHERE graph_id = ? AND src_page = ?", (graph_id, old_page))
            else:
                # Missing on disk (NOT excluded by rules): could be cloud sync, unmount, or rename.
                # Pause non-correction knowledge via stale/read_failed WITHOUT destroying catalog_state
                # or permanently isolating manual_corrections.
                missing_pages.add(old_page)
                deps = collect_reverse_dependents(conn, graph_id, old_page)
                conn.execute(
                    """
                    UPDATE catalog_state
                    SET status = 'read_failed',
                        completeness = 'missing',
                        last_error = 'file_missing'
                    WHERE graph_id = ? AND page = ?
                    """,
                    (graph_id, old_page),
                )
                stale_extra_pages.add(old_page)
                invalidated_pages.add(old_page)
                for d in deps:
                    if d in existing and d not in absent_unexcluded:
                        conn.execute(
                            "UPDATE catalog_state SET status = 'stale', fingerprint = NULL, machine_summary = NULL WHERE graph_id = ? AND page = ?",
                            (graph_id, d),
                        )
                        existing[d]["status"] = "stale"
                        existing[d]["fingerprint"] = None
                        missing_rev_dep_pages.add(d)
                        invalidated_pages.add(d)

        # Persistent mass-missing ratio: counts ALL currently missing non-excluded body pages
        # (both newly missing AND still missing from prior scans), excluding catalog_only and excluded pages!
        total_tracked_body = len(
            {
                p
                for p, info in existing.items()
                if info["scope_state"] in ("core", "progressive", "reference")
                and can_catalog(classify_page(p, rules))
            }
            | {
                p
                for p in current_catalog_names
                if can_read_body(classify_page(p, rules))
            }
        )
        if missing_pages:
            if total_tracked_body >= 5 and (len(missing_pages) / total_tracked_body) >= 0.5:
                mass_missing_triggered = True
                warnings.append(
                    f"mass_missing_detected:{len(missing_pages)}/{total_tracked_body}:possible_sync_or_mount_issue"
                )
            else:
                for mp in sorted(missing_pages):
                    warnings.append(f"page_missing:{mp}")

        # Pass 1b: metadata + permission transitions
        to_read: list[tuple[str, Path, str, int, int]] = []
        file_map = {n: p for n, p in current_files}
        for name, md in current_files:
            state = classify_page(name, rules)
            if not can_catalog(state):
                continue

            prev = existing.get(name)
            if prev is not None and prev["scope_state"] != state:
                if state in ("catalog_only", "reference"):
                    deps = invalidate_for_scope_change(conn, graph_id, name, state, commit=False)
                    invalidated_pages.add(name)
                    restricted_pages.add(name)
                    invalidated_pages.update(deps)
                    for d in deps:
                        if d in existing:
                            existing[d]["status"] = "stale"
                            existing[d]["fingerprint"] = None
                    if state == "catalog_only":
                        changed_count += 1
                        continue
                elif state in ("core", "progressive") and prev["scope_state"] in ("catalog_only", "reference"):
                    conn.execute(
                        "UPDATE manual_corrections SET isolated = 0 WHERE graph_id = ? AND page = ?",
                        (graph_id, name),
                    )
                    if prev.get("last_error") == "ambiguous_page":
                        restored_from_ambiguous.add(name)

            if not can_read_body(state):
                if prev is None:
                    upsert_page_state(conn, graph_id, name, "catalog_only", None, "catalog_only", completeness="restricted", commit=False)
                    changed_count += 1
                else:
                    unchanged_count += 1
                continue

            try:
                st = md.stat()
            except OSError as exc:
                failed_count += 1
                warnings.append(f"stat_error:{type(exc).__name__}")
                deps = mark_read_failed(conn, graph_id, name, state, type(exc).__name__, commit=False)
                read_failed_pages.add(name)
                read_failed_pages.update(deps)
                invalidated_pages.add(name)
                invalidated_pages.update(deps)
                continue

            same_meta = (
                prev is not None
                and prev["scope_state"] == state
                and prev["mtime_ns"] == st.st_mtime_ns
                and prev["size_bytes"] == st.st_size
                and prev["status"] not in ("read_failed", "stale")
            )
            if same_meta and not args.force_recheck:
                unchanged_count += 1
                continue

            to_read.append((name, md, state, st.st_mtime_ns, st.st_size))

        # Pass 2: read changed/new files + persist block_index
        read_texts: dict[str, str] = {}
        blocks_by_id: dict[str, object] = {}
        read_meta: dict[str, tuple[str, int, int]] = {}
        new_block_ids: set[str] = set()
        new_page_names: set[str] = set()

        for name, md, state, mtime_ns, size_bytes in to_read:
            if looks_binary_file(md):
                failed_count += 1
                page_index.admission_stats.binary_or_unreadable += 1
                warnings.append("read_error:binary_disguised_md")
                deps = mark_read_failed(conn, graph_id, name, state, "binary_disguised_md", commit=False)
                read_failed_pages.add(name)
                read_failed_pages.update(deps)
                invalidated_pages.add(name)
                invalidated_pages.update(deps)
                continue
            try:
                raw = md.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                failed_count += 1
                warnings.append(f"read_error:{type(exc).__name__}")
                deps = mark_read_failed(conn, graph_id, name, state, type(exc).__name__, commit=False)
                read_failed_pages.add(name)
                read_failed_pages.update(deps)
                invalidated_pages.add(name)
                invalidated_pages.update(deps)
                continue
            body_loaded_count += 1
            read_texts[name] = raw
            read_meta[name] = (state, mtime_ns, size_bytes)
            new_page_names.add(name)
            p_blocks, p_warn = parse_markdown_outline(name, raw)
            warnings.extend(p_warn)
            replace_page_blocks(conn, graph_id, name, list(p_blocks.keys()), commit=False)
            new_block_ids.update(p_blocks.keys())
            blocks_by_id.update(p_blocks)

        # Pass 2.2: Re-evaluate sources waiting on newly appeared/restored pages or block IDs!
        waiting_sources = find_sources_waiting_for(conn, graph_id, new_page_names, new_block_ids)
        for src in sorted(waiting_sources):
            if src in read_texts or src not in file_map:
                continue
            src_state = classify_page(src, rules)
            if not can_read_body(src_state):
                continue
            try:
                sm = file_map[src].stat()
                sraw = file_map[src].read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            body_loaded_count += 1
            read_texts[src] = sraw
            read_meta[src] = (src_state, sm.st_mtime_ns, sm.st_size)
            p_blocks, p_warn = parse_markdown_outline(src, sraw)
            warnings.extend(p_warn)
            replace_page_blocks(conn, graph_id, src, list(p_blocks.keys()), commit=False)
            blocks_by_id.update(p_blocks)

        # Pass 2.5: On-demand load referenced target pages via block_index
        ctx_texts, ctx_blocks = _load_missing_targets(
            page_index, rules, conn, graph_id, read_texts, blocks_by_id, warnings
        )

        # Pass 3: Expand, fingerprint, store dependencies, unresolved_refs & states
        primary_changed: set[str] = set()
        expanded_only_changed: set[str] = set()
        newly_authorized_pages: set[str] = set()
        for name, raw in sorted(read_texts.items()):
            state, mtime_ns, size_bytes = read_meta[name]
            _, deps, exp_warn = expand_text(raw, ctx_blocks, ctx_texts)  # type: ignore[arg-type]
            warnings.extend(exp_warn)
            completeness = _completeness_from_warnings(exp_warn)
            fp = compute_page_fingerprint(raw, deps, ctx_blocks, ctx_texts)  # type: ignore[arg-type]
            primary_fp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
            replace_dependencies(conn, graph_id, name, deps, commit=False)
            replace_unresolved_refs(conn, graph_id, name, exp_warn, commit=False)
            prev = existing.get(name)
            if (
                prev is not None
                and prev["scope_state"] == "catalog_only"
                and state in ("core", "progressive", "reference")
            ):
                # Newly authorized page: NEVER treat as a modification of existing evidence!
                new_status = "reference" if state == "reference" else ("stale" if name in invalidated_pages else "pending")
                upsert_page_state(conn, graph_id, name, state, fp, new_status, mtime_ns=mtime_ns, size_bytes=size_bytes, completeness=completeness, primary_fingerprint=primary_fp, last_error=None, commit=False)
                changed_count += 1
                newly_authorized_pages.add(name)
                continue
            if prev is not None and prev["fingerprint"] == fp and prev["scope_state"] == state and prev["status"] in ("fresh", "pending", "reference"):
                upsert_page_state(conn, graph_id, name, state, fp, prev["status"], mtime_ns=mtime_ns, size_bytes=size_bytes, completeness=completeness, primary_fingerprint=primary_fp, commit=False)
                unchanged_count += 1
                continue
            if (
                prev is not None
                and prev["scope_state"] == state
                and prev["status"] == "read_failed"
                and prev.get("last_error") == "file_missing"
                and prev.get("primary_fingerprint") is not None
                and prev.get("primary_fingerprint") == primary_fp
            ):
                # Reappeared with verified unchanged primary text after temporary disappearance/sync.
                # Restore page status safely; exact per-item gate below restores `full` items ONLY
                # when composite fp also matches, and `primary_only` items when primary_fp matches.
                restore_status = "reference" if state == "reference" else "pending"
                upsert_page_state(conn, graph_id, name, state, fp, restore_status, mtime_ns=mtime_ns, size_bytes=size_bytes, completeness=completeness, primary_fingerprint=primary_fp, last_error=None, commit=False)
                if prev["fingerprint"] == fp:
                    restored_from_missing_exact.add(name)
                else:
                    restored_from_missing_primary_exact.add(name)
                    expanded_only_changed.add(name)
                unchanged_count += 1
                continue
            new_status = "reference" if state == "reference" else ("stale" if name in invalidated_pages else "pending")
            upsert_page_state(conn, graph_id, name, state, fp, new_status, mtime_ns=mtime_ns, size_bytes=size_bytes, completeness=completeness, primary_fingerprint=primary_fp, commit=False)
            changed_count += 1
            if prev is not None:
                prev_pfp = prev.get("primary_fingerprint")
                if prev_pfp is not None and prev_pfp == primary_fp:
                    # Primary text verified unchanged! Only expanded composite fp changed
                    # or a previously cleared (NULL) fp was just recomputed.
                    if prev["fingerprint"] != fp:
                        expanded_only_changed.add(name)
                else:
                    # Real primary-text edit (or unknown/NULL prior primary_fingerprint -> fail safe).
                    primary_changed.add(name)

        # Pass 4: Also sanitize catalog_state if a page was previously `ambiguous` and is now cleanly resolved
        if restored_from_ambiguous:
            for rname in sorted(restored_from_ambiguous):
                if rname not in restricted_pages and rname not in excluded_names:
                    conn.execute(
                        "UPDATE catalog_state SET last_error = NULL WHERE graph_id = ? AND page = ? AND last_error = 'ambiguous_page'",
                        (graph_id, rname),
                    )
        # Pass 4: Propagate stale ONLY for real `primary_changed` edits (NOT newly authorized
        # pages and NOT expanded-only recomputations — prevents false cascades & ping-pong loops!).
        stale_rev_dep_pages: set[str] = set()
        for name in sorted(primary_changed):
            for dep in collect_reverse_dependents(conn, graph_id, name):
                if dep != name and dep in existing and dep not in read_texts:
                    conn.execute(
                        "UPDATE catalog_state SET status = 'stale', fingerprint = NULL, machine_summary = NULL WHERE graph_id = ? AND page = ?",
                        (graph_id, dep),
                    )
                    invalidated_pages.add(dep)
                    stale_rev_dep_pages.add(dep)

        primary_stale_pages = primary_changed | stale_extra_pages
        expanded_stale_pages = expanded_only_changed | stale_rev_dep_pages | missing_rev_dep_pages
        all_stale_pages = primary_stale_pages | expanded_stale_pages

        if restricted_pages:
            invalidate_knowledge_for_pages(conn, paths.knowledge_dir, graph_id, restricted_pages, restricted=True, commit=False)
        if all_stale_pages - restricted_pages:
            invalidate_knowledge_for_pages(
                conn,
                paths.knowledge_dir,
                graph_id,
                all_stale_pages - restricted_pages,
                restricted=False,
                commit=False,
                primary_changed_pages=primary_stale_pages - restricted_pages,
                expanded_changed_pages=expanded_stale_pages - restricted_pages,
            )
        if read_failed_pages:
            from .knowledge import render_l2_markdown

            rf_ph = ",".join("?" for _ in read_failed_pages)
            rf_topics = {
                r[0]
                for r in conn.execute(
                    f"""
                    SELECT DISTINCT k.topic
                    FROM knowledge_items k
                    JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id
                    WHERE s.graph_id = ? AND s.source_page IN ({rf_ph})
                    """,
                    (graph_id, *sorted(read_failed_pages)),
                ).fetchall()
            }
            for tp in sorted(rf_topics):
                render_l2_markdown(conn, paths.knowledge_dir, graph_id, tp)

        # Verify ONLY tracked image_evidence rows (stat-only by default; SHA-256 on change or --recheck-images)
        img_check = verify_tracked_images_for_graph(
            conn, graph_dir, graph_id, rules, force_recheck=args.recheck_images
        )
        warnings.extend(img_check["warnings"])  # type: ignore[arg-type]

        # Unified safe recovery of `stale` items when BOTH text sources AND image evidence are clean & match!
        # NEVER resurrects `isolated` or `superseded` items, and NEVER promotes `candidate` -> `active`.
        candidate_restore_kids: set[str] = set(img_check["restored_image_knowledge_ids"])  # type: ignore[arg-type]
        missing_restore_pages = restored_from_missing_exact | restored_from_missing_primary_exact
        if missing_restore_pages:
            mr_ph = ",".join("?" for _ in missing_restore_pages)
            for (rkid,) in conn.execute(
                f"""
                SELECT DISTINCT k.knowledge_id
                FROM knowledge_items k
                JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id
                WHERE k.graph_id = ? AND s.source_page IN ({mr_ph}) AND k.status = 'stale'
                """,
                (graph_id, *sorted(missing_restore_pages)),
            ).fetchall():
                candidate_restore_kids.add(rkid)

        topics_to_render_after_img: set[str] = set(img_check["affected_topics"])  # type: ignore[arg-type]
        if candidate_restore_kids:
            from .images import list_item_image_evidence

            for kid in sorted(candidate_restore_kids):
                krow = conn.execute(
                    "SELECT topic, kind, status, evidence_scope, unverified_notes_json FROM knowledge_items WHERE knowledge_id = ? AND graph_id = ?",
                    (kid, graph_id),
                ).fetchone()
                if krow is None or krow[2] != "stale":
                    continue
                topic, kind, _, ev_sc, unv_j = krow
                src_rows = conn.execute(
                    "SELECT source_page, source_fingerprint, role FROM knowledge_sources WHERE knowledge_id = ? AND graph_id = ?",
                    (kid, graph_id),
                ).fetchall()
                all_ok = bool(src_rows)
                is_po = str(ev_sc or "") in ("independent_primary_partial_page", "primary_only")
                for sp, saved_sfp, srole in src_rows:
                    if sp in restricted_pages or sp in ambiguous_names or classify_page(sp, rules) not in ("core", "progressive"):
                        all_ok = False
                        break
                    c_st = conn.execute(
                        "SELECT scope_state, status, fingerprint, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page = ?",
                        (graph_id, sp),
                    ).fetchone()
                    if c_st is None or c_st[0] not in ("core", "progressive") or c_st[1] in ("restricted", "catalog_only", "read_failed"):
                        all_ok = False
                        break
                    if c_st[1] == "stale":
                        if not (is_po and srole in ("primary", "supporting", "condition", "exception", "case") and saved_sfp and c_st[3] and saved_sfp == c_st[3]):
                            all_ok = False
                            break
                    elif saved_sfp:
                        if is_po:
                            if not c_st[3] or saved_sfp != c_st[3]:
                                all_ok = False
                                break
                        elif saved_sfp not in (c_st[2] or "", c_st[3] or ""):
                            all_ok = False
                            break
                if all_ok:
                    for im in list_item_image_evidence(conn, kid):
                        if im["evidence_status"] != "active" or classify_page(str(im["source_page"]), rules) not in ("core", "progressive"):
                            all_ok = False
                            break
                if not all_ok:
                    continue
                is_unapproved_ai = (
                    kind == "ai_inference"
                    and "approval:user_approved" not in (unv_j or "")
                )
                target_status = "candidate" if (kind == "candidate" or is_unapproved_ai) else "active"
                conn.execute("UPDATE knowledge_items SET status = ? WHERE knowledge_id = ? AND status = 'stale'", (target_status, kid))
                topics_to_render_after_img.add(topic)

        if topics_to_render_after_img:
            from .knowledge import render_l2_markdown

            for topic in sorted(topics_to_render_after_img):
                render_l2_markdown(conn, paths.knowledge_dir, graph_id, topic)
        if restored_from_ambiguous:
            from .knowledge import render_l2_markdown

            for rname in sorted(restored_from_ambiguous):
                if rname in restricted_pages:
                    continue
                # Restore ONLY manual corrections paused specifically by an earlier ambiguous collision
                # AND only when ALL attached sources (primary + supplemental) are now clean & allowed!
                cur_rows = conn.execute(
                    """
                    SELECT DISTINCT k.knowledge_id, k.topic
                    FROM knowledge_items k
                    JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id
                    WHERE k.graph_id = ? AND s.source_page = ? AND k.kind = 'manual_correction' AND k.status = 'isolated'
                    """,
                    (graph_id, rname),
                ).fetchall()
                topics_to_render: set[str] = set()
                for kid, topic in cur_rows:
                    src_rows = conn.execute(
                        "SELECT source_page FROM knowledge_sources WHERE knowledge_id = ? AND graph_id = ?",
                        (kid, graph_id),
                    ).fetchall()
                    all_clean = True
                    for (sp,) in src_rows:
                        if sp in restricted_pages or classify_page(sp, rules) not in ("core", "progressive"):
                            all_clean = False
                            break
                        c_st = conn.execute(
                            "SELECT scope_state, status FROM catalog_state WHERE graph_id = ? AND page = ?",
                            (graph_id, sp),
                        ).fetchone()
                        if c_st is None or c_st[0] not in ("core", "progressive") or c_st[1] in ("restricted", "catalog_only"):
                            all_clean = False
                            break
                        if sp in page_index.collisions:
                            all_clean = False
                            break
                    if not all_clean:
                        continue
                    conn.execute("UPDATE knowledge_items SET status = 'active' WHERE knowledge_id = ?", (kid,))
                    topics_to_render.add(topic)
                for topic in topics_to_render:
                    render_l2_markdown(conn, paths.knowledge_dir, graph_id, topic)

        conn.commit()
        pending_count = conn.execute(
            "SELECT COUNT(*) FROM catalog_state WHERE graph_id = ? AND status = 'pending'",
            (graph_id,),
        ).fetchone()[0]
        conn.close()

        status_str = "partial" if (failed_count > 0 or mass_missing_triggered) else "ok"
        print(json.dumps({
            "ok": (failed_count == 0 and not mass_missing_triggered),
            "status": status_str,
            "graph_id": graph_id,
            "discovered_count": discovered_count,
            "body_loaded_count": body_loaded_count,
            "unchanged_count": unchanged_count,
            "changed_count": changed_count,
            "pending_count": pending_count,
            "invalidated_count": len(invalidated_pages),
            "newly_authorized_count": len(newly_authorized_pages),
            "expansion_updated_count": len(expanded_only_changed),
            "expansion_updated_pages": sorted(expanded_only_changed)[:50],
            "failed_count": failed_count,
            "missing_count": len(missing_pages),
            "image_check": {
                "tracked_files": img_check["tracked_files"],
                "hashed_files": img_check["hashed_files"],
                "unchanged_files": img_check["unchanged_files"],
                "mtime_only_files": img_check["mtime_only_files"],
                "changed_files": img_check["changed_files"],
                "missing_files": img_check["missing_files"],
            },
            "admission": page_index.admission_stats.to_compact_dict(),
            "warnings": warnings,
        }, ensure_ascii=False))
        return 0 if (failed_count == 0 and not mass_missing_triggered) else 3

    if args.cmd == "image-hash":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, _, _ = _load_effective_rules(paths, gid, args.rules)
        state = classify_page(args.page, rules)
        if not can_read_body(state):
            print(json.dumps({"ok": False, "status": "denied", "error": "body_access_denied", "scope_state": state}, ensure_ascii=False))
            return 2
        cache_file = paths.cache_root / f"page_index_{gid}.json"
        idx, _ = resolve_with_cache(graph_dir, gid, cache_file, page_name=args.page, policy=load_admission_policy(paths, gid))
        p_path, p_err = idx.resolve(args.page)
        if p_err == "ambiguous":
            print(json.dumps({"ok": False, "status": "ambiguous", "error": "ambiguous_page_name"}, ensure_ascii=False))
            return 2
        if p_err is not None or p_path is None:
            print(json.dumps({"ok": False, "status": "not_found", "error": "page_not_found"}, ensure_ascii=False))
            return 4
        try:
            page_text = p_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(json.dumps({"ok": False, "status": "read_failed", "error": type(exc).__name__}, ensure_ascii=False))
            return 3
        ok_im, info_im = hash_authorized_image(graph_dir, p_path, page_text, args.path)
        if not ok_im:
            print(json.dumps({"ok": False, "status": "rejected", **info_im}, ensure_ascii=False))
            return 2
        print(json.dumps({"ok": True, "page": args.page, **info_im}, ensure_ascii=False))
        return 0

    if args.cmd == "read":
        paths = resolve_paths(args.data_root, trial=args.trial)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        try:
            validate_graph_dir(graph_dir)
        except (FileNotFoundError, ValueError) as exc:
            print(json.dumps({"ok": False, "status": "invalid_graph", "error": str(exc)}, ensure_ascii=False))
            return 2

        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        rel_pol = load_relation_policy(paths, gid)

        # v0.13.0: Direct permission-checked block UUID read (resolves unexpanded `((uuid))` text!).
        if getattr(args, "block_id", None):
            bid_req = str(args.block_id).strip()
            adm_pol_blk = load_admission_policy(paths, gid)
            idx_blk, _ = resolve_with_cache(
                graph_dir, gid, paths.cache_root / f"page_index_{gid}.json",
                force_fresh=args.fresh_index, write_cache=not args.read_only, policy=adm_pol_blk,
            )
            cand_pages: list[str] = []
            if args.page:
                cand_pages = [args.page]
            elif paths.state_db.is_file():
                import sqlite3 as _sq_blk
                _bconn = None
                try:
                    _bconn = _sq_blk.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                    cand_pages = sorted(lookup_block_pages(_bconn, gid, {bid_req}))
                except _sq_blk.Error:
                    cand_pages = []
                finally:
                    if _bconn is not None:
                        _bconn.close()
            found_blk = None
            found_page = ""
            denied_any = False
            for cp in cand_pages:
                cp_state = classify_page(cp, rules)
                if not can_read_body(cp_state):
                    denied_any = True
                    continue
                cp_path, cp_err = idx_blk.resolve(cp)
                if cp_err is not None or cp_path is None:
                    continue
                try:
                    cp_raw = cp_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
                except (OSError, UnicodeDecodeError):
                    continue
                cp_blocks, _bw = parse_markdown_outline(cp, cp_raw)
                if bid_req in cp_blocks:
                    found_blk = cp_blocks[bid_req]
                    found_page = cp
                    break
            if found_blk is None:
                # Never expose an existence oracle for excluded/catalog_only UUIDs when `--page` was omitted.
                if denied_any and args.page:
                    print(json.dumps({"ok": False, "status": "denied", "block_id": bid_req, "error": "body_access_denied"}, ensure_ascii=False))
                    return 2
                print(json.dumps({"ok": False, "status": "not_found", "block_id": bid_req, "error": "block_not_found"}, ensure_ascii=False))
                return 4
            from .runtime_status import record_runtime_call
            record_runtime_call(
                paths, component="core", action="block_read", backend="markdown",
                status="ok", result_chars=len(found_blk.subtree_text()),
                read_only=(session_ro or bool(args.read_only)),
            )
            print(json.dumps({
                "ok": True,
                "status": "ok",
                "block_id": bid_req,
                "page": found_page,
                "depth": found_blk.depth,
                "text": found_blk.subtree_text(),
            }, ensure_ascii=False))
            return 0

        if not args.page:
            print(json.dumps({"ok": False, "status": "missing_arg", "error": "page_or_block_id_required"}, ensure_ascii=False))
            return 2

        state = classify_page(args.page, rules)
        if not can_read_body(state):
            print(json.dumps({"ok": False, "status": "denied", "page": args.page, "scope_state": state, "completeness": "restricted", "error": "body_access_denied"}, ensure_ascii=False))
            return 2

        if not args.read_only and cli_r is None and persisted_r is not None:
            maybe_auto_refresh_relation_index(paths, graph_dir, gid, persisted_r, rel_pol, target_hint=args.page, read_only=False)

        adm_pol_rd = load_admission_policy(paths, gid)
        cache_file = paths.cache_root / f"page_index_{gid}.json"
        page_index, index_source = resolve_with_cache(
            graph_dir, gid, cache_file, page_name=args.page, force_fresh=args.fresh_index, write_cache=not args.read_only, policy=adm_pol_rd
        )
        md_path, md_err = page_index.resolve(args.page)

        # Resolve explicitly authorized `core_prefixes` subdirectory paths (e.g. `structured/2026_12_28`)
        # strictly gated by admission rules + `exclude` precedence (zero impact when core_prefixes is empty).
        if md_err == "not_found" and "/" in args.page.replace("\\", "/") and rules.core_prefixes:
            from .admission import classify_dir_admission, classify_file_admission
            rel_try = args.page.replace("\\", "/").strip("/")
            if not rel_try.lower().endswith(".md"):
                rel_try_md = rel_try + ".md"
            else:
                rel_try_md = rel_try
            parts_t = rel_try_md.split("/")
            if ".." not in parts_t and "." not in parts_t and classify_page(rel_try_md, rules) != "exclude":
                cur_p = graph_dir.resolve()
                ok_t = True
                for i_s, seg in enumerate(parts_t[:-1]):
                    cur_p = cur_p / seg
                    if not cur_p.is_dir():
                        ok_t = False
                        break
                    ok_d, _ = classify_dir_admission(seg, "/".join(parts_t[: i_s + 1]), os.lstat(cur_p), vault_format="logseq", policy=adm_pol_rd)
                    if not ok_d:
                        ok_t = False
                        break
                cand_f = cur_p / parts_t[-1]
                if ok_t and cand_f.is_file():
                    ok_f, _, _ = classify_file_admission(parts_t[-1], rel_try_md, os.lstat(cand_f), policy=adm_pol_rd)
                    if ok_f and (can_read_body(classify_page(rel_try_md, rules)) or can_read_body(classify_page(cand_f.stem, rules))):
                        md_path, md_err = cand_f, None

        # P3.1 hard guard: NEVER bypass an ambiguous same-name collision via Tine (auto OR explicit tine)!
        if md_err == "ambiguous":
            print(json.dumps({
                "ok": False,
                "status": "ambiguous",
                "page": args.page,
                "candidates": [str(p.relative_to(graph_dir.resolve())).replace("\\", "/") for p in page_index.collisions.get(args.page, [])],
                "error": "ambiguous_page_name",
                "hint": "Tine logical-name read cannot safely disambiguate duplicate local filenames; resolve collision first.",
            }, ensure_ascii=False))
            return 2

        reader_used = "markdown"
        tine_meta: dict[str, object] | None = None
        raw: str | None = None

        # Smart hybrid routing (avoids double full reads):
        # - Explicit `tine`: always try Tine first.
        # - `auto`: use fast local Markdown when uniquely resolved; route to Tine only when missing locally.
        tine_adm_ok, tine_adm_reason = is_page_name_admitted(args.page, policy=adm_pol_rd)
        if not tine_adm_ok and md_err == "not_found":
            print(json.dumps({
                "ok": False,
                "status": "denied_by_admission",
                "page": args.page,
                "reason": tine_adm_reason,
                "error": "page_blocked_by_admission_policy",
            }, ensure_ascii=False))
            return 2
        source_status: str | None = None
        should_try_tine = tine_adm_ok and ((args.reader == "tine") or (args.reader == "auto" and md_err == "not_found"))
        if should_try_tine:
            tine_exe_path: Path | None = Path(args.tine_exe) if args.tine_exe else get_tool_path(paths, "tine")
            if tine_exe_path is not None and tine_exe_path.exists():
                t_res = tine_adapter.page_show(tine_exe_path, graph_dir, args.page)
                t_parsed, t_err = tine_adapter.parse_page_show_result(t_res)
                if t_parsed is not None:
                    raw = str(t_parsed["text"])
                    reader_used = "tine_cli"
                    tine_meta = {
                        "schema": t_parsed.get("schema"),
                        "rev": t_parsed.get("rev"),
                        "read_only": t_parsed.get("read_only"),
                    }
                else:
                    reader_used = "markdown_fallback"
                    source_status = "tine_timeout_fallback_local" if t_res.timed_out else f"tine_fallback_local:{t_err}"
            elif args.reader == "tine":
                reader_used = "markdown_fallback"
                source_status = "tine_not_found_fallback_local"

        if raw is None:
            if md_err == "ambiguous":
                print(json.dumps({
                    "ok": False,
                    "status": "ambiguous",
                    "page": args.page,
                    "candidates": [str(p.relative_to(graph_dir.resolve())).replace("\\", "/") for p in page_index.collisions.get(args.page, [])],
                    "error": "ambiguous_page_name",
                }, ensure_ascii=False))
                return 2
            if md_err is not None or md_path is None:
                nf_payload: dict[str, object] = {"ok": False, "status": "not_found", "page": args.page, "error": "page_not_found"}
                if source_status:
                    nf_payload["source_status"] = source_status
                rh_nf = build_read_relation_hints(paths, gid, args.page, rules, policy=rel_pol)
                if rh_nf is not None:
                    nf_payload["relation_hints"] = rh_nf
                    if rh_nf.get("resolution") == "virtual_concept":
                        nf_payload["status"] = "virtual_concept"
                        nf_payload["has_file"] = False
                        nf_payload["resolution"] = "virtual_concept"
                        nf_payload["hint"] = "No standalone file exists, but authorized notes explicitly reference this concept. Run index-query --target <NAME> to inspect referencing blocks."
                    elif rh_nf.get("alias_owners"):
                        nf_payload["resolution"] = rh_nf["resolution"]
                        nf_payload["alias_matches"] = rh_nf["alias_owners"]
                        nf_payload["hint"] = "Target not found by exact filename, but matching alias/group entries exist in relation index."
                print(json.dumps(nf_payload, ensure_ascii=False))
                return 4
            try:
                raw = md_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
            except (OSError, UnicodeDecodeError) as exc:
                print(json.dumps({"ok": False, "status": "read_failed", "page": args.page, "completeness": "read_failed", "error": type(exc).__name__}, ensure_ascii=False))
                return 3

        primary_fp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        attachments = extract_attachments(raw)
        rel_path = page_index.rel_paths.get(args.page)

        if args.outline:
            unexp_uuid_n = len(set(REF_RE.findall(raw)) | set(BLOCK_EMBED_RE.findall(raw)))
            collapsed_n = sum(1 for ln in raw.splitlines() if "collapsed:: true" in ln.lower())
            outline_payload: dict[str, object] = {
                "ok": True,
                "status": "ok",
                "reader_used": reader_used,
                "index_source": index_source,
                "completeness": "outline_only",
                "page": args.page,
                "rel_path": rel_path,
                "scope_state": state,
                "primary_fingerprint": primary_fp,
                "char_count": len(raw),
                "attachments": attachments,
                "outline": extract_outline_summary(raw),
            }
            if unexp_uuid_n:
                outline_payload["unexpanded_block_refs_count"] = unexp_uuid_n
            if collapsed_n:
                outline_payload["collapsed_blocks_count"] = collapsed_n
            if source_status:
                outline_payload["source_status"] = source_status
            if tine_meta is not None:
                outline_payload["tine_meta"] = tine_meta
            rh_out = build_read_relation_hints(paths, gid, args.page, rules, policy=rel_pol)
            if rh_out is not None:
                outline_payload["relation_hints"] = rh_out
            if args.compact:
                if not outline_payload.get("attachments"):
                    outline_payload.pop("attachments", None)
                if outline_payload.get("reader_used") == "markdown":
                    outline_payload.pop("reader_used", None)
                if outline_payload.get("index_source") == "cache":
                    outline_payload.pop("index_source", None)
            print(json.dumps(outline_payload, ensure_ascii=False))
            return 0

        if (args.offset > 0 or args.limit_chars > 0) and not args.no_expand:
            print(json.dumps({
                "ok": False,
                "status": "unsupported_combination",
                "error": "offset_limit_requires_no_expand",
                "hint": "Use --outline first, then --no-expand --offset <N> --limit-chars <M> to read large pages completely without silent truncation.",
            }, ensure_ascii=False))
            return 2

        if args.no_expand:
            body_out = raw
            chunk_info: dict[str, object] | None = None
            if args.limit_chars > 0 or args.offset > 0:
                start = max(0, args.offset)
                if args.compact:
                    from .prep import slice_markdown_boundary_safe_info
                    body_out, next_off, has_more, split_mid = slice_markdown_boundary_safe_info(raw, offset=start, limit_chars=args.limit_chars)
                    chunk_info = {
                        "offset": start,
                        "next_offset": next_off,
                        "limit_chars": args.limit_chars,
                        "total_chars": len(raw),
                        "has_more": has_more,
                    }
                    if split_mid:
                        chunk_info["split_mid_block"] = True
                else:
                    end = start + args.limit_chars if args.limit_chars > 0 else len(raw)
                    body_out = raw[start:end]
                    chunk_info = {
                        "offset": start,
                        "next_offset": end,
                        "limit_chars": args.limit_chars,
                        "total_chars": len(raw),
                        "has_more": end < len(raw),
                    }
            # Attach live image_evidence verification status (zero vision calls) when images exist
            img_status_list: list[dict[str, object]] = []
            if attachments and paths.state_db.exists() and md_path is not None:
                import sqlite3 as _sq_im
                from .prep import _check_page_images
                _im_conn = None
                try:
                    _im_conn = _sq_im.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                    img_status_list = _check_page_images(_im_conn, graph_dir, gid, args.page, md_path, raw, rules)
                except _sq_im.Error:
                    img_status_list = []
                finally:
                    if _im_conn is not None:
                        _im_conn.close()
            out_payload: dict[str, object] = {
                "ok": True,
                "status": "ok",
                "reader_used": reader_used,
                "index_source": index_source,
                "completeness": "primary_only",
                "page": args.page,
                "rel_path": rel_path,
                "scope_state": state,
                "primary_fingerprint": primary_fp,
                "warnings": _filter_index_warnings(list(page_index.warnings), rules),
                "attachments": attachments,
                "expanded": body_out,
            }
            if img_status_list:
                out_payload["image_status"] = img_status_list
            if chunk_info is not None:
                out_payload["chunk"] = chunk_info
            if source_status:
                out_payload["source_status"] = source_status
            if tine_meta is not None:
                out_payload["tine_meta"] = tine_meta
            rh_ne = build_read_relation_hints(paths, gid, args.page, rules, policy=rel_pol)
            if rh_ne is not None:
                out_payload["relation_hints"] = rh_ne
            if args.compact:
                for dk in ("warnings", "attachments"):
                    if not out_payload.get(dk):
                        out_payload.pop(dk, None)
                if out_payload.get("reader_used") == "markdown":
                    out_payload.pop("reader_used", None)
                if out_payload.get("index_source") == "cache":
                    out_payload.pop("index_source", None)
            print(json.dumps(out_payload, ensure_ascii=False))
            return 0

        blocks, p_warn = parse_markdown_outline(args.page, raw)
        page_texts = {args.page: raw}

        if "((" in raw or "{{embed" in raw:
            conn = None
            try:
                if paths.state_db.exists():
                    conn = open_store(paths.state_db)
                    page_texts, blocks = _load_missing_targets(
                        page_index, rules, conn, gid, page_texts, blocks, p_warn
                    )
                if conn is None:
                    g = parse_graph(graph_dir, rules)
                    blocks = g.blocks_by_id
                    page_texts = g.page_texts
                    p_warn = g.warnings
            finally:
                if conn is not None:
                    conn.close()

        expanded, deps, warnings = expand_text(raw, blocks, page_texts)  # type: ignore[arg-type]
        all_warn = warnings + p_warn
        completeness = _completeness_from_warnings(all_warn)
        fp = compute_page_fingerprint(raw, deps, blocks, page_texts)  # type: ignore[arg-type]
        out_payload: dict[str, object] = {
            "ok": True,
            "status": "ok",
            "reader_used": reader_used,
            "index_source": index_source,
            "completeness": completeness,
            "page": args.page,
            "rel_path": rel_path,
            "scope_state": state,
            "fingerprint": fp,
            "warnings": all_warn,
            "attachments": attachments,
            "expanded": expanded,
        }
        if tine_meta is not None:
            out_payload["tine_meta"] = tine_meta
        rh_ex = build_read_relation_hints(paths, gid, args.page, rules, policy=rel_pol)
        if rh_ex is not None:
            out_payload["relation_hints"] = rh_ex
        # Attach live image_evidence verification status (zero vision calls) when images exist
        if attachments and paths.state_db.exists() and md_path is not None:
            import sqlite3 as _sq_im2
            from .prep import _check_page_images
            _im_conn2 = None
            try:
                _im_conn2 = _sq_im2.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                _im_st2 = _check_page_images(_im_conn2, graph_dir, gid, args.page, md_path, raw, rules)
                if _im_st2:
                    out_payload["image_status"] = _im_st2
            except _sq_im2.Error:
                pass
            finally:
                if _im_conn2 is not None:
                    _im_conn2.close()
        if args.compact:
            for dk in ("warnings", "attachments"):
                if not out_payload.get(dk):
                    out_payload.pop(dk, None)
            if out_payload.get("warnings") and not getattr(args, "all_warnings", False):
                w_sum = summarize_warnings(list(out_payload["warnings"]), sample_limit=5)
                if w_sum.get("collapsed"):
                    out_payload["warnings_summary"] = w_sum
                    out_payload["warnings"] = list(w_sum.get("other") or [])
                    if not out_payload["warnings"]:
                        out_payload.pop("warnings", None)
            if source_status:
                out_payload["source_status"] = source_status
            if out_payload.get("reader_used") == "markdown":
                out_payload.pop("reader_used", None)
            if out_payload.get("index_source") == "cache":
                out_payload.pop("index_source", None)
        elif source_status:
            out_payload["source_status"] = source_status
        from .runtime_status import record_runtime_call
        record_runtime_call(
            paths,
            component=("tine" if reader_used == "tine_cli" else "core"),
            action="page_read",
            backend=reader_used,
            status=("fallback" if source_status else "ok"),
            error_kind=(source_status or ""),
            result_chars=len(expanded),
            read_only=(session_ro or bool(args.read_only)),
        )
        print(json.dumps(out_payload, ensure_ascii=False))
        return 0

    if args.cmd == "read-batch":
        paths = resolve_paths(args.data_root, trial=args.trial)
        use_smart = (
            args.mode != "raw"
            or args.expand
            or args.resolve_aliases
            or args.discover_depth > 0
            or args.max_chars > 0
            or args.cursor is not None
            or args.compact
            or args.force_full
            or args.coverage_status
            or bool(args.goal)
        )
        if not use_smart and not args.read_only:
            ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        try:
            validate_graph_dir(graph_dir)
        except (FileNotFoundError, ValueError) as exc:
            print(json.dumps({"ok": False, "status": "invalid_graph", "error": str(exc)}, ensure_ascii=False))
            return 2
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        rel_pol = load_relation_policy(paths, gid)
        if use_smart and not args.read_only and cli_r is None and persisted_r is not None:
            maybe_auto_refresh_relation_index(paths, graph_dir, gid, persisted_r, rel_pol, read_only=False)
        adm_pol_rb = load_admission_policy(paths, gid)
        cache_file = paths.cache_root / f"page_index_{gid}.json"
        page_index, index_source = resolve_with_cache(
            graph_dir, gid, cache_file, page_name=None, force_fresh=args.fresh_index, write_cache=not args.read_only, policy=adm_pol_rb
        )
        # If any requested page is missing from cache, refresh once for the whole batch!
        if index_source == "cache" and any(p not in page_index.pages and p not in page_index.collisions for p in args.pages):
            page_index, index_source = resolve_with_cache(
                graph_dir, gid, cache_file, page_name=None, force_fresh=True, write_cache=not args.read_only, policy=adm_pol_rb
            )
        if use_smart:
            from .prep import prepare_research_batch
            eff_mode = "overview" if (args.outline and args.mode == "raw") else ("deep" if args.mode == "raw" else args.mode)
            prep_out = prepare_research_batch(
                paths,
                graph_dir,
                gid,
                args.pages,
                rules,
                page_index,
                mode=eff_mode,
                query=args.query,
                goal=args.goal,
                force_full=bool(args.force_full),
                coverage_status_only=bool(args.coverage_status),
                expand=bool(args.expand and not args.no_expand),
                resolve_aliases=bool(args.resolve_aliases),
                discover_depth=int(args.discover_depth),
                max_pages=int(args.max_pages),
                max_chars=int(args.max_chars),
                cursor=args.cursor,
                compact=bool(args.compact),
                read_only=bool(args.read_only),
                policy=rel_pol,
            )
            print(json.dumps(prep_out, ensure_ascii=False, separators=(",", ":")))
            return 0
        results: list[dict[str, object]] = []
        for pname in args.pages:
            pstate = classify_page(pname, rules)
            if not can_read_body(pstate):
                results.append({"ok": False, "status": "denied", "page": pname, "scope_state": pstate, "completeness": "restricted"})
                continue
            p_path, p_err = page_index.resolve(pname)
            if p_err == "ambiguous":
                results.append({
                    "ok": False,
                    "status": "ambiguous",
                    "page": pname,
                    "candidates": [str(p.relative_to(graph_dir.resolve())).replace("\\", "/") for p in page_index.collisions.get(pname, [])],
                })
                continue
            if p_err is not None or p_path is None or not p_path.is_file():
                results.append({"ok": False, "status": "not_found", "page": pname})
                continue
            try:
                raw_b = p_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
            except (OSError, UnicodeDecodeError) as exc:
                results.append({"ok": False, "status": "read_failed", "page": pname, "error": type(exc).__name__})
                continue
            pfp = hashlib.sha256(raw_b.encode("utf-8")).hexdigest()[:16]
            att = extract_attachments(raw_b)
            entry: dict[str, object] = {
                "ok": True,
                "status": "ok",
                "page": pname,
                "rel_path": page_index.rel_paths.get(pname),
                "scope_state": pstate,
                "primary_fingerprint": pfp,
                "char_count": len(raw_b),
                "attachments": att,
            }
            if args.outline:
                entry["completeness"] = "outline_only"
                entry["outline"] = extract_outline_summary(raw_b)
            else:
                entry["completeness"] = "primary_only"
                entry["expanded"] = raw_b
            results.append(entry)
        print(json.dumps({
            "ok": True,
            "graph_id": gid,
            "index_source": index_source,
            "count": len(results),
            "results": results,
        }, ensure_ascii=False))
        return 0

    if args.cmd == "tine-doctor":
        res = tine_adapter.doctor(Path(args.tine_exe), Path(args.graph))
        print(json.dumps({
            "ok": res.ok,
            "returncode": res.returncode,
            "timed_out": res.timed_out,
            "warning": res.warning,
            "stdout": res.stdout.strip(),
        }, ensure_ascii=False))
        return 0 if res.ok else 1

    if args.cmd == "discover":
        from .discovery import discover_candidates

        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, _, _ = _load_effective_rules(paths, gid, args.rules)
        conn = open_store(paths.state_db)
        out = discover_candidates(graph_dir, gid, args.core, rules, conn, max_candidates=args.max_candidates)
        conn.close()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "rules-set":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        _, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr == "no_default_graph" or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        try:
            data = json.loads(Path(args.rules).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("rules_root_must_be_object")
            rules = ScopeRules.from_dict(data)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            print(json.dumps({"ok": False, "status": "invalid_rules_file", "error": f"invalid_rules_file:{exc}"}, ensure_ascii=False))
            return 2
        rp = save_persisted_rules(paths.data_root, gid, rules)
        sync_info: dict[str, int] = {"isolated_items": 0, "redacted_topics": 0}
        if paths.state_db.exists():
            conn = open_store(paths.state_db)
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (f"rules_persisted:{gid}", compute_rules_hash(rules)),
                )
                conn.commit()
                sync_info = sync_rules_revocation(conn, paths.knowledge_dir, gid, rules)
            finally:
                conn.close()
        print(json.dumps({
            "ok": True,
            "graph_id": gid,
            "rules_path": str(rp),
            "rules_hash": compute_rules_hash(rules),
            "revocation_sync": sync_info,
            "rescan_recommended": True,
        }, ensure_ascii=False))
        return 0

    if args.cmd == "rules-show":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        _, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr == "no_default_graph" or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        persisted, p_status = load_persisted_rules_checked(paths.data_root, gid)
        if p_status == "rules_unreadable":
            print(json.dumps({
                "ok": False,
                "initialized": env["initialized"],
                "env_state": env["env_state"],
                "graph_id": gid,
                "configured": True,
                "rules_status": "rules_unreadable",
                "error": "rules_unreadable",
                "rules_hash": "",
                "rules": None,
            }, ensure_ascii=False, indent=2))
            return 2
        missing_unexpected = False
        if p_status == "missing" and paths.state_db.exists() and env["env_state"] != "db_corrupt":
            import sqlite3 as _sq3
            try:
                _rc = _sq3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                try:
                    missing_unexpected = has_unexpected_missing_rules(_rc, gid)
                finally:
                    _rc.close()
            except _sq3.Error:
                missing_unexpected = False
        print(json.dumps({
            "ok": not missing_unexpected,
            "initialized": env["initialized"],
            "env_state": env["env_state"],
            "graph_id": gid,
            "configured": persisted is not None,
            "rules_status": "rules_missing_unexpectedly" if missing_unexpected else p_status,
            "rules_hash": compute_rules_hash(persisted),
            "rules": rules_to_dict(persisted) if persisted is not None else None,
        }, ensure_ascii=False, indent=2))
        return 2 if missing_unexpected else 0

    if args.cmd == "task-save":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        _, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr == "no_default_graph" or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        completed_fps: dict[str, str] = {}
        if args.completed and paths.state_db.exists():
            import sqlite3 as _sq_fp
            try:
                ro_fp = _sq_fp.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
            except _sq_fp.Error:
                print(json.dumps({"ok": False, "status": "state_db_unreadable", "error": "state_db_unreadable"}, ensure_ascii=False))
                return 2
            try:
                for p in args.completed:
                    row = ro_fp.execute(
                        "SELECT fingerprint, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page = ?",
                        (gid, p),
                    ).fetchone()
                    if row and (row[0] or row[1]):
                        completed_fps[p] = str(row[0] or row[1])
            finally:
                ro_fp.close()
        study_stage_parsed: dict[str, str] | None = None
        if args.study_stage_json:
            _VALID_SS = {"discovered", "skimmed", "partial", "deep_read", "distilled", "verified", "stale", "paused", "unknown_history"}
            try:
                loaded_ss = json.loads(args.study_stage_json)
                if not isinstance(loaded_ss, dict):
                    raise ValueError("study_stage_json_must_be_object")
                study_stage_parsed = {}
                for k_ss, v_ss in loaded_ss.items():
                    vs_clean = str(v_ss).strip().lower()
                    if vs_clean not in _VALID_SS:
                        raise ValueError(f"invalid_study_stage:{vs_clean}")
                    study_stage_parsed[str(k_ss)] = vs_clean
            except (json.JSONDecodeError, ValueError) as exc:
                print(json.dumps({"ok": False, "error": f"invalid_study_stage_json:{exc}"}, ensure_ascii=False))
                return 2
        ok, info = save_checkpoint(
            paths,
            args.task_id,
            graph_id=gid,
            goal=args.goal,
            topic=args.topic,
            status=args.status,
            agent=_resolve_agent(args),
            completed_pages=args.completed,
            pending_pages=args.pending,
            knowledge_ids=args.knowledge_ids,
            open_questions=args.open_questions,
            constraints=args.constraints,
            next_step=args.next_step,
            expected_rev=args.expected_rev,
            completed_fingerprints=completed_fps,
            study_stage=study_stage_parsed,
            frontier_remaining=args.frontier_remaining,
            pause_reason=args.pause_reason,
        )
        # Apply live privacy & visibility filtering to immediate task-save output (prevents echoing restricted names!)
        if ok:
            from .checkpoints import _apply_checkpoint_visibility
            ro_ts = None
            if paths.state_db.exists():
                import sqlite3 as _sq_ts
                try:
                    ro_ts = _sq_ts.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                except _sq_ts.Error:
                    print(json.dumps({"ok": False, "status": "state_db_unreadable", "error": "state_db_unreadable"}, ensure_ascii=False))
                    return 2
            try:
                info = _apply_checkpoint_visibility(info, paths, conn=ro_ts)
            finally:
                if ro_ts is not None:
                    ro_ts.close()
        print(json.dumps({"ok": ok, "checkpoint": info}, ensure_ascii=False, indent=2))
        return 0 if ok else 2

    if args.cmd == "task-list":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        gid: str | None = None
        if args.graph:
            _, gid, _ = resolve_graph_arg(paths, args.graph)
        ro_tl = None
        if paths.state_db.exists() and env["env_state"] != "db_corrupt":
            import sqlite3 as _sq_tl
            try:
                ro_tl = _sq_tl.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
            except _sq_tl.Error:
                ro_tl = None
        try:
            tasks_list = list_checkpoints(paths, graph_id=gid, conn=ro_tl)
        finally:
            if ro_tl is not None:
                ro_tl.close()
        out_tl: dict[str, object] = {
            "ok": True,
            "initialized": env["initialized"],
            "env_state": env["env_state"],
            "tasks": tasks_list,
        }
        if env.get("hint"):
            out_tl["hint"] = env["hint"]
        print(json.dumps(out_tl, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "task-show":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({
                "ok": False,
                "status": "db_corrupt",
                "initialized": True,
                "env_state": "db_corrupt",
                "error": "state_db_corrupt",
                "hint": env["hint"],
            }, ensure_ascii=False))
            return 2
        conn = open_store(paths.state_db) if paths.state_db.exists() else None
        try:
            data = show_checkpoint(paths, args.task_id, conn=conn)
        finally:
            if conn is not None:
                conn.close()
        if data is None:
            payload_nf: dict[str, object] = {
                "ok": False,
                "status": "not_found",
                "initialized": env["initialized"],
                "env_state": env["env_state"],
                "error": f"task_not_found:{args.task_id}",
            }
            if env.get("hint"):
                payload_nf["hint"] = env["hint"]
            print(json.dumps(payload_nf, ensure_ascii=False))
            return 4
        print(json.dumps({"ok": True, "checkpoint": data}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "backup-export":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        try:
            res = export_backup(
                paths,
                Path(args.out),
                include_query_aliases=args.include_query_aliases,
                include_user_tools=args.include_user_tools,
            )
        except ValueError as exc:
            print(json.dumps({"ok": False, "status": "refused", "error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "backup-verify":
        ok, info = verify_backup(Path(args.archive))
        print(json.dumps({"ok": ok, **info}, ensure_ascii=False, indent=2))
        return 0 if ok else 2

    if args.cmd == "backup-restore":
        ok, info = restore_backup(Path(args.archive), Path(args.target_data_root), force=args.force)
        print(json.dumps({"ok": ok, **info}, ensure_ascii=False, indent=2))
        return 0 if ok else 2

    if args.cmd == "ingest":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        use_dlg = bool(args.dialogue_source)
        src_page_arg = (args.source_page or "").strip()
        if use_dlg and src_page_arg:
            print(json.dumps({"ok": False, "result": "choose_either_source_page_or_dialogue_source"}, ensure_ascii=False))
            return 2
        if not use_dlg and not src_page_arg:
            print(json.dumps({"ok": False, "result": "source_page_or_dialogue_source_required"}, ensure_ascii=False))
            return 2
        eff_src_page = DIALOGUE_SOURCE_PAGE if use_dlg else src_page_arg
        eff_src_blk = "" if use_dlg else args.source_block_id
        eff_src_fp = args.source_fp
        eff_ev_scope = "full"
        eff_unv_notes = args.unverified_notes
        if use_dlg:
            if args.image_evidence_json is not None or args.image_evidence_file is not None:
                print(json.dumps({"ok": False, "result": "dialogue_source_forbids_image_evidence"}, ensure_ascii=False))
                return 2
            if args.source_block_id:
                print(json.dumps({"ok": False, "result": "dialogue_source_forbids_block_id"}, ensure_ascii=False))
                return 2
            if args.dialogue_basis == "ai_inference" and args.kind not in ("candidate", "ai_inference"):
                print(json.dumps({"ok": False, "result": "dialogue_ai_inference_must_be_candidate_or_ai_inference"}, ensure_ascii=False))
                return 2
            secret_hits = _scan_text_for_secrets(f"{args.title}\n{args.content}\n{args.dialogue_context}")
            if secret_hits:
                print(json.dumps({"ok": False, "result": "dialogue_contains_secret_like_content"}, ensure_ascii=False))
                return 2
            eff_src_fp = "dlg:" + hashlib.sha256(f"{args.title}\n{args.content}".encode("utf-8")).hexdigest()[:16]
            eff_ev_scope = f"dialogue_{args.dialogue_basis}"
            if args.dialogue_context.strip():
                eff_unv_notes = list(args.unverified_notes or []) + [f"dialogue_context:{args.dialogue_context.strip()}"]
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else None
        ok_ev_parse, raw_ev, ev_parse_err = _parse_evidence_args(args.evidence_json, args.evidence_file)
        if not ok_ev_parse:
            print(json.dumps({"ok": False, "result": ev_parse_err}, ensure_ascii=False))
            return 2
        ev_to_pass: list[EvidenceSource] | None = None
        if raw_ev is not None:
            ok_ev_norm, norm_ev, ev_norm_err = normalize_evidence_list(
                gid, eff_src_page, eff_src_blk, eff_src_fp, raw_ev
            )
            if not ok_ev_norm:
                print(json.dumps({"ok": False, "result": ev_norm_err}, ensure_ascii=False))
                return 2
            ev_to_pass = norm_ev
        if eff_r is not None and not use_dlg and not can_read_body(classify_page(eff_src_page, eff_r)):
            print(json.dumps({"ok": False, "result": f"source_revoked_by_rules:{classify_page(eff_src_page, eff_r)}"}, ensure_ascii=False))
            return 2
        if eff_r is not None and use_dlg and classify_page(eff_src_page, eff_r) == "exclude":
            print(json.dumps({"ok": False, "result": "source_revoked_by_rules:exclude"}, ensure_ascii=False))
            return 2
        if eff_r is not None and ev_to_pass is not None:
            for ev in ev_to_pass:
                if not can_read_body(classify_page(ev.page, eff_r)):
                    print(json.dumps({"ok": False, "result": f"evidence_revoked_by_rules:{ev.page}:{classify_page(ev.page, eff_r)}"}, ensure_ascii=False))
                    return 2
        cache_file = paths.cache_root / f"page_index_{gid}.json"
        if use_dlg:
            ok_img_ev, img_ev_to_pass, img_ev_err = True, None, "ok"
        else:
            ok_img_ev, img_ev_to_pass, img_ev_err = _parse_and_validate_image_evidence(
                graph_dir, gid, cache_file, eff_src_page, eff_r,
                args.image_evidence_json, args.image_evidence_file,
                admission_policy=load_admission_policy(paths, gid),
            )
        if not ok_img_ev:
            print(json.dumps({"ok": False, "result": img_ev_err}, ensure_ascii=False))
            return 2
        conn = open_store(paths.state_db)
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        if img_ev_to_pass is None and (args.revise_id or "").strip() and eff_r is not None:
            for (isp,) in conn.execute(
                "SELECT source_page FROM image_evidence WHERE knowledge_id = ? AND graph_id = ?",
                ((args.revise_id or "").strip(), gid),
            ).fetchall():
                if not can_read_body(classify_page(isp, eff_r)):
                    conn.close()
                    print(json.dumps({"ok": False, "result": f"image_source_page_revoked_by_rules:{isp}:{classify_page(isp, eff_r)}"}, ensure_ascii=False))
                    return 2
        if not use_dlg:
            fresh_ok, fresh_reason = _verify_live_source_freshness(
                graph_dir, gid, cache_file, eff_src_page, conn, primary_only=args.primary_only, block_id=eff_src_blk,
                admission_policy=load_admission_policy(paths, gid),
                effective_rules=eff_r,
            )
            if not fresh_ok:
                conn.close()
                print(json.dumps({"ok": False, "result": fresh_reason}, ensure_ascii=False))
                return 2
        live_check_evs: list[tuple[str, str]] = []
        if ev_to_pass is not None:
            live_check_evs = [(ev.page, ev.block_id) for ev in ev_to_pass if not is_dialogue_source(ev.page)]
        elif (args.revise_id or "").strip():
            # When preserving existing supplemental evidence on revision, still verify live disk freshness
            r_row = conn.execute(
                "SELECT graph_id, status FROM knowledge_items WHERE knowledge_id = ?",
                ((args.revise_id or "").strip(),),
            ).fetchone()
            if r_row is not None and r_row[0] == gid and r_row[1] != "isolated":
                old_supp_rows = conn.execute(
                    """
                    SELECT source_page, source_block_id FROM knowledge_sources
                    WHERE knowledge_id = ? AND graph_id = ? AND role IN ('supporting','condition','exception','case')
                    """,
                    ((args.revise_id or "").strip(), gid),
                ).fetchall()
                for sp, sblk in old_supp_rows:
                    if is_dialogue_source(sp):
                        continue
                    if eff_r is not None and not can_read_body(classify_page(sp, eff_r)):
                        conn.close()
                        print(json.dumps({"ok": False, "result": f"evidence_revoked_by_rules:{sp}:{classify_page(sp, eff_r)}"}, ensure_ascii=False))
                        return 2
                    live_check_evs.append((sp, sblk))
        for ev_page, ev_blk in live_check_evs:
            ev_fresh_ok, ev_fresh_reason = _verify_live_source_freshness(
                graph_dir, gid, cache_file, ev_page, conn, primary_only=args.primary_only, block_id=ev_blk,
                admission_policy=load_admission_policy(paths, gid),
                effective_rules=eff_r,
            )
            if not ev_fresh_ok:
                conn.close()
                print(json.dumps({"ok": False, "result": f"evidence_invalid:{ev_page}:{ev_fresh_reason}"}, ensure_ascii=False))
                return 2
        prev_active_cues = snapshot_active_cue_count(conn, gid, args.revise_id)
        ok, res = ingest_l2_item(
            conn,
            paths.knowledge_dir,
            KnowledgeItem(
                topic=args.topic,
                title=args.title,
                content=args.content,
                kind=args.kind,  # type: ignore[arg-type]
                source_graph_id=gid,
                source_page=eff_src_page,
                source_block_id=eff_src_blk,
                source_fingerprint=eff_src_fp,
                conditions=args.conditions,
                exceptions=args.exceptions,
                knowledge_id=args.revise_id,
                supersedes_id=args.supersedes_id,
                evidence_scope=eff_ev_scope,
                unverified_notes=eff_unv_notes,
                evidence=ev_to_pass,
                expected_rev=args.expected_rev,
            ),
            user_approved=args.user_approved,
            primary_only=args.primary_only,
            agent=_resolve_agent(args),
            effective_rules=eff_r,
            independent_primary_evidence=args.independent_primary_evidence,
            image_evidence=img_ev_to_pass,
            graph_dir=graph_dir,
        )
        cue_info: dict[str, object] | None = None
        cue_partial_fail = False
        if ok and (args.alias_cues is not None or args.phenomenon_cues is not None or args.confusable_cues is not None):
            ok_c, cue_res = set_knowledge_cues(
                conn, gid, str(res),
                aliases=args.alias_cues,
                phenomenon_cues=args.phenomenon_cues,
                confusables=args.confusable_cues,
                agent=_resolve_agent(args),
                knowledge_dir=paths.knowledge_dir,
                effective_rules=eff_r if eff_r is not None else ScopeRules(),
            )
            cue_info = {"ok": ok_c, **cue_res}
            cue_partial_fail = not ok_c
        stale_info = summarize_stale_cues(conn, gid, str(res), prev_active_cues) if (ok and args.revise_id and cue_info is None) else None
        conn.close()
        out_ing: dict[str, object] = {"ok": ok and not cue_partial_fail, "result": res}
        if not ok:
            err_s = str(res)
            if "restricted_dep" in err_s or "scope_not_distillable" in err_s or err_s.startswith("dep_revoked_by_rules:"):
                role_d = "embedded" if err_s.startswith("embedded_") else ("referenced" if err_s.startswith("referenced_") else "content_dep")
                out_ing["dep_diag"] = {
                    "kind": "restricted_dep",
                    "role": role_d,
                    "action": "stop_retry_authorize_or_keep_read_only",
                }
            elif "invalid_dep" in err_s or "status_invalid" in err_s:
                out_ing["dep_diag"] = {
                    "kind": "invalid_dep",
                    "action": "rescan_source_before_retry",
                }
            elif "missing_or_excluded" in err_s:
                out_ing["dep_diag"] = {
                    "kind": "missing_or_excluded_dep",
                    "action": "stop_retry_check_source_and_rules",
                }
            elif err_s.startswith("source_incomplete:") or err_s == "source_has_unresolved_refs":
                out_ing["dep_diag"] = {
                    "kind": "incomplete_expansion",
                    "action": "read_no_expand_or_check_unresolved_refs",
                }
        if cue_info is not None:
            out_ing["cues"] = cue_info
        if stale_info is not None:
            out_ing["stale_cues"] = stale_info
        if cue_partial_fail:
            out_ing["partial"] = True
            out_ing["fact_saved"] = True
            out_ing["knowledge_id"] = str(res)
            out_ing["next_action"] = "fact_already_saved_do_not_resubmit_use_cue_set"
        print(json.dumps(out_ing, ensure_ascii=False))
        if cue_partial_fail:
            return 3
        return 0 if ok else 2

    if args.cmd == "correct":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        use_dlg = bool(args.dialogue_source)
        src_page_arg = (args.source_page or "").strip()
        if use_dlg and src_page_arg:
            print(json.dumps({"ok": False, "result": "choose_either_source_page_or_dialogue_source"}, ensure_ascii=False))
            return 2
        if not use_dlg and not src_page_arg:
            print(json.dumps({"ok": False, "result": "source_page_or_dialogue_source_required"}, ensure_ascii=False))
            return 2
        eff_src_page = DIALOGUE_SOURCE_PAGE if use_dlg else src_page_arg
        eff_src_fp = ""
        if use_dlg:
            if args.image_evidence_json is not None or args.image_evidence_file is not None:
                print(json.dumps({"ok": False, "result": "dialogue_source_forbids_image_evidence"}, ensure_ascii=False))
                return 2
            if _scan_text_for_secrets(f"{args.title}\n{args.content}"):
                print(json.dumps({"ok": False, "result": "dialogue_contains_secret_like_content"}, ensure_ascii=False))
                return 2
            eff_src_fp = "dlg:" + hashlib.sha256(f"{args.title}\n{args.content}".encode("utf-8")).hexdigest()[:16]
        ok_ev_parse, raw_ev, ev_parse_err = _parse_evidence_args(args.evidence_json, args.evidence_file)
        if not ok_ev_parse:
            print(json.dumps({"ok": False, "result": ev_parse_err}, ensure_ascii=False))
            return 2
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else None
        cache_file = paths.cache_root / f"page_index_{gid}.json"
        if use_dlg:
            ok_img_ev, img_ev_to_pass, img_ev_err = True, None, "ok"
        else:
            ok_img_ev, img_ev_to_pass, img_ev_err = _parse_and_validate_image_evidence(
                graph_dir, gid, cache_file, eff_src_page, eff_r,
                args.image_evidence_json, args.image_evidence_file,
                admission_policy=load_admission_policy(paths, gid),
            )
        if not ok_img_ev:
            print(json.dumps({"ok": False, "result": img_ev_err}, ensure_ascii=False))
            return 2
        conn = open_store(paths.state_db)
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        prev_active_cues_c = snapshot_active_cue_count(conn, gid, args.revise_id)
        try:
            kid = record_manual_correction(
                conn,
                paths.knowledge_dir,
                gid,
                args.topic,
                args.title,
                args.content,
                eff_src_page,
                source_fingerprint=eff_src_fp,
                supersedes_id=args.supersedes_id,
                revise_id=args.revise_id,
                expected_rev=args.expected_rev,
                conditional=args.conditional,
                conditions=args.conditions,
                exceptions=args.exceptions,
                agent=_resolve_agent(args),
                effective_rules=eff_r,
                evidence=raw_ev,
                image_evidence=img_ev_to_pass,
            )
        except ValueError as exc:
            conn.close()
            print(json.dumps({"ok": False, "result": str(exc)}, ensure_ascii=False))
            return 2
        cue_info_c: dict[str, object] | None = None
        cue_partial_fail_c = False
        if args.alias_cues is not None or args.phenomenon_cues is not None or args.confusable_cues is not None:
            ok_c, cue_res = set_knowledge_cues(
                conn, gid, str(kid),
                aliases=args.alias_cues,
                phenomenon_cues=args.phenomenon_cues,
                confusables=args.confusable_cues,
                agent=_resolve_agent(args),
                knowledge_dir=paths.knowledge_dir,
                effective_rules=eff_r if eff_r is not None else ScopeRules(),
            )
            cue_info_c = {"ok": ok_c, **cue_res}
            cue_partial_fail_c = not ok_c
        stale_info_c = summarize_stale_cues(conn, gid, str(kid), prev_active_cues_c) if (args.revise_id and cue_info_c is None) else None
        conn.close()
        out_corr: dict[str, object] = {"ok": not cue_partial_fail_c, "knowledge_id": kid}
        if cue_info_c is not None:
            out_corr["cues"] = cue_info_c
        if stale_info_c is not None:
            out_corr["stale_cues"] = stale_info_c
        if cue_partial_fail_c:
            out_corr["partial"] = True
            out_corr["fact_saved"] = True
            out_corr["next_action"] = "fact_already_saved_do_not_resubmit_use_cue_set"
        print(json.dumps(out_corr, ensure_ascii=False))
        return 3 if cue_partial_fail_c else 0

    if args.cmd == "retract":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": False, "status": "not_initialized", "error": "state_db_missing"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else None
        conn = open_store(paths.state_db)
        ok_ret, ret_info = retract_knowledge_item(
            conn,
            paths.knowledge_dir,
            gid,
            args.id,
            args.expected_rev,
            reason=args.reason,
            agent=_resolve_agent(args),
            effective_rules=eff_r,
        )
        conn.close()
        print(json.dumps({"ok": ok_ret, **ret_info}, ensure_ascii=False))
        return 0 if ok_ret else 2

    if args.cmd == "index-rebuild":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": False, "status": "not_initialized", "error": "state_db_missing"}, ensure_ascii=False))
            return 2
        target_gid: str | None = None
        if args.graph:
            _, gid, gerr = resolve_graph_arg(paths, args.graph)
            if gerr or gid is None:
                return _print_graph_error(gerr or "invalid_graph", paths)
            target_gid = gid
        conn = open_store(paths.state_db)
        try:
            res = rebuild_fts_index(conn, graph_id=target_gid, commit=True)
        finally:
            conn.close()
        print(json.dumps({"ok": True, "graph_id": target_gid, **res}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "index-auth":
        paths = resolve_paths(args.data_root, trial=args.trial)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        pol = load_relation_policy(paths, gid)
        mutating = any([
            args.mode is not None,
            args.allow_non_excluded_index,
            args.expose_metadata,
            args.hide_metadata,
            args.revoke,
            args.purge,
            args.rebuild,
            args.vault_format is not None,
            args.cooldown_seconds is not None,
        ])
        if args.show or not mutating:
            rules_ro, r_st = load_persisted_rules_checked(paths.data_root, gid)
            if r_st == "rules_unreadable":
                st_ro = {
                    "ok": False,
                    "exists": relation_db_path(paths, gid).is_file(),
                    "status": "rules_unreadable",
                    "index_mode": "unknown",
                    "total_indexed_pages": 0,
                }
                print(json.dumps({"ok": False, "graph_id": gid, "policy": pol.to_dict(), "index_status": st_ro}, ensure_ascii=False, indent=2))
                return 2
            st_ro = get_relation_index_status(paths, gid, rules=rules_ro, policy=pol)
            print(json.dumps({"ok": True, "graph_id": gid, "policy": pol.to_dict(), "index_status": st_ro}, ensure_ascii=False, indent=2))
            return 0
        if args.revoke or args.mode == "catalog":
            pol.index_mode = "catalog"
            pol.allow_non_excluded_index = False
            pol.expose_indexed_metadata = False
        else:
            if args.mode is not None:
                pol.index_mode = args.mode
            if args.allow_non_excluded_index:
                pol.allow_non_excluded_index = True
            if args.expose_metadata:
                pol.expose_indexed_metadata = True
            if args.hide_metadata:
                pol.expose_indexed_metadata = False
            if args.vault_format is not None:
                pol.vault_format = args.vault_format
            if args.cooldown_seconds is not None:
                pol.auto_refresh_cooldown_s = max(0.0, float(args.cooldown_seconds))
        save_relation_policy(paths, gid, pol)
        out_auth: dict[str, object] = {"ok": True, "graph_id": gid, "policy": pol.to_dict()}
        if args.purge:
            out_auth["purge"] = purge_relation_index(paths, gid)
        elif args.revoke or args.mode == "catalog" or args.rebuild or args.hide_metadata:
            rules_eff, _, _ = _load_effective_rules(paths, gid, None)
            if args.rebuild or relation_db_path(paths, gid).is_file():
                out_auth["rebuild"] = build_or_update_relation_index(
                    paths, graph_dir, gid, rules_eff,
                    index_mode=pol.index_mode,
                    vault_format=pol.vault_format,
                    policy=pol,
                )
                if args.revoke or args.mode == "catalog":
                    vconn = open_relation_db(relation_db_path(paths, gid), readonly=False)
                    if vconn is not None:
                        try:
                            vconn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                            vconn.execute("VACUUM")
                        except Exception:
                            pass
                        finally:
                            vconn.close()
        print(json.dumps(out_auth, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "index-build":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, _, _ = _load_effective_rules(paths, gid, None)
        pol = load_relation_policy(paths, gid)
        eff_mode = args.mode or pol.index_mode or "catalog"
        if eff_mode not in INDEX_MODES:
            eff_mode = "catalog"
        if args.set_mode and args.mode:
            pol.index_mode = args.mode
            pol.vault_format = args.vault_format
            save_relation_policy(paths, gid, pol)
        res = build_or_update_relation_index(
            paths, graph_dir, gid, rules,
            index_mode=eff_mode,
            vault_format=args.vault_format,
            force_recheck=args.force_recheck,
            full_rebuild=args.full_rebuild,
            policy=pol,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 2

    if args.cmd == "index-status":
        paths = resolve_paths(args.data_root, trial=args.trial)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, _, _ = _load_effective_rules(paths, gid, None)
        pol = load_relation_policy(paths, gid)
        st = get_relation_index_status(paths, gid, rules=rules, policy=pol)
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "index-query":
        paths = resolve_paths(args.data_root, trial=args.trial)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        pol = load_relation_policy(paths, gid)
        pref_pages = pol.preferred_pages
        if not args.read_only and cli_r is None and persisted_r is not None:
            refresh_info = maybe_auto_refresh_relation_index(
                paths, graph_dir, gid, persisted_r, pol,
                target_hint=args.target or args.page,
                read_only=False,
            )
        else:
            refresh_info = {
                "auto_refreshed": False,
                "reason": "read_only_mode" if args.read_only else "cli_rules_narrowing",
            }

        if args.context:
            if not args.page:
                print(json.dumps({"ok": False, "error": "page_required_for_context"}, ensure_ascii=False))
                return 2
            res = query_block_context(
                paths, graph_dir, gid, args.page, rules,
                line_no=args.line, block_id=args.block_id,
                include_neighbors=args.include_neighbors,
            )
        elif args.tag:
            res = query_tag(paths, gid, args.tag, rules, include_children=args.include_children, limit=args.limit, policy=pol)
        elif args.mentions:
            res = query_unlinked_mentions(paths, graph_dir, gid, args.mentions, rules, limit=args.limit)
        elif args.insights:
            res = query_insights(paths, gid, rules, limit=args.limit, policy=pol)
        elif args.target:
            sconn = None
            if paths.state_db.is_file():
                try:
                    import sqlite3 as _sq
                    sconn = _sq.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                except Exception:
                    sconn = None
            try:
                res = query_target_overview(
                    paths, gid, args.target, rules,
                    state_conn=sconn,
                    preferred_pages=pref_pages,
                    max_chars=args.max_chars,
                    include_backlinks=args.include_backlinks,
                    policy=pol,
                    backlink_offset=int(getattr(args, "offset", 0)),
                    backlink_limit=int(args.limit),
                )
            finally:
                if sconn is not None:
                    sconn.close()
        else:
            print(json.dumps({"ok": False, "error": "specify_one_of_target_tag_mentions_insights_context"}, ensure_ascii=False))
            return 2
        if args.compact:
            for k_drop in ("llm_called", "semantic_model_loaded", "auto_refresh", "permission_boundary"):
                res.pop(k_drop, None)
            fr = res.get("freshness")
            if not (isinstance(fr, dict) and (fr.get("is_stale") or fr.get("needs_refresh") or fr.get("stale"))):
                res.pop("freshness", None)
            if isinstance(res.get("matches"), list):
                res["matches"] = [
                    {mk: mv for mk, mv in m.items() if mv not in ("", False, None, 0) or mk in ("page_key", "body_allowed", "match_basis")}
                    for m in res["matches"]
                    if isinstance(m, dict)
                ]
            if isinstance(res.get("alias_group_peers"), list):
                res["alias_group_peers"] = [
                    {pk: pv for pk, pv in p.items() if pv not in ("", False, None, 0) or pk in ("page_key", "body_allowed", "match_basis")}
                    for p in res["alias_group_peers"]
                    if isinstance(p, dict)
                ]
            if not res.get("backlinks"):
                res.pop("backlinks", None)
                res.pop("backlinks_truncated", None)
            if not res.get("aliases"):
                res.pop("aliases", None)
            if not res.get("next_actions"):
                res.pop("next_actions", None)
        else:
            res["auto_refresh"] = refresh_info
        from .runtime_status import record_runtime_call
        _iq_act = "context" if args.context else ("tag" if args.tag else ("mentions" if args.mentions else ("insights" if args.insights else "target")))
        record_runtime_call(
            paths, component="core", action=f"index_{_iq_act}", backend="relation_index",
            status=("ok" if res.get("ok") else "error"),
            elapsed_ms=res.get("elapsed_ms"),
            read_only=(session_ro or bool(args.read_only)),
        )
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
        return 0 if res.get("ok") else 2

    if args.cmd == "study-frontier":
        from .study_frontier import build_study_frontier

        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        ro_sf = None
        if paths.state_db.exists():
            import sqlite3 as _sq_sf
            try:
                ro_sf = _sq_sf.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
            except _sq_sf.Error:
                print(json.dumps({"ok": False, "status": "state_db_unreadable", "error": "state_db_unreadable"}, ensure_ascii=False))
                return 2
        try:
            try:
                rules, persisted_r, _cli_r = _load_effective_rules(paths, gid, args.rules)
            except RulesUnavailableError as exc:
                print(json.dumps({"ok": False, "status": str(exc), "error": str(exc)}, ensure_ascii=False))
                return 2
            if persisted_r is None and ro_sf is not None and has_unexpected_missing_rules(ro_sf, gid):
                return _print_rules_missing_error(gid)
            adm_pol_sf = load_admission_policy(paths, gid)
            page_idx_sf = None
            if graph_dir.is_dir():
                cache_file_sf = paths.cache_root / f"page_index_{gid}.json"
                try:
                    page_idx_sf, _ = resolve_with_cache(
                        graph_dir, gid, cache_file_sf, page_name=None, write_cache=False, policy=adm_pol_sf,
                    )
                except Exception:
                    page_idx_sf = None
            out_sf = build_study_frontier(
                paths,
                graph_dir if graph_dir.is_dir() else None,
                gid,
                rules,
                conn=ro_sf,
                page_index=page_idx_sf,
                topic=args.topic,
                seed_pages=args.pages,
                goal=args.goal,
                task_id=args.task_id,
                max_hops=args.max_hops,
                include_mentions=bool(args.include_mentions),
                limit=args.limit,
                offset=args.offset,
                max_chars=args.max_chars,
                check_completeness=bool(args.check),
            )
            print(json.dumps(out_sf, ensure_ascii=False, separators=(",", ":")))
            return 0 if out_sf.get("ok") else 2
        finally:
            if ro_sf is not None:
                ro_sf.close()

    if args.cmd == "index-prefer":
        from .fsutil import atomic_write_json, file_lock
        from .tools import load_raw_config

        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        with file_lock(paths.data_root / "config.lock"):
            latest_cfg = load_raw_config(paths)
            lp = latest_cfg.get("relation_index_prefs")
            if not isinstance(lp, dict):
                lp = {}
            gp = lp.get(gid)
            if not isinstance(gp, dict):
                gp = {}
            pp = gp.get("preferred_pages")
            if not isinstance(pp, dict):
                pp = {}
            if args.list or (not args.alias and not args.clear):
                print(json.dumps({"ok": True, "graph_id": gid, "preferred_pages": pp}, ensure_ascii=False, indent=2))
                return 0
            key = normalize_key(args.alias or "")
            if not key:
                print(json.dumps({"ok": False, "error": "alias_required"}, ensure_ascii=False))
                return 2
            if args.clear:
                pp.pop(key, None)
            elif args.page:
                rules, _, _ = _load_effective_rules(paths, gid, None)
                st_page = classify_page(args.page, rules)
                st_stem = classify_page(Path(args.page.replace("\\", "/")).stem, rules)
                if not can_catalog(st_page) or not can_catalog(st_stem):
                    print(json.dumps({"ok": False, "error": "page_excluded_by_rules"}, ensure_ascii=False))
                    return 2
                pp[key] = args.page
            gp["preferred_pages"] = pp
            lp[gid] = gp
            latest_cfg["relation_index_prefs"] = lp
            atomic_write_json(paths.config_file, latest_cfg)
        print(json.dumps({"ok": True, "graph_id": gid, "preferred_pages": pp}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "cue-set":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": False, "status": "not_initialized", "error": "state_db_missing"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else ScopeRules()
        conn = open_store(paths.state_db)
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        try:
            ok_cs, res_cs = set_knowledge_cues(
                conn, gid, args.id,
                aliases=args.alias,
                phenomenon_cues=args.phenomenon,
                confusables=args.confusable,
                expected_cue_rev=args.expected_cue_rev,
                agent=_resolve_agent(args),
                knowledge_dir=paths.knowledge_dir,
                effective_rules=eff_r,
            )
        finally:
            conn.close()
        print(json.dumps({"ok": ok_cs, **res_cs}, ensure_ascii=False, indent=2))
        return 0 if ok_cs else 2

    if args.cmd == "cue-list":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": True, "initialized": False, "cues": []}, ensure_ascii=False))
            return 0
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else ScopeRules()
        conn = open_store(paths.state_db)
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        try:
            ok_cl, cl_reason, cues_out = list_knowledge_cues_checked(
                conn,
                gid,
                args.id,
                include_stale=args.include_stale,
                knowledge_dir=paths.knowledge_dir,
                effective_rules=eff_r,
            )
            cm_ok, cur_cue_rev, cm_err = (
                get_current_cue_rev_safe(conn, gid, args.id) if ok_cl else (False, None, "")
            )
        finally:
            conn.close()
        if not ok_cl:
            print(json.dumps({"ok": False, "error": cl_reason, "count": 0, "cues": []}, ensure_ascii=False, indent=2))
            return 2
        out_cl: dict[str, object] = {
            "ok": True,
            "knowledge_id": args.id,
            "cue_rev": cur_cue_rev if cm_ok else None,
            "count": len(cues_out),
            "cues": cues_out,
        }
        if not cm_ok:
            out_cl["cue_meta_status"] = "unavailable"
            out_cl["warning"] = cm_err
        print(json.dumps(out_cl, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "link-set":
        from .context_links import set_concept_link
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": False, "error": "store_not_initialized"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else ScopeRules()
        conn = open_store(paths.state_db)
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        try:
            res_ls = set_concept_link(
                conn, paths, gid,
                from_id=args.from_id,
                to_target=args.to_target,
                role=args.role,
                basis=args.basis,
                note=args.note,
                effective_rules=eff_r,
            )
        finally:
            conn.close()
        print(json.dumps(res_ls, ensure_ascii=False, indent=2))
        return 0 if res_ls.get("ok") else 2

    if args.cmd == "link-list":
        from .context_links import list_concept_links_for_item
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": True, "initialized": False, "links": []}, ensure_ascii=False))
            return 0
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else ScopeRules()
        import sqlite3 as _ro_sq
        try:
            conn = _ro_sq.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
            conn.row_factory = _ro_sq.Row
        except _ro_sq.Error:
            print(json.dumps({"ok": True, "initialized": False, "links": []}, ensure_ascii=False))
            return 0
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        try:
            ok_v, rv, _ = check_knowledge_visibility(
                conn, gid, args.id,
                knowledge_dir=paths.knowledge_dir,
                effective_rules=eff_r,
                require_fresh_sources=False,
                allow_superseded=True,
                allow_stale_status=True,
            )
            if not ok_v:
                print(json.dumps({"ok": False, "error": rv, "links": []}, ensure_ascii=False))
                return 2
            s_pages = [
                str(r[0]) for r in conn.execute(
                    "SELECT source_page FROM knowledge_sources WHERE graph_id = ? AND knowledge_id = ?",
                    (gid, args.id),
                ).fetchall()
            ]
            links_out = list_concept_links_for_item(conn, paths, gid, args.id, eff_r, source_pages=s_pages)
        finally:
            conn.close()
        print(json.dumps({"ok": True, "knowledge_id": args.id, "count": len(links_out), "links": links_out}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "link-remove":
        from .context_links import remove_concept_link
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        res_lr = remove_concept_link(paths, gid, from_id=args.from_id, to_target=args.to_target)
        print(json.dumps(res_lr, ensure_ascii=False, indent=2))
        return 0 if res_lr.get("ok") else 2

    if args.cmd == "priority-discover":
        from .context_links import discover_candidate_markers
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        if not paths.state_db.exists():
            print(json.dumps({"ok": True, "initialized": False, "candidate_markers": [], "candidate_tags": []}, ensure_ascii=False))
            return 0
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else ScopeRules()
        import sqlite3 as _ro_sq
        try:
            conn = _ro_sq.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
            conn.row_factory = _ro_sq.Row
        except _ro_sq.Error:
            print(json.dumps({"ok": True, "initialized": False, "candidate_markers": [], "candidate_tags": []}, ensure_ascii=False))
            return 0
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        try:
            res_pd = discover_candidate_markers(conn, paths, gid, eff_r, max_items=int(args.max_items))
        finally:
            conn.close()
        print(json.dumps(res_pd, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "resume":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "status": "db_corrupt", "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        sem_res_obj = get_semantic_status(paths, gid)
        sem_st = str(sem_res_obj["semantic_status"])
        if not paths.state_db.exists():
            out_uninit_res: dict[str, object] = {
                "ok": True, "initialized": False, "env_state": env["env_state"], "mode": args.mode,
                "role": "dynamic_overview_hint_only_query_before_concluding",
                "graph_id": gid, "instance_id": env["instance_id"], "state_token": "",
                "semantic_status": sem_st,
                "counts": {"total": 0, "formal": 0, "candidate": 0, "correction": 0, "legacy_unapproved_ai": 0, "topics": 0},
                "topics": [], "active_tasks": [], "maps": [], "principles_and_corrections": [],
                "recent_revisions_and_open_issues": [],
            }
            ip_r0 = sem_res_obj.get("install_prompt")
            if isinstance(ip_r0, dict) and ip_r0.get("should_prompt"):
                out_uninit_res["semantic_install_prompt"] = ip_r0
            if args.with_handoff:
                glist_u = list_graphs(paths)
                dg_u = next((g for g in glist_u if g.get("graph_id") == gid), None)
                handoff_u: dict[str, object] = {
                    "ok": True,
                    "initialized": False,
                    "env_state": env["env_state"],
                    "mode": "handoff",
                    "env": {
                        "version": __version__,
                        "schema_version": __schema_version__,
                        "instance_id": env["instance_id"],
                        "env_mode": _env_mode(args),
                        "graph_id": gid,
                        "binding_verified": bool(dg_u.get("binding_verified")) if isinstance(dg_u, dict) else False,
                        "path_exists": bool(dg_u.get("path_exists")) if isinstance(dg_u, dict) else False,
                        "available": bool(dg_u.get("available")) if isinstance(dg_u, dict) else False,
                        "semantic_status": sem_st,
                    },
                    "resume": out_uninit_res,
                }
                if isinstance(ip_r0, dict) and ip_r0.get("should_prompt"):
                    handoff_u["semantic_install_prompt"] = ip_r0
                print(json.dumps(handoff_u, ensure_ascii=False, separators=(",", ":")))
                return 0
            print(json.dumps(out_uninit_res, ensure_ascii=False))
            return 0
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else None
        import sqlite3 as _sq_res
        ro_conn = _sq_res.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
        try:
            if persisted_r is None and cli_r is None and has_unexpected_missing_rules(ro_conn, gid):
                return _print_rules_missing_error(gid)
            row_h = ro_conn.execute("SELECT value FROM meta WHERE key = ?", (f"rules_hash:{gid}",)).fetchone()
            last_scan_hash = str(row_h[0]) if row_h else ""
            cur_hash = compute_rules_hash(eff_r) if eff_r is not None else ""
            rules_changed = bool(eff_r is not None and last_scan_hash and cur_hash != last_scan_hash)
            res_doc = build_dynamic_resume(
                ro_conn, paths, gid, eff_r,
                mode=args.mode, max_chars=args.max_chars,
                semantic_status=sem_st, rules_changed=rules_changed,
            )
            if args.with_handoff:
                # Single-call read-only handoff bundle: env + resume + active task + optional targeted recall!
                glist_h = list_graphs(paths)
                dg_h = next((g for g in glist_h if g.get("graph_id") == gid), None)
                rel_st = get_relation_index_status(paths, gid, eff_r, policy=load_relation_policy(paths, gid))
                ckpts = list_checkpoints(paths, graph_id=gid, conn=ro_conn, effective_rules=eff_r)
                active_task = None
                if ckpts:
                    active_cands = [c for c in ckpts if str(c.get("status") or "") in ("active", "in_progress", "pending")]
                    chosen_list = active_cands if active_cands else ckpts
                    chosen_c = max(chosen_list, key=lambda c: str(c.get("updated_at") or ""))
                    latest_tid = str(chosen_c.get("task_id") or "")
                    if latest_tid:
                        active_task = show_checkpoint(paths, latest_tid, conn=ro_conn, effective_rules=eff_r)
                handoff_bundle: dict[str, object] = {
                    "ok": True,
                    "mode": "handoff",
                    "env": {
                        "version": __version__,
                        "schema_version": __schema_version__,
                        "instance_id": env["instance_id"],
                        "env_mode": _env_mode(args),
                        "graph_id": gid,
                        "binding_verified": bool(dg_h.get("binding_verified")) if isinstance(dg_h, dict) else False,
                        "path_exists": bool(dg_h.get("path_exists")) if isinstance(dg_h, dict) else False,
                        "available": bool(dg_h.get("available")) if isinstance(dg_h, dict) else False,
                        "semantic_status": sem_st,
                        "relation_index": {
                            "exists": bool(rel_st.get("exists")),
                            "status": rel_st.get("status"),
                            "index_mode": rel_st.get("index_mode"),
                            "pages": rel_st.get("total_indexed_pages", 0),
                        },
                    },
                    "resume": res_doc,
                }
                if active_task is not None:
                    handoff_bundle["active_task"] = active_task
                if args.query:
                    cmp_pay, cmp_bud = recall_knowledge_compact_with_budget(
                        ro_conn, gid, query=args.query, limit=6, max_chars=2400,
                        effective_rules=eff_r, include_candidates=True,
                    )
                    handoff_bundle["key_items"] = {"budget": cmp_bud, **cmp_pay}
                ip_rh = sem_res_obj.get("install_prompt")
                if isinstance(ip_rh, dict) and ip_rh.get("should_prompt"):
                    handoff_bundle["semantic_install_prompt"] = ip_rh
                print(json.dumps(handoff_bundle, ensure_ascii=False, separators=(",", ":")))
                return 0
        finally:
            ro_conn.close()
        ip_r1 = sem_res_obj.get("install_prompt")
        if isinstance(ip_r1, dict) and ip_r1.get("should_prompt"):
            res_doc["semantic_install_prompt"] = ip_r1
        print(json.dumps(res_doc, ensure_ascii=False))
        return 0

    if args.cmd == "semantic-status":
        paths = resolve_paths(args.data_root, trial=args.trial)
        gid_s: str | None = None
        if args.graph:
            _, gid_s, _ = resolve_graph_arg(paths, args.graph)
        else:
            _, gid_s, _ = resolve_graph_arg(paths, None)
        print(json.dumps({"ok": True, **get_semantic_status(paths, gid_s)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "semantic-decline":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        res_dec = decline_semantic_prompt(paths, dismissed=not args.reset, snooze_days=args.snooze_days)
        print(json.dumps(res_dec, ensure_ascii=False))
        return 0 if res_dec.get("ok") else 2

    if args.cmd == "semantic-install":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ok_si, res_si = install_model(paths, args.model, approve_download=args.approve_download, source=args.source)
        if ok_si:
            ok_v, v_msg, _ = verify_installed_model(resolve_model_root(paths), args.model)
            res_si["verified"] = ok_v
            res_si["verify_status"] = v_msg
            ok_si = ok_v
        print(json.dumps({"ok": ok_si, **res_si}, ensure_ascii=False, indent=2))
        return 0 if ok_si else 2

    if args.cmd == "semantic-import":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ok_imp, res_imp = import_local_model(paths, args.model, Path(args.from_dir))
        print(json.dumps({"ok": ok_imp, **res_imp}, ensure_ascii=False, indent=2))
        return 0 if ok_imp else 2

    if args.cmd == "semantic-verify":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ok_sv, sv_msg, sv_info = verify_installed_model(resolve_model_root(paths), args.model)
        print(json.dumps({"ok": ok_sv, "status": sv_msg, **sv_info}, ensure_ascii=False, indent=2))
        return 0 if ok_sv else 2

    if args.cmd == "semantic-switch":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        ok_sw, res_sw = switch_active_model(paths, args.model, enabled=not args.disable)
        print(json.dumps({"ok": ok_sw, **res_sw}, ensure_ascii=False, indent=2))
        return 0 if ok_sw else 2

    if args.cmd == "semantic-rebuild":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({"ok": False, "error": "state_db_corrupt"}, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        st_info = get_semantic_status(paths, gid)
        active_mid = str(st_info["active_model"])
        if st_info["semantic_status"] in ("not_installed", "deps_missing", "disabled", "invalid_model_root"):
            print(json.dumps({"ok": False, "error": st_info["semantic_status"], "semantic": st_info}, ensure_ascii=False, indent=2))
            return 2
        spec = MODEL_SPECS[active_mid]
        mroot = resolve_model_root(paths)
        ok_v, v_msg, _ = verify_installed_model(mroot, active_mid)
        if not ok_v:
            print(json.dumps({"ok": False, "error": f"model_verify_failed:{v_msg}"}, ensure_ascii=False))
            return 2
        conn = open_store(paths.state_db)
        try:
            sync_res = sync_semantic_index(
                conn, paths, gid,
                model_id=active_mid,
                embed_passages_fn=lambda batch: encode_passages_smart(paths, active_mid, batch),
                dim=spec.dim,
                full_rebuild=args.full,
            )
        finally:
            conn.close()
        print(json.dumps(sync_res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "semantic-remove":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ok_rm, res_rm = remove_installed_model(paths, args.model)
        print(json.dumps({"ok": ok_rm, **res_rm}, ensure_ascii=False, indent=2))
        return 0 if ok_rm else 2

    if args.cmd == "semantic-idle":
        paths = resolve_paths(args.data_root, trial=args.trial)
        ensure_dirs(paths)
        ok_id, res_id = set_idle_minutes(paths, args.minutes)
        print(json.dumps(res_id, ensure_ascii=False))
        return 0 if ok_id else 2

    if args.cmd == "semantic-unload":
        paths = resolve_paths(args.data_root, trial=args.trial)
        st_u = get_semantic_status(paths)
        target_m = args.model or str(st_u.get("active_model") or "bge-m3")
        res_u = unload_worker(resolve_model_root(paths), target_m)
        print(json.dumps(res_u, ensure_ascii=False))
        return 0 if res_u.get("ok") else 2

    if args.cmd == "recall":
        paths = resolve_paths(args.data_root, trial=args.trial)
        env = inspect_env_state(paths)
        if env["env_state"] == "db_corrupt":
            print(json.dumps({
                "ok": False,
                "status": "db_corrupt",
                "initialized": True,
                "env_state": "db_corrupt",
                "error": "state_db_corrupt",
                "hint": env["hint"],
            }, ensure_ascii=False))
            return 2
        graph_dir, gid, gerr = resolve_graph_arg(paths, args.graph)
        if gerr or graph_dir is None or gid is None:
            return _print_graph_error(gerr or "invalid_graph", paths)
        if args.catalog and args.cards:
            print(json.dumps({"ok": False, "error": "choose_either_catalog_or_cards"}, ensure_ascii=False))
            return 2
        if args.nav and (args.catalog or args.cards or args.compact):
            print(json.dumps({"ok": False, "error": "choose_nav_standalone"}, ensure_ascii=False))
            return 2
        if args.formal_only and (args.include_candidates or args.candidates_only):
            print(json.dumps({"ok": False, "error": "conflicting_candidate_scope_flags"}, ensure_ascii=False))
            return 2
        if args.include_candidates and args.candidates_only:
            print(json.dumps({"ok": False, "error": "conflicting_candidate_scope_flags"}, ensure_ascii=False))
            return 2
        if args.catalog:
            incompat: list[str] = []
            if args.query:
                incompat.append("--query")
            if args.queries:
                incompat.append("--queries")
            if args.target_ids:
                incompat.append("--id")
            if args.exclude_ids:
                incompat.append("--exclude-ids")
            if args.layers:
                incompat.append("--layer")
            if args.prefer_layer:
                incompat.append("--prefer-layer")
            if args.alias_file:
                incompat.append("--alias-file")
            if args.explain:
                incompat.append("--explain")
            if args.compact:
                incompat.append("--compact")
            if args.trace_chain:
                incompat.append("--trace-chain")
            if args.include_superseded:
                incompat.append("--include-superseded")
            if incompat:
                print(json.dumps({
                    "ok": False,
                    "error": f"catalog_incompatible_flags:{','.join(incompat)}",
                    "hint": "recall --catalog supports --topic, --formal-only, --candidates-only, --include-candidates, --max-chars, --graph, and --rules.",
                }, ensure_ascii=False))
                return 2
        eff_max_chars = args.max_chars if args.max_chars is not None else (1200 if args.catalog else (2000 if args.cards else 8000))
        if not paths.state_db.exists():
            if args.nav:
                print(json.dumps({
                    "ok": True, "initialized": False, "env_state": env["env_state"],
                    "state_db_exists": False, "mode": "topic_nav",
                    "topic": args.topic or "",
                    "counts": {"formal": 0, "candidate": 0, "correction": 0, "stale": 0, "superseded_history": 0},
                    "series": [], "omitted_series": 0,
                    "boundary": {"evidence": {"source_pages": 0}, "gaps": {"scope_completeness": "unknown"}, "understanding": {"status": "unverified_by_program"}},
                }, ensure_ascii=False, separators=(",", ":")))
                return 0
            if args.catalog:
                print(json.dumps({
                    "ok": True, "initialized": False, "env_state": env["env_state"],
                    "state_db_exists": False, "mode": "catalog", "role": "catalog_hint_not_fact",
                    "counts": {"total": 0, "formal": 0, "candidate": 0, "correction": 0, "topics": 0},
                    "topics": [], "corrections": [],
                    "budget": {"budget_basis": "chars_not_exact_tokens", "max_chars": eff_max_chars, "returned_chars": 0, "omitted_topics": 0, "omitted_corrections": 0},
                }, ensure_ascii=False, separators=(",", ":")))
                return 0
            empty_budget: dict[str, object] = {
                "max_chars": eff_max_chars,
                "returned_chars": 2,
                "matched_count": 0,
                "returned_count": 0,
                "omitted_count": 0,
                "omitted_due_to_budget": 0,
                "omitted_due_to_limit": 0,
                "excluded_by_ids_count": 0,
                "omission_reason": "not_initialized",
                "budget_exceeded": False,
                "blocked_by_rules": 0,
                "rules_changed_rescan_recommended": False,
            }
            if args.compact:
                empty_cmp: dict[str, object] = {
                    "ok": True,
                    "initialized": False,
                    "env_state": env["env_state"],
                    "state_db_exists": False,
                    "mode": "compact",
                    "budget": empty_budget,
                    "items": [],
                    "hint": "Database has not been initialized yet. Run scan to index authorized pages.",
                }
                if args.include_candidates or args.candidates_only:
                    empty_cmp["candidates"] = []
                print(json.dumps(empty_cmp, ensure_ascii=False, separators=(",", ":")))
            else:
                empty_rec: dict[str, object] = {
                    "ok": True,
                    "initialized": False,
                    "env_state": env["env_state"],
                    "state_db_exists": False,
                    "count": 0,
                    "budget": empty_budget,
                    "items": [],
                    "hint": "Database has not been initialized yet. Run scan to index authorized pages.",
                }
                if args.include_candidates or args.candidates_only:
                    empty_rec["candidate_count"] = 0
                    empty_rec["candidates"] = []
                print(json.dumps(empty_rec, ensure_ascii=False, indent=2))
            return 0
        rules, persisted_r, cli_r = _load_effective_rules(paths, gid, args.rules)
        eff_r = rules if (persisted_r is not None or cli_r is not None) else None
        conn = open_store(paths.state_db)
        if persisted_r is None and cli_r is None and has_unexpected_missing_rules(conn, gid):
            conn.close()
            return _print_rules_missing_error(gid)
        row_h = conn.execute("SELECT value FROM meta WHERE key = ?", (f"rules_hash:{gid}",)).fetchone()
        last_scan_hash = str(row_h[0]) if row_h else ""
        cur_hash = compute_rules_hash(eff_r) if eff_r is not None else ""
        rules_changed = bool(eff_r is not None and last_scan_hash and cur_hash != last_scan_hash)
        # Load optional query aliases (supports legacy flat list AND scoped {"global": [...], "topics": {...}})
        aliases: dict[str, object] = {}
        if paths.config_file.exists():
            try:
                cfg_obj = json.loads(paths.config_file.read_text(encoding="utf-8"))
                cfg_aliases = cfg_obj.get("query_aliases") if isinstance(cfg_obj, dict) else None
                if isinstance(cfg_aliases, dict):
                    for ak, av in cfg_aliases.items():
                        if isinstance(av, (list, dict)):
                            aliases[str(ak)] = av
            except (OSError, json.JSONDecodeError):
                pass
        if args.alias_file:
            alias_path = Path(args.alias_file)
            try:
                raw_al = json.loads(alias_path.read_text(encoding="utf-8"))
                if not isinstance(raw_al, dict):
                    raise ValueError("alias file must be a JSON object mapping term -> list[str] or scoped dict")
                for ak, av in raw_al.items():
                    if isinstance(av, (list, dict)):
                        aliases[str(ak)] = av
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                conn.close()
                print(json.dumps({"ok": False, "error": f"invalid_alias_file:{exc}"}, ensure_ascii=False))
                return 2

        if args.nav:
            if args.brief:
                from .context_links import build_brief_domain_map
                nav_doc = build_brief_domain_map(
                    conn,
                    paths,
                    gid,
                    args.topic or "",
                    eff_r,
                    include_candidates=not args.candidates_only and not args.formal_only,
                    max_chars=args.max_chars if args.max_chars is not None else 1200,
                )
            else:
                from .evolution import build_topic_nav_and_boundary
                nav_doc = build_topic_nav_and_boundary(
                    conn,
                    paths,
                    gid,
                    args.topic or "",
                    eff_r,
                    include_candidates=not args.candidates_only and not args.formal_only,
                    candidates_only=bool(args.candidates_only),
                    max_chars=args.max_chars if args.max_chars is not None else 2800,
                )
            conn.close()
            print(json.dumps(nav_doc, ensure_ascii=False, separators=(",", ":")))
            return 0 if nav_doc.get("ok") else 2

        if args.catalog:
            cat_include_cands = not args.candidates_only and not args.formal_only
            cat_doc = build_knowledge_catalog(
                conn,
                gid,
                max_chars=eff_max_chars,
                effective_rules=eff_r,
                include_candidates=cat_include_cands,
                candidates_only=args.candidates_only,
                topic=args.topic,
                rules_changed=rules_changed,
            )
            conn.close()
            print(json.dumps(cat_doc, ensure_ascii=False, separators=(",", ":")))
            return 0

        if args.cards:
            from .context_links import batch_load_priority_signals, load_priority_prefs, rerank_items_with_priority
            p_prefs_c = load_priority_prefs(paths)
            prio_limit_c = min(max(args.limit * 3, 15), 60) if (p_prefs_c.enabled and not args.target_ids and args.limit > 0) else args.limit
            cards_payload, budget_info = recall_knowledge_cards_with_budget(
                conn, gid, topic=args.topic, query=args.query, queries=args.queries,
                limit=prio_limit_c, max_chars=eff_max_chars, effective_rules=eff_r,
                include_candidates=args.include_candidates,
                candidates_only=args.candidates_only,
                layers=args.layers,
                prefer_layer=args.prefer_layer,
                exclude_ids=args.exclude_ids,
                target_ids=args.target_ids,
                aliases=aliases or None,
                explain=args.explain,
            )
            sem_status_used = "skipped_exact_id" if args.target_ids else ("disabled" if args.semantic == "off" else "not_installed")
            sem_sync_info: dict[str, object] | None = None
            if not args.target_ids and args.semantic != "off" and (args.query or args.queries):
                s_info = get_semantic_status(paths, gid)
                sem_status_used = str(s_info["semantic_status"])
                if sem_status_used in ("ready", "index_missing", "index_stale"):
                    try:
                        active_mid = str(s_info["active_model"])
                        spec = MODEL_SPECS[active_mid]
                        # Zero-maintenance incremental sync (pure SQLite <2ms when fresh; zero model load if nothing pending).
                        sync_out = ensure_semantic_index_synced(conn, paths, gid, model_id=active_mid, max_items_per_sync=16)
                        if sync_out.get("encoded_items") or sync_out.get("removed_items") or sync_out.get("partial") or sync_out.get("meta_reset"):
                            sem_sync_info = {
                                "encoded_items": sync_out.get("encoded_items", 0),
                                "removed_items": sync_out.get("removed_items", 0),
                                "remaining_items": sync_out.get("remaining_items", 0),
                                "partial": bool(sync_out.get("partial", False)),
                            }
                        sem_status_used = "ready"
                        q_list = list(args.queries or []) + ([args.query] if args.query else [])
                        q_vecs = encode_queries_smart(paths, active_mid, q_list)
                        allowed_sem = compute_semantic_allowed_ids(
                            conn, gid, eff_r,
                            knowledge_dir=paths.knowledge_dir,
                            topic=args.topic,
                            include_candidates=args.include_candidates,
                            candidates_only=args.candidates_only,
                            layers=args.layers,
                            exclude_ids=args.exclude_ids,
                        )
                        expected_hashes = compute_semantic_fact_hashes(conn, gid, allowed_sem)
                        sem_best: dict[str, float] = {}
                        for qv in q_vecs:
                            ok_sv, hits_sv, sv_reason = search_semantic_vectors(
                                vector_db_path(paths, gid), qv, allowed_sem,
                                expected_instance_id=str(env["instance_id"] or ""),
                                expected_graph_id=gid,
                                expected_model_id=active_mid,
                                min_score=spec.recommended_min_score,
                                top_k=max(30, args.limit * 4),
                                expected_fact_hashes=expected_hashes,
                            )
                            if not ok_sv:
                                sem_status_used = sv_reason
                                sem_best = {}
                                break
                            for hkid, hsc in hits_sv:
                                prev_sc = sem_best.get(hkid)
                                if prev_sc is None or hsc > prev_sc:
                                    sem_best[hkid] = hsc
                        if sem_best:
                            # Fetch an independent, wider keyword candidate pool before RRF fusion.
                            kw_pool_payload, _ = recall_knowledge_cards_with_budget(
                                conn, gid, topic=args.topic, query=args.query, queries=args.queries,
                                limit=max(30, args.limit * 4), max_chars=20000, effective_rules=eff_r,
                                include_candidates=args.include_candidates,
                                candidates_only=args.candidates_only,
                                layers=args.layers,
                                prefer_layer=args.prefer_layer,
                                exclude_ids=args.exclude_ids,
                                aliases=aliases or None,
                                explain=args.explain,
                            )
                            kw_cards_all = list(kw_pool_payload.get("items") or []) + list(kw_pool_payload.get("candidates") or [])
                            kw_ids_short = [str(c["id"]) for c in kw_cards_all]
                            sem_ranked_full = [k for k, _ in sorted(sem_best.items(), key=lambda x: (-x[1], x[0]))]
                            short_to_full: dict[str, str] = {}
                            for aid in allowed_sem:
                                for sk in kw_ids_short:
                                    if aid.lower().startswith(sk.lower()):
                                        short_to_full[sk] = aid
                            kw_full_ids = [short_to_full[sk] for sk in kw_ids_short if sk in short_to_full]
                            kw_set = set(kw_full_ids)
                            sem_hits_raw = sorted(sem_best.items(), key=lambda x: (-x[1], x[0]))
                            sem_hits_pruned = prune_semantic_tail(
                                sem_hits_raw, kw_set,
                                min_score=spec.recommended_min_score,
                                anchor_score=0.65,
                                max_drop=0.12,
                            )
                            sem_ranked_full = [k for k, _ in sem_hits_pruned]
                            fused = rrf_fuse(kw_full_ids, sem_ranked_full)
                            fused_ids = [fid for fid, _, _ in fused[: max(30, args.limit * 4)]]
                            fused_src = {fid: src for fid, _, src in fused}
                            # Fetch full fused pool first, sort in TRUE RRF order, THEN enforce args.limit & eff_max_chars
                            # so strong RRF top hits are never discarded by SQL browse ordering.
                            cards_payload, budget_info = recall_knowledge_cards_with_budget(
                                conn, gid, topic=args.topic,
                                limit=max(len(fused_ids), args.limit), max_chars=max(20000, eff_max_chars * 4),
                                effective_rules=eff_r,
                                include_candidates=args.include_candidates,
                                candidates_only=args.candidates_only,
                                layers=args.layers,
                                prefer_layer=args.prefer_layer,
                                exclude_ids=args.exclude_ids,
                                target_ids=fused_ids,
                                aliases=aliases or None,
                                explain=args.explain,
                            )
                            fused_pos = {fid: i for i, fid in enumerate(fused_ids)}
                            for part_key in ("items", "candidates"):
                                plist = cards_payload.get(part_key)
                                if isinstance(plist, list):
                                    for cobj in plist:
                                        full_match = next((fid for fid in fused_pos if fid.lower().startswith(str(cobj.get("id", "")).lower())), None)
                                        if full_match and args.explain:
                                            src_lbl = fused_src.get(full_match, "keyword")
                                            if src_lbl == "semantic" and sem_best.get(full_match, 0.0) < 0.55:
                                                src_lbl = "semantic_weak"
                                            cobj["why"] = src_lbl
                                    plist.sort(key=lambda cobj: next((fused_pos[fid] for fid in fused_pos if fid.lower().startswith(str(cobj.get("id", "")).lower())), 10**9))
                            # Enforce formal-first limit & budget strictly AFTER RRF ordering.
                            kept_items = list(cards_payload.get("items") or [])
                            kept_cands = list(cards_payload.get("candidates") or [])
                            total_matched = len(kept_items) + len(kept_cands)
                            if len(kept_items) > args.limit:
                                kept_items = kept_items[: args.limit]
                                kept_cands = []
                            else:
                                kept_cands = kept_cands[: max(0, args.limit - len(kept_items))]
                            cards_payload["items"] = kept_items
                            cards_payload["candidates"] = kept_cands
                            om_lim = max(0, total_matched - (len(kept_items) + len(kept_cands)))
                            om_bud = 0
                            while (kept_items or kept_cands) and len(json.dumps(cards_payload, ensure_ascii=False, separators=(",", ":"))) > eff_max_chars:
                                if kept_cands:
                                    kept_cands.pop()
                                elif kept_items:
                                    kept_items.pop()
                                om_bud += 1
                            budget_info["matched_count"] = total_matched
                            budget_info["returned_count"] = len(kept_items) + len(kept_cands)
                            budget_info["omitted_due_to_limit"] = om_lim
                            budget_info["omitted_due_to_budget"] = om_bud
                            budget_info["omitted_count"] = om_lim + om_bud
                            budget_info["budget_exceeded"] = om_bud > 0
                            budget_info["omission_reason"] = (
                                "budget_and_limit" if (om_lim and om_bud)
                                else ("budget" if om_bud else ("limit" if om_lim else ("no_match" if total_matched == 0 else "none")))
                            )
                            sem_status_used = "hybrid_rrf"
                        else:
                            sem_status_used = "hybrid_rrf_no_semantic_hits"
                    except Exception:
                        sem_status_used = "runtime_error_fallback_keyword"
            if not budget_info.get("error"):
                # Optional bounded priority re-ranking using batched source-block/tag/item signals (no-op unless configured)
                if p_prefs_c.enabled and not args.target_ids:
                    short_pfxs: list[str] = []
                    for pk in ("items", "candidates"):
                        for cobj in (cards_payload.get(pk) or []):
                            if isinstance(cobj, dict) and cobj.get("id"):
                                short_pfxs.append(str(cobj["id"]).lower()[:8])
                    full_ids_p: list[str] = []
                    if short_pfxs:
                        uniq_p = list(dict.fromkeys(short_pfxs))
                        p_ph = ",".join("?" for _ in uniq_p)
                        full_ids_p = [
                            str(r[0]) for r in conn.execute(
                                f"SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND lower(substr(knowledge_id,1,8)) IN ({p_ph})",
                                (gid, *uniq_p),
                            ).fetchall()
                        ]
                    prio_sigs_c = batch_load_priority_signals(conn, paths, gid, full_ids_p, eff_r, p_prefs_c)
                    for pk in ("items", "candidates"):
                        if isinstance(cards_payload.get(pk), list):
                            cards_payload[pk] = rerank_items_with_priority(
                                cards_payload[pk], p_prefs_c, attach_explain=args.explain, signals=prio_sigs_c,
                            )
                    if args.limit > 0 and prio_limit_c > args.limit:
                        rem = int(args.limit)
                        kept_total = 0
                        orig_total = 0
                        for pk in ("items", "candidates"):
                            lst = cards_payload.get(pk)
                            if isinstance(lst, list):
                                orig_total += len(lst)
                                cards_payload[pk] = lst[:rem]
                                kept_total += len(cards_payload[pk])
                                rem = max(0, rem - len(cards_payload[pk]))
                        if orig_total > kept_total:
                            budget_info["returned_count"] = kept_total
                            budget_info["omitted_due_to_limit"] = int(budget_info.get("omitted_due_to_limit") or 0) + (orig_total - kept_total)
                            budget_info["omitted_count"] = int(budget_info.get("omitted_count") or 0) + (orig_total - kept_total)
                            if budget_info.get("omission_reason") in (None, "none"):
                                budget_info["omission_reason"] = "limit"
                # Attach minimal permission-checked 1-hop relation hint flags on L1 cards (never leaks unauthorized links).
                card_short_map: dict[str, list[dict[str, object]]] = {}
                for pk in ("items", "candidates"):
                    for cobj in (cards_payload.get(pk) or []):
                        if isinstance(cobj, dict) and cobj.get("id"):
                            card_short_map.setdefault(str(cobj["id"]).lower(), []).append(cobj)
                if card_short_map:
                    c_full_ids: list[str] = []
                    pfx_to_full: dict[str, str] = {}
                    for pfx in card_short_map:
                        rows_m = conn.execute(
                            "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND lower(knowledge_id) LIKE ?",
                            (gid, f"{pfx}%"),
                        ).fetchall()
                        if len(rows_m) == 1:
                            fid_m = str(rows_m[0][0])
                            c_full_ids.append(fid_m)
                            pfx_to_full[pfx] = fid_m
                    rel_cards = build_1hop_relations(conn, gid, list(dict.fromkeys(c_full_ids)), eff_r, knowledge_dir=paths.knowledge_dir)
                    if rel_cards:
                        for pfx, c_list in card_short_map.items():
                            fid_m = pfx_to_full.get(pfx)
                            if not fid_m or fid_m not in rel_cards:
                                continue
                            links_c = rel_cards[fid_m].get("links") or []
                            cnt_corr = sum(1 for x in links_c if isinstance(x, dict) and x.get("rel") == "manual_correction")
                            cnt_sb = sum(1 for x in links_c if isinstance(x, dict) and x.get("rel") == "superseded_by")
                            cnt_ss = sum(1 for x in links_c if isinstance(x, dict) and x.get("rel") == "same_source_non_independent")
                            for cobj in c_list:
                                fl = dict(cobj.get("f") or {}) if isinstance(cobj.get("f"), dict) else {}
                                if cnt_corr:
                                    fl["corr"] = cnt_corr
                                if cnt_sb:
                                    fl["sup_by"] = cnt_sb
                                if cnt_ss:
                                    fl["ss"] = cnt_ss
                                if fl:
                                    cobj["f"] = fl
            sup_out_cards: list[dict[str, object]] = []
            if args.include_superseded:
                from .evolution import recall_superseded_history
                sup_out_cards = recall_superseded_history(
                    conn, gid, eff_r, knowledge_dir=paths.knowledge_dir,
                    topic=args.topic, query=args.query, target_ids=args.target_ids,
                    limit=args.limit, max_chars=eff_max_chars, compact=True,
                )
            # v0.13.0: End-to-end in-process local LLM evidence filtering (full candidate bodies NEVER enter host AI!).
            local_filter_meta: dict[str, object] | None = None
            llm_actually_used = False
            lf_policy = str(getattr(args, "local_filter", "auto") or "auto")
            lf_query = (args.query or " ".join(args.queries or [])).strip()
            if lf_policy != "off" and lf_query and not args.target_ids and not budget_info.get("error"):
                from .local_llm import load_local_llm_config, rerank_evidence_ids, should_use_smart_rerank
                from .runtime_status import record_runtime_call

                lf_cfg = load_local_llm_config(paths)
                cand_refs = [
                    cobj for pk in ("items", "candidates")
                    for cobj in (cards_payload.get(pk) or [])
                    if isinstance(cobj, dict) and cobj.get("id")
                ]
                if lf_cfg.get("configured") and lf_cfg.get("enabled") and not args.target_ids:
                    # Resolve full authorized bodies locally inside Python only (never returned to host!).
                    # P0 fix: ONLY items actually sent to `rerank_evidence_ids` that are NOT manual_correction
                    # may ever be dropped; tail items (#21+) and unresolvable prefixes stay protected!
                    llm_pool: list[dict[str, str]] = []
                    protected_pfxs: set[str] = set()
                    sent_pfxs: set[str] = set()
                    for cobj in cand_refs[:20]:
                        pfx = str(cobj["id"]).lower()
                        rm = conn.execute(
                            "SELECT knowledge_id, title, content, kind FROM knowledge_items WHERE graph_id = ? AND lower(knowledge_id) LIKE ?",
                            (gid, f"{pfx}%"),
                        ).fetchall()
                        if len(rm) != 1:
                            protected_pfxs.add(pfx)
                            continue
                        _fid_lf, tit_lf, con_lf, knd_lf = str(rm[0][0]), str(rm[0][1] or ""), str(rm[0][2] or ""), str(rm[0][3] or "")
                        if knd_lf == "manual_correction":
                            protected_pfxs.add(pfx)
                        sent_pfxs.add(pfx)
                        llm_pool.append({"id": pfx, "text": f"{tit_lf}: {con_lf[:280]}"})
                    # Preserve every tail item beyond index 20 unconditionally
                    for cobj in cand_refs[20:]:
                        protected_pfxs.add(str(cobj["id"]).lower())
                    est_chars_lf = sum(len(x["text"]) for x in llm_pool)
                    do_lf, lf_reason = should_use_smart_rerank(
                        lf_cfg,
                        candidate_count=len(llm_pool),
                        policy=lf_policy,
                        total_chars=est_chars_lf,
                        exact_id_query=bool(args.target_ids),
                    )
                    if not do_lf and lf_policy == "on":
                        local_filter_meta = {"used": False, "status": "skipped", "fallback_reason": lf_reason, "advisory_only": True}
                    elif do_lf and llm_pool:
                        # Strict read-only invariant: `recall` never writes breaker/health files!
                        rr_lf = rerank_evidence_ids(paths, lf_query, llm_pool, read_only=True)
                        if rr_lf.get("ok"):
                            llm_actually_used = True
                            all_cand_pfxs = {str(c["id"]).lower() for c in cand_refs}
                            unsent_pfxs = all_cand_pfxs - sent_pfxs
                            kept_set = {str(x).lower() for x in (rr_lf.get("keep_ids") or [])} | protected_pfxs | unsent_pfxs
                            dropped_n = 0
                            for pk in ("items", "candidates"):
                                orig_l = list(cards_payload.get(pk) or [])
                                filt_l = [x for x in orig_l if not isinstance(x, dict) or str(x.get("id") or "").lower() in kept_set]
                                dropped_n += max(0, len(orig_l) - len(filt_l))
                                cards_payload[pk] = filt_l
                            local_filter_meta = {
                                "used": True,
                                "status": "partial_fallback" if rr_lf.get("partial_failure") else "ok",
                                "pool_count": len(llm_pool),
                                "kept_count": len(kept_set),
                                "dropped_count": dropped_n,
                                "protected_corrections": len(protected_pfxs),
                                "elapsed_ms": rr_lf.get("elapsed_ms"),
                                "advisory_only": True,
                            }
                            record_runtime_call(
                                paths, component="local_llm", action="recall_filter",
                                backend="loopback_openai", model_kind="local_llm",
                                status=str(local_filter_meta["status"]),
                                elapsed_ms=rr_lf.get("elapsed_ms"),
                                usage_total_tokens=(rr_lf.get("usage") or {}).get("total_tokens"),
                                read_only=session_ro,
                            )
                        else:
                            local_filter_meta = {
                                "used": False,
                                "status": "fallback",
                                "pool_count": len(llm_pool),
                                "fallback_reason": str(rr_lf.get("reason") or "failed"),
                                "advisory_only": True,
                            }
                            record_runtime_call(
                                paths, component="local_llm", action="recall_filter",
                                backend="loopback_openai", model_kind="local_llm",
                                status="fallback", error_kind=str(rr_lf.get("reason") or "failed"),
                                elapsed_ms=rr_lf.get("elapsed_ms"), read_only=session_ro,
                            )
                elif lf_policy == "on":
                    local_filter_meta = {
                        "used": False,
                        "status": "skipped",
                        "fallback_reason": "local_llm_disabled" if lf_cfg.get("configured") else "not_configured",
                        "advisory_only": True,
                    }

            from .local_llm import resolve_retrieval_mode
            from .runtime_status import record_runtime_call as _rec_rc_sem
            sem_actually_used = sem_status_used in ("hybrid_rrf", "hybrid_rrf_no_semantic_hits")
            retrieval_mode_lbl = resolve_retrieval_mode(semantic_used=sem_actually_used, llm_used=llm_actually_used)
            budget_info["retrieval_mode"] = retrieval_mode_lbl
            _rec_rc_sem(
                paths,
                component=("bge_m3" if sem_actually_used else "core"),
                action=("semantic_search" if sem_actually_used else "keyword_recall"),
                backend=("offline_vec" if sem_actually_used else "sqlite"),
                model_kind=("bge_m3" if sem_actually_used else ""),
                status=("ok" if sem_status_used not in ("runtime_error_fallback_keyword",) else "fallback"),
                error_kind=(sem_status_used if sem_status_used == "runtime_error_fallback_keyword" else ""),
                read_only=session_ro,
            )

            conn.close()
            if budget_info.get("error"):
                print(json.dumps({"ok": False, "error": budget_info["error"], "budget": budget_info}, ensure_ascii=False))
                return 2
            budget_info["rules_changed_rescan_recommended"] = rules_changed
            budget_info["semantic_status"] = sem_status_used
            if sem_sync_info is not None:
                budget_info["semantic_sync"] = sem_sync_info
            out_cards: dict[str, object] = {
                "ok": True,
                "mode": "cards",
                "role": "index_cards_expand_before_deciding",
                "semantic_status": sem_status_used,
                "retrieval_mode": retrieval_mode_lbl,
                "budget": budget_info,
                **cards_payload,
            }
            if local_filter_meta is not None:
                out_cards["local_filter"] = local_filter_meta
            if args.include_superseded:
                out_cards["superseded"] = sup_out_cards
                out_cards["history_role"] = "superseded_not_current"
            for _ in range(4):
                cur_len = len(json.dumps(out_cards, ensure_ascii=False, separators=(",", ":")))
                if budget_info.get("returned_chars") == cur_len:
                    break
                budget_info["returned_chars"] = cur_len
            print(json.dumps(out_cards, ensure_ascii=False, separators=(",", ":")))
            return 0

        if args.compact:
            from .context_links import (
                attach_context_packets_with_budget,
                batch_load_priority_signals,
                load_priority_prefs,
                rerank_items_with_priority,
            )
            p_prefs_cmp = load_priority_prefs(paths)
            prio_limit_cmp = min(max(args.limit * 3, 15), 60) if (p_prefs_cmp.enabled and not args.target_ids and args.limit > 0) else args.limit
            compact_payload, budget_info = recall_knowledge_compact_with_budget(
                conn, gid, topic=args.topic, query=args.query, queries=args.queries,
                limit=prio_limit_cmp, max_chars=eff_max_chars, effective_rules=eff_r,
                include_candidates=args.include_candidates,
                candidates_only=args.candidates_only,
                layers=args.layers,
                prefer_layer=args.prefer_layer,
                exclude_ids=args.exclude_ids,
                target_ids=args.target_ids,
                aliases=aliases or None,
                explain=args.explain,
            )
            if args.target_ids and not budget_info.get("error"):
                # Attach deterministic 1-hop links on explicit --id expansion without crowding search lists
                ret_full_ids: list[str] = []
                for pk in ("items", "candidates"):
                    for obj in (compact_payload.get(pk) or []):
                        if isinstance(obj, dict) and obj.get("id"):
                            prefix = str(obj["id"]).lower()
                            for tid_row in conn.execute(
                                "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND lower(knowledge_id) LIKE ?",
                                (gid, f"{prefix}%"),
                            ).fetchall():
                                ret_full_ids.append(str(tid_row[0]))
                rel_map = build_1hop_relations(conn, gid, list(dict.fromkeys(ret_full_ids)), eff_r, knowledge_dir=paths.knowledge_dir)
                if rel_map:
                    for pk in ("items", "candidates"):
                        for obj in (compact_payload.get(pk) or []):
                            if isinstance(obj, dict) and obj.get("id"):
                                pfx = str(obj["id"]).lower()
                                match_k = next((rk for rk in rel_map if rk.lower().startswith(pfx)), None)
                                if match_k:
                                    obj["rel"] = rel_map[match_k]
                if args.trace_chain:
                    from .evolution import trace_evolution_chain
                    active_full_ids: list[str] = []
                    for pk in ("items", "candidates"):
                        for obj in (compact_payload.get(pk) or []):
                            if isinstance(obj, dict) and obj.get("id"):
                                pfx = str(obj["id"]).lower()
                                cand_rows = conn.execute(
                                    "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND status IN ('active', 'candidate', 'stale') AND lower(knowledge_id) LIKE ?",
                                    (gid, f"{pfx}%"),
                                ).fetchall()
                                auth_matches: list[str] = []
                                for (cid_val,) in cand_rows:
                                    cid_s = str(cid_val)
                                    ok_cv, _, _ = check_knowledge_visibility(
                                        conn, gid, cid_s,
                                        knowledge_dir=paths.knowledge_dir,
                                        effective_rules=eff_r,
                                        require_fresh_sources=False,
                                        allow_superseded=False,
                                        allow_stale_status=True,
                                    )
                                    if ok_cv:
                                        auth_matches.append(cid_s)
                                if len(auth_matches) == 1:
                                    active_full_ids.append(auth_matches[0])
                                    ev_c = trace_evolution_chain(
                                        conn, gid, auth_matches[0], eff_r,
                                        knowledge_dir=paths.knowledge_dir,
                                        max_hops=int(args.max_hops),
                                    )
                                    if ev_c is not None:
                                        obj["evolution"] = ev_c
                if args.with_context:
                    base_chars_cmp = int(budget_info.get("returned_chars") or 0)
                    ctx_items_cmp: list[dict[str, object]] = []
                    for pk in ("items", "candidates"):
                        for obj in (compact_payload.get(pk) or []):
                            if isinstance(obj, dict) and obj.get("id"):
                                ctx_items_cmp.append(obj)
                    ctx_id_cache: dict[str, str | None] = {}
                    def _resolve_cmp_id(o: dict[str, object]) -> str | None:
                        pfx = str(o.get("id") or "").lower()
                        if not pfx:
                            return None
                        if pfx in ctx_id_cache:
                            return ctx_id_cache[pfx]
                        m_rows = conn.execute(
                            "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND lower(knowledge_id) LIKE ?",
                            (gid, f"{pfx}%"),
                        ).fetchall()
                        auth_m: list[str] = []
                        for (cid_val,) in m_rows:
                            cid_s = str(cid_val)
                            ok_cv, _, _ = check_knowledge_visibility(
                                conn, gid, cid_s,
                                knowledge_dir=paths.knowledge_dir,
                                effective_rules=eff_r,
                                require_fresh_sources=False,
                                allow_superseded=False,
                                allow_stale_status=True,
                            )
                            if ok_cv:
                                auth_m.append(cid_s)
                        res_id = auth_m[0] if len(auth_m) == 1 else None
                        ctx_id_cache[pfx] = res_id
                        return res_id
                    ctx_stats = attach_context_packets_with_budget(
                        conn, paths, gid, ctx_items_cmp, eff_r,
                        resolve_full_id=_resolve_cmp_id,
                        prefs=p_prefs_cmp,
                        max_neighbors=int(args.max_neighbors),
                        max_context_chars=int(args.max_context_chars),
                    )
                    budget_info["base_chars"] = base_chars_cmp
                    budget_info["context_chars"] = ctx_stats["context_chars"]
                    budget_info["returned_chars_total"] = base_chars_cmp + int(ctx_stats["context_chars"])
                    budget_info["context_budget_max_chars"] = ctx_stats["context_budget_max_chars"]
                    budget_info["context_truncated"] = ctx_stats["context_truncated"]
                    budget_info["context_omitted_items"] = ctx_stats["context_omitted_items"]
                    budget_info["context_omitted_neighbors"] = ctx_stats["context_omitted_neighbors"]
                    budget_info["context_deduped_neighbors"] = ctx_stats["context_deduped_neighbors"]
                    if ctx_stats["context_truncated"]:
                        budget_info["context_budget_exceeded"] = True
            elif not budget_info.get("error"):
                # Optional bounded priority re-ranking using batched block/tag/item signals (no-op unless configured)
                if p_prefs_cmp.enabled:
                    short_pfxs_m: list[str] = []
                    for pk in ("items", "candidates"):
                        for cobj in (compact_payload.get(pk) or []):
                            if isinstance(cobj, dict) and cobj.get("id"):
                                short_pfxs_m.append(str(cobj["id"]).lower()[:8])
                    full_ids_m: list[str] = []
                    if short_pfxs_m:
                        uniq_m = list(dict.fromkeys(short_pfxs_m))
                        m_ph = ",".join("?" for _ in uniq_m)
                        full_ids_m = [
                            str(r[0]) for r in conn.execute(
                                f"SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND lower(substr(knowledge_id,1,8)) IN ({m_ph})",
                                (gid, *uniq_m),
                            ).fetchall()
                        ]
                    prio_sigs_m = batch_load_priority_signals(conn, paths, gid, full_ids_m, eff_r, p_prefs_cmp)
                    for pk in ("items", "candidates"):
                        if isinstance(compact_payload.get(pk), list):
                            compact_payload[pk] = rerank_items_with_priority(
                                compact_payload[pk], p_prefs_cmp, attach_explain=args.explain, signals=prio_sigs_m,
                            )
                    if args.limit > 0 and prio_limit_cmp > args.limit:
                        rem = int(args.limit)
                        kept_total = 0
                        orig_total = 0
                        for pk in ("items", "candidates"):
                            lst = compact_payload.get(pk)
                            if isinstance(lst, list):
                                orig_total += len(lst)
                                compact_payload[pk] = lst[:rem]
                                kept_total += len(compact_payload[pk])
                                rem = max(0, rem - len(compact_payload[pk]))
                        if orig_total > kept_total:
                            budget_info["returned_count"] = kept_total
                            budget_info["omitted_due_to_limit"] = int(budget_info.get("omitted_due_to_limit") or 0) + (orig_total - kept_total)
                            budget_info["omitted_count"] = int(budget_info.get("omitted_count") or 0) + (orig_total - kept_total)
                            if budget_info.get("omission_reason") in (None, "none"):
                                budget_info["omission_reason"] = "limit"
            sup_out_cmp: list[dict[str, object]] = []
            if args.include_superseded:
                from .evolution import recall_superseded_history, trace_evolution_chain
                sup_out_cmp = recall_superseded_history(
                    conn, gid, eff_r, knowledge_dir=paths.knowledge_dir,
                    topic=args.topic, query=args.query, target_ids=args.target_ids,
                    limit=args.limit, max_chars=eff_max_chars, compact=True,
                )
                if args.trace_chain and args.target_ids and sup_out_cmp:
                    for sobj in sup_out_cmp:
                        pfx = str(sobj.get("id") or "").lower()
                        if not pfx:
                            continue
                        s_rows = conn.execute(
                            "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND status='superseded' AND lower(knowledge_id) LIKE ?",
                            (gid, f"{pfx}%"),
                        ).fetchall()
                        auth_s: list[str] = []
                        for (sid_val,) in s_rows:
                            sid_s = str(sid_val)
                            ok_sv, _, _ = check_knowledge_visibility(
                                conn, gid, sid_s,
                                knowledge_dir=paths.knowledge_dir,
                                effective_rules=eff_r,
                                require_fresh_sources=False,
                                allow_superseded=True,
                                allow_stale_status=True,
                            )
                            if ok_sv:
                                auth_s.append(sid_s)
                        if len(auth_s) == 1:
                            ev_s = trace_evolution_chain(
                                conn, gid, auth_s[0], eff_r,
                                knowledge_dir=paths.knowledge_dir,
                                max_hops=int(args.max_hops),
                            )
                            if ev_s is not None:
                                sobj["evolution"] = ev_s
            conn.close()
            if budget_info.get("error"):
                print(json.dumps({"ok": False, "error": budget_info["error"], "budget": budget_info}, ensure_ascii=False))
                return 2
            budget_info["rules_changed_rescan_recommended"] = rules_changed
            out_obj: dict[str, object] = {
                "ok": True,
                "mode": "compact",
                "budget": budget_info,
                **compact_payload,
            }
            if args.include_superseded:
                out_obj["superseded"] = sup_out_cmp
                out_obj["history_role"] = "superseded_not_current"
            if args.trace_chain and not args.target_ids:
                out_obj["hint"] = "Pass --id <ID...> with --trace-chain to expand bounded multi-step evolution chains."
            print(json.dumps(out_obj, ensure_ascii=False, separators=(",", ":")))
            return 0

        if args.candidates_only:
            cands, budget_info = recall_active_knowledge_with_budget(
                conn, gid, topic=args.topic, query=args.query, queries=args.queries,
                limit=args.limit, max_chars=eff_max_chars, effective_rules=eff_r,
                candidates_only=True,
                layers=args.layers,
                prefer_layer=args.prefer_layer,
                exclude_ids=args.exclude_ids,
                target_ids=args.target_ids,
                aliases=aliases or None,
                explain=args.explain,
            )
            conn.close()
            if budget_info.get("error"):
                print(json.dumps({"ok": False, "error": budget_info["error"], "budget": budget_info}, ensure_ascii=False))
                return 2
            budget_info["rules_changed_rescan_recommended"] = rules_changed
            print(json.dumps({
                "ok": True,
                "count": 0,
                "candidate_count": len(cands),
                "budget": budget_info,
                "items": [],
                "candidates": cands,
            }, ensure_ascii=False, indent=2))
            return 0

        items, budget_info = recall_active_knowledge_with_budget(
            conn, gid, topic=args.topic, query=args.query, queries=args.queries,
            limit=args.limit, max_chars=eff_max_chars, effective_rules=eff_r,
            layers=args.layers,
            prefer_layer=args.prefer_layer,
            exclude_ids=args.exclude_ids,
            target_ids=args.target_ids,
            aliases=aliases or None,
            explain=args.explain,
        )
        if budget_info.get("error"):
            conn.close()
            print(json.dumps({"ok": False, "error": budget_info["error"], "budget": budget_info}, ensure_ascii=False))
            return 2
        candidates: list[dict[str, object]] = []
        if args.include_candidates:
            used_chars = int(budget_info.get("returned_chars", 0))
            rem_chars = max(0, eff_max_chars - used_chars)
            if rem_chars > 0:
                candidates, c_budget = recall_active_knowledge_with_budget(
                    conn, gid, topic=args.topic, query=args.query, queries=args.queries,
                    limit=args.limit, max_chars=rem_chars, effective_rules=eff_r,
                    candidates_only=True,
                    layers=args.layers,
                    prefer_layer=args.prefer_layer,
                    exclude_ids=args.exclude_ids,
                    target_ids=args.target_ids,
                    aliases=aliases or None,
                    explain=args.explain,
                )
                if c_budget.get("error"):
                    conn.close()
                    print(json.dumps({"ok": False, "error": c_budget["error"], "budget": c_budget}, ensure_ascii=False))
                    return 2
                budget_info["candidate_returned_chars"] = c_budget.get("returned_chars", 0)
                budget_info["candidate_omitted_count"] = c_budget.get("omitted_count", 0)
                budget_info["candidate_matched_count"] = c_budget.get("matched_count", 0)
                budget_info["candidate_omission_reason"] = c_budget.get("omission_reason", "none")
                if "min_budget_for_next_item" in c_budget:
                    budget_info["candidate_min_budget_for_next_item"] = c_budget["min_budget_for_next_item"]
        sup_full: list[dict[str, object]] = []
        if args.include_superseded:
            from .evolution import recall_superseded_history
            sup_full = recall_superseded_history(
                conn, gid, eff_r, knowledge_dir=paths.knowledge_dir,
                topic=args.topic, query=args.query, target_ids=args.target_ids,
                limit=args.limit, max_chars=eff_max_chars, compact=False,
            )
        if args.trace_chain and args.target_ids:
            from .evolution import trace_evolution_chain
            for it_full in (*items, *candidates, *sup_full):
                if isinstance(it_full, dict) and it_full.get("knowledge_id"):
                    ev_f = trace_evolution_chain(
                        conn, gid, str(it_full["knowledge_id"]), eff_r,
                        knowledge_dir=paths.knowledge_dir,
                        max_hops=int(args.max_hops),
                    )
                    if ev_f is not None:
                        it_full["evolution"] = ev_f
        if args.with_context and args.target_ids:
            from .context_links import attach_context_packets_with_budget, load_priority_prefs
            p_prefs = load_priority_prefs(paths)
            base_chars_f = int(budget_info.get("returned_chars") or 0)
            all_full = [x for x in (*items, *candidates) if isinstance(x, dict) and x.get("knowledge_id")]
            ctx_stats_f = attach_context_packets_with_budget(
                conn, paths, gid, all_full, eff_r,
                resolve_full_id=lambda o: str(o.get("knowledge_id") or "") or None,
                prefs=p_prefs,
                max_neighbors=int(args.max_neighbors),
                max_context_chars=int(args.max_context_chars),
            )
            budget_info["base_chars"] = base_chars_f
            budget_info["context_chars"] = ctx_stats_f["context_chars"]
            budget_info["returned_chars_total"] = base_chars_f + int(ctx_stats_f["context_chars"])
            budget_info["context_budget_max_chars"] = ctx_stats_f["context_budget_max_chars"]
            budget_info["context_truncated"] = ctx_stats_f["context_truncated"]
            budget_info["context_omitted_items"] = ctx_stats_f["context_omitted_items"]
            budget_info["context_omitted_neighbors"] = ctx_stats_f["context_omitted_neighbors"]
            budget_info["context_deduped_neighbors"] = ctx_stats_f["context_deduped_neighbors"]
            if ctx_stats_f["context_truncated"]:
                budget_info["context_budget_exceeded"] = True
        elif not args.target_ids:
            from .context_links import batch_load_priority_signals, load_priority_prefs, rerank_items_with_priority
            p_prefs = load_priority_prefs(paths)
            if p_prefs.enabled:
                all_ids_f = [str(x.get("knowledge_id")) for x in (*items, *candidates) if isinstance(x, dict) and x.get("knowledge_id")]
                sigs_f = batch_load_priority_signals(conn, paths, gid, all_ids_f, eff_r, p_prefs)
                items = rerank_items_with_priority(items, p_prefs, attach_explain=args.explain, signals=sigs_f)
                if candidates:
                    candidates = rerank_items_with_priority(candidates, p_prefs, attach_explain=args.explain, signals=sigs_f)
        conn.close()
        budget_info["rules_changed_rescan_recommended"] = rules_changed
        payload_rec: dict[str, object] = {
            "ok": True,
            "count": len(items),
            "budget": budget_info,
            "items": items,
        }
        if args.include_candidates:
            payload_rec["candidate_count"] = len(candidates)
            payload_rec["candidates"] = candidates
        if args.include_superseded:
            payload_rec["superseded_count"] = len(sup_full)
            payload_rec["superseded"] = sup_full
            payload_rec["history_role"] = "superseded_not_current"
        if args.trace_chain and not args.target_ids:
            payload_rec["hint"] = "Pass --id <ID...> with --trace-chain to expand bounded multi-step evolution chains."
        print(json.dumps(payload_rec, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except LockBusyError as exc:
        print(json.dumps({"ok": False, "status": "busy", "error": str(exc), "hint": "Another Agent is updating this file; retry shortly."}, ensure_ascii=False))
        raise SystemExit(4)
