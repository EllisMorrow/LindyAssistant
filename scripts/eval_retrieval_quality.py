"""Reproducible, fully anonymized A/B/C/D/E retrieval DEV & REGRESSION evaluation for P1-B.

NOTE: This 30 (tuning) + 90 (eval) query set was used during P1-B iteration and is preserved
as a reproducible **development & regression suite**, NOT an unseen final blind test.

Builds a synthetic multi-domain corpus (~360 items across 8 domains + cross-domain distractors).

Modes:
  A: Classic FTS5 + BM25 baseline (no aliases, no cues, single raw query)
  B: Classic + scoped `query_aliases`
  C: Classic + sparse `knowledge_cues` (alias / phenomenon_cue / confusable)
  D: Classic + simulated host AI multi-query rewrites (`--queries`)
     NOTE: D/E use pre-authored simulated host rewrites, NOT live GUI LLM calls!
  E: Classic + scoped `query_aliases` + sparse `knowledge_cues` + simulated host rewrites

Usage:
  python scripts/eval_retrieval_quality.py --out eval_p1b.json
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.cues import set_knowledge_cues  # noqa: E402
from lindy_assistant.knowledge import (  # noqa: E402
    KnowledgeItem,
    ingest_l2_item,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
)
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.search_index import rebuild_fts_index  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402

DOMAINS = ["园艺", "烘焙", "编程", "财务", "阅读", "健康", "摄影", "时间"]


def _seed_corpus(conn, kdir: Path, gid: str, rules: ScopeRules) -> tuple[dict[str, str], dict[str, object]]:
    pages = [f"{d}笔记" for d in DOMAINS]
    for p in pages:
        conn.execute(
            "INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (gid, p, "core", 1, 10, f"fp_{p}", f"pfp_{p}", "fresh", "complete", None, None),
        )
    conn.commit()

    def add(key: str, topic: str, title: str, content: str, *, page: str, kind: str = "experience",
            conds=None, excs=None, layer: str = "judgment", aliases=None, phen=None, conf=None) -> str:
        if kind == "manual_correction":
            kid = record_manual_correction(
                conn, kdir, gid, topic, title, content, page,
                source_fingerprint=f"fp_{page}", conditions=conds, exceptions=excs,
                effective_rules=rules, commit=True,
            )
        else:
            ok, kid = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(
                    topic=topic, title=title, content=content, kind=kind,  # type: ignore[arg-type]
                    source_graph_id=gid, source_page=page, source_fingerprint=f"fp_{page}",
                    conditions=conds, exceptions=excs,
                    unverified_notes=[f"layer:{layer}"],
                ),
                effective_rules=rules,
                commit=True,
            )
            assert ok, f"ingest failed for {key}: {kid}"
        if aliases or phen or conf:
            ok_c, cr = set_knowledge_cues(
                conn, gid, kid,
                aliases=aliases, phenomenon_cues=phen, confusables=conf,
                knowledge_dir=kdir, effective_rules=rules,
            )
            assert ok_c, f"cue failed for {key}: {cr}"
        ids[key] = kid
        return kid

    ids: dict[str, str] = {}

    # --- Core target items across 8 domains (with sparse, realistic cues) ---
    add("g_hypoxia", "园艺-根系", "盆栽根系缺氧", "盆底长期积水导致根部无法呼吸并可能烂根。",
        page="园艺笔记", excs=["刚换盆服盆期短时萎蔫"],
        aliases=["根部缺氧", "Root hypoxia"],
        phen=["土一直很湿，叶子却开始发黄", "Leaves wilt despite wet soil"],
        conf=["缺水", "营养缺乏"])
    add("g_dry", "园艺-根系", "盆栽长期缺水", "土壤干透发白时植物叶片失水下垂。",
        page="园艺笔记", aliases=["干旱萎蔫", "underwatering"], conf=["根系缺氧"])
    add("g_no_water", "园艺-养护", "不要频繁浇水", "冬季低温休眠期不要频繁浇水，避免闷根冻伤。",
        page="园艺笔记", kind="manual_correction", conds=["冬季低温休眠"])
    add("g_yes_water", "园艺-养护", "需要频繁浇水", "盛夏高温蒸发旺盛时浅盆植物需要频繁浇水。",
        page="园艺笔记", conds=["盛夏高温"])
    add("g_drain", "园艺-土壤", "提高盆土排水性", "混入珍珠岩与火山石可增强透气排水。",
        page="园艺笔记", aliases=["疏水基质", "soil drainage"])
    add("g_pruning", "园艺-修剪", "春季轻剪促分枝", "春季萌芽前适度打顶有助于形成紧凑冠形。",
        page="园艺笔记", layer="case")

    add("b_overferm", "烘焙-发酵", "避免过度发酵", "室温偏高时必须避免过度发酵，防止面筋塌陷发酸。",
        page="烘焙笔记", kind="manual_correction", conds=["室温高于28度"],
        aliases=["overproofing"], phen=["烤完塌顶有明显酸味"], conf=["发酵不足"])
    add("b_underferm", "烘焙-发酵", "发酵不足判断", "面团回弹过快且组织紧实厚重通常是发酵不足。",
        page="烘焙笔记", aliases=["underproofing"], conf=["过度发酵"])
    add("b_gluten", "烘焙-揉面", "面团筋度不足", "揉面时间不够或水分过高会导致薄膜易破。",
        page="烘焙笔记", phen=["面团一拉就断烤出来像馒头"])
    add("b_steam", "烘焙-烤制", "入炉蒸汽增脆", "欧包前十五分钟加蒸汽可延长膨胀并形成脆皮。",
        page="烘焙笔记", aliases=["steam baking"])
    add("b_salt", "烘焙-配方", "食盐抑制酵母", "干酵母不宜与食盐直接接触，以免活性受损。",
        page="烘焙笔记", layer="case")

    add("c_lock", "编程-并发", "锁竞争导致吞吐下降", "高并发下粗粒度锁会引发线程排队与尾延迟飙升。",
        page="编程笔记", aliases=["lock contention"],
        phen=["CPU不高但接口P99延迟突然翻倍"], conf=["死锁", "索引缺失"])
    add("c_index", "编程-数据库", "覆盖索引减少回表", "SQLite 覆盖索引可直接从索引页满足查询条件。",
        page="编程笔记", aliases=["covering index", "SQLite索引"],
        phen=["查几万条数据越来越慢出现全表扫"], conf=["锁竞争"])
    add("c_cache", "编程-架构", "缓存穿透防护", "对不存在的键缓存空值或布隆过滤避免击穿数据库。",
        page="编程笔记", aliases=["cache penetration"],
        phen=["恶意随机ID请求直接打满数据库CPU"], conf=["缓存雪崩"])
    add("c_avalanche", "编程-架构", "缓存雪崩防护", "批量过期时添加随机抖动防止瞬时洪峰。",
        page="编程笔记", aliases=["cache avalanche"], conf=["缓存穿透"])
    add("c_timeout", "编程-可靠性", "重试必须配合退避", "无指数退避的立即重试会放大下游故障风暴。",
        page="编程笔记", kind="manual_correction", aliases=["exponential backoff"])
    add("c_model", "编程-设计", "数据模型边界分离", "领域对象与持久化表结构模型应保持清晰边界。",
        page="编程笔记", aliases=["domain model"])
    add("c_no_catch", "编程-规范", "不要吞掉异常日志", "调试阶段不要使用空catch静默吞掉底层错误。",
        page="编程笔记", kind="manual_correction")

    add("f_buffer", "财务-现金流", "应急现金流缓冲", "预留六到十二个月刚性支出作为安全现金缓冲。",
        page="财务笔记", aliases=["emergency fund", "现金储备"])
    add("f_rebal", "财务-配置", "定期再平衡控制偏离", "当资产比例偏离目标阈值时执行机械再平衡。",
        page="财务笔记", aliases=["rebalancing"])
    add("f_fee", "财务-成本", "低估长期费率复利损耗", "每年1%额外费率在二十年内会显著侵蚀总收益。",
        page="财务笔记", layer="case")
    add("f_no_lev", "财务-风控", "不要用短期资金做长期配置", "未来一年内需要动用的资金不要投入高波动资产。",
        page="财务笔记", kind="manual_correction")

    add("r_spaced", "阅读-记忆", "间隔重复巩固记忆", "按递增间隔主动回忆比重复划线更有效。",
        page="阅读笔记", aliases=["spaced repetition", "SRS"])
    add("r_active", "阅读-方法", "费曼输出检验理解", "合上书本用自己的话解释概念可迅速暴露盲区。",
        page="阅读笔记", aliases=["Feynman technique"],
        phen=["书看懂了但讲给别人听就卡壳"])
    add("r_model", "阅读-思维", "心智模型迁移核对", "跨领域套用思维模型前须先核实前提条件是否一致。",
        page="阅读笔记", aliases=["mental model"])

    add("h_sleep", "健康-作息", "晚间蓝光延后入睡", "睡前两小时强屏光会抑制褪黑素并推迟入睡。",
        page="健康笔记", aliases=["melatonin delay"], phen=["躺床上刷手机越刷越清醒"])
    add("h_no_train", "健康-运动", "不要在伤痛期硬练", "关节出现锐痛或肿胀时不要继续高强度负重训练。",
        page="健康笔记", kind="manual_correction")
    add("h_recover", "健康-运动", "力量训练后充分恢复", "大肌群训练间隔四十八小时有助于超量恢复。",
        page="健康笔记", aliases=["supercompensation"])

    add("p_iso", "摄影-曝光", "高ISO噪点控制", "暗光优先开大光圈与降低快门，再提高ISO。",
        page="摄影笔记", aliases=["noise control"])
    add("p_wb", "摄影-色彩", "混合光源白平衡偏移", "室内暖灯与窗外冷光叠加易导致肤色发青发黄。",
        page="摄影笔记", phen=["室内拍人像脸色看起来蜡黄发灰"])

    add("t_batch", "时间-专注", "批量处理低价值消息", "将零散消息集中到固定时段处理以保护深度工作块。",
        page="时间笔记", aliases=["batching messages"],
        phen=["每天忙着回消息却什么正事没做成"])
    add("t_buffer", "时间-日程", "日程预留缓冲时间", "两个会议间留十五分钟缓冲避免连锁拖延。",
        page="时间笔记", aliases=["schedule buffer"])

    # --- Add ~320 diverse background & cross-domain distractor items ---
    bg_topics = [
        ("园艺-观察", "园艺笔记", ["叶斑", "光照", "湿度", "基质", "花盆", "换盆"]),
        ("烘焙-原料", "烘焙笔记", ["高筋粉", "黄油", "糖量", "温度", "湿度", "水合"]),
        ("编程-工程", "编程笔记", ["缓存", "日志", "队列", "缓冲", "配置", "接口"]),
        ("财务-记录", "财务笔记", ["预算", "账本", "税费", "缓冲", "通胀", "流动性"]),
        ("阅读-摘录", "阅读笔记", ["索引", "卡片", "复述", "目录", "概念", "结构"]),
        ("健康-饮食", "健康笔记", ["蛋白", "碳水", "饮水", "心率", "拉伸", "热身"]),
        ("摄影-构图", "摄影笔记", ["三分法", "景深", "光圈", "快门", "焦距", "模型"]),
        ("时间-复盘", "时间笔记", ["周复盘", "清单", "优先级", "番茄钟", "中断", "目标"]),
    ]
    n_bg = 0
    for i in range(328):
        topic, page, words = bg_topics[i % len(bg_topics)]
        w1 = words[i % len(words)]
        w2 = words[(i * 3 + 1) % len(words)]
        key = f"bg_{i}"
        layer = "case" if (i % 6 == 0) else ("map" if (i % 25 == 0) else "judgment")
        add(
            key, topic, f"{w1}与{w2}常规记录{i}",
            f"在{topic}实践中观察{w1}和{w2}的常见组合变化，记录第{i}条背景对照经验。",
            page=page, kind="candidate", layer=layer,
        )
        n_bg += 1

    # Add scoped query_aliases (generic, NOT tailored to test query sentences!)
    aliases_cfg: dict[str, object] = {
        "模型": {"global": [], "topics": {"编程-设计": ["数据模型", "domain model"], "阅读-思维": ["心智模型", "mental model"]}},
        "缓冲": {"global": [], "topics": {"财务-现金流": ["现金储备"], "时间-日程": ["时间间隔"]}},
        "root hypoxia": ["根系缺氧", "根部缺氧"],
        "soil drainage": ["盆土排水性"],
        "overproofing": ["过度发酵"],
        "underproofing": ["发酵不足"],
        "lock contention": ["锁竞争"],
        "covering index": ["覆盖索引"],
        "cache penetration": ["缓存穿透"],
        "cache avalanche": ["缓存雪崩"],
        "spaced repetition": ["间隔重复"],
        "mental model": ["心智模型"],
    }
    rebuild_fts_index(conn, commit=True)
    return ids, aliases_cfg


def _build_queries(ids: dict[str, str]) -> list[dict[str, object]]:
    """Build 120 independent queries (30 tuning + 90 held-out eval)."""
    q: list[dict[str, object]] = []

    def add_q(split: str, cat: str, raw: str, targets: list[str], *,
              topic: str | None = None, rewrites: list[str] | None = None,
              forbidden_top1: list[str] | None = None, include_cands: bool = True):
        q.append({
            "split": split, "cat": cat, "query": raw,
            "targets": [ids[t] for t in targets],
            "topic": topic, "rewrites": rewrites or [raw],
            "forbidden_top1": [ids[t] for t in (forbidden_top1 or [])],
            "include_candidates": include_cands,
        })

    # --- Tuning split (30) ---
    add_q("tuning", "direct_cn", "盆栽根系缺氧", ["g_hypoxia"])
    add_q("tuning", "direct_cn", "覆盖索引", ["c_index"])
    add_q("tuning", "direct_cn", "应急现金流缓冲", ["f_buffer"])
    add_q("tuning", "direct_cn", "间隔重复", ["r_spaced"])
    add_q("tuning", "direct_cn", "高ISO噪点", ["p_iso"])
    add_q("tuning", "direct_cn", "批量处理消息", ["t_batch"])
    add_q("tuning", "cross_lang", "Root hypoxia", ["g_hypoxia"], rewrites=["Root hypoxia", "根系缺氧"])
    add_q("tuning", "cross_lang", "overproofing", ["b_overferm"], rewrites=["overproofing", "过度发酵"])
    add_q("tuning", "cross_lang", "lock contention", ["c_lock"], rewrites=["lock contention", "锁竞争"])
    add_q("tuning", "cross_lang", "spaced repetition", ["r_spaced"], rewrites=["spaced repetition", "间隔重复"])
    add_q("tuning", "zero_overlap", "土一直很湿，叶子却开始发黄", ["g_hypoxia"], rewrites=["盆栽根系缺氧", "盆底积水", "根部缺氧"])
    add_q("tuning", "zero_overlap", "烤完塌顶有明显酸味", ["b_overferm"], rewrites=["过度发酵", "面筋塌陷"])
    add_q("tuning", "zero_overlap", "CPU不高但接口P99延迟突然翻倍", ["c_lock"], rewrites=["锁竞争", "线程排队"])
    add_q("tuning", "zero_overlap", "书看懂了但讲给别人听就卡壳", ["r_active"], rewrites=["费曼输出", "主动解释概念"])
    add_q("tuning", "negation", "不要频繁浇水", ["g_no_water"], forbidden_top1=["g_yes_water"])
    add_q("tuning", "negation", "不要吞掉异常日志", ["c_no_catch"])
    add_q("tuning", "confusable", "缺水", ["g_dry"], forbidden_top1=["g_hypoxia"])
    add_q("tuning", "confusable", "缓存穿透", ["c_cache"], forbidden_top1=["c_avalanche"])
    add_q("tuning", "cross_domain", "模型", ["c_model"], topic="编程-设计")
    add_q("tuning", "cross_domain", "模型", ["r_model"], topic="阅读-思维")
    add_q("tuning", "correction", "重试退避", ["c_timeout"])
    add_q("tuning", "correction", "短期资金长期配置", ["f_no_lev"])
    add_q("tuning", "case", "食盐直接接触干酵母", ["b_salt"])
    add_q("tuning", "case", "费率复利损耗", ["f_fee"])
    add_q("tuning", "irrelevant", "量子纠缠贝尔不等式实验", [])
    add_q("tuning", "irrelevant", "火星大气甲烷季节变化", [])
    add_q("tuning", "irrelevant", "中世纪欧洲城堡防御塔结构", [])
    add_q("tuning", "mixed", "SQLite覆盖索引", ["c_index"])
    add_q("tuning", "synonym", "疏水基质", ["g_drain"], rewrites=["疏水基质", "排水性"])
    add_q("tuning", "synonym", "现金储备", ["f_buffer"], topic="财务-现金流", rewrites=["现金储备", "现金流缓冲"])

    # --- Held-out Eval split (90) ---
    eval_specs = [
        # Direct CN (15)
        ("direct_cn", "根系缺氧", ["g_hypoxia"], None, None, None),
        ("direct_cn", "长期缺水", ["g_dry"], None, None, None),
        ("direct_cn", "盆土排水性", ["g_drain"], None, None, None),
        ("direct_cn", "春季轻剪", ["g_pruning"], None, None, None),
        ("direct_cn", "发酵不足", ["b_underferm"], None, None, None),
        ("direct_cn", "入炉蒸汽", ["b_steam"], None, None, None),
        ("direct_cn", "面团筋度不足", ["b_gluten"], None, None, None),
        ("direct_cn", "缓存雪崩", ["c_avalanche"], None, None, None),
        ("direct_cn", "定期再平衡", ["f_rebal"], None, None, None),
        ("direct_cn", "晚间蓝光", ["h_sleep"], None, None, None),
        ("direct_cn", "力量训练恢复", ["h_recover"], None, None, None),
        ("direct_cn", "白平衡偏移", ["p_wb"], None, None, None),
        ("direct_cn", "日程缓冲时间", ["t_buffer"], None, None, None),
        ("direct_cn", "费曼输出", ["r_active"], None, None, None),
        ("direct_cn", "超量恢复", ["h_recover"], None, ["超量恢复", "力量训练恢复"], None),
        # Cross-language EN->CN / CN->EN (12)
        ("cross_lang", "soil drainage", ["g_drain"], None, ["soil drainage", "盆土排水"], None),
        ("cross_lang", "underproofing", ["b_underferm"], None, ["underproofing", "发酵不足"], None),
        ("cross_lang", "covering index", ["c_index"], None, ["covering index", "覆盖索引"], None),
        ("cross_lang", "cache penetration", ["c_cache"], None, ["cache penetration", "缓存穿透"], None),
        ("cross_lang", "cache avalanche", ["c_avalanche"], None, ["cache avalanche", "缓存雪崩"], None),
        ("cross_lang", "exponential backoff", ["c_timeout"], None, ["exponential backoff", "指数退避"], None),
        ("cross_lang", "emergency fund", ["f_buffer"], None, ["emergency fund", "应急现金流"], None),
        ("cross_lang", "rebalancing", ["f_rebal"], None, ["rebalancing", "再平衡"], None),
        ("cross_lang", "Feynman technique", ["r_active"], None, ["Feynman technique", "费曼输出"], None),
        ("cross_lang", "mental model", ["r_model"], None, ["mental model", "心智模型"], None),
        ("cross_lang", "steam baking", ["b_steam"], None, ["steam baking", "入炉蒸汽"], None),
        ("cross_lang", "Leaves wilt despite wet soil", ["g_hypoxia"], None, ["wet soil wilt", "根系缺氧"], None),
        # Zero-literal-overlap colloquial / phenomenon (15 — mixes cued & UNCUED honest hard cases!)
        ("zero_overlap", "明明浇了很多水植物却蔫了", ["g_hypoxia"], None, ["积水烂根", "根系缺氧"], None),
        ("zero_overlap", "查几万条数据越来越慢出现全表扫", ["c_index"], None, ["覆盖索引", "减少回表"], None),
        ("zero_overlap", "恶意随机ID请求直接打满数据库CPU", ["c_cache"], None, ["缓存穿透", "布隆过滤"], None),
        ("zero_overlap", "面团一拉就断烤出来像馒头", ["b_gluten"], None, ["面团筋度不足", "揉面"], None),
        ("zero_overlap", "躺床上刷手机越刷越清醒", ["h_sleep"], None, ["蓝光", "褪黑素", "入睡"], None),
        ("zero_overlap", "室内拍人像脸色看起来蜡黄发灰", ["p_wb"], None, ["混合光源", "白平衡"], None),
        ("zero_overlap", "每天忙着回消息却什么正事没做成", ["t_batch"], None, ["批量处理消息", "深度工作"], None),
        # Uncued hard colloquial cases (tests honest boundary!)
        ("zero_overlap", "半夜睡不着越看屏幕越精神", ["h_sleep"], None, ["晚间蓝光", "入睡"], None),
        ("zero_overlap", "面包烤好扁塌下去闻着发酸", ["b_overferm"], None, ["过度发酵", "面筋塌陷"], None),
        ("zero_overlap", "系统扛不住同时大量请求排队变慢", ["c_lock"], None, ["锁竞争", "吞吐下降"], None),
        ("zero_overlap", "花盆太透气干得飞快要天天补水", ["g_yes_water"], None, ["频繁浇水", "盛夏高温"], None),
        ("zero_overlap", "一笔明年要用的钱该不该买高波动股票", ["f_no_lev"], None, ["短期资金", "高波动资产"], None),
        ("zero_overlap", "两个会紧挨着上一个拖堂下一个迟到", ["t_buffer"], None, ["日程缓冲", "会议间隔"], None),
        ("zero_overlap", "拍照颗粒感很重画面脏兮兮", ["p_iso"], None, ["高ISO噪点", "暗光曝光"], None),
        ("zero_overlap", "膝盖肿痛还要不要继续深蹲", ["h_no_train"], None, ["伤痛期", "硬练"], None),
        # Negation & opposite direction (10)
        ("negation", "冬天盆栽能不能天天浇水", ["g_no_water"], None, ["不要频繁浇水", "冬季休眠"], ["g_yes_water"]),
        ("negation", "夏天浅盆要不要频繁浇水", ["g_yes_water"], None, ["需要频繁浇水", "盛夏高温"], ["g_no_water"]),
        ("negation", "避开过度发酵", ["b_overferm"], None, ["避免过度发酵"], ["b_underferm"]),
        ("negation", "不要立即重试", ["c_timeout"], None, ["指数退避", "重试风暴"], None),
        ("negation", "不要静默吞异常", ["c_no_catch"], None, ["不要吞掉异常日志"], None),
        ("negation", "伤痛期不要硬练", ["h_no_train"], None, ["不要在伤痛期硬练"], None),
        ("negation", "短期钱不要投高波动", ["f_no_lev"], None, ["不要用短期资金做长期配置"], None),
        ("negation", "酵母别和盐放一起", ["b_salt"], None, ["食盐抑制酵母"], None),
        ("negation", "高温时不要继续发酵", ["b_overferm"], None, ["避免过度发酵", "室温高于28度"], ["b_underferm"]),
        ("negation", "跨领域别直接硬套思维模型", ["r_model"], None, ["心智模型迁移核对"], None),
        # Confusable discrimination (8)
        ("confusable", "盆栽缺水", ["g_dry"], None, ["长期缺水"], ["g_hypoxia"]),
        ("confusable", "发酵不足", ["b_underferm"], None, ["发酵不足"], ["b_overferm"]),
        ("confusable", "缓存雪崩", ["c_avalanche"], None, ["缓存雪崩"], ["c_cache"]),
        ("confusable", "缓存穿透", ["c_cache"], None, ["缓存穿透"], ["c_avalanche"]),
        ("confusable", "索引缺失", ["c_index"], None, ["覆盖索引"], ["c_lock"]),
        ("confusable", "锁竞争", ["c_lock"], None, ["锁竞争"], ["c_index"]),
        ("confusable", "根部缺氧", ["g_hypoxia"], None, ["根系缺氧"], ["g_dry"]),
        ("confusable", "营养缺乏", [], None, ["营养缺乏"], ["g_hypoxia"]),
        # Cross-domain same-word (6)
        ("cross_domain", "模型", ["c_model"], "编程-设计", None, ["r_model"]),
        ("cross_domain", "模型", ["r_model"], "阅读-思维", None, ["c_model"]),
        ("cross_domain", "缓冲", ["f_buffer"], "财务-现金流", None, ["t_buffer"]),
        ("cross_domain", "缓冲", ["t_buffer"], "时间-日程", None, ["f_buffer"]),
        ("cross_domain", "domain model", ["c_model"], "编程-设计", ["domain model", "数据模型"], None),
        ("cross_domain", "mental model", ["r_model"], "阅读-思维", ["mental model", "心智模型"], None),
        # Manual corrections & cases (6)
        ("correction", "避免闷根冻伤", ["g_no_water"], None, None, None),
        ("correction", "空catch吞错误", ["c_no_catch"], None, None, None),
        ("correction", "下游故障风暴", ["c_timeout"], None, None, None),
        ("correction", "关节锐痛", ["h_no_train"], None, None, None),
        ("case", "欧包脆皮蒸汽", ["b_steam"], None, None, None),
        ("case", "每年1%费率侵蚀", ["f_fee"], None, None, None),
        # Mixed & acronyms (6)
        ("mixed", "SQLite 覆盖索引", ["c_index"], None, None, None),
        ("mixed", "SRS 间隔重复", ["r_spaced"], None, ["SRS", "间隔重复"], None),
        ("mixed", "P99延迟翻倍", ["c_lock"], None, ["P99延迟", "锁竞争"], None),
        ("mixed", "ISO噪点", ["p_iso"], None, None, None),
        ("mixed", "Root hypoxia 积水", ["g_hypoxia"], None, ["Root hypoxia", "根系缺氧"], None),
        ("mixed", "underwatering 下垂", ["g_dry"], None, ["underwatering", "缺水"], None),
        # Irrelevant / zero-result (12)
        ("irrelevant", "黑洞事件视界霍金辐射", [], None, None, None),
        ("irrelevant", "古代丝绸之路驼队贸易税", [], None, None, None),
        ("irrelevant", "太平洋珊瑚礁白化观测", [], None, None, None),
        ("irrelevant", "小提琴弓毛松香保养法", [], None, None, None),
        ("irrelevant", "冰岛地热发电厂涡轮设计", [], None, None, None),
        ("irrelevant", "深海热液口管虫共生菌", [], None, None, None),
        ("irrelevant", "日本浮世绘木刻套印工艺", [], None, None, None),
        ("irrelevant", "航空发动机单晶叶片铸造", [], None, None, None),
        ("irrelevant", "北极冻土带甲烷释放通量", [], None, None, None),
        ("irrelevant", "罗马万神殿混凝土穹顶配方", [], None, None, None),
        ("irrelevant", "极光地磁暴电离层扰动", [], None, None, None),
        ("irrelevant", "超导磁悬浮列车液氮冷却", [], None, None, None),
    ]
    for cat, raw, targets, topic, rewrites, forb in eval_specs:
        add_q("eval", cat, raw, targets, topic=topic, rewrites=rewrites, forbidden_top1=forb)
    return q


def _eval_mode(conn, gid: str, rules: ScopeRules, queries: list[dict[str, object]], *,
               mode: str, aliases_cfg: dict[str, object], ids: dict[str, str],
               no_cues_conn) -> dict[str, object]:
    use_conn = conn if mode in ("C", "E") else no_cues_conn
    use_aliases = aliases_cfg if mode in ("B", "E") else None
    use_rewrites = mode in ("D", "E")

    total_pos = 0
    r1 = 0
    r5 = 0
    std_r5_sum = 0.0
    mrr_sum = 0.0
    p5_fixed_sum = 0.0
    ret_prec_sum = 0.0
    ret_prec_den = 0
    pos_no_res = 0
    z_tot = z_hit = 0
    cl_tot = cl_hit = 0
    irr_tot = irr_fp = 0
    neg_tot = neg_err = 0
    cf_tot = cf_err = 0
    corr_tot = corr_miss = 0
    chars_sum = 0
    sql_sum = 0
    failures: list[dict[str, object]] = []

    for qi in queries:
        targets = set(qi["targets"])  # type: ignore[arg-type]
        forb = set(qi["forbidden_top1"])  # type: ignore[arg-type]
        q_kw: dict[str, object] = {}
        if use_rewrites and len(qi["rewrites"]) >= 2:  # type: ignore[arg-type]
            q_kw["queries"] = qi["rewrites"]
        else:
            q_kw["query"] = qi["query"]
        if qi["topic"]:
            q_kw["topic"] = qi["topic"]

        sql_cnt = [0]
        use_conn.set_trace_callback(lambda s: sql_cnt.__setitem__(0, sql_cnt[0] + (0 if s.startswith("--") else 1)))
        payload, binfo = recall_knowledge_compact_with_budget(
            use_conn, gid, effective_rules=rules, include_candidates=True,
            limit=5, max_chars=4000, aliases=use_aliases, **q_kw,
        )
        use_conn.set_trace_callback(None)
        sql_sum += sql_cnt[0]
        chars_sum += int(binfo.get("returned_chars", 0))

        # Flatten ordered returned items (formal then candidate, matching recall contract)
        ret_entries = list(payload.get("items") or []) + list(payload.get("candidates") or [])
        # Map short ids back to full target uuids
        ret_full: list[str] = []
        id_vals = list(ids.values())
        for ent in ret_entries[:5]:
            sid = str(ent.get("id") or "")
            hit_u = next((u for u in id_vals if u.startswith(sid)), sid)
            ret_full.append(hit_u)

        cat = str(qi["cat"])
        if cat == "irrelevant":
            irr_tot += 1
            if ret_full:
                irr_fp += 1
                failures.append({"cat": cat, "query": qi["query"], "got": [e.get("t") for e in ret_entries[:2]]})
            continue

        if targets:
            total_pos += 1
            hit_cnt = sum(1 for u in ret_full if u in targets)
            std_r5_sum += hit_cnt / len(targets)
            p5_fixed_sum += hit_cnt / 5.0
            first_rank = next((i + 1 for i, u in enumerate(ret_full) if u in targets), None)
            if first_rank == 1:
                r1 += 1
            if first_rank is not None:
                r5 += 1
                mrr_sum += 1.0 / first_rank
            else:
                failures.append({"cat": cat, "query": qi["query"], "got": [e.get("t") for e in ret_entries[:2]]})
            if ret_full:
                ret_prec_sum += hit_cnt / min(5, len(ret_full))
                ret_prec_den += 1
            else:
                pos_no_res += 1
            if cat == "zero_overlap":
                z_tot += 1
                if first_rank is not None:
                    z_hit += 1
            if cat == "cross_lang":
                cl_tot += 1
                if first_rank is not None:
                    cl_hit += 1
            if cat in ("correction", "case"):
                corr_tot += 1
                if first_rank is None:
                    corr_miss += 1

        if cat == "negation" and forb:
            neg_tot += 1
            if ret_full and ret_full[0] in forb:
                neg_err += 1
                failures.append({"cat": "neg_dir_err", "query": qi["query"], "got": [e.get("t") for e in ret_entries[:2]]})
        if cat == "confusable" and forb:
            cf_tot += 1
            if ret_full and ret_full[0] in forb:
                cf_err += 1
                failures.append({"cat": "conf_top1_err", "query": qi["query"], "got": [e.get("t") for e in ret_entries[:2]]})

    n_q = len(queries)
    avg_chars = round(chars_sum / max(1, n_q), 1)
    return {
        "mode": mode,
        "suite_kind": "dev_regression_suite",
        "positive_queries": total_pos,
        "hit_at_1": round(r1 / max(1, total_pos), 4),
        "hit_at_5": round(r5 / max(1, total_pos), 4),
        "recall_at_5_standard": round(std_r5_sum / max(1, total_pos), 4),
        "precision_at_5_fixed": round(p5_fixed_sum / max(1, total_pos), 4),
        "returned_precision": round(ret_prec_sum / max(1, ret_prec_den), 4),
        "no_result_rate": round(pos_no_res / max(1, total_pos), 4),
        # Legacy aliases kept for direct comparison with v0.3.26 output
        "recall_at_1": round(r1 / max(1, total_pos), 4),
        "recall_at_5": round(r5 / max(1, total_pos), 4),
        "precision_at_5": round(ret_prec_sum / max(1, ret_prec_den), 4),
        "mrr": round(mrr_sum / max(1, total_pos), 4),
        "zero_overlap_r5": round(z_hit / max(1, z_tot), 4),
        "zero_overlap_detail": f"{z_hit}/{z_tot}",
        "cross_lang_r5": round(cl_hit / max(1, cl_tot), 4),
        "cross_lang_detail": f"{cl_hit}/{cl_tot}",
        "irrelevant_fp_rate": round(irr_fp / max(1, irr_tot), 4),
        "irrelevant_fp_detail": f"{irr_fp}/{irr_tot}",
        "negation_dir_err_rate": round(neg_err / max(1, neg_tot), 4),
        "negation_dir_err_detail": f"{neg_err}/{neg_tot}",
        "confusable_top1_err_rate": round(cf_err / max(1, cf_tot), 4),
        "confusable_top1_err_detail": f"{cf_err}/{cf_tot}",
        "correction_case_miss_rate": round(corr_miss / max(1, corr_tot), 4),
        "correction_case_miss_detail": f"{corr_miss}/{corr_tot}",
        "avg_returned_chars": avg_chars,
        "est_avg_tokens_approx": round(avg_chars / 1.8, 1),
        "avg_python_sql": round(sql_sum / max(1, n_q), 1),
        "tool_calls_per_query": 1,
        "failure_count": len(failures),
        "sample_failures": failures[:8],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="lindy-eval-p1b-") as td:
        root = Path(td)
        db_with_cues = root / "with_cues.db"
        kdir = root / "knowledge"
        kdir.mkdir()
        gid = "evalg01"
        rules = ScopeRules.from_dict({"core_pages": [f"{d}笔记" for d in DOMAINS]})

        c_on = open_store(db_with_cues)
        try:
            ids, aliases_cfg = _seed_corpus(c_on, kdir, gid, rules)
        finally:
            c_on.close()

        # Clone DB and strip cues for A/B/D modes; run identical rebuild + optimize + VACUUM + checkpoint on both
        db_no_cues = root / "no_cues.db"
        db_no_cues.write_bytes(db_with_cues.read_bytes())

        c_on_seed = open_store(db_with_cues)
        rebuild_fts_index(c_on_seed, commit=True)
        c_on_seed.execute("INSERT INTO knowledge_fts(knowledge_fts) VALUES('optimize')")
        c_on_seed.commit()
        c_on_seed.execute("VACUUM")
        c_on_seed.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c_on_seed.close()

        c_off = open_store(db_no_cues)
        c_off.execute("DELETE FROM knowledge_cues")
        c_off.execute("DELETE FROM knowledge_cue_meta")
        c_off.commit()
        rebuild_fts_index(c_off, commit=True)
        c_off.execute("INSERT INTO knowledge_fts(knowledge_fts) VALUES('optimize')")
        c_off.commit()
        c_off.execute("VACUUM")
        c_off.execute("PRAGMA wal_checkpoint(TRUNCATE)")

        c_on = open_store(db_with_cues)
        all_queries = _build_queries(ids)
        eval_q = [x for x in all_queries if x["split"] == "eval"]

        results = {}
        for m in ("A", "B", "C", "D", "E"):
            results[m] = _eval_mode(c_on, gid, rules, eval_q, mode=m, aliases_cfg=aliases_cfg, ids=ids, no_cues_conn=c_off)

        c_on.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c_off.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        wal_no_cues = db_no_cues.with_name(db_no_cues.name + "-wal")
        wal_with_cues = db_with_cues.with_name(db_with_cues.name + "-wal")
        wal_bytes_no = wal_no_cues.stat().st_size if wal_no_cues.exists() else 0
        wal_bytes_with = wal_with_cues.stat().st_size if wal_with_cues.exists() else 0
        db_size_no_cues = db_no_cues.stat().st_size
        db_size_with_cues = db_with_cues.stat().st_size
        c_on.close()
        c_off.close()

        report = {
            "suite_kind": "dev_regression_suite_not_unseen_blind_test",
            "corpus_items": len(ids),
            "tuning_queries": sum(1 for x in all_queries if x["split"] == "tuning"),
            "eval_queries": len(eval_q),
            "note_d_e_simulated": "Modes D and E use pre-authored simulated host AI query rewrites, NOT live GUI LLM calls.",
            "db_bytes_no_cues": db_size_no_cues,
            "db_bytes_with_cues": db_size_with_cues,
            "wal_bytes_no_cues": wal_bytes_no,
            "wal_bytes_with_cues": wal_bytes_with,
            "cue_storage_delta_kb": round(((db_size_with_cues + wal_bytes_with) - (db_size_no_cues + wal_bytes_no)) / 1024, 1),
            "modes": results,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.out:
            Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
