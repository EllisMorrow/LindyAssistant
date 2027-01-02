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
    if page.startswith("-"):
        return TineResult(ok=False, returncode=None, stdout="", stderr="", warning="tine_invalid_leading_dash_arg")
    return run_tine_cmd(tine_exe, ["page", "show", page, "--graph", str(graph_dir), "--json"], timeout_seconds=timeout_seconds)


def block_show(tine_exe: Path, graph_dir: Path, block_uuid: str, timeout_seconds: float = 5.0) -> TineResult:
    if block_uuid.startswith("-"):
        return TineResult(ok=False, returncode=None, stdout="", stderr="", warning="tine_invalid_leading_dash_arg")
    return run_tine_cmd(tine_exe, ["block", "show", block_uuid, "--graph", str(graph_dir), "--json"], timeout_seconds=timeout_seconds)


def refs(tine_exe: Path, graph_dir: Path, target: str, is_block: bool = False, timeout_seconds: float = 5.0) -> TineResult:
    if target.startswith("-"):
        return TineResult(ok=False, returncode=None, stdout="", stderr="", warning="tine_invalid_leading_dash_arg")
    args = ["refs", target] + (["--block"] if is_block else []) + ["--graph", str(graph_dir), "--json"]
    return run_tine_cmd(tine_exe, args, timeout_seconds=timeout_seconds)


# --- Normalized tine.cli/1 contract helpers (keeps protocol quirks strictly inside this adapter!) ---

SUPPORTED_SCHEMAS = frozenset({"tine.cli/1"})


def parse_page_show_result(res: TineResult) -> tuple[dict[str, object] | None, str | None]:
    """Normalize `page show --json` output without guessing unknown schemas."""
    import json

    if not res.ok:
        return None, res.warning or f"tine_rc_{res.returncode}"
    raw_out = (res.stdout or "").strip()
    if not raw_out:
        return None, "tine_empty_stdout"
    try:
        obj = json.loads(raw_out)
    except json.JSONDecodeError:
        return None, "tine_invalid_json"
    if not isinstance(obj, dict):
        return None, "tine_unexpected_root"
    schema = obj.get("schema")
    if schema is not None and str(schema) not in SUPPORTED_SCHEMAS:
        return None, f"unsupported_tine_schema:{str(schema)[:48]}"
    text = obj.get("text")
    if not isinstance(text, str):
        return None, "tine_missing_text_field"
    return {
        "text": text.replace("\r\n", "\n").replace("\r", "\n"),
        "schema": schema,
        "rev": obj.get("rev"),
        "read_only": obj.get("read_only"),
    }, None


def parse_block_show_result(res: TineResult) -> tuple[dict[str, object] | None, str | None]:
    """Normalize `block show --json` output without guessing unknown schemas."""
    import json

    if not res.ok:
        return None, res.warning or f"tine_rc_{res.returncode}"
    raw_out = (res.stdout or "").strip()
    if not raw_out:
        return None, "tine_empty_stdout"
    try:
        obj = json.loads(raw_out)
    except json.JSONDecodeError:
        return None, "tine_invalid_json"
    if not isinstance(obj, dict):
        return None, "tine_unexpected_root"
    schema = obj.get("schema")
    if schema is not None and str(schema) not in SUPPORTED_SCHEMAS:
        return None, f"unsupported_tine_schema:{str(schema)[:48]}"
    blk = obj.get("block") if isinstance(obj.get("block"), dict) else obj
    text = blk.get("text") if isinstance(blk.get("text"), str) else (blk.get("content") if isinstance(blk.get("content"), str) else obj.get("text"))
    if not isinstance(text, str):
        return None, "tine_missing_block_text"
    return {
        "id": blk.get("id") or obj.get("id") or "",
        "page": blk.get("page") or obj.get("page") or "",
        "text": text.replace("\r\n", "\n").replace("\r", "\n"),
        "schema": schema,
    }, None


