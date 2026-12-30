"""QuickKV CLI read-only adapter (optional personal glossary / alias lookup).

Design safety rules:
- Strictly passes --read-only --json and QKV_READ_ONLY=1 on every invocation.
- Honors explicit `data_root` / `mode` (passing BOTH `--data-root` and `QKV_DATA_ROOT`,
  plus verifying `profile.root` on response) so isolated runs NEVER fall back to
  the active desktop QuickKV instance.
- Uses timeout and DEVNULL stdin so commands never hang.
- Never modifies QuickKV data, config, libraries, or running desktop state.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

VALID_QKV_MODES = ("auto", "ipc", "offline")


@dataclass
class QuickKVResult:
    ok: bool
    returncode: int | None
    data: dict[str, object] | None
    stdout: str
    stderr: str
    timed_out: bool = False
    warning: str | None = None


def validate_qkv_isolation(
    data_root: str = "",
    mode: str | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Validate optional QuickKV isolation arguments (fail-closed).

    Returns `(resolved_root_or_none, validated_mode_or_none, error_code_or_none)`.
    """
    resolved_root: str | None = None
    raw_root = str(data_root or "").strip()
    if raw_root:
        if raw_root.startswith("<"):
            return None, None, "invalid_quickkv_data_root_placeholder"
        expanded = Path(os.path.expandvars(raw_root))
        if not expanded.is_absolute():
            return None, None, "quickkv_data_root_must_be_absolute"
        resolved = expanded.resolve()
        if not resolved.is_dir():
            return None, None, "quickkv_data_root_not_found"
        resolved_root = str(resolved)

    validated_mode: str | None = None
    if mode is not None and str(mode).strip() != "":
        m = str(mode).strip().lower()
        if m not in VALID_QKV_MODES:
            return None, None, f"invalid_quickkv_mode:{m}"
        validated_mode = m
    elif resolved_root is not None:
        validated_mode = "offline"

    return resolved_root, validated_mode, None


def verify_qkv_response_root(parsed: dict[str, object] | None, expected_root: str) -> bool:
    """Ensure QuickKV actually served from `expected_root` (zero silent desktop fallback)."""
    if not isinstance(parsed, dict):
        return False
    prof = parsed.get("profile")
    if not isinstance(prof, dict):
        return False
    actual = str(prof.get("root") or "").strip()
    if not actual:
        return False
    return (
        os.path.normcase(os.path.realpath(os.path.abspath(actual)))
        == os.path.normcase(os.path.realpath(os.path.abspath(expected_root)))
    )


def run_qkv_readonly(
    qkv_exe: Path,
    args: list[str],
    timeout_seconds: float = 5.0,
    *,
    data_root: str = "",
    mode: str | None = None,
) -> QuickKVResult:
    if not qkv_exe.exists():
        return QuickKVResult(
            ok=False, returncode=None, data=None, stdout="", stderr="",
            warning=f"quickkv_exe_not_found:{qkv_exe}",
        )
    resolved_root, validated_mode, iso_err = validate_qkv_isolation(data_root=data_root, mode=mode)
    if iso_err is not None:
        return QuickKVResult(
            ok=False, returncode=None, data=None, stdout="", stderr="",
            warning=iso_err,
        )

    env = os.environ.copy()
    env["QKV_READ_ONLY"] = "1"
    cmd = [str(qkv_exe), "--read-only", "--json"]
    if resolved_root is not None:
        env["QKV_DATA_ROOT"] = resolved_root
        cmd.extend(["--data-root", resolved_root])
    if validated_mode is not None:
        env["QKV_MODE"] = validated_mode
        cmd.extend(["--mode", validated_mode])
    cmd.extend(args)

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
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
            if ok and resolved_root is not None and isinstance(parsed, dict) and "profile" in parsed:
                if not verify_qkv_response_root(parsed, resolved_root):
                    return QuickKVResult(
                        ok=False, returncode=proc.returncode, data=None, stdout="", stderr="",
                        warning="quickkv_data_root_mismatch",
                    )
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


def status(
    qkv_exe: Path,
    timeout_seconds: float = 5.0,
    *,
    data_root: str = "",
    mode: str | None = None,
) -> QuickKVResult:
    return run_qkv_readonly(qkv_exe, ["status"], timeout_seconds=timeout_seconds, data_root=data_root, mode=mode)


def search(
    qkv_exe: Path,
    query: str,
    limit: int = 10,
    timeout_seconds: float = 5.0,
    *,
    data_root: str = "",
    mode: str | None = None,
) -> QuickKVResult:
    return run_qkv_readonly(
        qkv_exe,
        ["search", query, "--limit", str(limit)],
        timeout_seconds=timeout_seconds,
        data_root=data_root,
        mode=mode,
    )
