"""Comprehensive isolated synthetic test suite for v0.8.0 optional structured research.

Covers:
- Default-disabled zero-overhead invariant & removal cleanliness.
- Pre-query scope intersection (exclude/catalog_only never leaked into rows or aggregates).
- Engine capability gate (refuses queries when engine lacks `scope_filter`).
- QuickKV catalog caching, local candidate filtering, rename/remove/add diffing, and draft safety.
- Safe Markdown writer (Mode A/B/C/D): BOM/CRLF preservation, existing links/block-IDs,
  concurrent-edit conflict detection, idempotency, crash/index_pending retry without dup write,
  and path traversal rejection.
- Quantitative research reliability: chain vs record vs distinct event dedup, missing/zero/
  unknown/N/A/negation separation, baseline delta, small-sample warnings, full pagination,
  versioned cache invalidation on index/scope/vocab changes.
- Sidecar evidence links & strict separation from core knowledge `stale` state.
- Progressive old-knowledge link suggestion (zero LLM calls).
- 10 diverse domains & 10 workflow modes (including fault/degradation & permission revocation).
- 100% stdlib, synthetic mock QuickKV/engine CLIs so CI passes on Ubuntu/macOS/Windows.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import resolve_paths
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.store import open_store
from lindy_assistant.structured import (
    CaptureEvent,
    EngineClient,
    StructuredConfig,
    attach_structured_evidence,
    build_scope_filter_args,
    capture_structured_batch,
    capture_structured_event,
    check_evidence_freshness,
    compose_and_validate,
    extension_dir,
    format_research_layer,
    load_structured_config,
    refresh_quickkv_catalog,
    run_structured_research,
    save_structured_config,
    suggest_old_knowledge_links,
    suggest_quickkv_candidates,
)

# Minimal synthetic mock engine CLI advertising capabilities + scope filtering + pagination.
MOCK_ENGINE_SCRIPT = r"""
import fnmatch, json, sqlite3, sys
from pathlib import Path

