"""FastAPI Router for Workbench 02 Detail Design & Spatial AIGC Studio (Stages 10, 15).

Covers:
- Stage 10: 重点地段深化与改造前后对比 (`/stage10/profile`, `/stage10/generate/stream`, `/stage10/before-after`)
- Stage 15: GIS 刚性骨架 ControlNet 空间 AIGC 工坊 (`/stage15/config`, `/stage15/depth-preview`, `/stage15/polish-prompt`, `/stage15/render`)
"""

from __future__ import annotations

import base64
from io import BytesIO
import json
import logging
import math
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from desktop.backend.job_manager import JobContext, get_job_manager
from src.config import GIS_FILES, ROOT_DIR, resolve_path
from src.config.paths import get_writable_output_dir
from src.core.runtime_adapter import get_active_project_id
from src.config.site import get_site_city, get_site_config, get_site_name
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
from src.engines.llm_engine import call_llm_engine, call_llm_engine_stream
from src.workflow.design_context import build_design_context
from src.workflow.stage_data_bus import load_stage_output, save_stage_output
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


def _is_llm_error_or_generic_demo(text: str) -> bool:
    if not text or not isinstance(text, str):
        return True
    s = text.strip()
    for marker in (
        "错误：未配置 DEEPSEEK_API_KEY",
        "DeepSeek 报错:",
        "无法连接到 DeepSeek API",
        "LLM 引擎异常:",
        "DeepSeek API 请求超时",
    ):
        if s.startswith(marker) or marker in s[:160]:
            return True
    if "建议采取渐进式更新策略，优先改善基础设施和公共空间" in s and len(s) < 220:
        return True
    return False


