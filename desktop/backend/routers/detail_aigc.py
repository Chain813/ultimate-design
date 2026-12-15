"""FastAPI Router for Workbench 02 Detail Design & Spatial AIGC Studio (Stages 10, 15).

Covers:
- Stage 10: 重点地段深化与改造前后对比 (`/stage10/profile`, `/stage10/generate/stream`, `/stage10/before-after`)
- Stage 15: GIS 刚性骨架 ControlNet 空间 AIGC 工坊 (`/stage15/config`, `/stage15/depth-preview`, `/stage15/polish-prompt`, `/stage15/render`)
"""

from __future__ import annotations

import base64
from contextlib import contextmanager, nullcontext
import uuid
from io import BytesIO
from hashlib import file_digest, sha256
import json
import logging
import math
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import duckdb

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictInt

from desktop.backend import stage15_scene as snapshots
from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file
from desktop.backend.job_manager import JobContext, get_job_manager
from src.engines.site_diagnostic_engine import metric, resolve_project_plot
from src.config import ROOT_DIR
from src.config.paths import get_writable_output_dir
from src.core.runtime_adapter import bind_project, get_active_project_id
from src.config.site import get_default_plot_name, get_site_city, get_site_name, uses_demo_site
from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting
from src.engines.drawing_prompt_engine import NEGATIVE_COMMON, get_drawing_profile
from src.engines.gemini_image_engine import (
    GEMINI_IMAGE_MODELS,
    GeminiImageEngine,
    GeminiImageError,
    get_gemini_model_short_label,
    is_gemini_image_configured,
    resolve_gemini_image_model,
)
from src.engines.llm_engine import (
    LLM_UNCONFIGURED_MESSAGE,
    call_llm_engine,
    call_llm_engine_stream,
    is_llm_configured,
    is_llm_error_text,
)
from src.workflow.design_context import build_design_context
from src.workflow.stage_data_bus import get_stage_bus, load_stage_output, save_stage_output
from src.workflow.stage_keys import SK

if TYPE_CHECKING:
    from PIL import Image

DEFAULT_PROJECT_ID = "changchun_default"

logger = logging.getLogger("ultimateDESIGN.backend.detail_aigc")

router = APIRouter(prefix="/api/v1/aigc", tags=["aigc"])


# ═══════════════════════════════════════════════════════════════════
# 6 Urban Renewal Strategy Styles for Stage 15
# ═══════════════════════════════════════════════════════════════════

RENEWAL_STRATEGY_STYLES: list[dict[str, Any]] = [
    {
        "id": "historic_restoration",
        "name": "历史街区修缮",
        "legacy_name": "历史保护修缮",
        "keywords": [
            "heritage preservation",
            "historical street restoration",
            "gray brick facade",
            "pitched tile roof",
            "human-scale courtyard",
            "cultural heritage vista corridor",
        ],
        "materials": "gray brick, carved timber cornice, dark slate roof tiles, granite cobblestone, warm wood mullions",
        "lighting": "warm golden hour sunlight, soft architectural shadows, subtle lantern glow",
        "colors": "warm earth tones, heritage brick red, slate gray, warm ochre, natural timber",
        "vegetation": "ancient scholar trees, ginkgo boulevard, courtyard bamboo, native shrubs",
        "atmosphere": "dignified, authentic historical memory, vibrant pedestrian heritage street",
        "negative_extra": "glass skyscraper, cyberpunk neon, megastructure, demolition debris",
        "denoising_boost": -0.08,
        "cn_weight_boost": 0.2,
    },
    {
        "id": "commercial_vitality",
        "name": "现代商业活力街区",
        "legacy_name": "历史街区文创",
        "keywords": [
            "vibrant commercial pedestrian street",
            "transparent ground floor storefront",
            "outdoor cafe seating",
            "cultural retail arcade",
            "active street frontage",
        ],
        "materials": "red brick with low-iron glass curtain inserts, matte dark steel frames, permeable terrazzo paving",
        "lighting": "bright natural daylight with warm shopfront interior lighting, inviting street ambiance",
        "colors": "terracotta red, warm white, bronze black, lively green accents",
        "vegetation": "street tree planters, floral pocket plaza, vertical green trellis",
        "atmosphere": "bustling commercial vitality, youth creative gathering, all-day walkability",
        "negative_extra": "abandoned warehouse, blank concrete wall, highway traffic, industrial pollution",
        "denoising_boost": 0.05,
        "cn_weight_boost": 0.05,
    },
    {
        "id": "sponge_green_axis",
        "name": "生态海绵绿轴",
        "legacy_name": "生态绿廊修复",
        "keywords": [
            "ecological sponge city corridor",
            "riparian waterfront promenade",
            "rain garden bioswale",
            "permeable greenway",
            "biodiversity pocket park",
        ],
        "materials": "natural timber boardwalk, porous ecological stone, gabion retaining edge, native gravel",
        "lighting": "dappled sunlight filtering through lush tree canopy, clear sky reflection on water",
        "colors": "lush emerald green, sky blue, natural cedar brown, wildflower accents",
        "vegetation": "riparian willow, wetland reeds, rain garden perennials, multi-layered native canopy",
        "atmosphere": "serene ecological resilience, human-nature harmony, low-carbon microclimate",
        "negative_extra": "hard concrete channel, barren asphalt, heavy traffic congestion",
        "denoising_boost": 0.05,
        "cn_weight_boost": 0.1,
    },
    {
        "id": "industrial_creative",
        "name": "工业遗产文创园",
        "legacy_name": "功能置换活化",
        "keywords": [
            "adaptive reuse industrial heritage",
            "long-span steel truss exhibition hall",
            "red brick sawtooth factory loft",
            "creative design studio plaza",
            "public art courtyard",
        ],
        "materials": "weathered red brick, exposed structural steel trusses, clerestory glass skylight, fair-faced concrete",
        "lighting": "dramatic skylight beams, warm industrial architectural uplighting, crisp daylight",
        "colors": "industrial rust red, charcoal steel, warm concrete gray, amber lighting",
        "vegetation": "industrial courtyard lawn, ornamental grasses, climbing ivy on brick wall",
        "atmosphere": "creative innovation hub, post-industrial cultural revival, exhibition & maker vitality",
        "negative_extra": "suburban villa, traditional thatched hut, smoke pollution",
        "denoising_boost": 0.08,
        "cn_weight_boost": 0.0,
    },
    {
        "id": "hybrid_tod",
        "name": "混合TOD社区",
        "legacy_name": "TOD 站城一体",
        "keywords": [
            "transit-oriented mixed-use community",
            "multi-level pedestrian skywalk",
            "station plaza pocket park",
            "15-minute neighborhood living hub",
            "stepped podium greenery",
        ],
        "materials": "warm stone panels, high-performance architectural glass, aluminum louvers, timber soffit",
        "lighting": "clear morning sunlight, crisp urban depth, welcoming transit hub illumination",
        "colors": "warm silver, sandstone beige, glass cyan, lush terrace green",
        "vegetation": "stepped roof gardens, linear transit greenbelt, shaded plaza trees",
        "atmosphere": "seamless multimodal connectivity, compact mixed-use vitality, inclusive community",
        "negative_extra": "sprawling parking lot, isolated highway overpass, dilapidated shacks",
        "denoising_boost": 0.1,
        "cn_weight_boost": 0.0,
    },
    {
        "id": "winter_promenade",
        "name": "寒地全季漫步街区",
        "legacy_name": "微更新修补",
        "keywords": [
            "all-season cold-climate pedestrian street",
            "enclosed glass winter garden atrium",
            "sun-drenched wind-sheltered courtyard",
            "warm façade color palette",
            "elderly-friendly barrier-free walkway",
        ],
        "materials": "insulated red-ochre brick, double-glazed solar arcade, heated non-slip stone paving, warm timber benches",
        "lighting": "low-angle warm winter sunshine, golden microclimate pocket, cozy interior glow",
        "colors": "warm terracotta, ochre gold, evergreen pine, cream limestone",
        "vegetation": "evergreen松柏 (Scots pine & spruce), birch trees, four-season hardy shrubs",
        "atmosphere": "warm microclimate comfort, all-season social vitality, intergenerational friendliness",
        "negative_extra": "bleak frozen wasteland, cold gray brutalist concrete, dark narrow alley",
        "denoising_boost": 0.0,
        "cn_weight_boost": 0.1,
    },
]


# ═══════════════════════════════════════════════════════════════════
# Helper utilities
# ═══════════════════════════════════════════════════════════════════

def _sse_event(event_type: str, payload: dict[str, Any]) -> str:
    body = {"type": event_type, "event": event_type, **payload}
    return f"event: {event_type}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


def _resolve_target_plot_and_candidates() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return resolve_project_plot()


# ═══════════════════════════════════════════════════════════════════
# Request Models
# ═══════════════════════════════════════════════════════════════════

