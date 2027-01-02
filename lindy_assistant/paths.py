"""Path resolution, bootstrap locator, external tool config loader, and repo isolation guards."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "LindyAssistant"
TRIAL_APP_NAME = "LindyAssistant-Trial"


@dataclass(frozen=True)
class StoragePaths:
    data_root: Path
    cache_root: Path
    state_db: Path
    config_file: Path
    knowledge_dir: Path
    corrections_dir: Path
    backups_dir: Path
    logs_dir: Path


def _normalize(path: Path) -> Path:
    return Path(os.path.normcase(str(path.resolve())))


def is_inside_repo(candidate: Path, repo_root: Path = REPO_ROOT) -> bool:
    norm_cand = _normalize(candidate)
    norm_repo = _normalize(repo_root)
    return norm_cand == norm_repo or norm_repo in norm_cand.parents


def _expand_path(raw: str | Path) -> Path:
    return Path(os.path.expandvars(str(raw))).expanduser().resolve()


def _xdg_path(env_key: str, fallback_rel: str) -> Path:
    val = os.environ.get(env_key, "").strip()
    if val:
        return Path(os.path.expandvars(val)).expanduser()
    return Path.home() / fallback_rel


def _has_existing_store(root: Path) -> bool:
    """Return True if a directory already looks like a configured/used Lindy store."""
    try:
        return (
            (root / "state.db").exists()
            or (root / "config.json").is_file()
            or (root / "bootstrap.json").is_file()
            or (root / "graphs.json").is_file()
        )
    except OSError:
        return False


def _is_windows() -> bool:
    return os.name == "nt"


def _is_darwin() -> bool:
    return sys.platform == "darwin"


def default_bootstrap_path() -> Path | None:
    """Locate platform-standard bootstrap.json without modifying the filesystem.

    Preserves Windows `%APPDATA%\\LindyAssistant\\bootstrap.json` and checks legacy
    `APPDATA` on POSIX first if already present so upgrades never split user stores.
    """
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        legacy = Path(appdata) / APP_NAME / "bootstrap.json"
        if _is_windows() or legacy.is_file():
            return legacy
    if _is_windows():
        return None
    if _is_darwin():
        return Path.home() / "Library" / "Application Support" / APP_NAME / "bootstrap.json"
    cfg_boot = _xdg_path("XDG_CONFIG_HOME", ".config") / APP_NAME / "bootstrap.json"
    if cfg_boot.is_file():
        return cfg_boot
    data_boot = _xdg_path("XDG_DATA_HOME", ".local/share") / APP_NAME / "bootstrap.json"
    if data_boot.is_file():
        return data_boot
    return cfg_boot


def default_data_root(*, trial: bool = False) -> Path:
    """Return the platform-standard data root (Windows unchanged; macOS/Linux native).

    Upgrade safety: if `APPDATA` is explicitly set on POSIX and already holds an
    existing Lindy store, keep using it rather than silently creating an empty store.
    """
    folder = TRIAL_APP_NAME if trial else APP_NAME
    appdata = os.environ.get("APPDATA", "").strip()
    if _is_windows():
        if not appdata:
            raise RuntimeError(
                f"APPDATA environment variable is missing{' for --trial' if trial else ' and no data_root override provided'}"
            )
        return (Path(appdata) / folder).resolve()
    if appdata:
        legacy = (Path(appdata) / folder).resolve()
        if _has_existing_store(legacy):
            return legacy
    if _is_darwin():
        return (Path.home() / "Library" / "Application Support" / folder).resolve()
    return (_xdg_path("XDG_DATA_HOME", ".local/share") / folder).resolve()


def default_cache_root(*, trial: bool = False) -> Path:
    """Return the platform-standard cache root (Windows unchanged; macOS/Linux native)."""
    folder = TRIAL_APP_NAME if trial else APP_NAME
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if _is_windows():
        if local_appdata:
            return (Path(local_appdata) / folder).resolve()
        return (default_data_root(trial=trial) / "cache").resolve()
    if local_appdata:
        legacy = (Path(local_appdata) / folder).resolve()
        if legacy.exists():
            return legacy
    if _is_darwin():
        return (Path.home() / "Library" / "Caches" / folder).resolve()
    return (_xdg_path("XDG_CACHE_HOME", ".cache") / folder).resolve()


def default_model_root(data_root: Path | None = None) -> Path:
    """Return the platform-standard out-of-repo directory for optional semantic models."""
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if _is_windows():
        if local_appdata:
            return (Path(local_appdata) / APP_NAME / "models").resolve()
        if data_root is not None:
            return (data_root.parent / "models").resolve()
        return (default_data_root() / "models").resolve()
    if local_appdata:
        legacy = (Path(local_appdata) / APP_NAME / "models").resolve()
        if legacy.exists():
            return legacy
    if _is_darwin():
        return (Path.home() / "Library" / "Application Support" / APP_NAME / "models").resolve()
    return (_xdg_path("XDG_DATA_HOME", ".local/share") / APP_NAME / "models").resolve()


def load_bootstrap(bootstrap_path: Path | None = None) -> dict[str, object]:
    if bootstrap_path is None:
        bootstrap_path = default_bootstrap_path()
        if bootstrap_path is None:
            return {}
    if not bootstrap_path.exists():
        return {}
    return json.loads(bootstrap_path.read_text(encoding="utf-8"))


def resolve_paths(
    data_root_override: str | Path | None = None,
    cache_root_override: str | Path | None = None,
    bootstrap_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
    trial: bool = False,
) -> StoragePaths:
    env_dr = os.environ.get("LINDY_DATA_ROOT", "").strip() if (data_root_override is None and not trial) else ""
    eff_override: str | Path | None = data_root_override if data_root_override is not None else (env_dr or None)
    boot = load_bootstrap(bootstrap_path) if (eff_override is None and not trial) else {}

    if trial and eff_override is None:
        data_root = default_data_root(trial=True)
    elif eff_override is not None:
        data_root = _expand_path(eff_override)
    elif boot.get("data_root"):
        data_root = _expand_path(str(boot["data_root"]))
    else:
        data_root = default_data_root(trial=False)

    if is_inside_repo(data_root, repo_root):
        raise ValueError(f"Refusing to place personal data inside repository: {data_root}")

    # Load optional cache_root from <data_root>/config.json when not explicitly overridden
    cfg_cache_root: str | None = None
    cfg_file = data_root / "config.json"
    if cache_root_override is None and cfg_file.exists():
        try:
            cfg_data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(cfg_data, dict):
                val = cfg_data.get("cache_root")
                if val and not str(val).startswith("<"):
                    cfg_cache_root = str(val)
        except (OSError, json.JSONDecodeError):
            cfg_cache_root = None

    if cache_root_override is not None:
        cache_root = _expand_path(cache_root_override)
    elif cfg_cache_root is not None:
        cache_root = _expand_path(cfg_cache_root)
    elif trial:
        cache_root = default_cache_root(trial=True)
    elif boot.get("cache_root"):
        cache_root = _expand_path(str(boot["cache_root"]))
    elif eff_override is not None:
        # Never share formal system cache/logs with an overridden data_root!
        cache_root = (data_root / "cache").resolve()
    else:
        cache_root = default_cache_root(trial=False)

    if is_inside_repo(cache_root, repo_root):
        raise ValueError(f"Refusing to place cache inside repository: {cache_root}")

    return StoragePaths(
        data_root=data_root,
        cache_root=cache_root,
        state_db=data_root / "state.db",
        config_file=data_root / "config.json",
        knowledge_dir=data_root / "knowledge",
        corrections_dir=data_root / "corrections",
        backups_dir=data_root / "backups",
        logs_dir=cache_root / "logs",
    )


def load_tool_config(paths: StoragePaths) -> dict[str, object]:
    """Load external tool paths from <data_root>/config.json and report shallow availability."""
    from .tools import probe_tools

    return probe_tools(paths, deep=False)


def ensure_dirs(paths: StoragePaths) -> None:
    for d in (paths.data_root, paths.cache_root, paths.knowledge_dir, paths.corrections_dir, paths.backups_dir, paths.logs_dir):
        d.mkdir(parents=True, exist_ok=True)


def read_instance_id(paths: StoragePaths) -> str | None:
    """Read <data_root>/instance.json without creating directories or files."""
    inst_file = paths.data_root / "instance.json"
    if not inst_file.is_file():
        return None
    try:
        data = json.loads(inst_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("instance_id"):
            return str(data["instance_id"])
    except (OSError, json.JSONDecodeError):
        return None
    return None


def vaults_registry_path(bootstrap_path: Path | None = None) -> Path | None:
    """Locate optional lightweight vault alias registry alongside bootstrap.json (never modifies bootstrap.json)."""
    bp = bootstrap_path if bootstrap_path is not None else default_bootstrap_path()
    if bp is None:
        return None
    return bp.parent / "vaults.json"


def load_vault_registry(bootstrap_path: Path | None = None) -> dict[str, str]:
    """Read `{alias: data_root_path}` from vaults.json safely without creating files."""
    vp = vaults_registry_path(bootstrap_path)
    if vp is None or not vp.is_file():
        return {}
    try:
        raw = json.loads(vp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    entries = raw.get("vaults") if isinstance(raw.get("vaults"), dict) else raw
    out: dict[str, str] = {}
    for k, v in entries.items():
        ks = str(k).strip()
        if ks and isinstance(v, str) and v.strip():
            out[ks] = str(v).strip()
    return out


def resolve_vault_alias(alias: str, bootstrap_path: Path | None = None) -> Path | None:
    """Resolve a registered vault alias to its real expanded path (returns None if unknown)."""
    reg = load_vault_registry(bootstrap_path)
    target = reg.get(alias.strip())
    if not target:
        return None
    return _expand_path(target)


def save_vault_alias(
    alias: str,
    data_root: Path,
    *,
    bootstrap_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> tuple[bool, dict[str, object]]:
    """Register or update a lightweight alias in vaults.json (never modifies bootstrap.json)."""
    from .fsutil import atomic_write_json, file_lock

    name = alias.strip()
    if not name or "/" in name or "\\" in name or len(name) > 48:
        return False, {"error": "invalid_vault_alias"}
    resolved = _expand_path(data_root)
    if is_inside_repo(resolved, repo_root):
        return False, {"error": "refuse_vault_inside_repo"}
    vp = vaults_registry_path(bootstrap_path)
    if vp is None:
        return False, {"error": "vault_registry_unavailable"}
    vp.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(vp.with_suffix(".lock")):
        reg = load_vault_registry(bootstrap_path)
        reg[name] = str(resolved)
        atomic_write_json(vp, {"vaults": reg})
    return True, {"alias": name, "data_root": str(resolved)}


def remove_vault_alias(alias: str, *, bootstrap_path: Path | None = None) -> bool:
    """Remove an alias entry from vaults.json without deleting any user data."""
    from .fsutil import atomic_write_json, file_lock

    vp = vaults_registry_path(bootstrap_path)
    if vp is None or not vp.is_file():
        return False
    with file_lock(vp.with_suffix(".lock")):
        reg = load_vault_registry(bootstrap_path)
        if alias.strip() not in reg:
            return False
        reg.pop(alias.strip(), None)
        atomic_write_json(vp, {"vaults": reg})
    return True


def looks_like_note_graph_dir(candidate: Path) -> bool:
    """Heuristic guard preventing users from accidentally pointing `--data-root` at a raw note vault."""
    try:
        if not candidate.is_dir():
            return False
        has_notes = (candidate / "pages").is_dir() or (candidate / "journals").is_dir()
        has_store = (candidate / "state.db").exists() or (candidate / "instance.json").is_file() or (candidate / "graphs.json").is_file()
        return has_notes and not has_store
    except OSError:
        return False


def validate_instance_isolation(
    paths: StoragePaths,
    *,
    expected_instance: str | None = None,
    no_create: bool = False,
    data_root_explicit: bool = False,
    bootstrap_path: Path | None = None,
) -> tuple[bool, str]:
    """Verify multi-vault isolation invariants before executing reads or sensitive writes.

    Detects:
    - Missing target data_root when switching (`no_create=True`)
    - Raw note graph directory passed by mistake as `--data-root`
    - `cache_root` collision between an overridden instance and default bootstrap / registered vaults
    - `expected_instance` mismatch against `<data_root>/instance.json`
    """
    if no_create and not paths.data_root.is_dir():
        return False, "vault_not_found_no_create"
    if data_root_explicit and looks_like_note_graph_dir(paths.data_root):
        return False, "looks_like_graph_dir_not_data_root"
    if expected_instance:
        actual = read_instance_id(paths)
        if not actual or actual != expected_instance.strip():
            return False, "instance_id_mismatch"
    if data_root_explicit:
        # Compare canonical normalized paths (resolves symlinks/junctions!) to prevent cross-vault cache sharing.
        norm_cache = _normalize(paths.cache_root)
        norm_data = _normalize(paths.data_root)
        try:
            boot = load_bootstrap(bootstrap_path)
        except (OSError, json.JSONDecodeError):
            boot = {}
        if boot.get("data_root"):
            boot_dr = _normalize(_expand_path(str(boot["data_root"])))
            if boot_dr != norm_data:
                if boot.get("cache_root"):
                    boot_cr = _normalize(_expand_path(str(boot["cache_root"])))
                    if norm_cache == boot_cr:
                        return False, "cache_root_shared_with_default_vault"
                if norm_cache == boot_dr or boot_dr in norm_cache.parents:
                    return False, "cache_root_inside_default_vault"
        for _alias, other_raw in load_vault_registry(bootstrap_path).items():
            other_dr = _expand_path(other_raw)
            norm_other_dr = _normalize(other_dr)
            if norm_other_dr == norm_data:
                continue
            other_cfg = other_dr / "config.json"
            other_cr = other_dr / "cache"
            if other_cfg.is_file():
                try:
                    oc = json.loads(other_cfg.read_text(encoding="utf-8"))
                    if isinstance(oc, dict) and oc.get("cache_root"):
                        other_cr = _expand_path(str(oc["cache_root"]))
                except (OSError, json.JSONDecodeError):
                    pass
            if _normalize(other_cr) == norm_cache or norm_cache in _normalize(other_cr).parents or _normalize(other_cr) in norm_cache.parents:
                return False, "cache_root_shared_with_other_vault"
            if norm_cache == norm_other_dr or norm_other_dr in norm_cache.parents:
                return False, "cache_root_inside_other_vault"
    return True, "ok"


def _sqlite_header_valid(db_path: Path) -> bool:
    """Check SQLite magic header and minimum size without creating WAL/SHM sidecars."""
    try:
        st = db_path.stat()
        if st.st_size < 4096:
            return False
        with db_path.open("rb") as fh:
            header = fh.read(16)
        return header == b"SQLite format 3\x00"
    except OSError:
        return False


def inspect_env_state(paths: StoragePaths) -> dict[str, object]:
    """Read-only inspection of a data_root without creating any files or directories.

    Distinguishes: missing_dir, empty_dir, config_only_no_db, db_corrupt,
    unverified_restore, initialized.
    """
    if not paths.data_root.exists():
        return {
            "initialized": False,
            "env_state": "missing_dir",
            "state_db_exists": False,
            "config_exists": False,
            "instance_id": None,
            "hint": "Environment is not initialized. Register a graph with graph-add --path <GRAPH_DIR> --default, or restore a backup with backup-restore --archive <ZIP> --target-data-root <DIR>. Pass --trial for trial mode.",
        }
    if not paths.data_root.is_dir():
        return {
            "initialized": False,
            "env_state": "invalid_path",
            "state_db_exists": False,
            "config_exists": False,
            "instance_id": None,
            "hint": "Configured data_root exists but is not a directory.",
        }
    try:
        has_entries = any(paths.data_root.iterdir())
    except OSError:
        has_entries = False
    if not has_entries:
        return {
            "initialized": False,
            "env_state": "empty_dir",
            "state_db_exists": False,
            "config_exists": False,
            "instance_id": None,
            "hint": "Directory is empty and not initialized. Run graph-add --path <GRAPH_DIR> --default, or backup-restore --archive <ZIP> --target-data-root <DIR>.",
        }

    inst_id = read_instance_id(paths)
    cfg_exists = paths.config_file.is_file()
    db_exists = paths.state_db.exists()
    if not db_exists:
        return {
            "initialized": False,
            "env_state": "config_only_no_db",
            "state_db_exists": False,
            "config_exists": cfg_exists,
            "instance_id": inst_id,
            "hint": "Configuration files exist but state.db has not been created yet. Run graph-add (if needed) and scan to initialize the database.",
        }

    if not _sqlite_header_valid(paths.state_db):
        return {
            "initialized": True,
            "env_state": "db_corrupt",
            "state_db_exists": True,
            "config_exists": cfg_exists,
            "instance_id": inst_id,
            "hint": "state.db failed SQLite header/size validation. Do NOT overwrite it; inspect or restore a verified backup into a new empty directory.",
        }

    reg_file = paths.data_root / "graphs.json"
    if reg_file.is_file():
        try:
            reg_data = json.loads(reg_file.read_text(encoding="utf-8"))
            graphs = reg_data.get("graphs") if isinstance(reg_data, dict) else []
            if isinstance(graphs, list) and any(isinstance(g, dict) and g.get("binding_verified") is False for g in graphs):
                return {
                    "initialized": True,
                    "env_state": "unverified_restore",
                    "state_db_exists": True,
                    "config_exists": cfg_exists,
                    "instance_id": inst_id,
                    "hint": "Restored graph binding is unverified. Run graph-relocate --name <NAME> --path <GRAPH_DIR> to confirm identity before reading or recalling.",
                }
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "initialized": True,
        "env_state": "initialized",
        "state_db_exists": True,
        "config_exists": cfg_exists,
        "instance_id": inst_id,
        "hint": "",
    }


def ensure_instance_id(paths: StoragePaths) -> str:
    """Return or create a stable UUID identifying this data_root across Agents and migrations."""
    import uuid
    from .fsutil import atomic_write_json, file_lock

    ensure_dirs(paths)
    inst_file = paths.data_root / "instance.json"
    if inst_file.is_file():
        try:
            data = json.loads(inst_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("instance_id"):
                return str(data["instance_id"])
        except (OSError, json.JSONDecodeError):
            pass
    with file_lock(paths.data_root / "instance.lock"):
        if inst_file.is_file():
            try:
                data = json.loads(inst_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("instance_id"):
                    return str(data["instance_id"])
            except (OSError, json.JSONDecodeError):
                pass
        new_id = uuid.uuid4().hex[:16]
        atomic_write_json(inst_file, {"instance_id": new_id})
        return new_id
