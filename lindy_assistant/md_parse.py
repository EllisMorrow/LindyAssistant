"""Pure-stdlib multi-format Markdown structure parser for Lindy Assistant v0.5.0.

Supports:
- Logseq file-based graphs (`pages/`, `journals/`, `id:: <uuid>`, `((uuid))`, `{{embed ...}}`,
  first-block `key:: value` page properties vs block properties).
- Tine Markdown vaults (Logseq-compatible + `tine.*` reserved keys, `alias::`/`aliases::`/`tags::`).
- Obsidian vaults (v1.9+ YAML frontmatter `aliases`/`tags`/`title`, `[[page|display]]`,
  `[[page#heading]]`, `[[page#^block-id]]`, `![[embed|width]]`, trailing `^block-id`).
- Generic Markdown directories & mixed-format vaults (headings, relative links, reference-style
  links, images, blockquotes, callouts, tables, nested lists, tasks, strikethrough).

Safety & fidelity guarantees:
- Pure Python 3.10+ stdlib; zero external dependencies, zero code/template/plugin execution.
- Explicitly detects and rejects Logseq DB-only (`db.sqlite`) graphs.
- Masks fenced code blocks (CommonMark §4.5), inline code spans (§6.3), HTML comments/tags,
  autolinks, bare URLs, and link destinations BEFORE extracting KB links/tags/properties.
- Preserves original display strings; normalizes lookup keys via Unicode NFC + casefold.
- Never silently fabricates parsing results for complex YAML or unsupported dynamic queries.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat as _stat_mod
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .admission import (
    AdmissionPolicy,
    AdmissionStats,
    classify_dir_admission,
    classify_file_admission,
    detect_suspect_dir_kind,
)
from .locator import _is_within_root

VAULT_FORMATS = ("auto", "logseq", "tine", "obsidian", "markdown", "mixed")
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".tif", ".tiff"})

# Fenced code opening: allow optional leading spaces/tabs (supports Logseq/Obsidian nested bullet code fences)
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
# Logseq / Tine property line: `key:: value` (no space before `::`; allows tabs or spaces)
_PROP_LINE_RE = re.compile(r"^[ \t]*([A-Za-z0-9_.\-\u4e00-\u9fff]+)::\s*(.*)$")
# Heading line (ATX)
_HEADING_RE = re.compile(r"^[ ]{0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
# List bullet / task item
_LIST_ITEM_RE = re.compile(r"^([ \t]*)(?:[-*+]|\d+[.)])[ \t]+(.*)$")
_TASK_PREFIX_RE = re.compile(r"^(?:\[[ xX\-]\]|(?:TODO|DOING|DONE|LATER|NOW|WAITING|CANCELLED|CANCELED)\b)\s*")
# Blockquote / callout
_CALLOUT_RE = re.compile(r"^[ ]{0,3}>[ \t]*\[!([A-Za-z0-9_-]+)\]([+-])?(?:[ \t]+(.*))?$")
# Logseq block UUID (`id:: <uuid>`) and Obsidian trailing block ID (`^id`)
_LOGSEQ_ID_VAL_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$|^[0-9a-fA-F-]{8,}$")
_OBSIDIAN_BLOCK_ID_RE = re.compile(r"(?:^|[ \t])\^([A-Za-z0-9][A-Za-z0-9_-]*)[ \t]*$")
# Inline extraction patterns (run strictly on MASKED lines!)
_REF_DEF_RE = re.compile(r"^[ ]{0,3}\[([^\]]+)\]:[ \t]*(<[^>]+>|\S+)(?:[ \t]+[\"'(].*)?$")
_PAGE_EMBED_LOGSEQ_RE = re.compile(r"\{\{embed[ \t]+\[\[([^\]]+)\]\]\}\}", re.IGNORECASE)
_BLOCK_EMBED_LOGSEQ_RE = re.compile(r"\{\{embed[ \t]+\(\(([0-9a-fA-F-]+)\)\)\}\}", re.IGNORECASE)
_BLOCK_REF_LOGSEQ_RE = re.compile(r"\(\(([0-9a-fA-F-]+)\)\)")
_OBS_EMBED_RE = re.compile(r"!\[\[([^\]]+)\]\]")
_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\]]+)\]\]")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)")
_REF_LINK_USE_RE = re.compile(r"(?<!!)\[([^\]]+)\]\[([^\]]*)\]")
_TAG_MULTI_RE = re.compile(r"(?<![A-Za-z0-9_/])#\[\[([^\]]+)\]\]")
# Single tag: Unicode letters/digits/_/-/slash, cannot be pure digits or CSS hex color
_TAG_SINGLE_RE = re.compile(r"(?<![A-Za-z0-9_&/\\])#([^\s#\[\](){}<>,.;:!?'\"`]+)")
_PURE_DIGIT_RE = re.compile(r"^\d+$")
_HEX_COLOR_RE = re.compile(r"^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_JOURNAL_DATE_RE = re.compile(r"^(\d{4})[_-](\d{2})[_-](\d{2})$")
_DYNAMIC_QUERY_RE = re.compile(r"\{\{query\b|```(?:dataview|query|dataviewjs)\b", re.IGNORECASE)
_STRUCK_WHOLE_RE = re.compile(r"^~~.+~~$")
_URL_IN_LINE_RE = re.compile(r"https?://[^\s<>)\]]+")
_AUTOLINK_RE = re.compile(r"<(?:https?://[^>]+|[^@\s>]+@[^@\s>]+)>")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->")
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:\s[^<>]*)?/?>")


def normalize_key(raw: str) -> str:
    """Canonical case-folded NFC lookup key (never alters stored display strings)."""
    return unicodedata.normalize("NFC", (raw or "").strip()).casefold()


def normalize_tag(raw: str) -> str:
    """Normalize a tag (strip leading '#', outer [[...]], quotes, NFC + casefold)."""
    s = (raw or "").strip()
    if s.startswith("#"):
        s = s[1:].strip()
    if s.startswith("[[") and s.endswith("]]"):
        s = s[2:-2].strip()
    s = s.strip("\"'`").strip()
    s = s.strip("/")
    return normalize_key(s)


def _is_valid_inline_tag(token: str) -> bool:
    t = token.strip()
    if not t:
        return False
    # Strip trailing CJK punctuation
    t = t.rstrip("，。；：、！？）】」』")
    if not t:
        return False
    if _PURE_DIGIT_RE.match(t):
        return False
    if _HEX_COLOR_RE.match(t):
        return False
    if t.startswith(("/", "-", ".")):
        return False
    # Reject things that look purely like URL fragments or math symbols
    if "=" in t or "@" in t:
        return False
    # Must contain at least one letter/CJK char (not pure punctuation/digits)
    if not any(ch.isalpha() or ("\u4e00" <= ch <= "\u9fff") for ch in t):
        return False
    return True


def _strip_quotes(s: str) -> str:
    t = s.strip()
    if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'")):
        return t[1:-1].strip()
    return t


def split_property_values(raw_val: str) -> list[str]:
    """Split Logseq/Tine comma-separated property values (English `,` and Chinese `，`).

    Respects `[[value, with comma]]` and quoted `"value, with comma"`, trims whitespace,
    drops empty entries from trailing commas, and preserves display text verbatim.
    """
    out: list[str] = []
    buf: list[str] = []
    in_brackets = 0
    quote_char: str | None = None
    i = 0
    n = len(raw_val)
    while i < n:
        ch = raw_val[i]
        if quote_char is not None:
            buf.append(ch)
            if ch == quote_char and (i == 0 or raw_val[i - 1] != "\\"):
                quote_char = None
            i += 1
            continue
        if ch in ('"', "'") and in_brackets == 0 and not "".join(buf).strip():
            quote_char = ch
            buf.append(ch)
            i += 1
            continue
        if raw_val[i : i + 2] == "[[":
            in_brackets += 1
            buf.append("[[")
            i += 2
            continue
        if raw_val[i : i + 2] == "]]" and in_brackets > 0:
            in_brackets -= 1
            buf.append("]]")
            i += 2
            continue
        if ch in (",", "，") and in_brackets == 0:
            item = _strip_quotes("".join(buf).strip())
            if item.startswith("[[") and item.endswith("]]"):
                item = item[2:-2].strip()
            if item:
                out.append(item)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = _strip_quotes("".join(buf).strip())
    if tail.startswith("[[") and tail.endswith("]]"):
        tail = tail[2:-2].strip()
    if tail:
        out.append(tail)
    return out


def _mask_inline_code_and_urls(line: str) -> str:
    """Replace inline code spans (CM §6.3), HTML comments/tags, autolinks, and URLs with spaces.

    Preserves string length so offsets remain faithful.
    """
    chars = list(line)
    n = len(chars)
    i = 0
    # 1. Equal-length backtick code spans (CM §6.3)
    while i < n:
        if chars[i] == "\\" and i + 1 < n and chars[i + 1] == "`":
            chars[i] = " "
            chars[i + 1] = " "
            i += 2
            continue
        if chars[i] == "`":
            j = i
            while j < n and chars[j] == "`":
                j += 1
            run = j - i
            # Search for exact matching closing run
            k = j
            closed = -1
            while k < n:
                if chars[k] == "`":
                    m = k
                    while m < n and chars[m] == "`":
                        m += 1
                    if m - k == run:
                        closed = m
                        break
                    k = m
                else:
                    k += 1
            if closed != -1:
                for p in range(i, closed):
                    chars[p] = " "
                i = closed
                continue
            i = j
            continue
        i += 1
    masked = "".join(chars)
    # 2. HTML comments, autolinks, bare URLs, inline HTML tags
    for rx in (_HTML_COMMENT_RE, _AUTOLINK_RE, _URL_IN_LINE_RE, _HTML_TAG_RE):
        masked = rx.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def _mask_md_link_destinations(masked_line: str) -> str:
    """Blank out `(...)` destinations of `[label](dest)` so URL fragments/colors aren't parsed as tags."""
    def _blank_dest(m: re.Match[str]) -> str:
        prefix = m.group(0)
        paren = prefix.rfind("(")
        if paren == -1:
            return prefix
        return prefix[: paren + 1] + " " * (len(prefix) - paren - 2) + ")"
    return _MD_LINK_RE.sub(_blank_dest, _MD_IMAGE_RE.sub(_blank_dest, masked_line))


