"""Global AI Planning Copilot router with Hybrid RAG citation cards, local persistence, and cloud sync."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading
from typing import Any
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException

from desktop.backend.deps import sse_response, verify_session_token
from desktop.backend.routers.urban_draw_chat_sync import (
    get_chat_sync_coordinator,
    merge_messages_by_id,
)
from src.config import paths as _paths_mod
from src.config.site import get_site_city, get_site_desc, get_site_district, get_site_name
from src.core.runtime_adapter import get_active_project_id, runtime_state
from src.engines.llm_engine import (
    LLM_UNCONFIGURED_MESSAGE,
    call_llm_engine_stream,
    call_llm_engine_stream_events,
    is_llm_configured,
    is_llm_error_text,
    normalize_thinking_level_for_model,
)
from src.workflow.stage_data_bus import load_stage_output

logger = logging.getLogger("ultimateDESIGN.backend.copilot")

router = APIRouter(
    prefix="/api/v1/copilot",
    tags=["copilot"],
    dependencies=[Depends(verify_session_token)],
)

_COPILOT_LOCK = threading.RLock()
_MAX_PROJECT_HISTORY = 100
_ORIG_GET_WRITABLE_OUTPUT_DIR = _paths_mod.get_writable_output_dir
get_writable_output_dir = _ORIG_GET_WRITABLE_OUTPUT_DIR
_ORIG_CALL_LLM_ENGINE_STREAM = call_llm_engine_stream
_CHARGED_YUAN_RE = re.compile(r"^\d{1,8}(?:\.\d{1,6})?$")
_USAGE_COUNTER_FIELDS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "thought_tokens",
    "output_tokens",
    "total_tokens",
)


def _sanitize_usage_dict(raw: Any) -> dict[str, int] | None:
    """Keep only verified non-negative integer token counters; never fabricate missing zeros."""
    if not isinstance(raw, dict):
        return None
    cleaned: dict[str, int] = {}
    for field in _USAGE_COUNTER_FIELDS:
        val = raw.get(field)
        if type(val) is int and 0 <= val <= 2**53 - 1:
            cleaned[field] = val
    return cleaned or None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _resolve_output_dir() -> Path:
    if get_writable_output_dir is not _ORIG_GET_WRITABLE_OUTPUT_DIR:
        return Path(get_writable_output_dir())
    return Path(_paths_mod.get_writable_output_dir())


def _copilot_sessions_file() -> Path:
    root = _resolve_output_dir() / "copilot"
    root.mkdir(parents=True, exist_ok=True)
    return root / "sessions.json"


def _normalize_history_entry(raw: Any, *, project_id: str, index: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    role = str(raw.get("role") or "").strip().lower()
    if role == "model":
        role = "assistant"
    if role not in ("user", "assistant"):
        return None
    content = str(raw.get("content") if "content" in raw else raw.get("text", "")).strip()
    if not content:
        return None
    created_at = str(raw.get("created_at") or "").strip() or _utc_now_iso()
    raw_id = str(raw.get("id") or "").strip()
    if not raw_id:
        seed = f"{project_id}:{index}:{role}:{created_at}:{content[:64]}"
        raw_id = f"cop_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]}"
    entry: dict[str, Any] = {
        "id": raw_id,
        "role": role,
        "content": content,
        "created_at": created_at,
    }
    if raw.get("active_stage") is not None:
        entry["active_stage"] = raw.get("active_stage")
    citations = raw.get("citations")
    if isinstance(citations, list):
        entry["citations"] = citations
    if raw.get("cloud_synced") is True:
        entry["cloud_synced"] = True
    model_val = str(raw.get("model") or "").strip()[:120]
    if model_val:
        entry["model"] = model_val
    thinking_val = str(raw.get("thinking_level") or "").strip()[:32]
    if thinking_val:
        entry["thinking_level"] = thinking_val
    thought_val = raw.get("thought")
    if isinstance(thought_val, str) and thought_val.strip():
        entry["thought"] = thought_val.strip()[:16000]
    usage_val = _sanitize_usage_dict(raw.get("usage"))
    if usage_val:
        entry["usage"] = usage_val
    charged_val = str(raw.get("charged_yuan") or "").strip()
    if charged_val and _CHARGED_YUAN_RE.fullmatch(charged_val):
        entry["charged_yuan"] = charged_val
    return entry


def _load_all_sessions_unlocked() -> dict[str, list[dict[str, Any]]]:
    sf = _copilot_sessions_file()
    if not sf.exists():
        return {}
    try:
        raw = json.loads(sf.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cleaned: dict[str, list[dict[str, Any]]] = {}
            for pid, items in raw.items():
                if not isinstance(pid, str) or not isinstance(items, list):
                    continue
                norm_list = []
                for idx, item in enumerate(items[-_MAX_PROJECT_HISTORY:]):
                    norm = _normalize_history_entry(item, project_id=pid, index=idx)
                    if norm is not None:
                        norm_list.append(norm)
                cleaned[pid] = norm_list
            return cleaned
    except Exception as exc:
        logger.warning("Failed to read copilot sessions.json: %s", exc)
    return {}


def _save_all_sessions_unlocked(data: dict[str, list[dict[str, Any]]]) -> None:
    sf = _copilot_sessions_file()
    sf.parent.mkdir(parents=True, exist_ok=True)
    bounded = {
        str(pid): list(msgs[-_MAX_PROJECT_HISTORY:])
        for pid, msgs in data.items()
        if isinstance(pid, str) and isinstance(msgs, list)
    }
    tmp = sf.with_suffix(f".json.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(bounded, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, sf)
    finally:
        tmp.unlink(missing_ok=True)


def _load_project_history(project_id: str) -> list[dict[str, Any]]:
    with _COPILOT_LOCK:
        all_sessions = _load_all_sessions_unlocked()
        local_list = [dict(m) for m in all_sessions.get(project_id, [])]
        runtime_state["copilot_history"] = [dict(m) for m in local_list]
    return local_list


def _append_project_exchange(
    project_id: str,
    user_entry: dict[str, Any],
    assistant_entry: dict[str, Any],
) -> list[dict[str, Any]]:
    with _COPILOT_LOCK:
        all_sessions = _load_all_sessions_unlocked()
        entries = list(all_sessions.get(project_id, []))
        entries.append(user_entry)
        entries.append(assistant_entry)
        entries = entries[-_MAX_PROJECT_HISTORY:]
        all_sessions[project_id] = entries
        _save_all_sessions_unlocked(all_sessions)
        persisted = [dict(m) for m in entries]
        runtime_state["copilot_history"] = [dict(m) for m in persisted]
    return persisted


def _clear_project_history(project_id: str) -> None:
    with _COPILOT_LOCK:
        all_sessions = _load_all_sessions_unlocked()
        all_sessions[project_id] = []
        _save_all_sessions_unlocked(all_sessions)
        runtime_state["copilot_history"] = []


def _get_merged_project_history(project_id: str) -> list[dict[str, Any]]:
    local_history = _load_project_history(project_id)
    try:
        remote_history = get_chat_sync_coordinator().get_cached_copilot_messages(project_id)
    except Exception as exc:
        logger.debug("Copilot cloud history merge skipped: %s", exc)
        remote_history = []
    if not remote_history:
        return local_history
    merged = merge_messages_by_id(local_history, remote_history)
    return merged[-_MAX_PROJECT_HISTORY:]


def _get_history_list() -> list[dict[str, Any]]:
    return _load_project_history(get_active_project_id())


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
    project_id = get_active_project_id()
    history = _get_merged_project_history(project_id)
    return {
        "status": "ok",
        "active_project_id": project_id,
        "count": len(history),
        "history": history,
        "messages": history,
    }


@router.delete("/history")
def clear_copilot_history() -> dict[str, Any]:
    """Clear the global AI Copilot conversation history for the active project."""
    project_id = get_active_project_id()
    _clear_project_history(project_id)
    try:
        get_chat_sync_coordinator().enqueue_copilot_delete(project_id)
    except Exception as exc:
        logger.debug("Copilot cloud delete enqueue skipped: %s", exc)
    return {
        "status": "ok",
        "active_project_id": project_id,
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

    project_id = get_active_project_id()
    active_stage = payload.get("active_stage") or payload.get("stage")
    active_stage_str = str(active_stage).strip() if active_stage is not None else None
    req_model = str(payload.get("model") or "").strip()[:120] or None
    req_thinking_raw = str(payload.get("thinking_level") or payload.get("reasoning_effort") or "").strip()[:32] or None
    temp_chat = bool(payload.get("temp_chat") is True or payload.get("ephemeral") is True)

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
    load_stage_output("04", "target_plot", None)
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

    history = _get_merged_project_history(project_id)
    recent_openai_history = [
        {"role": m.get("role", "user"), "content": str(m.get("content", ""))}
        for m in history[-6:]
        if isinstance(m, dict) and m.get("role") in ("user", "assistant")
    ]

    user_ts = _utc_now_iso()

    def _gen():
        yield {
            "type": "citations",
            "active_stage": active_stage_str,
            "citations": citations,
        }

        accumulated = ""
        thought_accum = ""
        error_msg = ""
        meta_model: str | None = req_model
        meta_thinking: str | None = (
            normalize_thinking_level_for_model(req_model, req_thinking_raw)
            if req_model and req_thinking_raw
            else req_thinking_raw
        )
        meta_usage: dict[str, int] | None = None
        meta_charged_yuan: str | None = None
        target_model = req_model or "deepseek-v4-pro"

        try:
            # Respect test monkeypatches on `copilot.call_llm_engine_stream` cleanly.
            if call_llm_engine_stream is not _ORIG_CALL_LLM_ENGINE_STREAM:
                for chunk in call_llm_engine_stream(
                    prompt=user_msg,
                    system_prompt=system_prompt,
                    model=target_model,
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
            else:
                for ev in call_llm_engine_stream_events(
                    prompt=user_msg,
                    system_prompt=system_prompt,
                    model=target_model,
                    history=recent_openai_history,
                    thinking_level=req_thinking_raw,
                ):
                    if not isinstance(ev, dict):
                        continue
                    ev_type = str(ev.get("type") or "")
                    if ev_type == "thought":
                        t_piece = str(ev.get("text") or "")
                        if t_piece:
                            thought_accum += t_piece
                            yield {"type": "thought", "content": t_piece, "delta": t_piece, "text": t_piece}
                    elif ev_type == "token":
                        piece = str(ev.get("text") or "")
                        if not piece:
                            continue
                        if not accumulated and is_llm_error_text(piece):
                            error_msg = piece.strip()
                            break
                        accumulated += piece
                        if is_llm_error_text(accumulated):
                            error_msg = accumulated.strip()
                            break
                        yield {"type": "token", "content": piece, "token": piece}
                    elif ev_type == "meta":
                        if isinstance(ev.get("model"), str) and ev["model"].strip():
                            meta_model = ev["model"].strip()
                        if isinstance(ev.get("thinking_level"), str) and ev["thinking_level"].strip():
                            meta_thinking = ev["thinking_level"].strip()
                        elif ev.get("thinking_level") is None and req_thinking_raw:
                            meta_thinking = None
                        meta_usage = _sanitize_usage_dict(ev.get("usage"))
                        raw_charged = str(ev.get("charged_yuan") or "").strip()
                        if raw_charged and _CHARGED_YUAN_RE.fullmatch(raw_charged):
                            meta_charged_yuan = raw_charged
                    elif ev_type == "error":
                        error_msg = str(ev.get("message") or "").strip() or "大模型调用失败"
                        break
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

        persisted_len = len(history)
        if not temp_chat:
            assistant_ts = _utc_now_iso()
            if assistant_ts < user_ts:
                assistant_ts = user_ts
            user_entry: dict[str, Any] = {
                "id": f"cop_{uuid.uuid4().hex[:12]}",
                "role": "user",
                "content": user_msg,
                "created_at": user_ts,
                "active_stage": active_stage_str,
            }
            assistant_entry: dict[str, Any] = {
                "id": f"cop_{uuid.uuid4().hex[:12]}",
                "role": "assistant",
                "content": accumulated,
                "created_at": assistant_ts,
                "active_stage": active_stage_str,
                "citations": citations,
            }
            if meta_model:
                assistant_entry["model"] = meta_model
            if meta_thinking:
                assistant_entry["thinking_level"] = meta_thinking
            if thought_accum.strip():
                assistant_entry["thought"] = thought_accum.strip()[:16000]
            if meta_usage:
                assistant_entry["usage"] = meta_usage
            if meta_charged_yuan:
                assistant_entry["charged_yuan"] = meta_charged_yuan
            persisted = _append_project_exchange(project_id, user_entry, assistant_entry)
            persisted_len = len(persisted)

            try:
                get_chat_sync_coordinator().enqueue_copilot_push(project_id, persisted)
            except Exception as exc:
                logger.debug("Copilot cloud push enqueue skipped: %s", exc)

        done_payload: dict[str, Any] = {
            "type": "done",
            "active_stage": active_stage_str,
            "content": accumulated,
            "answer": accumulated,
            "citations": citations,
            "history_length": persisted_len,
            "temp_chat": temp_chat,
        }
        if meta_model:
            done_payload["model"] = meta_model
        if meta_thinking:
            done_payload["thinking_level"] = meta_thinking
        if thought_accum.strip():
            done_payload["thought"] = thought_accum.strip()
        if meta_usage:
            done_payload["usage"] = meta_usage
        if meta_charged_yuan:
            done_payload["charged_yuan"] = meta_charged_yuan
        yield done_payload

    return sse_response(_gen())
