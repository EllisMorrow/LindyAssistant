"""Isolated synthetic tests for v0.13.0 multi-vault isolation & switching (zero formal data)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.backup import export_backup, restore_backup  # noqa: E402
from lindy_assistant.paths import (  # noqa: E402
    load_vault_registry,
    read_instance_id,
    resolve_paths,
    save_vault_alias,
    validate_instance_isolation,
)


def _run_cli(args: list[str], *, env_extra: dict[str, str] | None = None, base_env: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
    env = dict(os.environ if base_env is None else base_env)
    env.pop("LINDY_DATA_ROOT", None)
    env.pop("LINDY_EXPECT_INSTANCE", None)
    env.pop("LINDY_SESSION_RO", None)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    out = proc.stdout.strip()
    data: dict[str, object] = {}
    if out:
        data = json.loads(out)
    return proc.returncode, data


def _make_graph(root: Path, name: str, content: str) -> Path:
    g = root / name
    (g / "pages").mkdir(parents=True, exist_ok=True)
    (g / "journals").mkdir(parents=True, exist_ok=True)
    (g / "pages" / "SharedTopic.md").write_text(content, encoding="utf-8")
    return g


class TestMultiVaultIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lindy_v0130_mv_")
        self.root = Path(self._tmp.name)
        self.mock_home = self.root / "home"
        self.mock_appdata = self.root / "appdata"
        self.mock_localappdata = self.root / "localappdata"
        self.mock_home.mkdir(parents=True, exist_ok=True)
        self.mock_appdata.mkdir(parents=True, exist_ok=True)
        self.mock_localappdata.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "HOME": str(self.mock_home),
            "APPDATA": str(self.mock_appdata),
            "LOCALAPPDATA": str(self.mock_localappdata),
            "XDG_CONFIG_HOME": str(self.mock_appdata / "xdg_cfg"),
            "XDG_DATA_HOME": str(self.mock_appdata / "xdg_data"),
            "XDG_CACHE_HOME": str(self.mock_localappdata / "xdg_cache"),
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_three_instances_concurrent_same_names_no_crosstalk(self) -> None:
        v_def = self.root / "vault_default"
        v_a = self.root / "vault_a"
        v_b = self.root / "vault_b"

        rc, init_d = _run_cli(["vault-init", "--path", str(v_def), "--alias", "default_m"], base_env=self.env)
        self.assertEqual(rc, 0, init_d)
        rc, init_a = _run_cli(["vault-init", "--path", str(v_a), "--alias", "alpha"], base_env=self.env)
        self.assertEqual(rc, 0, init_a)
        rc, init_b = _run_cli(["vault-init", "--path", str(v_b), "--alias", "beta"], base_env=self.env)
        self.assertEqual(rc, 0, init_b)

        ids = {init_d["instance_id"], init_a["instance_id"], init_b["instance_id"]}
        self.assertEqual(len(ids), 3)

        g_a = _make_graph(self.root, "graph_a", "- Alpha marker unique token AAA111\n")
        g_b = _make_graph(self.root, "graph_b", "- Beta marker unique token BBB222\n")

        def _setup_and_ingest(alias: str, gdir: Path, marker: str) -> tuple[str, str]:
            r1, o1 = _run_cli(
                ["--vault", alias, "graph-add", "--name", "Main", "--path", str(gdir), "--default", "--json"],
                base_env=self.env,
            )
            self.assertEqual(r1, 0, o1)
            rules_f = self.root / f"rules_{alias}.json"
            rules_f.write_text(json.dumps({"core_pages": ["SharedTopic"]}), encoding="utf-8")
            r2, o2 = _run_cli(
                ["--vault", alias, "rules-set", "--rules", str(rules_f), "--json"],
                base_env=self.env,
            )
            self.assertEqual(r2, 0, o2)
            r3, o3 = _run_cli(["--vault", alias, "scan", "--json"], base_env=self.env)
            self.assertEqual(r3, 0, o3)
            r_rd, o_rd = _run_cli(["--vault", alias, "read", "--page", "SharedTopic"], base_env=self.env)
            self.assertEqual(r_rd, 0, o_rd)
            r4, o4 = _run_cli(
                [
                    "--vault", alias, "ingest",
                    "--source-page", "SharedTopic",
                    "--source-fp", str(o_rd["fingerprint"]),
                    "--topic", "IsolationTest",
                    "--title", f"Note {marker}",
                    "--content", f"Isolated body contains {marker}",
                    "--kind", "experience",
                    "--json",
                ],
                base_env=self.env,
            )
            self.assertEqual(r4, 0, o4)
            r5, o5 = _run_cli(["--vault", alias, "recall", "--query", marker, "--json"], base_env=self.env)
            self.assertEqual(r5, 0, o5)
            return alias, json.dumps(o5, ensure_ascii=False)

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(lambda t: _setup_and_ingest(*t), [("alpha", g_a, "AAA111"), ("beta", g_b, "BBB222")]))
        by_alias = dict(res)
        self.assertIn("AAA111", by_alias["alpha"])
        self.assertNotIn("BBB222", by_alias["alpha"])
        self.assertIn("BBB222", by_alias["beta"])
        self.assertNotIn("AAA111", by_alias["beta"])

        # vault-list reflects all 3 aliases without modifying bootstrap.json
        rc, vl = _run_cli(["vault-list", "--json"], base_env=self.env)
        self.assertEqual(rc, 0, vl)
        self.assertEqual({v["alias"] for v in vl["vaults"]}, {"default_m", "alpha", "beta"})

        # vault-remove removes alias only, preserving underlying data
        rc, vr = _run_cli(["vault-remove", "--alias", "beta", "--json"], base_env=self.env)
        self.assertEqual(rc, 0, vr)
        self.assertTrue((v_b / "state.db").is_file())
        # Unknown alias fails closed (never falls back to default!)
        rc, bad = _run_cli(["--vault", "beta", "vault-show", "--json"], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(bad.get("error"), "vault_alias_not_found")

    def test_guards_no_create_mismatch_graph_dir_and_conflicts(self) -> None:
        v1 = self.root / "v1"
        rc, i1 = _run_cli(["vault-init", "--path", str(v1), "--alias", "v1"], base_env=self.env)
        self.assertEqual(rc, 0, i1)
        inst1 = str(i1["instance_id"])

        # vault-init refuses re-initializing an existing vault
        rc, dup = _run_cli(["vault-init", "--path", str(v1)], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(dup.get("status"), "vault_already_initialized")

        # vault-init rejects invalid alias without leaving orphaned store directory
        v_bad_alias = self.root / "v_bad_alias"
        rc, ba = _run_cli(["vault-init", "--path", str(v_bad_alias), "--alias", "bad/alias"], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(ba.get("status"), "invalid_vault_alias")
        self.assertFalse(v_bad_alias.exists())

        # vault-init rejects non-empty directory (e.g., partial/legacy store or arbitrary folder)
        non_empty = self.root / "non_empty_dir"
        non_empty.mkdir(parents=True, exist_ok=True)
        (non_empty / "config.json").write_text("{}", encoding="utf-8")
        rc, ne = _run_cli(["vault-init", "--path", str(non_empty)], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(ne.get("status"), "vault_dir_not_empty")

        # --no-create prevents creating a typo directory
        typo = self.root / "typo_vault"
        rc, nc = _run_cli(["--no-create", "status", "--data-root", str(typo), "--json"], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(nc.get("status"), "vault_not_found_no_create")
        self.assertFalse(typo.exists())

        # Raw note graph directory is rejected
        raw_graph = _make_graph(self.root, "raw_notes", "- hello\n")
        rc, rg = _run_cli(["vault-init", "--path", str(raw_graph)], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(rg.get("status"), "looks_like_graph_dir_not_data_root")
        rc, rga = _run_cli(["vault-add", "--alias", "raw", "--path", str(raw_graph)], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(rga.get("status"), "looks_like_graph_dir_not_data_root")

        # --vault conflicts with --data-root
        rc, cf = _run_cli(["--vault", "v1", "vault-show", "--data-root", str(v1)], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(cf.get("error"), "cannot_combine_vault_and_data_root")

        # --expect-instance & LINDY_EXPECT_INSTANCE guard
        rc, ok_ex = _run_cli(["--vault", "v1", "--expect-instance", inst1, "vault-show", "--json"], base_env=self.env)
        self.assertEqual(rc, 0, ok_ex)
        rc, bad_ex = _run_cli(["--vault", "v1", "--expect-instance", "wrongid123", "vault-show", "--json"], base_env=self.env)
        self.assertEqual(rc, 2)
        self.assertEqual(bad_ex.get("status"), "instance_id_mismatch")
        rc, bad_env = _run_cli(["--vault", "v1", "vault-show", "--json"], base_env=self.env, env_extra={"LINDY_EXPECT_INSTANCE": "badenv"})
        self.assertEqual(rc, 2)
        self.assertEqual(bad_env.get("status"), "instance_id_mismatch")

        # LINDY_DATA_ROOT process-level binding + explicit --data-root override
        rc, ev = _run_cli(["vault-show", "--json"], base_env=self.env, env_extra={"LINDY_DATA_ROOT": str(v1)})
        self.assertEqual(rc, 0, ev)
        self.assertEqual(ev.get("instance_id"), inst1)
        self.assertEqual(ev.get("source"), "env_LINDY_DATA_ROOT")

        # --session-readonly blocks mutating commands across vault/llm/core while allowing reads
        rc, ro_ok = _run_cli(["--vault", "v1", "--session-readonly", "vault-show", "--json"], base_env=self.env)
        self.assertEqual(rc, 0, ro_ok)
        self.assertTrue(ro_ok.get("session_readonly"))
        for blocked_cmd in (
            ["--vault", "v1", "--session-readonly", "llm-configure", "--base-url", "http://127.0.0.1:1234", "--model", "m"],
            ["--vault", "v1", "llm-enable"],
            ["vault-init", "--path", str(self.root / "blocked_dir")],
            ["--vault", "v1", "backup-export", "--out", str(self.root / "blocked.zip")],
            ["--vault", "v1", "structured-config"],
            ["--vault", "v1", "structured-refresh"],
            ["--vault", "v1", "structured-cache", "clear"],
        ):
            rc, blk = _run_cli(blocked_cmd, base_env=self.env, env_extra={"LINDY_SESSION_RO": "1"})
            self.assertEqual(rc, 2, blk)
            self.assertEqual(blk.get("status"), "session_readonly")

    def test_cache_root_collision_and_symlink_and_backup_restore_guard(self) -> None:
        v1 = self.root / "vc1"
        v2 = self.root / "vc2"
        shared_cache = self.root / "shared_cache"
        shared_cache.mkdir(parents=True, exist_ok=True)
        rc, _ = _run_cli(["vault-init", "--path", str(v1), "--alias", "vc1"], base_env=self.env)
        self.assertEqual(rc, 0)
        (v1 / "config.json").write_text(json.dumps({"cache_root": str(shared_cache)}), encoding="utf-8")

        v2.mkdir(parents=True, exist_ok=True)
        (v2 / "config.json").write_text(json.dumps({"cache_root": str(shared_cache)}), encoding="utf-8")
        if sys.platform == "darwin":
            boot_p = self.mock_home / "Library" / "Application Support" / "LindyAssistant" / "bootstrap.json"
        elif os.name == "nt":
            boot_p = self.mock_appdata / "LindyAssistant" / "bootstrap.json"
        else:
            boot_p = self.mock_appdata / "xdg_cfg" / "LindyAssistant" / "bootstrap.json"
        boot_p.parent.mkdir(parents=True, exist_ok=True)
        p2 = resolve_paths(v2, bootstrap_path=boot_p)
        ok, err = validate_instance_isolation(p2, data_root_explicit=True, bootstrap_path=boot_p)
        self.assertFalse(ok)
        self.assertEqual(err, "cache_root_shared_with_other_vault")

        # Also test symlink/junction alias to shared_cache when supported
        link_cache = self.root / "link_cache"
        try:
            os.symlink(shared_cache, link_cache, target_is_directory=True)
        except OSError:
            link_cache = None  # type: ignore[assignment]
        if link_cache is not None and link_cache.exists():
            (v2 / "config.json").write_text(json.dumps({"cache_root": str(link_cache)}), encoding="utf-8")
            p2_link = resolve_paths(v2, bootstrap_path=boot_p)
            ok_l, err_l = validate_instance_isolation(p2_link, data_root_explicit=True, bootstrap_path=boot_p)
            self.assertFalse(ok_l)
            self.assertEqual(err_l, "cache_root_shared_with_other_vault")

        # Legacy vault without instance.json still works normally when --expect-instance is omitted
        legacy = self.root / "legacy_v"
        legacy.mkdir(parents=True, exist_ok=True)
        rc, lv = _run_cli(["vault-show", "--data-root", str(legacy), "--json"], base_env=self.env)
        self.assertEqual(rc, 0, lv)
        self.assertIsNone(lv.get("instance_id"))

        # backup-restore refuses non-empty target even with --force
        zip_out = self.root / "vc1.zip"
        exp = export_backup(resolve_paths(v1, bootstrap_path=boot_p), zip_out)
        self.assertTrue(exp["ok"])
        ok_r, info_r = restore_backup(zip_out, v2, force=True)
        self.assertFalse(ok_r)
        self.assertEqual(info_r.get("status"), "target_not_empty")


if __name__ == "__main__":
    unittest.main()
