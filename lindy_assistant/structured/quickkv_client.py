"""Read-only, draft-safe QuickKV composition adapter with local catalog caching.

Safety rules:
- Always invokes QuickKV with `--read-only --json` and optional `QKV_READ_ONLY=1`
  / `QKV_DATA_ROOT` / `QKV_MODE=offline` so desktop drafts are NEVER touched.
- Caches a compact catalog snapshot with SHA-256 digest and version diffing so
  changed/renamed/removed terms are never silently equated with old definitions.
- Filters candidates locally; never dumps the entire glossary into model context.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ..adapters.quickkv import validate_qkv_isolation, verify_qkv_response_root
from ..backup import _scan_text_for_secrets
from ..fsutil import atomic_write_json, file_lock


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


@dataclass
class QuickKVCatalogCache:
    available: bool = False
    catalog_digest: str = ""
    previous_digest: str = ""
    updated_at: str = ""
    version: str = ""
    groups: list[dict[str, Any]] = field(default_factory=list)
    modules: list[dict[str, Any]] = field(default_factory=list)
    diff: dict[str, Any] = field(default_factory=dict)
    warning: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run_qkv_ro(
    qkv_exe: Path | None,
    args: list[str],
    *,
    data_root: str = "",
    mode: str = "offline",
    timeout_seconds: float = 6.0,
    stdin_text: str | None = None,
) -> tuple[bool, dict[str, Any] | None, str]:
    if qkv_exe is None or not qkv_exe.exists():
        return False, None, "quickkv_unavailable"
    resolved_root, validated_mode, iso_err = validate_qkv_isolation(data_root=data_root, mode=mode or None)
    if iso_err is not None:
        return False, None, iso_err
    env = os.environ.copy()
    env["QKV_READ_ONLY"] = "1"
    if validated_mode is not None:
        env["QKV_MODE"] = validated_mode
    if resolved_root is not None:
        env["QKV_DATA_ROOT"] = resolved_root

    cmd = [str(qkv_exe), "--read-only", "--json"]
    if resolved_root is not None:
        cmd.extend(["--data-root", resolved_root])
    if validated_mode is not None:
        cmd.extend(["--mode", validated_mode])
    cmd.extend(args)

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        try:
            out, err = proc.communicate(input=stdin_text, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            return False, None, "quickkv_timeout"
    except OSError as exc:
        return False, None, f"quickkv_os_error:{exc.__class__.__name__}"

    parsed: dict[str, Any] | None = None
    if out.strip():
        try:
            obj = json.loads(out)
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            parsed = None
    ok = proc.returncode == 0 and isinstance(parsed, dict) and bool(parsed.get("ok", True))
    if not ok:
        reason = ""
        if isinstance(parsed, dict):
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict):
                reason = str(err_obj.get("code") or err_obj.get("message") or "")
        return False, parsed, reason or (err.strip()[:160] or f"rc={proc.returncode}")
    if resolved_root is not None and isinstance(parsed, dict) and "profile" in parsed:
        if not verify_qkv_response_root(parsed, resolved_root):
            return False, None, "quickkv_data_root_mismatch"
    return True, parsed, ""


def _cache_file(ext_dir: Path) -> Path:
    return ext_dir / "qkv_catalog_cache.json"


def _group_options_detailed(group: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract real QuickKV Option fields (`text`, `id`, `definition`, `criteria`, `counterexample`, etc.)."""
    opts: list[dict[str, Any]] = []
    for opt in group.get("options", []) or []:
        if isinstance(opt, dict):
            text = str(opt.get("text") or opt.get("value") or "").strip()
            if not text:
                continue
            opts.append({
                "id": str(opt.get("id", "")),
                "text": text,
                "parent": str(opt.get("parent", "")),
                "category": bool(opt.get("category", False)),
                "definition": str(opt.get("definition", "")),
                "criteria": str(opt.get("criteria", "")),
                "counterexample": str(opt.get("counterexample", "")),
                "pattern": str(opt.get("pattern", "")),
            })
        elif isinstance(opt, str) and opt.strip():
            opts.append({"id": "", "text": opt.strip(), "parent": "", "category": False, "definition": "", "criteria": "", "counterexample": "", "pattern": ""})
    return opts


def _group_values(group: dict[str, Any]) -> list[str]:
    return [o["text"] for o in _group_options_detailed(group) if not o["category"]]


