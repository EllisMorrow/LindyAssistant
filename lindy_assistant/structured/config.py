"""Configuration and explicit permission boundaries for structured research."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..fsutil import atomic_write_json, file_lock
from ..paths import StoragePaths

STRUCTURED_MODES = ("disabled", "read_only", "capture", "full")
WRITE_MODES = ("journal", "topic_prefix", "explicit_file")
STRUCTURED_CONFIG_SCHEMA = 1


def extension_dir(paths: StoragePaths) -> Path:
    return paths.data_root / "structured_research"


def config_path(paths: StoragePaths) -> Path:
    return extension_dir(paths) / "config.json"


@dataclass
class StructuredConfig:
    schema_version: int = STRUCTURED_CONFIG_SCHEMA
    mode: str = "disabled"
    # Empty list means "no graph explicitly authorized for the extension yet".
    allowed_graphs: list[str] = field(default_factory=list)
    allowed_prefixes: list[str] = field(default_factory=list)
    write_mode: str = "journal"
    # Supports {year}, {month}, {day}, {topic} — avoids hardcoded year prefixes.
    write_template: str = "journals/{year}_{month}_{day}.md"
    default_anchor: str = ""
    template_topics: dict[str, dict[str, str]] = field(default_factory=dict)
    # Never auto-mutates official QuickKV dictionary/modules unless explicitly opted in.
    allow_quickkv_write: bool = False
    allow_engine_query: bool = True
    # Optional explicit overrides (keeps public repo free of private paths).
    engine_db_path: str = ""
    engine_python: str = ""
    engine_cli: str = ""
    quickkv_data_root: str = ""
    quickkv_mode: str = "offline"
    private_adapter: str = ""
    cache_ttl_seconds: int = 3600

    @property
    def is_enabled(self) -> bool:
        return self.mode != "disabled"

    @property
    def can_query(self) -> bool:
        return self.mode in ("read_only", "full") and self.allow_engine_query

    @property
    def can_capture(self) -> bool:
        return self.mode in ("capture", "full")

    def allows_graph(self, graph_id: str) -> bool:
        if not self.is_enabled:
            return False
        if not self.allowed_graphs:
            return False
        return graph_id in self.allowed_graphs or "*" in self.allowed_graphs

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, object] | None) -> "StructuredConfig":
        if not isinstance(data, dict):
            return cls()
        mode = str(data.get("mode", "disabled"))
        if mode not in STRUCTURED_MODES:
            mode = "disabled"
        wmode = str(data.get("write_mode", "journal"))
        if wmode not in WRITE_MODES:
            wmode = "journal"
        raw_graphs = data.get("allowed_graphs")
        graphs = [str(g).strip() for g in raw_graphs if str(g).strip()] if isinstance(raw_graphs, list) else []
        raw_prefixes = data.get("allowed_prefixes")
        prefixes = [str(p).strip() for p in raw_prefixes if str(p).strip()] if isinstance(raw_prefixes, list) else []
        try:
            ttl = max(0, int(data.get("cache_ttl_seconds", 3600)))
        except (TypeError, ValueError):
            ttl = 3600
        raw_topics = data.get("template_topics")
        topics = {
            str(graph): {str(topic).strip().casefold(): tid.strip()
                         for topic, tid in bindings.items() if str(topic).strip() and isinstance(tid, str) and tid.strip()}
            for graph, bindings in raw_topics.items() if isinstance(bindings, dict)
        } if isinstance(raw_topics, dict) else {}
        return cls(
            template_topics=topics,
            schema_version=STRUCTURED_CONFIG_SCHEMA,
            mode=mode,
            allowed_graphs=sorted(set(graphs)),
            allowed_prefixes=sorted(set(prefixes)),
            write_mode=wmode,
            write_template=str(data.get("write_template") or "journals/{year}_{month}_{day}.md"),
            default_anchor=str(data.get("default_anchor") or ""),
            allow_quickkv_write=bool(data.get("allow_quickkv_write", False)),
            allow_engine_query=bool(data.get("allow_engine_query", True)),
            engine_db_path=str(data.get("engine_db_path") or ""),
            engine_python=str(data.get("engine_python") or ""),
            engine_cli=str(data.get("engine_cli") or ""),
            quickkv_data_root=str(data.get("quickkv_data_root") or ""),
            quickkv_mode=str(data.get("quickkv_mode") or "offline"),
            private_adapter=str(data.get("private_adapter") or ""),
            cache_ttl_seconds=ttl,
        )


def load_structured_config(paths: StoragePaths) -> StructuredConfig:
    """Read-only config load; returns default disabled config if absent/unreadable."""
    fp = config_path(paths)
    if not fp.exists():
        return StructuredConfig()
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return StructuredConfig.from_dict(raw if isinstance(raw, dict) else None)
    except (OSError, json.JSONDecodeError):
        return StructuredConfig()


def save_structured_config(paths: StoragePaths, cfg: StructuredConfig) -> Path:
    if cfg.mode not in STRUCTURED_MODES:
        raise ValueError(f"invalid_structured_mode:{cfg.mode}")
    if cfg.write_mode not in WRITE_MODES:
        raise ValueError(f"invalid_write_mode:{cfg.write_mode}")
    # Safe template check: disallow parent traversal and validate placeholder names.
    norm_tpl = cfg.write_template.replace("\\", "/")
    if norm_tpl.startswith("/") or ".." in norm_tpl.split("/") or (":" in norm_tpl.split("/")[0]):
        raise ValueError(f"unsafe_write_template:{cfg.write_template}")
    try:
        cfg.write_template.format(year="2026", month="01", day="01", topic="t")
    except (KeyError, ValueError, IndexError) as exc:
        raise ValueError(f"invalid_write_template_placeholder:{exc}") from exc
    target = config_path(paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(target.with_suffix(".lock")):
        atomic_write_json(target, cfg.to_dict())
    return target


def resolve_engine_db_path(paths: StoragePaths, cfg: StructuredConfig, graph_id: str) -> Path:
    if cfg.engine_db_path and not cfg.engine_db_path.startswith("<"):
        return Path(os.path.expandvars(cfg.engine_db_path))
    return extension_dir(paths) / f"engine_index_{graph_id}.sqlite3"
