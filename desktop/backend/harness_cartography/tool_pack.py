"""L6-E Extension Pack (`pack_planning_cartography`, 5 Schema-Verified Tools),
Strictly Read-Only Artifact Catalog / Download Resolver, and Dossier Summary Loader.

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.
With all extensions loaded (L5-B + L5-C + L6-A + L6-B + L6-C + L6-D + L6-E), catalog reaches
exact 14 packs / 82 tools.

5 Tools (all `additionalProperties: False`):
1. `compile_control_unit_sheet` (`proposal_write`, ask in balanced, deny in read_only)
2. `compile_street_cross_section` (`proposal_write`, ask in balanced, deny in read_only)
3. `compile_streetscape_elevation` (`proposal_write`, ask in balanced, deny in read_only)
4. `compile_spatial_structure_diagram` (`proposal_write`, ask in balanced, deny in read_only)
5. `list_cartography_artifacts` (`read_only`, auto in balanced)

HARD SECURITY & IMMUTABILITY INVARIANTS:
- ZERO tool in this pack (or anywhere in `ToolRegistry`) may lock/edit/unlock
  `planning_conditions_ledger` OR mutate `parcel_ownership_registry`.
- `workspace.duckdb` and `project-materials.duckdb` are strictly READ-ONLY.
- `list_cartography_artifacts_ro`, `resolve_cartography_artifact_download_ro`,
  `read_working_anchors_ro`, and `read_planning_cartography_summary_from_db_ro` strictly check
  `path.exists()` and open DuckDB with `read_only=True` + `_table_exists_ro`, guaranteeing
  0-byte SHA-256 read immutability.
- All mutable cartography records persist strictly inside `<project_dir>/harness-proposals.duckdb`
  and binary deliverables under `<project_dir>/harness_exports/cartography/`.
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any

import duckdb
from shapely import force_2d, make_valid
from shapely.geometry import mapping, shape

from desktop.backend.harness_cartography.control_unit_sheet import (
    SCALE_LADDER,
    ControlUnitSheetStore,
    compile_control_unit_sheet_bundle,
)
from desktop.backend.harness_cartography.street_sections import (
    VALID_ELEVATION_SIDES,
    StreetSectionStore,
    compile_street_cross_section,
    compile_streetscape_elevation,
    read_artifact_bytes,
)
from desktop.backend.harness_cartography.structure_diagrams import (
    ALLOWED_DIAGRAM_KINDS,
    ContractError,
    StructureDiagramStore,
    assert_semantic_spec_no_raw_coords,
    compile_spatial_structure_diagram,
)
from desktop.backend.harness_core.tool_packs import (
    make_receipt_id,
    resolve_boundary_meta_ro,
)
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
from desktop.backend.harness_s6.compliance import GB45438_STANDARD
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    parse_store_limit,
)
from desktop.backend.project_layer_settings import _checked_file

logger = logging.getLogger(__name__)

PACK_ID = "pack_planning_cartography"
CARTOGRAPHY_SUMMARY_REV = "l6e-cartography-summary.v1"
CARTOGRAPHY_DOWNLOAD_PREFIX = "/api/v1/harness-cartography/artifacts"

_ARTIFACT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_WIN_RESERVED_STEMS = frozenset({
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})
_ALLOWED_DOWNLOAD_FMTS: dict[str, str] = {
    "svg": "image/svg+xml; charset=utf-8",
    "png": "image/png",
    "dxf": "application/dxf",
}

PACK_PLANNING_CARTOGRAPHY = ToolPack(
    pack_id=PACK_ID,
    title="控规法定图则与参数化制图",
    description=(
        "面向法定控规交付与建筑/规划制图工作流，在统一 CGCS2000 等比米制坐标系下编译生成"
        "分地块控规法定图则卡（SVG+300DPI PNG+米制 R2010 DXF，直连 L6-A 已锁定规划条件）、"
        "参数化街道横断面（U-Section，含 CJJ 37 宽度守恒校核与地下管槽剖面）、"
        "连续街景立面与天际线限高剖面，以及严格零原始坐标注入的零漂移矢量空间结构意向图"
        "（一轴两带多节点/视线通廊/慢行环网/更新行动图），并直连过程图库归档。"
    ),
    default_loaded_for_modes=(),
)


# ---------------------------------------------------------------------------
# Internal Safe Coercion & ID Validation Helpers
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


def _validate_artifact_id(artifact_id: Any) -> str:
    clean = _check_ref(artifact_id, "INVALID_ARTIFACT_ID")
    if (
        not _ARTIFACT_ID_RE.fullmatch(clean)
        or ":" in clean
        or ".." in clean
        or clean.endswith(".")
    ):
        raise StoreError("INVALID_ARTIFACT_ID", status_code=400)
    stem = clean.split(".", 1)[0].lower()
    if stem in _WIN_RESERVED_STEMS:
        raise StoreError("INVALID_ARTIFACT_ID", status_code=400)
    if os.name == "nt" and any(os.path.isreserved(f"{clean}.{ext}") for ext in _ALLOWED_DOWNLOAD_FMTS):
        raise StoreError("INVALID_ARTIFACT_ID", status_code=400)
    return clean


def build_cartography_download_urls(
    project_id: str,
    artifact_id: str,
    formats: list[str] | tuple[str, ...],
) -> dict[str, str]:
    return {
        fmt: f"{CARTOGRAPHY_DOWNLOAD_PREFIX}/{artifact_id}/download?project_id={project_id}&fmt={fmt}"
        for fmt in formats
    }


def _strip_large_diagram_blobs(result: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in result.items() if k not in ("svg_content", "png_base64")}


# ---------------------------------------------------------------------------
# Strictly Read-Only Workspace & Working-Anchor Loaders
# ---------------------------------------------------------------------------


def _read_workspace_table_features_ro(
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


def read_working_anchors_ro(project_dir: Path | str, project_id: str) -> list[dict[str, Any]]:
    """Read `working_anchors` strictly read-only from `harness-proposals.duckdb` (0-byte unchanged)."""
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
        aid = str(r[0] or "").strip()
        if not aid:
            continue
        geom = _safe_json_dict(r[3])
        if not geom or not isinstance(geom.get("type"), str):
            continue
        props = _safe_json_dict(r[4])
        label = str(r[2] or "").strip() or aid
        custom_ref = props.get("anchor_id") or props.get("ref")
        rec_props = {
            **props,
            "anchor_id": aid,
            "kind": str(r[1] or ""),
            "name": label,
        }
        if isinstance(custom_ref, str) and custom_ref.strip() and custom_ref.strip() != aid:
            rec_props["ref"] = custom_ref.strip()
        out.append({
            "type": "Feature",
            "id": aid,
            "anchor_id": aid,
            "name": label,
            "geometry": geom,
            "properties": rec_props,
        })
    return out


def read_workspace_cartography_layers_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Read `boundary`, `plots`, `roads`, `buildings`, `water` strictly read-only from `workspace.duckdb`."""
    mcp = ReadOnlyHarnessMCPServer(project_dir, project_id, engine=engine)
    layers: dict[str, list[dict[str, Any]]] = {
        "boundary": [],
        "plots": [],
        "roads": [],
        "buildings": [],
        "water": [],
    }
    with mcp._workspace_ro() as (db, _src):
        if db is None:
            return layers
        tables = _main_tables(db)

        raw_boundary = _read_workspace_table_features_ro(
            db,
            tables,
            "boundary",
            allowed_geom_types=("Polygon", "MultiPolygon"),
            id_candidates=("id", "boundary_id"),
            prefix="boundary",
            limit=20,
        )
        for item in raw_boundary:
            item["boundary_id"] = item["id"]
            item["name"] = item["properties"]["name"]
        layers["boundary"] = raw_boundary

        plot_tbl = "plots" if "plots" in tables else ("fused_plots" if "fused_plots" in tables else "")
        if plot_tbl:
            raw_plots = _read_workspace_table_features_ro(
                db,
                tables,
                plot_tbl,
                allowed_geom_types=("Polygon", "MultiPolygon"),
                id_candidates=("plot_id", "parcel_id", "id", "fid"),
                prefix="plot",
                extra_cols=("shape_area", "area_m2", "lu_type", "gb_code", "land_use_code", "land_use_name"),
                limit=300,
            )
            for item in raw_plots:
                item["parcel_ref"] = item["id"]
                item["plot_id"] = item["properties"]["raw_id"]
                item["name"] = item["properties"]["name"]
            layers["plots"] = raw_plots

        raw_roads = _read_workspace_table_features_ro(
            db,
            tables,
            "roads",
            allowed_geom_types=("LineString", "MultiLineString"),
            id_candidates=("road_id", "id", "fid"),
            prefix="road",
            extra_cols=("road_type", "fclass", "highway", "level", "width_m", "redline_width_m", "length_m"),
            limit=400,
        )
        for item in raw_roads:
            p = item["properties"]
            rcls = p.get("road_type") or p.get("fclass") or p.get("highway") or p.get("level")
            wm = _opt_float(p.get("width_m") if p.get("width_m") is not None else p.get("redline_width_m"))
            item["road_ref"] = item["id"]
            item["road_id"] = item["id"]
            item["name"] = p["name"]
            if rcls is not None:
                item["road_class"] = str(rcls)
                p["road_class"] = str(rcls)
            if wm is not None and wm > 0.0:
                item["width_m"] = wm
        layers["roads"] = raw_roads

        raw_bldgs = _read_workspace_table_features_ro(
            db,
            tables,
            "buildings",
            allowed_geom_types=("Polygon", "MultiPolygon"),
            id_candidates=("bldg_id", "building_id", "id", "fid"),
            prefix="bldg",
            extra_cols=(
                "height_m",
                "height",
                "floors",
                "floor",
                "floor_height_m",
                "role",
                "roof_type",
                "is_historical",
                "hist_name",
                "footprint_m2",
                "area_m2",
            ),
            limit=500,
        )
        for item in raw_bldgs:
            p = item["properties"]
            item["building_id"] = item["id"]
            item["bldg_id"] = p["raw_id"]
            hist_name = str(p.get("hist_name") or "").strip()
            item["name"] = hist_name if (hist_name and p["name"] == item["id"]) else p["name"]
            for num_col in ("height_m", "height", "floors", "floor", "floor_height_m"):
                val = _opt_float(p.get(num_col))
                if val is not None:
                    item[num_col] = val
            if "floors" not in item and "floor" in item:
                item["floors"] = item["floor"]
            for str_col in ("role", "roof_type"):
                if isinstance(p.get(str_col), str) and p[str_col].strip():
                    item[str_col] = p[str_col].strip()
            if "role" not in item and p.get("is_historical") is True:
                item["role"] = "heritage_protected"
        layers["buildings"] = raw_bldgs

        raw_water = _read_workspace_table_features_ro(
            db,
            tables,
            "water",
            allowed_geom_types=("Polygon", "MultiPolygon", "LineString", "MultiLineString"),
            id_candidates=("water_id", "id", "fid"),
            prefix="water",
            limit=200,
        )
        for item in raw_water:
            item["water_id"] = item["id"]
            item["name"] = item["properties"]["name"]
        layers["water"] = raw_water

    return layers


