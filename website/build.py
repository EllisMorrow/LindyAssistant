#!/usr/bin/env python3
"""Zero-dependency static site builder for the Lindy Assistant website.

Generates bilingual (en / zh-CN) pre-rendered HTML pages from a single shared
template plus JSON content packs, ready to deploy under any project subpath
such as GitHub Pages `/LindyAssistant/`.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
SRC = ROOT / "src"
CONTENT_DIR = SRC / "content"
ASSETS_SRC = ROOT / "assets"
DIST = ROOT / "dist"

SITE_ORIGIN = "https://ellismorrow.github.io"
BASE_PATH = "/LindyAssistant"
CANONICAL_BASE = f"{SITE_ORIGIN}{BASE_PATH}"

_SEMVER_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_ANY_VER_RE = re.compile(r"\bv\d+\.\d+\.\d+\b")


def _latest_published_release_tag() -> str | None:
    """Return the highest stable Git release tag (`vX.Y.Z`) reachable in the repo."""
    try:
        out = subprocess.check_output(
            ["git", "tag", "--list", "v[0-9]*.[0-9]*.[0-9]*"],
            cwd=str(REPO_ROOT),
            text=True,
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    parsed: list[tuple[tuple[int, int, int], str]] = []
    for raw in out.splitlines():
        tag = raw.strip()
        m = _SEMVER_TAG_RE.match(tag)
        if m:
            parsed.append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), tag))
    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0])
    return parsed[-1][1]


def _verify_release_version_consistency(locale_packs: dict[str, dict]) -> str:
    """Ensure website content matches the latest published release tag (never unreleased dev versions)."""
    latest_tag = _latest_published_release_tag()
    versions = {loc: str(data.get("repo", {}).get("version", "")).strip() for loc, data in locale_packs.items()}
    if len(set(versions.values())) != 1 or not next(iter(versions.values())):
        raise ValueError(f"Mismatched or missing repo.version across locale packs: {versions}")
    declared = next(iter(versions.values()))

    if latest_tag is not None:
        if declared != latest_tag:
            raise ValueError(
                f"Website version {declared!r} does not match latest published Git release tag {latest_tag!r}. "
                "Update website/src/content/*.json only for published releases."
            )
        expected = latest_tag
    else:
        print(f"Warning: no stable Git release tags found; validating locales against {declared}", file=sys.stderr)
        expected = declared

    for loc, data in locale_packs.items():
        checks = {
            "capabilities.eyebrow": str(data.get("capabilities", {}).get("eyebrow", "")),
            "quickstart.links.release": str(data.get("quickstart", {}).get("links", {}).get("release", "")),
            "links.release_latest": str(data.get("links", {}).get("release_latest", "")),
        }
        for field_name, text in checks.items():
            found = _ANY_VER_RE.findall(text)
            if expected not in found or any(v != expected for v in found):
                raise ValueError(
                    f"[{loc}] {field_name}={text!r} is out of sync with published release {expected!r} (found={found})"
                )
    return expected


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def render_why_list(items: list[str], icon: str) -> str:
    rows = []
    for text in items:
        rows.append(f'<li><span class="why-bullet" aria-hidden="true">{icon}</span><span>{esc(text)}</span></li>')
    return "\n".join(rows)


def render_case_tabs(cases: list[dict], active_id: str) -> str:
    out = []
    for idx, c in enumerate(cases):
        selected = "true" if c["id"] == active_id else "false"
        active_cls = " is-active" if c["id"] == active_id else ""
        out.append(
            f'<button type="button" class="domain-tab{active_cls}" role="tab" '
            f'id="tab-{esc(c["id"])}" aria-selected="{selected}" aria-controls="case-stage" '
            f'data-domain="{esc(c["id"])}">'
            f'<span class="domain-index">0{idx + 1}</span>'
            f'<span>{esc(c["label"])}</span></button>'
        )
    return "\n".join(out)


def render_condition_buttons(case: dict, active_idx: int) -> str:
    out = []
    for idx, opt in enumerate(case["options"]):
        pressed = "true" if idx == active_idx else "false"
        out.append(
            f'<button type="button" class="cond-btn" data-cond-index="{idx}" '
            f'aria-pressed="{pressed}">{esc(opt["label"])}</button>'
        )
    return "\n".join(out)


def render_initial_case_panel(case: dict, opt_idx: int, ui: dict) -> dict[str, str]:
    opt = case["options"][opt_idx]
    badge_class = f"status-{opt['tone']}"
    diff_rows = []
    for row in opt["diffs"]:
        diff_rows.append(
            f'<div class="diff-chip diff-{esc(row["state"])}">'
            f'<span class="diff-label">{esc(row["label"])}</span>'
            f'<span class="diff-value">{esc(row["value"])}</span>'
            f'</div>'
        )
    note_cards = []
    for note in opt["notes"]:
        hl = " is-highlighted" if note.get("highlight") else ""
        note_cards.append(
            f'<article class="mini-note{hl}">'
            f'<div class="mini-note-top">'
            f'<span class="mini-note-kind">{esc(note["kind"])}</span>'
            f'<span class="mini-note-ref">{esc(note["ref"])}</span>'
            f'</div>'
            f'<p>{esc(note["excerpt"])}</p>'
            f'</article>'
        )
    return {
        "question": esc(case["question"]),
        "history_badge": esc(case["history_badge"]),
        "history_summary": esc(case["history_summary"]),
        "badge_class": esc(badge_class),
        "verdict_tag": esc(opt["verdict_tag"]),
        "headline": esc(opt["headline"]),
        "analysis": esc(opt["analysis"]),
        "action_label": esc(ui["next_step_label"]),
        "action": esc(opt["action"]),
        "diffs_html": "\n".join(diff_rows),
        "notes_html": "\n".join(note_cards),
        "open_question_label": esc(ui["open_question_label"]),
        "open_question": esc(opt["open_question"]),
    }


def render_progressive_steps(steps: list[dict]) -> str:
    out = []
    for i, s in enumerate(steps, 1):
        out.append(
            f'<li class="flow-step">'
            f'<span class="flow-num" aria-hidden="true">{i:02d}</span>'
            f'<div><h3>{esc(s["title"])}</h3><p>{esc(s["desc"])}</p></div>'
            f'</li>'
        )
    return "\n".join(out)


def render_string_list(items: list[str]) -> str:
    return "\n".join(f'<li>{esc(x)}</li>' for x in items)


def render_comparison_rows(rows: list[dict]) -> str:
    out = []
    for r in rows:
        out.append(
            f'<tr>'
            f'<th scope="row">{esc(r["dim"])}</th>'
            f'<td data-label="{esc(r.get("general_label", ""))}">{esc(r["general"])}</td>'
            f'<td data-label="{esc(r.get("lindy_label", ""))}" class="col-lindy">{esc(r["lindy"])}</td>'
            f'</tr>'
        )
    return "\n".join(out)


def render_feature_overview(lang: str) -> str:
    """Render shared bilingual Feature Overview cards directly from docs/feature_overview.json."""
    fo_path = REPO_ROOT / "docs" / "feature_overview.json"
    if not fo_path.is_file():
        return ""
    items = json.loads(fo_path.read_text(encoding="utf-8"))
    zh = lang.lower().startswith("zh")
    suffix = ".zh-CN.md" if zh else ".md"
    doc_base = "https://github.com/EllisMorrow/LindyAssistant/blob/main/"
    out: list[str] = []
    for it in items:
        tier_cls = f"fo-tier-{esc(it['tier'])}"
        name = esc(it["name_zh"] if zh else it["name_en"])
        tier_lbl = esc(it["tier_zh"] if zh else it["tier_en"])
        desc = esc(it["desc_zh"] if zh else it["desc_en"])
        prompt = esc(it["prompt_zh"] if zh else it["prompt_en"])
        doc_key = str(it.get("doc") or "CLI-REFERENCE")
        doc_url = doc_base + ("LindyAssistant/LEARNING_GUIDE" if doc_key == "LEARNING_GUIDE" else f"docs/{doc_key}") + suffix
        doc_lbl = "说明" if zh else "Docs"
        out.append(
            f'<article class="fo-card">'
            f'<div class="fo-head"><h3>{name}</h3><span class="fo-badge {tier_cls}">{tier_lbl}</span></div>'
            f'<p class="fo-desc">{desc}</p>'
            f'<p class="fo-prompt">“{prompt}”</p>'
            f'<a class="fo-link" href="{esc(doc_url)}" target="_blank" rel="noopener noreferrer">{doc_lbl} ↗</a>'
            f'</article>'
        )
    return "\n".join(out)


def render_capabilities(groups: list[dict]) -> str:
    out = []
    for g in groups:
        items_html = []
        for item in g["items"]:
            items_html.append(
                f'<li>'
                f'<h4>{esc(item["title"])}</h4>'
                f'<p>{esc(item["desc"])}</p>'
                f'</li>'
            )
        out.append(
            f'<div class="cap-group">'
            f'<div class="cap-group-head">'
            f'<span class="cap-tag">{esc(g["tag"])}</span>'
            f'<h3>{esc(g["title"])}</h3>'
            f'</div>'
            f'<ul class="cap-list">{"".join(items_html)}</ul>'
            f'</div>'
        )
    return "\n".join(out)


def render_roadmap(levels: list[dict]) -> str:
    out = []
    for lvl in levels:
        tier = esc(lvl["tier"])
        out.append(
            f'<li class="roadmap-item is-{tier}">'
            f'<div class="roadmap-marker" aria-hidden="true">'
            f'<span class="roadmap-dot"></span>'
            f'<span class="roadmap-code">{esc(lvl["code"])}</span>'
            f'</div>'
            f'<div class="roadmap-body">'
            f'<div class="roadmap-head">'
            f'<h3>{esc(lvl["title"])}</h3>'
            f'<span class="roadmap-pill is-{tier}">{esc(lvl["status"])}</span>'
            f'</div>'
            f'<p>{esc(lvl["summary"])}</p>'
            f'</div>'
            f'</li>'
        )
    return "\n".join(out)


def render_faqs(faqs: list[dict]) -> str:
    out = []
    for i, item in enumerate(faqs):
        open_attr = " open" if i == 0 else ""
        out.append(
            f'<details class="faq-item"{open_attr}>'
            f'<summary><span>{esc(item["q"])}</span><span class="faq-plus" aria-hidden="true">+</span></summary>'
            f'<div class="faq-answer"><p>{esc(item["a"])}</p></div>'
            f'</details>'
        )
    return "\n".join(out)


def render_footer_links(links: list[dict]) -> str:
    return "\n".join(
        f'<a href="{esc(l["href"])}" rel="noopener noreferrer" target="_blank">{esc(l["label"])}</a>'
        for l in links
    )


def render_locale_page(template: str, data: dict) -> str:
    lang = data["lang"]
    other_lang = data["other_lang"]
    other_url = f"../{other_lang}/"
    canonical_url = f"{CANONICAL_BASE}/{lang}/"
    en_url = f"{CANONICAL_BASE}/en/"
    zh_url = f"{CANONICAL_BASE}/zh-CN/"
    og_image_url = f"{CANONICAL_BASE}/assets/{data['meta']['og_image']}"

    cases = data["cases"]["items"]
    default_case = cases[0]
    default_opt_idx = int(default_case.get("default_option", 1))
    case_init = render_initial_case_panel(default_case, default_opt_idx, data["cases"]["ui"])

    # Structured data (SoftwareSourceCode + SoftwareApplication — strictly factual, zero fake ratings)
    json_ld = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "Lindy Assistant",
        "alternateName": "林迪助手",
        "applicationCategory": "DeveloperApplication",
        "operatingSystem": "Windows, macOS, Linux",
        "softwareVersion": data["repo"]["version"],
        "license": "https://www.gnu.org/licenses/gpl-3.0.html",
        "isAccessibleForFree": True,
        "url": canonical_url,
        "codeRepository": data["repo"]["github_url"],
        "description": data["meta"]["description"],
        "inLanguage": lang,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
    }

    # Embed client-side interactive data safely (escape `</` to prevent premature script close)
    client_payload = {
        "lang": lang,
        "otherLang": other_lang,
        "cases": data["cases"],
        "quickstart": data["quickstart"],
        "ui": data["ui"],
    }
    client_json = json.dumps(client_payload, ensure_ascii=False).replace("</", "<\\/")

    replacements = {
        "{{LANG}}": esc(lang),
        "{{OG_LOCALE}}": esc(data["meta"]["og_locale"]),
        "{{ALT_OG_LOCALE}}": esc(data["meta"]["alt_og_locale"]),
        "{{TITLE}}": esc(data["meta"]["title"]),
        "{{DESCRIPTION}}": esc(data["meta"]["description"]),
        "{{CANONICAL_URL}}": esc(canonical_url),
        "{{EN_URL}}": esc(en_url),
        "{{ZH_URL}}": esc(zh_url),
        "{{OG_IMAGE_URL}}": esc(og_image_url),
        "{{OG_IMAGE_ALT}}": esc(data["meta"]["og_image_alt"]),
        "{{JSON_LD}}": json.dumps(json_ld, ensure_ascii=False),
        "{{CLIENT_DATA_JSON}}": client_json,
        "{{OTHER_LANG_URL}}": esc(other_url),
        "{{OTHER_LANG_CODE}}": esc(other_lang),
        "{{OTHER_LANG_LABEL}}": esc(data["nav"]["lang_switch"]),
        "{{SKIP_LINK}}": esc(data["nav"]["skip_link"]),
        "{{BRAND_NAME}}": esc(data["nav"]["brand"]),
        "{{NAV_DEMO}}": esc(data["nav"]["demo"]),
        "{{NAV_HOW}}": esc(data["nav"]["how"]),
        "{{NAV_COMPARE}}": esc(data["nav"]["compare"]),
        "{{NAV_ROADMAP}}": esc(data["nav"]["roadmap"]),
        "{{NAV_START}}": esc(data["nav"]["start"]),
        "{{NAV_DOCS}}": esc(data["nav"]["docs"]),
        "{{NAV_DOCS_URL}}": esc(data["links"]["docs"]),
        "{{NAV_GITHUB}}": esc(data["nav"]["github"]),
        "{{NAV_GITHUB_URL}}": esc(data["repo"]["github_url"]),
        "{{NAV_MENU_LABEL}}": esc(data["nav"]["menu_label"]),
        "{{THEME_TOGGLE_LABEL}}": esc(data["nav"]["theme_label"]),
        "{{HERO_EYEBROW}}": esc(data["hero"]["eyebrow"]),
        "{{HERO_TITLE_LINE1}}": esc(data["hero"]["title_line1"]),
        "{{HERO_TITLE_LINE2}}": esc(data["hero"]["title_line2"]),
        "{{HERO_DESC}}": esc(data["hero"]["desc"]),
        "{{HERO_CTA_PRIMARY}}": esc(data["hero"]["cta_primary"]),
        "{{HERO_CTA_SECONDARY}}": esc(data["hero"]["cta_secondary"]),
        "{{HERO_META_VERSION}}": esc(data["repo"]["version"]),
        "{{HERO_META_DOCS}}": esc(data["hero"]["meta_docs"]),
        "{{HERO_META_LICENSE}}": esc(data["hero"]["meta_license"]),
        "{{HERO_META_NOTE}}": esc(data["hero"]["meta_note"]),
        "{{HERO_IMG_SRC}}": esc(f"../assets/{data['hero']['image']}"),
        "{{HERO_IMG_ALT}}": esc(data["hero"]["image_alt"]),
        "{{RELEASES_URL}}": esc(data["links"].get("release_latest") or data["links"]["releases"]),
        "{{LICENSE_URL}}": esc(data["links"]["license"]),
        "{{WHY_EYEBROW}}": esc(data["why"]["eyebrow"]),
        "{{WHY_TITLE}}": esc(data["why"]["title"]),
        "{{WHY_LEAD}}": esc(data["why"]["lead"]),
        "{{WHY_WITHOUT_TAG}}": esc(data["why"]["without_tag"]),
        "{{WHY_WITHOUT_TITLE}}": esc(data["why"]["without_title"]),
        "{{WHY_WITHOUT_LIST}}": render_why_list(data["why"]["without_items"], "−"),
        "{{WHY_WITH_TAG}}": esc(data["why"]["with_tag"]),
        "{{WHY_WITH_TITLE}}": esc(data["why"]["with_title"]),
        "{{WHY_WITH_LIST}}": render_why_list(data["why"]["with_items"], "✓"),
        "{{WHY_IMG_ALT}}": esc(data["why"]["image_alt"]),
        "{{WHY_IMG_CAPTION}}": esc(data["why"]["image_caption"]),
        "{{CASE_EYEBROW}}": esc(data["cases"]["eyebrow"]),
        "{{CASE_TITLE}}": esc(data["cases"]["title"]),
        "{{CASE_LEAD}}": esc(data["cases"]["lead"]),
        "{{CASE_NOTICE}}": esc(data["cases"]["notice"]),
        "{{CASE_STEPPER_LABEL}}": esc(data["cases"]["stepper_label"]),
        "{{STEP_1}}": esc(data["cases"]["steps"][0]),
        "{{STEP_2}}": esc(data["cases"]["steps"][1]),
        "{{STEP_3}}": esc(data["cases"]["steps"][2]),
        "{{STEP_4}}": esc(data["cases"]["steps"][3]),
        "{{STEP_5}}": esc(data["cases"]["steps"][4]),
        "{{STEP_6}}": esc(data["cases"]["steps"][5]),
        "{{CASE_DOMAIN_TABS}}": render_case_tabs(cases, default_case["id"]),
        "{{CASE_COND_LABEL}}": esc(data["cases"]["ui"]["condition_prompt"]),
        "{{CASE_COND_BUTTONS}}": render_condition_buttons(default_case, default_opt_idx),
        "{{CASE_QUESTION}}": case_init["question"],
        "{{CASE_HISTORY_BADGE}}": case_init["history_badge"],
        "{{CASE_HISTORY_SUMMARY}}": case_init["history_summary"],
        "{{CASE_BADGE_CLASS}}": case_init["badge_class"],
        "{{CASE_VERDICT_TAG}}": case_init["verdict_tag"],
        "{{CASE_HEADLINE}}": case_init["headline"],
        "{{CASE_ANALYSIS}}": case_init["analysis"],
        "{{CASE_ACTION_LABEL}}": case_init["action_label"],
        "{{CASE_ACTION}}": case_init["action"],
        "{{CASE_DIFFS_HTML}}": case_init["diffs_html"],
        "{{CASE_NOTES_HTML}}": case_init["notes_html"],
        "{{CASE_OPEN_Q_LABEL}}": case_init["open_question_label"],
        "{{CASE_OPEN_Q}}": case_init["open_question"],
        "{{CASE_SAVE_BTN}}": esc(data["cases"]["ui"]["save_btn"]),
        "{{CASE_RESET_BTN}}": esc(data["cases"]["ui"]["reset_btn"]),
        "{{CASE_RESUME_TITLE}}": esc(data["cases"]["ui"]["resume_title"]),
        "{{CASE_RESUME_SUB}}": esc(data["cases"]["ui"]["resume_sub"]),
        "{{CASE_MEDIA_SWITCH_LABEL}}": esc(data["cases"]["ui"]["media_switch_label"]),
        "{{CASE_MEDIA_ILLUST_BTN}}": esc(data["cases"]["ui"]["media_illust_btn"]),
        "{{CASE_MEDIA_COMIC_BTN}}": esc(data["cases"]["ui"]["media_comic_btn"]),
        "{{CASE_EVIDENCE_ALT}}": esc(data["cases"]["evidence_alt"]),
        "{{CASE_EVIDENCE_CAPTION}}": esc(data["cases"]["ui"]["evidence_caption"]),
        "{{CASE_COMIC_SRC}}": esc(f"../assets/{data['cases']['comic_image']}"),
        "{{CASE_COMIC_ALT}}": esc(data["cases"]["comic_alt"]),
        "{{CASE_PRINCIPLE}}": esc(data["cases"]["principle"]),
        "{{CASE_EVIDENCE_HEADING}}": esc(data["cases"]["ui"]["evidence_heading"]),
        "{{CASE_DIFF_HEADING}}": esc(data["cases"]["ui"]["diff_heading"]),
        "{{HOW_EYEBROW}}": esc(data["progressive"]["eyebrow"]),
        "{{HOW_TITLE}}": esc(data["progressive"]["title"]),
        "{{HOW_LEAD}}": esc(data["progressive"]["lead"]),
        "{{HOW_STEPS}}": render_progressive_steps(data["progressive"]["steps"]),
        "{{HOW_LOCAL_TAG}}": esc(data["progressive"]["local_tag"]),
        "{{HOW_LOCAL_TITLE}}": esc(data["progressive"]["local_title"]),
        "{{HOW_LOCAL_LIST}}": render_string_list(data["progressive"]["local_items"]),
        "{{HOW_AI_TAG}}": esc(data["progressive"]["ai_tag"]),
        "{{HOW_AI_TITLE}}": esc(data["progressive"]["ai_title"]),
        "{{HOW_AI_LIST}}": render_string_list(data["progressive"]["ai_items"]),
        "{{HOW_BOUNDARY_NOTE}}": esc(data["progressive"]["boundary_note"]),
        "{{OWN_EYEBROW}}": esc(data["ownership"]["eyebrow"]),
        "{{OWN_TITLE}}": esc(data["ownership"]["title"]),
        "{{OWN_LEAD}}": esc(data["ownership"]["lead"]),
        "{{OWN_FLOW_SOURCES}}": esc(data["ownership"]["flow_sources"]),
        "{{OWN_FLOW_STORE}}": esc(data["ownership"]["flow_store"]),
        "{{OWN_FLOW_AGENTS}}": esc(data["ownership"]["flow_agents"]),
        "{{OWN_IMG_SRC}}": esc(f"../assets/{data['ownership']['image']}"),
        "{{OWN_IMG_ALT}}": esc(data["ownership"]["image_alt"]),
        "{{OWN_IMG_CAPTION}}": esc(data["ownership"]["image_caption"]),
        "{{OWN_POINTS}}": "".join(
            f'<li><strong>{esc(p["title"])}</strong><span>{esc(p["desc"])}</span></li>'
            for p in data["ownership"]["points"]
        ),
        "{{OWN_PRIVACY_NOTE}}": esc(data["ownership"]["privacy_note"]),
        "{{OWN_TRY_HANDOFF_LINK}}": esc(data["ownership"]["try_handoff_link"]),
        "{{CMP_EYEBROW}}": esc(data["comparison"]["eyebrow"]),
        "{{CMP_TITLE}}": esc(data["comparison"]["title"]),
        "{{CMP_LEAD}}": esc(data["comparison"]["lead"]),
        "{{CMP_COL_DIM}}": esc(data["comparison"]["col_dim"]),
        "{{CMP_COL_GENERAL}}": esc(data["comparison"]["col_general"]),
        "{{CMP_COL_LINDY}}": esc(data["comparison"]["col_lindy"]),
        "{{CMP_ROWS}}": render_comparison_rows(
            [
                {**r, "general_label": data["comparison"]["col_general"], "lindy_label": data["comparison"]["col_lindy"]}
                for r in data["comparison"]["rows"]
            ]
        ),
        "{{CMP_FOOTNOTE}}": esc(data["comparison"]["footnote"]),
        "{{FO_EYEBROW}}": "功能全景" if data["lang"].startswith("zh") else "Feature Overview",
        "{{FO_TITLE}}": "开箱即用，按需增强" if data["lang"].startswith("zh") else "Ready out of the box. Optional when you grow.",
        "{{FO_LEAD}}": (
            "一屏了解全部内置与可选能力。所有可选扩展均默认关闭，基础功能开箱即用。"
            if data["lang"].startswith("zh")
            else "See every built-in and optional capability at a glance. All optional helpers default off; core knowledge tools work out of the box."
        ),
        "{{FO_CARDS}}": render_feature_overview(data["lang"]),
        "{{FO_DOC_URL}}": (
            "https://github.com/EllisMorrow/LindyAssistant/blob/main/docs/FEATURE-OVERVIEW.zh-CN.md"
            if data["lang"].startswith("zh")
            else "https://github.com/EllisMorrow/LindyAssistant/blob/main/docs/FEATURE-OVERVIEW.md"
        ),
        "{{FO_DOC_LABEL}}": "查看完整功能全景文档" if data["lang"].startswith("zh") else "Read full Feature Overview",
        "{{CAP_EYEBROW}}": esc(data["capabilities"]["eyebrow"]),
        "{{CAP_TITLE}}": esc(data["capabilities"]["title"]),
        "{{CAP_LEAD}}": esc(data["capabilities"]["lead"]),
        "{{CAP_GROUPS}}": render_capabilities(data["capabilities"]["groups"]),
        "{{CAP_BOUNDARY_TITLE}}": esc(data["capabilities"]["boundary_title"]),
        "{{CAP_BOUNDARY_LIST}}": render_string_list(data["capabilities"]["boundary_items"]),
        "{{ROAD_EYEBROW}}": esc(data["roadmap"]["eyebrow"]),
        "{{ROAD_TITLE}}": esc(data["roadmap"]["title"]),
        "{{ROAD_LEAD}}": esc(data["roadmap"]["lead"]),
        "{{ROAD_NOTE}}": esc(data["roadmap"]["note"]),
        "{{ROAD_ITEMS}}": render_roadmap(data["roadmap"]["levels"]),
        "{{ROAD_LINK_LABEL}}": esc(data["roadmap"]["link_label"]),
        "{{ROAD_LINK_URL}}": esc(data["links"]["roadmap"]),
        "{{START_EYEBROW}}": esc(data["quickstart"]["eyebrow"]),
        "{{START_TITLE}}": esc(data["quickstart"]["title"]),
        "{{START_LEAD}}": esc(data["quickstart"]["lead"]),
        "{{START_TAB_DEMO}}": esc(data["quickstart"]["tabs"]["demo"]),
        "{{START_TAB_INSTALL}}": esc(data["quickstart"]["tabs"]["install"]),
        "{{START_TAB_AI}}": esc(data["quickstart"]["tabs"]["ai"]),
        "{{START_DEMO_DESC}}": esc(data["quickstart"]["demo_desc"]),
        "{{START_DEMO_CMD_WIN}}": esc(data["quickstart"]["commands"]["demo"]["win"]),
        "{{START_INSTALL_DESC}}": esc(data["quickstart"]["install_desc"]),
        "{{START_INSTALL_NOTE}}": esc(data["quickstart"]["install_note"]),
        "{{START_INSTALL_CMD_WIN}}": esc(data["quickstart"]["commands"]["install"]["win"]),
        "{{START_AI_TITLE}}": esc(data["quickstart"]["ai_title"]),
        "{{START_AI_DESC}}": esc(data["quickstart"]["ai_desc"]),
        "{{START_AI_PROMPT}}": esc(data["quickstart"]["ai_prompt"]),
        "{{START_PROMPTS_TITLE}}": esc(data["quickstart"]["prompts_title"]),
        "{{START_PROMPTS_LIST}}": render_string_list(data["quickstart"]["prompts_examples"]),
        "{{START_AI_BOUNDARY}}": esc(data["quickstart"]["ai_boundary"]),
        "{{START_OS_WIN}}": esc(data["quickstart"]["os_win"]),
        "{{START_OS_UNIX}}": esc(data["quickstart"]["os_unix"]),
        "{{START_COPY_CMD}}": esc(data["quickstart"]["copy_cmd"]),
        "{{START_COPY_PROMPT}}": esc(data["quickstart"]["copy_prompt"]),
        "{{START_LINK_INSTALL}}": esc(data["quickstart"]["links"]["install"]),
        "{{START_LINK_INSTALL_URL}}": esc(data["links"]["install"]),
        "{{START_LINK_AGENT}}": esc(data["quickstart"]["links"]["agent_setup"]),
        "{{START_LINK_AGENT_URL}}": esc(data["links"]["agent_setup"]),
        "{{START_LINK_PROMPTS}}": esc(data["quickstart"]["links"]["prompts"]),
        "{{START_LINK_PROMPTS_URL}}": esc(data["links"]["prompts"]),
        "{{START_LINK_SOURCE}}": esc(data["quickstart"]["links"]["source"]),
        "{{START_LINK_SOURCE_URL}}": esc(data["repo"]["github_url"]),
        "{{START_LINK_RELEASE}}": esc(data["quickstart"]["links"]["release"]),
        "{{START_LINK_RELEASE_URL}}": esc(data["links"].get("release_latest") or data["links"]["releases"]),
        "{{FAQ_EYEBROW}}": esc(data["faq"]["eyebrow"]),
        "{{FAQ_TITLE}}": esc(data["faq"]["title"]),
        "{{FAQ_ITEMS}}": render_faqs(data["faq"]["items"]),
        "{{FOOTER_TAGLINE}}": esc(data["footer"]["tagline"]),
        "{{FOOTER_LICENSE}}": esc(data["footer"]["license"]),
        "{{FOOTER_LINKS_COL1_TITLE}}": esc(data["footer"]["col1_title"]),
        "{{FOOTER_LINKS_COL1}}": render_footer_links(data["footer"]["col1"]),
        "{{FOOTER_LINKS_COL2_TITLE}}": esc(data["footer"]["col2_title"]),
        "{{FOOTER_LINKS_COL2}}": render_footer_links(data["footer"]["col2"]),
        "{{FOOTER_HONEST_NOTE}}": esc(data["footer"]["honest_note"]),
        "{{FOOTER_LANG_SWITCH}}": esc(data["nav"]["lang_switch"]),
        "{{YEAR}}": "2026",
    }

    rendered = template
    for key, val in replacements.items():
        rendered = rendered.replace(key, val)
    if "{{" in rendered:
        import re
        leftover = sorted(set(re.findall(r"\{\{[A-Z0-9_]+\}\}", rendered)))
        if leftover:
            raise RuntimeError(f"Unreplaced placeholders in {lang}: {leftover}")
    return rendered


def render_root_redirect() -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Lindy Assistant — Let your AI learn from your expertise</title>
  <meta name="description" content="Open-source, local-first personal knowledge and long-term memory for AI agents. Build a personal specialist grounded in your notes.">
  <link rel="canonical" href="{CANONICAL_BASE}/en/">
  <link rel="alternate" hreflang="en" href="{CANONICAL_BASE}/en/">
  <link rel="alternate" hreflang="zh-CN" href="{CANONICAL_BASE}/zh-CN/">
  <link rel="alternate" hreflang="x-default" href="{CANONICAL_BASE}/en/">
  <link rel="icon" type="image/svg+xml" href="./assets/favicon.svg">
  <meta property="og:type" content="website">
  <meta property="og:title" content="Lindy Assistant — Let your AI learn from your expertise">
  <meta property="og:description" content="Open-source, local-first personal knowledge and long-term memory for AI agents. Switch AI agents and keep your knowledge.">
  <meta property="og:url" content="{CANONICAL_BASE}/">
  <meta property="og:image" content="{CANONICAL_BASE}/assets/og-en.jpg">
  <meta property="og:image:width" content="1280">
  <meta property="og:image:height" content="640">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="Lindy Assistant — Let your AI learn from your expertise">
  <meta name="twitter:description" content="Open-source, local-first personal knowledge and long-term memory for AI agents.">
  <meta name="twitter:image" content="{CANONICAL_BASE}/assets/og-en.jpg">
  <meta name="theme-color" content="#FFFEF9">
  <script>
    (function () {{
      try {{
        var saved = localStorage.getItem('lindy-lang');
        var target = (saved === 'zh-CN' || saved === 'en') ? saved : '';
        if (!target) {{
          var nav = (navigator.languages && navigator.languages[0]) || navigator.language || 'en';
          target = /^zh/i.test(nav) ? 'zh-CN' : 'en';
        }}
        window.location.replace('./' + target + '/' + window.location.hash);
      }} catch (e) {{
        window.location.replace('./en/' + window.location.hash);
      }}
    }})();
  </script>
  <style>
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      background: #FFFEF9;
      color: #102043;
      font: 16px/1.6 system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
      padding: 24px;
      text-align: center;
    }}
    .card {{
      max-width: 460px;
      padding: 36px 32px;
      border-radius: 24px;
      border: 1.5px solid #DCE5DF;
      background: #FFFFFF;
      box-shadow: 0 12px 32px rgba(16, 32, 67, 0.06);
    }}
    img {{ width: 56px; height: 56px; margin-bottom: 12px; }}
    h1 {{ margin: 0 0 8px; font-size: 26px; letter-spacing: -0.03em; }}
    p {{ margin: 0 0 24px; color: #4A5A75; font-size: 15px; }}
    .btns {{ display: flex; gap: 12px; justify-content: center; flex-wrap: wrap; }}
    a {{
      display: inline-block;
      padding: 11px 22px;
      border-radius: 12px;
      font-weight: 700;
      text-decoration: none;
      font-size: 15px;
    }}
    .primary {{ background: #102043; color: #FFFFFF; }}
    .secondary {{ background: #E7F7EF; color: #0B6A55; border: 1px solid #BFE5D2; }}
  </style>
</head>
<body>
  <main class="card">
    <img src="./assets/favicon.svg" alt="Lindy Assistant logo">
    <h1>Lindy Assistant · 林迪助手</h1>
    <p>Choose your language to explore the official site.<br>请选择浏览语言进入官方产品页。</p>
    <div class="btns">
      <a class="primary" href="./en/">English</a>
      <a class="secondary" href="./zh-CN/">简体中文</a>
    </div>
  </main>
</body>
</html>
"""