def _compute_catalog_diff(
    old_groups: list[dict[str, Any]],
    old_modules: list[dict[str, Any]],
    new_groups: list[dict[str, Any]],
    new_modules: list[dict[str, Any]],
) -> dict[str, Any]:
    og = {str(g.get("id") or g.get("name")): g for g in old_groups if isinstance(g, dict)}
    ng = {str(g.get("id") or g.get("name")): g for g in new_groups if isinstance(g, dict)}
    om = {str(m.get("id") or m.get("name")): m for m in old_modules if isinstance(m, dict)}
    nm = {str(m.get("id") or m.get("name")): m for m in new_modules if isinstance(m, dict)}

    groups_added = sorted(set(ng) - set(og))
    groups_removed = sorted(set(og) - set(ng))
    groups_changed = sorted(
        gid for gid in (set(og) & set(ng))
        if _sha256_obj(og[gid]) != _sha256_obj(ng[gid])
    )
    groups_renamed = sorted(
        gid for gid in groups_changed
        if str(og[gid].get("name", "")) != str(ng[gid].get("name", ""))
    )
    group_member_diffs: dict[str, dict[str, Any]] = {}
    for gid in groups_changed:
        old_opts = _group_options_detailed(og[gid])
        new_opts = _group_options_detailed(ng[gid])
        old_o = {o["text"] for o in old_opts}
        new_o = {o["text"] for o in new_opts}
        role_changed = (
            str(og[gid].get("kind", "")) != str(ng[gid].get("kind", ""))
            or list(og[gid].get("prefixes") or []) != list(ng[gid].get("prefixes") or [])
            or list(og[gid].get("suffixes") or []) != list(ng[gid].get("suffixes") or [])
            or og[gid].get("numeric") != ng[gid].get("numeric")
        )
        old_defs = {o["text"]: (o["definition"], o["criteria"], o["counterexample"]) for o in old_opts}
        new_defs = {o["text"]: (o["definition"], o["criteria"], o["counterexample"]) for o in new_opts}
        semantics_changed = sorted(t for t in (old_o & new_o) if old_defs.get(t) != new_defs.get(t))
        group_member_diffs[gid] = {
            "options_added": sorted(new_o - old_o),
            "options_removed": sorted(old_o - new_o),
            "semantics_changed": semantics_changed,
            "role_or_numeric_changed": role_changed,
        }

    modules_added = sorted(set(nm) - set(om))
    modules_removed = sorted(set(om) - set(nm))
    modules_changed = sorted(
        mid for mid in (set(om) & set(nm))
        if _sha256_obj(om[mid]) != _sha256_obj(nm[mid])
    )
    module_group_diffs: dict[str, dict[str, Any]] = {}
    for mid in modules_changed:
        module_group_diffs[mid] = {
            "old_groups": list(om[mid].get("groups") or []),
            "new_groups": list(nm[mid].get("groups") or []),
        }

    return {
        "has_changes": bool(
            groups_added or groups_removed or groups_changed
            or modules_added or modules_removed or modules_changed
        ),
        "groups_added": groups_added,
        "groups_removed": groups_removed,
        "groups_changed": groups_changed,
        "groups_renamed": groups_renamed,
        "group_member_diffs": group_member_diffs,
        "modules_added": modules_added,
        "modules_removed": modules_removed,
        "modules_changed": modules_changed,
        "module_group_diffs": module_group_diffs,
    }


def load_quickkv_catalog_cache(ext_dir: Path) -> QuickKVCatalogCache:
    fp = _cache_file(ext_dir)
    if not fp.exists():
        return QuickKVCatalogCache()
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return QuickKVCatalogCache()
        return QuickKVCatalogCache(
            available=bool(raw.get("available", False)),
            catalog_digest=str(raw.get("catalog_digest", "")),
            previous_digest=str(raw.get("previous_digest", "")),
            updated_at=str(raw.get("updated_at", "")),
            version=str(raw.get("version", "")),
            groups=raw.get("groups", []) if isinstance(raw.get("groups"), list) else [],
            modules=raw.get("modules", []) if isinstance(raw.get("modules"), list) else [],
            diff=raw.get("diff", {}) if isinstance(raw.get("diff"), dict) else {},
            warning=str(raw.get("warning", "")),
        )
    except (OSError, json.JSONDecodeError):
        return QuickKVCatalogCache()


def refresh_quickkv_catalog(
    ext_dir: Path,
    qkv_exe: Path | None,
    *,
    data_root: str = "",
    mode: str = "offline",
    timeout_seconds: float = 6.0,
) -> QuickKVCatalogCache:
    prev = load_quickkv_catalog_cache(ext_dir)
    version = prev.version
    ok_g, g_obj, g_err = _run_qkv_ro(qkv_exe, ["comp", "group", "list"], data_root=data_root, mode=mode, timeout_seconds=timeout_seconds)
    ok_m, m_obj, m_err = _run_qkv_ro(qkv_exe, ["comp", "module", "list"], data_root=data_root, mode=mode, timeout_seconds=timeout_seconds)
    if not (ok_g and ok_m):
        return QuickKVCatalogCache(
            available=False,
            catalog_digest=prev.catalog_digest,
            previous_digest=prev.previous_digest,
            updated_at=prev.updated_at,
            version=version or prev.version,
            groups=prev.groups,
            modules=prev.modules,
            diff={},
            warning=g_err or m_err or "quickkv_comp_list_failed",
        )

    raw_groups = g_obj.get("data", {}).get("items", []) if isinstance(g_obj, dict) and isinstance(g_obj.get("data"), dict) else []
    raw_modules = m_obj.get("data", {}).get("items", []) if isinstance(m_obj, dict) and isinstance(m_obj.get("data"), dict) else []
    groups = [g for g in raw_groups if isinstance(g, dict)]
    modules = [m for m in raw_modules if isinstance(m, dict)]

    new_digest = _sha256_obj({"groups": groups, "modules": modules})
    diff = _compute_catalog_diff(prev.groups, prev.modules, groups, modules) if prev.catalog_digest else {
        "has_changes": bool(groups or modules),
        "groups_added": [str(g.get("id") or g.get("name")) for g in groups],
        "groups_removed": [],
        "groups_changed": [],
        "groups_renamed": [],
        "modules_added": [str(m.get("id") or m.get("name")) for m in modules],
        "modules_removed": [],
        "modules_changed": [],
    }

    cache = QuickKVCatalogCache(
        available=True,
        catalog_digest=new_digest,
        previous_digest=prev.catalog_digest,
        updated_at=_utc_now(),
        version=version,
        groups=groups,
        modules=modules,
        diff=diff,
        warning="",
    )
    ext_dir.mkdir(parents=True, exist_ok=True)
    fp = _cache_file(ext_dir)
    with file_lock(fp.with_suffix(".lock")):
        atomic_write_json(fp, cache.to_dict())
    return cache


def discover_quickkv_templates(
    qkv_exe: Path | None, *, query: str = "", template_id: str = "",
    limit: int = 12, data_root: str = "", mode: str = "offline",
) -> dict[str, Any]:
    args = ["comp", "snippet", "list", "--summary", "--limit", str(max(1, min(50, limit)))]
    if template_id:
        args.extend(["--id", template_id])
    elif query:
        args.extend(["--query", query])
    ok, result, error = _run_qkv_ro(qkv_exe, args, data_root=data_root, mode=mode)
    if not ok or not isinstance(result, dict) or not isinstance(result.get("data"), dict):
        return {"available": False, "freshness": "unavailable", "error": error or "invalid_template_response"}
    data = result["data"]
    return {
        "available": True,
        "freshness": "live_committed",
        "updated_at": _utc_now(),
        "digest": _sha256_obj(data),
        **data,
    }