def _indent_width(line: str, tab_width: int = 2) -> int:
    w = 0
    for ch in line:
        if ch == " ":
            w += 1
        elif ch == "\t":
            w += tab_width
        else:
            break
    return w


def decode_logseq_stem(stem: str) -> str:
    """Best-effort decode of Logseq encoded filenames (`___` -> `/`, `%XX` URL-encoded)."""
    s = stem.replace("___", "/")
    if "%" in s:
        try:
            s = unquote(s)
        except Exception:
            pass
    return s


@dataclass
class VaultFile:
    page_key: str          # Canonical unique key inside the graph (e.g. logical name or subdir/name on collision)
    rel_path: str          # POSIX path relative to vault root
    abs_path: Path
    stem: str
    decoded_name: str      # Display name (with Logseq encoding decoded if applicable)
    section: str           # 'pages' | 'journals' | 'root' | subdir top segment
    is_journal: bool
    journal_date: str      # YYYY-MM-DD if journal filename matches
    mtime_ns: int = 0
    size_bytes: int = 0


@dataclass
class VaultWalkResult:
    vault_format: str      # 'logseq' | 'obsidian' | 'markdown' | 'mixed' | 'logseq_db_unsupported'
    files: list[VaultFile] = field(default_factory=list)
    collisions: dict[str, list[str]] = field(default_factory=dict)  # normalized stem -> [rel_path, ...]
    dir_mtimes: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    admission_stats: AdmissionStats = field(default_factory=AdmissionStats)


