"""Lightweight on-demand local embedding worker (stdlib AF_PIPE IPC, zero network ports).

Design guarantees:
- Strictly stateless text encoder: receives text strings, returns normalized float32 vectors.
  NEVER stores knowledge bodies, permission rules, formal DB connections, or recall results.
- Shared across Codex & Gemini under the same Windows user + model_root + model_id.
- Zero Windows services, zero autostart entries, zero admin privileges, zero network sockets.
- Uses Windows Named Pipe (`AF_PIPE`) on Windows and Unix domain socket (`AF_UNIX`) elsewhere,
  authenticated with a random per-worker `authkey` stored in the user-scoped model root.
- Idle timer defaults to 30 minutes (`1800s`):
  - Resets ONLY after valid `encode_queries` / `encode_passages` calls complete.
  - Status probes (`ping`/`status`) do NOT load the worker or reset idle time.
  - Active in-flight counter guarantees the idle timer NEVER kills an ongoing inference.
  - `idle_minutes == 0` skips residency (encodes in-process and releases immediately).
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client, Listener
from pathlib import Path

from .fsutil import atomic_write_json, file_lock

DEFAULT_IDLE_MINUTES = 30
MAX_REQUEST_BYTES = 16 * 1024 * 1024


def _worker_key(model_root: Path, model_id: str) -> str:
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    raw = f"{user}|{os.path.normcase(str(model_root.resolve()))}|{model_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _ipc_address(key: str) -> tuple[str, str]:
    if os.name == "nt":
        return rf"\\.\pipe\LindyAssistant-Sem-{key}", "AF_PIPE"
    return f"/tmp/lindy_sem_{os.getuid()}_{key}.sock", "AF_UNIX"


def _state_file(model_root: Path, key: str) -> Path:
    return model_root / f".worker_{key}.json"


def _lock_file(model_root: Path, key: str) -> Path:
    return model_root / f".worker_{key}.lock"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok and code.value == STILL_ACTIVE)
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_state(model_root: Path, key: str) -> dict[str, object] | None:
    sf = _state_file(model_root, key)
    if not sf.is_file():
        return None
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _send_ipc(address: str, family: str, authkey_hex: str, req: dict[str, object], timeout_s: float = 30.0) -> dict[str, object]:
    auth = bytes.fromhex(authkey_hex)
    conn = Client(address, family=family, authkey=auth)
    try:
        conn.send_bytes(json.dumps(req, ensure_ascii=False).encode("utf-8"))
        if not conn.poll(timeout_s):
            raise TimeoutError(f"semantic_worker_timeout:{timeout_s}s")
        raw = conn.recv_bytes(MAX_REQUEST_BYTES)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {"ok": False, "error": "invalid_worker_response"}
    finally:
        conn.close()


def get_worker_status(model_root: Path, model_id: str) -> dict[str, object]:
    """Read-only worker status probe (NEVER spawns a worker, NEVER resets idle timer)."""
    key = _worker_key(model_root, model_id)
    st = _read_state(model_root, key)
    if not st:
        return {"running": False, "pid": None, "model_id": model_id}
    pid = int(st.get("pid") or 0)
    if not _pid_alive(pid):
        _state_file(model_root, key).unlink(missing_ok=True)
        return {"running": False, "pid": None, "stale_cleaned": True, "model_id": model_id}
    try:
        res = _send_ipc(str(st["address"]), str(st["family"]), str(st["authkey"]), {"op": "status"}, timeout_s=2.0)
        if res.get("ok"):
            return {"running": True, "pid": pid, **{k: v for k, v in res.items() if k != "ok"}}
    except Exception:
        pass
    return {"running": False, "pid": pid, "unreachable": True, "model_id": model_id}


def unload_worker(model_root: Path, model_id: str, *, wait_s: float = 5.0) -> dict[str, object]:
    """Manually ask the resident worker to exit cleanly and release model memory."""
    key = _worker_key(model_root, model_id)
    st = _read_state(model_root, key)
    if not st:
        return {"ok": True, "unloaded": False, "reason": "not_running"}
    pid = int(st.get("pid") or 0)
    if not _pid_alive(pid):
        _state_file(model_root, key).unlink(missing_ok=True)
        return {"ok": True, "unloaded": False, "reason": "stale_state_cleaned"}
    try:
        _send_ipc(str(st["address"]), str(st["family"]), str(st["authkey"]), {"op": "unload"}, timeout_s=3.0)
    except Exception:
        pass
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            _state_file(model_root, key).unlink(missing_ok=True)
            return {"ok": True, "unloaded": True, "pid": pid}
        time.sleep(0.05)
    # Still alive after graceful request: best-effort terminate? Leave report honest.
    return {"ok": False, "unloaded": False, "pid": pid, "error": "worker_exit_timeout"}


def _write_state_file(sf: Path, payload: dict[str, object]) -> None:
    atomic_write_json(sf, payload)
    if os.name != "nt":
        try:
            os.chmod(sf, 0o600)
        except OSError:
            pass


def _start_worker_subprocess(
    model_root: Path,
    model_id: str,
    runtime_python: str,
    idle_seconds: float,
    *,
    startup_timeout_s: float = 20.0,
) -> dict[str, object]:
    """Single-flight launch of the resident embedding worker subprocess."""
    key = _worker_key(model_root, model_id)
    addr, family = _ipc_address(key)
    auth_hex = secrets.token_hex(16)
    repo_root = str(Path(__file__).resolve().parent.parent)
    cmd = [
        runtime_python,
        "-m",
        "lindy_assistant.semantic_worker",
        "--model-root", str(model_root),
        "--model-id", model_id,
        "--idle-seconds", str(idle_seconds),
        "--address", addr,
        "--family", family,
        "--authkey-stdin",
    ]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = repo_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    creationflags = 0
    startupinfo = None
    if os.name == "nt":
        # Use CREATE_NO_WINDOW (never combine with DETACHED_PROCESS) + close_fds=True
        # so the worker never inherits a caller CLI's stdout/stderr pipes!
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=repo_root,
        env=env,
        creationflags=creationflags,
        startupinfo=startupinfo,
        close_fds=True,
        start_new_session=(os.name != "nt"),
    )
    # Deliver authkey exclusively via stdin pipe and close immediately (never exposed in argv).
    try:
        if proc.stdin is not None:
            proc.stdin.write((auth_hex + "\n").encode("ascii"))
            proc.stdin.flush()
            proc.stdin.close()
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
        raise RuntimeError("semantic_worker_authkey_handoff_failed")
    _write_state_file(_state_file(model_root, key), {
        "pid": proc.pid,
        "model_id": model_id,
        "address": addr,
        "family": family,
        "authkey": auth_hex,
        "idle_seconds": idle_seconds,
        "started_at": time.time(),
    })
    deadline = time.monotonic() + startup_timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            _state_file(model_root, key).unlink(missing_ok=True)
            raise RuntimeError(f"semantic_worker_exited_early:rc={proc.returncode}")
        try:
            res = _send_ipc(addr, family, auth_hex, {"op": "status"}, timeout_s=1.0)
            if res.get("ok"):
                return {"pid": proc.pid, "address": addr, "family": family, "authkey": auth_hex}
        except Exception:
            time.sleep(0.08)
    _state_file(model_root, key).unlink(missing_ok=True)
    try:
        proc.terminate()
    except OSError:
        pass
    raise TimeoutError("semantic_worker_startup_timeout")


def encode_via_worker(
    model_root: Path,
    model_id: str,
    op: str,
    texts: list[str],
    *,
    idle_seconds: float,
    runtime_python: str | None = None,
    timeout_s: float = 30.0,
) -> list[list[float]]:
    """Encode texts via shared on-demand resident worker (single-flight spawn, zero hang)."""
    if not texts:
        return []
    key = _worker_key(model_root, model_id)
    py_exe = runtime_python or sys.executable
    st = _read_state(model_root, key)
    if st and _pid_alive(int(st.get("pid") or 0)):
        try:
            res = _send_ipc(str(st["address"]), str(st["family"]), str(st["authkey"]), {"op": op, "texts": texts, "idle_seconds": idle_seconds}, timeout_s=timeout_s)
            if res.get("ok") and isinstance(res.get("vectors"), list):
                return res["vectors"]  # type: ignore[return-value]
        except Exception:
            pass
    # Acquire single-flight startup lock so concurrent CLI invocations share ONE worker.
    with file_lock(_lock_file(model_root, key)):
        st2 = _read_state(model_root, key)
        if st2 and _pid_alive(int(st2.get("pid") or 0)):
            try:
                res = _send_ipc(str(st2["address"]), str(st2["family"]), str(st2["authkey"]), {"op": op, "texts": texts, "idle_seconds": idle_seconds}, timeout_s=timeout_s)
                if res.get("ok") and isinstance(res.get("vectors"), list):
                    return res["vectors"]  # type: ignore[return-value]
            except Exception:
                _state_file(model_root, key).unlink(missing_ok=True)
        info = _start_worker_subprocess(model_root, model_id, py_exe, idle_seconds)
        res = _send_ipc(str(info["address"]), str(info["family"]), str(info["authkey"]), {"op": op, "texts": texts, "idle_seconds": idle_seconds}, timeout_s=timeout_s)
        if not res.get("ok") or not isinstance(res.get("vectors"), list):
            raise RuntimeError(f"semantic_worker_encode_failed:{res.get('error')}")
        return res["vectors"]  # type: ignore[return-value]


def _run_server(model_root: Path, model_id: str, address: str, family: str, authkey_hex: str, idle_seconds: float) -> int:
    from .semantic import MODEL_SPECS, OnnxCpuEmbedder

    key = _worker_key(model_root, model_id)
    spec = MODEL_SPECS[model_id]
    embedder = OnnxCpuEmbedder(model_root / model_id, spec)

    lock = threading.Lock()
    state = {
        "last_active": time.monotonic(),
        "in_flight": 0,
        "idle_seconds": float(idle_seconds),
        "stopping": False,
        "requests_served": 0,
    }
    stop_event = threading.Event()
    if family == "AF_UNIX" and Path(address).exists():
        Path(address).unlink(missing_ok=True)
    listener = Listener(address, family=family, authkey=bytes.fromhex(authkey_hex))
    if family == "AF_UNIX":
        try:
            os.chmod(address, 0o600)
        except OSError:
            pass

    def _handle_conn(conn) -> None:
        is_inference = False
        try:
            raw = conn.recv_bytes(MAX_REQUEST_BYTES)
            req = json.loads(raw.decode("utf-8"))
            op = str(req.get("op") or "")
            if op == "status":
                with lock:
                    elapsed = time.monotonic() - float(state["last_active"])
                    rem = max(0.0, float(state["idle_seconds"]) - elapsed)
                    resp: dict[str, object] = {
                        "ok": True,
                        "model_id": model_id,
                        "in_flight": int(state["in_flight"]),
                        "idle_seconds": float(state["idle_seconds"]),
                        "idle_remaining_s": round(rem, 1),
                        "requests_served": int(state["requests_served"]),
                    }
                conn.send_bytes(json.dumps(resp).encode("utf-8"))
                return
            if op == "unload":
                with lock:
                    state["stopping"] = True
                stop_event.set()
                conn.send_bytes(json.dumps({"ok": True, "unloading": True}).encode("utf-8"))
                return
            if op in ("encode_queries", "encode_passages"):
                texts = [str(x) for x in (req.get("texts") or [])]
                req_idle = req.get("idle_seconds")
                with lock:
                    is_inference = True
                    state["in_flight"] = int(state["in_flight"]) + 1
                    if req_idle is not None and float(req_idle) >= 0:
                        state["idle_seconds"] = float(req_idle)
                vecs = embedder.encode_queries(texts) if op == "encode_queries" else embedder.encode_passages(texts)
                with lock:
                    state["requests_served"] = int(state["requests_served"]) + 1
                    # Reset idle timer ONLY upon valid inference completion.
                    state["last_active"] = time.monotonic()
                conn.send_bytes(json.dumps({"ok": True, "vectors": vecs}).encode("utf-8"))
                return
            conn.send_bytes(json.dumps({"ok": False, "error": f"unknown_op:{op}"}).encode("utf-8"))
        except Exception as exc:
            try:
                conn.send_bytes(json.dumps({"ok": False, "error": f"{type(exc).__name__}:{exc}"}).encode("utf-8"))
            except Exception:
                pass
        finally:
            if is_inference:
                with lock:
                    state["in_flight"] = max(0, int(state["in_flight"]) - 1)
            try:
                conn.close()
            except Exception:
                pass

    def _watchdog() -> None:
        while not stop_event.is_set():
            time.sleep(0.25)
            with lock:
                if state["stopping"]:
                    break
                if int(state["in_flight"]) > 0:
                    continue
                idle_lim = float(state["idle_seconds"])
                elapsed = time.monotonic() - float(state["last_active"])
                if elapsed >= idle_lim:
                    state["stopping"] = True
                    stop_event.set()
                    break
        # Poke listener so accept() unblocks cleanly
        try:
            _send_ipc(address, family, authkey_hex, {"op": "status"}, timeout_s=0.5)
        except Exception:
            pass

    wd = threading.Thread(target=_watchdog, daemon=True)
    wd.start()
    try:
        while not stop_event.is_set():
            try:
                conn = listener.accept()
            except OSError:
                break
            if stop_event.is_set():
                try:
                    conn.close()
                except Exception:
                    pass
                break
            t = threading.Thread(target=_handle_conn, args=(conn,), daemon=True)
            t.start()
        # Wait briefly for any in-flight inference to complete cleanly before exiting.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with lock:
                if int(state["in_flight"]) == 0:
                    break
            time.sleep(0.05)
    finally:
        try:
            listener.close()
        except Exception:
            pass
        if family == "AF_UNIX" and Path(address).exists():
            Path(address).unlink(missing_ok=True)
        _state_file(model_root, key).unlink(missing_ok=True)
    return 0


def _main() -> int:
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--model-root", required=True)
    p.add_argument("--model-id", required=True)
    p.add_argument("--idle-seconds", type=float, default=DEFAULT_IDLE_MINUTES * 60)
    p.add_argument("--address", required=True)
    p.add_argument("--family", required=True)
    p.add_argument("--authkey-stdin", action="store_true", help="Read hex authkey from first line of stdin.")
    p.add_argument("--authkey", default=None, help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.authkey_stdin:
        auth_hex = sys.stdin.readline().strip()
        if not auth_hex or len(auth_hex) < 16:
            return 2
    elif args.authkey:
        auth_hex = str(args.authkey).strip()
    else:
        return 2
    return _run_server(Path(args.model_root), args.model_id, args.address, args.family, auth_hex, args.idle_seconds)


if __name__ == "__main__":
    raise SystemExit(_main())
