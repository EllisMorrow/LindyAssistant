[English](SEMANTIC-MODELS.md) · [简体中文](SEMANTIC-MODELS.zh-CN.md)

# 可选离线语义模型说明

林迪助手默认**完全依靠 Python 标准库 + SQLite FTS5** 独立运行。离线稠密向量语义层是**纯可选增强**——默认不安装、不启用、不自动下载，且**模型权重永不入仓**。

启用后，`recall --cards --semantic auto|on` 会通过 **RRF（`k=60`）** 融合本地语义相似度与 FTS5 + 稀疏检索线索，改善模糊表述、口语和跨语言召回。

---

## 1. 支持的模型（固定修订与完整 64 位 SHA-256）

| 模型 ID | 上游仓库与固定修订 | 维度 / 序列 | 体积 | 协议 | 定位 |
|---|---|---|---|---|---|
| **`bge-m3`**（默认推荐） | `Xenova/bge-m3`<br>`4de13258303883538bd53b696b452bf8099f0858` | 1024 / 1024（`cls`） | 约 585.5 MB<br>（558.4 MiB） | MIT | 多语言召回效果最佳（建议 `min_score = 0.50`） |
| **`multilingual-e5-base`**（备选） | `Xenova/multilingual-e5-base`<br>`1ec9243030a27d1a115d5c340572074c125b58b2` | 768 / 512（`mean`，带 `query:`/`passage:` 前缀） | 约 295.3 MB<br>（281.6 MiB） | 上游 MIT（Xenova 卡片未显式标注） | 更轻量的备选模型（建议 `min_score = 0.86`） |

### 固定 SHA-256 校验清单

**`bge-m3`（`Xenova/bge-m3`，INT8 ONNX）**
- `onnx/model_int8.onnx`（568,456,694 B）：`a206e10e995aa2a833924bcd725ba5dd6c3425cd34bac3cf2b5677cd2a1c51d6`
- `tokenizer.json`（17,082,821 B）：`6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790`
- `config.json`（770 B）：`734a79bf12d388c1467a4e3ab625f45de7f6906cffcfb93a1eca1787504bed95`
- `tokenizer_config.json`（1,173 B）：`7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4`
- `special_tokens_map.json`（964 B）：`8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835`

**`multilingual-e5-base`（`Xenova/multilingual-e5-base`，INT8 ONNX）**
- `onnx/model_int8.onnx`（278,184,162 B）：`9ddfd8b45086dabc59a7e1bb00463225dace8954962418b240840f2153bc87da`
- `tokenizer.json`（17,082,660 B）：`62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626`
- `config.json`（686 B）：`4c27930e59106027abab56f7531c1fa6b14bbf31e8229ec36d68affa4e869bcd`
- `tokenizer_config.json`（418 B）：`efb5c0d09722e5fe59a462cd2a9976ee216d55b037597d997cd3fe833216da15`
- `special_tokens_map.json`（280 B）：`06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f`

### 隔离运行依赖

请在**仓库外独立 `.venv`** 中安装 `onnxruntime`（CPU）、`tokenizers` 与 `numpy`（合计约 150 MiB），并在 `<DATA_ROOT>/config.json` 中配置 `semantic_runtime_python` 与 `model_root`。`semantic-status` 会如实返回 `runtime_source`（`isolated_venv`、`host_python` 或 `missing`）。

---

## 2. 已实际验证的下载源

`--source` 仅开放经过实网探测且字节/校验一致的宿主：