class Stage10StreamRequest(BaseModel):
    section: str = Field(
        default="plot_design",
        description="plot_design | plot_personas | specialized_study | plot_metrics",
    )
    topic: str | None = None
    plot_name: str | None = None
    custom_prompt: str | None = None
    model: str = "deepseek-v4-pro"


class BeforeAfterUpdateRequest(BaseModel):
    stage15_item_id: str | None = None  # Optional: only the automatic gallery handoff.
    project_id: str
    plot_id: str | StrictInt
    plot_name: str | None = None
    before_url: str | None = None
    after_url: str | None = None
    before_image_url: str | None = None
    after_image_url: str | None = None
    gvi_before: float | None = None
    gvi_after: float | None = None
    pedestrian_width_before_m: float | None = None
    pedestrian_width_after_m: float | None = None
    far_before: float | None = None
    far_after: float | None = None
    vitality_before: float | None = None
    vitality_after: float | None = None


class Stage15DepthPreviewRequest(BaseModel):
    scene: snapshots.SceneSpec | None = None
    project_id: str | None = None
    mode: str = Field(
        default="white_model",
        description="white_model | plan_white | depth | plan | canny | landuse",
    )
    control_mode: str | None = None
    scope: str | None = Field(default=None, description="all | plot | bbox")
    plot_id: str | int | None = None
    target_plot_id: str | int | None = None
    plot_name: str | None = None
    target_plot_name: str | None = None
    bbox: list[float] | None = Field(
        default=None,
        description="Optional custom [min_lon, min_lat, max_lon, max_lat] selection rectangle",
    )
    view_preset: str = "birdseye_sw"
    draw_selection_outline: bool = False
    width: int = Field(default=1024, ge=256, le=2048)
    height: int = Field(default=768, ge=256, le=2048)


class Stage15PolishPromptRequest(BaseModel):
    description: str = Field(default="", description="User Chinese/English planning description")
    scene_description: str | None = None
    raw_prompt: str | None = None
    strategy_styles: list[str] = Field(default_factory=lambda: ["历史街区修缮"])
    style_preset: str | None = None
    target_plot_name: str | None = None
    view_type: str = "街景人视透视"
    drawing_name: str = "地块1AIGC推演效果图"
    model: str = "deepseek-v4-flash"


class Stage15UploadReferenceRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=128)
    filename: str = "reference.png"
    data_base64: str


class Stage15RenderRequest(BaseModel):
    comparison_plot_id: str | None = None
    scene: snapshots.SceneSpec | None = None
    preview_token: str | None = None
    draw_selection_outline: bool = False
    project_id: str | None = None
    base_plot_id: str | int | None = None
    prompt: str = ""
    negative_prompt: str = ""
    strategy_style: str = "自定义方案"
    style_preset: str | None = None
    provider: str = "auto"
    generation_mode: str = "gis_guided"
    verbatim_prompt: bool = False
    strict_reference: bool = True
    gemini_model: str | None = None
    aspect_ratio: str = "16:9"
    image_size: str = "1K"
    mode: str = "img2img"
    base_image_path: str | None = None
    reference_image_paths: list[str] = Field(default_factory=list)
    refine_source_path: str | None = None
    controlnet_type: str = "depth"
    control_mode: str | None = None
    target_plot_name: str | None = None
    view_preset: str = "birdseye_sw"
    base_scope: str | None = None
    base_bbox: list[float] | None = None
    controlnet_weight: float = 0.9
    denoising_strength: float = 0.52
    steps: int = 20
    cfg_scale: float = 7.0
    width: int = 1024
    height: int = 768
    seed: int = -1


# ═══════════════════════════════════════════════════════════════════
# Stage 10: 重点地段深化与改造前后对比
# ═══════════════════════════════════════════════════════════════════

def _build_stage10_profile_payload(plot_name: str | None = None, project_id: str | None = None,
                                   plot_id: str | None = None) -> dict[str, Any]:
    before_after = get_stage10_before_after(plot_name, project_id, plot_id)
    tp, candidates = resolve_project_plot(plot_name, plot_id)
    p_name = tp["name"]
    radar_metrics = []
    for label, key, scale in (
        ("MPI 更新潜力", "mpi", 1), ("绿视率 (GVI)", "gvi_mean", 2.5), ("天空开敞度 (SVF)", "svf_mean", 1),
        ("界面围合度", "enclosure_mean", 1), ("POI 活力密度", "poi_count", 4.5),
    ):
        raw = metric(tp.get(key))
        if raw is not None:
            if key in ("svf_mean", "enclosure_mean") and raw <= 1:
                scale = 100
            radar_metrics.append({"dimension": label, "value": round(min(100, raw * scale), 1), "raw": raw})
    statutory_redlines = {
        "height_limit_m": tp.get("height_max"), "core_height_limit_m": tp.get("core_height_max"),
        "far_limit": tp.get("far_max"), "building_density_max_pct": tp.get("density_max"),
        "green_ratio_min_pct": tp.get("green_min"), "heritage_purple_line": tp.get("heritage_purple_line"),
    }
    plot_design, plot_metrics, plot_personas, specialized_study = (
        load_stage_output("10", f"{key}_{p_name}", "")
        for key in (SK.PLOT_DESIGN, SK.PLOT_METRICS, SK.PLOT_PERSONAS, SK.SPECIALIZED_STUDY)
    )

    return {
        "status": "ok",
        "project_id": get_active_project_id(),
        "target_plot": tp,
        "candidate_plots": candidates,
        "radar_metrics": radar_metrics,
        "statutory_redlines": statutory_redlines,
        "plot_design": plot_design,
        "plot_metrics": plot_metrics,
        "plot_personas": plot_personas,
        "specialized_study": specialized_study,
        "before_after": before_after,
    }


@router.get("/stage10/profile")
@router.get("/stage10/plot-profile")
def get_stage10_profile(plot_name: str | None = None, project_id: str | None = None,
                        plot_id: str | None = None) -> dict[str, Any]:
    """Return locked target plot radar metrics, statutory redlines, and Stage 10 detailed design outputs."""
    return _build_stage10_profile_payload(plot_name, project_id, plot_id)


@router.post("/stage10/generate/stream")
@router.post("/stage10/design/stream")
def post_stage10_generate_stream(req: Stage10StreamRequest):
    """Stream SSE generation for Stage 10 (`plot_design`, `plot_personas`, `specialized_study`, `plot_metrics`)."""
    tp, _ = resolve_project_plot(req.plot_name)
    p_name = tp.get("name", get_default_plot_name())
    raw_section = (req.topic or req.section or "plot_design").strip().lower()
    topic_alias_map = {
        "plot_design": "plot_design",
        "spatial": "plot_design",
        "spatial_design": "plot_design",
        "plot_personas": "plot_personas",
        "personas": "plot_personas",
        "specialized_study": "specialized_study",
        "specialized": "specialized_study",
        "plot_metrics": "plot_metrics",
        "metrics": "plot_metrics",
    }
    section = topic_alias_map.get(raw_section, raw_section)
    section_key_map = {
        "plot_design": SK.PLOT_DESIGN,
        "plot_personas": SK.PLOT_PERSONAS,
        "specialized_study": SK.SPECIALIZED_STUDY,
        "plot_metrics": SK.PLOT_METRICS,
    }
    sk_key = section_key_map.get(section, SK.PLOT_DESIGN)
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)

    values = {k: tp[k] for k in ("area_ha", "mpi", "far_max", "height_max", "green_min") if tp.get(k) is not None}
    prompt = f"为重点地块【{p_name}】生成【{section}】深化内容。已知指标：{values}。未提供的数据请标注待核实，禁止编造。"
    if req.custom_prompt:
        prompt += f"\n补充要求：{req.custom_prompt}"

    def _event_gen():
        yield _sse_event("start", {"section": section, "plot_name": p_name})
        accumulated = ""
        error_msg = ""
        try:
            for chunk in call_llm_engine_stream(
                prompt=prompt,
                system_prompt="你是城市设计深化方案主创设计师，每个决策均须引用具体控规指标与空间数据。",
                model=req.model,
            ):
                piece = str(chunk or "")
                if not accumulated and is_llm_error_text(piece):
                    error_msg = piece.strip()
                    break
                accumulated += piece
                if is_llm_error_text(accumulated):
                    error_msg = accumulated.strip()
                    break
                yield _sse_event("chunk", {"section": section, "delta": piece, "content": accumulated})
        except Exception as exc:
            error_msg = str(exc) or "大模型推演调用失败，请检查网络或账号配置。"

        if error_msg or is_llm_error_text(accumulated):
            yield _sse_event(
                "error",
                {
                    "section": section,
                    "plot_name": p_name,
                    "message": error_msg or "大模型未返回有效深化内容，请检查模型配置或余额后重试。",
                },
            )
            return

        save_stage_output("10", f"{sk_key}_{p_name}", accumulated)
        save_stage_output("10", sk_key, accumulated)
        yield _sse_event("done", {"section": section, "plot_name": p_name, "content": accumulated, "length": len(accumulated)})

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@contextmanager
def _comparison_workspace(project_id: str, plot_id: str | int, plot_name: str | None):
    """Validate the live registry, then use only the existing workspace and parcel.

    Never run a fused-table rebuild or fallback to an in-memory project on a comparison write.
    """
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    parcel = str(plot_id).strip() if plot_id is not None else ""
    if not parcel or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", project_id):
        raise HTTPException(409, "请先在当前工程锁定目标地块。")
    engine = get_spatial_engine_v2()
    try:
        with engine._lock:
            _active_dir(engine, project_id)
            lock = engine._get_project_lock(project_id)
        with lock, engine._lock:
            folder = _active_dir(engine, project_id)
            db = _checked_file(folder / "workspace.duckdb")
            _checked_file(folder / "workspace.duckdb.wal")
            if not db.is_file():
                raise HTTPException(409, "当前工程尚未初始化，请重新载入。")
            live = engine._connections.get(project_id)
            with (nullcontext(live) if live is not None else duckdb.connect(str(db))) as conn:
                backing = conn.execute(
                    "SELECT path FROM duckdb_databases() WHERE database_name=current_database()"
                ).fetchone()
                if not backing or not backing[0] or Path(backing[0]).resolve() != db:
                    raise HTTPException(409, "无法确认当前工程的持久存储。")
                matches = conn.execute(
                    "SELECT name FROM plots WHERE CAST(plot_id AS VARCHAR)=?", [parcel]
                ).fetchall()
                name = str(matches[0][0] or "").strip() if len(matches) == 1 else ""
                if not name or (plot_name is not None and plot_name.strip() != name):
                    raise HTTPException(409, "目标地块已变化，请重新锁定。")
                if conn.execute("SELECT COUNT(*) FROM plots WHERE trim(name)=?", [name]).fetchone()[0] != 1:
                    raise HTTPException(409, "当前工程有同名地块，请核对名称并重新锁定。")
                yield conn, {"project_id": project_id, "plot_id": parcel, "plot_name": name}
    except LayerConflict:
        raise HTTPException(409, "工程已切换，请重新确认目标地块。") from None
    except (OSError, ValueError, TypeError, KeyError, duckdb.Error):
        raise HTTPException(503, "无法核对当前工程的对比图，请重新载入。") from None


