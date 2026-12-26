[English](QUICK-START.md) · [简体中文](QUICK-START.zh-CN.md)

# 5 分钟快速开始

1. **克隆完整仓库**（不要只复制单个 `SKILL.md`）：
   ```bash
   git clone https://github.com/EllisMorrow/LindyAssistant.git
   cd LindyAssistant
   ```
2. **运行零配置虚构示例**（自动创建并清理临时目录，不碰私人资料）：
   ```bash
   python scripts/demo.py --lang zh-CN
   ```
3. **将 Skill 联接到你的 AI 客户端**：
   ```bash
   python scripts/install.py --client auto
   ```
   自动检测并支持 Codex、Antigravity、Gemini CLI、Claude Code。
4. **体检确认联接正常**：
   ```bash
   python scripts/setup_check.py
   ```
5. **开新窗口用自然语言开始**：
   - “使用林迪助手接入 `<目录>`，先只允许读这两篇核心笔记。”
   - “把刚才总结的经验连同条件和例外存成候选知识。”
   - 换另一个 AI 客户端说：“使用林迪助手，接续刚才的进度。”

延伸：[研究提示词](PROMPTS.zh-CN.md) · [零基础教程](USER-GUIDE.zh-CN.md) · [可选语义模型](SEMANTIC-MODELS.zh-CN.md) · [权限说明](PERMISSIONS.zh-CN.md) · [官方网站](https://ellismorrow.github.io/LindyAssistant/zh-CN/)
