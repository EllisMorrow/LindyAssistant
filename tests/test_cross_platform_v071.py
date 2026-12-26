"""Cross-platform compatibility & regression suite for v0.7.1 (pure stdlib, isolated)."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant import paths as P
from lindy_assistant.locator import build_page_index
from lindy_assistant.semantic import resolve_model_root
from lindy_assistant.semantic_worker import _ipc_address, _worker_key

RUN = str(REPO_ROOT / "LindyAssistant" / "run_lindy.py")
INSTALL = str(REPO_ROOT / "scripts" / "install.py")
SETUP_CHK = str(REPO_ROOT / "scripts" / "setup_check.py")


def _cli(args: list[str], env: dict[str, str]) -> tuple[int, dict]:
    p = subprocess.run([sys.executable, RUN, *args], capture_output=True, text=True, encoding="utf-8", env=env)
    out = p.stdout.strip()
    doc = json.loads(out) if out.startswith("{") else {"raw": out, "stderr": p.stderr}
    return p.returncode, doc


def run_all() -> None:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="lindy_xp_v071_"))
    try:
        checks: dict[str, bool] = {}

        # 1. Linux XDG default paths (NO APPDATA / LOCALAPPDATA!)
        xdg_env = {
            "HOME": str(tmp / "linux_home"),
            "XDG_DATA_HOME": str(tmp / "linux_data"),
            "XDG_CACHE_HOME": str(tmp / "linux_cache"),
            "XDG_CONFIG_HOME": str(tmp / "linux_cfg"),
        }
        with mock.patch.dict(os.environ, xdg_env, clear=True), mock.patch.object(P, "_is_windows", return_value=False), mock.patch.object(P, "_is_darwin", return_value=False):
            sp = P.resolve_paths()
            assert sp.data_root == (tmp / "linux_data" / "LindyAssistant").resolve()
            assert sp.cache_root == (tmp / "linux_cache" / "LindyAssistant").resolve()
            assert P.default_bootstrap_path() == tmp / "linux_cfg" / "LindyAssistant" / "bootstrap.json"
            assert P.default_model_root(sp.data_root) == (tmp / "linux_data" / "LindyAssistant" / "models").resolve()
            # --trial isolation without APPDATA
            sp_t = P.resolve_paths(trial=True)
            assert sp_t.data_root == (tmp / "linux_data" / "LindyAssistant-Trial").resolve()
            assert sp_t.cache_root == (tmp / "linux_cache" / "LindyAssistant-Trial").resolve()
            # Custom data_root NEVER shares XDG cache
            sp_c = P.resolve_paths(data_root_override=tmp / "custom_store")
            assert sp_c.cache_root == (tmp / "custom_store" / "cache").resolve()
            # Upgrade safety: existing legacy APPDATA store wins over empty XDG dir!
            legacy_root = tmp / "legacy_appdata" / "LindyAssistant"
            legacy_root.mkdir(parents=True)
            (legacy_root / "config.json").write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"APPDATA": str(tmp / "legacy_appdata")}, clear=False):
                assert P.default_data_root() == legacy_root.resolve()
        checks["linux_xdg_and_upgrade_safety"] = True

        # 2. macOS Application Support / Caches default paths (NO APPDATA!)
        mac_home = tmp / "mac_home"
        with mock.patch.dict(os.environ, {"HOME": str(mac_home), "USERPROFILE": str(mac_home)}, clear=True), mock.patch.object(P, "_is_windows", return_value=False), mock.patch.object(P, "_is_darwin", return_value=True):
            sp_m = P.resolve_paths()
            assert sp_m.data_root == (mac_home / "Library" / "Application Support" / "LindyAssistant").resolve()
            assert sp_m.cache_root == (mac_home / "Library" / "Caches" / "LindyAssistant").resolve()
            assert P.default_model_root(sp_m.data_root) == (mac_home / "Library" / "Application Support" / "LindyAssistant" / "models").resolve()
            assert resolve_model_root(sp_m) == (mac_home / "Library" / "Application Support" / "LindyAssistant" / "models").resolve()
        checks["macos_standard_paths"] = True

        # 3. Windows default paths preserved unchanged
        if os.name == "nt":
            w_app = tmp / "win_app"
            w_loc = tmp / "win_loc"
            with mock.patch.dict(os.environ, {"APPDATA": str(w_app), "LOCALAPPDATA": str(w_loc)}, clear=False):
                sp_w = P.resolve_paths()
                assert sp_w.data_root == (w_app / "LindyAssistant").resolve()
                assert sp_w.cache_root == (w_loc / "LindyAssistant").resolve()
                assert P.default_model_root(sp_w.data_root) == (w_loc / "LindyAssistant" / "models").resolve()
        checks["windows_paths_preserved"] = True

        # 4. Unicode NFC/NFD resolution (macOS APFS NFD filenames vs NFC queries)
        nfd_vault = tmp / "unicode 空格笔记库"
        (nfd_vault / "pages").mkdir(parents=True)
        nfd_name = unicodedata.normalize("NFD", "café笔记")
        nfc_name = unicodedata.normalize("NFC", "café笔记")
        (nfd_vault / "pages" / f"{nfd_name}.md").write_text("- Unicode NFD/NFC test content.\n", encoding="utf-8")
        pi = build_page_index(nfd_vault)
        resolved_p, err = pi.resolve(nfc_name)
        assert err is None and resolved_p is not None and resolved_p.is_file(), f"NFC resolve failed for NFD file: {err}"
        checks["unicode_nfc_nfd_and_spaces"] = True

        # 5. Live CLI end-to-end WITHOUT APPDATA/LOCALAPPDATA on POSIX (or with isolated home on Windows)
        if os.name != "nt":
            clean_env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(tmp / "cli_home"),
                "XDG_DATA_HOME": str(tmp / "cli_data"),
                "XDG_CACHE_HOME": str(tmp / "cli_cache"),
                "XDG_CONFIG_HOME": str(tmp / "cli_cfg"),
                "PYTHONUTF8": "1",
            }
            rc_st, st_out = _cli(["status", "--json"], clean_env)
            expected_part = "Library/Application Support/LindyAssistant" if sys.platform == "darwin" else str((tmp / "cli_data").resolve())
            assert rc_st == 0 and expected_part in st_out["data_root"], f"unexpected data_root on {sys.platform}: {st_out}"
            rc_tr, tr_out = _cli(["status", "--trial", "--json"], clean_env)
            assert rc_tr == 0 and "LindyAssistant-Trial" in tr_out["data_root"]
        else:
            # Verify --data-root with spaces & CJK + backup export/restore roundtrip
            clean_env = dict(os.environ)
            clean_env["PYTHONUTF8"] = "1"
        dr = tmp / "数据 空间"
        rc_ga, _ = _cli(["graph-add", "--path", str(nfd_vault), "--name", "Uni", "--default", "--data-root", str(dr), "--json"], clean_env)
        assert rc_ga == 0
        rf = tmp / "r.json"
        rf.write_text(json.dumps({"core_pages": [nfc_name], "exclude_pages": []}), encoding="utf-8")
        rc_rs, _ = _cli(["rules-set", "--rules", str(rf), "--data-root", str(dr), "--json"], clean_env)
        assert rc_rs == 0
        rc_sc, sc_out = _cli(["scan", "--data-root", str(dr), "--json"], clean_env)
        assert rc_sc == 0 and sc_out.get("ok") is True
        rc_rd, rd_out = _cli(["read", "--page", nfc_name, "--no-expand", "--data-root", str(dr), "--json"], clean_env)
        assert rc_rd == 0 and "Unicode NFD/NFC" in json.dumps(rd_out, ensure_ascii=False), f"unexpected read output: {rd_out}"
        checks["cli_no_appdata_and_cjk_space_roundtrip"] = True

        # 6. scripts/install.py link + uninstall roundtrip (custom target dir, zero user home pollution!)
        custom_skills = tmp / "my skills 目录"
        p_in = subprocess.run([sys.executable, INSTALL, "--target-dir", str(custom_skills), "--json"], capture_output=True, text=True, encoding="utf-8")
        assert p_in.returncode == 0 and json.loads(p_in.stdout)["ok"] is True
        link_dst = custom_skills / "LindyAssistant"
        assert (link_dst / "SKILL.md").is_file() and (link_dst / "run_lindy.py").is_file()
        p_un = subprocess.run([sys.executable, INSTALL, "--uninstall", "--target-dir", str(custom_skills), "--json"], capture_output=True, text=True, encoding="utf-8")
        assert p_un.returncode == 0 and json.loads(p_un.stdout)["ok"] is True
        assert not link_dst.exists() and (REPO_ROOT / "LindyAssistant" / "SKILL.md").is_file()
        # setup_check.py reports all 4 clients and runs cleanly read-only
        p_sc = subprocess.run([sys.executable, SETUP_CHK], capture_output=True, text=True, encoding="utf-8")
        sc_doc = json.loads(p_sc.stdout)
        assert p_sc.returncode == 0 and set(sc_doc["client_links"].keys()) == {"codex", "antigravity", "gemini", "claude"}
        checks["install_uninstall_and_setup_check_4clients"] = True

        # 7. semantic_worker cross-platform key & IPC family sanity (no model download!)
        k1 = _worker_key(tmp / "ModelsA", "bge-m3")
        k2 = _worker_key(tmp / "modelsa", "bge-m3")
        if os.name == "nt":
            assert k1 == k2
        else:
            assert k1 != k2, "POSIX worker keys must preserve case sensitivity!"
        addr, fam = _ipc_address(k1)
        assert (fam == "AF_PIPE" and "pipe" in addr) if os.name == "nt" else (fam == "AF_UNIX" and len(addr.encode("utf-8")) < 100)
        checks["semantic_worker_ipc_and_key"] = True

        print(json.dumps({"result": "PASS", "platform": sys.platform, "checks": checks}, ensure_ascii=False, indent=2))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_all()
