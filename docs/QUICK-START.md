[English](QUICK-START.md) · [简体中文](QUICK-START.zh-CN.md)

# Quick Start (5 Minutes)

1. **Clone the full repository** (do not copy `SKILL.md` alone):
   ```bash
   git clone https://github.com/EllisMorrow/LindyAssistant.git
   cd LindyAssistant
   ```
2. **Run the zero-config synthetic demo** (disposable temp dir, zero personal data):
   ```bash
   python3 scripts/demo.py --lang en   # use `python` on Windows
   ```
3. **Link the Skill into your AI client**:
   ```bash
   python3 scripts/install.py --client auto
   ```
   Supports Codex (`~/.codex/skills`), Antigravity (`~/.gemini/config/skills`), Gemini CLI (`~/.gemini/skills`), and Claude Code (`~/.claude/skills`).
4. **Verify health**:
   ```bash
   python3 scripts/setup_check.py
   ```
5. **Start using natural language** in a fresh AI session:
   - *"Use Lindy Assistant to register my notes folder `<PATH>` and allow only these 2 pages."*
   - *"Save what we learned as candidate knowledge with conditions and exceptions."*
   - Open a different AI agent and say: *"Use Lindy Assistant to pick up where we left off."*

   - Default stores follow OS conventions automatically (Windows `%APPDATA%`/`%LOCALAPPDATA%`, macOS `~/Library/`, Linux XDG dirs), or pass `--data-root <DIR>` for a portable custom store outside the repository.
Next: [Research Prompts](PROMPTS.md) · [User Guide](USER-GUIDE.md) · [Optional Semantic Search](SEMANTIC-MODELS.md) · [Permissions](PERMISSIONS.md) · [Official Website](https://ellismorrow.github.io/LindyAssistant/en/)
