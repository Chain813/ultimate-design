"""Workbench 01 Diagnosis, MVT Vector Tiles, Binary Buffers, AHP-MPI, Spatial Syntax, and DataV router (Stage 04, 05, 14)."""

from __future__ import annotations

from contextlib import contextmanager
import json
import logging
import math
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Response, UploadFile

from desktop.backend.deps import sse_response, verify_session_token
from desktop.backend.project_layer_settings import LayerConflict, _active_dir
from src.config.site import get_site_city, get_site_name
from src.core.plot_observations import AmbiguousPlotID
from src.core.runtime_adapter import get_active_project_id
from src.engines.context_adaptive_engine import infer_plot_diagnostics
from src.engines.site_diagnostic_engine import metric
from src.engines.llm_engine import (
    LLM_UNCONFIGURED_MESSAGE,
    call_llm_engine_stream,
    is_llm_configured,
    is_llm_error_text,
)
from src.workflow.stage_data_bus import get_stage_bus, load_stage_output, save_stage_output
from src.workflow.stage_keys import SK

logger = logging.getLogger("ultimateDESIGN.backend.diagnosis")

router = APIRouter(
    prefix="/api/v1/diagnosis",
    tags=["diagnosis"],
    dependencies=[Depends(verify_session_token)],
)


# Name the missing source before its derived measurements. Do not leak schema
# names or invent a data type when newer sources send additional fields.
_EVIDENCE_LABELS = {
    "buildings": "建筑轮廓和层数", "poi": "兴趣点", "gvi": "街景采样（绿视率和天空开敞度）",
    "traffic": "交通流量", "area_m2": "地块面积", "far": "容积率", "bcr": "建筑密度",
    "avg_floor": "建筑层数", "poi_count": "兴趣点", "poi_density": "兴趣点",
    "gvi_mean": "绿视率采样", "svf_mean": "天空开敞度采样",
    "syntax_int_mean": "路网句法结果", "traffic_load_mean": "交通流量",
    "nlp_sentiment_mean": "舆情数据", "hist_bldg_count": "历史建筑标记",
}


def _missing_evidence_text(fields):
    return "、".join(dict.fromkeys(_EVIDENCE_LABELS.get(key, "其他必要数据") for key in sorted(set(fields))))


def _build_radar_for_plot(plot: dict[str, Any]) -> dict[str, Any]:
    """Display actual calculated components only; no fallback axis or minimum bar."""
    radar = plot.get("radar")
    if not isinstance(radar, dict) or not radar or not all(
        isinstance(v, (int, float)) and metric(v) is not None and 0 <= v <= 100 for v in radar.values()
    ):
        return {}
    return {"plot": plot.get("name"), "plot_id": plot["plot_id"], "categories": list(radar),
            "values": [round(v / 100, 4) for v in radar.values()]}


def _scope(engine, project_id, stamp):
    if _diagnosis_stamp(engine, project_id) != stamp:
        raise HTTPException(409, "工程或数据已变化，请刷新。")
    return {"project_id": project_id, "active_project_id": project_id,
            "project_version": stamp[1], "diagnosis_stamp": f"{stamp[0]}:{stamp[1]}"}


def _snapshot(engine, pid, stamp):
    """Accept a saved ranking as one complete cohort, never mix by name or rescore on read."""
    from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID

    scope = _scope(engine, pid, stamp)
    with engine._get_project_lock(pid):
        try:
            plots = engine.get_diagnostic_plots(pid)
        except AmbiguousPlotID as exc:
            raise HTTPException(422, str(exc)) from exc
        bus = get_stage_bus() if pid == DEFAULT_PROJECT_ID else engine.load_stage_bus_flat(pid)
    by_id = {str(p["plot_id"]): p for p in plots}
    saved = bus.get(f"05_{SK.MPI_RANKING}")
    if not isinstance(saved, list) or len(saved) != len(plots):
        saved = []
    seen = set()
    for i, score in enumerate(saved, 1):
        key = str(score.get("plot_id")) if isinstance(score, dict) else ""
        plot = by_id.get(key)
        if (not plot or key in seen or any(score.get(k) != scope[k] for k in scope)
                or score.get("name") != plot["name"] or score.get("rank") != i
                or score.get("observation_id") != plot["observation_id"] or score.get("simulated") is not False
                or score.get("comparable") is not True or score.get("missing_metrics") != []
                or not isinstance(score.get("mpi_score"), (int, float)) or metric(score.get("mpi_score")) is None
                or not 0 <= score["mpi_score"] <= 100
                or not _build_radar_for_plot(score)):
            saved = []
            break
        seen.add(key)
    ranking = []
    for score in saved:
        plot = by_id[str(score["plot_id"])]
        plot.update({k: score.get(k) for k in (
            "mpi_score", "rank", "priority", "radar", "component_scores", "missing_metrics",
            "comparable", "simulated", "diagnosis_stamp")})
        ranking.append({**plot, **scope})
    target = bus.get("04_target_plot")
    locked = by_id.get(str(target.get("plot_id"))) if isinstance(target, dict) else None
    if (not locked or target.get("project_id", pid) != pid or target.get("name") != locked["name"]
            or (target.get("plot_shape_id") and target["plot_shape_id"] != locked.get("plot_shape_id"))):
        target = None
    else:
        target = {**target, "project_id": pid}
        if target.get("observation_id") != locked["observation_id"]:
            target.update(metrics={}, issues=[], mpi=None, mpi_score=None, priority="待评估")
        if locked["comparable"] or target.get("mpi_score") is not None or target.get("mpi") is not None:
            target.update(mpi=locked["mpi_score"], mpi_score=locked["mpi_score"], priority=locked["priority"])
    with engine._get_project_lock(pid):
        syntax = _current_syntax(engine, engine._get_connection(pid), pid, stamp, bus.get(f"04_{SK.SPATIAL_SYNTAX}"))
    return plots, ranking, target, syntax