def parse_refs_result(res: TineResult) -> tuple[list[dict[str, object]] | None, str | None]:
    """Normalize `refs --json` into compact group summaries (caller MUST enforce ScopeRules!)."""
    import json

    if not res.ok:
        return None, res.warning or f"tine_rc_{res.returncode}"
    raw_out = (res.stdout or "").strip()
    if not raw_out:
        return None, "tine_empty_stdout"
    try:
        obj = json.loads(raw_out)
    except json.JSONDecodeError:
        return None, "tine_invalid_json"
    if not isinstance(obj, dict):
        return None, "tine_unexpected_root"
    schema = obj.get("schema")
    if schema is not None and str(schema) not in SUPPORTED_SCHEMAS:
        return None, f"unsupported_tine_schema:{str(schema)[:48]}"
    groups = obj.get("groups")
    if not isinstance(groups, list):
        return None, "tine_missing_groups"
    norm: list[dict[str, object]] = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        pg = str(g.get("page") or "")
        blks = g.get("blocks") if isinstance(g.get("blocks"), list) else []
        norm.append({"page": pg, "blocks": blks})
    return norm, None


def probe_capabilities(
    tine_exe: Path,
    graph_dir: Path | None = None,
    *,
    timeout_seconds: float = 3.0,
) -> dict[str, object]:
    """Layered per-capability probe so a timed-out `doctor` never hides working `page show`/`refs`.

    Never terminates any running Tine desktop process.
    """
    ver_res = run_tine_cmd(tine_exe, ["--version"], timeout_seconds=timeout_seconds)
    ver_str = ver_res.stdout.strip().splitlines()[0][:64] if (ver_res.ok and ver_res.stdout.strip()) else None
    caps: dict[str, object] = {
        "version_ok": ver_res.ok,
        "version": ver_str,
        "doctor_status": "skipped",
        "refs_ok": None,
        "read_available": False,
    }
    note_parts: list[str] = []
    if not ver_res.ok:
        note_parts.append(ver_res.warning or f"version_rc={ver_res.returncode}")
    if graph_dir is not None and graph_dir.is_dir():
        doc_res = doctor(tine_exe, graph_dir, timeout_seconds=timeout_seconds)
        if doc_res.ok:
            caps["doctor_status"] = "ok"
            caps["read_available"] = True
        elif doc_res.timed_out:
            caps["doctor_status"] = "timeout"
            note_parts.append(doc_res.warning or "doctor_timeout")
            # Lightweight fallback probe: verify actual graph query without relying solely on `doctor`!
            r_probe = refs(tine_exe, graph_dir, "__lindy_capability_probe__", timeout_seconds=timeout_seconds)
            if r_probe.ok or r_probe.returncode == 3:
                caps["refs_ok"] = True
                caps["read_available"] = True
                note_parts.append("refs_probe_ok_despite_doctor_timeout")
            elif r_probe.timed_out:
                caps["refs_ok"] = False
                note_parts.append("refs_probe_timeout")
            else:
                caps["refs_ok"] = False
                note_parts.append(f"refs_probe_rc={r_probe.returncode}")
        else:
            caps["doctor_status"] = "error"
            note_parts.append(doc_res.warning or f"doctor_rc={doc_res.returncode}")
            r_probe = refs(tine_exe, graph_dir, "__lindy_capability_probe__", timeout_seconds=timeout_seconds)
            if r_probe.ok or r_probe.returncode == 3:
                caps["refs_ok"] = True
                caps["read_available"] = True
            else:
                caps["refs_ok"] = False
                note_parts.append("refs_probe_timeout" if r_probe.timed_out else f"refs_probe_rc={r_probe.returncode}")
    else:
        caps["read_available"] = bool(ver_res.ok)

    caps["functional"] = bool(caps["read_available"])
    if note_parts:
        caps["note"] = ";".join(note_parts)
    return caps
