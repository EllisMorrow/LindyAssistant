"""Regression tests for one-command demo, opt-in preference backups, and --force deprecation.

Zero private data; uses isolated temporary directories only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
DEMO_SCRIPT = REPO_ROOT / "scripts" / "demo.py"


def _run_py(script: Path, *args: str, cwd: Path | None = None) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd or tempfile.gettempdir()),
        env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _run_cli(*args: str) -> tuple[int, dict[str, object]]:
    rc, out, _ = _run_py(LAUNCHER, *args)
    return rc, (json.loads(out) if out.strip() else {})


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_usability_") as tmp:
        root = Path(tmp)

        # 1. One-command demo from an arbitrary cwd containing Chinese + spaces
        zh_cwd = root / "测试 工作区"
        zh_cwd.mkdir(parents=True)
        rc_demo_txt, out_demo_txt, _ = _run_py(DEMO_SCRIPT, "--lang", "zh-CN", cwd=zh_cwd)
        rc_demo_json, out_demo_json, _ = _run_py(DEMO_SCRIPT, "--json", cwd=zh_cwd)
        dj = json.loads(out_demo_json) if out_demo_json.strip() else {}
        checks["demo_explicit_zh_from_zh_space_cwd"] = (
            rc_demo_txt == 0
            and "体验完成" in out_demo_txt
            and "读取 2 篇授权正文" in out_demo_txt
            and "DEMO_EXCLUDED_PLACEHOLDER_TOKEN" not in out_demo_txt
        )
        checks["demo_json_from_zh_space_cwd"] = (
            rc_demo_json == 0
            and dj.get("ok") is True
            and dj.get("recalled_candidates") == 1
            and dj.get("temp_dir_cleaned") is True
            and "DEMO_EXCLUDED_PLACEHOLDER_TOKEN" not in out_demo_json
        )

        # 2. Seed synthetic graph + config.json (with machine paths, fake secret key, and query_aliases) + USER_TOOLS.md
        g = root / "demo_g"
        (g / "pages").mkdir(parents=True)
        (g / "pages" / "Bake.md").write_text(
            "- 烘焙笔记\n  id:: 11111111-1111-4111-8111-111111111111\n  - 冷藏发酵可以放慢酸度变化。\n",
            encoding="utf-8",
        )
        rules = root / "rules.json"
        rules.write_text(json.dumps({"core_pages": ["Bake"]}), encoding="utf-8")
        data_src = root / "data_src"
        data_src.mkdir(parents=True)

        _run_cli("graph-add", "--path", str(g), "--name", "BakeG", "--default", "--data-root", str(data_src), "--json")
        _run_cli("rules-set", "--rules", str(rules), "--data-root", str(data_src), "--json")
        _run_cli("scan", "--data-root", str(data_src), "--json")
        fp = str(_run_cli("read", "--page", "Bake", "--no-expand", "--data-root", str(data_src), "--json")[1].get("primary_fingerprint", ""))
        _run_cli(
            "ingest", "--topic", "烘焙", "--title", "慢发", "--content", "冷藏发酵减缓酸化。",
            "--kind", "experience", "--source-page", "Bake",
            "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp,
            "--data-root", str(data_src), "--json",
        )

        fake_config = {
            "schema_version": 1,
            "cache_root": str(root / "local_cache"),
            "tine_exe": r"C:\FakeTools\tine.exe",
            "caelune_mcp_exe": r"C:\FakeTools\caelune.exe",
            "lindy_engine_root": r"C:\FakeTools\engine",
            "quickkv_exe": r"C:\FakeTools\qkv.exe",
            "api_key": "DO_NOT_EXPORT_CONFIG_KEY_12345",
            "query_aliases": {"缓酵": ["冷藏发酵"]},
        }
        (data_src / "config.json").write_text(json.dumps(fake_config, ensure_ascii=False, indent=2), encoding="utf-8")
        (data_src / "USER_TOOLS.md").write_text(
            "# My Tools\n\n- Fake local calculator script (read-only, no secrets).\n",
            encoding="utf-8",
        )

        # 2a. Default backup-export must NOT include config.json, query_aliases, or USER_TOOLS.md
        z_default = root / "bkp_default.zip"
        rc_def, out_def = _run_cli("backup-export", "--out", str(z_default), "--data-root", str(data_src), "--json")
        with zipfile.ZipFile(z_default, "r") as zf:
            def_names = set(zf.namelist())
        checks["backup_default_excludes_config_and_user_tools"] = (
            rc_def == 0
            and out_def.get("included_preferences") == []
            and "config.json" not in def_names
            and "preferences/query_aliases.json" not in def_names
            and "preferences/USER_TOOLS.md" not in def_names
        )

        # 2b. Default backup still verifies and restores cleanly (legacy format v1 compatibility)
        dst_default = root / "dst_default"
        rc_ver_d, out_ver_d = _run_cli("backup-verify", "--archive", str(z_default), "--json")
        rc_rst_d, out_rst_d = _run_cli("backup-restore", "--archive", str(z_default), "--target-data-root", str(dst_default), "--json")
        checks["backup_legacy_format_restores_without_prefs"] = (
            rc_ver_d == 0
            and out_ver_d.get("status") == "verified"
            and rc_rst_d == 0
            and out_rst_d.get("restored_preferences") == []
            and not (dst_default / "config.json").exists()
            and not (dst_default / "USER_TOOLS.imported.md").exists()
        )

        # 2c. Opt-in export of query_aliases + clean USER_TOOLS.md
        z_prefs = root / "bkp_prefs.zip"
        rc_pr, out_pr = _run_cli(
            "backup-export", "--out", str(z_prefs),
            "--include-query-aliases", "--include-user-tools",
            "--data-root", str(data_src), "--json",
        )
        with zipfile.ZipFile(z_prefs, "r") as zf:
            pr_names = set(zf.namelist())
            qa_blob = zf.read("preferences/query_aliases.json").decode("utf-8")
        checks["backup_opt_in_exports_only_safe_prefs_no_paths_or_secrets"] = (
            rc_pr == 0
            and sorted(out_pr.get("included_preferences") or []) == ["query_aliases", "user_tools_md"]
            and "config.json" not in pr_names
            and "preferences/query_aliases.json" in pr_names
            and "preferences/USER_TOOLS.md" in pr_names
            and "tine_exe" not in qa_blob
            and "FakeTools" not in qa_blob
            and "DO_NOT_EXPORT_CONFIG_KEY" not in qa_blob
        )

        # 2d. Restore opt-in backup -> query_aliases active in minimal config.json, USER_TOOLS staged for review
        dst_prefs = root / "dst_prefs"
        rc_rst_p, out_rst_p = _run_cli("backup-restore", "--archive", str(z_prefs), "--target-data-root", str(dst_prefs), "--json")
        restored_cfg = json.loads((dst_prefs / "config.json").read_text(encoding="utf-8"))
        # Relocate graph & test alias recall immediately works
        rc_rel_p, _ = _run_cli("graph-relocate", "--name", "BakeG", "--path", str(g), "--force", "--data-root", str(dst_prefs), "--json")
        rc_rec_alias, out_rec_alias = _run_cli("recall", "--query", "缓酵", "--compact", "--data-root", str(dst_prefs), "--json")
        checks["backup_restore_activates_aliases_and_stages_user_tools"] = (
            rc_rst_p == 0
            and sorted(out_rst_p.get("restored_preferences") or []) == ["query_aliases", "user_tools_imported_pending_review"]
            and restored_cfg == {"schema_version": 1, "query_aliases": {"缓酵": ["冷藏发酵"]}}
            and (dst_prefs / "USER_TOOLS.imported.md").is_file()
            and not (dst_prefs / "USER_TOOLS.md").exists()
            and rc_rel_p == 0
            and rc_rec_alias == 0
            and len(out_rec_alias.get("items") or []) == 1
        )

        # 2e. Secret scan refuses exporting USER_TOOLS.md with fake secret, without echoing it
        fake_secret = "sk-1234567890abcdefghijklmnop"
        (data_src / "USER_TOOLS.md").write_text(f"# Tools\n\ntoken={fake_secret}\n", encoding="utf-8")
        z_sec = root / "bkp_secret.zip"
        rc_sec, out_sec = _run_cli(
            "backup-export", "--out", str(z_sec), "--include-user-tools", "--data-root", str(data_src), "--json",
        )
        checks["backup_refuses_secret_in_user_tools_without_echo"] = (
            rc_sec == 2
            and "user_tools_refused_secret_detected" in str(out_sec.get("error", ""))
            and fake_secret not in json.dumps(out_sec)
            and not z_sec.exists()
        )

        # 3. backup-restore --force is hidden from --help, emits deprecation warning, and refuses non-empty dir
        _, help_out, _ = _run_py(LAUNCHER, "backup-restore", "--help")
        rc_f, out_f = _run_cli(
            "backup-restore", "--archive", str(z_default),
            "--target-data-root", str(dst_default), "--force", "--json",
        )
        checks["backup_restore_force_hidden_deprecated_and_refused"] = (
            "--force" not in help_out
            and rc_f == 2
            and out_f.get("status") == "target_not_empty"
            and bool(out_f.get("deprecated_flag_ignored"))
            and any("deprecated_force_flag_ignored" in str(w) for w in (out_f.get("warnings") or []))
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