def suggest_quickkv_candidates(
    cache: QuickKVCatalogCache,
    query: str,
    *,
    limit: int = 8,
) -> dict[str, Any]:
    """Locally filter relevant groups, roles, numeric rules, option hints, and modules."""
    q = query.strip().casefold()
    terms = [t for t in q.split() if t] if q else []
    group_by_id = {str(g.get("id", "")): g for g in cache.groups if isinstance(g, dict)}

    matched_groups: list[dict[str, Any]] = []
    for g in cache.groups:
        name = str(g.get("name", ""))
        gid = str(g.get("id", ""))
        kind = str(g.get("kind") or g.get("role") or "unspecified")
        opts = _group_options_detailed(g)
        selectable_opts = [o for o in opts if not o["category"]]
        values = [o["text"] for o in selectable_opts]
        hay = " ".join([name, gid, kind, *values[:30], *(o["definition"] for o in opts[:10])]).casefold()
        score = 1 if not terms else sum(
            5 if t == name.casefold() else (3 if t in name.casefold() else (1 if t in hay else 0))
            for t in terms
        )
        matched_options: list[dict[str, Any]] = []
        if terms:
            for o in selectable_opts:
                ot = o["text"].casefold()
                oh = (o["text"] + " " + o["definition"] + " " + o["criteria"]).casefold()
                oscore = 0
                for t in terms:
                    if t == ot:
                        oscore += 6
                    elif t in oh:
                        oscore += 3
                    elif len(t) >= 2:
                        shared = sum(1 for ch in set(t) if ch in ot)
                        if shared >= 1 and shared / max(1, min(len(set(t)), len(set(ot)))) >= 0.5:
                            oscore += 1
                if oscore > 0:
                    matched_options.append({"text": o["text"], "score": oscore, "definition": o["definition"]})
            matched_options.sort(key=lambda x: (-x["score"], x["text"]))
            if score == 0 and matched_options:
                score = matched_options[0]["score"]
        if score > 0:
            entry: dict[str, Any] = {
                "id": gid,
                "name": name,
                "kind": kind,
                "allowed_prefix_groups": list(g.get("prefixes") or []),
                "allowed_suffix_groups": list(g.get("suffixes") or []),
                "sample_values": values[:8],
                "categories": [o["text"] for o in opts if o["category"]][:8],
                "total_values": len(values),
                "score": score,
            }
            if matched_options:
                entry["matched_options"] = matched_options[:6]
            if isinstance(g.get("numeric"), dict):
                entry["numeric"] = g["numeric"]
            def_hints = [
                {"text": o["text"], "definition": o["definition"], "counterexample": o["counterexample"]}
                for o in selectable_opts[:5]
                if o["definition"] or o["counterexample"]
            ]
            if def_hints:
                entry["option_hints"] = def_hints
            matched_groups.append(entry)
    matched_groups.sort(key=lambda x: (-x["score"], x["name"]))

    matched_modules: list[dict[str, Any]] = []
    for m in cache.modules:
        mname = str(m.get("name", ""))
        mid = str(m.get("id", ""))
        mgroups = list(m.get("groups") or [])
        hay = (mname + " " + mid + " " + " ".join(str(group_by_id.get(g, {}).get("name", g)) for g in mgroups)).casefold()
        score = 1 if not terms else sum(3 if t in mname.casefold() else (1 if t in hay else 0) for t in terms)
        if score > 0:
            matched_modules.append({
                "id": mid,
                "name": mname,
                "groups": mgroups,
                "group_names": [str(group_by_id.get(g, {}).get("name", g)) for g in mgroups],
                "shortcut": str(m.get("shortcut", "")),
                "scope_limited": bool(m.get("scope_limited", False)),
                "score": score,
            })
    matched_modules.sort(key=lambda x: (-x["score"], x["name"]))

    return {
        "available": cache.available,
        "catalog_digest": cache.catalog_digest,
        "version": cache.version,
        "groups": matched_groups[:limit],
        "modules": matched_modules[:limit],
        "total_groups_in_catalog": len(cache.groups),
        "total_modules_in_catalog": len(cache.modules),
    }