@router.get("/tiles/{layer}/{z}/{x}/{y}.pbf")
def get_vector_tile(
    layer: str,
    z: int,
    x: int,
    y: int,
    include_osm_context: bool = True,
    v: str | None = None,
    project_id: str | None = None,
    diagnosis_stamp: str | None = None,
) -> Response:
    """Serve dynamic Mapbox Vector Tile (.pbf) generated by DuckDB Spatial ST_AsMVT."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    # Existing shells can omit the new fields. Updated maps bind a restored
    # syntax layer to the same project and receipt as the inspector.
    if layer == "road_syntax_v2" and project_id is not None:
        check_analysis_map(project_id, diagnosis_stamp or "")
        tile_bytes = engine.get_mvt_tile(layer, z, x, y, project_id=project_id,
                                         include_osm_context=bool(include_osm_context))
        check_analysis_map(project_id, diagnosis_stamp or "")
    else:
        tile_bytes = engine.get_mvt_tile(layer, z, x, y, include_osm_context=bool(include_osm_context))
    content = bytes(tile_bytes) if tile_bytes else b""
    return Response(
        content=content,
        status_code=200,
        media_type="application/vnd.mapbox-vector-tile",
        headers={
            "Cache-Control": "no-cache",
            "Access-Control-Allow-Origin": "*",
        },
    )


@router.get("/binary/{layer}")
def get_binary_typed_array(layer: str) -> Response:
    """Serve packed binary Float32Array buffer for zero-copy Deck.GL GPU layers."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    buf = engine.get_binary_layer(layer)
    content = bytes(buf) if buf else b""
    return Response(
        content=content,
        status_code=200,
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/layers/{layer}")
def get_geojson_layer(layer: str) -> dict[str, Any]:
    """Return GeoJSON FeatureCollection for a spatial layer from DuckDB Spatial."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    geojson = engine.get_layer_geojson(layer)
    if not isinstance(geojson, dict):
        geojson = {"type": "FeatureCollection", "features": []}
    return geojson


@router.get("/fused-plots")
def get_fused_plots() -> dict[str, Any]:
    """Return multi-source fused plot table, GeoJSON, parametric massing, boundary, and project viewport."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    pid = get_active_project_id()
    stamp = _diagnosis_stamp(engine, pid)
    plots, _, target_plot, _ = _snapshot(engine, pid, stamp)
    geojson = engine.get_fused_plots_geojson(pid, _snapshot=plots)
    viewport = engine.get_project_viewport(pid)
    try:
        boundary_geojson = engine.get_layer_geojson("boundary", project_id=pid)
    except Exception:
        boundary_geojson = {"type": "FeatureCollection", "features": []}
    try:
        massing_geojson = engine.generate_parametric_massing_geojson(pid, _snapshot=plots)
    except Exception:
        massing_geojson = {"type": "FeatureCollection", "features": []}

    return {
        "status": "ok",
        **_scope(engine, pid, stamp),
        "count": len(plots) if isinstance(plots, list) else 0,
        "plots": plots,
        "geojson": geojson,
        "viewport": viewport,
        "boundary_geojson": boundary_geojson,
        "massing": massing_geojson,
        "target_plot": target_plot,
    }


@contextmanager
def _editing_plots(engine, requested):
    # A plot ID is local to a project. Confirm the unbound registry under
    # the same locks as the edit, not just the middleware's request context.
    project_id = get_active_project_id()
    if requested is not None and requested != project_id:
        raise HTTPException(409, "工程已切换，请重新选择地块。")
    with engine._get_project_lock(project_id), engine._lock:
        _diagnosis_stamp(engine, project_id)
        yield project_id


def _check_plot_identity(engine, pid, plot_id, expected):
    identities = engine._get_connection(pid).execute(
        "SELECT sha256(ST_AsWKB(geom)) FROM plots WHERE cast(plot_id AS VARCHAR) = ?", [str(plot_id)]
    ).fetchall()
    if not identities:
        raise HTTPException(404, "当前工程没有此地块。")
    if len(identities) != 1 or (expected is not None and identities[0][0] != expected):
        raise HTTPException(409, "地块边界或编号已经变化，请重新选择。")
    return identities[0][0]


def _plot_response(engine, project_id, result):
    # The massing solver uses proxy values for drawing. Never merge them
    # into the store's measured attributes or any returned GeoJSON.
    plots, _, _, _ = _snapshot(engine, project_id, _diagnosis_stamp(engine, project_id))
    if "plot" in result:
        selected = result["plot"]["plot_id"]
        result["plot"] = next(p for p in plots if p["plot_id"] == selected)
    if "plots" in result:
        result["plots"] = plots
    result["project_id"] = project_id
    result["massing"] = engine.generate_parametric_massing_geojson(project_id, _snapshot=plots)
    return result


@router.get("/plots/massing")
def get_plots_parametric_massing() -> dict[str, Any]:
    """Return all plots enriched with parametric massing schemes and stepped podium/tower GeoJSON."""
    from src.core.spatial_engine_v2 import GB_LANDUSE_CATALOG, get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    pid = get_active_project_id()
    plots, _, _, _ = _snapshot(engine, pid, _diagnosis_stamp(engine, pid))
    massing = engine.generate_parametric_massing_geojson(pid, _snapshot=plots)
    viewport = engine.get_project_viewport(pid)
    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "plots": plots,
        "massing": massing,
        "viewport": viewport,
        "landuse_catalog": GB_LANDUSE_CATALOG,
    }


