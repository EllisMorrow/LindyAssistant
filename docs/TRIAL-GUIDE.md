[English](TRIAL-GUIDE.md) · [简体中文](TRIAL-GUIDE.zh-CN.md)

# Trial Environment Guide

> Goal: Safely try Lindy Assistant with **isolated DB, knowledge, corrections, cache, and logs**—zero impact on your production store or original notes.

## 1. Quickest Launch (`--trial` Full Isolation)

```powershell
# Works in PowerShell / CMD; no PYTHONPATH needed
python "<SKILL_DIR>\run_lindy.py" status --trial --json
```

`--trial` automatically isolates data to:
- **Long-term data**: `<APPDATA>\LindyAssistant-Trial\` (SQLite, knowledge, corrections, rules, checkpoints, backups)
- **Cache & logs**: `<LOCALAPPDATA>\LindyAssistant-Trial\`

For multiple independent experiment stores, pass `--data-root <CUSTOM_DIR>` (automatically derives `<CUSTOM_DIR>\cache`, separate from production cache).

## 2. Reset & Uninstall

- **Reset trial data**: Confirm nothing inside needs keeping, then delete the two `-Trial` directories above.
- **Install, client links, and unlinking**: See [INSTALLATION.md](INSTALLATION.md).
- **First-time third-party agent onboarding**: See [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md).

## 3. Safety Boundaries

- Pages with any expanded restricted dependency (`reference` / `catalog_only` / `exclude`) cannot persist long-term knowledge. Pages with complete primary content plus unexpanded unknown refs/images may be saved only as `--kind candidate --primary-only --independent-primary-evidence`.
- Original notes remain strictly read-only and are never uploaded.