def render_404() -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Page not found · Lindy Assistant</title>
  <link rel="icon" type="image/svg+xml" href="{BASE_PATH}/assets/favicon.svg">
  <style>
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      background: #FFFEF9;
      color: #102043;
      font: 16px/1.6 system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
      padding: 24px;
      text-align: center;
    }}
    .card {{
      max-width: 480px;
      padding: 40px 32px;
      border-radius: 24px;
      border: 1.5px solid #DCE5DF;
      background: #FFFFFF;
    }}
    .code {{ font-size: 14px; font-weight: 800; color: #0B7A62; letter-spacing: 0.14em; }}
    h1 {{ margin: 8px 0 12px; font-size: 28px; letter-spacing: -0.03em; }}
    p {{ margin: 0 0 24px; color: #4A5A75; }}
    .btns {{ display: flex; gap: 12px; justify-content: center; flex-wrap: wrap; }}
    a {{ padding: 11px 20px; border-radius: 12px; font-weight: 700; text-decoration: none; font-size: 14px; }}
    .p {{ background: #102043; color: #FFF; }}
    .s {{ background: #E7F7EF; color: #0B6A55; }}
    .o {{ border: 1px solid #C8D4CE; color: #102043; }}
  </style>
</head>
<body>
  <main class="card">
    <div class="code">404 · PAPER PLANE OFF COURSE</div>
    <h1>Page not found / 页面未找到</h1>
    <p>That page doesn't exist in this static site. Head back to the English or Chinese home page.</p>
    <div class="btns">
      <a class="p" href="{BASE_PATH}/en/">English Home</a>
      <a class="s" href="{BASE_PATH}/zh-CN/">中文首页</a>
      <a class="o" href="https://github.com/EllisMorrow/LindyAssistant">GitHub ↗</a>
    </div>
  </main>
</body>
</html>
"""


def render_sitemap() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <url>
    <loc>{CANONICAL_BASE}/</loc>
    <xhtml:link rel="alternate" hreflang="en" href="{CANONICAL_BASE}/en/"/>
    <xhtml:link rel="alternate" hreflang="zh-CN" href="{CANONICAL_BASE}/zh-CN/"/>
    <xhtml:link rel="alternate" hreflang="x-default" href="{CANONICAL_BASE}/en/"/>
  </url>
  <url>
    <loc>{CANONICAL_BASE}/en/</loc>
    <xhtml:link rel="alternate" hreflang="en" href="{CANONICAL_BASE}/en/"/>
    <xhtml:link rel="alternate" hreflang="zh-CN" href="{CANONICAL_BASE}/zh-CN/"/>
    <xhtml:link rel="alternate" hreflang="x-default" href="{CANONICAL_BASE}/en/"/>
    <priority>1.0</priority>
  </url>
  <url>
    <loc>{CANONICAL_BASE}/zh-CN/</loc>
    <xhtml:link rel="alternate" hreflang="en" href="{CANONICAL_BASE}/en/"/>
    <xhtml:link rel="alternate" hreflang="zh-CN" href="{CANONICAL_BASE}/zh-CN/"/>
    <xhtml:link rel="alternate" hreflang="x-default" href="{CANONICAL_BASE}/en/"/>
    <priority>1.0</priority>
  </url>
</urlset>
"""


def render_robots() -> str:
    return f"""User-agent: *
Allow: /

Sitemap: {CANONICAL_BASE}/sitemap.xml
"""


def build() -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    template = (SRC / "template.html").read_text(encoding="utf-8")

    # Static assets
    shutil.copytree(ASSETS_SRC, DIST / "assets")
    shutil.copy2(SRC / "styles.css", DIST / "assets" / "styles.css")
    shutil.copy2(SRC / "app.js", DIST / "assets" / "app.js")

    # Load & verify locale packs match the latest published Git release tag
    locale_packs = {
        locale: json.loads((CONTENT_DIR / f"{locale}.json").read_text(encoding="utf-8"))
        for locale in ("en", "zh-CN")
    }
    verified_ver = _verify_release_version_consistency(locale_packs)

    # Localized pages
    for locale, data in locale_packs.items():
        out_dir = DIST / locale
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.html").write_text(render_locale_page(template, data), encoding="utf-8")

    # Root redirect + SEO files + Pages .nojekyll
    (DIST / "index.html").write_text(render_root_redirect(), encoding="utf-8")
    (DIST / "404.html").write_text(render_404(), encoding="utf-8")
    (DIST / "sitemap.xml").write_text(render_sitemap(), encoding="utf-8")
    (DIST / "robots.txt").write_text(render_robots(), encoding="utf-8")
    (DIST / ".nojekyll").write_text("", encoding="utf-8")

    print(f"Built Lindy Assistant website ({verified_ver}) into {DIST}")


if __name__ == "__main__":
    try:
        build()
    except Exception as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
