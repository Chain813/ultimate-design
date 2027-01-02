"""Build a bounded local R0 snapshot from the active verified project only."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path

from fastapi import HTTPException
from shapely import force_2d, from_geojson, union_all
from shapely.geometry import mapping, shape

from desktop.backend.boundary_export import _decode, _snapshot
from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file
from desktop.backend.routers.diagnosis import get_analysis_map
from src.core.runtime_adapter import get_active_project_id
from src.core.spatial_engine_v2 import get_spatial_engine_v2

MAX_PROJECT_FEATURES = 3000
MAX_RAW_BYTES = 6 * 1024 * 1024


def _id(kind, *parts):
    return kind + "_" + sha256("|".join(str(x) for x in parts).encode("utf-8")).hexdigest()[:20]


def _explicit_layer(db, layer):
    """Never treat a demo/seed or the absence of a planning label as evidence."""
    row = db.execute(
        "SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key=?",
        ["layer_source_" + layer],
    ).fetchone()
    if not row or layer not in ("roads", "gvi", "buildings"):
        return False
    meta = json.loads(row[0])
    if not isinstance(meta, dict) or not meta.get("file") or not meta.get("count"):
        return False
    return db.execute(f"SELECT count(*) FROM main.{layer}").fetchone()[0] == meta["count"]


def _syntax_eligible(segment, *, roads_imported, osm_included):
    """Eligible for syntax screening only. Not proof of pedestrian access."""
    source = segment.get("data_source")
    sourced = (source == "user" and roads_imported) or (source == "osm_context" and osm_included)
    return sourced and segment.get("planning_label") is False


def _scope_build(engine, pid, revision, version, skill_id):
    from src.config.paths import GIS_DIR
    rows = _snapshot(engine, pid, revision)
    if len(rows) > MAX_PROJECT_FEATURES or sum(len(wkb) for _, _, wkb in rows) > MAX_RAW_BYTES:
        raise HTTPException(413, "研究红线复杂度超出本轮验收范围。")
    with closing(engine._connections[pid].cursor()) as db:
        entry = db.execute("SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key='layer_source_boundary'").fetchone()
        provenance = json.loads(entry[0]) if entry else {}
        origin = provenance.get("origin") if isinstance(provenance, dict) else None
        is_preset_seed = origin == "preset_seed"
        if (not isinstance(provenance, dict) or origin not in ("explicit_import", "preset_seed")
                or provenance.get("revision") != revision or provenance.get("count") != len(rows)):
            raise HTTPException(
                409,
                "无法核实当前红线来源，请在「数据与底图」导入或手绘保存自己的红线，或通过 AI 助手确认预设红线。",
            )
        area = union_all([force_2d(x) for x in _decode(rows)])
        demo = force_2d(from_geojson((GIS_DIR / "Boundary_Scope.geojson").read_bytes()))
        if area.is_empty or not area.is_valid or area.equals(demo):
            raise HTTPException(409, "当前范围不是可用于本次工作的非示范红线。")
        features = []
        credentials = {}
        def add(kind, source_id, geom, **extra):
            if not area.intersects(geom):
                return
            if len(features) >= MAX_PROJECT_FEATURES:
                raise HTTPException(413, "区域对象过多，请在更小的研究范围内试用。")
            ref = _id(kind, pid, source_id, geom.normalize().wkb_hex)
            ev = _id("ev", pid, kind, source_id, version, revision)
            props = {"feature_ref": ref, "kind": kind, "evidence_refs": [ev], **extra}
            features.append({"type": "Feature", "id": ref, "properties": props, "geometry": mapping(geom)})
        if skill_id == "renewal_variants" and engine._table_exists(db, "buildings"):
            # Spatial prefilter retains original complete building shapes; no MVT or clipped floor defaults.
            building_rows = db.execute("""
                SELECT bldg_id, ST_AsGeoJSON(geom) FROM main.buildings
                WHERE geom IS NOT NULL AND ST_IsValid(geom)
                  AND ST_Intersects(geom, ST_GeomFromText(?)) AND ST_Dimension(geom)=2
                ORDER BY bldg_id LIMIT ?
            """, [area.wkt, MAX_PROJECT_FEATURES+1]).fetchall()
            if len(building_rows) > MAX_PROJECT_FEATURES or sum(len(g) for _,g in building_rows) > MAX_RAW_BYTES:
                raise HTTPException(413, "区域建筑数据超出试用规模。")
            if building_rows and not _explicit_layer(db, "buildings"):
                raise HTTPException(422, "当前建筑缺少本项目的导入来源，请导入现场建筑后重试。")
            for bid, raw in building_rows:
                g = force_2d(shape(json.loads(raw)))
                crosses = not area.covers(g)
                add("building", bid, g, locked=crosses, crosses_boundary=crosses,
                    verified=False, protection_status="unknown")
        if skill_id == "street_diagnosis":
            result = get_analysis_map(pid)
            if result.get("project_version") != version:
                raise HTTPException(409, "诊断时数据已更新，请重开运行。")
            if sum(len(result.get(k, ())) for k in ("segments", "points")) > MAX_PROJECT_FEATURES:
                raise HTTPException(413, "诊断数据超出 R0 范围，请选更小的项目。")
            if not result.get("segments"):
                if result.get("roads"):
                    raise HTTPException(422, "已有道路，但当前范围暂无有效 R800。请在空间句法中核对范围，重新计算后再筛查。")
                raise HTTPException(422, "请先导入现状道路并运行空间句法，再补充绿视率采样。")
            roads_imported = _explicit_layer(db, "roads")
            gvi_imported = _explicit_layer(db, "gvi")
            for item in result["segments"]:
                source = item.get("data_source")
                eligible = _syntax_eligible(
                    item, roads_imported=roads_imported,
                    osm_included=result.get("syntax", {}).get("include_osm_context") is True,
                )
                add("road", item["id"], force_2d(shape(item["geometry"])), r800=item.get("int_r800"),
                    verified=eligible,
                    syntax_source=source, planning_label=item.get("planning_label"))
            if not features:
                raise HTTPException(422, "本次句法路段不在项目红线内，请调整计算范围后重试。")
            for item in result.get("points", []):
                add("gvi", item["id"], shape({"type":"Point","coordinates":item["position"]}),
                    gvi_pct=item.get("gvi"), verified=gvi_imported and item.get("gvi") is not None)
        if not features:
            msg = "缺少现状建筑" if skill_id == "renewal_variants" else "缺少当前版本的句法或绿视率"
            raise HTTPException(422, msg + "，没有改用示范数据。")
        observations = ["Existing dataset has no verified gate permissions."]
        if is_preset_seed:
            observations.append("当前使用教学预设红线（preset_seed），建议在确认或重绘正式红线后再用于最终成果交付。")
        scope_payload = {
            "scope_ref": _id("scope",pid,version,revision), "confirmed":True, "crs":"EPSG:4326",
            "boundary": mapping(area), "features": {"type":"FeatureCollection","features":features},
            "walk_network": None, "walk_request": None, "evidence": credentials,
            "observations": observations,
        }
        if is_preset_seed:
            scope_payload["preset_boundary_warning"] = True
        return scope_payload


def active_project(pid=None):
    from desktop.backend.project_layer_settings import ProjectId
    from pydantic import TypeAdapter, ValidationError

    if pid is None:
        pid = get_active_project_id()
    try:
        pid = TypeAdapter(ProjectId).validate_python(pid)
        engine = get_spatial_engine_v2()
        with engine._lock:
            folder = _active_dir(engine, pid)
        return engine, pid, folder
    except (LayerConflict, OSError, ValueError, KeyError, ValidationError):
        raise HTTPException(409, "当前工程已切换或不可用。") from None


def load_scope(pid, revision, version, skill_id):
    engine, pid, folder = active_project(pid)
    with engine._get_project_lock(pid), engine._lock:
        _active_dir(engine, pid)
        if not revision or engine.get_project_version(pid) != version:
            raise HTTPException(409, "工程或研究红线版本已变更，请刷新重试。")
        scope = _scope_build(engine, pid, revision, version, skill_id)
        scope["data_digest"] = sha256(json.dumps(scope, ensure_ascii=False, sort_keys=True,
                                                  separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
    return scope, folder


def validate_scope(pid, revision, version, skill_id, expected_digest):
    scope, _ = load_scope(pid, revision, version, skill_id)
    if scope["data_digest"] != expected_digest:
        raise HTTPException(409, "原始数据发生变化，旧比选结果和回执不可采纳。")
