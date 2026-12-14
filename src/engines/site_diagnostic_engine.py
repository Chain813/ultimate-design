"""Diagnostic engine: plot-level metrics and policy-matrix generation.

Usage:
    from src.engines.site_diagnostic_engine import get_plot_diagnostics, generate_policy_matrix
"""

import json
import logging
import math
from typing import Any

import numpy as np
import pandas as pd
import pyproj
from shapely.geometry import shape

from src.config import DATA_FILES, SHP_FILES
from src.config.runtime import resolve_path
from src.config.site import get_default_plot_name, get_site_config, uses_demo_site
from src.core.runtime_adapter import DEFAULT_PROJECT_ID, cache_data, get_active_project_id

logger = logging.getLogger("ultimateDESIGN")


def metric(*values):
    """First finite value, preserving zero."""
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        try:
            n = float(value)
        except (ValueError, TypeError, OverflowError):
            continue
        if math.isfinite(n):
            return n
    return None


def _measured_mpi(area_ha, poi_count, gvi):
    if None in (area_ha, poi_count, gvi) or area_ha <= 0:
        return None
    return round(40 * min(1, area_ha / 15) + 30 * min(1, poi_count / 20) + 30 * (1 - gvi / 100), 1)


def _compute_geodesic_area_m2(geom_dict: dict[str, Any]) -> float:
    """Dynamically compute geodesic polygon area in m2 using pyproj.Geod(ellps='WGS84')."""
    try:
        geom = shape(geom_dict)
        if geom.is_empty:
            return 0.0
        geod = pyproj.Geod(ellps="WGS84")
        area_val, _ = geod.geometry_area_perimeter(geom)
        return abs(float(area_val))
    except Exception:
        return 0.0


# ═══════════════════════════════════════════
# Cached heavy data loaders
# ═══════════════════════════════════════════

@cache_data(ttl=3600, max_entries=20)
def _load_spatial_merge() -> pd.DataFrame:
    """Cache the expensive Excel + CSV merge used for GVI/SVF metrics."""
    try:
        df_pts = pd.read_excel(str(DATA_FILES["points"]))
        df_gvi = pd.read_csv(str(DATA_FILES["gvi"]))
        if "Folder" in df_gvi.columns:
            df_gvi["ID"] = df_gvi["Folder"].str.replace("Point_", "").astype(int)
            df_gvi = df_gvi.groupby("ID").mean(numeric_only=True).reset_index()
        return pd.merge(df_pts, df_gvi, on="ID", how="inner")
    except Exception:
        logger.warning("Spatial data unavailable for plot diagnostics", exc_info=True)
        return pd.DataFrame()


@cache_data(ttl=3600, max_entries=20)
def _load_nlp_data() -> pd.DataFrame:
    """Cache NLP sentiment CSV."""
    try:
        return pd.read_csv(str(DATA_FILES["nlp"]), encoding="utf-8-sig")
    except Exception:
        logger.warning("NLP data unavailable for plot diagnostics", exc_info=True)
        return pd.DataFrame()


_OBS = {"gvi_mean": "gvi", "svf_mean": "svf", "poi_count": "poi", "clutter_mean": "clutter",
        "enclosure_mean": "enclosure", "sentiment_mean": "sentiment"}


def _candidate(p, i):
    d = {**p, **(p.get("properties") or {})}
    area = metric(d.get("area_ha"))
    if area is None:
        sqm = metric(d.get("Shape_Area"), d.get("area_m2"))
        if not sqm and d.get("geometry"):
            sqm = _compute_geodesic_area_m2(d["geometry"])
        area = sqm / 10000 if sqm else None
    obs = {k: metric(d.get(k), d.get(v)) for k, v in _OBS.items()}
    mpi = _measured_mpi(area, obs["poi_count"], obs["gvi_mean"])
    return {**obs, "area_ha": area, "plot_id": d.get("plot_id", d.get("OBJECTID", i)),
            "name": d.get("name") or d.get("Name") or f"地块_{i}",
            "mpi_score": metric(d.get("mpi_score"), d.get("mpi"), mpi)}


def get_plot_diagnostics() -> list[dict]:
    if uses_demo_site():
        return _demo_plot_diagnostics()
    cfg = get_site_config()
    plots = cfg.get("candidate_plots") or cfg.get("plots")
    if plots:
        return [_candidate(p, i) for i, p in enumerate(plots, 1) if isinstance(p, dict)]
    pid = get_active_project_id()
    if pid == DEFAULT_PROJECT_ID:
        return []
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if pid not in {p["project_id"] for p in engine.list_projects()}:
        return []
    return engine.get_plot_observations(pid)