def detect_vault_format(graph_dir: Path, explicit_format: str = "auto") -> str:
    fmt = (explicit_format or "auto").strip().lower()
    if fmt in ("logseq", "tine", "obsidian", "markdown", "mixed"):
        return "logseq" if fmt == "tine" else fmt
    root = graph_dir.resolve()
    has_pages = (root / "pages").is_dir()
    has_journals = (root / "journals").is_dir()
    has_logseq_cfg = (root / "logseq" / "config.edn").is_file()
    has_db_sqlite = (root / "db.sqlite").is_file() or (root / "logseq" / "db.sqlite").is_file()
    has_obsidian = (root / ".obsidian").is_dir()
    if has_db_sqlite and not has_pages and not has_journals:
        return "logseq_db_unsupported"
    if (has_pages or has_journals or has_logseq_cfg) and has_obsidian:
        return "mixed"
    if has_pages or has_journals or has_logseq_cfg:
        return "logseq"
    if has_obsidian:
        return "obsidian"
    return "markdown"


def _strip_inline_yaml_comment(s: str) -> str:
    """Strip an unquoted `# ...` comment at the end of a YAML value line."""
    quote_char: str | None = None
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if quote_char is not None:
            if ch == quote_char and (i == 0 or s[i - 1] != "\\"):
                quote_char = None
        else:
            if ch in ('"', "'"):
                quote_char = ch
            elif ch == "#" and (i == 0 or s[i - 1].isspace()):
                return s[:i].rstrip()
        i += 1
    return s.rstrip()


def _mask_multiline_html_comments(lines: list[str], start_idx: int) -> list[str]:
    """Blank out single- and multi-line HTML comments outside fenced code blocks, preserving line count."""
    out = list(lines)
    in_comment = False
    fence_char: str | None = None
    fence_len = 0
    for idx in range(start_idx, len(out)):
        ln = out[idx]
        if not in_comment:
            fm = _FENCE_OPEN_RE.match(ln)
            if fence_char is not None:
                if fm and fm.group(1)[0] == fence_char and len(fm.group(1)) >= fence_len and not fm.group(2).strip():
                    fence_char = None
                    fence_len = 0
                continue
            if fm:
                marker, info = fm.group(1), fm.group(2)
                if not (marker[0] == "`" and "`" in info):
                    fence_char = marker[0]
                    fence_len = len(marker)
                continue
        buf = list(ln)
        i = 0
        n = len(buf)
        while i < n:
            if in_comment:
                end = ln.find("-->", i)
                if end == -1:
                    for p in range(i, n):
                        buf[p] = " "
                    break
                for p in range(i, end + 3):
                    buf[p] = " "
                i = end + 3
                in_comment = False
            else:
                st = ln.find("<!--", i)
                if st == -1:
                    break
                end = ln.find("-->", st + 4)
                if end == -1:
                    for p in range(st, n):
                        buf[p] = " "
                    in_comment = True
                    break
                for p in range(st, end + 3):
                    buf[p] = " "
                i = end + 3
        out[idx] = "".join(buf)
    return out


