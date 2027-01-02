"""Logseq OG outline tree parser with strict scope enforcement, multi-line continuation,
journals support, page embeds, code-fence awareness, duplicate-UUID warnings,
and expansion-time work/char/depth budgets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .locator import build_page_index
from .scope import ScopeRules, ScopeState, can_catalog, can_read_body, classify_page

BLOCK_ID_RE = re.compile(r"^\s*id::\s*([0-9a-fA-F-]+)\s*$")
REF_RE = re.compile(r"\(\(([0-9a-fA-F-]+)\)\)")
BLOCK_EMBED_RE = re.compile(r"\{\{embed\s+\(\(([0-9a-fA-F-]+)\)\)\}\}")
PAGE_EMBED_RE = re.compile(r"\{\{embed\s+\[\[([^\]]+)\]\]\}\}")
ATTACHMENT_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^\s*```")


def _indent_width(line: str, tab_width: int = 2) -> tuple[int, str]:
    width = 0
    idx = 0
    while idx < len(line):
        ch = line[idx]
        if ch == " ":
            width += 1
        elif ch == "\t":
            width += tab_width
        else:
            break
        idx += 1
    return width, line[idx:]


@dataclass
class Block:
    block_id: str | None
    text: str
    page: str
    parent_chain: list[str]
    depth: int = 0
    children: list["Block"] = field(default_factory=list)

    def subtree_lines(self, rel_depth: int = 0) -> list[str]:
        indent = "  " * rel_depth
        if rel_depth == 0:
            lines = [self.text]
        else:
            part_lines = self.text.splitlines() or [""]
            lines = [f"{indent}- {part_lines[0]}"] + [f"{indent}  {pl}" for pl in part_lines[1:]]
        for child in self.children:
            lines.extend(child.subtree_lines(rel_depth + 1))
        return lines

    def subtree_text(self) -> str:
        return "\n".join(self.subtree_lines(0))


@dataclass
class ParsedGraph:
    catalog: dict[str, tuple[ScopeState, Path]]
    page_texts: dict[str, str]
    blocks_by_id: dict[str, Block]
    excluded_pages: list[str]
    catalog_only_pages: list[str]
    page_states: dict[str, ScopeState]
    warnings: list[str] = field(default_factory=list)


def validate_graph_dir(graph_dir: Path) -> None:
    if not graph_dir.exists() or not graph_dir.is_dir():
        raise FileNotFoundError(f"Graph directory does not exist: {graph_dir}")
    if not (graph_dir / "pages").is_dir() and not (graph_dir / "journals").is_dir():
        raise ValueError(f"Invalid graph directory (missing pages/ and journals/): {graph_dir}")


def iter_graph_files(graph_dir: Path) -> list[tuple[str, Path]]:
    """Return sorted (logical_page_name, file_path) across pages/, journals/, and subdirectories."""
    validate_graph_dir(graph_dir)
    return build_page_index(graph_dir).sorted_items()


def extract_attachments(raw_text: str) -> list[dict[str, str]]:
    """Extract markdown image/attachment references without reading binary contents."""
    items: list[dict[str, str]] = []
    for label, target in ATTACHMENT_RE.findall(raw_text):
        items.append({"label": label.strip(), "target": target.strip()})
    return items


def extract_outline_summary(raw_text: str, max_depth: int = 3, max_items: int = 120) -> list[dict[str, object]]:
    """Return a compact outline tree for large pages without returning full body text."""
    items: list[dict[str, object]] = []
    in_fence = False
    for line_no, line in enumerate(raw_text.splitlines(), start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        indent, rest = _indent_width(line)
        if not rest.startswith("- "):
            continue
        depth = indent // 2
        if depth >= max_depth:
            continue
        text = rest[2:].strip()
        if len(text) > 140:
            text = text[:140] + "…"
        items.append({"line": line_no, "depth": depth, "text": text})
        if len(items) >= max_items:
            break
    return items


def parse_markdown_outline(page_name: str, raw_text: str) -> tuple[dict[str, Block], list[str]]:
    """Parse a single page into a recursive Block tree, preserving multi-line continuations."""
    blocks_by_id: dict[str, Block] = {}
    warnings: list[str] = []
    stack: list[tuple[int, Block]] = []
    last_block: Block | None = None
    in_fence = False

    for line in raw_text.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            if last_block is not None:
                last_block.text = f"{last_block.text}\n{line.strip()}"
            continue

        if not in_fence:
            id_match = BLOCK_ID_RE.match(line)
            if id_match and last_block is not None:
                bid = id_match.group(1)
                if bid in blocks_by_id:
                    warnings.append(f"duplicate_id:{bid}:{page_name}")
                last_block.block_id = bid
                blocks_by_id[bid] = last_block
                continue

            indent, rest = _indent_width(line)
            if rest.startswith("- "):
                content = rest[2:].strip()
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                parent_chain = [item[1].text for item in stack]
                blk = Block(
                    block_id=None,
                    text=content,
                    page=page_name,
                    parent_chain=parent_chain,
                    depth=len(stack),
                )
                if stack:
                    stack[-1][1].children.append(blk)
                last_block = blk
                stack.append((indent, blk))
                continue

        # Multi-line continuation text belonging to the active block (or inside a code fence)
        if last_block is not None and (line.strip() or in_fence):
            last_block.text = f"{last_block.text}\n{line.strip()}"

    return blocks_by_id, warnings


def parse_graph(graph_dir: Path, rules: ScopeRules) -> ParsedGraph:
    """Scan pages/ and journals/ honoring the 5-state scope rules."""
    catalog: dict[str, tuple[ScopeState, Path]] = {}
    page_texts: dict[str, str] = {}
    blocks_by_id: dict[str, Block] = {}
    excluded_pages: list[str] = []
    catalog_only_pages: list[str] = []
    page_states: dict[str, ScopeState] = {}
    warnings: list[str] = []

    for name, md in iter_graph_files(graph_dir):
        state = classify_page(name, rules)
        page_states[name] = state

        if not can_catalog(state):
            excluded_pages.append(name)
            continue

        catalog[name] = (state, md)
        if not can_read_body(state):
            catalog_only_pages.append(name)
            continue

        try:
            raw = md.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            warnings.append(f"read_error:{name}:{type(exc).__name__}")
            continue

        page_texts[name] = raw
        page_blocks, page_warnings = parse_markdown_outline(name, raw)
        warnings.extend(page_warnings)
        for bid, blk in page_blocks.items():
            if bid in blocks_by_id:
                warnings.append(f"duplicate_id_cross_page:{bid}:{name}")
            blocks_by_id[bid] = blk

    return ParsedGraph(
        catalog=catalog,
        page_texts=page_texts,
        blocks_by_id=blocks_by_id,
        excluded_pages=excluded_pages,
        catalog_only_pages=catalog_only_pages,
        page_states=page_states,
        warnings=warnings,
    )


def expand_text(
    text: str,
    blocks_by_id: dict[str, Block],
    page_texts: dict[str, str] | None = None,
    seen: set[str] | None = None,
    depth: int = 0,
    max_depth: int = 4,
    max_chars: int = 8000,
    max_expansions: int = 64,
    _budget: list[int] | None = None,
) -> tuple[str, list[tuple[str, str, bool]], list[str]]:
    """Expand block refs, block embeds, and page embeds with budget guards.

    Returns (expanded_text, deps, warnings).
    Each dep is (dst_page_or_empty, dst_block_id_or_empty, is_embed).
    """
    if seen is None:
        seen = set()
    if _budget is None:
        _budget = [0]
    deps: list[tuple[str, str, bool]] = []
    warnings: list[str] = []

    def _check_budget(tag: str) -> bool:
        _budget[0] += 1
        if _budget[0] > max_expansions:
            warnings.append(f"expansion_budget_exceeded:{tag}")
            return False
        return True

    def _replace_page_embed(match: re.Match[str]) -> str:
        target_page = match.group(1).strip()
        deps.append((target_page, "", True))
        if not _check_budget(target_page):
            return f"[BUDGET_LIMIT:{target_page}]"
        if f"page:{target_page}" in seen:
            warnings.append(f"cycle_page:{target_page}")
            return f"[CYCLE_PAGE:{target_page}]"
        if depth >= max_depth:
            warnings.append(f"max_depth_page:{target_page}")
            return f"[DEPTH_LIMIT_PAGE:{target_page}]"
        body = (page_texts or {}).get(target_page)
        if body is None:
            warnings.append(f"unresolved_or_restricted_page:{target_page}")
            return f"[UNRESOLVED_OR_RESTRICTED_PAGE:{target_page}]"
        nested, nested_deps, nested_warn = expand_text(
            body, blocks_by_id, page_texts, seen | {f"page:{target_page}"},
            depth + 1, max_depth, max_chars, max_expansions, _budget,
        )
        deps.extend(nested_deps)
        warnings.extend(nested_warn)
        return f"[PAGE_EMBED from {target_page}]\n{nested}"

    def _replace_block(match: re.Match[str], is_embed: bool) -> str:
        bid = match.group(1)
        target = blocks_by_id.get(bid)
        deps.append((target.page if target else "", bid, is_embed))
        if not _check_budget(bid):
            return f"[BUDGET_LIMIT:{bid}]"
        if bid in seen:
            warnings.append(f"cycle:{bid}")
            return f"[CYCLE:{bid}]"
        if depth >= max_depth:
            warnings.append(f"max_depth:{bid}")
            return f"[DEPTH_LIMIT:{bid}]"
        if target is None:
            warnings.append(f"unresolved_or_restricted:{bid}")
            return f"[UNRESOLVED_OR_RESTRICTED:{bid}]"
        payload = target.subtree_text() if is_embed else target.text
        nested, nested_deps, nested_warn = expand_text(
            payload, blocks_by_id, page_texts, seen | {bid},
            depth + 1, max_depth, max_chars, max_expansions, _budget,
        )
        deps.extend(nested_deps)
        warnings.extend(nested_warn)
        kind = "EMBED" if is_embed else "REF"
        return f"[{kind} from {target.page}] {nested}"

    out = PAGE_EMBED_RE.sub(_replace_page_embed, text)
    out = BLOCK_EMBED_RE.sub(lambda m: _replace_block(m, True), out)
    out = REF_RE.sub(lambda m: _replace_block(m, False), out)
    if len(out) > max_chars:
        warnings.append(f"truncated:{len(out)}>{max_chars}")
        out = out[:max_chars] + "\n[TRUNCATED]"
    return out, deps, warnings


_COLLAPSIBLE_WARN_PREFIXES = (
    "expansion_budget_exceeded:",
    "unresolved_or_restricted:",
    "unresolved_or_restricted_page:",
    "max_depth:",
    "max_depth_page:",
    "cycle:",
    "cycle_page:",
    "ambiguous_page:",
)


def summarize_warnings(warnings: list[str], *, sample_limit: int = 5) -> dict[str, object]:
    """Deterministically fold repetitive per-UUID/per-page warnings while preserving honesty.

    Never drops truncation facts or hides that items were omitted; keeps at most `sample_limit`
    representative samples per category so callers can inspect or resume without token bloat.
    """
    if not warnings:
        return {"total": 0, "collapsed": False, "categories": {}, "other": []}
    cats: dict[str, list[str]] = {}
    other: list[str] = []
    for w in warnings:
        ws = str(w)
        matched_prefix = None
        for pref in _COLLAPSIBLE_WARN_PREFIXES:
            if ws.startswith(pref):
                matched_prefix = pref[:-1]
                cats.setdefault(matched_prefix, []).append(ws[len(pref):])
                break
        if matched_prefix is None:
            other.append(ws)
    cat_summary: dict[str, dict[str, object]] = {}
    total_saved = 0
    for cname, vals in sorted(cats.items()):
        uniq_vals = list(dict.fromkeys(vals))
        samp = uniq_vals[:sample_limit]
        entry: dict[str, object] = {"count": len(vals), "unique_count": len(uniq_vals)}
        if samp:
            entry["sample"] = samp
        if len(uniq_vals) > len(samp):
            entry["more"] = len(uniq_vals) - len(samp)
            total_saved += len(vals) - len(samp)
        cat_summary[cname] = entry
    critical_other = [w for w in other if w.startswith("truncated:")]
    normal_other = [w for w in other if not w.startswith("truncated:")]
    kept_other = critical_other + normal_other[:10]
    other_more = max(0, len(normal_other) - 10)
    out_sum: dict[str, object] = {
        "total": len(warnings),
        "collapsed": (total_saved > 0) or (other_more > 0),
        "categories": cat_summary,
        "other": kept_other,
    }
    if other_more > 0:
        out_sum["other_more"] = other_more
    return out_sum
