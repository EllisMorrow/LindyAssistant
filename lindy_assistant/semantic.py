"""Optional offline local dense embedding engine, model manager, and RRF hybrid fusion.

Hard guarantees:
- Pure Python stdlib at import time: `onnxruntime`, `tokenizers`, and `numpy` are NEVER imported
  unless semantic encoding/querying is explicitly invoked AND installed.
- ZERO implicit downloads: `status`, `doctor`, `resume`, `recall` NEVER hit the network.
  Downloads require explicit `approve_download=True` via `semantic-install --approve-download`.
- ZERO remote code execution; pinned repo revisions & SHA-256 verification.
- Models and derived vector SQLite indexes live STRICTLY outside the Git repository
  (refused via `is_inside_repo()`).
- Zero core `state.db` schema bump: derived vectors live in `<cache_root>/semantic_vectors_<gid>.sqlite`
  and are 100% rebuildable/disposable.
- Graceful degradation: when model/deps are missing, corrupt, incompatible, or disabled,
  all calls degrade cleanly to existing FTS5 keyword retrieval.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import struct
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .fsutil import atomic_write_json, file_lock
from .paths import REPO_ROOT, StoragePaths, is_inside_repo, read_instance_id

CHUNK_SCHEME = "struct_v1"
DEFAULT_RRF_K = 60
DEFAULT_SEMANTIC_MIN_SCORE = 0.42
DEFAULT_PROMPT_COOLDOWN_DAYS = 7.0
RUNTIME_DEPS_APPROX_MB = 150
REQUIRED_RUNTIME_PACKAGES = ("onnxruntime", "tokenizers", "numpy")


@dataclass(frozen=True)
class DownloadSourceSpec:
    source_id: str
    kind: str  # "official" | "mirror_cn"
    label: str
    base_url_template: str  # formatted with {hf_repo}, {hf_revision}
    verified_note: str


# Only live-probed, exact-file-verified sources are listed here.
# Unverified or mismatched candidates (e.g. ModelScope onnx-community/bge-m3-ONNX,
# Modelers 404/SPA, Gitee AI 404, GitCode HF SSL EOF, OpenI 401) are intentionally excluded.
MODEL_DOWNLOAD_SOURCES: dict[str, tuple[DownloadSourceSpec, ...]] = {
    "bge-m3": (
        DownloadSourceSpec(
            source_id="huggingface",
            kind="official",
            label="Hugging Face（官方发布源）",
            base_url_template="https://huggingface.co/{hf_repo}/resolve/{hf_revision}",
            verified_note="5/5 files HTTP 206 Range + exact byte size verified (pinned revision).",
        ),
        DownloadSourceSpec(
            source_id="modelscope",
            kind="mirror_cn",
            label="ModelScope 魔搭社区（国内镜像）",
            base_url_template="https://modelscope.cn/models/{hf_repo}/resolve/master",
            verified_note="5/5 files exact byte size + full 64-char SHA-256 verified via ModelScope API & cdn-lfs-cn-1 (master sha fcfa0e19...; mainland China latency not directly tested from this environment).",
        ),
        DownloadSourceSpec(
            source_id="hf-mirror",
            kind="mirror_cn",
            label="HF-Mirror（国内镜像入口）",
            base_url_template="https://hf-mirror.com/{hf_repo}/resolve/{hf_revision}",
            verified_note="5/5 files HTTP 206 Range + exact byte size verified (redirected to us.aws.cdn.hf.co from this network; mainland China latency not directly tested).",
        ),
    ),
    "multilingual-e5-base": (
        DownloadSourceSpec(
            source_id="huggingface",
            kind="official",
            label="Hugging Face（官方发布源）",
            base_url_template="https://huggingface.co/{hf_repo}/resolve/{hf_revision}",
            verified_note="Pinned revision with full 64-char SHA-256 manifest.",
        ),
        DownloadSourceSpec(
            source_id="hf-mirror",
            kind="mirror_cn",
            label="HF-Mirror（国内镜像入口）",
            base_url_template="https://hf-mirror.com/{hf_repo}/resolve/{hf_revision}",
            verified_note="Pinned revision mirror; final files verified against pinned SHA-256.",
        ),
    ),
}

UNVERIFIED_SOURCE_NOTES = (
    "Xenova/bge-m3 has 1 true independent official host (hf.co is a redirect alias, not a separate source). "
    "2 China mirrors verified exact-match (modelscope, hf-mirror). Excluded: ModelScope onnx-community/bge-m3-ONNX "
    "(bytes/SHA-256 mismatch), Modelers (404/SPA HTML), Gitee AI (404), GitCode HF (SSL EOF), OpenI (401)."
)


@dataclass(frozen=True)
class ModelFileSpec:
    rel_path: str
    url_path: str
    expected_bytes: int
    sha256_prefix: str = ""  # Verified LFS SHA-256 prefix (or full 64-char SHA-256 once pinned)


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    hf_repo: str
    hf_revision: str
    license_note: str
    dim: int
    max_seq_len: int
    pooling: str  # "cls" | "mean"
    query_prefix: str
    passage_prefix: str
    recommended_min_score: float
    files: tuple[ModelFileSpec, ...]

    @property
    def total_bytes(self) -> int:
        return sum(f.expected_bytes for f in self.files)


MODEL_SPECS: dict[str, ModelSpec] = {
    "multilingual-e5-base": ModelSpec(
        model_id="multilingual-e5-base",
        hf_repo="Xenova/multilingual-e5-base",
        hf_revision="1ec9243030a27d1a115d5c340572074c125b58b2",
        license_note="Upstream intfloat/multilingual-e5-base is MIT (Xenova cardData.license unset)",
        dim=768,
        max_seq_len=512,
        pooling="mean",
        query_prefix="query: ",
        passage_prefix="passage: ",
        recommended_min_score=0.86,
        files=(
            ModelFileSpec(
                "onnx/model_int8.onnx",
                "onnx/model_int8.onnx",
                278184162,
                "9ddfd8b45086dabc59a7e1bb00463225dace8954962418b240840f2153bc87da",
            ),
            ModelFileSpec(
                "tokenizer.json",
                "tokenizer.json",
                17082660,
                "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
            ),
            ModelFileSpec("config.json", "config.json", 686, "4c27930e59106027abab56f7531c1fa6b14bbf31e8229ec36d68affa4e869bcd"),
            ModelFileSpec("tokenizer_config.json", "tokenizer_config.json", 418, "efb5c0d09722e5fe59a462cd2a9976ee216d55b037597d997cd3fe833216da15"),
            ModelFileSpec("special_tokens_map.json", "special_tokens_map.json", 280, "06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f"),
        ),
    ),
    "bge-m3": ModelSpec(
        model_id="bge-m3",
        hf_repo="Xenova/bge-m3",
        hf_revision="4de13258303883538bd53b696b452bf8099f0858",
        license_note="MIT",
        dim=1024,
        max_seq_len=1024,  # Model supports 8192; 1024 keeps CPU latency & RAM predictable with chunking.
        pooling="cls",
        query_prefix="",
        passage_prefix="",
        recommended_min_score=0.50,
        files=(
            ModelFileSpec(
                "onnx/model_int8.onnx",
                "onnx/model_int8.onnx",
                568456694,
                "a206e10e995aa2a833924bcd725ba5dd6c3425cd34bac3cf2b5677cd2a1c51d6",
            ),
            ModelFileSpec(
                "tokenizer.json",
                "tokenizer.json",
                17082821,
                "6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790",
            ),
            ModelFileSpec("config.json", "config.json", 770, "734a79bf12d388c1467a4e3ab625f45de7f6906cffcfb93a1eca1787504bed95"),
            ModelFileSpec("tokenizer_config.json", "tokenizer_config.json", 1173, "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4"),
            ModelFileSpec("special_tokens_map.json", "special_tokens_map.json", 964, "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835"),
        ),
    ),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_config(paths: StoragePaths) -> dict[str, object]:
    if not paths.config_file.is_file():
        return {}
    try:
        data = json.loads(paths.config_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_config_keys(paths: StoragePaths, updates: dict[str, object]) -> None:
    cfg = _load_config(paths)
    cfg.update(updates)
    atomic_write_json(paths.config_file, cfg)


def resolve_model_root(paths: StoragePaths, repo_root: Path = REPO_ROOT) -> Path:
    """Resolve shared out-of-repo model directory (shared across Codex & Gemini)."""
    env_override = os.environ.get("LINDY_MODEL_ROOT")
    if env_override:
        cand = Path(os.path.expandvars(env_override)).resolve()
    else:
        cfg = _load_config(paths)
        cfg_mr = cfg.get("model_root")
        if cfg_mr and not str(cfg_mr).startswith("<"):
            cand = Path(os.path.expandvars(str(cfg_mr))).resolve()
        else:
            local_appdata = os.environ.get("LOCALAPPDATA")
            if local_appdata:
                cand = (Path(local_appdata) / "LindyAssistant" / "models").resolve()
            else:
                cand = (paths.data_root.parent / "models").resolve()
    if is_inside_repo(cand, repo_root):
        raise ValueError(f"Refusing to place semantic models inside repository: {cand}")
    return cand


def vector_db_path(paths: StoragePaths, graph_id: str) -> Path:
    return paths.cache_root / f"semantic_vectors_{graph_id}.sqlite"


def check_runtime_deps() -> dict[str, bool]:
    out: dict[str, bool] = {}
    for pkg in REQUIRED_RUNTIME_PACKAGES:
        try:
            __import__(pkg)
            out[pkg] = True
        except ImportError:
            out[pkg] = False
    return out


def model_dir_for(model_root: Path, model_id: str) -> Path:
    if model_id not in MODEL_SPECS:
        raise ValueError(f"unknown_model_id:{model_id}")
    return model_root / model_id


def verify_installed_model(model_root: Path, model_id: str) -> tuple[bool, str, dict[str, object]]:
    """Verify pinned files exist, match byte size, and match pinned SHA-256 prefix/digest."""
    if model_id not in MODEL_SPECS:
        return False, "unknown_model_id", {}
    spec = MODEL_SPECS[model_id]
    mdir = model_root / model_id
    if not mdir.is_dir():
        return False, "not_installed", {}
    verified_files: list[dict[str, object]] = []
    manifest_file = mdir / "manifest.json"
    recorded: dict[str, str] = {}
    if manifest_file.is_file():
        try:
            mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(mdata, dict) and isinstance(mdata.get("files"), dict):
                recorded = {str(k): str(v) for k, v in mdata["files"].items()}
        except (OSError, json.JSONDecodeError):
            return False, "corrupt_manifest", {}

    for fs in spec.files:
        fp = mdir / fs.rel_path
        if not fp.is_file():
            return False, f"missing_file:{fs.rel_path}", {}
        actual_bytes = fp.stat().st_size
        if fs.expected_bytes and actual_bytes != fs.expected_bytes:
            return False, f"size_mismatch:{fs.rel_path}", {"expected": fs.expected_bytes, "actual": actual_bytes}
        actual_sha = _sha256_file(fp)
        if fs.sha256_prefix and not actual_sha.startswith(fs.sha256_prefix):
            return False, f"sha256_mismatch:{fs.rel_path}", {}
        if fs.rel_path in recorded and recorded[fs.rel_path] != actual_sha:
            return False, f"manifest_sha256_mismatch:{fs.rel_path}", {}
        verified_files.append({"path": fs.rel_path, "bytes": actual_bytes, "sha256": actual_sha})
    return True, "ok", {"model_id": model_id, "revision": spec.hf_revision, "files": verified_files, "dir": str(mdir)}


def get_semantic_status(paths: StoragePaths, graph_id: str | None = None) -> dict[str, object]:
    """Strictly read-only semantic enhancement status (ZERO network calls, ZERO model loading, NEVER resets idle)."""
    from .semantic_worker import DEFAULT_IDLE_MINUTES, get_worker_status

    cfg = _load_config(paths)
    enabled = bool(cfg.get("semantic_enabled", True))
    active_model = str(cfg.get("semantic_model") or "bge-m3")
    idle_minutes = float(cfg.get("semantic_idle_minutes", DEFAULT_IDLE_MINUTES))
    prompt_dismissed = bool(cfg.get("semantic_prompt_dismissed", False))
    prompt_last_shown = str(cfg.get("semantic_prompt_last_shown_at") or "") or None
    prompt_cooldown_days = float(cfg.get("semantic_prompt_cooldown_days", DEFAULT_PROMPT_COOLDOWN_DAYS))
    runtime_py = str(cfg.get("semantic_runtime_python") or "") or None
    runtime_py_ok = bool(runtime_py and Path(runtime_py).is_file())
    deps = check_runtime_deps()
    deps_ok = all(deps.values())
    try:
        mroot = resolve_model_root(paths)
    except ValueError as exc:
        return {
            "semantic_status": "invalid_model_root",
            "enabled": enabled,
            "error": str(exc),
            "deps": deps,
        }

    installed_models: list[str] = []
    for mid in MODEL_SPECS:
        d = mroot / mid
        if (d / "onnx" / "model_int8.onnx").is_file() and (d / "tokenizer.json").is_file():
            installed_models.append(mid)

    if not enabled:
        status = "disabled"
    elif active_model not in installed_models:
        status = "not_installed"
    elif not deps_ok and not runtime_py_ok:
        status = "deps_missing"
    else:
        status = "ready"

    worker_info = get_worker_status(mroot, active_model) if active_model in installed_models else {"running": False, "pid": None}

    vec_count: int | None = None
    vec_model: str | None = None
    if graph_id:
        vdb = vector_db_path(paths, graph_id)
        if vdb.is_file():
            try:
                conn = sqlite3.connect(f"file:{vdb.resolve().as_posix()}?mode=ro", uri=True)
                try:
                    meta = {
                        str(r[0]): str(r[1])
                        for r in conn.execute("SELECT key, value FROM semantic_meta").fetchall()
                    }
                    vec_model = meta.get("model_id")
                    vec_count = int(conn.execute("SELECT COUNT(*) FROM semantic_vectors").fetchone()[0])
                    if status == "ready" and (
                        vec_model != active_model
                        or meta.get("chunk_scheme") != CHUNK_SCHEME
                        or meta.get("instance_id") != (read_instance_id(paths) or "")
                    ):
                        status = "index_stale"
                finally:
                    conn.close()
            except sqlite3.DatabaseError:
                status = "index_corrupt"
        elif status == "ready":
            status = "index_missing"

    runtime_source = "isolated_venv" if runtime_py_ok else ("host_python" if deps_ok else "missing")
    runtime_ready = bool(deps_ok or runtime_py_ok)
    runtime_note = (
        "Host Python has no ML deps (expected); using isolated runtime_python."
        if (runtime_py_ok and not deps_ok)
        else ""
    )
    return {
        "semantic_status": status,
        "enabled": enabled,
        "active_model": active_model,
        "idle_minutes": idle_minutes,
        "worker": worker_info,
        "model_root": str(mroot),
        "installed_models": installed_models,
        "deps": deps,
        "deps_ok": deps_ok,
        "host_deps": deps,
        "host_deps_ok": deps_ok,
        "runtime_source": runtime_source,
        "runtime_ready": runtime_ready,
        "runtime_note": runtime_note,
        "runtime_python": runtime_py,
        "runtime_python_exists": runtime_py_ok,
        "prompt_dismissed": prompt_dismissed,
        "install_prompt": compute_install_prompt_info(
            status=status,
            enabled=enabled,
            prompt_dismissed=prompt_dismissed,
            last_shown_at=prompt_last_shown,
            cooldown_days=prompt_cooldown_days,
            active_model=active_model,
        ),
        "download_sources": {
            mid: [
                {
                    "source_id": ds.source_id,
                    "kind": ds.kind,
                    "label": ds.label,
                    "url": ds.base_url_template.format(hf_repo=MODEL_SPECS[mid].hf_repo, hf_revision=MODEL_SPECS[mid].hf_revision),
                    "verified_note": ds.verified_note,
                }
                for ds in srcs
            ]
            for mid, srcs in MODEL_DOWNLOAD_SOURCES.items()
        },
        "source_audit_note": UNVERIFIED_SOURCE_NOTES,
        "vector_chunk_count": vec_count,
        "indexed_model": vec_model,
        "available_models": {
            mid: {
                "hf_repo": sp.hf_repo,
                "hf_revision": sp.hf_revision,
                "license": sp.license_note,
                "dim": sp.dim,
                "download_bytes": sp.total_bytes,
                "download_mb": round(sp.total_bytes / (1024 * 1024), 1),
            }
            for mid, sp in MODEL_SPECS.items()
        },
    }


def set_idle_minutes(paths: StoragePaths, minutes: float) -> tuple[bool, dict[str, object]]:
    if minutes < 0:
        return False, {"error": "idle_minutes_must_be_non_negative"}
    _save_config_keys(paths, {"semantic_idle_minutes": float(minutes)})
    if minutes == 0:
        from .semantic_worker import unload_worker
        cfg = _load_config(paths)
        active = str(cfg.get("semantic_model") or "bge-m3")
        try:
            unload_worker(resolve_model_root(paths), active)
        except Exception:
            pass
    return True, {"ok": True, "idle_minutes": float(minutes)}


def _encode_texts_smart(
    paths: StoragePaths,
    model_id: str,
    op: str,
    texts: list[str],
    *,
    timeout_s: float = 30.0,
) -> list[list[float]]:
    """Encode queries or passages via resident worker (idle > 0) or immediate release (idle == 0)."""
    from .semantic_worker import DEFAULT_IDLE_MINUTES, encode_via_worker, unload_worker

    cfg = _load_config(paths)
    idle_min = float(cfg.get("semantic_idle_minutes", DEFAULT_IDLE_MINUTES))
    runtime_py = str(cfg.get("semantic_runtime_python") or "") or None
    mroot = resolve_model_root(paths)
    if idle_min <= 0:
        if all(check_runtime_deps().values()):
            emb = OnnxCpuEmbedder(mroot / model_id, MODEL_SPECS[model_id])
            return emb.encode_queries(texts) if op == "encode_queries" else emb.encode_passages(texts)
        if runtime_py:
            try:
                return encode_via_worker(
                    mroot, model_id, op, texts,
                    idle_seconds=5.0, runtime_python=runtime_py, timeout_s=timeout_s,
                )
            finally:
                try:
                    unload_worker(mroot, model_id)
                except Exception:
                    pass
    return encode_via_worker(
        mroot, model_id, op, texts,
        idle_seconds=idle_min * 60.0, runtime_python=runtime_py, timeout_s=timeout_s,
    )


def encode_queries_smart(paths: StoragePaths, model_id: str, queries: list[str]) -> list[list[float]]:
    """Encode queries using on-demand resident worker when idle_minutes > 0, else immediate release."""
    return _encode_texts_smart(paths, model_id, "encode_queries", queries, timeout_s=30.0)


def encode_passages_smart(paths: StoragePaths, model_id: str, passages: list[str]) -> list[list[float]]:
    """Encode passages using on-demand resident worker (supports isolated .venv runtime_python)."""
    return _encode_texts_smart(paths, model_id, "encode_passages", passages, timeout_s=180.0)


def compute_install_prompt_info(
    *,
    status: str,
    enabled: bool,
    prompt_dismissed: bool,
    last_shown_at: str | None,
    cooldown_days: float = DEFAULT_PROMPT_COOLDOWN_DAYS,
    active_model: str = "bge-m3",
) -> dict[str, object]:
    """Read-only install reminder decision (ZERO network calls, ZERO config writes)."""
    spec = MODEL_SPECS.get(active_model) or MODEL_SPECS["bge-m3"]
    model_mb = round(spec.total_bytes / (1024 * 1024), 1)
    model_dec_mb = round(spec.total_bytes / 1_000_000)
    total_mb = round(model_mb + RUNTIME_DEPS_APPROX_MB)
    if not enabled:
        should, reason = False, "disabled"
    elif status in ("ready", "index_missing", "index_stale"):
        should, reason = False, "already_installed"
    elif status == "index_corrupt":
        should, reason = False, "index_corrupt"
    elif prompt_dismissed:
        should, reason = False, "dismissed"
    else:
        should, reason = True, "eligible"
        if last_shown_at and cooldown_days > 0:
            try:
                prev_dt = datetime.fromisoformat(last_shown_at.replace("Z", "+00:00"))
                if prev_dt.tzinfo is None:
                    prev_dt = prev_dt.replace(tzinfo=timezone.utc)
                elapsed_days = (datetime.now(timezone.utc) - prev_dt).total_seconds() / 86400.0
                if elapsed_days < cooldown_days:
                    should, reason = False, "cooldown"
            except ValueError:
                pass
    msg = (
        f"林迪助手已正常启用。当前使用基础检索模式，可以选择安装约 {model_dec_mb} MB（{model_mb} MiB）"
        f"的本地离线语义模型（{spec.model_id} INT8 ONNX，另需约 {RUNTIME_DEPS_APPROX_MB} MiB 隔离运行依赖，"
        f"合计约 {total_mb} MiB），增强模糊表达、口语及跨语言检索。是否现在下载？也可以直接继续使用。"
    )
    return {
        "should_prompt": should,
        "reason": reason,
        "recommended_model": spec.model_id,
        "model_download_bytes": spec.total_bytes,
        "model_download_mb": model_mb,
        "runtime_deps_approx_mb": RUNTIME_DEPS_APPROX_MB,
        "total_approx_mb": total_mb,
        "cooldown_days": float(cooldown_days),
        "last_shown_at": last_shown_at,
        "message": msg,
    }


def decline_semantic_prompt(
    paths: StoragePaths,
    *,
    dismissed: bool = True,
    snooze_days: float | None = None,
) -> dict[str, object]:
    """Persist reminder preference out-of-repo (permanent decline, snooze cooldown, or reset)."""
    if snooze_days is not None:
        if snooze_days < 0:
            return {"ok": False, "error": "snooze_days_must_be_non_negative"}
        ts = _now_iso()
        _save_config_keys(paths, {
            "semantic_prompt_dismissed": False,
            "semantic_prompt_last_shown_at": ts,
            "semantic_prompt_cooldown_days": float(snooze_days),
        })
        return {"ok": True, "semantic_prompt_dismissed": False, "semantic_prompt_last_shown_at": ts, "cooldown_days": float(snooze_days)}
    updates: dict[str, object] = {"semantic_prompt_dismissed": dismissed}
    if not dismissed:
        updates["semantic_prompt_last_shown_at"] = ""
    _save_config_keys(paths, updates)
    return {"ok": True, "semantic_prompt_dismissed": dismissed}


def switch_active_model(paths: StoragePaths, model_id: str, *, enabled: bool = True) -> tuple[bool, dict[str, object]]:
    if model_id not in MODEL_SPECS:
        return False, {"error": f"unknown_model_id:{model_id}"}
    from .semantic_worker import unload_worker
    cfg = _load_config(paths)
    prev = str(cfg.get("semantic_model") or "bge-m3")
    if prev != model_id or not enabled:
        try:
            unload_worker(resolve_model_root(paths), prev)
        except Exception:
            pass
    _save_config_keys(paths, {"semantic_model": model_id, "semantic_enabled": enabled})
    return True, {"ok": True, "active_model": model_id, "enabled": enabled}


def remove_installed_model(paths: StoragePaths, model_id: str) -> tuple[bool, dict[str, object]]:
    if model_id not in MODEL_SPECS:
        return False, {"error": f"unknown_model_id:{model_id}"}
    from .semantic_worker import unload_worker
    mroot = resolve_model_root(paths)
    try:
        unload_worker(mroot, model_id)
    except Exception:
        pass
    mdir = mroot / model_id
    if not mdir.exists():
        return True, {"ok": True, "removed": False, "reason": "not_installed"}
    shutil.rmtree(mdir)
    cfg = _load_config(paths)
    if cfg.get("semantic_model") == model_id:
        _save_config_keys(paths, {"semantic_enabled": False})
    return True, {"ok": True, "removed": True, "path": str(mdir)}


def import_local_model(paths: StoragePaths, model_id: str, source_dir: Path) -> tuple[bool, dict[str, object]]:
    """Offline import from a local directory into shared out-of-repo model root with verification."""
    if model_id not in MODEL_SPECS:
        return False, {"error": f"unknown_model_id:{model_id}"}
    src = source_dir.resolve()
    if not src.is_dir():
        return False, {"error": f"source_dir_not_found:{src}"}
    spec = MODEL_SPECS[model_id]
    mroot = resolve_model_root(paths)
    dst = mroot / model_id
    stage = mroot / f".staging-{model_id}"
    if stage.exists():
        shutil.rmtree(stage)
    try:
        file_shas: dict[str, str] = {}
        for fs in spec.files:
            sf = src / fs.rel_path
            if not sf.is_file():
                return False, {"error": f"missing_source_file:{fs.rel_path}"}
            df = stage / fs.rel_path
            df.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sf, df)
            actual_bytes = df.stat().st_size
            if fs.expected_bytes and actual_bytes != fs.expected_bytes:
                return False, {"error": f"size_mismatch:{fs.rel_path}", "expected": fs.expected_bytes, "actual": actual_bytes}
            sha = _sha256_file(df)
            if fs.sha256_prefix and not sha.startswith(fs.sha256_prefix):
                return False, {"error": f"sha256_mismatch:{fs.rel_path}"}
            file_shas[fs.rel_path] = sha
        atomic_write_json(stage / "manifest.json", {
            "model_id": model_id,
            "hf_repo": spec.hf_repo,
            "hf_revision": spec.hf_revision,
            "imported_at": _now_iso(),
            "files": file_shas,
        })
        if dst.exists():
            shutil.rmtree(dst)
        stage.rename(dst)
        return True, {"ok": True, "model_id": model_id, "path": str(dst), "files": file_shas}
    except Exception:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        raise


def list_download_sources(model_id: str) -> list[DownloadSourceSpec]:
    return list(MODEL_DOWNLOAD_SOURCES.get(model_id, ()))


def install_model(
    paths: StoragePaths,
    model_id: str,
    *,
    approve_download: bool = False,
    source: str = "huggingface",
    max_retries: int = 2,
    base_url_override: str | None = None,
) -> tuple[bool, dict[str, object]]:
    """Explicitly approved download from a verified source (or explicit local mock override).

    Guarantees:
    - Refuses without `approve_download=True`.
    - Never executes remote scripts; verifies exact bytes + pinned 64-char SHA-256 BEFORE atomic install.
    - Supports transient retry, HTTP 206 `.part` resume, and atomic replacement without damaging existing verified files.
    - Skips re-downloading when model is already installed and passes integrity verification.
    """
    import time as _time

    if not approve_download:
        return False, {"error": "explicit_download_approval_required", "hint": "Pass --approve-download only after user confirms model name, size, and source."}
    if model_id not in MODEL_SPECS:
        return False, {"error": f"unknown_model_id:{model_id}"}
    spec = MODEL_SPECS[model_id]

    if base_url_override:
        base_url = base_url_override.rstrip("/")
        source_used = "custom_override"
    else:
        srcs = {s.source_id: s for s in list_download_sources(model_id)}
        if source not in srcs:
            return False, {
                "error": f"unknown_or_unverified_source:{source}",
                "allowed_sources": sorted(srcs),
            }
        base_url = srcs[source].base_url_template.format(hf_repo=spec.hf_repo, hf_revision=spec.hf_revision).rstrip("/")
        source_used = source

    mroot = resolve_model_root(paths)
    mdir = mroot / model_id
    # Short-circuit: never re-download an already-installed, SHA-256 verified model.
    ok_existing, _, existing_info = verify_installed_model(mroot, model_id)
    if ok_existing:
        return True, {
            "ok": True,
            "already_installed": True,
            "model_id": model_id,
            "source": source_used,
            "path": str(mdir),
            "files": {f["path"]: f["sha256"] for f in (existing_info.get("files") or [])},
        }

    mdir.mkdir(parents=True, exist_ok=True)
    file_shas: dict[str, str] = {}
    downloaded_count = 0

    for fs in spec.files:
        dst = mdir / fs.rel_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file() and (not fs.expected_bytes or dst.stat().st_size == fs.expected_bytes):
            sha = _sha256_file(dst)
            if not fs.sha256_prefix or sha.startswith(fs.sha256_prefix):
                file_shas[fs.rel_path] = sha
                continue

        part = dst.with_suffix(dst.suffix + ".part")
        url = f"{base_url}/{fs.url_path}"
        last_err = ""
        fetched = False
        for attempt in range(max_retries + 1):
            start_pos = part.stat().st_size if part.is_file() else 0
            headers = {"User-Agent": "LindyAssistant-OptionalSemantic/1.0"}
            if start_pos > 0:
                headers["Range"] = f"bytes={start_pos}-"
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    code = getattr(resp, "status", 200)
                    mode = "ab" if (start_pos > 0 and code == 206) else "wb"
                    with part.open(mode) as out_f:
                        for chunk in iter(lambda: resp.read(1024 * 1024), b""):
                            out_f.write(chunk)
                fetched = True
                break
            except Exception as exc:
                last_err = type(exc).__name__
                if attempt < max_retries:
                    _time.sleep(0.25 * (attempt + 1))
        if not fetched:
            return False, {
                "error": f"download_failed:{fs.rel_path}:{last_err}",
                "source": source_used,
                "partial_retained": part.is_file(),
            }

        actual_bytes = part.stat().st_size
        if fs.expected_bytes and actual_bytes != fs.expected_bytes:
            part.unlink(missing_ok=True)
            return False, {
                "error": f"download_size_mismatch:{fs.rel_path}",
                "source": source_used,
                "expected": fs.expected_bytes,
                "actual": actual_bytes,
            }
        sha = _sha256_file(part)
        if fs.sha256_prefix and not sha.startswith(fs.sha256_prefix):
            part.unlink(missing_ok=True)
            return False, {
                "error": f"download_sha256_mismatch:{fs.rel_path}",
                "source": source_used,
            }
        os.replace(part, dst)
        file_shas[fs.rel_path] = sha
        downloaded_count += 1

    atomic_write_json(mdir / "manifest.json", {
        "model_id": model_id,
        "hf_repo": spec.hf_repo,
        "hf_revision": spec.hf_revision,
        "source": source_used,
        "installed_at": _now_iso(),
        "files": file_shas,
    })
    return True, {
        "ok": True,
        "already_installed": False,
        "downloaded_files": downloaded_count,
        "model_id": model_id,
        "source": source_used,
        "path": str(mdir),
        "files": file_shas,
    }


# ---------------------------------------------------------------------------
# Structure-aware chunking (never silently drops trailing conditions/exceptions)
# ---------------------------------------------------------------------------

def build_chunks_for_item(
    title: str,
    content: str,
    conditions: list[str],
    exceptions: list[str],
    *,
    short_threshold: int = 280,
    max_body_chunk: int = 320,
) -> list[tuple[int, str, str]]:
    """Return list of `(chunk_idx, chunk_role, text)` preserving conditions & exceptions."""
    t = (title or "").strip()
    c = (content or "").strip()
    cond_txt = "；".join(str(x).strip() for x in conditions if str(x).strip())
    exc_txt = "；".join(str(x).strip() for x in exceptions if str(x).strip())
    ce_parts: list[str] = []
    if cond_txt:
        ce_parts.append(f"适用条件：{cond_txt}")
    if exc_txt:
        ce_parts.append(f"例外与失效：{exc_txt}")
    ce_block = "\n".join(ce_parts)

    combined = f"{t}\n{c}" + (f"\n{ce_block}" if ce_block else "")
    if len(combined) <= short_threshold:
        return [(0, "full", combined)]

    chunks: list[tuple[int, str, str]] = []
    idx = 0
    if len(c) <= max_body_chunk:
        chunks.append((idx, "core", f"{t}\n{c}"))
        idx += 1
    else:
        step = max(120, max_body_chunk - 48)
        pos = 0
        part_no = 1
        while pos < len(c):
            seg = c[pos : pos + max_body_chunk]
            chunks.append((idx, f"body_{part_no}", f"{t}\n{seg}"))
            idx += 1
            part_no += 1
            if pos + max_body_chunk >= len(c):
                break
            pos += step
    if ce_block:
        chunks.append((idx, "cond_exc", f"{t}\n{ce_block}"))
    return chunks


def _pack_f32(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack_f32(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# Lazy ONNX Runtime CPU Embedder (zero heavy deps: no PyTorch / transformers)
# ---------------------------------------------------------------------------

class OnnxCpuEmbedder:
    """Minimal ONNX Runtime CPU encoder supporting CLS (`bge-m3`) and masked mean (`e5`)."""

    def __init__(self, model_dir: Path, spec: ModelSpec, *, intra_op_threads: int = 0) -> None:
        import numpy as np  # type: ignore[import-not-found]
        import onnxruntime as ort  # type: ignore[import-not-found]
        import tokenizers  # type: ignore[import-not-found]

        self._np = np
        self.spec = spec
        raw_tok = tokenizers.Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        if hasattr(raw_tok, "compile"):
            # tokenizers >= 1.0 API: detect real <pad>/[PAD] token ID so XLM-R never pads with <s>=0.
            probe = raw_tok.compile()
            pad_token = "<pad>" if probe.token_to_id("<pad>") is not None else "[PAD]"
            pad_id = probe.token_to_id(pad_token)
            if pad_id is None:
                pad_token, pad_id = "<pad>", 1
            raw_tok.truncation = tokenizers.Truncation(max_length=spec.max_seq_len)
            raw_tok.padding = tokenizers.Padding(pad_id=int(pad_id), pad_token=pad_token)
            self.tokenizer = raw_tok.compile()
        else:
            # tokenizers 0.x legacy API
            pad_token = "<pad>" if raw_tok.token_to_id("<pad>") is not None else "[PAD]"
            pad_id = raw_tok.token_to_id(pad_token)
            if pad_id is None:
                pad_token, pad_id = "<pad>", 1
            raw_tok.enable_truncation(max_length=spec.max_seq_len)
            raw_tok.enable_padding(pad_id=int(pad_id), pad_token=pad_token)
            self.tokenizer = raw_tok

        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if intra_op_threads > 0:
            so.intra_op_num_threads = intra_op_threads
        self.session = ort.InferenceSession(
            str(model_dir / "onnx" / "model_int8.onnx"),
            sess_options=so,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {inp.name for inp in self.session.get_inputs()}

    def _encode_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        np = self._np
        encs = self.tokenizer.encode_batch(texts)
        input_ids = np.array([e.ids for e in encs], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        ort_inputs: dict[str, object] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self._input_names:
            ort_inputs["token_type_ids"] = np.array([e.type_ids for e in encs], dtype=np.int64)
        outputs = self.session.run(None, ort_inputs)
        last_hidden = outputs[0]  # (batch, seq_len, hidden)
        if last_hidden.ndim == 2:
            pooled = last_hidden.astype(np.float32)
        elif self.spec.pooling == "cls":
            pooled = last_hidden[:, 0, :].astype(np.float32)
        else:
            mask = attention_mask[:, :, None].astype(np.float32)
            summed = (last_hidden * mask).sum(axis=1)
            denom = np.clip(mask.sum(axis=1), a_min=1e-9, a_max=None)
            pooled = (summed / denom).astype(np.float32)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms = np.clip(norms, a_min=1e-12, a_max=None)
        normalized = pooled / norms
        return normalized.tolist()

    def encode_queries(self, queries: list[str]) -> list[list[float]]:
        prefixed = [self.spec.query_prefix + q for q in queries]
        return self._encode_texts(prefixed)

    def encode_passages(self, passages: list[str], *, batch_size: int = 16) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(passages), batch_size):
            batch = [self.spec.passage_prefix + p for p in passages[i : i + batch_size]]
            out.extend(self._encode_texts(batch))
        return out


# ---------------------------------------------------------------------------
# Derived Vector Store (separate SQLite in cache_root; zero state.db bump)
# ---------------------------------------------------------------------------

def _open_vector_db(vdb_path: Path) -> sqlite3.Connection:
    vdb_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(vdb_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS semantic_meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS semantic_vectors (
            knowledge_id TEXT NOT NULL,
            chunk_idx INTEGER NOT NULL,
            chunk_role TEXT NOT NULL,
            fact_hash TEXT NOT NULL,
            vec_blob BLOB NOT NULL,
            PRIMARY KEY (knowledge_id, chunk_idx)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sv_kid ON semantic_vectors(knowledge_id)")
    return conn


def compute_item_fact_hash(title: str | None, content: str | None, cond_j: str | None, exc_j: str | None) -> str:
    """Stable hash of all semantic-chunk inputs; used to skip stale derived vectors."""
    return hashlib.sha256(
        f"{title or ''}\n{content or ''}\n{cond_j or '[]'}\n{exc_j or '[]'}".encode("utf-8")
    ).hexdigest()[:16]


def compute_semantic_fact_hashes(state_conn: sqlite3.Connection, graph_id: str, item_ids: set[str]) -> dict[str, str]:
    """Fetch current fact_hash values for live items so stale vectors never pose as fresh."""
    if not item_ids:
        return {}
    out: dict[str, str] = {}
    id_list = sorted(item_ids)
    for i in range(0, len(id_list), 400):
        batch = id_list[i : i + 400]
        ph = ",".join("?" for _ in batch)
        rows = state_conn.execute(
            f"""
            SELECT knowledge_id, title, content, conditions_json, exceptions_json
            FROM knowledge_items
            WHERE graph_id = ? AND knowledge_id IN ({ph})
            """,
            [graph_id, *batch],
        ).fetchall()
        for kid, title, content, cond_j, exc_j in rows:
            out[str(kid)] = compute_item_fact_hash(str(title or ""), str(content or ""), str(cond_j or "[]"), str(exc_j or "[]"))
    return out


def sync_semantic_index(
    state_conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    *,
    model_id: str,
    embed_passages_fn: Callable[[list[str]], list[list[float]]],
    dim: int,
    full_rebuild: bool = False,
    max_items_per_sync: int | None = None,
) -> dict[str, object]:
    """Incrementally sync derived vectors for active/candidate items; purge withdrawn/isolated.

    When `max_items_per_sync` is set, encodes at most that many pending items per call and
    reports `partial=True` + `remaining_items` so queries stay responsive during large batches.
    Zero model calls are made if nothing needs encoding (e.g. steady state or delete-only).
    """
    spec = MODEL_SPECS.get(model_id)
    model_rev = spec.hf_revision if spec else "custom"
    inst_id = read_instance_id(paths) or ""
    vdb_p = vector_db_path(paths, graph_id)
    lock_p = paths.cache_root / f"semantic_vectors_{graph_id}.lock"

    with file_lock(lock_p):
        vconn = _open_vector_db(vdb_p)
        try:
            meta = {str(r[0]): str(r[1]) for r in vconn.execute("SELECT key, value FROM semantic_meta").fetchall()}
            meta_reset = (
                full_rebuild
                or meta.get("instance_id") != inst_id
                or meta.get("graph_id") != graph_id
                or meta.get("model_id") != model_id
                or meta.get("model_revision") != model_rev
                or meta.get("chunk_scheme") != CHUNK_SCHEME
                or meta.get("dim") != str(dim)
            )
            if meta_reset:
                vconn.execute("DELETE FROM semantic_vectors")
                vconn.executemany(
                    "INSERT OR REPLACE INTO semantic_meta (key, value) VALUES (?, ?)",
                    [
                        ("instance_id", inst_id),
                        ("graph_id", graph_id),
                        ("model_id", model_id),
                        ("model_revision", model_rev),
                        ("chunk_scheme", CHUNK_SCHEME),
                        ("dim", str(dim)),
                        ("updated_at", _now_iso()),
                    ],
                )
                existing_hashes: dict[str, str] = {}
            else:
                existing_hashes = {
                    str(r[0]): str(r[1])
                    for r in vconn.execute("SELECT DISTINCT knowledge_id, fact_hash FROM semantic_vectors").fetchall()
                }

            rows = state_conn.execute(
                """
                SELECT knowledge_id, title, content, conditions_json, exceptions_json
                FROM knowledge_items
                WHERE graph_id = ? AND status IN ('active', 'candidate')
                ORDER BY updated_at DESC, knowledge_id ASC
                """,
                (graph_id,),
            ).fetchall()

            live_ids: set[str] = set()
            to_encode_all: list[tuple[str, str, list[tuple[int, str, str]]]] = []
            for kid, title, content, cond_j, exc_j in rows:
                kid_s = str(kid)
                live_ids.add(kid_s)
                fhash = compute_item_fact_hash(str(title or ""), str(content or ""), str(cond_j or "[]"), str(exc_j or "[]"))
                if existing_hashes.get(kid_s) == fhash:
                    continue
                conds = json.loads(cond_j or "[]") if isinstance(cond_j, str) else []
                excs = json.loads(exc_j or "[]") if isinstance(exc_j, str) else []
                chunks = build_chunks_for_item(str(title or ""), str(content or ""), conds, excs)
                to_encode_all.append((kid_s, fhash, chunks))

            # Purge removed / withdrawn / isolated items immediately (zero model load).
            removed_ids = set(existing_hashes) - live_ids
            for rid in removed_ids:
                vconn.execute("DELETE FROM semantic_vectors WHERE knowledge_id = ?", (rid,))

            if max_items_per_sync is not None and len(to_encode_all) > max_items_per_sync:
                to_encode = to_encode_all[:max_items_per_sync]
                remaining = len(to_encode_all) - len(to_encode)
            else:
                to_encode = to_encode_all
                remaining = 0

            flat_texts: list[str] = []
            flat_meta: list[tuple[str, str, int, str]] = []
            for kid_s, fhash, chunks in to_encode:
                for cidx, crole, ctext in chunks:
                    flat_texts.append(ctext)
                    flat_meta.append((kid_s, fhash, cidx, crole))

            if flat_texts:
                vecs = embed_passages_fn(flat_texts)
                changed_kids = {kid_s for kid_s, _, _ in to_encode}
                for ck in changed_kids:
                    vconn.execute("DELETE FROM semantic_vectors WHERE knowledge_id = ?", (ck,))
                for (kid_s, fhash, cidx, crole), vec in zip(flat_meta, vecs):
                    vconn.execute(
                        "INSERT INTO semantic_vectors (knowledge_id, chunk_idx, chunk_role, fact_hash, vec_blob) VALUES (?, ?, ?, ?, ?)",
                        (kid_s, cidx, crole, fhash, _pack_f32(vec)),
                    )

            if meta_reset or removed_ids or flat_texts:
                vconn.execute("INSERT OR REPLACE INTO semantic_meta (key, value) VALUES ('updated_at', ?)", (_now_iso(),))
                vconn.commit()
            total_chunks = int(vconn.execute("SELECT COUNT(*) FROM semantic_vectors").fetchone()[0])
            return {
                "ok": True,
                "model_id": model_id,
                "meta_reset": meta_reset,
                "encoded_items": len(to_encode),
                "encoded_chunks": len(flat_texts),
                "removed_items": len(removed_ids),
                "remaining_items": remaining,
                "partial": remaining > 0,
                "total_chunks": total_chunks,
                "vector_db": str(vdb_p),
            }
        finally:
            vconn.close()


def ensure_semantic_index_synced(
    state_conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    *,
    model_id: str,
    max_items_per_sync: int = 16,
    embed_passages_fn: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, object]:
    """Zero-maintenance pre-query incremental sync (NO model load when already fresh)."""
    spec = MODEL_SPECS[model_id]
    fn = embed_passages_fn or (lambda batch: encode_passages_smart(paths, model_id, batch))
    return sync_semantic_index(
        state_conn,
        paths,
        graph_id,
        model_id=model_id,
        embed_passages_fn=fn,
        dim=spec.dim,
        full_rebuild=False,
        max_items_per_sync=max_items_per_sync,
    )


def search_semantic_vectors(
    vdb_path: Path,
    query_vec: list[float],
    allowed_ids: set[str],
    *,
    expected_instance_id: str,
    expected_graph_id: str,
    expected_model_id: str,
    min_score: float = DEFAULT_SEMANTIC_MIN_SCORE,
    top_k: int = 30,
    expected_fact_hashes: dict[str, str] | None = None,
) -> tuple[bool, list[tuple[str, float]], str]:
    """Exact cosine search strictly scoped to `allowed_ids` BEFORE ranking/top-K.

    Returns `(ok, [(knowledge_id, max_chunk_score), ...], status_reason)`.
    Allows EMPTY results when nothing crosses `min_score`.
    """
    if not allowed_ids:
        return True, [], "ok_empty_scope"
    if not vdb_path.is_file():
        return False, [], "index_missing"
    try:
        conn = sqlite3.connect(f"file:{vdb_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            meta = {str(r[0]): str(r[1]) for r in conn.execute("SELECT key, value FROM semantic_meta").fetchall()}
            if (
                meta.get("instance_id") != expected_instance_id
                or meta.get("graph_id") != expected_graph_id
                or meta.get("model_id") != expected_model_id
                or meta.get("chunk_scheme") != CHUNK_SCHEME
            ):
                return False, [], "index_stale"
            expected_dim = int(meta.get("dim") or 0)
            if expected_dim and len(query_vec) != expected_dim:
                return False, [], "dim_mismatch"

            best_by_kid: dict[str, float] = {}
            allowed_list = sorted(allowed_ids)
            for i in range(0, len(allowed_list), 400):
                batch = allowed_list[i : i + 400]
                ph = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT knowledge_id, fact_hash, vec_blob FROM semantic_vectors WHERE knowledge_id IN ({ph})",
                    batch,
                ).fetchall()
                for kid, fhash, blob in rows:
                    ks = str(kid)
                    if expected_fact_hashes is not None:
                        exp_h = expected_fact_hashes.get(ks)
                        if exp_h is not None and str(fhash) != exp_h:
                            continue
                    vec = _unpack_f32(blob)
                    score = _dot(query_vec, vec)
                    prev = best_by_kid.get(ks)
                    if prev is None or score > prev:
                        best_by_kid[ks] = score
        finally:
            conn.close()
    except (sqlite3.DatabaseError, struct.error, ValueError):
        return False, [], "index_corrupt"

    ranked = [(kid, sc) for kid, sc in best_by_kid.items() if sc >= min_score]
    ranked.sort(key=lambda x: (-x[1], x[0]))
    return True, ranked[:top_k], "ok"


def prune_semantic_tail(
    hits: list[tuple[str, float]],
    keyword_ids: set[str],
    *,
    min_score: float = 0.50,
    anchor_score: float = 0.65,
    max_drop: float = 0.12,
) -> list[tuple[str, float]]:
    """Recall-first gentle relative tail pruning (never raises the global min_score floor).

    - When no strong semantic anchor exists (`top_score < anchor_score`), keeps ALL hits >= min_score.
    - When a strong anchor exists, prunes ONLY weak semantic-only tail hits well below it,
      and NEVER prunes any hit that also matched keyword search (`keyword_ids`).
    """
    if not hits:
        return []
    top_sc = max(sc for _, sc in hits)
    if top_sc < anchor_score:
        return hits
    floor = max(min_score, top_sc - max_drop)
    return [(kid, sc) for kid, sc in hits if sc >= floor or kid in keyword_ids]


def rrf_fuse(
    keyword_ids: list[str],
    semantic_ids: list[str],
    *,
    k: int = DEFAULT_RRF_K,
    w_kw: float = 1.0,
    w_sem: float = 1.0,
) -> list[tuple[str, float, str]]:
    """Reciprocal Rank Fusion over two independent ranked lists.

    Returns `[(knowledge_id, rrf_score, hit_source), ...]` where `hit_source` is
    `'both'`, `'keyword'`, or `'semantic'`.
    """
    scores: dict[str, float] = {}
    kw_seen: set[str] = set()
    sem_seen: set[str] = set()
    for rank, kid in enumerate(keyword_ids, start=1):
        if kid in kw_seen:
            continue
        kw_seen.add(kid)
        scores[kid] = scores.get(kid, 0.0) + w_kw / (k + rank)
    for rank, kid in enumerate(semantic_ids, start=1):
        if kid in sem_seen:
            continue
        sem_seen.add(kid)
        scores[kid] = scores.get(kid, 0.0) + w_sem / (k + rank)

    # Tie-break stably by keyword presence then ID
    kw_rank = {kid: idx for idx, kid in enumerate(keyword_ids)}
    out: list[tuple[str, float, str]] = []
    for kid, sc in scores.items():
        in_kw = kid in kw_seen
        in_sem = kid in sem_seen
        src = "both" if (in_kw and in_sem) else ("keyword" if in_kw else "semantic")
        out.append((kid, sc, src))
    out.sort(key=lambda x: (-x[1], kw_rank.get(x[0], 10**9), x[0]))
    return out


def compute_semantic_allowed_ids(
    state_conn: sqlite3.Connection,
    graph_id: str,
    effective_rules,
    *,
    knowledge_dir: Path | None = None,
    topic: str | None = None,
    include_candidates: bool = False,
    candidates_only: bool = False,
    layers: list[str] | None = None,
    exclude_ids: list[str] | None = None,
) -> set[str]:
    """Return live-authorized knowledge_ids eligible for semantic vector search BEFORE ranking."""
    from .knowledge import check_knowledge_visibility, infer_knowledge_layer

    excl = {str(x).strip().lower() for x in (exclude_ids or []) if str(x).strip()}
    norm_layers = {str(x).strip().lower() for x in (layers or []) if str(x).strip()}
    rows = state_conn.execute(
        """
        SELECT knowledge_id, topic, kind, status, unverified_notes_json
        FROM knowledge_items
        WHERE graph_id = ? AND status IN ('active', 'candidate')
        """,
        (graph_id,),
    ).fetchall()
    allowed: set[str] = set()
    for kid, tp, kind, status, unv_j in rows:
        kid_s = str(kid)
        if excl and any(kid_s.lower().startswith(ex) for ex in excl):
            continue
        if topic and str(tp) != topic:
            continue
        ok_vis, _r, meta = check_knowledge_visibility(
            state_conn,
            graph_id,
            kid_s,
            knowledge_dir=knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=False,
            allow_superseded=False,
            allow_stale_status=True,
        )
        if not ok_vis:
            continue
        is_legacy_ai = (isinstance(meta, dict) and bool(meta.get("legacy_unapproved_ai"))) or (
            str(kind) == "ai_inference" and str(status) == "active"
        )
        is_cand = str(status) == "candidate" or is_legacy_ai
        if candidates_only and not is_cand:
            continue
        if not include_candidates and not candidates_only and is_cand:
            continue
        if norm_layers:
            unv = json.loads(unv_j or "[]") if isinstance(unv_j, str) else []
            if infer_knowledge_layer(str(tp), unv, str(kind)) not in norm_layers:
                continue
        allowed.add(kid_s)
    return allowed


def get_cached_embedder(model_dir: Path, spec: ModelSpec) -> OnnxCpuEmbedder:
    """Lazy per-process embedder cache so batch queries reuse one loaded ONNX session."""
    key = (str(model_dir.resolve()), spec.model_id)
    cached = _EMBEDDER_CACHE.get(key)
    if cached is not None:
        return cached
    emb = OnnxCpuEmbedder(model_dir, spec)
    _EMBEDDER_CACHE[key] = emb
    return emb


_EMBEDDER_CACHE: dict[tuple[str, str], OnnxCpuEmbedder] = {}

