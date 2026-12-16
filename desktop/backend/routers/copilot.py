"""Global AI Planning Copilot router with Hybrid RAG citation cards and Stage Bus context."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from desktop.backend.deps import sse_response, verify_session_token
from src.config.site import get_site_city, get_site_desc, get_site_district, get_site_name
from src.core.runtime_adapter import get_active_project_id, runtime_state
from src.engines.llm_engine import (
    LLM_UNCONFIGURED_MESSAGE,
    call_llm_engine_stream,
    is_llm_configured,
    is_llm_error_text,
)
from src.workflow.stage_data_bus import load_stage_output

logger = logging.getLogger("ultimateDESIGN.backend.copilot")

router = APIRouter(
    prefix="/api/v1/copilot",
    tags=["copilot"],
    dependencies=[Depends(verify_session_token)],
)


def _get_history_list() -> list[dict[str, Any]]:
    hist = runtime_state.get("copilot_history")
    if not isinstance(hist, list):
        hist = []
        runtime_state["copilot_history"] = hist
    return hist


def _build_stage_bus_summary() -> str:
    import src.workflow.stage_data_bus as sdb

    bus: dict[str, Any] = {}
    if hasattr(sdb, "get_stage_bus"):
        try:
            bus = sdb.get_stage_bus() or {}
        except Exception:
            bus = {}
    elif hasattr(sdb, "_bus"):
        try:
            bus = sdb._bus() or {}
        except Exception:
            bus = {}

    if not bus:
        return "当前工程暂未产生阶段推演记录。"

    lines: list[str] = []
    for k, v in sorted(bus.items()):
        val_str = str(v)
        if len(val_str) > 220:
            val_str = val_str[:220] + "..."
        lines.append(f"- {k}: {val_str}")
    return "\n".join(lines[:30])


@router.get("/history")
def get_copilot_history() -> dict[str, Any]:
    """Return the global AI Copilot conversation history for the active project."""
    history = _get_history_list()
    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "count": len(history),
        "history": history,
        "messages": history,
    }


@router.delete("/history")
def clear_copilot_history() -> dict[str, Any]:
    """Clear the global AI Copilot conversation history for the active project."""
    runtime_state["copilot_history"] = []
    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "history": [],
        "messages": [],
    }


@router.post("/chat/stream")
def stream_copilot_chat(payload: dict[str, Any] = Body(default_factory=dict)):
    """Stream SSE response from global AI Copilot grounded in Hybrid RAG citations and Stage Bus."""
    user_msg = str(
        payload.get("message") or payload.get("prompt") or payload.get("query") or ""
    ).strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="消息内容 message 不能为空")
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)

    active_stage = payload.get("active_stage") or payload.get("stage")
    active_stage_str = str(active_stage).strip() if active_stage is not None else None

    # 1. Hybrid RAG legal retrieval
    verdict_map: dict[str, dict[str, Any]] = {}
    try:
        from src.engines.rag_engine import get_decision_verdicts_for_query, retrieve_rag_context

        rag_hits = retrieve_rag_context(user_msg, top_k=4) or []
        verdict_map = get_decision_verdicts_for_query(user_msg, top_k=4) or {}
    except Exception as exc:
        logger.warning("Copilot RAG retrieval warning: %s", exc)
        rag_hits = []

    citations: list[dict[str, Any]] = []
    rag_context_lines: list[str] = []
    for score, content, source in rag_hits:
        cit_entry: dict[str, Any] = {
            "score": float(score),
            "content": str(content),
            "source": str(source),
        }
        verdict = verdict_map.get(str(source))
        if verdict:
            cit_entry["decision_verdict"] = verdict
        citations.append(cit_entry)
        rag_context_lines.append(f"[法规来源: {source}]\n{content}")

    rag_context_str = "\n\n".join(rag_context_lines) if rag_context_lines else "未命中特定条文，适用国家通用城市更新技术标准。"

    # 2. Gather current project & stage bus context
    city_name = get_site_city() or "长春"
    site_name = get_site_name() or "伪满皇宫周边历史文化街区"
    district_name = get_site_district() or "宽城区"
    site_desc = get_site_desc() or "历史文脉保护与城市有机更新重点片区"
    target_plot = load_stage_output("04", "target_plot", None)
    bus_ctx = _build_stage_bus_summary()

    system_prompt = (
        f"你是 UltimateDESIGN-Copilot，常驻于桌面规划工作站的顶尖 AI 城乡规划副驾。\n"
        f"【当前项目背景】\n"
        f"- 城市与片区：{city_name}市{district_name}{site_name}\n"
        f"- 场地特征：{site_desc}\n"
        f"- 当前所处阶段：{active_stage_str or '全局指挥台'}\n\n"
        f"【阶段数据总线 (Stage Bus) 实时指标】\n"
        f"{bus_ctx}\n\n"
        f"【混合 RAG 法规检索条文】\n"
        f"{rag_context_str}\n\n"
        f"【回答要求】\n"
        f"1. 紧密结合当前锁定靶向地块指标与上方检索到的法规条文编号；\n"
        f"2. 若引用异地参考先例，须注明【提示：异地参考先例，非本市法定标准】；\n"
        f"3. 专业、精炼、结构清晰。"
    )

    history = _get_history_list()
    recent_openai_history = [
        {"role": m.get("role", "user"), "content": str(m.get("content", ""))}
        for m in history[-6:]
        if isinstance(m, dict) and m.get("role") in ("user", "assistant")
    ]

    def _gen():
        yield {
            "type": "citations",
            "active_stage": active_stage_str,
            "citations": citations,
        }

        accumulated = ""
        error_msg = ""

        try:
            for chunk in call_llm_engine_stream(
                prompt=user_msg,
                system_prompt=system_prompt,
                model="deepseek-v4-pro",
                history=recent_openai_history,
            ):
                piece = str(chunk or "")
                if not accumulated and is_llm_error_text(piece):
                    error_msg = piece.strip()
                    break
                accumulated += piece
                if is_llm_error_text(accumulated):
                    error_msg = accumulated.strip()
                    break
                yield {"type": "token", "content": piece, "token": piece}
        except Exception as exc:
            logger.warning("Copilot stream error: %s", exc)
            error_msg = str(exc) or "AI 规划助手调用失败，请检查网络连接或大模型配置。"

        if error_msg or is_llm_error_text(accumulated):
            yield {
                "type": "error",
                "active_stage": active_stage_str,
                "message": error_msg or "大模型未返回有效回答，请检查模型配置或账户余额后重试。",
            }
            return

        cur_history = _get_history_list()
        cur_history.append({
            "role": "user",
            "content": user_msg,
            "active_stage": active_stage_str,
        })
        cur_history.append({
            "role": "assistant",
            "content": accumulated,
            "active_stage": active_stage_str,
            "citations": citations,
        })
        if len(cur_history) > 50:
            runtime_state["copilot_history"] = cur_history[-50:]

        yield {
            "type": "done",
            "active_stage": active_stage_str,
            "content": accumulated,
            "answer": accumulated,
            "citations": citations,
            "history_length": len(_get_history_list()),
        }

    return sse_response(_gen())
