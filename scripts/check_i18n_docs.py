"""Lightweight bilingual documentation checker (Python stdlib only).

Verifies:
- Every paired `.zh-CN.md` has an English `.md` counterpart (and links back/forth).
- Relative Markdown links & local image paths resolve to existing files.
- Mermaid fenced blocks have balanced code fences.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    issues: list[str] = []
    md_files = (
        sorted(REPO_ROOT.glob("*.md"))
        + sorted((REPO_ROOT / "LindyAssistant").glob("*.md"))
        + sorted((REPO_ROOT / "docs").glob("*.md"))
    )
    checked_pairs = 0
    for p in md_files:
        txt = p.read_text(encoding="utf-8", errors="replace")
        rel = str(p.relative_to(REPO_ROOT)).replace("\\", "/")
        # Paired file existence check
        if p.name.endswith(".zh-CN.md"):
            en_peer = p.with_name(p.name[: -len(".zh-CN.md")] + ".md")
            if not en_peer.is_file():
                issues.append(f"MISSING_EN_PEER: {rel} -> {en_peer.name}")
            else:
                checked_pairs += 1
                if en_peer.name not in txt[:600]:
                    issues.append(f"MISSING_SWITCH_LINK_IN_ZH: {rel} missing link to {en_peer.name}")
                en_txt = en_peer.read_text(encoding="utf-8", errors="replace")
                if p.name not in en_txt[:600]:
                    issues.append(f"MISSING_SWITCH_LINK_IN_EN: {en_peer.relative_to(REPO_ROOT)} missing link to {p.name}")
        # Strip fenced code blocks and inline code spans before scanning real Markdown links
        scan_txt = re.sub(r"```.*?```", "", txt, flags=re.S)
        scan_txt = re.sub(r"`[^`\n]+`", "", scan_txt)
        # Relative link & image check
        for m in re.finditer(r"\]\((?!https?://|file://|#|mailto:)([^)#]+)", scan_txt):
            target = m.group(1).strip()
            if not (p.parent / target).exists():
                issues.append(f"BROKEN_LINK: {rel} -> {target}")
        for m in re.finditer(r'<img[^>]+src="([^"]+)"', scan_txt):
            src = m.group(1).strip()
            if not src.startswith(("http://", "https://")) and not (p.parent / src).exists():
                issues.append(f"BROKEN_IMG: {rel} -> {src}")
        # Balanced code fences when Mermaid is present
        if re.search(r"^```mermaid\b", txt, re.M):
            if len(re.findall(r"^```", txt, re.M)) % 2 != 0:
                issues.append(f"UNBALANCED_FENCE: {rel}")

    if issues:
        print(f"[i18n-docs] FAIL: {len(issues)} issue(s) across {len(md_files)} files:")
        for i in issues:
            print("  -", i)
        return 1
    print(f"[i18n-docs] PASS: {len(md_files)} markdown files, {checked_pairs} EN/ZH pairs, 0 issues")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
