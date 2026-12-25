# 贡献指南（CONTRIBUTING）

感谢关注林迪助手（Lindy Assistant）。本项目当前仍处于私有开发阶段，以下为简洁的协作与开源准备规范。

## 1. 核心原则

- **最小充分变更**：优先用清晰、可维护的方案解决真实问题，避免无收益的复杂抽象。
- **轻量标准库优先**：核心运行时仅使用 Python 3.10+ 标准库与 SQLite，不随意引入第三方依赖或常驻后台服务。
- **严格隐私隔离**：提交的代码、文档、测试、示例与提交说明中**禁止**包含真实笔记、个人案例、用户名、本机绝对路径、真实图谱/实例 ID、凭据或本地数据库。一律使用占位符与虚构通用示例（如园艺、烘焙、设备维护）。

## 2. 提交前本地检查

```powershell
# 运行独立部署与环境检查
python scripts/setup_check.py

# 运行全部隔离合成回归测试（全部使用临时目录）
Get-ChildItem tests\test_*.py | ForEach-Object { python $_.FullName }
```

## 3. 文档同步

变更 CLI 参数、配置格式、权限规则或行为边界时，请同步更新 `docs/CLI-REFERENCE.md`、`docs/ARCHITECTURE.md`、`LindyAssistant/SKILL.md` 等受影响文档。

## 4. 许可证状态

本项目采用 **`GNU General Public License v3.0 only`（`SPDX-License-Identifier: GPL-3.0-only`）**，见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。提交贡献即表示同意按同一许可证分发。