def validate_against_catalog(
    cache: QuickKVCatalogCache,
    *,
    fields: dict[str, Any],
    module_id: str = "",
    prefix_group_ids: list[str] | None = None,
    suffix_group_ids: list[str] | None = None,
    main_group_id: str = "",
) -> dict[str, Any]:
    """Lightweight Decimal-safe pre-flight hint check against cached QuickKV catalog.

    Note: QuickKV remains the single source of truth for authoritative composition rules.
    This helper only catches obvious mismatches early and reports
    `validation_authority: "lindy_preflight_hint"`.
    """
    if not cache.available:
        return {
            "checked": False,
            "valid": None,
            "issues": [],
            "reason": "catalog_unavailable",
            "validation_authority": "none",
        }
    issues: list[str] = []
    gmap = {str(g.get("id", "")): g for g in cache.groups if isinstance(g, dict)}
    g_by_name = {str(g.get("name", "")): g for g in cache.groups if isinstance(g, dict)}
    mmap = {str(m.get("id", "")): m for m in cache.modules if isinstance(m, dict)}

    if module_id:
        mod = mmap.get(module_id)
        if mod is None:
            issues.append(f"unknown_module:{module_id}")
        elif main_group_id and mod.get("groups") and main_group_id not in mod["groups"]:
            issues.append(f"group_not_in_module:{main_group_id}@{module_id}")

    if main_group_id:
        mg = gmap.get(main_group_id)
        if mg is None:
            issues.append(f"unknown_main_group:{main_group_id}")
        else:
            allowed_pre = set(mg.get("prefixes") or [])
            allowed_suf = set(mg.get("suffixes") or [])
            for pid in (prefix_group_ids or []):
                if pid not in gmap:
                    issues.append(f"unknown_prefix_group:{pid}")
                elif allowed_pre and pid not in allowed_pre:
                    issues.append(f"prefix_not_allowed:{pid}_for_{main_group_id}")
            for sid in (suffix_group_ids or []):
                if sid not in gmap:
                    issues.append(f"unknown_suffix_group:{sid}")
                elif allowed_suf and sid not in allowed_suf:
                    issues.append(f"suffix_not_allowed:{sid}_for_{main_group_id}")

    # Exact Decimal checks matching QuickKV Numeric (empty string "" means unset!)
    for k, v in fields.items():
        grp = g_by_name.get(str(k).strip())
        if not grp or not isinstance(grp.get("numeric"), dict):
            continue
        num_spec = grp["numeric"]
        min_raw = str(num_spec.get("minimum") if num_spec.get("minimum") is not None else "").strip()
        max_raw = str(num_spec.get("maximum") if num_spec.get("maximum") is not None else "").strip()
        step_raw = str(num_spec.get("step") if num_spec.get("step") is not None else "").strip()
        if not (min_raw or max_raw or step_raw):
            continue
        raw = str(v).strip()
        unit = str(num_spec.get("unit") or "").strip()
        if unit and raw.endswith(unit):
            raw = raw[: -len(unit)].strip()
        if len(raw) > 64:
            issues.append(f"numeric_too_long:{k}")
            continue
        try:
            dval = Decimal(raw)
            if not dval.is_finite():
                issues.append(f"numeric_invalid:{k}={v}")
                continue
            dmin = Decimal(min_raw) if min_raw else None
            dmax = Decimal(max_raw) if max_raw else None
            dstep = Decimal(step_raw) if step_raw else None
        except InvalidOperation:
            issues.append(f"numeric_invalid:{k}={v}")
            continue
        if dmin is not None and dval < dmin:
            issues.append(f"numeric_below_min:{k}={dval}<{dmin}")
        if dmax is not None and dval > dmax:
            issues.append(f"numeric_above_max:{k}={dval}>{dmax}")
        if dstep is not None:
            if dstep <= 0 or (dval - (dmin or Decimal(0))) % dstep != 0:
                issues.append(f"numeric_step_mismatch:{k}={dval},step={dstep}")

    return {
        "checked": True,
        "valid": len(issues) == 0,
        "issues": issues,
        "catalog_digest": cache.catalog_digest,
        "validation_authority": "lindy_preflight_hint",
    }


def render_hierarchical_lines(
    fields: dict[str, Any],
    *,
    main_term: str = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    note: str = "",
    children: list[dict[str, Any]] | None = None,
    depth: int = 0,
    separator: str = "：",
) -> list[str]:
    """Losslessly render flat or nested multi-level outline records (preserves O000/O001/O002!)."""
    indent = "  " * depth
    head = render_kv_line(
        fields,
        main_term=main_term,
        prefixes=prefixes,
        suffixes=suffixes,
        note=note,
        separator=separator,
    )
    out = [indent + ln for ln in head] if head else ([f"{indent}- {_collapse_single_line(main_term)}"] if main_term.strip() else [])
    if not out and children:
        out = [f"{indent}- 记录"]
    for child in (children or []):
        if not isinstance(child, dict):
            continue
        out.extend(
            render_hierarchical_lines(
                child.get("fields") or {},
                main_term=str(child.get("main_term") or ""),
                prefixes=list(child.get("prefixes") or []),
                suffixes=list(child.get("suffixes") or []),
                note=str(child.get("note") or ""),
                children=child.get("children") or [],
                depth=depth + 1,
                separator=separator,
            )
        )
    return out


