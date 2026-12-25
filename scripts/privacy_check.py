"""Lightweight stdlib privacy & identity check for Git commits and candidate trees.

Checks:
- Staged blobs (`--staged`, used by `.githooks/pre-commit`) or full repo files (`--all`).
- Rejects real personal paths, non-example/non-noreply emails, secret-like tokens,
  forbidden personal DB/archive filenames, and unsafe Git author/committer identities.
- Supports external private keyword file via `--terms-file <PATH>` or
  `LINDY_PRIVACY_TERMS_FILE` env var (private terms are NEVER hard-coded in this script).
- Reports ONLY file path, line number, and rule category — NEVER prints raw matched values.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_EXTS = {".db", ".sqlite", ".sqlite3", ".sqlite-shm", ".sqlite-wal", ".db-shm", ".db-wal", ".zip", ".bundle", ".7z", ".tar", ".onnx", ".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".part"}
FORBIDDEN_NAMES = {"bootstrap.json", "config.json", "graphs.json", "instance.json", "USER_TOOLS.md"}
FORBIDDEN_PREFIXES = (".worker_",)
BINARY_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".ico", ".webp", ".pdf"}

# Controlled synthetic test fixtures explicitly permitted inside `tests/` only.
TEST_FIXTURE_ALLOW_PATHS = {
    "tests/test_retrieval_cues.py",
    "tests/test_usability_and_prefs.py",
    "tests/test_privacy_check.py",
}

def _build_patterns() -> list[tuple[str, re.Pattern[str], bool]]:
    """Return list of (category, regex, allow_in_fixture_tests)."""
    pats: list[tuple[str, re.Pattern[str], bool]] = [
        ("drive_user_path", re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\+Users\\+[^\\/<>\s\"']+|[A-Za-z]:/Users/[^/<>\s\"']+", re.I), False),
        ("email_non_public", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.com|users\.noreply\.github\.com|noreply\.github\.com)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", re.I), False),
        ("secret_token_pattern", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"), True),
        ("private_ipv4", re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})\b"), False),
        ("windows_fake_or_real_exe_path", re.compile(r"[A-Za-z]:\\+[^\\<>\s\"'\n]+\\+(?:tine|caelune|quickkv)\.exe", re.I), True),
    ]
    win_user = (os.environ.get("USERNAME") or "").strip()
    if len(win_user) >= 3:
        pats.append(("os_username_path", re.compile(rf"Users[\\/]+{re.escape(win_user)}\b", re.I), False))
    return pats

def _load_external_terms(terms_file: str | None) -> list[str]:
    path_str = terms_file or os.environ.get("LINDY_PRIVACY_TERMS_FILE", "")
    if not path_str:
        return []
    p = Path(path_str)
    if not p.is_file():
        print(f"[privacy-check] warning: external terms file not found (skipping external terms)", file=sys.stderr)
        return []
    terms = []
    for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        t = ln.strip()
        if t and not t.startswith("#"):
            terms.append(t)
    return terms

def _git_files(mode: str, repo_root: Path) -> list[str]:
    if mode == "staged":
        cmd = ["git", "-C", str(repo_root), "-c", "core.quotepath=false", "diff", "--cached", "--name-only", "--diff-filter=ACMR"]
    else:
        cmd = ["git", "-C", str(repo_root), "-c", "core.quotepath=false", "ls-files"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return [str(p.relative_to(repo_root)).replace("\\", "/") for p in sorted(repo_root.rglob("*")) if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts]
    return [ln for ln in r.stdout.splitlines() if ln.strip()]

def _read_content(mode: str, repo_root: Path, rel: str) -> bytes | None:
    if mode == "staged":
        r = subprocess.run(["git", "-C", str(repo_root), "show", f":{rel}"], capture_output=True)
        return r.stdout if r.returncode == 0 else None
    p = repo_root / rel
    return p.read_bytes() if p.is_file() else None

def _check_git_identity(repo_root: Path) -> list[str]:
    issues: list[str] = []
    def _cfg(k: str) -> str:
        return subprocess.run(["git", "-C", str(repo_root), "config", "--get", k], capture_output=True, text=True, encoding="utf-8").stdout.strip()
    name = os.environ.get("GIT_AUTHOR_NAME") or _cfg("user.name")
    email = os.environ.get("GIT_AUTHOR_EMAIL") or _cfg("user.email")
    c_name = os.environ.get("GIT_COMMITTER_NAME") or name
    c_email = os.environ.get("GIT_COMMITTER_EMAIL") or email
    win_user = (os.environ.get("USERNAME") or "").strip()
    for role, n_val, e_val in (("author", name, email), ("committer", c_name, c_email)):
        if not n_val or not e_val:
            issues.append(f"git_{role}_identity_missing")
            continue
        if win_user and len(win_user) >= 3 and win_user.lower() in n_val.lower():
            issues.append(f"git_{role}_name_matches_os_user")
        low_e = e_val.lower()
        if not (low_e.endswith("@users.noreply.github.com") or low_e.endswith("@noreply.github.com") or low_e.endswith("@example.com")):
            issues.append(f"git_{role}_email_not_noreply_or_example")
    return issues

def scan(repo_root: Path, mode: str, terms_file: str | None = None, check_identity: bool = False) -> list[str]:
    findings: list[str] = []
    pats = _build_patterns()
    ext_terms = _load_external_terms(terms_file)

    if check_identity:
        for issue in _check_git_identity(repo_root):
            findings.append(f"<git-identity>:0:{issue}")

    for rel in _git_files(mode, repo_root):
        p = Path(rel)
        if p.name in FORBIDDEN_NAMES or p.name.startswith(FORBIDDEN_PREFIXES) or (p.suffix.lower() in FORBIDDEN_EXTS):
            findings.append(f"{rel}:0:forbidden_filename_or_extension")
            continue
        if ".venv" in p.parts or "models" in p.parts:
            findings.append(f"{rel}:0:forbidden_model_or_venv_path")
            continue
        if p.suffix.lower() in BINARY_EXTS:
            continue
        raw = _read_content(mode, repo_root, rel)
        if raw is None:
            continue
        txt = raw.decode("utf-8", errors="ignore")
        in_allow_test = rel in TEST_FIXTURE_ALLOW_PATHS
        for lineno, line in enumerate(txt.splitlines(), 1):
            for cat, pat, allow_fixture in pats:
                if allow_fixture and in_allow_test:
                    continue
                if pat.search(line):
                    findings.append(f"{rel}:{lineno}:{cat}")
            for idx, term in enumerate(ext_terms, 1):
                if term.lower() in line.lower():
                    findings.append(f"{rel}:{lineno}:external_term_{idx}")
    return findings

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lightweight staged/tree privacy & identity check.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--staged", action="store_true", help="Scan Git staged index (pre-commit mode).")
    g.add_argument("--all", action="store_true", help="Scan all tracked files.")
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--terms-file", default=None, help="Optional external private terms file (never hard-coded).")
    ap.add_argument("--check-identity", action="store_true", help="Also verify Git author/committer identity.")
    args = ap.parse_args(argv)
    mode = "staged" if args.staged else "all"
    findings = scan(Path(args.repo_root).resolve(), mode, terms_file=args.terms_file, check_identity=args.check_identity)
    if findings:
        print(f"[privacy-check] BLOCKED: {len(findings)} finding(s) (raw values suppressed):")
        for f in findings[:50]:
            print(f"  - {f}")
        if len(findings) > 50:
            print(f"  ... ({len(findings) - 50} more)")
        return 1
    print(f"[privacy-check] PASS (mode={mode}, findings=0)")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
