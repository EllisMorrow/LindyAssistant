"""Optional structured-research extension for Lindy Assistant (v0.8.0).

Design principles:
- Disabled by default (`mode="disabled"`). Zero overhead when unused.
- Zero changes to core `state.db` schema (`v11`). All state lives under
  `<data_root>/structured_research/` and can be toggled off or removed cleanly.
- Zero private engine source, personal paths, or hardcoded domain terms.
- External tool scope is ALWAYS intersected with Lindy Assistant `ScopeRules`
  BEFORE querying (never post-filtered after fetching excluded content).
"""
from __future__ import annotations

from .backup_assets import export_structured_assets, restore_structured_assets
from .config import (
    STRUCTURED_MODES,
    WRITE_MODES,
    StructuredConfig,
    extension_dir,
    load_structured_config,
    save_structured_config,
)
from .evidence import (
    EVIDENCE_FRESHNESS_STATES,
    attach_structured_evidence,
    check_evidence_freshness,
    list_structured_evidence,
    suggest_old_knowledge_links,
)
from .quickkv_client import (
    QuickKVCatalogCache,
    compose_and_validate,
    refresh_quickkv_catalog,
    render_hierarchical_lines,
    suggest_quickkv_candidates,
    validate_against_catalog,
)
from .engine_client import (
    EngineClient,
    EngineResult,
    build_scope_filter_args,
    collect_allowed_rel_paths,
    compute_index_digest,
    write_scope_manifest,
)
from .writer import (
    WRITE_STATES,
    CaptureEvent,
    capture_structured_event,
    capture_structured_batch,
)
from .research import (
    clear_rebuildable_caches,
    format_research_layer,
    load_study_definition,
    run_structured_research,
    save_study_definition,
)

__all__ = [
    "STRUCTURED_MODES",
    "WRITE_MODES",
    "WRITE_STATES",
    "EVIDENCE_FRESHNESS_STATES",
    "StructuredConfig",
    "extension_dir",
    "load_structured_config",
    "save_structured_config",
    "QuickKVCatalogCache",
    "refresh_quickkv_catalog",
    "suggest_quickkv_candidates",
    "compose_and_validate",
    "EngineClient",
    "EngineResult",
    "build_scope_filter_args",
    "compute_index_digest",
    "CaptureEvent",
    "capture_structured_event",
    "capture_structured_batch",
    "run_structured_research",
    "format_research_layer",
    "attach_structured_evidence",
    "list_structured_evidence",
    "check_evidence_freshness",
    "suggest_old_knowledge_links",
]
