"""System, Engine HUD, Settings, Projects, Stage Bus, and Background Jobs router."""

from __future__ import annotations

import inspect
import json
import logging
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException

from desktop.backend.deps import sse_response, verify_session_token
from desktop.backend.job_manager import get_job_manager
from desktop.backend.routers.urban_draw import get_active_urban_draw_device_token
from src.config.loader import load_global_config, load_rag_knowledge
from src.config.paths import DATA_DIR, DATA_FILES, ROOT_DIR
from src.config.site import geographic_extent, get_site_city, get_site_name
from src.config.user_settings import (
    DEFAULT_SETTINGS,
    get_effective_setting,
    load_user_settings,
    save_user_settings,
)
from src.core.runtime_adapter import (
    clear_all_caches,
    get_active_project_id,
    runtime_state,
    set_active_project_id,
)
from src.data import get_data_readiness
from src.engines.gemini_image_engine import (
    GEMINI_IMAGE_MODELS,
    get_configured_gemini_api_key,
    is_gemini_image_configured,
    is_urban_draw_relay,
    normalize_gemini_root_url,
    probe_gemini_image_connection,
    resolve_gemini_image_model,
)
from src.utils.llm_monitor import get_llm_metrics
from src.utils.service_check import check_engine_status
from src.workflow.stage_data_bus import (
    STAGE_MAP,
    list_completed_stages,
    save_stage_output,
)

logger = logging.getLogger("ultimateDESIGN.backend.system")

router = APIRouter(prefix="/api/v1/system", tags=["system"])

ALL_17_STAGES: dict[str, str] = {
    "00": STAGE_MAP.get("00", "数据准备"),
    "01": STAGE_MAP.get("01", "任务解读"),
    "02": STAGE_MAP.get("02", "资料收集"),
    "03": STAGE_MAP.get("03", "现场调研"),
    "04": STAGE_MAP.get("04", "现状分析"),
    "05": STAGE_MAP.get("05", "问题诊断"),
    "06": STAGE_MAP.get("06", "目标定位"),
    "07": STAGE_MAP.get("07", "设计策略"),
    "08": STAGE_MAP.get("08", "总体城市设计"),
    "09": STAGE_MAP.get("09", "专项系统设计"),
    "10": STAGE_MAP.get("10", "重点地段深化"),
    "11": STAGE_MAP.get("11", "实施路径"),
    "12": STAGE_MAP.get("12", "城市设计导则"),
    "13": STAGE_MAP.get("13", "成果表达"),
    "14": "空间态势大屏",
    "15": STAGE_MAP.get("15", "AIGC设计推演"),
    "16": "智能体规范与听证",
}


def _mask_api_key(raw_key: str | None) -> str:
    """Mask an API key so plaintext secrets are never exposed in GET responses."""
    key = (raw_key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}****{key[-4:]}"


def _get_stage_bus_dict() -> dict[str, Any]:
    """Read the full stage bus dictionary for the active project."""
    import src.workflow.stage_data_bus as sdb

    if hasattr(sdb, "get_stage_bus"):
        try:
            bus = sdb.get_stage_bus()
            if isinstance(bus, dict):
                return dict(bus)
        except Exception:
            pass
    if hasattr(sdb, "_bus"):
        try:
            bus = sdb._bus()
            if isinstance(bus, dict):
                return dict(bus)
        except Exception:
            pass
    raw = runtime_state.get("stage_bus", {})
    return dict(raw) if isinstance(raw, dict) else {}


def _diagnosis_progress(bus: dict[str, Any], expected_pid=None, expected_version=None):
    """Read evidence only. A saved target or report does not certify either analysis."""
    from desktop.backend.routers.diagnosis import _current_syntax, _diagnosis_stamp, _missing_evidence_text, _scope
    from src.core.plot_observations import observations
    from src.core.spatial_engine_v2 import _metric_factors_for_lat, get_spatial_engine_v2
    from src.engines.site_diagnostic_engine import _verified_scores
    from src.workflow.stage_keys import SK

    result = {
        "04": {"completed": False, "reason": "句法待计算"},
        "05": {"completed": False, "reason": "MPI 待评估"},
    }
    pid = get_active_project_id()
    syntax = bus.get(f"04_{SK.SPATIAL_SYNTAX}")
    ranked = bus.get(f"05_{SK.MPI_RANKING}")
    locked = bus.get("04_target_plot")
    if expected_pid is None and not any(isinstance(x, dict) for x in (syntax, locked)) and not isinstance(ranked, list):
        return result
    if expected_pid is not None and expected_pid != pid:
        raise HTTPException(409, "工程已切换，请刷新。")
    engine = get_spatial_engine_v2()
    with engine._get_project_lock(pid):
        stamp = _diagnosis_stamp(engine, pid)
        if expected_version is not None and expected_version != stamp[1]:
            raise HTTPException(409, "数据版本已变化，请刷新。")
        scope = _scope(engine, pid, stamp)

        def current(row):
            return isinstance(row, dict) and all(row.get(k) == v for k, v in scope.items())

        # A status read must never initialize a project, rebuild a layer or trigger syntax.
        conn = engine._connections.get(pid)
        if conn is not None:
            syntax = _current_syntax(engine, conn, pid, stamp, syntax)
            if (current(syntax) and type(syntax.get("total_segments")) is int and syntax["total_segments"] > 0
                    and engine._table_exists(conn, "road_syntax_v2")):
                total, valid = conn.execute(
                    "SELECT COUNT(*), COUNT(*) FILTER (WHERE isfinite(int_rn)) FROM road_syntax_v2"
                ).fetchone()
                if total == valid == syntax["total_segments"]:
                    result["04"] = {"completed": True, "reason": "句法已计算"}
            has_ranking = isinstance(ranked, list) and bool(ranked) and all(current(r) for r in ranked)
            if (has_ranking or current(locked) or expected_pid is not None) and engine._table_count(conn, "plots"):
                counts = {k: engine._table_count(conn, k) for k in ("buildings", "poi", "gvi", "traffic")}
                missing = [key for key, count in counts.items() if not count]
                if not missing:
                    plots = observations(conn, counts, _metric_factors_for_lat)
                    if has_ranking and _verified_scores(pid, plots, ranked):
                        result["05"] = {"completed": True, "reason": "MPI 已评估"}
                    else:
                        missing = [key for plot in plots for key in plot["missing_observations"]]
                if missing:
                    result["05"]["reason"] = "MPI 待补数据：" + _missing_evidence_text(missing)
        _scope(engine, pid, stamp)
    return result


