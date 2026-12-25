"""Positive & negative tests for `scripts/privacy_check.py` (candidate baseline)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKER = REPO_ROOT / "scripts" / "privacy_check.py"


def _run_git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def _run_checker(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def main() -> None:
    checks: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="lindy-privchk-") as td:
        r = Path(td)
        _run_git(r, "init", "-b", "main")
        _run_git(r, "config", "--local", "user.name", "EllisMorrow")
        _run_git(r, "config", "--local", "user.email", "93178788+EllisMorrow@users.noreply.github.com")

        # 1. Clean staged file + valid noreply identity -> PASS
        clean = r / "clean.md"
        clean.write_text("# Clean Doc\nPlaceholder: <PROJECT_ROOT>\n", encoding="utf-8")
        _run_git(r, "add", "clean.md")
        res_clean = _run_checker(r, "--staged", "--check-identity")
        checks["clean_staged_passes"] = (res_clean.returncode == 0 and "PASS" in res_clean.stdout)

        # 2. Fake secret token in staged file -> BLOCKED (raw value suppressed!)
        bad_tok = r / "bad_tok.txt"
        secret_sample = "sk-" + "9" * 24
        bad_tok.write_text(f"token = {secret_sample}\n", encoding="utf-8")
        _run_git(r, "add", "bad_tok.txt")
        res_tok = _run_checker(r, "--staged")
        checks["secret_blocked_without_echo"] = (
            res_tok.returncode == 1 and "secret_token_pattern" in res_tok.stdout and secret_sample not in res_tok.stdout
        )
        _run_git(r, "reset", "HEAD", "--", "bad_tok.txt")
        bad_tok.unlink()

        # 3. Real-looking email & Windows user path -> BLOCKED
        bad_id = r / "bad_id.md"
        bad_email = "someone" + "@personaldomain.org"
        bad_path = "C:\\" + "Users\\" + "AliceSmith\\Notes"
        bad_id.write_text(f"{bad_email}\n{bad_path}\n", encoding="utf-8")
        _run_git(r, "add", "bad_id.md")
        res_id = _run_checker(r, "--staged")
        checks["email_and_path_blocked_without_echo"] = (
            res_id.returncode == 1
            and "email_non_public" in res_id.stdout
            and "drive_user_path" in res_id.stdout
            and bad_email not in res_id.stdout
            and "AliceSmith" not in res_id.stdout
        )
        _run_git(r, "reset", "HEAD", "--", "bad_id.txt" if (r / "bad_id.txt").exists() else "bad_id.md")
        bad_id.unlink()

        # 4. Forbidden DB filename -> BLOCKED
        db_f = r / "state.db"
        db_f.write_bytes(b"sqlite")
        _run_git(r, "add", "-f", "state.db")
        res_db = _run_checker(r, "--staged")
        checks["forbidden_db_blocked"] = (res_db.returncode == 1 and "forbidden_filename_or_extension" in res_db.stdout)
        _run_git(r, "reset", "HEAD", "--", "state.db")
        db_f.unlink()

        # 5. External private terms file -> BLOCKED (without echoing term!)
        terms = r / "private_terms.txt"
        custom_term = "ZXQ_PRIVATE_GRAPH_ALPHA"
        terms.write_text(f"# comment\n{custom_term}\n", encoding="utf-8")
        hit_f = r / "hit.md"
        hit_f.write_text(f"mentions {custom_term}\n", encoding="utf-8")
        _run_git(r, "add", "hit.md")
        res_t = _run_checker(r, "--staged", "--terms-file", str(terms))
        checks["external_terms_blocked_without_echo"] = (
            res_t.returncode == 1 and "external_term_1" in res_t.stdout and custom_term not in res_t.stdout
        )
        _run_git(r, "reset", "HEAD", "--", "hit.md")
        hit_f.unlink()

        # 6. Unsafe Git email -> BLOCKED
        _run_git(r, "config", "--local", "user.email", "real" + "@myprivate.org")
        res_ge = _run_checker(r, "--staged", "--check-identity")
        checks["unsafe_git_email_blocked"] = (res_ge.returncode == 1 and "git_author_email_not_noreply_or_example" in res_ge.stdout)
        _run_git(r, "config", "--local", "user.email", "93178788+EllisMorrow@users.noreply.github.com")

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
