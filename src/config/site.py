"""Geographic site configurations loader — 从 project.yaml 和 config.yaml 读取

读取优先级: config/project.yaml > config/config.yaml > 空字符串/零值
project.yaml 由项目配置 UI 面板自动生成，config.yaml 由开发者维护。

Usage:
    from src.config.site import (
        get_site_config, get_site_name, get_site_city,
        get_site_center, get_map_viewport, get_local_crs,
        get_landmarks, get_project_info, get_institution_info,
        get_author_info,
    )
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

import yaml

from src.config.loader import load_global_config
from src.core.runtime_adapter import DEFAULT_PROJECT_ID, get_active_project_id, get_state

logger = logging.getLogger("ultimateDESIGN")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROJECT_YAML = PROJECT_ROOT / "config" / "project.yaml"


def _load_project_yaml() -> dict:
    """加载 config/project.yaml"""
    if not PROJECT_YAML.exists():
        return {}
    try:
        with open(PROJECT_YAML, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        logger.warning("Failed to load project.yaml", exc_info=True)
        return {}


# project.yaml (新) → config.yaml (旧) 键名映射
_KEY_MAP = {
    "name": "site_name",
    "city": "city_name",
    "district": "district_name",
    "description": "description",
    "center": "map.center",
    "viewport": "map",  # viewport 字段 map 到 config.yaml 的 map 段
    "landmarks": "landmarks",
    "area_ha": None,  # config.yaml 无对应字段
    "adjacent_features": "adjacent_features",
    "policies": "policies",
}

def _load_custom_site_json() -> dict:
    """加载当前激活的自定义场地配置（runtime_state/session_state > config/custom_site.json）。"""
    pid = get_active_project_id()
    cs = get_state("custom_site_context")
    if isinstance(cs, dict) and cs and cs.get("project_id", pid) == pid:
        return cs
    if pid != DEFAULT_PROJECT_ID:
        # A new desktop workspace is intentionally empty until its own data is loaded.
        return {"project_id": pid}
    custom_path = PROJECT_ROOT / "config" / "custom_site.json"
    if custom_path.exists():
        try:
            import json
            with open(custom_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data and isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def _get_merged(key: str, default=None):
    """custom_site.json/session 优先，其次 project.yaml，最后回退到 config.yaml"""
    cs = _load_custom_site_json()
    if cs:
        # Never merge a partial custom site with a different project's template.
        value = _nested_get(cs, key)
        if value is None and (alias := _KEY_MAP.get(key)):
            value = _nested_get(cs, alias)
        return value if value is not None else default

    py = _load_project_yaml()
    if key in ("project", "institution", "author"):
        val = py.get(key)
        if val and isinstance(val, dict):
            return val
        return {}

    site_py = py.get("site", {})
    site_cfg = load_global_config().get("site", {})

    # 尝试从 project.yaml → site 获取
    result = _nested_get(site_py, key)
    if result is not None:
        return result

    # 回退 config.yaml — 需要键名映射
    cfg_key = _KEY_MAP.get(key, key)
    if cfg_key:
        result = _nested_get(site_cfg, cfg_key)
        if result is not None:
            return result
    return default


def _nested_get(d: dict, key: str):
    """支持嵌套键如 'map.center'，空值视为未设置"""
    keys = key.split(".")
    for k in keys:
        if isinstance(d, dict):
            d = d.get(k)
        else:
            return None
    # 空字符串、空列表、空字典、0 都视为有效值（仅 None 视为未设置）
    if d is None:
        return None
    if isinstance(d, str) and d.strip() == "":
        return None
    if isinstance(d, (list, dict)) and len(d) == 0:
        return None
    return d


# ═══════════════════════════════════════════════════════════════
# 项目/机构/作者（来自 project.yaml）
# ═══════════════════════════════════════════════════════════════

def get_project_info() -> dict:
    """返回 {'name': str, 'subtitle': str}"""
    return _get_merged("project") or {}

def get_institution_info() -> dict:
    """返回 {'name': str, 'department': str}"""
    return _get_merged("institution") or {}

def get_author_info() -> dict:
    """返回 {'name': str, 'id': str}"""
    return _get_merged("author") or {}


# ═══════════════════════════════════════════════════════════════
# 场地信息（custom_site > project.yaml > config.yaml > fallback）
# ═══════════════════════════════════════════════════════════════

def get_site_config() -> dict:
    """返回合并后的 site 配置"""
    cs = _load_custom_site_json()
    if cs:
        return dict(cs)
    site_cfg = load_global_config().get("site", {})
    py = _load_project_yaml().get("site", {})
    merged = dict(site_cfg)
    # project.yaml 的值覆盖 config.yaml
    for k, v in py.items():
        if v not in (None, "", [], {}):
            merged[k] = v
    return merged

def get_site_name() -> str:
    return _get_merged("name") or ""

def uses_demo_site() -> bool:
    """Only the explicit demo workspace can read bundled teaching data."""
    return get_active_project_id() == DEFAULT_PROJECT_ID and not _load_custom_site_json()


def geographic_extent(value) -> list[float] | None:
    """Validate WGS84 [west, south, east, north] without moving or swapping coordinates."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        w, s, e, n = (float(v) for v in value)
    except (TypeError, ValueError, OverflowError):
        return None
    return [w, s, e, n] if -180 <= w < e <= 180 and -90 <= s < n <= 90 else None


