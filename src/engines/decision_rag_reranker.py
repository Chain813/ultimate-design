"""Privacy-safe semantic RAG reranker powered by Gemini Decision 2 (`gemini-decision-2`)."""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from src.engines.decision_client import DecisionClient, DecisionClientError

logger = logging.getLogger("ultimateDESIGN.engines.decision_rag_reranker")

MAX_CANDIDATES = 10
MAX_SNIPPET_CHARS = 380
CONFIDENCE_THRESHOLD = 0.75

_VERDICT_CACHE_LOCK = threading.Lock()
_VERDICT_CACHE: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}


def get_rag_decision_mode() -> str:
    """Return active Decision RAG mode: 'off' (default), 'shadow', or 'active'."""
    raw = os.environ.get("UD_DECISION_RAG_MODE", "off").strip().lower()
    if raw in ("shadow", "active"):
        return raw
    return "off"


def create_decision_client() -> DecisionClient:
    """Factory wrapper (kept patchable for offline unit tests)."""
    return DecisionClient()


def _sanitize_chunk_snippet(raw_text: str) -> str:
    cleaned = " ".join(str(raw_text or "").split())
    if len(cleaned) <= MAX_SNIPPET_CHARS:
        return cleaned
    return cleaned[:MAX_SNIPPET_CHARS].rstrip()


def store_verdicts(query: str, top_k: int, verdicts_by_source: dict[str, dict[str, Any]]) -> None:
    key = (str(query or "").strip(), int(top_k))
    with _VERDICT_CACHE_LOCK:
        _VERDICT_CACHE[key] = dict(verdicts_by_source)
        if len(_VERDICT_CACHE) > 64:
            oldest = next(iter(_VERDICT_CACHE))
            _VERDICT_CACHE.pop(oldest, None)


def lookup_stored_verdicts(query: str, top_k: int = 3) -> dict[str, dict[str, Any]]:
    key = (str(query or "").strip(), int(top_k))
    with _VERDICT_CACHE_LOCK:
        cached = _VERDICT_CACHE.get(key)
        if cached is not None:
            return dict(cached)
        # Fallback to latest entry matching query text
        for (q_key, _k), val in reversed(list(_VERDICT_CACHE.items())):
            if q_key == key[0]:
                return dict(val)
    return {}


def rerank_candidates_with_decision2(
    *,
    query: str,
    baseline_pairs: list[tuple[str, float]],
    filtered_db: dict[str, dict[str, Any]],
    scope_meta_map: dict[str, dict[str, str]],
    active_city: str,
    active_name: str,
    text_cleaner: Any = None,
) -> tuple[list[tuple[str, float]], dict[str, dict[str, Any]]]:
    """Evaluate top up to 10 RRF candidates in one batched Decision 2 request.

    Strictly strips coordinates, geometries, DXF paths, and project file metadata.
    Never modifies order/scores in 'shadow' mode or on low confidence / upstream errors.
    """
    mode = get_rag_decision_mode()
    if mode == "off" or not baseline_pairs:
        return list(baseline_pairs), {}

    eval_pairs = list(baseline_pairs[:MAX_CANDIDATES])
    eval_cids = [cid for cid, _ in eval_pairs]

    questions: dict[str, dict[str, Any]] = {}
    cid_by_qkey: dict[str, str] = {}
    prompt_lines = [
        f"当前规划城市：{active_city or '未指定'}；当前项目场地：{active_name or '未指定'}",
        f"用户检索需求：{str(query or '').strip()[:300]}",
    ]

    for idx, cid in enumerate(eval_cids):
        p_info = filtered_db.get(cid) or {}
        source = str(p_info.get("source", "") or "").strip()[:140]
        raw_content = str(p_info.get("content", "") or "")
        if callable(text_cleaner):
            try:
                raw_content = str(text_cleaner(raw_content) or "")
            except Exception:
                pass
        snippet = _sanitize_chunk_snippet(raw_content)
        sc_meta = scope_meta_map.get(cid) or {"scope": "national", "city": "全国"}
        scope_label = str(sc_meta.get("scope", "national"))
        city_label = str(sc_meta.get("city", "全国"))

        qkey = f"cand_{idx}"
        cid_by_qkey[qkey] = cid
        questions[qkey] = {
            "type": "choice",
            "instructions": (
                f"评估候选条款 {qkey}｜来源：{source}｜作用域：{scope_label}({city_label})｜摘录：{snippet}"
            ),
            "criteria": {
                "local_applicable": f"与规划问题直接相关，且属于全国通用规范或适用于「{active_city or '当前城市'}」/当前项目",
                "cross_region_reference": "涉及相关城市规划指标，但明确属于外地城市或特定异地片区先例，仅供异地参照",
                "irrelevant": "仅因关键词偶合命中，实际属于不相干工程领域或无法解答当前规划提问",
            },
        }

    if not questions:
        return list(baseline_pairs), {}

    try:
        client = create_decision_client()
        resp = client.decide(
            input_data="\n".join(prompt_lines),
            questions=questions,
        )
    except (DecisionClientError, Exception) as exc:
        logger.warning("Decision 2 RAG reranker degraded cleanly to RRF baseline: %s", exc)
        return list(baseline_pairs), {}

    verdicts_by_cid: dict[str, dict[str, Any]] = {}
    scored_rows: list[tuple[float, int, str, float]] = []

    for idx, (cid, base_score) in enumerate(baseline_pairs):
        qkey = f"cand_{idx}"
        if idx < len(eval_pairs) and qkey in resp.answers:
            ans = resp.answers[qkey]
            verdict = str(ans.get("choice", "cross_region_reference"))
            conf = float(ans.get("confidence", 0.0))
            applied = mode == "active" and conf >= CONFIDENCE_THRESHOLD
            if applied:
                if verdict == "local_applicable":
                    adj_score = float(base_score) * 2.5
                elif verdict == "cross_region_reference":
                    adj_score = float(base_score) * 0.45
                else:
                    adj_score = float(base_score) * 0.05
            else:
                adj_score = float(base_score)

            verdicts_by_cid[cid] = {
                "verdict": verdict,
                "confidence": conf,
                "mode": mode,
                "applied": applied,
                "probabilities": dict(ans.get("probabilities") or {}),
            }
            scored_rows.append((adj_score, -idx, cid, adj_score))
        else:
            scored_rows.append((float(base_score), -idx, cid, float(base_score)))

    if mode == "shadow":
        return list(baseline_pairs), verdicts_by_cid

    scored_rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
    reranked = [(cid, adj_score) for _s, _neg_idx, cid, adj_score in scored_rows]
    return reranked, verdicts_by_cid


__all__ = [
    "CONFIDENCE_THRESHOLD",
    "MAX_CANDIDATES",
    "create_decision_client",
    "get_rag_decision_mode",
    "lookup_stored_verdicts",
    "rerank_candidates_with_decision2",
    "store_verdicts",
]
