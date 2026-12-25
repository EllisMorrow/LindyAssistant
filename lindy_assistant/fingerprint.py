"""Content + recursive dependency fingerprinting (including multi-line text and page embeds)."""
from __future__ import annotations

import hashlib
import json

from .parser import Block


def compute_page_fingerprint(
    page_text: str,
    deps: list[tuple[str, str, bool]],
    blocks_by_id: dict[str, Block],
    page_texts: dict[str, str] | None = None,
) -> str:
    """Compute SHA-256 fingerprint covering:
    - page raw text (including multi-line continuations)
    - every block ref/embed (target page, full parent_chain, full block text, and subtree if embed)
    - every page embed (full target page text)
    """
    h = hashlib.sha256()
    h.update(page_text.encode("utf-8"))

    # Deduplicate block deps keeping strongest (embed=True beats ref=False)
    block_deps: dict[str, bool] = {}
    page_embed_deps: set[str] = set()
    for dst_page, bid, is_embed in deps:
        if bid:
            block_deps[bid] = block_deps.get(bid, False) or is_embed
        elif dst_page and is_embed:
            page_embed_deps.add(dst_page)

    for bid in sorted(block_deps):
        is_embed = block_deps[bid]
        blk = blocks_by_id.get(bid)
        if blk is None:
            h.update(f"|b:{bid}:MISSING".encode("utf-8"))
        else:
            payload = {
                "page": blk.page,
                "parents": blk.parent_chain,
                "text": blk.text,
                "subtree": blk.subtree_text() if is_embed else "",
            }
            h.update(f"|b:{bid}:{json.dumps(payload, ensure_ascii=False, sort_keys=True)}".encode("utf-8"))

    for pname in sorted(page_embed_deps):
        body = (page_texts or {}).get(pname)
        h.update(f"|p:{pname}:{body if body is not None else 'MISSING'}".encode("utf-8"))

    return h.hexdigest()[:16]
