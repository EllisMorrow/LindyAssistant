"""Single-file self-contained local HTML control panel generator (v0.13.0).

Design & security invariants:
- Pure Python 3.10+ stdlib; ZERO Node/Electron/React/CDN/fonts/external requests.
- ZERO web server, ZERO listening ports — static local HTML snapshot opened in any browser.
- Strict Content-Security-Policy blocking all network access, frames, and forms.
- All dynamic values are HTML-escaped and embedded JSON escapes `<`, `>`, `&`, U+2028, U+2029.
- Never embeds API keys, note bodies, prompts, excluded page names, or cross-vault data.
- Refuses writing inside the repo, refuses symlink/junction output targets, and refuses writing
  under `--session-readonly`. Uses per-instance filenames to avoid cross-vault overwrites.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
from pathlib import Path
from typing import Any

from .paths import REPO_ROOT, StoragePaths, is_inside_repo


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def default_dashboard_path(paths: StoragePaths, status: dict[str, Any]) -> Path:
    inst = re.sub(r"[^A-Za-z0-9_-]", "", str(status.get("vault", {}).get("instance_short") or "default"))[:16] or "default"
    return paths.cache_root / f"dashboard_{inst}.html"


def render_dashboard_html(status: dict[str, Any], *, default_lang: str = "zh-CN") -> str:
    """Render a completely self-contained bilingual light/dark HTML snapshot."""
    lang = "en" if str(default_lang).lower().startswith("en") else "zh-CN"
    title = html.escape(f"Lindy Assistant · {status.get('vault', {}).get('alias') or 'Vault'}", quote=True)
    payload_js = _safe_json_for_script(status)

    rendered = f"""<!doctype html>
