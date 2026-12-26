[English](PRIVACY-AND-SECURITY.md) · [简体中文](PRIVACY-AND-SECURITY.zh-CN.md)

# 隐私与安全说明

林迪助手致力于把你的个人知识、权限规则和可选语义向量完全留在本地、由你自己掌控，同时如实说明应用层工具的能力边界。

---

## 1. 本地存储 vs 云端宿主 AI 边界

- **数据保存在本地**：原始笔记在 `<GRAPH_DIR>` 内始终只读且不被修改。SQLite 权威知识库（`state.db`）、权限规则、任务检查点、FTS5 索引、可选本地关系索引（`relations_<graph_id>.sqlite`）以及可选的派生向量库都存放在仓库外的 `<DATA_ROOT>` 与 `<CACHE_ROOT>`。
- **本地存储 ≠ 离线推理**：林迪助手自身**不内置大语言模型**，也**不发起任何后台联网请求**；可选本地关系索引（`index-build`）完全由纯标准库 SQLite 完成，零 LLM、零语义模型调用。但如果你接入的宿主 AI 客户端（Codex、Gemini CLI / Antigravity、Claude Code 等）使用云端模型，**经你授权读取的正文、召回结果或图片仍会发送给对应模型服务商**，受其隐私政策约束。
- **先用虚构数据试跑**：接入新 AI 客户端时，建议先通过 `python scripts/demo.py`（虚构园艺笔记 `examples/demo_garden/`）或独立的 `--trial` 试用库验证流程。

---

## 2. 零遥测、零网络端口、零常驻服务

- **零遥测与统计**：无使用上报、无崩溃上传、无云端账号、无自动检查更新。
- **零监听网络端口**：核心命令只访问本地文件与 SQLite（WAL）。即使是可选的离线语义编码 Worker，也**仅**使用操作系统本地 IPC：
  - Windows：命名管道（`\\.\pipe\LindyAssistant-Sem-<key>`，`AF_PIPE`）。
  - macOS / Linux：用户隔离的 Unix 域套接字（`/tmp/lindy_sem_<uid>_<key>.sock`，`AF_UNIX`）。
- **零系统服务与自启**：不注册 Windows 服务、守护进程、计划任务或开机自启项。可选语义 Worker 仅按需启动，默认闲置 30 分钟自动退出释放内存（设置 `semantic-idle --minutes 0` 可即用即放）。

---

## 3. 语义 Worker IPC 与 `authkey` 传递

- 每次启动 Worker 都会随机生成 128 位（`secrets.token_hex(16)`）`authkey`。
- 密钥**仅通过 `stdin` 管道传入**（`--authkey-stdin`）并在交接后立即关闭，**绝不**出现在命令行参数（`argv`）中，避免被其他进程读取。
- 在 POSIX 系统上，Worker 状态文件权限收紧为仅当前用户可读写（`0600`）。
- Worker 是**严格无状态的文本编码器**：仅接收文本并返回归一化 `float32` 向量，不打开 `state.db`、不缓存笔记正文、不读取权限规则。

---

## 4. 模型权重与用户数据边界

- **模型权重永不入仓**：`resolve_model_root()` 通过 `is_inside_repo()` 强制拦截把模型下载或导入 `<PROJECT_ROOT>` 的操作。
- **零隐式下载**：`status`、`doctor`、`resume`、`recall` 与 `semantic-status` 绝不联网。只有用户明确同意并传入 `semantic-install --approve-download` 才会下载，且所有文件均经固定 SHA-256 校验后原子落盘。
- **用户数据不受 GPL 约束**：`GPL-3.0-only` 协议**仅适用于林迪助手程序源码**。你的原始笔记、SQLite 数据库、备份归档、知识条目、人工纠正和派生 Markdown 完全归你个人所有。

---

## 5. 凭据过滤、备份安全与应用层限制

- **敏感模式拦截**：对话记忆入库与 `backup-export --include-user-tools` 会扫描疑似密钥/凭据模式，命中即拒绝且不回显密钥值。仍请勿在 `config.json`、`USER_TOOLS.md` 或笔记中存放明文 API Key、Token 或密码。
- **备份保管**：`backup-export` 生成的 ZIP 包含个人知识、人工纠正和权限规则，必须私密保存在仓库外，并避免用普通网盘实时同步正在运行的 WAL 模式 `state.db`。
- **应用层边界**：权限规则（`core` / `progressive` / `reference` / `catalog_only` / `exclude`）**仅约束通过林迪助手执行的操作**，无法替代操作系统沙箱来限制拥有直接读盘权限的第三方 AI Agent。详见 [PERMISSIONS.md](PERMISSIONS.md)。
- **漏洞反馈**：提交问题时请只使用最小可复现的合成步骤，切勿附带真实笔记、路径、数据库或凭据。参见 [SECURITY.md](../SECURITY.md)。
