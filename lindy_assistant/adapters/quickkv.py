"""QuickKV CLI read-only adapter (optional personal glossary / alias lookup).

Design safety rules:
- Strictly passes --read-only --json on every invocation.
- Uses timeout and DEVNULL stdin so commands never hang.
- Never modifies QuickKV data, config, libraries, or running desktop state.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class QuickKVResult:
    ok: bool
    returncode: int | None
    data: dict[str, object] | None
    stdout: str
    stderr: str
    timed_out: bool = False
    warning: str | None = None


def run_qkv_readonly(
    qkv_exe: Path,
    args: list[str],
    timeout_seconds: float = 5.0,
) -> QuickKVResult:
    if not qkv_exe.exists():
        return QuickKVResult(
            ok=False, returncode=None, data=None, stdout="", stderr="",
            warning=f"quickkv_exe_not_found:{qkv_exe}",
        )
    try:
        proc = subprocess.Popen(
            [str(qkv_exe), "--read-only", "--json", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            out, err = proc.communicate(timeout=timeout_seconds)
            parsed: dict[str, object] | None = None
            if out.strip():
                try:
                    obj = json.loads(out)
                    if isinstance(obj, dict):
                        parsed = obj
                except json.JSONDecodeError:
                    parsed = None
            ok = (proc.returncode == 0) and (parsed is None or bool(parsed.get("ok", True)))
            return QuickKVResult(ok=ok, returncode=proc.returncode, data=parsed, stdout=out, stderr=err)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            return QuickKVResult(
                ok=False, returncode=None, data=None, stdout="", stderr="",
                timed_out=True, warning="quickkv_cli_timeout",
            )
    except OSError as exc:
        return QuickKVResult(
            ok=False, returncode=None, data=None, stdout="", stderr=str(exc),
            warning="quickkv_cli_os_error",
        )


def status(qkv_exe: Path, timeout_seconds: float = 5.0) -> QuickKVResult:
    return run_qkv_readonly(qkv_exe, ["status"], timeout_seconds=timeout_seconds)


def search(qkv_exe: Path, query: str, limit: int = 10, timeout_seconds: float = 5.0) -> QuickKVResult:
    return run_qkv_readonly(qkv_exe, ["search", query, "--limit", str(limit)], timeout_seconds=timeout_seconds)