def _collapse_single_line(val: str) -> str:
    """Collapse newlines/CRs into spaces so field values cannot inject outline bullets or properties."""
    return " ".join(val.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


_TIME_PREFIX_RE = re.compile(r"^(?:[A-Z]时间-|L[1-6]-)")
_TIME_PREFIX_ANY_RE = re.compile(r"(?:[A-Z]时间-|L[1-6]-)")
_TIME_TOKEN_WITH_STAMP_RE = re.compile(r"^((?:[A-Z]时间-|L[1-6]-)(?:[0-9]{2,8}(?:[:：-][0-9]{2,4})?\s+)?)")


def _split_leading_time_prefix(text: str) -> tuple[str, str]:
    """Return `(leading_time_prefix, remainder)` if `text` starts with a standard engine time prefix."""
    m = _TIME_TOKEN_WITH_STAMP_RE.match(text)
    if not m:
        return "", text
    lead = m.group(1)
    return lead, text[len(lead):]


def _contains_time_prefix(text: str) -> bool:
    return bool(_TIME_PREFIX_ANY_RE.search(text))


def _render_token_text(spec: Any, *, field_label: str = "token") -> tuple[str, dict[str, Any] | None]:
    """Render a plain string or structured token spec using QuickKV native `Token.render` syntax (`+` / `-`).

    Never glues prefixes/main/suffixes into an unseparated flat string!
    """
    if isinstance(spec, str):
        txt = _collapse_single_line(spec)
        return txt, None
    if isinstance(spec, dict) and ("main" in spec or "prefixes" in spec or "suffixes" in spec):
        def _choice_text(raw: Any) -> str:
            if isinstance(raw, dict):
                return _collapse_single_line(str(raw.get("text") if raw.get("text") is not None else raw.get("value", "")))
            return _collapse_single_line(str(raw or ""))

        main_txt = _choice_text(spec.get("main"))
        if not main_txt:
            raise ValueError(f"empty_token_main:{field_label}")
        pres = [_choice_text(p) for p in (spec.get("prefixes") or []) if _choice_text(p)]
        sufs = [_choice_text(s) for s in (spec.get("suffixes") or []) if _choice_text(s)]
        literal = "+".join(part for part in ("-".join(pres), main_txt, "-".join(sufs)) if part)
        return literal, {
            "path": field_label,
            "literal": literal,
            "main": main_txt,
            "prefixes": pres,
            "suffixes": sufs,
            "has_roles": bool(pres or sufs or (isinstance(spec.get("main"), dict) and spec["main"].get("group_id"))),
        }
    if isinstance(spec, dict) and ("text" in spec or "value" in spec):
        txt = _collapse_single_line(str(spec.get("text") if spec.get("text") is not None else spec.get("value", "")))
        return txt, (
            {"path": field_label, "literal": txt, "main": txt, "prefixes": [], "suffixes": [], "has_roles": True}
            if spec.get("group_id") or spec.get("option_id")
            else None
        )
    txt = _collapse_single_line(str(spec))
    return txt, None


def _render_native_head(
    *,
    main_term: str = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    time_prefix: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """Render node head preserving time prefix separately and using native `+`/`-` for business roles."""
    clean_prefixes = [_collapse_single_line(str(p)) for p in (prefixes or []) if _collapse_single_line(str(p))]
    clean_main = _collapse_single_line(main_term)
    clean_suffixes = [_collapse_single_line(str(s)) for s in (suffixes or []) if _collapse_single_line(str(s))]
    explicit_tp = _collapse_single_line(time_prefix)

    mt_tp, mt_rest = _split_leading_time_prefix(clean_main) if clean_main else ("", "")
    tp_prefix_hits = [i for i, p in enumerate(clean_prefixes) if _contains_time_prefix(p)]

    if (explicit_tp and mt_tp) or (explicit_tp and tp_prefix_hits) or (mt_tp and tp_prefix_hits):
        raise ValueError(
            "conflicting_time_prefixes: keep only one unambiguous time prefix at the start"
        )
    if not mt_tp and tp_prefix_hits:
        if tp_prefix_hits != [0] or not _TIME_PREFIX_RE.match(clean_prefixes[0]):
            raise ValueError(
                "ambiguous_time_prefix_position: time prefix must be at the very start of the term; "
                "refusing to emit a prefix that would break engine period parsing"
            )
        # Extract leading time prefix from prefixes[0] so business modifiers stay `+`/`-` separated
        explicit_tp = clean_prefixes.pop(0)

    lead_tp = explicit_tp or mt_tp
    body_main = mt_rest.strip() if mt_tp else clean_main

    expected_tokens: list[dict[str, Any]] = []
    if body_main:
        tok_lit, tok_meta = _render_token_text(
            {"main": body_main, "prefixes": clean_prefixes, "suffixes": clean_suffixes},
            field_label="head",
        )
        if tok_meta and tok_meta["has_roles"]:
            expected_tokens.append(tok_meta)
    elif clean_prefixes or clean_suffixes:
        raise ValueError("prefixes_or_suffixes_require_main_term")
    else:
        tok_lit = ""

    parts = [p for p in (lead_tp.strip(), tok_lit) if p]
    return " ".join(parts), expected_tokens


def render_kv_line(
    fields: dict[str, Any] | list[dict[str, Any]],
    *,
    main_term: str = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    time_prefix: str = "",
    note: str = "",
    separator: str = "：",
) -> list[str]:
    """Deterministically format structured fields using native QuickKV syntax (`+`/`-`, `、`).

    - Uses QuickKV native `Token.render` delimiters (`-` between modifiers, `+` between roles).
    - Uses native `、` between multiple values (NEVER ` / `, preserving `/` in paths/URLs!).
    - Accepts either a `dict` or ordered list of `{"key": ..., "values": [...]}` pairs
      (supporting combination-token keys, combination-token values, and duplicate keys).
    - Keeps time prefixes (`A时间-`..`Z时间-`, `L1-`..`L6-`) separated at the very front.
    """
    head_str, _ = _render_native_head(
        main_term=main_term, prefixes=prefixes, suffixes=suffixes, time_prefix=time_prefix,
    )
    kv_parts: list[str] = []
    items: list[tuple[Any, list[Any]]] = []
    if isinstance(fields, dict):
        for k, v in fields.items():
            items.append((k, v if isinstance(v, list) else ([v] if v is not None else [])))
    elif isinstance(fields, list):
        for idx, fobj in enumerate(fields):
            if not isinstance(fobj, dict) or "key" not in fobj:
                raise ValueError(f"invalid_ordered_field:{idx}")
            raw_v = fobj.get("values")
            if raw_v is None:
                vlist = [fobj["value"]] if "value" in fobj and fobj["value"] is not None else []
            elif isinstance(raw_v, list):
                vlist = raw_v
            else:
                vlist = [raw_v]
            items.append((fobj["key"], vlist))
    else:
        raise ValueError("fields_must_be_dict_or_list")

    for idx, (k_spec, v_list) in enumerate(items):
        ks, _ = _render_token_text(k_spec, field_label=f"fields[{idx}].key")
        if not ks:
            continue
        rendered_vals: list[str] = []
        for vidx, x in enumerate(v_list):
            if x is None:
                continue
            if isinstance(x, bool):
                rendered_vals.append("是" if x else "否")
            else:
                vx, _ = _render_token_text(x, field_label=f"fields[{idx}].values[{vidx}]")
                if vx != "":
                    rendered_vals.append(vx)
        if rendered_vals:
            kv_parts.append(f"{ks}{separator}{'、'.join(rendered_vals)}")
    note_clean = _collapse_single_line(note)
    if note_clean:
        kv_parts.append(f"说明{separator}{note_clean}")

    chunks: list[str] = []
    if head_str:
        chunks.append(head_str)
    chunks.extend(kv_parts)
    if not chunks:
        return []
    return ["- " + " ".join(chunks)]


def render_hierarchical_lines_with_meta(
    fields: dict[str, Any] | list[dict[str, Any]],
    *,
    main_term: str = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    time_prefix: str = "",
    note: str = "",
    children: list[dict[str, Any]] | None = None,
    event_id: str = "",
    depth: int = 0,
    separator: str = "：",
    path_prefix: str = "nodes[0]",
) -> tuple[list[str], list[dict[str, Any]]]:
    """Losslessly render arbitrary-depth outline nodes + collect expected native tokens for verification."""
    indent = "  " * depth
    head_str, exp_tokens = _render_native_head(
        main_term=main_term, prefixes=prefixes, suffixes=suffixes, time_prefix=time_prefix,
    )
    for t in exp_tokens:
        t["path"] = f"{path_prefix}.{t['path']}"

    # Collect field-level expected combination tokens as well
    items: list[tuple[Any, list[Any]]] = []
    if isinstance(fields, dict):
        for k, v in fields.items():
            items.append((k, v if isinstance(v, list) else ([v] if v is not None else [])))
    elif isinstance(fields, list):
        for idx, fobj in enumerate(fields):
            if not isinstance(fobj, dict) or "key" not in fobj:
                raise ValueError(f"invalid_ordered_field:{path_prefix}.fields[{idx}]")
            raw_v = fobj.get("values")
            if raw_v is None:
                vlist = [fobj["value"]] if "value" in fobj and fobj["value"] is not None else []
            elif isinstance(raw_v, list):
                vlist = raw_v
            else:
                vlist = [raw_v]
            items.append((fobj["key"], vlist))
    for fidx, (k_spec, v_list) in enumerate(items):
        _, km = _render_token_text(k_spec, field_label=f"{path_prefix}.fields[{fidx}].key")
        if km and km["has_roles"]:
            exp_tokens.append(km)
        elif isinstance(k_spec, str) and ("+" in k_spec or "-" in k_spec) and not k_spec.startswith(("http", "/")):
            # Track pre-formatted combination key strings if explicitly delimited
            if re.search(r"[^\s+]+[+][^\s+]+", k_spec):
                exp_tokens.append({"path": f"{path_prefix}.fields[{fidx}].key", "literal": k_spec.strip(), "has_roles": True})
        for vidx, v_spec in enumerate(v_list):
            if v_spec is None or isinstance(v_spec, bool):
                continue
            _, vm = _render_token_text(v_spec, field_label=f"{path_prefix}.fields[{fidx}].values[{vidx}]")
            if vm and vm["has_roles"]:
                exp_tokens.append(vm)
            elif isinstance(v_spec, str) and re.search(r"[^\s+]+[+][^\s+]+", v_spec) and not v_spec.startswith(("http", "/")):
                exp_tokens.append({"path": f"{path_prefix}.fields[{fidx}].values[{vidx}]", "literal": v_spec.strip(), "has_roles": True})

    head_lines = render_kv_line(
        fields,
        main_term=main_term,
        prefixes=prefixes,
        suffixes=suffixes,
        time_prefix=time_prefix,
        note=note,
        separator=separator,
    )
    out = [indent + ln for ln in head_lines] if head_lines else ([f"{indent}- {head_str}"] if head_str else [])
    if not out and children:
        out = [f"{indent}- 记录"]
    if event_id and out:
        out.append(f"{indent}  lindy-event-id:: {event_id}")

    _allowed_child_keys = {
        "main_term", "main", "prefixes", "suffixes", "time_prefix",
        "fields", "ordered_fields", "note", "children", "event_id",
    }
    for cidx, child in enumerate(children or []):
        if not isinstance(child, dict):
            raise ValueError(f"invalid_child_node:{path_prefix}.children[{cidx}]")
        unknown_c = sorted(set(child.keys()) - _allowed_child_keys)
        if unknown_c:
            raise ValueError(f"unsupported_child_fields:{path_prefix}.children[{cidx}]:{','.join(unknown_c)}")
        c_fields = child.get("ordered_fields") if child.get("ordered_fields") is not None else (child.get("fields") or {})
        c_main = child.get("main_term") if child.get("main_term") is not None else child.get("main", "")
        if isinstance(c_main, dict):
            c_main_str = str(c_main.get("text", ""))
        else:
            c_main_str = str(c_main or "")
        c_lines, c_tokens = render_hierarchical_lines_with_meta(
            c_fields,
            main_term=c_main_str,
            prefixes=list(child.get("prefixes") or []),
            suffixes=list(child.get("suffixes") or []),
            time_prefix=str(child.get("time_prefix") or ""),
            note=str(child.get("note") or ""),
            children=child.get("children") or [],
            event_id=str(child.get("event_id") or ""),
            depth=depth + 1,
            separator=separator,
            path_prefix=f"{path_prefix}.children[{cidx}]",
        )
        out.extend(c_lines)
        exp_tokens.extend(c_tokens)
    return out, exp_tokens


def render_hierarchical_lines(
    fields: dict[str, Any] | list[dict[str, Any]],
    *,
    main_term: str = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    time_prefix: str = "",
    note: str = "",
    children: list[dict[str, Any]] | None = None,
    depth: int = 0,
    separator: str = "：",
) -> list[str]:
    lines, _ = render_hierarchical_lines_with_meta(
        fields,
        main_term=main_term,
        prefixes=prefixes,
        suffixes=suffixes,
        time_prefix=time_prefix,
        note=note,
        children=children,
        depth=depth,
        separator=separator,
    )
    return lines


_QKV_CAP_CACHE: dict[tuple[str, int, int, str, str], bool] = {}


def _qkv_supports_native_compose(
    qkv_exe: Path | None,
    *,
    data_root: str = "",
    mode: str = "offline",
    timeout_seconds: float = 4.0,
) -> bool:
    """Probe whether `qkv_exe` exposes the read-only `comp.compose` CLI op (cached per binary stat)."""
    if qkv_exe is None or not qkv_exe.exists():
        return False
    try:
        st = qkv_exe.stat()
        key = (str(qkv_exe.resolve()), st.st_size, st.st_mtime_ns, data_root, mode)
    except OSError:
        return False
    if key in _QKV_CAP_CACHE:
        return _QKV_CAP_CACHE[key]
    ok, obj, _ = _run_qkv_ro(qkv_exe, ["capabilities"], data_root=data_root, mode=mode, timeout_seconds=timeout_seconds)
    supported = False
    if ok and isinstance(obj, dict):
        data = obj.get("data") if isinstance(obj.get("data"), dict) else obj
        ops = data.get("ops") or data.get("commands") or data.get("capabilities") or []
        if isinstance(ops, list):
            for entry in ops:
                name = entry.get("op", "") if isinstance(entry, dict) else str(entry)
                if name == "comp.compose":
                    supported = True
                    break
    if ok:
        _QKV_CAP_CACHE[key] = supported
    return supported


def _build_compose_node(
    fields: dict[str, Any] | list[dict[str, Any]],
    *,
    main_term: Any = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    time_prefix: str = "",
    note: str = "",
    children: list[dict[str, Any]] | None = None,
    event_id: str = "",
) -> dict[str, Any]:
    """Translate Lindy event node into QuickKV `comp.compose` schema cleanly."""
    clean_tp = _collapse_single_line(time_prefix)
    clean_main = main_term if isinstance(main_term, dict) else _collapse_single_line(main_term)
    if not clean_tp and isinstance(clean_main, str) and clean_main:
        mt_tp, mt_rest = _split_leading_time_prefix(clean_main)
        if mt_tp:
            clean_tp, clean_main = mt_tp.strip(), mt_rest.strip()

    node: dict[str, Any] = {}
    if clean_tp:
        node["time_prefix"] = clean_tp
    if clean_main:
        node["main"] = clean_main
    if prefixes:
        node["prefixes"] = list(prefixes)
    if suffixes:
        node["suffixes"] = list(suffixes)
    if isinstance(fields, list):
        node["fields"] = fields
    elif isinstance(fields, dict) and fields:
        node["fields"] = [
            {"key": k, "values": v if isinstance(v, list) else ([v] if v is not None else [])}
            for k, v in fields.items()
        ]
    if note:
        node["note"] = note
    if event_id:
        node["event_id"] = event_id
    if children:
        node["children"] = [
            _build_compose_node(
                ch.get("ordered_fields") if ch.get("ordered_fields") is not None else (ch.get("fields") or {}),
                main_term=ch.get("main_term") or ch.get("main") or "",
                prefixes=list(ch.get("prefixes") or []),
                suffixes=list(ch.get("suffixes") or []),
                time_prefix=str(ch.get("time_prefix") or ""),
                note=str(ch.get("note") or ""),
                children=ch.get("children") or [],
                event_id=str(ch.get("event_id") or ""),
            )
            for ch in children
            if isinstance(ch, dict)
        ]
    return node


def compose_and_validate(
    qkv_exe: Path | None,
    fields: dict[str, Any] | list[dict[str, Any]],
    *,
    main_term: str = "",
    prefixes: list[str] | None = None,
    suffixes: list[str] | None = None,
    time_prefix: str = "",
    note: str = "",
    children: list[dict[str, Any]] | None = None,
    event_id: str = "",
    data_root: str = "",
    mode: str = "offline",
    strict_prefix_order: bool = True,
    module_id: str = "",
    field_separator: str = " ",
    main_group_id: str = "",
    prefix_group_ids: list[str] | None = None,
    suffix_group_ids: list[str] | None = None,
    timeout_seconds: float = 6.0,
) -> dict[str, Any]:
    """Prefer native QuickKV `comp.compose` CLI when available; fall back honestly otherwise.

    Always reports exact `composer_source`:
    - `"quickkv_native_compose"` (authoritative QuickKV native construction + Recognizer round-trip)
    - `"lindy_compat_renderer"` (legacy QuickKV without `comp.compose`, or QuickKV absent)
    """
    # Step 1: Prefer authoritative QuickKV native `comp.compose` when supported!
    if _qkv_supports_native_compose(qkv_exe, data_root=data_root, mode=mode):
        try:
            # Run time-prefix conflict check up front so ambiguous mixes are rejected cleanly
            _render_native_head(main_term=main_term, prefixes=prefixes, suffixes=suffixes, time_prefix=time_prefix)
            def typed(choices, group_ids):
                ids = group_ids or []
                return [{"text": choice, "group_id": ids[i]} if i < len(ids) and ids[i] else choice
                        for i, choice in enumerate(choices or [])]

            node = _build_compose_node(
                fields,
                main_term={"text": main_term, "group_id": main_group_id} if main_group_id else main_term,
                prefixes=typed(prefixes, prefix_group_ids),
                suffixes=typed(suffixes, suffix_group_ids),
                time_prefix=time_prefix,
                note=note,
                children=children,
                event_id=event_id,
            )
        except ValueError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "lines": [],
                "rendered": "",
                "composer_source": "quickkv_native_compose",
                "verification_status": "failed",
            }
        payload = {"items": [{"id": event_id or "single", "nodes": [node]}], "strict_prefix_order": strict_prefix_order}
        if module_id:
            payload["module_id"] = module_id
        if field_separator != " ":
            payload["field_separator"] = field_separator
        payload_str = json.dumps(
            payload,
            ensure_ascii=False,
        )
        ok, obj, err = _run_qkv_ro(
            qkv_exe,
            ["comp", "compose", "--stdin"],
            data_root=data_root,
            mode=mode,
            timeout_seconds=timeout_seconds,
            stdin_text=payload_str,
        )
        if not (ok and isinstance(obj, dict)):
            return {
                "ok": False,
                "error": f"quickkv_compose_failed:{err}",
                "lines": [],
                "rendered": "",
                "composer_source": "quickkv_native_compose",
                "verification_status": "failed",
            }
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        items = data.get("items") if isinstance(data.get("items"), list) else []
        if not items or not isinstance(items[0], dict):
            return {
                "ok": False,
                "error": "quickkv_compose_empty_response",
                "lines": [],
                "rendered": "",
                "composer_source": "quickkv_native_compose",
                "verification_status": "failed",
            }
        it0 = items[0]
        c_status = str(it0.get("status") or "blocked")
        lines = [str(ln) for ln in (it0.get("lines") or [])]
        rendered = str(it0.get("markdown") or "\n".join(lines))
        ver = it0.get("verification") if isinstance(it0.get("verification"), dict) else {}
        if c_status == "blocked":
            vstatus, validated_by = "blocked", "quickkv_rejected"
        elif c_status == "warning":
            vstatus, validated_by = "warning", "quickkv_partial"
        elif c_status == "render_only":
            vstatus, validated_by = "render_only", "quickkv_compose_no_catalog"
        elif c_status == "plain_rendered":
            # Pure plain-text Markdown rendered; role verification not applicable (NOT `verified`!)
            vstatus, validated_by = "plain_ok", "quickkv_compose_plain"
        elif c_status == "verified" and int(ver.get("role_expected_count", ver.get("recovered_count", 0))) > 0 and int(ver.get("verified_count", ver.get("recovered_count", 0))) == int(ver.get("role_expected_count", ver.get("recovered_count", 0))):
            vstatus, validated_by = "verified", "quickkv_compose"
        elif int(ver.get("recovered_count", 0)) > 0:
            vstatus, validated_by = "warning", "quickkv_partial"
        else:
            vstatus, validated_by = "plain_ok", "quickkv_compose_plain"
        return {
            "ok": True,
            "composer_source": "quickkv_native_compose",
            "validated_by": validated_by,
            "verification_status": vstatus,
            "lines": lines,
            "rendered": rendered,
            "expected_tokens": it0.get("expected_tokens") or [],
            "token_verification": ver,
            "recognition": None,
        }

    if field_separator != " ":
        return {"ok": False, "error": "native_quickkv_required_for_field_separator"}

    # Step 2: Explicit compat fallback for older QuickKV binaries lacking `comp.compose`
    try:
        lines, expected_tokens = render_hierarchical_lines_with_meta(
            fields,
            main_term=main_term,
            prefixes=prefixes,
            suffixes=suffixes,
            time_prefix=time_prefix,
            note=note,
            children=children,
            event_id=event_id,
        )
    except ValueError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "lines": [],
            "rendered": "",
            "composer_source": "lindy_compat_renderer",
            "verification_status": "failed",
        }
    rendered = "\n".join(lines)
    if not lines:
        return {
            "ok": False,
            "error": "empty_structured_fields",
            "lines": [],
            "rendered": "",
            "composer_source": "lindy_compat_renderer",
            "verification_status": "failed",
        }

    # Avoid exposing secrets or oversized note text in subprocess argv.
    if len(rendered) > 4000 or _scan_text_for_secrets(rendered):
        return {
            "ok": True,
            "composer_source": "lindy_compat_renderer",
            "validated_by": "fallback_unvalidated",
            "verification_status": "render_only",
            "warning": "skipped_argv_validation_secret_or_long_text",
            "lines": lines,
            "rendered": rendered,
            "expected_tokens": expected_tokens,
            "recognition": None,
        }

    cmd = ["comp", "recognize", "--text", rendered]
    if strict_prefix_order:
        cmd.append("--strict-prefix-order")
    ok, obj, err = _run_qkv_ro(
        qkv_exe,
        cmd,
        data_root=data_root,
        mode=mode,
        timeout_seconds=timeout_seconds,
    )
    if not (ok and isinstance(obj, dict)):
        return {
            "ok": True,
            "composer_source": "lindy_compat_renderer",
            "validated_by": "fallback_unvalidated",
            "verification_status": "render_only",
            "warning": err or "quickkv_unavailable",
            "lines": lines,
            "rendered": rendered,
            "expected_tokens": expected_tokens,
            "recognition": None,
        }

    data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
    auto_tokens = data.get("auto_attached_tokens") if isinstance(data.get("auto_attached_tokens"), list) else []
    needs_conf = data.get("needs_confirmation") if isinstance(data.get("needs_confirmation"), list) else []
    auto_by_lit: dict[str, list[dict[str, Any]]] = {}
    for tok in auto_tokens:
        if isinstance(tok, dict):
            auto_by_lit.setdefault(str(tok.get("literal", "")), []).append(tok)
    needs_by_lit: dict[str, list[dict[str, Any]]] = {}
    for cand in needs_conf:
        if isinstance(cand, dict):
            needs_by_lit.setdefault(str(cand.get("literal", "")), []).append(cand)

    token_results: list[dict[str, Any]] = []
    recovered = ambiguous = unresolved = render_only = 0
    for exp in expected_tokens:
        lit = str(exp.get("literal", ""))
        if not exp.get("has_roles"):
            render_only += 1
            token_results.append({"path": exp.get("path", ""), "literal": lit, "status": "render_only"})
        elif auto_by_lit.get(lit):
            matched = auto_by_lit[lit][0]
            canon = bool(matched.get("prefix_order_canonical", True))
            if strict_prefix_order and not canon:
                ambiguous += 1
                token_results.append({"path": exp.get("path", ""), "literal": lit, "status": "ambiguous", "reason": "non_canonical_prefix_order"})
            else:
                recovered += 1
                token_results.append({"path": exp.get("path", ""), "literal": lit, "status": "recovered", "prefix_order_canonical": canon})
        elif needs_by_lit.get(lit):
            ambiguous += 1
            token_results.append({"path": exp.get("path", ""), "literal": lit, "status": "ambiguous", "reason": "needs_confirmation"})
        else:
            unresolved += 1
            token_results.append({"path": exp.get("path", ""), "literal": lit, "status": "unresolved"})

    if unresolved > 0:
        vstatus = "blocked"
        validated_by = "quickkv_rejected"
    elif ambiguous > 0:
        vstatus = "warning"
        validated_by = "quickkv_partial"
    elif recovered > 0:
        vstatus = "verified"
        validated_by = "quickkv"
    else:
        # Pure plain-text KV fields with no QuickKV role tokens required
        vstatus = "plain_ok"
        validated_by = "quickkv"

    return {
        "ok": True,
        "composer_source": "lindy_compat_renderer",
        "validated_by": validated_by,
        "verification_status": vstatus,
        "lines": lines,
        "rendered": rendered,
        "expected_tokens": expected_tokens,
        "token_verification": {
            "recovered_count": recovered,
            "ambiguous_count": ambiguous,
            "unresolved_count": unresolved,
            "render_only_count": render_only,
            "tokens": token_results,
        },
        "recognition": data,
    }
