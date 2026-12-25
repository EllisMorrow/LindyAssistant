[English](SEMANTIC-MODELS.md) · [简体中文](SEMANTIC-MODELS.zh-CN.md)

# Optional Offline Semantic Models

Lindy Assistant runs **fully on Python stdlib + SQLite FTS5** out of the box. The offline dense-embedding layer is **strictly optional** — never installed, enabled, or downloaded automatically, and model weights are **never committed to Git**.

When enabled, it fuses local dense vector similarity with FTS5 + sparse cues using **Reciprocal Rank Fusion (`k=60`)** during `recall --cards --semantic auto|on`, helping recover paraphrased, colloquial, and cross-lingual queries.

---

## 1. Supported Models (Pinned Revisions & Full 64-Char SHA-256)

| Model ID | Upstream Repo & Revision | Dim / Seq | Size | License | Role |
|---|---|---|---|---|---|
| **`bge-m3`** *(default)* | `Xenova/bge-m3`<br>`4de13258303883538bd53b696b452bf8099f0858` | 1024 / 1024 (`cls`) | ~585.5 MB<br>(558.4 MiB) | MIT | Best multilingual recall (recommended `min_score = 0.50`) |
| **`multilingual-e5-base`** *(alt)* | `Xenova/multilingual-e5-base`<br>`1ec9243030a27d1a115d5c340572074c125b58b2` | 768 / 512 (`mean`, `query:`/`passage:` prefixes) | ~295.3 MB<br>(281.6 MiB) | Upstream MIT *(Xenova card unset)* | Smaller footprint alternative (recommended `min_score = 0.86`) |

### Pinned SHA-256 Checksums

**`bge-m3` (`Xenova/bge-m3`, INT8 ONNX)**
- `onnx/model_int8.onnx` (568,456,694 B): `a206e10e995aa2a833924bcd725ba5dd6c3425cd34bac3cf2b5677cd2a1c51d6`
- `tokenizer.json` (17,082,821 B): `6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790`
- `config.json` (770 B): `734a79bf12d388c1467a4e3ab625f45de7f6906cffcfb93a1eca1787504bed95`
- `tokenizer_config.json` (1,173 B): `7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4`
- `special_tokens_map.json` (964 B): `8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835`

**`multilingual-e5-base` (`Xenova/multilingual-e5-base`, INT8 ONNX)**
- `onnx/model_int8.onnx` (278,184,162 B): `9ddfd8b45086dabc59a7e1bb00463225dace8954962418b240840f2153bc87da`
- `tokenizer.json` (17,082,660 B): `62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626`
- `config.json` (686 B): `4c27930e59106027abab56f7531c1fa6b14bbf31e8229ec36d68affa4e869bcd`
- `tokenizer_config.json` (418 B): `efb5c0d09722e5fe59a462cd2a9976ee216d55b037597d997cd3fe833216da15`
- `special_tokens_map.json` (280 B): `06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f`

### Isolated Runtime Dependencies

Install `onnxruntime` (CPU), `tokenizers`, and `numpy` (~150 MiB total) in a **separate out-of-repo `.venv`** and set `semantic_runtime_python` + `model_root` in `<DATA_ROOT>/config.json`. `semantic-status` reports `runtime_source` honestly as `isolated_venv`, `host_python`, or `missing`.

---

## 2. Verified Download Sources

Only live-probed, exact-file-verified hosts are exposed via `--source`:

| `--source` | Type | Models | Verification & Honest Caveats |
|---|---|---|---|
| **`huggingface`** | Official | `bge-m3`, `multilingual-e5-base` | 5/5 files HTTP 206 Range + exact byte size verified (`hf.co` is a redirect alias, not counted separately). |
| **`modelscope`** | China mirror | `bge-m3` | 5/5 files exact byte size + **full 64-char SHA-256** verified via ModelScope API & `cdn-lfs-cn-1`. **Mainland-China latency was not directly benchmarked from this dev network.** |
| **`hf-mirror`** | China mirror | `bge-m3`, `multilingual-e5-base` | 5/5 files HTTP 206 Range + exact byte size verified (redirected to `us.aws.cdn.hf.co` from the dev network). **Mainland-China speed/stability not directly benchmarked.** |

- **Audited and excluded**: ModelScope `onnx-community/bge-m3-ONNX` (bytes/SHA-256 mismatch), Modelers (404 / SPA HTML), Gitee AI (404), GitCode HF (SSL EOF), OpenI (401).
- Downloads require explicit user consent (`--approve-download`), support HTTP 206 `.part` resume, verify pinned SHA-256 checksums, and move into place atomically.

---

## 3. Install, Offline Import & Prompt Cooldown

```sh
# Online install (ONLY after explicit user confirmation of model, size, and source)
python "<SKILL_DIR>/run_lindy.py" semantic-install --model bge-m3 --source huggingface --approve-download --json

# Offline import from a locally copied folder (verifies exact sizes & SHA-256)
python "<SKILL_DIR>/run_lindy.py" semantic-import --model bge-m3 --from-dir "<LOCAL_MODEL_DIR>" --json

# Read-only verification
python "<SKILL_DIR>/run_lindy.py" semantic-verify --model bge-m3 --json

# Snooze install prompt (default cooldown is 7 days), dismiss permanently, or reset
python "<SKILL_DIR>/run_lindy.py" semantic-decline --snooze-days 7 --json
python "<SKILL_DIR>/run_lindy.py" semantic-decline --json
python "<SKILL_DIR>/run_lindy.py" semantic-decline --reset --json
```

`semantic-status` reports `install_prompt` read-only (while `status` and `resume` expose it as `semantic_install_prompt` only when `should_prompt=true`) with a **7-day cooldown** by default (`semantic_prompt_cooldown_days`). Nothing is ever downloaded in the background.

---

## 4. Zero-Maintenance Sync & Idle Worker

- **Auto incremental sync**: Before hybrid retrieval, `ensure_semantic_index_synced()` updates `<CACHE_ROOT>/semantic_vectors_<graph_id>.sqlite` incrementally (up to 16 items per sync batch, preserving FTS5 responsiveness). When nothing changed, **zero model load** occurs; retractions/deletions are pruned purely in SQLite. Use `semantic-rebuild --full` only after major corruption or manual resets.
- **On-demand stateless worker**: Runs over `AF_PIPE` (Windows) / `AF_UNIX` (POSIX) with a random per-worker `authkey` passed via `stdin` (no ports, no services, no cached bodies/rules). See [PRIVACY-AND-SECURITY.md](PRIVACY-AND-SECURITY.md).
- **Idle auto-release**: Defaults to **30 minutes** (timer resets only after real encoding calls, never on `status`/`ping`, and never kills an in-flight encode).
  - Set `0` for immediate release (no residency): `semantic-idle --minutes 0`
  - Unload immediately on demand: `semantic-unload`

---

## 5. Important Retrieval Caveat: Negation Similarity (~0.73)

Dense multilingual embeddings optimize for **topical relatedness, not logical polarity**. In `bge-m3`, two opposite statements on the same topic (e.g., *"water daily when hot"* vs. *"never water daily when hot"*) can still score **~0.73 cosine similarity**.

Because of that:
- `recall --cards` returns **index cards without truncated body snippets**, preventing conditions or negations from being silently sliced off.
- Always **expand selected IDs (`recall --compact --id ...`) and inspect `conditions`, `exceptions`, and `manual_correction` records** before making a decision.
- Hybrid fusion pairs dense vectors with FTS5 (which preserves negation/order/comparison terms) — semantic search helps *find* relevant records; it does **not** certify agreement or replace human/agent verification.
