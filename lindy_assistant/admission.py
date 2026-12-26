"""Single source of truth for filesystem directory & file admission (v0.7.0).

Clear separation of 5 distinct layers (never conflated):
1. Filesystem admission (THIS MODULE): whether a directory/file may be entered or inspected.
2. Discovery metadata indexing (`relation_index.py` `metadata` mode).
3. Structure relation indexing (`relation_index.py` `structure` mode).
4. AI body read access (`scope.py`: `core` / `progressive` / `reference` vs `catalog_only` / `exclude`).
5. Knowledge source eligibility (`knowledge.py` / `SKILL.md`: original vs AI-derived).

Design guarantees:
- Pure Python 3.10+ stdlib; zero external dependencies, zero extra config file sprawl
  (optional per-graph overrides live in `config.json` under `admission_prefs[graph_id]`).
- Prunes disallowed directories BEFORE descending (never walks first then filters).
- Rules apply strictly BELOW the vault root (a dot-prefixed root folder itself works normally).
- Never auto-excludes ambiguous user folders such as `archive/`, `备份策略.md`, or `旧版*.md`.
- Never drops large valid Markdown files by size.
- Windows cloud placeholder detection is best-effort via `st_file_attributes` (zero download).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat as _stat_mod
from dataclasses import dataclass, field
from pathlib import Path

from .paths import StoragePaths
from .tools import load_raw_config

ADMISSION_VERSION = 1

# Confirmed internal, VCS, editor, sync, runtime & OS metadata directory names (casefolded).
# Verified against Logseq docs, Obsidian docs, Syncthing/Resilio/VSCode/Python/Windows conventions.
HARD_SKIP_DIR_NAMES: frozenset[str] = frozenset({
    ".git",
    ".obsidian",
    ".trash",
    ".sync",
    ".stfolder",
    ".stversions",
    ".vscode",
    ".idea",
    ".venv",
    "__pycache__",
    "node_modules",
    "$recycle.bin",
    "system volume information",
})

# Confirmed Logseq file-graph & Tine (verified on live tine 0.10.0-beta.3 vault) internal relative dirs.
# Casefolded POSIX paths relative to vault root; enforced for `logseq` / `mixed` vaults only.
LOGSEQ_INTERNAL_REL_DIRS: frozenset[str] = frozenset({
    "logseq/bak",
    "logseq/recycle",
    "logseq/.recycle",
    "logseq/version-files",
    "logseq/.tine-trash",
})

# Hard safety names that user `keep_dirs` may NEVER override.
IMMUTABLE_SKIP_DIR_NAMES: frozenset[str] = frozenset({
    ".git",
    "$recycle.bin",
    "system volume information",
})

# Suspect-but-NOT-auto-excluded directory name patterns (never silently hidden or deleted!).
_SUSPECT_BACKUP_DIR_RE = re.compile(
    r"^(?:backups?|bak|历史备份|备份|旧版|副本|导出)$|(?:备份|历史备份|所有笔记备份|旧版|副本)$",
    re.IGNORECASE,
)
_SUSPECT_AI_EXPORT_RE = re.compile(
    r"(?:^lindy[-_]?assistant|迁移已处理|ai[-_]?export|derived[-_]?knowledge)",
    re.IGNORECASE,
)
# Suspect file patterns (never silently dropped — surfaced in health report for user review!).
_SUSPECT_CONFLICT_FILE_RE = re.compile(
    r"(?:\.sync-conflict-|conflicted copy|冲突副本|副本\s*\(\d+\))",
    re.IGNORECASE,
)
_SUSPECT_TEMP_EXTS: frozenset[str] = frozenset({".tmp", ".bak", ".swp", ".swo", ".~"})

# Windows cloud-placeholder / offline file attributes (best-effort; zero download trigger).
_WIN_ATTR_OFFLINE = 0x00001000
_WIN_ATTR_RECALL_ON_OPEN = 0x00040000
_WIN_ATTR_RECALL_ON_DATA_ACCESS = 0x00400000
_WIN_CLOUD_MASK = _WIN_ATTR_OFFLINE | _WIN_ATTR_RECALL_ON_OPEN | _WIN_ATTR_RECALL_ON_DATA_ACCESS
_WIN_REPARSE_FLAG = getattr(_stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


@dataclass(frozen=True)
class AdmissionPolicy:
    extra_exclude_dirs: tuple[str, ...] = ()
    keep_dirs: tuple[str, ...] = ()
    keep_files: tuple[str, ...] = ()
    obsidian_config_dir: str = ".obsidian"
    extra_page_dirs: tuple[str, ...] = ()
    extra_journal_dirs: tuple[str, ...] = ()


@dataclass
class AdmissionStats:
    """Compact privacy-safe admission counters (NEVER stores excluded page names!)."""
    skipped_dirs_by_reason: dict[str, int] = field(default_factory=dict)
    skipped_files_by_reason: dict[str, int] = field(default_factory=dict)
    suspect_backup_dirs: list[str] = field(default_factory=list)
    suspect_nested_vaults: list[str] = field(default_factory=list)
    suspect_ai_export_dirs: list[str] = field(default_factory=list)
    suspect_conflict_files: int = 0
    suspect_temp_files: int = 0
    cloud_placeholders: int = 0
    hardlink_duplicates: int = 0
    binary_or_unreadable: int = 0
    links_skipped: int = 0

    def record_dir_skip(self, reason: str) -> None:
        self.skipped_dirs_by_reason[reason] = self.skipped_dirs_by_reason.get(reason, 0) + 1

    def record_file_skip(self, reason: str) -> None:
        self.skipped_files_by_reason[reason] = self.skipped_files_by_reason.get(reason, 0) + 1

    def to_compact_dict(self) -> dict[str, object]:
        return {
            "skipped_dirs_total": sum(self.skipped_dirs_by_reason.values()),
            "skipped_dirs_by_reason": dict(sorted(self.skipped_dirs_by_reason.items())),
            "skipped_files_total": sum(self.skipped_files_by_reason.values()),
            "skipped_files_by_reason": dict(sorted(self.skipped_files_by_reason.items())),
            "suspect_backup_dir_count": len(self.suspect_backup_dirs),
            "suspect_nested_vault_count": len(self.suspect_nested_vaults),
            "suspect_ai_export_dir_count": len(self.suspect_ai_export_dirs),
            "suspect_conflict_files": self.suspect_conflict_files,
            "suspect_temp_files": self.suspect_temp_files,
            "cloud_placeholders": self.cloud_placeholders,
            "hardlink_duplicates": self.hardlink_duplicates,
            "binary_or_unreadable": self.binary_or_unreadable,
            "links_skipped": self.links_skipped,
        }


def _norm_rel(raw: str) -> str:
    return raw.replace("\\", "/").strip("/").strip().casefold()


def load_admission_policy(paths: StoragePaths, graph_id: str) -> AdmissionPolicy:
    """Load optional per-graph admission preferences from `config.json` (defaults safe & empty)."""
    raw_cfg = load_raw_config(paths)
    all_prefs = raw_cfg.get("admission_prefs")
    if not isinstance(all_prefs, dict):
        return AdmissionPolicy()
    gp = all_prefs.get(graph_id)
    if not isinstance(gp, dict):
        return AdmissionPolicy()

    def _tup(key: str) -> tuple[str, ...]:
        v = gp.get(key)
        if not isinstance(v, list):
            return ()
        return tuple(sorted({_norm_rel(str(x)) for x in v if str(x).strip()}))

    def _tup_raw(key: str) -> tuple[str, ...]:
        v = gp.get(key)
        if not isinstance(v, list):
            return ()
        return tuple(sorted({str(x).replace("\\", "/").strip("/").strip() for x in v if str(x).strip()}))

    obs_dir = str(gp.get("obsidian_config_dir") or ".obsidian").strip().strip("/\\") or ".obsidian"
    return AdmissionPolicy(
        extra_exclude_dirs=_tup("extra_exclude_dirs"),
        keep_dirs=_tup("keep_dirs"),
        keep_files=_tup("keep_files"),
        obsidian_config_dir=obs_dir,
        extra_page_dirs=_tup_raw("extra_page_dirs"),
        extra_journal_dirs=_tup_raw("extra_journal_dirs"),
    )


def compute_admission_hash(policy: AdmissionPolicy | None = None, *, vault_format: str = "auto") -> str:
    """Stable 16-hex hash covering built-in version + user overrides (invalidates stale caches!)."""
    pol = policy or AdmissionPolicy()
    payload = {
        "v": ADMISSION_VERSION,
        "fmt": vault_format,
        "skip_names": sorted(HARD_SKIP_DIR_NAMES),
        "logseq_internal": sorted(LOGSEQ_INTERNAL_REL_DIRS),
        "extra_excl": list(pol.extra_exclude_dirs),
        "keep_dirs": list(pol.keep_dirs),
        "keep_files": list(pol.keep_files),
        "obs_cfg": pol.obsidian_config_dir.casefold(),
        "extra_pages": list(pol.extra_page_dirs),
        "extra_journals": list(pol.extra_journal_dirs),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def is_reparse_or_symlink_stat(st_obj: os.stat_result) -> bool:
    if _stat_mod.S_ISLNK(st_obj.st_mode):
        return True
    file_attrs = getattr(st_obj, "st_file_attributes", 0)
    return bool(file_attrs & _WIN_REPARSE_FLAG)


def is_cloud_placeholder_stat(st_obj: os.stat_result) -> bool:
    """Best-effort Windows cloud-placeholder check (never triggers download!).

    Returns False on POSIX platforms where `st_file_attributes` does not exist.
    """
    file_attrs = getattr(st_obj, "st_file_attributes", 0)
    return bool(file_attrs & _WIN_CLOUD_MASK)


def looks_binary_file(path: Path, sample_bytes: int = 4096) -> bool:
    """Fast NUL-byte check on first 4 KB to detect binary files disguised as `.md`."""
    try:
        with path.open("rb") as fh:
            chunk = fh.read(sample_bytes)
        return b"\x00" in chunk
    except OSError:
        return False


def classify_dir_admission(
    dir_name: str,
    rel_posix: str,
    st_obj: os.stat_result,
    *,
    vault_format: str = "mixed",
    policy: AdmissionPolicy | None = None,
) -> tuple[bool, str]:
    """Decide BEFORE entering a directory below vault root whether traversal is admitted.

    Returns `(allowed, reason)`. Never applies to the vault root itself!
    """
    pol = policy or AdmissionPolicy()
    low_name = dir_name.casefold()
    low_rel = _norm_rel(rel_posix)

    # Hard immutable safety checks first (cannot be overridden by `keep_dirs`).
    if is_reparse_or_symlink_stat(st_obj):
        return False, "link_dir"
    if low_name in IMMUTABLE_SKIP_DIR_NAMES:
        return False, "immutable_system_dir"
    if vault_format in ("logseq", "mixed") and low_rel in LOGSEQ_INTERNAL_REL_DIRS:
        return False, "logseq_internal_dir"
    if low_rel in pol.extra_exclude_dirs or low_name in pol.extra_exclude_dirs:
        return False, "user_extra_exclude"

    # Explicit user `keep_dirs` override uses EXACT relative path (never bare name matching unrelated dirs).
    if low_rel in pol.keep_dirs:
        return True, "user_keep"

    if low_name == pol.obsidian_config_dir.casefold() or low_name in HARD_SKIP_DIR_NAMES:
        return False, "software_internal_dir"

    if low_name.startswith("."):
        return False, "dot_dir"

    return True, "ok"


def detect_suspect_dir_kind(dir_path: Path, dir_name: str, rel_posix: str) -> str | None:
    """Flag suspect folders WITHOUT excluding them (user reviews explicitly!)."""
    # Check nested Obsidian / Logseq vault markers cheaply inside already-entered dir
    if (dir_path / ".obsidian").is_dir() or (dir_path / "logseq" / "config.edn").is_file():
        return "nested_vault"
    if _SUSPECT_AI_EXPORT_RE.search(dir_name) or rel_posix.casefold().startswith("knowledge/"):
        return "ai_export_or_derived"
    if _SUSPECT_BACKUP_DIR_RE.search(dir_name):
        return "suspect_backup"
    return None


def classify_file_admission(
    file_name: str,
    rel_posix: str,
    st_obj: os.stat_result,
    *,
    policy: AdmissionPolicy | None = None,
) -> tuple[bool, str, str | None]:
    """Decide whether a candidate `.md` file below vault root may be admitted.

    Returns `(allowed, reason, suspect_flag)`. Never drops large valid notes by size.
    """
    pol = policy or AdmissionPolicy()
    low_name = file_name.casefold()
    low_rel = _norm_rel(rel_posix)

    if is_reparse_or_symlink_stat(st_obj):
        return False, "link_file", None
    if is_cloud_placeholder_stat(st_obj):
        return False, "cloud_placeholder", None
    if not low_name.endswith(".md"):
        return False, "non_markdown", None

    # Temp/lock files starting with `~$` or ending with temp/backup extension are never `.md`
    # (already caught by endswith(".md")), but flag `~$foo.md` or `.md.bak` patterns clearly.
    suspect: str | None = None
    if file_name.startswith("~$") or any(low_name.endswith(ext) for ext in _SUSPECT_TEMP_EXTS):
        suspect = "temp_file"
    elif _SUSPECT_CONFLICT_FILE_RE.search(file_name):
        suspect = "conflict_file"

    if file_name.startswith("."):
        if low_rel not in pol.keep_files and low_name not in pol.keep_files:
            return False, "dot_file", suspect

    return True, "ok", suspect


def is_page_name_admitted(page_name: str, *, policy: AdmissionPolicy | None = None) -> tuple[bool, str]:
    """Check a logical page name/path against hard admission rules (blocks Tine/CLI bypasses)."""
    from urllib.parse import unquote

    pol = policy or AdmissionPolicy()
    raw = unquote(str(page_name or "")).replace("\\", "/")
    # Also decode Logseq's `___` path separator encoding for security checking
    decoded_variants = [raw]
    if "___" in raw:
        decoded_variants.append(raw.replace("___", "/"))

    obs_low = pol.obsidian_config_dir.casefold()
    for variant in decoded_variants:
        parts = [seg.strip() for seg in variant.split("/") if seg.strip()]
        if not parts:
            return False, "empty_page_name"
        norm_rel = "/".join(parts).casefold()
        for pfx in LOGSEQ_INTERNAL_REL_DIRS:
            if norm_rel == pfx or norm_rel.startswith(pfx + "/"):
                return False, "logseq_internal_dir"
        cum_parts: list[str] = []
        for idx, seg in enumerate(parts):
            seg_low = seg.casefold()
            cum_parts.append(seg_low)
            cum_rel = "/".join(cum_parts)
            is_last = (idx == len(parts) - 1)
            if seg_low in IMMUTABLE_SKIP_DIR_NAMES:
                return False, "immutable_system_dir"
            if cum_rel in pol.extra_exclude_dirs or seg_low in pol.extra_exclude_dirs:
                return False, "user_extra_exclude"
            if not is_last:
                if cum_rel in pol.keep_dirs:
                    continue
                if seg_low == obs_low or seg_low in HARD_SKIP_DIR_NAMES:
                    return False, "software_internal_dir"
                if seg.startswith("."):
                    return False, "dot_dir"
            else:
                if seg_low == obs_low or seg_low in HARD_SKIP_DIR_NAMES:
                    return False, "software_internal_dir"
                if seg.startswith(".") and norm_rel not in pol.keep_files and seg_low not in pol.keep_files:
                    return False, "dot_file"
    return True, "ok"
