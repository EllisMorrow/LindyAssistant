[English](TRIAL-GUIDE.md) · [简体中文](TRIAL-GUIDE.zh-CN.md)

# 独立试用环境指南

> 目标：在**数据库、知识、纠正、缓存、日志全部独立**的环境中安全体验林迪助手，零影响正式库与原始笔记。

## 1. 最简启动（`--trial` 完全隔离）

```powershell
# PowerShell / CMD 通用；无需设置 PYTHONPATH
python "<SKILL_DIR>\run_lindy.py" status --trial --json
```

`--trial` 自动隔离至：
- **长期数据**：`<APPDATA>\LindyAssistant-Trial\`（SQLite、知识、纠正、规则、检查点、备份）
- **缓存与日志**：`<LOCALAPPDATA>\LindyAssistant-Trial\`

若需多套完全独立的实验库，显式传入 `--data-root <CUSTOM_DIR>`（会自动派生 `<CUSTOM_DIR>\cache`，不共用正式缓存）。

## 2. 复位与卸载

- **完全复位试用数据**：先确认不含需保留的内容，再删除上述两个 `-Trial` 目录即可。
- **安装、双客户端联接与解除联接**：见 [INSTALLATION.md](INSTALLATION.md)（单一权威说明）。
- **第三方 Agent 首次接入**：见 [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md)。

## 3. 安全边界

- 主页面包含任何展开的受限依赖（`reference`/`catalog_only`/`exclude`）时禁止持久化长期知识；含未展开未知引用/图片但主文完整的页面，仅允许以 `--kind candidate --primary-only --independent-primary-evidence` 落库为候选。
- 原始笔记严格只读、零上传 GitHub。