def walk_vault_files(
    graph_dir: Path,
    vault_format: str = "auto",
    *,
    is_excluded_fn=None,
    policy: AdmissionPolicy | None = None,
) -> VaultWalkResult:
    """Safely walk any supported Markdown vault using unified `admission.py` rules.

    When `is_excluded_fn(rel_noext, stem) -> bool` is supplied, excluded files are dropped
    BEFORE collision detection, key disambiguation, and warning emission (zero exclude oracle).
    """
    root = graph_dir.resolve()
    pol = policy or AdmissionPolicy()
    detected = detect_vault_format(root, vault_format)
    res = VaultWalkResult(vault_format=detected)
    stats = res.admission_stats
    if detected == "logseq_db_unsupported":
        res.warnings.append("logseq_db_graph_unsupported:export_to_markdown_required")
        return res

    visited_dirs: set[tuple[int, int]] = set()
    seen_hardlinks: set[tuple[int, int]] = set()
    raw_files: list[tuple[str, str, Path, str, bool, int, int]] = []  # (section, rel_posix, abs_path, logical_stem, is_journal, mtime_ns, size_bytes)
    custom_page_prefixes = tuple(p.casefold() for p in pol.extra_page_dirs)
    custom_journal_prefixes = tuple(p.casefold() for p in pol.extra_journal_dirs)

    def _scan_dir(cur: Path, rel_dir: str) -> None:
        try:
            cur_res = cur.resolve()
            if not _is_within_root(cur_res, root):
                res.warnings.append(f"escape_blocked:{cur.name}")
                return
            st_d = os.stat(cur_res)
            dk = (st_d.st_dev, st_d.st_ino)
            if dk != (0, 0) and dk in visited_dirs:
                res.warnings.append(f"dir_cycle_skipped:{cur_res.name}")
                return
            visited_dirs.add(dk)
            res.dir_mtimes[rel_dir] = st_d.st_mtime_ns
        except OSError:
            return

        subdirs: list[tuple[str, Path]] = []
        try:
            with os.scandir(cur_res) as it:
                for entry in it:
                    name = entry.name
                    try:
                        st_e = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    sub_rel = f"{rel_dir}/{name}" if rel_dir and rel_dir != "." else name
                    stem_cand = name[:-3] if name.lower().endswith(".md") else name
                    child_excl = bool(
                        is_excluded_fn is not None
                        and (is_excluded_fn(sub_rel[:-3] if name.lower().endswith(".md") else sub_rel, stem_cand))
                    )
                    if _stat_mod.S_ISDIR(st_e.st_mode):
                        ok_d, reason_d = classify_dir_admission(
                            name, sub_rel, st_e, vault_format=detected, policy=pol
                        )
                        if not ok_d:
                            if not child_excl:
                                stats.record_dir_skip(reason_d)
                                if reason_d == "link_dir":
                                    stats.links_skipped += 1
                                    res.warnings.append("link_dir_skipped")
                            continue
                        child_path = cur_res / name
                        if not child_excl:
                            suspect_d = detect_suspect_dir_kind(child_path, name, sub_rel)
                            if suspect_d == "nested_vault":
                                stats.suspect_nested_vaults.append(sub_rel)
                            elif suspect_d == "suspect_backup":
                                stats.suspect_backup_dirs.append(sub_rel)
                            elif suspect_d == "ai_export_or_derived":
                                stats.suspect_ai_export_dirs.append(sub_rel)
                        subdirs.append((sub_rel, child_path))
                        continue

                    ok_f, reason_f, suspect_f = classify_file_admission(
                        name, sub_rel, st_e, policy=pol
                    )
                    if not child_excl:
                        if suspect_f == "conflict_file":
                            stats.suspect_conflict_files += 1
                        elif suspect_f == "temp_file":
                            stats.suspect_temp_files += 1
                    if not ok_f:
                        if not child_excl:
                            if reason_f != "non_markdown":
                                stats.record_file_skip(reason_f)
                            if reason_f == "link_file":
                                stats.links_skipped += 1
                                res.warnings.append("link_file_skipped")
                            elif reason_f == "cloud_placeholder":
                                stats.cloud_placeholders += 1
                        continue

                    # Deduplicate hardlinks pointing to the same physical inode
                    if getattr(st_e, "st_nlink", 1) > 1 and st_e.st_ino != 0:
                        ik = (st_e.st_dev, st_e.st_ino)
                        if ik in seen_hardlinks:
                            stats.hardlink_duplicates += 1
                            stats.record_file_skip("hardlink_duplicate")
                            continue
                        seen_hardlinks.add(ik)

                    stem_only = name[:-3]
                    rel_posix = sub_rel
                    parts = rel_posix.split("/")
                    rel_low_dir = rel_posix.rsplit("/", 1)[0].casefold() if "/" in rel_posix else ""
                    in_custom_j = any(rel_low_dir == cp or rel_low_dir.startswith(cp + "/") for cp in custom_journal_prefixes)
                    in_custom_p = any(rel_low_dir == cp or rel_low_dir.startswith(cp + "/") for cp in custom_page_prefixes)
                    if (detected in ("logseq", "mixed") and parts[0] == "journals") or in_custom_j:
                        section = "journals"
                        is_j = True
                        logical = f"journals/{stem_only}"
                    elif (detected in ("logseq", "mixed") and parts[0] == "pages") or in_custom_p:
                        section = "pages"
                        is_j = False
                        logical = stem_only
                    elif detected == "logseq":
                        continue
                    else:
                        section = parts[0] if len(parts) > 1 else "root"
                        is_j = bool(_JOURNAL_DATE_RE.match(stem_only))
                        logical = rel_posix[:-3]
                    if is_excluded_fn is not None:
                        rel_noext = rel_posix[:-3]
                        if is_excluded_fn(rel_noext, stem_only) or is_excluded_fn(logical, stem_only):
                            continue
                    raw_files.append((section, rel_posix, cur_res / name, logical, is_j, st_e.st_mtime_ns, st_e.st_size))
        except OSError:
            return
        for sub_rel, sub_path in sorted(subdirs, key=lambda x: x[0]):
            _scan_dir(sub_path, sub_rel)

    _scan_dir(root, ".")

    # Track stem collisions explicitly so two same-name files NEVER overwrite each other!
    stem_groups: dict[str, list[tuple[str, str, Path, str, bool, int, int]]] = {}
    for entry in raw_files:
        sec, rel_posix, rf, logical, is_j, m_ns, sz_b = entry
        stem_only = rf.stem
        stem_key = normalize_key(f"journals/{stem_only}" if is_j and sec == "journals" else stem_only)
        stem_groups.setdefault(stem_key, []).append(entry)

    for stem_key, items in sorted(stem_groups.items()):
        if len(items) > 1 and detected in ("logseq", "mixed"):
            res.collisions[stem_key] = [x[1] for x in items]
            for section, rel_posix, rf, _logical, is_j, m_ns, sz_b in items:
                pk = rel_posix[:-3] if rel_posix.lower().endswith(".md") else rel_posix
                jm = _JOURNAL_DATE_RE.match(rf.stem)
                jdate = f"{jm.group(1)}-{jm.group(2)}-{jm.group(3)}" if (is_j and jm) else ""
                res.files.append(VaultFile(
                    page_key=pk, rel_path=rel_posix, abs_path=rf,
                    stem=rf.stem, decoded_name=decode_logseq_stem(rf.stem),
                    section=section, is_journal=is_j, journal_date=jdate,
                    mtime_ns=m_ns, size_bytes=sz_b,
                ))
        else:
            if len(items) > 1:
                res.collisions[stem_key] = [x[1] for x in items]
            for section, rel_posix, rf, logical, is_j, m_ns, sz_b in items:
                jm = _JOURNAL_DATE_RE.match(rf.stem)
                jdate = f"{jm.group(1)}-{jm.group(2)}-{jm.group(3)}" if (is_j and jm) else ""
                res.files.append(VaultFile(
                    page_key=logical, rel_path=rel_posix, abs_path=rf,
                    stem=rf.stem, decoded_name=decode_logseq_stem(rf.stem),
                    section=section, is_journal=is_j, journal_date=jdate,
                    mtime_ns=m_ns, size_bytes=sz_b,
                ))

    res.files.sort(key=lambda vf: vf.page_key)
    return res


@dataclass
class ParsedRef:
    src_line: int
    src_block_id: str
    src_heading_path: str
    raw_target: str
    target_norm: str
    display_text: str
    sub_target: str        # heading anchor `#...` or block id `^...`
    ref_kind: str          # wikilink|page_embed|block_ref|block_embed|md_link|ref_link|image|attachment
    is_embed: bool


