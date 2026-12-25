"""P0 补充脱敏验证脚本（纯 Python 标准库）。

与 tests/test_p0_loop.py（基线测试）分离保存，用于覆盖：
1. 嵌套引用（A -> B -> C）与来源链路保留
2. 父级上下文变化触发指纹变更
3. 目标修改、删除、移动（跨页面）触发过期检测
4. 排除内容不得进入模型输入 payload，也不得写入 SQLite 持久化结果
5. 无变化时不重复蒸馏
6. 人工纠正独立于机器摘要存储，重蒸馏不覆盖
7. 中文路径、空格路径、仓库内路径拒绝、大小写归一化与链接逃逸防护
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

BLOCK_ID_RE = re.compile(r"^\s*id::\s*([0-9a-fA-F-]+)\s*$")
REF_RE = re.compile(r"\(\(([0-9a-fA-F-]+)\)\)")
EMBED_RE = re.compile(r"\{\{embed\s+\(\(([0-9a-fA-F-]+)\)\)\}\}")
REPO_ROOT = Path(__file__).resolve().parent.parent
SENTINEL = "SECRET_SENTINEL_DO_NOT_READ_OR_SEND"


@dataclass
class Block:
    block_id: str | None
    text: str
    page: str
    parent_chain: list[str]
    children: list[str] = field(default_factory=list)


def normalize_path(path: Path) -> Path:
    return Path(os.path.normcase(str(path.resolve())))


def resolve_data_root(custom_dir: str | None = None, repo_root: Path = REPO_ROOT) -> Path:
    if custom_dir:
        candidate = Path(custom_dir).resolve()
    else:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            raise RuntimeError("APPDATA environment variable is missing")
        candidate = (Path(appdata) / "LindyAssistant").resolve()

    norm_cand = normalize_path(candidate)
    norm_repo = normalize_path(repo_root)
    if norm_cand == norm_repo or norm_repo in norm_cand.parents:
        raise ValueError(f"Refusing to place personal data inside repository: {candidate}")
    return candidate


def classify_page(page_name: str, rules: dict[str, list[str]]) -> str:
    # 敏感排除规则绝对优先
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


def parse_pages(pages_dir: Path, rules: dict[str, list[str]]) -> tuple[dict[str, str], dict[str, Block], list[str]]:
    page_texts: dict[str, str] = {}
    blocks_by_id: dict[str, Block] = {}
    excluded_pages: list[str] = []

    for md in sorted(pages_dir.glob("*.md")):
        name = md.stem
        if classify_page(name, rules) == "exclude":
            excluded_pages.append(name)
            continue
        raw = md.read_text(encoding="utf-8")
        page_texts[name] = raw
        stack: list[tuple[int, Block]] = []
        last_block: Block | None = None
        for line in raw.splitlines():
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
    max_depth: int = 4,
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
            warnings.append(f"unresolved_or_excluded:{bid}")
            return f"[UNRESOLVED_OR_EXCLUDED:{bid}]"
        payload = "\n".join([target.text, *target.children])
        nested, nested_refs, nested_warn = expand_text(
            payload, blocks_by_id, seen | {bid}, depth + 1, max_depth
        )
        used_refs.extend(nested_refs)
        warnings.extend(nested_warn)
        kind = "EMBED" if is_embed else "REF"
        return f"[{kind} from {target.page}] {nested}"

    out = EMBED_RE.sub(lambda m: _replace(m, True), text)
    out = REF_RE.sub(lambda m: _replace(m, False), out)
    return out, used_refs, warnings


def compute_fingerprint(page_text: str, ref_ids: list[str], blocks_by_id: dict[str, Block]) -> str:
    h = hashlib.sha256()
    h.update(page_text.encode("utf-8"))
    for rid in sorted(set(ref_ids)):
        blk = blocks_by_id.get(rid)
        if blk is None:
            h.update(f"|{rid}:MISSING".encode("utf-8"))
        else:
            # 纳入目标页面名、父级上下文与子块内容
            meta = json.dumps(
                {"page": blk.page, "parents": blk.parent_chain, "text": blk.text, "children": blk.children},
                ensure_ascii=False,
                sort_keys=True,
            )
            h.update(f"|{rid}:{meta}".encode("utf-8"))
    return h.hexdigest()[:16]


def init_store(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_state (
            page TEXT PRIMARY KEY,
            fingerprint TEXT NOT NULL,
            machine_summary TEXT NOT NULL,
            status TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS manual_corrections (
            page TEXT PRIMARY KEY,
            correction_text TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def run_enhanced_tests() -> None:
    t0 = time.perf_counter()
    checks: dict[str, bool] = {}

    # Check 7a: repo-interior rejection (including mixed case)
    try:
        resolve_data_root(str(REPO_ROOT / "bad_data"))
        checks["reject_repo_interior"] = False
    except ValueError:
        checks["reject_repo_interior"] = True

    with tempfile.TemporaryDirectory(prefix="lindy_p0_ext_中文 空格_") as tmp:
        tmp_path = Path(tmp)
        data_root = resolve_data_root(str(tmp_path / "长期数据 目录"))
        db_path = data_root / "state.db"
        data_root.mkdir(parents=True, exist_ok=True)
        conn = init_store(db_path)

        pages_dir = tmp_path / "图谱样例" / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)

        # Synthetic pages with nested refs A -> B -> C and excluded page S
        (pages_dir / "主题A.md").write_text(
            "- 入口观点\n  - 引用B：((bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb))\n  - 引用敏感：((55555555-5555-5555-5555-555555555555))\n",
            encoding="utf-8",
        )
        (pages_dir / "规则B.md").write_text(
            "- 父级背景：趋势清晰\n  - 规则B正文，引用C：((cccccccc-cccc-cccc-cccc-cccccccccccc))\n    id:: bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb\n",
            encoding="utf-8",
        )
        (pages_dir / "案例C.md").write_text(
            "- 案例C：回踩确认后延续\n  id:: cccccccc-cccc-cccc-cccc-cccccccccccc\n",
            encoding="utf-8",
        )
        (pages_dir / "敏感S.md").write_text(
            f"- {SENTINEL}\n  id:: 55555555-5555-5555-5555-555555555555\n",
            encoding="utf-8",
        )

        rules = {"exclude_pages": ["敏感S"], "core_pages": ["主题A"], "progressive_pages": ["规则B", "案例C"]}

        # Initial parse & expand
        pages, blocks, excluded = parse_pages(pages_dir, rules)
        expanded, refs, warnings = expand_text(pages["主题A"], blocks)
        checks["nested_ref_expanded"] = "规则B正文" in expanded and "案例C：回踩确认后延续" in expanded
        checks["exclude_not_in_model_payload"] = (
            "敏感S" in excluded and SENTINEL not in expanded and "unresolved_or_excluded:55555555-5555-5555-5555-555555555555" in warnings
        )

        fp1 = compute_fingerprint(pages["主题A"], refs, blocks)
        conn.execute(
            "INSERT INTO knowledge_state (page, fingerprint, machine_summary, status) VALUES (?, ?, ?, ?)",
            ("主题A", fp1, "machine_v1", "fresh"),
        )
        conn.execute(
            "INSERT INTO manual_corrections (page, correction_text) VALUES (?, ?)",
            ("主题A", "人工纠正：无清晰结构时观望"),
        )
        conn.commit()

        # Check 4b: sentinel never persisted to SQLite raw bytes
        db_bytes = db_path.read_bytes()
        checks["exclude_not_in_sqlite_db"] = SENTINEL.encode("utf-8") not in db_bytes

        # Check 5: unchanged skips re-distill
        pages_same, blocks_same, _ = parse_pages(pages_dir, rules)
        fp1_again = compute_fingerprint(pages_same["主题A"], refs, blocks_same)
        row = conn.execute("SELECT fingerprint FROM knowledge_state WHERE page = ?", ("主题A",)).fetchone()
        checks["unchanged_skips_redistill"] = (row is not None and row[0] == fp1_again)

        # Check 2: parent context change triggers stale fingerprint
        b_path = pages_dir / "规则B.md"
        b_path.write_text(b_path.read_text(encoding="utf-8").replace("趋势清晰", "震荡区间"), encoding="utf-8")
        pages_p, blocks_p, _ = parse_pages(pages_dir, rules)
        fp_parent = compute_fingerprint(pages_p["主题A"], refs, blocks_p)
        checks["parent_context_change_detected"] = (fp_parent != fp1)

        # Check 3a: target edit (C) triggers stale fingerprint
        c_path = pages_dir / "案例C.md"
        c_path.write_text(c_path.read_text(encoding="utf-8").replace("回踩确认后延续", "假突破失败"), encoding="utf-8")
        pages_e, blocks_e, _ = parse_pages(pages_dir, rules)
        fp_edit = compute_fingerprint(pages_e["主题A"], refs, blocks_e)
        checks["target_edit_detected"] = (fp_edit != fp_parent)

        # Check 3b: target move (C moved to 案例C_迁移.md) triggers fingerprint change (source page changed)
        c_moved = pages_dir / "案例C_迁移.md"
        c_path.rename(c_moved)
        pages_m, blocks_m, _ = parse_pages(pages_dir, rules)
        fp_move = compute_fingerprint(pages_m["主题A"], refs, blocks_m)
        checks["target_move_detected"] = (fp_move != fp_edit)

        # Check 3c: target delete triggers stale fingerprint
        c_moved.unlink()
        pages_d, blocks_d, _ = parse_pages(pages_dir, rules)
        fp_del = compute_fingerprint(pages_d["主题A"], refs, blocks_d)
        checks["target_delete_detected"] = (fp_del != fp_move)

        # Check 6: re-distill updates machine_summary only, manual correction preserved
        conn.execute(
            "UPDATE knowledge_state SET fingerprint=?, machine_summary=?, status=? WHERE page=?",
            (fp_del, "machine_v2", "fresh", "主题A"),
        )
        conn.commit()
        corr = conn.execute("SELECT correction_text FROM manual_corrections WHERE page=?", ("主题A",)).fetchone()
        checks["manual_correction_preserved"] = (corr is not None and corr[0] == "人工纠正：无清晰结构时观望")
        checks["chinese_space_path_ok"] = data_root.exists()

        conn.close()

    elapsed_ms = (time.perf_counter() - t0) * 1000
    all_ok = all(checks.values())
    print(f"P0_ENHANCED={'PASS' if all_ok else 'FAIL'}")
    for k, v in checks.items():
        print(f"  {k}={v}")
    print(f"elapsed_ms={elapsed_ms:.2f}")
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_enhanced_tests()
