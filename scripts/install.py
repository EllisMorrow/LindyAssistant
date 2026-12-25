"""Cross-platform one-command Skill installer / uninstaller (Python 3.10+ stdlib only).

Links the SINGLE physical source of truth `<PROJECT_ROOT>/LindyAssistant` into supported AI
agent Skill directories (Windows directory Junction; macOS/Linux symlink). Never copies just
`SKILL.md`, never touches user knowledge DBs, configs, or notes, and never removes the repo.

Examples:
    python scripts/install.py --client auto
    python scripts/install.py --client codex --dry-run
    python scripts/install.py --client claude --target-dir /tmp/test-skills
    python scripts/install.py --uninstall --client codex
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_SRC = REPO_ROOT / "LindyAssistant"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.i18n import detect_lang  # noqa: E402


def _client_skill_dirs(home: Path) -> dict[str, Path]:
    return {
        "codex": home / ".codex" / "skills" / "LindyAssistant",
        "antigravity": home / ".gemini" / "config" / "skills" / "LindyAssistant",
        "gemini": home / ".gemini" / "skills" / "LindyAssistant",
        "claude": home / ".claude" / "skills" / "LindyAssistant",
    }


def _points_to_src(link_path: Path, src: Path) -> bool:
    if not link_path.exists() and not link_path.is_symlink():
        return False
    try:
        return link_path.resolve() == src.resolve()
    except OSError:
        return False


def _create_link(link_path: Path, src: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(src)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"mklink failed: {proc.stdout.strip()} {proc.stderr.strip()}")
    else:
        os.symlink(str(src), str(link_path), target_is_directory=True)


def _remove_link_only(link_path: Path) -> None:
    """Remove a symlink or Windows Junction WITHOUT deleting target contents."""
    if os.name == "nt":
        # `rmdir` deletes ONLY the directory junction itself on Windows.
        proc = subprocess.run(
            ["cmd", "/c", "rmdir", str(link_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"rmdir junction failed: {proc.stdout.strip()} {proc.stderr.strip()}")
    else:
        link_path.unlink()


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name == "nt" and path.exists():
        try:
            st = os.lstat(path)
            return bool(getattr(st, "st_file_attributes", 0) & 0x0400)
        except OSError:
            return False
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install or uninstall Lindy Assistant Skill link (stdlib only).")
    ap.add_argument("--client", default="auto", choices=["auto", "all", "codex", "antigravity", "gemini", "claude"])
    ap.add_argument("--target-dir", default=None, help="Custom skills parent directory (links <target-dir>/LindyAssistant).")
    ap.add_argument("--uninstall", action="store_true", help="Remove ONLY the Skill link(s); keeps repo and user data.")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--lang", default=None, help="UI language: en or zh-CN.")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    lang = detect_lang(args.lang)

    if not (SKILL_SRC / "SKILL.md").is_file() or not (SKILL_SRC / "run_lindy.py").is_file():
        err = {"ok": False, "error": "invalid_repo_missing_skill_source", "skill_src": str(SKILL_SRC)}
        print(json.dumps(err, ensure_ascii=False))
        return 2

    home = Path.home()
    all_map = _client_skill_dirs(home)
    targets: list[tuple[str, Path]] = []
    if args.target_dir:
        targets.append(("custom", Path(args.target_dir).expanduser().resolve() / "LindyAssistant"))
    elif args.client == "all":
        targets = list(all_map.items())
    elif args.client == "auto":
        for name, dst in all_map.items():
            # Detect installed client config roots (~/.codex, ~/.gemini/config, ~/.gemini, ~/.claude)
            client_root = dst.parent.parent
            if client_root.is_dir():
                targets.append((name, dst))
        if not targets:
            targets.append(("codex", all_map["codex"]))
    else:
        targets.append((args.client, all_map[args.client]))

    actions: list[dict[str, object]] = []
    ok_all = True
    for name, dst in targets:
        if args.uninstall:
            if not dst.exists() and not dst.is_symlink():
                actions.append({"client": name, "path": str(dst), "action": "skip_not_present", "ok": True})
            elif not _is_link_or_junction(dst):
                ok_all = False
                actions.append({"client": name, "path": str(dst), "action": "refuse_non_link_dir", "ok": False})
            elif args.dry_run:
                actions.append({"client": name, "path": str(dst), "action": "would_remove_link", "ok": True})
            else:
                try:
                    _remove_link_only(dst)
                    actions.append({"client": name, "path": str(dst), "action": "removed_link", "ok": True})
                except Exception as exc:
                    ok_all = False
                    actions.append({"client": name, "path": str(dst), "action": "remove_failed", "ok": False, "error": str(exc)})
        else:
            if _points_to_src(dst, SKILL_SRC):
                actions.append({"client": name, "path": str(dst), "action": "already_linked", "ok": True})
            elif dst.exists() or dst.is_symlink():
                ok_all = False
                actions.append({"client": name, "path": str(dst), "action": "refuse_existing_path", "ok": False})
            elif args.dry_run:
                actions.append({"client": name, "path": str(dst), "action": "would_link", "target": str(SKILL_SRC), "ok": True})
            else:
                try:
                    _create_link(dst, SKILL_SRC)
                    actions.append({"client": name, "path": str(dst), "action": "linked", "target": str(SKILL_SRC), "ok": True})
                except Exception as exc:
                    ok_all = False
                    actions.append({"client": name, "path": str(dst), "action": "link_failed", "ok": False, "error": str(exc)})

    report = {
        "ok": ok_all,
        "mode": "uninstall" if args.uninstall else "install",
        "dry_run": bool(args.dry_run),
        "skill_source": str(SKILL_SRC),
        "actions": actions,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        title = "林迪助手 Skill 安装/卸载结果" if lang == "zh-CN" else "Lindy Assistant Skill Installer"
        print(title)
        print("=" * 40)
        for a in actions:
            mark = "[OK]" if a["ok"] else "[FAIL]"
            print(f"{mark} {a['client']}: {a['action']} -> {a['path']}")
        if not args.uninstall and ok_all and not args.dry_run:
            hint = (
                "提示：重启 AI 客户端或新开会话后说“使用林迪助手”即可。"
                if lang == "zh-CN"
                else "Restart your AI client or open a new session and say: \"Use Lindy Assistant\"."
            )
            print(hint)
    return 0 if ok_all else 2


if __name__ == "__main__":
    raise SystemExit(main())
