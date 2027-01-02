"""Autonomous Multimodal Planning Agent Runtime for UltimateDESIGN Harness L5-A.

Persists all session, message, tool call, and approval records exclusively inside
`<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` and `_DB_CONFIG` from
`desktop.backend.harness_sp1.store`. NEVER opens `workspace.duckdb` for writing.

Key capabilities:
- Session-pinned `permission_preset` (`balanced` | `read_only` | `auto_sandbox`)
- Active tool window with mid-session dynamic `load_tool_pack` support via `AgentToolRegistry`
- Relaxed turn cap (`max_turns=50` default, configurable `1..200` or `None`)
- Always-on 3-repeat normalized `(tool_name, canonical_args)` Doom-Loop Detector -> `paused_doom_loop`
- Deterministic Auto-Compaction above 75% context budget preserving system prompt, original goal,
  latest 6 messages, and ALL `receipt_id`s (logging `agent_compaction` in `orchestrator_events`)
- Optional `soft_budget_cny` / `soft_turn_interval` (`waiting_continue`) and hard `max_budget_cny`
- Multimodal `<= 1024px` PNG visual inspection attachment on vision-capable Gemini models
- Durable `approval_required` pause/resume (`approve` | `approve_modified` | `deny`)
- `evidence_revision` + `boundary_revision` staleness reporting on `get_session` / `list_sessions`
"""
from __future__ import annotations

import base64
from contextlib import closing
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
import inspect
import io
import json
import logging
from pathlib import Path
import re
from typing import Any, Iterator
from uuid import uuid4

import duckdb

from desktop.backend.harness_core.gateway import (
    AGENT_PROVIDER_MODES,
    DEFAULT_GEMINI_AGENT_MODEL,
    call_tool_chat_turn,
    is_vision_capable_model,
    normalize_agent_model,
)
from desktop.backend.harness_core.observability import (
    UsageLedgerStore,
    emit_structured_log,
)
from desktop.backend.harness_core.orchestrator import (
    _read_current_evidence_revision,
    _resolve_workspace_boundary_meta,
)
from desktop.backend.harness_r0.contracts import ContractError, canonical
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)
from src.engines.llm_engine import normalize_thinking_level_for_model

try:
    from .tool_registry import AgentToolRegistry, ToolContext, ToolRegistry, verify_tool_catalog
    from .tool_pipeline import ToolExecutionPipeline
    from .tool_packs import build_default_registry, get_optional_enhancers_status
except ImportError:  # pragma: no cover - allows syntax/module load before parallel worker merge
    AgentToolRegistry = None  # type: ignore[assignment,misc]
    ToolContext = None  # type: ignore[assignment,misc]
    ToolRegistry = None  # type: ignore[assignment,misc]
    verify_tool_catalog = None  # type: ignore[assignment]
    ToolExecutionPipeline = None  # type: ignore[assignment,misc]
    build_default_registry = None  # type: ignore[assignment]
    get_optional_enhancers_status = None  # type: ignore[assignment]

logger = logging.getLogger("ultimateDESIGN.harness.agent")

AGENT_MODES = ("general", "urban_renewal", "parcel_massing", "rural_village")
PERMISSION_PRESETS = ("balanced", "read_only", "auto_sandbox")
APPROVAL_DECISIONS = ("approve", "approve_modified", "deny")

DEFAULT_MAX_TURNS = 50
MAX_CONFIGURABLE_TURNS = 200
UNLIMITED_SAFETY_CEILING = 500
DOOM_LOOP_REPEAT_THRESHOLD = 3
COMPACTION_TRIGGER_RATIO = 0.75
COMPACTION_KEEP_RECENT = 6
MAX_VISION_IMAGE_DIM = 1024

CONTEXT_BUDGET_BY_PROVIDER: dict[str, int] = {
    "gemini_direct": 128_000,
    "urbandraw_relay": 128_000,
    "auto": 128_000,
    "deepseek": 48_000,
    "custom_openai": 32_000,
}

DEFAULT_PACKS_BY_MODE: dict[str, tuple[str, ...]] = {
    "general": (
        "pack_meta",
        "pack_workspace_bootstrap",
        "pack_ui_navigation",
        "pack_perception",
        "pack_diagnosis",
    ),
    "urban_renewal": ("pack_meta", "pack_perception", "pack_diagnosis"),
    "parcel_massing": ("pack_meta", "pack_editing_massing", "pack_statutory"),
    "rural_village": ("pack_meta", "pack_perception", "pack_statutory"),
}

_RECEIPT_ID_RE = re.compile(r"\b(?:rcpt|rec|op|s4|prop|node|study|sync|exp)_[A-Za-z0-9_.:-]{4,64}\b")

_AGENT_SYSTEM_PROMPT = (
    "你是 UltimateDESIGN 城市规划与城市设计自主规划 Agent。\n"
    "硬性准则：\n"
    "1. 严格通过已挂载的专业规划工具获取空间数据、诊断指标、强排计算与法规核查；严禁凭空编造定量数据或手写原始地块/建筑多边形坐标环。\n"
    "2. 所有定量结论必须基于工具返回并注明对应的 receipt_id；当图层、DEM、红线或统计分母缺失时，必须如实报告 insufficient_data（严禁补 0）。\n"
    "3. 若当前可见工具窗口缺少所需专业工具，可随时调用 load_tool_pack 或 search_tools 动态挂载对应工具包（例如 pack_data_acquisition、pack_core_workflow_stages、pack_aigc_studio、pack_statutory、pack_editing_massing、pack_strategy_collab、pack_visual_delivery、pack_modeling_dcc、pack_reporting_media）；概要 PPT 与视频生成工具仅在用户明确要求时调用。\n"
    "4. 发现日照、消防、三线或容积率等合规冲突（blocked）时，应主动调用参数优化工具进行自我修正并重新核查直至通过（ok）。\n"
    "5. 需要持久化方案、执行工作区写入（workspace_write）、外部写操作（Stage 11 落账、本机 DCC 实时桥接同步）或付费媒体生成前，清晰说明拟变更内容、依据与预估费用，等待用户审批确认。\n"
    "6. 当工程缺少研究红线、基础底图或目标地块等前置条件时，绝不只说“无法执行”；必须立即调用 propose_ui_action 发送可点击按钮（如 open_redline_drawer、import_layer、fetch_base_data、open_data_guide、load_demo_case），或调用 geocode_place_and_propose_redline 引导用户一步步从 0 到 1 完成。\n"
    "7. 最终综合答复需采用清晰整洁的 Markdown 与中文规划专业术语排版，严禁向用户倾倒原始 JSON，并注明所有关键 receipt_id。"
)


def _build_session_system_prompt(project_id: str) -> str:
    return (
        f"{_AGENT_SYSTEM_PROMPT}\n"
        f"当前工程上下文：project_id={project_id}（调用工具时可选的 project_id 参数可省略，若显式填写必须严格使用 \"{project_id}\"）。"
    )


def _sanitize_json_state(obj: Any, *, max_bytes: int = 512_000) -> dict[str, Any]:
    """Return a JSON-safe deep copy of session scratch `extra` state bounded to `max_bytes`."""
    if not isinstance(obj, dict) or not obj:
        return {}
    safe: dict[str, Any] = {}
    for k, v in obj.items():
        if not isinstance(k, str) or k.startswith("_"):
            continue
        try:
            encoded = json.dumps(v, ensure_ascii=False, allow_nan=False)
            if len(encoded.encode("utf-8")) <= max_bytes:
                safe[k] = json.loads(encoded)
        except Exception:
            continue
    return safe


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _estimate_tokens(text: Any) -> int:
    """Fast deterministic token estimate (~3.5 chars/token CJK-safe average)."""
    if text is None:
        return 0
    if isinstance(text, str):
        return max(1, (len(text) + 2) // 3) if text else 0
    try:
        raw = json.dumps(text, ensure_ascii=False, default=str)
    except Exception:
        raw = str(text)
    return max(1, (len(raw) + 2) // 3) if raw else 0


_BREAKDOWN_FIELDS = (
    "input_tokens",
    "cache_read_tokens",
    "thought_tokens",
    "output_tokens",
    "total_tokens",
)


def _clean_usage_snapshot(raw: Any) -> dict[str, int] | None:
    """Return sparse verified non-negative int token counters (never fabricate missing zeros)."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, int] = {}
    for key in _BREAKDOWN_FIELDS:
        val = raw.get(key)
        if type(val) is int and val >= 0:
            out[key] = val
    return out or None


def _accumulate_token_breakdown(
    existing: Any,
    delta: dict[str, int] | None,
) -> dict[str, int] | None:
    base = _clean_usage_snapshot(existing) or {}
    if not delta:
        return base or None
    merged = dict(base)
    for key in _BREAKDOWN_FIELDS:
        if key in delta:
            merged[key] = merged.get(key, 0) + delta[key]
    return merged or None


def _json_loads_safe(raw: str | None, default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _init_agent_tables(db: duckdb.DuckDBPyConnection) -> None:
    """Initialize all 4 L5-A agent tables inside harness-proposals.duckdb."""
    _init_tables(db)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_sessions (
            session_id VARCHAR PRIMARY KEY,
            project_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            mode VARCHAR NOT NULL,
            permission_preset VARCHAR NOT NULL,
            provider_mode VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            loaded_packs_json VARCHAR NOT NULL,
            turn_count BIGINT NOT NULL,
            total_tokens BIGINT NOT NULL,
            total_cost_cny DOUBLE NOT NULL,
            max_turns BIGINT,
            soft_budget_cny DOUBLE,
            max_budget_cny DOUBLE,
            boundary_revision VARCHAR,
            project_version BIGINT,
            evidence_revision BIGINT NOT NULL,
            config_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_messages (
            msg_id VARCHAR PRIMARY KEY,
            session_id VARCHAR NOT NULL,
            seq BIGINT NOT NULL,
            role VARCHAR NOT NULL,
            content VARCHAR,
            tool_calls_json VARCHAR,
            tool_call_id VARCHAR,
            compacted BOOLEAN NOT NULL,
            token_estimate BIGINT NOT NULL,
            created_at VARCHAR NOT NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_tool_calls (
            call_id VARCHAR PRIMARY KEY,
            session_id VARCHAR NOT NULL,
            turn_index BIGINT NOT NULL,
            tool_name VARCHAR NOT NULL,
            pack_id VARCHAR,
            risk_level VARCHAR,
            arguments_json VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            guard_decision VARCHAR,
            reason_code VARCHAR,
            receipt_id VARCHAR,
            result_summary_json VARCHAR,
            overlay_geojson_json VARCHAR,
            duration_ms BIGINT,
            created_at VARCHAR NOT NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_approvals (
            approval_id VARCHAR PRIMARY KEY,
            session_id VARCHAR NOT NULL,
            call_id VARCHAR NOT NULL,
            tool_name VARCHAR NOT NULL,
            risk_level VARCHAR NOT NULL,
            arguments_json VARCHAR NOT NULL,
            preview_summary VARCHAR,
            estimated_cost_cny DOUBLE,
            status VARCHAR NOT NULL,
            decision_note VARCHAR,
            modified_arguments_json VARCHAR,
            created_at VARCHAR NOT NULL,
            resolved_at VARCHAR
        )
        """
    )


def _canonical_fingerprint(tool_name: str, arguments: dict[str, Any]) -> str:
    try:
        args_str = canonical(arguments)
    except Exception:
        args_str = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
    return f"{tool_name}::{args_str}"


def _result_digest(payload: Any) -> str:
    try:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:
        encoded = str(payload)
    return sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _extract_receipt_ids(text: str | None) -> list[str]:
    if not text:
        return []
    return list(dict.fromkeys(_RECEIPT_ID_RE.findall(text)))


def _encode_png_for_vision(raw_path_or_url: str, *, allowed_roots: tuple[Path, ...]) -> str | None:
    """Load and downscale a rendered PNG (<= 1024px) to a base64 data URL for Gemini vision inspection."""
    raw = str(raw_path_or_url or "").strip()
    if not raw:
        return None
    if raw.startswith("data:image/png;base64,") or raw.startswith("data:image/jpeg;base64,") or raw.startswith("data:image/webp;base64,"):
        return raw
    candidate = Path(raw)
    if not candidate.is_file() or candidate.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        return None
    try:
        resolved = candidate.resolve()
        if allowed_roots and not any(
            resolved == root.resolve() or root.resolve() in resolved.parents
            for root in allowed_roots
            if root is not None
        ):
            return None
        from PIL import Image

        with Image.open(resolved) as img:
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            w, h = img.size
            if max(w, h) > MAX_VISION_IMAGE_DIM:
                scale = MAX_VISION_IMAGE_DIM / float(max(w, h))
                img = img.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/png;base64,{b64}"
    except Exception:
        return None


def _extract_vision_image_from_result(
    raw_result: Any,
    *,
    allowed_roots: tuple[Path, ...],
) -> str | None:
    """Detect a rendered PNG artifact path or data URL returned by visual tools."""
    if not isinstance(raw_result, dict):
        return None
    for key in ("vision_data_url", "image_data_url", "preview_data_url"):
        val = raw_result.get(key)
        if isinstance(val, str) and val.startswith("data:image/"):
            return val
    for key in ("image_path", "preview_path", "rendered_png_path", "board_path", "output_path", "png_path"):
        val = raw_result.get(key)
        if isinstance(val, str) and val.strip():
            encoded = _encode_png_for_vision(val, allowed_roots=allowed_roots)
            if encoded:
                return encoded
    artifacts = raw_result.get("artifacts")
    if isinstance(artifacts, dict):
        for v in artifacts.values():
            if isinstance(v, str) and v.lower().endswith(".png"):
                encoded = _encode_png_for_vision(v, allowed_roots=allowed_roots)
                if encoded:
                    return encoded
    return None


def _to_plain_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return dict(obj)
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return dict(obj.to_dict())
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in vars(obj).items() if not k.startswith("_")}
    return {"value": obj}


