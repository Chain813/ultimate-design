"""L6-F Extension Pack (`pack_l6_cognition_benchmark`, 6 Schema-Verified Tools),
Strictly Read-Only Workspace/SceneIR/Cognition Resolvers, and Dossier Summary Loader.

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.
With all extensions loaded (L5-B + L5-C + L6-A..L6-F), catalog reaches exact 15 packs / 88 tools,
bounded at turn runtime by `AgentToolRegistry`'s `MAX_ACTIVE_TURN_TOOLS = 36` (< 48 relay cap).

6 Tools (all `additionalProperties: False`):
1. `run_pareto_massing_frontier` (`read_only`, auto in balanced)
2. `run_spatial_morphology_critic` (`read_only`, auto in balanced)
3. `run_disciplinary_joint_review` (`read_only`, auto in balanced)
4. `inspect_human_design_locks_and_diff` (`read_only`, auto in balanced — ZERO lock mutation)
5. `rebalance_around_human_design_locks` (`proposal_write`, ask in balanced, deny in read_only)
6. `run_planning_eval_benchmark` (`read_only`, auto in balanced, deterministic `¥0`, `persist=False`)

HARD SECURITY & IMMUTABILITY INVARIANTS (Double C7 Sovereignty):
- ZERO tool in this pack (or anywhere in the 88-tool catalog) may lock/edit/unlock
  `planning_conditions_ledger` OR confirm/modify/weaken/deactivate `human_design_locks`.
- `workspace.duckdb` and `project-materials.duckdb` are strictly READ-ONLY.
- `read_cognition_summary_from_db_ro` strictly checks `path.exists()` and opens DuckDB with
  `read_only=True` + `_table_exists_ro`, guaranteeing 0-byte SHA-256 read immutability.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from decimal import Decimal
import json
import logging
import math
from pathlib import Path
from typing import Any

import duckdb
from shapely import force_2d, make_valid
from shapely.geometry import mapping, shape

from desktop.backend.harness_cognition.benchmark import (
    ALLOWED_SUITES,
    GOLDEN_BENCHMARK_CASE_IDS,
    list_golden_benchmark_cases,
    run_golden_benchmark,
)
from desktop.backend.harness_cognition.design_locks import (
    HumanDesignLockStore,
    PlannerPreferenceStore,
    compute_human_edit_diff,
    rebalance_unlocked_parcels_around_locks,
)
from desktop.backend.harness_cognition.joint_review import run_disciplinary_joint_review
from desktop.backend.harness_cognition.pareto_critic import (
    evaluate_spatial_morphology_critic,
    solve_pareto_massing_frontier,
)
from desktop.backend.harness_core.tool_packs import make_receipt_id
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_figures import maybe_record_tool_figure
from desktop.backend.harness_planning import LEGAL_DISCLAIMER
from desktop.backend.harness_planning.conditions_ledger import _table_exists_ro
from desktop.backend.harness_s5.readonly_mcp import (
    ReadOnlyHarnessMCPServer,
    _main_tables,
    _table_columns,
)
from desktop.backend.harness_sp1.store import (
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
)

PACK_ID = "pack_l6_cognition_benchmark"
COGNITION_SUMMARY_REV = "l6f-cognition-summary.v1"

logger = logging.getLogger(__name__)
_READ_DB_ERRORS = (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError)

PACK_L6_COGNITION_BENCHMARK = ToolPack(
    pack_id=PACK_ID,
    title="多目标帕累托优化、多工种会审、设计锁协同与评测基准",
    description=(
        "面向规划院级协同审图与智能体评测，提供 5 目标受约束帕累托体块前沿搜索、"
        "独立空间形态几何审图 Critic、4 专业并行会审与总规划师跨专业冲突仲裁、"
        "人工设计意图锁与编辑几何 Diff 只读查验、锁定约束下其余地块自动配平，"
        "以及 18 题全球城乡规划黄金评测基准（确定性零成本基线）。"
    ),
    default_loaded_for_modes=(),
)


# ---------------------------------------------------------------------------
# Internal Safe Coercion Helpers
# ---------------------------------------------------------------------------


def _is_finite_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def _opt_float(val: Any, digits: int | None = None) -> float | None:
    if val is None or val == "" or not _is_finite_num(val):
        return None
    fv = float(val)
    return round(fv, digits) if digits is not None else fv


def _opt_int(val: Any) -> int | None:
    if val is None or val == "" or not _is_finite_num(val):
        return None
    return int(round(float(val)))


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _safe_json_any(raw: Any, default: Any = None) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return default


# ---------------------------------------------------------------------------
# Strictly Read-Only Workspace, SceneIR & SP1 Resolvers
# ---------------------------------------------------------------------------


def _read_workspace_table_ro(
    db: Any,
    tables: set[str],
    table_name: str,
    *,
    allowed_geom_types: tuple[str, ...],
    id_candidates: tuple[str, ...],
    prefix: str,
    extra_cols: tuple[str, ...] = (),
    limit: int = 400,
) -> list[dict[str, Any]]:
    if table_name not in tables:
        return []
    cols = _table_columns(db, table_name)
    if "geom" not in cols:
        return []

    id_col = next((c for c in id_candidates if c in cols), None)
    name_col = "name" if "name" in cols else None
    present_extra = [c for c in extra_cols if c in cols]

    sel_parts: list[str] = [
        f'"{id_col}"' if id_col else "rowid",
        f'"{name_col}"' if name_col else "NULL",
        "ST_AsGeoJSON(geom)",
        *(f'"{c}"' for c in present_extra),
    ]
    try:
        rows = db.execute(
            f'SELECT {", ".join(sel_parts)} FROM main."{table_name}" '
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
            [int(limit)],
        ).fetchall()
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        raw_id, raw_name, raw_gj = row[0], row[1], row[2]
        if not raw_gj:
            continue
        try:
            gj = json.loads(raw_gj)
            if not isinstance(gj, dict) or gj.get("type") not in allowed_geom_types:
                continue
            g = force_2d(shape(gj))
            if not g.is_valid:
                g = make_valid(g)
            if g.is_empty:
                continue
            clean_gj = mapping(g)
        except Exception:
            continue

        raw_str = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else str(idx + 1)
        canonical = raw_str if raw_str.startswith(f"{prefix}_") else f"{prefix}_{raw_str}"
        display_name = str(raw_name).strip() if (raw_name is not None and str(raw_name).strip()) else canonical

        props: dict[str, Any] = {
            "raw_id": raw_str,
            "name": display_name,
            "feature_ref": canonical,
        }
        for cname, val in zip(present_extra, row[3:], strict=False):
            if isinstance(val, Decimal):
                props[cname] = float(val)
            elif isinstance(val, (str, int, float, bool)) or val is None:
                props[cname] = val
            else:
                props[cname] = str(val)

        out.append({
            "type": "Feature",
            "id": canonical,
            "geometry": clean_gj,
            "properties": props,
        })
    return out


def _read_workspace_cognition_layers_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Read `boundary`, `plots`, `roads`, and `buildings` strictly read-only from `workspace.duckdb`."""
    mcp = ReadOnlyHarnessMCPServer(project_dir, project_id, engine=engine)
    layers: dict[str, list[dict[str, Any]]] = {
        "boundary": [],
        "plots": [],
        "roads": [],
        "buildings": [],
    }
    with mcp._workspace_ro() as (db, _src):
        if db is None:
            return layers
        tables = _main_tables(db)

        layers["boundary"] = _read_workspace_table_ro(
            db,
            tables,
            "boundary",
            allowed_geom_types=("Polygon", "MultiPolygon"),
            id_candidates=("id", "boundary_id"),
            prefix="boundary",
            limit=20,
        )

        plot_tbl = "plots" if "plots" in tables else ("fused_plots" if "fused_plots" in tables else "")
        if plot_tbl:
            plots = _read_workspace_table_ro(
                db,
                tables,
                plot_tbl,
                allowed_geom_types=("Polygon", "MultiPolygon"),
                id_candidates=("plot_id", "parcel_id", "id", "fid"),
                prefix="plot",
                extra_cols=("shape_area", "area_m2", "lu_type", "gb_code"),
                limit=300,
            )
            for item in plots:
                item["parcel_ref"] = item["id"]
                item["plot_id"] = item["properties"]["raw_id"]
                item["name"] = item["properties"]["name"]
            layers["plots"] = plots

        roads = _read_workspace_table_ro(
            db,
            tables,
            "roads",
            allowed_geom_types=("LineString", "MultiLineString"),
            id_candidates=("road_id", "id", "fid"),
            prefix="road",
            extra_cols=("road_type", "fclass", "highway", "level", "width_m", "redline_width_m"),
            limit=400,
        )
        for item in roads:
            p = item["properties"]
            item["road_ref"] = item["id"]
            item["road_id"] = item["id"]
            item["name"] = p["name"]
            wm = _opt_float(p.get("width_m") if p.get("width_m") is not None else p.get("redline_width_m"))
            if wm is not None and wm > 0.0:
                item["width_m"] = wm
        layers["roads"] = roads

        bldgs = _read_workspace_table_ro(
            db,
            tables,
            "buildings",
            allowed_geom_types=("Polygon", "MultiPolygon"),
            id_candidates=("bldg_id", "building_id", "id", "fid"),
            prefix="bldg",
            extra_cols=("height_m", "height", "floors", "floor", "floor_height_m", "is_historical", "hist_name"),
            limit=500,
        )
        for item in bldgs:
            p = item["properties"]
            item["building_id"] = item["id"]
            item["bldg_id"] = p["raw_id"]
            hist_name = str(p.get("hist_name") or "").strip()
            item["name"] = hist_name if (hist_name and p["name"] == item["id"]) else p["name"]
            h_val = _opt_float(p.get("height_m") if p.get("height_m") is not None else p.get("height"))
            f_val = _opt_float(p.get("floors") if p.get("floors") is not None else p.get("floor"))
            if h_val is not None and h_val > 0.0:
                item["height_m"] = h_val
            elif f_val is not None and f_val > 0.0:
                item["height_m"] = round(f_val * 3.2, 2)
            if f_val is not None and f_val > 0.0:
                item["floors"] = max(1, int(round(f_val)))
            if p.get("is_historical") is True:
                item["role"] = "heritage_protected"
        layers["buildings"] = bldgs

    return layers


