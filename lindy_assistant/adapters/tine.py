"""Tine Beta CLI adapter (tine.cli/1).

Design safety rules:
- Strictly read-only commands only.
- Uses timeout and DEVNULL stdin so commands cannot stall waiting on input.
- Never terminates any pre-existing user Tine desktop process.
- Returns structured warnings on timeout or error for graceful fallback.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class TineResult:
    ok: bool
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    warning: str | None = None


def run_tine_cmd(
    tine_exe: Path,
    args: list[str],
    timeout_seconds: float = 5.0,
) -> TineResult:
    if not tine_exe.exists():
        return TineResult(ok=False, returncode=None, stdout="", stderr="", warning=f"tine_exe_not_found:{tine_exe}")
    try:
        proc = subprocess.Popen(
            [str(tine_exe), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            out, err = proc.communicate(timeout=timeout_seconds)
            return TineResult(ok=(proc.returncode == 0), returncode=proc.returncode, stdout=out, stderr=err)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            return TineResult(
                ok=False,
                returncode=None,
                stdout="",
                stderr="",
                timed_out=True,
                warning="tine_cli_timeout_possible_serve_handle_inheritance",
            )
    except OSError as exc:
        return TineResult(ok=False, returncode=None, stdout="", stderr=str(exc), warning="tine_cli_os_error")


def doctor(tine_exe: Path, graph_dir: Path, timeout_seconds: float = 5.0) -> TineResult:
    return run_tine_cmd(tine_exe, ["doctor", str(graph_dir)], timeout_seconds=timeout_seconds)


def pages(tine_exe: Path, graph_dir: Path, timeout_seconds: float = 5.0) -> TineResult:
    return run_tine_cmd(tine_exe, ["pages", "--graph", str(graph_dir), "--json"], timeout_seconds=timeout_seconds)


def page_show(tine_exe: Path, graph_dir: Path, page: str, timeout_seconds: float = 5.0) -> TineResult:
    return run_tine_cmd(tine_exe, ["page", "show", page, "--graph", str(graph_dir), "--json"], timeout_seconds=timeout_seconds)


def block_show(tine_exe: Path, graph_dir: Path, block_uuid: str, timeout_seconds: float = 5.0) -> TineResult:
    return run_tine_cmd(tine_exe, ["block", "show", block_uuid, "--graph", str(graph_dir), "--json"], timeout_seconds=timeout_seconds)


def refs(tine_exe: Path, graph_dir: Path, target: str, is_block: bool = False, timeout_seconds: float = 5.0) -> TineResult:
    args = ["refs", target] + (["--block"] if is_block else []) + ["--graph", str(graph_dir), "--json"]
    return run_tine_cmd(tine_exe, args, timeout_seconds=timeout_seconds)