def _build_17_stage_map(bus_dict: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build a 17-stage completion status map from current stage_bus keys."""
    completed_set = set(list_completed_stages())
    try:
        diagnosis = _diagnosis_progress(bus_dict)
    except Exception:
        # The general HUD can load before project data is available.
        diagnosis = {key: {"completed": False, "reason": "待核验"} for key in ("04", "05")}
    keys_by_stage: dict[str, list[str]] = {code: [] for code in ALL_17_STAGES}
    for full_key in bus_dict:
        prefix = str(full_key).split("_", 1)[0]
        if prefix in keys_by_stage:
            keys_by_stage[prefix].append(str(full_key))

    result: dict[str, dict[str, Any]] = {}
    for code, title in ALL_17_STAGES.items():
        has_keys = len(keys_by_stage.get(code, [])) > 0 or (code in completed_set)
        # Stage 14 (DataV) is ready when Stage 04/05 or GIS data is ready
        if code == "14" and not has_keys:
            has_keys = ("04" in completed_set) or ("05" in completed_set)
        # Stage 16 (Skills) is ready when SKILLS.md exists
        if code == "16" and not has_keys:
            has_keys = (ROOT_DIR / "SKILLS.md").exists()
        result[code] = {
            "code": code,
            "title": title,
            "completed": bool(has_keys),
            "keys": sorted(keys_by_stage.get(code, [])),
        }
        if code in diagnosis:
            result[code].update(diagnosis[code])
    return result


@router.get("/health")
def get_health() -> dict[str, Any]:
    """Health check endpoint polled by Electron main process on startup."""
    from src.__version__ import __version__
    from src.engines.llm_engine import is_llm_configured

    configured = is_llm_configured()
    return {
        "status": "ok",
        "version": __version__,
        "active_project_id": get_active_project_id(),
        "rag_protected": bool(DATA_FILES["rag"].exists()),
        "llm_configured": configured,
        "mode": "online" if configured else "unconfigured",
    }


@router.get("/engines", dependencies=[Depends(verify_session_token)])
def get_engines_hud() -> dict[str, Any]:
    """Return engine & API readiness HUD without resetting any RAG or spatial state."""
    config = load_global_config()
    llm_cfg = config.get("engines", {}).get("llm", {})
    effective_key = get_effective_setting("DEEPSEEK_API_KEY", "")
    api_url = get_effective_setting(
        "LLM_API_URL",
        llm_cfg.get("api_url", DEFAULT_SETTINGS["LLM_API_URL"]),
    )
    sd_url = get_effective_setting("SD_WEBUI_URL", DEFAULT_SETTINGS["SD_WEBUI_URL"])
    ollama_url = get_effective_setting("OLLAMA_URL", DEFAULT_SETTINGS["OLLAMA_URL"])
    model_name = os.environ.get("UD_LLM_MODEL", llm_cfg.get("model", "deepseek-v4-pro"))

    svc_status = check_engine_status()

    # RAG knowledge count (read-only)
    rag_db = load_rag_knowledge() or {}
    rag_chunk_count = len(rag_db) if isinstance(rag_db, dict) else 0
    rag_exists = bool(DATA_FILES["rag"].exists())

    # DuckDB Spatial & rustworkx probe
    duckdb_available = False
    duckdb_version = ""
    try:
        import duckdb

        duckdb_available = True
        duckdb_version = getattr(duckdb, "__version__", "installed")
    except Exception:
        pass

    rustworkx_available = False
    rustworkx_version = ""
    try:
        import rustworkx

        rustworkx_available = True
        rustworkx_version = getattr(rustworkx, "__version__", "installed")
    except Exception:
        pass

    gis_readiness = get_data_readiness()
    bus_dict = _get_stage_bus_dict()
    stage_map = _build_17_stage_map(bus_dict)
    completed_codes = [code for code, info in stage_map.items() if info["completed"]]

    from src.__version__ import __version__
    from src.engines.llm_engine import is_llm_configured

    has_valid_key = is_llm_configured()
    llm_ready = has_valid_key or bool(svc_status.ollama)

    total_buildings = 0
    total_plots = 0
    total_roads = 0
    try:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        sp_engine = get_spatial_engine_v2()
        proj_id = sp_engine._resolve_project_id(None)
        with sp_engine._get_project_lock(proj_id):
            sp_engine.ensure_project_initialized(proj_id)
            conn = sp_engine._get_connection(proj_id)
            if conn is not None:
                total_buildings = int(sp_engine._table_count(conn, "buildings") or 0)
                total_plots = int(sp_engine._table_count(conn, "plots") or 0)
                total_roads = int(
                    sp_engine._table_count(conn, "road_syntax_v2")
                    or sp_engine._table_count(conn, "roads")
                    or 0
                )
    except Exception:
        total_buildings = 0
        total_plots = 0
        total_roads = 0

    img_provider = get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"]) or "auto"
    gemini_ready = is_gemini_image_configured()
    gemini_model = resolve_gemini_image_model(
        get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
    )
    gemini_base_url = get_effective_setting(
        "GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    )

    return {
        "status": "ok",
        "version": __version__,
        "active_project_id": get_active_project_id(),
        "site_name": get_site_name() or "未命名基地",
        "city_name": get_site_city() or "",
        "total_buildings": total_buildings,
        "total_plots": total_plots,
        "total_roads": total_roads,
        "duckdb_version": duckdb_version,
        "llm_model": model_name,
        "rag_rules_count": rag_chunk_count,
        "rag_protected": rag_exists,
        "llm_ready": llm_ready,
        "llm_configured": llm_ready,
        "mode": "online" if llm_ready else "unconfigured",
        "rag_ready": rag_exists and rag_chunk_count > 0,
        "rag_chunks": rag_chunk_count,
        "sd_online": bool(svc_status.sd),
        "image_provider": img_provider,
        "gemini_image_configured": gemini_ready,
        "duckdb_ready": duckdb_available,
        "rustworkx_ready": rustworkx_available,
        "llm": {
            "configured": llm_ready,
            "has_api_key": has_valid_key,
            "api_key_masked": _mask_api_key(effective_key),
            "api_url": api_url,
            "model": model_name,
            "is_urban_draw": is_urban_draw_relay(api_url),
            "urban_draw_connected": bool(get_active_urban_draw_device_token("https://draw.239020.xyz")),
            "ollama_online": bool(svc_status.ollama),
            "ollama_url": ollama_url,
        },
        "rag": {
            "ready": rag_exists and rag_chunk_count > 0,
            "protected": rag_exists,
            "chunk_count": rag_chunk_count,
            "path": str(DATA_FILES["rag"]),
        },
        "sd": {
            "online": bool(svc_status.sd),
            "url": sd_url,
        },
        "image": {
            "provider": img_provider,
            "gemini_configured": gemini_ready,
            "gemini_model": gemini_model,
            "gemini_base_url": gemini_base_url,
            "urban_draw_connected": bool(get_active_urban_draw_device_token("https://draw.239020.xyz")),
            "sd_online": bool(svc_status.sd),
            "sd_url": sd_url,
            "available_models": list(GEMINI_IMAGE_MODELS),
        },
        "spatial_v2": {
            "duckdb_available": duckdb_available,
            "duckdb_version": duckdb_version,
            "rustworkx_available": rustworkx_available,
            "rustworkx_version": rustworkx_version,
            "active_project_id": get_active_project_id(),
        },
        "gis_readiness": gis_readiness,
        "stages": stage_map,
        "completed_stages": completed_codes,
        "completed_count": len(completed_codes),
        "total_stages": 17,
    }


@router.get("/settings", dependencies=[Depends(verify_session_token)])
def get_settings() -> dict[str, Any]:
    """Read current LLM and SD settings with masked API key."""
    settings = load_user_settings()
    raw_key = os.environ.get("DEEPSEEK_API_KEY") or settings.get("DEEPSEEK_API_KEY", "")
    masked = _mask_api_key(raw_key)
    base_url = (
        os.environ.get("LLM_API_URL")
        or settings.get("LLM_API_URL")
        or DEFAULT_SETTINGS["LLM_API_URL"]
    )
    sd_url = (
        os.environ.get("SD_WEBUI_URL")
        or settings.get("SD_WEBUI_URL")
        or DEFAULT_SETTINGS["SD_WEBUI_URL"]
    )
    ollama_url = (
        os.environ.get("OLLAMA_URL")
        or settings.get("OLLAMA_URL")
        or DEFAULT_SETTINGS["OLLAMA_URL"]
    )
    raw_baidu = os.environ.get("BAIDU_MAP_AK") or settings.get("BAIDU_MAP_AK", "")
    baidu_masked = _mask_api_key(raw_baidu)
    raw_gemini = get_configured_gemini_api_key()
    gemini_masked = _mask_api_key(raw_gemini)
    image_provider = (
        get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"])
        or DEFAULT_SETTINGS["IMAGE_PROVIDER"]
    )
    if str(image_provider).strip().lower() == "offline":
        image_provider = "auto"
    gemini_base_url = (
        get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    )
    gemini_image_model = resolve_gemini_image_model(
        get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
        or DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"]
    )
    streetview_dir = settings.get("STREETVIEW_DIR", "")
    model = (
        os.environ.get("UD_LLM_MODEL")
        or runtime_state.get("llm_model")
        or settings.get("LLM_MODEL")
        or ("deepseek-flash" if is_urban_draw_relay(base_url) else "deepseek-chat")
    )
    if is_urban_draw_relay(base_url):
        inferred_llm_provider = "urbandraw"
    elif "11434" in str(base_url):
        inferred_llm_provider = "ollama"
    elif "dashscope" in str(base_url).lower():
        inferred_llm_provider = "qwen"
    elif "api.deepseek.com" in str(base_url).lower():
        inferred_llm_provider = "deepseek"
    else:
        inferred_llm_provider = "openai"

    return {
        "status": "ok",
        "llm_provider": inferred_llm_provider,
        "api_key": masked,
        "api_key_masked": masked,
        "has_api_key": bool(raw_key and raw_key.strip()),
        "image_provider": image_provider,
        "gemini_api_key": gemini_masked,
        "gemini_api_key_masked": gemini_masked,
        "has_gemini_key": bool(raw_gemini and raw_gemini.strip()),
        "gemini_base_url": gemini_base_url,
        "gemini_image_model": gemini_image_model,
        "baidu_ak": baidu_masked,
        "baidu_ak_masked": baidu_masked,
        "has_baidu_ak": bool(raw_baidu and raw_baidu.strip()),
        "streetview_dir": streetview_dir,
        "student_name": settings.get("STUDENT_NAME", ""),
        "student_id": settings.get("STUDENT_ID", ""),
        "student_school": settings.get("STUDENT_SCHOOL", ""),
        "student_major": settings.get("STUDENT_MAJOR", DEFAULT_SETTINGS["STUDENT_MAJOR"]),
        "course_name": settings.get("COURSE_NAME", DEFAULT_SETTINGS["COURSE_NAME"]),
        "base_url": base_url,
        "api_url": base_url,
        "model": model,
        "sd_url": sd_url,
        "ollama_url": ollama_url,
        "demo_mode": False,
    }


@router.put("/settings", dependencies=[Depends(verify_session_token)])
def update_settings(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Update LLM and SD settings in runtime state, environment variables, and user config."""
    current = load_user_settings()
    existing_raw_key = os.environ.get("DEEPSEEK_API_KEY") or current.get("DEEPSEEK_API_KEY", "")

    incoming_key = payload.get("api_key")
    if incoming_key is None:
        incoming_key = payload.get("DEEPSEEK_API_KEY")

    if incoming_key is not None:
        key_str = str(incoming_key).strip()
        # If the incoming key contains mask asterisks, keep the existing plaintext key
        if "****" in key_str:
            final_key = existing_raw_key
        else:
            final_key = key_str
    else:
        final_key = existing_raw_key

    base_url = (
        payload.get("base_url")
        or payload.get("api_url")
        or payload.get("LLM_API_URL")
        or current.get("LLM_API_URL")
        or DEFAULT_SETTINGS["LLM_API_URL"]
    )
    sd_url = (
        payload.get("sd_url")
        or payload.get("SD_WEBUI_URL")
        or current.get("SD_WEBUI_URL")
        or DEFAULT_SETTINGS["SD_WEBUI_URL"]
    )
    ollama_url = (
        payload.get("ollama_url")
        or payload.get("OLLAMA_URL")
        or current.get("OLLAMA_URL")
        or DEFAULT_SETTINGS["OLLAMA_URL"]
    )
    model = payload.get("model") or os.environ.get("UD_LLM_MODEL") or "deepseek-v4-pro"

    existing_baidu = os.environ.get("BAIDU_MAP_AK") or current.get("BAIDU_MAP_AK", "")
    incoming_baidu = payload.get("baidu_ak")
    if incoming_baidu is None:
        incoming_baidu = payload.get("BAIDU_MAP_AK")
    if incoming_baidu is not None:
        b_str = str(incoming_baidu).strip()
        final_baidu = existing_baidu if "****" in b_str else b_str
    else:
        final_baidu = existing_baidu

    streetview_dir = str(
        payload.get("streetview_dir")
        if payload.get("streetview_dir") is not None
        else current.get("STREETVIEW_DIR", "")
    ).strip()

    def _pick_str(snake_k: str, upper_k: str, default_val: str = "") -> str:
        if snake_k in payload and payload[snake_k] is not None:
            return str(payload[snake_k]).strip()
        if upper_k in payload and payload[upper_k] is not None:
            return str(payload[upper_k]).strip()
        return str(current.get(upper_k, default_val) or default_val).strip()

    image_provider = _pick_str("image_provider", "IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"])
    if image_provider not in {"auto", "gemini", "sd_webui"}:
        image_provider = "auto"
    prev_gemini_base = str(
        current.get("GEMINI_API_BASE_URL")
        or get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    ).strip()
    gemini_base_url = (
        _pick_str(
            "gemini_base_url",
            "GEMINI_API_BASE_URL",
            DEFAULT_SETTINGS["GEMINI_API_BASE_URL"],
        )
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    )

    def _origin_pair(raw_url: str) -> tuple[str, str]:
        parsed = urlsplit(normalize_gemini_root_url(raw_url))
        return (parsed.scheme.lower(), parsed.netloc.lower())

    host_changed = _origin_pair(gemini_base_url) != _origin_pair(prev_gemini_base)

    existing_gemini = get_configured_gemini_api_key() or (
        ""
        if str(current.get("GEMINI_API_KEY", "")).strip().upper().startswith("YOUR_")
        else current.get("GEMINI_API_KEY", "")
    )
    incoming_gemini = payload.get("gemini_api_key")
    if incoming_gemini is None:
        incoming_gemini = payload.get("GEMINI_API_KEY")
    if incoming_gemini is not None:
        g_str = str(incoming_gemini).strip()
        if g_str and "****" not in g_str:
            final_gemini = g_str
        else:
            # Never pair an old host's stored secret with a different host
            final_gemini = "" if host_changed else existing_gemini
    else:
        final_gemini = "" if host_changed else existing_gemini

    gemini_image_model = resolve_gemini_image_model(
        _pick_str(
            "gemini_image_model",
            "GEMINI_IMAGE_MODEL",
            DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"],
        )
    )

    to_save = {
        "DEEPSEEK_API_KEY": final_key,
        "LLM_API_URL": str(base_url).strip(),
        "LLM_MODEL": str(model).strip(),
        "SD_WEBUI_URL": str(sd_url).strip(),
        "OLLAMA_URL": str(ollama_url).strip(),
        "IMAGE_PROVIDER": image_provider,
        "GEMINI_API_KEY": final_gemini,
        "GEMINI_API_BASE_URL": gemini_base_url,
        "GEMINI_IMAGE_MODEL": gemini_image_model,
        "BAIDU_MAP_AK": final_baidu,
        "STREETVIEW_DIR": streetview_dir,
        "STUDENT_NAME": _pick_str("student_name", "STUDENT_NAME"),
        "STUDENT_ID": _pick_str("student_id", "STUDENT_ID"),
        "STUDENT_SCHOOL": _pick_str("student_school", "STUDENT_SCHOOL"),
        "STUDENT_MAJOR": _pick_str("student_major", "STUDENT_MAJOR", DEFAULT_SETTINGS["STUDENT_MAJOR"]),
        "COURSE_NAME": _pick_str("course_name", "COURSE_NAME", DEFAULT_SETTINGS["COURSE_NAME"]),
    }
    save_user_settings(to_save)

    os.environ["LLM_API_URL"] = to_save["LLM_API_URL"]
    os.environ["SD_WEBUI_URL"] = to_save["SD_WEBUI_URL"]
    os.environ["OLLAMA_URL"] = to_save["OLLAMA_URL"]
    os.environ["IMAGE_PROVIDER"] = to_save["IMAGE_PROVIDER"]
    os.environ["GEMINI_API_BASE_URL"] = to_save["GEMINI_API_BASE_URL"]
    os.environ["GEMINI_IMAGE_MODEL"] = to_save["GEMINI_IMAGE_MODEL"]
    os.environ["BAIDU_MAP_AK"] = to_save["BAIDU_MAP_AK"]
    os.environ["UD_LLM_MODEL"] = str(model).strip()
    runtime_state["llm_model"] = str(model).strip()

    runtime_state["demo_mode"] = False

    masked = _mask_api_key(final_key)
    baidu_masked = _mask_api_key(final_baidu)
    gemini_masked = _mask_api_key(final_gemini)
    return {
        "status": "ok",
        "api_key": masked,
        "api_key_masked": masked,
        "has_api_key": bool(final_key),
        "image_provider": to_save["IMAGE_PROVIDER"],
        "gemini_api_key": gemini_masked,
        "gemini_api_key_masked": gemini_masked,
        "has_gemini_key": bool(final_gemini),
        "gemini_base_url": to_save["GEMINI_API_BASE_URL"],
        "gemini_image_model": to_save["GEMINI_IMAGE_MODEL"],
        "baidu_ak": baidu_masked,
        "baidu_ak_masked": baidu_masked,
        "has_baidu_ak": bool(final_baidu),
        "streetview_dir": streetview_dir,
        "student_name": to_save["STUDENT_NAME"],
        "student_id": to_save["STUDENT_ID"],
        "student_school": to_save["STUDENT_SCHOOL"],
        "student_major": to_save["STUDENT_MAJOR"],
        "course_name": to_save["COURSE_NAME"],
        "base_url": to_save["LLM_API_URL"],
        "api_url": to_save["LLM_API_URL"],
        "model": str(model).strip(),
        "sd_url": to_save["SD_WEBUI_URL"],
        "ollama_url": to_save["OLLAMA_URL"],
        "demo_mode": False,
    }