@dataclass
class ParsedTag:
    tag_raw: str
    tag_norm: str
    parent_tag_norm: str
    origin: str            # page_prop | yaml | inline
    line_no: int
    block_id: str
    heading_path: str


@dataclass
class ParsedBlock:
    block_id: str          # UUID or Obsidian ^id (or empty)
    block_id_kind: str     # uuid | obsidian | ""
    line_no: int
    end_line_no: int
    parent_line_no: int
    depth: int
    heading_path: str
    is_task: bool
    is_struck: bool
    has_image: bool
    text: str


@dataclass
class ParsedHeader:
    page_format: str       # logseq | obsidian | markdown | mixed
    title: str
    aliases: list[tuple[str, str, int]] = field(default_factory=list)   # (raw, prop_key, line_no)
    tags: list[tuple[str, str, int]] = field(default_factory=list)      # (raw, origin, line_no)
    props: list[tuple[str, str, int]] = field(default_factory=list)     # (key, value, line_no)
    meta_end_line: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParsedDocument:
    header: ParsedHeader
    blocks: list[ParsedBlock] = field(default_factory=list)
    tags: list[ParsedTag] = field(default_factory=list)
    refs: list[ParsedRef] = field(default_factory=list)
    headings: list[tuple[int, int, str]] = field(default_factory=list)  # (line_no, level, text)
    primary_fp: str = ""
    meta_fp: str = ""
    char_count: int = 0
    body_non_meta_chars: int = 0
    is_empty: bool = False
    is_stub: bool = False
    role_hint: str = "content"
    warnings: list[str] = field(default_factory=list)


def _parse_yaml_frontmatter(lines: list[str]) -> tuple[ParsedHeader | None, int]:
    """Parse safe subset of YAML frontmatter (pure stdlib; flags complex YAML explicitly)."""
    if not lines or lines[0].strip() != "---":
        return None, 0
    end_idx = -1
    for i in range(1, min(len(lines), 400)):
        if lines[i].strip() in ("---", "..."):
            end_idx = i
            break
    if end_idx == -1:
        return None, 0

    hdr = ParsedHeader(page_format="obsidian", title="", meta_end_line=end_idx + 1)
    cur_list_key: str | None = None
    for i in range(1, end_idx):
        raw_line = lines[i]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if cur_list_key and (stripped.startswith("- ") or stripped == "-"):
            val = _strip_quotes(stripped[2:].strip())
            if val:
                hdr.props.append((cur_list_key, val, i + 1))
                lk = cur_list_key.casefold()
                if lk in ("aliases", "alias"):
                    hdr.aliases.append((val, cur_list_key, i + 1))
                elif lk in ("tags", "tag"):
                    hdr.tags.append((val, "yaml", i + 1))
            continue
        m = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+):[ \t]*(.*)$", raw_line)
        if not m:
            cur_list_key = None
            if "&" in stripped or "*" in stripped or stripped.startswith("|") or stripped.startswith(">"):
                hdr.warnings.append(f"complex_yaml_unsupported:line_{i+1}")
            continue
        key, val_raw = m.group(1), _strip_inline_yaml_comment(m.group(2).strip())
        lk = key.casefold()
        if not val_raw:
            cur_list_key = key
            continue
        cur_list_key = None
        if val_raw in ("|", ">", "|-", ">-", "|+", ">+") or val_raw.startswith(("&", "*")):
            hdr.warnings.append(f"complex_yaml_unsupported:{key}:line_{i+1}")
            continue
        # Inline YAML list `[a, b]`
        if val_raw.startswith("[") and val_raw.endswith("]"):
            inner = val_raw[1:-1]
            for item in split_property_values(inner):
                hdr.props.append((key, item, i + 1))
                if lk in ("aliases", "alias"):
                    hdr.aliases.append((item, key, i + 1))
                elif lk in ("tags", "tag"):
                    hdr.tags.append((item, "yaml", i + 1))
            continue
        # Scalar / quoted / comma-separated value (split BEFORE stripping outer quotes so `"Foo, Bar"` stays intact!)
        if lk == "title":
            val = _strip_quotes(val_raw)
            hdr.title = val
            hdr.props.append((key, val, i + 1))
        elif lk in ("aliases", "alias"):
            for item in split_property_values(val_raw):
                hdr.aliases.append((item, key, i + 1))
                hdr.props.append((key, item, i + 1))
        elif lk in ("tags", "tag"):
            for item in split_property_values(val_raw):
                hdr.tags.append((item, "yaml", i + 1))
                hdr.props.append((key, item, i + 1))
        else:
            hdr.props.append((key, _strip_quotes(val_raw), i + 1))
    return hdr, end_idx + 1


def parse_header_metadata(raw_text: str) -> ParsedHeader:
    """Level-B fast metadata-only parser: reads ONLY YAML frontmatter or Logseq/Tine page header."""
    text = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    yaml_hdr, start_after_yaml = _parse_yaml_frontmatter(lines)
    if yaml_hdr is not None:
        return yaml_hdr

    hdr = ParsedHeader(page_format="markdown", title="", meta_end_line=0)
    # Logseq / Tine page properties: contiguous `key:: value` lines in first block
    # (may appear bare at top of file OR inside the very first `- ` bullet before any content text).
    saw_prop = False
    in_first_bullet = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            if saw_prop:
                hdr.meta_end_line = i + 1
                break
            i += 1
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            break
        # Optional leading bullet on line 0/first non-empty line
        candidate = line
        if not saw_prop and not in_first_bullet and re.match(r"^[ \t]*-[ \t]+", line):
            candidate = re.sub(r"^[ \t]*-[ \t]+", "", line, count=1)
            in_first_bullet = True
        pm = _PROP_LINE_RE.match(candidate)
        if not pm:
            break
        key, val_raw = pm.group(1), pm.group(2).strip()
        lk = key.casefold()
        # `id::` alone on a normal bullet is a block ID, not a page property
        if lk == "id" and in_first_bullet and not saw_prop:
            break
        saw_prop = True
        hdr.page_format = "logseq"
        hdr.meta_end_line = i + 1
        if lk == "title":
            hdr.title = _strip_quotes(val_raw)
            hdr.props.append((key, hdr.title, i + 1))
        elif lk in ("alias", "aliases"):
            for item in split_property_values(val_raw):
                hdr.aliases.append((item, key, i + 1))
                hdr.props.append((key, item, i + 1))
        elif lk in ("tags", "tag"):
            for item in split_property_values(val_raw):
                hdr.tags.append((item, "page_prop", i + 1))
                hdr.props.append((key, item, i + 1))
        else:
            hdr.props.append((key, val_raw, i + 1))
        i += 1
    return hdr