def _match_feature_by_ref(
    items: list[dict[str, Any]],
    ref: str | None,
    *,
    prefix: str,
) -> dict[str, Any] | None:
    if not items:
        return None
    if ref is None or not str(ref).strip():
        return items[0]
    target = str(ref).strip()
    target_bare = target[len(prefix) + 1 :] if target.startswith(f"{prefix}_") else target
    for item in items:
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        cands = {
            str(item.get("id") or "").strip(),
            str(item.get("parcel_ref") or "").strip(),
            str(item.get("road_ref") or "").strip(),
            str(item.get("road_id") or "").strip(),
            str(item.get("name") or "").strip(),
            str(props.get("raw_id") or "").strip(),
            str(props.get("feature_ref") or "").strip(),
            str(props.get("name") or "").strip(),
        }
        if target in cands or target_bare in cands:
            return item
    return None


def resolve_control_unit_inputs_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
    parcel_ref: str | None = None,
    parcel_geometry: dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    adjacent_parcels: list[dict[str, Any]] | dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], list[dict[str, Any]] | dict[str, Any] | None, list[dict[str, Any]] | dict[str, Any] | None]:
    """Resolve parcel geometry and abutting roads from read-only `workspace.duckdb` when omitted."""
    ws: dict[str, list[dict[str, Any]]] | None = None

    def _ws() -> dict[str, list[dict[str, Any]]]:
        nonlocal ws
        if ws is None:
            ws = read_workspace_cartography_layers_ro(project_dir, project_id, engine=engine)
        return ws

    resolved_ref = str(parcel_ref).strip() if isinstance(parcel_ref, str) and parcel_ref.strip() else None
    resolved_geom = parcel_geometry
    matched_id: str | None = None

    if resolved_geom is None:
        layers = _ws()
        plots = layers["plots"]
        matched = _match_feature_by_ref(plots, resolved_ref, prefix="plot")
        if resolved_ref is not None and matched is None:
            raise ValueError(
                f"PARCEL_REF_NOT_FOUND: 未在项目空间底库找到地块引用 '{resolved_ref}'。"
            )
        if matched is None and resolved_ref is None and layers["boundary"]:
            matched = layers["boundary"][0]
        if matched is None:
            raise ValueError("MISSING_PARCEL_GEOMETRY: 未提供 parcel_geometry 且项目空间底库无可用 plots 或 boundary。")
        resolved_geom = matched["geometry"]
        matched_id = str(matched["id"])
        if resolved_ref is None:
            resolved_ref = matched_id

    if resolved_ref is None:
        resolved_ref = "parcel_1"

    resolved_roads = abutting_roads
    if resolved_roads is None:
        layers = _ws()
        if layers["roads"]:
            resolved_roads = layers["roads"]

    resolved_adj = adjacent_parcels
    if resolved_adj is None:
        layers = _ws()
        others = [
            p for p in layers["plots"]
            if str(p["id"]) != (matched_id or resolved_ref)
        ]
        if others:
            resolved_adj = others

    return resolved_ref, resolved_geom, resolved_roads, resolved_adj


def resolve_streetscape_inputs_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
    road_ref: str | None = None,
    road_geometry: dict[str, Any] | None = None,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | dict[str, Any]]:
    """Resolve road centerline and corridor buildings read-only from `workspace.duckdb` when omitted."""
    ws: dict[str, list[dict[str, Any]]] | None = None

    def _ws() -> dict[str, list[dict[str, Any]]]:
        nonlocal ws
        if ws is None:
            ws = read_workspace_cartography_layers_ro(project_dir, project_id, engine=engine)
        return ws

    resolved_road = road_geometry
    clean_road_ref = str(road_ref).strip() if isinstance(road_ref, str) and road_ref.strip() else None
    if resolved_road is None:
        roads = _ws()["roads"]
        if clean_road_ref is not None:
            matched = _match_feature_by_ref(roads, clean_road_ref, prefix="road")
        elif roads:
            # Pick longest road polyline deterministically only when caller omitted road_ref
            def _road_len(item: dict[str, Any]) -> float:
                try:
                    return float(shape(item["geometry"]).length)
                except Exception:
                    return 0.0

            matched = max(roads, key=_road_len)
        else:
            matched = None
        if matched is not None:
            resolved_road = matched["geometry"]

    resolved_bldgs: list[dict[str, Any]] | dict[str, Any]
    if buildings is None:
        resolved_bldgs = _ws()["buildings"]
    else:
        resolved_bldgs = buildings

    return resolved_road, resolved_bldgs


