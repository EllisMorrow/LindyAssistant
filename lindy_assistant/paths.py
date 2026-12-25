"""Path resolution, bootstrap locator, external tool config loader, and repo isolation guards."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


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


def load_bootstrap(bootstrap_path: Path | None = None) -> dict[str, object]:
    if bootstrap_path is None:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return {}
        bootstrap_path = Path(appdata) / "LindyAssistant" / "bootstrap.json"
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
    boot = load_bootstrap(bootstrap_path) if (data_root_override is None and not trial) else {}

    if trial and data_root_override is None:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            raise RuntimeError("APPDATA environment variable is missing for --trial")
        data_root = (Path(appdata) / "LindyAssistant-Trial").resolve()
    elif data_root_override is not None:
        data_root = Path(os.path.expandvars(str(data_root_override))).resolve()
    elif boot.get("data_root"):
        data_root = Path(os.path.expandvars(str(boot["data_root"]))).resolve()
    else:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            raise RuntimeError("APPDATA environment variable is missing and no data_root override provided")
        data_root = (Path(appdata) / "LindyAssistant").resolve()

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
        cache_root = Path(os.path.expandvars(str(cache_root_override))).resolve()
    elif cfg_cache_root is not None:
        cache_root = Path(os.path.expandvars(cfg_cache_root)).resolve()
    elif trial:
        local_appdata = os.environ.get("LOCALAPPDATA")
        cache_root = ((Path(local_appdata) / "LindyAssistant-Trial") if local_appdata else (data_root / "cache")).resolve()
    elif boot.get("cache_root"):
        cache_root = Path(os.path.expandvars(str(boot["cache_root"]))).resolve()
    elif data_root_override is not None:
        # Never share formal LOCALAPPDATA/LindyAssistant cache/logs with an overridden data_root!
        cache_root = (data_root / "cache").resolve()
    else:
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            cache_root = (Path(local_appdata) / "LindyAssistant").resolve()
        else:
            cache_root = (data_root / "cache").resolve()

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
