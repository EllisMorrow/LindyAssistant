"""Stage 3 regression tests: Unicode/CJK-safe ASCII acronym boundaries & governance guards (v0.3.33)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant import search_index  # noqa: E402
from lindy_assistant.knowledge import KnowledgeItem, ingest_l2_item, recall_knowledge_compact_with_budget  # noqa: E402
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-rc-en-") as td:
        r = Path(td)
        data = r / "data"; data.mkdir()
        kdir = data / "knowledge"; kdir.mkdir()
        gid = "rcen1"
        rules = ScopeRules.from_dict({"core_pages": ["P1"]})
        conn = open_store(data / "state.db")
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        conn.commit()

        # Distractor items containing misleading substrings (market/manual/open/type/expect/email/error/slow/http/event/ema200)
        ingest_l2_item(conn, kdir, KnowledgeItem(topic="噪声", title="Market manual guide", content="Open type expect email wait main error array slow sleep http output event never ema200.", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp1"), effective_rules=rules)
        # Positive items with CJK-adjacent acronyms & symbols
        ingest_l2_item(conn, kdir, KnowledgeItem(topic="指标", title="MA均线与EMA20用法", content="PE估值与RSI指标配合P/E及R:R和T+1规则分析，另含AI助手和C++与C#及.NET实践。", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp1"), effective_rules=rules)

        def _query_titles(q: str) -> list[str]:
            p, _ = recall_knowledge_compact_with_budget(conn, gid, query=q, effective_rules=rules)
            return [str(x["t"]) for x in p.get("items", [])]

        # Test BOTH FTS5 path AND no-FTS5 fallback path!
        both_ok = True
        for use_fts in (True, False):
            orig = search_index._FTS5_AVAILABLE_CACHE.get("global")
            try:
                search_index._FTS5_AVAILABLE_CACHE["global"] = use_fts
                # Short acronyms MUST match CJK-adjacent positive, NEVER substring distractor!
                for q in ("MA", "PE", "AI", "EMA20", "C++", "C#", ".NET", "P/E", "R:R", "T+1"):
                    res = _query_titles(q)
                    if res != ["MA均线与EMA20用法"]:
                        both_ok = False
                # Acronyms NOT present standalone MUST return [] (never match error/slow/http/event!)
                for q in ("RR", "SL", "TP", "EV"):
                    res = _query_titles(q)
                    if res != []:
                        both_ok = False
            finally:
                if orig is None:
                    search_index._FTS5_AVAILABLE_CACHE.pop("global", None)
                else:
                    search_index._FTS5_AVAILABLE_CACHE["global"] = orig
        checks["en_short_acronym_boundaries_fts_and_fallback"] = both_ok

        # Knowledge governance guards (Python API parity with CLI)
        ok_ai_prin, err_ai_prin = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="G", title="AI推断", content="AI猜的", kind="user_principle", source_graph_id=gid, source_page="P1", source_fingerprint="fp1", evidence_scope="dialogue_ai_inference"),
            user_approved=True, effective_rules=rules,
        )
        ok_ai_exp, err_ai_exp = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="G", title="AI推断2", content="AI猜的2", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint="fp1", evidence_scope="dialogue_ai_inference"),
            effective_rules=rules,
        )
        ok_cand, k_cand = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="G", title="候选条目", content="反复召回不应升格", kind="candidate", source_graph_id=gid, source_page="P1", source_fingerprint="fp1"),
            effective_rules=rules,
        )
        for _ in range(3):
            recall_knowledge_compact_with_budget(conn, gid, query="候选条目", effective_rules=rules, include_candidates=True)
        st_after = conn.execute("SELECT status, kind FROM knowledge_items WHERE knowledge_id=?", (k_cand,)).fetchone()
        conn.close()
        checks["governance_ai_inference_and_no_auto_promote"] = (
            not ok_ai_prin and not ok_ai_exp and err_ai_exp == "dialogue_ai_inference_must_be_candidate_or_ai_inference"
            and ok_cand and st_after == ("candidate", "candidate")
        )

    print(json.dumps({"result": "PASS" if all(checks.values()) else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
