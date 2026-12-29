"""Five-state knowledge scope control with strict exclusion and catalog_only enforcement."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ScopeState = Literal["core", "progressive", "reference", "catalog_only", "exclude"]

BODY_ALLOWED_STATES: frozenset[str] = frozenset({"core", "progressive", "reference"})
DISTILL_ALLOWED_STATES: frozenset[str] = frozenset({"core", "progressive"})
CATALOG_ALLOWED_STATES: frozenset[str] = frozenset({"core", "progressive", "reference", "catalog_only"})


class RulesUnavailableError(RuntimeError):
    """Raised when persisted scope rules exist but cannot be read or fail structural validation."""


_RULE_LIST_KEYS = (
    "exclude_pages",
    "exclude_prefixes",
    "catalog_only_pages",
    "core_pages",
    "core_prefixes",
    "progressive_pages",
    "reference_pages",
)


@dataclass
class ScopeRules:
    exclude_pages: list[str] = field(default_factory=list)
    exclude_prefixes: list[str] = field(default_factory=list)
    catalog_only_pages: list[str] = field(default_factory=list)
    core_pages: list[str] = field(default_factory=list)
    core_prefixes: list[str] = field(default_factory=list)
    progressive_pages: list[str] = field(default_factory=list)
    reference_pages: list[str] = field(default_factory=list)
    _has_explicit_allow: bool = field(default=False, repr=False, compare=False)

    @classmethod
    def from_dict(cls, data: dict[str, object] | None) -> "ScopeRules":
        if not data:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("invalid_rules_structure:expected_object")
        parsed: dict[str, list[str]] = {}
        for key in _RULE_LIST_KEYS:
            val = data.get(key)
            if val is None:
                parsed[key] = []
                continue
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                raise ValueError(f"invalid_rules_structure:{key}_must_be_string_list")
            parsed[key] = list(val)
        has_allow = (
            ("core_pages" in data and data.get("core_pages") is not None)
            or ("core_prefixes" in data and data.get("core_prefixes") is not None)
            or ("progressive_pages" in data and data.get("progressive_pages") is not None)
        )
        return cls(**parsed, _has_explicit_allow=has_allow)


def classify_page(page_name: str, rules: ScopeRules) -> ScopeState:
    # Sensitive exclude ALWAYS wins over any other rule.
    for pattern in rules.exclude_pages:
        if pattern == page_name or pattern in page_name:
            return "exclude"
    for prefix in rules.exclude_prefixes:
        if page_name.startswith(prefix):
            return "exclude"
    if page_name in rules.catalog_only_pages:
        return "catalog_only"
    if page_name in rules.core_pages:
        return "core"
    for prefix in rules.core_prefixes:
        if prefix and page_name.startswith(prefix):
            return "core"
    if page_name in rules.progressive_pages:
        return "progressive"
    if page_name in rules.reference_pages:
        return "reference"
    # Default safe posture: catalog_only (never auto-send body to model).
    return "catalog_only"


def can_catalog(state: ScopeState) -> bool:
    return state in CATALOG_ALLOWED_STATES


def can_read_body(state: ScopeState) -> bool:
    return state in BODY_ALLOWED_STATES


def can_distill(state: ScopeState) -> bool:
    return state in DISTILL_ALLOWED_STATES


def merge_rules(base: ScopeRules, extra: ScopeRules | None) -> ScopeRules:
    """Merge persisted ceiling (`base`) with caller-supplied narrowing rules (`extra`).

    Security invariant (most-restrictive-wins per page):
    - `base` (persisted rules) is the authorization ceiling; `extra` can ONLY narrow,
      NEVER re-grant removed `core`/`progressive` pages or upgrade `reference`/`catalog_only`.
    - Restrictions (`exclude_pages`, `exclude_prefixes`, `catalog_only_pages`, `reference_pages`)
      always take their UNION.
    - If `extra` is a sparse restriction rule (only restriction keys, no explicit `core_pages` or
      `progressive_pages`), preserve `base`'s existing allow lists minus `extra`'s restrictions.
    - If `extra` explicitly declares `core_pages` / `progressive_pages` (including an explicit
      empty scope `{"core_pages": []}`), INTERSECT allow capabilities so removed pages drop to
      `catalog_only` and `progressive` never upgrades to `core`.
    """
    if extra is None:
        return base

    def _uniq(seq: list[str]) -> list[str]:
        return list(dict.fromkeys(seq))

    excl_pages = _uniq(base.exclude_pages + extra.exclude_pages)
    excl_prefixes = _uniq(base.exclude_prefixes + extra.exclude_prefixes)
    cat_pages = _uniq(base.catalog_only_pages + extra.catalog_only_pages)
    ref_pages = _uniq(base.reference_pages + extra.reference_pages)
    # Any restriction (`exclude`, `catalog_only`, `reference`) must override `core`/`progressive`
    # even when `extra` is a sparse rule (e.g. `{"reference_pages": ["P1"]}` over `core_pages`).
    restricted_from_distill = set(excl_pages) | set(cat_pages) | set(ref_pages)

    def _strip_restricted(seq: list[str]) -> list[str]:
        return [
            p for p in seq
            if p not in restricted_from_distill and not any(p.startswith(pf) for pf in excl_prefixes)
        ]

    extra_declares_allow = bool(extra._has_explicit_allow or extra.core_pages or extra.progressive_pages)
    if not extra_declares_allow:
        return ScopeRules(
            exclude_pages=excl_pages,
            exclude_prefixes=excl_prefixes,
            catalog_only_pages=cat_pages,
            reference_pages=ref_pages,
            core_pages=_strip_restricted(_uniq(base.core_pages)),
            core_prefixes=[pf for pf in _uniq(base.core_prefixes) if pf not in excl_prefixes],
            progressive_pages=_strip_restricted(_uniq(base.progressive_pages)),
            _has_explicit_allow=base._has_explicit_allow,
        )

    base_core = set(base.core_pages)
    base_prog = set(base.progressive_pages)
    base_distill = base_core | base_prog
    extra_core = set(extra.core_pages)
    extra_prog = set(extra.progressive_pages)
    extra_distill = extra_core | extra_prog

    allowed_distill = base_distill & extra_distill
    merged_core = _strip_restricted([p for p in _uniq(base.core_pages) if p in base_core and p in extra_core])
    merged_core_set = set(merged_core)
    merged_prog = _strip_restricted([
        p for p in _uniq(base.progressive_pages + base.core_pages + extra.progressive_pages + extra.core_pages)
        if p in allowed_distill and p not in merged_core_set
    ])
    merged_core_prefixes = [
        pf for pf in _uniq(base.core_prefixes)
        if pf in set(extra.core_prefixes) and pf not in excl_prefixes
    ]
    return ScopeRules(
        exclude_pages=excl_pages,
        exclude_prefixes=excl_prefixes,
        catalog_only_pages=cat_pages,
        reference_pages=ref_pages,
        core_pages=merged_core,
        core_prefixes=merged_core_prefixes,
        progressive_pages=merged_prog,
        _has_explicit_allow=True,
    )


def rules_to_dict(rules: ScopeRules) -> dict[str, list[str]]:
    return {
        "exclude_pages": sorted(set(rules.exclude_pages)),
        "exclude_prefixes": sorted(set(rules.exclude_prefixes)),
        "catalog_only_pages": sorted(set(rules.catalog_only_pages)),
        "reference_pages": sorted(set(rules.reference_pages)),
        "core_pages": sorted(set(rules.core_pages)),
        "core_prefixes": sorted(set(rules.core_prefixes)),
        "progressive_pages": sorted(set(rules.progressive_pages)),
    }


def compute_rules_hash(rules: ScopeRules | None) -> str:
    import hashlib
    import json

    if rules is None:
        return ""
    canonical = json.dumps(rules_to_dict(rules), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def graph_rules_path(data_root, graph_id: str):
    from pathlib import Path

    return Path(data_root) / "rules" / f"{graph_id}.json"


def load_persisted_rules_checked(data_root, graph_id: str) -> tuple[ScopeRules | None, str]:
    """Load persisted rules distinguishing `(rules, 'ok')`, `(None, 'missing')`, and `(None, 'rules_unreadable')`."""
    import json

    rp = graph_rules_path(data_root, graph_id)
    if not rp.exists():
        return None, "missing"
    if not rp.is_file():
        return None, "rules_unreadable"
    try:
        data = json.loads(rp.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return ScopeRules.from_dict(data), "ok"
        return None, "rules_unreadable"
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None, "rules_unreadable"


def load_persisted_rules(data_root, graph_id: str) -> ScopeRules | None:
    rules, _status = load_persisted_rules_checked(data_root, graph_id)
    return rules


def has_unexpected_missing_rules(conn, graph_id: str) -> bool:
    """Return True when persisted rules were previously saved/observed (`rules_persisted:<gid>`)
    yet the rule file is now missing on disk.

    Does NOT falsely trip when a caller only ever passed a temporary `--rules` file to `scan`
    without persisting `rules/<gid>.json` via `rules-set`.
    """
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (f"rules_persisted:{graph_id}",)).fetchone()
    except Exception:
        return False
    return bool(row and row[0])


def save_persisted_rules(data_root, graph_id: str, rules: ScopeRules):
    from .fsutil import atomic_write_json, file_lock

    rp = graph_rules_path(data_root, graph_id)
    with file_lock(rp.with_suffix(".lock")):
        atomic_write_json(rp, rules_to_dict(rules))
    return rp