def _comparison_lock(conn, owner: dict[str, str]) -> dict:
    if owner["project_id"] == DEFAULT_PROJECT_ID:
        # load_stage_output can infer a top candidate in the demo; never use that as a lock.
        lock = get_stage_bus().get("04_target_plot")
    else:
        row = conn.execute("SELECT payload_json FROM stage_bus WHERE stage_code='04' AND key='target_plot'").fetchone()
        lock = json.loads(row[0]) if row else None
    if (not isinstance(lock, dict) or lock.get("plot_id") is None
            or str(lock["plot_id"]).strip() != owner["plot_id"] or lock.get("name") != owner["plot_name"]):
        raise HTTPException(409, "目标地块未锁定或锁定已变化，请重新确认后再送至卷帘。")
    return lock


def _comparison_file(media_id: str) -> bool:
    if not isinstance(media_id, str) or not re.fullmatch(
        r"(?:uploads/ref_[0-9]+_)?[\w-]+\.(?:png|jpe?g|webp)", media_id, re.IGNORECASE
    ):
        return False
    root, _ = _aigc_folder()
    try:
        return _checked_file(root / media_id).is_file()
    except (OSError, ValueError):
        return False


def _comparison_media_id(url: str) -> str:
    _, prefix = _aigc_folder()
    # Only this project's mounted gallery and uploads, never raw/absolute user paths.
    raw = url.split("?", 1)[0].split("#", 1)[0]
    if raw.startswith(prefix + "/") and not re.search(r"%(?:2f|5c)", raw, re.IGNORECASE):
        media_id = unquote(raw[len(prefix) + 1:])
        if _comparison_file(media_id):
            return media_id
    raise HTTPException(422, "图片不存在或不属于当前工程，请从当前工程图库或参考图中选择。")


def _comparison_record(conn, owner: dict[str, str]) -> dict[str, Any]:
    # The legacy name-only and generic records are intentionally left untouched and unbound.
    row = conn.execute(
        "SELECT payload_json FROM stage_bus WHERE stage_code='10' AND key=?",
        ["comparison_v2:" + owner["plot_id"]],
    ).fetchone()
    if not row:
        return {}
    data = json.loads(row[0])
    if not isinstance(data, dict) or data.get("version") != 2 or any(data.get(k) != v for k, v in owner.items()):
        return {}
    return data


def _comparison_view(owner: dict, record: dict) -> dict[str, Any]:
    result = {"status": "ok", **owner, "origin": "project" if record else "unbound", "deltas": {}}
    _, prefix = _aigc_folder()
    for kind, label in (("before", "现状图"), ("after", "方案图")):
        media_id = record.get(f"{kind}_id")
        url = f"{prefix}/{media_id}" if _comparison_file(media_id) else None
        result[f"{kind}_url"] = result[f"{kind}_image_url"] = url
        result[f"{kind}_label"] = ("工程" if url else "待提供") + label
        result[f"{kind}_source"] = record.get(f"{kind}_source", "project") if url else None
        result[f"{kind}_metrics"] = {}
    for key, prefix in (("gvi_pct", "gvi"), ("far", "far"), ("vitality_score", "vitality"),
                        ("pedestrian_width_m", "pedestrian_width")):
        for kind in ("before", "after"):
            field = f"{kind}_metrics"
            param = f"{prefix}_{kind}" + ("_m" if key.endswith("_m") else "")
            n = metric(record.get(param))
            if result[f"{kind}_url"] and n is not None:
                result[field][key] = n
        if key in result["before_metrics"] and key in result["after_metrics"]:
            result["deltas"][prefix + "_delta"] = round(result["after_metrics"][key] - result["before_metrics"][key], 2)
    return result


@router.get("/stage10/before-after")
def get_stage10_before_after(plot_name: str | None = None, project_id: str | None = None,
                             plot_id: str | None = None) -> dict[str, Any]:
    """Legacy lookups by name alone cannot prove which comparison they belong to."""
    if not project_id or plot_id is None or not str(plot_id).strip():
        return _comparison_view({"project_id": None, "plot_id": None, "plot_name": plot_name}, {})
    with _comparison_workspace(project_id, plot_id, plot_name) as (conn, owner):
        return _comparison_view(owner, _comparison_record(conn, owner))


_ORIGIN_ERROR = "此成果的工程、设计地块或原参考图已变化或无法核验，未更新对比。"