def _resolve_target_plot_and_candidates() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load target plot and all candidate key plots with diagnostic metrics."""
    site_cfg = get_site_config() or {}
    city = get_site_city() or site_cfg.get("city", "长春市") or "长春市"
    site_name = get_site_name() or site_cfg.get("name", "伪满皇宫周边街区") or "伪满皇宫周边街区"
    reg = site_cfg.get("regulatory_limits", {}) or {}

    from src.engines.site_diagnostic_engine import get_plot_diagnostics

    diags = get_plot_diagnostics() or []
    tp = (
        load_stage_output("04", "target_plot")
        or load_stage_output("05", "target_plot")
        or load_stage_output("07", "target_plot")
    )
    if not isinstance(tp, dict) or not tp.get("name"):
        if diags:
            top_d = sorted(diags, key=lambda x: float(x.get("mpi_score", 0)), reverse=True)[0]
            tp = {
                "plot_id": "plot_01",
                "name": top_d.get("name", "长春水产大市场"),
                "land_use": top_d.get("land_use", "商业/文创/公园绿地混合用地"),
                "mpi": float(top_d.get("mpi_score", 88.5)),
                "area_ha": float(top_d.get("area_ha", 3.2)),
                "gvi_mean": float(top_d.get("gvi_mean", 13.8)),
                "svf_mean": float(top_d.get("svf_mean", 0.46)),
                "enclosure_mean": float(top_d.get("enclosure_mean", 0.54)),
                "poi_count": int(top_d.get("poi_count", 18)),
                "sentiment_mean": float(top_d.get("sentiment_mean", 0.65)),
                "priority": "P1 优先更新",
            }
        else:
            tp = {
                "plot_id": "plot_01",
                "name": "长春水产大市场" if ("伪满" in site_name or "长春" in city) else f"{site_name}重点更新地块",
                "land_use": "商业/文创/公园绿地混合用地",
                "mpi": 88.5,
                "area_ha": 3.2,
                "gvi_mean": 13.8,
                "svf_mean": 0.46,
                "enclosure_mean": 0.54,
                "poi_count": 18,
                "sentiment_mean": 0.65,
                "priority": "P1 优先更新",
            }
    else:
        tp = dict(tp)
        matched = next((d for d in diags if d.get("name") == tp.get("name")), None)
        tp.setdefault("mpi", float(tp.get("mpi_score", matched.get("mpi_score", 88.5) if matched else 88.5)))
        tp.setdefault("area_ha", float(tp.get("area", matched.get("area_ha", 3.2) if matched else 3.2)))
        tp.setdefault("gvi_mean", float(matched.get("gvi_mean", 13.8) if matched else 13.8))
        tp.setdefault("svf_mean", float(matched.get("svf_mean", 0.46) if matched else 0.46))
        tp.setdefault("enclosure_mean", float(matched.get("enclosure_mean", 0.54) if matched else 0.54))
        tp.setdefault("poi_count", int(matched.get("poi_count", 18) if matched else 18))
        tp.setdefault("sentiment_mean", float(matched.get("sentiment_mean", 0.65) if matched else 0.65))
        tp.setdefault("land_use", "商业/文创/公园绿地混合用地")

    tp.setdefault("far_max", float(reg.get("far_max", 1.4)))
    tp.setdefault("height_max", float(reg.get("general_zone_height_limit_m", 18.0)))
    tp.setdefault("core_height_max", float(reg.get("core_zone_height_limit_m", 9.0)))
    tp.setdefault("density_max", float(reg.get("building_density_max_pct", 35.0)))
    tp.setdefault("green_min", float(reg.get("green_ratio_min_pct", 25.0)))

    return tp, diags


def _build_stage10_section_fallback(section: str, tp: dict[str, Any]) -> str:
    """Rich site-adaptive fallback text for Stage 10 detailed design sections."""
    tp_name = tp.get("name", "长春水产大市场")
    area_ha = tp.get("area_ha", 3.2)
    mpi = tp.get("mpi", 88.5)
    far_max = tp.get("far_max", 1.4)
    height_max = tp.get("height_max", 18.0)
    core_h = tp.get("core_height_max", 9.0)
    density_max = tp.get("density_max", 35.0)
    green_min = tp.get("green_min", 25.0)
    gvi = tp.get("gvi_mean", 13.8)
    poi = tp.get("poi_count", 18)

    if section == "plot_personas":
        return (
            f"# 【{tp_name}】重点地段微观人群画像与24小时时空行为推演\n\n"
            f"## 画像一：老城原住长者·张大爷（68岁，退休职工，社区常住居民）\n"
            f"- **24小时时空轨迹**：06:30 沿滨水绿道晨练太极 → 08:00 在【{tp_name}】一层东翼智慧净菜市集采购平价生鲜 → 11:30 社区长者食堂就餐 → 15:00 向阳口袋公园棋牌社交。\n"
            f"- **空间痛点回应**：针对现状 GVI 仅 {gvi}%、人车混行痛点，设计提供全季无障碍风雨连廊、日照充足的适老休憩坐凳与社区医养微驿站。\n\n"
            f"## 画像二：主理人文创创客·小林（29岁，独立建筑与非遗策展设计师）\n"
            f"- **24小时时空轨迹**：09:30 轨道交通慢行接驳入园 → 10:00 在保留大跨度工业桁架的二层创客工坊办公 → 14:00 举办城市更新沙龙展览 → 19:30 滨水茶咖露台夜经济社交。\n"
            f"- **空间痛点回应**：针对现状 POI 仅 {poi} 处、业态低效问题，利用大跨度老厂房/交易厅高挑空优势，打造低成本高颜值共享展陈与主理人商业聚落。\n\n"
            f"## 画像三：文化研学访客·小周（23岁，高校学子与文化体验游客）\n"
            f"- **24小时时空轨迹**：10:00 参观历史风貌核心景区 → 12:30 沿历史视廊步行进入【{tp_name}】新中式文旅客厅 → 16:00 非遗手作工坊体验 → 20:00 历史光影水岸漫游。\n"
            f"- **设计启示矩阵**：首层 30% 面积锁定民生便民服务、40% 为开放式文商旅体验街巷、二层 30% 为创客与文化展陈，实现三类人群全天候活力互补。"
        )
    if section == "specialized_study":
        return (
            f"# 【{tp_name}】特色专项研究：工业/商贸存量桁架活化与寒地全季微气候设计\n\n"
            f"## 一、 存量建筑结构诊断与“留改拆”精细化分级\n"
            f"- **原真保留与桁架显露（留 45%）**：完整保留主大厅大跨度钢木复合桁架与近代红砖山墙界面，采用碳纤维加固与内保温技术；\n"
            f"- **功能置换与立面转译（改 40%）**：植入高透低反射玻璃盒子与新中式挑檐连廊，首层界面通透率提升至 ≥65%；\n"
            f"- **违建腾退与生态留白（拆 15%）**：拆除侵占消防通道与滨水岸线的零星彩钢棚，释放 ≥{green_min}% 生态海绵绿地。\n\n"
            f"## 二、 视线通廊保护与天际线梯度控制\n"
            f"- 严格执行一线历史风貌协调区限高 ≤{core_h}m、地块内部一般区 ≤{height_max}m 的退台控制，保留 25m 宽主视线通廊。\n\n"
            f"## 三、 寒地全季阳光微气候与海绵设施协同\n"
            f"- 结合冬季主导风向构建“南向开敞向阳院落 + 玻璃暖房中庭”，延长冬季户外活动时长 2.5 小时/天；场地年径流总量控制率达 85%。"
        )
    if section == "plot_metrics":
        return (
            f"# 【{tp_name}】控制性详细规划法定指标反推表\n\n"
            f"| 管控指标名称 | 现状基线值 | 规划管控目标值 | 法定红线约束 | 推导依据 |\n"
            f"| :--- | :--- | :--- | :--- | :--- |\n"
            f"| 用地面积 (ha) | {area_ha} | {area_ha} | 红线锁定 | 重点更新单元矢量边界 |\n"
            f"| 容积率 (FAR) | 1.12 | **{max(1.0, round(far_max - 0.05, 2))}** | ≤ {far_max} | 存量保留+地下空间不计容平衡 |\n"
            f"| 建筑密度 (%) | 42.5% | **32.0%** | ≤ {density_max}% | 拆除违建彩钢棚腾退公共空间 |\n"
            f"| 绿地率 (%) | 6.8% | **28.5%** | ≥ {green_min}% | 新增滨水绿带与2处社区口袋公园 |\n"
            f"| 建筑限高 (m) | 15.0m | **{core_h}m / {height_max}m** | ≤ {height_max}m | 历史风貌视廊分级退台管控 |\n"
            f"| 地下停车配建 | 35 泊 | **220 泊** | ≥ 1.0泊/100㎡ | 地下一层智慧共享车库（人车分流） |"
        )
    return (
        f"# 【{tp_name}】重点地段空间深化设计方案（面积 {area_ha} ha · MPI {mpi}）\n\n"
        f"## 一、 地块定位与空间角色\n"
        f"作为片区一级针灸更新触媒节点，定位为**“新中式滨水文旅客厅·存量桁架活化与全龄便民共生示范区”**。\n\n"
        f"## 二、 总体平面布局：“一廊两心三街巷”\n"
        f"1. **一廊（滨水/沿街生态海绵慢行绿廊）**：退让红线 8–15m 打开封闭界面，串联雨水花园与亲水看台，绿地率达 28.5%（≥{green_min}%）；\n"
        f"2. **两心（大跨度桁架文旅客厅核心 + 1500㎡ 东翼民生便民核心）**：主厅保留红砖山墙与工业桁架，植入非遗策展、主理人书店与寒地阳光中庭；东翼一层设置智慧净菜超市、社区食堂与日间照料站；\n"
        f"3. **三街巷（十字漫游步行街巷）**：控制在 4.5–8.0m 宜人高宽比（D/H ≈ 1.0–1.3），严守核心区 ≤{core_h}m、一般区 ≤{height_max}m 限高。\n\n"
        f"## 三、 控规经济技术指标平衡\n"
        f"- **总用地面积**：{area_ha} ha（{area_ha * 10000:.0f} ㎡）\n"
        f"- **规划容积率**：{max(1.0, round(far_max - 0.05, 2))}（法定上限 ≤{far_max}），地上计容建筑面积 {area_ha * 10000 * max(1.0, round(far_max - 0.05, 2)):.0f} ㎡\n"
        f"- **建筑密度**：32.0%（≤{density_max}%） | **绿地率**：28.5%（≥{green_min}%） | **地下空间**：8,000 ㎡ 智慧停车与冷链物流（人车完全分流）"
    )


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
    mode: str = Field(default="white_model", description="white_model | depth | canny | landuse")
    control_mode: str | None = None
    view_preset: str = "birdseye_sw"
    plot_name: str | None = None
    target_plot_name: str | None = None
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
    filename: str = "reference.png"
    data_base64: str


class Stage15RenderRequest(BaseModel):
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

def _build_stage10_profile_payload(plot_name: str | None = None) -> dict[str, Any]:
    tp, candidates = _resolve_target_plot_and_candidates()
    if plot_name:
        matched = next((c for c in candidates if c.get("name") == plot_name), None)
        if matched:
            tp = {**tp, **matched, "mpi": float(matched.get("mpi_score", tp.get("mpi", 88.5)))}

    p_name = tp.get("name", "长春水产大市场")
    mpi_val = float(tp.get("mpi", 88.5))
    gvi_val = float(tp.get("gvi_mean", 13.8))
    svf_val = float(tp.get("svf_mean", 0.46))
    enc_val = float(tp.get("enclosure_mean", 0.54))
    poi_val = int(tp.get("poi_count", 18))

    radar_metrics = [
        {"dimension": "MPI 更新潜力", "value": round(min(100.0, mpi_val), 1), "benchmark": 80.0},
        {"dimension": "绿视率 (GVI)", "value": round(min(100.0, gvi_val * 2.5), 1), "raw": gvi_val, "benchmark": 62.5},
        {"dimension": "天空开敞度 (SVF)", "value": round(min(100.0, svf_val * 100.0 if svf_val <= 1.0 else svf_val), 1), "raw": svf_val, "benchmark": 55.0},
        {"dimension": "界面围合度", "value": round(min(100.0, enc_val * 100.0 if enc_val <= 1.0 else enc_val), 1), "raw": enc_val, "benchmark": 65.0},
        {"dimension": "POI 活力密度", "value": round(min(100.0, poi_val * 4.5), 1), "raw": poi_val, "benchmark": 70.0},
        {"dimension": "历史风貌敏感度", "value": 89.0, "benchmark": 85.0},
    ]

    statutory_redlines = {
        "height_limit_m": float(tp.get("height_max", 18.0)),
        "core_height_limit_m": float(tp.get("core_height_max", 9.0)),
        "far_limit": float(tp.get("far_max", 1.4)),
        "building_density_max_pct": float(tp.get("density_max", 35.0)),
        "green_ratio_min_pct": float(tp.get("green_min", 25.0)),
        "heritage_purple_line": f"核心保护风貌区紫线退让 ≥ 15m，视线通廊限高 ≤ {tp.get('core_height_max', 9.0)}m，严禁新建大体量反光幕墙",
    }

    plot_design = (
        load_stage_output("10", f"{SK.PLOT_DESIGN}_{p_name}", "")
        or load_stage_output("10", SK.PLOT_DESIGN, "")
        or _build_stage10_section_fallback("plot_design", tp)
    )
    plot_metrics = (
        load_stage_output("10", f"{SK.PLOT_METRICS}_{p_name}", "")
        or load_stage_output("10", SK.PLOT_METRICS, "")
        or _build_stage10_section_fallback("plot_metrics", tp)
    )
    plot_personas = (
        load_stage_output("10", f"{SK.PLOT_PERSONAS}_{p_name}", "")
        or load_stage_output("10", SK.PLOT_PERSONAS, "")
        or _build_stage10_section_fallback("plot_personas", tp)
    )
    specialized_study = (
        load_stage_output("10", f"{SK.SPECIALIZED_STUDY}_{p_name}", "")
        or load_stage_output("10", SK.SPECIALIZED_STUDY, "")
        or _build_stage10_section_fallback("specialized_study", tp)
    )
    before_after = _build_before_after_payload(p_name, tp)

    return {
        "status": "ok",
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
def get_stage10_profile(plot_name: str | None = None) -> dict[str, Any]:
    """Return locked target plot radar metrics, statutory redlines, and Stage 10 detailed design outputs."""
    return _build_stage10_profile_payload(plot_name=plot_name)


@router.post("/stage10/generate/stream")
@router.post("/stage10/design/stream")
def post_stage10_generate_stream(req: Stage10StreamRequest):
    """Stream SSE generation for Stage 10 (`plot_design`, `plot_personas`, `specialized_study`, `plot_metrics`)."""
    tp, candidates = _resolve_target_plot_and_candidates()
    if req.plot_name:
        matched = next((c for c in candidates if c.get("name") == req.plot_name), None)
        if matched:
            tp = {**tp, **matched}
        else:
            tp["name"] = req.plot_name

    p_name = tp.get("name", "长春水产大市场")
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
    fallback_text = _build_stage10_section_fallback(section, tp)

    prompt = (
        f"请为重点更新地块【{p_name}】（面积 {tp.get('area_ha', 3.2)} ha，MPI={tp.get('mpi', 88.5)}，"
        f"法定红线 FAR≤{tp.get('far_max', 1.4)}，限高≤{tp.get('height_max', 18.0)}m，绿地率≥{tp.get('green_min', 25.0)}%）"
        f"生成【{section}】深化内容。"
    )
    if req.custom_prompt:
        prompt += f"\n补充要求：{req.custom_prompt}"

    def _event_gen():
        yield _sse_event("start", {"section": section, "plot_name": p_name})
        accumulated = ""
        try:
            for chunk in call_llm_engine_stream(
                prompt=prompt,
                system_prompt="你是城市设计深化方案主创设计师，每个决策均须引用具体控规指标与空间数据。",
                model=req.model,
            ):
                accumulated += chunk
                if not _is_llm_error_or_generic_demo(accumulated):
                    yield _sse_event("chunk", {"section": section, "delta": chunk, "content": accumulated})
        except Exception:
            pass

        if _is_llm_error_or_generic_demo(accumulated):
            accumulated = fallback_text
            step = 120
            built = ""
            for i in range(0, len(accumulated), step):
                piece = accumulated[i : i + step]
                built += piece
                yield _sse_event("chunk", {"section": section, "delta": piece, "content": built, "fallback": True})

        save_stage_output("10", f"{sk_key}_{p_name}", accumulated)
        save_stage_output("10", sk_key, accumulated)
        yield _sse_event("done", {"section": section, "plot_name": p_name, "content": accumulated, "length": len(accumulated)})

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


def _build_before_after_payload(
    plot_name: str | None = None,
    tp: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if tp is None:
        tp, _ = _resolve_target_plot_and_candidates()
    p_name = plot_name or tp.get("name", "长春水产大市场")

    saved = load_stage_output("10", SK.BEFORE_AFTER, {})
    if not isinstance(saved, dict):
        saved = {}
    src = {**saved, **(overrides or {})}
    if get_active_project_id() != DEFAULT_PROJECT_ID:
        def resolve_image(kind: str) -> str | None:
            if image := (overrides or {}).get(f"{kind}_url") or (overrides or {}).get(f"{kind}_image_url"):
                return str(image)
            image = saved.get(f"{kind}_url") or saved.get(f"{kind}_image_url")
            return image if saved.get("origin") == "project" else None

        before, after = resolve_image("before"), resolve_image("after")
        return {
            "status": "ok", "plot_name": p_name, "origin": "project",
            "before_url": before, "before_image_url": before,
            "after_url": after, "after_image_url": after,
            "before_label": "工程现状图" if before else "待提供现状图",
            "after_label": "工程方案图" if after else "待提供方案图",
            "before_metrics": {}, "after_metrics": {}, "deltas": {},
        }

    # Resolve Before image URL (streetview / white-model / diagnostic snapshot)
    before_url = src.get("before_url") or src.get("before_image_url")
    if not before_url:
        sv_candidates = [
            ROOT_DIR / "static" / "research_scope_2d.png",
            ROOT_DIR / "assets" / "03_spatial_diagnosis.png",
        ]
        before_url = (
            "/static/research_scope_2d.png"
            if sv_candidates[0].exists()
            else "/legacy-assets/03_spatial_diagnosis.png"
        )

    # Resolve After image URL (latest AIGC render or renewal scheme asset)
    after_url = src.get("after_url") or src.get("after_image_url")
    if not after_url:
        aigc_dir = get_writable_output_dir() / "aigc"
        latest_aigc = None
        if aigc_dir.exists():
            pngs = sorted(aigc_dir.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            if pngs:
                latest_aigc = f"/output/aigc/{pngs[0].name}"
        after_url = latest_aigc or (
            "/legacy-assets/05_design_inference.png"
            if (ROOT_DIR / "assets" / "05_design_inference.png").exists()
            else "/static/05_design_inference.png"
        )

    gvi_before = float(src.get("gvi_before") or tp.get("gvi_mean", 13.8))
    gvi_after = float(src.get("gvi_after") or 28.6)
    ped_before = float(src.get("pedestrian_width_before_m") or 1.8)
    ped_after = float(src.get("pedestrian_width_after_m") or 4.5)
    far_before = float(src.get("far_before") or 1.12)
    far_after = float(src.get("far_after") or min(1.35, float(tp.get("far_max", 1.4))))
    vit_before = float(src.get("vitality_before") or 46.0)
    vit_after = float(src.get("vitality_after") or 87.5)

    return {
        "status": "ok",
        "plot_name": p_name,
        "before_url": before_url,
        "before_image_url": before_url,
        "after_url": after_url,
        "after_image_url": after_url,
        "before_label": f"改造前现状基底（GVI {gvi_before:.1f}% · 人行道 {ped_before:.1f}m）",
        "after_label": f"改造后微更新方案（GVI {gvi_after:.1f}% · 慢行绿廊 {ped_after:.1f}m）",
        "before_metrics": {
            "gvi_pct": round(gvi_before, 1),
            "pedestrian_width_m": round(ped_before, 1),
            "far": round(far_before, 2),
            "vitality_score": round(vit_before, 1),
        },
        "after_metrics": {
            "gvi_pct": round(gvi_after, 1),
            "pedestrian_width_m": round(ped_after, 1),
            "far": round(far_after, 2),
            "vitality_score": round(vit_after, 1),
        },
        "deltas": {
            "gvi_delta": round(gvi_after - gvi_before, 1),
            "pedestrian_width_delta": round(ped_after - ped_before, 2),
            "far_delta": round(far_after - far_before, 2),
            "vitality_delta": round(vit_after - vit_before, 1),
        },
    }


@router.get("/stage10/before-after")
def get_stage10_before_after(plot_name: str | None = None) -> dict[str, Any]:
    """Return Stage 10 Before/After comparison image URLs and quantitative delta metrics."""
    payload = _build_before_after_payload(plot_name=plot_name)
    save_stage_output("10", SK.BEFORE_AFTER, payload)
    return payload


@router.post("/stage10/before-after")
def post_stage10_before_after(req: BeforeAfterUpdateRequest) -> dict[str, Any]:
    """Update Stage 10 Before/After comparison configuration and recompute delta metrics."""
    raw = {k: v for k, v in req.model_dump().items() if v is not None}
    payload = _build_before_after_payload(plot_name=req.plot_name, overrides=raw)
    save_stage_output("10", SK.BEFORE_AFTER, payload)
    return payload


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
        "models": ["architectural_concept_synthesizer_v7 (内置高分建筑概念渲染兜底引擎)"],
        "mode": "deterministic_concept_synthesis",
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
        ("AIGC 街区微更新示范参考", ROOT_DIR / "assets" / "05_design_inference.png", "/legacy-assets/05_design_inference.png"),
    ]
    if get_active_project_id() == DEFAULT_PROJECT_ID:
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
            rel_url = f"{url_prefix}/{p.name}"
            gallery.append(
                {
                    "id": sidecar.get("id") or p.stem,
                    "title": sidecar.get("title") or p.stem,
                    "style_preset": sidecar.get("style_preset") or "自定义方案",
                    "prompt": sidecar.get("prompt") or "",
                    "engine": sidecar.get("engine") or "deterministic_concept_synthesis",
                    "engine_label": sidecar.get("engine_label") or "内置离线概念合成",
                    "model": sidecar.get("model") or "",
                    "aspect_ratio": sidecar.get("aspect_ratio") or "",
                    "image_size": sidecar.get("image_size") or "",
                    "generation_mode": sidecar.get("generation_mode") or "gis_guided",
                    "control_mode": sidecar.get("control_mode") or "GIS 三维白模约束",
                    "filename": p.name,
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
    configured_provider = str(get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"]) or "auto")
    gemini_ready = is_gemini_image_configured()
    gemini_model = resolve_gemini_image_model(
        get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
    )
    gemini_model_label = get_gemini_model_short_label(gemini_model)

    if configured_provider == "gemini":
        effective = "gemini" if gemini_ready else "offline"
    elif configured_provider == "sd_webui":
        effective = "sd_webui" if sd_info.get("online") else "offline"
    elif configured_provider == "offline":
        effective = "offline"
    else:
        if gemini_ready:
            effective = "gemini"
        elif sd_info.get("online"):
            effective = "sd_webui"
        else:
            effective = "offline"

    label_map = {
        "gemini": f"Google Gemini 云端生图 ({gemini_model_label})",
        "sd_webui": f"本地 Stable Diffusion WebUI ({sd_info.get('url', '127.0.0.1:7860')})",
        "offline": "内置离线概念合成（配置 Gemini 密钥可开启云端写实效果图）",
    }
    return {
        "configured_provider": configured_provider,
        "effective_provider": effective,
        "effective_label": label_map.get(effective, label_map["offline"]),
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
    base_maps, gallery = _scan_aigc_gallery_and_basemaps()
    sd_status = _check_sd_webui_status()
    provider_status = _resolve_image_provider_status(sd_status)
    tp, _ = _resolve_target_plot_and_candidates()

    gis_layers = []
    for k, label, weight in [
        ("boundary", "研究范围红线 (Boundary)", 1.0),
        ("roads", "道路骨架网络 (Roads)", 0.9),
        ("buildings", "建筑肌理轮廓 (Buildings)", 0.85),
        ("plots", "重点更新地块 (Key Plots)", 1.0),
        ("landuse", "用地性质语义 (Landuse)", 0.65),
    ]:
        p = resolve_path(str(GIS_FILES.get(k, "")))
        gis_layers.append(
            {
                "id": k,
                "label": label,
                "default_weight": weight,
                "available": p.exists(),
            }
        )

    from src.engines.white_model_renderer import PRESET_VIEWS

    return {
        "status": "ok",
        "target_plot": tp,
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

    aigc_dir, url_prefix = _aigc_folder()
    uploads_dir = aigc_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fa5-]", "_", Path(req.filename or "site").stem)[:40] or "site"
    out_name = f"ref_{int(time.time() * 1000)}_{stem}.png"
    out_path = uploads_dir / out_name
    img.save(out_path, "PNG")
    rel_url = f"{url_prefix}/uploads/{out_name}"
    return {
        "status": "ok",
        "filename": out_name,
        "file_path": str(out_path),
        "image_url": rel_url,
        "width": img.width,
        "height": img.height,
    }


def _synthesize_conditioning_image(mode: str, view_preset: str, plot_name: str | None, width: int, height: int) -> tuple[Path, dict[str, Any]]:
    """Generate GIS white-model / depth / canny conditioning preview image and save to `output/aigc/previews/`."""
    out_dir = _aigc_folder()[0] / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_mode = re.sub(r"[^a-zA-Z0-9_-]", "_", mode or "white_model")
    out_path = out_dir / f"cn_{safe_mode}_{view_preset}_{width}x{height}.png"

    meta: dict[str, Any] = {
        "mode": mode,
        "view_preset": view_preset,
        "width": width,
        "height": height,
        "engine": "WhiteModelRenderer",
    }

    try:
        if mode in ("depth", "canny", "landuse"):
            from src.engines.gis_raster import (
                _get_boundary_range,
                render_depth_map,
                render_geojson_to_image,
                render_landuse_overlay,
            )

            lng_r, lat_r = _get_boundary_range()
            road_p = str(resolve_path(str(GIS_FILES["roads"])))
            bldg_p = str(resolve_path(str(GIS_FILES["buildings"])))
            lu_p = str(resolve_path(str(GIS_FILES["landuse"])))

            if mode == "depth":
                img = render_depth_map(road_p, bldg_p, width=width, height=height, lng_range=lng_r, lat_range=lat_r, mode="perspective")
                img = img.convert("RGB")
                meta["engine"] = "GIS_DepthMap_Synthesizer"
            elif mode == "landuse":
                img = render_landuse_overlay(lu_p, width=width, height=height, lng_range=lng_r, lat_range=lat_r)
                meta["engine"] = "GIS_Semantic_Segmentation_Overlay"
            else:
                img = render_geojson_to_image(bldg_p, width=width, height=height, lng_range=lng_r, lat_range=lat_r)
                meta["engine"] = "GIS_Canny_Lineart_Synthesizer"
            img.save(out_path, "PNG")
            return out_path, meta

        # Default: 2.5D isometric GIS white model via WhiteModelRenderer
        from src.engines.white_model_renderer import PRESET_VIEWS, WhiteModelRenderer

        renderer = WhiteModelRenderer()
        view = PRESET_VIEWS.get(view_preset, PRESET_VIEWS["birdseye_sw"])
        view = type(view)(
            name=view.name,
            eye_lng=view.eye_lng,
            eye_lat=view.eye_lat,
            eye_alt=view.eye_alt,
            target_lng=view.target_lng,
            target_lat=view.target_lat,
            fov=view.fov,
            width=width,
            height=height,
        )
        hl_plots = [plot_name] if plot_name else None
        renderer.render_view(view, str(out_path), highlight_plots=hl_plots, outline_only=False)
        meta["buildings_count"] = len(renderer.buildings)
        meta["plots_count"] = len(renderer.plots)
        return out_path, meta
    except Exception as exc:
        from PIL import Image, ImageDraw

        logger.warning("WhiteModelRenderer fallback canvas used: %s", exc)
        img = Image.new("RGB", (width, height), (28, 38, 56))
        draw = ImageDraw.Draw(img)
        for gx in range(0, width, 48):
            draw.line([(gx, 0), (gx, height)], fill=(45, 62, 88), width=1)
        for gy in range(0, height, 48):
            draw.line([(0, gy), (width, gy)], fill=(45, 62, 88), width=1)
        draw.rectangle([width // 6, height // 5, width * 5 // 6, height * 4 // 5], outline=(96, 165, 250), width=3)
        img.save(out_path, "PNG")
        meta["engine"] = "Fallback_Vector_Grid"
        return out_path, meta


@router.post("/stage15/depth-preview")
def post_stage15_depth_preview(req: Stage15DepthPreviewRequest) -> dict[str, Any]:
    """Generate GIS white-model / depth / canny conditioning preview image and return URL + metadata."""
    eff_mode = req.control_mode or req.mode or "white_model"
    if eff_mode == "normal":
        eff_mode = "white_model"
    eff_plot = req.plot_name or req.target_plot_name
    out_path, meta = _synthesize_conditioning_image(
        mode=eff_mode,
        view_preset=req.view_preset,
        plot_name=eff_plot,
        width=req.width,
        height=req.height,
    )
    rel_url = f"{_aigc_folder()[1]}/previews/{out_path.name}"
    return {
        "status": "ok",
        "image_url": rel_url,
        "preview_url": rel_url,
        "file_path": str(out_path),
        "output_path": str(out_path),
        "bldg_count": meta.get("buildings_count"),
        "metadata": meta,
    }


@router.post("/stage15/polish-prompt")
def post_stage15_polish_prompt(req: Stage15PolishPromptRequest) -> dict[str, Any]:
    """Polish user planning description into bilingual architectural prompt + negative prompt."""
    tp, _ = _resolve_target_plot_and_candidates()
    tp_name = req.target_plot_name or tp.get("name", "长春水产大市场")
    site_city = get_site_city() or "长春市"
    site_name = get_site_name() or "伪满皇宫周边街区"

    raw_desc = (req.description or req.scene_description or req.raw_prompt or "").strip()
    if not raw_desc:
        raw_desc = (
            f"{site_city}{site_name}靶向地块【{tp_name}】城市微更新，保留大跨度工业桁架与红砖立面肌理，"
            f"植入新中式文旅客厅、首层活力便民市集与滨水海绵生态慢行绿道。"
        )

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

    # Attempt live LLM refinement if online
    prompt_en = deterministic_en
    try:
        llm_res = call_llm_engine(
            prompt=(
                f"请将以下建筑与空间画面描述润色为简洁的英文视觉正向提示词（以 masterpiece, best quality 开头，聚焦材质、构图与光影，不要塞入容积率等数值）：\n"
                f"画面：{raw_desc}\n表现风格：{style_names}"
            ),
            system_prompt="你是专业建筑可视化提示词工程师，只输出英文视觉正向提示词。",
            model=req.model,
        )
        if not _is_llm_error_or_generic_demo(llm_res) and len(llm_res.strip()) > 40:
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


def _render_architectural_concept_fallback(
    req: Stage15RenderRequest,
    tp: dict[str, Any],
    output_path: Path,
) -> Path:
    """Deterministic high-res architectural concept synthesis when local SD WebUI (:7860) is offline."""
    from PIL import Image, ImageDraw, ImageEnhance

    w, h = max(512, req.width), max(384, req.height)
    eff_style = (req.style_preset or "").strip() or (req.strategy_style or "").strip() or "自定义方案"
    eff_cn = req.control_mode or req.controlnet_type or "depth"
    site_city = str(get_site_city() or "")
    site_name = str(get_site_name() or "")
    is_changchun = (not site_city and not site_name) or ("长春" in site_city) or ("伪满" in site_name)

    base_candidates = []
    if req.refine_source_path and Path(req.refine_source_path).exists():
        base_candidates.append(Path(req.refine_source_path))
    if req.base_image_path and Path(req.base_image_path).exists():
        base_candidates.append(Path(req.base_image_path))
    for extra_p in req.reference_image_paths:
        if extra_p and Path(extra_p).exists():
            base_candidates.append(Path(extra_p))
    if is_changchun:
        base_candidates.extend(
            [
                ROOT_DIR / "assets" / "05_design_inference.png",
                ROOT_DIR / "static" / "research_scope_2d.png",
            ]
        )

    base_img: Image.Image | None = None
    for cand in base_candidates:
        if cand.exists():
            try:
                with Image.open(cand) as im:
                    base_img = im.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
                break
            except Exception:
                continue

    if base_img is None:
        white_path, _ = _synthesize_conditioning_image("white_model", "birdseye_sw", tp.get("name"), w, h)
        with Image.open(white_path) as im:
            base_img = im.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)

    # Apply subtle style color-grading according to chosen renewal strategy style
    tint_map = {
        "历史街区修缮": (215, 165, 115),
        "现代商业活力街区": (235, 140, 110),
        "生态海绵绿轴": (110, 200, 145),
        "工业遗产文创园": (210, 135, 95),
        "混合TOD社区": (125, 175, 230),
        "寒地全季漫步街区": (235, 185, 120),
    }
    tint_rgb = tint_map.get(eff_style, (200, 170, 130))
    overlay = Image.new("RGB", (w, h), tint_rgb)
    blended = Image.blend(base_img, overlay, alpha=0.14)
    blended = ImageEnhance.Contrast(blended).enhance(1.08)
    blended = ImageEnhance.Color(blended).enhance(1.12)

    # Draw subtle architectural specification badge at bottom
    draw = ImageDraw.Draw(blended)
    banner_h = 54
    draw.rectangle([0, h - banner_h, w, h], fill=(15, 23, 42))
    draw.rectangle([0, h - banner_h, w, h - banner_h + 3], fill=(56, 189, 248))
    label_text = (
        f"UltimateDESIGN v7.1 Spatial AIGC | Plot: {tp.get('name', 'Target Plot')} | "
        f"Style: {eff_style} | ControlNet: {eff_cn} (w={req.controlnet_weight})"
    )
    draw.text((18, h - banner_h + 18), label_text[:110], fill=(226, 232, 240))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    blended.save(output_path, "PNG")
    return output_path


@router.post("/stage15/render")
def post_stage15_render(req: Stage15RenderRequest) -> dict[str, Any]:
    """Submit an async job via JobManager calling `stable_diffusion_engine` with deterministic architectural synthesis fallback."""
    tp, _ = _resolve_target_plot_and_candidates()
    if req.target_plot_name:
        tp = {**tp, "name": req.target_plot_name}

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
    filename = f"aigc_{seed_val}_{int(time.time())}.png"
    output_path = aigc_dir / filename
    image_url = f"{url_prefix}/{filename}"

    # Pre-create fallback artifact synchronously so immediate file checks or gallery reads always succeed,
    # while the background job either overwrites with live SD WebUI output or finalizes the high-res synthesis.
    _render_architectural_concept_fallback(req, tp, output_path)
    save_stage_output("15", SK.AIGC_IMAGE, str(output_path))
    save_stage_output("15", "sd_result_path", str(output_path))
    save_stage_output("15", SK.AIGC_PROMPT, req.prompt)
    save_stage_output("15", SK.AIGC_SEED, seed_val)

    def _write_sidecar_meta(engine_code: str, engine_label: str, extra: dict[str, Any] | None = None) -> None:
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
            output_path.with_suffix(".json").write_text(
                json.dumps(meta_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    _write_sidecar_meta("deterministic_concept_synthesis", "内置离线概念合成")

    def _aigc_worker(ctx: JobContext) -> dict[str, Any]:
        ctx.update(progress=15, message="正在准备地块空间底图与规划控制约束...", log="加载靶向地块边界与建筑白模")
        sd_status = _check_sd_webui_status()
        prompt_text = req.prompt or f"{tp.get('name')} {eff_style} 城市更新建筑效果图，温暖光影，写实摄影"
        neg_text = req.negative_prompt or "low quality, blurry, watermark, distorted"

        requested_provider = (req.provider or "auto").strip().lower()
        if requested_provider == "auto":
            requested_provider = str(
                get_effective_setting("IMAGE_PROVIDER", DEFAULT_SETTINGS["IMAGE_PROVIDER"]) or "auto"
            ).strip().lower()

        use_gemini = (
            requested_provider == "gemini"
            or (requested_provider == "auto" and is_gemini_image_configured())
        )
        use_sd = (
            requested_provider == "sd_webui"
            or (requested_provider == "auto" and not use_gemini and sd_status["online"])
        )

        fallback_warning = ""
        fallback_code = ""
        fallback_status: int | None = None
        fallback_details: dict[str, Any] = {}

        if use_gemini:
            eff_gemini_model = resolve_gemini_image_model(
                req.gemini_model
                or get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
            )
            model_short = get_gemini_model_short_label(eff_gemini_model)
            try:
                ref_img_paths: list[Path] = []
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
                        gen_mode = "text_only"
                elif gen_mode != "text_only":
                    if req.base_image_path and Path(req.base_image_path).exists():
                        _push_ref(req.base_image_path)
                    else:
                        cn_mode = "white_model" if eff_cn == "normal" else eff_cn
                        gis_ref, _ = _synthesize_conditioning_image(
                            cn_mode, "birdseye_sw", tp.get("name"), req.width, req.height
                        )
                        _push_ref(gis_ref)
                    for extra_p in req.reference_image_paths:
                        _push_ref(extra_p)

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
                _write_sidecar_meta(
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
                    "engine": "gemini",
                    "engine_label": model_short,
                    "model": gem_res.model,
                    "interaction_id": gem_res.interaction_id,
                    "charged_yuan": charged_yuan,
                    "balance_yuan": balance_yuan,
                }
            except GeminiImageError as gem_exc:
                fallback_warning = str(gem_exc)
                fallback_code = str(gem_exc.code or "gemini_error")
                fallback_status = gem_exc.status_code
                fallback_details = dict(getattr(gem_exc, "details", {}) or {})
                ctx.log(f"Gemini 云端生图自动降级至离线概念合成：{gem_exc}")
            except Exception as gem_exc:
                fallback_warning = f"Gemini 调用异常：{gem_exc}"
                fallback_code = "gemini_error"
                ctx.log(f"Gemini 云端生图异常降级：{gem_exc}")

        if use_sd and sd_status["online"]:
            try:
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
                        cn_mode = "white_model" if eff_cn == "normal" else eff_cn
                        first_ref = next((Path(p) for p in req.reference_image_paths if p and Path(p).exists()), None)
                        cond_path = (
                            Path(req.base_image_path)
                            if req.base_image_path and Path(req.base_image_path).exists()
                            else first_ref
                            if first_ref is not None
                            else _synthesize_conditioning_image(cn_mode, "birdseye_sw", tp.get("name"), req.width, req.height)[0]
                        )
                        with Image.open(cond_path) as cond_img:
                            cn_mod = "canny" if eff_cn == "canny" else "depth"
                            pipe.add_controlnet(cond_img.convert("RGB"), module=cn_mod, model=f"control_v11p_sd15_{cn_mod}", weight=req.controlnet_weight)
                except Exception as cn_exc:
                    ctx.log(f"ControlNet 预处理跳过，继续基础生图: {cn_exc}")
                sd_res = pipe.run()
                if sd_res.images:
                    sd_res.images[0].save(output_path, "PNG")
                    _write_sidecar_meta("sd_webui_live", "本地 SD WebUI")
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
                        "engine": "sd_webui_live",
                        "engine_label": "本地 SD WebUI",
                    }
            except Exception as exc:
                fallback_warning = f"本地 SD WebUI 调用失败：{exc}"
                if not fallback_code:
                    fallback_code = "sd_error"
                ctx.log(f"SD WebUI 调用降级至内置高分概念合成引擎: {exc}")

        ctx.update(progress=65, message="正在运行内置离线规划概念合成引擎...", log="合成三维白模、风格色彩分级与控规图签")
        _render_architectural_concept_fallback(req, tp, output_path)
        save_stage_output("15", SK.AIGC_IMAGE, str(output_path))
        save_stage_output("15", "sd_result_path", str(output_path))
        offline_label = "内置离线概念合成（云端降级）" if fallback_warning else "内置离线概念合成"
        fallback_meta: dict[str, Any] = {}
        if fallback_warning:
            fallback_meta["fallback_reason"] = fallback_warning
        if fallback_code:
            fallback_meta["fallback_code"] = fallback_code
        if fallback_status is not None:
            fallback_meta["fallback_status"] = fallback_status
        if fallback_details:
            fallback_meta["fallback_details"] = fallback_details
        _write_sidecar_meta(
            "deterministic_concept_synthesis",
            offline_label,
            fallback_meta or None,
        )
        done_msg = (
            f"已使用离线概念合成出图（提示：{fallback_warning}）"
            if fallback_warning
            else "离线规划概念方案合成完成"
        )
        ctx.update(
            progress=100,
            message=done_msg,
            log=f"成果已存盘: {output_path}",
            output_path=str(output_path),
        )
        return {
            "output_path": str(output_path),
            "image_url": image_url,
            "seed": seed_val,
            "engine": "deterministic_concept_synthesis",
            "engine_label": offline_label,
            "fallback_reason": fallback_warning,
            "fallback_code": fallback_code,
            "fallback_status": fallback_status,
            "fallback_details": fallback_details,
        }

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
