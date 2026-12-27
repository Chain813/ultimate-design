"""L6-E Statutory Planning Cartography Router (`/api/v1/harness-cartography`).

Endpoints (6 routes):
1. POST /api/v1/harness-cartography/control-unit-sheet
2. POST /api/v1/harness-cartography/street-section
3. POST /api/v1/harness-cartography/streetscape-elevation
4. POST /api/v1/harness-cartography/structure-diagram
5. GET  /api/v1/harness-cartography/artifacts?project_id={pid}&limit=30
6. GET  /api/v1/harness-cartography/artifacts/{artifact_id}/download?project_id={pid}&fmt=svg|png|dxf

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strict Pydantic request validation (`extra="forbid"`, `allow_inf_nan=False`, `StrictBool`, `StrictInt`, bounds).
- Strictly READ-ONLY on `workspace.duckdb` and `project-materials.duckdb`.
- `GET /artifacts` and `GET /artifacts/{artifact_id}/download` are strictly READ-ONLY (0-byte SHA-256
  unchanged on ALL DuckDB files; never creates a missing `harness-proposals.duckdb`).
- `/structure-diagram` runs `assert_semantic_spec_no_raw_coords` FIRST -> HTTP 400 (`RAW_COORDINATES_FORBIDDEN`).
- Exception order strictly preserves `StoreError` (400/404/409/413) BEFORE `LayerConflict` (409),
  `ContractError` (400), and `(ValueError, *_GEOM_ERRORS)` (422).
"""
from __future__ import annotations

from contextlib import contextmanager
import re
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_cartography import (
    ContractError,
    assert_semantic_spec_no_raw_coords,
    execute_compile_control_unit_sheet,
    execute_compile_spatial_structure_diagram,
    execute_compile_street_cross_section,
    execute_compile_streetscape_elevation,
    list_cartography_artifacts_ro,
    resolve_cartography_artifact_download_ro,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError, parse_store_limit
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-cartography",
    tags=["harness-cartography"],
    dependencies=[Depends(verify_session_token)],
)

OriginLiteral = Literal["human", "ai", "ai_edited"]
SideLiteral = Literal["north", "south", "east", "west", "left", "right"]
DiagramKindLiteral = Literal[
    "spatial_structure",
    "view_corridor_skyline",
    "slow_mobility_loop",
    "renewal_action_map",
]

_ASCII_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ControlUnitSheetBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str | None = Field(default=None, min_length=1, max_length=128)
    parcel_geometry: dict[str, Any] | None = None
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None
    adjacent_parcels: list[dict[str, Any]] | dict[str, Any] | None = None
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None
    conditions: dict[str, Any] | None = None
    solver_receipts: dict[str, Any] | None = None
    unit_code: str | None = Field(default=None, max_length=64)
    parcel_name: str | None = Field(default=None, max_length=128)
    land_use_code: str | None = Field(default=None, max_length=32)
    land_use_name: str | None = Field(default=None, max_length=64)
    scale_denominator: StrictInt | None = Field(default=None, ge=500, le=10000)
    sheet_id: str | None = Field(default=None, min_length=1, max_length=128)
    origin: OriginLiteral | None = None
    persist: StrictBool = True


class StreetSectionBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    street_name: str = Field(min_length=1, max_length=120)
    road_class: str = Field(min_length=1, max_length=32)
    redline_width_m: float = Field(gt=0.0, le=300.0, allow_inf_nan=False)
    zones: list[dict[str, Any]] = Field(min_length=1, max_length=60)
    left_setback_m: float | None = Field(default=None, ge=0.0, le=200.0, allow_inf_nan=False)
    right_setback_m: float | None = Field(default=None, ge=0.0, le=200.0, allow_inf_nan=False)
    left_building_h_m: float | None = Field(default=None, ge=0.0, le=1000.0, allow_inf_nan=False)
    right_building_h_m: float | None = Field(default=None, ge=0.0, le=1000.0, allow_inf_nan=False)
    is_commercial_frontage: StrictBool = False
    underground_pipes: list[dict[str, Any]] | None = Field(default=None, max_length=60)
    design_id: str | None = Field(default=None, min_length=1, max_length=128)
    origin: OriginLiteral | None = None
    persist: StrictBool = True


class StreetscapeElevationBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    street_name: str = Field(min_length=1, max_length=120)
    road_ref: str | None = Field(default=None, min_length=1, max_length=128)
    road_geometry: dict[str, Any] | None = None
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    side: SideLiteral | None = None
    corridor_depth_m: float | None = Field(default=None, gt=0.0, le=500.0, allow_inf_nan=False)
    locked_max_height_m: float | None = Field(default=None, gt=0.0, le=1000.0, allow_inf_nan=False)
    design_id: str | None = Field(default=None, min_length=1, max_length=128)
    origin: OriginLiteral | None = None
    persist: StrictBool = True


class StructureDiagramBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    diagram_kind: DiagramKindLiteral
    title: str = Field(min_length=1, max_length=120)
    spec: Any = Field(...)
    basemap: dict[str, Any] | None = None
    layout_id: str | None = Field(default=None, min_length=1, max_length=96)
    strict_refs: StrictBool = True
    scale_denominator: StrictInt | None = Field(default=None, ge=500, le=10000)
    origin: OriginLiteral | None = None
    note: str | None = Field(default=None, max_length=500)
    persist: StrictBool = True


@contextmanager
def _project_locked(project_id: str):
    engine, pid, _folder = active_project(project_id)
    with engine._get_project_lock(pid), engine._lock:
        try:
            folder = _active_dir(engine, pid)
            engine._get_connection(pid)
        except (LayerConflict, OSError, ValueError, KeyError):
            raise HTTPException(409, detail="PROJECT_CHANGED") from None
        yield engine, pid, folder