def _lock_digest(lock: dict) -> str:
    return sha256(json.dumps(lock, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode()).hexdigest()


def _image_digest(path: Path) -> str:
    try:
        with _checked_file(path).open("rb") as stream:
            return file_digest(stream, "sha256").hexdigest()
    except (ValueError, OSError):
        raise HTTPException(409, _ORIGIN_ERROR) from None


def _capture_comparison(req: Stage15RenderRequest, pid: str, uploads: list[bytes]) -> dict | None:
    """Only a real, locked, single-parcel render can become a comparison source."""
    plot_id = req.comparison_plot_id
    if plot_id is None:
        return None
    if (not plot_id or str(req.base_plot_id) != plot_id or req.project_id != pid
            or req.base_scope != "plot" or req.refine_source_path or not req.target_plot_name
            or req.generation_mode not in {"gis_guided", "photo_guided"}):
        raise HTTPException(409, _ORIGIN_ERROR)
    with _comparison_workspace(pid, plot_id, req.target_plot_name) as (conn, owner):
        lock_hash = _lock_digest(_comparison_lock(conn, owner))
    origin = {"project_id": pid, "plot_id": plot_id, "base_plot_id": plot_id,
              "lock_sha256": lock_hash, "before_id": None, "before_sha256": None}
    if req.generation_mode == "photo_guided" and (
            not req.reference_image_paths or req.reference_image_paths[0] != req.base_image_path):
        raise HTTPException(409, _ORIGIN_ERROR)
    if req.reference_image_paths:
        source = Path(req.reference_image_paths[0])
        base, _ = _aigc_folder()
        key = "uploads/" + source.name
        if source.parent != base / "uploads" or not _comparison_file(key):
            raise HTTPException(409, _ORIGIN_ERROR)
        origin.update(before_id=key, before_sha256=sha256(uploads[0]).hexdigest()
                      if uploads else _image_digest(base / key))
    return origin


def _public_origin(origin: Any) -> dict | None:
    keys = ("project_id", "plot_id", "base_plot_id", "before_id")
    if (not isinstance(origin, dict) or origin.get("project_id") != get_active_project_id()
            or not all(isinstance(origin.get(k), str) and origin[k] for k in keys[:3])
            or origin["plot_id"] != origin["base_plot_id"]
            or (origin.get("before_id") is not None and not _comparison_file(origin["before_id"]))):
        return None
    return {k: origin.get(k) for k in keys}


def _check_gallery_origin(conn, owner: dict, req: BeforeAfterUpdateRequest) -> None:
    # Do not infer legacy records by title, or resolve client-provided filesystem paths.
    item = req.stage15_item_id
    if (not item or not re.fullmatch(r"aigc_\d+_[a-f0-9]{16}\.png", item)
            or not req.after_url or req.after_image_url or req.before_image_url
            or _comparison_media_id(req.after_url) != item):
        raise HTTPException(409, _ORIGIN_ERROR)
    base, _ = _aigc_folder()
    image = base / item
    try:
        data = json.loads(_checked_file(image.with_suffix(".json")).read_text(encoding="utf-8"))
        origin = data["comparison_origin"]
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(409, _ORIGIN_ERROR) from None
    before = _comparison_media_id(req.before_url) if req.before_url else None
    if (not _public_origin(origin) or origin["project_id"] != owner["project_id"]
            or origin["plot_id"] != owner["plot_id"]
            or origin.get("lock_sha256") != _lock_digest(_comparison_lock(conn, owner))
            or origin.get("after_id") != item or origin.get("after_sha256") != _image_digest(image)
            or origin.get("before_id") != before
            or (before and origin.get("before_sha256") != _image_digest(base / before))):
        raise HTTPException(409, _ORIGIN_ERROR)


def _save_comparison(conn, owner: dict[str, str], req: BeforeAfterUpdateRequest,
                     source: str = "project") -> dict[str, Any]:
    _comparison_lock(conn, owner)
    if req.stage15_item_id is not None:
        _check_gallery_origin(conn, owner, req)
    saved = _comparison_record(conn, owner)
    if req.stage15_item_id is not None and not req.before_url and saved.get("before_id"):
        raise HTTPException(409, "此成果未绑定原参考图，已保留原对比。需要调整时请手动选择两张对比图。")
    record = {"version": 2, **owner}
    for kind in ("before", "after"):
        urls = (getattr(req, f"{kind}_url"), getattr(req, f"{kind}_image_url"))
        ids = {_comparison_media_id(url) for url in urls if url is not None}
        if len(ids) > 1:
            raise HTTPException(422, "同一对比位置不能指定两张图片。")
        previous = saved.get(f"{kind}_id")
        if ids:
            record[f"{kind}_id"] = ids.pop()
            record[f"{kind}_source"] = source
        elif _comparison_file(previous):
            record[f"{kind}_id"] = previous
        if previous and previous == record.get(f"{kind}_id"):
            record[f"{kind}_source"] = saved.get(f"{kind}_source", "project")
    for key in ("gvi_before", "gvi_after", "pedestrian_width_before_m", "pedestrian_width_after_m",
                "far_before", "far_after", "vitality_before", "vitality_after"):
        # Metrics describe a specific image, not every later proposal at this plot.
        slot = "before_id" if "_before" in key else "after_id"
        same_image = record.get(slot) and record[slot] == saved.get(slot)
        value = metric(getattr(req, key), saved.get(key) if same_image else None)
        if value is not None:
            record[key] = value
    _comparison_lock(conn, owner)
    conn.execute(
        "INSERT OR REPLACE INTO stage_bus (stage_code, key, payload_json, updated_at) VALUES ('10', ?, ?, ?)",
        ["comparison_v2:" + owner["plot_id"], json.dumps(record, ensure_ascii=False, allow_nan=False), time.time()],
    )
    confirmed = _comparison_record(conn, owner)
    if confirmed != record:
        raise HTTPException(409, "工程或对比图已变化，请重新载入。")
    return _comparison_view(owner, confirmed)


@router.post("/stage10/before-after")
def post_stage10_before_after(req: BeforeAfterUpdateRequest) -> dict[str, Any]:
    with _comparison_workspace(req.project_id, req.plot_id, req.plot_name) as (conn, owner):
        return _save_comparison(conn, owner, req)


# ═══════════════════════════════════════════════════════════════════
# Stage 15: GIS 刚性骨架 ControlNet 空间 AIGC 工坊
# ═══════════════════════════════════════════════════════════════════

def _check_sd_webui_status() -> dict[str, Any]:
    """Non-blocking probe of configured Stable Diffusion WebUI endpoint."""
    import requests
    from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting

    sd_url = str(get_effective_setting("SD_WEBUI_URL", DEFAULT_SETTINGS["SD_WEBUI_URL"]) or "http://127.0.0.1:7860").rstrip("/")
    try:
        resp = requests.get(f"{sd_url}/sdapi/v1/sd-models", timeout=0.6)
        if resp.status_code == 200:
            models = [m.get("model_name", m.get("title", "default")) for m in resp.json()]
            return {"online": True, "url": sd_url, "models": models, "mode": "sd_webui_live"}
    except Exception:
        pass
    return {
        "online": False,
        "url": sd_url,
        "models": [],
        "mode": "offline",
    }


def _aigc_folder() -> tuple[Path, str]:
    folder = get_writable_output_dir() / "aigc"
    project = get_active_project_id()
    if project == DEFAULT_PROJECT_ID:
        return folder, "/output/aigc"
    return folder / project, f"/output/aigc/{project}"


def _scan_aigc_gallery_and_basemaps() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """List available ControlNet base maps from `static/` & `output/` and rendered AIGC gallery images."""
    base_maps: list[dict[str, Any]] = []
    candidates = [
        ("GIS 规划范围现状底图", ROOT_DIR / "static" / "research_scope_2d.png", "/static/research_scope_2d.png"),
        ("总体语义底稿图 (300DPI)", get_writable_output_dir() / "high_precision" / "总体语义底稿图_Masterplan_Semantic.png", "/output/high_precision/总体语义底稿图_Masterplan_Semantic.png"),
        ("重点地段空间诊断底图", ROOT_DIR / "assets" / "03_spatial_diagnosis.png", "/legacy-assets/03_spatial_diagnosis.png"),
    ]
    if uses_demo_site():
        for label, path, url in candidates:
            if path.exists():
                base_maps.append({"name": label, "file_path": str(path), "url": url})

    aigc_dir, url_prefix = _aigc_folder()
    previews_dir = aigc_dir / "previews"
    if previews_dir.exists():
        for p in sorted(previews_dir.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True)[:6]:
            base_maps.append(
                {
                    "name": f"ControlNet 预览: {p.name}",
                    "file_path": str(p),
                    "url": f"{url_prefix}/previews/{p.name}",
                }
            )

    gallery: list[dict[str, Any]] = []
    if aigc_dir.exists():
        for p in sorted(aigc_dir.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True)[:16]:
            sidecar: dict[str, Any] = {}
            meta_file = p.with_suffix(".json")
            if meta_file.exists():
                try:
                    loaded_meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    if isinstance(loaded_meta, dict):
                        sidecar = loaded_meta
                except Exception:
                    pass
            # Filter out any legacy offline concept synthesis artifacts left on disk
            if sidecar.get("engine") == "deterministic_concept_synthesis" or "离线" in str(sidecar.get("engine_label") or ""):
                continue
            rel_url = f"{url_prefix}/{p.name}"
            gallery.append(
                {
                    "id": sidecar.get("id") or p.stem,
                    "title": sidecar.get("title") or p.stem,
                    "style_preset": sidecar.get("style_preset") or "自定义方案",
                    "prompt": sidecar.get("prompt") or "",
                    "engine": sidecar.get("engine") or "gemini",
                    "engine_label": sidecar.get("engine_label") or "云端生图",
                    "model": sidecar.get("model") or "",
                    "aspect_ratio": sidecar.get("aspect_ratio") or "",
                    "image_size": sidecar.get("image_size") or "",
                    "generation_mode": sidecar.get("generation_mode") or "gis_guided",
                    "control_mode": sidecar.get("control_mode") or "GIS 三维白模约束",
                    "filename": p.name,
                    "comparison_origin": _public_origin(sidecar.get("comparison_origin")),
                    "file_path": str(p),
                    "output_path": str(p),
                    "url": rel_url,
                    "image_url": rel_url,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime)),
                    "size_kb": round(p.stat().st_size / 1024.0, 1),
                }
            )

    return base_maps, gallery