@router.post("/settings/test-llm", dependencies=[Depends(verify_session_token)])
def test_llm_connectivity(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Verify LLM endpoint connectivity gracefully without throwing 500 on offline/401."""
    import requests

    settings = load_user_settings()
    api_url = (
        payload.get("base_url")
        or payload.get("api_url")
        or os.environ.get("LLM_API_URL")
        or settings.get("LLM_API_URL")
        or DEFAULT_SETTINGS["LLM_API_URL"]
    )
    model = payload.get("model") or os.environ.get("UD_LLM_MODEL") or "deepseek-chat"
    if "api.deepseek.com" in str(api_url).lower() and model in ("deepseek-v4-pro", "deepseek-v4-flash"):
        model = "deepseek-chat"

    from src.engines.llm_engine import (
        _normalize_chat_endpoint,
        _resolve_api_model,
        is_local_ollama_endpoint,
        resolve_llm_api_key_for_url,
    )

    endpoint_url = _normalize_chat_endpoint(str(api_url))
    is_ollama_local = is_local_ollama_endpoint(endpoint_url)
    is_ud_relay = is_urban_draw_relay(endpoint_url)
    model = _resolve_api_model(endpoint_url, str(model))

    explicit_raw = str(payload.get("api_key") or "").strip()
    has_explicit_key = bool(explicit_raw and "****" not in explicit_raw)

    # Resolve target-scoped credentials strictly so DEEPSEEK_API_KEY is NEVER sent to UrbanDraw relay.
    if is_ud_relay:
        if has_explicit_key and explicit_raw.startswith(("ud_live_", "ud_dev_")):
            raw_key = explicit_raw
        else:
            raw_key = resolve_llm_api_key_for_url(endpoint_url)
    elif is_ollama_local:
        raw_key = ""
    elif has_explicit_key:
        raw_key = explicit_raw
    else:
        raw_key = str(os.environ.get("DEEPSEEK_API_KEY") or settings.get("DEEPSEEK_API_KEY", "") or "").strip()

    if not raw_key and not is_ollama_local:
        return {
            "status": "unconfigured",
            "ok": False,
            "reachable": False,
            "model": model,
            "latency_ms": 0,
            "message": (
                "请先一键登录 UrbanDraw 云端账号（免粘贴密钥）"
                if is_ud_relay
                else "尚未配置 API Key，请填写个人密钥、登录 UrbanDraw 云端账号或切换至本地 Ollama"
            ),
        }

    req_headers: dict[str, str] = {"Content-Type": "application/json"}
    if raw_key:
        req_headers["Authorization"] = f"Bearer {raw_key}"

    def _safe_error_snippet(resp_obj: Any) -> str:
        detail = ""
        try:
            data = resp_obj.json()
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict) and err.get("message"):
                    detail = str(err["message"])
                elif isinstance(err, str):
                    detail = err
                elif data.get("message"):
                    detail = str(data["message"])
        except Exception:
            detail = ""
        detail = " ".join(detail.split())[:160]
        if raw_key and raw_key in detail:
            detail = detail.replace(raw_key, "***")
        return detail

    t0 = time.perf_counter()
    try:
        if is_ud_relay:
            # Zero-cost connectivity & balance probe via GET /v1/models
            parsed_ud = urlsplit(endpoint_url)
            probe_url = f"{parsed_ud.scheme}://{parsed_ud.netloc}/v1/models"
            resp = requests.get(probe_url, headers=req_headers, timeout=10)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                bal = resp.headers.get("X-UD-Balance-Yuan") or ""
                try:
                    data = resp.json()
                    if not bal and isinstance(data, dict) and data.get("balance_yuan") is not None:
                        bal = str(data["balance_yuan"])
                except Exception:
                    pass
                bal_hint = f" · 余额 ¥{bal}" if bal else ""
                return {
                    "status": "ok",
                    "ok": True,
                    "reachable": True,
                    "model": model,
                    "balance_yuan": bal or None,
                    "latency_ms": latency_ms,
                    "message": f"UrbanDraw 云端文本推演就绪（{model}{bal_hint} · {latency_ms} ms）",
                }
            snippet = _safe_error_snippet(resp)
            suffix = f"：{snippet}" if snippet else ""
            return {
                "status": "error",
                "ok": False,
                "reachable": True,
                "http_status": resp.status_code,
                "model": model,
                "latency_ms": latency_ms,
                "message": (
                    "UrbanDraw 设备授权已失效，请重新一键登录"
                    if resp.status_code in (401, 403)
                    else f"UrbanDraw 接口返回 HTTP {resp.status_code}{suffix}"
                ),
            }

        probe_payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
            "stream": False,
        }
        if model == "deepseek-flash":
            probe_payload["reasoning_effort"] = "none"
            probe_payload["thinking"] = {"type": "disabled"}

        resp = requests.post(
            endpoint_url,
            headers=req_headers,
            json=probe_payload,
            timeout=15,
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            return {
                "status": "ok",
                "ok": True,
                "reachable": True,
                "model": model,
                "latency_ms": latency_ms,
                "message": f"大模型接口连接正常（{model} · {latency_ms} ms）",
            }
        snippet = _safe_error_snippet(resp)
        suffix = f"（{snippet}）" if snippet else ""
        return {
            "status": "error",
            "ok": False,
            "reachable": True,
            "http_status": resp.status_code,
            "model": model,
            "latency_ms": latency_ms,
            "message": f"接口返回 HTTP {resp.status_code}{suffix}，请检查 API Key、余额或模型名称",
        }
    except Exception as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "status": "offline",
            "ok": False,
            "reachable": False,
            "model": model,
            "latency_ms": latency_ms,
            "message": f"无法连接远端大模型 ({exc})，请检查网络连接或接口地址",
        }


@router.post("/settings/test-image", dependencies=[Depends(verify_session_token)])
def test_image_connectivity(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Verify Gemini Native Image API or local SD WebUI connectivity gracefully."""
    import requests

    settings = load_user_settings()
    provider = str(
        payload.get("image_provider")
        or get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"])
        or "auto"
    ).strip()

    if provider == "offline":
        return {
            "status": "error",
            "ok": False,
            "reachable": False,
            "provider": "offline",
            "model": "",
            "latency_ms": 0,
            "message": "已永久移除离线概念合成模式，请使用云端生图（UrbanDraw / Google）或本地 SD WebUI",
        }

    if provider == "sd_webui":
        sd_url = str(
            payload.get("sd_url")
            or os.environ.get("SD_WEBUI_URL")
            or settings.get("SD_WEBUI_URL")
            or DEFAULT_SETTINGS["SD_WEBUI_URL"]
        ).rstrip("/")
        t0 = time.perf_counter()
        try:
            resp = requests.get(f"{sd_url}/sdapi/v1/sd-models", timeout=3.0)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                return {
                    "status": "ok",
                    "ok": True,
                    "reachable": True,
                    "provider": "sd_webui",
                    "model": "sd_webui",
                    "latency_ms": latency_ms,
                    "message": f"本地 Stable Diffusion WebUI ({sd_url}) 在线就绪 ({latency_ms} ms)",
                }
        except Exception:
            pass
        return {
            "status": "offline",
            "ok": False,
            "reachable": False,
            "provider": "sd_webui",
            "model": "sd_webui",
            "latency_ms": 0,
            "message": f"未检测到本地 SD WebUI ({sd_url})，请启动 WebUI (--api) 或改用 Google Gemini 云端生图",
        }

    saved_gemini_base = str(
        get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    ).strip()
    gemini_base_url = str(payload.get("gemini_base_url") or saved_gemini_base).strip()

    def _origin_pair_probe(raw_url: str) -> tuple[str, str]:
        parsed = urlsplit(normalize_gemini_root_url(raw_url))
        return (parsed.scheme.lower(), parsed.netloc.lower())

    gemini_model = resolve_gemini_image_model(
        str(
            payload.get("gemini_image_model")
            or get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
            or DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"]
        )
    )

    raw_gemini_key = payload.get("gemini_api_key")
    has_explicit_key = bool(raw_gemini_key and str(raw_gemini_key).strip() and "****" not in str(raw_gemini_key))
    is_ud_image_relay = is_urban_draw_relay(gemini_base_url)

    # Strictly isolate UrbanDraw relay from Google AI Studio API keys (never leak AIza... to relay).
    if is_ud_image_relay:
        explicit_gem = str(raw_gemini_key or "").strip() if has_explicit_key else ""
        if explicit_gem and not explicit_gem.startswith(("ud_live_", "ud_dev_")):
            return {
                "status": "error",
                "ok": False,
                "reachable": False,
                "provider": "gemini",
                "model": gemini_model,
                "latency_ms": 0,
                "message": "极研云端生图仅支持设备授权登录或 ud_live_ 密钥，不会发送 Google API Key。",
            }
        if explicit_gem:
            raw_gemini_key = explicit_gem
        else:
            dev_token = get_active_urban_draw_device_token(gemini_base_url)
            if dev_token:
                raw_gemini_key = dev_token
            else:
                saved_gem = str(get_configured_gemini_api_key() or "").strip()
                raw_gemini_key = saved_gem if saved_gem.startswith(("ud_live_", "ud_dev_")) else ""
                if not raw_gemini_key:
                    return {
                        "status": "unconfigured",
                        "ok": False,
                        "reachable": False,
                        "provider": "gemini",
                        "model": gemini_model,
                        "latency_ms": 0,
                        "message": "请先一键登录极研云端账号（免粘贴密钥），或填写 ud_live_ 密钥。",
                    }
    elif not has_explicit_key:
        if _origin_pair_probe(gemini_base_url) != _origin_pair_probe(saved_gemini_base):
            return {
                "status": "error",
                "ok": False,
                "reachable": False,
                "provider": "gemini",
                "model": gemini_model,
                "latency_ms": 0,
                "message": "您切换了新的生图接口地址；为防止将旧站点的密钥发往新主机，请先填入新站点的生图密钥后再测试连接。",
            }
        raw_gemini_key = get_configured_gemini_api_key()

    return probe_gemini_image_connection(
        api_key=str(raw_gemini_key or "").strip(),
        base_url=gemini_base_url,
        model=gemini_model,
    )


@router.get("/llm-metrics", dependencies=[Depends(verify_session_token)])
def read_llm_metrics() -> dict[str, Any]:
    """Return LLM token and latency metrics from src.utils.llm_monitor."""
    from src.utils.llm_monitor import summarize_usage

    records = get_llm_metrics() or []
    total_calls = len(records)
    total_tokens = sum(int(r.get("total_tokens", 0) or 0) for r in records)
    prompt_tokens = sum(int(r.get("prompt_tokens", 0) or 0) for r in records)
    completion_tokens = sum(int(r.get("completion_tokens", 0) or 0) for r in records)
    avg_latency = (
        round(sum(float(r.get("latency_sec", 0.0) or 0.0) for r in records) / total_calls, 2)
        if total_calls > 0
        else 0.0
    )
    return {
        "status": "ok",
        "total_calls": total_calls,
        "token_basis": "estimated",
        "estimated_calls": sum(r.get("token_basis") == "estimated" for r in records),
        "usage_summary": summarize_usage(records),
        **({"avg_latency_ms": round(sum(r["latency_sec"] for r in records) * 1000 / total_calls, 1)}
           if total_calls else {}),
        "total_tokens": total_tokens,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "avg_latency_sec": avg_latency,
        "metrics": records,
        "records": records,
    }


@router.get("/project-readiness", dependencies=[Depends(verify_session_token)])
def get_project_readiness(project_id: str | None = None) -> dict[str, Any]:
    """Return canonical 0->1 workflow milestone readiness, redline status, counts, and actionable blockers."""
    from desktop.backend.harness_core.workflow_graph import compute_project_readiness
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    pid = (project_id or "").strip() or get_active_project_id()
    return compute_project_readiness(pid, engine=engine)


@router.get("/projects", dependencies=[Depends(verify_session_token)])
def list_projects() -> dict[str, Any]:
    """List all registered planning projects via SpatialEngineV2."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    projects = engine.list_projects()
    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "projects": projects,
    }


def _sync_custom_site_context(engine: Any, project_meta: dict[str, Any]) -> dict[str, Any]:
    """Synchronize active custom_site_context and return project viewport."""
    pid = str(project_meta.get("project_id") or "changchun_default")
    if hasattr(engine, "sync_site_context"):
        return engine.sync_site_context(project_meta)
    viewport = engine.get_project_viewport(pid) if hasattr(engine, "get_project_viewport") else {}
    if pid == "changchun_default":
        runtime_state.pop("custom_site_context", None)
    else:
        runtime_state["custom_site_context"] = {
            "name": str(project_meta.get("name") or pid),
            "city": str(project_meta.get("city") or "自定义城市"),
            "project_id": pid, "center": viewport.get("center"),
            "bbox": viewport.get("bbox"), "viewport": viewport,
        }
    return viewport


@router.get("/project-locations", dependencies=[Depends(verify_session_token)])
def list_project_locations() -> dict[str, Any]:
    """Small local navigation index; not a GIS download or geocoding request."""
    from src.config.project_locations import navigation_catalog

    return navigation_catalog()


@router.post("/projects", dependencies=[Depends(verify_session_token)])
def create_project(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Create a new isolated planning project workspace (supports 16-city studio presets & clean blank bases)."""
    from desktop.backend.routers.site_assets import UNIVERSITY_STUDIO_CITY_PRESETS
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    preset_id = str(payload.get("preset_id") or "").strip()
    preset_entry = next((p for p in UNIVERSITY_STUDIO_CITY_PRESETS if p["id"] == preset_id), None)
    if preset_id and not preset_entry:
        raise HTTPException(422, "未找到指定的教学示范。")
    if "clone_default" in payload and not isinstance(payload["clone_default"], bool):
        raise HTTPException(422, "示范复制必须为明确的布尔值。")
    location = payload.get("location")
    if location is not None and (preset_entry or payload.get("clone_default") or payload.get("bbox") is not None):
        raise HTTPException(422, "导航位置不可与示范工程或研究范围混用。")

    name = str(
        payload.get("name")
        or payload.get("project_name")
        or (preset_entry["name"] if preset_entry else "新建城市更新工程")
    ).strip()
    city = str(
        payload.get("city")
        or payload.get("city_name")
        or (preset_entry["city"] if preset_entry else "自定义城市")
    ).strip()

    raw_id = payload.get("project_id") or payload.get("id")
    if raw_id:
        project_id = re.sub(r"[^a-zA-Z0-9_\-\u4e00-\u9fa5]", "_", str(raw_id).strip())
    else:
        slug_src = preset_id or name.lower()
        slug = re.sub(r"[^a-zA-Z0-9_\-]", "", slug_src)[:18] or "studio"
        project_id = f"{slug}_{uuid4().hex[:12]}"

    clone_default = (
        bool(payload["clone_default"])
        if "clone_default" in payload
        else bool(preset_entry and preset_entry.get("clone_default"))
    )
    bbox = payload.get("bbox")
    # Only an explicitly selected teaching template supplies a starter rectangle.
    if bbox is None and preset_entry:
        bbox = list(preset_entry["bbox"])

    if bbox is not None and not geographic_extent(bbox):
        raise HTTPException(422, "请提供完整有效的工程经纬度范围。")
    switch = bool(payload.get("switch", True))
    engine = get_spatial_engine_v2()

    sig = inspect.signature(engine.create_project)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs: dict[str, Any] = {}
    if has_varkw or "project_id" in sig.parameters:
        kwargs["project_id"] = project_id
    if has_varkw or "name" in sig.parameters:
        kwargs["name"] = name
    if has_varkw or "city" in sig.parameters:
        kwargs["city"] = city
    if (has_varkw or "description" in sig.parameters) and "description" in payload:
        kwargs["description"] = payload["description"]
    if has_varkw or "clone_default" in sig.parameters:
        kwargs["clone_default"] = clone_default
    if (has_varkw or "bbox" in sig.parameters) and bbox:
        kwargs["bbox"] = bbox
    if location is not None:
        if not has_varkw and "location" not in sig.parameters:
            raise HTTPException(409, "当前引擎不支持导航位置。")
        kwargs["location"] = location
        kwargs["city"] = str(payload.get("city") or payload.get("city_name") or "").strip()
    if has_varkw or "switch" in sig.parameters:
        kwargs["switch"] = switch

    try:
        created = engine.create_project(**kwargs) if kwargs else engine.create_project(project_id, name, city)
    except FileExistsError as exc:
        raise HTTPException(409, "工程编号已存在，请更换编号。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    created_id = (
        created.get("project_id") or created.get("id") or project_id
        if isinstance(created, dict)
        else project_id
    )
    if switch and get_active_project_id() != created_id and hasattr(engine, "switch_project"):
        engine.switch_project(created_id)

    proj_meta = created if isinstance(created, dict) else {"project_id": created_id, "name": name, "city": city}
    viewport = _sync_custom_site_context(engine, proj_meta) if switch else {}

    return {
        "status": "ok",
        "project_id": created_id,
        "project": created,
        "viewport": viewport,
        "active_project_id": get_active_project_id(),
        "rag_protected": bool(DATA_FILES["rag"].exists()),
    }


@router.post("/projects/{project_id}/switch", dependencies=[Depends(verify_session_token)])
def switch_project(project_id: str) -> dict[str, Any]:
    """Switch active project workspace via SpatialEngineV2 and sync city viewport/context."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    res = engine.switch_project(project_id)
    viewport = _sync_custom_site_context(engine, res if isinstance(res, dict) else {"project_id": project_id})
    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "project": res,
        "viewport": viewport,
        "rag_protected": bool(DATA_FILES["rag"].exists()),
    }


@router.post("/projects/{project_id}/reset-bus", dependencies=[Depends(verify_session_token)])
def reset_project_stage_bus(project_id: str) -> dict[str, Any]:
    """Clear stage bus cache for the specified project while preserving data/rag_knowledge.json."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if hasattr(engine, "reset_stage_bus"):
        try:
            sig = inspect.signature(engine.reset_stage_bus)
            if "project_id" in sig.parameters:
                engine.reset_stage_bus(project_id=project_id)
            else:
                engine.reset_stage_bus()
        except Exception as exc:
            logger.warning("engine.reset_stage_bus warning: %s", exc)
    elif hasattr(engine, "clear_stage_bus"):
        try:
            engine.clear_stage_bus(project_id)
        except Exception:
            pass

    if project_id == get_active_project_id():
        runtime_state["stage_bus"] = {}
        cache_file = ROOT_DIR / "output" / "stage_bus_cache.json"
        if cache_file.exists():
            try:
                cache_file.write_text("{}", encoding="utf-8")
            except Exception:
                pass
        clear_all_caches()

    # Explicitly assert RAG protection (SKILLS.md Part 9)
    rag_ok = bool(DATA_FILES["rag"].exists())
    return {
        "status": "ok",
        "project_id": project_id,
        "active_project_id": get_active_project_id(),
        "rag_protected": rag_ok,
        "message": "工程阶段总线已重置，全局法规知识库 (data/rag_knowledge.json) 完好保留",
    }


@router.delete("/projects/{project_id}", dependencies=[Depends(verify_session_token)])
def delete_project(project_id: str) -> dict[str, Any]:
    """Delete a non-default project workspace while preserving data/rag_knowledge.json."""
    if project_id == "changchun_default":
        raise HTTPException(status_code=400, detail="默认示范工程 (changchun_default) 不可删除")

    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if hasattr(engine, "delete_project"):
        res = engine.delete_project(project_id)
    else:
        if get_active_project_id() == project_id:
            if hasattr(engine, "switch_project"):
                engine.switch_project("changchun_default")
            else:
                set_active_project_id("changchun_default")
        proj_dir = (DATA_DIR / "projects" / project_id).resolve()
        projects_root = (DATA_DIR / "projects").resolve()
        if proj_dir.exists() and proj_dir.parent == projects_root:
            shutil.rmtree(proj_dir, ignore_errors=True)
        reg_path = projects_root / "registry.json"
        if reg_path.exists():
            try:
                reg = json.loads(reg_path.read_text(encoding="utf-8"))
                if isinstance(reg.get("projects"), dict):
                    reg["projects"].pop(project_id, None)
                elif isinstance(reg.get("projects"), list):
                    reg["projects"] = [
                        p
                        for p in reg["projects"]
                        if (p.get("project_id") or p.get("id")) != project_id
                    ]
                if reg.get("active_project_id") == project_id:
                    reg["active_project_id"] = "changchun_default"
                reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:
                logger.warning("Failed to update registry.json on project delete: %s", exc)
        res = {"deleted": project_id}

    return {
        "status": "ok",
        "deleted_project_id": project_id,
        "result": res,
        "active_project_id": get_active_project_id(),
        "rag_protected": bool(DATA_FILES["rag"].exists()),
    }


@router.get("/stage-bus", dependencies=[Depends(verify_session_token)])
def read_stage_bus(diagnosis_only: bool = False, project_id: str | None = None,
                   project_version: int | None = None) -> dict[str, Any]:
    """The overview needs only the two checked outcomes, not project records."""
    if diagnosis_only:
        if not project_id or project_version is None:
            raise HTTPException(422, "缺少工程或数据版本。")
        try:
            return {"stages": _diagnosis_progress(_get_stage_bus_dict(), project_id, project_version)}
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "当前无法核验诊断进度。") from None
    bus_dict = _get_stage_bus_dict()
    stage_map = _build_17_stage_map(bus_dict)
    completed = [code for code, info in stage_map.items() if info["completed"]]
    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "stage_bus": bus_dict,
        "stages": stage_map,
        "completed_stages": completed,
    }