def _project_version_ro(engine, pid: str) -> int | None:
    try:
        return int(engine.get_project_version(pid))
    except Exception:
        return None


def _rfc5987_content_disposition(filename: str, fallback_ext: str) -> str:
    ascii_fn = _ASCII_FILENAME_SAFE_RE.sub("_", filename).strip("._") or f"cartography.{fallback_ext}"
    utf8_fn = quote(filename, safe="")
    return f'attachment; filename="{ascii_fn}"; filename*=UTF-8\'\'{utf8_fn}'


# ---------------------------------------------------------------------------
# 1. Parcel-Level Statutory Control Unit Sheet (`控规分地块法定图则卡`)
# ---------------------------------------------------------------------------


@router.post("/control-unit-sheet")
def post_control_unit_sheet(body: ControlUnitSheetBody) -> dict[str, Any]:
    origin = "human" if body.origin is None else body.origin
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_compile_control_unit_sheet(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                parcel_ref=body.parcel_ref,
                parcel_geometry=body.parcel_geometry,
                abutting_roads=body.abutting_roads,
                adjacent_parcels=body.adjacent_parcels,
                protected_locks=body.protected_locks,
                conditions=body.conditions,
                solver_receipts=body.solver_receipts,
                unit_code=body.unit_code,
                parcel_name=body.parcel_name,
                land_use_code=body.land_use_code,
                land_use_name=body.land_use_name,
                scale_denominator=body.scale_denominator,
                sheet_id=body.sheet_id,
                origin=origin,
                persist=body.persist,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except ContractError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 2. Parametric Street U-Cross-Section (`参数化街道横断面`)
# ---------------------------------------------------------------------------


@router.post("/street-section")
def post_street_section(body: StreetSectionBody) -> dict[str, Any]:
    origin = "human" if body.origin is None else body.origin
    left_setback_m = 0.0 if body.left_setback_m is None else body.left_setback_m
    right_setback_m = 0.0 if body.right_setback_m is None else body.right_setback_m
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            return execute_compile_street_cross_section(
                project_dir=folder,
                project_id=pid,
                street_name=body.street_name,
                road_class=body.road_class,
                redline_width_m=body.redline_width_m,
                zones=body.zones,
                left_setback_m=left_setback_m,
                right_setback_m=right_setback_m,
                left_building_h_m=body.left_building_h_m,
                right_building_h_m=body.right_building_h_m,
                is_commercial_frontage=body.is_commercial_frontage,
                underground_pipes=body.underground_pipes,
                design_id=body.design_id,
                origin=origin,
                persist=body.persist,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except ContractError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 3. Continuous Streetscape Elevation & Skyline (`连续街景立面与天际线`)
# ---------------------------------------------------------------------------


@router.post("/streetscape-elevation")
def post_streetscape_elevation(body: StreetscapeElevationBody) -> dict[str, Any]:
    origin = "human" if body.origin is None else body.origin
    side = "north" if body.side is None else body.side
    corridor_depth_m = 35.0 if body.corridor_depth_m is None else body.corridor_depth_m
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_compile_streetscape_elevation(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                street_name=body.street_name,
                road_ref=body.road_ref,
                road_geometry=body.road_geometry,
                buildings=body.buildings,
                side=side,
                corridor_depth_m=corridor_depth_m,
                locked_max_height_m=body.locked_max_height_m,
                design_id=body.design_id,
                origin=origin,
                persist=body.persist,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except ContractError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 4. Zero-Drift Georeferenced Vector Spatial Structure Diagram
# ---------------------------------------------------------------------------


@router.post("/structure-diagram")
def post_structure_diagram(body: StructureDiagramBody) -> dict[str, Any]:
    origin = "human" if body.origin is None else body.origin
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            # Hard C2 Guard FIRST before touching workspace or disk
            assert_semantic_spec_no_raw_coords(body.spec)
            return execute_compile_spatial_structure_diagram(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                diagram_kind=body.diagram_kind,
                title=body.title,
                spec=body.spec,
                basemap=body.basemap,
                layout_id=body.layout_id,
                strict_refs=body.strict_refs,
                scale_denominator=body.scale_denominator,
                origin=origin,
                note=body.note,
                persist=body.persist,
                project_version=_project_version_ro(engine, pid),
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except ContractError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 5 & 6. Strictly Read-Only Artifact Catalog & Containment-Safe Binary Download
# ---------------------------------------------------------------------------


@router.get("/artifacts")
def get_cartography_artifacts(
    project_id: str = Query(..., min_length=1, max_length=96),
    limit: str | None = Query(None),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            cap = parse_store_limit(limit, default=30)
            return list_cartography_artifacts_ro(folder, pid, limit=cap)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except ContractError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.get("/artifacts/{artifact_id}/download")
def download_cartography_artifact(
    artifact_id: str,
    project_id: str = Query(..., min_length=1, max_length=96),
    fmt: str = Query(..., min_length=1, max_length=8),
) -> Response:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            file_bytes, filename, media_type, gb_standard = resolve_cartography_artifact_download_ro(
                folder,
                pid,
                artifact_id,
                fmt,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except ContractError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        headers = {
            "Content-Disposition": _rfc5987_content_disposition(filename, fmt.strip().lower() or "bin"),
            "X-UD-GB45438-Standard": gb_standard,
            "X-Content-Type-Options": "nosniff",
        }
        return Response(content=file_bytes, media_type=media_type, headers=headers)