<html lang="{lang}" data-theme="system">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src '__SCRIPT_CSP__'; img-src data:; base-uri 'none'; form-action 'none'">
<title>{title}</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-2: #f0f2f5;
  --border: #e2e5ea;
  --text: #14181f;
  --muted: #5d6675;
  --accent: #2563eb;
  --accent-soft: #e8f0fe;
  --ok: #15803d;
  --ok-bg: #dcfce7;
  --warn: #b45309;
  --warn-bg: #fef3c7;
  --err: #b91c1c;
  --err-bg: #fee2e2;
  --off: #475569;
  --off-bg: #e2e8f0;
  --radius: 12px;
  --shadow: 0 1px 2px rgba(15, 23, 42, .05), 0 4px 16px rgba(15, 23, 42, .03);
}}
@media (prefers-color-scheme: dark) {{
  :root[data-theme="system"] {{
    --bg: #0d1117;
    --surface: #161b22;
    --surface-2: #1e2530;
    --border: #2b323d;
    --text: #e6edf3;
    --muted: #919ca8;
    --accent: #60a5fa;
    --accent-soft: #172554;
    --ok: #4ade80;
    --ok-bg: rgba(34, 197, 94, .16);
    --warn: #fbbf24;
    --warn-bg: rgba(245, 158, 11, .16);
    --err: #f87171;
    --err-bg: rgba(239, 68, 68, .18);
    --off: #94a3b8;
    --off-bg: rgba(148, 163, 184, .16);
    --shadow: 0 1px 3px rgba(0, 0, 0, .4);
  }}
}}
:root[data-theme="dark"] {{
  --bg: #0d1117;
  --surface: #161b22;
  --surface-2: #1e2530;
  --border: #2b323d;
  --text: #e6edf3;
  --muted: #919ca8;
  --accent: #60a5fa;
  --accent-soft: #172554;
  --ok: #4ade80;
  --ok-bg: rgba(34, 197, 94, .16);
  --warn: #fbbf24;
  --warn-bg: rgba(245, 158, 11, .16);
  --err: #f87171;
  --err-bg: rgba(239, 68, 68, .18);
  --off: #94a3b8;
  --off-bg: rgba(148, 163, 184, .16);
  --shadow: 0 1px 3px rgba(0, 0, 0, .4);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
  font-size: 14px;
}}
.wrap {{
  max-width: 1440px;
  margin: 0 auto;
  padding: 20px 24px 48px;
}}
header {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 16px 20px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
}}
.brand {{ display: flex; align-items: center; gap: 12px; min-width: 0; }}
.brand h1 {{ margin: 0; font-size: 18px; letter-spacing: -.01em; }}
.brand-sub {{ color: var(--muted); font-size: 12px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
.controls {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
input.search {{
  background: var(--surface-2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 13px;
  width: 180px;
}}
button, select {{
  background: var(--surface-2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px 11px;
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color .15s, background .15s;
}}
button:hover, select:hover {{ border-color: var(--accent); }}
nav.pills {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 14px 0 18px;
}}
nav.pills a {{
  text-decoration: none;
  color: var(--muted);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12.5px;
}}
nav.pills a:hover {{ color: var(--accent); border-color: var(--accent); }}
.snapshot-bar {{
  background: var(--accent-soft);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 8px 14px;
  font-size: 12.5px;
  margin-bottom: 16px;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}}
.issues {{ display: grid; gap: 8px; margin-bottom: 16px; }}
.issue {{
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  border: 1px solid var(--border);
}}
.issue.error {{ background: var(--err-bg); color: var(--err); }}
.issue.warning {{ background: var(--warn-bg); color: var(--warn); }}
.issue.info {{ background: var(--surface); color: var(--muted); }}
section {{
  margin-bottom: 18px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px 20px;
  box-shadow: var(--shadow);
}}
section h2 {{
  margin: 0 0 14px;
  font-size: 15px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.kpis {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 12px;
}}
.kpi {{
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
}}
.kpi .val {{ font-size: 24px; font-weight: 700; line-height: 1.2; }}
.kpi .lbl {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
.grid-2 {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 12px;
}}
.grid-3 {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}}
.card {{
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px;
  min-width: 0;
}}
.card-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}}
.card-title {{ font-weight: 600; font-size: 14px; overflow-wrap: anywhere; }}
.badge {{
  display: inline-block;
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}}
.b-ok {{ background: var(--ok-bg); color: var(--ok); }}
.b-warn {{ background: var(--warn-bg); color: var(--warn); }}
.b-err {{ background: var(--err-bg); color: var(--err); }}
.b-off {{ background: var(--off-bg); color: var(--off); }}
.kv {{
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 12px;
  font-size: 12.5px;
}}
.kv dt {{ color: var(--muted); white-space: nowrap; }}
.kv dd {{ margin: 0; overflow-wrap: anywhere; }}
.table-wrap {{ overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
th {{ color: var(--muted); font-weight: 600; white-space: nowrap; }}
.muted {{ color: var(--muted); }}
.empty {{ padding: 16px; text-align: center; color: var(--muted); background: var(--surface-2); border-radius: 10px; border: 1px dashed var(--border); }}
details summary {{ cursor: pointer; color: var(--accent); font-size: 12.5px; margin-top: 8px; }}
.prompts {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
.toast {{
  position: fixed;
  bottom: 18px;
  right: 18px;
  background: var(--text);
  color: var(--bg);
  padding: 8px 14px;
  border-radius: 8px;
  font-size: 12.5px;
  opacity: 0;
  pointer-events: none;
  transition: opacity .2s;
}}
.toast.show {{ opacity: .95; }}
.hidden {{ display: none !important; }}
@media (max-width: 640px) {{
  .wrap {{ padding: 12px; }}
  header {{ padding: 12px; }}
  input.search {{ width: 100%; }}
  section {{ padding: 14px; }}
}}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <svg viewBox="0 0 64 64" width="32" height="32" aria-hidden="true">
        <path d="M9 26.5 55 11 39 54 27.5 36.5 18 45.5 19.5 32.5Z" fill="#f59e0b" stroke="currentColor" stroke-width="3.2" stroke-linejoin="round"/>
        <path d="M19.5 32.5 55 11 27.5 36.5Z" fill="#2563eb" stroke="currentColor" stroke-width="2.6" stroke-linejoin="round"/>
      </svg>
      <div>
        <h1 id="hdr-title">Lindy Assistant</h1>
        <div class="brand-sub" id="hdr-sub"></div>
      </div>
    </div>
    <div class="controls">
      <input id="q" class="search" type="search" placeholder="Search...">
      <button id="copy-diag" type="button"></button>
      <select id="lang-sel" aria-label="Language">
        <option value="zh-CN">中文</option>
        <option value="en">English</option>
      </select>
      <select id="theme-sel" aria-label="Theme">
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </div>
  </header>

  <nav class="pills" id="nav-pills"></nav>
  <div class="snapshot-bar" id="snap-bar"></div>
  <div class="issues" id="issues-box"></div>

  <section id="sec-overview" data-section>
    <h2 id="h-overview"></h2>
    <div class="kpis" id="kpi-box"></div>
  </section>

  <section id="sec-vault" data-section>
    <h2 id="h-vault"></h2>
    <div class="card" id="vault-box"></div>
  </section>

  <section id="sec-models" data-section>
    <h2 id="h-models"></h2>
    <div class="grid-3" id="models-box"></div>
  </section>

  <section id="sec-tools" data-section>
    <h2 id="h-tools"></h2>
    <div class="grid-2" id="tools-box"></div>
  </section>

  <section id="sec-tasks" data-section>
    <h2>
      <span id="h-tasks"></span>
      <select id="task-filter"></select>
    </h2>
    <div id="tasks-box"></div>
  </section>

  <section id="sec-calls" data-section>
    <h2>
      <span id="h-calls"></span>
      <select id="call-filter"></select>
    </h2>
    <div id="calls-box"></div>
  </section>

  <section id="sec-maint" data-section>
    <h2 id="h-maint"></h2>
    <div class="grid-2" id="maint-box"></div>
    <details>
      <summary id="s-prompts"></summary>
      <div class="prompts" id="prompts-box"></div>
    </details>
  </section>
</div>
<div class="toast" id="toast"></div>

<script type="application/json" id="lindy-data">{payload_js}</script>
<script>
(function () {{
  "use strict";
  const D = JSON.parse(document.getElementById("lindy-data").textContent || "{{}}");
  const T = {{
    "zh-CN": {{
      nav: [["#sec-overview","概览"],["#sec-vault","知识库"],["#sec-models","模型与检索"],["#sec-tools","外置工具"],["#sec-tasks","学习任务"],["#sec-calls","近期调用"],["#sec-maint","安全与维护"]],
      h_overview:"知识资产概览", h_vault:"当前知识库", h_models:"模型与检索组合", h_tools:"外置工具（按需启用）",
      h_tasks:"学习任务与待处理事项", h_calls:"近期实际调用", h_maint:"安全、索引与维护",
      search:"筛选本页内容…", copy_diag:"复制脱敏诊断", copied:"已复制到剪贴板",
      snap:"本地静态快照（无实时轮询、无外部联网、无监听端口）。如需刷新请在宿主 AI 中重新生成。",
      gen:"生成时间", mode:"访问模式", eff:"当前组合",
      k_formal:"正式知识", k_cand:"候选知识", k_corr:"人工纠偏", k_topics:"主题数", k_stale:"待复核", k_tasks:"学习任务",
      no_mastery:"不计算虚假的总体掌握百分比",
      path_details:"查看折叠路径（本地简略显示）",
      configured:"已配置", enabled:"已开启", installed:"已安装", checked:"已检测", avail:"当前可用", degraded:"降级",
      last_call:"最近调用", yes:"是", no:"否", unknown:"未知/未检测", unchecked:"未检测", ok:"正常", warn:"注意", err:"异常", off:"未启用",
      uninit:"未初始化", healthy:"健康", warning:"有警告", error:"有异常", uninitialized:"未初始化",
      filter_all:"全部", filter_ok:"成功", filter_err:"失败/降级", filter_active:"进行中", filter_paused:"暂停",
      empty_tasks:"当前知识库暂无保存的学习任务。",
      empty_calls_off:"可选调用记录默认关闭（隐私优先、零隐式写入）。仅在用户显式开启后按实例记录最小元数据。",
      empty_calls_none:"调用记录已开启，暂未产生可展示的近期调用。",
      unconfigured_tools:"未配置的扩展工具",
      prompts_sum:"常用自然语言指令（点击复制）",
      prompts:["打开林迪助手控制面板","查看林迪助手当前状态","切换到工作知识库并核对实例 ID","检查当前主题的学习缺口","仅用基础检索，暂时关闭本地模型"],
      cols_task:["任务 ID","状态","主题 / 目标","暂停原因","待处理","更新时间"],
      cols_call:["时间","组件","操作","后端","模型","状态","耗时(ms)"],
      restricted:"[已按权限隐藏]",
      backup:"备份概况", backups_n:"份", unverified_bak:"仅检测到文件，尚未执行完整性核验",
      ver:"程序版本", schema:"Schema", db:"数据库", rules:"权限规则", rel_idx:"关系索引", log_sw:"调用记录",
      theme_sys:"跟随系统", theme_l:"浅色", theme_d:"深色",
      manual_copy:"请手动选中下方文本按 Ctrl/Cmd+C 复制：",
      enums:{{
        read_write:"正常读写", read_only:"只读模式", session_readonly:"只读模式",
        explicit_or_vault:"指定知识库", default_bootstrap:"默认知识库", env_LINDY_DATA_ROOT:"环境变量指定库",
        dual_model:"双模型增强", semantic_only:"语义检索增强", llm_only:"本地语言模型辅助", basic:"基础检索",
        on_demand:"按需使用", smart:"智能辅助", off:"已关闭",
        fallback:"已自动降级", degraded:"已降级", unchecked:"尚未检测", ready:"就绪", disabled:"未启用",
        initialized:"已初始化", not_built:"未构建", structure:"结构索引", catalog:"目录索引", metadata:"元数据索引",
        missing_dir:"目录不存在", empty_dir:"空目录", config_only_no_db:"仅有配置（未建库）", db_corrupt:"数据库损坏", unverified_restore:"恢复待核验",
        ok:"正常", error:"异常", unknown:"未知",
        doctor_timeout_refs_ok:"doctor 超时（refs 查询可用）",
        active:"进行中", paused:"已暂停", completed:"已完成", in_progress:"进行中",
        recall_filter:"检索筛选", semantic_search:"语义召回", keyword_recall:"关键词检索",
        page_read:"页面读取", block_read:"引用块读取", index_query:"关系查询", index_target:"目标反链",
        index_tag:"标签查询", index_mentions:"未链接提及", index_insights:"结构洞察", index_context:"块上下文",
        probe:"能力探测", loopback_openai:"本机回环接口", offline_vec:"离线向量", markdown:"本地 Markdown",
        tine_cli:"Tine CLI", markdown_fallback:"本地降级读取", relation_index:"关系索引", sqlite:"本地数据库"
      }}
    }},
    "en": {{
      nav: [["#sec-overview","Overview"],["#sec-vault","Vault"],["#sec-models","Models"],["#sec-tools","Tools"],["#sec-tasks","Tasks"],["#sec-calls","Calls"],["#sec-maint","Safety"]],
      h_overview:"Knowledge Overview", h_vault:"Current Vault", h_models:"Models & Retrieval", h_tools:"External Tools (Optional)",
      h_tasks:"Study Tasks & Gaps", h_calls:"Recent Invocations", h_maint:"Safety, Index & Maintenance",
      search:"Filter this page…", copy_diag:"Copy Diagnostics", copied:"Copied to clipboard",
      snap:"Local static snapshot (no polling, no network requests, no listening ports). Regenerate via your host AI to refresh.",
      gen:"Generated", mode:"Access", eff:"Combo",
      k_formal:"Formal", k_cand:"Candidate", k_corr:"Corrections", k_topics:"Topics", k_stale:"Stale", k_tasks:"Tasks",
      no_mastery:"No fake overall mastery percentage",
      path_details:"Show abbreviated local paths",
      configured:"Configured", enabled:"Enabled", installed:"Installed", checked:"Checked", avail:"Available", degraded:"Degraded",
      last_call:"Last call", yes:"Yes", no:"No", unknown:"Unknown", unchecked:"Unchecked", ok:"OK", warn:"Warn", err:"Error", off:"Off",
      uninit:"Uninitialized", healthy:"Healthy", warning:"Warning", error:"Error", uninitialized:"Uninitialized",
      filter_all:"All", filter_ok:"OK", filter_err:"Error/Fallback", filter_active:"Active", filter_paused:"Paused",
      empty_tasks:"No saved study tasks in this vault.",
      empty_calls_off:"Optional call logging is disabled by default (privacy-first, zero implicit writes). Enable explicitly to record minimal per-instance metadata.",
      empty_calls_none:"Call logging is enabled, no records yet.",
      unconfigured_tools:"Unconfigured optional tools",
      prompts_sum:"Common natural-language prompts (click to copy)",
      prompts:["Open the Lindy Assistant control panel","Show Lindy Assistant status summary","Switch to my work vault and verify instance ID","Check study gaps for this topic","Use basic retrieval only and turn off local LLM"],
      cols_task:["Task ID","Status","Topic / Goal","Pause Reason","Pending","Updated"],
      cols_call:["Time","Component","Action","Backend","Model","Status","Elapsed(ms)"],
      restricted:"[redacted by scope]",
      backup:"Backups", backups_n:"file(s)", unverified_bak:"File found; restore verification not yet run",
      ver:"Version", schema:"Schema", db:"Database", rules:"Scope Rules", rel_idx:"Relation Index", log_sw:"Call Log",
      theme_sys:"System", theme_l:"Light", theme_d:"Dark",
      manual_copy:"Select the text below and press Ctrl/Cmd+C to copy:",
      enums:{{
        read_write:"Read / Write", read_only:"Read-only", session_readonly:"Session Read-only",
        explicit_or_vault:"Selected Vault", default_bootstrap:"Default Vault", env_LINDY_DATA_ROOT:"Env Vault",
        dual_model:"Dual Model", semantic_only:"Semantic Enhanced", llm_only:"Local LLM Helper", basic:"Basic Retrieval",
        on_demand:"On Demand", smart:"Smart Assist", off:"Off",
        fallback:"Auto Fallback", degraded:"Degraded", unchecked:"Unchecked", ready:"Ready", disabled:"Disabled",
        initialized:"Initialized", not_built:"Not built", structure:"Structure", catalog:"Catalog", metadata:"Metadata",
        missing_dir:"Missing dir", empty_dir:"Empty dir", config_only_no_db:"Config only (no DB)", db_corrupt:"DB corrupt", unverified_restore:"Unverified restore",
        ok:"OK", error:"Error", unknown:"Unknown",
        doctor_timeout_refs_ok:"doctor timed out (refs works)",
        active:"Active", paused:"Paused", completed:"Completed", in_progress:"In progress",
        recall_filter:"Recall Filter", semantic_search:"Semantic Recall", keyword_recall:"Keyword Recall",
        page_read:"Page Read", block_read:"Block Read", index_query:"Index Query", index_target:"Target Lookup",
        index_tag:"Tag Lookup", index_mentions:"Mentions", index_insights:"Insights", index_context:"Block Context",
        probe:"Probe", loopback_openai:"Loopback API", offline_vec:"Offline Vector", markdown:"Local Markdown",
        tine_cli:"Tine CLI", markdown_fallback:"Markdown Fallback", relation_index:"Relation Index", sqlite:"SQLite"
      }}
    }}
  }};

  let lang = document.documentElement.lang === "en" ? "en" : "zh-CN";
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
  const toast = (msg) => {{
    const t = el("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(window.__lt); window.__lt = setTimeout(() => t.classList.remove("show"), 1800);
  }};
  const badge = (cls, txt) => `<span class="badge ${{cls}}">${{esc(txt)}}</span>`;
  const lbl = (val, tr) => (tr.enums && val != null && tr.enums[val]) ? tr.enums[val] : (val == null || val === "" ? "-" : String(val));
  const yn = (v, tr) => v === true ? tr.yes : (v === false ? tr.no : tr.unknown);
  const healthBadge = (h, tr) => {{
    if (h === "healthy" || h === "ok") return badge("b-ok", tr[h] || h);
    if (h === "warning" || h === "degraded") return badge("b-warn", tr[h] || h);
    if (h === "error") return badge("b-err", tr[h] || h);
    return badge("b-off", tr[h] || h);
  }};

  function render() {{
    const tr = T[lang];
    const v = D.vault || {{}}, k = D.knowledge || {{}}, m = D.models || {{}}, maint = D.maintenance || {{}};
    const q = (el("q").value || "").trim().toLowerCase();
    const tf = el("task-filter").value || "all";
    const cf = el("call-filter").value || "all";

    document.documentElement.lang = lang;
    el("lang-sel").value = lang;
    el("q").placeholder = tr.search;
    el("copy-diag").textContent = tr.copy_diag;
    const th = el("theme-sel");
    th.options[0].textContent = tr.theme_sys;
    th.options[1].textContent = tr.theme_l;
    th.options[2].textContent = tr.theme_d;

    el("hdr-title").textContent = "Lindy Assistant · " + (v.alias || "Vault");
    el("hdr-sub").innerHTML = `${{healthBadge(D.health, tr)}} <span>v${{esc(maint.app_version)}}</span> <span>#${{esc(v.instance_short)}}</span> <span>${{esc(tr.mode)}}: ${{esc(lbl(v.access_mode, tr))}}</span>`;
    el("nav-pills").innerHTML = tr.nav.map(([h, n]) => `<a href="${{h}}">${{esc(n)}}</a>`).join("");
    el("snap-bar").innerHTML = `<span>${{esc(tr.snap)}}</span><span>${{esc(tr.gen)}}: <strong>${{esc(D.generated_at)}}</strong></span>`;

    const issues = D.issues || [];
    el("issues-box").innerHTML = issues.map((i) => `<div class="issue ${{esc(i.severity)}}">${{esc(lang === "zh-CN" ? i.msg_zh : i.msg_en)}}</div>`).join("");

    el("h-overview").innerHTML = `<span>${{esc(tr.h_overview)}}</span><span class="muted" style="font-size:12px;font-weight:400">${{esc(tr.no_mastery)}}</span>`;
    const kpis = [
      [k.formal || 0, tr.k_formal], [k.candidate || 0, tr.k_cand], [k.correction || 0, tr.k_corr],
      [k.topics || 0, tr.k_topics], [k.needs_review || 0, tr.k_stale], [(D.tasks || {{}}).count || 0, tr.k_tasks]
    ];
    el("kpi-box").innerHTML = kpis.map(([val, lbl]) => `<div class="kpi"><div class="val">${{esc(val)}}</div><div class="lbl">${{esc(lbl)}}</div></div>`).join("");

    el("h-vault").textContent = tr.h_vault;
    el("vault-box").innerHTML = `
      <dl class="kv">
        <dt>Vault</dt><dd><strong>${{esc(v.alias)}}</strong> (${{esc(v.instance_short)}})</dd>
        <dt>Source</dt><dd>${{esc(lbl(v.source, tr))}} · ${{esc(lbl(v.env_state, tr))}}</dd>
        <dt>Graph</dt><dd>${{esc(v.graph_name || "-")}} (${{esc(v.graph_count || 0)}}) · ${{esc(v.binding_verified ? (lang === "zh-CN" ? "实例身份已验证" : "Binding verified") : (lang === "zh-CN" ? "待核验" : "Unverified"))}}</dd>
        <dt>${{esc(tr.mode)}}</dt><dd>${{esc(lbl(v.access_mode, tr))}}</dd>
      </dl>
      <details><summary>${{esc(tr.path_details)}}</summary>
        <dl class="kv" style="margin-top:6px"><dt>Data</dt><dd>${{esc(v.data_root_display)}}</dd><dt>Cache</dt><dd>${{esc(v.cache_root_display)}}</dd></dl>
      </details>`;

    el("h-models").innerHTML = `<span>${{esc(tr.h_models)}}</span>${{badge("b-ok", tr.eff + ": " + lbl(m.effective_mode || "basic", tr))}}`;
    const modCards = [
      ["Core Retrieval", m.core_retrieval || {{}}, ""],
      ["BGE-M3 Semantic", m.bge_m3 || {{}}, (m.bge_m3 || {{}}).active_model || ""],
      ["Local LLM (" + lbl((m.local_llm || {{}}).mode || "off", tr) + ")", m.local_llm || {{}}, (m.local_llm || {{}}).model || ""]
    ];
    el("models-box").innerHTML = modCards.map(([name, st, extra]) => {{
      const b = st.degraded ? badge("b-warn", tr.degraded) : (st.available === true ? badge("b-ok", tr.ok) : (st.enabled ? badge("b-err", tr.err) : badge("b-off", tr.off)));
      return `<div class="card" data-search="${{esc((name + " " + extra + " " + (st.last_check_result || "")).toLowerCase())}}">
        <div class="card-head"><span class="card-title">${{esc(name)}}</span>${{b}}</div>
        <dl class="kv">
          <dt>${{esc(tr.configured)}}</dt><dd>${{yn(st.configured, tr)}}</dd>
          <dt>${{esc(tr.enabled)}}</dt><dd>${{yn(st.enabled, tr)}}</dd>
          <dt>${{esc(tr.checked)}}</dt><dd>${{yn(st.checked, tr)}} (${{esc(lbl(st.last_check_result || "unknown", tr))}})</dd>
          <dt>${{esc(tr.avail)}}</dt><dd>${{yn(st.available, tr)}}</dd>
          ${{extra ? `<dt>Model</dt><dd>${{esc(extra)}}</dd>` : ""}}
          ${{st.last_called ? `<dt>${{esc(tr.last_call)}}</dt><dd>${{esc(st.last_called)}} (${{st.last_call_ok ? tr.ok : tr.err}})</dd>` : ""}}
          ${{st.degraded_reason ? `<dt>${{esc(tr.degraded)}}</dt><dd>${{esc(lbl(st.degraded_reason, tr))}}</dd>` : ""}}
        </dl></div>`;
    }}).join("");

    el("h-tools").textContent = tr.h_tools;
    const tools = D.tools || [];
    const cfgTools = tools.filter((x) => x.configured);
    const uncfgTools = tools.filter((x) => !x.configured);
    const renderTool = (t) => {{
      const b = t.degraded ? badge("b-warn", tr.degraded) : (t.available === true ? badge("b-ok", tr.ok) : (t.configured ? badge("b-off", tr[t.last_check_result] || t.last_check_result || tr.unknown) : badge("b-off", tr.off)));
      return `<div class="card" data-search="${{esc((t.name + " " + t.purpose_en + " " + t.purpose_zh).toLowerCase())}}">
        <div class="card-head"><span class="card-title">${{esc(t.name)}}</span>${{b}}</div>
        <div class="muted" style="font-size:12.5px;margin-bottom:6px">${{esc(lang === "zh-CN" ? t.purpose_zh : t.purpose_en)}}</div>
        <dl class="kv">
          <dt>${{esc(tr.configured)}}</dt><dd>${{yn(t.configured, tr)}}</dd>
          <dt>${{esc(tr.installed)}}</dt><dd>${{yn(t.installed, tr)}}</dd>
          <dt>${{esc(tr.checked)}}</dt><dd>${{yn(t.checked, tr)}}</dd>
          ${{t.degraded_reason ? `<dt>${{esc(tr.degraded)}}</dt><dd>${{esc(lbl(t.degraded_reason, tr))}}</dd>` : ""}}
        </dl></div>`;
    }};
    let toolsHtml = cfgTools.map(renderTool).join("");
    if (uncfgTools.length) {{
      toolsHtml += `<div class="card" style="grid-column:1/-1"><details><summary>${{esc(tr.unconfigured_tools)}} (${{uncfgTools.length}}): ${{esc(uncfgTools.map((x) => x.name).join(", "))}}</summary><div class="grid-2" style="margin-top:10px">${{uncfgTools.map(renderTool).join("")}}</div></details></div>`;
    }}
    el("tools-box").innerHTML = toolsHtml || `<div class="empty">-</div>`;

    el("h-tasks").textContent = tr.h_tasks;
    const tList = ((D.tasks || {{}}).items || []).filter((it) => {{
      if (tf === "active" && it.status !== "active" && it.status !== "in_progress") return false;
      if (tf === "paused" && it.status !== "paused") return false;
      if (q && !(it.task_id + " " + it.topic + " " + it.goal).toLowerCase().includes(q)) return false;
      return true;
    }});
    if (!tList.length) {{
      el("tasks-box").innerHTML = `<div class="empty">${{esc(tr.empty_tasks)}}</div>`;
    }} else {{
      el("tasks-box").innerHTML = `<div class="table-wrap"><table><thead><tr>${{tr.cols_task.map((c) => `<th>${{esc(c)}}</th>`).join("")}}</tr></thead><tbody>` +
        tList.map((it) => `<tr><td><code>${{esc(it.task_id)}}</code></td><td>${{badge(it.status === "paused" ? "b-warn" : "b-ok", lbl(it.status, tr))}}</td><td>${{it.restricted ? esc(tr.restricted) : esc((it.topic ? it.topic + " · " : "") + it.goal)}}</td><td>${{it.restricted ? esc(tr.restricted) : esc(it.pause_reason || "-")}}</td><td>${{esc(it.pending_count)}}</td><td class="muted">${{esc(it.updated_at || "-")}}</td></tr>`).join("") +
        `</tbody></table></div>`;
    }}

    el("h-calls").textContent = tr.h_calls;
    const callsObj = D.calls || {{}};
    const cList = (callsObj.items || []).filter((it) => {{
      if (cf === "ok" && it.status !== "ok") return false;
      if (cf === "err" && it.status === "ok") return false;
      if (q && !(it.component + " " + it.action + " " + it.backend + " " + it.status).toLowerCase().includes(q)) return false;
      return true;
    }});
    if (!callsObj.items || !callsObj.items.length) {{
      el("calls-box").innerHTML = `<div class="empty">${{esc(callsObj.enabled ? tr.empty_calls_none : tr.empty_calls_off)}}</div>`;
    }} else if (!cList.length) {{
      el("calls-box").innerHTML = `<div class="empty">-</div>`;
    }} else {{
      el("calls-box").innerHTML = `<div class="table-wrap"><table><thead><tr>${{tr.cols_call.map((c) => `<th>${{esc(c)}}</th>`).join("")}}</tr></thead><tbody>` +
        cList.map((it) => `<tr><td class="muted">${{esc(it.ts)}}</td><td>${{esc(it.component)}}</td><td>${{esc(lbl(it.action, tr))}}</td><td>${{esc(lbl(it.backend || "-", tr))}}</td><td>${{esc(it.model_kind || "-")}}</td><td>${{badge(it.status === "ok" ? "b-ok" : "b-warn", lbl(it.status, tr))}}</td><td>${{esc(it.elapsed_ms != null ? it.elapsed_ms : "-")}}</td></tr>`).join("") +
        `</tbody></table></div>`;
    }}

    el("h-maint").textContent = tr.h_maint;
    const bak = maint.backup || {{}};
    const ri = maint.relation_index || {{}};
    el("maint-box").innerHTML = `
      <div class="card"><dl class="kv">
        <dt>${{esc(tr.ver)}}</dt><dd>v${{esc(maint.app_version)}} (${{esc(tr.schema)}} v${{esc(maint.schema_version)}})</dd>
        <dt>${{esc(tr.db)}}</dt><dd>${{esc(lbl(maint.db_state, tr))}}</dd>
        <dt>${{esc(tr.rules)}}</dt><dd>${{esc(lbl(maint.rules_status, tr))}}</dd>
        <dt>${{esc(tr.rel_idx)}}</dt><dd>${{esc(lbl(ri.mode, tr))}} / ${{esc(lbl(ri.status, tr))}}</dd>
        <dt>${{esc(tr.log_sw)}}</dt><dd>${{yn(maint.call_log_enabled, tr)}}</dd>
      </dl></div>
      <div class="card"><dl class="kv">
        <dt>${{esc(tr.backup)}}</dt><dd>${{esc(bak.count || 0)}} ${{esc(tr.backups_n)}}</dd>
        ${{bak.latest_at ? `<dt>Latest</dt><dd>${{esc(bak.latest_at)}}</dd>` : ""}}
        ${{bak.count ? `<dt>Verify</dt><dd class="muted">${{esc(tr.unverified_bak)}}</dd>` : ""}}
      </dl></div>`;

    el("s-prompts").textContent = tr.prompts_sum;
    el("prompts-box").innerHTML = tr.prompts.map((p) => `<button type="button" data-copy="${{esc(p)}}">${{esc(p)}}</button>`).join("");

    // Search dimming on cards
    document.querySelectorAll("[data-search]").forEach((node) => {{
      const hit = !q || (node.getAttribute("data-search") || "").includes(q);
      node.classList.toggle("hidden", !hit);
    }});
  }}

  function populateFilters() {{
    const tr = T[lang];
    el("task-filter").innerHTML = [["all",tr.filter_all],["active",tr.filter_active],["paused",tr.filter_paused]].map(([k,l]) => `<option value="${{k}}">${{esc(l)}}</option>`).join("");
    el("call-filter").innerHTML = [["all",tr.filter_all],["ok",tr.filter_ok],["err",tr.filter_err]].map(([k,l]) => `<option value="${{k}}">${{esc(l)}}</option>`).join("");
  }}

  function copyText(txt) {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(txt).then(() => toast(T[lang].copied)).catch(() => fallbackCopy(txt));
    }} else {{
      fallbackCopy(txt);
    }}
  }}
  function showManualCopy(txt) {{
    let box = document.getElementById("manual-copy-box");
    if (!box) {{
      box = document.createElement("div");
      box.id = "manual-copy-box";
      box.style.cssText = "position:fixed;inset:auto 18px 18px 18px;max-width:540px;margin-left:auto;background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px;box-shadow:var(--shadow);z-index:99";
      box.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:12.5px"><span id="mc-lbl"></span><button type="button" id="mc-close">×</button></div><textarea id="mc-ta" readonly style="width:100%;height:78px;background:var(--surface-2);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:6px;font-size:12px"></textarea>`;
      document.body.appendChild(box);
      document.getElementById("mc-close").addEventListener("click", () => box.remove());
    }}
    document.getElementById("mc-lbl").textContent = T[lang].manual_copy;
    const ta = document.getElementById("mc-ta");
    ta.value = txt;
    ta.focus();
    ta.select();
  }}
  function fallbackCopy(txt) {{
    const ta = document.createElement("textarea"); ta.value = txt; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try {{ ok = document.execCommand("copy"); }} catch (_) {{ ok = false; }}
    document.body.removeChild(ta);
    if (ok) toast(T[lang].copied); else showManualCopy(txt);
  }}

  el("lang-sel").addEventListener("change", (e) => {{ lang = e.target.value; populateFilters(); render(); }});
  el("theme-sel").addEventListener("change", (e) => {{ document.documentElement.setAttribute("data-theme", e.target.value); }});
  el("q").addEventListener("input", render);
  el("task-filter").addEventListener("change", render);
  el("call-filter").addEventListener("change", render);
  el("copy-diag").addEventListener("click", () => {{
    const v = D.vault || {{}}, m = D.models || {{}}, maint = D.maintenance || {{}};
    const diag = [
      `Lindy Assistant v${{maint.app_version}} (schema v${{maint.schema_version}})`,
      `Health: ${{D.health}} | Vault: ${{v.alias}} (#${{v.instance_short}}) | Mode: ${{v.access_mode}}`,
      `Retrieval: ${{m.effective_mode}} | BGE-M3: ${{(m.bge_m3||{{}}).last_check_result}} | LLM: ${{(m.local_llm||{{}}).mode}}/${{(m.local_llm||{{}}).last_check_result}}`,
      `Generated: ${{D.generated_at}}`,
    ].join("\\n");
    copyText(diag);
  }});
  el("prompts-box").addEventListener("click", (e) => {{
    const btn = e.target.closest("button[data-copy]");
    if (btn) copyText(btn.getAttribute("data-copy") || "");
  }});

  populateFilters();
  render();
}})();
</script>
</body>
</html>
"""
    # Compute exact SHA-256 CSP hash of the inline executable script (eliminates script-src 'unsafe-inline')
    _m_sc = re.search(r"<script>(.*?)</script>", rendered, re.S)
    if _m_sc:
        _digest = base64.b64encode(hashlib.sha256(_m_sc.group(1).encode("utf-8")).digest()).decode("ascii")
        rendered = rendered.replace("__SCRIPT_CSP__", f"sha256-{_digest}", 1)
    else:
        rendered = rendered.replace("__SCRIPT_CSP__", "none", 1)
    return rendered


def write_dashboard_snapshot(
    paths: StoragePaths,
    status: dict[str, Any],
    *,
    out_path: Path | None = None,
    default_lang: str = "zh-CN",
    session_ro: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[bool, dict[str, Any]]:
    """Safely write a single-file HTML snapshot without overwriting symlinks or repo files."""
    import tempfile
    from .admission import is_reparse_or_symlink_stat

    if session_ro:
        return False, {"status": "session_readonly", "error": "session_readonly_blocks_dashboard_write"}
    target = (out_path if out_path is not None else default_dashboard_path(paths, status)).expanduser()
    # Refuse dangling/live symlinks and reparse-point / junction targets & user-level parent dirs.
    # Ignore macOS OS-level root symlinks (`/var`, `/tmp`, `/etc` -> `/private/...`).
    _DARWIN_SYS_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})
    if target.is_symlink():
        return False, {"status": "unsafe_output_path", "error": "refuse_symlink_output_target"}
    for anc in (target, *target.parents):
        if os.name == "posix" and str(anc) in _DARWIN_SYS_SYMLINKS:
            continue
        try:
            st_anc = os.lstat(anc)
        except OSError:
            continue
        if is_reparse_or_symlink_stat(st_anc):
            return False, {"status": "unsafe_output_path", "error": "refuse_symlink_or_junction_path"}
    resolved = target.resolve()
    if is_inside_repo(resolved, repo_root):
        return False, {"status": "unsafe_output_path", "error": "refuse_dashboard_inside_repo"}
    if resolved.exists() and resolved.is_dir():
        return False, {"status": "unsafe_output_path", "error": "output_path_is_directory"}

    html_text = render_dashboard_html(status, default_lang=default_lang)
    tmp_path: Path | None = None
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".lindy_dash_", suffix=".html.tmp", dir=str(resolved.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        os.replace(str(tmp_path), str(resolved))
        tmp_path = None
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return False, {"status": "write_failed", "error": type(exc).__name__}
    return True, {
        "status": "ok",
        "path": str(resolved),
        "bytes": len(html_text.encode("utf-8")),
        "generated_at": status.get("generated_at"),
        "instance_short": status.get("vault", {}).get("instance_short"),
        "health": status.get("health"),
    }
