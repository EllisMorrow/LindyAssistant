"""Lightweight Python stdlib internationalization (`en` default, `zh-CN` preserved).

Design rules:
- NEVER alters JSON API machine field names, enum values, knowledge IDs, or error codes.
- NEVER translates or modifies user notes, titles, content, conditions, or exceptions.
- Auto-detects from: explicit override -> `LINDY_LANG` -> POSIX locale vars -> Windows UI language -> `en`.
"""
from __future__ import annotations

import locale
import os
from typing import Any

SUPPORTED_LANGS = ("en", "zh-CN")
DEFAULT_LANG = "en"


def normalize_lang(value: str | None) -> str | None:
    if not value:
        return None
    low = str(value).strip().lower().replace("_", "-")
    if low in ("en", "en-us", "en-gb", "english"):
        return "en"
    if low in ("zh", "zh-cn", "zh-hans", "zh-sg", "chinese"):
        return "zh-CN"
    if low.startswith("zh"):
        return "zh-CN"
    if low.startswith("en"):
        return "en"
    return None


def detect_lang(explicit: str | None = None) -> str:
    """Resolve effective UI language (`'en'` or `'zh-CN'`)."""
    norm = normalize_lang(explicit)
    if norm:
        return norm
    env_lang = normalize_lang(os.environ.get("LINDY_LANG"))
    if env_lang:
        return env_lang
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        loc_val = os.environ.get(env_key, "")
        if loc_val and loc_val.upper() not in ("C", "POSIX", "C.UTF-8"):
            n = normalize_lang(loc_val.split(".")[0])
            if n:
                return n
    if os.name == "nt":
        try:
            import ctypes
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            # Primary language ID 0x04 == Chinese
            if (int(lang_id) & 0x3FF) == 0x04:
                return "zh-CN"
        except Exception:
            pass
    try:
        cur_loc, _ = locale.getlocale()
        n = normalize_lang(cur_loc)
        if n:
            return n
    except Exception:
        pass
    return DEFAULT_LANG


_MESSAGES: dict[str, dict[str, str]] = {
    "semantic_install_prompt": {
        "en": (
            "Lindy Assistant is ready in basic keyword mode. Optionally install the offline "
            "semantic model ({model_id} INT8 ONNX, ~{model_dec_mb} MB / {model_mb} MiB, plus "
            "~{deps_mb} MiB isolated runtime deps; ~{total_mb} MiB total) to improve paraphrased, "
            "colloquial, and cross-lingual recall. Download now? You can also keep using basic mode."
        ),
        "zh-CN": (
            "林迪助手已正常启用。当前使用基础检索模式，可以选择安装约 {model_dec_mb} MB（{model_mb} MiB）"
            "的本地离线语义模型（{model_id} INT8 ONNX，另需约 {deps_mb} MiB 隔离运行依赖，"
            "合计约 {total_mb} MiB），增强模糊表达、口语及跨语言检索。是否现在下载？也可以直接继续使用。"
        ),
    },
    "runtime_note_isolated": {
        "en": "Host Python has no ML deps (expected); using isolated runtime_python.",
        "zh-CN": "宿主 Python 未安装 ML 依赖（属正常情况）；正在使用隔离运行环境 runtime_python。",
    },
    "download_approval_hint": {
        "en": "Pass --approve-download only after user confirms model name, size, and source.",
        "zh-CN": "请先向用户说明模型名称、体积和来源并获得明确同意后，再传入 --approve-download。",
    },
    "cli_description": {
        "en": "Lindy Assistant — local-first personal knowledge and memory CLI companion for AI agents.",
        "zh-CN": "林迪助手 — 面向 AI Agent 的本地优先个人长期知识与经验助手 CLI。",
    },
}


def t(key: str, lang: str | None = None, **kwargs: Any) -> str:
    """Lookup localized message string, falling back cleanly to English."""
    eff = detect_lang(lang)
    entry = _MESSAGES.get(key)
    if not entry:
        return key
    tmpl = entry.get(eff) or entry.get("en") or key
    return tmpl.format(**kwargs) if kwargs else tmpl
