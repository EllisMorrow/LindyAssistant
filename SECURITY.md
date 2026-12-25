# Security Policy

## 1. Security Boundary

Lindy Assistant provides **application-layer** scope enforcement and local knowledge management:

- Scope rules (`core` / `progressive` / `reference` / `catalog_only` / `exclude`) govern **only operations executed through Lindy Assistant**.
- They **cannot replace** OS-level file permissions or AI agent sandboxes. A third-party agent with direct filesystem access may still read files on disk.
- **Local storage does not mean offline inference**: data stays on your machine, but authorized content read by a cloud-hosted AI model is still sent to that model provider.
- **External tools are not auto-restricted**: Lindy Assistant rules do not automatically constrain external Tine, Caelune, QuickKV, or other third-party MCP/CLI tools.

## 2. Recommended Practices

- Test any new AI client against the fictional `examples/demo_garden` sample first; review its privacy and data-retention policies before granting access to real notes.
- Backup archives produced by `backup-export` contain personal knowledge, dialogue memory, manual corrections, and rules—store them privately, never commit them to Git, and never live-sync an active SQLite database via consumer cloud drives.
- Never store plaintext API keys, tokens, or passwords in `config.json` or `USER_TOOLS.md`.
- Keep model weights and isolated `.venv` directories outside the Git repository (enforced by `.gitignore` and `scripts/privacy_check.py`).

## 3. Reporting a Vulnerability

If you discover a scope bypass, data-corruption risk, or privacy leak, please report it privately to the repository maintainer (or via GitHub Security Advisories when enabled) with minimal **synthetic** reproduction steps. **Do not** attach real private notes, databases, or credentials.