class AutonomousAgentRuntime:
    """Durable multi-turn autonomous planning agent runtime backed by `harness-proposals.duckdb`."""

    def __init__(
        self,
        folder: Path | str,
        project_id: str,
        *,
        engine: Any = None,
        registry: Any = None,
        pipeline: Any = None,
    ):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")
        self.engine = engine
        self._registry = registry
        self._pipeline = pipeline
        self._session_extras: dict[str, dict[str, Any]] = {}

    @property
    def registry(self) -> Any:
        return self._get_registry()

    @property
    def pipeline(self) -> Any:
        return self._get_pipeline()

    def _get_registry(self) -> Any:
        if self._registry is None:
            if build_default_registry is None:
                raise StoreError("TOOL_REGISTRY_UNAVAILABLE", 500)
            self._registry = build_default_registry(
                include_extensions=True,
                include_platform_packs=True,
            )
        return self._registry

    def _get_pipeline(self) -> Any:
        if self._pipeline is None:
            if ToolExecutionPipeline is None:
                raise StoreError("TOOL_PIPELINE_UNAVAILABLE", 500)
            reg = self._get_registry()
            sig = inspect.signature(ToolExecutionPipeline.__init__)
            params = sig.parameters
            kwargs: dict[str, Any] = {}
            if "registry" in params:
                kwargs["registry"] = reg
            if "folder" in params:
                kwargs["folder"] = self.folder
            if "project_id" in params:
                kwargs["project_id"] = self.project_id
            if "engine" in params:
                kwargs["engine"] = self.engine
            self._pipeline = ToolExecutionPipeline(**kwargs)
        return self._pipeline

    def _build_agent_registry(
        self,
        mode: str,
        loaded_packs: list[str] | None = None,
        extra_loaded_packs: list[str] | None = None,
    ) -> Any:
        reg = self._get_registry()
        if AgentToolRegistry is None:
            raise StoreError("TOOL_REGISTRY_UNAVAILABLE", 500)
        sig = inspect.signature(AgentToolRegistry.__init__)
        params = sig.parameters
        kwargs: dict[str, Any] = {}
        if "mode" in params:
            kwargs["mode"] = mode
        try:
            agent_reg = AgentToolRegistry(reg, **kwargs)
        except TypeError:
            agent_reg = AgentToolRegistry(reg)

        initial_lru = self._extract_active_lru_packs(agent_reg, [])
        current_packs = set(self._extract_loaded_packs(agent_reg, []))
        packs_to_add: list[str] = []
        if extra_loaded_packs:
            clean_extra = list(
                dict.fromkeys(
                    str(p).strip()
                    for p in extra_loaded_packs
                    if str(p).strip() and str(p).strip() != "pack_meta"
                )
            )
            extra_set = set(clean_extra)
            loaded_set = {str(p).strip() for p in (loaded_packs or []) if str(p).strip()}
            if hasattr(agent_reg, "unload_pack"):
                for dp in initial_lru:
                    if dp not in extra_set and (not loaded_set or dp not in loaded_set):
                        try:
                            agent_reg.unload_pack(dp)
                        except Exception:
                            pass
            remaining_lru = self._extract_active_lru_packs(agent_reg, [])
            keep_prefix = 0
            while (
                keep_prefix < len(remaining_lru)
                and keep_prefix < len(clean_extra)
                and remaining_lru[keep_prefix] == clean_extra[keep_prefix]
            ):
                keep_prefix += 1
            packs_to_add.extend(clean_extra[keep_prefix:])
        elif loaded_packs:
            default_mode_packs = set(DEFAULT_PACKS_BY_MODE.get(mode, DEFAULT_PACKS_BY_MODE["general"]))
            for pid in loaded_packs:
                if pid not in current_packs and pid not in default_mode_packs and pid != "pack_meta":
                    packs_to_add.append(pid)
        if hasattr(agent_reg, "load_pack"):
            for pid in packs_to_add:
                try:
                    agent_reg.load_pack(pid)
                except Exception:
                    pass
        return agent_reg

    @staticmethod
    def _extract_loaded_packs(agent_reg: Any, fallback: list[str]) -> list[str]:
        for attr in ("loaded_packs", "active_packs"):
            val = getattr(agent_reg, attr, None)
            if callable(val):
                val = val()
            if isinstance(val, (list, tuple, set, frozenset)):
                packs = [str(p) for p in val if str(p).strip()]
                if packs:
                    return list(dict.fromkeys(packs))
        return list(dict.fromkeys(fallback))

    @classmethod
    def _extract_active_lru_packs(cls, agent_reg: Any, fallback: list[str]) -> list[str]:
        """Extract ONLY currently active non-meta pack IDs in exact LRU -> MRU order."""
        lru_fn = getattr(agent_reg, "active_lru_packs", None)
        if callable(lru_fn):
            val = lru_fn()
            if isinstance(val, (list, tuple)):
                return list(dict.fromkeys(str(p) for p in val if str(p).strip() and str(p) != "pack_meta"))
        raw_lru = getattr(agent_reg, "_pack_lru", None)
        active = cls._extract_loaded_packs(agent_reg, fallback)
        if isinstance(raw_lru, (list, tuple)):
            active_set = set(active)
            ordered = [str(p) for p in raw_lru if str(p).strip() and str(p) != "pack_meta" and str(p) in active_set]
            for p in active:
                if p != "pack_meta" and p not in ordered:
                    ordered.append(p)
            return ordered
        return [p for p in active if p != "pack_meta"]

    def _load_session_extra(self, session: dict[str, Any]) -> dict[str, Any]:
        sid = session["session_id"]
        if sid not in self._session_extras:
            cfg = session.get("config") or {}
            persisted = cfg.get("ctx_extra")
            self._session_extras[sid] = dict(persisted) if isinstance(persisted, dict) else {}
        return self._session_extras[sid]

    def _sync_session_extra(self, session_id: str, cfg: dict[str, Any], tool_ctx: Any) -> None:
        extra_obj = tool_ctx.get("extra") if isinstance(tool_ctx, dict) else getattr(tool_ctx, "extra", None)
        if not isinstance(extra_obj, dict):
            return
        self._session_extras[session_id] = extra_obj
        sanitized = _sanitize_json_state(extra_obj)
        if sanitized != cfg.get("ctx_extra"):
            cfg["ctx_extra"] = sanitized

    def _build_tool_context(
        self,
        *,
        session: dict[str, Any],
        agent_registry: Any,
        trace_id: str,
        turn_index: int = 0,
    ) -> Any:
        session_extra = self._load_session_extra(session)
        if ToolContext is None:
            return {
                "project_id": self.project_id,
                "folder": self.folder,
                "project_dir": self.folder,
                "engine": self.engine,
                "session_id": session["session_id"],
                "permission_preset": session["permission_preset"],
                "agent_registry": agent_registry,
                "agent_tools": agent_registry,
                "trace_id": trace_id,
                "turn_index": turn_index,
                "extra": session_extra,
            }
        cfg = session.get("config") or {}
        candidates: dict[str, Any] = {
            "project_id": self.project_id,
            "folder": self.folder,
            "project_dir": self.folder,
            "engine": self.engine,
            "session_id": session["session_id"],
            "mode": session["mode"],
            "permission_preset": session["permission_preset"],
            "agent_registry": agent_registry,
            "agent_tools": agent_registry,
            "registry": self._get_registry(),
            "trace_id": trace_id,
            "turn_index": int(turn_index),
            "boundary_revision": session.get("boundary_revision"),
            "project_version": session.get("project_version"),
            "allow_remote_summary": bool(cfg.get("allow_remote_summary", False)),
            "public_data_confirmed": bool(cfg.get("public_data_confirmed", False)),
            "extra": session_extra,
        }
        sig = inspect.signature(ToolContext)
        kwargs = {k: v for k, v in candidates.items() if k in sig.parameters}
        return ToolContext(**kwargs)

    def _execute_tool_through_pipeline(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        ctx: Any,
        session: dict[str, Any],
        agent_registry: Any,
        turn_snapshot: Any,
        turn_index: int,
        call_id: str,
        trace_id: str,
        approved_override: bool = False,
    ) -> dict[str, Any]:
        pipeline = self._get_pipeline()
        reg = self._get_registry()
        tool_def = reg.get(tool_name) if hasattr(reg, "get") else None
        pack_id = getattr(tool_def, "pack_id", None) if tool_def is not None else None
        risk_level = getattr(tool_def, "risk_level", None) if tool_def is not None else None

        sig = inspect.signature(pipeline.execute)
        params = sig.parameters
        all_candidates: dict[str, Any] = {
            "tool_name": tool_name,
            "name": tool_name,
            "arguments": arguments,
            "args": arguments,
            "ctx": ctx,
            "context": ctx,
            "tool_ctx": ctx,
            "permission_preset": session["permission_preset"],
            "preset": session["permission_preset"],
            "agent_registry": agent_registry,
            "turn_snapshot": turn_snapshot,
            "visible_tools": turn_snapshot,
            "allowed_tools": turn_snapshot,
            "approved": approved_override,
            "pre_approved": approved_override,
            "approved_override": approved_override,
            "approval_granted": approved_override,
            "session_id": session["session_id"],
            "turn_index": turn_index,
            "call_id": call_id,
            "trace_id": trace_id,
        }
        kwargs = {k: v for k, v in all_candidates.items() if k in params}

        raw = pipeline.execute(**kwargs)
        res = _to_plain_dict(raw)

        guard_decision = str(res.get("guard_decision") or res.get("decision") or "approve").strip().lower()
        status = str(res.get("status") or ("waiting_approval" if guard_decision == "ask" else "ok")).strip().lower()
        reason_code = res.get("reason_code")
        raw_output = res.get("raw_result") if "raw_result" in res else res.get("result")
        if raw_output is None and isinstance(res.get("output"), dict):
            raw_output = res.get("output")
        if not isinstance(raw_output, dict):
            raw_output = {"status": status, "reason_code": reason_code, "output": raw_output}

        receipt_id = res.get("receipt_id") or raw_output.get("receipt_id")
        overlay_geojson = res.get("overlay_geojson") or raw_output.get("overlay_geojson")
        llm_content = res.get("llm_content")
        if llm_content is None:
            sanitized = {k: v for k, v in raw_output.items() if k != "overlay_geojson"}
            llm_content = json.dumps(sanitized, ensure_ascii=False, default=str)[:12_000]
        elif not isinstance(llm_content, str):
            llm_content = json.dumps(llm_content, ensure_ascii=False, default=str)[:12_000]

        result_summary = res.get("result_summary")
        if not isinstance(result_summary, dict):
            result_summary = {
                k: v
                for k, v in raw_output.items()
                if k not in ("overlay_geojson", "geojson", "features")
            }
            if overlay_geojson and isinstance(overlay_geojson, dict):
                result_summary.setdefault(
                    "overlay_summary",
                    {"feature_count": len(overlay_geojson.get("features") or [])},
                )

        preview_summary = (
            res.get("preview_summary")
            or res.get("approval_summary")
            or f"请求执行高风险工具 {tool_name}（风险等级：{res.get('risk_level') or risk_level or 'proposal_write'}）"
        )
        est_cost = res.get("estimated_cost_cny")
        if est_cost is None and isinstance(raw_output, dict):
            est_cost = raw_output.get("estimated_cost_cny")

        ui_actions = [
            dict(a)
            for a in (res.get("ui_actions") or raw_output.get("ui_actions") or [])
            if isinstance(a, dict) and a.get("kind")
        ]
        interactive_card = res.get("interactive_card") or raw_output.get("interactive_card")
        if not isinstance(interactive_card, dict):
            interactive_card = None

        return {
            "status": status,
            "guard_decision": guard_decision,
            "reason_code": str(reason_code) if reason_code else None,
            "receipt_id": str(receipt_id) if receipt_id else None,
            "pack_id": res.get("pack_id") or pack_id,
            "risk_level": res.get("risk_level") or risk_level or "read_only",
            "llm_content": llm_content[:12_000],
            "result_summary": result_summary,
            "raw_result": raw_output,
            "overlay_geojson": overlay_geojson if isinstance(overlay_geojson, dict) else None,
            "artifact_images": list(res.get("artifact_images") or []),
            "ui_actions": ui_actions,
            "interactive_card": interactive_card,
            "preview_summary": str(preview_summary),
            "estimated_cost_cny": float(est_cost) if isinstance(est_cost, (int, float)) else None,
            "duration_ms": int(res.get("duration_ms") or 0),
        }

    # ── Session CRUD ──────────────────────────────────────────────────────────

    def create_session(
        self,
        *,
        title: str | None = None,
        mode: str = "general",
        permission_preset: str = "balanced",
        provider_mode: str = "auto",
        model: str | None = None,
        thinking_level: str | None = None,
        enable_vision_inspect: bool = True,
        max_turns: int | None = DEFAULT_MAX_TURNS,
        soft_budget_cny: float | None = None,
        max_budget_cny: float | None = None,
        soft_turn_interval: int | None = None,
        allow_remote_summary: bool = False,
        public_data_confirmed: bool = False,
        ui_context: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_mode = str(mode or "general").strip().lower()
        if clean_mode not in AGENT_MODES:
            raise StoreError("INVALID_AGENT_MODE", 422)

        clean_preset = str(permission_preset or "balanced").strip().lower()
        if clean_preset not in PERMISSION_PRESETS:
            raise StoreError("INVALID_PERMISSION_PRESET", 422)

        clean_provider = str(provider_mode or "auto").strip().lower()
        if clean_provider not in AGENT_PROVIDER_MODES:
            raise StoreError("INVALID_PROVIDER_MODE", 422)

        if max_turns is not None:
            if isinstance(max_turns, bool) or not isinstance(max_turns, int) or max_turns < 1 or max_turns > MAX_CONFIGURABLE_TURNS:
                raise StoreError("INVALID_MAX_TURNS", 422)

        if soft_budget_cny is not None:
            if not isinstance(soft_budget_cny, (int, float)) or float(soft_budget_cny) <= 0:
                raise StoreError("INVALID_SOFT_BUDGET", 422)
            soft_budget_cny = round(float(soft_budget_cny), 6)

        if max_budget_cny is not None:
            if not isinstance(max_budget_cny, (int, float)) or float(max_budget_cny) <= 0:
                raise StoreError("INVALID_MAX_BUDGET", 422)
            max_budget_cny = round(float(max_budget_cny), 6)

        if soft_turn_interval is not None:
            if isinstance(soft_turn_interval, bool) or not isinstance(soft_turn_interval, int) or soft_turn_interval < 1:
                raise StoreError("INVALID_SOFT_TURN_INTERVAL", 422)

        norm_model = normalize_agent_model(model)
        if norm_model is None and clean_provider in ("auto", "gemini_direct", "urbandraw_relay"):
            norm_model = DEFAULT_GEMINI_AGENT_MODEL
        norm_thinking = normalize_thinking_level_for_model(norm_model, thinking_level)

        initial_packs = list(DEFAULT_PACKS_BY_MODE.get(clean_mode, DEFAULT_PACKS_BY_MODE["general"]))
        session_id = f"ags_{uuid4().hex[:12]}"
        clean_title = (str(title or "").strip()[:120]) or f"自主规划会话 ({clean_mode})"
        now = _now_iso()

        boundary_rev, project_ver = _resolve_workspace_boundary_meta(self.engine, self.project_id)

        cfg: dict[str, Any] = dict(config or {})
        cfg.update(
            {
                "model": norm_model,
                "thinking_level": norm_thinking,
                "enable_vision_inspect": bool(enable_vision_inspect),
                "allow_remote_summary": bool(allow_remote_summary),
                "public_data_confirmed": bool(public_data_confirmed),
                "soft_turn_interval": soft_turn_interval,
                "last_soft_budget_paused_at": 0.0,
                "last_soft_turn_paused_at": 0,
                "doom_streak": 0,
                "last_doom_fingerprint": None,
                "last_doom_result_hash": None,
                "compaction_digest": None,
                "compaction_count": 0,
                "extra_loaded_packs": [],
                "ctx_extra": {},
                "pending_tail_tool_calls": [],
                "token_breakdown": {},
                "actual_cost_yuan": None,
                "ui_context": dict(ui_context) if isinstance(ui_context, dict) else {},
            }
        )

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                evidence_rev = _read_current_evidence_revision(db, self.project_id)
                db.execute(
                    """
                    INSERT INTO agent_sessions(
                        session_id, project_id, title, mode, permission_preset,
                        provider_mode, status, loaded_packs_json, turn_count,
                        total_tokens, total_cost_cny, max_turns, soft_budget_cny,
                        max_budget_cny, boundary_revision, project_version,
                        evidence_revision, config_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0.0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        session_id,
                        self.project_id,
                        clean_title,
                        clean_mode,
                        clean_preset,
                        clean_provider,
                        "idle",
                        _encode(initial_packs),
                        max_turns,
                        soft_budget_cny,
                        max_budget_cny,
                        boundary_rev,
                        project_ver,
                        evidence_rev,
                        _encode(cfg),
                        now,
                        now,
                    ],
                )
                sys_msg_id = f"msg_{uuid4().hex[:12]}"
                sys_prompt = _build_session_system_prompt(self.project_id)
                db.execute(
                    """
                    INSERT INTO agent_messages(
                        msg_id, session_id, seq, role, content, tool_calls_json,
                        tool_call_id, compacted, token_estimate, created_at
                    ) VALUES (?, ?, 1, 'system', ?, NULL, NULL, FALSE, ?, ?)
                    """,
                    [
                        sys_msg_id,
                        session_id,
                        sys_prompt,
                        _estimate_tokens(sys_prompt),
                        now,
                    ],
                )

        return self.get_session(session_id)

    def _row_to_session_summary(
        self,
        row: tuple[Any, ...],
        *,
        current_evidence_rev: int,
        current_boundary_rev: str | None,
    ) -> dict[str, Any]:
        cfg = _json_loads_safe(row[17], {}) or {}
        stored_ev_rev = int(row[16] or 0)
        stored_b_rev = row[14]
        stale = bool(
            current_evidence_rev > stored_ev_rev
            or (current_boundary_rev and stored_b_rev and current_boundary_rev != stored_b_rev)
        )
        return {
            "session_id": row[0],
            "project_id": row[1],
            "title": row[2],
            "mode": row[3],
            "permission_preset": row[4],
            "provider_mode": row[5],
            "model": cfg.get("model"),
            "thinking_level": cfg.get("thinking_level"),
            "enable_vision_inspect": bool(cfg.get("enable_vision_inspect", True)),
            "status": row[6],
            "loaded_packs": _json_loads_safe(row[7], []) or [],
            "turn_count": int(row[8] or 0),
            "total_tokens": int(row[9] or 0),
            "token_breakdown": _clean_usage_snapshot(cfg.get("token_breakdown")),
            "total_cost_cny": round(float(row[10] or 0.0), 6),
            "actual_cost_yuan": cfg.get("actual_cost_yuan"),
            "max_turns": int(row[11]) if row[11] is not None else None,
            "soft_budget_cny": round(float(row[12]), 6) if row[12] is not None else None,
            "max_budget_cny": round(float(row[13]), 6) if row[13] is not None else None,
            "boundary_revision": stored_b_rev,
            "project_version": int(row[15]) if row[15] is not None else None,
            "evidence_revision": stored_ev_rev,
            "current_evidence_revision": current_evidence_rev,
            "stale": stale,
            "config": cfg,
            "created_at": row[18],
            "updated_at": row[19],
        }

    def list_sessions(self, *, limit: int = 20) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        current_boundary_rev, _ver = _resolve_workspace_boundary_meta(self.engine, self.project_id)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                current_ev_rev = _read_current_evidence_revision(db, self.project_id)
                rows = db.execute(
                    """
                    SELECT session_id, project_id, title, mode, permission_preset,
                           provider_mode, status, loaded_packs_json, turn_count,
                           total_tokens, total_cost_cny, max_turns, soft_budget_cny,
                           max_budget_cny, boundary_revision, project_version,
                           evidence_revision, config_json, created_at, updated_at
                    FROM agent_sessions
                    WHERE project_id = ?
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [
                    self._row_to_session_summary(
                        r,
                        current_evidence_rev=current_ev_rev,
                        current_boundary_rev=current_boundary_rev,
                    )
                    for r in rows
                ]

    def get_session(self, session_id: str) -> dict[str, Any]:
        sid = _check_ref(session_id, "INVALID_SESSION_ID")
        current_boundary_rev, _ver = _resolve_workspace_boundary_meta(self.engine, self.project_id)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("SESSION_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                current_ev_rev = _read_current_evidence_revision(db, self.project_id)
                row = db.execute(
                    """
                    SELECT session_id, project_id, title, mode, permission_preset,
                           provider_mode, status, loaded_packs_json, turn_count,
                           total_tokens, total_cost_cny, max_turns, soft_budget_cny,
                           max_budget_cny, boundary_revision, project_version,
                           evidence_revision, config_json, created_at, updated_at
                    FROM agent_sessions
                    WHERE project_id = ? AND session_id = ?
                    """,
                    [self.project_id, sid],
                ).fetchone()
                if row is None:
                    raise StoreError("SESSION_NOT_FOUND", 404)

                summary = self._row_to_session_summary(
                    row,
                    current_evidence_rev=current_ev_rev,
                    current_boundary_rev=current_boundary_rev,
                )

                msg_rows = db.execute(
                    """
                    SELECT msg_id, seq, role, content, tool_calls_json, tool_call_id,
                           compacted, token_estimate, created_at
                    FROM agent_messages
                    WHERE session_id = ?
                    ORDER BY seq ASC
                    """,
                    [sid],
                ).fetchall()
                messages = [
                    {
                        "msg_id": m[0],
                        "seq": int(m[1]),
                        "role": m[2],
                        "content": m[3],
                        "tool_calls": _json_loads_safe(m[4], None),
                        "tool_call_id": m[5],
                        "compacted": bool(m[6]),
                        "token_estimate": int(m[7] or 0),
                        "created_at": m[8],
                    }
                    for m in msg_rows
                ]

                tc_rows = db.execute(
                    """
                    SELECT call_id, turn_index, tool_name, pack_id, risk_level,
                           arguments_json, status, guard_decision, reason_code,
                           receipt_id, result_summary_json, overlay_geojson_json,
                           duration_ms, created_at
                    FROM agent_tool_calls
                    WHERE session_id = ?
                    ORDER BY created_at ASC, call_id ASC
                    """,
                    [sid],
                ).fetchall()
                tool_calls = [
                    {
                        "call_id": t[0],
                        "turn_index": int(t[1]),
                        "tool_name": t[2],
                        "pack_id": t[3],
                        "risk_level": t[4],
                        "arguments": _json_loads_safe(t[5], {}) or {},
                        "status": t[6],
                        "guard_decision": t[7],
                        "reason_code": t[8],
                        "receipt_id": t[9],
                        "result_summary": _json_loads_safe(t[10], None),
                        "overlay_geojson": _json_loads_safe(t[11], None),
                        "duration_ms": int(t[12]) if t[12] is not None else None,
                        "created_at": t[13],
                    }
                    for t in tc_rows
                ]

                app_rows = db.execute(
                    """
                    SELECT approval_id, call_id, tool_name, risk_level, arguments_json,
                           preview_summary, estimated_cost_cny, status, decision_note,
                           modified_arguments_json, created_at, resolved_at
                    FROM agent_approvals
                    WHERE session_id = ?
                    ORDER BY created_at ASC, approval_id ASC
                    """,
                    [sid],
                ).fetchall()
                all_approvals = [
                    {
                        "approval_id": a[0],
                        "call_id": a[1],
                        "tool_name": a[2],
                        "risk_level": a[3],
                        "arguments": _json_loads_safe(a[4], {}) or {},
                        "preview_summary": a[5],
                        "estimated_cost_cny": round(float(a[6]), 6) if a[6] is not None else None,
                        "status": a[7],
                        "decision_note": a[8],
                        "modified_arguments": _json_loads_safe(a[9], None),
                        "created_at": a[10],
                        "resolved_at": a[11],
                    }
                    for a in app_rows
                ]
                pending_approvals = [a for a in all_approvals if a["status"] == "pending"]

        summary["messages"] = messages
        summary["tool_calls"] = tool_calls
        summary["approvals"] = all_approvals
        summary["pending_approvals"] = pending_approvals
        return summary

    # ── Internal DuckDB mutation helpers ──────────────────────────────────────

    def _append_message(
        self,
        session_id: str,
        *,
        role: str,
        content: str | None,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        msg_id = f"msg_{uuid4().hex[:12]}"
        now = _now_iso()
        tc_json = _encode(tool_calls) if tool_calls else None
        tok_est = _estimate_tokens(content) + (_estimate_tokens(tc_json) if tc_json else 0)
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                row = db.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM agent_messages WHERE session_id = ?",
                    [session_id],
                ).fetchone()
                next_seq = int(row[0] if row else 0) + 1
                db.execute(
                    """
                    INSERT INTO agent_messages(
                        msg_id, session_id, seq, role, content, tool_calls_json,
                        tool_call_id, compacted, token_estimate, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, FALSE, ?, ?)
                    """,
                    [msg_id, session_id, next_seq, role, content, tc_json, tool_call_id, tok_est, now],
                )
        return {
            "msg_id": msg_id,
            "seq": next_seq,
            "role": role,
            "content": content,
            "tool_calls": tool_calls,
            "tool_call_id": tool_call_id,
            "compacted": False,
            "token_estimate": tok_est,
            "created_at": now,
        }

    def _update_session_state(
        self,
        session_id: str,
        *,
        status: str | None = None,
        loaded_packs: list[str] | None = None,
        turn_count: int | None = None,
        total_tokens: int | None = None,
        total_cost_cny: float | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        sets = ["updated_at = ?"]
        params: list[Any] = [_now_iso()]
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if loaded_packs is not None:
            sets.append("loaded_packs_json = ?")
            params.append(_encode(loaded_packs))
        if turn_count is not None:
            sets.append("turn_count = ?")
            params.append(int(turn_count))
        if total_tokens is not None:
            sets.append("total_tokens = ?")
            params.append(int(total_tokens))
        if total_cost_cny is not None:
            sets.append("total_cost_cny = ?")
            params.append(round(float(total_cost_cny), 6))
        if config is not None:
            sets.append("config_json = ?")
            params.append(_encode(config))
        params.extend([self.project_id, session_id])
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                db.execute(
                    f"UPDATE agent_sessions SET {', '.join(sets)} WHERE project_id = ? AND session_id = ? AND status != 'cancelled'",
                    params,
                )

    def _record_tool_call(
        self,
        *,
        call_id: str,
        session_id: str,
        turn_index: int,
        tool_name: str,
        pack_id: str | None,
        risk_level: str | None,
        arguments: dict[str, Any],
        status: str,
        guard_decision: str | None,
        reason_code: str | None,
        receipt_id: str | None,
        result_summary: dict[str, Any] | None,
        overlay_geojson: dict[str, Any] | None,
        duration_ms: int | None,
    ) -> None:
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                db.execute(
                    """
                    INSERT OR REPLACE INTO agent_tool_calls(
                        call_id, session_id, turn_index, tool_name, pack_id, risk_level,
                        arguments_json, status, guard_decision, reason_code, receipt_id,
                        result_summary_json, overlay_geojson_json, duration_ms, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        call_id,
                        session_id,
                        int(turn_index),
                        tool_name,
                        pack_id,
                        risk_level,
                        _encode(arguments),
                        status,
                        guard_decision,
                        reason_code,
                        receipt_id,
                        _encode(result_summary) if result_summary is not None else None,
                        _encode(overlay_geojson) if overlay_geojson is not None else None,
                        int(duration_ms) if duration_ms is not None else None,
                        _now_iso(),
                    ],
                )

    def _create_approval(
        self,
        *,
        session_id: str,
        call_id: str,
        tool_name: str,
        risk_level: str,
        arguments: dict[str, Any],
        preview_summary: str,
        estimated_cost_cny: float | None,
    ) -> dict[str, Any]:
        approval_id = f"apr_{uuid4().hex[:12]}"
        now = _now_iso()
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                db.execute(
                    """
                    INSERT INTO agent_approvals(
                        approval_id, session_id, call_id, tool_name, risk_level,
                        arguments_json, preview_summary, estimated_cost_cny, status,
                        decision_note, modified_arguments_json, created_at, resolved_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, ?, NULL)
                    """,
                    [
                        approval_id,
                        session_id,
                        call_id,
                        tool_name,
                        risk_level,
                        _encode(arguments),
                        preview_summary,
                        estimated_cost_cny,
                        now,
                    ],
                )
        return {
            "approval_id": approval_id,
            "session_id": session_id,
            "call_id": call_id,
            "tool_name": tool_name,
            "risk_level": risk_level,
            "arguments": arguments,
            "preview_summary": preview_summary,
            "estimated_cost_cny": estimated_cost_cny,
            "status": "pending",
            "created_at": now,
        }

    # ── Auto-Compaction ───────────────────────────────────────────────────────

    def _maybe_compact_context(
        self,
        session: dict[str, Any],
        *,
        trace_id: str,
    ) -> dict[str, Any] | None:
        """Deterministically compact older messages when estimated tokens exceed 75% budget.

        Always preserves:
        1. System prompt (`seq == 1` / first `system` message)
        2. Original user goal (first `user` message)
        3. Latest 6 non-compacted messages
        4. ALL `receipt_id`s from `agent_tool_calls` and compacted messages inside the receipt digest.
        Raw rows in `agent_messages` remain in DuckDB with `compacted = TRUE`.
        """
        cfg = session.get("config") or {}
        prov = str(session.get("provider_mode") or "auto").lower()
        budget = int(cfg.get("context_budget_tokens") or CONTEXT_BUDGET_BY_PROVIDER.get(prov, 48_000))
        trigger_tokens = max(1, int(budget * COMPACTION_TRIGGER_RATIO))

        active_msgs = [m for m in session.get("messages", []) if not m.get("compacted")]
        est_total = sum(int(m.get("token_estimate") or _estimate_tokens(m.get("content"))) for m in active_msgs)
        if cfg.get("compaction_digest"):
            est_total += _estimate_tokens(cfg["compaction_digest"])

        if est_total <= trigger_tokens or len(active_msgs) <= (COMPACTION_KEEP_RECENT + 2):
            return None

        system_idx = next((i for i, m in enumerate(active_msgs) if m["role"] == "system"), None)
        first_user_idx = next((i for i, m in enumerate(active_msgs) if m["role"] == "user"), None)

        keep_indices: set[int] = set()
        if system_idx is not None:
            keep_indices.add(system_idx)
        if first_user_idx is not None:
            keep_indices.add(first_user_idx)
        tail_start = max(0, len(active_msgs) - COMPACTION_KEEP_RECENT)
        # Never orphan a `role == "tool"` message from its owning `assistant` tool_calls turn
        while tail_start > 0 and active_msgs[tail_start]["role"] == "tool":
            tail_start -= 1
        for idx in range(tail_start, len(active_msgs)):
            keep_indices.add(idx)

        to_compact = [m for i, m in enumerate(active_msgs) if i not in keep_indices]
        if not to_compact:
            return None

        # Gather ALL receipt_ids across session tool calls + messages
        receipt_ids: list[str] = []
        for tc in session.get("tool_calls", []):
            rid = tc.get("receipt_id")
            if rid and str(rid) not in receipt_ids:
                receipt_ids.append(str(rid))
        for m in active_msgs:
            for rid in _extract_receipt_ids(m.get("content")):
                if rid not in receipt_ids:
                    receipt_ids.append(rid)
        prior_digest = cfg.get("compaction_digest")
        if isinstance(prior_digest, str):
            for rid in _extract_receipt_ids(prior_digest):
                if rid not in receipt_ids:
                    receipt_ids.append(rid)

        digest_lines = [
            "【历史上下文自动压缩回执摘要】",
            f"已保留所有历史回执编号（共 {len(receipt_ids)} 项）：{', '.join(receipt_ids) if receipt_ids else '无'}",
        ]
        for tc in session.get("tool_calls", [])[-20:]:
            summary_line = f"- {tc['tool_name']} [{tc['status']}]"
            if tc.get("receipt_id"):
                summary_line += f" receipt_id={tc['receipt_id']}"
            if tc.get("reason_code"):
                summary_line += f" reason={tc['reason_code']}"
            digest_lines.append(summary_line)
        digest_text = "\n".join(digest_lines)

        msg_ids = [m["msg_id"] for m in to_compact]
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                placeholders = ", ".join(["?"] * len(msg_ids))
                db.execute(
                    f"UPDATE agent_messages SET compacted = TRUE WHERE session_id = ? AND msg_id IN ({placeholders})",
                    [session["session_id"], *msg_ids],
                )

        new_cfg = dict(cfg)
        new_cfg["compaction_digest"] = digest_text
        new_cfg["compaction_count"] = int(cfg.get("compaction_count") or 0) + 1
        self._update_session_state(session["session_id"], config=new_cfg)
        session["config"] = new_cfg

        tokens_after = sum(
            int(m.get("token_estimate") or 0)
            for i, m in enumerate(active_msgs)
            if i in keep_indices
        ) + _estimate_tokens(digest_text)

        payload = {
            "session_id": session["session_id"],
            "compacted_messages": len(msg_ids),
            "tokens_before": est_total,
            "tokens_after": tokens_after,
            "context_budget_tokens": budget,
            "retained_receipt_ids": receipt_ids,
        }
        try:
            UsageLedgerStore(self.folder, self.project_id).record_event(
                trace_id=trace_id,
                event_type="agent_compaction",
                run_id=session["session_id"],
                level="INFO",
                payload=payload,
            )
        except Exception:
            emit_structured_log("agent_compaction", trace_id=trace_id, project_id=self.project_id, **payload)
        return payload

    def _build_llm_messages(
        self,
        session: dict[str, Any],
        *,
        pending_vision_urls: list[str] | None = None,
        ui_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        active_msgs = [m for m in session.get("messages", []) if not m.get("compacted")]
        cfg = session.get("config") or {}
        digest_text = cfg.get("compaction_digest")
        effective_ui_context = (
            ui_context
            if isinstance(ui_context, dict) and ui_context
            else (cfg.get("ui_context") if isinstance(cfg.get("ui_context"), dict) else None)
        )
        snapshot_block: str | None = None
        try:
            from desktop.backend.harness_core.workflow_graph import build_workspace_state_snapshot

            snapshot_block = build_workspace_state_snapshot(
                self.project_id,
                engine=self.engine,
                ui_context=effective_ui_context,
                project_dir=self.folder,
            )
        except Exception:
            snapshot_block = None

        wire: list[dict[str, Any]] = []
        inserted_digest = False
        inserted_snapshot = False
        for m in active_msgs:
            role = m["role"]
            if role == "system":
                wire.append({"role": "system", "content": str(m.get("content") or "")})
                if snapshot_block and not inserted_snapshot:
                    wire.append({"role": "system", "content": snapshot_block})
                    inserted_snapshot = True
                if digest_text and not inserted_digest:
                    wire.append({"role": "system", "content": str(digest_text)})
                    inserted_digest = True
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant"}
                tcs = m.get("tool_calls")
                if tcs:
                    entry["content"] = m.get("content") if m.get("content") else None
                    entry["tool_calls"] = tcs
                else:
                    entry["content"] = str(m.get("content") or "")
                wire.append(entry)
            elif role == "tool":
                wire.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(m.get("tool_call_id") or ""),
                        "content": str(m.get("content") or ""),
                    }
                )
            else:
                wire.append({"role": "user", "content": str(m.get("content") or "")})

        if snapshot_block and not inserted_snapshot:
            wire.insert(0, {"role": "system", "content": snapshot_block})
        if digest_text and not inserted_digest:
            wire.insert(1 if snapshot_block else 0, {"role": "system", "content": str(digest_text)})

        if pending_vision_urls:
            parts: list[dict[str, Any]] = [
                {
                    "type": "text",
                    "text": "[视觉审阅附件] 上一步工具生成了渲染图面，请结合几何指标与视觉效果进行综合核查。",
                }
            ]
            for url in pending_vision_urls[:4]:
                parts.append({"type": "image_url", "image_url": {"url": url, "detail": "auto"}})
            wire.append({"role": "user", "content": parts})

        return wire

    # ── Autonomous Loop Execution ─────────────────────────────────────────────

    def _stop_tool_batch(self, sid, result, remaining, cfg):
        """Close unused tool call IDs so the next user message has valid chat history."""
        if result.get("reason_code") not in {"TOOL_TIMEOUT", "TOOL_CANCELLED", "TOOL_BUSY"}:
            return False
        for call in remaining:
            self._append_message(
                sid, role="tool", tool_call_id=str(call["id"]),
                content='{"status":"error","reason_code":"PREVIOUS_TOOL_INTERRUPTED"}',
            )
        cfg["pending_tail_tool_calls"] = []
        status = "cancelled" if result["reason_code"] == "TOOL_CANCELLED" else "error"
        self._update_session_state(sid, status=status, config=cfg)
        return True

    def run_turn_events(
        self,
        session_id: str,
        *,
        message: str | None = None,
        continue_from_pause: bool = False,
        model: str | None = None,
        thinking_level: str | None = None,
        ui_context: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Execute autonomous tool-calling turns, yielding structured SSE event dicts."""
        sid = _check_ref(session_id, "INVALID_SESSION_ID")
        tid = str(trace_id or f"tr_{uuid4().hex[:12]}")
        session = self.get_session(sid)

        if session["status"] == "cancelled":
            raise StoreError("SESSION_CANCELLED", 409)
        if session["status"] == "waiting_approval" and session.get("pending_approvals"):
            raise StoreError("APPROVAL_PENDING", 409)

        cfg = dict(session.get("config") or {})
        cfg_changed = False
        if model is not None and str(model).strip():
            next_model = normalize_agent_model(model)
            if next_model and next_model != cfg.get("model"):
                cfg["model"] = next_model
                cfg["thinking_level"] = normalize_thinking_level_for_model(
                    next_model,
                    thinking_level if thinking_level is not None else cfg.get("thinking_level"),
                )
                cfg_changed = True
        if thinking_level is not None:
            eff_model = cfg.get("model")
            next_thinking = normalize_thinking_level_for_model(eff_model, thinking_level)
            if next_thinking != cfg.get("thinking_level"):
                cfg["thinking_level"] = next_thinking
                cfg_changed = True
        if isinstance(ui_context, dict):
            clean_ui_ctx = {k: v for k, v in ui_context.items() if v is not None}
            if clean_ui_ctx != cfg.get("ui_context"):
                cfg["ui_context"] = clean_ui_ctx
                cfg_changed = True

        if continue_from_pause:
            cfg["doom_streak"] = 0
            cfg["last_doom_fingerprint"] = None
            cfg["last_doom_result_hash"] = None
            cfg["last_soft_budget_paused_at"] = float(session.get("total_cost_cny") or 0.0)
            cfg["last_soft_turn_paused_at"] = int(session.get("turn_count") or 0)
            self._update_session_state(sid, status="running", config=cfg)
        elif cfg_changed:
            self._update_session_state(sid, status="running", config=cfg)
        else:
            self._update_session_state(sid, status="running")

        clean_msg = str(message).strip() if isinstance(message, str) else ""
        if clean_msg:
            self._append_message(sid, role="user", content=clean_msg)

        pending_vision_urls: list[str] = []
        steps_in_invocation = 0
        last_turn_usage: dict[str, int] | None = None

        while True:
            session = self.get_session(sid)
            if session["status"] == "cancelled":
                yield {
                    "event": "turn_complete",
                    "data": {
                        "session_id": sid,
                        "status": "cancelled",
                        "turn_count": session["turn_count"],
                        "total_tokens": session["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": session.get("token_breakdown"),
                        "total_cost_cny": session["total_cost_cny"],
                        "actual_cost_yuan": session.get("actual_cost_yuan"),
                        "session": session,
                    },
                }
                return

            cfg = dict(session.get("config") or {})
            turn_count = int(session["turn_count"])
            total_tokens = int(session["total_tokens"])
            total_cost_cny = float(session["total_cost_cny"])
            max_turns = session.get("max_turns")
            max_budget_cny = session.get("max_budget_cny")
            soft_budget_cny = session.get("soft_budget_cny")
            soft_turn_interval = cfg.get("soft_turn_interval")

            # Hard turn limit
            effective_max_turns = max_turns if max_turns is not None else UNLIMITED_SAFETY_CEILING
            if turn_count >= effective_max_turns or steps_in_invocation >= UNLIMITED_SAFETY_CEILING:
                self._update_session_state(sid, status="paused_max_turns")
                updated = self.get_session(sid)
                pause_payload = {
                    "session_id": sid,
                    "reason": "max_turns_reached",
                    "turn_count": turn_count,
                    "max_turns": max_turns,
                    "total_tokens": updated["total_tokens"],
                    "usage": last_turn_usage,
                    "token_breakdown": updated.get("token_breakdown"),
                    "total_cost_cny": updated["total_cost_cny"],
                    "actual_cost_yuan": updated.get("actual_cost_yuan"),
                    "message": f"已达到最大轮次上限（{effective_max_turns} 轮），已安全暂停。",
                }
                yield {"event": "soft_pause", "data": pause_payload}
                yield {
                    "event": "turn_complete",
                    "data": {
                        "session_id": sid,
                        "status": "paused_max_turns",
                        "turn_count": updated["turn_count"],
                        "total_tokens": updated["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": updated.get("token_breakdown"),
                        "total_cost_cny": updated["total_cost_cny"],
                        "actual_cost_yuan": updated.get("actual_cost_yuan"),
                        "session": updated,
                    },
                }
                return

            # Hard budget cap
            if max_budget_cny is not None and total_cost_cny >= float(max_budget_cny):
                self._update_session_state(sid, status="paused_budget_cap")
                updated = self.get_session(sid)
                pause_payload = {
                    "session_id": sid,
                    "reason": "max_budget_reached",
                    "total_tokens": updated["total_tokens"],
                    "usage": last_turn_usage,
                    "token_breakdown": updated.get("token_breakdown"),
                    "total_cost_cny": total_cost_cny,
                    "actual_cost_yuan": updated.get("actual_cost_yuan"),
                    "max_budget_cny": float(max_budget_cny),
                    "message": f"累计费用 ¥{total_cost_cny:.4f} 已达到预算硬上限 ¥{float(max_budget_cny):.4f}，已安全停止。",
                }
                yield {"event": "soft_pause", "data": pause_payload}
                yield {
                    "event": "turn_complete",
                    "data": {
                        "session_id": sid,
                        "status": "paused_budget_cap",
                        "turn_count": updated["turn_count"],
                        "total_tokens": updated["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": updated.get("token_breakdown"),
                        "total_cost_cny": updated["total_cost_cny"],
                        "actual_cost_yuan": updated.get("actual_cost_yuan"),
                        "session": updated,
                    },
                }
                return

            # Auto-Compaction before calling LLM
            compaction_ev = self._maybe_compact_context(session, trace_id=tid)
            if compaction_ev is not None:
                yield {"event": "compaction", "data": compaction_ev}
                session = self.get_session(sid)
                cfg = dict(session.get("config") or {})

            # Build per-turn visible tool snapshot
            agent_reg = self._build_agent_registry(
                session["mode"],
                session.get("loaded_packs"),
                cfg.get("extra_loaded_packs"),
            )
            turn_snapshot = (
                agent_reg.capture_turn_snapshot()
                if hasattr(agent_reg, "capture_turn_snapshot")
                else set(agent_reg.visible_names())
            )
            visible_names = (
                sorted(turn_snapshot)
                if isinstance(turn_snapshot, (list, tuple, set, frozenset))
                else sorted(agent_reg.visible_names())
            )
            reg = self._get_registry()
            if hasattr(agent_reg, "to_openai_tools"):
                try:
                    openai_tools = agent_reg.to_openai_tools(turn_snapshot)
                except TypeError:
                    openai_tools = agent_reg.to_openai_tools()
            else:
                openai_tools = reg.to_openai_tools(visible_names)

            next_turn_idx = turn_count + 1
            yield {
                "event": "turn_start",
                "data": {
                    "session_id": sid,
                    "turn_index": next_turn_idx,
                    "loaded_packs": list(session.get("loaded_packs") or []),
                    "visible_tool_count": len(visible_names),
                },
            }

            # Prepare messages (with optional vision attachment from previous visual tool)
            llm_messages = self._build_llm_messages(
                session,
                pending_vision_urls=pending_vision_urls if cfg.get("enable_vision_inspect", True) else None,
                ui_context=cfg.get("ui_context") if isinstance(cfg.get("ui_context"), dict) else None,
            )
            pending_vision_urls = []

            try:
                llm_res = call_tool_chat_turn(
                    messages=llm_messages,
                    tools=openai_tools,
                    provider_mode=session["provider_mode"],
                    model=cfg.get("model"),
                    thinking_level=cfg.get("thinking_level"),
                    project_id=self.project_id,
                    folder=self.folder,
                    opt_in=bool(cfg.get("allow_remote_summary", False)),
                    public_data=bool(cfg.get("public_data_confirmed", False)),
                    max_tokens=int(cfg.get("max_tokens") or 2048),
                    trace_id=tid,
                    timeout=int(cfg.get("timeout") or 90),
                )
            except (StoreError, ContractError) as exc:
                err_code = getattr(exc, "code", "AGENT_LLM_ERROR")
                self._update_session_state(sid, status="error")
                yield {
                    "event": "error",
                    "data": {
                        "session_id": sid,
                        "turn_index": next_turn_idx,
                        "code": err_code,
                        "message": str(exc),
                    },
                }
                raise

            if self.get_session(sid)["status"] == "cancelled":
                # The model may have finished after the user cancelled.
                continue
            steps_in_invocation += 1
            usage = llm_res.get("usage") or {}
            clean_turn_usage = _clean_usage_snapshot(usage)
            last_turn_usage = clean_turn_usage
            delta_tokens = int(
                usage.get("total_tokens")
                or ((usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0))
                or 0
            )
            delta_cost = float(llm_res.get("estimated_cost_cny") or 0.0)
            explicit_actual = llm_res.get("actual_cost_yuan")
            if isinstance(explicit_actual, (int, float)) and not isinstance(explicit_actual, bool) and explicit_actual >= 0:
                prev_actual = cfg.get("actual_cost_yuan")
                base_actual = float(prev_actual) if isinstance(prev_actual, (int, float)) else 0.0
                cfg["actual_cost_yuan"] = round(base_actual + float(explicit_actual), 6)
            updated_breakdown = _accumulate_token_breakdown(cfg.get("token_breakdown"), clean_turn_usage)
            if updated_breakdown is not None:
                cfg["token_breakdown"] = updated_breakdown
            turn_count += 1
            total_tokens += delta_tokens
            total_cost_cny = round(total_cost_cny + delta_cost, 6)
            self._update_session_state(
                sid,
                turn_count=turn_count,
                total_tokens=total_tokens,
                total_cost_cny=total_cost_cny,
                config=cfg,
            )

            reasoning_text = str(llm_res.get("reasoning_content") or "").strip()
            if reasoning_text:
                yield {
                    "event": "thought",
                    "data": {
                        "session_id": sid,
                        "turn_index": turn_count,
                        "thought": reasoning_text,
                        "text": reasoning_text,
                        "content": reasoning_text,
                        "provider": llm_res.get("provider"),
                        "model": llm_res.get("model"),
                    },
                }

            assistant_text = str(llm_res.get("content") or "")
            parsed_calls: list[dict[str, Any]] = list(llm_res.get("tool_calls") or [])

            if assistant_text:
                yield {
                    "event": "assistant_delta",
                    "data": {
                        "session_id": sid,
                        "turn_index": turn_count,
                        "delta": assistant_text,
                        "content": assistant_text,
                        "provider": llm_res.get("provider"),
                        "model": llm_res.get("model"),
                    },
                }

            openai_tc_wire = [
                {
                    "id": tc["id"],
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": tc.get("raw_arguments")
                        if isinstance(tc.get("raw_arguments"), str)
                        else json.dumps(tc.get("arguments_dict") or {}, ensure_ascii=False),
                    },
                }
                for tc in parsed_calls
            ] or None

            self._append_message(
                sid,
                role="assistant",
                content=assistant_text if assistant_text else (None if openai_tc_wire else ""),
                tool_calls=openai_tc_wire,
            )

            # Final answer turn (no tool calls)
            if not parsed_calls:
                self._update_session_state(sid, status="completed")
                final_session = self.get_session(sid)
                yield {
                    "event": "turn_complete",
                    "data": {
                        "session_id": sid,
                        "status": "completed",
                        "turn_count": final_session["turn_count"],
                        "total_tokens": final_session["total_tokens"],
                        "usage": clean_turn_usage,
                        "token_breakdown": final_session.get("token_breakdown"),
                        "total_cost_cny": final_session["total_cost_cny"],
                        "actual_cost_yuan": final_session.get("actual_cost_yuan"),
                        "model": llm_res.get("model"),
                        "thinking_level": cfg.get("thinking_level"),
                        "content": assistant_text,
                        "session": final_session,
                    },
                }
                return

            # Execute requested tool calls via ToolExecutionPipeline
            tool_ctx = self._build_tool_context(
                session=session,
                agent_registry=agent_reg,
                trace_id=tid,
                turn_index=turn_count,
            )
            effective_provider = str(llm_res.get("provider") or session["provider_mode"])
            effective_model = llm_res.get("model") or cfg.get("model")
            vision_enabled = bool(cfg.get("enable_vision_inspect", True)) and is_vision_capable_model(
                effective_provider, effective_model
            )

            doom_triggered = False
            for idx, tc in enumerate(parsed_calls):
                tc_id = str(tc.get("id") or f"call_{uuid4().hex[:10]}")
                tool_name = str(tc.get("name") or "")
                args_dict = dict(tc.get("arguments_dict") or {})

                yield {
                    "event": "tool_call",
                    "data": {
                        "session_id": sid,
                        "turn_index": turn_count,
                        "call_id": tc_id,
                        "tool_name": tool_name,
                        "arguments": args_dict,
                    },
                }

                if tc.get("parse_error"):
                    exec_res = {
                        "status": "error",
                        "guard_decision": "deny",
                        "reason_code": "INVALID_TOOL_ARGUMENTS_JSON",
                        "receipt_id": None,
                        "pack_id": None,
                        "risk_level": "read_only",
                        "llm_content": json.dumps(
                            {"status": "error", "reason_code": "INVALID_TOOL_ARGUMENTS_JSON", "detail": tc["parse_error"]},
                            ensure_ascii=False,
                        ),
                        "result_summary": {"status": "error", "reason_code": "INVALID_TOOL_ARGUMENTS_JSON"},
                        "raw_result": {"status": "error", "reason_code": "INVALID_TOOL_ARGUMENTS_JSON"},
                        "overlay_geojson": None,
                        "preview_summary": "",
                        "estimated_cost_cny": None,
                        "duration_ms": 0,
                    }
                else:
                    exec_res = self._execute_tool_through_pipeline(
                        tool_name=tool_name,
                        arguments=args_dict,
                        ctx=tool_ctx,
                        session=session,
                        agent_registry=agent_reg,
                        turn_snapshot=turn_snapshot,
                        turn_index=turn_count,
                        call_id=tc_id,
                        trace_id=tid,
                        approved_override=False,
                    )

                # Approval required pause
                if exec_res["guard_decision"] == "ask":
                    self._record_tool_call(
                        call_id=tc_id,
                        session_id=sid,
                        turn_index=turn_count,
                        tool_name=tool_name,
                        pack_id=exec_res["pack_id"],
                        risk_level=exec_res["risk_level"],
                        arguments=args_dict,
                        status="waiting_approval",
                        guard_decision="ask",
                        reason_code=exec_res["reason_code"] or "APPROVAL_REQUIRED",
                        receipt_id=exec_res["receipt_id"],
                        result_summary=exec_res["result_summary"],
                        overlay_geojson=None,
                        duration_ms=exec_res["duration_ms"],
                    )
                    approval = self._create_approval(
                        session_id=sid,
                        call_id=tc_id,
                        tool_name=tool_name,
                        risk_level=str(exec_res["risk_level"] or "proposal_write"),
                        arguments=args_dict,
                        preview_summary=exec_res["preview_summary"],
                        estimated_cost_cny=exec_res["estimated_cost_cny"],
                    )
                    cfg["pending_tail_tool_calls"] = parsed_calls[idx + 1 :]
                    self._sync_session_extra(sid, cfg, tool_ctx)
                    new_packs = self._extract_loaded_packs(agent_reg, session.get("loaded_packs") or [])
                    active_lru = self._extract_active_lru_packs(agent_reg, new_packs)
                    cfg["extra_loaded_packs"] = active_lru
                    session["loaded_packs"] = new_packs
                    self._update_session_state(
                        sid,
                        status="waiting_approval",
                        loaded_packs=new_packs,
                        config=cfg,
                    )
                    yield {"event": "approval_required", "data": approval}
                    paused_session = self.get_session(sid)
                    yield {
                        "event": "turn_complete",
                        "data": {
                            "session_id": sid,
                            "status": "waiting_approval",
                            "pending_approval_id": approval["approval_id"],
                            "turn_count": paused_session["turn_count"],
                            "total_tokens": paused_session["total_tokens"],
                            "usage": last_turn_usage,
                            "token_breakdown": paused_session.get("token_breakdown"),
                            "total_cost_cny": paused_session["total_cost_cny"],
                            "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                            "session": paused_session,
                        },
                    }
                    return

                # Completed or denied tool call
                self._record_tool_call(
                    call_id=tc_id,
                    session_id=sid,
                    turn_index=turn_count,
                    tool_name=tool_name,
                    pack_id=exec_res["pack_id"],
                    risk_level=exec_res["risk_level"],
                    arguments=args_dict,
                    status=exec_res["status"],
                    guard_decision=exec_res["guard_decision"],
                    reason_code=exec_res["reason_code"],
                    receipt_id=exec_res["receipt_id"],
                    result_summary=exec_res["result_summary"],
                    overlay_geojson=exec_res["overlay_geojson"],
                    duration_ms=exec_res["duration_ms"],
                )
                self._append_message(
                    sid,
                    role="tool",
                    content=exec_res["llm_content"],
                    tool_call_id=tc_id,
                )

                self._sync_session_extra(sid, cfg, tool_ctx)

                # Sync ONLY currently active non-meta LRU-ordered packs from `agent_reg`
                # (pruning evicted packs and preserving exact MRU tail order across turns)
                new_packs = self._extract_loaded_packs(agent_reg, session.get("loaded_packs") or [])
                active_lru = self._extract_active_lru_packs(agent_reg, new_packs)
                if new_packs != session.get("loaded_packs") or active_lru != list(cfg.get("extra_loaded_packs") or []):
                    cfg["extra_loaded_packs"] = active_lru
                    session["loaded_packs"] = new_packs
                    self._update_session_state(sid, loaded_packs=new_packs, config=cfg)

                yield {
                    "event": "tool_result",
                    "data": {
                        "session_id": sid,
                        "turn_index": turn_count,
                        "call_id": tc_id,
                        "tool_name": tool_name,
                        "pack_id": exec_res["pack_id"],
                        "risk_level": exec_res["risk_level"],
                        "status": exec_res["status"],
                        "guard_decision": exec_res["guard_decision"],
                        "reason_code": exec_res["reason_code"],
                        "receipt_id": exec_res["receipt_id"],
                        "result_summary": exec_res["result_summary"],
                        "duration_ms": exec_res["duration_ms"],
                        "loaded_packs": new_packs,
                    },
                }

                if self._stop_tool_batch(sid, exec_res, parsed_calls[idx + 1:], cfg):
                    stopped = self.get_session(sid)
                    yield {"event": "turn_complete", "data": {
                        "session_id": sid, "status": stopped["status"], "session": stopped,
                        "reason_code": exec_res["reason_code"], "turn_count": turn_count,
                    }}
                    return

                if exec_res["overlay_geojson"]:
                    yield {
                        "event": "overlay_update",
                        "data": {
                            "session_id": sid,
                            "call_id": tc_id,
                            "tool_name": tool_name,
                            "receipt_id": exec_res["receipt_id"],
                            "overlay_geojson": exec_res["overlay_geojson"],
                        },
                    }

                if exec_res.get("interactive_card"):
                    yield {
                        "event": "interactive_card",
                        "data": {
                            **dict(exec_res["interactive_card"]),
                            "session_id": sid,
                            "call_id": tc_id,
                            "tool_name": tool_name,
                        },
                    }

                for act in (exec_res.get("ui_actions") or []):
                    if isinstance(act, dict) and act.get("kind"):
                        yield {
                            "event": "ui_action",
                            "data": {
                                **dict(act),
                                "session_id": sid,
                                "call_id": tc_id,
                                "tool_name": tool_name,
                            },
                        }

                if vision_enabled:
                    for art_img in exec_res.get("artifact_images") or []:
                        encoded = _encode_png_for_vision(str(art_img), allowed_roots=(self.folder,))
                        if encoded:
                            pending_vision_urls.append(encoded)
                    img_url = _extract_vision_image_from_result(
                        exec_res["raw_result"],
                        allowed_roots=(self.folder,),
                    )
                    if img_url and img_url not in pending_vision_urls:
                        pending_vision_urls.append(img_url)

                # Doom-Loop Detector: 3 consecutive identical failing or zero-progress calls
                fp = _canonical_fingerprint(tool_name, args_dict)
                res_hash = _result_digest(exec_res["result_summary"])
                is_failing = exec_res["status"] in ("error", "blocked", "denied", "insufficient_data")
                prev_fp = cfg.get("last_doom_fingerprint")
                prev_hash = cfg.get("last_doom_result_hash")
                if fp == prev_fp and (is_failing or res_hash == prev_hash):
                    cfg["doom_streak"] = int(cfg.get("doom_streak") or 1) + 1
                else:
                    cfg["last_doom_fingerprint"] = fp
                    cfg["last_doom_result_hash"] = res_hash
                    cfg["doom_streak"] = 1 if is_failing else 1

                if int(cfg["doom_streak"]) >= DOOM_LOOP_REPEAT_THRESHOLD and (is_failing or res_hash == prev_hash):
                    doom_triggered = True
                    self._update_session_state(sid, status="paused_doom_loop", config=cfg)
                    paused_session = self.get_session(sid)
                    pause_payload = {
                        "session_id": sid,
                        "reason": "doom_loop",
                        "tool_name": tool_name,
                        "repeat_count": int(cfg["doom_streak"]),
                        "total_tokens": paused_session["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": paused_session.get("token_breakdown"),
                        "total_cost_cny": paused_session["total_cost_cny"],
                        "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                        "message": f"检测到工具 {tool_name} 连续 {cfg['doom_streak']} 次重复停滞或失败，已自动暂停防死循环。",
                    }
                    yield {"event": "soft_pause", "data": pause_payload}
                    yield {
                        "event": "turn_complete",
                        "data": {
                            "session_id": sid,
                            "status": "paused_doom_loop",
                            "turn_count": paused_session["turn_count"],
                            "total_tokens": paused_session["total_tokens"],
                            "usage": last_turn_usage,
                            "token_breakdown": paused_session.get("token_breakdown"),
                            "total_cost_cny": paused_session["total_cost_cny"],
                            "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                            "session": paused_session,
                        },
                    }
                    return

                self._update_session_state(sid, config=cfg)

            if doom_triggered:
                return

            # Optional Soft Budget / Soft Turn Interval Pause
            last_soft_cost = float(cfg.get("last_soft_budget_paused_at") or 0.0)
            if soft_budget_cny is not None and (total_cost_cny - last_soft_cost) >= float(soft_budget_cny):
                cfg["last_soft_budget_paused_at"] = total_cost_cny
                self._update_session_state(sid, status="waiting_continue", config=cfg)
                paused_session = self.get_session(sid)
                yield {
                    "event": "soft_pause",
                    "data": {
                        "session_id": sid,
                        "reason": "soft_budget_reached",
                        "total_tokens": paused_session["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": paused_session.get("token_breakdown"),
                        "total_cost_cny": total_cost_cny,
                        "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                        "soft_budget_cny": float(soft_budget_cny),
                        "message": f"当前累计费用 ¥{total_cost_cny:.4f} 已达到软预算提醒阈值 ¥{float(soft_budget_cny):.4f}，确认后可一键续跑。",
                    },
                }
                yield {
                    "event": "turn_complete",
                    "data": {
                        "session_id": sid,
                        "status": "waiting_continue",
                        "turn_count": paused_session["turn_count"],
                        "total_tokens": paused_session["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": paused_session.get("token_breakdown"),
                        "total_cost_cny": paused_session["total_cost_cny"],
                        "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                        "session": paused_session,
                    },
                }
                return

            last_soft_turn = int(cfg.get("last_soft_turn_paused_at") or 0)
            if soft_turn_interval is not None and (turn_count - last_soft_turn) >= int(soft_turn_interval):
                cfg["last_soft_turn_paused_at"] = turn_count
                self._update_session_state(sid, status="waiting_continue", config=cfg)
                paused_session = self.get_session(sid)
                yield {
                    "event": "soft_pause",
                    "data": {
                        "session_id": sid,
                        "reason": "soft_turn_interval_reached",
                        "turn_count": turn_count,
                        "total_tokens": paused_session["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": paused_session.get("token_breakdown"),
                        "total_cost_cny": paused_session["total_cost_cny"],
                        "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                        "soft_turn_interval": int(soft_turn_interval),
                        "message": f"已连续执行 {turn_count - last_soft_turn} 轮，确认阶段进度后可一键继续。",
                    },
                }
                yield {
                    "event": "turn_complete",
                    "data": {
                        "session_id": sid,
                        "status": "waiting_continue",
                        "turn_count": paused_session["turn_count"],
                        "total_tokens": paused_session["total_tokens"],
                        "usage": last_turn_usage,
                        "token_breakdown": paused_session.get("token_breakdown"),
                        "total_cost_cny": paused_session["total_cost_cny"],
                        "actual_cost_yuan": paused_session.get("actual_cost_yuan"),
                        "session": paused_session,
                    },
                }
                return

    def run_turn(
        self,
        session_id: str,
        *,
        message: str | None = None,
        continue_from_pause: bool = False,
        model: str | None = None,
        thinking_level: str | None = None,
        ui_context: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        """Synchronous JSON wrapper draining `run_turn_events` and returning the latest session detail."""
        events = list(
            self.run_turn_events(
                session_id,
                message=message,
                continue_from_pause=continue_from_pause,
                model=model,
                thinking_level=thinking_level,
                ui_context=ui_context,
                trace_id=trace_id,
            )
        )
        detail = self.get_session(session_id)
        detail["last_events"] = [e["event"] for e in events]
        return detail

    def resolve_approval(
        self,
        session_id: str,
        *,
        approval_id: str,
        decision: str,
        modified_arguments: dict[str, Any] | None = None,
        note: str | None = None,
        resume: bool = True,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a pending approval (`approve` | `approve_modified` | `deny`) and optionally resume loop."""
        sid = _check_ref(session_id, "INVALID_SESSION_ID")
        aid = _check_ref(approval_id, "INVALID_APPROVAL_ID")
        clean_decision = str(decision or "").strip().lower()
        if clean_decision not in APPROVAL_DECISIONS:
            raise StoreError("INVALID_APPROVAL_DECISION", 422)
        if clean_decision == "approve_modified" and not isinstance(modified_arguments, dict):
            raise StoreError("MODIFIED_ARGUMENTS_REQUIRED", 422)

        tid = str(trace_id or f"tr_{uuid4().hex[:12]}")
        session = self.get_session(sid)
        pending = next((a for a in session.get("pending_approvals", []) if a["approval_id"] == aid), None)
        if pending is None:
            raise StoreError("APPROVAL_NOT_FOUND", 404)

        now = _now_iso()
        resolved_status = "denied" if clean_decision == "deny" else "approved"
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                db.execute(
                    """
                    UPDATE agent_approvals
                    SET status = ?, decision_note = ?, modified_arguments_json = ?, resolved_at = ?
                    WHERE session_id = ? AND approval_id = ? AND status = 'pending'
                    RETURNING approval_id
                    """,
                    [
                        resolved_status,
                        str(note)[:500] if note else None,
                        _encode(modified_arguments) if modified_arguments is not None else None,
                        now,
                        sid,
                        aid,
                    ],
                )
                if db.fetchone() is None:
                    raise StoreError("APPROVAL_ALREADY_RESOLVED", 409)

        call_id = pending["call_id"]
        tool_name = pending["tool_name"]
        effective_args = (
            dict(modified_arguments)
            if (clean_decision == "approve_modified" and isinstance(modified_arguments, dict))
            else dict(pending.get("arguments") or {})
        )

        cfg_init = dict(session.get("config") or {})
        agent_reg = self._build_agent_registry(
            session["mode"],
            session.get("loaded_packs"),
            cfg_init.get("extra_loaded_packs"),
        )
        turn_snapshot = (
            agent_reg.capture_turn_snapshot()
            if hasattr(agent_reg, "capture_turn_snapshot")
            else set(agent_reg.visible_names())
        )
        tool_ctx = self._build_tool_context(
            session=session,
            agent_registry=agent_reg,
            trace_id=tid,
            turn_index=session["turn_count"],
        )

        if clean_decision == "deny":
            deny_payload = {
                "status": "denied",
                "reason_code": "USER_DENIED",
                "note": str(note or "用户拒绝执行此高风险工具操作，请调整方案或给出当前只读总结。"),
            }
            self._record_tool_call(
                call_id=call_id,
                session_id=sid,
                turn_index=session["turn_count"],
                tool_name=tool_name,
                pack_id=None,
                risk_level=pending["risk_level"],
                arguments=effective_args,
                status="denied",
                guard_decision="deny",
                reason_code="USER_DENIED",
                receipt_id=None,
                result_summary=deny_payload,
                overlay_geojson=None,
                duration_ms=0,
            )
            self._append_message(
                sid,
                role="tool",
                content=json.dumps(deny_payload, ensure_ascii=False),
                tool_call_id=call_id,
            )
        else:
            exec_res = self._execute_tool_through_pipeline(
                tool_name=tool_name,
                arguments=effective_args,
                ctx=tool_ctx,
                session=session,
                agent_registry=agent_reg,
                turn_snapshot=turn_snapshot,
                turn_index=session["turn_count"],
                call_id=call_id,
                trace_id=tid,
                approved_override=True,
            )
            self._record_tool_call(
                call_id=call_id,
                session_id=sid,
                turn_index=session["turn_count"],
                tool_name=tool_name,
                pack_id=exec_res["pack_id"],
                risk_level=exec_res["risk_level"],
                arguments=effective_args,
                status=exec_res["status"],
                guard_decision=exec_res["guard_decision"],
                reason_code=exec_res["reason_code"],
                receipt_id=exec_res["receipt_id"],
                result_summary=exec_res["result_summary"],
                overlay_geojson=exec_res["overlay_geojson"],
                duration_ms=exec_res["duration_ms"],
            )
            self._append_message(
                sid,
                role="tool",
                content=exec_res["llm_content"],
                tool_call_id=call_id,
            )
            if self._stop_tool_batch(sid, exec_res, cfg_init.get("pending_tail_tool_calls") or [], cfg_init):
                return self.get_session(sid)
            new_packs = self._extract_loaded_packs(agent_reg, session.get("loaded_packs") or [])
            active_lru = self._extract_active_lru_packs(agent_reg, new_packs)
            cfg_init["extra_loaded_packs"] = active_lru
            session["loaded_packs"] = new_packs
            self._sync_session_extra(sid, cfg_init, tool_ctx)
            self._update_session_state(sid, loaded_packs=new_packs, config=cfg_init)

        # Drain any remaining tail tool calls queued from the same assistant turn
        cfg = dict(cfg_init)
        tail_calls: list[dict[str, Any]] = list(cfg.get("pending_tail_tool_calls") or [])
        cfg["pending_tail_tool_calls"] = []
        self._update_session_state(sid, status="running", config=cfg)

        for idx, tc in enumerate(tail_calls):
            tc_id = str(tc.get("id") or f"call_{uuid4().hex[:10]}")
            t_name = str(tc.get("name") or "")
            t_args = dict(tc.get("arguments_dict") or {})
            exec_res = self._execute_tool_through_pipeline(
                tool_name=t_name,
                arguments=t_args,
                ctx=tool_ctx,
                session=session,
                agent_registry=agent_reg,
                turn_snapshot=turn_snapshot,
                turn_index=session["turn_count"],
                call_id=tc_id,
                trace_id=tid,
                approved_override=False,
            )
            if exec_res["guard_decision"] == "ask":
                self._record_tool_call(
                    call_id=tc_id,
                    session_id=sid,
                    turn_index=session["turn_count"],
                    tool_name=t_name,
                    pack_id=exec_res["pack_id"],
                    risk_level=exec_res["risk_level"],
                    arguments=t_args,
                    status="waiting_approval",
                    guard_decision="ask",
                    reason_code=exec_res["reason_code"] or "APPROVAL_REQUIRED",
                    receipt_id=exec_res["receipt_id"],
                    result_summary=exec_res["result_summary"],
                    overlay_geojson=None,
                    duration_ms=exec_res["duration_ms"],
                )
                self._create_approval(
                    session_id=sid,
                    call_id=tc_id,
                    tool_name=t_name,
                    risk_level=str(exec_res["risk_level"] or "proposal_write"),
                    arguments=t_args,
                    preview_summary=exec_res["preview_summary"],
                    estimated_cost_cny=exec_res["estimated_cost_cny"],
                )
                cfg["pending_tail_tool_calls"] = tail_calls[idx + 1 :]
                self._update_session_state(sid, status="waiting_approval", config=cfg)
                return self.get_session(sid)

            self._record_tool_call(
                call_id=tc_id,
                session_id=sid,
                turn_index=session["turn_count"],
                tool_name=t_name,
                pack_id=exec_res["pack_id"],
                risk_level=exec_res["risk_level"],
                arguments=t_args,
                status=exec_res["status"],
                guard_decision=exec_res["guard_decision"],
                reason_code=exec_res["reason_code"],
                receipt_id=exec_res["receipt_id"],
                result_summary=exec_res["result_summary"],
                overlay_geojson=exec_res["overlay_geojson"],
                duration_ms=exec_res["duration_ms"],
            )
            self._append_message(
                sid,
                role="tool",
                content=exec_res["llm_content"],
                tool_call_id=tc_id,
            )
            if self._stop_tool_batch(sid, exec_res, tail_calls[idx + 1:], cfg):
                return self.get_session(sid)
            self._sync_session_extra(sid, cfg, tool_ctx)
            tail_packs = self._extract_loaded_packs(agent_reg, session.get("loaded_packs") or [])
            tail_lru = self._extract_active_lru_packs(agent_reg, tail_packs)
            cfg["extra_loaded_packs"] = tail_lru
            session["loaded_packs"] = tail_packs
            self._update_session_state(sid, loaded_packs=tail_packs, config=cfg)

        if resume:
            return self.run_turn(sid, trace_id=tid)

        self._update_session_state(sid, status="idle")
        return self.get_session(sid)

    def cancel_session(self, session_id: str) -> dict[str, Any]:
        """Cancel a running or waiting agent session cleanly without deleting history."""
        sid = _check_ref(session_id, "INVALID_SESSION_ID")
        from .tool_execution import cancel_session_tools

        self.get_session(sid)
        cancel_session_tools(self.project_id, sid)
        now = _now_iso()
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_agent_tables(db)
                db.execute(
                    "UPDATE agent_sessions SET status = 'cancelled', updated_at = ? WHERE project_id = ? AND session_id = ?",
                    [now, self.project_id, sid],
                )
                db.execute(
                    """
                    UPDATE agent_approvals
                    SET status = 'cancelled', resolved_at = ?
                    WHERE session_id = ? AND status = 'pending'
                    """,
                    [now, sid],
                )
        return self.get_session(sid)


def get_tool_catalog_payload(project_id: str, registry: Any = None) -> dict[str, Any]:
    """Assemble `GET /api/v1/harness-core/agent/tools/catalog` response."""
    reg = (
        registry
        if registry is not None
        else (
            build_default_registry(include_extensions=True, include_platform_packs=True)
            if build_default_registry
            else None
        )
    )
    if reg is None:
        raise StoreError("TOOL_REGISTRY_UNAVAILABLE", 500)

    raw_packs = reg.list_packs() if hasattr(reg, "list_packs") else []
    raw_all_tools: list[Any] = []
    if hasattr(reg, "list_tools"):
        try:
            raw_all_tools = list(reg.list_tools())
        except TypeError:
            raw_all_tools = []
    elif hasattr(reg, "all_tools"):
        raw_all_tools = list(reg.all_tools())
    elif hasattr(reg, "_tools") and isinstance(reg._tools, dict):
        raw_all_tools = list(reg._tools.values())

    tools_by_pack: dict[str, list[str]] = {}
    tools_out: list[dict[str, Any]] = []
    seen_tools: set[str] = set()
    for t in raw_all_tools:
        td = _to_plain_dict(t)
        tname = str(td.get("name") or "")
        pid = str(td.get("pack_id") or "")
        if not tname or tname in seen_tools:
            continue
        seen_tools.add(tname)
        tools_by_pack.setdefault(pid, []).append(tname)
        tools_out.append(
            {
                "name": tname,
                "pack_id": pid,
                "title": td.get("title") or tname,
                "description": td.get("description") or "",
                "risk_level": td.get("risk_level") or "read_only",
                "requires_approval_in_balanced": bool(td.get("requires_approval_in_balanced", False)),
                "skill_gate": td.get("skill_gate"),
                "optional_deps": list(td.get("optional_deps") or []),
            }
        )

    packs_out: list[dict[str, Any]] = []
    for p in raw_packs:
        pd = _to_plain_dict(p)
        pid = str(pd.get("pack_id") or "")
        pack_tools = tools_by_pack.get(pid, list(pd.get("tools") or []))
        packs_out.append(
            {
                "pack_id": pid,
                "title": pd.get("title") or pid,
                "description": pd.get("description") or "",
                "default_loaded_for_modes": list(pd.get("default_loaded_for_modes") or []),
                "tool_count": len(pack_tools),
                "tools": pack_tools,
            }
        )

    catalog_check = verify_tool_catalog(reg) if verify_tool_catalog is not None else {"ok": True, "issues": []}
    optional_enhancers = get_optional_enhancers_status() if get_optional_enhancers_status is not None else {}
    catalog_rev = sha256(
        json.dumps([t["name"] for t in tools_out], sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]

    return {
        "project_id": project_id,
        "catalog_rev": catalog_rev,
        "total_tools": len(tools_out),
        "packs": packs_out,
        "tools": tools_out,
        "optional_enhancers": optional_enhancers,
        "catalog_check": catalog_check,
    }