def geographic_center(value) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        x, y = (float(v) for v in value)
    except (TypeError, ValueError, OverflowError):
        return None
    return [x, y] if -180 <= x <= 180 and -90 <= y <= 90 else None


def get_site_fallback_bbox(half_span_deg: float = 0.01) -> list[float]:
    """A viewport is not a survey boundary. Never synthesize one for an unlocated project."""
    vp = get_map_viewport()
    if vp.get("bbox"):
        return list(vp["bbox"])
    if not vp["has_location"] or not math.isfinite(half_span_deg) or half_span_deg <= 0:
        return []
    lon, lat = vp["center"]
    return [max(-180, lon - half_span_deg), max(-90, lat - half_span_deg),
            min(180, lon + half_span_deg), min(90, lat + half_span_deg)]


def get_default_plot_name(suffix: str = "重点更新地块") -> str:
    """Neutral fallback target-plot label derived from the active site (never a hard-coded real place)."""
    nm = get_site_name()
    return f"{nm}{suffix}" if nm else suffix

def get_site_city() -> str:
    return _get_merged("city") or ""

def get_site_district() -> str:
    return _get_merged("district") or ""

def get_site_center() -> list[float]:
    return get_map_viewport()["center"]


def get_map_viewport() -> dict:
    """Use one project's extent and camera, preserving zero pitch/bearing and valid (0, 0)."""
    cfg = get_site_config()
    viewport = cfg.get("viewport") or {}
    map_cfg = cfg.get("map") or {}
    vp = {**(map_cfg if isinstance(map_cfg, dict) else {}),
          **(viewport if isinstance(viewport, dict) else {})}
    bbox = geographic_extent(cfg.get("bbox")) or geographic_extent(vp.get("bbox"))
    center = geographic_center(cfg.get("center")) or geographic_center(vp.get("center"))
    if not center and bbox:
        center = [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2]

    def number(key, default):
        try:
            value = float(vp.get(key, default))
            return value if math.isfinite(value) else default
        except (TypeError, ValueError, OverflowError):
            return default

    return {
        "bbox": bbox, "has_location": center is not None,
        "center": center or [0.0, 0.0],
        "zoom": number("zoom", 14.0 if center else 1.0),
        "pitch": number("pitch", 65.0), "bearing": number("bearing", 30.0),
        "min_zoom": number("min_zoom", 10.0 if center else 0.0), "max_zoom": number("max_zoom", 18.0),
    }


def get_local_crs() -> str:
    if value := _get_merged("local_crs"):
        return str(value)
    vp = get_map_viewport()
    lon, lat = vp["center"]
    if not vp["has_location"] or not -80 <= lat <= 84:
        return "EPSG:4326"
    zone = max(1, min(60, int((lon + 180) // 6) + 1))
    return f"EPSG:{(32600 if lat >= 0 else 32700) + zone}"


def get_landmarks() -> list[dict]:
    return _get_merged("landmarks") or []


def get_site_desc() -> str:
    return _get_merged("description") or ""


def get_site_adjacent() -> str:
    return _get_merged("adjacent_features") or ""


def get_site_policies() -> list[str]:
    return _get_merged("policies") or []


def load_custom_site(config_path: str | Path | None = None) -> dict | None:
    """Load custom site context JSON configuration when present."""
    import json

    path = Path(config_path) if config_path else (PROJECT_ROOT / "config" / "custom_site.json")
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("Failed to load custom site from %s: %s", path, exc)
        return None


def get_active_candidate_plots() -> list[dict]:
    """Return candidate plots for the active site (custom site state/JSON or base GIS)."""
    import json

    custom_site = get_state("custom_site_context") or load_custom_site()
    if isinstance(custom_site, dict) and (custom_site.get("plots") or custom_site.get("candidate_plots")):
        return list(custom_site.get("plots") or custom_site.get("candidate_plots") or [])

    try:
        from src.config.paths import SHP_FILES

        p_path = SHP_FILES.get("plots")
        if p_path and Path(p_path).exists():
            with open(p_path, "r", encoding="utf-8") as f:
                geo = json.load(f)
            plots = []
            for idx, feat in enumerate(geo.get("features", [])):
                props = feat.get("properties", {})
                name = props.get("name") or props.get("Name") or f"地块_{idx + 1}"
                sqm = props.get("Shape_Area") or 35000.0
                plots.append({
                    "name": name,
                    "area_ha": round(float(sqm) / 10000.0, 2),
                    "land_use": props.get("land_use") or props.get("Type") or props.get("type") or "商业用地",
                    "poi": int(props.get("poi") or props.get("poi_count", 20)),
                    "gvi": float(props.get("gvi") or props.get("gvi_mean", 15.0)),
                    "svf": float(props.get("svf") or props.get("svf_mean", 0.55)),
                })
            if plots:
                return plots
    except Exception as exc:
        logger.debug("Failed to read base GIS key plots: %s", exc)

    return [
        {"name": "中心商业更新地块", "area_ha": 3.8, "land_use": "商业用地", "poi": 25, "gvi": 12.0, "svf": 0.58},
        {"name": "老旧生活居住组团", "area_ha": 5.2, "land_use": "居住用地", "poi": 12, "gvi": 18.0, "svf": 0.45},
        {"name": "工业遗存改造示范区", "area_ha": 6.5, "land_use": "工业/仓储用地", "poi": 8, "gvi": 8.5, "svf": 0.65},
    ]