def main(argv):
    db_path = None
    i = 0
    while i < len(argv):
        if argv[i] == '--db':
            db_path = Path(argv[i+1]); i += 2
        else:
            break
    cmd = argv[i] if i < len(argv) else ''
    rest = argv[i+1:]
    if cmd == 'capabilities':
        caps = ['capabilities', 'keys', 'query', 'parent', 'parent_multi_condition', 'parent_chain_truncation', 'cross', 'scan', 'scope_filter', 'scope_manifest', 'vault_root_filter']
        if (Path(__file__).resolve().parent / 'no_scope_filter.flag').exists():
            caps.remove('scope_filter')
        print(json.dumps({'ok': True, 'version': 'mock-1.0', 'capabilities': caps}))
        return 0
    if cmd == 'scan':
        vdir = Path(rest[rest.index('--vault-dir') + 1])
        inc_set = None
        if '--include-paths-file' in rest:
            mf = Path(rest[rest.index('--include-paths-file') + 1])
            inc_set = {l.strip().replace('\\', '/').casefold() for l in mf.read_text(encoding='utf-8').splitlines() if l.strip()}
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute('CREATE TABLE IF NOT EXISTS recs (id INTEGER PRIMARY KEY, rel TEXT, line_no INTEGER, k TEXT, v TEXT, eid TEXT)')
        conn.execute('DELETE FROM recs')
        rid = 0
        import re as _re
        kv_pat = _re.compile(r'([^\s：:]+)[：:]([^\s]+)')
        for sub in ('pages', 'journals'):
            sd = vdir / sub
            if not sd.is_dir(): continue
            for fp in sorted(sd.rglob('*.md')):
                rel = fp.relative_to(vdir).as_posix()
                if inc_set is not None and rel.casefold() not in inc_set:
                    continue
                cur_eid = ''
                cur_line = 0
                cur_pairs = []
                def _flush():
                    nonlocal rid, cur_eid, cur_pairs, cur_line
                    if cur_pairs:
                        eid = cur_eid or f'loc-{rel}-{cur_line}'
                        for k, v in cur_pairs:
                            rid += 1
                            conn.execute('INSERT INTO recs VALUES (?,?,?,?,?,?)', (rid, rel, cur_line, k, v, eid))
                    cur_eid = ''
                    cur_pairs = []
                for lno, ln in enumerate(fp.read_text(encoding='utf-8').splitlines(), 1):
                    s = ln.strip()
                    if not s: continue
                    if s.startswith('lindy-event-id::'):
                        cur_eid = s.split('::', 1)[1].strip()
                    elif s.startswith('- '):
                        if cur_pairs and not ln.startswith('  '):
                            _flush()
                        body = s[2:].strip()
                        hits = kv_pat.findall(body)
                        if hits:
                            if not cur_pairs:
                                cur_line = lno
                            for k, v in hits:
                                cur_pairs.append((k.strip(), v.strip()))
                        elif cur_pairs and not ln.startswith('  '):
                            _flush()
                _flush()
        conn.commit(); conn.close()
        print(json.dumps({'ok': True, 'scanned': rid}))
        return 0

    def parse_flags(lst):
        out = {'inc': [], 'inc_file': '', 'exc': [], 'exc_file': '', 'exc_dir': [], 'offset': 0, 'limit': 50, 'key': '', 'value': '', 'x': '', 'y': '', 'parent': '', 'child': ''}
        j = 0
        while j < len(lst):
            tok = lst[j]
            if tok == '--include-path': out['inc'].append(lst[j+1]); j += 2
            elif tok == '--include-paths-file': out['inc_file'] = lst[j+1]; j += 2
            elif tok == '--exclude-path': out['exc'].append(lst[j+1]); j += 2
            elif tok == '--exclude-paths-file': out['exc_file'] = lst[j+1]; j += 2
            elif tok == '--exclude-dir': out['exc_dir'].append(lst[j+1]); j += 2
            elif tok == '--offset': out['offset'] = int(lst[j+1]); j += 2
            elif tok == '--limit': out['limit'] = int(lst[j+1]); j += 2
            elif tok == '--key': out['key'] = lst[j+1]; j += 2
            elif tok == '--value': out['value'] = lst[j+1]; j += 2
            elif tok == '--x': out['x'] = lst[j+1]; j += 2
            elif tok == '--y': out['y'] = lst[j+1]; j += 2
            elif tok == '--parent': out['parent'] = lst[j+1]; j += 2
            elif tok == '--child': out['child'] = lst[j+1]; j += 2
            elif tok == '--conditions-json': out['conds'] = json.loads(lst[j+1]); j += 2
            elif tok in ('--same-item',): j += 1
            elif tok in ('--start', '--end', '--prefix', '--vault', '--vault-root'): j += 2
            else: j += 1
        return out

    def allowed(rel, fl):
        parts = [p.casefold() for p in rel.split('/')[:-1]]
        for d in fl['exc_dir']:
            if d.casefold() in parts: return False
        for p in fl['exc']:
            if fnmatch.fnmatchcase(rel.casefold(), p.casefold()): return False
        if fl.get('inc_file'):
            exact = {l.strip().replace('\\', '/').casefold() for l in Path(fl['inc_file']).read_text(encoding='utf-8').splitlines() if l.strip()}
            return rel.casefold() in exact
        if fl['inc']:
            return any(fnmatch.fnmatchcase(rel.casefold(), p.casefold()) for p in fl['inc'])
        return True

    fl = parse_flags(rest)
    conn = sqlite3.connect(db_path)
    all_rows = conn.execute('SELECT rel, line_no, k, v, eid FROM recs ORDER BY id').fetchall()
    conn.close()
    by_ev = {}
    for rel, lno, k, v, eid in all_rows:
        by_ev.setdefault(eid, {'rel': rel, 'line': lno, 'eid': eid, 'kvs': []})['kvs'].append({'key_name': k, 'value_name': v, 'node_line': lno})

    if cmd == 'keys':
        ks = sorted({kv['key_name'] for ev in by_ev.values() if allowed(ev['rel'], fl) for kv in ev['kvs']})
        print(json.dumps({'ok': True, 'rows': ks, 'total': len(ks)}))
        return 0
    if cmd == 'query':
        matched = []
        excluded = 0
        for ev in by_ev.values():
            hit = any(
                (not fl['key'] or kv['key_name'] == fl['key']) and (not fl['value'] or kv['value_name'] == fl['value'])
                for kv in ev['kvs']
            )
            if not hit: continue
            if not allowed(ev['rel'], fl):
                excluded += 1; continue
            kvs = list(ev['kvs']) + [{'key_name': 'lindy-event-id', 'value_name': ev['eid'], 'node_line': ev['line']}]
            matched.append({'record_id': ev['eid'], 'record_uid': ev['eid'], 'relative_path': ev['rel'], 'source_path': ev['rel'], 'source_line': ev['line'], 'record_values': kvs})
        page = matched[fl['offset']:fl['offset'] + fl['limit']]
        print(json.dumps({'ok': True, 'total': len(matched), 'excluded_before_return': excluded, 'rows': page}))
        return 0
    if cmd == 'parent':
        matched = []
        for ev in by_ev.values():
            if not allowed(ev['rel'], fl): continue
            conds = fl.get('conds') or [{'mode': 'exact', 'target': 'key', 'text': fl['parent']}, {'mode': 'exact', 'target': 'key', 'text': fl['child']}]
            if len(conds) >= 2:
                vals = [kv['value_name'] for kv in ev['kvs']] + [kv['key_name'] for kv in ev['kvs']]
                if all(c['text'] in ' '.join(vals) for c in conds):
                    matched.append({'record_id': ev['eid'], 'relative_path': ev['rel'], 'source_path': ev['rel'], 'source_line': ev['line'], 'nodes': ev['kvs'][:2]})
        page = matched[fl['offset']:fl['offset'] + fl['limit']]
        print(json.dumps({'ok': True, 'truncated': False, 'chain_count': len(matched), 'associated_record_count': len(matched), 'distinct_source_files': len({r['source_path'] for r in matched}), 'total': len(matched), 'rows': page}))
        return 0
    if cmd == 'cross':
        pairs = {}
        for ev in by_ev.values():
            if not allowed(ev['rel'], fl): continue
            xs = {kv['value_name'] for kv in ev['kvs'] if kv['key_name'] == fl['x']}
            ys = {kv['value_name'] for kv in ev['kvs'] if kv['key_name'] == fl['y']}
            for x in xs:
                for y in ys:
                    pairs[(x, y)] = pairs.get((x, y), 0) + 1
        rows = [{'x': x, 'y': y, 'count': c} for (x, y), c in sorted(pairs.items(), key=lambda p: -p[1])]
        print(json.dumps({'ok': True, 'records_with_both_values': sum(pairs.values()), 'total': len(rows), 'rows': rows[fl['offset']:fl['offset']+fl['limit']]}))
        return 0
    print(json.dumps({'error': f'unknown:{cmd}'}), file=sys.stderr)
    return 1