def resolve_project_plot(plot_name=None, plot_id=None):
    """Resolve measured data and locked inputs from the same workspace and parcel."""
    from src.workflow.stage_data_bus import get_stage_bus

    bus = get_stage_bus()
    candidates = [dict(d) for d in get_plot_diagnostics()]
    ranking = bus.get("05_mpi_ranking")
    for r in ranking if isinstance(ranking, list) else []:
        if isinstance(r, dict):
            for d in candidates:
                if r.get("name", r.get("地块名称")) == d["name"] and not d.get("missing_layers"):
                    d["mpi_score"] = metric(r.get("mpi_score"), r.get("MPI 得分"), d.get("mpi_score"))

    def match(d):
        return (plot_id is None or str(d.get("plot_id")) == str(plot_id)) and (not plot_name or d["name"] == plot_name)

    locked = next((v for v in (bus.get(f"{i}_target_plot") for i in ("04", "05", "07"))
                   if isinstance(v, dict) and v.get("name") and match(v)), {})
    plot_name = plot_name or locked.get("name")
    plot_id = plot_id if plot_id is not None else locked.get("plot_id")
    found = max(filter(match, candidates), key=lambda d: metric(d.get("mpi_score"), -1), default={})
    tp = {**found, **locked}
    tp["name"] = tp.get("name") or plot_name or get_default_plot_name()
    tp.setdefault("plot_id", plot_id)
    tp["area_ha"] = metric(tp.get("area_ha"), tp.get("area"))
    missing = found.get("missing_layers", tp.get("missing_layers"))
    tp["mpi"] = tp["mpi_score"] = None if missing else metric(tp.get("mpi"), tp.get("mpi_score"))
    nested = locked.get("metrics") or {}
    for k, alias in _OBS.items():
        tp[k] = metric(locked.get(k), nested.get(alias), found.get(k))
    limits = get_site_config().get("regulatory_limits") or {}
    for k, field in (("far_max", "far_max"), ("height_max", "general_zone_height_limit_m"),
                     ("core_height_max", "core_zone_height_limit_m"), ("density_max", "building_density_max_pct"),
                     ("green_min", "green_ratio_min_pct")):
        value = metric(tp.get(k), limits.get(field))
        if value is not None:
            tp[k] = value
    return tp, candidates