| `--source` | 类型 | 支持模型 | 验证结论与诚实说明 |
|---|---|---|---|
| **`huggingface`** | 官方发布源 | `bge-m3`、`multilingual-e5-base` | 5/5 文件 HTTP 206 Range + 精确字节一致（`hf.co` 为重定向别名，不单独计数）。 |
| **`modelscope`** | 国内镜像 | `bge-m3` | 5/5 文件精确字节 + **完整 64 位 SHA-256** 一致（经 ModelScope API 及 `cdn-lfs-cn-1` 探测；**本环境无大陆实网延迟测试**）。 |
| **`hf-mirror`** | 国内镜像 | `bge-m3`、`multilingual-e5-base` | 5/5 文件 HTTP 206 Range + 精确字节一致（本机出口下重定向至 `us.aws.cdn.hf.co`；**大陆真实速度/稳定性未实测**）。 |

- **已核查并排除的候选**：ModelScope `onnx-community/bge-m3-ONNX`（字节与 SHA-256 不一致）、Modelers 魔乐社区（404 / SPA HTML）、Gitee AI（404）、GitCode HF（SSL EOF）、OpenI（401）。
- 下载仅在用户明确批准后执行（`--approve-download`），支持 HTTP 206 `.part` 断点续传、SHA-256 校验与原子落盘。

---

## 3. 安装、离线导入与提醒冷却

```sh
# 在线安装（务必先向用户确认模型名、体积与下载源）
python "<SKILL_DIR>/run_lindy.py" semantic-install --model bge-m3 --source huggingface --approve-download --json

# 离线导入本地目录（逐文件校验精确字节与 SHA-256）
python "<SKILL_DIR>/run_lindy.py" semantic-import --model bge-m3 --from-dir "<LOCAL_MODEL_DIR>" --json

# 只读校验已安装模型完整性
python "<SKILL_DIR>/run_lindy.py" semantic-verify --model bge-m3 --json

# 提醒管理：暂缓 N 天（默认冷却 7 天）、永久关闭或重置提醒
python "<SKILL_DIR>/run_lindy.py" semantic-decline --snooze-days 7 --json
python "<SKILL_DIR>/run_lindy.py" semantic-decline --json
python "<SKILL_DIR>/run_lindy.py" semantic-decline --reset --json
```

提醒判定（`install_prompt`）为只读计算，默认冷却周期 **7 天**（`semantic_prompt_cooldown_days`），绝不会在后台静默下载。

---

## 4. 自动增量同步与闲置释放 Worker

- **自动增量同步**：混合检索前 `ensure_semantic_index_synced()` 会自动增量更新 `<CACHE_ROOT>/semantic_vectors_<graph_id>.sqlite`（每次最多 16 条/批并保留 FTS5 响应）。无新增/修订时**零模型加载**；撤回/删除仅通过 SQLite 立即清理。通常无需手动执行 `semantic-rebuild`。
- **按需无状态 Worker**：基于 `AF_PIPE`（Windows）/ `AF_UNIX`（POSIX）与 `stdin` 传入的随机 `authkey`（零网络端口、零系统服务、不缓存正文与规则）。详见 [PRIVACY-AND-SECURITY.zh-CN.md](PRIVACY-AND-SECURITY.zh-CN.md)。
- **闲置自动释放**：默认闲置 **30 分钟** 自动退出（仅真实编码调用重置计时；`status`/`ping` 不重置，且不会中断正在进行的编码）。
  - 设为 `0` 表示即用即放（不常驻）：`semantic-idle --minutes 0`
  - 立即手动释放内存：`semantic-unload`

---

## 5. 重要检索局限：否定句相似度可达 ~0.73

多语言稠密向量擅长捕捉**主题相关性，而不区分逻辑正反**。实测中，`bge-m3` 对同一主题下语义相反的句子（例如“天热时每天浇水”与“天热时切忌每天浇水”）余弦相似度仍可达 **~0.73**。

因此：
- `recall --cards` 默认返回**不含截断正文的索引卡**，避免把条件或否定词裁掉。
- 做判断前务必**通过 `recall --compact --id ...` 展开全文**，核对 `conditions`、`exceptions` 与 `manual_correction`。
- 混合检索结合了保留否定/顺序/比较词的 FTS5——语义模型只负责**找回候选**，不代表结论一致，也不替代核实。