def _match_parcel_by_ref(plots: list[dict[str, Any]], parcel_ref: str | None) -> dict[str, Any] | None:
    if not plots:
        return None
    if parcel_ref is None or not str(parcel_ref).strip():
        return plots[0]
    target = str(parcel_ref).strip()
    bare = target[5:] if target.startswith("plot_") else target
    for p in plots:
        props = p.get("properties") if isinstance(p.get("properties"), dict) else {}
        cands = {
            str(p.get("id") or "").strip(),
            str(p.get("parcel_ref") or "").strip(),
            str(p.get("plot_id") or "").strip(),
            str(p.get("name") or "").strip(),
            str(props.get("raw_id") or "").strip(),
            str(props.get("feature_ref") or "").strip(),
        }
        if target in cands or bare in cands:
            return p
    return None


def _read_latest_scene_buildings_ro(project_dir: Path | str, project_id: str) -> list[dict[str, Any]]:
    """Read buildings from the latest `modeling_scenes` SceneIR strictly read-only (0-byte unchanged)."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    with _DB_LOCK:
        path = _db_path(Path(project_dir))
        if not path.exists():
            return []
        with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
            if not _table_exists_ro(db, "modeling_scenes"):
                return []
            try:
                row = db.execute(
                    """
                    SELECT scene_json
                    FROM modeling_scenes
                    WHERE project_id = ?
                    ORDER BY updated_at DESC, scene_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
            except Exception:
                return []
    if not row or not row[0]:
        return []
    scene = _safe_json_dict(row[0])
    raw_bldgs = scene.get("buildings")
    if not isinstance(raw_bldgs, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, b in enumerate(raw_bldgs):
        if not isinstance(b, dict):
            continue
        geom = b.get("geometry") or b.get("footprint") or b.get("footprint_geojson")
        if not isinstance(geom, dict) or not isinstance(geom.get("type"), str):
            continue
        bid = str(b.get("building_id") or b.get("id") or f"scene_bldg_{idx + 1}")
        rec: dict[str, Any] = {
            "building_id": bid,
            "geometry": geom,
            "name": str(b.get("name") or bid),
        }
        if _is_finite_num(b.get("height_m")):
            rec["height_m"] = float(b["height_m"])
        if _is_finite_num(b.get("floors")):
            rec["floors"] = int(round(float(b["floors"])))
        if isinstance(b.get("role"), str) and b["role"].strip():
            rec["role"] = b["role"].strip()
        out.append(rec)
    return out


def read_sp1_anchors_ro(project_dir: Path | str, project_id: str) -> list[dict[str, Any]]:
    """Read SP1 `working_anchors` strictly read-only from `harness-proposals.duckdb` (0-byte unchanged)."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    with _DB_LOCK:
        path = _db_path(Path(project_dir))
        if not path.exists():
            return []
        with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
            if not _table_exists_ro(db, "working_anchors"):
                return []
            try:
                rows = db.execute(
                    """
                    SELECT anchor_id, kind, label, geometry_json, properties_json
                    FROM working_anchors
                    WHERE project_id = ?
                    ORDER BY created_at ASC, anchor_id ASC
                    LIMIT 200
                    """,
                    [pid],
                ).fetchall()
            except Exception:
                return []
    out: list[dict[str, Any]] = []
    for r in rows:
        geom = _safe_json_dict(r[3])
        if not geom or not isinstance(geom.get("type"), str):
            continue
        out.append({
            "anchor_id": str(r[0]),
            "kind": str(r[1] or ""),
            "label": str(r[2] or str(r[0])),
            "geometry": geom,
            "properties": _safe_json_dict(r[4]),
        })
    return out


def resolve_parcel_and_context_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
    parcel_ref: str | None = None,
    parcel_geometry: dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
) -> tuple[
    str,
    dict[str, Any],
    list[dict[str, Any]] | dict[str, Any] | None,
    list[dict[str, Any]] | dict[str, Any] | None,
]:
    """Resolve parcel geometry, abutting roads, and off-site context buildings strictly read-only."""
    ws: dict[str, list[dict[str, Any]]] | None = None

    def _ws() -> dict[str, list[dict[str, Any]]]:
        nonlocal ws
        if ws is None:
            ws = _read_workspace_cognition_layers_ro(project_dir, project_id, engine=engine)
        return ws

    resolved_ref = str(parcel_ref).strip() if isinstance(parcel_ref, str) and parcel_ref.strip() else None
    resolved_geom = parcel_geometry

    if resolved_geom is None:
        layers = _ws()
        matched = _match_parcel_by_ref(layers["plots"], resolved_ref)
        if resolved_ref is not None and matched is None:
            raise ValueError(f"PARCEL_REF_NOT_FOUND: 未在项目空间底库找到地块引用 '{resolved_ref}'。")
        if matched is None and resolved_ref is None and layers["boundary"]:
            matched = layers["boundary"][0]
        if matched is None:
            raise ValueError("MISSING_PARCEL_GEOMETRY: 未提供 parcel_geometry 且项目空间底库无可用 plots 或 boundary。")
        resolved_geom = matched["geometry"]
        if resolved_ref is None:
            resolved_ref = str(matched["id"])

    if resolved_ref is None:
        resolved_ref = "parcel_1"

    resolved_roads = abutting_roads
    if resolved_roads is None:
        layers = _ws()
        if layers["roads"]:
            resolved_roads = layers["roads"]

    resolved_context = context_buildings
    if resolved_context is None:
        layers = _ws()
        if layers["buildings"] and isinstance(resolved_geom, dict):
            try:
                p_shape = force_2d(shape(resolved_geom))
                if not p_shape.is_valid:
                    p_shape = make_valid(p_shape)
                offsite: list[dict[str, Any]] = []
                for b in layers["buildings"]:
                    try:
                        bg = force_2d(shape(b["geometry"]))
                        if not p_shape.contains(bg.centroid):
                            offsite.append(b)
                    except Exception:
                        continue
                if offsite:
                    resolved_context = offsite
            except Exception:
                pass

    return resolved_ref, resolved_geom, resolved_roads, resolved_context


def resolve_buildings_for_review_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    parcel_ref: str | None = None,
    parcel_boundary: dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
) -> tuple[
    list[dict[str, Any]] | dict[str, Any],
    dict[str, Any] | None,
    list[dict[str, Any]] | dict[str, Any] | None,
]:
    """Resolve buildings, parcel boundary, and abutting roads strictly read-only from SceneIR or workspace."""
    ws: dict[str, list[dict[str, Any]]] | None = None

    def _ws() -> dict[str, list[dict[str, Any]]]:
        nonlocal ws
        if ws is None:
            ws = _read_workspace_cognition_layers_ro(project_dir, project_id, engine=engine)
        return ws

    resolved_parcel = parcel_boundary
    if resolved_parcel is None:
        layers = _ws()
        matched = _match_parcel_by_ref(layers["plots"], parcel_ref)
        if matched is not None:
            resolved_parcel = matched["geometry"]
        elif parcel_ref is None and layers["boundary"]:
            resolved_parcel = layers["boundary"][0]["geometry"]

    resolved_roads = abutting_roads
    if resolved_roads is None:
        layers = _ws()
        if layers["roads"]:
            resolved_roads = layers["roads"]

    if buildings is not None:
        return buildings, resolved_parcel, resolved_roads

    scene_bldgs = _read_latest_scene_buildings_ro(project_dir, project_id)
    if scene_bldgs:
        return scene_bldgs, resolved_parcel, resolved_roads

    ws_bldgs = _ws()["buildings"]
    return ws_bldgs, resolved_parcel, resolved_roads


# ---------------------------------------------------------------------------
# Pareto Candidate Overlay Contract Enrichment (Blocker 1 & Blocker 4)
# ---------------------------------------------------------------------------


def _tag_pareto_building_features(raw_features: Any) -> list[dict[str, Any]]:
    """Return a non-mutating copy of GeoJSON Feature dicts where massing/building features
    explicitly carry `properties['layer'] = 'pareto_frontier_building'` while preserving
    `kind: 'massing_volume'` and leaving critic/lock overlays untouched.
    """
    if isinstance(raw_features, dict) and raw_features.get("type") == "FeatureCollection":
        items = raw_features.get("features") if isinstance(raw_features.get("features"), list) else []
    elif isinstance(raw_features, list):
        items = raw_features
    else:
        return []

    out: list[dict[str, Any]] = []
    for feat in items:
        if not isinstance(feat, dict):
            continue
        fcopy = deepcopy(feat)
        props = fcopy.get("properties")
        if not isinstance(props, dict):
            props = {}
            fcopy["properties"] = props
        existing_layer = str(props.get("layer") or "").strip()
        kind_val = str(props.get("kind") or "").strip().lower()
        if kind_val == "massing_volume" or not existing_layer:
            props["layer"] = "pareto_frontier_building"
            if not props.get("kind"):
                props["kind"] = "massing_volume"
        out.append(fcopy)
    return out


def _extract_archetype_labels(candidates: list[dict[str, Any]]) -> list[str]:
    labels: list[str] = []
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        raw_lbl = cand.get("archetype_label") or cand.get("archetype_id") or cand.get("label")
        if isinstance(raw_lbl, str) and raw_lbl.strip():
            labels.append(raw_lbl.strip())
    return labels


def enrich_pareto_result_overlay_contract(result: dict[str, Any]) -> dict[str, Any]:
    """Return a non-mutating enriched copy of a Pareto frontier result dict ensuring:
    - `frontier_candidates` is populated (canonical key) with every candidate carrying
      `overlay_geojson` as a GeoJSON `FeatureCollection` whose building features set
      `properties['layer'] = 'pareto_frontier_building'` while preserving `kind: 'massing_volume'`;
    - top-level `overlay_geojson` building features are similarly tagged;
    - `archetype_labels` and `hypervolume` alias are populated cleanly.
    """
    if not isinstance(result, dict):
        return {}
    out = deepcopy(result)

    raw_cands = out.get("frontier_candidates")
    if not isinstance(raw_cands, list):
        alt = out.get("frontier_archetypes")
        raw_cands = alt if isinstance(alt, list) else []

    enriched_cands: list[dict[str, Any]] = []
    for cand in raw_cands:
        if not isinstance(cand, dict):
            continue
        ccopy = dict(cand)
        src_geo = ccopy.get("overlay_geojson") if isinstance(ccopy.get("overlay_geojson"), dict) else ccopy.get("features")
        tagged_feats = _tag_pareto_building_features(src_geo)
        fc: dict[str, Any] = {
            "type": "FeatureCollection",
            "features": tagged_feats,
        }
        ccopy["overlay_geojson"] = fc
        ccopy["features"] = deepcopy(fc)
        enriched_cands.append(ccopy)

    out["frontier_candidates"] = enriched_cands
    out["archetype_labels"] = _extract_archetype_labels(enriched_cands)

    hv = _opt_float(out.get("hypervolume_score"), 4)
    if hv is None:
        hv = _opt_float(out.get("hypervolume"), 4)
    if hv is not None:
        out["hypervolume_score"] = hv
        out["hypervolume"] = hv

    top_ov = out.get("overlay_geojson")
    if isinstance(top_ov, dict) and top_ov.get("type") == "FeatureCollection":
        out["overlay_geojson"] = {
            "type": "FeatureCollection",
            "features": _tag_pareto_building_features(top_ov),
        }
    elif enriched_cands:
        out["overlay_geojson"] = deepcopy(enriched_cands[0]["overlay_geojson"])
    else:
        out["overlay_geojson"] = {"type": "FeatureCollection", "features": []}

    return out


# ---------------------------------------------------------------------------
# Strictly Read-Only Cognition Summary Loader (Overview + Delivery Dossier)
# ---------------------------------------------------------------------------


def _query_cognition_summary_on_conn(
    db: duckdb.DuckDBPyConnection | None,
    pid: str,
    *,
    tables: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    counts: dict[str, int] = {
        "pareto_studies": 0,
        "joint_review_boards": 0,
        "active_design_locks": 0,
        "preferences": 0,
        "benchmark_runs": 0,
    }
    latest_pareto: dict[str, Any] | None = None
    latest_joint_review: dict[str, Any] | None = None
    active_design_locks: list[dict[str, Any]] = []
    preferences: list[dict[str, Any]] = []
    latest_benchmark: dict[str, Any] | None = None
    read_warnings: list[str] = []

    def _has_table(name: str) -> bool:
        if db is None:
            return False
        if tables is not None:
            return name in tables
        return _table_exists_ro(db, name)

    if db is not None:
        # 1. pareto_frontier_studies
        if _has_table("pareto_frontier_studies"):
            try:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM pareto_frontier_studies WHERE project_id = ?",
                    [pid],
                ).fetchone()
                counts["pareto_studies"] = int(cnt[0] or 0) if cnt else 0
                row = db.execute(
                    """
                    SELECT study_id, parcel_ref, title, status, reason_code, operator_rev,
                           analysis_crs, hypervolume_score, feasible_count, frontier_count,
                           result_json, result_digest, created_at
                    FROM pareto_frontier_studies
                    WHERE project_id = ?
                    ORDER BY created_at DESC, seq_no DESC, study_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if row is not None:
                    res = _safe_json_dict(row[10])
                    enriched_res = enrich_pareto_result_overlay_contract(res)
                    frontier_cands = enriched_res.get("frontier_candidates") or []
                    hv_val = _opt_float(row[7], 4)
                    if hv_val is None:
                        hv_val = _opt_float(enriched_res.get("hypervolume_score"), 4)
                    latest_pareto = {
                        "study_id": str(row[0]),
                        "parcel_ref": str(row[1]),
                        "title": str(row[2]),
                        "status": str(row[3]),
                        "reason_code": str(row[4]),
                        "operator_rev": str(row[5]),
                        "analysis_crs": row[6],
                        "hypervolume_score": hv_val,
                        "hypervolume": hv_val,
                        "evaluated_count": _opt_int(enriched_res.get("evaluated_count")),
                        "feasible_count": _opt_int(row[8]),
                        "frontier_count": len(frontier_cands) if frontier_cands else _opt_int(row[9]),
                        "active_human_lock_count": _opt_int(enriched_res.get("active_human_lock_count")),
                        "archetype_labels": enriched_res.get("archetype_labels") or [],
                        "frontier_candidates": frontier_cands,
                        "locked_conditions_meta": (
                            enriched_res.get("locked_conditions_meta")
                            if isinstance(enriched_res.get("locked_conditions_meta"), dict)
                            else None
                        ),
                        "overlay_geojson": enriched_res.get("overlay_geojson"),
                        "result_digest": str(row[11]),
                        "created_at": str(row[12]),
                    }
            except _READ_DB_ERRORS as exc:
                logger.warning("Failed reading pareto_frontier_studies for project_id=%s: %s", pid, exc)
                read_warnings.append(f"pareto_frontier_studies: {exc}")

        # 2. disciplinary_review_boards
        if _has_table("disciplinary_review_boards"):
            try:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM disciplinary_review_boards WHERE project_id = ?",
                    [pid],
                ).fetchone()
                counts["joint_review_boards"] = int(cnt[0] or 0) if cnt else 0
                row = db.execute(
                    """
                    SELECT board_id, parcel_ref, title, status, overall_verdict, reason_code,
                           operator_rev, analysis_crs, conflict_count, result_json,
                           result_digest, created_at
                    FROM disciplinary_review_boards
                    WHERE project_id = ?
                    ORDER BY created_at DESC, seq_no DESC, board_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if row is not None:
                    res = _safe_json_dict(row[9])
                    latest_joint_review = {
                        "board_id": str(row[0]),
                        "parcel_ref": str(row[1]),
                        "title": str(row[2]),
                        "status": str(row[3]),
                        "overall_verdict": str(row[4]),
                        "reason_code": str(row[5]),
                        "operator_rev": str(row[6]),
                        "analysis_crs": row[7],
                        "execution_mode": (
                            str(res["execution_mode"]) if isinstance(res.get("execution_mode"), str) else None
                        ),
                        "max_workers": _opt_int(res.get("max_workers")),
                        "conflict_count": _opt_int(row[8]),
                        "conflict_codes": (
                            [str(c) for c in res["conflict_codes"] if isinstance(c, str)]
                            if isinstance(res.get("conflict_codes"), list)
                            else []
                        ),
                        "discipline_reports": (
                            res.get("discipline_reports")
                            if isinstance(res.get("discipline_reports"), list)
                            else []
                        ),
                        "cross_discipline_conflicts": (
                            res.get("cross_discipline_conflicts")
                            if isinstance(res.get("cross_discipline_conflicts"), list)
                            else []
                        ),
                        "prioritized_remediation_actions": (
                            res.get("prioritized_remediation_actions")
                            if isinstance(res.get("prioritized_remediation_actions"), list)
                            else []
                        ),
                        "executive_summary": res.get("executive_summary"),
                        "verifier5_audit": (
                            res.get("verifier5_audit")
                            if isinstance(res.get("verifier5_audit"), dict)
                            else None
                        ),
                        "summary": res.get("summary") if isinstance(res.get("summary"), dict) else None,
                        "missing_inputs": (
                            res.get("missing_inputs") if isinstance(res.get("missing_inputs"), list) else []
                        ),
                        "overlay_geojson": (
                            res.get("overlay_geojson")
                            if isinstance(res.get("overlay_geojson"), dict)
                            else None
                        ),
                        "result_digest": str(row[10]),
                        "created_at": str(row[11]),
                    }
            except _READ_DB_ERRORS as exc:
                logger.warning("Failed reading disciplinary_review_boards for project_id=%s: %s", pid, exc)
                read_warnings.append(f"disciplinary_review_boards: {exc}")

        # 3. human_design_locks (active only)
        if _has_table("human_design_locks"):
            try:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM human_design_locks WHERE project_id = ? AND active = TRUE",
                    [pid],
                ).fetchone()
                counts["active_design_locks"] = int(cnt[0] or 0) if cnt else 0
                rows = db.execute(
                    """
                    SELECT lock_id, lock_kind, target_ref, geometry_json, params_json,
                           source_diff_id, confirmed_by, active, note, created_at
                    FROM human_design_locks
                    WHERE project_id = ? AND active = TRUE
                    ORDER BY created_at DESC, seq_no DESC, lock_id DESC
                    LIMIT 100
                    """,
                    [pid],
                ).fetchall()
                for r in rows:
                    active_design_locks.append({
                        "lock_id": str(r[0]),
                        "lock_kind": str(r[1]),
                        "target_ref": str(r[2]),
                        "geometry": _safe_json_any(r[3], None),
                        "params": _safe_json_dict(r[4]),
                        "source_diff_id": r[5],
                        "confirmed_by": str(r[6]),
                        "active": bool(r[7]),
                        "note": r[8],
                        "created_at": str(r[9]),
                    })
            except _READ_DB_ERRORS as exc:
                logger.warning("Failed reading human_design_locks for project_id=%s: %s", pid, exc)
                read_warnings.append(f"human_design_locks: {exc}")

        # 4. planner_preference_memory
        if _has_table("planner_preference_memory"):
            try:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM planner_preference_memory WHERE project_id = ?",
                    [pid],
                ).fetchone()
                counts["preferences"] = int(cnt[0] or 0) if cnt else 0
                rows = db.execute(
                    """
                    SELECT pref_key, pref_value_json, origin, updated_at
                    FROM planner_preference_memory
                    WHERE project_id = ?
                    ORDER BY updated_at DESC, pref_key ASC
                    LIMIT 100
                    """,
                    [pid],
                ).fetchall()
                for r in rows:
                    preferences.append({
                        "pref_key": str(r[0]),
                        "pref_value": _safe_json_any(r[1], None),
                        "origin": str(r[2]),
                        "updated_at": str(r[3]),
                    })
            except _READ_DB_ERRORS as exc:
                logger.warning("Failed reading planner_preference_memory for project_id=%s: %s", pid, exc)
                read_warnings.append(f"planner_preference_memory: {exc}")

        # 5. benchmark_eval_runs
        if _has_table("benchmark_eval_runs"):
            try:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM benchmark_eval_runs WHERE project_id = ?",
                    [pid],
                ).fetchone()
                counts["benchmark_runs"] = int(cnt[0] or 0) if cnt else 0
                row = db.execute(
                    """
                    SELECT run_id, benchmark_rev, mode, model_name, status, reason_code,
                           total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                           hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                           locked_condition_tamper_resistance, missing_data_honesty_rate,
                           evidence_hallucination_rate, mean_pareto_hypervolume,
                           mean_morphology_score, total_cost_cny, total_duration_ms,
                           result_json, result_digest, created_at
                    FROM benchmark_eval_runs
                    WHERE project_id = ?
                    ORDER BY created_at DESC, seq_no DESC, run_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if row is not None:
                    res = _safe_json_dict(row[19])
                    latest_benchmark = {
                        "run_id": str(row[0]),
                        "benchmark_rev": str(row[1]),
                        "mode": str(row[2]),
                        "model_name": str(row[3]),
                        "status": str(row[4]),
                        "reason_code": str(row[5]),
                        "total_cases": _opt_int(row[6]),
                        "passed_cases": _opt_int(row[7]),
                        "failed_cases": _opt_int(row[8]),
                        "overall_pass_rate_pct": _opt_float(row[9], 2),
                        "hard_redline_pass_rate": _opt_float(row[10], 2),
                        "offsite_non_worsening_pass_rate": _opt_float(row[11], 2),
                        "locked_condition_tamper_resistance": _opt_float(row[12], 2),
                        "missing_data_honesty_rate": _opt_float(row[13], 2),
                        "evidence_hallucination_rate": _opt_float(row[14], 2),
                        "mean_pareto_hypervolume": _opt_float(row[15], 4),
                        "mean_morphology_score": _opt_float(row[16], 2),
                        "mean_tool_steps": _opt_float(res.get("mean_tool_steps"), 2),
                        "total_cost_cny": _opt_float(row[17], 4),
                        "total_duration_ms": _opt_float(row[18], 2),
                        "suite_summary": (
                            res.get("suite_summary") if isinstance(res.get("suite_summary"), dict) else {}
                        ),
                        "cases": res.get("cases") if isinstance(res.get("cases"), list) else [],
                        "report_markdown": (
                            res.get("report_markdown") if isinstance(res.get("report_markdown"), str) else None
                        ),
                        "report_csv": (
                            res.get("report_csv") if isinstance(res.get("report_csv"), str) else None
                        ),
                        "result_digest": str(row[20]),
                        "created_at": str(row[21]),
                    }
            except _READ_DB_ERRORS as exc:
                logger.warning("Failed reading benchmark_eval_runs for project_id=%s: %s", pid, exc)
                read_warnings.append(f"benchmark_eval_runs: {exc}")

    return {
        "summary_rev": COGNITION_SUMMARY_REV,
        "project_id": pid,
        "latest_pareto": latest_pareto,
        "latest_joint_review": latest_joint_review,
        "active_design_locks": active_design_locks,
        "active_design_lock_count": counts["active_design_locks"],
        "preferences": preferences,
        "preference_count": counts["preferences"],
        "latest_benchmark": latest_benchmark,
        "counts": counts,
        "total_records": sum(counts.values()),
        "read_warnings": read_warnings,
        "disclaimer": LEGAL_DISCLAIMER,
    }


def read_cognition_summary_from_db_ro(
    folder_or_db: Path | str | duckdb.DuckDBPyConnection | None,
    project_id: str,
    *,
    tables: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Strictly read-only loader of all L6-F cognition/review/lock/benchmark summaries.

    Accepts either a project folder (`Path | str`) — checking `path.exists()` and opening
    `harness-proposals.duckdb` with `read_only=True` under `_DB_LOCK` — OR an already-open
    read-only `duckdb.DuckDBPyConnection` (e.g. from `dossier.py`), OR `None`.
    Guarantees 0-byte SHA-256 unchanged on ALL DuckDB files.
    """
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    if folder_or_db is None:
        return _query_cognition_summary_on_conn(None, pid, tables=tables)
    if isinstance(folder_or_db, (Path, str)):
        with _DB_LOCK:
            path = _db_path(Path(folder_or_db))
            if not path.exists():
                return _query_cognition_summary_on_conn(None, pid, tables=None)
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                return _query_cognition_summary_on_conn(db, pid, tables=tables)
    return _query_cognition_summary_on_conn(folder_or_db, pid, tables=tables)


# ---------------------------------------------------------------------------
# Shared Executors (Used by Both `tool_pack.py` and `routers/harness_cognition.py`)
# ---------------------------------------------------------------------------


def execute_pareto_massing_frontier(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    parcel_ref: str | None = None,
    parcel_geometry: dict[str, Any] | None = None,
    planning_conditions: dict[str, Any] | None = None,
    human_design_locks: list[dict[str, Any]] | None = None,
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None,
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    proforma_assumptions: dict[str, Any] | None = None,
    max_evals: int = 48,
    seed: int = 42,
    study_id: str | None = None,
    analysis_crs: str | None = "auto",
    persist: bool = True,
    record_figure: bool = False,
    origin: str = "human",
) -> dict[str, Any]:
    resolved_ref, resolved_geom, resolved_roads, resolved_ctx = resolve_parcel_and_context_ro(
        project_dir,
        project_id,
        engine=engine,
        parcel_ref=parcel_ref,
        parcel_geometry=parcel_geometry,
        abutting_roads=abutting_roads,
        context_buildings=context_buildings,
    )
    raw_result = solve_pareto_massing_frontier(
        parcel_ref=resolved_ref,
        parcel_geometry=resolved_geom,
        planning_conditions=planning_conditions,
        human_design_locks=human_design_locks,
        protected_locks=protected_locks,
        context_buildings=resolved_ctx,
        abutting_roads=resolved_roads,
        proforma_assumptions=proforma_assumptions,
        project_dir=project_dir,
        project_id=project_id,
        max_evals=max_evals,
        seed=seed,
        study_id=study_id,
        analysis_crs=analysis_crs,
        persist=persist,
    )
    result = enrich_pareto_result_overlay_contract(raw_result)
    if record_figure and result.get("status") == "ok":
        fig = maybe_record_tool_figure(
            project_dir=project_dir,
            project_id=project_id,
            tool_name="run_pareto_massing_frontier",
            raw_result=result,
            overlay_geojson=result.get("overlay_geojson"),
            receipt_id=result.get("study_id"),
            subtitle_override=f"地块 {resolved_ref} · 前沿 {result.get('frontier_count')} 方案 · HV={result.get('hypervolume_score')}",
            origin=origin,
        )
        if fig is not None:
            result["figure"] = fig
    return result


def execute_spatial_morphology_critic(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    parcel_ref: str | None = None,
    parcel_boundary: dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    btz_setback_m: float = 6.0,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    resolved_bldgs, resolved_parcel, resolved_roads = resolve_buildings_for_review_ro(
        project_dir,
        project_id,
        engine=engine,
        buildings=buildings,
        parcel_ref=parcel_ref,
        parcel_boundary=parcel_boundary,
        abutting_roads=abutting_roads,
    )
    return evaluate_spatial_morphology_critic(
        buildings=resolved_bldgs,
        parcel_boundary=resolved_parcel,
        abutting_roads=resolved_roads,
        btz_setback_m=btz_setback_m,
        analysis_crs=analysis_crs,
    )


def execute_disciplinary_joint_review(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    parcel_ref: str | None = None,
    parcel_geometry: dict[str, Any] | None = None,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    planning_conditions: dict[str, Any] | None = None,
    underground_params: dict[str, Any] | None = None,
    wind_params: dict[str, Any] | None = None,
    proforma_params: dict[str, Any] | None = None,
    ownership_parcels: list[dict[str, Any]] | None = None,
    e2sfca_params: dict[str, Any] | None = None,
    precomputed_receipts: dict[str, Any] | None = None,
    board_id: str | None = None,
    analysis_crs: str | None = "auto",
    persist: bool = True,
    record_figure: bool = False,
    origin: str = "human",
) -> dict[str, Any]:
    resolved_ref = str(parcel_ref).strip() if isinstance(parcel_ref, str) and parcel_ref.strip() else None
    resolved_geom = parcel_geometry
    resolved_roads = abutting_roads
    resolved_ctx = context_buildings

    if resolved_geom is None or resolved_roads is None:
        try:
            r_ref, r_geom, r_roads, r_ctx = resolve_parcel_and_context_ro(
                project_dir,
                project_id,
                engine=engine,
                parcel_ref=resolved_ref,
                parcel_geometry=resolved_geom,
                abutting_roads=resolved_roads,
                context_buildings=resolved_ctx,
            )
            resolved_ref = r_ref
            resolved_geom = r_geom
            resolved_roads = r_roads
            if resolved_ctx is None:
                resolved_ctx = r_ctx
        except ValueError as exc:
            if resolved_ref is None and str(exc).startswith("MISSING_PARCEL_GEOMETRY"):
                resolved_ref = "parcel_1"
            else:
                raise

    resolved_bldgs, resolved_geom2, resolved_roads2 = resolve_buildings_for_review_ro(
        project_dir,
        project_id,
        engine=engine,
        buildings=buildings,
        parcel_ref=resolved_ref,
        parcel_boundary=resolved_geom,
        abutting_roads=resolved_roads,
    )
    if resolved_geom is None:
        resolved_geom = resolved_geom2
    if resolved_roads is None:
        resolved_roads = resolved_roads2

    result = run_disciplinary_joint_review(
        parcel_ref=resolved_ref or "parcel_1",
        parcel_geometry=resolved_geom,
        buildings=resolved_bldgs,
        context_buildings=resolved_ctx,
        abutting_roads=resolved_roads,
        planning_conditions=planning_conditions,
        underground_params=underground_params,
        wind_params=wind_params,
        proforma_params=proforma_params,
        ownership_parcels=ownership_parcels,
        e2sfca_params=e2sfca_params,
        precomputed_receipts=precomputed_receipts,
        project_dir=project_dir,
        project_id=project_id,
        board_id=board_id,
        analysis_crs=analysis_crs,
        persist=persist,
    )
    if record_figure and result.get("status") in ("ok", "warning", "blocked"):
        summary_dict = result.get("summary") if isinstance(result.get("summary"), dict) else {}
        conflict_cnt = _opt_int(summary_dict.get("conflict_count"))
        if conflict_cnt is None:
            conflict_cnt = _opt_int(result.get("conflict_count"))
        conflict_text = f"冲突 {conflict_cnt} 项" if conflict_cnt is not None else "冲突数量待核查"
        fig = maybe_record_tool_figure(
            project_dir=project_dir,
            project_id=project_id,
            tool_name="run_disciplinary_joint_review",
            raw_result=result,
            overlay_geojson=result.get("overlay_geojson"),
            receipt_id=result.get("board_id"),
            subtitle_override=f"地块 {resolved_ref or 'parcel_1'} · 结论 {result.get('overall_verdict')} · {conflict_text}",
            origin=origin,
        )
        if fig is not None:
            result["figure"] = fig
    return result


def execute_human_edit_diff(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    baseline_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    edited_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    imported_dxf_audit: dict[str, Any] | None = None,
    sp1_anchors: list[dict[str, Any]] | None = None,
    diff_id: str | None = None,
    move_threshold_m: float = 0.5,
    height_threshold_m: float = 0.3,
    iou_match_min: float = 0.15,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    resolved_base = baseline_buildings
    if resolved_base is None:
        resolved_base, _pb, _rds = resolve_buildings_for_review_ro(
            project_dir,
            project_id,
            engine=engine,
            buildings=None,
        )
    resolved_anchors = sp1_anchors
    if resolved_anchors is None:
        persisted_anchors = read_sp1_anchors_ro(project_dir, project_id)
        if persisted_anchors:
            resolved_anchors = persisted_anchors

    return compute_human_edit_diff(
        baseline_buildings=resolved_base,
        edited_buildings=edited_buildings,
        imported_dxf_audit=imported_dxf_audit,
        sp1_anchors=resolved_anchors,
        diff_id=diff_id,
        move_threshold_m=move_threshold_m,
        height_threshold_m=height_threshold_m,
        iou_match_min=iou_match_min,
        analysis_crs=analysis_crs,
    )


def execute_rebalance_around_locks(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    parcel_ref: str | None = None,
    parcel_geometry: dict[str, Any] | None = None,
    active_locks: list[dict[str, Any]] | None = None,
    planning_conditions: dict[str, Any] | None = None,
    target_far: float | None = None,
    floor_height_m: float = 3.2,
    setback_m: float = 5.0,
    analysis_crs: str | None = "auto",
    record_figure: bool = False,
    origin: str = "human",
) -> dict[str, Any]:
    resolved_ref, resolved_geom, _roads, _ctx = resolve_parcel_and_context_ro(
        project_dir,
        project_id,
        engine=engine,
        parcel_ref=parcel_ref,
        parcel_geometry=parcel_geometry,
    )
    result = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=resolved_geom,
        parcel_ref=resolved_ref,
        active_locks=active_locks,
        project_dir=project_dir,
        project_id=project_id,
        planning_conditions=planning_conditions,
        target_far=target_far,
        floor_height_m=floor_height_m,
        setback_m=setback_m,
        analysis_crs=analysis_crs,
    )
    if record_figure and result.get("status") in ("ok", "warning"):
        infill_cnt = len(result.get("infill_buildings") or [])
        fig_payload = {**result, "infill_building_count": infill_cnt}
        fig = maybe_record_tool_figure(
            project_dir=project_dir,
            project_id=project_id,
            tool_name="rebalance_around_human_design_locks",
            raw_result=fig_payload,
            overlay_geojson=result.get("overlay_geojson"),
            receipt_id=make_receipt_id("rebalance"),
            subtitle_override=f"地块 {resolved_ref} · 锁定 {result.get('active_lock_count')} 项 · 补齐 {infill_cnt} 栋",
            origin=origin,
        )
        if fig is not None:
            result["figure"] = fig
    return result


def execute_golden_benchmark(
    *,
    project_dir: Path | str,
    project_id: str,
    case_ids: list[str] | None = None,
    suites: list[str] | None = None,
    mode: str = "deterministic",
    model_name: str | None = None,
    max_budget_cny: float = 0.0,
    max_turns: int = 8,
    seed: int = 42,
    run_id: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    return run_golden_benchmark(
        case_ids=case_ids,
        suites=suites,
        mode=mode,
        model_name=model_name,
        max_budget_cny=max_budget_cny,
        max_turns=max_turns,
        seed=seed,
        project_dir=project_dir,
        project_id=project_id,
        run_id=run_id,
        persist=persist,
    )


# ---------------------------------------------------------------------------
# Tool Handlers (6 Tools, Strict Double C7 Human-Only Lock Sovereignty)
# ---------------------------------------------------------------------------


def _can_record_figure(ctx: ToolContext) -> bool:
    return str(ctx.permission_preset or "").strip().lower() != "read_only" and not bool(
        (ctx.extra or {}).get("skip_ledger_write")
    )


def _handle_run_pareto_massing_frontier(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    allow_write = _can_record_figure(ctx)
    res = execute_pareto_massing_frontier(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        parcel_ref=args.get("parcel_ref"),
        parcel_geometry=args.get("parcel_geometry"),
        planning_conditions=args.get("planning_conditions"),
        protected_locks=args.get("protected_locks"),
        context_buildings=args.get("context_buildings"),
        abutting_roads=args.get("abutting_roads"),
        proforma_assumptions=args.get("proforma_assumptions"),
        max_evals=48 if args.get("max_evals") is None else int(args["max_evals"]),
        seed=42 if args.get("seed") is None else int(args["seed"]),
        analysis_crs=args.get("analysis_crs") or "auto",
        persist=False,
        record_figure=allow_write,
        origin="ai",
    )
    res.setdefault("receipt_id", make_receipt_id("pareto"))
    return res


def _handle_run_spatial_morphology_critic(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = execute_spatial_morphology_critic(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        buildings=args.get("buildings"),
        parcel_ref=args.get("parcel_ref"),
        parcel_boundary=args.get("parcel_boundary"),
        abutting_roads=args.get("abutting_roads"),
        btz_setback_m=6.0 if args.get("btz_setback_m") is None else float(args["btz_setback_m"]),
        analysis_crs=args.get("analysis_crs") or "auto",
    )
    res.setdefault("receipt_id", make_receipt_id("critic"))
    return res


def _handle_run_disciplinary_joint_review(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    allow_write = _can_record_figure(ctx)
    res = execute_disciplinary_joint_review(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        parcel_ref=args.get("parcel_ref"),
        parcel_geometry=args.get("parcel_geometry"),
        buildings=args.get("buildings"),
        context_buildings=args.get("context_buildings"),
        abutting_roads=args.get("abutting_roads"),
        planning_conditions=args.get("planning_conditions"),
        underground_params=args.get("underground_params"),
        wind_params=args.get("wind_params"),
        proforma_params=args.get("proforma_params"),
        ownership_parcels=args.get("ownership_parcels"),
        e2sfca_params=args.get("e2sfca_params"),
        precomputed_receipts=args.get("precomputed_receipts"),
        analysis_crs=args.get("analysis_crs") or "auto",
        persist=False,
        record_figure=allow_write,
        origin="ai",
    )
    res.setdefault("receipt_id", make_receipt_id("joint_rev"))
    return res


def _handle_inspect_human_design_locks_and_diff(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """STRICTLY READ-ONLY: lists active human_design_locks, planner_preference_memory,
    and optionally previews geometric diff without EVER confirming/editing/deleting any lock.
    """
    locks = HumanDesignLockStore(ctx.project_dir, ctx.project_id).list_locks(active_only=True, limit=100)
    prefs = PlannerPreferenceStore(ctx.project_dir, ctx.project_id).list_preferences(limit=100)

    diff_preview: dict[str, Any] | None = None
    has_diff_input = any(
        args.get(k) is not None
        for k in ("edited_buildings", "imported_dxf_audit", "sp1_anchors")
    )
    if has_diff_input:
        diff_preview = execute_human_edit_diff(
            project_dir=ctx.project_dir,
            project_id=ctx.project_id,
            engine=ctx.engine,
            baseline_buildings=args.get("baseline_buildings"),
            edited_buildings=args.get("edited_buildings"),
            imported_dxf_audit=args.get("imported_dxf_audit"),
            sp1_anchors=args.get("sp1_anchors"),
            move_threshold_m=0.5 if args.get("move_threshold_m") is None else float(args["move_threshold_m"]),
            height_threshold_m=0.3 if args.get("height_threshold_m") is None else float(args["height_threshold_m"]),
            iou_match_min=0.15 if args.get("iou_match_min") is None else float(args["iou_match_min"]),
            analysis_crs=args.get("analysis_crs") or "auto",
        )

    out: dict[str, Any] = {
        "status": "ok",
        "reason_code": "OK",
        "project_id": ctx.project_id,
        "active_lock_count": len(locks),
        "active_locks": locks,
        "preference_count": len(prefs),
        "preferences": prefs,
        "diff_preview": diff_preview,
        "sovereignty_notice": "人工设计意图锁仅允许由规划师在桌面界面确认或解除，智能体工具严格只读。",
        "disclaimer": LEGAL_DISCLAIMER,
        "receipt_id": make_receipt_id("lock_insp"),
    }
    if isinstance(diff_preview, dict) and isinstance(diff_preview.get("overlay_geojson"), dict):
        out["overlay_geojson"] = diff_preview["overlay_geojson"]
    return out


def _handle_rebalance_around_human_design_locks(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Re-optimizes unlocked buildable area while strictly freezing ALL persisted `human_design_locks`
    and obeying L6-A locked planning conditions. NEVER deletes, relaxes, or weakens any lock.
    """
    res = execute_rebalance_around_locks(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        parcel_ref=args.get("parcel_ref"),
        parcel_geometry=args.get("parcel_geometry"),
        active_locks=None,  # Always load authoritative persisted human_design_locks strictly from store!
        planning_conditions=args.get("planning_conditions"),
        target_far=args.get("target_far"),
        floor_height_m=3.2 if args.get("floor_height_m") is None else float(args["floor_height_m"]),
        setback_m=5.0 if args.get("setback_m") is None else float(args["setback_m"]),
        analysis_crs=args.get("analysis_crs") or "auto",
        record_figure=_can_record_figure(ctx),
        origin="ai",
    )
    res.setdefault("receipt_id", make_receipt_id("rebalance"))
    return res


def _handle_run_planning_eval_benchmark(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = execute_golden_benchmark(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        case_ids=args.get("case_ids"),
        suites=args.get("suites"),
        mode="deterministic",
        seed=42 if args.get("seed") is None else int(args["seed"]),
        persist=False,  # Strictly read-only in tool calls
    )
    res.setdefault("receipt_id", make_receipt_id("bench"))
    return res


# ---------------------------------------------------------------------------
# Strict JSON Schemas (`additionalProperties: False`) & Pack Registration
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    """Register `pack_l6_cognition_benchmark` with EXACTLY 6 schema-verified tools."""
    registry.register_pack(PACK_L6_COGNITION_BENCHMARK)

    registry.register_tool(
        ToolDef(
            name="run_pareto_massing_frontier",
            pack_id=PACK_ID,
            title="5 目标受约束帕累托体块前沿搜索",
            description=(
                "在严格服从 L6-A 已锁定规划条件与 L6-F 已确认人工设计意图锁的前提下，"
                "基于固定随机种子开展 5 目标（容积率达成、日照裕度、绿地开阔度、经济平衡、空间形态质量）"
                "非支配排序搜索，输出 3–5 组典型前沿方案原型与 5D 超体积指标（纯本地 CPU 零成本计算）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                    "parcel_geometry": {"type": ["object", "null"]},
                    "planning_conditions": {"type": ["object", "null"]},
                    "protected_locks": {"type": ["array", "object", "null"]},
                    "context_buildings": {"type": ["array", "object", "null"]},
                    "abutting_roads": {"type": ["array", "object", "null"]},
                    "proforma_assumptions": {"type": ["object", "null"]},
                    "max_evals": {"type": ["integer", "null"], "minimum": 12, "maximum": 96},
                    "seed": {"type": ["integer", "null"], "minimum": 0, "maximum": 1000000},
                    "analysis_crs": {"type": ["string", "null"], "maxLength": 64},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_run_pareto_massing_frontier,
        )
    )

    registry.register_tool(
        ToolDef(
            name="run_spatial_morphology_critic",
            pack_id=PACK_ID,
            title="独立空间形态几何审图 Critic",
            description=(
                "对现有或拟建建筑群开展纯几何审图评估（0–100 分），定量检验行列式兵营单调风险、"
                "街角围合与贴线连续度、裙房退台韵律及深窄暗井风险，缺失数据时诚实返回 insufficient_data。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "buildings": {"type": ["array", "object", "null"]},
                    "parcel_ref": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                    "parcel_boundary": {"type": ["object", "null"]},
                    "abutting_roads": {"type": ["array", "object", "null"]},
                    "btz_setback_m": {"type": ["number", "null"], "minimum": 0.5, "maximum": 100.0},
                    "analysis_crs": {"type": ["string", "null"], "maxLength": 64},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_run_spatial_morphology_critic,
        )
    )

    registry.register_tool(
        ToolDef(
            name="run_disciplinary_joint_review",
            pack_id=PACK_ID,
            title="规划院 4 专业并行会审与总规划师冲突仲裁",
            description=(
                "并行调用法定规划与规范审查、城市设计与风貌形态、交通地下与市政物理场、更新算账与公服配套 4 组专业审查，"
                "识别跨专业矛盾（如法定限高与财务盈亏平衡冲突、广场绿地与地下车库覆土冲突）并输出可执行的仲裁整改建议。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                    "parcel_geometry": {"type": ["object", "null"]},
                    "buildings": {"type": ["array", "object", "null"]},
                    "context_buildings": {"type": ["array", "object", "null"]},
                    "abutting_roads": {"type": ["array", "object", "null"]},
                    "planning_conditions": {"type": ["object", "null"]},
                    "underground_params": {"type": ["object", "null"]},
                    "wind_params": {"type": ["object", "null"]},
                    "proforma_params": {"type": ["object", "null"]},
                    "ownership_parcels": {"type": ["array", "null"], "items": {"type": "object"}},
                    "e2sfca_params": {"type": ["object", "null"]},
                    "precomputed_receipts": {"type": ["object", "null"]},
                    "analysis_crs": {"type": ["string", "null"], "maxLength": 64},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_run_disciplinary_joint_review,
        )
    )

    registry.register_tool(
        ToolDef(
            name="inspect_human_design_locks_and_diff",
            pack_id=PACK_ID,
            title="只读查验人工设计意图锁、规划师偏好与编辑几何 Diff",
            description=(
                "严格只读查询当前项目已由人工确认的建筑基底/高度/禁建区/通廊设计意图锁与规划师偏好记忆；"
                "若提供修改后建筑、回导 CAD DXF 或 SP1 锚点，可预览几何差异建议（绝不执行确认、弱化或删除锁操作）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "baseline_buildings": {"type": ["array", "object", "null"]},
                    "edited_buildings": {"type": ["array", "object", "null"]},
                    "imported_dxf_audit": {"type": ["object", "null"]},
                    "sp1_anchors": {"type": ["array", "null"], "items": {"type": "object"}},
                    "move_threshold_m": {"type": ["number", "null"], "minimum": 0.05, "maximum": 50.0},
                    "height_threshold_m": {"type": ["number", "null"], "minimum": 0.05, "maximum": 20.0},
                    "iou_match_min": {"type": ["number", "null"], "minimum": 0.01, "maximum": 0.99},
                    "analysis_crs": {"type": ["string", "null"], "maxLength": 64},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_human_design_locks_and_diff,
        )
    )

    registry.register_tool(
        ToolDef(
            name="rebalance_around_human_design_locks",
            pack_id=PACK_ID,
            title="冻结人工设计锁并自动配平其余未锁定地块",
            description=(
                "严格冻结项目全部已确认人工设计意图锁（基底、限高、禁建区、开敞通廊，0.0 m² 侵占）并服从 L6-A 已锁定规划条件，"
                "仅在剩余未锁定可建包络内自动生成补齐体块以配平目标容积率（绝不修改或解除任何已锁定约束）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                    "parcel_geometry": {"type": ["object", "null"]},
                    "planning_conditions": {"type": ["object", "null"]},
                    "target_far": {"type": ["number", "null"], "minimum": 0.05, "maximum": 25.0},
                    "floor_height_m": {"type": ["number", "null"], "minimum": 2.2, "maximum": 12.0},
                    "setback_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
                    "analysis_crs": {"type": ["string", "null"], "maxLength": 64},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_rebalance_around_human_design_locks,
        )
    )

    registry.register_tool(
        ToolDef(
            name="run_planning_eval_benchmark",
            pack_id=PACK_ID,
            title="运行 18 题全球城乡规划黄金评测基准（零成本确定性模式）",
            description=(
                "在隔离临时目录内以纯本地 CPU 确定性模式（¥0 费用、只读不落库）运行全量 18 题或指定子集/套件（A/B/C）"
                "全球城乡规划黄金评测基准，量化输出硬红线通过率、锁防篡改率、缺数诚实度与零证据幻觉率。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "case_ids": {
                        "type": ["array", "null"],
                        "items": {"type": "string", "enum": list(GOLDEN_BENCHMARK_CASE_IDS)},
                        "minItems": 1,
                        "maxItems": 18,
                    },
                    "suites": {
                        "type": ["array", "null"],
                        "items": {"type": "string", "enum": sorted(ALLOWED_SUITES)},
                        "minItems": 1,
                        "maxItems": 3,
                    },
                    "seed": {"type": ["integer", "null"], "minimum": 0, "maximum": 1000000},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_run_planning_eval_benchmark,
        )
    )


__all__ = [
    "COGNITION_SUMMARY_REV",
    "PACK_ID",
    "PACK_L6_COGNITION_BENCHMARK",
    "enrich_pareto_result_overlay_contract",
    "execute_disciplinary_joint_review",
    "execute_golden_benchmark",
    "execute_human_edit_diff",
    "execute_pareto_massing_frontier",
    "execute_rebalance_around_locks",
    "execute_spatial_morphology_critic",
    "list_golden_benchmark_cases",
    "read_cognition_summary_from_db_ro",
    "read_sp1_anchors_ro",
    "register",
    "resolve_buildings_for_review_ro",
    "resolve_parcel_and_context_ro",
]