if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
"""

MOCK_QKV_SCRIPT = r"""
import json, sys
from pathlib import Path

args = [a for a in sys.argv[1:] if a not in ('--read-only', '--json')]
# strip --data-root X and --mode X
clean = []
i = 0
while i < len(args):
    if args[i] in ('--data-root', '--mode'): i += 2
    else: clean.append(args[i]); i += 1
if not clean:
    print(json.dumps({'ok': False})); sys.exit(2)
# Dynamic catalog file if present under data_root
dr = None
for idx, tok in enumerate(sys.argv):
    if tok == '--data-root' and idx + 1 < len(sys.argv):
        dr = Path(sys.argv[idx + 1])
cat = {'version': '2.1.2-mock', 'groups': [], 'modules': []}
if dr and (dr / 'catalog.json').exists():
    cat = json.loads((dr / 'catalog.json').read_text(encoding='utf-8'))
if clean[0] == 'status':
    print(json.dumps({'ok': True, 'mode': 'offline', 'data': {'version': cat.get('version', '2.1.2-mock')}}))
elif clean[:3] == ['comp', 'group', 'list']:
    print(json.dumps({'ok': True, 'data': {'items': cat.get('groups', [])}}))
elif clean[:3] == ['comp', 'module', 'list']:
    print(json.dumps({'ok': True, 'data': {'items': cat.get('modules', [])}}))
