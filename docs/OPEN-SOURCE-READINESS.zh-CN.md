[English](OPEN-SOURCE-READINESS.md) · [简体中文](OPEN-SOURCE-READINESS.zh-CN.md)

# 开源准备检查清单（Open-Source Readiness）

> 本文档为**通用、脱敏的公开发布前检查清单**，不包含任何私人风险细节或实际个人数据。  
> 策略：本项目已在完成全量历史隐私审计、许可证合规确认与干净克隆验证后，采用**单一仓库 `EllisMorrow/LindyAssistant` + `GPL-3.0-only`** 开源发布（模型权重与用户数据永不入仓）。

## 1. 隐私与历史记录

- [x] 全仓当前跟踪文件完成脱敏检查（零真实姓名、用户名、邮箱、本机路径、私人笔记、附件、ID、凭据）。
- [x] `.gitignore` 与 `scripts/privacy_check.py` 正确排除数据库、备份、日志、缓存、真实配置、模型权重（`*.onnx`/`*.gguf`/`*.safetensors`/`*.part`）、`.venv/` 与 `.worker_*`。
- [x] 全部可达 Git 历史提交、作者/提交者邮箱、分支、标签及 GitHub 附属资产完成审查。
- [x] 未将任何真实私人实验报告或截图混入仓库资源目录。

## 2. 许可证与合规

- [x] 项目所有者明确选定开源许可证为 **`GPL-3.0-only`**（非 `or-later`）并添加完整官方 [../LICENSE](../LICENSE)。
- [x] 核对核心代码零第三方运行依赖（仅 Python 3.10+ 标准库与 SQLite）。
- [x] 明确可选离线模型、隔离运行依赖及外部可选工具（Tine、Caelune、QuickKV 等）不包含在本仓库内，继续遵循各自原许可证（见 [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)）。

## 3. 配置、示例与文档

- [ ] `config.example.json` 等模板仅含占位符与通用示例，无个人路径。
- [ ] `README.md` 清楚说明项目定位、职责边界、非内置 LLM/视觉模型、隐私与数据归属。
- [ ] `docs/AGENT-ONBOARDING.md`、`docs/CLI-REFERENCE.md`、`docs/INSTALLATION.md` 可独立引导新用户与第三方 Agent。
- [ ] 所有文档中的相对链接与页内锚点有效，无失效本地 `file:///` 链接。
- [ ] 已知限制如实披露（未原生提供通用 MCP Server、非自动双向云同步、图片指纹仅证文件一致性不代表理解正确、单块单角色证据约束等）。

## 4. 安装复现与测试

- [ ] 在无历史上下文的新环境验证 `scripts/setup_check.py` 与 `LindyAssistant/run_lindy.py`。
- [ ] 验证包含中文与空格的路径在目标操作系统终端下可用。
- [ ] 全量脱敏回归测试（`tests/test_*.py`）在隔离临时目录内通过。
- [ ] 若声明支持 Linux/macOS 等额外平台，补充对应实测说明；未实测平台明确标注。

## 5. 社区协作与发布

- [ ] 决定并补充 `CONTRIBUTING.md`、`SECURITY.md`（漏洞报告途径）与 Issue 模板（如需开放外部贡献）。
- [ ] 明确版本发布策略与向后兼容性承诺（尤其 SQLite schema 升级与备份回滚）。
- [ ] 正式公开发布前，完成一次第三方零背景只读盲测与人工最终审阅。
