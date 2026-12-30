[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# 更新日志

## v0.9.0

- 新增按主题的语义导航（`recall --nav` / `--overview --topic`），返回经验系列、分支计数、去重概要、单跳已授权关联主题与三层主题级学习边界（`evidence` / `gaps` / `understanding: unverified_by_program`），保持简单单点查询低开销。
- 新增有界、实时鉴权的双向演变链追溯（`recall --id <ID...> --trace-chain [--max-hops]`），明确区分 `queried` 与 `chain_tail`、防环，并在受限节点处静默停止（零侧信道泄露）。
- 新增显式只读历史回查（`recall --include-superseded`），将已授权的 `status='superseded'` 记录放入独立 `superseded` 分区，不自动复活、不混入现行知识。
- 加固 `qkv-search`（新增 `--quickkv-data-root` 与 `--mode`，默认读取 `structured_research/config.json`）、`tool-status --deep` 与 `structured/quickkv_client.py` 的 QuickKV 数据目录隔离校验，并在配置无效、目录缺失或返回 `profile.root` 不匹配时明确失败，避免静默回退到活动桌面实例。
- 修复 `checkpoint_pending_overlap`、跨主题 `read_coverage_pages_known`、过期 `primary_fp` 检查、`--trace-chain` 前缀碰撞消歧及未启用图谱的 `structured_evidence` 旁路字段泄露。数据库 schema 保持 `v11`，无新增核心依赖。

## v0.8.1

- 父子查询贯通截断状态。暂停不完整统计与比较。
- 写后验证绑定本次事件的节点与父子链。
- 匹配比例和分类成功率采用不同字段。

## v0.8.0

- 新增默认关闭的结构化研究扩展，支持 QuickKV 模板、Markdown 采集、林迪引擎查询及旁路证据关联。
- 加固权限、统计分母、事件身份、回查及索引新鲜度。核心知识库继续使用 schema v11。
