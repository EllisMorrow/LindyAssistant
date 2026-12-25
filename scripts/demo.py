"""One-command zero-config demo for Lindy Assistant (Python stdlib only).

Runs the complete end-to-end workflow through the real CLI using the fictional
examples/demo_garden/ graph inside an isolated unique temporary directory.
Never touches formal, --trial, custom user databases, or private notes.

Usage (from ANY working directory):
    python scripts/demo.py
    python scripts/demo.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
DEMO_DIR = REPO_ROOT / "examples" / "demo_garden"
DEMO_GRAPH = DEMO_DIR / "graph"
DEMO_RULES = DEMO_DIR / "rules.json"
EXCLUDED_TOKEN = "DEMO_EXCLUDED_PLACEHOLDER_TOKEN"


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _run_cli(args: list[str], cwd: Path) -> tuple[int, dict[str, object], str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd),
        env=env,
    )
    parsed: dict[str, object] = {}
    if proc.stdout.strip():
        try:
            loaded = json.loads(proc.stdout)
            if isinstance(loaded, dict):
                parsed = loaded
        except json.JSONDecodeError:
            parsed = {}
    return proc.returncode, parsed, proc.stdout, proc.stderr


def _step_record(
    step_id: str,
    label: str,
    ok: bool,
    detail: str,
    *,
    error: str | None = None,
    hint: str | None = None,
) -> dict[str, object]:
    item: dict[str, object] = {
        "id": step_id,
        "label": label,
        "ok": ok,
        "detail": detail,
    }
    if error:
        item["error"] = error
    if hint:
        item["hint"] = hint
    return item


def _print_report(report: dict[str, object], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print("林迪助手 · 一条命令合成体验（完全虚构园艺示例）")
    print("=" * 48)
    for idx, step in enumerate(report.get("steps") or [], 1):  # type: ignore[union-attr]
        mark = "[成功]" if step.get("ok") else "[失败]"
        print(f"{idx}. {mark} {step.get('label')} — {step.get('detail')}")
        if not step.get("ok"):
            if step.get("error"):
                print(f"   错误信息：{step['error']}")
            if step.get("hint"):
                print(f"   建议处理：{step['hint']}")

    print("-" * 48)
    if report.get("ok"):
        print(
            f"体验完成！共 {report.get('passed_steps')}/{report.get('total_steps')} 步通过。"
        )
        print(
            f"精简召回返回 {report.get('recalled_candidates')} 条候选知识"
            f"（载荷 {report.get('compact_chars')} 字符），排除页未读取、未泄露。"
        )
        print(f"本次临时目录已清理：{report.get('temp_dir_cleaned')}")
        print("说明：未触碰任何正式库、试用库或私人笔记；下一步可参阅 docs/USER-GUIDE.md。")
    else:
        print(f"体验未完成：{report.get('error', '未知错误')}")
        if report.get("next_step"):
            print(f"下一步：{report['next_step']}")
        print(f"本次临时目录已清理：{report.get('temp_dir_cleaned')}")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(
        description="Run Lindy Assistant end-to-end synthetic demo in an isolated temporary directory."
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON for AI Agents.")
    args = parser.parse_args(argv)

    steps: list[dict[str, object]] = []
    temp_dir: Path | None = None
    cleaned = False
    recalled_count = 0
    compact_chars = 0
    err_summary = ""
    next_step = ""

    def _fail(step_id: str, label: str, detail: str, error: str, hint: str) -> None:
        nonlocal err_summary, next_step
        steps.append(_step_record(step_id, label, False, detail, error=error, hint=hint))
        err_summary = error
        next_step = hint

    # Pre-flight checks before creating temp directory
    if sys.version_info < (3, 10):
        report = {
            "ok": False,
            "error": f"python_version_unsupported:{sys.version_info.major}.{sys.version_info.minor}",
            "next_step": "请使用 Python 3.10 或更高版本重新运行 python scripts/demo.py。",
            "temp_dir_cleaned": True,
            "steps": [],
        }
        _print_report(report, args.json)
        return 1

    missing = [str(p) for p in (LAUNCHER, DEMO_GRAPH, DEMO_RULES) if not p.exists()]
    if missing:
        report = {
            "ok": False,
            "error": f"demo_files_missing:{', '.join(missing)}",
            "next_step": "请确认在完整的林迪助手项目目录内运行（不可仅复制单个 SKILL.md）。",
            "temp_dir_cleaned": True,
            "steps": [],
        }
        _print_report(report, args.json)
        return 1

    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="lindy_demo_"))
        data_root = temp_dir / "数据目录 示例"

        # 1. Environment check (no external tools required)
        rc, out, raw_out, raw_err = _run_cli(["doctor", "--data-root", str(data_root), "--json"], temp_dir)
        if rc != 0 or not out.get("ok"):
            _fail(
                "doctor",
                "环境检查",
                "doctor 未通过",
                str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"),
                "请确认 Python 3.10+、sqlite3 可用且项目文件完整；必要时运行 python scripts/setup_check.py。",
            )
            raise RuntimeError(err_summary)
        version = str(out.get("version", "unknown"))
        schema = out.get("schema_version")
        steps.append(_step_record("doctor", "环境检查", True, f"v{version} / schema v{schema}，零外部工具依赖正常"))

        # 2. Register demo graph
        rc, out, raw_out, raw_err = _run_cli(
            ["graph-add", "--path", str(DEMO_GRAPH), "--name", "园艺示例", "--default", "--data-root", str(data_root), "--json"],
            temp_dir,
        )
        if rc != 0 or not out.get("ok"):
            _fail(
                "graph_add",
                "注册示例图谱",
                "未能注册示例笔记库",
                str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"),
                "请检查 examples/demo_garden/graph 是否完整可读。",
            )
            raise RuntimeError(err_summary)
        steps.append(_step_record("graph_add", "注册示例图谱", True, "已注册虚构园艺示例并设为临时库默认"))

        # 3. Apply demo permission rules
        rc, out, raw_out, raw_err = _run_cli(
            ["rules-set", "--rules", str(DEMO_RULES), "--data-root", str(data_root), "--json"],
            temp_dir,
        )
        if rc != 0 or not out.get("ok"):
            _fail(
                "rules_set",
                "配置示例权限规则",
                "未能保存示例规则",
                str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"),
                "请检查 examples/demo_garden/rules.json 格式是否正确。",
            )
            raise RuntimeError(err_summary)
        steps.append(_step_record("rules_set", "配置示例权限规则", True, "2 篇授权页 + 1 篇排除页（私密家庭备忘）"))

        # 4. Scan graph
        rc, out, raw_out, raw_err = _run_cli(["scan", "--data-root", str(data_root), "--json"], temp_dir)
        if rc != 0 or not out.get("ok"):
            _fail(
                "scan",
                "扫描示例笔记",
                "扫描失败",
                str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"),
                "请检查临时目录可写权限及示例图谱路径。",
            )
            raise RuntimeError(err_summary)
        body_loaded = int(out.get("body_loaded_count", 0) or 0)
        discovered = int(out.get("discovered_count", 0) or 0)
        steps.append(_step_record("scan", "扫描示例笔记", True, f"共发现 {discovered} 篇页面，读取 {body_loaded} 篇授权正文（排除页跳过正文）"))

        # 5. Read authorized page
        rc, out, raw_out, raw_err = _run_cli(
            ["read", "--page", "盆栽浇水指南", "--no-expand", "--data-root", str(data_root), "--json"],
            temp_dir,
        )
        fp = str(out.get("primary_fingerprint") or "")
        if rc != 0 or not out.get("ok") or not fp:
            _fail(
                "read_allowed",
                "读取授权页面",
                "未能读取《盆栽浇水指南》或缺少主文指纹",
                str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"),
                "请确认示例页面编码为 UTF-8 且未被修改。",
            )
            raise RuntimeError(err_summary)
        steps.append(_step_record("read_allowed", "读取授权页面", True, "已读取《盆栽浇水指南》并获取主文指纹"))

        # 6. Verify excluded page read is blocked
        rc, out, raw_out, raw_err = _run_cli(
            ["read", "--page", "私密家庭备忘", "--no-expand", "--data-root", str(data_root), "--json"],
            temp_dir,
        )
        blocked_ok = (rc != 0) and (EXCLUDED_TOKEN not in raw_out) and (EXCLUDED_TOKEN not in raw_err)
        if not blocked_ok:
            _fail(
                "read_excluded_blocked",
                "排除页读取拦截",
                "排除页未按预期被拦截或出现内容泄露",
                f"rc={rc}, status={out.get('status')}",
                "权限拦截异常，请立即排查 scope.py 与 rules-set 行为。",
            )
            raise RuntimeError(err_summary)
        steps.append(_step_record("read_excluded_blocked", "排除页读取拦截", True, "《私密家庭备忘》已被拒绝读取，正文零泄露"))

        # 7. Ingest candidate knowledge
        rc, out, raw_out, raw_err = _run_cli(
            [
                "ingest",
                "--topic", "园艺-独立判断",
                "--title", "黄叶先查排水",
                "--content", "出现黄叶不代表缺肥，须先排查盆底排水与根系透气。",
                "--conditions", "室内盆栽养护",
                "--exceptions", "喜湿蕨类与水培植物需单独维持湿度",
                "--kind", "candidate",
                "--source-page", "盆栽浇水指南",
                "--source-block-id", "11111111-1111-4111-8111-111111111111",
                "--source-fp", fp,
                "--primary-only",
                "--independent-primary-evidence",
                "--unverified-notes", "layer:judgment",
                "--agent", "demo_script",
                "--data-root", str(data_root),
                "--json",
            ],
            temp_dir,
        )
        if rc != 0 or not out.get("ok"):
            _fail(
                "ingest",
                "写入候选知识",
                "候选知识写入失败",
                str(out.get("result") or out.get("error") or raw_err.strip() or f"rc={rc}"),
                "请检查来源指纹与块 UUID 是否与当前示例文件一致。",
            )
            raise RuntimeError(err_summary)
        kid = str(out.get("result") or "")
        steps.append(_step_record("ingest", "写入候选知识", True, f"已保存 1 条独立判断候选（ID 前缀：{kid[:8]}）"))

        # 8. Recall in an independent CLI process
        rc, out, raw_out, raw_err = _run_cli(
            ["recall", "--candidates-only", "--compact", "--data-root", str(data_root), "--json"],
            temp_dir,
        )
        cands = out.get("candidates") or []
        budget = out.get("budget") or {}
        compact_chars = int(budget.get("returned_chars", 0) or 0) if isinstance(budget, dict) else 0
        recalled_count = len(cands) if isinstance(cands, list) else 0
        if rc != 0 or not out.get("ok") or recalled_count != 1 or EXCLUDED_TOKEN in raw_out:
            _fail(
                "recall",
                "独立进程知识召回",
                "召回结果不符合预期",
                str(out.get("error") or f"count={recalled_count}, rc={rc}"),
                "请排查 recall --candidates-only --compact 输出与候选隔离逻辑。",
            )
            raise RuntimeError(err_summary)
        steps.append(_step_record("recall", "独立进程知识召回", True, f"精简召回 {recalled_count} 条候选（载荷 {compact_chars} 字符）"))

        # 9. Save and restore cross-Agent task checkpoint
        rc, out, raw_out, raw_err = _run_cli(
            [
                "task-save",
                "--task-id", "demo-garden-onboarding",
                "--goal", "体验园艺示例的跨 Agent 接力",
                "--topic", "园艺-独立判断",
                "--completed", "盆栽浇水指南",
                "--pending", "季节养护备忘",
                "--knowledge-ids", kid,
                "--next-step", "继续整理夏季与冬季养护例外",
                "--agent", "demo_script",
                "--data-root", str(data_root),
                "--json",
            ],
            temp_dir,
        )
        if rc != 0 or not out.get("ok"):
            _fail(
                "task_save",
                "检查点保存与恢复",
                "保存任务检查点失败",
                str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"),
                "请检查临时目录写入权限。",
            )
            raise RuntimeError(err_summary)

        rc_show, out_show, raw_out_s, raw_err_s = _run_cli(
            ["task-show", "--task-id", "demo-garden-onboarding", "--data-root", str(data_root), "--json"],
            temp_dir,
        )
        cp = out_show.get("checkpoint") or {}
        if rc_show != 0 or not out_show.get("ok") or (isinstance(cp, dict) and cp.get("task_id") != "demo-garden-onboarding"):
            _fail(
                "task_restore",
                "检查点保存与恢复",
                "恢复任务检查点失败",
                str(out_show.get("error") or raw_err_s.strip() or raw_out_s.strip() or f"rc={rc_show}"),
                "请检查 task-show 输出。",
            )
            raise RuntimeError(err_summary)
        steps.append(_step_record("task_checkpoint", "检查点保存与恢复", True, "已完成任务保存并在新进程恢复（rev 1）"))

        ok_all = True
    except RuntimeError:
        ok_all = False
    except Exception as exc:
        ok_all = False
        err_summary = f"{type(exc).__name__}: {exc}"
        next_step = "请确认 Python 环境与临时目录可写，并重试 python scripts/demo.py。"
    finally:
        if temp_dir is not None and temp_dir.exists():
            try:
                shutil.rmtree(temp_dir)
                cleaned = True
            except OSError:
                cleaned = False
        else:
            cleaned = True

    report = {
        "ok": ok_all,
        "demo_graph": str(DEMO_GRAPH),
        "total_steps": len(steps),
        "passed_steps": sum(1 for s in steps if s.get("ok")),
        "recalled_candidates": recalled_count,
        "compact_chars": compact_chars,
        "temp_dir_cleaned": cleaned,
        "steps": steps,
    }
    if not ok_all:
        report["error"] = err_summary
        report["next_step"] = next_step

    _print_report(report, args.json)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
