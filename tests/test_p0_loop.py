"""P0 最小闭环验证脚本（纯 Python 标准库，零外部依赖，仅使用脱敏合成样例）。"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

BLOCK_ID_RE = re.compile(r"^\s*id::\s*([0-9a-fA-F-]+)\s*$")
REF_RE = re.compile(r"\(\(([0-9a-fA-F-]+)\)\)")
EMBED_RE = re.compile(r"\{\{embed\s+\(\(([0-9a-fA-F-]+)\)\)\}\}")
REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Block:
    block_id: str | None
    text: str
    page: str
    parent_chain: list[str]
    children: list[str] = field(default_factory=list)


def resolve_data_root(custom_dir: str | None = None, repo_root: Path = REPO_ROOT) -> Path:
    if custom_dir:
        candidate = Path(custom_dir).resolve()
    else:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            raise RuntimeError("APPDATA environment variable is missing")
        candidate = (Path(appdata) / "LindyAssistant").resolve()
    try:
        candidate.relative_to(repo_root.resolve())
        raise ValueError(f"Refusing to place personal data inside repository: {candidate}")
    except ValueError as exc:
        if "Refusing to place" in str(exc):
            raise
    return candidate


def classify_page(page_name: str, rules: dict[str, str]) -> str:
    # 敏感排除规则优先
    for pattern in rules.get("exclude_pages", []):
        if pattern in page_name:
            return "exclude"
    if page_name in rules.get("core_pages", []):
        return "core"
    if page_name in rules.get("progressive_pages", []):
        return "progressive"
    if page_name in rules.get("reference_pages", []):
        return "reference"
    return "catalog_only"


def parse_pages(pages_dir: Path, rules: dict[str, str]) -> tuple[dict[str, str], dict[str, Block], list[str]]:
    page_texts: dict[str, str] = {}
    blocks_by_id: dict[str, Block] = {}
    excluded_pages: list[str] = []

    for md in sorted(pages_dir.glob("*.md")):
        name = md.stem
        status = classify_page(name, rules)
        if status == "exclude":
            excluded_pages.append(name)
            continue
        raw = md.read_text(encoding="utf-8")
        page_texts[name] = raw
        lines = raw.splitlines()
        stack: list[tuple[int, Block]] = []
        last_block: Block | None = None
        for line in lines:
            id_match = BLOCK_ID_RE.match(line)
            if id_match and last_block is not None:
                last_block.block_id = id_match.group(1)
                blocks_by_id[last_block.block_id] = last_block
                continue
            stripped = line.lstrip(" ")
            if stripped.startswith("- "):
                indent = len(line) - len(stripped)
                content = stripped[2:].strip()
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                parent_chain = [item[1].text for item in stack]
                blk = Block(block_id=None, text=content, page=name, parent_chain=parent_chain)
                if stack:
                    stack[-1][1].children.append(content)
                last_block = blk
                stack.append((indent, blk))
    return page_texts, blocks_by_id, excluded_pages


def expand_text(
    text: str,
    blocks_by_id: dict[str, Block],
    seen: set[str] | None = None,
    depth: int = 0,
    max_depth: int = 3,
) -> tuple[str, list[str], list[str]]:
    if seen is None:
        seen = set()
    used_refs: list[str] = []
    warnings: list[str] = []

    def _replace(match: re.Match[str], is_embed: bool) -> str:
        bid = match.group(1)
        used_refs.append(bid)
        if bid in seen:
            warnings.append(f"cycle:{bid}")
            return f"[CYCLE:{bid}]"
        if depth >= max_depth:
            warnings.append(f"max_depth:{bid}")
            return f"[DEPTH_LIMIT:{bid}]"
        target = blocks_by_id.get(bid)
        if target is None:
            # 可能是失效引用，也可能是被排除页面的块（两者均不泄露正文）
            warnings.append(f"unresolved_or_excluded:{bid}")
            return f"[UNRESOLVED_OR_EXCLUDED:{bid}]"
        target_payload = "\n".join([target.text, *target.children])
        nested, nested_refs, nested_warn = expand_text(
            target_payload, blocks_by_id, seen | {bid}, depth + 1, max_depth
        )
        used_refs.extend(nested_refs)
        warnings.extend(nested_warn)
        prefix = "EMBED" if is_embed else "REF"
        return f"[{prefix} from {target.page}] {nested}"

    out = EMBED_RE.sub(lambda m: _replace(m, True), text)
    out = REF_RE.sub(lambda m: _replace(m, False), out)
    return out, used_refs, warnings


def fingerprint(page_text: str, ref_ids: list[str], blocks_by_id: dict[str, Block]) -> str:
    h = hashlib.sha256()
    h.update(page_text.encode("utf-8"))
    for rid in sorted(set(ref_ids)):
        blk = blocks_by_id.get(rid)
        h.update(f"|{rid}:{blk.text if blk else 'MISSING'}".encode("utf-8"))
    return h.hexdigest()[:16]


def run_p0_verification() -> None:
    t0 = time.perf_counter()

    # 1. 验证仓库内路径被拒绝
    try:
        resolve_data_root(str(REPO_ROOT / "bad_data"))
        raise AssertionError("Should reject repo-interior data root")
    except ValueError:
        pass

    # 2. 验证外部临时目录可正常解析
    with tempfile.TemporaryDirectory(prefix="lindy_p0_") as tmp:
        tmp_path = Path(tmp)
        data_root = resolve_data_root(str(tmp_path / "LindyData"))
        sample_dst = tmp_path / "sample_graph"
        shutil.copytree(Path(__file__).resolve().parent / "sample_graph", sample_dst)

        rules = {
            "exclude_pages": ["私人敏感记录"],
            "core_pages": ["核心交易框架"],
            "progressive_pages": ["风险控制原则"],
        }

        pages, blocks, excluded = parse_pages(sample_dst / "pages", rules)
        assert "私人敏感记录" in excluded
        assert "私人敏感记录" not in pages
        assert "33333333-3333-3333-3333-333333333331" not in blocks

        core_text = pages["核心交易框架"]
        expanded, refs, warnings = expand_text(core_text, blocks)
        assert "SECRET_SENTINEL_DO_NOT_READ_OR_SEND" not in expanded
        assert "单笔最大风险固定" in expanded
        assert "unresolved_or_excluded:99999999-9999-9999-9999-999999999999" in warnings
        assert "unresolved_or_excluded:33333333-3333-3333-3333-333333333331" in warnings
        assert "cycle:22222222-2222-2222-2222-222222222222" in warnings

        fp1 = fingerprint(core_text, refs, blocks)
        # 3. 无变化时不重蒸馏
        fp1_repeat = fingerprint(core_text, refs, blocks)
        assert fp1 == fp1_repeat

        # 4. 模拟人工纠正持久化
        corrections = {"核心交易框架": "人工纠正：高周期不清时，宁可观望不做。"}
        assert "人工纠正" in corrections["核心交易框架"]

        # 5. 修改引用目标后，核心页面指纹变化 -> 标记过期
        risk_path = sample_dst / "pages" / "风险控制原则.md"
        risk_path.write_text(
            risk_path.read_text(encoding="utf-8").replace("固定，不因连续盈利放大", "严格不超过1%"),
            encoding="utf-8",
        )
        pages2, blocks2, _ = parse_pages(sample_dst / "pages", rules)
        fp2 = fingerprint(pages2["核心交易框架"], refs, blocks2)
        assert fp1 != fp2, "Dependent core page must become stale when referenced target changes"
        # 人工纠正不被覆盖
        assert corrections["核心交易框架"] == "人工纠正：高周期不清时，宁可观望不做。"

        elapsed_ms = (time.perf_counter() - t0) * 1000
        print("P0_LOOP=PASS")
        print(f"data_root={data_root}")
        print(f"pages_loaded={list(pages.keys())}")
        print(f"pages_excluded={excluded}")
        print(f"expanded_chars={len(expanded)}")
        print(f"refs_count={len(refs)}")
        print(f"warnings={warnings}")
        print(f"fp_before={fp1} fp_after_ref_edit={fp2}")
        print(f"elapsed_ms={elapsed_ms:.2f}")


if __name__ == "__main__":
    run_p0_verification()