@router.post("/stage-bus", dependencies=[Depends(verify_session_token)])
def write_stage_bus_entry(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Save a (stage, key, value) entry into the active project's stage bus."""
    stage = str(payload.get("stage") or payload.get("stage_code") or "").strip()
    key = str(payload.get("key") or "").strip()
    if not stage or not key:
        raise HTTPException(status_code=400, detail="必须提供 stage 和 key 参数")

    if stage.isdigit() and len(stage) == 1:
        stage = f"0{stage}"

    value = payload.get("value") if "value" in payload else payload.get("data")
    save_stage_output(stage, key, value)

    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "stage": stage,
        "key": key,
        "full_key": f"{stage}_{key}",
    }


@router.get("/jobs", dependencies=[Depends(verify_session_token)])
def list_background_jobs() -> dict[str, Any]:
    """Return all background jobs managed by JobManager."""
    mgr = get_job_manager()
    return {
        "status": "ok",
        "jobs": mgr.list_jobs(),
    }


@router.get("/jobs/{job_id}", dependencies=[Depends(verify_session_token)])
def get_background_job(job_id: str) -> dict[str, Any]:
    """Return a single background job by ID."""
    mgr = get_job_manager()
    job = mgr.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"未找到任务: {job_id}")
    return {
        "status": "ok",
        "job": job,
        **job,
    }


@router.post("/jobs/{job_id}/cancel", dependencies=[Depends(verify_session_token)])
def cancel_background_job(job_id: str) -> dict[str, Any]:
    """Cancel a queued or running background job."""
    mgr = get_job_manager()
    job = mgr.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"未找到任务: {job_id}")
    cancelled = mgr.cancel_job(job_id)
    updated = mgr.get_job(job_id)
    return {
        "status": "ok",
        "job_id": job_id,
        "cancelled": cancelled,
        "job": updated,
    }


@router.get("/jobs/{job_id}/stream", dependencies=[Depends(verify_session_token)])
def stream_background_job(job_id: str):
    """Stream real-time SSE job progress and log updates."""
    mgr = get_job_manager()
    return sse_response(mgr.stream_job_events(job_id))
