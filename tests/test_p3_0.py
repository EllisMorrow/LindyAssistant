"""P3.0 synthetic regression tests (zero private data).

Verifies:
1. Subdirectory-safe scan, read, and discover (including Chinese & spaces).
2. Duplicate logical page collision detection (`ambiguous` — never silent pick).
3. Outline mode, chunked pagination (`--offset`/`--limit-chars`), and attachment extraction.
4. First-time `no_default_graph` guidance + default graph registration & cross-process reuse.
5. Graph relocation preserving original graph_id, knowledge, and manual corrections;
   mismatch refusal; unavailable path preserves history.
6. Scope enforcement (`catalog_only` / `exclude` never leaked).
7. External tool layered status (`configured`/`path_exists`/`executable`) and `doctor`.
8. Standalone `scripts/setup_check.py` read-only check.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from lindy_assistant import __version__ as LINDY_VERSION

LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
SETUP_CHECK = REPO_ROOT / "scripts" / "setup_check.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, out


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_0_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph_a = root / "graph_alpha"
        (graph_a / "pages" / "嵌套 目录").mkdir(parents=True)
        (graph_a / "journals").mkdir(parents=True)

        core_main = graph_a / "pages" / "核心主页.md"
        nested_note = graph_a / "pages" / "嵌套 目录" / "子目录 笔记.md"
        big_note = graph_a / "pages" / "大页面.md"
        secret_note = graph_a / "pages" / "私密页面.md"
        journal_note = graph_a / "journals" / "2026_01_01.md"

        core_main.write_text(
            "- 入口\n  - 关联 [[子目录 笔记]]\n  - 不该读 [[私密页面]]\n  - 图表 ![demo](../assets/demo.png)\n",
            encoding="utf-8",
        )
        nested_note.write_text(
            "- 主题\n  - 这是嵌套子目录里的合成测试笔记\n  - 含有效内容\n",
            encoding="utf-8",
        )
        big_lines = [f"- 章节 {i}\n  - " + ("长文本内容" * 30) for i in range(25)]
        big_note.write_text("\n".join(big_lines) + "\n![chart](../assets/c.png)\n", encoding="utf-8")
        secret_note.write_text("- 机密内容不应泄露\n", encoding="utf-8")
        journal_note.write_text("- 日记条目\n", encoding="utf-8")

        rules_file = root / "rules.json"
        rules_file.write_text(
            json.dumps({
                "core_pages": ["核心主页", "子目录 笔记", "大页面"],
                "exclude_pages": ["私密页面"],
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        # 1. No default graph guidance
        rc_nodef, out_nodef = run_cli("recall", "--data-root", str(data_root), "--json")
        checks["no_default_graph_guided"] = (rc_nodef == 2 and out_nodef.get("status") == "no_default_graph")

        # 2. Register default graph & reuse without --graph
        rc_add, out_add = run_cli(
            "graph-add", "--path", str(graph_a), "--name", "合成主库",
            "--alias", "测试库", "--default", "--data-root", str(data_root), "--json",
        )
        orig_gid = str((out_add.get("graph") or {}).get("graph_id", ""))
        checks["graph_registered_default"] = (rc_add == 0 and bool(orig_gid))

        rc_scan, out_scan = run_cli(
            "scan", "--rules", str(rules_file), "--data-root", str(data_root), "--json",
        )
        checks["subdir_scan_ok"] = (
            rc_scan == 0
            and out_scan.get("graph_id") == orig_gid
            and out_scan.get("discovered_count") == 4  # excludes 私密页面
            and out_scan.get("body_loaded_count") == 3
        )

        # 3. Read nested subdirectory page (default reader=auto, no --graph)
        rc_read, out_read = run_cli(
            "read", "--page", "子目录 笔记", "--rules", str(rules_file),
            "--data-root", str(data_root), "--no-expand", "--json",
        )
        checks["subdir_read_auto_ok"] = (
            rc_read == 0
            and out_read.get("reader_used") == "markdown"
            and "嵌套子目录" in str(out_read.get("expanded", ""))
            and "嵌套 目录/子目录 笔记.md" in str(out_read.get("rel_path", ""))
        )

        # 4. Discover finds nested page and hides excluded page
        rc_disc, out_disc = run_cli(
            "discover", "--core", "核心主页", "--rules", str(rules_file),
            "--data-root", str(data_root), "--json",
        )
        cands = {c["page"]: c for c in (out_disc.get("candidates") or [])}
        checks["discover_finds_subdir_hides_exclude"] = (
            rc_disc == 0
            and "子目录 笔记" in cands
            and cands["子目录 笔记"]["exists"] is True
            and "私密页面" not in cands
        )

        # 5. Large page outline, chunked read, and attachments
        rc_out, out_out = run_cli(
            "read", "--page", "大页面", "--rules", str(rules_file),
            "--outline", "--data-root", str(data_root), "--json",
        )
        checks["outline_and_attachments_ok"] = (
            rc_out == 0
            and out_out.get("completeness") == "outline_only"
            and len(out_out.get("outline") or []) >= 20
            and len(out_out.get("attachments") or []) == 1
        )
        rc_chk, out_chk = run_cli(
            "read", "--page", "大页面", "--rules", str(rules_file),
            "--no-expand", "--offset", "0", "--limit-chars", "200",
            "--data-root", str(data_root), "--json",
        )
        chunk = out_chk.get("chunk") or {}
        checks["chunked_read_ok"] = (
            rc_chk == 0
            and len(str(out_chk.get("expanded", ""))) == 200
            and chunk.get("has_more") is True
        )

        # 6. Duplicate logical page collision detection (`ambiguous`)
        dup_path = graph_a / "pages" / "子目录 笔记.md"
        dup_path.write_text("- 同名冲突副本\n", encoding="utf-8")
        rc_amb, out_amb = run_cli(
            "read", "--page", "子目录 笔记", "--rules", str(rules_file),
            "--data-root", str(data_root), "--no-expand", "--json",
        )
        checks["ambiguous_collision_refused"] = (
            rc_amb == 2
            and out_amb.get("status") == "ambiguous"
            and len(out_amb.get("candidates") or []) == 2
        )
        dup_path.unlink()

        # 7. Scope denied on excluded page
        rc_den, out_den = run_cli(
            "read", "--page", "私密页面", "--rules", str(rules_file),
            "--data-root", str(data_root), "--json",
        )
        checks["exclude_denied"] = (rc_den == 2 and out_den.get("status") == "denied")

        # 8. Save a manual correction, then move graph & relocate -> ID and correction preserved!
        rc_cor, out_cor = run_cli(
            "correct", "--topic", "测试", "--title", "纠正条目",
            "--content", "迁移后应保留的人工纠正", "--source-page", "核心主页",
            "--data-root", str(data_root), "--json",
        )
        checks["correction_created"] = (rc_cor == 0 and bool(out_cor.get("knowledge_id")))

        graph_moved = root / "graph_moved"
        shutil.move(str(graph_a), str(graph_moved))

        # Unavailable path must NOT crash or delete history
        rc_unavail, out_unavail = run_cli("scan", "--data-root", str(data_root), "--json")
        checks["unavailable_graph_safe"] = (rc_unavail == 2 and out_unavail.get("status") == "graph_path_unavailable")

        # Unrelated graph refused during relocate
        graph_other = root / "graph_other"
        (graph_other / "pages").mkdir(parents=True)
        (graph_other / "pages" / "完全不同的页面.md").write_text("- other\n", encoding="utf-8")
        rc_mis, out_mis = run_cli(
            "graph-relocate", "--name", "测试库", "--path", str(graph_other),
            "--data-root", str(data_root), "--json",
        )
        checks["relocate_mismatch_refused"] = (rc_mis == 2 and out_mis.get("status") == "identity_mismatch")

        # Relocate to the real moved graph preserves graph_id and corrections
        rc_rel, out_rel = run_cli(
            "graph-relocate", "--name", "测试库", "--path", str(graph_moved),
            "--data-root", str(data_root), "--json",
        )
        rc_rec, out_rec = run_cli("recall", "--topic", "测试", "--data-root", str(data_root), "--json")
        checks["relocate_preserves_identity_and_correction"] = (
            rc_rel == 0
            and out_rel.get("graph_id") == orig_gid
            and rc_rec == 0
            and out_rec.get("count") == 1
        )

        # 9. External tool management (layered status) & doctor
        import os as _os
        fake_exe = root / "fake_tool.exe"
        fake_exe.write_text("", encoding="utf-8")
        try:
            _os.chmod(fake_exe, 0o755)
        except OSError:
            pass
        rc_tset, out_tset = run_cli(
            "tool-set", "--tool", "quickkv", "--path", str(fake_exe),
            "--data-root", str(data_root), "--json",
        )
        rc_tst, out_tst = run_cli("tool-status", "--data-root", str(data_root), "--json")
        qkv_info = (out_tst.get("tools") or {}).get("quickkv") or {}
        checks["tool_layered_status_ok"] = (
            rc_tset == 0
            and rc_tst == 0
            and qkv_info.get("configured") is True
            and qkv_info.get("path_exists") is True
            and qkv_info.get("executable") is True
            and qkv_info.get("functional") is None
        )
        rc_doc, out_doc = run_cli("doctor", "--data-root", str(data_root), "--json")
        checks["doctor_ok"] = (
            rc_doc == 0
            and out_doc.get("ok") is True
            and out_doc.get("version") == LINDY_VERSION
            and bool(re.match(r"^\d+\.\d+\.\d+$", str(out_doc.get("version", ""))))
        )

        # 10. Standalone setup_check.py runs cleanly
        proc_sc = subprocess.run(
            [sys.executable, str(SETUP_CHECK)],
            capture_output=True, text=True, encoding="utf-8",
        )
        sc_data = json.loads(proc_sc.stdout) if proc_sc.stdout.strip() else {}
        checks["setup_check_ok"] = (proc_sc.returncode == 0 and sc_data.get("ok") is True)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