def _split_wikilink_inner(inner: str) -> tuple[str, str, str]:
    """Split `page#heading|display` (handling GFM table escaped `\\|`) -> `(target_page, sub_target, display_text)`."""
    s = inner.strip().replace("\\|", "|")
    display = ""
    if "|" in s:
        s, display = s.split("|", 1)
        s = s.strip()
        display = display.strip()
    sub = ""
    if "#" in s:
        s, sub = s.split("#", 1)
        s = s.strip()
        sub = sub.strip()
    return s, sub, display


def _classify_md_target(raw_target: str, is_image: bool) -> tuple[str, str, bool]:
    """Classify a Markdown `[label](target)` / `![alt](target)` link."""
    t = raw_target.strip()
    if t.startswith("<") and t.endswith(">"):
        t = t[1:-1].strip()
    # Strip optional title `"title"`
    if " " in t and (t.endswith('"') or t.endswith("'")):
        parts = t.split(None, 1)
        if parts[1].startswith(('"', "'")):
            t = parts[0]
    low = t.lower()
    if is_image:
        return t, "", True
    if low.startswith(("http://", "https://", "mailto:", "tel:", "data:")):
        return t, "", False
    sub = ""
    path_part = t
    if "#" in t:
        path_part, sub = t.split("#", 1)
    decoded = unquote(path_part)
    ext = Path(decoded).suffix.lower()
    if ext in IMAGE_EXTS:
        return decoded, sub, True
    if ext and ext != ".md":
        return decoded, sub, False
    return decoded, sub, False


def _infer_role_hint(
    *,
    is_journal: bool,
    is_empty: bool,
    is_stub: bool,
    body_non_meta_chars: int,
    has_aliases: bool,
    has_tags: bool,
    out_link_count: int,
    heading_count: int,
) -> str:
    if is_journal:
        return "journal"
    if is_empty:
        return "alias_stub" if has_aliases else "empty"
    if is_stub:
        if has_aliases:
            return "alias_stub"
        if has_tags:
            return "tag_hub"
        return "stub"
    if body_non_meta_chars <= 300 and out_link_count >= 5:
        return "index_hub"
    if out_link_count >= 8 and heading_count >= 2:
        return "mixed"
    return "content"


