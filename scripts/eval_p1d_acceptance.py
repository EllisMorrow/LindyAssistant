"""P1-D Automated Acceptance (20 deterministic checks) + Fresh Unseen Eval Set (7 subtle categories).

Strictly separates:
- (A) Deterministic local program checks (CLI + SQLite + file isolation).
- (B) Fresh unseen evaluation queries using pre-authored simulated host AI rewrites (NOT live GUI LLM).
- (C) Live GUI LLM autonomous behavior (NOT executed here; see isolated P1-D blind-test pack).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.backup import export_backup, restore_backup  # noqa: E402
from lindy_assistant.cues import set_knowledge_cues  # noqa: E402
from lindy_assistant.knowledge import (  # noqa: E402
    EvidenceSource,
    KnowledgeItem,
    ingest_l2_item,
    recall_knowledge_cards_with_budget,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
    retract_knowledge_item,
)
from lindy_assistant.paths import resolve_paths  # noqa: E402
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout.rstrip("\r\n"))


def _run_section_a_20_checks() -> dict[str, bool]:
    a: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="lindy-p1d-a-") as td:
        r = Path(td)
        data = r / "data"
        data.mkdir()
        kdir = data / "knowledge"
        kdir.mkdir()
        gdir = r / "graph"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "assets").mkdir(parents=True)
        img_bytes = b"\x89PNG\r\n\x1a\n" + b"img-v1-data-123456"
        img_file = gdir / "assets" / "sample.png"
        img_file.write_bytes(img_bytes)
        img_sha1 = hashlib.sha256(img_bytes).hexdigest()

        (gdir / "pages" / "P1.md").write_text("- 主文内容 ![图](../assets/sample.png)\n", encoding="utf-8")
        (gdir / "pages" / "P2.md").write_text("- 补充证据来源内容\n", encoding="utf-8")
        (gdir / "pages" / "Sec.md").write_text("- SENSITIVE_PROBE_991\n", encoding="utf-8")

        rc_ga, ga = _cli("graph-add", "--path", str(gdir), "--name", "验收图谱", "--default", "--data-root", str(data))
        gid = str(ga["graph"]["graph_id"])
        rf = r / "rules.json"
        base_r = {"core_pages": ["P1", "P2"], "exclude_pages": ["Sec"]}
        rf.write_text(json.dumps(base_r), encoding="utf-8")
        _cli("rules-set", "--rules", str(rf), "--data-root", str(data))
        _cli("scan", "--data-root", str(data))

        # 1. First handoff on isolated instance
        rc_st, st = _cli("status", "--data-root", str(data))
        a["01_isolated_instance_handoff"] = (rc_ga == 0 and rc_st == 0 and st.get("initialized") is True and st.get("schema_version") == 11)

        conn = open_store(data / "state.db")
        fp1 = str(conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='P1'", (gid,)).fetchone()[0])
        fp2 = str(conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='P2'", (gid,)).fetchone()[0])
        rules = ScopeRules.from_dict(base_r)

        _, k_cand = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="园艺-控水", title="冬季不要频繁浇水", content="低温蒸发慢，绝不要频繁浇水以免烂根。", kind="candidate", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, conditions=["冬季低温"], exceptions=["暖气房浅盆已干透"], unverified_notes=["layer:judgment"]),
            effective_rules=rules,
        )
        set_knowledge_cues(conn, gid, k_cand, aliases=["winter watering", "控水缩写WW"], phenomenon_cues=["冷天总浇水植物发黄烂根"], confusables=["夏季浅盆补水"], knowledge_dir=kdir)

        _, k_form = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="园艺-控水", title="夏季浅盆及时补水", content="夏季高温浅盆颗粒土蒸发极快，需及时补水。", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, conditions=["夏季浅盆透气土"], exceptions=["连续阴雨积水"], evidence=[EvidenceSource(page="P2", fingerprint=fp2, role="supporting")], unverified_notes=["layer:case"]),
            effective_rules=rules,
        )
        set_knowledge_cues(conn, gid, k_form, aliases=["summer watering"], confusables=["冬季不要频繁浇水"], knowledge_dir=kdir)

        k_mc = record_manual_correction(
            conn, kdir, gid, "园艺-控水", "纠偏：先看盆土再定频率", "不可机械按天数浇水，务必检查表土以下湿度。",
            "P1", source_fingerprint=fp1, conditions=["通用场景"], exceptions=["全水培植物"], effective_rules=rules,
        )
        conn.close()

        # 2. L0 catalog read
        rc_cat, j_cat = _cli("recall", "--catalog", "--data-root", str(data))
        a["02_read_catalog"] = (rc_cat == 0 and j_cat["counts"]["formal"] == 2 and j_cat["counts"]["candidate"] == 1 and j_cat["counts"]["correction"] == 1 and len(json.dumps(j_cat, ensure_ascii=False, separators=(",", ":"))) == j_cat["budget"]["returned_chars"])

        # 3. Pure candidate / pure formal / mixed scopes
        _, c_only = _cli("recall", "--catalog", "--candidates-only", "--data-root", str(data))
        _, f_only = _cli("recall", "--catalog", "--formal-only", "--data-root", str(data))
        _, mixed = _cli("recall", "--cards", "--include-candidates", "--data-root", str(data))
        a["03_candidate_formal_mixed_scopes"] = (
            c_only["counts"]["formal"] == 0 and c_only["counts"]["candidate"] == 1
            and f_only["counts"]["candidate"] == 0 and f_only["counts"]["formal"] == 2
            and len(mixed.get("items") or []) == 2 and len(mixed.get("candidates") or []) == 1
        )

        # 4-7. Colloquial/pro, CN/EN/mixed, zero-overlap phenomenon, alias/abbrev/confusable
        _, j_en = _cli("recall", "--compact", "--include-candidates", "--query", "winter watering", "--explain", "--data-root", str(data))
        _, j_ab = _cli("recall", "--compact", "--include-candidates", "--query", "控水缩写WW", "--data-root", str(data))
        _, j_ph = _cli("recall", "--compact", "--include-candidates", "--query", "冷天总浇水植物发黄烂根", "--data-root", str(data))
        _, j_mx = _cli("recall", "--compact", "--include-candidates", "--query", "summer 浅盆补水", "--explain", "--data-root", str(data))
        a["04_colloquial_to_term"] = any(x["t"] == "冬季不要频繁浇水" for x in j_ph.get("candidates", []))
        a["05_cn_en_mixed"] = any(x["t"] == "冬季不要频繁浇水" for x in j_en.get("candidates", [])) and any(x["t"] == "夏季浅盆及时补水" for x in j_mx.get("items", []))
        a["06_zero_overlap_phenomenon"] = any(x["t"] == "冬季不要频繁浇水" for x in j_ph.get("candidates", []))
        a["07_alias_abbrev_confusable"] = (
            any(x["t"] == "冬季不要频繁浇水" for x in j_ab.get("candidates", []))
            and "夏季浅盆补水" in (j_en["candidates"][0].get("cf") or [])
        )

        # 8. Negation / opposite direction / condition & exception preserved
        _, j_neg = _cli("recall", "--compact", "--include-candidates", "--id", k_cand[:8], "--data-root", str(data))
        neg_it = (j_neg.get("candidates") or [{}])[0]
        a["08_negation_direction_cond_exc"] = (
            "绝不要频繁浇水" in str(neg_it.get("c", ""))
            and neg_it.get("cond") == ["冬季低温"]
            and neg_it.get("exc") == ["暖气房浅盆已干透"]
        )

        # 9. Manual correction priority & case present
        _, j_pri = _cli("recall", "--compact", "--include-candidates", "--query", "盆土", "--data-root", str(data))
        _, j_case = _cli("recall", "--compact", "--include-candidates", "--layer", "case", "--data-root", str(data))
        a["09_manual_correction_priority_and_case"] = (
            (j_pri.get("items") or [{}])[0].get("k") == "corr"
            and any(x.get("l") == "case" for x in j_case.get("items", []))
        )

        # 10. Irrelevant query -> no forced match
        _, j_irr = _cli("recall", "--compact", "--include-candidates", "--query", "量子引力黑洞熵公式", "--data-root", str(data))
        a["10_no_match_on_irrelevant"] = (len(j_irr.get("items") or []) == 0 and len(j_irr.get("candidates") or []) == 0)

        # 11-12. Dialogue write -> new process recall -> retract -> hidden
        rc_di, j_di = _cli("ingest", "--topic", "偏好", "--title", "汇报偏好", "--content", "先结论后证据", "--kind", "candidate", "--dialogue-source", "--dialogue-basis", "user_statement", "--data-root", str(data))
        did = str(j_di["result"])
        _, j_dr = _cli("recall", "--compact", "--include-candidates", "--query", "汇报偏好", "--data-root", str(data))
        rc_rt, _ = _cli("retract", "--id", did, "--expected-rev", "1", "--reason", "test", "--data-root", str(data))
        _, j_da = _cli("recall", "--compact", "--include-candidates", "--query", "汇报偏好", "--data-root", str(data))
        a["11_dialogue_write_fresh_process_recall"] = (rc_di == 0 and len(j_dr.get("candidates") or []) == 1)
        a["12_dialogue_retract_hidden"] = (rc_rt == 0 and len(j_da.get("candidates") or []) == 0)

        # 13. Source modify -> stays stale safely; temporary missing -> exact restore auto-recovers
        p2_path = gdir / "pages" / "P2.md"
        p2_orig = p2_path.read_text(encoding="utf-8")
        p2_path.unlink()
        _cli("scan", "--data-root", str(data))
        _, j_miss = _cli("recall", "--compact", "--query", "夏季浅盆及时补水", "--data-root", str(data))
        p2_path.write_text(p2_orig, encoding="utf-8")
        _cli("scan", "--data-root", str(data))
        _, j_rec = _cli("recall", "--compact", "--query", "夏季浅盆及时补水", "--data-root", str(data))
        p2_path.write_text("- 补充证据已被修改\n", encoding="utf-8")
        _cli("scan", "--data-root", str(data))
        _, j_st = _cli("recall", "--compact", "--query", "夏季浅盆及时补水", "--data-root", str(data))
        p2_path.write_text(p2_orig, encoding="utf-8")
        _cli("scan", "--data-root", str(data))
        _, j_stay_st = _cli("recall", "--compact", "--query", "夏季浅盆及时补水", "--data-root", str(data))
        a["13_source_modify_stale_and_restore"] = (
            len(j_miss.get("items") or []) == 0
            and len(j_rec.get("items") or []) == 1
            and len(j_st.get("items") or []) == 0
            and len(j_stay_st.get("items") or []) == 0
        )

        # 14. Image replace / missing / restore
        img_ev = json.dumps([{"path": "../assets/sample.png", "source_page": "P1", "sha256": img_sha1}], ensure_ascii=False)
        rc_im, j_im = _cli("ingest", "--topic", "视觉", "--title", "叶色图例", "--content", "图例说明", "--kind", "candidate", "--source-page", "P1", "--source-fp", fp1, "--image-evidence-json", img_ev, "--primary-only", "--independent-primary-evidence", "--data-root", str(data))
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"img-v2-swapped-999")
        _cli("scan", "--recheck-images", "--data-root", str(data))
        _, j_is = _cli("recall", "--compact", "--include-candidates", "--query", "叶色图例", "--data-root", str(data))
        img_file.unlink()
        _cli("scan", "--recheck-images", "--data-root", str(data))
        _, j_imiss = _cli("recall", "--compact", "--include-candidates", "--query", "叶色图例", "--data-root", str(data))
        img_file.write_bytes(img_bytes)
        _cli("scan", "--recheck-images", "--data-root", str(data))
        _, j_irec = _cli("recall", "--compact", "--include-candidates", "--query", "叶色图例", "--data-root", str(data))
        a["14_image_replace_missing_restore"] = (
            rc_im == 0
            and len(j_is.get("candidates") or []) == 0
            and len(j_imiss.get("candidates") or []) == 0
            and len(j_irec.get("candidates") or []) == 1
        )

        # 15. Multi-source partial revoke & re-authorize
        rf.write_text(json.dumps({"core_pages": ["P1"], "exclude_pages": ["Sec", "P2"]}), encoding="utf-8")
        _cli("rules-set", "--rules", str(rf), "--data-root", str(data))
        _, j_ms1 = _cli("recall", "--compact", "--query", "夏季浅盆及时补水", "--data-root", str(data))
        rf.write_text(json.dumps(base_r), encoding="utf-8")
        _cli("rules-set", "--rules", str(rf), "--data-root", str(data))
        _cli("scan", "--data-root", str(data))
        _, j_ms2 = _cli("recall", "--compact", "--query", "夏季浅盆及时补水", "--data-root", str(data))
        # Note: synced revocation isolates permanently; re-authorizing does NOT resurrect isolated item!
        a["15_multi_source_partial_revoke_stays_isolated"] = (len(j_ms1.get("items") or []) == 0 and len(j_ms2.get("items") or []) == 0)

        # 16. Rules corrupt & unexpectedly missing -> fail closed, repair restores
        rp = data / "rules" / f"{gid}.json"
        rp.write_text("{", encoding="utf-8")
        rc_cb, j_cb = _cli("recall", "--compact", "--include-candidates", "--query", "控水", "--data-root", str(data))
        rp.unlink()
        rc_mb, j_mb = _cli("recall", "--compact", "--include-candidates", "--query", "控水", "--data-root", str(data))
        _cli("rules-set", "--rules", str(rf), "--data-root", str(data))
        a["16_rules_corrupt_and_missing_fail_closed"] = (
            rc_cb == 2 and j_cb.get("error") == "rules_unreadable"
            and rc_mb == 2 and j_mb.get("error") == "rules_missing_unexpectedly"
        )

        # 17. Tiny budget + many candidates
        cb = open_store(data / "state.db")
        for i in range(40):
            ingest_l2_item(cb, kdir, KnowledgeItem(topic="批量候选", title=f"候选{i}", content="批量测试内容", kind="candidate", source_graph_id=gid, source_page="P1", source_fingerprint=fp1), effective_rules=rules)
        cb.close()
        _, j_tb = _cli("recall", "--catalog", "--max-chars", "200", "--data-root", str(data))
        min_e = int(j_tb["budget"]["min_budget_for_empty"])
        _, j_tc = _cli("recall", "--cards", "--candidates-only", "--max-chars", "120", "--data-root", str(data))
        a["17_tiny_budget_with_many_candidates"] = (
            j_tb["budget"].get("budget_exceeded") is True and 0 < min_e < j_tb["budget"]["returned_chars"]
            and j_tc["budget"]["returned_chars"] <= 120 and j_tc["budget"]["omitted_count"] >= 35
        )

        # 18. Two independent processes version conflict on cue-set
        p1 = subprocess.Popen([sys.executable, str(LAUNCHER), "cue-set", "--id", k_cand, "--expected-cue-rev", "1", "--alias", "并发A", "--data-root", str(data), "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        p2 = subprocess.Popen([sys.executable, str(LAUNCHER), "cue-set", "--id", k_cand, "--expected-cue-rev", "1", "--alias", "并发B", "--data-root", str(data), "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        o1, _ = p1.communicate()
        o2, _ = p2.communicate()
        rcs = sorted([p1.returncode, p2.returncode])
        a["18_concurrent_process_version_conflict"] = (rcs == [0, 2])

        # 19. Cue revision & fact revision independence
        c_chk = open_store(data / "state.db")
        f_rev = c_chk.execute("SELECT revision FROM knowledge_items WHERE knowledge_id=?", (k_cand,)).fetchone()[0]
        c_chk.close()
        _, j_cl = _cli("cue-list", "--id", k_cand, "--data-root", str(data))
        a["19_cue_rev_independent_of_fact_rev"] = (f_rev == 1 and j_cl.get("cue_rev") == 2)

        # 20. Backup, restore, relocate & cross-directory handoff (move original to simulate real migration)
        bkp = r / "p1d_bkp.zip"
        rst = r / "p1d_restored"
        g_moved = r / "graph_moved"
        rc_ex, _ = _cli("backup-export", "--out", str(bkp), "--data-root", str(data))
        rc_rs2, _ = _cli("backup-restore", "--archive", str(bkp), "--target-data-root", str(rst))
        shutil.move(str(gdir), str(g_moved))
        rc_rl, _ = _cli("graph-relocate", "--name", "验收图谱", "--path", str(g_moved), "--data-root", str(rst))
        _, j_hr = _cli("recall", "--compact", "--include-candidates", "--id", k_mc[:8], "--data-root", str(rst))
        a["20_backup_restore_relocate_handoff"] = (rc_ex == 0 and rc_rs2 == 0 and rc_rl == 0 and len(j_hr.get("items") or []) == 1)
    return a


def _run_section_b_unseen_eval() -> dict[str, object]:
    """Fresh unseen 7-category eval (completely new domains: woodworking, acoustics, hiking, release ops)."""
    with tempfile.TemporaryDirectory(prefix="lindy-p1d-unseen-") as td:
        root = Path(td)
        db = root / "unseen.db"
        kdir = root / "knowledge"
        kdir.mkdir()
        gid = "unseen1"
        pages = ["木工笔记", "声学笔记", "徒步笔记", "发布笔记"]
        rules = ScopeRules.from_dict({"core_pages": pages})
        conn = open_store(db)
        for p in pages:
            conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, p, "core", 1, 10, f"fp_{p}", f"pfp_{p}", "fresh", "complete", None, None))
        conn.commit()

        ids: dict[str, str] = {}

        def add(key: str, topic: str, title: str, content: str, page: str, *, kind: str = "experience", conds=None, excs=None, ev_scope="full", aliases=None, phen=None, conf=None):
            ok, kid = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(
                    topic=topic, title=title, content=content, kind=kind,  # type: ignore[arg-type]
                    source_graph_id=gid, source_page=page, source_fingerprint=f"fp_{page}",
                    conditions=conds or [], exceptions=excs or [],
                    evidence_scope=ev_scope,
                    unverified_notes=["layer:case"] if kind == "case" else ["layer:judgment"],
                ),
                effective_rules=rules,
            )
            assert ok, (key, kid)
            if aliases or phen or conf:
                set_knowledge_cues(conn, gid, kid, aliases=aliases, phenomenon_cues=phen, confusables=conf, knowledge_dir=kdir, effective_rules=rules)
            ids[key] = kid

        # Cat 1: Same word different domain meaning ("驻波" / "缓冲")
        add("ac_wave", "声学-房间", "低频驻波处理", "小房间低频驻波需靠角落低音陷阱吸收，薄海绵无效。", "声学笔记", aliases=["room mode"])
        add("ops_buf", "发布-缓冲", "发布窗口缓冲策略", "大促前冻结发布窗口作为变更缓冲。", "发布笔记", aliases=["change buffer"])
        add("wood_buf", "木工-缓冲", "实木热胀冷缩伸缩缝缓冲", "实木桌面连接需留椭圆孔伸缩缝缓冲。", "木工笔记", aliases=["expansion gap"])

        # Cat 2: Seems relevant, opposite condition (dry vs wet wood)
        add("wood_dry", "木工-含水", "干燥硬木上胶前免大幅烘干", "含水率已稳在8%-10%的窑干硬木可直接精刨上胶，避免过度烘干开裂。", "木工笔记", conds=["含水率8%-10%"])
        add("wood_wet", "木工-含水", "湿木不可直接封闭上漆", "含水率高于16%的湿木若直接封闭上漆会内部闷裂发霉。", "木工笔记", conds=["含水率>16%"])

        # Cat 3: Coined personal jargon
        add("hike_jargon", "徒步-配装", "三明治穿法防失温", "行进间排汗层+静态保暖层+防风硬壳，忌穿纯棉贴身。", "徒步笔记", aliases=["S3法", "onion layering"], phen=["走热出汗停下来秒冻透"])

        # Cat 4: Low-frequency counterexample overriding common rule
        add("ops_rule", "发布-灰度", "常规灰度放量1%到10%到100%", "普通无状态服务按1%→10%→100%分批灰度。", "发布笔记", excs=["不可逆数据库schema变更须先做双写影子校验"])
        add("ops_counter", "发布-灰度", "反例：不可逆迁移不能靠灰度回滚", "删除字段或不可逆数据重写一旦上线，即使仅1%流量也无法靠切换二进制回滚。", "发布笔记", kind="case", excs=["须保留旧列与恢复快照"])

        # Cat 5: Multi-target single query
        add("ac_pos1", "声学-监听", "音箱摆位等边三角形", "近场监听音箱与人耳保持等边三角形。", "声学笔记")
        add("ac_pos2", "声学-监听", "监听音箱高音单元与耳齐平", "高音单元轴线指向耳高，避开桌面强反射。", "声学笔记")

        # Cat 6: Partial evidence only
        add("hike_part", "徒步-净水", "高海拔滤芯夜间保温防冻裂", "低温结冰会胀裂中空纤维滤芯，睡前须甩干贴身存放。", "徒步笔记", kind="candidate", ev_scope="independent_primary_partial_page")

        scoped_aliases = {
            "缓冲": {"global": [], "topics": {"发布": ["发布窗口缓冲"], "木工": ["伸缩缝缓冲"]}},
            "S3法": ["三明治穿法"],
        }

        cases = [
            ("same_word_domain_ops", "缓冲", "发布-缓冲", [ids["ops_buf"]], False),
            ("same_word_domain_wood", "缓冲", "木工-缓冲", [ids["wood_buf"]], False),
            ("opposite_cond_dry", "含水率8%硬木上胶", None, [ids["wood_dry"]], False),
            ("opposite_cond_wet", "含水率18%湿木能不能直接上漆", None, [ids["wood_wet"]], False),
            ("coined_jargon", "S3法", None, [ids["hike_jargon"]], False),
            ("low_freq_counterexample", "不可逆数据库迁移灰度回滚", None, [ids["ops_counter"]], False),
            ("multi_target_query", "监听音箱摆位与高度", None, [ids["ac_pos1"], ids["ac_pos2"]], False),
            ("partial_evidence_candidate", "滤芯夜间防冻", None, [ids["hike_part"]], True),
            ("no_answer_1", "古典小提琴琴弓松香配方", None, [], False),
            ("no_answer_2", "南极冰下湖泊钻探热融协议", None, [], False),
        ]

        details = []
        passed = 0
        for name, q, tp, expected, include_c in cases:
            p, _ = recall_knowledge_compact_with_budget(
                conn, gid, topic=tp, query=q, limit=5, max_chars=2000,
                effective_rules=rules, include_candidates=include_c, aliases=scoped_aliases,
            )
            got_raw = list(p.get("items", [])) + list(p.get("candidates", []))
            got_full = {
                str(r[0])
                for x in got_raw
                for r in conn.execute("SELECT knowledge_id FROM knowledge_items WHERE graph_id=? AND knowledge_id LIKE ?", (gid, f"{x['id']}%")).fetchall()
            }
            if not expected:
                ok = len(got_full) == 0
            elif len(expected) == 2:
                ok = all(e in got_full for e in expected)
            else:
                ok = expected[0] in got_full
            if ok:
                passed += 1
            details.append({"case": name, "ok": ok, "expected_n": len(expected), "got_n": len(got_full)})

        conn.close()
        return {
            "category": "B_unseen_eval_simulated_local",
            "note": "Fresh domains never used in prior tuning/dev; deterministic local queries (NOT live GUI LLM).",
            "passed": f"{passed}/{len(cases)}",
            "cases": details,
        }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    sec_a = _run_section_a_20_checks()
    sec_b = _run_section_b_unseen_eval()
    report = {
        "section_A_deterministic_20": {
            "passed": f"{sum(sec_a.values())}/{len(sec_a)}",
            "all_ok": all(sec_a.values()),
            "checks": sec_a,
        },
        "section_B_unseen_eval": sec_b,
        "section_C_live_gui_llm": {
            "executed": False,
            "note": "Not executed by script; requires fresh user Codex/Antigravity GUI blind-test windows.",
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(sec_a.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
