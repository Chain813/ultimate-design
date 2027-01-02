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

from desktop.backend.delivery_artifacts import DeliveryScope
from desktop.backend.job_manager import JobContext, get_job_manager
from src.config import GIS_FILES, ROOT_DIR, resolve_path
from src.config.paths import get_writable_output_dir
from src.core.runtime_adapter import bind_project, get_active_project_id
from src.config.site import (
    get_default_plot_name,
    get_author_info,
    get_institution_info,
    get_landmarks,
    get_site_city,
    uses_demo_site,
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

    from desktop.backend.boundary_export import _decode, _snapshot
    from desktop.backend.project_layer_settings import LayerConflict

    engine = get_spatial_engine_v2()
    pid = get_active_project_id()
    if code not in {"dr_004", "dr_005"}:
        raise HTTPException(422, "该专题图需要提供本工程的成图。")
    source = engine.load_stage_bus_flat(pid).get("00_layer_source_boundary")
    if not source:
        raise HTTPException(422, "请先手绘或导入本工程红线，再生成区位或范围示意图。")
    if isinstance(source, dict) and source.get("origin") == "preset_seed":
        raise HTTPException(422, "当前为教学预设范围。请先手绘、导入红线，或在 AI 助手中确认预设红线。")
    if not isinstance(source, dict) or source.get("origin") != "explicit_import" or not source.get("revision"):
        raise HTTPException(409, "无法核实红线来源，请重新导入或确认当前范围。")
    try:
        rows = _snapshot(engine, pid, source["revision"])
    except LayerConflict as exc:
        raise HTTPException(409, "工程已切换，请刷新后重试。") from exc
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        raise HTTPException(422, "当前工程缺少可用的红线。") from exc
    if len(rows) != source.get("count"):
        raise HTTPException(409, "红线数量发生变化，请重新核实当前范围。")
    frame = gpd.GeoDataFrame(geometry=_decode(rows), crs="EPSG:4326")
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
        fname = f"{default_stem}_{int(time.time())}_{uuid4().hex[:10]}{required_ext}"

    if not fname.lower().endswith(required_ext.lower()):
        fname += required_ext
    out_path = base_dir / fname
    if not out_path.is_relative_to(base_dir):
        raise HTTPException(status_code=400, detail="导出目标路径越界：文件必须位于成果目录内。")
    return out_path


def _resolve_target_plot(
    target_plot_id: str | None = None,
    target_plot_name: str | None = None,
) -> dict[str, Any]:
    from src.engines.site_diagnostic_engine import resolve_project_plot

    return resolve_project_plot(target_plot_name, target_plot_id or None)[0]


# ═══════════════════════════════════════════════════════════════════
# Request Models
# ═══════════════════════════════════════════════════════════════════

class Stage09StreamRequest(BaseModel, strict=True):
    project_id: str | None = None
    target_plot_id: str | int | None = None
    target_plot_name: str | None = None
    section: str = Field(description="traffic_system | public_space | building_form | landscape_style | industry_planning")
    custom_prompt: str | None = None
    model: str = "deepseek-v4-pro"


class Stage09Receipt(BaseModel, strict=True):
    project_id: str
    target_plot_id: str
    target_plot_name: str
    section: str
    content: str
    length: int


class Stage11PlotEdit(BaseModel, strict=True, extra="forbid"):
    """Sparse edits only: an omitted measurement is distinct from explicitly clearing it."""
    plot_id: str | int
    name: str
    renewal_mode: str = ""
    phase: str = ""
    start_year: int | None = Field(default=None, ge=1000, le=9999)
    duration_years: int | None = Field(default=None, ge=1, le=9000)
    investment_wan: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    funding_source: str = ""
    macro_role: str = ""


class Stage11PhasingUpdateRequest(BaseModel, strict=True, extra="forbid"):
    project_id: str = Field(min_length=1)
    target_plot_id: str | int | None  # An explicit null is the project-wide scope.
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    plots: list[Stage11PlotEdit] = Field(min_length=1)


class DeliveryRequest(BaseModel):
    # Older desktop clients omit project_id: pin those calls to the middleware's request context.
    project_id: str | None = None
    target_plot_id: str | int | None = None

    def scope(self) -> DeliveryScope:
        return DeliveryScope(get_writable_output_dir(), self.project_id, self.target_plot_id)


class Stage12StreamRequest(BaseModel):
    project_id: str | None = None
    chapter_id: str | None = Field(default=None, description="1..9 for single chapter, or None/all for full 9-chapter guideline")
    target_plot_id: str | None = None
    target_plot_name: str | None = None
    custom_prompt: str | None = None
    model: str = "deepseek-v4-pro"


class Stage12ExportDocxRequest(DeliveryRequest):
    title: str | None = None
    content: str | None = None
    chapters: list[dict[str, Any]] | dict[str, Any] | None = None
    filename: str | None = None


class Stage13RenderDrawingRequest(DeliveryRequest):
    drawing_type: str = Field(default="dr_004", description="e.g. dr_004, dr_014, dr_051 or Chinese title like 现状区位图")
    code: str | None = None
    title: str | None = None


class Stage13ComposeA3Request(DeliveryRequest):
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


class Stage13ExportDxfRequest(DeliveryRequest):
    filename: str | None = None
    target_crs: str | None = None
    dxf_version: str = Field(default="AC1021", pattern=r"^(AC1021|AC1015)$")
    max_buildings: int | None = Field(default=None, ge=1, le=1_000_000)
    max_roads: int | None = Field(default=None, ge=1, le=1_000_000)
    max_landuse: int | None = Field(default=None, ge=1, le=1_000_000)
    layers: list[str] | None = None


class Stage13CompileReportRequest(DeliveryRequest):
    guideline_draft: str | None = None
    mode: str = Field(default="light", description="light | full")
    author_name: str = ""
    author_id: str = ""
    organization: str = ""


class Stage16HearingRequest(BaseModel):
    project_id: str | None = None
    target_plot_id: str | int | None = None
    target_plot_name: str | None = None
    scenario_key: str | None = None
    custom_conflict: str | None = None
    model: str = "deepseek-v4-flash"


# ═══════════════════════════════════════════════════════════════════
# Stage 09: 专项系统设计
# ═══════════════════════════════════════════════════════════════════

_STAGE09_KEYS = {
    "traffic_system": SK.TRAFFIC_SYSTEM,
    "public_space": SK.PUBLIC_SPACE,
    "building_form": SK.BUILDING_FORM,
    "landscape_style": SK.LANDSCAPE_STYLE,
    "industry_planning": SK.INDUSTRY_PLANNING,
}
_STAGE09_STALE = "工程或锁定地块已变化，请重新核对专项生成目标。"


def _stage09_active(pid: str) -> bool:
    from contextvars import Context

    # Compare both the request's pinned workspace and the current foreground selection.
    return pid == get_active_project_id() == Context().run(get_active_project_id)


def _stage09_target(pid: str, expected: tuple[str, str] | None = None, *, commit: tuple[str, str] | None = None):
    """Only an explicit 04 lock on a unique live parcel is a generation target. Never infer by ranking."""
    import duckdb
    from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.workflow.stage_data_bus import get_stage_bus

    if not _stage09_active(pid):
        raise HTTPException(409, _STAGE09_STALE)
    engine = get_spatial_engine_v2()
    try:
        with engine._get_project_lock(pid), engine._lock:
            folder = _active_dir(engine, pid)
            path = _checked_file(folder / "workspace.duckdb")
            _checked_file(folder / "workspace.duckdb.wal")
            if not path.is_file():
                if expected is None:
                    return None
                raise HTTPException(409, _STAGE09_STALE)
            db = engine._get_connection(pid)
            backing = db.execute("SELECT path FROM duckdb_databases() WHERE database_name=current_database()").fetchone()
            if not backing or not backing[0] or Path(backing[0]).resolve() != path:
                raise HTTPException(409, "无法确认专项所属工程的持久存储。")

            def read(stage, key):
                if pid == DEFAULT_PROJECT_ID:
                    return get_stage_bus().get(f"{stage}_{key}")
                row = db.execute(
                    "SELECT payload_json FROM stage_bus WHERE stage_code=? AND key=?", [stage, key]
                ).fetchone()
                return json.loads(row[0]) if row else None

            lock = read("04", "target_plot")
            if not isinstance(lock, dict) or lock.get("plot_id") is None or not lock.get("name"):
                if expected is None:
                    return None
                raise HTTPException(409, _STAGE09_STALE)
            parcel = str(lock["plot_id"]).strip(), str(lock["name"]).strip()
            names = db.execute(
                "SELECT name FROM plots WHERE CAST(plot_id AS VARCHAR)=? LIMIT 2", [parcel[0]]
            ).fetchall()
            if not all(parcel) or len(names) != 1 or str(names[0][0] or "").strip() != parcel[1]:
                if expected is None:
                    return None
                raise HTTPException(409, _STAGE09_STALE)
            if (expected is not None and expected != parcel) or not _stage09_active(pid):
                raise HTTPException(409, _STAGE09_STALE)
            if commit is not None:
                key, text = commit
                save_stage_output("09", key, text)
                if read("09", key) != text:
                    raise HTTPException(503, "未能确认专项正文已写入当前工程。")
            return lock
    except LayerConflict as exc:
        raise HTTPException(409, _STAGE09_STALE) from exc
    except (OSError, ValueError, TypeError, KeyError, duckdb.Error) as exc:
        raise HTTPException(503, "当前工程专项数据不可用，请重新读取。") from exc


@router.get("/stage09/state")
def get_stage09_state(project_id: str | None = None) -> dict[str, Any]:
    """Existing text belongs to the project; the current lock is not its historical provenance."""
    pid = get_active_project_id() if project_id is None else project_id
    return {
        "status": "ok",
        "project_id": pid,
        "target_plot": _stage09_target(pid),
        **{section: load_stage_output("09", key, "") or "" for section, key in _STAGE09_KEYS.items()},
    }


@router.post("/stage09/generate/stream")
@router.post("/stage09/systems/stream")
def post_stage09_generate_stream(req: Stage09StreamRequest):
    """Generate only for the confirmed workspace/parcel; edits in the panel are never sent."""
    if req.project_id is not None and not _stage09_active(req.project_id):
        raise HTTPException(409, _STAGE09_STALE)
    pid = req.project_id
    parcel = str(req.target_plot_id).strip() if req.target_plot_id is not None else ""
    name = (req.target_plot_name or "").strip()
    section = req.section.strip().lower()
    if not pid or not parcel or not name:
        if pid is None and not parcel and not name and not is_llm_configured():
            raise HTTPException(400, LLM_UNCONFIGURED_MESSAGE)
        raise HTTPException(409, _STAGE09_STALE)
    if section not in _STAGE09_KEYS:
        raise HTTPException(422, "请选择有效专项。")
    expected = parcel, name
    _stage09_target(pid, expected)
    if not is_llm_configured():
        raise HTTPException(400, LLM_UNCONFIGURED_MESSAGE)
    tp = _resolve_target_plot(parcel, name)
    if str(tp.get("plot_id")) != parcel or tp.get("name") != name:
        raise HTTPException(409, _STAGE09_STALE)
    scope = {"project_id": pid, "target_plot_id": parcel, "target_plot_name": name, "section": section}
    prompt = (
        f"请为靶向地块【{name}】及所在规划研究范围生成 Stage 09 专项系统【{section}】详细方案，"
        f"严格遵守 FAR≤{tp.get('far_max')}、限高≤{tp.get('height_max')}m、绿地率≥{tp.get('green_min')}%。"
    )
    if req.custom_prompt:
        prompt += f"\n补充要求：{req.custom_prompt}"

    def _event_gen():
        accumulated = ""
        try:
            yield _sse_event("start", scope)
            # The consumer can change projects while any yielded frame is in flight.
            _stage09_target(pid, expected)
            for chunk in call_llm_engine_stream(
                prompt=prompt,
                system_prompt="你是资深城乡规划专项系统总师，所有建议须落到具体空间节点与量化指标。",
                model=req.model,
            ):
                if not _stage09_active(pid):
                    raise HTTPException(409, _STAGE09_STALE)
                piece = str(chunk or "")
                if not piece:
                    continue
                accumulated += piece
                if is_llm_error_text(accumulated):
                    raise HTTPException(502, "生成失败，请检查模型配置或余额。")
                yield _sse_event("chunk", {**scope, "delta": piece, "content": accumulated})
            if not accumulated.strip() or is_llm_error_text(accumulated):
                raise HTTPException(502, "大模型未返回有效专项规划内容。")
            _stage09_target(pid, expected, commit=(_STAGE09_KEYS[section], accumulated))
        except HTTPException as exc:
            yield _sse_event("error", {**scope, "message": exc.detail})
            return
        except Exception:
            yield _sse_event("error", {**scope, "message": "专项生成或保存未完成，请重新读取后核对。"})
            return
        receipt = Stage09Receipt(**scope, content=accumulated, length=len(accumulated))
        yield _sse_event("done", receipt.model_dump())

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


# ═══════════════════════════════════════════════════════════════════
# Stage 11: 实施路径与分期甘特图
# ═══════════════════════════════════════════════════════════════════

def _stage11_example() -> dict[str, Any]:
    """Legacy teaching worksheet only. Never use it as an editable live ledger."""
    tp = {}
    saved = load_stage_output("11", "phasing_payload", {})
    src = saved if isinstance(saved, dict) else {}

    from src.engines.site_diagnostic_engine import get_plot_diagnostics

    diags = get_plot_diagnostics() or []
    default_plots = []
    if diags:
        modes = ["改 (存量桁架活化+局部拆违)", "留 (工业遗产保护修缮)", "改 (街巷风貌微更新)", "留/改 (社区公服织补)", "拆/改 (TOD门户复合改造)"]
        phases_map = ["近期 (1–2年)", "中期 (3–5年)", "近期 (1–2年)", "中期 (3–5年)", "远期 (5–10年)"]
        for idx, d in enumerate(sorted(diags, key=lambda x: x.get("mpi_score") or 0, reverse=True)):
            area_ha = d["area_ha"]
            inv_yi = round(area_ha * 0.72, 2)
            default_plots.append(
                {
                    "plot_id": f"plot_{idx + 1:02d}",
                    "name": d.get("name", f"重点地块-{idx + 1}"),
                    "mpi_score": d["mpi_score"],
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

    plots_table = src.get("plots") if isinstance(src.get("plots"), list) and src.get("plots") else default_plots
    tp_name = plots_table[0]["name"] if plots_table else tp.get("name", get_default_plot_name())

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
        "status": "ok", "project_id": DEFAULT_PROJECT_ID, "target_plot_id": None,
        "target_plot": None, "read_only": True, "example": True,
        "plots": plots_table,
        "classification_table": plots_table,
        "phases": phases_schedule,
        "investment_estimate": {"total_investment_yi_cny": total_inv},
        "echarts_gantt": echarts_gantt,
        "region_phasing": region_phasing_text,
    }


_PHASING_STALE = "工程、设计地块或分期台账已变更，请重新读取。"
_PHASING_ALIASES = {
    "start_year": "startYear", "duration_years": "durationYears", "investment_wan": "investmentWan",
    "renewal_mode": "category", "funding_source": "fundingSource", "macro_role": "keyAction",
}


def _phasing_row(pid: str, name: str, raw: dict[str, Any]) -> dict[str, Any]:
    from decimal import Decimal

    fields = {k: raw.get(k, raw.get(alias)) for k, alias in _PHASING_ALIASES.items()}
    if "investment_wan" not in raw and "investmentWan" not in raw and raw.get("investment_yi_cny") is not None:
        fields["investment_wan"] = float(Decimal(str(raw["investment_yi_cny"])) * 10000)
    for key in ("renewal_mode", "funding_source", "macro_role"):
        if fields[key] is None:
            fields[key] = ""
    row = Stage11PlotEdit(plot_id=pid, name=name, phase=raw.get("phase") or "", **fields)
    if row.start_year and row.duration_years and row.start_year + row.duration_years > 10000:
        raise HTTPException(422, "建设工期超出年份范围。")
    return row.model_dump()


def _phasing_total(rows):
    from decimal import Decimal

    known = [Decimal(str(row["investment_wan"])) for row in rows if row["investment_wan"] is not None]
    total = sum(known) if rows and len(rows) == len(known) else None
    return {"total_investment_yi_cny": float(total / 10000) if total is not None else None,
            "total_investment_wan": float(total) if total is not None else None, "reported": len(known)}


def _stage11_ledger(pid: str, update: Stage11PhasingUpdateRequest | None = None) -> dict[str, Any]:
    """Read the source rows, not demo diagnostics; keep independent authored prose untouched."""
    import hashlib
    from decimal import InvalidOperation

    import duckdb
    from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.workflow.stage_data_bus import get_stage_bus

    if not pid.strip() or pid != get_active_project_id():
        raise HTTPException(409, _PHASING_STALE)
    if pid == DEFAULT_PROJECT_ID:
        if update:
            raise HTTPException(403, "示范工程的分期示例仅供查看。")
        if not uses_demo_site():
            raise HTTPException(409, "当前工程不使用示例分期，请核对工程来源。")
        return _stage11_example()
    engine = get_spatial_engine_v2()
    try:
        with engine._get_project_lock(pid), engine._lock:
            folder = _active_dir(engine, pid)
            path = _checked_file(folder / "workspace.duckdb")
            _checked_file(folder / "workspace.duckdb.wal")
            if not path.is_file():
                raise HTTPException(409, "分期数据未就绪，请先导入地块。")
            db = engine._get_connection(pid)
            backing = db.execute("SELECT path FROM duckdb_databases() WHERE database_name=current_database()").fetchone()
            if not backing or not backing[0] or Path(backing[0]).resolve() != path:
                raise HTTPException(409, _PHASING_STALE)

            def read(stage, key):
                pair = db.execute(
                    "SELECT payload_json,updated_at FROM stage_bus WHERE stage_code=? AND key=?", [stage, key]
                ).fetchone()
                return (json.loads(pair[0]), pair[1]) if pair else (None, None)

            def stamp():
                if _active_dir(engine, pid) != folder:
                    raise HTTPException(409, _PHASING_STALE)
                return (pid, engine.registry_path.stat().st_mtime_ns, engine.get_project_version(pid),
                        read("04", "target_plot"), db.execute(
                            "SELECT CAST(plot_id AS VARCHAR),name FROM plots ORDER BY plot_id"
                        ).fetchall())

            snapshot = stamp()
            lock, source = snapshot[-2][0], snapshot[-1]
            parcels = {key: name for key, name in source if key and key.strip() and name and name.strip()}
            if len(parcels) != len(source):
                raise HTTPException(409, "地块编号缺失、重复或未命名，请先核对工程。")
            target = None
            if lock is not None:
                if not isinstance(lock, dict) or lock.get("project_id") != pid or lock.get("plot_id") is None:
                    raise HTTPException(409, _PHASING_STALE)
                target = str(lock["plot_id"])
                if target not in parcels or parcels[target] != lock.get("name"):
                    raise HTTPException(409, _PHASING_STALE)
            metadata = read("11", "phasing_payload")
            region_text = read("11", "region_phasing")[0]
            saved = {} if metadata[0] is None else metadata[0]
            if not isinstance(saved, dict) or saved.get("project_id", pid) != pid:
                raise HTTPException(409, _PHASING_STALE)
            originals = saved.get("plots", [])
            if not isinstance(originals, list):
                raise HTTPException(409, "既有分期数据格式不明，未覆盖原稿。")
            raw: dict[str, dict] = {}
            for entry in originals:
                if not isinstance(entry, dict) or entry.get("plot_id") is None:
                    raise HTTPException(409, _PHASING_STALE)
                key = str(entry["plot_id"])
                if key not in parcels or key in raw or parcels[key] != entry.get("name", entry.get("plot_name")):
                    raise HTTPException(409, "原台账与当前地块不一致，未覆盖原稿。")
                raw[key] = dict(entry)
            values = {key: _phasing_row(key, name, raw.get(key, {})) for key, name in source}

            def revision(data):
                packed = json.dumps([snapshot, data], ensure_ascii=False, sort_keys=True, allow_nan=False)
                return hashlib.sha256(packed.encode()).hexdigest()

            if update:
                expected = None if update.target_plot_id is None else str(update.target_plot_id)
                if expected != target or update.revision != revision(metadata):
                    raise HTTPException(409, _PHASING_STALE)
                seen = set()
                for edit in update.plots:
                    key = str(edit.plot_id)
                    if key in seen or parcels.get(key) != edit.name:
                        raise HTTPException(409, _PHASING_STALE)
                    seen.add(key)
                    patch = edit.model_dump(exclude_unset=True, exclude={"plot_id", "name"})
                    if not patch or all(values[key][k] == v for k, v in patch.items()):
                        raise HTTPException(422, "没有可保存的分期修改。")
                    original = raw.setdefault(key, {"plot_id": key, "name": edit.name})
                    original.update(patch)
                    for field, alias in _PHASING_ALIASES.items():
                        if field in patch and alias in original:
                            original[alias] = patch[field]
                    if "investment_wan" in patch:
                        amount = patch["investment_wan"]
                        original["investment_yi_cny"] = amount / 10000 if amount is not None else None
                    values[key] = _phasing_row(key, edit.name, original)
                rows = [raw.get(key, {"plot_id": key, "name": name}) for key, name in source]
                record = {**saved, "project_id": pid, "target_plot": lock, "plots": rows,
                          "classification_table": rows, "investment_estimate": _phasing_total(values.values())}
                revision((record, None))  # Reject non-serializable or non-finite drafts before a write.
                previous = get_stage_bus().get("11_phasing_payload")
                had_previous = "11_phasing_payload" in get_stage_bus()
                db.execute("BEGIN TRANSACTION")
                try:
                    if stamp() != snapshot or read("11", "phasing_payload") != metadata:
                        raise HTTPException(409, _PHASING_STALE)
                    save_stage_output("11", "phasing_payload", record)
                    metadata = read("11", "phasing_payload")
                    if metadata[0] != record:
                        raise HTTPException(503, "未能核实分期保存结果。")
                    if stamp() != snapshot:
                        raise HTTPException(409, _PHASING_STALE)
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    if had_previous:
                        get_stage_bus()["11_phasing_payload"] = previous
                    else:
                        get_stage_bus().pop("11_phasing_payload", None)
                    raise
            rows = list(values.values())
            return {"status": "ok", "project_id": pid, "target_plot_id": target, "target_plot": lock,
                    "revision": revision(metadata), "read_only": False, "example": False,
                    "plots": rows, "classification_table": rows, "investment_estimate": _phasing_total(rows),
                    "phases": saved.get("phases", []), "echarts_gantt": [],
                    "region_phasing": saved.get("region_phasing", "") if region_text is None else region_text}
    except LayerConflict as exc:
        raise HTTPException(409, _PHASING_STALE) from exc
    except (OSError, ValueError, TypeError, KeyError, InvalidOperation, duckdb.Error) as exc:
        raise HTTPException(503, "无法核实分期台账，请重新读取。") from exc


@router.get("/stage11/phasing")
def get_stage11_phasing(project_id: str | None = None) -> dict[str, Any]:
    # The old read-only sample route had no query parameter.
    return _stage11_ledger(get_active_project_id() if project_id is None else project_id)


@router.put("/stage11/phasing")
def put_stage11_phasing(req: Stage11PhasingUpdateRequest) -> dict[str, Any]:
    return _stage11_ledger(req.project_id, req)


# ═══════════════════════════════════════════════════════════════════
# Stage 12: 9 章节法定城市设计导则与 Word 导出
# ═══════════════════════════════════════════════════════════════════

@router.get("/stage12/state")
def get_stage12_state(project_id: str | None = None) -> dict[str, Any]:
    """Return 9-chapter statutory guideline structure and current generated text (no pre-baked offline text)."""
    scope = DeliveryScope(get_writable_output_dir(), project_id)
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
        "project_id": scope.check(),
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
    scope = DeliveryScope(get_writable_output_dir(), body.project_id, body.target_plot_id)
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

        try:
            scope.check()
        except HTTPException:
            yield _sse_event("error", {"message": "项目或地块已切换，导则未保存。"})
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
    scope = body.scope()
    city = get_site_city() or ""
    site_name = get_site_name() or "当前基地"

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

    if body.content is not None and body.chapters is not None:
        raise HTTPException(422, "请明确选择全文稿或章节稿，不能同时提交。")
    text_content = assembled_chapters if body.chapters is not None else (body.content or "").strip()
    if body.content is None and body.chapters is None and body.project_id is None and isinstance(saved_full, str):
        text_content = saved_full.strip()
    if not text_content:
        raise HTTPException(422, "请先生成或填写当前工程的导则内容后再导出 Word。")
    default_title = "法定城市设计导则" if get_active_project_id() == DEFAULT_PROJECT_ID else "城市设计导则草稿（待复核）"
    doc_title = body.title or f"{city}{site_name}更新规划设计·{default_title}"

    buf = generate_official_word_doc(title=doc_title, text_content=text_content)
    receipt = scope.publish(out_path, "guideline", lambda path: path.write_bytes(buf.getvalue()))
    return {**receipt, "title": doc_title, "docx_path": receipt["output_path"]}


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


@router.get("/stage13/artifacts")
def get_stage13_artifacts(project_id: str, target_plot_id: str | None = None) -> dict[str, Any]:
    scope = DeliveryScope(get_writable_output_dir(), project_id, target_plot_id or None)
    return scope.history(target_plot_id)


@router.get("/stage13/drawings")
def get_stage13_drawings(project_id: str | None = None) -> dict[str, Any]:
    """List available drawing modules in `tools/drawings/dr_*.py` and existing rendered PNGs."""
    scope = DeliveryScope(get_writable_output_dir(), project_id)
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
                if not scope.safe_file(p):
                    continue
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
        "project_id": scope.check(),
        "modules": module_files,
        "rendered_drawings": rendered_pngs,
    }


@router.post("/stage13/render-drawing")
def post_stage13_render_drawing(req: Stage13RenderDrawingRequest) -> dict[str, Any]:
    """Render a selected drawing (`dr_004`, `dr_014`, `dr_051`, etc.) and return image URL & file path."""
    scope = req.scope()
    deliverables_dir, _ = _delivery_folder()

    cat_item = next(
        (c for c in DRAWING_CATALOG if c["code"] == req.drawing_type.lower() or c["number"] == req.drawing_type.upper() or c["title"] == req.drawing_type),
        {"code": req.drawing_type, "number": req.drawing_type.upper(), "title": req.title or req.drawing_type, "chapter": "规划图册"},
    )
    title = req.title or cat_item["title"]
    safe_code = re.sub(r"[^a-zA-Z0-9_-]", "_", cat_item["code"])
    out_path = _safe_deliverable_path(deliverables_dir, None, ".png", safe_code)
    if get_active_project_id() != DEFAULT_PROJECT_ID:
        base_img = _project_base_map(safe_code)
    else:
        from PIL import Image

        # Only catalog-controlled file names; never use a request title as a path.
        item = next((row for row in DRAWING_CATALOG if row["code"] == safe_code), None)
        if not item:
            raise HTTPException(422, "未找到目录中的图纸。")
        candidate = ROOT_DIR / "static" / "atlas" / f"{item['number']}_{item['title']}.png"
        if not scope.safe_file(candidate):
            if safe_code not in {"dr_004", "dr_005"}:
                raise HTTPException(422, "此图种暂无对应成图，请选择已有的图纸。")
            candidate = ROOT_DIR / "static" / "research_scope_2d.png"
        if not scope.safe_file(candidate):
            raise HTTPException(422, "示范底图不可用。")
        with Image.open(candidate) as im:
            base_img = im.convert("RGB").copy()
    receipt = scope.publish(out_path, "drawing", lambda path: base_img.save(path, "PNG"))
    return {**receipt, "drawing_type": safe_code, "title": title,
            "image_url": receipt["download_url"], "scale_text": "示意图"}


@router.post("/stage13/compose-a3")
def post_stage13_compose_a3(req: Stage13ComposeA3Request) -> dict[str, Any]:
    """Compose a standard A3 framed engineering drawing sheet via `frame_generator` and save to `output/deliverables/`."""
    from PIL import Image
    from src.engines.frame_generator import compose_framed_sheet

    scope = req.scope()
    deliverables_dir, _ = _delivery_folder()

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

    city = get_site_city() or ""
    site_name = get_site_name() or "当前基地"
    tp = _resolve_target_plot()

    base_path = Path(req.image_path) if req.image_path else None
    if base_path is not None:
        scope.check_image(base_path)
    demo = get_active_project_id() == DEFAULT_PROJECT_ID
    if base_path is None and not demo:
        main_img = _project_base_map(lookup_key.lower().replace("-", "_"))
    elif (base_path := base_path or (ROOT_DIR / "static" / "research_scope_2d.png")).is_file():
        with Image.open(base_path) as im:
            main_img = im.convert("RGB").copy()
    else:
        raise HTTPException(422, "缺少可用底图，未生成空白图纸。")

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
    out_path = _safe_deliverable_path(deliverables_dir, None, ".png", f"A3_{safe_num}")
    receipt = scope.publish(out_path, "a3", lambda path: preview_sheet.save(path, "PNG"))
    return {**receipt, "title": eff_title, "drawing_number": eff_number,
            "image_url": receipt["download_url"], "a3_url": receipt["download_url"],
            "resolution": "2240x1584 (A3 Landscape)"}


@router.post("/stage13/export-dxf")
def post_stage13_export_dxf(req: Stage13ExportDxfRequest | None = None) -> dict[str, Any]:
    """Export 1:1 metric UTM projection DXF (AC1021 UTF-8 default; optional legacy AC1015/ANSI_936 GBK) without silent truncation."""
    import geopandas as gpd
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.utils.vector_exporter import (
        STANDARD_GB_LAYERS,
        export_multi_layer_dxf,
        filter_green_space_gdf,
        normalize_layer_name,
    )

    body = req or Stage13ExportDxfRequest()
    scope = body.scope()
    deliverables_dir, _url_prefix = _delivery_folder()
    dxf_version = (body.dxf_version or "AC1021").strip().upper()
    out_path = _safe_deliverable_path(
        deliverables_dir, body.filename, ".dxf", f"statutory_masterplan_{dxf_version}"
    )

    selected_layers: set[str] | None = None
    if body.layers is not None:
        selected_layers = {normalize_layer_name(name) for name in body.layers if str(name).strip()}

    def _layer_enabled(gb_layer: str) -> bool:
        return selected_layers is None or gb_layer in selected_layers

    layers_dict: dict[str, Any] = {}
    layer_export_summary: dict[str, dict[str, Any]] = {
        key: {
            "total_count": 0,
            "exported_count": 0,
            "omitted_count": 0,
            "omitted_reason": None,
        }
        for key in STANDARD_GB_LAYERS
    }
    warnings: list[str] = []
    engine = get_spatial_engine_v2()
    demo = get_active_project_id() == DEFAULT_PROJECT_ID

    def _fc_to_gdf(fc: dict[str, Any] | None) -> tuple[gpd.GeoDataFrame | None, int]:
        if not isinstance(fc, dict) or not fc.get("features"):
            total_c = int(fc.get("total_count", 0)) if isinstance(fc, dict) else 0
            return None, total_c
        feats = fc["features"]
        total_c = int(fc.get("total_count", len(feats)))
        try:
            gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
            if gdf.empty:
                return None, total_c
            return gdf, max(total_c, len(gdf))
        except Exception:
            return None, total_c

    def _read_demo_layer(file_key: str, cap: int | None) -> tuple[gpd.GeoDataFrame | None, int]:
        fpath = resolve_path(str(GIS_FILES[file_key]))
        if not fpath.exists():
            return None, 0
        full_gdf = gpd.read_file(str(fpath))
        total_c = int(len(full_gdf))
        if cap is not None and total_c > cap:
            return full_gdf.iloc[:cap].copy(), total_c
        return (full_gdf if total_c > 0 else None), total_c

    def _load_engine_layer(layer_name: str, cap: int | None) -> tuple[gpd.GeoDataFrame | None, int]:
        if hasattr(engine, "get_layer_gdf"):
            return engine.get_layer_gdf(layer_name, limit=cap)
        return _fc_to_gdf(engine.get_layer_geojson(layer_name, limit=cap))

    # 1. 01_BOUNDARY (active DuckDB boundary first -> static GIS fallback)
    bnd_gdf, bnd_total = (None, 0)
    try:
        bnd_gdf, bnd_total = _load_engine_layer("boundary", None)
    except Exception:
        bnd_gdf, bnd_total = (None, 0)
    if bnd_gdf is None and demo:
        bnd_gdf, bnd_total = _read_demo_layer("boundary", None)
    if bnd_gdf is not None:
        if _layer_enabled("01_BOUNDARY"):
            layers_dict["01_BOUNDARY"] = bnd_gdf
            layer_export_summary["01_BOUNDARY"] = {
                "total_count": bnd_total,
                "exported_count": int(len(bnd_gdf)),
                "omitted_count": max(0, bnd_total - int(len(bnd_gdf))),
                "omitted_reason": None,
            }
        else:
            layer_export_summary["01_BOUNDARY"] = {
                "total_count": bnd_total,
                "exported_count": 0,
                "omitted_count": bnd_total,
                "omitted_reason": "excluded_by_layer_selection",
            }

    # 2. 02_EXISTING_BLDG (full export by default; explicit max_buildings recorded transparently)
    bldg_cap = int(body.max_buildings) if body.max_buildings is not None else None
    bldg_gdf, bldg_total = (None, 0)
    try:
        bldg_gdf, bldg_total = _load_engine_layer("buildings", bldg_cap)
    except Exception:
        bldg_gdf, bldg_total = (None, 0)
    if bldg_gdf is None and demo:
        bldg_gdf, bldg_total = _read_demo_layer("buildings", bldg_cap)
    if bldg_gdf is not None:
        if _layer_enabled("02_EXISTING_BLDG"):
            layers_dict["02_EXISTING_BLDG"] = bldg_gdf
            exp_n = int(len(bldg_gdf))
            omit_n = max(0, bldg_total - exp_n)
            omit_reason = "explicit_limit" if omit_n > 0 and bldg_cap is not None else None
            layer_export_summary["02_EXISTING_BLDG"] = {
                "total_count": bldg_total,
                "exported_count": exp_n,
                "omitted_count": omit_n,
                "omitted_reason": omit_reason,
            }
            if omit_n > 0:
                warnings.append(
                    f"02_EXISTING_BLDG 按显式上限 max_buildings={bldg_cap} 导出 {exp_n}/{bldg_total} 栋，省略 {omit_n} 栋。"
                )
        else:
            layer_export_summary["02_EXISTING_BLDG"] = {
                "total_count": bldg_total,
                "exported_count": 0,
                "omitted_count": bldg_total,
                "omitted_reason": "excluded_by_layer_selection",
            }

    # 3. 03_PROPOSED_BLDG (Parametric stepped podium + tower + custom plot heights for 2.5D CAD extrusion)
    proposed_gdf, proposed_total = (None, 0)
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
        if massing_feats:
            proposed_gdf, proposed_total = _fc_to_gdf({"type": "FeatureCollection", "features": massing_feats})
        if proposed_gdf is None:
            proposed_gdf, proposed_total = _fc_to_gdf(engine.get_fused_plots_geojson())
    except Exception:
        proposed_gdf, proposed_total = (None, 0)
    if proposed_gdf is None and demo:
        proposed_gdf, proposed_total = _read_demo_layer("plots", None)
    if proposed_gdf is not None:
        if _layer_enabled("03_PROPOSED_BLDG"):
            layers_dict["03_PROPOSED_BLDG"] = proposed_gdf
            layer_export_summary["03_PROPOSED_BLDG"] = {
                "total_count": proposed_total,
                "exported_count": int(len(proposed_gdf)),
                "omitted_count": max(0, proposed_total - int(len(proposed_gdf))),
                "omitted_reason": None,
            }
        else:
            layer_export_summary["03_PROPOSED_BLDG"] = {
                "total_count": proposed_total,
                "exported_count": 0,
                "omitted_count": proposed_total,
                "omitted_reason": "excluded_by_layer_selection",
            }

    # 4. 04_ROAD_CENTER (full export by default; explicit max_roads recorded transparently)
    road_cap = int(body.max_roads) if body.max_roads is not None else None
    roads_gdf, roads_total = (None, 0)
    try:
        roads_gdf, roads_total = _load_engine_layer("roads", road_cap)
    except Exception:
        roads_gdf, roads_total = (None, 0)
    if roads_gdf is None and demo:
        roads_gdf, roads_total = _read_demo_layer("roads", road_cap)
    if roads_gdf is not None:
        if _layer_enabled("04_ROAD_CENTER"):
            layers_dict["04_ROAD_CENTER"] = roads_gdf
            exp_n = int(len(roads_gdf))
            omit_n = max(0, roads_total - exp_n)
            omit_reason = "explicit_limit" if omit_n > 0 and road_cap is not None else None
            layer_export_summary["04_ROAD_CENTER"] = {
                "total_count": roads_total,
                "exported_count": exp_n,
                "omitted_count": omit_n,
                "omitted_reason": omit_reason,
            }
            if omit_n > 0:
                warnings.append(
                    f"04_ROAD_CENTER 按显式上限 max_roads={road_cap} 导出 {exp_n}/{roads_total} 条，省略 {omit_n} 条。"
                )
        else:
            layer_export_summary["04_ROAD_CENTER"] = {
                "total_count": roads_total,
                "exported_count": 0,
                "omitted_count": roads_total,
                "omitted_reason": "excluded_by_layer_selection",
            }

    # 5. 05_GREEN_SPACE (full landuse scan by default, strict planning code/term classification, never head(15) fallback)
    lu_cap = int(body.max_landuse) if body.max_landuse is not None else None
    lu_gdf, lu_total = (None, 0)
    try:
        lu_gdf, lu_total = _load_engine_layer("landuse", lu_cap)
    except Exception:
        lu_gdf, lu_total = (None, 0)
    if lu_gdf is None and demo:
        lu_gdf, lu_total = _read_demo_layer("landuse", lu_cap)

    gdf_green, landuse_classification = filter_green_space_gdf(lu_gdf)
    landuse_classification["source_total_landuse_count"] = max(
        lu_total, int(landuse_classification.get("total_landuse_count", 0))
    )
    lu_omitted_by_cap = max(0, lu_total - (int(len(lu_gdf)) if lu_gdf is not None else 0))
    if lu_omitted_by_cap > 0 and lu_cap is not None:
        warnings.append(
            f"05_GREEN_SPACE 源用地按显式上限 max_landuse={lu_cap} 仅检查 {len(lu_gdf)}/{lu_total} 条，省略 {lu_omitted_by_cap} 条。"
        )
    if landuse_classification["unknown_count"] > 0:
        sample_unk = "、".join(landuse_classification["unknown_values"][:5])
        warnings.append(
            f"用地分类存在 {landuse_classification['unknown_count']} 条未识别类型（如：{sample_unk}），未归入绿地图层。"
        )

    matched_green = int(landuse_classification["green_matched_count"])
    if _layer_enabled("05_GREEN_SPACE"):
        if gdf_green is not None and not gdf_green.empty:
            layers_dict["05_GREEN_SPACE"] = gdf_green
        layer_export_summary["05_GREEN_SPACE"] = {
            "total_count": matched_green,
            "exported_count": matched_green,
            "omitted_count": lu_omitted_by_cap,
            "omitted_reason": "explicit_limit" if lu_omitted_by_cap > 0 and lu_cap is not None else None,
        }
    else:
        layer_export_summary["05_GREEN_SPACE"] = {
            "total_count": matched_green,
            "exported_count": 0,
            "omitted_count": matched_green,
            "omitted_reason": "excluded_by_layer_selection",
        }

    if not layers_dict:
        raise HTTPException(422, "当前工程缺少可导出的矢量图层，请先导入红线或地块。")

    export_report: dict[str, Any] = {}

    def _write_dxf(path: Path) -> None:
        try:
            export_multi_layer_dxf(
                gdfs=layers_dict,
                output_dxf_path=str(path),
                to_metric=True,
                target_crs=body.target_crs,
                dxf_version=dxf_version,
                report_out=export_report,
            )
        except TypeError:
            # Compatibility with tests that monkeypatch export_multi_layer_dxf with a minimal signature.
            export_multi_layer_dxf(
                gdfs=layers_dict,
                output_dxf_path=str(path),
                to_metric=True,
                target_crs=body.target_crs,
            )

    receipt = scope.publish(out_path, "dxf", _write_dxf)
    encoding_warnings = list(export_report.get("encoding_warnings") or [])
    warnings.extend(encoding_warnings)
    truncated = any(
        entry.get("omitted_count", 0) > 0 and entry.get("omitted_reason") == "explicit_limit"
        for entry in layer_export_summary.values()
    )
    return {
        **receipt,
        "dxf_path": receipt["output_path"],
        "layer_export_summary": layer_export_summary,
        "landuse_classification": landuse_classification,
        "truncated": truncated,
        "warnings": warnings,
        "encoding_warnings": encoding_warnings,
        "replaced_char_count": int(export_report.get("replaced_char_count") or 0),
    }


@router.post("/stage13/compile-report")
def post_stage13_compile_report(req: Stage13CompileReportRequest | None = None) -> dict[str, Any]:
    """Submit an async job via JobManager running `document_pipeline` (`light` or `full`) and saving `.docx` to `output/deliverables/`."""
    from src.config.user_settings import load_user_settings

    body = req or Stage13CompileReportRequest()
    scope = body.scope()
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
    if body.guideline_draft is not None and (not body.guideline_draft.strip() or project_id == DEFAULT_PROJECT_ID):
        raise HTTPException(422, "空稿或示范文档流水线不支持替换导则。")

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
            scope.check()
            if project_id == DEFAULT_PROJECT_ID:
                pipeline = run_full_pipeline if mode == "full" else run_light_pipeline
                chapters, docx_buf = pipeline(student=student, progress_callback=_on_prog, log_callback=_on_log)
            else:
                from src.core.spatial_engine_v2 import get_spatial_engine_v2

                engine = get_spatial_engine_v2()
                stored = dict(engine.load_stage_bus_flat(project_id))
                if body.guideline_draft is not None:
                    stored[f"12_{SK.DESIGN_GUIDELINE}"] = body.guideline_draft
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
            receipt = scope.publish(
                out_path, "report", lambda path: path.write_bytes(docx_buf.getvalue()),
                begin=ctx.begin_commit,
                after=lambda: save_stage_output("13", SK.FINAL_REPORT, str(out_path.resolve())),
            )
        ctx.update(
            progress=100,
            message="项目设计报告 Word 编译完成",
            log=f"已输出至 {out_path.resolve()} (共 {len(chapters)} 节)",
        )
        return {
            **receipt,
            "sections_count": len(chapters),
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
        "project_id": project_id,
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
    site_name = get_site_name() or "当前基地"
    city_name = get_site_city() or ""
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
    from contextvars import Context

    from desktop.backend.routers.strategy_plan import _format_retrieved_citations
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    body = req or Stage16HearingRequest()
    pid = get_active_project_id()

    # The request middleware pins its own workspace. Only compare the foreground
    # ID outside that pin; all data access below remains in the request workspace.
    def current_project() -> bool:
        return pid == get_active_project_id() == Context().run(get_active_project_id)

    stale = "工程或目标地块已变更，请刷新后重新模拟。"
    if not current_project() or (body.project_id is not None and body.project_id != pid):
        raise HTTPException(409, stale)
    engine = get_spatial_engine_v2()

    def identity(plot):
        if not isinstance(plot, dict) or plot.get("plot_id") is None:
            return None
        return str(plot["plot_id"]).strip(), str(plot.get("name") or "").strip()

    def current_lock():
        if pid == DEFAULT_PROJECT_ID:
            return identity(load_stage_output("04", "target_plot", None))
        return identity(engine.load_stage_bus_flat(pid).get("04_target_plot"))

    locked = current_lock()
    plot = identity({"plot_id": body.target_plot_id, "name": body.target_plot_name})
    # Older clients posted {}. Only resolve it to an existing, verifiable target.
    if body.project_id is None and body.target_plot_id is None and body.target_plot_name is None:
        plot = locked
    if not plot or not all(plot) or (body.project_id is None and not locked):
        raise HTTPException(422, "请先在当前工程中选择有效地块。")
    if (locked and locked != plot) or not any(identity(p) == plot for p in engine.build_fused_plots_table(pid)):
        raise HTTPException(409, stale)

    site_name = get_site_name() or "当前基地"
    city_name = get_site_city() or ""
    scenarios = get_skill_conflict_scenarios(site_name=site_name, city_name=city_name)
    custom = (body.custom_conflict or "").strip()
    scen_key = (body.scenario_key or "").strip() or ("自定义议题" if custom else next(iter(scenarios), ""))
    scen_desc = custom or scenarios.get(scen_key)
    if not scen_desc:
        raise HTTPException(422, "请确认当前工程的模拟议题。")
    scope = {"project_id": pid, "target_plot_id": plot[0], "target_plot": plot[1], "scenario_key": scen_key}

    try:
        from src.engines.rag_engine import retrieve_rag_context

        chunks = retrieve_rag_context(f"{city_name} {site_name} {scen_key} {scen_desc}", top_k=3)
        rag_citations = _format_retrieved_citations(chunks or [])
    except Exception as exc:
        raise HTTPException(503, "参考材料检索失败，未调用听证模型。") from exc
    rag_text = "\n".join(f"- {c['source']}: {c['clause']}" for c in rag_citations) or "无可核验材料。"

    hearing_prompt = (
        "请模拟居民代表、开发运营商、注册规划师三方的发言和意见，非真实公众意见或正式裁定。"
        "模拟议题不代表实测现状。不得补造法规、条款或规划指标，缺失依据应标待核验。\n"
        f"城市与片区：{city_name}{site_name}（靶向地块：{plot[1]}）\n"
        f"冲突议题：{scen_key}\n详情：{scen_desc}\n"
        f"检索参考（适用性待核验）：\n{rag_text}\n\n"
        "只输出 JSON 对象，含 dialogue 数组和 reasoning 字符串。每方一条记录：role 角色、text 发言、"
        "satisfaction 模拟满意度（0 至 100 的数字，无法评估填 null）。"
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
                return None
            role, text = item.get("role"), item.get("text")
            if not all(isinstance(s, str) and s.strip() for s in (role, text)):
                return None
            raw_score = item.get("satisfaction")
            try:
                sat = None if isinstance(raw_score, bool) else float(raw_score)
            except (TypeError, ValueError, OverflowError):
                sat = None
            if sat is not None and not 0 <= sat <= 100:
                sat = None
            norm_dialogue.append({"role": role.strip(), "text": text.strip(), "satisfaction": sat})
        reasoning = parsed.get("reasoning")
        return {"dialogue": norm_dialogue, "reasoning": reasoning.strip() if isinstance(reasoning, str) else ""}

    def current_target() -> bool:
        # A lock or parcel can change while the client consumes any yielded frame.
        return current_project() and locked == current_lock() and any(
            identity(p) == plot for p in engine.build_fused_plots_table(pid)
        )

    def _event_gen():
        if not current_target():
            yield _sse_event("error", {**scope, "message": stale})
            return
        yield _sse_event("hearing_start", {
            **scope, "scenario_description": scen_desc, "rag_citations": rag_citations,
        })
        if not current_target():
            yield _sse_event("error", {**scope, "message": stale})
            return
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

        if not current_target():
            yield _sse_event("error", {**scope, "message": stale})
            return

        dialogue = sim_data["dialogue"]
        for idx, item in enumerate(dialogue):
            # Retrieval was for the topic; do not attribute arbitrary hits to individual speakers.
            yield _sse_event("speaker_statement", {**scope, "order": idx + 1, **item, "rag_citation": None})

        if not current_target():
            yield _sse_event("error", {**scope, "message": stale})
            return
        scores = [item["satisfaction"] for item in dialogue]
        complete = bool(
            rag_citations and sim_data["reasoning"] and None not in scores
            and len({item["role"] for item in dialogue}) >= 3
        )
        yield _sse_event("hearing_verdict", {
            **scope,
            "consensus_index": round(sum(scores) / len(scores), 1) if complete else None,
            "passed": min(scores) >= 45.0 if complete else None,
            "reasoning": sim_data["reasoning"],
            "dialogue": dialogue,
            "rag_citations": rag_citations,
        })

    return StreamingResponse(_event_gen(), media_type="text/event-stream")