@cache_data(ttl=600)
def _demo_plot_diagnostics() -> list:
    """Only the explicitly selected demonstration project uses the bundled tables."""
    plots_path = resolve_path(str(SHP_FILES["plots"]))
    if not plots_path.is_file():
        return []
    try:
        geo = json.loads(plots_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    features = geo.get("features", [])
    df_nlp = _load_nlp_data()
    global_sentiment = None
    if not df_nlp.empty and "Score" in df_nlp.columns:
        global_sentiment = metric(df_nlp["Score"].mean())
    try:
        from src.engines.spatial_engine import get_merged_poi_data
        df_poi = get_merged_poi_data()
    except Exception:
        df_poi = pd.DataFrame()

    df_spatial = _load_spatial_merge()

    poi_coords = None
    if not df_poi.empty and "Lng" in df_poi.columns:
        poi_coords = (df_poi["Lng"].values, df_poi["Lat"].values)

    sp_coords = None
    sp_cols = {}
    if not df_spatial.empty and "Lng" in df_spatial.columns:
        sp_coords = (df_spatial["Lng"].values, df_spatial["Lat"].values)
        for col in ("GVI", "SVF", "Enclosure", "Clutter"):
            if col in df_spatial.columns:
                sp_cols[col] = df_spatial[col].values

    results = []
    for idx, feat in enumerate(features):
        props = feat.get("properties") or {}
        name = props.get("name") or props.get("Name") or props.get("NAME") or f"地块_{props.get('OBJECTID', idx + 1)}"

        raw_area = props.get("Shape_Area") or props.get("area_sqm") or props.get("area_m2") or 0
        try:
            area_sqm = float(raw_area)
        except (ValueError, TypeError):
            area_sqm = 0.0

        geom_dict = feat.get("geometry")
        if area_sqm <= 0 and geom_dict:
            area_sqm = _compute_geodesic_area_m2(geom_dict)
        if area_sqm <= 0 and props.get("area_ha"):
            try:
                area_sqm = float(props["area_ha"]) * 10000.0
            except (ValueError, TypeError):
                pass

        # Safely extract bounding box (min_lon, max_lon, min_lat, max_lat) for both Polygon and MultiPolygon
        bbox = (0.0, 0.0, 0.0, 0.0)
        if geom_dict:
            try:
                geom_obj = shape(geom_dict)
                minx, miny, maxx, maxy = geom_obj.bounds
                bbox = (float(minx), float(maxx), float(miny), float(maxy))
            except Exception:
                pass

        poi_count = _count_in_bbox_vec(poi_coords, bbox)
        gvi_mean, svf_mean, enc_mean, clu_mean = _spatial_means_in_bbox_vec(sp_coords, sp_cols, bbox)

        if poi_coords is None or poi_count == 0:
            poi_count = metric(props.get("poi"), props.get("poi_count"), poi_count if poi_coords else None)
        gvi_mean = metric(gvi_mean, props.get("gvi"), props.get("gvi_mean"))
        svf_mean = metric(svf_mean, props.get("svf"), props.get("svf_mean"))
        mpi = _measured_mpi(area_sqm / 10000, poi_count, gvi_mean)

        results.append({
            "plot_id": props.get("OBJECTID", idx + 1),
            "name": str(name),
            "area_ha": round(area_sqm / 10000.0, 2),
            "gvi_mean": gvi_mean,
            "svf_mean": svf_mean,
            "enclosure_mean": enc_mean,
            "clutter_mean": clu_mean,
            "poi_count": poi_count,
            "sentiment_mean": global_sentiment,
            "mpi_score": mpi,
        })

    return results


get_plot_diagnostics.clear = _demo_plot_diagnostics.clear


def _count_in_bbox_vec(coords_tuple, bbox):
    """Vectorized point-in-bbox count using pre-extracted numpy arrays."""
    if coords_tuple is None:
        return 0
    lngs, lats = coords_tuple
    mask = (lngs >= bbox[0]) & (lngs <= bbox[1]) & (lats >= bbox[2]) & (lats <= bbox[3])
    return int(np.count_nonzero(mask))


def _spatial_means_in_bbox_vec(coords_tuple, col_arrays, bbox):
    """Vectorized spatial metric means using pre-extracted numpy arrays."""
    if coords_tuple is None:
        return (None,) * 4
    lngs, lats = coords_tuple
    mask = (lngs >= bbox[0]) & (lngs <= bbox[1]) & (lats >= bbox[2]) & (lats <= bbox[3])
    if not np.any(mask):
        return (None,) * 4
    return tuple(metric(col_arrays[k][mask].mean()) if k in col_arrays else None
                 for k in ("GVI", "SVF", "Enclosure", "Clutter"))


# ═══════════════════════════════════════════
# Policy compliance matrix
# ═══════════════════════════════════════════

@cache_data(ttl=1800, show_spinner=False)
def generate_policy_matrix(proposal: str) -> list:
    """Retrieve relevant policy clauses and annotate compliance.

    Returns list[dict] with: clause, source, relevance_score, compliance_note.
    """
    from src.engines.rag_engine import retrieve_rag_context
    best_chunks = retrieve_rag_context(proposal, top_k=8)
    top_clauses = []
    for score, content, source in best_chunks:
        top_clauses.append({
            "clause": content[:300],
            "source": source,
            "relevance_score": score,
        })

    try:
        from src.engines.llm_engine import call_llm_engine
        from src.utils.llm_json_parser import parse_llm_json

        clauses_input = []
        for i, c in enumerate(top_clauses):
            clauses_input.append(f"[{i}] 条款内容: {c['clause']}")
        clauses_text = "\n".join(clauses_input)

        prompt = f"""
        你是一位专业的城市规划法规审计师。请评估以下“规划设计方案”对“法规条例”的合规性。
        
        规划设计方案：
        {proposal}
        
        法规条例列表：
        {clauses_text}
        
        请对每个法规条文进行合规研判，判断方案是否合规，并给出具体理由和改进建议。
        请严格仅返回 JSON 数组格式，不要包含任何 markdown 块或多余文字：
        [
            {{
                "id": 0,
                "status": "合规 / 存在风险 / 违规 / 不适用",
                "note": "对合规情况的详细解读，如果是违规或风险，提出针对性建议"
            }},
            ...
        ]
        """
        resp = call_llm_engine(prompt=prompt, system_prompt="你是一位客观的城市规划法规审计师。", model="deepseek-v4-pro")
        parsed = parse_llm_json(resp, fallback=None)
        if parsed and isinstance(parsed, list) and len(parsed) == len(top_clauses):
            for item in parsed:
                idx = item.get("id")
                if idx is not None and 0 <= idx < len(top_clauses):
                    status = item.get("status", "📋 参考")
                    note = item.get("note", "")
                    top_clauses[idx]["compliance_note"] = f"{status} — {note}"
            return top_clauses
    except Exception:
        pass

    for clause in top_clauses:
        text = clause["clause"]
        if any(kw in text for kw in ("禁止", "不得", "严格控制")):
            clause["compliance_note"] = "⚠️ 约束性条款 — 需核查合规"
        elif any(kw in text for kw in ("鼓励", "支持")):
            clause["compliance_note"] = "✅ 支持性条款 — 可引用"
        else:
            clause["compliance_note"] = "📋 参考性条款"

    return top_clauses
