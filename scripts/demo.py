"""One-command zero-config demo for Lindy Assistant (Python stdlib only, EN / zh-CN).

Runs the complete end-to-end workflow through the real CLI using fictional gardening
examples inside an isolated unique temporary directory.
Never touches formal, --trial, custom user databases, or private notes.

Usage (from ANY working directory):
    python scripts/demo.py
    python scripts/demo.py --lang en
    python scripts/demo.py --lang zh-CN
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
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.i18n import detect_lang  # noqa: E402

LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
EXCLUDED_TOKEN = "DEMO_EXCLUDED_PLACEHOLDER_TOKEN"

_DEMO_PROFILES: dict[str, dict[str, object]] = {
    "en": {
        "dir": REPO_ROOT / "examples" / "demo_garden_en",
        "graph_name": "Garden Demo",
        "allowed_page": "Potting Watering Guide",
        "excluded_page": "Private Family Memo",
        "pending_page": "Seasonal Care Notes",
        "topic": "Gardening-Judgments",
        "title": "Check drainage before fertilizing",
        "content": "Yellowing leaves do not imply nutrient deficiency; inspect pot drainage and root aeration first.",
        "conditions": "Indoor potted plants",
        "exceptions": "Moisture-loving ferns and hydroponic plants require separate humidity tracking",
        "task_id": "demo-garden-onboarding",
        "goal": "Try cross-agent handoff with the fictional garden demo",
        "next_step": "Review summer and winter care exceptions",
        "temp_data_name": "demo data sample",
        "banner": "Lindy Assistant · One-Command Synthetic Demo (fictional gardening example)",
        "ok_lbl": "[OK]",
        "fail_lbl": "[FAIL]",
        "done_fmt": "Demo complete: {passed}/{total} steps passed.",
        "recall_fmt": "Compact recall returned {n} candidate(s) ({chars} chars); excluded page blocked & zero leak.",
        "clean_fmt": "Temporary directory cleaned: {cleaned}",
        "note": "No formal DB, trial DB, or personal notes were touched. Next: docs/USER-GUIDE.md.",
        "fail_fmt": "Demo incomplete: {err}",
        "err_lbl": "Error: ",
        "hint_lbl": "Hint: ",
        "next_lbl": "Next: ",
        "steps": {
            "doctor": ("Environment check", "v{v} / schema v{s}, zero external dependencies required"),
            "graph_add": ("Register demo graph", "Registered fictional garden graph as temporary default"),
            "rules_set": ("Apply scope rules", "2 allowed pages + 1 excluded page (Private Family Memo)"),
            "scan": ("Scan demo notes", "Discovered {d} pages, read {b} authorized bodies (excluded skipped)"),
            "read_allowed": ("Read allowed page", "Read 'Potting Watering Guide' and obtained primary fingerprint"),
            "read_excluded_blocked": ("Block excluded page", "'Private Family Memo' denied; zero content leaked"),
            "ingest": ("Save candidate", "Saved 1 judgment candidate (ID prefix: {id})"),
            "recall": ("Fresh-process recall", "Compact recall returned {n} candidate ({chars} chars)"),
            "task_checkpoint": ("Checkpoint handoff", "Saved task checkpoint and restored in a new process (rev 1)"),
        },
    },
    "zh-CN": {
        "dir": REPO_ROOT / "examples" / "demo_garden",
        "graph_name": "园艺示例",
        "allowed_page": "盆栽浇水指南",
        "excluded_page": "私密家庭备忘",
        "pending_page": "季节养护备忘",
        "topic": "园艺-独立判断",
        "title": "黄叶先查排水",
        "content": "出现黄叶不代表缺肥，须先排查盆底排水与根系透气。",
        "conditions": "室内盆栽养护",
        "exceptions": "喜湿蕨类与水培植物需单独维持湿度",
        "task_id": "demo-garden-onboarding",
        "goal": "体验园艺示例的跨 Agent 接力",
        "next_step": "继续整理夏季与冬季养护例外",
        "temp_data_name": "数据目录 示例",
        "banner": "林迪助手 · 一条命令合成体验（完全虚构园艺示例）",
        "ok_lbl": "[成功]",
        "fail_lbl": "[失败]",
        "done_fmt": "体验完成！共 {passed}/{total} 步通过。",
        "recall_fmt": "精简召回返回 {n} 条候选知识（载荷 {chars} 字符），排除页未读取、未泄露。",
        "clean_fmt": "本次临时目录已清理：{cleaned}",
        "note": "说明：未触碰任何正式库、试用库或私人笔记；下一步可参阅 docs/USER-GUIDE.zh-CN.md。",
        "fail_fmt": "体验未完成：{err}",
        "err_lbl": "错误信息：",
        "hint_lbl": "建议处理：",
        "next_lbl": "下一步：",
        "steps": {
            "doctor": ("环境检查", "v{v} / schema v{s}，零外部工具依赖正常"),
            "graph_add": ("注册示例图谱", "已注册虚构园艺示例并设为临时库默认"),
            "rules_set": ("配置示例权限规则", "2 篇授权页 + 1 篇排除页（私密家庭备忘）"),
            "scan": ("扫描示例笔记", "共发现 {d} 篇页面，读取 {b} 篇授权正文（排除页跳过正文）"),
            "read_allowed": ("读取授权页面", "已读取《盆栽浇水指南》并获取主文指纹"),
            "read_excluded_blocked": ("排除页读取拦截", "《私密家庭备忘》已被拒绝读取，正文零泄露"),
            "ingest": ("写入候选知识", "已保存 1 条独立判断候选（ID 前缀：{id}）"),
            "recall": ("独立进程知识召回", "精简召回 {n} 条候选（载荷 {chars} 字符）"),
            "task_checkpoint": ("检查点保存与恢复", "已完成任务保存并在新进程恢复（rev 1）"),
        },
    },
}


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _run_cli(args: list[str], cwd: Path, lang: str) -> tuple[int, dict[str, object], str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["LINDY_LANG"] = lang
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
    item: dict[str, object] = {"id": step_id, "label": label, "ok": ok, "detail": detail}
    if error:
        item["error"] = error
    if hint:
        item["hint"] = hint
    return item


def _print_report(report: dict[str, object], as_json: bool, prof: dict[str, object]) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print(str(prof["banner"]))
    print("=" * 48)
    for idx, step in enumerate(report.get("steps") or [], 1):  # type: ignore[union-attr]
        mark = str(prof["ok_lbl"]) if step.get("ok") else str(prof["fail_lbl"])
        print(f"{idx}. {mark} {step.get('label')} — {step.get('detail')}")
        if not step.get("ok"):
            if step.get("error"):
                print(f"   {prof['err_lbl']}{step['error']}")
            if step.get("hint"):
                print(f"   {prof['hint_lbl']}{step['hint']}")

    print("-" * 48)
    if report.get("ok"):
        print(str(prof["done_fmt"]).format(passed=report.get("passed_steps"), total=report.get("total_steps")))
        print(str(prof["recall_fmt"]).format(n=report.get("recalled_candidates"), chars=report.get("compact_chars")))
        print(str(prof["clean_fmt"]).format(cleaned=report.get("temp_dir_cleaned")))
        print(str(prof["note"]))
    else:
        print(str(prof["fail_fmt"]).format(err=report.get("error", "unknown_error")))
        if report.get("next_step"):
            print(f"{prof['next_lbl']}{report['next_step']}")
        print(str(prof["clean_fmt"]).format(cleaned=report.get("temp_dir_cleaned")))


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(
        description="Run Lindy Assistant end-to-end synthetic demo in an isolated temporary directory."
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON for AI agents.")
    parser.add_argument("--lang", default=None, help="Output language: en (default) or zh-CN.")
    args = parser.parse_args(argv)

    lang = detect_lang(args.lang)
    prof = _DEMO_PROFILES.get(lang, _DEMO_PROFILES["en"])
    step_msgs: dict[str, tuple[str, str]] = prof["steps"]  # type: ignore[assignment]
    demo_dir = Path(str(prof["dir"]))
    demo_graph = demo_dir / "graph"
    demo_rules = demo_dir / "rules.json"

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

    if sys.version_info < (3, 10):
        report = {
            "ok": False,
            "lang": lang,
            "error": f"python_version_unsupported:{sys.version_info.major}.{sys.version_info.minor}",
            "next_step": "Install Python 3.10+ and re-run python scripts/demo.py.",
            "temp_dir_cleaned": True,
            "steps": [],
        }
        _print_report(report, args.json, prof)
        return 1

    missing = [str(p) for p in (LAUNCHER, demo_graph, demo_rules) if not p.exists()]
    if missing:
        report = {
            "ok": False,
            "lang": lang,
            "error": f"demo_files_missing:{', '.join(missing)}",
            "next_step": "Run from a complete Lindy Assistant repository (do not copy SKILL.md alone).",
            "temp_dir_cleaned": True,
            "steps": [],
        }
        _print_report(report, args.json, prof)
        return 1

    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="lindy_demo_"))
        data_root = temp_dir / str(prof["temp_data_name"])

        rc, out, raw_out, raw_err = _run_cli(["doctor", "--data-root", str(data_root), "--json"], temp_dir, lang)
        lbl, det = step_msgs["doctor"]
        if rc != 0 or not out.get("ok"):
            _fail("doctor", lbl, "doctor failed", str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"), "Run python scripts/setup_check.py.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("doctor", lbl, True, det.format(v=out.get("version", "unknown"), s=out.get("schema_version"))))

        rc, out, raw_out, raw_err = _run_cli(["graph-add", "--path", str(demo_graph), "--name", str(prof["graph_name"]), "--default", "--data-root", str(data_root), "--json"], temp_dir, lang)
        lbl, det = step_msgs["graph_add"]
        if rc != 0 or not out.get("ok"):
            _fail("graph_add", lbl, "graph-add failed", str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"), "Check example graph directory.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("graph_add", lbl, True, det))

        rc, out, raw_out, raw_err = _run_cli(["rules-set", "--rules", str(demo_rules), "--data-root", str(data_root), "--json"], temp_dir, lang)
        lbl, det = step_msgs["rules_set"]
        if rc != 0 or not out.get("ok"):
            _fail("rules_set", lbl, "rules-set failed", str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"), "Check example rules.json.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("rules_set", lbl, True, det))

        rc, out, raw_out, raw_err = _run_cli(["scan", "--data-root", str(data_root), "--json"], temp_dir, lang)
        lbl, det = step_msgs["scan"]
        if rc != 0 or not out.get("ok"):
            _fail("scan", lbl, "scan failed", str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"), "Check temp directory permissions.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("scan", lbl, True, det.format(d=int(out.get("discovered_count", 0) or 0), b=int(out.get("body_loaded_count", 0) or 0))))

        rc, out, raw_out, raw_err = _run_cli(["read", "--page", str(prof["allowed_page"]), "--no-expand", "--data-root", str(data_root), "--json"], temp_dir, lang)
        fp = str(out.get("primary_fingerprint") or "")
        lbl, det = step_msgs["read_allowed"]
        if rc != 0 or not out.get("ok") or not fp:
            _fail("read_allowed", lbl, "read failed", str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"), "Verify UTF-8 encoding.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("read_allowed", lbl, True, det))

        rc, out, raw_out, raw_err = _run_cli(["read", "--page", str(prof["excluded_page"]), "--no-expand", "--data-root", str(data_root), "--json"], temp_dir, lang)
        lbl, det = step_msgs["read_excluded_blocked"]
        blocked_ok = (rc != 0) and (EXCLUDED_TOKEN not in raw_out) and (EXCLUDED_TOKEN not in raw_err)
        if not blocked_ok:
            _fail("read_excluded_blocked", lbl, "excluded page not blocked", f"rc={rc}, status={out.get('status')}", "Inspect scope.py and rules-set.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("read_excluded_blocked", lbl, True, det))

        rc, out, raw_out, raw_err = _run_cli([
            "ingest", "--topic", str(prof["topic"]), "--title", str(prof["title"]), "--content", str(prof["content"]),
            "--conditions", str(prof["conditions"]), "--exceptions", str(prof["exceptions"]),
            "--kind", "candidate", "--source-page", str(prof["allowed_page"]),
            "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp,
            "--primary-only", "--independent-primary-evidence", "--unverified-notes", "layer:judgment",
            "--agent", "demo_script", "--data-root", str(data_root), "--json",
        ], temp_dir, lang)
        lbl, det = step_msgs["ingest"]
        if rc != 0 or not out.get("ok"):
            _fail("ingest", lbl, "ingest failed", str(out.get("result") or out.get("error") or raw_err.strip() or f"rc={rc}"), "Check source fingerprint and block UUID.")
            raise RuntimeError(err_summary)
        kid = str(out.get("result") or "")
        steps.append(_step_record("ingest", lbl, True, det.format(id=kid[:8])))

        rc, out, raw_out, raw_err = _run_cli(["recall", "--candidates-only", "--compact", "--data-root", str(data_root), "--json"], temp_dir, lang)
        cands = out.get("candidates") or []
        budget = out.get("budget") or {}
        compact_chars = int(budget.get("returned_chars", 0) or 0) if isinstance(budget, dict) else 0
        recalled_count = len(cands) if isinstance(cands, list) else 0
        lbl, det = step_msgs["recall"]
        if rc != 0 or not out.get("ok") or recalled_count != 1 or EXCLUDED_TOKEN in raw_out:
            _fail("recall", lbl, "recall failed", str(out.get("error") or f"count={recalled_count}, rc={rc}"), "Inspect recall output.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("recall", lbl, True, det.format(n=recalled_count, chars=compact_chars)))

        rc, out, raw_out, raw_err = _run_cli([
            "task-save", "--task-id", str(prof["task_id"]), "--goal", str(prof["goal"]),
            "--topic", str(prof["topic"]), "--completed", str(prof["allowed_page"]),
            "--pending", str(prof["pending_page"]), "--knowledge-ids", kid,
            "--next-step", str(prof["next_step"]), "--agent", "demo_script",
            "--data-root", str(data_root), "--json",
        ], temp_dir, lang)
        lbl, det = step_msgs["task_checkpoint"]
        if rc != 0 or not out.get("ok"):
            _fail("task_save", lbl, "task-save failed", str(out.get("error") or raw_err.strip() or raw_out.strip() or f"rc={rc}"), "Check temp directory permissions.")
            raise RuntimeError(err_summary)
        rc_show, out_show, raw_out_s, raw_err_s = _run_cli(["task-show", "--task-id", str(prof["task_id"]), "--data-root", str(data_root), "--json"], temp_dir, lang)
        cp = out_show.get("checkpoint") or {}
        if rc_show != 0 or not out_show.get("ok") or (isinstance(cp, dict) and cp.get("task_id") != prof["task_id"]):
            _fail("task_restore", lbl, "task-show failed", str(out_show.get("error") or raw_err_s.strip() or raw_out_s.strip() or f"rc={rc_show}"), "Inspect task-show output.")
            raise RuntimeError(err_summary)
        steps.append(_step_record("task_checkpoint", lbl, True, det))
        ok_all = True
    except RuntimeError:
        ok_all = False
    except Exception as exc:
        ok_all = False
        err_summary = f"{type(exc).__name__}: {exc}"
        next_step = "Verify Python 3.10+ and writable temp directory."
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
        "lang": lang,
        "demo_graph": str(demo_graph),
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

    _print_report(report, args.json, prof)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