@router.put("/plots/{plot_id}/massing")
def update_plot_parametric_massing(
    plot_id: str,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """Update custom height / height limit / podium / setback / FAR for a plot and sync locked target_plot."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    with _editing_plots(engine, payload.get("project_id")) as pid:
        shape_id = _check_plot_identity(engine, pid, plot_id, payload.get("plot_shape_id"))
        try:
            res = engine.upsert_plot_massing(plot_id, payload, project_id=pid)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        updated_plot = res.get("plot") or {}
        # Synchronize locked target_plot if this plot is currently anchored downstream
        cur_tp = load_stage_output("04", "target_plot", None)
        if (isinstance(cur_tp, dict) and cur_tp.get("project_id", pid) == pid
                and str(cur_tp.get("plot_id")) == str(updated_plot.get("plot_id"))
                and cur_tp.get("name") == updated_plot.get("name")
                and cur_tp.get("plot_shape_id", shape_id) == shape_id):
            synced_tp = {
                **cur_tp,
                "far_max": float(updated_plot.get("planned_far") or cur_tp.get("far_max", 1.4)),
                "height_max": float(updated_plot.get("effective_height_m") or cur_tp.get("height_max", 18.0)),
                "height_limit_m": float(updated_plot.get("height_limit_m") or 24.0),
                "land_use": str(updated_plot.get("landuse_label") or cur_tp.get("land_use", "混合用地")),
                "density_max": round(float(updated_plot.get("planned_bcr") or 0.32) * 100.0, 1),
                "green_min": round(float(updated_plot.get("planned_green_ratio") or 0.28) * 100.0, 1),
            }
            save_stage_output("04", "target_plot", synced_tp)
            save_stage_output("05", "target_plot", synced_tp)
            save_stage_output("07", "target_plot", synced_tp)

        return _plot_response(engine, pid, res)


@router.post("/plots/massing/preset")
def apply_plots_height_preset(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Batch-apply a skyline & height preset (heritage_stepped | human_scale | tod_intensive | reset_existing)."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    preset = str(payload.get("preset") or "human_scale").strip()
    engine = get_spatial_engine_v2()
    with _editing_plots(engine, payload.get("project_id")) as pid:
        if preset not in {"heritage_stepped", "human_scale", "tod_intensive", "reset_existing"}:
            raise HTTPException(422, "未知天际线预设，请重新选择。")
        return _plot_response(engine, pid, engine.batch_apply_height_preset(preset, project_id=pid))


@router.post("/plots/draw")
def create_drawn_plot(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Create a custom student-drawn polygon plot in DuckDB + plots.parquet."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    name = str(payload.get("name") or "手绘更新地块").strip()
    coords = payload.get("coordinates") or []
    props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
    # Also accept flat massing attributes at top level
    for k in ("height_m", "height_limit_m", "podium_height_m", "setback_m", "target_far", "target_bcr", "landuse_code", "solve_mode"):
        if k in payload and k not in props:
            props[k] = payload[k]

    engine = get_spatial_engine_v2()
    try:
        with _editing_plots(engine, payload.get("project_id")) as pid:
            result = engine.create_custom_plot(name=name, coordinates=coords, properties=props, project_id=pid)
            return _plot_response(engine, pid, result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/plots/{plot_id}")
def delete_drawn_plot(plot_id: str, project_id: str | None = None, plot_shape_id: str | None = None) -> dict[str, Any]:
    """Delete a custom plot and its massing scheme."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    try:
        with _editing_plots(engine, project_id) as pid:
            _check_plot_identity(engine, pid, plot_id, plot_shape_id)
            return _plot_response(engine, pid, engine.delete_custom_plot(plot_id, project_id=pid))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _diagnosis_stamp(engine, project_id: str):
    if not isinstance(project_id, str) or not project_id.strip():
        raise HTTPException(422, "请明确指定当前工程。")
    if project_id != get_active_project_id():
        raise HTTPException(409, "工程已切换，请重新选择。")
    try:
        with engine._lock:
            _active_dir(engine, project_id)
            return engine.registry_path.stat().st_mtime_ns, engine.get_project_version(project_id)
    except LayerConflict:
        raise HTTPException(409, "工程已切换，请重新选择。") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "无法核对当前工程。") from None


def _save_diagnosis(engine, project_id: str, expected, entries):
    """Commit one verified stage update, restoring the prior in-memory keys on error."""
    from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID

    from desktop.backend.harness_core.tool_execution import begin_tool_commit

    # The request's project binding can outlive the active registry selection.
    with engine._get_project_lock(project_id), engine._lock:
        if _diagnosis_stamp(engine, project_id) != expected:
            raise HTTPException(409, "工程或数据已变化，请重新计算。")
        begin_tool_commit()
        previous = dict(get_stage_bus())
        # Custom projects share one DuckDB connection; the demo uses the legacy JSON bus.
        conn = None if project_id == DEFAULT_PROJECT_ID else engine._get_connection(project_id)
        if conn is not None:
            conn.execute("BEGIN TRANSACTION")
        try:
            for stage, key, value in entries:
                save_stage_output(stage, key, value)
            if _diagnosis_stamp(engine, project_id) != expected:
                raise HTTPException(409, "工程或数据已变化，请重新计算。")
            if conn is not None:
                conn.execute("COMMIT")
        except Exception:
            bus = get_stage_bus()
            for stage, key, _ in entries:
                full_key = f"{stage}_{key}"
                if full_key in previous:
                    bus[full_key] = previous[full_key]
                else:
                    bus.pop(full_key, None)
            if conn is not None:
                conn.execute("ROLLBACK")
            raise


