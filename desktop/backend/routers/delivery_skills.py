"""FastAPI Router for Workbench 03 Digital Guidelines, Systems & Engineering Delivery (Stages 09, 11, 12, 13, 16).

Covers:
- Stage 09: 专项系统设计 (`/stage09/state`, `/stage09/generate/stream`)
- Stage 11: 实施路径与分期甘特图 (`/stage11/phasing`)
- Stage 12: 9 章节法定城市设计导则与 Word 导出 (`/stage12/state`, `/stage12/generate/stream`, `/stage12/export-docx`)
- Stage 13: 工程图纸、A3 图框拼装、AutoCAD DXF 与完整报告流水线 (`/stage13/drawings`, `/stage13/render-drawing`, `/stage13/compose-a3`, `/stage13/export-dxf`, `/stage13/compile-report`)
- Stage 16: 智能体 Skill 规范手册与多方冲突听证会模拟 (`/stage16/skills`, `/stage16/hearing/stream`)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from desktop.backend.job_manager import JobContext, get_job_manager
from src.config import GIS_FILES, ROOT_DIR, resolve_path
from src.config.paths import get_writable_output_dir
from src.core.runtime_adapter import bind_project, get_active_project_id
from src.config.site import (
    get_author_info,
    get_institution_info,
    get_landmarks,
    get_site_city,
    get_site_config,
    get_site_district,
    get_site_name,
)
from src.engines.guideline_prompt import build_guideline_prompt
from src.engines.llm_engine import (
    LLM_UNCONFIGURED_MESSAGE,
    call_llm_engine,
    call_llm_engine_stream,
    is_llm_configured,
    is_llm_error_text,
)
from src.stages.stage12_guideline.sections import GUIDELINE_SECTIONS
from src.stages.stage16_skills.logic import get_skill_conflict_scenarios
from src.workflow.stage_data_bus import load_stage_output, save_stage_output
from src.workflow.stage_keys import SK

if TYPE_CHECKING:
    from PIL import Image

DEFAULT_PROJECT_ID = "changchun_default"

logger = logging.getLogger("ultimateDESIGN.backend.delivery_skills")

router = APIRouter(prefix="/api/v1/delivery", tags=["delivery"])


def run_full_pipeline(*args: Any, **kwargs: Any) -> Any:
    """Lazy wrapper around `document_pipeline.run_full_pipeline` (preserves test monkeypatches)."""
    from src.engines.document_pipeline import run_full_pipeline as _impl

    return _impl(*args, **kwargs)


def run_light_pipeline(*args: Any, **kwargs: Any) -> Any:
    """Lazy wrapper around `document_pipeline.run_light_pipeline` (preserves test monkeypatches)."""
    from src.engines.document_pipeline import run_light_pipeline as _impl

    return _impl(*args, **kwargs)


def generate_official_word_doc(*args: Any, **kwargs: Any) -> Any:
    """Lazy wrapper around `document_generator.generate_official_word_doc`."""
    from src.utils.document_generator import generate_official_word_doc as _impl

    return _impl(*args, **kwargs)


def _delivery_folder() -> tuple[Path, str]:
    folder = get_writable_output_dir() / "deliverables"
    url = "/output/deliverables"
    project_id = get_active_project_id()
    if project_id != DEFAULT_PROJECT_ID:
        return folder / project_id, f"{url}/{project_id}"
    return folder, url


def _project_base_map(code: str) -> Image.Image:
    import geopandas as gpd
    from PIL import Image, ImageDraw
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if code not in {"dr_004", "dr_005"} or "00_layer_source_boundary" not in engine.load_stage_bus_flat():
        raise HTTPException(422, "请先导入本工程红线生成区位或范围示意图，其他图种需要提供本工程的成图。")
    features = engine.get_layer_geojson("boundary")["features"]
    if not features:
        raise HTTPException(422, "当前工程缺少可用的红线。")
    frame = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    frame = frame.to_crs(frame.estimate_utm_crs())
    min_x, min_y, max_x, max_y = frame.total_bounds
    scale = min(1440 / max(max_x - min_x, 1), 970 / max(max_y - min_y, 1))
    cx, cy = (min_x + max_x) / 2, (min_y + max_y) / 2
    img = Image.new("RGB", (1600, 1130), "#f6f8f6")
    draw = ImageDraw.Draw(img)

    def pixels(ring):
        return [(800 + (x - cx) * scale, 565 - (y - cy) * scale) for x, y, *_ in ring.coords]

    for geom in frame.geometry:
        for poly in geom.geoms if geom.geom_type == "MultiPolygon" else (geom,):
            draw.polygon(pixels(poly.exterior), fill="#e8efe8", outline="#c43136", width=4)
            for hole in poly.interiors:
                draw.polygon(pixels(hole), fill="#f6f8f6", outline="#c43136", width=2)
    return img


# ═══════════════════════════════════════════════════════════════════
# Helper utilities
# ═══════════════════════════════════════════════════════════════════

def _sse_event(event_type: str, payload: dict[str, Any]) -> str:
    body = {"type": event_type, "event": event_type, **payload}
    return f"event: {event_type}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


def _safe_deliverable_path(
    deliverables_dir: Path,
    raw_filename: str | None,
    required_ext: str,
    default_stem: str,
) -> Path:
    """Validate and resolve a deliverable output path strictly inside `deliverables_dir`."""
    base_dir = deliverables_dir.resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    if raw_filename is not None and str(raw_filename).strip():
        candidate = str(raw_filename).strip()
        if (
            "/" in candidate
            or "\\" in candidate
            or ".." in candidate
            or ":" in candidate
            or "\x00" in candidate
            or Path(candidate).name != candidate
        ):
            raise HTTPException(
                status_code=400,
                detail="导出文件名非法：仅允许纯文件名，禁止包含路径分隔符、盘符或上级目录引用。",
            )
        fname = candidate
    else:
        fname = f"{default_stem}_{int(time.time())}{required_ext}"

    if not fname.lower().endswith(required_ext.lower()):
        fname += required_ext
    out_path = (base_dir / fname).resolve()
    if not out_path.is_relative_to(base_dir):
        raise HTTPException(status_code=400, detail="导出目标路径越界：文件必须位于成果目录内。")
    return out_path


def _resolve_target_plot(
    target_plot_id: str | None = None,
    target_plot_name: str | None = None,
) -> dict[str, Any]:
    site_cfg = get_site_config() or {}
    city = get_site_city() or site_cfg.get("city", "长春市") or "长春市"
    site_name = get_site_name() or site_cfg.get("name", "伪满皇宫周边街区") or "伪满皇宫周边街区"
    reg = site_cfg.get("regulatory_limits", {}) or {}
    tp = (
        load_stage_output("04", "target_plot")
        or load_stage_output("05", "target_plot")
        or load_stage_output("07", "target_plot")
    )
    if not isinstance(tp, dict) or not tp.get("name"):
        is_cc = ("伪满" in site_name) or ("长春" in city)
        tp = {
            "name": "长春水产大市场" if is_cc else f"{site_name}重点更新地块",
            "mpi": 88.5,
            "priority": "P1 优先更新",
            "area_ha": 3.2,
            "land_use": "商业/文创/公园绿地混合用地",
            "far_max": float(reg.get("far_max", 1.4)),
            "height_max": float(reg.get("general_zone_height_limit_m", 18.0)),
            "core_height_max": float(reg.get("core_zone_height_limit_m", 9.0)),
            "density_max": float(reg.get("building_density_max_pct", 35.0)),
            "green_min": float(reg.get("green_ratio_min_pct", 25.0)),
        }
    else:
        tp = dict(tp)
        tp.setdefault("far_max", float(reg.get("far_max", 1.4)))
        tp.setdefault("height_max", float(reg.get("general_zone_height_limit_m", 18.0)))
        tp.setdefault("core_height_max", float(reg.get("core_zone_height_limit_m", 9.0)))
        tp.setdefault("density_max", float(reg.get("building_density_max_pct", 35.0)))
        tp.setdefault("green_min", float(reg.get("green_ratio_min_pct", 25.0)))

    req_pid = str(target_plot_id or "").strip()
    req_name = str(target_plot_name or "").strip()
    if req_pid or req_name:
        try:
            from src.core.spatial_engine_v2 import get_spatial_engine_v2

            fused = get_spatial_engine_v2().get_fused_plots() or []
            matched = next(
                (
                    p
                    for p in fused
                    if isinstance(p, dict)
                    and (
                        (req_pid and str(p.get("plot_id", "")).strip() == req_pid)
                        or (req_name and str(p.get("name", "")).strip() == req_name)
                    )
                ),
                None,
            )
            if matched:
                tp = {**tp, **matched}
        except Exception:
            pass
        if req_pid:
            tp["plot_id"] = req_pid
        if req_name:
            tp["name"] = req_name
    return tp


# ═══════════════════════════════════════════════════════════════════
# Request Models
# ═══════════════════════════════════════════════════════════════════

class Stage09StreamRequest(BaseModel):
    section: str = Field(
        default="traffic_system",
        description="traffic_system | public_space | building_form | landscape_style | industry_planning",
    )
    custom_prompt: str | None = None
    model: str = "deepseek-v4-pro"


class Stage11PhasingUpdateRequest(BaseModel):
    project_id: str | None = None
    plots: list[dict[str, Any]] | None = None
    phases: list[dict[str, Any]] | None = None
    region_phasing: str | None = None


class Stage12StreamRequest(BaseModel):
    chapter_id: str | None = Field(default=None, description="1..9 for single chapter, or None/all for full 9-chapter guideline")
    target_plot_id: str | None = None
    target_plot_name: str | None = None
    custom_prompt: str | None = None
    model: str = "deepseek-v4-pro"


class Stage12ExportDocxRequest(BaseModel):
    title: str | None = None
    content: str | None = None
    chapters: list[dict[str, Any]] | dict[str, Any] | None = None
    filename: str | None = None


class Stage13RenderDrawingRequest(BaseModel):
    drawing_type: str = Field(default="dr_004", description="e.g. dr_004, dr_014, dr_051 or Chinese title like 现状区位图")
    code: str | None = None
    title: str | None = None


class Stage13ComposeA3Request(BaseModel):
    drawing_type: str = "现状区位图"
    code: str | None = None
    drawing_number: str = ""
    title: str = ""
    chapter: str = ""
    summary: str = ""
    description_lines: list[str] = Field(default_factory=list)
    scale_text: str = "1:5000"
    author: str = ""
    author_id: str = ""
    organization: str = ""
    image_path: str | None = None


class Stage13ExportDxfRequest(BaseModel):
    filename: str | None = None
    target_crs: str | None = None
    max_buildings: int = Field(default=800, ge=50, le=120000)


class Stage13CompileReportRequest(BaseModel):
    mode: str = Field(default="light", description="light | full")
    author_name: str = ""
    author_id: str = ""
    organization: str = ""


class Stage16HearingRequest(BaseModel):
    scenario_key: str | None = None
    custom_conflict: str | None = None
    model: str = "deepseek-v4-flash"


# ═══════════════════════════════════════════════════════════════════
# Stage 09: 专项系统设计
# ═══════════════════════════════════════════════════════════════════

@router.get("/stage09/state")
def get_stage09_state() -> dict[str, Any]:
    """Return Stage 09 4 specialized systems and industry planning state."""
    return {
        "status": "ok",
        "target_plot": _resolve_target_plot(),
        "traffic_system": load_stage_output("09", SK.TRAFFIC_SYSTEM, "") or "",
        "public_space": load_stage_output("09", SK.PUBLIC_SPACE, "") or "",
        "building_form": load_stage_output("09", SK.BUILDING_FORM, "") or "",
        "landscape_style": load_stage_output("09", SK.LANDSCAPE_STYLE, "") or "",
        "industry_planning": load_stage_output("09", SK.INDUSTRY_PLANNING, "") or "",
    }


@router.post("/stage09/generate/stream")
@router.post("/stage09/systems/stream")
def post_stage09_generate_stream(req: Stage09StreamRequest):
    """Stream SSE generation for Stage 09 specialized systems or industry planning."""
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)
    section = (req.section or "traffic_system").strip().lower()
    tp = _resolve_target_plot()
    key_map = {
        "traffic_system": SK.TRAFFIC_SYSTEM,
        "public_space": SK.PUBLIC_SPACE,
        "building_form": SK.BUILDING_FORM,
        "landscape_style": SK.LANDSCAPE_STYLE,
        "industry_planning": SK.INDUSTRY_PLANNING,
    }
    sk_key = key_map.get(section, SK.TRAFFIC_SYSTEM)

    prompt = (
        f"请为靶向地块【{tp.get('name')}】及所在规划研究范围生成 Stage 09 专项系统【{section}】详细方案，"
        f"严格遵守 FAR≤{tp.get('far_max')}、限高≤{tp.get('height_max')}m、绿地率≥{tp.get('green_min')}%。"
    )
    if req.custom_prompt:
        prompt += f"\n补充要求：{req.custom_prompt}"

    def _event_gen():
        yield _sse_event("start", {"section": section})
        accumulated = ""
        error_msg = ""
        try:
            for chunk in call_llm_engine_stream(
                prompt=prompt,
                system_prompt="你是资深城乡规划专项系统总师，所有建议须落到具体空间节点与量化指标。",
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
            error_msg = str(exc) or "专项系统规划推演失败，请检查网络连接或账号配置。"

        if error_msg or is_llm_error_text(accumulated):
            yield _sse_event(
                "error",
                {
                    "section": section,
                    "message": error_msg or "大模型未返回有效专项规划内容，请检查模型配置或余额后重试。",
                },
            )
            return

        save_stage_output("09", sk_key, accumulated)
        yield _sse_event("done", {"section": section, "content": accumulated, "length": len(accumulated)})

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


# ═══════════════════════════════════════════════════════════════════
# Stage 11: 实施路径与分期甘特图
# ═══════════════════════════════════════════════════════════════════

def _build_stage11_phasing_payload(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    tp = _resolve_target_plot()
    saved = load_stage_output("11", "phasing_payload", {})
    if not isinstance(saved, dict):
        saved = {}
    src = {**saved, **(overrides or {})}

    if get_active_project_id() != DEFAULT_PROJECT_ID:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        plots = src.get("plots")
        if not isinstance(plots, list):
            plots = [
                {"plot_id": p["plot_id"], "name": p["name"], "area_ha": p["area_ha"]}
                for p in get_spatial_engine_v2().build_fused_plots_table()
            ]
        phases = src.get("phases") or []
        return {
            "status": "ok", "target_plot": tp, "plots": plots, "classification_table": plots,
            "phases": phases, "echarts_gantt": [],
            "region_phasing": src.get("region_phasing") or "",
            "investment_estimate": {
                "total_investment_yi_cny": round(sum(float(p.get("investment_yi_cny") or 0) for p in plots), 2),
            },
        }

    from src.engines.site_diagnostic_engine import get_plot_diagnostics

    diags = get_plot_diagnostics() or []
    default_plots = []
    if diags:
        modes = ["改 (存量桁架活化+局部拆违)", "留 (工业遗产保护修缮)", "改 (街巷风貌微更新)", "留/改 (社区公服织补)", "拆/改 (TOD门户复合改造)"]
        phases_map = ["近期 (1–2年)", "中期 (3–5年)", "近期 (1–2年)", "中期 (3–5年)", "远期 (5–10年)"]
        for idx, d in enumerate(sorted(diags, key=lambda x: float(x.get("mpi_score", 0)), reverse=True)):
            area_ha = float(d.get("area_ha", 2.8) or 2.8)
            inv_yi = round(area_ha * 0.72, 2)
            default_plots.append(
                {
                    "plot_id": f"plot_{idx + 1:02d}",
                    "name": d.get("name", f"重点地块-{idx + 1}"),
                    "mpi_score": float(d.get("mpi_score", 82.0)),
                    "area_ha": area_ha,
                    "renewal_mode": modes[idx % len(modes)],
                    "retain_pct": 55 if idx == 0 else (75 if idx == 1 else 60),
                    "renovate_pct": 30 if idx == 0 else (20 if idx == 1 else 30),
                    "demolish_pct": 15 if idx == 0 else (5 if idx == 1 else 10),
                    "phase": phases_map[idx % len(phases_map)],
                    "investment_yi_cny": inv_yi,
                    "funding_source": "专项债 40% + 社会文旅资本 45% + 市级更新基金 15%",
                    "macro_role": "一级触媒引爆节点，反哺滨水绿道与社区公服" if idx == 0 else "次级联动节点，织补片区慢行与产业生态",
                }
            )
    else:
        default_plots.append(
            {
                "plot_id": "plot_01",
                "name": tp.get("name", "长春水产大市场"),
                "mpi_score": float(tp.get("mpi", 88.5)),
                "area_ha": float(tp.get("area_ha", 3.2)),
                "renewal_mode": "改 (存量桁架活化+局部拆违)",
                "retain_pct": 55,
                "renovate_pct": 30,
                "demolish_pct": 15,
                "phase": "近期 (1–2年)",
                "investment_yi_cny": 2.45,
                "funding_source": "专项债 40% + 社会文旅资本 45% + 市级更新基金 15%",
                "macro_role": "一级触媒引爆节点，反哺滨水绿道与社区公服",
            }
        )

    plots_table = src.get("plots") if isinstance(src.get("plots"), list) and src.get("plots") else default_plots
    tp_name = plots_table[0]["name"] if plots_table else tp.get("name", "长春水产大市场")

    phases_schedule = src.get("phases") or [
        {
            "phase_id": "phase_1",
            "name": "近期实施（1–2年）：触媒引爆与民生急需补短板",
            "period": "第 1–2 年",
            "start_year": 1,
            "end_year": 2,
            "tasks": [
                f"启动【{tp_name}】违建腾退、大跨度工业桁架加固与 1500㎡ 平价净菜市集建设",
                "贯通伊通河/核心区首期 2.4km 滨水海绵慢行绿道与 3 处适老口袋公园",
                "完成地下一层 220 泊智慧共享车库与市政雨污分流管网改造",
            ],
            "investment_yi_cny": 3.6,
            "kpi": "绿地率提升至 ≥25%，新增便民公服 3,200㎡，核心街巷 100% 人车分流",
        },
        {
            "phase_id": "phase_2",
            "name": "中期推进（3–5年）：产业集群培育与风貌街巷缝合",
            "period": "第 3–5 年",
            "start_year": 3,
            "end_year": 5,
            "tasks": [
                "推进工业遗存老厂区文创孵化园与历史街区立面三段式风貌修缮",
                "打通跨铁/干道慢行景观连桥，实现 TOD 站点 800m 全季风雨连廊贯通",
                "导入主理人文商旅品牌矩阵，启动 8% 商业运营收益反哺社区维护基金",
            ],
            "investment_yi_cny": 5.8,
            "kpi": "混合用地比例达 35%，街道平均绿视率 GVI ≥ 26%，年均文旅接待量增长 45%",
        },
        {
            "phase_id": "phase_3",
            "name": "远期深化（5–10年）：全域数字孪生治理与长效品牌运营",
            "period": "第 5–10 年",
            "start_year": 5,
            "end_year": 10,
            "tasks": [
                "全面完成外围老旧居住组团微更新与 15 分钟完整社区全覆盖",
                "建成片区级 CIM 数字孪生智慧运营与碳中和能耗监测平台",
                "形成可复制的政-企-民共建共治共享长效资产管理闭环",
            ],
            "investment_yi_cny": 4.2,
            "kpi": "15分钟生活圈覆盖率 100%，社会资本投资回收期控制在 8.5 年以内",
        },
    ]

    total_inv = round(sum(float(p.get("investment_yi_cny", 0)) for p in phases_schedule), 2)

    echarts_gantt = [
        {"task": f"【{tp_name}】拆违与桁架加固", "phase": "近期 (1–2年)", "start_month": 1, "end_month": 12, "progress": 100, "color": "#0071E3"},
        {"task": "1500㎡ 便民净菜市集与适老驿站", "phase": "近期 (1–2年)", "start_month": 6, "end_month": 18, "progress": 90, "color": "#10B981"},
        {"task": "滨水生态绿道与口袋公园群", "phase": "近期 (1–2年)", "start_month": 8, "end_month": 24, "progress": 85, "color": "#22C55E"},
        {"task": "存量工业遗产文创园功能置换", "phase": "中期 (3–5年)", "start_month": 18, "end_month": 48, "progress": 60, "color": "#8B5CF6"},
        {"task": "历史风貌街巷立面织补与视廊整治", "phase": "中期 (3–5年)", "start_month": 24, "end_month": 54, "progress": 55, "color": "#F59E0B"},
        {"task": "TOD 慢行连桥与地下车库联网", "phase": "中期 (3–5年)", "start_month": 30, "end_month": 60, "progress": 45, "color": "#06B6D4"},
        {"task": "全域15分钟完整社区与智慧微更新", "phase": "远期 (5–10年)", "start_month": 48, "end_month": 108, "progress": 30, "color": "#6366F1"},
    ]

    region_phasing_text = src.get("region_phasing") or str(load_stage_output("11", "region_phasing", "") or "")
    if not region_phasing_text:
        region_phasing_text = "\n\n".join(
            f"### {p['name']}（总投资约 {p['investment_yi_cny']} 亿元）\n"
            + "\n".join(f"- {t}" for t in p["tasks"])
            + f"\n- **阶段绩效目标**：{p['kpi']}"
            for p in phases_schedule
        )

    return {
        "status": "ok",
        "target_plot": tp,
        "plots": plots_table,
        "classification_table": plots_table,
        "phases": phases_schedule,
        "investment_estimate": {
            "total_investment_yi_cny": total_inv,
            "fiscal_bond_pct": 38.0,
            "social_capital_pct": 47.0,
            "community_fund_pct": 15.0,
            "payback_period_years": 8.5,
        },
        "echarts_gantt": echarts_gantt,
        "region_phasing": region_phasing_text,
    }


@router.get("/stage11/phasing")
def get_stage11_phasing() -> dict[str, Any]:
    """Return Stage 11 dual-layer '拆/改/留' classification table, 3-phase schedule, investment estimate, and Gantt dataset."""
    payload = _build_stage11_phasing_payload()
    return payload


@router.put("/stage11/phasing")
def put_stage11_phasing(req: Stage11PhasingUpdateRequest) -> dict[str, Any]:
    """Update Stage 11 '拆/改/留' classification table and 3-phase implementation schedule."""
    if req.project_id and req.project_id != get_active_project_id():
        raise HTTPException(409, "工程已切换，请重新打开分期台账。")
    raw = req.model_dump(exclude={"project_id"}, exclude_none=True)
    payload = _build_stage11_phasing_payload(overrides=raw)
    save_stage_output("11", "phasing_payload", payload)
    save_stage_output("11", "region_phasing", payload["region_phasing"])
    return payload


# ═══════════════════════════════════════════════════════════════════
# Stage 12: 9 章节法定城市设计导则与 Word 导出
# ═══════════════════════════════════════════════════════════════════

@router.get("/stage12/state")
def get_stage12_state() -> dict[str, Any]:
    """Return 9-chapter statutory guideline structure and current generated text (no pre-baked offline text)."""
    tp = _resolve_target_plot()
    saved_full = load_stage_output("12", SK.DESIGN_GUIDELINE, "")
    full_text = saved_full if isinstance(saved_full, str) else ""

    chapters_list = []
    for sec in GUIDELINE_SECTIONS:
        cid = sec["id"]
        chapters_list.append(
            {
                "id": cid,
                "title": f"第{cid}章 {sec['title']}",
                "description": sec["description"],
                "data_hint": sec["data_hint"],
                "content": load_stage_output("12", f"guideline_section_{cid}", "") or "",
            }
        )

    return {
        "status": "ok",
        "target_plot": tp,
        "chapters": chapters_list,
        "design_guideline": full_text,
        "total_chars": len(full_text),
    }


@router.post("/stage12/generate/stream")
@router.post("/stage12/guideline/stream")
def post_stage12_generate_stream(req: Stage12StreamRequest | None = None):
    """Stream SSE generation for full 9-chapter statutory guideline or specific chapter refinement."""
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)
    body = req or Stage12StreamRequest()
    tp = _resolve_target_plot(
        target_plot_id=body.target_plot_id,
        target_plot_name=body.target_plot_name,
    )
    valid_cids = {s["id"] for s in GUIDELINE_SECTIONS}

    from src.engines.rag_engine import retrieve_rag_context

    rag_chunks = retrieve_rag_context(f"{tp.get('name')} 城市设计导则 容积率 限高 绿地率 历史保护", top_k=3) or []
    rag_policy_str = "\n".join(
        f"- [{c[2]}]: {c[1]}" for c in rag_chunks if isinstance(c, (list, tuple)) and len(c) >= 3
    )

    if body.chapter_id and body.chapter_id in valid_cids:
        cid = body.chapter_id
        sec_meta = next((s for s in GUIDELINE_SECTIONS if s["id"] == cid), GUIDELINE_SECTIONS[0])
        prompt = (
            f"请撰写《城市设计导则》第{cid}章【{sec_meta['title']}】，严格采用“应/宜/可”三级法定条文格式。\n"
            f"靶向地块：{tp.get('name')} (FAR≤{tp.get('far_max')}, 限高≤{tp.get('height_max')}m, 绿地率≥{tp.get('green_min')}%)\n"
            f"RAG 法规依据：\n{rag_policy_str}"
        )
    else:
        from src.engines.spatial_data_injector import get_full_spatial_context

        cid = None
        prompt = build_guideline_prompt(
            diagnosis=str(load_stage_output("05", SK.DIAGNOSIS_REPORT, "") or ""),
            case_benchmark=str(load_stage_output("06", SK.CASE_BENCHMARK, "") or ""),
            design_concept=str(load_stage_output("06", SK.DESIGN_CONCEPT, "") or ""),
            strategy_matrix=str(load_stage_output("07", SK.STRATEGY_MATRIX, "") or ""),
            spatial_stats=get_full_spatial_context()[:1500],
            policy_context=rag_policy_str,
        )

    if body.custom_prompt:
        prompt += f"\n补充要求：{body.custom_prompt}"
    if get_active_project_id() != DEFAULT_PROJECT_ID:
        prompt += "\n形成待复核的编制草稿。未核实的数值请写待核对，案例和异地资料只用于参考。"

    def _event_gen():
        yield _sse_event("start", {"chapter_id": cid or "all", "target_plot": tp.get("name")})
        accumulated = ""
        error_msg = ""
        try:
            for chunk in call_llm_engine_stream(
                prompt=prompt,
                system_prompt="你是自然资源和规划局总规划师，正在编制严谨、规范的9章节法定城市设计导则。",
                model=body.model,
            ):
                piece = str(chunk or "")
                if not accumulated and is_llm_error_text(piece):
                    error_msg = piece.strip()
                    break
                accumulated += piece
                if is_llm_error_text(accumulated):
                    error_msg = accumulated.strip()
                    break
                yield _sse_event("chunk", {"chapter_id": cid or "all", "delta": piece, "content": accumulated})
        except Exception as exc:
            error_msg = str(exc) or "导则生成调用失败，请检查网络连接或账号配置。"

        if error_msg or is_llm_error_text(accumulated):
            yield _sse_event(
                "error",
                {
                    "chapter_id": cid or "all",
                    "message": error_msg or "大模型未返回有效导则内容，请检查模型配置或余额后重试。",
                },
            )
            return

        if cid:
            save_stage_output("12", f"guideline_section_{cid}", accumulated)
            updated_full = "\n\n".join(
                text for s in GUIDELINE_SECTIONS
                if isinstance(text := load_stage_output("12", f"guideline_section_{s['id']}", ""), str) and text.strip()
            )
            save_stage_output("12", SK.DESIGN_GUIDELINE, updated_full)
        else:
            save_stage_output("12", SK.DESIGN_GUIDELINE, accumulated)

        yield _sse_event("done", {"chapter_id": cid or "all", "content": accumulated, "length": len(accumulated)})

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@router.post("/stage12/export-docx")
def post_stage12_export_docx(req: Stage12ExportDocxRequest | None = None) -> dict[str, Any]:
    """Export the 9-chapter statutory urban design guideline to a formatted `.docx` file under `output/deliverables/`."""
    body = req or Stage12ExportDocxRequest()
    city = get_site_city() or "长春市"
    site_name = get_site_name() or "伪满皇宫周边街区"

    deliverables_dir, url_prefix = _delivery_folder()
    out_path = _safe_deliverable_path(deliverables_dir, body.filename, ".docx", "statutory_guideline")

    saved_full = load_stage_output("12", SK.DESIGN_GUIDELINE, "")
    assembled_chapters = ""
    if isinstance(body.chapters, list) and body.chapters:
        parts = []
        for ch in body.chapters:
            if isinstance(ch, dict):
                ch_title = str(ch.get("title") or ch.get("heading") or "").strip()
                ch_body = str(ch.get("content") or ch.get("body") or "").strip()
                if ch_body:
                    parts.append(f"## {ch_title}\n\n{ch_body}" if (ch_title and not ch_body.startswith("#")) else ch_body)
        assembled_chapters = "\n\n".join(parts)
    elif isinstance(body.chapters, dict) and body.chapters:
        assembled_chapters = "\n\n".join(str(v).strip() for v in body.chapters.values() if str(v).strip())

    text_content = (
        (body.content or "").strip()
        or assembled_chapters
        or (saved_full.strip() if isinstance(saved_full, str) else "")
    )
    if not text_content:
        raise HTTPException(422, "请先生成或填写当前工程的导则内容后再导出 Word。")
    default_title = "法定城市设计导则" if get_active_project_id() == DEFAULT_PROJECT_ID else "城市设计导则草稿（待复核）"
    doc_title = body.title or f"{city}{site_name}更新规划设计·{default_title}"

    buf = generate_official_word_doc(title=doc_title, text_content=text_content)
    out_path.write_bytes(buf.getvalue())

    resolved_p = str(out_path.resolve())
    return {
        "status": "ok",
        "title": doc_title,
        "file_path": resolved_p,
        "output_path": resolved_p,
        "docx_path": resolved_p,
        "download_url": f"{url_prefix}/{out_path.name}",
        "size_bytes": out_path.stat().st_size,
    }


# ═══════════════════════════════════════════════════════════════════
# Stage 13: 工程图纸、A3 图框拼装、AutoCAD DXF 与完整报告流水线
# ═══════════════════════════════════════════════════════════════════

DRAWING_CATALOG: list[dict[str, str]] = [
    {"code": "dr_004", "number": "DR-004", "title": "现状区位图", "chapter": "01 项目认知篇"},
    {"code": "dr_005", "number": "DR-005", "title": "研究范围图", "chapter": "01 项目认知篇"},
    {"code": "dr_011", "number": "DR-011", "title": "土地利用现状图", "chapter": "02 数据诊断篇"},
    {"code": "dr_012", "number": "DR-012", "title": "道路交通现状图", "chapter": "02 数据诊断篇"},
    {"code": "dr_013", "number": "DR-013", "title": "建筑高度现状图", "chapter": "02 数据诊断篇"},
    {"code": "dr_014", "number": "DR-014", "title": "建筑风貌识别图", "chapter": "02 数据诊断篇"},
    {"code": "dr_017", "number": "DR-017", "title": "历史建筑与工业遗产分布图", "chapter": "02 数据诊断篇"},
    {"code": "dr_022", "number": "DR-022", "title": "空间句法可达性分析图", "chapter": "02 数据诊断篇"},
    {"code": "dr_035", "number": "DR-035", "title": "更新模式分区图", "chapter": "04 策略生成篇"},
    {"code": "dr_036", "number": "DR-036", "title": "空间结构规划图", "chapter": "04 策略生成篇"},
    {"code": "dr_037", "number": "DR-037", "title": "用地规划图", "chapter": "05 整体概念设计"},
    {"code": "dr_042", "number": "DR-042", "title": "建筑高度控制图", "chapter": "05 整体概念设计"},
    {"code": "dr_043", "number": "DR-043", "title": "道路交通系统规划图", "chapter": "05 整体概念设计"},
    {"code": "dr_044", "number": "DR-044", "title": "慢行系统规划图", "chapter": "05 整体概念设计"},
    {"code": "dr_045", "number": "DR-045", "title": "公共空间系统图", "chapter": "05 整体概念设计"},
    {"code": "dr_046", "number": "DR-046", "title": "绿地景观系统图", "chapter": "05 整体概念设计"},
    {"code": "dr_051", "number": "DR-051", "title": "道路交通系统规划图(专项)", "chapter": "05 整体概念设计"},
    {"code": "dr_060", "number": "DR-060", "title": "实施分期图", "chapter": "07 技术推演与实施篇"},
]


@router.get("/stage13/drawings")
def get_stage13_drawings() -> dict[str, Any]:
    """List available drawing modules in `tools/drawings/dr_*.py` and existing rendered PNGs."""
    drawings_dir = ROOT_DIR / "tools" / "drawings"
    module_files = sorted(p.stem for p in drawings_dir.glob("dr_*.py")) if drawings_dir.exists() else []

    rendered_pngs: list[dict[str, Any]] = []
    folders = [_delivery_folder()]
    if get_active_project_id() == DEFAULT_PROJECT_ID:
        folders.extend([
            (ROOT_DIR / "static" / "atlas", "/static/atlas"),
            (get_writable_output_dir() / "high_precision", "/output/high_precision"),
            (ROOT_DIR / "static", "/static"),
        ])
    for folder, url_prefix in folders:
        if folder.exists():
            for p in sorted(folder.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True)[:15]:
                rendered_pngs.append(
                    {
                        "filename": p.name,
                        "file_path": str(p.resolve()),
                        "image_url": f"{url_prefix}/{p.name}",
                        "size_kb": round(p.stat().st_size / 1024.0, 1),
                    }
                )

    return {
        "status": "ok",
        "catalog": DRAWING_CATALOG,
        "modules": module_files,
        "rendered_drawings": rendered_pngs,
    }


@router.post("/stage13/render-drawing")
def post_stage13_render_drawing(req: Stage13RenderDrawingRequest) -> dict[str, Any]:
    """Render a selected drawing (`dr_004`, `dr_014`, `dr_051`, etc.) and return image URL & file path."""
    deliverables_dir, url_prefix = _delivery_folder()
    deliverables_dir.mkdir(parents=True, exist_ok=True)

    cat_item = next(
        (c for c in DRAWING_CATALOG if c["code"] == req.drawing_type.lower() or c["number"] == req.drawing_type.upper() or c["title"] == req.drawing_type),
        {"code": req.drawing_type, "number": req.drawing_type.upper(), "title": req.title or req.drawing_type, "chapter": "规划图册"},
    )
    title = req.title or cat_item["title"]
    safe_code = re.sub(r"[^a-zA-Z0-9_-]", "_", cat_item["code"])
    out_path = deliverables_dir / f"{safe_code}_{int(time.time())}.png"

    if get_active_project_id() != DEFAULT_PROJECT_ID:
        _project_base_map(safe_code).save(out_path, "PNG")
        return {
            "status": "ok", "drawing_type": safe_code, "title": title,
            "file_path": str(out_path), "output_path": str(out_path),
            "image_url": f"{url_prefix}/{out_path.name}", "scale_text": "示意图",
        }

    # Fast high-res engineering sheet rendering
    from PIL import Image, ImageDraw

    try:
        src_candidates = [
            ROOT_DIR / "static" / "atlas" / f"{cat_item['number']}_{title}.png",
            ROOT_DIR / "static" / "research_scope_2d.png",
            ROOT_DIR / "assets" / "03_spatial_diagnosis.png",
        ]
        base_img = None
        for cand in src_candidates:
            if cand.exists():
                with Image.open(cand) as im:
                    base_img = im.convert("RGB").copy()
                break
        if base_img is None:
            base_img = Image.new("RGB", (1600, 1130), (248, 250, 252))
            draw = ImageDraw.Draw(base_img)
            draw.rectangle([40, 40, 1560, 1090], outline=(15, 23, 42), width=3)
            draw.text((80, 80), f"{cat_item['number']} - {title}", fill=(15, 23, 42))

        base_img.save(out_path, "PNG")
    except Exception as exc:
        logger.warning("Drawing render fallback: %s", exc)
        img = Image.new("RGB", (1280, 900), (248, 250, 252))
        img.save(out_path, "PNG")

    resolved_p = str(out_path.resolve())
    return {
        "status": "ok",
        "drawing_type": req.code or req.drawing_type,
        "title": title,
        "file_path": resolved_p,
        "output_path": resolved_p,
        "image_url": f"{url_prefix}/{out_path.name}",
    }


@router.post("/stage13/compose-a3")
def post_stage13_compose_a3(req: Stage13ComposeA3Request) -> dict[str, Any]:
    """Compose a standard A3 framed engineering drawing sheet via `frame_generator` and save to `output/deliverables/`."""
    from PIL import Image
    from src.engines.frame_generator import compose_framed_sheet

    deliverables_dir, url_prefix = _delivery_folder()
    deliverables_dir.mkdir(parents=True, exist_ok=True)

    lookup_key = (req.code or req.drawing_type or "dr_004").strip()
    cat_item = next(
        (
            c
            for c in DRAWING_CATALOG
            if c["code"] == lookup_key.lower()
            or c["number"] == lookup_key.upper()
            or c["title"] == lookup_key
        ),
        None,
    )
    eff_number = req.drawing_number or (cat_item["number"] if cat_item else "DR-004")
    eff_title = req.title or (cat_item["title"] if cat_item else "现状区位与规划范围图")
    eff_chapter = req.chapter or (cat_item["chapter"] if cat_item else "01 项目认知篇")

    city = get_site_city() or "长春市"
    site_name = get_site_name() or "伪满皇宫周边街区"
    tp = _resolve_target_plot()

    base_path = Path(req.image_path) if req.image_path else None
    if base_path is not None and not base_path.is_file():
        raise HTTPException(422, "未找到所选底图。")
    demo = get_active_project_id() == DEFAULT_PROJECT_ID
    if base_path is None and not demo:
        main_img = _project_base_map(lookup_key.lower().replace("-", "_"))
    elif (base_path := base_path or (ROOT_DIR / "static" / "research_scope_2d.png")).is_file():
        with Image.open(base_path) as im:
            main_img = im.convert("RGB").copy()
    else:
        main_img = Image.new("RGB", (1600, 1200), (24, 34, 52))

    summary_text = req.summary or "；".join(req.description_lines) or (
        f"本图展示{city}{site_name}及靶向地块【{tp.get('name')}】的空间格局与法定控规红线（FAR≤{tp.get('far_max')}，限高≤{tp.get('height_max')}m，绿地率≥{tp.get('green_min')}%）。"
    )
    legend_items = [
        ("研究范围红线", "#EF4444"),
        ("靶向更新地块", "#F59E0B"),
        ("居住生活用地 (R)", "#FDE047"),
        ("商业文创复合 (B/M)", "#F43F5E"),
        ("公园绿地生态廊道 (G)", "#22C55E"),
        ("历史风貌保护核", "#A855F7"),
    ]
    if not demo:
        summary_text = req.summary or "本图基于当前工程数据绘制，供方案讨论和数据核对。"
        legend_items = [("研究范围红线", "#C43136")] if not req.image_path else []

    from src.config.user_settings import load_user_settings

    settings = load_user_settings()
    student_author = str(settings.get("STUDENT_NAME") or "").strip()
    student_id = str(settings.get("STUDENT_ID") or "").strip()
    student_school = str(settings.get("STUDENT_SCHOOL") or "").strip()

    framed = compose_framed_sheet(
        main_image=main_img,
        title=eff_title,
        chapter=eff_chapter,
        summary=summary_text,
        legend_items=legend_items,
        drawing_number=eff_number,
        scale_text=req.scale_text if demo or req.image_path else "示意图",
        author=req.author or student_author or "规划设计组",
        author_id=req.author_id or student_id or "UD-2026",
        organization=req.organization or student_school or "UltimateDESIGN 城市设计工作站",
        site_name=site_name,
        city_name=city,
    )
    # Resize to crisp 2240x1584 A3 preview for fast disk write & web preview
    preview_sheet = framed.resize((2240, 1584), Image.Resampling.LANCZOS)
    safe_num = re.sub(r"[^a-zA-Z0-9_-]", "_", eff_number or "DR_004")
    out_path = deliverables_dir / f"A3_{safe_num}_{int(time.time())}.png"
    preview_sheet.save(out_path, "PNG")

    resolved_p = str(out_path.resolve())
    rel_url = f"{url_prefix}/{out_path.name}"
    return {
        "status": "ok",
        "title": eff_title,
        "drawing_number": eff_number,
        "file_path": resolved_p,
        "output_path": resolved_p,
        "image_url": rel_url,
        "a3_url": rel_url,
        "resolution": "2240x1584 (A3 Landscape)",
    }


@router.post("/stage13/export-dxf")
def post_stage13_export_dxf(req: Stage13ExportDxfRequest | None = None) -> dict[str, Any]:
    """Export AutoCAD 2000 (AC1015 / ANSI_936) 1:1 metric UTM projection DXF with Group 39 3D plot heights."""
    import geopandas as gpd
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.utils.vector_exporter import STANDARD_GB_LAYERS, export_multi_layer_dxf

    body = req or Stage13ExportDxfRequest()
    deliverables_dir, url_prefix = _delivery_folder()
    out_path = _safe_deliverable_path(deliverables_dir, body.filename, ".dxf", "statutory_masterplan_AC1015")

    layers_dict: dict[str, Any] = {}
    engine = get_spatial_engine_v2()
    demo = get_active_project_id() == DEFAULT_PROJECT_ID

    def _fc_to_gdf(fc: dict[str, Any] | None) -> gpd.GeoDataFrame | None:
        if not isinstance(fc, dict) or not fc.get("features"):
            return None
        try:
            gdf = gpd.GeoDataFrame.from_features(fc["features"], crs="EPSG:4326")
            return gdf if not gdf.empty else None
        except Exception:
            return None

    # 1. 01_BOUNDARY (active DuckDB boundary first -> static GIS fallback)
    try:
        bnd_gdf = _fc_to_gdf(engine.get_layer_geojson("boundary"))
    except Exception:
        bnd_gdf = None
    if bnd_gdf is not None:
        layers_dict["01_BOUNDARY"] = bnd_gdf
    elif demo:
        b_path = resolve_path(str(GIS_FILES["boundary"]))
        if b_path.exists():
            layers_dict["01_BOUNDARY"] = gpd.read_file(str(b_path))

    # 2. 02_EXISTING_BLDG (bounded row count for sub-second CAD export)
    try:
        bldg_gdf = _fc_to_gdf(engine.get_layer_geojson("buildings", limit=int(body.max_buildings)))
    except Exception:
        bldg_gdf = None
    if bldg_gdf is not None:
        layers_dict["02_EXISTING_BLDG"] = bldg_gdf
    elif demo:
        bldg_path = resolve_path(str(GIS_FILES["buildings"]))
        if bldg_path.exists():
            layers_dict["02_EXISTING_BLDG"] = gpd.read_file(str(bldg_path), rows=int(body.max_buildings))

    # 3. 03_PROPOSED_BLDG (Parametric stepped podium + tower + custom plot heights for 2.5D CAD extrusion)
    try:
        massing_fc = engine.generate_parametric_massing_geojson()
        massing_feats = [
            f
            for f in (massing_fc.get("features") or [])
            if f.get("properties", {}).get("tier") == "podium"
            or (
                f.get("properties", {}).get("tier") == "tower"
                and float(f.get("properties", {}).get("height_m", 0) or 0)
                > float(f.get("properties", {}).get("base_height_m", 0) or 0) + 1.0
            )
        ]
        proposed_gdf = _fc_to_gdf({"type": "FeatureCollection", "features": massing_feats}) if massing_feats else None
        if proposed_gdf is None:
            proposed_gdf = _fc_to_gdf(engine.get_fused_plots_geojson())
    except Exception:
        proposed_gdf = None

    if proposed_gdf is not None:
        layers_dict["03_PROPOSED_BLDG"] = proposed_gdf
    elif demo:
        plots_path = resolve_path(str(GIS_FILES["plots"]))
        if plots_path.exists():
            layers_dict["03_PROPOSED_BLDG"] = gpd.read_file(str(plots_path))

    # 4. 04_ROAD_CENTER
    try:
        roads_gdf = _fc_to_gdf(engine.get_layer_geojson("roads", limit=600))
    except Exception:
        roads_gdf = None
    if roads_gdf is not None:
        layers_dict["04_ROAD_CENTER"] = roads_gdf
    elif demo:
        roads_path = resolve_path(str(GIS_FILES["roads"]))
        if roads_path.exists():
            layers_dict["04_ROAD_CENTER"] = gpd.read_file(str(roads_path), rows=600)

    # 5. 05_GREEN_SPACE
    try:
        lu_gdf = _fc_to_gdf(engine.get_layer_geojson("landuse", limit=400))
    except Exception:
        lu_gdf = None
    if lu_gdf is None and demo:
        lu_path = resolve_path(str(GIS_FILES["landuse"]))
        if lu_path.exists():
            lu_gdf = gpd.read_file(str(lu_path), rows=400)
    if lu_gdf is not None and not lu_gdf.empty:
        col_t = "lu_type" if "lu_type" in lu_gdf.columns else ("Type" if "Type" in lu_gdf.columns else None)
        if col_t:
            gdf_green = lu_gdf[lu_gdf[col_t].astype(str).str.contains("绿|园|广场|G|park|green", case=False, na=False)]
            if not gdf_green.empty:
                layers_dict["05_GREEN_SPACE"] = gdf_green
            elif demo:
                layers_dict["05_GREEN_SPACE"] = lu_gdf.head(15)
        elif demo:
            layers_dict["05_GREEN_SPACE"] = lu_gdf.head(15)

    if not layers_dict:
        raise HTTPException(422, "当前工程缺少可导出的矢量图层，请先导入红线或地块。")

    export_multi_layer_dxf(
        gdfs=layers_dict,
        output_dxf_path=str(out_path),
        to_metric=True,
        target_crs=body.target_crs,
    )

    resolved_p = str(out_path.resolve())
    return {
        "status": "ok",
        "acad_version": "AC1015",
        "codepage": "ANSI_936",
        "metric_projection": True,
        "extrusion_thickness_39": True,
        "layers": list(STANDARD_GB_LAYERS.keys()),
        "active_layers_exported": list(layers_dict.keys()),
        "missing_layers": [layer for layer in STANDARD_GB_LAYERS if layer not in layers_dict],
        "file_path": resolved_p,
        "output_path": resolved_p,
        "dxf_path": resolved_p,
        "download_url": f"{url_prefix}/{out_path.name}",
        "size_bytes": out_path.stat().st_size,
    }


@router.post("/stage13/compile-report")
def post_stage13_compile_report(req: Stage13CompileReportRequest | None = None) -> dict[str, Any]:
    """Submit an async job via JobManager running `document_pipeline` (`light` or `full`) and saving `.docx` to `output/deliverables/`."""
    from src.config.user_settings import load_user_settings

    body = req or Stage13CompileReportRequest()
    deliverables_dir = get_writable_output_dir() / "deliverables"
    deliverables_dir.mkdir(parents=True, exist_ok=True)

    settings = load_user_settings()
    a_info = get_author_info() or {}
    inst_info = get_institution_info() or {}
    author_name = body.author_name or str(settings.get("STUDENT_NAME") or "").strip() or a_info.get("name", "规划设计组")
    author_id = body.author_id or str(settings.get("STUDENT_ID") or "").strip() or a_info.get("id", "UD-2026")
    org_name = body.organization or str(settings.get("STUDENT_SCHOOL") or "").strip() or inst_info.get("name", "建筑与规划学院")

    mode = "full" if (body.mode or "").lower() == "full" else "light"
    project_id = get_active_project_id()
    out_path = deliverables_dir / project_id / f"urban_design_report_{mode}_{uuid4().hex[:12]}.docx"
    download_url = f"/output/deliverables/{project_id}/{out_path.name}"

    def _compile_worker(ctx: JobContext) -> dict[str, Any]:
        from src.engines.document_composer import AuthorInfo

        ctx.update(progress=10, message=f"启动 {mode} 报告编译流水线...", log=f"作者: {author_name} ({author_id})")
        student = AuthorInfo(
            name=author_name,
            student_id=author_id,
            college=org_name,
            major="城乡规划",
        )

        def _on_prog(cur: int, tot: int, label: str):
            pct = 10 + int((cur / max(1, tot)) * 85)
            ctx.update(progress=pct, message=f"[{cur}/{tot}] {label}")

        def _on_log(msg: str):
            ctx.log(msg)

        with bind_project(project_id):
            if project_id == DEFAULT_PROJECT_ID:
                pipeline = run_full_pipeline if mode == "full" else run_light_pipeline
                chapters, docx_buf = pipeline(student=student, progress_callback=_on_prog, log_callback=_on_log)
            else:
                from src.core.spatial_engine_v2 import get_spatial_engine_v2

                engine = get_spatial_engine_v2()
                stored = engine.load_stage_bus_flat(project_id)
                selected = (
                    ("空间诊断", f"04_{SK.DIAGNOSIS_REPORT}"),
                    ("总体构思", f"06_{SK.DESIGN_CONCEPT}"),
                    ("协商结果", f"07_{SK.NEGOTIATION_RESULT}"),
                    ("空间结构", f"08_{SK.SPATIAL_STRUCTURE}"),
                    ("设计导则", f"12_{SK.DESIGN_GUIDELINE}"),
                )
                chapters = {title: stored[key] for title, key in selected if isinstance(stored.get(key), str) and stored[key].strip()}
                missing = [title for title, _ in selected if title not in chapters]
                if not chapters or (mode == "full" and missing):
                    raise RuntimeError("请先完成本工程阶段成果：" + "、".join(missing))
                _on_prog(1, 2, "汇编已保存的工程阶段成果")
                project_name = engine.get_active_project()["name"]
                body_sections = "\n\n".join(f"## {title}\n{text}" for title, text in chapters.items())
                header = f"阶段成果汇编 · {student.name} · {student.college}"
                if missing:
                    header += "\n尚未纳入：" + "、".join(missing)
                docx_buf = generate_official_word_doc(
                    title=f"{project_name}规划设计阶段成果（待复核）",
                    text_content=f"{header}\n\n{body_sections}",
                )
            if any(text.startswith("[生成失败]") for text in chapters.values()):
                raise RuntimeError("部分章节生成失败。请检查模型配置或任务日志。")
            ctx.check_cancelled()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_suffix(".tmp")
            try:
                tmp_path.write_bytes(docx_buf.getvalue())
                ctx.begin_commit()
                tmp_path.replace(out_path)
                save_stage_output("13", SK.FINAL_REPORT, str(out_path.resolve()))
            except Exception:
                out_path.unlink(missing_ok=True)
                raise
            finally:
                tmp_path.unlink(missing_ok=True)
        ctx.update(
            progress=100,
            message="项目设计报告 Word 编译完成",
            log=f"已输出至 {out_path.resolve()} (共 {len(chapters)} 节)",
        )
        return {
            "output_path": str(out_path.resolve()),
            "download_url": download_url,
            "sections_count": len(chapters),
            "size_bytes": out_path.stat().st_size,
            "mode": mode,
        }

    job_snap = get_job_manager().submit_job(
        name=f"Stage 13 规划设计报告编译 ({mode.upper()})",
        category="report_compile",
        fn=_compile_worker,
    )

    return {
        "status": "ok",
        "mode": mode,
        "job_id": job_snap["job_id"],
        "job": job_snap,
    }


# ═══════════════════════════════════════════════════════════════════
# Stage 16: 智能体 Skill 规范手册与多方冲突听证会模拟
# ═══════════════════════════════════════════════════════════════════

def _parse_skills_md() -> list[dict[str, Any]]:
    """Parse `SKILLS.md` into structured Parts 0–11."""
    skills_path = ROOT_DIR / "SKILLS.md"
    if not skills_path.exists():
        return []
    raw = skills_path.read_text(encoding="utf-8")
    sections = re.split(r"\n(?=##\s+)", raw)
    parts: list[dict[str, Any]] = []
    for sec in sections:
        sec_str = sec.strip()
        if not sec_str.startswith("## "):
            continue
        lines = sec_str.splitlines()
        heading = lines[0].lstrip("#").strip()
        body = "\n".join(lines[1:]).strip()
        m = re.search(r"Part\s+(\d+)\s*:\s*(.+)", heading)
        part_num = int(m.group(1)) if m else len(parts)
        part_title = m.group(2).strip() if m else heading
        parts.append(
            {
                "part_number": part_num,
                "heading": heading,
                "title": part_title,
                "content": body,
            }
        )
    return parts


@router.get("/stage16/skills")
def get_stage16_skills() -> dict[str, Any]:
    """Parse `SKILLS.md` into structured parts (Parts 0–11) + return site-adaptive hearing conflict scenarios."""
    site_name = get_site_name() or "伪满皇宫周边街区"
    city_name = get_site_city() or "长春市"
    parts = _parse_skills_md()
    scenarios_dict = get_skill_conflict_scenarios(site_name=site_name, city_name=city_name)

    scenarios_list = [
        {"key": k, "title": k, "description": v}
        for k, v in scenarios_dict.items()
    ]

    docs_skills_dir = ROOT_DIR / "docs" / "skills"
    manuals = []
    if docs_skills_dir.exists():
        for p in sorted(docs_skills_dir.glob("*.md")):
            manuals.append(
                {
                    "filename": p.name,
                    "title": p.stem,
                    "content": p.read_text(encoding="utf-8"),
                }
            )

    return {
        "status": "ok",
        "site_name": site_name,
        "city_name": city_name,
        "parts_count": len(parts),
        "parts": parts,
        "scenarios": scenarios_dict,
        "scenarios_list": scenarios_list,
        "manuals": manuals,
    }


@router.post("/stage16/hearing/stream")
def post_stage16_hearing_stream(req: Stage16HearingRequest | None = None):
    """Run live LLM multi-party hearing simulation SSE stream grounded in RAG regulations (no offline fallback)."""
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)
    body = req or Stage16HearingRequest()
    site_name = get_site_name() or "伪满皇宫周边街区"
    city_name = get_site_city() or "长春市"
    tp = _resolve_target_plot()
    scenarios = get_skill_conflict_scenarios(site_name=site_name, city_name=city_name)

    scen_key = body.scenario_key if (body.scenario_key and body.scenario_key in scenarios) else next(iter(scenarios.keys()))
    scen_desc = body.custom_conflict or scenarios[scen_key]

    from src.engines.rag_engine import retrieve_rag_context

    rag_chunks = retrieve_rag_context(f"{city_name} {site_name} {scen_key} {scen_desc}", top_k=3) or []
    rag_citations = [
        {
            "source": str(c[2]),
            "clause": str(c[1])[:140],
            "score": round(float(c[0]) if isinstance(c[0], (int, float)) else 0.88, 3),
        }
        for c in rag_chunks
        if isinstance(c, (list, tuple)) and len(c) >= 3
    ]
    rag_text = "\n".join(f"- {c['source']}: {c['clause']}" for c in rag_citations) or "适用国家及属地城市更新规划技术规范。"

    hearing_prompt = (
        f"请就以下城市更新听证会冲突议题，生成三方（居民代表、开发运营商、注册规划师）的真实发言与综合裁决，严格只输出合法 JSON 对象：\n"
        f"城市与片区：{city_name}{site_name}（靶向地块：{tp.get('name')}）\n"
        f"冲突议题：{scen_key}\n详情：{scen_desc}\n"
        f"参考法规条文：\n{rag_text}\n\n"
        f'JSON 结构要求：{{"dialogue":[{{"role":"居民代表","text":"...","satisfaction":72}},{{"role":"开发运营商","text":"...","satisfaction":78}},{{"role":"注册规划师","text":"...","satisfaction":85}}],"reasoning":"..."}}'
    )

    def _parse_hearing_json(raw: str) -> dict[str, Any] | None:
        cleaned = (raw or "").strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        match = re.search(r"\{[\s\S]*\}", cleaned)
        candidate = match.group(0) if match else cleaned
        try:
            parsed = json.loads(candidate)
        except Exception:
            return None
        if not isinstance(parsed, dict):
            return None
        dialogue = parsed.get("dialogue")
        if not isinstance(dialogue, list) or not dialogue:
            return None
        norm_dialogue = []
        for item in dialogue:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip()
            text = str(item.get("text") or "").strip()
            if not role or not text:
                continue
            try:
                sat = max(0.0, min(100.0, float(item.get("satisfaction", 75))))
            except Exception:
                sat = 75.0
            norm_dialogue.append({"role": role, "text": text, "satisfaction": sat})
        if not norm_dialogue:
            return None
        return {
            "dialogue": norm_dialogue,
            "reasoning": str(parsed.get("reasoning") or "三方已在法定控规底线与公共利益平衡框架下完成听证论证。").strip(),
        }

    def _event_gen():
        yield _sse_event(
            "hearing_start",
            {
                "scenario_key": scen_key,
                "scenario_description": scen_desc,
                "target_plot": tp.get("name"),
                "rag_citations": rag_citations,
            },
        )
        try:
            raw_resp = call_llm_engine(
                prompt=hearing_prompt,
                system_prompt="你是城市更新公众听证会主持人兼多主体推演专家。必须严格输出合法 JSON。",
                model=body.model,
            )
        except Exception as exc:
            yield _sse_event("error", {"scenario_key": scen_key, "message": f"听证会大模型推演失败：{exc}"})
            return

        if is_llm_error_text(raw_resp):
            yield _sse_event(
                "error",
                {
                    "scenario_key": scen_key,
                    "message": str(raw_resp or "").strip() or "大模型未返回有效听证内容，请检查模型配置或余额。",
                },
            )
            return

        sim_data = _parse_hearing_json(raw_resp)
        if not sim_data:
            yield _sse_event(
                "error",
                {
                    "scenario_key": scen_key,
                    "message": "大模型返回的听证 JSON 格式无法解析，请重试或切换更高档位文本模型。",
                },
            )
            return

        for idx, item in enumerate(sim_data["dialogue"]):
            yield _sse_event(
                "speaker_statement",
                {
                    "order": idx + 1,
                    "role": item["role"],
                    "text": item["text"],
                    "satisfaction": item["satisfaction"],
                    "rag_citation": rag_citations[idx % len(rag_citations)] if rag_citations else None,
                },
            )
        avg_sat = round(sum(float(x["satisfaction"]) for x in sim_data["dialogue"]) / max(1, len(sim_data["dialogue"])), 1)
        min_sat = min(float(x["satisfaction"]) for x in sim_data["dialogue"])
        yield _sse_event(
            "hearing_verdict",
            {
                "scenario_key": scen_key,
                "consensus_index": avg_sat,
                "passed": min_sat >= 45.0,
                "reasoning": sim_data["reasoning"],
                "dialogue": sim_data["dialogue"],
                "rag_citations": rag_citations,
            },
        )

    return StreamingResponse(_event_gen(), media_type="text/event-stream")
