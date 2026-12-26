"""Standalone deployment & Skill link recovery checker for Lindy Assistant.

Lives outside LindyAssistant/ so it still works even if a client Skill junction
breaks after moving the repository. Read-only by default; prints sanitized JSON.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "LindyAssistant"
SKILL_MD = SKILL_DIR / "SKILL.md"
LAUNCHER = SKILL_DIR / "run_lindy.py"


def _client_skill_paths() -> dict[str, list[Path]]:
    home = Path.home()
    return {
        "codex": [home / ".codex" / "skills" / "LindyAssistant"],
        "antigravity": [
            home / ".gemini" / "config" / "skills" / "LindyAssistant",
            home / ".gemini" / "antigravity" / "skills" / "LindyAssistant",
        ],
        "gemini": [home / ".gemini" / "skills" / "LindyAssistant"],
        "claude": [home / ".claude" / "skills" / "LindyAssistant"],
    }


def _check_link(target: Path, expected: Path) -> dict[str, object]:
    if not target.exists() and not target.is_symlink():
        return {"path": str(target), "exists": False, "points_to_repo": False}
    try:
        resolved = target.resolve()
        same = os.path.normcase(str(resolved)) == os.path.normcase(str(expected.resolve()))
        return {"path": str(target), "exists": True, "points_to_repo": same}
    except OSError:
        return {"path": str(target), "exists": True, "points_to_repo": False}


def main() -> int:
    py_ok = sys.version_info >= (3, 10)
    clients: dict[str, dict[str, object]] = {}
    for name, candidates in _client_skill_paths().items():
        checked = [_check_link(p, SKILL_DIR) for p in candidates]
        active = next((c for c in checked if c["points_to_repo"]), None)
        clients[name] = {
            "exists": any(c["exists"] for c in checked),
            "points_to_repo": active is not None,
            "active_path": active["path"] if active else None,
            "checked_paths": checked,
        }
    ok = py_ok and SKILL_MD.is_file() and LAUNCHER.is_file()
    report: dict[str, object] = {
        "ok": ok,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "python_supported": py_ok,
        "repo_has_skill_md": SKILL_MD.is_file(),
        "repo_has_launcher": LAUNCHER.is_file(),
        "client_links": clients,
        "repair_hint": (
            "If a client Skill link is missing or broken after moving the repo, run "
            "`python scripts/install.py --client auto` (creates a Windows directory junction "
            "pointing to <PROJECT_ROOT>\\LindyAssistant; see docs/INSTALLATION.md)."
            if os.name == "nt"
            else
            "If a client Skill link is missing or broken after moving the repo, run "
            "`python3 scripts/install.py --client auto` (creates a symlink pointing to "
            "<PROJECT_ROOT>/LindyAssistant; see docs/INSTALLATION.md)."
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
