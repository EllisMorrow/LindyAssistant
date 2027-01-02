[English](EXTERNAL-TOOLS.md) · [简体中文](EXTERNAL-TOOLS.zh-CN.md)

# 外部工具分级与官方获取渠道（EXTERNAL-TOOLS）

> 所有公开 URL 均已于本轮实际核验可达；仓库许可证信息直接通过 GitHub API 读取。  
> **核心原则**：林迪助手**仅核心必需 Python 3.10+ 与其内置的 SQLite**；其余工具均为**可选增强**。未配置任何外部工具时，`doctor` 仍返回 `ok: true`（退出码 `0`），核心读取、编目、知识存储、召回与备份迁移均可正常运行。

## 1. 外部工具总表

| 工具 | 分级 | 公开获得 / 开源 | 官方入口 / 下载地址 | 支持平台 | 联网或外传 |
|---|---|---|---|---|---|
| **Python 3.10+** | **核心必需** | 公开 / 开源 | [python.org/downloads](https://www.python.org/downloads/) | Windows / macOS / Linux | 本机运行，不主动外传 |
| **SQLite（Python 内置 `sqlite3`）** | **核心必需** | 公开 / 公有领域 | [sqlite.org](https://www.sqlite.org/)（通常随 Python 内置，无需另装） | 跨平台 | 纯本地文件数据库 |
| **Git** | **可选（克隆/更新用）** | 公开 / 开源 | [git-scm.com](https://git-scm.com/)（用项目 ZIP 部署时非必需） | 跨平台 | 仅在拉取/推送远端时联网 |
| **Tine**（Logseq 兼容桌面端/CLI） | **可选增强** | 公开 / 开源（`AGPL-3.0`） | [github.com/martinkoutecky/tine](https://github.com/martinkoutecky/tine) · [Releases](https://github.com/martinkoutecky/tine/releases) | 桌面与移动端（以官方发布为准） | 本地优先；具体联网特性以官方说明为准 |
| **Caelune / Caelune-MCP** | **可选增强** | 公开 / 开源（`MIT`） | [github.com/EllisMorrow/Caelune](https://github.com/EllisMorrow/Caelune) | Windows 桌面端 + 只读 MCP Server | 本地索引检索；首次下载模型等行为以官方说明为准 |
| **QuickKV** | **可选增强** | 公开 / 开源（`MIT`） | [github.com/EllisMorrow/QuickKV](https://github.com/EllisMorrow/QuickKV) | Windows（具体平台以官方说明为准） | 本地 IPC/词库，不主动外传 |
| **可选专业研究 CLI 扩展**（兼容位 `lindy_engine`） | **可选增强** | **按用户自有工具** | 无公开下载地址（保留兼容配置位） | 视用户环境而定 | **未配置时零影响** |

## 2. 各可选工具的能力、配置、验证与降级说明

### Tine（`tine`）
- **当前程序已接入**：只读调用 `tine` CLI（schema `tine.cli/1`）执行 `page show`（`read --reader tine` / `auto` 回退）与 `tine-doctor` 探活。
- **程序已具备但尚未接入的只读能力（经 `--help` 实测确认）**：`search`（页名与块正文全文搜索）、`query`（OG 简单/高级查询及 `--tql`）、`refs [--block]`（页面/块反向引用）、`block show`、`journal`、`page current`、`pages`。宿主 AI 可按需直接只读编排调用，避免重复造全文或查询引擎。
- **配置与验证**：`tool-locate --tool tine` → `tool-set --tool tine --path "<TINE_EXE>"` → `tool-status --deep`。
- **缺失影响与降级**：不影响核心能力；`read --reader auto` 自动改用本地 Markdown 读取（注意：桌面端句柄继承可能导致 `tine-doctor` 5s 超时，不影响 `page show` 与本地降级）。

### Caelune / Caelune-MCP（`caelune`）
- **当前程序已接入**：仅 `graph-list --discover --probe-caelune` 调用其只读 `cli status --json` 发现已索引图谱（冷启动约需数十秒）。
- **程序已具备但尚未接入的只读能力（经 `--help` 实测确认）**：同时支持 stdio MCP Server 与只读 CLI：`cli query`（支持 `--mode hybrid|lexical`、`--family markdown|pdf|tika`、`--threshold`、`--directory`、`--document-id`）、`cli find`（按标题/文件名/相对路径找文档）、`cli read <ref>`（`--before`/`--after` 上下文扩展）。宿主 AI 应优先复用其混合检索与 PDF 段落定位能力。
- **配置与验证**：`tool-set --tool caelune --path "<CAELUNE_MCP_EXE>"` → `tool-status`。
- **缺失影响与降级**：不影响核心能力；仅无法自动探测 Caelune 索引库，用户可直接使用 `graph-add` 注册图谱路径。

### QuickKV（`quickkv`）
- **当前实际支持**：`qkv-search --query <TERM>` 只读调用（强制 `--read-only --json`），辅助理解个人缩写、别名与键值定义。
- **配置与验证**：`tool-set --tool quickkv --path "<QUICKKV_EXE>"` → `tool-status --deep` → `qkv-search --query "<TERM>"`。
- **缺失影响与降级**：返回 `quickkv_unavailable`，不影响任何扫描、读取或召回功能；可用 `<data_root>/config.json` 中的 `query_aliases` 替代同义词扩展。

### 可选专业研究 CLI 扩展（兼容位 `lindy_engine`）
- **说明**：内部保留 `lindy_engine_root` 兼容配置位，便于用户衔接自有的结构化矩阵/键值/正则研究 CLI；未公开提供，**默认模板 `config.example.json` 已省略该字段，未配置对核心功能零影响**。
- **授权与编排边界**：可通过仓库外 `USER_TOOLS.md` 声明其只读 CLI 调用与筛选边界，不将私人用法写入公开仓库。

## 3. 诊断输出说明

实测在完全未配置 `config.json`、未安装任何外部可选工具的空临时目录运行 `doctor --json`：
- 返回退出码 **`0`**，`"ok": true`。
- 各未配置工具均标记 `"configured": false, "available": false`，**不会被误报为整个林迪助手安装失败**。

## 4. 外部工具授权范围保护（强制规则）

> [!IMPORTANT]
> **林迪助手自身的权限规则不会自动约束外部 Tine、Caelune、QuickKV 或其他第三方 MCP/CLI。** “只读能力”**不等于**拥有读取全部私人数据的权限。

调用任何外部工具前，宿主 AI Agent 必须遵守：

1. **先确认范围**：确认用户当次授权的页面/目录/文档集合与目标工具实际会检索的数据范围。
2. **查询前限定范围**：优先使用能够在查询阶段就限定目录、文档 ID、库或已授权前缀的参数（如 Caelune 的 `--document-id`/`--directory`/`--family`、指定图谱/筛选条件等）。
3. **禁止“全库检索后过滤”**：不得以“拿到全部结果后再由 AI 忽略受限项”替代授权范围控制。
4. **零受限信息入模型**：严禁让未授权正文、标题、片段、附件或其他受限信息进入模型上下文或派生记录。
5. **无法限域则回退或暂停**：当外部工具无法可靠限定授权范围时，退回林迪助手自身受控读取（`read`/`read-batch`），或暂停并请求用户明确扩大授权。
6. **统计同样受限**：结构化频次、交叉统计或聚合计数同样不得越过授权范围。
7. **防重复计证**：不同工具命中同一原始资料或同一事件时，不得重复计算为多份独立证据。

## 5. 笔记格式兼容与重命名/移动/拆分边界

| 笔记形态 | 实际支持范围 | 明确限制与注意事项 |
|---|---|---|
| **Logseq / Tine 图谱** | 完整支持子目录页面定位、同名冲突拒读、`[[页面]]` 链接、块 UUID（`id::`）与块引用/嵌入展开、Logseq 图片路径 | 仅通过只读 CLI / 本地文件读取；桌面端句柄继承偶发 `tine-doctor` 超时不影响本地降级（`status --deep` 使用 `--version` + `doctor` + 轻量 `refs` 分层能力探测，并通过 `source_status` 显式暴露 `tine.cli/1` 降级状态） |
| **普通 Markdown（图谱目录内）** | **仅支持**放在 `<GRAPH_DIR>/pages/` 或 `<GRAPH_DIR>/journals/` 内的 `.md` 文件（支持多层子目录、中文与空格文件名、标题大纲、标准 Markdown 图片路径与内容指纹） | **不支持**散放在根目录或其他目录名（如 `Notes/`）下的扁平文件夹；无 Logseq 块 UUID 时禁止伪造 `--source-block-id` |
| **外部 PDF / 论文 / 网页** | 可由 Caelune-MCP 等外部工具限域检索读取 | 当前知识存储仍须绑定有效图谱来源页，`external_reference` **不**支持脱离图谱的独立外部文件，严禁伪绑定 |

**维护笔记文件时的安全操作建议**：
- **整库移动**：迁移后运行 `graph-relocate --name <NAME> --path <NEW_DIR>` 并 `scan --recheck-images`，保持 `graph_id` 与历史知识不丢（遇 `identity_mismatch` 先核实勿盲加 `--force`）。
- **单页改名 / 拆分 / 迁移子目录**：保留原有块 `id::` UUID 以便人工回查；改名或拆分导致路径/页面名变更时，运行 `scan` 识别旧来源缺失与新页发现（新页默认 `catalog_only`，须经授权更新规则后再读取和修订关联知识）。

## 6. 许可证边界提醒

上述外部开源工具（如 Tine 的 `AGPL-3.0`、Caelune 与 QuickKV 的 `MIT`）均不包含在本仓库内，属于独立外部软件；下载和使用时请遵守各自官方许可证。
