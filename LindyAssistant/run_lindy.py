"""Standalone launcher inside the Skill directory — works from ANY cwd without PYTHONPATH.

Resolves the real repository root via Path(__file__).resolve() (follows Windows Junctions/symlinks).
"""
from __future__ import annotations

import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
REPO_ROOT = SKILL_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
