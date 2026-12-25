"""Lightweight cross-platform atomic file I/O and cooperative lock helpers (stdlib only).

Used strictly around tiny JSON/Markdown state writes (milliseconds), NEVER held
during AI reasoning, external tool calls, or full-graph scans.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class LockBusyError(RuntimeError):
    """Raised when a cooperative file lock cannot be acquired within timeout."""


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8", retries: int = 5) -> None:
    """Write text atomically via same-directory temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        last_err: OSError | None = None
        for attempt in range(retries):
            try:
                os.replace(str(tmp_path), str(path))
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, data: object) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _try_break_stale_lock(lock_path: Path, stale_seconds: float) -> bool:
    """Break a lock file left behind by a crashed process or exceeding stale_seconds."""
    try:
        raw = lock_path.read_text(encoding="utf-8")
        info = json.loads(raw) if raw.strip() else {}
    except (OSError, json.JSONDecodeError):
        info = {}

    now = time.time()
    pid = int(info.get("pid", 0)) if isinstance(info, dict) and str(info.get("pid", "")).isdigit() else 0
    created = float(info.get("created_at", 0.0)) if isinstance(info, dict) else 0.0
    try:
        mtime = lock_path.stat().st_mtime
    except OSError:
        return False

    age = now - (created or mtime)
    is_dead_pid = (pid > 0 and not _pid_alive(pid))
    if is_dead_pid or age > stale_seconds:
        try:
            lock_path.unlink()
            return True
        except OSError:
            return False
    return False


@contextmanager
def file_lock(
    lock_path: Path,
    timeout: float = 5.0,
    stale_seconds: float = 30.0,
) -> Iterator[None]:
    """Acquire an exclusive cooperative lock file using O_CREAT | O_EXCL."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    deadline = time.monotonic() + timeout
    fd: int | None = None

    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            payload = json.dumps({"pid": os.getpid(), "token": token, "created_at": time.time()})
            os.write(fd, payload.encode("utf-8"))
            os.close(fd)
            fd = None
            break
        except FileExistsError:
            if _try_break_stale_lock(lock_path, stale_seconds):
                continue
            if time.monotonic() >= deadline:
                raise LockBusyError(f"lock_busy:{lock_path.name}")
            time.sleep(0.025)
        except OSError as exc:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
            if time.monotonic() >= deadline:
                raise LockBusyError(f"lock_error:{type(exc).__name__}")
            time.sleep(0.025)

    try:
        yield
    finally:
        try:
            raw = lock_path.read_text(encoding="utf-8")
            info = json.loads(raw) if raw.strip() else {}
            if isinstance(info, dict) and info.get("token") == token:
                lock_path.unlink()
        except (OSError, json.JSONDecodeError):
            pass
