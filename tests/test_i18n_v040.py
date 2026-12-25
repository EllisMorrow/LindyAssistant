"""Pure-stdlib regression tests for v0.4.0 internationalization, Agent Skills spec, and installer."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.i18n import detect_lang, normalize_lang, t
from lindy_assistant.store import open_store

RUN_LINDY = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _cli(data_root: Path, *args: str, lang: str = "en", env_extra: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["LINDY_LANG"] = lang
    env["APPDATA"] = str(data_root.parent / "_app")
    env["LOCALAPPDATA"] = str(data_root.parent / "_app")
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(
        [sys.executable, str(RUN_LINDY), *args, "--data-root", str(data_root), "--json"],
        capture_output=True, text=True, encoding="utf-8", env=env,
    )
    payload = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout + r.stderr}
    return r.returncode, payload


def test_i18n_detection_and_prompt_messages() -> None:
    assert normalize_lang("en-US") == "en"
    assert normalize_lang("zh_CN") == "zh-CN"
    assert normalize_lang("zh-Hans") == "zh-CN"
    assert detect_lang("en") == "en"
    assert detect_lang("zh-CN") == "zh-CN"
    assert "Lindy Assistant" in t("semantic_install_prompt", lang="en", model_id="bge-m3", model_dec_mb=586, model_mb=558.4, deps_mb=150, total_mb=708)
    assert "林迪助手" in t("semantic_install_prompt", lang="zh-CN", model_id="bge-m3", model_dec_mb=586, model_mb=558.4, deps_mb=150, total_mb=708)

    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "data"
        d.mkdir()
        env_x = {"LINDY_MODEL_ROOT": str(Path(td) / "empty_models")}
        rc_en, st_en = _cli(d, "status", lang="en", env_extra=env_x)
        assert rc_en == 0 and "Lindy Assistant is ready" in st_en["semantic_install_prompt"]["message"]
        rc_zh, st_zh = _cli(d, "status", lang="zh-CN", env_extra=env_x)
        assert rc_zh == 0 and "林迪助手已正常启用" in st_zh["semantic_install_prompt"]["message"]
        # Machine keys remain 100% identical across languages!
        assert set(st_en.keys()) == set(st_zh.keys())


def test_english_workflow_mixed_notes_and_unicode_paths() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # Path with spaces AND Unicode!
        notes = root / "My Notes 笔记本"
        (notes / "pages").mkdir(parents=True)
        (notes / "journals").mkdir(parents=True)
        (notes / "pages" / "HTTP Retry Rules.md").write_text(
            "- Never retry HTTP 422 validation errors automatically.\n  id:: aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee\n- Mixed note: 缓存击穿 use singleflight with jitter TTL.\n",
            encoding="utf-8",
        )
        data = root / "data store"
        data.mkdir()
        rules_p = root / "rules.json"
        rules_p.write_text(json.dumps({"core_pages": ["HTTP Retry Rules"], "progressive_pages": [], "exclude_pages": [], "exclude_prefixes": [], "catalog_only_pages": [], "reference_pages": []}), encoding="utf-8")
        assert _cli(data, "graph-add", "--name", "Eng", "--path", str(notes), "--default")[0] == 0
        assert _cli(data, "rules-set", "--rules", str(rules_p))[0] == 0
        assert _cli(data, "scan")[0] == 0
        conn = open_store(data / "state.db")
        fp = conn.execute("SELECT fingerprint FROM catalog_state WHERE page='HTTP Retry Rules'").fetchone()[0]
        conn.close()

        rc, ing = _cli(
            data, "ingest", "--source-page", "HTTP Retry Rules", "--source-fp", fp,
            "--source-block-id", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
            "--topic", "Reliability", "--title", "Do not retry 422 errors",
            "--content", "Never retry HTTP 422 validation errors; log payload and surface error.",
            "--conditions", "Stateless REST API client", "--exceptions", "Transient 503 with Retry-After",
            "--kind", "candidate", "--agent", "claude-code",
        )
        assert rc == 0, ing
        # Mixed CJK+EN knowledge recalled via English OR Chinese query
        assert _cli(data, "ingest", "--source-page", "HTTP Retry Rules", "--source-fp", fp,
                    "--topic", "Caching", "--title", "Singleflight 缓存击穿",
                    "--content", "Use singleflight on 缓存击穿 with jittered TTL.", "--kind", "candidate")[0] == 0
        _, r_en = _cli(data, "recall", "--cards", "--include-candidates", "--query", "retry 422")
        assert any("422" in c["t"] for c in r_en.get("candidates", []))
        _, r_mix = _cli(data, "recall", "--cards", "--include-candidates", "--query", "缓存击穿")
        assert any("Singleflight" in c["t"] for c in r_mix.get("candidates", []))

        # Checkpoint handoff works cleanly in English
        assert _cli(data, "task-save", "--task-id", "en-handoff", "--goal", "Audit retries", "--completed", "HTTP Retry Rules", "--next-step", "Verify 503 backoff")[0] == 0
        rc_res, res = _cli(data, "resume", "--mode", "daily", lang="en")
        assert rc_res == 0 and res["counts"]["candidate"] == 2 and res["state_token"]


def test_agent_skills_spec_frontmatter() -> None:
    txt = (REPO_ROOT / "LindyAssistant" / "SKILL.md").read_text(encoding="utf-8")
    assert txt.startswith("---\n")
    fm = txt.split("---\n", 2)[1]
    assert "name: lindy-assistant" in fm
    assert "license: GPL-3.0-only" in fm
    assert "compatibility:" in fm
    assert "metadata:" in fm
    desc_line = next(l for l in fm.splitlines() if l.startswith("description:"))
    assert len(desc_line) - len("description:") <= 1024, f"description too long: {len(desc_line)}"
    assert (REPO_ROOT / "LindyAssistant" / "LEARNING_GUIDE.md").is_file()
    assert (REPO_ROOT / "LindyAssistant" / "LEARNING_GUIDE.zh-CN.md").is_file()


def test_demo_en_zh_and_installer_safety() -> None:
    for lang in ("en", "zh-CN"):
        r = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "demo.py"), "--lang", lang, "--json"], capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        d = json.loads(r.stdout)
        assert d["ok"] is True and d["lang"] == lang and d["passed_steps"] == 9 and d["temp_dir_cleaned"] is True

    with tempfile.TemporaryDirectory() as td:
        target = Path(td)
        # Refuse overwriting an existing plain directory
        plain = target / "LindyAssistant"
        plain.mkdir()
        (plain / "keep.txt").write_text("do-not-delete", encoding="utf-8")
        r_ref = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "install.py"), "--target-dir", str(target), "--json"], capture_output=True, text=True, encoding="utf-8")
        assert r_ref.returncode == 2
        r_uref = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "install.py"), "--target-dir", str(target), "--uninstall", "--json"], capture_output=True, text=True, encoding="utf-8")
        assert r_uref.returncode == 2 and (plain / "keep.txt").is_file()


if __name__ == "__main__":
    test_i18n_detection_and_prompt_messages()
    test_english_workflow_mixed_notes_and_unicode_paths()
    test_agent_skills_spec_frontmatter()
    test_demo_en_zh_and_installer_safety()
    print("PASS: test_i18n_v040 (4/4)")
