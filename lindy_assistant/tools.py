"""External tool manager, layered availability checks, and non-destructive relocation.

Manages: tine, caelune, lindy_engine, quickkv.
Distinguishes: configured -> path_exists -> executable -> functional (on --deep).
Never modifies external tools or scans the entire disk.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .adapters import quickkv as quickkv_adapter
from .adapters import tine as tine_adapter
from .fsutil import atomic_write_json, file_lock
from .paths import StoragePaths

TOOL_CONFIG_KEYS: dict[str, str] = {
    "tine": "tine_exe",
    "caelune": "caelune_mcp_exe",
    "lindy_engine": "lindy_engine_root",
    "quickkv": "quickkv_exe",
}

TOOL_KINDS: dict[str, str] = {
    "tine": "file",
    "caelune": "file",
    "lindy_engine": "dir",
    "quickkv": "file",
}


def load_raw_config(paths: StoragePaths) -> dict[str, object]:
    if not paths.config_file.exists():
        return {}
    try:
        loaded = json.loads(paths.config_file.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_raw_config(paths: StoragePaths, data: dict[str, object]) -> None:
    atomic_write_json(paths.config_file, data)


def get_tool_path(paths: StoragePaths, tool: str) -> Path | None:
    key = TOOL_CONFIG_KEYS.get(tool)
    if not key:
        return None
    raw = load_raw_config(paths)
    val = raw.get(key)
    if not val or str(val).startswith("<"):
        return None
    return Path(os.path.expandvars(str(val)))


def set_tool_path(paths: StoragePaths, tool: str, new_path: Path) -> tuple[bool, dict[str, object]]:
    key = TOOL_CONFIG_KEYS.get(tool)
    if not key:
        return False, {"error": f"unknown_tool:{tool}"}
    resolved = Path(os.path.expandvars(str(new_path))).resolve()
    kind = TOOL_KINDS[tool]
    exists = resolved.is_file() if kind == "file" else resolved.is_dir()
    with file_lock(paths.data_root / "config.lock"):
        raw = load_raw_config(paths)
        raw[key] = str(resolved)
        save_raw_config(paths, raw)
    return True, {
        "tool": tool,
        "config_key": key,
        "path": str(resolved),
        "path_exists": exists,
    }


def _check_executable(path: Path, kind: str) -> bool:
    if kind == "dir":
        return path.is_dir()
    if not path.is_file():
        return False
    if os.name == "nt":
        return path.suffix.lower() in {".exe", ".cmd", ".bat", ".com"}
    return os.access(path, os.X_OK)


def _load_structured_qkv_isolation(paths: StoragePaths) -> tuple[str, str | None, str | None]:
    """Read optional QuickKV isolation config without silently falling back on corrupt JSON."""
    sr_cfg_fp = paths.data_root / "structured_research" / "config.json"
    if not sr_cfg_fp.exists():
        return "", None, None
    try:
        raw = json.loads(sr_cfg_fp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "", None, "invalid_structured_config"
    if not isinstance(raw, dict):
        return "", None, "invalid_structured_config"
    dr = str(raw.get("quickkv_data_root") or "").strip()
    md = str(raw.get("quickkv_mode") or "").strip() or None
    return dr, md, None


def probe_tools(
    paths: StoragePaths,
    deep: bool = False,
    tine_doctor_graph: Path | None = None,
) -> dict[str, object]:
    """Probe all managed external tools with layered status.

    Low-cost default (deep=False): checks configured, path_exists, executable.
    Deep mode (deep=True): runs read-only runtime checks (Tine doctor/status, QuickKV status).
    """
    raw = load_raw_config(paths)
    results: dict[str, object] = {}

    for tool, key in TOOL_CONFIG_KEYS.items():
        kind = TOOL_KINDS[tool]
        val = raw.get(key)
        if not val or str(val).startswith("<"):
            results[tool] = {
                "configured": False,
                "path_exists": False,
                "executable": False,
                "functional": None,
                "available": False,
                "check_level": "shallow",
            }
            continue

        p = Path(os.path.expandvars(str(val)))
        exists = p.is_file() if kind == "file" else p.is_dir()
        executable = _check_executable(p, kind) if exists else False
        functional: bool | None = None
        note: str | None = None

        if deep and executable:
            if tool == "quickkv":
                iso_root, iso_mode, iso_err = _load_structured_qkv_isolation(paths)
                if iso_err is not None:
                    functional = False
                    note = iso_err
                else:
                    qres = quickkv_adapter.status(p, timeout_seconds=4.0, data_root=iso_root, mode=iso_mode)
                    functional = qres.ok
                    if not qres.ok:
                        note = qres.warning or f"rc={qres.returncode}"
                    elif qres.data and isinstance(qres.data.get("data"), dict):
                        note = f"mode={qres.data.get('mode')};version={qres.data['data'].get('version')}"
            elif tool == "tine":
                tcap = tine_adapter.probe_capabilities(
                    p,
                    tine_doctor_graph if (tine_doctor_graph is not None and tine_doctor_graph.is_dir()) else None,
                    timeout_seconds=4.0,
                )
                functional = bool(tcap.get("functional"))
                note = str(tcap["note"]) if tcap.get("note") else None
                results[tool] = {
                    "configured": True,
                    "path_exists": exists,
                    "executable": executable,
                    "functional": functional,
                    "available": functional,
                    "check_level": "deep",
                    "capabilities": {
                        "version_ok": tcap.get("version_ok"),
                        "version": tcap.get("version"),
                        "doctor_status": tcap.get("doctor_status"),
                        "refs_ok": tcap.get("refs_ok"),
                        "read_available": tcap.get("read_available"),
                    },
                    **({"note": note} if note else {}),
                }
                continue
            elif tool == "caelune":
                functional = None
                note = "mcp_server_binary_present_not_started"
            elif tool == "lindy_engine":
                has_py = any(p.glob("*.py")) or (p / "pyproject.toml").exists()
                functional = has_py
                note = "engine_root_has_source" if has_py else "no_python_entry_detected"

        entry: dict[str, object] = {
            "configured": True,
            "path_exists": exists,
            "executable": executable,
            "functional": functional,
            "available": bool(functional) if (deep and functional is not None) else (exists and executable),
            "check_level": "deep" if deep else "shallow",
        }
        if note:
            entry["note"] = note
        results[tool] = entry

    return {
        "config_exists": paths.config_file.exists(),
        **results,
    }


def locate_tool_candidates(tool: str) -> list[str]:
    """Locate candidate paths strictly from PATH and known relative conventions (no full disk scan)."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(cand: Path) -> None:
        if not cand.exists():
            return
        norm = os.path.normcase(str(cand.resolve()))
        if norm not in seen:
            seen.add(norm)
            found.append(str(cand.resolve()))

    exe_names: dict[str, list[str]] = {
        "tine": ["tine.exe", "tine-beta.exe", "tine"],
        "caelune": ["caelune-mcp.exe", "caelune.exe", "caelune-mcp"],
        "quickkv": ["qkv.exe", "qkv"],
        "lindy_engine": [],
    }
    for name in exe_names.get(tool, []):
        hit = shutil.which(name)
        if hit:
            _add(Path(hit))

    return found