def parse_document(raw_text: str, *, is_journal: bool = False) -> ParsedDocument:
    """Full Level-C structure parser (zero LLM, zero binary reads, pure stdlib)."""
    text = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    hdr = parse_header_metadata(text)
    lines = _mask_multiline_html_comments(lines, hdr.meta_end_line)
    doc = ParsedDocument(
        header=hdr,
        primary_fp=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        meta_fp=hashlib.sha256(
            repr((hdr.title, [(a[0], a[1]) for a in hdr.aliases], [t[0] for t in hdr.tags], [(p[0], p[1]) for p in hdr.props])).encode("utf-8")
        ).hexdigest()[:16],
        char_count=len(text),
        warnings=list(hdr.warnings),
    )

    # Record header tags as ParsedTag immediately
    for t_raw, origin, lno in hdr.tags:
        tn = normalize_tag(t_raw)
        if not tn:
            continue
        parent = tn.rsplit("/", 1)[0] if "/" in tn else ""
        doc.tags.append(ParsedTag(tag_raw=t_raw, tag_norm=tn, parent_tag_norm=parent, origin=origin, line_no=lno, block_id="", heading_path=""))

    # Pass 0 (CM §4.7): Collect reference-style link definitions outside code fences
    ref_defs: dict[str, str] = {}
    fence_char: str | None = None
    fence_len = 0
    for idx in range(hdr.meta_end_line, len(lines)):
        ln = lines[idx]
        fm = _FENCE_OPEN_RE.match(ln)
        if fence_char is not None:
            if fm and fm.group(1)[0] == fence_char and len(fm.group(1)) >= fence_len and not fm.group(2).strip():
                fence_char = None
                fence_len = 0
            continue
        if fm:
            marker, info = fm.group(1), fm.group(2)
            if not (marker[0] == "`" and "`" in info):
                fence_char = marker[0]
                fence_len = len(marker)
            continue
        rd = _REF_DEF_RE.match(ln)
        if rd:
            ref_defs[normalize_key(rd.group(1))] = rd.group(2).strip()

    # Pass 1: Walk body lines tracking fences, headings, blocks, parent chain, tags, refs
    fence_char = None
    fence_len = 0
    heading_stack: list[tuple[int, str]] = []
    block_stack: list[tuple[int, ParsedBlock]] = []
    last_block: ParsedBlock | None = None
    body_chars = 0
    out_link_count = 0
    seen_dynamic = False

    def _cur_heading_path() -> str:
        return " > ".join(h for _, h in heading_stack)

    for idx in range(hdr.meta_end_line, len(lines)):
        line_no = idx + 1
        raw_line = lines[idx]
        fm = _FENCE_OPEN_RE.match(raw_line)
        if fence_char is not None:
            if fm and fm.group(1)[0] == fence_char and len(fm.group(1)) >= fence_len and not fm.group(2).strip():
                fence_char = None
                fence_len = 0
            if last_block is not None:
                last_block.end_line_no = line_no
            continue
        if fm:
            marker, info = fm.group(1), fm.group(2)
            if not (marker[0] == "`" and "`" in info):
                fence_char = marker[0]
                fence_len = len(marker)
                if info.strip().lower().startswith(("dataview", "query", "dataviewjs")) and not seen_dynamic:
                    doc.warnings.append(f"dynamic_query_unsupported:line_{line_no}")
                    seen_dynamic = True
                continue

        if _REF_DEF_RE.match(raw_line):
            continue

        stripped = raw_line.strip()
        if not stripped:
            continue
        body_chars += len(stripped)

        if _DYNAMIC_QUERY_RE.search(raw_line) and not seen_dynamic:
            doc.warnings.append(f"dynamic_query_unsupported:line_{line_no}")
            seen_dynamic = True

        # Check heading (ATX)
        hm = _HEADING_RE.match(raw_line)
        if hm:
            lvl = len(hm.group(1))
            htxt = hm.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= lvl:
                heading_stack.pop()
            heading_stack.append((lvl, htxt))
            doc.headings.append((line_no, lvl, htxt))
            last_block = None
            block_stack.clear()

        # Check Logseq `id:: <uuid>` attached to last_block (block property, NOT page property!)
        pm = _PROP_LINE_RE.match(raw_line)
        if pm and last_block is not None and pm.group(1).casefold() == "id":
            bid_cand = pm.group(2).strip()
            if _LOGSEQ_ID_VAL_RE.match(bid_cand):
                last_block.block_id = bid_cand
                last_block.block_id_kind = "uuid"
                last_block.end_line_no = line_no
                continue

        # Block creation for list items / callouts / standalone paragraphs
        hpath = _cur_heading_path()
        lm = _LIST_ITEM_RE.match(raw_line)
        cm = _CALLOUT_RE.match(raw_line)
        if lm:
            indent = _indent_width(lm.group(1))
            content = lm.group(2).strip()
            while block_stack and block_stack[-1][0] >= indent:
                block_stack.pop()
            parent_lno = block_stack[-1][1].line_no if block_stack else 0
            obs_bid = ""
            obs_kind = ""
            om = _OBSIDIAN_BLOCK_ID_RE.search(content)
            if om:
                obs_bid = om.group(1)
                obs_kind = "obsidian"
            is_task = bool(_TASK_PREFIX_RE.match(content))
            is_struck = bool(_STRUCK_WHOLE_RE.match(content))
            blk = ParsedBlock(
                block_id=obs_bid, block_id_kind=obs_kind,
                line_no=line_no, end_line_no=line_no,
                parent_line_no=parent_lno, depth=len(block_stack),
                heading_path=hpath, is_task=is_task, is_struck=is_struck,
                has_image=False, text=content,
            )
            doc.blocks.append(blk)
            block_stack.append((indent, blk))
            last_block = blk
        elif cm:
            blk = ParsedBlock(
                block_id="", block_id_kind="",
                line_no=line_no, end_line_no=line_no,
                parent_line_no=0, depth=0,
                heading_path=hpath, is_task=False, is_struck=False,
                has_image=False, text=stripped,
            )
            doc.blocks.append(blk)
            last_block = blk
        elif hm is None:
            # Continuation or standalone paragraph line
            obs_bid = ""
            obs_kind = ""
            om = _OBSIDIAN_BLOCK_ID_RE.search(stripped)
            if om:
                obs_bid = om.group(1)
                obs_kind = "obsidian"
            if last_block is not None and _indent_width(raw_line) > (block_stack[-1][0] if block_stack else 0):
                last_block.end_line_no = line_no
                if obs_bid and not last_block.block_id:
                    last_block.block_id = obs_bid
                    last_block.block_id_kind = obs_kind
            else:
                # Standalone paragraph block (keep concise; avoids skipping Obsidian/MD prose blocks)
                if len(doc.blocks) < 2000:
                    blk = ParsedBlock(
                        block_id=obs_bid, block_id_kind=obs_kind,
                        line_no=line_no, end_line_no=line_no,
                        parent_line_no=0, depth=0,
                        heading_path=hpath, is_task=False,
                        is_struck=bool(_STRUCK_WHOLE_RE.match(stripped)),
                        has_image=False, text=stripped,
                    )
                    doc.blocks.append(blk)
                    last_block = blk

        cur_bid = last_block.block_id if last_block is not None else ""
        masked = _mask_inline_code_and_urls(raw_line)

        # Inline tags only after masking code, URLs, AND Markdown link destinations
        # (and skip ATX heading marker `# ` itself!).
        tag_surface = _mask_md_link_destinations(masked)
        if hm:
            tag_surface = " " * len(hm.group(1)) + tag_surface[len(hm.group(1)):]
        for mt in _TAG_MULTI_RE.finditer(tag_surface):
            tr = mt.group(1).strip()
            tn = normalize_tag(tr)
            if tn:
                doc.tags.append(ParsedTag(
                    tag_raw=tr, tag_norm=tn,
                    parent_tag_norm=tn.rsplit("/", 1)[0] if "/" in tn else "",
                    origin="inline", line_no=line_no, block_id=cur_bid, heading_path=hpath,
                ))
        tag_surface_no_multi = _TAG_MULTI_RE.sub(lambda m: " " * len(m.group(0)), tag_surface)
        for st_m in _TAG_SINGLE_RE.finditer(tag_surface_no_multi):
            tok = st_m.group(1)
            if _is_valid_inline_tag(tok):
                clean_tok = tok.rstrip("，。；：、！？）】」』")
                tn = normalize_tag(clean_tok)
                if tn:
                    doc.tags.append(ParsedTag(
                        tag_raw=clean_tok, tag_norm=tn,
                        parent_tag_norm=tn.rsplit("/", 1)[0] if "/" in tn else "",
                        origin="inline", line_no=line_no, block_id=cur_bid, heading_path=hpath,
                    ))

        # Logseq page/block embeds
        for em in _PAGE_EMBED_LOGSEQ_RE.finditer(masked):
            tp, sub, disp = _split_wikilink_inner(em.group(1))
            if tp:
                out_link_count += 1
                doc.refs.append(ParsedRef(line_no, cur_bid, hpath, tp, normalize_key(tp), disp, sub, "page_embed", True))
        for bm in _BLOCK_EMBED_LOGSEQ_RE.finditer(masked):
            bid_ref = bm.group(1)
            out_link_count += 1
            doc.refs.append(ParsedRef(line_no, cur_bid, hpath, bid_ref, bid_ref.casefold(), "", "", "block_embed", True))
        masked_no_embeds = _BLOCK_EMBED_LOGSEQ_RE.sub(lambda m: " " * len(m.group(0)), masked)
        masked_no_embeds = _PAGE_EMBED_LOGSEQ_RE.sub(lambda m: " " * len(m.group(0)), masked_no_embeds)

        for br in _BLOCK_REF_LOGSEQ_RE.finditer(masked_no_embeds):
            bid_ref = br.group(1)
            out_link_count += 1
            doc.refs.append(ParsedRef(line_no, cur_bid, hpath, bid_ref, bid_ref.casefold(), "", "", "block_ref", False))

        # Obsidian embeds `![[...]]` (images, PDFs, notes, headings, block IDs)
        for oe in _OBS_EMBED_RE.finditer(masked_no_embeds):
            tp, sub, disp = _split_wikilink_inner(oe.group(1))
            if not tp:
                continue
            ext = Path(tp).suffix.lower()
            if ext in IMAGE_EXTS:
                rk = "image"
                if last_block is not None:
                    last_block.has_image = True
            elif ext and ext != ".md":
                rk = "attachment"
            else:
                rk = "page_embed"
                out_link_count += 1
            doc.refs.append(ParsedRef(line_no, cur_bid, hpath, tp, normalize_key(tp), disp, sub, rk, True))

        # Wikilinks `[[...]]` (skipping those inside `![[...]]` and `{{embed [[...]]}}` and `#[[...]]`)
        wl_surface = _OBS_EMBED_RE.sub(lambda m: " " * len(m.group(0)), masked_no_embeds)
        wl_surface = _TAG_MULTI_RE.sub(lambda m: " " * len(m.group(0)), wl_surface)
        for wm in _WIKILINK_RE.finditer(wl_surface):
            tp, sub, disp = _split_wikilink_inner(wm.group(1))
            if not tp and sub:
                # Same-page heading anchor `[[#heading]]`
                continue
            if tp:
                out_link_count += 1
                doc.refs.append(ParsedRef(line_no, cur_bid, hpath, tp, normalize_key(tp), disp, sub, "wikilink", False))

        # Markdown images `![alt](path)`
        for im in _MD_IMAGE_RE.finditer(masked_no_embeds):
            alt, raw_t = im.group(1).strip(), im.group(2).strip()
            t_clean, sub, is_img = _classify_md_target(raw_t, is_image=True)
            if last_block is not None:
                last_block.has_image = True
            doc.refs.append(ParsedRef(line_no, cur_bid, hpath, t_clean, normalize_key(t_clean), alt, sub, "image", True))

        # Markdown links `[label](path)`
        for ml in _MD_LINK_RE.finditer(masked_no_embeds):
            lbl, raw_t = ml.group(1).strip(), ml.group(2).strip()
            t_clean, sub, is_img = _classify_md_target(raw_t, is_image=False)
            if t_clean.lower().startswith(("http://", "https://", "mailto:", "tel:", "data:")):
                continue
            if not t_clean:
                continue
            ext = Path(t_clean).suffix.lower()
            if is_img:
                rk = "image"
            elif ext and ext != ".md":
                rk = "attachment"
            else:
                rk = "md_link"
                out_link_count += 1
            doc.refs.append(ParsedRef(line_no, cur_bid, hpath, t_clean, normalize_key(t_clean), lbl, sub, rk, is_img))

        # Reference-style links `[label][ref]`
        for rl in _REF_LINK_USE_RE.finditer(wl_surface):
            lbl = rl.group(1).strip()
            key_r = normalize_key(rl.group(2).strip() or lbl)
            if key_r in ref_defs:
                dest = ref_defs[key_r]
                t_clean, sub, is_img = _classify_md_target(dest, is_image=False)
                if not t_clean.lower().startswith(("http://", "https://", "mailto:", "tel:", "data:")) and t_clean:
                    rk = "image" if is_img else ("attachment" if (Path(t_clean).suffix.lower() not in ("", ".md")) else "ref_link")
                    if rk == "ref_link":
                        out_link_count += 1
                    doc.refs.append(ParsedRef(line_no, cur_bid, hpath, t_clean, normalize_key(t_clean), lbl, sub, rk, is_img))

    # Set page format refinement if Obsidian syntax detected without YAML
    if hdr.page_format == "markdown":
        if any(r.ref_kind == "block_ref" for r in doc.refs):
            hdr.page_format = "logseq"
        elif any(b.block_id_kind == "obsidian" for b in doc.blocks):
            hdr.page_format = "obsidian"

    doc.body_non_meta_chars = body_chars
    doc.is_empty = (body_chars == 0)
    doc.is_stub = (0 < body_chars <= 80)
    doc.role_hint = _infer_role_hint(
        is_journal=is_journal,
        is_empty=doc.is_empty,
        is_stub=doc.is_stub,
        body_non_meta_chars=body_chars,
        has_aliases=bool(hdr.aliases),
        has_tags=bool(doc.tags),
        out_link_count=out_link_count,
        heading_count=len(doc.headings),
    )
    return doc