def _extract_item_bbox(raw: Any) -> tuple[float, float, float, float] | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            boxes = [_extract_item_bbox(f) for f in (raw.get("features") or [])]
            boxes = [b for b in boxes if b is not None]
            if not boxes:
                return None
            return (
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            )
        geom = raw.get("geometry") if "geometry" in raw else raw
        if isinstance(geom, dict) and isinstance(geom.get("type"), str):
            try:
                b = shape(geom).bounds
                if len(b) == 4 and all(math.isfinite(x) for x in b):
                    return (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
            except Exception:
                return None
        return None
    if isinstance(raw, list):
        boxes = [_extract_item_bbox(it) for it in raw]
        boxes = [b for b in boxes if b is not None]
        if not boxes:
            return None
        return (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
    return None


def _normalize_explicit_layer_list(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection" and isinstance(raw.get("features"), list):
            return [f for f in raw["features"] if isinstance(f, dict)]
        return [raw]
    if isinstance(raw, list):
        return [it for it in raw if isinstance(it, dict)]
    return []


def _item_id_tokens(item: dict[str, Any]) -> set[str]:
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    tokens: set[str] = set()
    for key in ("id", "parcel_ref", "plot_id", "road_ref", "road_id", "building_id", "bldg_id", "anchor_id", "ref"):
        for src in (item, props):
            val = src.get(key)
            if isinstance(val, (str, int)) and not isinstance(val, bool) and str(val).strip():
                tokens.add(str(val).strip())
    return tokens


def build_grounded_basemap_ro(
    project_dir: Path | str,
    project_id: str,
    *,
    engine: Any | None = None,
    explicit_basemap: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble grounded basemap strictly read-only from `workspace.duckdb` + `working_anchors`,
    merged cleanly with optional caller-supplied `explicit_basemap`."""
    ws = read_workspace_cartography_layers_ro(project_dir, project_id, engine=engine)
    anchors = read_working_anchors_ro(project_dir, project_id)
    ws_basemap: dict[str, list[dict[str, Any]]] = {
        "boundary": ws["boundary"],
        "parcels": ws["plots"],
        "roads": ws["roads"],
        "buildings": ws["buildings"],
        "water": ws["water"],
        "anchors": anchors,
    }

    if not explicit_basemap:
        return ws_basemap

    if not isinstance(explicit_basemap, dict):
        raise ValueError("basemap 必须为字典对象。")

    # Check spatial proximity so a caller-provided synthetic fixture in another city
    # does not get distorted by mixing distant workspace geometries.
    explicit_boxes = [
        b for b in (_extract_item_bbox(explicit_basemap.get(k)) for k in ws_basemap) if b is not None
    ]
    exp_center: tuple[float, float] | None = None
    if explicit_boxes:
        emin_x = min(b[0] for b in explicit_boxes)
        emin_y = min(b[1] for b in explicit_boxes)
        emax_x = max(b[2] for b in explicit_boxes)
        emax_y = max(b[3] for b in explicit_boxes)
        exp_center = ((emin_x + emax_x) * 0.5, (emin_y + emax_y) * 0.5)

    def _is_spatially_compatible(item: dict[str, Any]) -> bool:
        if exp_center is None:
            return True
        b = _extract_item_bbox(item)
        if b is None:
            return False
        cx, cy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
        return abs(cx - exp_center[0]) <= 1.0 and abs(cy - exp_center[1]) <= 1.0

    merged: dict[str, Any] = {}
    for layer_key, ws_items in ws_basemap.items():
        raw_exp = explicit_basemap.get(layer_key)
        exp_list = _normalize_explicit_layer_list(raw_exp)
        seen_ids: set[str] = set()
        for it in exp_list:
            seen_ids.update(_item_id_tokens(it))
        combined = list(exp_list)
        for w_item in ws_items:
            if not _is_spatially_compatible(w_item):
                continue
            w_ids = _item_id_tokens(w_item)
            if w_ids and (w_ids & seen_ids):
                continue
            combined.append(w_item)
            seen_ids.update(w_ids)
        merged[layer_key] = combined

    return merged


# ---------------------------------------------------------------------------
# Strictly Read-Only Artifact Listing, Download Resolution & Dossier Summary
# ---------------------------------------------------------------------------


def _formats_from_paths(paths_map: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for fmt in ("svg", "png", "dxf"):
        p = paths_map.get(fmt)
        if isinstance(p, str) and p.strip():
            out.append(fmt)
    return out


def list_cartography_artifacts_ro(
    folder: Path | str,
    project_id: str,
    *,
    limit: int = 30,
) -> dict[str, Any]:
    """Strictly read-only listing of all compiled L6-E cartography artifacts for `project_id`.

    Guarantees 0-byte SHA-256 unchanged on `harness-proposals.duckdb` (even when DB is missing).
    """
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    cap = parse_store_limit(limit, default=None)

    counts: dict[str, int] = {
        "control_unit_sheet": 0,
        "street_section": 0,
        "streetscape_elevation": 0,
        "structure_diagram": 0,
    }
    items: list[dict[str, Any]] = []

    with _DB_LOCK:
        path = _db_path(Path(folder))
        if not path.exists():
            return {
                "project_id": pid,
                "total_count": 0,
                "counts": counts,
                "items": [],
                "disclaimer": LEGAL_DISCLAIMER,
            }
        with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
            # 1. Control Unit Sheets
            if _table_exists_ro(db, "control_unit_sheets"):
                try:
                    cnt = db.execute(
                        "SELECT COUNT(*) FROM control_unit_sheets WHERE project_id = ?",
                        [pid],
                    ).fetchone()
                    counts["control_unit_sheet"] = int(cnt[0] or 0) if cnt else 0
                    rows = db.execute(
                        """
                        SELECT sheet_id, parcel_ref, unit_code, title, status, reason_code,
                               analysis_crs, scale_denominator, svg_path, png_path, dxf_path,
                               result_json, created_at
                        FROM control_unit_sheets
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, sheet_id DESC
                        LIMIT ?
                        """,
                        [pid, cap],
                    ).fetchall()
                    for r in rows:
                        aid = str(r[0])
                        res = _safe_json_dict(r[11])
                        m = res.get("metrics") if isinstance(res.get("metrics"), dict) else {}
                        fmts = _formats_from_paths({"svg": r[8], "png": r[9], "dxf": r[10]})
                        scale_str = f"1:{int(r[7])}" if r[7] is not None else "1:1000"
                        subtitle = f"宗地 {r[1]}" + (f" · 单元 {r[2]}" if r[2] else "") + f" · {scale_str}"
                        items.append({
                            "artifact_id": aid,
                            "artifact_kind": "control_unit_sheet",
                            "title": str(r[3]),
                            "subtitle": subtitle,
                            "status": str(r[4]),
                            "reason_code": str(r[5]),
                            "created_at": str(r[12]),
                            "available_formats": fmts,
                            "download_urls": build_cartography_download_urls(pid, aid, fmts),
                            "metrics": {
                                "parcel_ref": str(r[1]),
                                "unit_code": r[2],
                                "scale_denominator": _opt_int(r[7]),
                                "analysis_crs": r[6],
                                "site_area_m2": _opt_float(m.get("site_area_m2"), 2),
                                "no_access_segment_count": _opt_int(m.get("no_access_segment_count")),
                            },
                        })
                except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                    logger.warning("Failed to list control_unit_sheets for project %s: %s", pid, exc)

            # 2. Street Cross-Sections & Streetscape Elevations
            if _table_exists_ro(db, "street_section_designs"):
                try:
                    crows = db.execute(
                        """
                        SELECT design_kind, COUNT(*)
                        FROM street_section_designs
                        WHERE project_id = ?
                        GROUP BY design_kind
                        """,
                        [pid],
                    ).fetchall()
                    for dk, cnt_v in crows:
                        if str(dk) == "cross_section":
                            counts["street_section"] = int(cnt_v or 0)
                        elif str(dk) == "streetscape_elevation":
                            counts["streetscape_elevation"] = int(cnt_v or 0)

                    rows = db.execute(
                        """
                        SELECT design_id, design_kind, street_name, status, reason_code,
                               result_json, artifacts_json, created_at
                        FROM street_section_designs
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, design_id DESC
                        LIMIT ?
                        """,
                        [pid, cap],
                    ).fetchall()
                    for r in rows:
                        aid = str(r[0])
                        dk = str(r[1])
                        sname = str(r[2])
                        res = _safe_json_dict(r[5])
                        arts = _safe_json_dict(r[6])
                        paths_map = {
                            k: (arts.get(k) or {}).get("path") if isinstance(arts.get(k), dict) else None
                            for k in ("svg", "png", "dxf")
                        }
                        fmts = _formats_from_paths(paths_map)
                        if dk == "cross_section":
                            akind = "street_section"
                            title = f"街道横断面 · {sname}"
                            rw = _opt_float(res.get("redline_width_m"), 2)
                            dh = _opt_float(res.get("d_to_h_ratio"), 2)
                            subtitle = (
                                f"红线 {rw}m" if rw is not None else sname
                            ) + (f" · D/H={dh}" if dh is not None else "")
                            metrics = {
                                "street_name": sname,
                                "road_class": res.get("road_class"),
                                "redline_width_m": rw,
                                "d_to_h_ratio": dh,
                                "enclosure_label": res.get("enclosure_label"),
                                "cjj37_compliant": res.get("cjj37_compliant"),
                            }
                        else:
                            akind = "streetscape_elevation"
                            title = f"连续街景立面 · {sname}"
                            clen = _opt_float(res.get("corridor_length_m"), 1)
                            side_lbl = str(res.get("side_label") or res.get("side") or "")
                            subtitle = f"{side_lbl} · 长 {clen}m" if clen is not None else side_lbl
                            metrics = {
                                "street_name": sname,
                                "side": res.get("side"),
                                "corridor_length_m": clen,
                                "projected_building_count": _opt_int(res.get("projected_building_count")),
                                "street_wall_continuity_ratio": _opt_float(res.get("street_wall_continuity_ratio"), 4),
                                "locked_max_height_m": _opt_float(res.get("locked_max_height_m"), 2),
                            }
                        items.append({
                            "artifact_id": aid,
                            "artifact_kind": akind,
                            "title": title,
                            "subtitle": subtitle,
                            "status": str(r[3]),
                            "reason_code": str(r[4]),
                            "created_at": str(r[7]),
                            "available_formats": fmts,
                            "download_urls": build_cartography_download_urls(pid, aid, fmts),
                            "metrics": metrics,
                        })
                except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                    logger.warning("Failed to list street_section_designs for project %s: %s", pid, exc)

            # 3. Structure Diagrams
            if _table_exists_ro(db, "structure_diagram_layouts"):
                try:
                    cnt = db.execute(
                        "SELECT COUNT(*) FROM structure_diagram_layouts WHERE project_id = ?",
                        [pid],
                    ).fetchone()
                    counts["structure_diagram"] = int(cnt[0] or 0) if cnt else 0
                    rows = db.execute(
                        """
                        SELECT layout_id, diagram_kind, title, status, reason_code,
                               analysis_crs, scale_denominator, svg_path, png_path,
                               result_json, created_at
                        FROM structure_diagram_layouts
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, layout_id DESC
                        LIMIT ?
                        """,
                        [pid, cap],
                    ).fetchall()
                    for r in rows:
                        aid = str(r[0])
                        res = _safe_json_dict(r[9])
                        zd = res.get("zero_drift_verification") if isinstance(res.get("zero_drift_verification"), dict) else {}
                        fmts = _formats_from_paths({"svg": r[7], "png": r[8]})
                        scale_str = f"1:{int(r[6])}" if r[6] is not None else ""
                        kind_lbl = str(res.get("diagram_kind_label_zh") or r[1])
                        subtitle = f"{kind_lbl} · {scale_str}" if scale_str else kind_lbl
                        items.append({
                            "artifact_id": aid,
                            "artifact_kind": "structure_diagram",
                            "title": str(r[2]),
                            "subtitle": subtitle,
                            "status": str(r[3]),
                            "reason_code": str(r[4]),
                            "created_at": str(r[10]),
                            "available_formats": fmts,
                            "download_urls": build_cartography_download_urls(pid, aid, fmts),
                            "metrics": {
                                "diagram_kind": str(r[1]),
                                "scale_denominator": _opt_int(r[6]),
                                "analysis_crs": r[5],
                                "resolved_ref_count": _opt_int(zd.get("resolved_ref_count")),
                            },
                        })
                except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                    logger.warning("Failed to list structure_diagram_layouts for project %s: %s", pid, exc)

    items.sort(key=lambda it: (str(it.get("created_at") or ""), str(it.get("artifact_id") or "")), reverse=True)
    return {
        "project_id": pid,
        "total_count": sum(counts.values()),
        "counts": counts,
        "items": items[:cap],
        "disclaimer": LEGAL_DISCLAIMER,
    }


def resolve_cartography_artifact_download_ro(
    folder: Path | str,
    project_id: str,
    artifact_id: str,
    fmt: str,
) -> tuple[bytes, str, str, str]:
    """Strictly read-only lookup & containment-verified file download for any L6-E cartography artifact.

    Returns `(file_bytes, filename, media_type, GB45438_STANDARD)`.
    """
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    clean_aid = _validate_artifact_id(artifact_id)
    fmt_clean = str(fmt or "").strip().lower()
    if fmt_clean not in _ALLOWED_DOWNLOAD_FMTS:
        raise StoreError("UNSUPPORTED_ARTIFACT_FORMAT", status_code=400)

    found_record = False
    stored_path_raw: str | None = None

    with _DB_LOCK:
        db_file = _db_path(Path(folder))
        if db_file.exists():
            with closing(duckdb.connect(str(db_file), read_only=True, config=_DB_CONFIG)) as db:
                if _table_exists_ro(db, "control_unit_sheets"):
                    row = db.execute(
                        """
                        SELECT svg_path, png_path, dxf_path
                        FROM control_unit_sheets
                        WHERE project_id = ? AND sheet_id = ?
                        LIMIT 1
                        """,
                        [pid, clean_aid],
                    ).fetchone()
                    if row is not None:
                        found_record = True
                        idx_map = {"svg": 0, "png": 1, "dxf": 2}
                        stored_path_raw = str(row[idx_map[fmt_clean]]) if row[idx_map[fmt_clean]] else None

                if not found_record and _table_exists_ro(db, "street_section_designs"):
                    row = db.execute(
                        """
                        SELECT artifacts_json
                        FROM street_section_designs
                        WHERE project_id = ? AND design_id = ?
                        LIMIT 1
                        """,
                        [pid, clean_aid],
                    ).fetchone()
                    if row is not None:
                        found_record = True
                        arts = _safe_json_dict(row[0])
                        entry = arts.get(fmt_clean)
                        if isinstance(entry, dict) and entry.get("path"):
                            stored_path_raw = str(entry["path"])

                if not found_record and _table_exists_ro(db, "structure_diagram_layouts"):
                    row = db.execute(
                        """
                        SELECT svg_path, png_path
                        FROM structure_diagram_layouts
                        WHERE project_id = ? AND layout_id = ?
                        LIMIT 1
                        """,
                        [pid, clean_aid],
                    ).fetchone()
                    if row is not None:
                        found_record = True
                        if fmt_clean == "svg" and row[0]:
                            stored_path_raw = str(row[0])
                        elif fmt_clean == "png" and row[1]:
                            stored_path_raw = str(row[1])
                        else:
                            stored_path_raw = None

    if not found_record:
        raise StoreError("CARTOGRAPHY_ARTIFACT_NOT_FOUND", status_code=404)
    if not stored_path_raw:
        raise StoreError("ARTIFACT_FORMAT_UNAVAILABLE", status_code=404)

    # Strict path containment inside `<project_dir>/harness_exports/cartography/` via `_checked_file`
    base_folder = Path(folder)
    if any(p.is_symlink() or p.is_junction() for p in (base_folder, *base_folder.parents)):
        raise StoreError("UNSAFE_ARTIFACT_PATH", status_code=400)
    resolved_folder = base_folder.resolve()
    exports_dir = resolved_folder / "harness_exports"
    carto_dir = exports_dir / "cartography"
    for cand in (exports_dir, carto_dir):
        if cand.is_symlink() or cand.is_junction():
            raise StoreError("UNSAFE_ARTIFACT_PATH", status_code=400)
    if not carto_dir.is_dir():
        raise StoreError("ARTIFACT_FILE_MISSING", status_code=404)

    candidate = Path(stored_path_raw)
    try:
        checked = _checked_file(candidate)
    except ValueError as exc:
        raise StoreError("UNSAFE_ARTIFACT_PATH", status_code=400) from exc

    resolved_target = checked.resolve()
    if resolved_target.parent != carto_dir.resolve() or resolved_target.name != f"{clean_aid}.{fmt_clean}":
        raise StoreError("UNSAFE_ARTIFACT_PATH", status_code=400)
    if not resolved_target.is_file():
        raise StoreError("ARTIFACT_FILE_MISSING", status_code=404)

    file_bytes = resolved_target.read_bytes()
    filename = f"{clean_aid}.{fmt_clean}"
    media_type = _ALLOWED_DOWNLOAD_FMTS[fmt_clean]
    return file_bytes, filename, media_type, GB45438_STANDARD


def read_planning_cartography_summary_from_db_ro(
    db: duckdb.DuckDBPyConnection | None,
    project_id: str,
    *,
    tables: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Assemble the strictly read-only L6-E cartography summary from an open RO DuckDB handle."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")

    counts: dict[str, int] = {
        "control_unit_sheet": 0,
        "street_section": 0,
        "streetscape_elevation": 0,
        "structure_diagram": 0,
    }
    latest_sheet: dict[str, Any] | None = None
    latest_section: dict[str, Any] | None = None
    latest_elevation: dict[str, Any] | None = None
    latest_diagram: dict[str, Any] | None = None

    def _has_table(name: str) -> bool:
        if db is None:
            return False
        if tables is not None:
            return name in tables
        return _table_exists_ro(db, name)

    if db is not None:
        if _has_table("control_unit_sheets"):
            try:
                cnt = db.execute(
                    """
                    SELECT COUNT(*) FROM control_unit_sheets
                    WHERE project_id = ?
                      AND COALESCE(status, '') NOT IN ('insufficient_data', 'blocked')
                    """,
                    [pid],
                ).fetchone()
                counts["control_unit_sheet"] = int(cnt[0] or 0) if cnt else 0
                row = db.execute(
                    """
                    SELECT sheet_id, parcel_ref, unit_code, title, status, reason_code,
                           analysis_crs, scale_denominator, svg_path, png_path, dxf_path,
                           result_json, result_digest, created_at
                    FROM control_unit_sheets
                    WHERE project_id = ?
                      AND COALESCE(status, '') NOT IN ('insufficient_data', 'blocked')
                    ORDER BY created_at DESC, seq_no DESC, sheet_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if row is not None:
                    res = _safe_json_dict(row[11])
                    m = res.get("metrics") if isinstance(res.get("metrics"), dict) else {}
                    latest_sheet = {
                        "sheet_id": str(row[0]),
                        "parcel_ref": str(row[1]),
                        "unit_code": row[2],
                        "title": str(row[3]),
                        "status": str(row[4]),
                        "reason_code": str(row[5]),
                        "analysis_crs": row[6],
                        "scale_denominator": _opt_int(row[7]),
                        "site_area_m2": _opt_float(m.get("site_area_m2"), 2),
                        "no_access_segment_count": _opt_int(m.get("no_access_segment_count")),
                        "svg_path": row[8],
                        "png_path": row[9],
                        "dxf_path": row[10],
                        "result_digest": str(row[12]),
                        "created_at": str(row[13]),
                    }
            except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                logger.warning("Failed to read control_unit_sheets summary for project %s: %s", pid, exc)

        if _has_table("street_section_designs"):
            for dk, count_key in (
                ("cross_section", "street_section"),
                ("streetscape_elevation", "streetscape_elevation"),
            ):
                try:
                    cnt = db.execute(
                        """
                        SELECT COUNT(*) FROM street_section_designs
                        WHERE project_id = ? AND design_kind = ?
                          AND COALESCE(status, '') NOT IN ('insufficient_data', 'blocked')
                        """,
                        [pid, dk],
                    ).fetchone()
                    counts[count_key] = int(cnt[0] or 0) if cnt else 0
                    row = db.execute(
                        """
                        SELECT design_id, street_name, status, reason_code,
                               result_json, artifacts_json, created_at
                        FROM street_section_designs
                        WHERE project_id = ? AND design_kind = ?
                          AND COALESCE(status, '') NOT IN ('insufficient_data', 'blocked')
                        ORDER BY created_at DESC, seq_no DESC, design_id DESC
                        LIMIT 1
                        """,
                        [pid, dk],
                    ).fetchone()
                    if row is not None:
                        res = _safe_json_dict(row[4])
                        arts = _safe_json_dict(row[5])
                        if dk == "cross_section":
                            latest_section = {
                                "design_id": str(row[0]),
                                "street_name": str(row[1]),
                                "status": str(row[2]),
                                "reason_code": str(row[3]),
                                "road_class": res.get("road_class"),
                                "redline_width_m": _opt_float(res.get("redline_width_m"), 2),
                                "d_to_h_ratio": _opt_float(res.get("d_to_h_ratio"), 3),
                                "enclosure_label": res.get("enclosure_label"),
                                "cjj37_compliant": res.get("cjj37_compliant"),
                                "svg_path": (arts.get("svg") or {}).get("path") if isinstance(arts.get("svg"), dict) else None,
                                "png_path": (arts.get("png") or {}).get("path") if isinstance(arts.get("png"), dict) else None,
                                "dxf_path": (arts.get("dxf") or {}).get("path") if isinstance(arts.get("dxf"), dict) else None,
                                "created_at": str(row[6]),
                            }
                        else:
                            latest_elevation = {
                                "design_id": str(row[0]),
                                "street_name": str(row[1]),
                                "status": str(row[2]),
                                "reason_code": str(row[3]),
                                "side": res.get("side"),
                                "corridor_length_m": _opt_float(res.get("corridor_length_m"), 2),
                                "projected_building_count": _opt_int(res.get("projected_building_count")),
                                "street_wall_continuity_ratio": _opt_float(res.get("street_wall_continuity_ratio"), 4),
                                "locked_max_height_m": _opt_float(res.get("locked_max_height_m"), 2),
                                "svg_path": (arts.get("svg") or {}).get("path") if isinstance(arts.get("svg"), dict) else None,
                                "png_path": (arts.get("png") or {}).get("path") if isinstance(arts.get("png"), dict) else None,
                                "created_at": str(row[6]),
                            }
                except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                    logger.warning("Failed to read street_section_designs (%s) summary for project %s: %s", dk, pid, exc)

        if _has_table("structure_diagram_layouts"):
            try:
                cnt = db.execute(
                    """
                    SELECT COUNT(*) FROM structure_diagram_layouts
                    WHERE project_id = ?
                      AND COALESCE(status, '') NOT IN ('insufficient_data', 'blocked')
                    """,
                    [pid],
                ).fetchone()
                counts["structure_diagram"] = int(cnt[0] or 0) if cnt else 0
                row = db.execute(
                    """
                    SELECT layout_id, diagram_kind, title, status, reason_code,
                           analysis_crs, scale_denominator, svg_path, png_path,
                           result_json, result_digest, created_at
                    FROM structure_diagram_layouts
                    WHERE project_id = ?
                      AND COALESCE(status, '') NOT IN ('insufficient_data', 'blocked')
                    ORDER BY created_at DESC, seq_no DESC, layout_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if row is not None:
                    res = _safe_json_dict(row[9])
                    zd = res.get("zero_drift_verification") if isinstance(res.get("zero_drift_verification"), dict) else {}
                    latest_diagram = {
                        "layout_id": str(row[0]),
                        "diagram_kind": str(row[1]),
                        "title": str(row[2]),
                        "status": str(row[3]),
                        "reason_code": str(row[4]),
                        "analysis_crs": row[5],
                        "scale_denominator": _opt_int(row[6]),
                        "resolved_ref_count": _opt_int(zd.get("resolved_ref_count")),
                        "svg_path": row[7],
                        "png_path": row[8],
                        "result_digest": str(row[10]),
                        "created_at": str(row[11]),
                    }
            except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                logger.warning("Failed to read structure_diagram_layouts summary for project %s: %s", pid, exc)

    total_count = sum(counts.values())
    return {
        "project_id": pid,
        "operator_rev": CARTOGRAPHY_SUMMARY_REV,
        "status": "ok" if total_count > 0 else "insufficient_data",
        "total_count": total_count,
        "counts": counts,
        "latest_control_unit_sheet": latest_sheet,
        "latest_street_section": latest_section,
        "latest_streetscape_elevation": latest_elevation,
        "latest_structure_diagram": latest_diagram,
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Shared Compiler Execution Helpers (Used by Both Agent Tools & HTTP Router)
# ---------------------------------------------------------------------------


def execute_compile_control_unit_sheet(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    parcel_ref: str | None = None,
    parcel_geometry: dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    adjacent_parcels: list[dict[str, Any]] | dict[str, Any] | None = None,
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None,
    conditions: dict[str, Any] | None = None,
    solver_receipts: dict[str, Any] | None = None,
    unit_code: str | None = None,
    parcel_name: str | None = None,
    land_use_code: str | None = None,
    land_use_name: str | None = None,
    scale_denominator: int | None = None,
    sheet_id: str | None = None,
    origin: str = "ai",
    persist: bool = True,
) -> dict[str, Any]:
    folder = Path(project_dir)
    if persist and sheet_id is not None:
        if ControlUnitSheetStore(folder, project_id).get_sheet(sheet_id) is not None:
            raise StoreError("DUPLICATE_SHEET_ID", status_code=409)

    resolved_ref, resolved_geom, resolved_roads, resolved_adj = resolve_control_unit_inputs_ro(
        folder,
        project_id,
        engine=engine,
        parcel_ref=parcel_ref,
        parcel_geometry=parcel_geometry,
        abutting_roads=abutting_roads,
        adjacent_parcels=adjacent_parcels,
    )

    result, blobs = compile_control_unit_sheet_bundle(
        parcel_ref=resolved_ref,
        parcel_geometry=resolved_geom,
        abutting_roads=resolved_roads,
        adjacent_parcels=resolved_adj,
        protected_locks=protected_locks,
        conditions=conditions,
        project_dir=folder,
        project_id=project_id,
        solver_receipts=solver_receipts,
        unit_code=unit_code,
        parcel_name=parcel_name,
        land_use_code=land_use_code,
        land_use_name=land_use_name,
        scale_denominator=scale_denominator,
        origin=origin,
        write_artifacts=bool(persist),
        sheet_id=sheet_id,
    )

    sid = str(result["sheet_id"])
    persisted = False
    fig: dict[str, Any] | None = None
    if persist:
        ControlUnitSheetStore(folder, project_id).save_sheet(
            result=result,
            sheet_id=sid,
            title=f"控规分地块法定图则卡 · {result.get('unit_code') or resolved_ref}",
        )
        persisted = True
        fig = maybe_record_tool_figure(
            project_dir=folder,
            project_id=project_id,
            tool_name="compile_control_unit_sheet",
            raw_result=result,
            overlay_geojson=result.get("overlay_geojson"),
            receipt_id=sid,
            title_override=f"控规分地块法定图则卡 · {result.get('unit_code') or resolved_ref}",
            subtitle_override=f"1:{result.get('scale_denominator')} · {result.get('analysis_crs') or ''}",
            origin=origin,
            precompiled_png_bytes=blobs["png"],
            precompiled_svg_bytes=blobs["svg"],
            crs_label_override=result.get("analysis_crs"),
        )

    avail = ["svg", "png", "dxf"] if persisted else []
    return {
        **result,
        "project_id": project_id,
        "artifact_id": sid,
        "artifact_kind": "control_unit_sheet",
        "persisted": persisted,
        "figure": fig,
        "available_formats": avail,
        "download_urls": build_cartography_download_urls(project_id, sid, avail),
        "receipt_id": sid,
    }


def execute_compile_street_cross_section(
    *,
    project_dir: Path | str,
    project_id: str,
    street_name: str,
    road_class: str,
    redline_width_m: float,
    zones: list[dict[str, Any]],
    left_setback_m: float = 0.0,
    right_setback_m: float = 0.0,
    left_building_h_m: float | None = None,
    right_building_h_m: float | None = None,
    is_commercial_frontage: bool = False,
    underground_pipes: list[dict[str, Any]] | None = None,
    design_id: str | None = None,
    origin: str = "ai",
    persist: bool = True,
) -> dict[str, Any]:
    folder = Path(project_dir)
    # Note: `compile_street_cross_section` automatically calls `StreetSectionStore.save_design`
    # when `write_artifacts=True` AND `status != "blocked"`. Never double-save!
    result = compile_street_cross_section(
        street_name=street_name,
        road_class=road_class,
        redline_width_m=redline_width_m,
        zones=zones,
        left_setback_m=left_setback_m,
        right_setback_m=right_setback_m,
        left_building_h_m=left_building_h_m,
        right_building_h_m=right_building_h_m,
        is_commercial_frontage=is_commercial_frontage,
        underground_pipes=underground_pipes,
        project_dir=folder if persist else None,
        project_id=project_id if persist else None,
        design_id=design_id,
        origin=origin,
        write_artifacts=bool(persist),
    )

    did = str(result["design_id"])
    is_blocked = str(result.get("status") or "").lower() == "blocked"
    persisted = bool(result.get("persisted")) and not is_blocked
    fig: dict[str, Any] | None = None

    if persisted:
        png_bytes = read_artifact_bytes(did, "png", project_dir=folder, project_id=project_id)
        svg_bytes = read_artifact_bytes(did, "svg", project_dir=folder, project_id=project_id)
        fig = maybe_record_tool_figure(
            project_dir=folder,
            project_id=project_id,
            tool_name="compile_street_cross_section",
            raw_result=result,
            receipt_id=did,
            title_override=f"街道横断面 · {result['street_name']}",
            subtitle_override=f"红线 {result['redline_width_m']}m · {result['enclosure_label']}",
            origin=origin,
            precompiled_png_bytes=png_bytes,
            precompiled_svg_bytes=svg_bytes,
            crs_label_override="METRIC-SECTION",
        )

    avail = ["svg", "png", "dxf"] if persisted else []
    return {
        **result,
        "project_id": project_id,
        "artifact_id": did,
        "artifact_kind": "street_section",
        "persisted": persisted,
        "figure": fig,
        "available_formats": avail,
        "download_urls": build_cartography_download_urls(project_id, did, avail),
        "receipt_id": did,
    }


def execute_compile_streetscape_elevation(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    street_name: str,
    road_ref: str | None = None,
    road_geometry: dict[str, Any] | None = None,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    side: str = "north",
    corridor_depth_m: float = 35.0,
    locked_max_height_m: float | None = None,
    design_id: str | None = None,
    origin: str = "ai",
    persist: bool = True,
) -> dict[str, Any]:
    folder = Path(project_dir)
    if design_id is not None:
        _validate_artifact_id(design_id)
    clean_road_ref = str(road_ref).strip() if isinstance(road_ref, str) and road_ref.strip() else None
    resolved_road, resolved_bldgs = resolve_streetscape_inputs_ro(
        folder,
        project_id,
        engine=engine,
        road_ref=clean_road_ref,
        road_geometry=road_geometry,
        buildings=buildings,
    )
    if resolved_road is None:
        fallback_id = design_id or make_receipt_id("elev")
        reason = "ROAD_REF_NOT_FOUND" if clean_road_ref is not None else "MISSING_ROAD_GEOMETRY"
        return {
            "status": "insufficient_data",
            "reason_code": reason,
            "design_id": fallback_id,
            "design_kind": "streetscape_elevation",
            "street_name": street_name,
            "side": side,
            "corridor_length_m": None,
            "locked_max_height_m": locked_max_height_m,
            "projected_building_count": 0,
            "max_facade_height_m": None,
            "mean_facade_height_m": None,
            "street_wall_continuity_ratio": None,
            "height_limit_breach_ids": [],
            "warnings": [],
            "project_id": project_id,
            "artifact_id": fallback_id,
            "artifact_kind": "streetscape_elevation",
            "persisted": False,
            "figure": None,
            "available_formats": [],
            "download_urls": {},
            "receipt_id": fallback_id,
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Note: `compile_streetscape_elevation` automatically calls `StreetSectionStore.save_design`
    # when `write_artifacts=True` AND `status == "ok"`. Never double-save!
    # Pass `project_dir` & `project_id` even when `write_artifacts=False` so it reads locked max_height_m RO!
    result = compile_streetscape_elevation(
        street_name=street_name,
        road_geometry=resolved_road,
        buildings=resolved_bldgs,
        side=side,
        corridor_depth_m=corridor_depth_m,
        locked_max_height_m=locked_max_height_m,
        project_dir=folder,
        project_id=project_id,
        design_id=design_id,
        origin=origin,
        write_artifacts=bool(persist),
    )

    did = str(result["design_id"])
    is_ok = str(result.get("status") or "").lower() == "ok"
    persisted = bool(result.get("persisted")) and is_ok
    fig: dict[str, Any] | None = None

    if persisted:
        png_bytes = read_artifact_bytes(did, "png", project_dir=folder, project_id=project_id)
        svg_bytes = read_artifact_bytes(did, "svg", project_dir=folder, project_id=project_id)
        fig = maybe_record_tool_figure(
            project_dir=folder,
            project_id=project_id,
            tool_name="compile_streetscape_elevation",
            raw_result=result,
            overlay_geojson=result.get("overlay_geojson"),
            receipt_id=did,
            title_override=f"连续街景立面 · {result['street_name']}",
            subtitle_override=f"{result['side_label']} · 长 {result['corridor_length_m']}m",
            origin=origin,
            precompiled_png_bytes=png_bytes,
            precompiled_svg_bytes=svg_bytes,
            crs_label_override=result.get("analysis_crs"),
        )

    avail = ["svg", "png"] if persisted else []
    return {
        **result,
        "project_id": project_id,
        "artifact_id": did,
        "artifact_kind": "streetscape_elevation",
        "persisted": persisted,
        "figure": fig,
        "available_formats": avail,
        "download_urls": build_cartography_download_urls(project_id, did, avail),
        "receipt_id": did,
    }


def execute_compile_spatial_structure_diagram(
    *,
    project_dir: Path | str,
    project_id: str,
    engine: Any | None = None,
    diagram_kind: str,
    title: str,
    spec: Any,
    basemap: dict[str, Any] | None = None,
    layout_id: str | None = None,
    strict_refs: bool = True,
    scale_denominator: int | None = None,
    origin: str = "ai",
    note: str | None = None,
    persist: bool = True,
    boundary_revision: str | None = None,
    project_version: int | None = None,
) -> dict[str, Any]:
    # Hard C2 Guard FIRST before touching workspace or disk
    assert_semantic_spec_no_raw_coords(spec)

    folder = Path(project_dir)
    if persist and layout_id is not None:
        if StructureDiagramStore(folder, project_id).get_layout(layout_id) is not None:
            raise StoreError("DUPLICATE_LAYOUT_ID", status_code=409)

    grounded_basemap = build_grounded_basemap_ro(
        folder,
        project_id,
        engine=engine,
        explicit_basemap=basemap,
    )

    result = compile_spatial_structure_diagram(
        diagram_kind=diagram_kind,
        title=title,
        spec=spec,
        basemap=grounded_basemap,
        project_dir=folder if persist else None,
        project_id=project_id,
        layout_id=layout_id,
        strict_refs=strict_refs,
        scale_denominator=scale_denominator,
        origin=origin,
        write_artifacts=bool(persist),
    )

    lid = str(result["layout_id"])
    is_ok = str(result.get("status") or "").lower() == "ok"
    persisted = False
    fig: dict[str, Any] | None = None
    lean = _strip_large_diagram_blobs(result)

    if persist and is_ok:
        StructureDiagramStore(folder, project_id).save_layout(
            diagram_kind=result["diagram_kind"],
            title=result["title"],
            spec=spec,
            result=lean,
            layout_id=lid,
            svg_path=result.get("svg_path"),
            png_path=result.get("png_path"),
            boundary_revision=boundary_revision,
            project_version=project_version,
            note=note,
        )
        persisted = True
        png_path = result.get("png_path")
        svg_path = result.get("svg_path")
        png_bytes = Path(png_path).read_bytes() if isinstance(png_path, str) and Path(png_path).is_file() else None
        svg_bytes = (
            Path(svg_path).read_bytes()
            if isinstance(svg_path, str) and Path(svg_path).is_file()
            else (
                result["svg_content"].encode("utf-8")
                if isinstance(result.get("svg_content"), str)
                else None
            )
        )
        fig = maybe_record_tool_figure(
            project_dir=folder,
            project_id=project_id,
            tool_name="compile_spatial_structure_diagram",
            raw_result=lean,
            overlay_geojson=result.get("overlay_geojson"),
            receipt_id=lid,
            title_override=result["title"],
            subtitle_override=f"{result['diagram_kind_label_zh']} · {result.get('scale_label') or ''}",
            origin=origin,
            precompiled_png_bytes=png_bytes,
            precompiled_svg_bytes=svg_bytes,
            crs_label_override=result.get("analysis_crs"),
        )

    avail = ["svg", "png"] if persisted else []
    return {
        **lean,
        "project_id": project_id,
        "artifact_id": lid,
        "artifact_kind": "structure_diagram",
        "persisted": persisted,
        "figure": fig,
        "available_formats": avail,
        "download_urls": build_cartography_download_urls(project_id, lid, avail),
        "receipt_id": lid,
    }


# ---------------------------------------------------------------------------
# 5 Agent Tool Handlers
# ---------------------------------------------------------------------------


def _handle_compile_control_unit_sheet(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return execute_compile_control_unit_sheet(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        parcel_ref=args.get("parcel_ref"),
        parcel_geometry=args.get("parcel_geometry"),
        abutting_roads=args.get("abutting_roads"),
        adjacent_parcels=args.get("adjacent_parcels"),
        protected_locks=args.get("protected_locks"),
        conditions=args.get("conditions"),
        solver_receipts=args.get("solver_receipts"),
        unit_code=args.get("unit_code"),
        parcel_name=args.get("parcel_name"),
        land_use_code=args.get("land_use_code"),
        land_use_name=args.get("land_use_name"),
        scale_denominator=args.get("scale_denominator"),
        sheet_id=args.get("sheet_id"),
        origin="ai",
        persist=True,
    )


def _handle_compile_street_cross_section(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return execute_compile_street_cross_section(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        street_name=str(args["street_name"]),
        road_class=str(args["road_class"]),
        redline_width_m=float(args["redline_width_m"]),
        zones=list(args["zones"]),
        left_setback_m=0.0 if args.get("left_setback_m") is None else float(args["left_setback_m"]),
        right_setback_m=0.0 if args.get("right_setback_m") is None else float(args["right_setback_m"]),
        left_building_h_m=(
            None if args.get("left_building_h_m") is None else float(args["left_building_h_m"])
        ),
        right_building_h_m=(
            None if args.get("right_building_h_m") is None else float(args["right_building_h_m"])
        ),
        is_commercial_frontage=bool(args.get("is_commercial_frontage") or False),
        underground_pipes=args.get("underground_pipes"),
        design_id=args.get("design_id"),
        origin="ai",
        persist=True,
    )


def _handle_compile_streetscape_elevation(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return execute_compile_streetscape_elevation(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        street_name=str(args["street_name"]),
        road_ref=args.get("road_ref"),
        road_geometry=args.get("road_geometry"),
        buildings=args.get("buildings"),
        side="north" if args.get("side") is None else str(args["side"]),
        corridor_depth_m=35.0 if args.get("corridor_depth_m") is None else float(args["corridor_depth_m"]),
        locked_max_height_m=(
            None if args.get("locked_max_height_m") is None else float(args["locked_max_height_m"])
        ),
        design_id=args.get("design_id"),
        origin="ai",
        persist=True,
    )


def _handle_compile_spatial_structure_diagram(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    try:
        assert_semantic_spec_no_raw_coords(args.get("spec"))
    except ContractError as exc:
        return {
            "status": "error",
            "reason_code": "RAW_COORDINATES_FORBIDDEN",
            "message": str(exc),
            "receipt_id": make_receipt_id("sdiag_err"),
        }

    boundary_revision, project_version = resolve_boundary_meta_ro(ctx)
    return execute_compile_spatial_structure_diagram(
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        engine=ctx.engine,
        diagram_kind=str(args["diagram_kind"]),
        title=str(args["title"]),
        spec=args["spec"],
        basemap=args.get("basemap"),
        layout_id=args.get("layout_id"),
        strict_refs=True if args.get("strict_refs") is None else bool(args["strict_refs"]),
        scale_denominator=args.get("scale_denominator"),
        origin="ai",
        note=args.get("note"),
        persist=True,
        boundary_revision=boundary_revision,
        project_version=project_version,
    )


def _handle_list_cartography_artifacts(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    limit = parse_store_limit(args.get("limit"), default=30)
    listing = list_cartography_artifacts_ro(ctx.project_dir, ctx.project_id, limit=limit)
    return {
        "status": "ok",
        "reason_code": "OK",
        **listing,
        "receipt_id": make_receipt_id("carto_list"),
    }


# ---------------------------------------------------------------------------
# Strict JSON Schemas (`additionalProperties: False`) & Pack Registration
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    """Register `pack_planning_cartography` with EXACTLY 5 schema-verified tools."""
    registry.register_pack(PACK_PLANNING_CARTOGRAPHY)

    registry.register_tool(
        ToolDef(
            name="compile_control_unit_sheet",
            pack_id=PACK_ID,
            title="编译控规分地块法定图则卡（SVG+PNG+DXF）",
            description=(
                "在统一 CGCS2000 等比米制投影下编译分地块控规法定图则卡（一地块一图则），"
                "自动计算建筑控制线退线、道路交叉口机动车禁止开口段（×-×-×）、推荐出入口箭头与虚位公服图标，"
                "强制只读联动 L6-A 已锁定规划条件，输出 SVG/300DPI PNG/R2010 米制 DXF 并注册进过程图库。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                    "parcel_geometry": {"type": ["object", "null"]},
                    "abutting_roads": {"type": ["array", "object", "null"]},
                    "adjacent_parcels": {"type": ["array", "object", "null"]},
                    "protected_locks": {"type": ["array", "object", "null"]},
                    "conditions": {"type": ["object", "null"]},
                    "solver_receipts": {"type": ["object", "null"]},
                    "unit_code": {"type": ["string", "null"], "maxLength": 64},
                    "parcel_name": {"type": ["string", "null"], "maxLength": 128},
                    "land_use_code": {"type": ["string", "null"], "maxLength": 32},
                    "land_use_name": {"type": ["string", "null"], "maxLength": 64},
                    "scale_denominator": {"type": ["integer", "null"], "enum": [*SCALE_LADDER, None]},
                    "sheet_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_compile_control_unit_sheet,
        )
    )

    registry.register_tool(
        ToolDef(
            name="compile_street_cross_section",
            pack_id=PACK_ID,
            title="编译参数化街道横断面（U-Section，SVG+PNG+DXF）",
            description=(
                "严格校验道路红线内断面功能带宽度守恒（误差<=0.01m，否则阻断返回 SECTION_WIDTH_MISMATCH 不持久化）、"
                "CJJ 37 步行/慢行/机动车道净宽与地下管线净距，核算街道高宽比 D/H 并输出 SVG/300DPI PNG/米制 2D DXF。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "street_name": {"type": "string", "minLength": 1, "maxLength": 120},
                    "road_class": {"type": "string", "minLength": 1, "maxLength": 32},
                    "redline_width_m": {"type": "number", "minimum": 1.0, "maximum": 300.0},
                    "zones": {
                        "type": "array",
                        "items": {"type": "object"},
                        "minItems": 1,
                        "maxItems": 60,
                    },
                    "left_setback_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 200.0},
                    "right_setback_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 200.0},
                    "left_building_h_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000.0},
                    "right_building_h_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000.0},
                    "is_commercial_frontage": {"type": ["boolean", "null"]},
                    "underground_pipes": {
                        "type": ["array", "null"],
                        "items": {"type": "object"},
                        "maxItems": 60,
                    },
                    "design_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                },
                "required": ["street_name", "road_class", "redline_width_m", "zones"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_compile_street_cross_section,
        )
    )

    registry.register_tool(
        ToolDef(
            name="compile_streetscape_elevation",
            pack_id=PACK_ID,
            title="编译连续街景立面与天际线限高剖面（SVG+PNG）",
            description=(
                "将道路一侧进深范围内的沿街建筑按 1:1 真实米制比例投影至沿街里程轴，自动读取 L6-A 已锁定限高线、"
                "识别超限建筑、核算贴线连续率并生成可编辑分层 SVG 与 300DPI PNG（无有效高度诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "street_name": {"type": "string", "minLength": 1, "maxLength": 120},
                    "road_ref": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                    "road_geometry": {"type": ["object", "null"]},
                    "buildings": {"type": ["array", "object", "null"]},
                    "side": {"type": ["string", "null"], "enum": [*sorted(VALID_ELEVATION_SIDES), None]},
                    "corridor_depth_m": {"type": ["number", "null"], "minimum": 1.0, "maximum": 500.0},
                    "locked_max_height_m": {"type": ["number", "null"], "minimum": 1.0, "maximum": 1000.0},
                    "design_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
                },
                "required": ["street_name"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_compile_streetscape_elevation,
        )
    )

    registry.register_tool(
        ToolDef(
            name="compile_spatial_structure_diagram",
            pack_id=PACK_ID,
            title="编译零漂移矢量空间结构意向图（SVG+PNG）",
            description=(
                "仅接收纯语义实体引用（parcel_ref/road_ref/building_id/anchor_id），严格禁止任何原始经纬度或平面坐标注入"
                "（立即拦截返回 RAW_COORDINATES_FORBIDDEN），锚定项目真实只读底图生成一轴两带多节点、视线通廊、"
                "慢行环网或更新行动图的 Illustrator 可编辑分层 SVG 与 300DPI PNG。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "diagram_kind": {"type": "string", "enum": list(ALLOWED_DIAGRAM_KINDS)},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "spec": {"type": "object"},
                    "basemap": {"type": ["object", "null"]},
                    "layout_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 96},
                    "strict_refs": {"type": ["boolean", "null"]},
                    "scale_denominator": {"type": ["integer", "null"], "enum": [*SCALE_LADDER, None]},
                    "note": {"type": ["string", "null"], "maxLength": 500},
                },
                "required": ["diagram_kind", "title", "spec"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_compile_spatial_structure_diagram,
        )
    )

    registry.register_tool(
        ToolDef(
            name="list_cartography_artifacts",
            pack_id=PACK_ID,
            title="查询已编译的控规图则与制图成果清单（只读）",
            description=(
                "严格只读查询当前项目已编译归档的控规分地块法定图则卡、街道横断面、连续街景立面与空间结构意向图列表"
                "（零写入、零副作用，数据库不存在时诚实返回空清单）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": ["integer", "null"], "minimum": 1, "maximum": 200},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_list_cartography_artifacts,
        )
    )
