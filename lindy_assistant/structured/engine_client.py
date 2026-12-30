"""Generic standalone external query-engine CLI adapter (no private code bundled).

Safety & privacy invariants:
- Refuses queries with `engine_scope_filter_unsupported` if the configured engine
  does not advertise `scope_filter` in its `capabilities` response.
- Always translates Lindy Assistant `ScopeRules` + extension `allowed_prefixes`
  into pre-query `--include-path` / `--exclude-path` / `--exclude-dir` filters.
- Never touches an open desktop GUI query state; always runs against `--db <DB>`.
- Pages completely through large result sets rather than treating page 1 as total.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..admission import AdmissionPolicy, classify_dir_admission, classify_file_admission, is_reparse_or_symlink_stat
from ..fsutil import atomic_write_text
from ..scope import ScopeRules, can_read_body, classify_page


@dataclass
class EngineResult:
    ok: bool
    data: dict[str, Any] | None
    error: str = ""
    returncode: int | None = None


def compute_index_digest(db_path: Path) -> str:
    """Cheap stable digest representing the current engine index DB + non-empty WAL state."""
    if not db_path.exists():
        return ""
    h = hashlib.sha256()
    st = db_path.stat()
    h.update(f"{db_path.name}:{st.st_size}:{st.st_mtime_ns}".encode("utf-8"))
    wal = db_path.with_name(db_path.name + "-wal")
    if wal.exists():
        wst = wal.stat()
        if wst.st_size > 0:
            h.update(f"{wal.name}:{wst.st_size}:{wst.st_mtime_ns}".encode("utf-8"))
        else:
            h.update(f"{wal.name}:clean".encode("utf-8"))
    else:
        h.update(f"{wal.name}:clean".encode("utf-8"))
    return h.hexdigest()[:16]


def _discovery_roots_for_rules(
    vault_root: Path,
    rules: ScopeRules,
    policy: AdmissionPolicy | None = None,
) -> list[str]:
    """Return unique vault-relative directories to scan for authorized research files.

    Always includes `pages` and `journals`, plus any `admission_prefs` extra dirs AND
    any directory prefix explicitly granted in `rules.core_prefixes` (e.g. `structured/`).
    Every directory segment is STILL validated by `admission.classify_dir_admission()`,
    so immutable skips (`.git`, `$RECYCLE.BIN`), hidden dirs, links, and `exclude`
    rules ALWAYS win. When `core_prefixes` and `extra_page_dirs` are empty, behavior
    is 100% identical to the original default.
    """
    pol = policy or AdmissionPolicy()
    raw_dirs: list[str] = ["pages", "journals", *pol.extra_page_dirs, *pol.extra_journal_dirs]
    for pref in rules.core_prefixes:
        clean = pref.replace("\\", "/").strip("/").strip()
        try:
            clean = normalize_rel_path(clean)
        except ValueError:
            continue
        # Use the directory part (if pref ends with `/` or points to an existing dir, use it;
        # otherwise use its parent dir if it contains a slash).
        cand_dir = vault_root / clean
        if pref.endswith("/") or cand_dir.is_dir():
            raw_dirs.append(clean)
        elif "/" in clean:
            raw_dirs.append(clean.rsplit("/", 1)[0])
    out: list[str] = []
    seen_cf: set[str] = set()
    for d in raw_dirs:
        try:
            norm = normalize_rel_path(d.replace("\\", "/").strip("/"))
        except ValueError:
            continue
        norm_key = os.path.normcase(norm)
        if norm_key in seen_cf:
            continue
        seen_cf.add(norm_key)
        out.append(norm)
    return out


def normalize_rel_path(raw: str) -> str:
    parts = raw.replace("\\", "/").split("/")
    if any(not part or part in (".", "..") or ":" in part
           or part != part.rstrip(" .") or any(ord(c) < 32 for c in part)
           for part in parts):
        raise ValueError("unsafe_relative_path")
    return "/".join(parts)


def path_scope_state(rel: str, rules: ScopeRules) -> str:
    rel = normalize_rel_path(rel)
    aliases = (rel, str(Path(rel).with_suffix("")).replace("\\", "/"), Path(rel).stem)
    # Windows aliases are case-insensitive, including explicit restrictions.
    norm = lambda value: os.path.normcase(value.replace("\\", "/")).replace("\\", "/")
    names = tuple(norm(alias) for alias in aliases)
    restrictions = ScopeRules(
        exclude_pages=[norm(v) for v in rules.exclude_pages if v],
        exclude_prefixes=[norm(v) for v in rules.exclude_prefixes if v],
        catalog_only_pages=[norm(v) for v in rules.catalog_only_pages if v],
    )
    if any(classify_page(name, restrictions) == "exclude" for name in names):
        return "excluded"
    if any(name in restrictions.catalog_only_pages for name in names):
        return "catalog"
    if any(can_read_body(classify_page(alias, rules)) for alias in aliases):
        return "readable"
    return "ungranted"


def admitted_source(vault_root: Path, rel: str, policy: AdmissionPolicy | None = None) -> Path:
    parts = normalize_rel_path(rel).split("/")
    path = vault_root.resolve()
    for i, part in enumerate(parts):
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            # Capture may create a new file and its parent directories.
            if i < len(parts) - 1:
                for j in range(i, len(parts) - 1):
                    allowed, _ = classify_dir_admission(parts[j], "/".join(parts[:j+1]), os.stat(vault_root), policy=policy)
                    if not allowed:
                        raise ValueError("target_directory_not_admitted")
            if not parts[-1].lower().endswith(".md") or parts[-1].startswith("."):
                raise ValueError("target_file_not_admitted")
            return vault_root.resolve().joinpath(*parts)
        prefix = "/".join(parts[:i+1])
        if i == len(parts) - 1:
            allowed, _, _ = classify_file_admission(part, prefix, info, policy=policy)
            if not allowed or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("target_file_not_admitted")
        else:
            allowed, _ = classify_dir_admission(part, prefix, info, policy=policy)
            if not allowed or not stat.S_ISDIR(info.st_mode):
                raise ValueError("target_directory_not_admitted")
    return path


def collect_allowed_rel_paths(
    vault_root: Path,
    rules: ScopeRules,
    extra_prefixes: list[str] | None = None,
    *,
    policy: AdmissionPolicy | None = None,
) -> list[str]:
    """Enumerate exact vault-relative authorized readable Markdown paths (fail-closed)."""
    if not vault_root.is_dir():
        return []
    pol = policy or AdmissionPolicy()
    roots = _discovery_roots_for_rules(vault_root, rules, policy=pol)
    allowed_set: set[str] = set()
    exc_prefs = [ep.strip("/\\").casefold() for ep in rules.exclude_prefixes if ep.strip("/\\")]
    root_resolved = vault_root.resolve()

    for sub in roots:
        # Validate every segment of `sub` against immutable admission rules BEFORE descending!
        cur = root_resolved
        cum: list[str] = []
        ok_root = True
        for seg in sub.split("/"):
            cum.append(seg)
            cur = cur / seg
            if not cur.is_dir():
                ok_root = False
                break
            try:
                st_d = os.lstat(cur)
            except OSError:
                ok_root = False
                break
            admitted, _reason = classify_dir_admission(seg, "/".join(cum), st_d, vault_format="logseq", policy=pol)
            if not admitted:
                ok_root = False
                break
        if not ok_root:
            continue

        # Walk subdirectories while pruning disallowed dirs BEFORE entering!
        stack: list[tuple[Path, str]] = [(cur, sub)]
        while stack:
            dpath, drel = stack.pop()
            try:
                entries = sorted(os.scandir(dpath), key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                try:
                    st_e = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                rel_child = f"{drel}/{entry.name}"
                rel_cf = rel_child.casefold()
                if any(rel_cf.startswith(ep + "/") or f"/{ep}/" in rel_cf or rel_cf == ep for ep in exc_prefs):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    admitted_d, _rd = classify_dir_admission(entry.name, rel_child, st_e, vault_format="logseq", policy=pol)
                    if admitted_d:
                        stack.append((Path(entry.path), rel_child))
                    continue
                ok_f, _rf, _sf = classify_file_admission(entry.name, rel_child, st_e, policy=pol)
                if not ok_f:
                    continue
                if extra_prefixes and not any(entry.name.casefold().startswith(p.casefold()) for p in extra_prefixes):
                    continue
                try:
                    if (path_scope_state(rel_child, rules) == "readable" and stat.S_ISREG(st_e.st_mode)
                            and (dpath / entry.name).lstat().st_nlink <= 1):
                        allowed_set.add(rel_child)
                except (OSError, ValueError):
                    continue
    return sorted(allowed_set)


def write_scope_manifest(
    ext_dir: Path,
    graph_id: str,
    allowed_rel_paths: list[str],
) -> Path:
    """Persist content-addressed immutable allowlist manifest (prevents parallel clobbering)."""
    ext_dir.mkdir(parents=True, exist_ok=True)
    content = "".join(normalize_rel_path(rel) + "\n" for rel in allowed_rel_paths)
    expected = content.encode("utf-8")
    digest = hashlib.sha256(expected).hexdigest()[:16]
    namespace = hashlib.sha256(graph_id.encode("utf-8")).hexdigest()[:12]
    mf = ext_dir / f"scope_allowlist_{namespace}_{digest}.txt"
    try:
        info = mf.lstat()
    except FileNotFoundError:
        atomic_write_text(mf, content)
    else:
        if (not stat.S_ISREG(info.st_mode) or is_reparse_or_symlink_stat(info)
                or info.st_nlink > 1 or info.st_size != len(expected) or mf.read_bytes() != expected):
            atomic_write_text(mf, content)
    return mf


def build_scope_filter_args(
    vault_root: Path,
    rules: ScopeRules,
    extra_prefixes: list[str] | None = None,
    *,
    manifest_dir: Path | None = None,
    graph_id: str = "",
    policy: AdmissionPolicy | None = None,
    allowed_rel: list[str] | None = None,
) -> list[str]:
    """Build strict pre-query CLI scope arguments from ScopeRules (manifest file when available)."""
    args: list[str] = []
    excluded_dirs = set()
    for pref in rules.exclude_prefixes:
        clean = pref.strip("/\\")
        if clean and "/" not in clean and "\\" not in clean:
            excluded_dirs.add(clean)
        elif clean:
            args.extend(["--exclude-path", f"{clean}/*"])
    for d in sorted(excluded_dirs):
        args.extend(["--exclude-dir", d])

    if allowed_rel is None:
        allowed_rel = collect_allowed_rel_paths(vault_root, rules, extra_prefixes=extra_prefixes, policy=policy)
    # Bind every query strictly to the current vault_root so copied/stale DB vaults can NEVER leak!
    args.extend(["--vault-root", str(vault_root.resolve())])
    if manifest_dir is not None and graph_id:
        mf = write_scope_manifest(manifest_dir, graph_id, allowed_rel)
        args.extend(["--include-paths-file", str(mf)])
        return args

    # The engine interprets glob metacharacters in inline path arguments.
    if not allowed_rel or any(any(char in rel for char in "*?[") for rel in allowed_rel):
        raise ValueError("scope_manifest_required_for_exact_paths")
    for rel in allowed_rel:
        args.extend(["--include-path", normalize_rel_path(rel)])
    return args



class EngineClient:
    def __init__(
        self,
        *,
        engine_root: Path | None = None,
        engine_cli: str = "",
        engine_python: str = "",
        timeout_seconds: float = 30.0,
    ) -> None:
        self.engine_root = engine_root
        self.engine_cli = engine_cli
        self.engine_python = engine_python
        self.timeout_seconds = timeout_seconds
        self._caps_cache: dict[str, Any] | None = None

    def _base_cmd(self) -> list[str] | None:
        if self.engine_cli and not self.engine_cli.startswith("<"):
            p = Path(os.path.expandvars(self.engine_cli))
            if p.is_file():
                return [str(p)]
        py = ""
        if self.engine_python and not self.engine_python.startswith("<"):
            cand = Path(os.path.expandvars(self.engine_python))
            if cand.is_file():
                py = str(cand)
        if not py and self.engine_root is not None:
            for rel in (".venv/Scripts/python.exe", ".venv/bin/python", "venv/Scripts/python.exe"):
                cand = self.engine_root / rel
                if cand.is_file():
                    py = str(cand)
                    break
        if py and self.engine_root is not None and (self.engine_root / "src").is_dir():
            return [py, "-m", "lindy_engine.app.cli"]
        return None

    def executable_signature(self) -> list[Any]:
        base = self._base_cmd()
        if not base:
            return []
        tracked = [Path(base[0])]
        if self.engine_root is not None and not self.engine_cli:
            source = self.engine_root / "src" / "lindy_engine"
            tracked.extend(source / rel for rel in ("app/cli.py", "core/parser.py", "core/rewriter.py",
                                                    "core/rule_engine.py", "services/index_service.py"))
        return [[str(path.resolve()), path.stat().st_mtime_ns, path.stat().st_size]
                for path in tracked if path.is_file()]

    def is_configured(self) -> bool:
        return self._base_cmd() is not None

    def _run(self, args: list[str], *, timeout: float | None = None, stdin_text: str | None = None) -> EngineResult:
        base = self._base_cmd()
        if base is None:
            return EngineResult(ok=False, data=None, error="engine_unavailable")
        env = os.environ.copy()
        if self.engine_root is not None and (self.engine_root / "src").is_dir():
            src_str = str(self.engine_root / "src")
            prev = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = f"{src_str}{os.pathsep}{prev}" if prev else src_str
        try:
            proc = subprocess.Popen(
                [*base, *args],
                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            try:
                out, err = proc.communicate(input=stdin_text, timeout=timeout or self.timeout_seconds)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return EngineResult(ok=False, data=None, error="engine_timeout")
        except OSError as exc:
            return EngineResult(ok=False, data=None, error=f"engine_os_error:{exc.__class__.__name__}")

        if proc.returncode != 0:
            msg = err.strip() or out.strip()
            try:
                parsed_err = json.loads(msg)
                if isinstance(parsed_err, dict) and parsed_err.get("error"):
                    msg = str(parsed_err["error"])
            except json.JSONDecodeError:
                pass
            return EngineResult(ok=False, data=None, error=msg or f"rc={proc.returncode}", returncode=proc.returncode)
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return EngineResult(ok=False, data=None, error="engine_invalid_json", returncode=proc.returncode)
        if not isinstance(data, dict):
            return EngineResult(ok=False, data=None, error="engine_unexpected_payload", returncode=proc.returncode)
        if data.get("ok") is False:
            return EngineResult(
                ok=False,
                data=data,
                error=str(data.get("error") or "engine_returned_ok_false"),
                returncode=proc.returncode,
            )
        return EngineResult(ok=True, data=data, returncode=0)

    def parse_markdown(
        self,
        markdown: str,
        *,
        source_path: str = "<draft>.md",
        time_prefix: str = "",
    ) -> EngineResult:
        """Read-only native pre-parse preview via `lindy-engine parse --stdin`."""
        blocked = self._require_capability("parse")
        if blocked is not None:
            return blocked
        args = ["parse", "--stdin", "--source-path", source_path]
        if time_prefix:
            args.extend(["--time-prefix", time_prefix])
        return self._run(args, timeout=15.0, stdin_text=markdown)

    def capabilities(self, *, refresh: bool = False) -> EngineResult:
        if self._caps_cache is not None and not refresh:
            return EngineResult(ok=True, data=self._caps_cache, returncode=0)
        res = self._run(["capabilities"], timeout=8.0)
        if res.ok and res.data is not None:
            self._caps_cache = res.data
        return res

    def _require_capability(self, cap: str) -> EngineResult | None:
        cres = self.capabilities()
        if not cres.ok or not cres.data:
            return EngineResult(ok=False, data=None, error=f"engine_capability_check_failed:{cres.error}")
        caps = cres.data.get("capabilities") or []
        if cap not in caps:
            return EngineResult(ok=False, data=None, error=f"engine_{cap}_unsupported")
        return None

    def scan_vault(
        self,
        db_path: Path,
        vault_dir: Path,
        *,
        vault_name: str = "",
        prefixes: list[str] | None = None,
        exclude_dirs: list[str] | None = None,
        include_paths_file: Path | None = None,
        changed_paths_file: Path | None = None,
        time_prefix: str = "",
    ) -> EngineResult:
        blocked = self._require_capability("scan")
        if blocked is not None:
            return blocked
        if include_paths_file is not None:
            blocked_m = self._require_capability("scope_manifest")
            if blocked_m is not None:
                return blocked_m
        args = ["--db", str(db_path), "scan", "--vault-dir", str(vault_dir)]
        if vault_name:
            args.extend(["--vault-name", vault_name])
        for p in (prefixes or []):
            args.extend(["--prefix", p])
        for d in (exclude_dirs or []):
            args.extend(["--exclude-dir", d])
        if include_paths_file is not None:
            args.extend(["--include-paths-file", str(include_paths_file)])
        if changed_paths_file is not None:
            blocked_i = self._require_capability("incremental_scope_scan")
            if blocked_i is not None:
                return blocked_i
            args.extend(["--changed-paths-file", str(changed_paths_file)])
        if time_prefix:
            args.extend(["--time-prefix", time_prefix])
        return self._run(args, timeout=120.0)

    def query_all(
        self,
        db_path: Path,
        subcommand: str,
        cmd_args: list[str],
        scope_args: list[str],
        *,
        page_size: int = 2000,
        max_rows: int = 50000,
    ) -> EngineResult:
        """Execute scoped standalone query with complete pagination (never stops at page 1!)."""
        blocked = self._require_capability("scope_filter")
        if blocked is not None:
            return blocked
        if "--include-paths-file" in scope_args or "--exclude-paths-file" in scope_args:
            blocked_m = self._require_capability("scope_manifest")
            if blocked_m is not None:
                return blocked_m
        if "--vault-root" in scope_args:
            # Fail closed on older engines lacking exact --vault-root isolation (mock test engines exempt only if absent)
            cres = self.capabilities()
            if cres.ok and cres.data and "vault_root_filter" not in (cres.data.get("capabilities") or []):
                # Strip only if explicit legacy opt-out? NO — fail closed to prevent cross-vault leakage!
                return EngineResult(ok=False, data=None, error="engine_vault_root_filter_unsupported")
        reports_parent_truncation = subcommand == "parent" and ("--condition" in cmd_args or "--conditions-json" in cmd_args)
        if reports_parent_truncation:
            blocked_p = self._require_capability("parent_multi_condition")
            if blocked_p is not None:
                return blocked_p
            blocked_t = self._require_capability("parent_chain_truncation")
            if blocked_t is not None:
                return blocked_t

        if page_size < 1 or max_rows < 1:
            return EngineResult(ok=False, data=None, error="invalid_engine_pagination")
        offset = 0
        page_count = 0
        truncated = False
        all_rows: list[Any] = []
        meta: dict[str, Any] = {}
        while True:
            args = [
                "--db", str(db_path),
                subcommand,
                *cmd_args,
                *scope_args,
                "--offset", str(offset),
                "--limit", str(min(page_size, max_rows - offset)),
            ]
            res = self._run(args)
            if not res.ok or res.data is None:
                return res
            data = res.data
            if reports_parent_truncation and not isinstance(data.get("truncated"), bool):
                return EngineResult(ok=False, data=None, error="engine_parent_truncation_status_missing")
            page_count += 1
            truncated = truncated or bool(data.get("truncated"))
            if not meta:
                meta = {k: v for k, v in data.items() if k != "rows"}
            rows = data.get("rows")
            if not isinstance(rows, list) or not isinstance(data.get("total"), int):
                return EngineResult(ok=False, data=None, error="engine_pagination_metadata_missing")
            total = data["total"]
            if total < 0 or (page_count > 1 and total != meta.get("total")):
                return EngineResult(ok=False, data=None, error="engine_result_changed_during_pagination")
            all_rows.extend(rows[:max_rows - len(all_rows)])
            if not rows or len(all_rows) >= total or len(all_rows) >= max_rows:
                meta["rows"] = all_rows
                meta["total"] = total
                meta["truncated"] = truncated or len(all_rows) < total or len(rows) > max_rows - offset
                meta["pages_fetched"] = page_count
                return EngineResult(ok=True, data=meta, returncode=0)
            offset += len(rows)