def _resolve_image_provider_status(sd_status: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute effective image generation provider status for UI HUD and dispatch."""
    sd_info = sd_status or _check_sd_webui_status()
    configured_provider = str(get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"]) or "auto").strip().lower()
    if configured_provider == "offline":
        configured_provider = "auto"
    gemini_ready = is_gemini_image_configured()
    gemini_model = resolve_gemini_image_model(
        get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
    )
    gemini_model_label = get_gemini_model_short_label(gemini_model)

    if configured_provider == "gemini":
        effective = "gemini" if gemini_ready else "unconfigured"
    elif configured_provider == "sd_webui":
        effective = "sd_webui" if sd_info.get("online") else "unconfigured"
    else:
        if gemini_ready:
            effective = "gemini"
        elif sd_info.get("online"):
            effective = "sd_webui"
        else:
            effective = "unconfigured"

    label_map = {
        "gemini": f"Google Gemini 云端生图 ({gemini_model_label})",
        "sd_webui": f"本地 Stable Diffusion WebUI ({sd_info.get('url', '127.0.0.1:7860')})",
        "unconfigured": "未连接生图服务（请在「设置」中一键登录 UrbanDraw 或配置密钥）",
    }
    return {
        "configured_provider": configured_provider,
        "effective_provider": effective,
        "effective_label": label_map.get(effective, label_map["unconfigured"]),
        "gemini_configured": gemini_ready,
        "gemini_model": gemini_model,
        "gemini_model_label": gemini_model_label,
        "gemini_models": list(GEMINI_IMAGE_MODELS),
        "sd_online": bool(sd_info.get("online")),
        "sd_url": sd_info.get("url", "http://127.0.0.1:7860"),
    }


@router.get("/stage15/config")
@router.get("/stage15/controlnet-layers")
def get_stage15_config() -> dict[str, Any]:
    """Return the 6 urban renewal strategy styles, ControlNet base maps, provider status, and render gallery."""
    gallery_pid = get_active_project_id()
    with bind_project(gallery_pid):
        base_maps, gallery = _scan_aigc_gallery_and_basemaps()
    sd_status = _check_sd_webui_status()
    provider_status = _resolve_image_provider_status(sd_status)
    tp, _ = _resolve_target_plot_and_candidates()

    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    layers = get_spatial_engine_v2().ensure_project_initialized(get_active_project_id())["tables"]
    gis_layers = []
    for k, label, weight in [
        ("boundary", "研究范围红线 (Boundary)", 1.0),
        ("roads", "道路骨架网络 (Roads)", 0.9),
        ("buildings", "建筑肌理轮廓 (Buildings)", 0.85),
        ("plots", "重点更新地块 (Key Plots)", 1.0),
        ("landuse", "用地性质语义 (Landuse)", 0.65),
    ]:
        gis_layers.append(
            {
                "id": k,
                "label": label,
                "default_weight": weight,
                "available": bool(layers.get(k)),
            }
        )

    from src.engines.white_model_renderer import PRESET_VIEWS

    return {
        "status": "ok",
        "target_plot": tp,
        "scene_spec_version": snapshots.SCENE_VERSION,
        "project_id": gallery_pid,
        "styles": RENEWAL_STRATEGY_STYLES,
        "strategy_styles": [s["name"] for s in RENEWAL_STRATEGY_STYLES],
        "controlnet_layers": gis_layers,
        "base_maps": base_maps,
        "view_presets": [
            {"id": k, "name": v.name, "fov": v.fov}
            for k, v in PRESET_VIEWS.items()
        ],
        "sd_status": sd_status,
        "image_provider_status": provider_status,
        "gallery": gallery,
    }


@router.post("/stage15/upload-reference")
def post_stage15_upload_reference(req: Stage15UploadReferenceRequest) -> dict[str, Any]:
    """Save a user-uploaded streetview or site reference image to `output/aigc/uploads/`."""
    if req.project_id != get_active_project_id():
        raise HTTPException(409, "工程已切换，请重新选择参考图。")
    raw_b64 = (req.data_base64 or "").strip()
    if not raw_b64:
        raise HTTPException(status_code=400, detail="上传图片内容为空")
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]

    from PIL import Image

    try:
        img_bytes = base64.b64decode(raw_b64)
        with Image.open(BytesIO(img_bytes)) as opened:
            img = opened.convert("RGB")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法解析图片文件，请选择 PNG 或 JPG 格式：{exc}") from exc

    max_dim = max(img.size)
    if max_dim > 2048:
        scale = 2048.0 / float(max_dim)
        img = img.resize((max(64, int(img.width * scale)), max(64, int(img.height * scale))), Image.Resampling.LANCZOS)

    stem = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fa5-]", "_", Path(req.filename or "site").stem)[:40] or "site"
    out_name = f"ref_{time.time_ns()}_{stem}.png"
    engine = snapshots.spatial_engine_v2.get_spatial_engine_v2()
    try:
        data = BytesIO()
        img.save(data, "PNG")
        with engine._lock:
            _active_dir(engine, req.project_id)
            aigc_dir, url_prefix = _aigc_folder()
            uploads_dir = aigc_dir / "uploads"
            out_path = uploads_dir / out_name
            _checked_file(out_path)
            uploads_dir.mkdir(parents=True, exist_ok=True)
            with _checked_file(out_path).open("xb") as handle:
                handle.write(data.getbuffer())
            _active_dir(engine, req.project_id)
    except LayerConflict:
        raise HTTPException(409, "工程已切换，请重新选择参考图。") from None
    except (ValueError, KeyError, OSError, TypeError):
        raise HTTPException(503, "无法核实当前工程或保存参考图。") from None
    rel_url = f"{url_prefix}/uploads/{out_name}"
    return {
        "status": "ok",
        "filename": out_name,
        "project_id": req.project_id,
        "file_path": str(out_path),
        "image_url": rel_url,
        "width": img.width,
        "height": img.height,
    }


def _synthesize_conditioning_image(
    mode: str,
    view_preset: str,
    plot_name: str | None,
    width: int,
    height: int,
    *,
    scope: str | None = None,
    plot_id: str | int | None = None,
    bbox: list[float] | None = None,
    draw_selection_outline: bool = False,
    scene_spec: snapshots.SceneSpec | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Generate DuckDB-powered 3D white-model / 2D plan white-model / lineart preview in `output/aigc/previews/`."""
    out_dir = _aigc_folder()[0] / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_mode = (mode or "white_model").strip().lower()
    from src.engines.white_model_renderer import render_project_white_model

    project_id = get_active_project_id()
    # A preview is immutable. Two requests at the same resolution can represent different scene revisions.
    out_path = out_dir / f"cn_{uuid.uuid4().hex}.png"
    if raw_mode == "landuse":
        from src.core.spatial_engine_v2 import get_spatial_engine_v2
        from src.engines.gis_raster import render_landuse_features

        engine = get_spatial_engine_v2()
        eff_scope = scope or ("bbox" if bbox is not None else "plot" if plot_id is not None or plot_name else "all")
        scene = engine.get_white_model_scene(project_id=project_id, scope=eff_scope, plot_id=plot_id,
                                             plot_name=plot_name, bbox=bbox, max_buildings=0)
        west, south, east, north = scene["focus_bbox"]
        features = engine.get_layer_geojson("landuse", project_id=project_id).get("features", [])
        img = render_landuse_features(features, width, height, (west, east), (south, north))
        if not img.getbbox():
            raise ValueError("当前选区没有有效用地数据。")
        img.save(out_path, "PNG")
        selected = scene.get("selected_plot") or {}
        meta = {
            "project_id": project_id, "mode": "landuse", "view_preset": view_preset, "width": width,
            "height": height, "scope": scene["scope"], "focus_bbox": scene["focus_bbox"],
            "plot_id": selected.get("plot_id"), "plot_name": selected.get("name"),
            "selected_plot_name": selected.get("name"), "engine": "GIS_Semantic_Segmentation_Overlay",
        }
    else:
        meta = render_project_white_model(
            out_path, project_id=project_id, scope=scope, plot_id=plot_id, plot_name=plot_name, bbox=bbox,
            mode=raw_mode, view_preset=view_preset, width=width, height=height,
            draw_selection_outline=draw_selection_outline,
            layer_overrides=scene_spec.overrides.model_dump() if scene_spec else None,
            include_osm_context=scene_spec.include_osm_context if scene_spec else True,
            preview_only=scene_spec is not None,
        )
    return out_path, meta


def _normalize_ring_to_plan(
    ring: list[tuple[float, float]],
    plan_bbox: list[float],
) -> list[list[float]]:
    lon0, lat0, lon1, lat1 = (float(plan_bbox[0]), float(plan_bbox[1]), float(plan_bbox[2]), float(plan_bbox[3]))
    lon_span = max(lon1 - lon0, 1e-6)
    lat_span = max(lat1 - lat0, 1e-6)
    out: list[list[float]] = []
    for lon, lat in ring:
        nx = round((float(lon) - lon0) / lon_span, 5)
        ny = round((lat1 - float(lat)) / lat_span, 5)
        out.append([nx, ny])
    return out


@router.get("/stage15/plan-context")
def get_stage15_plan_context(width: int = 1200, height: int = 900, project_id: str | None = None,
                             include_osm_context: bool = True) -> dict[str, Any]:
    """Return full-site 2D orthographic architectural white-model plan + normalized interactive plot polygons."""
    w = max(512, min(1600, int(width)))
    h = max(384, min(1200, int(height)))
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.engines.white_model_renderer import render_scene_white_model

    engine = get_spatial_engine_v2()
    project_id = get_active_project_id() if project_id is None else project_id
    before = snapshots.stamp(project_id)
    try:
        scene = engine.get_white_model_scene(project_id=project_id, scope="all", include_osm_context=include_osm_context)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    out_dir = _aigc_folder()[0] / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"plan_overview_{uuid.uuid4().hex}.png"
    meta = render_scene_white_model(
        scene,
        out_path,
        mode="plan_white",
        view_preset="overview_aerial",
        width=w,
        height=h,
        draw_selection_outline=False,
    )
    if before != snapshots.stamp(project_id) or scene.get("project_id") != project_id:
        raise HTTPException(409, "工程已切换，请重新加载底图。")
    plan_bbox = meta["render_bbox"]
    lon0, lat0, lon1, lat1 = (float(plan_bbox[0]), float(plan_bbox[1]), float(plan_bbox[2]), float(plan_bbox[3]))
    lon_span = max(lon1 - lon0, 1e-6)
    lat_span = max(lat1 - lat0, 1e-6)

    plots_payload = []
    for p in scene.get("plots") or []:
        pb = p["bbox"]
        bbox_norm = [
            round((float(pb[0]) - lon0) / lon_span, 5),
            round((lat1 - float(pb[3])) / lat_span, 5),
            round((float(pb[2]) - lon0) / lon_span, 5),
            round((lat1 - float(pb[1])) / lat_span, 5),
        ]
        rings = p.get("rings") or []
        poly_norm = _normalize_ring_to_plan(rings[0], plan_bbox) if rings else []
        plots_payload.append(
            {
                "plot_id": p["plot_id"],
                "name": p["name"],
                "bbox": pb,
                "bbox_norm": bbox_norm,
                "polygon_norm": poly_norm,
                "bldg_count": int(p.get("bldg_count") or 0),
                "intersecting_count": int(p.get("intersecting_count", p.get("bldg_count") or 0)),
                "centroid_inside_count": int(p.get("centroid_inside_count", p.get("bldg_count") or 0)),
            }
        )

    boundary_rings = scene.get("boundary_rings") or []
    boundary_norm = _normalize_ring_to_plan(boundary_rings[0], plan_bbox) if boundary_rings else []
    rel_url = f"{_aigc_folder()[1]}/previews/{out_path.name}"
    return {
        "status": "ok",
        "project_id": scene.get("project_id"),
        "include_osm_context": include_osm_context,
        "data_revision": before.data_revision,
        "plan_image_url": rel_url,
        "file_path": str(out_path),
        "width": w,
        "height": h,
        "plan_bbox": plan_bbox,
        "boundary_bbox": meta["boundary_bbox"],
        "boundary_norm": boundary_norm,
        "total_buildings": int(meta.get("buildings_count") or 0),
        "visible_count": int(meta.get("visible_count", meta.get("buildings_count") or 0)),
        "intersecting_count": int(meta.get("intersecting_count") or 0),
        "centroid_inside_count": int(meta.get("centroid_inside_count") or 0),
        "plots": plots_payload,
    }


@router.post("/stage15/depth-preview")
def post_stage15_depth_preview(req: Stage15DepthPreviewRequest) -> dict[str, Any]:
    """Generate DuckDB architectural 3D white-model / 2D plan white-model / lineart preview image."""
    pid = get_active_project_id()
    if req.project_id is not None and req.project_id != pid:
        raise HTTPException(409, "工程已切换，请重新选择白模。")
    eff_mode = (req.control_mode or req.mode or "white_model").strip().lower()
    if eff_mode == "normal":
        eff_mode = "white_model"
    eff_plot_id = req.plot_id if req.plot_id is not None else req.target_plot_id
    eff_plot_name = req.plot_name or req.target_plot_name
    if req.scene is not None:
        if (("mode" in req.model_fields_set and req.control_mode and req.mode != req.control_mode)
                or (req.plot_id is not None and req.target_plot_id is not None
                    and str(req.plot_id) != str(req.target_plot_id))
                or (req.plot_name is not None and req.target_plot_name is not None
                    and req.plot_name != req.target_plot_name)):
            raise HTTPException(422, "地块或白模模式不一致，请重新选择。")
        key = snapshots.selection(req.project_id, req.scene, req.scope, eff_plot_id, eff_plot_name, req.bbox,
                                  eff_mode, req.view_preset, req.width, req.height, req.draw_selection_outline)
        before = snapshots.stamp(key.project_id, key.spec.revision)
    try:
        out_path, meta = _synthesize_conditioning_image(
            mode=eff_mode,
            view_preset=req.view_preset,
            plot_name=eff_plot_name,
            width=req.width,
            height=req.height,
            scope=req.scope,
            plot_id=eff_plot_id,
            bbox=req.bbox,
            draw_selection_outline=req.draw_selection_outline, scene_spec=req.scene,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.warning("Stage 15 white-model preview failed: %s", type(exc).__name__)
        raise HTTPException(500, "白模底图渲染失败，请检查当前工程。") from None

    if get_active_project_id() != pid or meta["project_id"] != pid:
        raise HTTPException(409, "工程已切换，请重新选择白模。")
    rel_url = f"{_aigc_folder()[1]}/previews/{out_path.name}"
    return {
        "status": "ok",
        "project_id": pid,
        **({"scene": snapshots.issue(key, before, out_path, meta)} if req.scene is not None else {}),
        "width": req.width, "height": req.height, "draw_selection_outline": req.draw_selection_outline,
        "plot_id": meta["plot_id"], "plot_name": meta["plot_name"],
        "control_mode": meta["mode"], "view_preset": meta["view_preset"],
        "image_url": rel_url,
        "preview_url": rel_url,
        "file_path": str(out_path),
        "output_path": str(out_path),
        "mode": meta.get("mode", eff_mode),
        "scope": meta.get("scope", "all"),
        "selected_plot_name": meta.get("selected_plot_name"),
        "bldg_count": meta.get("buildings_count"),
        "visible_count": meta.get("visible_count", meta.get("buildings_count")),
        "intersecting_count": meta.get("intersecting_count"),
        "centroid_inside_count": meta.get("centroid_inside_count"),
        "focused_bldg_count": meta.get("focused_buildings_count"),
        "selection_outline_norm": meta.get("selection_outline_norm", []),
        "bbox": meta.get("render_bbox"),
        "focus_bbox": meta.get("focus_bbox"),
        "boundary_bbox": meta.get("boundary_bbox"),
        "available_plots": meta.get("available_plots", []),
        "metadata": meta,
    }


@router.post("/stage15/polish-prompt")
def post_stage15_polish_prompt(req: Stage15PolishPromptRequest) -> dict[str, Any]:
    """Polish user planning description into bilingual architectural prompt + negative prompt."""
    tp, _ = _resolve_target_plot_and_candidates()
    tp_name = req.target_plot_name or tp.get("name", get_default_plot_name())
    site_city = get_site_city() or ""
    site_name = get_site_name() or "当前基地"

    raw_desc = (req.description or req.scene_description or req.raw_prompt or "").strip()
    if not raw_desc:
        raw_desc = f"{site_city}{site_name}【{tp_name}】城市更新，保持原有红线边界、道路走向和真实空间尺度。"

    requested_styles = [req.style_preset] if req.style_preset else list(req.strategy_styles or [])
    matched_styles = [
        s for s in RENEWAL_STRATEGY_STYLES
        if s["name"] in requested_styles or s["legacy_name"] in requested_styles or s["id"] in requested_styles
    ]
    if not matched_styles:
        matched_styles = [RENEWAL_STRATEGY_STYLES[0]]

    style_names = " + ".join(s["name"] for s in matched_styles)
    kw_list = []
    mat_list = []
    light_list = []
    neg_extra_list = []
    for s in matched_styles:
        kw_list.extend(s["keywords"][:4])
        mat_list.append(s["materials"])
        light_list.append(s["lighting"])
        if s.get("negative_extra"):
            neg_extra_list.append(s["negative_extra"])

    profile = get_drawing_profile(req.drawing_name)

    deterministic_en = (
        f"masterpiece, best quality, 8k architectural visualization, {tp_name} {site_city}, "
        f"{', '.join(kw_list)}, "
        f"materials: {'; '.join(mat_list)}, "
        f"lighting: {'; '.join(light_list)}, "
        f"photorealistic architectural photography, natural lighting, highly detailed"
    )
    deterministic_zh = (
        f"{raw_desc}，融合{style_names}材质细节与自然光影，写实建筑表现质感。"
    )
    negative_prompt = (
        "low quality, blurry, distorted geometry, deformed buildings, "
        "watermark, text, signature, oversaturated"
        + (", " + ", ".join(neg_extra_list) if neg_extra_list else "")
    )

    # Attempt live LLM refinement if configured
    prompt_en = deterministic_en
    if is_llm_configured():
        try:
            llm_res = call_llm_engine(
                prompt=(
                    f"请将以下建筑与空间画面描述润色为简洁的英文视觉正向提示词（以 masterpiece, best quality 开头，聚焦材质、构图与光影，不要塞入容积率等数值）：\n"
                    f"画面：{raw_desc}\n表现风格：{style_names}"
                ),
                system_prompt="你是专业建筑可视化提示词工程师，只输出英文视觉正向提示词。",
                model=req.model,
            )
            if not is_llm_error_text(llm_res) and len(llm_res.strip()) > 40:
                prompt_en = llm_res.strip().split("[Negative]:")[0].strip()
        except Exception:
            pass

    save_stage_output("15", SK.AIGC_PROMPT, prompt_en)

    return {
        "status": "ok",
        "strategy_styles": [s["name"] for s in matched_styles],
        "drawing_precision": profile.precision,
        "prompt": prompt_en,
        "polished_prompt": prompt_en,
        "prompt_en": prompt_en,
        "prompt_zh": deterministic_zh,
        "bilingual_prompt": f"{deterministic_zh}\n\n[EN Prompt]: {prompt_en}",
        "negative_prompt": negative_prompt,
        "negative_prompt_zh": NEGATIVE_COMMON,
    }


@router.post("/stage15/render")
def post_stage15_render(req: Stage15RenderRequest) -> dict[str, Any]:
    """Submit an async job via JobManager calling cloud Gemini/UrbanDraw or local SD WebUI (no offline fallback)."""
    submitted_pid = get_active_project_id()
    if req.project_id is not None and req.project_id != submitted_pid:
        raise HTTPException(409, "工程已切换，请重新选择白模。")
    # The desktop always sets UD_SESSION_TOKEN. No missing/partial receipt may downgrade
    # to a paid legacy GIS render. Only old, sessionless API callers keep the old redraw.
    approved = None
    uploads: list[bytes] = []
    has_receipt = bool({"scene", "preview_token"} & req.model_fields_set)
    is_gis = not req.refine_source_path and req.generation_mode not in ("photo_guided", "text_only")
    if has_receipt and not is_gis:
        raise HTTPException(422, "白模预览只能用于 GIS 模式。")
    desktop_session = os.getenv("UD_SESSION_TOKEN") or os.getenv("UD_PARENT_PID")
    if is_gis and (has_receipt or "generation_mode" in req.model_fields_set or desktop_session):
        if not req.scene or not req.preview_token or req.generation_mode != "gis_guided":
            raise HTTPException(409, "请重新预览并确认白模后再生成。")
        key = snapshots.selection(req.project_id, req.scene, req.base_scope, req.base_plot_id, req.target_plot_name,
                                  req.base_bbox, req.control_mode, req.view_preset, req.width, req.height,
                                  req.draw_selection_outline)
        approved = snapshots.consume(key, req.preview_token)
    if is_gis:
        uploads = snapshots.extra_uploads(_aigc_folder()[0] / "uploads", req.reference_image_paths)
    captured = _capture_comparison(req, submitted_pid, uploads)
    tp, _ = resolve_project_plot(req.target_plot_name, req.base_plot_id)

    explicit_provider = (req.provider or "auto").strip().lower()
    if explicit_provider == "offline":
        raise HTTPException(
            status_code=400,
            detail="已永久移除离线概念合成模式，请在「设置」中连接 UrbanDraw 云端生图、Google API Key 或本地 Stable Diffusion WebUI。",
        )

    requested_provider = explicit_provider
    if requested_provider == "auto":
        saved_provider = str(
            get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"]) or "auto"
        ).strip().lower()
        requested_provider = "auto" if saved_provider == "offline" else saved_provider

    gemini_ready = is_gemini_image_configured()
    sd_status_preflight = _check_sd_webui_status()
    if requested_provider == "gemini" and not gemini_ready:
        raise HTTPException(
            status_code=400,
            detail="尚未连接云端生图服务，请先在右上角「设置」中一键登录 UrbanDraw 云端账号，或填写个人 API Key。",
        )
    if requested_provider == "sd_webui" and not sd_status_preflight["online"]:
        raise HTTPException(
            status_code=400,
            detail=f"本地 Stable Diffusion WebUI ({sd_status_preflight['url']}) 未启动，请先启动 SD WebUI（开启 --api 模式）或切换为云端生图。",
        )
    if requested_provider == "auto" and not gemini_ready and not sd_status_preflight["online"]:
        raise HTTPException(
            status_code=400,
            detail="尚未连接任何生图服务。请先在右上角「设置」中一键登录 UrbanDraw 云端账号、填写个人 API Key，或启动本地 SD WebUI。",
        )

    if approved:
        # Never change a queued local job into a cloud job if the account changes.
        if requested_provider == "auto":
            requested_provider = "gemini" if gemini_ready else "sd_webui"
        if requested_provider not in ("sd_webui", "gemini"):
            raise HTTPException(422, "不支持的白模生成服务。")
        if requested_provider == "gemini" and not req.gemini_model:
            req = req.model_copy(update={"gemini_model": resolve_gemini_image_model(
                get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
            )})
        if approved.stamp != snapshots.stamp(submitted_pid, approved.selection.spec.revision):
            raise HTTPException(409, "工程或图层已变化，请重新预览。")

    # Validate explicit refine source / photo_guided reference files BEFORE creating job or charging
    if req.refine_source_path is not None and str(req.refine_source_path).strip():
        if not Path(str(req.refine_source_path).strip()).exists():
            raise HTTPException(
                status_code=400,
                detail="微调底稿文件已不存在或已被移动，请重新从画廊选择有效图片后再试。",
            )
    elif (req.generation_mode or "").strip().lower() == "photo_guided":
        has_valid_photo = (
            bool(req.base_image_path and Path(req.base_image_path).exists())
            or any(bool(p and Path(p).exists()) for p in (req.reference_image_paths or []))
        )
        if not has_valid_photo:
            raise HTTPException(
                status_code=400,
                detail="参考图模式下未检测到有效参考图文件，请先上传图片或切换为纯文字模式。",
            )
    eff_style = (req.style_preset or "").strip() or (req.strategy_style or "").strip() or "自定义方案"
    eff_cn = req.control_mode or req.controlnet_type or "depth"
    aigc_dir, url_prefix = _aigc_folder()
    aigc_dir.mkdir(parents=True, exist_ok=True)
    seed_val = req.seed if req.seed >= 0 else int(time.time() * 1000) % 1000000
    filename = f"aigc_{seed_val}_{uuid.uuid4().hex[:16]}.png"
    output_path = aigc_dir / filename
    image_url = f"{url_prefix}/{filename}"

    save_stage_output("15", SK.AIGC_PROMPT, req.prompt)
    save_stage_output("15", SK.AIGC_SEED, seed_val)

    def _write_sidecar_meta(engine_code: str, engine_label: str, extra: dict[str, Any] | None = None) -> dict | None:
        meta_payload = {
            "id": output_path.stem,
            "title": f"{tp.get('name', '重点地块')} · {eff_style}",
            "style_preset": eff_style,
            "prompt": req.prompt,
            "engine": engine_code,
            "engine_label": engine_label,
            "generation_mode": req.generation_mode or "gis_guided",
            "control_mode": (
                "现状实景微更新"
                if req.generation_mode == "photo_guided"
                else "纯文字概念探索"
                if req.generation_mode == "text_only"
                else f"GIS 三维体块约束 ({eff_cn})"
            ),
            **(extra or {}),
        }
        try:
            if captured:
                meta_payload["comparison_origin"] = {
                    **captured, "after_id": output_path.name, "after_sha256": _image_digest(output_path),
                }
            meta_path = _checked_file(output_path.with_suffix(".json"))
            meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            return _public_origin(captured)
        except Exception:
            return None  # Preserve a successful image, never infer an unverified pairing.

    def _aigc_worker(ctx: JobContext) -> dict[str, Any]:
        with bind_project(submitted_pid):
            return _render_in_project(ctx)

    def _render_in_project(ctx: JobContext) -> dict[str, Any]:
        ctx.update(progress=15, message="正在准备地块空间底图与规划控制约束...", log="加载靶向地块边界与建筑白模")
        if approved:
            snapshots.verify(approved)
        if captured and _capture_comparison(req, submitted_pid, uploads) != captured:
            raise HTTPException(409, _ORIGIN_ERROR)
        # The approved provider and local endpoint were resolved before enqueue.
        sd_status = sd_status_preflight if approved else _check_sd_webui_status()
        prompt_text = req.prompt or f"{tp.get('name')} {eff_style} 城市更新建筑效果图，温暖光影，写实摄影"
        neg_text = req.negative_prompt or "low quality, blurry, watermark, distorted"

        use_gemini = (
            requested_provider == "gemini"
            or (requested_provider == "auto" and is_gemini_image_configured())
        )
        use_sd = (
            requested_provider == "sd_webui"
            or (requested_provider == "auto" and not use_gemini and sd_status["online"])
        )

        # The compatibility base_image_path is never read for GIS. Only a verified PNG
        # (or a fresh redraw on the old sessionless API) may reach a provider.
        gis_ref: Path | bytes | None = approved.png if approved else None
        if is_gis and not approved:
            scope = req.base_scope or ("bbox" if req.base_bbox is not None else "plot"
                                       if req.base_plot_id is not None or req.target_plot_name else "all")
            gis_ref, selection = _synthesize_conditioning_image(
                eff_cn, req.view_preset, req.target_plot_name if scope == "plot" else None, req.width,
                req.height, scope=scope, plot_id=req.base_plot_id if scope == "plot" else None,
                bbox=req.base_bbox if scope == "bbox" else None,
            )
            if selection.get("project_id") != submitted_pid or not gis_ref.is_file():
                raise ValueError("白模生成失败或工程已切换，已停止生图。")

        if use_gemini:
            eff_gemini_model = resolve_gemini_image_model(
                req.gemini_model
                or get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
            )
            model_short = get_gemini_model_short_label(eff_gemini_model)
            ref_img_paths: list[Path | bytes] = []
            seen_ref_keys: set[str] = set()

            def _push_ref(candidate: str | Path | None) -> None:
                if not candidate or len(ref_img_paths) >= 4:
                    return
                p = Path(candidate)
                if not p.exists():
                    return
                key = str(p.resolve())
                if key in seen_ref_keys:
                    return
                seen_ref_keys.add(key)
                ref_img_paths.append(p)

            gen_mode = req.generation_mode or "gis_guided"
            is_refine = bool(req.refine_source_path and Path(req.refine_source_path).exists())

            if is_refine:
                _push_ref(req.refine_source_path)
                for extra_p in req.reference_image_paths:
                    _push_ref(extra_p)
            elif gen_mode == "photo_guided":
                _push_ref(req.base_image_path)
                for extra_p in req.reference_image_paths:
                    _push_ref(extra_p)
                if not ref_img_paths:
                    raise ValueError("参考图已失效，已停止生图。")
            elif gen_mode != "text_only":
                if approved:
                    ref_img_paths.extend([approved.png, *uploads])
                else:
                    _push_ref(gis_ref)
                    if not ref_img_paths:
                        raise ValueError("当前白模不可用，已停止生图。")
                    ref_img_paths.extend(uploads)

            ctx.update(
                progress=45,
                message=f"正在调用 {model_short} 云端{'微调' if is_refine else '生成'}效果图...",
                log=f"发送多模态请求 ({'refine' if is_refine else gen_mode}, refs={len(ref_img_paths)}, {req.aspect_ratio}, {req.image_size})",
            )
            gem_engine = GeminiImageEngine(model=eff_gemini_model)
            gen_kwargs: dict[str, Any] = {
                "reference_image": ref_img_paths[0] if ref_img_paths else None,
                "generation_mode": gen_mode,
                "aspect_ratio": req.aspect_ratio or "16:9",
                "image_size": req.image_size or "1K",
                "verbatim_prompt": req.verbatim_prompt,
                "strict_reference": req.strict_reference,
            }
            if len(ref_img_paths) > 1:
                gen_kwargs["reference_images"] = ref_img_paths[1:]
            if is_refine:
                gen_kwargs["refine_mode"] = True
            # Surface GeminiImageError / network errors honestly to JobManager (no offline fallback)
            gem_res = gem_engine.generate(
                prompt=prompt_text,
                **gen_kwargs,
            )
            gem_res.image.save(output_path, "PNG")
            save_stage_output("15", SK.AIGC_IMAGE, str(output_path))
            save_stage_output("15", "sd_result_path", str(output_path))
            charged_yuan = str(gem_res.metadata.get("charged_yuan", "") or "")
            balance_yuan = str(gem_res.metadata.get("balance_yuan", "") or "")
            sidecar_extra: dict[str, Any] = {
                "model": gem_res.model,
                "interaction_id": gem_res.interaction_id,
                "aspect_ratio": gem_res.aspect_ratio,
                "image_size": gem_res.image_size,
            }
            if charged_yuan:
                sidecar_extra["charged_yuan"] = charged_yuan
            if balance_yuan:
                sidecar_extra["balance_yuan"] = balance_yuan
            comparison_origin = _write_sidecar_meta(
                "gemini",
                model_short,
                sidecar_extra,
            )
            billing_suffix = (
                f"（实扣 ¥{charged_yuan} · 余额 ¥{balance_yuan}）"
                if charged_yuan and balance_yuan
                else ""
            )
            ctx.update(
                progress=100,
                message=f"{model_short} 规划效果图生成完成！{billing_suffix}",
                log=f"已保存至 {output_path} ({gem_res.latency_ms} ms)",
                output_path=str(output_path),
            )
            return {
                "output_path": str(output_path),
                "image_url": image_url,
                "seed": seed_val,
                "comparison_origin": comparison_origin,
                "engine": "gemini",
                "engine_label": model_short,
                "model": gem_res.model,
                "interaction_id": gem_res.interaction_id,
                "charged_yuan": charged_yuan,
                "balance_yuan": balance_yuan,
            }

        if use_sd and sd_status["online"]:
            from PIL import Image
            from src.engines.stable_diffusion_engine import SDPipeline

            ctx.update(progress=40, message=f"已连接本地 SD WebUI ({sd_status['url']})，正在执行 ControlNet 渲染...", log="调用 SDPipeline 执行生图")
            pipe = SDPipeline(base_url=sd_status["url"])
            pipe.txt2img(
                prompt=prompt_text,
                negative_prompt=neg_text,
                width=req.width,
                height=req.height,
                steps=req.steps,
                cfg_scale=req.cfg_scale,
                seed=seed_val,
            )
            try:
                if req.refine_source_path and Path(req.refine_source_path).exists():
                    cond_path = Path(req.refine_source_path)
                    with Image.open(cond_path) as cond_img:
                        cn_mod = "canny" if eff_cn == "canny" else "depth"
                        pipe.add_controlnet(cond_img.convert("RGB"), module=cn_mod, model=f"control_v11p_sd15_{cn_mod}", weight=req.controlnet_weight)
                elif req.generation_mode != "text_only":
                    cond_path = gis_ref
                    if req.generation_mode == "photo_guided":
                        cond_path = next((Path(path) for path in [req.base_image_path, *req.reference_image_paths]
                                          if path and Path(path).is_file()), None)
                    if not cond_path:
                        raise ValueError("当前底图不可用，已停止生图。")
                    source = BytesIO(cond_path) if isinstance(cond_path, bytes) else cond_path
                    with Image.open(source) as cond_img:
                        cn_mod = "canny" if eff_cn == "canny" else "depth"
                        pipe.add_controlnet(cond_img.convert("RGB"), module=cn_mod, model=f"control_v11p_sd15_{cn_mod}", weight=req.controlnet_weight)
            except Exception as cn_exc:
                raise ValueError(f"ControlNet 底图预处理失败，已停止生图：{cn_exc}") from cn_exc
            sd_res = pipe.run()
            if not sd_res.images:
                raise RuntimeError("本地 SD WebUI 未返回有效图像。")
            sd_res.images[0].save(output_path, "PNG")
            save_stage_output("15", SK.AIGC_IMAGE, str(output_path))
            save_stage_output("15", "sd_result_path", str(output_path))
            comparison_origin = _write_sidecar_meta("sd_webui_live", "本地 SD WebUI")
            ctx.update(
                progress=100,
                message="本地 SD WebUI 空间渲染完成",
                log=f"已保存至 {output_path}",
                output_path=str(output_path),
            )
            return {
                "output_path": str(output_path),
                "image_url": image_url,
                "seed": sd_res.seed,
                "comparison_origin": comparison_origin,
                "engine": "sd_webui_live",
                "engine_label": "本地 SD WebUI",
            }

        raise RuntimeError(
            "未检测到可用的云端生图服务或本地 SD WebUI，请在右上角「设置」中一键登录 UrbanDraw 云端账号或配置密钥。"
        )

    job_snap = get_job_manager().submit_job(
        name=f"Stage 15 空间 AIGC 渲染 ({eff_style})",
        category="aigc_render",
        fn=_aigc_worker,
    )

    return {
        "status": "ok",
        "job_id": job_snap["job_id"],
        "job": job_snap,
        "image_url": image_url,
        "output_path": str(output_path),
        "seed": seed_val,
    }