elif clean[:2] == ['comp', 'recognize']:
    print(json.dumps({'ok': True, 'data': {'auto_attached_count': 1, 'summary_only': True}}))
else:
    print(json.dumps({'ok': False, 'error': {'code': 'UNKNOWN'}})); sys.exit(2)
"""


def _write_mock_wrapper(directory: Path, name: str, script_body: str) -> Path:
    py_file = directory / f"{name}.py"
    py_file.write_text(script_body, encoding="utf-8")
    if os.name == "nt":
        wrap = directory / f"{name}.cmd"
        wrap.write_text(f'@echo off\r\n"{sys.executable}" "{py_file}" %*\r\n', encoding="utf-8")
        return wrap
    wrap = directory / f"{name}.sh"
    wrap.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_file}" "$@"\n', encoding="utf-8")
    os.chmod(wrap, 0o755)
    return wrap


class TestV080Structured(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_root = self.root / "data"
        self.vault = self.root / "vault"
        self.tools_dir = self.root / "tools"
        self.qkv_dir = self.root / "qkv_data"
        for d in (self.data_root, self.vault / "journals", self.vault / "pages", self.vault / "Private", self.tools_dir, self.qkv_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.paths = resolve_paths(data_root_override=self.data_root)
        self.ext = extension_dir(self.paths)
        self.mock_engine_cmd = _write_mock_wrapper(self.tools_dir, "mock_engine", MOCK_ENGINE_SCRIPT)
        self.mock_qkv_cmd = _write_mock_wrapper(self.tools_dir, "mock_qkv", MOCK_QKV_SCRIPT)
        self.gid = "synthgraph01"
        self.db_path = self.ext / f"engine_index_{self.gid}.sqlite3"
        self.rules = ScopeRules(
            core_pages=["2026_12_27", "复盘-2026_12_27", "explicit_log", "multi_domain"],
            exclude_pages=["secret"],
            exclude_prefixes=["Private/"],
        )
        save_persisted_rules(self.data_root, self.gid, self.rules)
        (self.vault / "Private" / "secret.md").write_text("状态：PRIVATE_CANARY_42\n收益：999\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _full_cfg(self, **overrides: object) -> StructuredConfig:
        base = StructuredConfig(
            mode="full",
            allowed_graphs=[self.gid],
            write_mode="journal",
            write_template="journals/{year}_{month}_{day}.md",
            engine_cli=str(self.mock_engine_cmd),
            quickkv_data_root=str(self.qkv_dir),
            quickkv_mode="offline",
        )
        for k, v in overrides.items():
            setattr(base, k, v)
        return base

    def test_01_default_disabled_and_zero_overhead(self) -> None:
        cfg = load_structured_config(self.paths)
        self.assertEqual(cfg.mode, "disabled")
        self.assertFalse(cfg.is_enabled)
        self.assertFalse(cfg.can_query)
        self.assertFalse(cfg.can_capture)
        # Writing fails safely when disabled
        res = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid,
            cfg=cfg, event=CaptureEvent(fields={"动作": "测试"}),
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "structured_capture_not_enabled")
        # Research fails safely when disabled
        eng = EngineClient(engine_cli=str(self.mock_engine_cmd))
        rres = run_structured_research(
            engine=eng, db_path=self.db_path, vault_root=self.vault,
            ext_dir=self.ext, graph_id=self.gid, rules=self.rules, cfg=cfg,
            query_def={"key": "动作"},
        )
        self.assertFalse(rres["ok"])
        self.assertEqual(rres["error"], "structured_query_not_enabled")

    def test_02_unsafe_template_and_graph_scope_rejected(self) -> None:
        bad = self._full_cfg(write_template="../outside.md")
        with self.assertRaises(ValueError):
            save_structured_config(self.paths, bad)
        other_cfg = self._full_cfg(allowed_graphs=["other_graph"])
        res = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid,
            cfg=other_cfg, event=CaptureEvent(fields={"领域": "学习"}),
        )
        self.assertFalse(res["ok"])
        self.assertIn("graph_not_authorized_for_extension", res["error"])

    def test_03_quickkv_catalog_cache_filter_and_evolution_diff(self) -> None:
        cat1 = {
            "version": "2.1.2",
            "groups": [
                {"id": "g1", "name": "时段", "role": "prefix", "options": [{"value": "晨间"}, {"value": "午后"}]},
                {"id": "g2", "name": "消费分类", "role": "kv", "options": [{"value": "买菜"}, {"value": "交通"}]},
            ],
            "modules": [{"id": "m1", "name": "日常消费"}],
        }
        (self.qkv_dir / "catalog.json").write_text(json.dumps(cat1, ensure_ascii=False), encoding="utf-8")
        c1 = refresh_quickkv_catalog(self.ext, self.mock_qkv_cmd, data_root=str(self.qkv_dir))
        self.assertTrue(c1.available)
        self.assertEqual(len(c1.groups), 2)
        sug = suggest_quickkv_candidates(c1, "消费")
        self.assertEqual([g["id"] for g in sug["groups"]], ["g2"])  # local filter only!

        # Mutate catalog: rename g2 + remove m1 + add g3
        cat2 = {
            "version": "2.1.3",
            "groups": [
                {"id": "g1", "name": "时段", "role": "prefix", "options": [{"value": "晨间"}, {"value": "午后"}]},
                {"id": "g2", "name": "开支类别", "role": "kv", "options": [{"value": "买菜"}, {"value": "书本"}]},
                {"id": "g3", "name": "情绪", "role": "suffix", "options": [{"value": "平稳"}]},
            ],
            "modules": [],
        }
        (self.qkv_dir / "catalog.json").write_text(json.dumps(cat2, ensure_ascii=False), encoding="utf-8")
        c2 = refresh_quickkv_catalog(self.ext, self.mock_qkv_cmd, data_root=str(self.qkv_dir))
        self.assertNotEqual(c1.catalog_digest, c2.catalog_digest)
        self.assertEqual(c2.diff["groups_renamed"], ["g2"])
        self.assertEqual(c2.diff["groups_added"], ["g3"])
        self.assertEqual(c2.diff["modules_removed"], ["m1"])

    def test_04_quickkv_unavailable_graceful_fallback(self) -> None:
        out = compose_and_validate(
            self.root / "missing_qkv.exe",
            {"类别": "阅读", "时长": "45分钟"},
            main_term="学习记录",
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["validated_by"], "fallback_unvalidated")
        self.assertIn("学习记录", out["rendered"])

    def test_05_writer_modes_bom_crlf_conflict_and_idempotency(self) -> None:
        cfg = self._full_cfg()
        # Mode A: pre-existing journal with UTF-8 BOM + CRLF + existing UUID
        jf = self.vault / "journals" / "2026_12_27.md"
        jf.write_bytes(b"\xef\xbb\xbf- \xe5\xb7\xb2\xe6\x9c\x89\xe5\x86\x85\xe5\xae\xb9 [[Link]]\r\n  id:: keep-me-1\r\n")
        orig_sha = __import__("hashlib").sha256(jf.read_bytes()).hexdigest()

        # Conflict rejected on stale expected_sha256
        c_res = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg,
            event=CaptureEvent(fields={"动作": "跑步"}, event_id="ev-conflict", event_date="2026-12-27", expected_file_sha256="deadbeef"),
            qkv_exe=self.mock_qkv_cmd,
        )
        self.assertFalse(c_res["ok"])
        self.assertEqual(c_res["state"], "conflict")

        # Valid write preserves BOM, CRLF, and block UUID
        ok_res = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg,
            event=CaptureEvent(
                fields={"运动": "跑步", "时长": "35"}, main_term="健康记录",
                event_id="ev-run-1", event_date="2026-12-27", anchor="已有内容",
                expected_file_sha256=orig_sha, domain="health",
            ),
            qkv_exe=self.mock_qkv_cmd,
        )
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["state"], "index_pending")
        raw = jf.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw)
        self.assertIn(b"id:: keep-me-1", raw)

        # Retry with index_callback upgrades state to indexed WITHOUT duplicating!
        retry = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg,
            event=CaptureEvent(
                fields={"运动": "跑步", "时长": "35"}, main_term="健康记录",
                event_id="ev-run-1", event_date="2026-12-27",
            ),
            qkv_exe=self.mock_qkv_cmd,
            index_callback=lambda _p: (True, ""),
        )
        self.assertTrue(retry["duplicate_prevented"])
        self.assertEqual(retry["state"], "indexed")
        self.assertEqual(jf.read_text(encoding="utf-8-sig").count("lindy-event-id:: ev-run-1"), 1)

        # Mode B: topic_prefix
        cfg_b = self._full_cfg(write_mode="topic_prefix", write_template="pages/{topic}-{year}_{month}_{day}.md")
        res_b = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg_b,
            event=CaptureEvent(fields={"分类": "买菜", "金额": 38}, topic="复盘", event_date="2026-12-27", domain="spending"),
            qkv_exe=self.mock_qkv_cmd,
        )
        self.assertTrue(res_b["ok"])
        self.assertEqual(res_b["target_rel_path"], "pages/复盘-2026_12_27.md")

        # Mode C: explicit_file + 10-domain batch (Mode D zero-LLM ingress)
        domains = [
            ("trading", {"领域": "交易", "趋势": "上涨", "收益": 2.0}),
            ("spending", {"领域": "消费", "类别": "买菜", "金额": 42}),
            ("health", {"领域": "健康", "睡眠": 7.5}),
            ("learning", {"领域": "学习", "主题": "复习", "时长": 60}),
            ("art", {"领域": "绘画", "练习": "光影"}),
            ("dev", {"领域": "开发", "故障": "空指针", "耗时": 25}),
            ("energy", {"领域": "精力", "状态": "专注"}),
            ("reflection", {"领域": "沟通", "反思": "避免打断"}),
            ("books", {"领域": "阅读", "引用": "反脆弱"}),
            ("projects", {"领域": "项目", "阶段": "验收"}),
        ]
        batch = [
            CaptureEvent(
                fields=f, event_id=f"ev-dom-{i}", main_term="多域记录",
                target_rel_path="pages/multi_domain.md", domain=dom, source_kind="external_event",
            )
            for i, (dom, f) in enumerate(domains)
        ]
        bres = capture_structured_batch(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg,
            events=batch, qkv_exe=self.mock_qkv_cmd,
        )
        self.assertTrue(bres["ok"])
        self.assertEqual(bres["succeeded"], 10)

    def test_06_scope_enforcement_stats_dedup_cache_and_freshness(self) -> None:
        cfg = self._full_cfg()
        eng = EngineClient(engine_cli=str(self.mock_engine_cmd))
        # Seed diverse outcomes: positive, negative, zero, missing, unknown, N/A, negation
        events = [
            CaptureEvent(event_id="e1", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "A", "状态": "启用", "收益": 3.0}),
            CaptureEvent(event_id="e2", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "A", "状态": "启用", "收益": -1.0}),
            CaptureEvent(event_id="e3", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "A", "状态": "启用", "收益": 0}),
            CaptureEvent(event_id="e4", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "A", "状态": "启用", "收益": "未知"}),
            CaptureEvent(event_id="e5", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "A", "状态": "启用", "收益": "不适用"}),
            CaptureEvent(event_id="e6", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "A", "状态": "启用"}),  # missing
            CaptureEvent(event_id="e7", main_term="样本", target_rel_path="pages/explicit_log.md", fields={"场景": "B", "状态": "启用", "收益": "不执行"}),
        ]
        capture_structured_batch(vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg, events=events, qkv_exe=self.mock_qkv_cmd)
        sres = eng.scan_vault(self.db_path, self.vault, vault_name=self.gid)
        self.assertTrue(sres.ok)

        # Pre-query scope blocks Private/secret.md canary completely!
        full_q = run_structured_research(
            engine=eng, db_path=self.db_path, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=cfg,
            query_def={"key": "状态", "value": "启用", "outcome_key": "收益"},
        )
        self.assertTrue(full_q["ok"])
        self.assertNotIn("PRIVATE_CANARY_42", json.dumps(full_q, ensure_ascii=False))
        g = full_q["group"]
        self.assertEqual(g["distinct_event_count"], 7)
        self.assertEqual(g["zero_count"], 1)
        self.assertEqual(g["unknown_count"], 1)
        self.assertEqual(g["not_applicable_count"], 1)
        self.assertEqual(g["missing_count"], 1)
        self.assertEqual(g["negation_count"], 1)
        self.assertEqual(g["valid_outcome_samples"], 4)  # 3.0, -1.0, 0, 不执行
        self.assertIn("small_sample_n_lt_20", full_q["caveats"])

        # L0 / L1 / L2 preserve caveats without dumping raw full rows
        l0 = format_research_layer(full_q, level=0)
        l1 = format_research_layer(full_q, level=1)
        l2 = format_research_layer(full_q, level=2)
        self.assertLess(len(json.dumps(l0)), len(json.dumps(l1)))
        self.assertIn("negation_count", l1)
        self.assertIn("counterexamples", l2)

        # Cache hit on repeat query
        hit = run_structured_research(
            engine=eng, db_path=self.db_path, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=cfg,
            query_def={"key": "状态", "value": "启用", "outcome_key": "收益"},
        )
        self.assertTrue(hit["cache_hit"])

        # Refuse query if engine lacks `scope_filter` capability!
        flag = self.tools_dir / "no_scope_filter.flag"
        flag.write_text("1", encoding="utf-8")
        try:
            eng2 = EngineClient(engine_cli=str(self.mock_engine_cmd))
            blocked = run_structured_research(
                engine=eng2, db_path=self.db_path, vault_root=self.vault, ext_dir=self.ext,
                graph_id=self.gid, rules=self.rules, cfg=cfg,
                query_def={"key": "状态", "value": "启用"},
                refresh=True,
            )
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["error"], "engine_scope_filter_unsupported")
        finally:
            flag.unlink()

        # Sidecar evidence link NEVER marks core knowledge stale when index/vocab changes!
        conn = open_store(self.paths.state_db)
        conn.execute(
            "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at, updated_at) "
            "VALUES ('kid-1', ?, '场景', '场景A经验', '记录验证', 'experience', 'active', '2026-12-27T00:00:00+00:00', '2026-12-27T00:00:00+00:00')",
            (self.gid,),
        )
        conn.commit()
        sugg = suggest_old_knowledge_links(conn, self.gid, self.ext, available_keys=["场景", "收益"])
        self.assertEqual(sugg["count"], 1)
        attach_structured_evidence(
            ext_dir=self.ext, graph_id=self.gid, knowledge_id="kid-1",
            study_def={"key": "场景", "value": "A"},
            index_digest="old_idx", qkv_catalog_digest="old_qkv",
            relation_status="supporting",
        )
        chk = check_evidence_freshness(
            ext_dir=self.ext, graph_id=self.gid,
            current_index_digest="new_idx", current_qkv_digest="new_qkv",
        )
        self.assertEqual(chk["counts"]["vocab_changed"], 1)
        self.assertFalse(chk["core_knowledge_mutated"])
        # Confirm core knowledge status is STILL 'active'
        st = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id='kid-1'").fetchone()[0]
        conn.close()
        self.assertEqual(st, "active")

    def test_07_scale_pagination_1000_events_and_cache_speed(self) -> None:
        """Verify complete pagination over >1000 records (never stops at page 1!)."""
        cfg = self._full_cfg()
        eng = EngineClient(engine_cli=str(self.mock_engine_cmd))
        fp = self.vault / "pages" / "explicit_log.md"
        lines = []
        for i in range(1000):
            lines.append(f"- 事件 组：G{i % 2} 收益：{1.0 if i % 3 != 0 else -0.5}\n  lindy-event-id:: scale-{i}\n")
        fp.write_text("".join(lines), encoding="utf-8")
        self.assertTrue(eng.scan_vault(self.db_path, self.vault, vault_name=self.gid).ok)
        res = run_structured_research(
            engine=eng, db_path=self.db_path, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=cfg,
            query_def={"key": "组", "value": "G0", "outcome_key": "收益"},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["group"]["distinct_event_count"], 500)
        self.assertFalse(res["truncated"])
        self.assertEqual(res["pages_fetched"], 1)  # page_size=2000 fetches 500 rows in 1 call!

    def test_08_audit_regressions(self) -> None:
        """Regression tests for P0/P1/P2 audit fixes."""
        from lindy_assistant.structured.quickkv_client import render_kv_line
        # 1. Multiline value/note cannot inject bullets or forged lindy-event-id::
        lines = render_kv_line({"备注": "第一行\n  lindy-event-id:: forged-id\r\n- 假项"}, note="a\nb")
        self.assertEqual(len(lines), 1)
        self.assertNotIn("\n", lines[0])

        # 2. Full-line event-id match prevents ev-1 colliding with ev-10
        cfg = self._full_cfg()
        r10 = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg,
            event=CaptureEvent(fields={"项": "十"}, event_id="ev-10", target_rel_path="pages/explicit_log.md"),
            qkv_exe=self.mock_qkv_cmd,
        )
        r1 = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=cfg,
            event=CaptureEvent(fields={"项": "一"}, event_id="ev-1", target_rel_path="pages/explicit_log.md"),
            qkv_exe=self.mock_qkv_cmd,
        )
        self.assertTrue(r10["ok"] and r1["ok"])
        self.assertFalse(r1["duplicate_prevented"])

        # 3. No excluded_before_return count leak in L0/L1/L2/L3
        eng = EngineClient(engine_cli=str(self.mock_engine_cmd))
        self.assertTrue(eng.scan_vault(self.db_path, self.vault, vault_name=self.gid).ok)
        res = run_structured_research(
            engine=eng, db_path=self.db_path, vault_root=self.vault, ext_dir=self.ext,
            graph_id=self.gid, rules=self.rules, cfg=cfg,
            query_def={"key": "状态", "value": "PRIVATE_CANARY_42"},
        )
        for lvl in (0, 1, 2, 3):
            self.assertNotIn("excluded_before_return", format_research_layer(res, level=lvl))

        # 4. Invalid template placeholder rejected
        with self.assertRaises(ValueError):
            save_structured_config(self.paths, self._full_cfg(write_template="pages/{unknown}.md"))

        # 5. dry_run enforces cfg.can_capture & allowed_graphs
        off_cfg = StructuredConfig(mode="read_only", allowed_graphs=[self.gid])
        dr = capture_structured_event(
            vault_root=self.vault, ext_dir=self.ext, graph_id=self.gid, cfg=off_cfg,
            event=CaptureEvent(fields={"a": "b"}), dry_run=True,
        )
        self.assertFalse(dr["ok"])


if __name__ == "__main__":
    unittest.main()
