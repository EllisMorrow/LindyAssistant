"""Unified read-only runtime status collector & opt-in privacy-safe call logger (v0.13.0).

Design & security invariants:
- Pure Python 3.10+ stdlib; ZERO new dependencies, ZERO daemons, ZERO implicit writes.
- Single authoritative status snapshot consumed by:
  1. `status --summary` (compact ~100-200 token chat summary)
  2. `dashboard` (single-file local HTML control panel)
  3. `runtime-calls` (optional recent invocation history)
- Never pretends `configured == running` or `untested == healthy`: distinguishes
  `configured`, `enabled`, `installed`, `checked`, `last_check_result`, `available`,
  `last_called`, `last_call_ok`, `degraded`, `degraded_reason`.
- Optional call log (`<cache_root>/runtime_calls_<instance_id>.jsonl`) is **default OFF**
  (`runtime_log.enabled: false` in `config.json`), capped at 200 records, per-instance,
  and strictly skips writes in read-only / uninitialized environments.
- Never records queries, note bodies, knowledge contents, prompts, answers, reasoning,
  API keys, full CLI args, private file paths, or excluded page names/counts.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from . import __schema_version__, __version__
from .checkpoints import list_checkpoints
from .graphs import list_graphs
from .local_llm import load_llm_health, load_local_llm_config, resolve_retrieval_mode
from .paths import StoragePaths, inspect_env_state, load_vault_registry, read_instance_id
from .relation_index import get_relation_index_status, load_relation_policy
from .scope import load_persisted_rules_checked
from .semantic import get_semantic_status
from .tools import load_raw_config, probe_tools

RUNTIME_LOG_CONFIG_KEY = "runtime_log"
MAX_CALL_LOG_ENTRIES = 200
_SAFE_ENUM_RE = re.compile(r"^[A-Za-z0-9_.:/-]{0,64}$")


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _instance_tag(paths: StoragePaths) -> str:
    raw = read_instance_id(paths)
    if raw:
        return re.sub(r"[^A-Za-z0-9_-]", "", raw)[:24] or "inst"
    return hashlib.sha256(str(paths.data_root.resolve()).encode("utf-8")).hexdigest()[:12]


def call_log_path(paths: StoragePaths) -> Path:
    return paths.cache_root / f"runtime_calls_{_instance_tag(paths)}.jsonl"


def is_call_log_enabled(paths: StoragePaths) -> bool:
    raw = load_raw_config(paths)
    sub = raw.get(RUNTIME_LOG_CONFIG_KEY)
    return isinstance(sub, dict) and bool(sub.get("enabled", False))


def set_call_log_enabled(paths: StoragePaths, enabled: bool) -> dict[str, Any]:
    from .fsutil import atomic_write_json, file_lock

    paths.data_root.mkdir(parents=True, exist_ok=True)
    with file_lock(paths.data_root / "config.lock"):
        raw = load_raw_config(paths)
        raw[RUNTIME_LOG_CONFIG_KEY] = {"enabled": bool(enabled), "max_entries": MAX_CALL_LOG_ENTRIES}
        atomic_write_json(paths.config_file, raw)
    return {"ok": True, "enabled": bool(enabled), "max_entries": MAX_CALL_LOG_ENTRIES}


def _clean_token(val: Any, max_len: int = 64) -> str:
    s = str(val or "").strip()[:max_len]
    return s if _SAFE_ENUM_RE.match(s) else "redacted"


def record_runtime_call(
    paths: StoragePaths,
    *,
    component: str,
    action: str,
    backend: str = "",
    model_kind: str = "",
    status: str = "ok",
    elapsed_ms: float | None = None,
    error_kind: str = "",
    result_chars: int | None = None,
    usage_total_tokens: int | None = None,
    read_only: bool = False,
) -> bool:
    """Append one minimal metadata record ONLY when `runtime_log.enabled=true` and writable."""
    if read_only or not paths.data_root.is_dir() or not is_call_log_enabled(paths):
        return False
    rec: dict[str, Any] = {
        "ts": _now_iso(),
        "inst": _instance_tag(paths)[:12],
        "component": _clean_token(component, 32),
        "action": _clean_token(action, 32),
        "backend": _clean_token(backend, 32),
        "model_kind": _clean_token(model_kind, 24),
        "status": _clean_token(status, 24),
    }
    if elapsed_ms is not None:
        rec["elapsed_ms"] = round(max(0.0, float(elapsed_ms)), 1)
    if error_kind:
        rec["error_kind"] = _clean_token(error_kind, 48)
    if result_chars is not None and result_chars >= 0:
        rec["result_chars"] = int(result_chars)
    if usage_total_tokens is not None and usage_total_tokens >= 0:
        rec["total_tokens"] = int(usage_total_tokens)
    try:
        lp = call_log_path(paths)
        lp.parent.mkdir(parents=True, exist_ok=True)
        existing: list[str] = []
        if lp.is_file():
            existing = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_CALL_LOG_ENTRIES + 1 :]
        existing.append(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
        tmp = lp.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(existing) + "\n", encoding="utf-8")
        tmp.replace(lp)
        return True
    except OSError:
        return False


def read_runtime_calls(paths: StoragePaths, *, limit: int = 40) -> dict[str, Any]:
    """Read-only view of optional recent invocation history (never creates files)."""
    enabled = is_call_log_enabled(paths)
    lp = call_log_path(paths)
    if not lp.is_file():
        return {
            "enabled": enabled,
            "available": False,
            "reason": "disabled_by_default" if not enabled else "no_calls_recorded_yet",
            "count": 0,
            "items": [],
        }
    try:
        lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"enabled": enabled, "available": False, "reason": "read_error", "count": 0, "items": []}
    items: list[dict[str, Any]] = []
    for ln in reversed(lines[-max(1, min(MAX_CALL_LOG_ENTRIES, int(limit))) :]):
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                items.append(obj)
        except json.JSONDecodeError:
            continue
    return {
        "enabled": enabled,
        "available": True,
        "reason": "" if enabled else "history_retained_logging_now_disabled",
        "count": len(items),
        "items": items,
    }


def _safe_backup_summary(paths: StoragePaths) -> dict[str, Any]:
    if not paths.backups_dir.is_dir():
        return {"count": 0, "latest_name": None, "latest_at": None, "latest_size_bytes": 0, "verified_by_check": False}
    try:
        zips = sorted(
            (p for p in paths.backups_dir.iterdir() if p.is_file() and p.suffix.lower() == ".zip"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return {"count": 0, "latest_name": None, "latest_at": None, "latest_size_bytes": 0, "verified_by_check": False}
    if not zips:
        return {"count": 0, "latest_name": None, "latest_at": None, "latest_size_bytes": 0, "verified_by_check": False}
    st = zips[0].stat()
    dt_s = _dt.datetime.fromtimestamp(st.st_mtime, tz=_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "count": len(zips),
        "latest_name": zips[0].name,
        "latest_at": dt_s,
        "latest_size_bytes": int(st.st_size),
        "verified_by_check": False,  # Existence alone is never claimed as verified restore integrity.
    }


def _safe_knowledge_counts(paths: StoragePaths, graph_id: str | None) -> dict[str, Any]:
    out = {
        "available": False,
        "formal": 0,
        "candidate": 0,
        "correction": 0,
        "stale": 0,
        "topics": 0,
        "needs_review": 0,
    }
    if not graph_id or not paths.state_db.is_file():
        return out
    conn = None
    try:
        conn = sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
        out["available"] = True
        rows = conn.execute(
            "SELECT kind, status, COUNT(*) FROM knowledge_items WHERE graph_id = ? GROUP BY kind, status",
            (graph_id,),
        ).fetchall()
        for kind, st, cnt in rows:
            ks = str(kind or "")
            ss = str(st or "")
            n = int(cnt or 0)
            if ss == "active":
                if ks == "manual_correction":
                    out["correction"] += n
                elif ks in ("candidate", "ai_inference"):
                    out["candidate"] += n
                else:
                    out["formal"] += n
            elif ss == "stale":
                out["stale"] += n
        # Add legacy page-level manual_corrections table rows (schema has `isolated`, no `status`)
        try:
            c_row = conn.execute(
                "SELECT COUNT(*) FROM manual_corrections WHERE graph_id = ? AND isolated = 0",
                (graph_id,),
            ).fetchone()
            out["correction"] += int(c_row[0]) if c_row else 0
        except sqlite3.DatabaseError:
            pass
        t_row = conn.execute(
            "SELECT COUNT(DISTINCT topic) FROM knowledge_items WHERE graph_id = ? AND status = 'active'",
            (graph_id,),
        ).fetchone()
        out["topics"] = int(t_row[0]) if t_row else 0
        out["needs_review"] = out["stale"]
    except sqlite3.DatabaseError:
        out["available"] = False
    finally:
        if conn is not None:
            conn.close()
    return out


def _safe_tasks_summary(paths: StoragePaths, graph_id: str | None) -> dict[str, Any]:
    if not graph_id or not paths.data_root.is_dir():
        return {"count": 0, "active_count": 0, "paused_count": 0, "items": []}
    raw_tasks = list_checkpoints(paths, graph_id=graph_id)
    items: list[dict[str, Any]] = []
    active_n = 0
    paused_n = 0
    for tk in raw_tasks[:30]:
        st = str(tk.get("status") or "unknown")
        if st == "paused":
            paused_n += 1
        elif st in ("active", "in_progress"):
            active_n += 1
        # Never leak restricted free text — rely on checkpoints' own redaction flags!
        restricted = bool(tk.get("restricted_free_text"))
        items.append({
            "task_id": str(tk.get("task_id") or ""),
            "status": st,
            "topic": "" if restricted else str(tk.get("topic") or "")[:64],
            "goal": "" if restricted else str(tk.get("goal") or "")[:120],
            "pause_reason": "" if restricted else str(tk.get("pause_reason") or "")[:80],
            "updated_at": str(tk.get("updated_at") or ""),
            "pending_count": int(tk.get("pending_count") or 0),
            "restricted": restricted,
        })
    return {
        "count": len(raw_tasks),
        "active_count": active_n,
        "paused_count": paused_n,
        "items": items,
    }


def _short_path(p: Path) -> str:
    parts = p.parts
    if len(parts) <= 2:
        return p.name or str(p)
    return f"…/{parts[-2]}/{parts[-1]}"


def _extract_last_call_map(calls_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for it in calls_data.get("items") or []:
        comp = str(it.get("component") or "")
        if comp and comp not in seen:
            seen[comp] = it
    return seen


def collect_runtime_status(
    paths: StoragePaths,
    *,
    graph_arg: str | None = None,
    session_ro: bool = False,
    deep_probe: bool = False,
    source_label: str = "default_bootstrap",
    calls_limit: int = 40,
) -> dict[str, Any]:
    """Build single authoritative, read-only status snapshot (zero writes, zero LLM calls)."""
    env = inspect_env_state(paths)
    inst_id = env.get("instance_id")
    reg = load_vault_registry()
    import os as _os
    norm_dr = _os.path.normcase(str(paths.data_root.resolve()))
    alias = next(
        (k for k, v in reg.items() if _os.path.normcase(str(Path(_os.path.expandvars(v)).expanduser().resolve())) == norm_dr),
        None,
    )

    glist = list_graphs(paths)
    active_graph = None
    if graph_arg:
        active_graph = next((g for g in glist if g.get("name") == graph_arg or g.get("graph_id") == graph_arg), None)
    if active_graph is None:
        active_graph = next((g for g in glist if g.get("is_default")), glist[0] if glist else None)
    gid = str(active_graph["graph_id"]) if (active_graph and active_graph.get("graph_id")) else None

    # Knowledge, tasks, backups, rules, relation index
    k_counts = _safe_knowledge_counts(paths, gid)
    tasks_sum = _safe_tasks_summary(paths, gid)
    backup_sum = _safe_backup_summary(paths)
    calls_data = read_runtime_calls(paths, limit=calls_limit)
    last_calls = _extract_last_call_map(calls_data)

    rules_status = "not_configured"
    rel_index_info: dict[str, Any] = {"mode": "unknown", "built": False, "status": "unknown"}
    if gid and paths.state_db.is_file():
        try:
            r_obj, r_st = load_persisted_rules_checked(paths.data_root, gid)
            if r_st == "rules_unreadable":
                rules_status = "unreadable"
            elif r_st == "missing":
                rules_status = "missing_unexpectedly"
            elif r_obj is not None:
                rules_status = "ok"
            pol = load_relation_policy(paths, gid)
            rst = get_relation_index_status(paths, gid, rules=r_obj, policy=pol)
            r_exists = bool(rst.get("exists"))
            r_raw_st = str(rst.get("status") or ("not_built" if not r_exists else "unknown"))
            rel_index_info = {
                "mode": str(rst.get("index_mode") or pol.index_mode),
                "built": r_exists and r_raw_st != "corrupt",
                "status": r_raw_st if r_exists else "not_built",
            }
        except Exception:
            rules_status = "check_error"
            rel_index_info = {"mode": "unknown", "built": False, "status": "check_error"}

    # Semantic model (BGE-M3)
    sem_raw = get_semantic_status(paths, gid)
    sem_st = str(sem_raw.get("semantic_status") or "disabled")
    sem_installed = sem_st in ("ready", "idle", "loaded", "needs_sync", "available", "installed")
    sem_ready = bool(sem_raw.get("runtime_ready") or sem_st in ("ready", "idle", "loaded"))
    sem_lc = last_calls.get("semantic") or last_calls.get("bge_m3")

    # Local LLM
    llm_cfg = load_local_llm_config(paths)
    llm_hl = load_llm_health(paths)
    llm_lc = last_calls.get("local_llm")
    llm_degraded = bool(llm_hl.get("breaker_open") or (llm_hl.get("checked") and llm_hl.get("last_result") == "error"))
    llm_avail: bool | None = None
    if not llm_cfg["configured"]:
        llm_avail = False
    elif llm_hl.get("breaker_open"):
        llm_avail = False
    elif llm_hl.get("checked"):
        llm_avail = llm_hl.get("last_result") == "ok"

    # External tools (dynamic, honest about unconfigured/unprobed tools)
    raw_tools = probe_tools(paths, deep=deep_probe)
    tool_entries: list[dict[str, Any]] = []
    tool_purposes = {
        "tine": ("Optional Logseq/Tine CLI reader", "可选 Logseq/Tine 只读 CLI"),
        "caelune": ("Optional academic/PDF CLI", "可选文献/PDF 只读 CLI"),
        "lindy_engine": ("Optional quantitative research engine", "可选量化研究引擎"),
        "quickkv": ("Optional structured KV catalog", "可选结构化 KV 目录工具"),
    }
    for tname, tinfo in raw_tools.items():
        if not isinstance(tinfo, dict):
            continue
        t_lc = last_calls.get(tname)
        caps = tinfo.get("capabilities") if isinstance(tinfo.get("capabilities"), dict) else {}
        t_checked = bool(deep_probe or caps)
        t_degraded = bool(caps.get("doctor_status") == "timeout" and caps.get("read_available"))
        t_deg_reason = "doctor_timeout_refs_ok" if t_degraded else (str(tinfo.get("note") or "")[:64] if tinfo.get("configured") and not tinfo.get("available") else "")
        p_en, p_zh = tool_purposes.get(tname, ("Optional external tool", "可选外置工具"))
        tool_entries.append({
            "name": tname,
            "purpose_en": p_en,
            "purpose_zh": p_zh,
            "configured": bool(tinfo.get("configured")),
            "enabled": bool(tinfo.get("configured")),
            "installed": bool(tinfo.get("available")),
            "checked": t_checked,
            "last_check_result": ("ok" if tinfo.get("functional") else ("degraded" if t_degraded else ("error" if t_checked and not tinfo.get("available") else "unchecked"))),
            "available": bool(caps.get("read_available")) if caps else (bool(tinfo.get("available")) if tinfo.get("configured") else False),
            "last_called": t_lc.get("ts") if t_lc else None,
            "last_call_ok": (t_lc.get("status") == "ok") if t_lc else None,
            "degraded": t_degraded,
            "degraded_reason": t_deg_reason,
        })

    # Optional visual capture presence (read-only file check, never probes desktop windows!)
    wc_exists = (Path(__file__).resolve().parent.parent / "tools" / "window_capture" / "cli.py").is_file()
    tool_entries.append({
        "name": "window_capture",
        "purpose_en": "Optional background window screenshot tool",
        "purpose_zh": "可选后台窗口视觉捕获工具",
        "configured": wc_exists,
        "enabled": wc_exists,
        "installed": wc_exists,
        "checked": False,
        "last_check_result": "unchecked",
        "available": None,  # Never claim live OS window access without probing
        "last_called": (last_calls.get("window_capture") or {}).get("ts"),
        "last_call_ok": ((last_calls.get("window_capture") or {}).get("status") == "ok") if last_calls.get("window_capture") else None,
        "degraded": False,
        "degraded_reason": "",
    })

    # Overall health & actionable issues
    issues: list[dict[str, str]] = []
    env_st = str(env.get("env_state") or "unknown")
    if env_st == "db_corrupt":
        issues.append({"severity": "error", "code": "db_corrupt", "msg_en": "state.db failed integrity header check.", "msg_zh": "state.db 文件头校验失败，请勿覆盖并检查备份。"})
    elif env_st in ("missing_dir", "empty_dir", "config_only_no_db"):
        issues.append({"severity": "info", "code": env_st, "msg_en": "Vault is not initialized yet.", "msg_zh": "当前知识库尚未初始化。"})
    elif env_st == "unverified_restore":
        issues.append({"severity": "warning", "code": "unverified_restore", "msg_en": "Restored graph binding requires verification.", "msg_zh": "恢复后的图谱绑定尚待核验。"})
    if rules_status in ("unreadable", "missing_unexpectedly"):
        issues.append({"severity": "error", "code": f"rules_{rules_status}", "msg_en": f"Scope rules status: {rules_status}", "msg_zh": f"权限规则异常：{rules_status}"})
    if llm_cfg["enabled"] and llm_hl.get("breaker_open"):
        issues.append({"severity": "warning", "code": "llm_breaker_open", "msg_en": "Local LLM circuit breaker active (fallback enabled).", "msg_zh": "本地语言模型暂不可用，已触发冷却保护并自动降级。"})
    if k_counts["stale"] > 0:
        issues.append({"severity": "info", "code": "stale_knowledge", "msg_en": f"{k_counts['stale']} stale item(s) need review.", "msg_zh": f"有 {k_counts['stale']} 条过期知识待复核。"})

    if any(i["severity"] == "error" for i in issues):
        health = "error"
    elif any(i["severity"] == "warning" for i in issues):
        health = "warning"
    elif not env.get("initialized"):
        health = "uninitialized"
    else:
        health = "healthy"

    # Effective retrieval combo label (static capability snapshot, clearly separate from per-call!)
    eff_mode = resolve_retrieval_mode(semantic_used=sem_ready, llm_used=bool(llm_cfg["enabled"] and not llm_hl.get("breaker_open")))

    return {
        "schema": "lindy.runtime_status/1",
        "generated_at": _now_iso(),
        "health": health,
        "vault": {
            "alias": alias or paths.data_root.name,
            "instance_id": inst_id or "",
            "instance_short": (inst_id[:8] if inst_id else "uninit"),
            "source": source_label,
            "access_mode": "session_readonly" if session_ro else "read_write",
            "initialized": bool(env.get("initialized")),
            "env_state": env_st,
            "isolation_ok": bool(source_label != "conflict"),
            "data_root_display": _short_path(paths.data_root),
            "cache_root_display": _short_path(paths.cache_root),
            "graph_name": str(active_graph.get("name") or "") if active_graph else "",
            "graph_count": len(glist),
            "binding_verified": bool(active_graph.get("binding_verified", True)) if active_graph else False,
        },
        "knowledge": k_counts,
        "models": {
            "effective_mode": eff_mode,
            "core_retrieval": {
                "configured": True,
                "enabled": True,
                "installed": True,
                "checked": bool(env.get("initialized")),
                "last_check_result": env_st,
                "available": env_st != "db_corrupt",
                "last_called": (last_calls.get("core") or {}).get("ts"),
                "last_call_ok": ((last_calls.get("core") or {}).get("status") == "ok") if last_calls.get("core") else None,
                "degraded": False,
                "degraded_reason": "",
            },
            "bge_m3": {
                "configured": sem_st != "disabled",
                "enabled": sem_st not in ("disabled", "not_installed"),
                "installed": sem_installed,
                "checked": sem_raw.get("runtime_ready") is not None,
                "last_check_result": sem_st,
                "available": sem_ready,
                "active_model": str(sem_raw.get("active_model") or "") if sem_raw.get("active_model") else "",
                "last_called": sem_lc.get("ts") if sem_lc else None,
                "last_call_ok": (sem_lc.get("status") == "ok") if sem_lc else None,
                "degraded": False,
                "degraded_reason": "",
            },
            "local_llm": {
                "configured": bool(llm_cfg["configured"]),
                "enabled": bool(llm_cfg["enabled"]),
                "mode": str(llm_cfg["mode"]),
                "installed": None,  # External loopback service; never assert installed without live probe
                "checked": bool(llm_hl.get("checked")),
                "last_check_result": str(llm_hl.get("last_result") or "unknown"),
                "available": llm_avail,
                "model": str(llm_cfg["model"] or ""),
                "endpoint_kind": "loopback" if llm_cfg["configured"] else "",
                "breaker_open": bool(llm_hl.get("breaker_open")),
                "consecutive_failures": int(llm_hl.get("consecutive_failures") or 0),
                "last_called": llm_lc.get("ts") if llm_lc else None,
                "last_call_ok": (llm_lc.get("status") == "ok") if llm_lc else None,
                "degraded": llm_degraded,
                "degraded_reason": str(llm_hl.get("last_error") or "") if llm_degraded else "",
            },
        },
        "tools": tool_entries,
        "tasks": tasks_sum,
        "calls": calls_data,
        "maintenance": {
            "app_version": __version__,
            "schema_version": __schema_version__,
            "db_state": env_st,
            "rules_status": rules_status,
            "relation_index": rel_index_info,
            "backup": backup_sum,
            "call_log_enabled": is_call_log_enabled(paths),
        },
        "issues": issues,
    }


def format_status_summary(status: dict[str, Any], *, lang: str = "zh-CN") -> str:
    """Compact (~100-200 token) plain-text/Markdown summary for chat windows."""
    v = status["vault"]
    k = status["knowledge"]
    m = status["models"]
    t = status["tasks"]
    maint = status["maintenance"]
    zh = str(lang).lower().startswith("zh")
    if zh:
        lines = [
            f"林迪助手 v{maint['app_version']} · 状态：{status['health']} · 知识库：{v['alias']} ({v['instance_short']}) · 模式：{v['access_mode']}",
            f"知识：正式 {k['formal']} / 候选 {k['candidate']} / 纠偏 {k['correction']} / 主题 {k['topics']} / 待复核 {k['needs_review']}",
            f"检索：{m['effective_mode']}（BGE-M3: {m['bge_m3']['last_check_result']}；本地 LLM: {m['local_llm']['mode']}/{m['local_llm']['last_check_result']}）",
            f"任务：共 {t['count']}（进行中 {t['active_count']}，暂停 {t['paused_count']}） · 关系索引：{maint['relation_index']['mode']}/{maint['relation_index']['status']} · 备份：{maint['backup']['count']} 份",
        ]
        if status["issues"]:
            lines.append("提醒：" + "；".join(i["msg_zh"] for i in status["issues"][:3]))
        return "\n".join(lines)
    lines = [
        f"Lindy Assistant v{maint['app_version']} · health: {status['health']} · vault: {v['alias']} ({v['instance_short']}) · mode: {v['access_mode']}",
        f"Knowledge: {k['formal']} formal / {k['candidate']} candidate / {k['correction']} correction / {k['topics']} topics / {k['needs_review']} stale",
        f"Retrieval: {m['effective_mode']} (BGE-M3: {m['bge_m3']['last_check_result']}; local LLM: {m['local_llm']['mode']}/{m['local_llm']['last_check_result']})",
        f"Tasks: {t['count']} ({t['active_count']} active, {t['paused_count']} paused) · index: {maint['relation_index']['mode']}/{maint['relation_index']['status']} · backups: {maint['backup']['count']}",
    ]
    if status["issues"]:
        lines.append("Notes: " + "; ".join(i["msg_en"] for i in status["issues"][:3]))
    return "\n".join(lines)