@router.post("/mpi/compute")
def compute_ahp_mpi(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Compute AHP-MPI ranking over fused plots and persist results to Stage 05 bus."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    project_id = payload.get("project_id")
    stamp = _diagnosis_stamp(engine, project_id)
    raw_weights = payload.get("weights")
    if raw_weights is None and any(k in payload for k in ("w_poi", "w_soc", "w_env")):
        raw_weights = {k: payload.get(k, default) for k, default in (("w_poi", 40.0), ("w_soc", 30.0), ("w_env", 30.0))}
    if not isinstance(raw_weights, dict) or not raw_weights or any(
        isinstance(v, bool) or metric(v) is None or float(v) < 0 for v in raw_weights.values()
    ) or not any(float(v) > 0 for v in raw_weights.values()):
        raise HTTPException(422, "请选择有效的评分权重。")
    overrides = payload.get("overrides")
    if overrides is not None and (not isinstance(overrides, dict) or any(
        not isinstance(v, dict) or any(k in v for k in ("plot_id", "id", "name", "project_id")) for v in overrides.values()
    )):
        raise HTTPException(422, "地块仿真参数无效。")

    try:
        result = engine.compute_ahp_mpi(weights=raw_weights, overrides=overrides, project_id=project_id)
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(422, "请检查权重、仿真数据和地块编号。") from exc
    scope = _scope(engine, project_id, stamp)
    ranking = [{**row, **scope} for row in result["ranking"]]
    evidence = {
        **scope, "weights": raw_weights, "normalized_weights": result["weights"],
        "weights_source": result["weights_source"], "sentiment_policy": result["sentiment_policy"],
        "ranking": ranking, "mpi_ranking": ranking, "eligible_scores": result["eligible_scores"],
        "incomplete": result["incomplete"], "missing_metrics": result["missing_metrics"],
        "missing_layers": result["missing_layers"], "simulated": result["simulated"],
        "comparable": bool(ranking) and not result["simulated"],
    }
    if not ranking:
        missing = _missing_evidence_text(result["missing_layers"] or result["missing_metrics"])
        reason = f"请先补充：{missing}。暂不发布全项目排名。" if missing else "当前工程暂无可评分地块。"
        return {**evidence, "status": "missing_data", "top_score": None, "message": reason}
    top_plot = ranking[0]["name"]
    top_score = ranking[0]["mpi_score"]
    radar_data = _build_radar_for_plot(ranking[0])
    if result["simulated"]:
        return {**evidence, "status": "ok", "top_score": top_score, "top_plot": top_plot,
                "radar_data": radar_data, "message": "假设仿真，未替换正式评分。"}
    _save_diagnosis(engine, project_id, stamp, [
        ("05", SK.MPI_RANKING, ranking), ("05", SK.TOP_PLOT, top_plot),
        ("05", SK.TOP_SCORE, top_score), ("05", SK.RADAR_DATA, radar_data),
        ("04", SK.TOP_PLOT, top_plot), ("04", SK.TOP_SCORE, top_score),
    ])

    return {
        "status": "ok",
        **evidence,
        "top_plot": top_plot,
        "top_score": top_score,
        "radar_data": radar_data,
    }


@router.get("/target-plot")
def get_target_plot() -> dict[str, Any]:
    """Return the currently locked target plot from Stage 04/05 bus."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    project_id = get_active_project_id()
    stamp = _diagnosis_stamp(engine, project_id)
    _, ranking, target, _ = _snapshot(engine, project_id, stamp)
    selected = next((p for p in ranking if target and p["plot_id"] == target["plot_id"]), None)
    radar = _build_radar_for_plot(selected) if selected else {}
    return {
        "status": "ok",
        **_scope(engine, project_id, stamp),
        "target_plot": target,
        "radar_data": radar,
    }


@router.post("/target-plot")
def lock_target_plot(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Lock the selected plot into Stage 04, 05, and 07 bus so all downstream workbenches adapt to it."""
    from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID, get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    project_id = payload.get("project_id")
    stamp = _diagnosis_stamp(engine, project_id)
    requested = payload.get("plot_id")
    if not isinstance(requested, (str, int)) or isinstance(requested, bool) or not str(requested).strip():
        raise HTTPException(422, "请明确选择有效的地块编号。")
    requested_id = str(requested).strip()
    plots, _, _, _ = _snapshot(engine, project_id, stamp)
    matches = [p for p in plots if str(p["plot_id"]) == requested_id]
    if len(matches) != 1:
        raise HTTPException(422, "所选地块不在当前工程或编号不唯一。")
    matched_plot = matches[0]
    plot_name = str(matched_plot.get("name") or matched_plot.get("地块名称") or "").strip()
    nested = payload.get("plot", {})
    if (not plot_name or not isinstance(nested, dict) or nested.get("project_id", project_id) != project_id
            or str(nested.get("plot_id", requested_id)) != requested_id
            or any(str(label).strip() != plot_name for label in (
                payload.get("plot_name", plot_name), payload.get("name", plot_name), nested.get("name", plot_name)
            ))):
        raise HTTPException(422, "地块信息已变化，请重新选择。")
    land_use = str(
        payload.get("land_use")
        or matched_plot.get("dominant_landuse")
        or matched_plot.get("land_use")
        or "用地待核实"
    )
    area_m2 = matched_plot["area_m2"]
    area_ha = area_m2 / 10000
    mpi_val = matched_plot["mpi_score"]
    priority = matched_plot["priority"]

    def read(k, source=None):
        return metric(matched_plot.get(source or k))

    gvi_val, poi_val, svf_val = read("gvi", "gvi_mean"), read("poi", "poi_count"), read("svf", "svf_mean")
    far_val, bcr_val, bldg_count = read("far"), read("bcr"), read("bldg_count")

    custom_issues = payload.get("issues")
    if isinstance(custom_issues, list) and custom_issues:
        issues = [str(x) for x in custom_issues]
    else:
        try:
            issues = infer_plot_diagnostics({
                "name": plot_name,
                "land_use": land_use,
                "area_ha": area_ha,
                "gvi_mean": gvi_val,
                "poi_count": poi_val,
                "svf_mean": svf_val,
                "mpi_score": mpi_val,
            })
        except Exception:
            issues = []

    target_data: dict[str, Any] = {
        **_scope(engine, project_id, stamp),
        "observation_id": matched_plot["observation_id"],
        "plot_shape_id": matched_plot.get("plot_shape_id"),
        "plot_id": matched_plot["plot_id"],
        "name": plot_name,
        "land_use": land_use,
        "dominant_landuse": land_use,
        "area_ha": round(area_ha, 2),
        "area_m2": round(area_m2 if area_m2 > 0 else area_ha * 10000.0, 1),
        "mpi": mpi_val,
        "mpi_score": mpi_val,
        "priority": priority,
        "issues": issues,
        "metrics": {
            "gvi": gvi_val,
            "poi": poi_val,
            "svf": svf_val,
            "far": far_val,
            "bcr": bcr_val,
            "bldg_count": bldg_count,
            "clutter": read("clutter", "clutter_mean"),
        },
    }

    radar_data = _build_radar_for_plot(matched_plot)
    if project_id != DEFAULT_PROJECT_ID:
        tables = engine.ensure_project_initialized(project_id)["tables"]
        required = {"buildings": ("bldg_count", "far", "bcr"), "poi": ("poi",), "gvi": ("gvi", "svf", "clutter")}
        missing = [layer for layer in (*required, "traffic") if not tables.get(layer)]
        target_data["missing_layers"] = missing
        for layer in missing:
            for key in required.get(layer, ()):
                target_data["metrics"][key] = None
        if missing:
            target_data["mpi"] = target_data["mpi_score"] = None
            target_data["priority"] = "待补充数据"
            target_data["issues"] = ["现状资料不足，无法判定更新优先级。"]
            radar_data = {}

    _save_diagnosis(engine, project_id, stamp, [
        ("04", "target_plot", target_data), ("05", "target_plot", target_data), ("07", "target_plot", target_data),
        ("04", SK.TOP_PLOT, plot_name), ("04", SK.TOP_SCORE, target_data["mpi"]),
        ("05", SK.TOP_PLOT, plot_name), ("05", SK.TOP_SCORE, target_data["mpi"]),
        ("05", SK.RADAR_DATA, radar_data),
    ])

    return {
        "status": "ok",
        "project_id": project_id,
        "target_plot": target_data,
        "radar_data": radar_data,
    }


@router.post("/spatial-syntax/run")
def run_spatial_syntax(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    """Run exact O(N)-RAM rustworkx multi-radius Integration & Brandes Choice syntax analysis.

    Backward compatible with empty POST body; accepts optional custom scope & OSM context options:
      - scope_mode: "full" | "boundary" | "custom_polygon"
      - scope_polygon: GeoJSON Polygon/MultiPolygon (when scope_mode="custom_polygon")
      - buffer_m: optional computation buffer in meters (0-3000) to eliminate edge effect
      - include_osm_context: whether to fuse mounted surrounding OSM roads
      - include_footpaths: whether to keep footway/path/steps segments (default True)
    """
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    from desktop.backend.harness_core.tool_execution import begin_tool_commit, check_tool_active

    body = payload if isinstance(payload, dict) else {}
    engine = get_spatial_engine_v2()
    pid = body.get("project_id", get_active_project_id())
    owner = _diagnosis_stamp(engine, pid)
    try:
        raw_snap = body.get("snap_tolerance_m", 2.5)
        raw_buf = body.get("buffer_m", 0.0)
        raw_max_seg = body.get("max_segments", 20000)
        snap_tol = 2.5 if raw_snap is None else float(raw_snap)
        buf_m = 0.0 if raw_buf is None else float(raw_buf)
        max_seg = 20000 if raw_max_seg is None else max(100, min(50000, int(raw_max_seg)))
        bridge_tol = float(body["bridge_tolerance_m"]) if body.get("bridge_tolerance_m") is not None else None

        result = engine.analyze_full_network_syntax(
            project_id=pid,
            snap_tolerance_m=snap_tol,
            scope_mode=str(body.get("scope_mode") or "full"),
            scope_polygon=body.get("scope_polygon") if isinstance(body.get("scope_polygon"), dict) else None,
            buffer_m=buf_m,
            include_osm_context=bool(body.get("include_osm_context", False)),
            include_footpaths=bool(body.get("include_footpaths", True)),
            bridge_tolerance_m=bridge_tol,
            max_segments=max_seg,
            check_cancelled=check_tool_active,
            begin_commit=begin_tool_commit,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    summary_inner = result.get("summary") if isinstance(result, dict) and isinstance(result.get("summary"), dict) else result
    # The analysis increments its own data version; only publish its exact result.
    stamp = _diagnosis_stamp(engine, pid)
    if (stamp[0] != owner[0] or not isinstance(summary_inner, dict)
            or summary_inner.get("project_version") != stamp[1]):
        raise HTTPException(409, "工程或句法结果已变化，请刷新。")
    summary_inner = {**summary_inner, **_scope(engine, pid, stamp)}
    with engine._get_project_lock(pid):
        _scope(engine, pid, stamp)
        if summary_inner.get("total_segments"):
            evidence = _syntax_evidence(engine, engine._get_connection(pid), summary_inner)
            if evidence:
                summary_inner["syntax_evidence_v1"] = evidence
        _save_diagnosis(engine, pid, stamp, [("04", SK.SPATIAL_SYNTAX, summary_inner)])

    out: dict[str, Any] = {
        "status": "ok",
        "summary": summary_inner,
        "project_version": stamp[1],
    }
    if isinstance(result, dict):
        out.update(result, summary=summary_inner)
    return out


def _syntax_evidence(engine, db, summary):
    """Stable inputs/outputs of this solver, not the registry mtime or MVT generation.

    The registry changes even when a different project is created. A restart resets
    the in-memory generation. A new GVI layer is not an input to the road solver.
    Compare all rows (including duplicate features) independently of scan order.
    """
    tables = ["fused_mvt_roads" if summary.get("include_osm_context") else "roads", "road_syntax_v2"]
    if summary.get("scope_mode") == "boundary":
        tables.append("boundary")
    signatures = {}
    for table in tables:
        if not engine._table_exists(db, table):
            return None
        # Fixed names only. Preserve exact WKB in addition to the row attributes.
        signature = db.execute(f"""
            SELECT sha256(string_agg(sig, '' ORDER BY sig)) FROM (
                SELECT sha256(to_json(t)::VARCHAR || coalesce(hex(ST_AsWKB(t.geom)), '')) AS sig
                FROM main.{table} t
            )
        """).fetchone()[0]
        if not signature:
            return None
        signatures[table] = signature
    return signatures


def _current_syntax(engine, db, pid, stamp, saved):
    """Rebind *only* verified syntax to this request. Legacy results need their original live stamp."""
    if not isinstance(saved, dict) or saved.get("project_id") != pid:
        return {}
    if "syntax_evidence_v1" not in saved:
        if saved.get("project_version") == stamp[1] and saved.get("diagnosis_stamp") == f"{stamp[0]}:{stamp[1]}":
            return saved
        return {}
    proof = saved["syntax_evidence_v1"]
    if not proof or proof != _syntax_evidence(engine, db, saved):
        return {}
    return {**saved, **_scope(engine, pid, stamp)}


def _syntax_for_map(engine, db, pid, stamp):
    """Only a published calculation can back an analysis layer. Never solve on a read."""
    from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID

    bus = get_stage_bus() if pid == DEFAULT_PROJECT_ID else engine.load_stage_bus_flat(pid)
    saved = _current_syntax(engine, db, pid, stamp, bus.get(f"04_{SK.SPATIAL_SYNTAX}"))
    if not saved or not engine._table_exists(db, "road_syntax_v2"):
        return {}
    n = engine._table_count(db, "road_syntax_v2")
    return saved if n > 0 and n == saved.get("total_segments") else {}


@router.get("/spatial-syntax/summary")
def get_spatial_syntax_summary() -> dict[str, Any]:
    """Return the current receipt, not a new full-network run on every map refresh."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    pid = get_active_project_id()
    stamp = _diagnosis_stamp(engine, pid)
    with engine._get_project_lock(pid):
        summary = _syntax_for_map(engine, engine._get_connection(pid), pid, stamp)
        return {"status": "ok", "summary": summary, **summary, **_scope(engine, pid, stamp)}


@router.get("/analysis-map/check")
def check_analysis_map(project_id: str, diagnosis_stamp: str) -> dict[str, Any]:
    """Final ownership check after PNG encoding; the client never supplies a file path."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    scope = _scope(engine, project_id, _diagnosis_stamp(engine, project_id))
    if scope["diagnosis_stamp"] != diagnosis_stamp:
        raise HTTPException(409, "工程数据已变化，请重新打开分析图。")
    return scope


@router.post("/analysis-map/relief")
def create_analysis_relief(
    project_id: str = Form(...), diagnosis_stamp: str = Form(...),
    bounds: str = Form(...), file: UploadFile = File(...),
) -> dict[str, Any]:
    """Only render the supplied raster, never open a client-provided path."""
    from src.engines.map_relief import make_relief

    check_analysis_map(project_id, diagnosis_stamp)
    if file.size is not None and file.size > 64 * 1024**2:
        raise HTTPException(413, "请先将高程裁至研究区及周边，文件限 64 MiB。")
    try:
        layer = make_relief(file.file, file.filename or "", json.loads(bounds))
    except (TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {**check_analysis_map(project_id, diagnosis_stamp), **layer}


_CONTEXT_LIMIT = 20_000


@router.get("/analysis-map/context")
def get_analysis_context(project_id: str, diagnosis_stamp: str, bounds: str) -> dict[str, Any]:
    """Screen intersecting features only. Preserve geometry, including holes beyond the redline."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    check_analysis_map(project_id, diagnosis_stamp)
    try:
        frame = json.loads(bounds)
        if not isinstance(frame, list):
            raise ValueError()
        west, south, east, north = map(float, frame)
        if not (-180 <= west < east <= 180 and -85.051129 <= south < north <= 85.051129):
            raise ValueError()
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(422, "请重新选择有效画框。") from exc
    engine = get_spatial_engine_v2()
    extent = [west, south, east, north]
    omitted = []
    layers = {}
    with engine._get_project_lock(project_id):
        db = engine._get_connection(project_id)
        for table, geom_type in (("buildings", "POLYGON"), ("water", "POLYGON"), ("rails", "LINESTRING")):
            layers[table] = []
            if not engine._table_exists(db, table):
                continue
            rows = db.execute(f"""
                WITH area AS (SELECT ST_MakeEnvelope(?, ?, ?, ?) AS box),
                hits AS MATERIALIZED (
                    SELECT geom FROM {table}, area
                    WHERE geom && box AND ST_GeometryType(geom) IN ('{geom_type}', 'MULTI{geom_type}')
                      AND ST_IsValid(geom) AND ST_Intersects(geom, box)
                      AND ST_XMin(geom) >= -180 AND ST_XMax(geom) <= 180
                      AND ST_YMin(geom) >= -85.051129 AND ST_YMax(geom) <= 85.051129
                    LIMIT {_CONTEXT_LIMIT + 1}
                )
                SELECT CASE WHEN count(*) OVER () <= {_CONTEXT_LIMIT}
                             AND sum(ST_NPoints(geom)) OVER () <= 300000
                       THEN ST_AsGeoJSON(geom) END
                FROM hits
            """, extent).fetchall()
            if rows and rows[0][0] is None:
                omitted.append(table)
            else:
                layers[table] = [json.loads(g) for (g,) in rows]
    return {**check_analysis_map(project_id, diagnosis_stamp), **layers, "bounds": extent, "omitted": omitted}


def _road_fields(db, table: str) -> tuple[str, str]:
    # Imported unnamed roads can carry this same fallback name. It is not proof of planned status.
    fields = {col[0] for col in db.execute(f"DESCRIBE {table}").fetchall()}
    planning = "COALESCE(trim(name) = '规划道路', FALSE)" if "name" in fields else "FALSE"
    return ("level" if "level" in fields else "NULL"), planning


@router.get("/analysis-map")
def get_analysis_map(project_id: str) -> dict[str, Any]:
    """Unclipped, local vector geometry. Only public measurement fields leave DuckDB."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    stamp = _diagnosis_stamp(engine, project_id)
    with engine._get_project_lock(project_id):
        _scope(engine, project_id, stamp)
        db = engine._get_connection(project_id)
        syntax = _syntax_for_map(engine, db, project_id, stamp)
        # This is the same WGS84 geometry as the map, not a navigation extent, a demo
        # fallback, or the clipped/quantized fragments from visible vector tiles.
        valid = """
            geom IS NOT NULL AND NOT ST_IsEmpty(geom) AND ST_IsValid(geom)
            AND ST_XMin(geom) >= -180 AND ST_XMax(geom) <= 180
            AND ST_YMin(geom) >= -85.05112878 AND ST_YMax(geom) <= 85.05112878
        """
        boundary = []
        if engine._table_exists(db, "boundary"):
            boundary = [json.loads(r[0]) for r in db.execute(
                f"SELECT ST_AsGeoJSON(geom) FROM boundary WHERE {valid} AND ST_Dimension(geom)=2"
            ).fetchall()]
        roads = []
        if engine._table_exists(db, "roads"):
            level, planning = _road_fields(db, "roads")
            roads = [
                {**json.loads(geom), "level": rank, "planning_label": label}
                for geom, rank, label in db.execute(
                    f"SELECT ST_AsGeoJSON(geom), {level}, {planning} FROM roads "
                    f"WHERE {valid} AND ST_Dimension(geom)=1"
                ).fetchall()
            ]
        points = [
            {"id": pid, "position": [x, y], "gvi": gvi, "svf": svf}
            for pid, x, y, gvi, svf in db.execute("""
                SELECT point_id, lon, lat, CASE WHEN gvi BETWEEN 0 AND 100 THEN gvi END,
                       CASE WHEN svf BETWEEN 0 AND 100 THEN svf END
                FROM gvi WHERE lon BETWEEN -180 AND 180 AND lat BETWEEN -85.05112878 AND 85.05112878
                ORDER BY point_id
            """).fetchall()
        ]
        segments = []
        if syntax:
            _, planning = _road_fields(db, "road_syntax_v2")
            fields = {c[0] for c in db.execute("DESCRIBE road_syntax_v2").fetchall()}
            source = "data_source" if "data_source" in fields else "NULL"
            rows = db.execute(f"""
                SELECT road_id, ST_AsGeoJSON(geom), {planning}, {source}, int_r400, int_r800, int_rn, choice_norm, connectivity
                FROM road_syntax_v2 WHERE {valid} AND ST_Dimension(geom)=1 ORDER BY road_id
            """).fetchall()
            metrics = ("int_r400", "int_r800", "int_rn", "choice_norm", "connectivity")
            for rid, geometry, label, data_source, *values in rows:
                segments.append({
                    "id": rid, "geometry": json.loads(geometry), "planning_label": label,
                    "data_source": data_source if data_source in ("user", "osm_context") else None,
                    **{key: float(value) if value is not None and math.isfinite(value) else None
                       for key, value in zip(metrics, values, strict=True)},
                })
        return {
            **_scope(engine, project_id, stamp),
            "roads": roads, "boundary": boundary, "points": points, "segments": segments,
            "syntax": {k: syntax[k] for k in (
                "scope_mode", "buffer_m", "weight_model", "include_footpaths", "include_osm_context",
                "osm_data_year", "total_segments",
            ) if k in syntax},
            "unlocated_points": engine._table_count(db, "gvi") - len(points),
            "unlocated_segments": syntax.get("total_segments", 0) - len(segments),
        }


@router.post("/ai-report/stream")
def stream_ai_diagnosis_report(payload: dict[str, Any] = Body(default_factory=dict)):
    """Stream Stage 04/05 AI spatial diagnosis report grounded in fused_plots and target plot metrics."""
    from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID, get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if get_active_project_id() != DEFAULT_PROJECT_ID:
        counts = engine.ensure_project_initialized()["tables"]
        required = {"plots": "重点地块", "buildings": "建筑", "poi": "兴趣点", "gvi": "街景指标"}
        missing = [label for layer, label in required.items() if not counts.get(layer)]
        if missing:
            raise HTTPException(422, "缺少诊断图层：" + "、".join(missing))
    plots = engine.build_fused_plots_table() or []
    city_name = get_site_city() or ""
    site_name = get_site_name() or "当前基地"

    requested_name = str(payload.get("plot_name") or payload.get("target_plot") or "").strip()
    requested_pid = str(payload.get("target_plot_id") or payload.get("plot_id") or "").strip()
    target_info = load_stage_output("04", "target_plot", None)
    if not requested_name and isinstance(target_info, dict):
        requested_name = str(target_info.get("name") or "")

    plot_item: dict[str, Any] = {}
    if requested_pid:
        for p in plots:
            if isinstance(p, dict) and str(p.get("plot_id") or p.get("id") or "") == requested_pid:
                plot_item = dict(p)
                break
    if not plot_item and requested_name:
        for p in plots:
            if isinstance(p, dict) and str(p.get("name") or p.get("地块名称") or "") == requested_name:
                plot_item = dict(p)
                break
    if not plot_item and plots:
        plot_item = dict(plots[0])
    if not plot_item and isinstance(target_info, dict):
        plot_item = dict(target_info)

    plot_name = str(plot_item.get("name") or plot_item.get("地块名称") or requested_name or "重点更新地块")
    try:
        issues = infer_plot_diagnostics(plot_item)
    except Exception:
        issues = []

    issues_str = "\n".join(f"- {iss}" for iss in issues)
    prompt = (
        f"你是{city_name}{site_name}片区的资深城市更新规划顾问。\n"
        f"基于以下来自当前工程的融合指标，结合数据来源区分实测与估算：\n"
        f"- 靶向地块：{plot_name}\n"
        f"- 本地地块观测值（空值须标注待补充）：{plot_item}\n"
        f"初筛空间病灶：\n{issues_str}\n\n"
        f"请生成一份专业深度的【前期空间量化诊断与问题研判报告】（含具体数据支撑、规范依据与微更新切入方向）。"
    )
    sys_prompt = f"你是扎根{city_name}的资深城市规划诊断师。输出必须引用具体量化数据和政策规范条文。"
    model = str(payload.get("model") or "deepseek-v4-pro")
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)

    def _gen():
        yield {"type": "meta", "target_plot": plot_name, "issues": issues}
        accumulated = ""
        error_msg = ""

        try:
            for chunk in call_llm_engine_stream(prompt=prompt, system_prompt=sys_prompt, model=model):
                text_piece = str(chunk or "")
                if not accumulated and is_llm_error_text(text_piece):
                    error_msg = text_piece.strip()
                    break
                accumulated += text_piece
                if is_llm_error_text(accumulated):
                    error_msg = accumulated.strip()
                    break
                yield {"type": "token", "content": text_piece, "token": text_piece}
        except Exception as exc:
            logger.warning("AI diagnosis stream error: %s", exc)
            error_msg = str(exc) or "大模型诊断推演调用失败，请检查网络连接或账号配置。"

        if error_msg or is_llm_error_text(accumulated):
            yield {
                "type": "error",
                "target_plot": plot_name,
                "message": error_msg or "大模型未返回有效诊断报告，请检查模型配置或余额后重试。",
            }
            return

        save_stage_output("05", SK.DIAGNOSIS_REPORT, accumulated)
        save_stage_output("04", SK.DIAGNOSIS_REPORT, accumulated)
        yield {
            "type": "done",
            "target_plot": plot_name,
            "content": accumulated,
            "report": accumulated,
        }

    return sse_response(_gen())


@router.post("/resource-analysis/stream")
def stream_resource_analysis(payload: dict[str, Any] = Body(default_factory=dict)):
    """Stream Stage 04 specialized resource analysis (cultural, industry, population) and save to bus."""
    analysis_type = str(payload.get("analysis_type") or payload.get("type") or "cultural").strip().lower()
    if analysis_type == "culture":
        analysis_type = "cultural"
    if analysis_type not in ("cultural", "industry", "population"):
        raise HTTPException(status_code=400, detail="analysis_type 必须为 cultural, industry 或 population")

    key_map = {
        "cultural": SK.CULTURAL_ANALYSIS,
        "industry": SK.INDUSTRY_ANALYSIS,
        "population": SK.POPULATION_ANALYSIS,
    }
    label_map = {
        "cultural": "文化资源专项分析",
        "industry": "产业业态专项分析",
        "population": "人群需求专项分析",
    }
    target_sk = key_map[analysis_type]

    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    plots = engine.build_fused_plots_table() or []
    city_name = get_site_city() or ""
    site_name = get_site_name() or "历史文化街区更新单元"

    prompt = (
        f"请结合【{city_name}·{site_name}】的多源空间融合指标（候选地块数 {len(plots)} 个），"
        f"撰写约 300 字的【{label_map[analysis_type]}】专业规划研判正文。"
    )
    sys_prompt = f"你是城乡规划专业的{label_map[analysis_type]}专家。"
    if not is_llm_configured():
        raise HTTPException(status_code=400, detail=LLM_UNCONFIGURED_MESSAGE)

    def _gen():
        yield {"type": "meta", "analysis_type": analysis_type, "title": label_map[analysis_type]}
        accumulated = ""
        error_msg = ""

        try:
            for chunk in call_llm_engine_stream(prompt=prompt, system_prompt=sys_prompt, model="deepseek-v4-flash"):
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
            error_msg = str(exc) or "专项资源分析调用失败，请检查网络连接或账号配置。"

        if error_msg or is_llm_error_text(accumulated):
            yield {
                "type": "error",
                "analysis_type": analysis_type,
                "message": error_msg or "大模型未返回有效分析内容，请检查模型配置或余额后重试。",
            }
            return

        save_stage_output("04", target_sk, accumulated)
        yield {
            "type": "done",
            "analysis_type": analysis_type,
            "stage_key": target_sk,
            "content": accumulated,
        }

    return sse_response(_gen())


@router.get("/datav/payload")
def get_datav_dashboard_payload() -> dict[str, Any]:
    """Return full sc-datav big-screen payload enriched with DuckDB fused_plots and spatial_syntax."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    pid = get_active_project_id()
    stamp = _diagnosis_stamp(engine, pid)
    fused_plots, mpi_ranking, target_plot, syntax_summary = _snapshot(engine, pid, stamp)
    base_payload = engine.get_datav_payload(pid)
    radar_data = _build_radar_for_plot(mpi_ranking[0]) if mpi_ranking else {}

    return {
        "status": "ok",
        "site_name": get_site_name() or "当前基地",
        "city_name": get_site_city() or "",
        "viewport": engine.get_project_viewport(pid),
        **base_payload, **_scope(engine, pid, stamp),
        "fused_plots": fused_plots,
        "spatial_syntax": syntax_summary,
        "target_plot": target_plot,
        "mpi_ranking": mpi_ranking,
        "radar_data": radar_data,
    }
