"""7 Professional Urban Planning Tool Packs (37 Schema-Verified Tools) for Harness L5-A.

Exposes:
- `build_default_registry()` assembling all 7 packs (37 tools) + any registered extension packs
- `register_extension_pack(pack, tools, *, registry=None)` reserved for L5-B / L5-C plugins
- `get_optional_enhancers_status()` zero-import-cost package probe for pure-CPU enhancers
- Shared read-only DuckDB & geometry helpers (strictly read-only on `workspace.duckdb`).
"""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing, contextmanager
from decimal import Decimal
import importlib.util
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

from shapely import force_2d
from shapely.geometry import mapping, shape

from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_s5.readonly_mcp import (
    ReadOnlyHarnessMCPServer,
    _main_tables,
    _table_columns,
)

CATALOG_REV = "l5a-catalog.v1"

_EXTENSION_PACKS: list[tuple[ToolPack, tuple[ToolDef, ...]]] = []

_OPTIONAL_ENHANCER_PACKAGES: dict[str, tuple[str, str]] = {
    "momepy": ("momepy", "momepy"),
    "ladybug_core": ("ladybug", "ladybug-core"),
    "pyswmm": ("pyswmm", "pyswmm"),
    "osmnx": ("osmnx", "osmnx"),
    "transbigdata": ("transbigdata", "transbigdata"),
}


def is_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def safe_json_loads(raw: Any, default: Any = None) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def make_receipt_id(prefix: str) -> str:
    clean = "".join(ch for ch in str(prefix).lower() if ch.isalnum() or ch == "_")[:16] or "tool"
    return f"rcpt_{clean}_{uuid4().hex[:10]}"


def get_mcp_server(ctx: ToolContext) -> ReadOnlyHarnessMCPServer:
    return ReadOnlyHarnessMCPServer(ctx.project_dir, ctx.project_id, engine=ctx.engine)


@contextmanager
def open_workspace_ro(ctx: ToolContext):
    """Strictly read-only access to `workspace.duckdb` reusing ReadOnlyHarnessMCPServer's 4-tier safe opener."""
    srv = get_mcp_server(ctx)
    with srv._workspace_ro() as pair:
        yield pair


def resolve_boundary_meta_ro(ctx: ToolContext) -> tuple[str | None, int | None]:
    """Read-only lookup of (boundary_revision, project_version) without mutating workspace.duckdb."""
    rev = ctx.boundary_revision
    ver = ctx.project_version
    if ver is None and ctx.engine is not None:
        try:
            ver = int(ctx.engine.get_project_version(ctx.project_id))
        except Exception:
            ver = None
    if rev is None:
        with open_workspace_ro(ctx) as (db, _src):
            if db is not None:
                tables = _main_tables(db)
                if "stage_bus" in tables:
                    try:
                        row = db.execute(
                            "SELECT payload_json FROM stage_bus WHERE stage_code='00' AND key='layer_source_boundary' LIMIT 1"
                        ).fetchone()
                        if row and row[0]:
                            meta = safe_json_loads(row[0], {})
                            if isinstance(meta, dict) and meta.get("revision"):
                                rev = str(meta["revision"])
                    except Exception:
                        pass
                if not rev and "boundary" in tables:
                    try:
                        brow = db.execute(
                            """
                            SELECT md5(string_agg(sig, '' ORDER BY sig))
                            FROM (
                                SELECT md5(ST_AsWKB(geom)) AS sig
                                FROM boundary
                                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) AND ST_IsValid(geom)
                            )
                            """
                        ).fetchone()
                        if brow and brow[0]:
                            rev = str(brow[0])
                    except Exception:
                        pass
    return rev, ver


def read_layer_features_ro(
    ctx: ToolContext,
    table_name: str,
    *,
    limit: int = 200,
    filter_id: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Read GeoJSON Feature dicts from a whitelisted workspace.duckdb layer strictly read-only."""
    cap = max(1, min(2000, int(limit)))
    with open_workspace_ro(ctx) as (db, source):
        if db is None:
            return [], source
        tables = _main_tables(db)
        if table_name not in tables:
            return [], source
        cols = _table_columns(db, table_name)
        has_geom = "geom" in cols
        id_col = next(
            (c for c in ("plot_id", "bldg_id", "road_id", "poi_id", "point_id", "id", "fid", "uid") if c in cols),
            None,
        )
        attr_cols = [c for c in sorted(cols) if c not in ("geom", "wkb", "geometry")]
        select_parts = [f'"{c}"' for c in attr_cols]
        if has_geom:
            select_parts.append("ST_AsGeoJSON(geom) AS _geojson")
        if not select_parts:
            return [], source

        where_sql = ""
        params: list[Any] = []
        if filter_id is not None and id_col is not None:
            where_sql = f' WHERE CAST("{id_col}" AS VARCHAR) = ?'
            params.append(str(filter_id))
        params.append(cap)

        try:
            rows = db.execute(
                f'SELECT {", ".join(select_parts)} FROM "{table_name}"{where_sql} LIMIT ?',
                params,
            ).fetchall()
        except Exception:
            return [], source

        features: list[dict[str, Any]] = []
        for idx, row in enumerate(rows):
            props: dict[str, Any] = {"layer": table_name}
            for col_name, val in zip(attr_cols, row[: len(attr_cols)]):
                if isinstance(val, Decimal):
                    props[col_name] = float(val)
                elif isinstance(val, (str, int, float, bool)) or val is None:
                    props[col_name] = val
                else:
                    props[col_name] = str(val)
            geom_obj = None
            if has_geom:
                raw_gj = row[len(attr_cols)]
                if isinstance(raw_gj, str) and raw_gj.strip():
                    try:
                        g = force_2d(shape(json.loads(raw_gj)))
                        if not g.is_empty and g.is_valid:
                            geom_obj = mapping(g)
                    except Exception:
                        geom_obj = None
            fid = str(props.get(id_col)) if (id_col and props.get(id_col) is not None) else f"{table_name}_{idx + 1}"
            props.setdefault("feature_ref", f"{table_name}_{fid}")
            features.append({
                "type": "Feature",
                "id": fid,
                "geometry": geom_obj,
                "properties": props,
            })
        return features, source


def ensure_export_dir(ctx: ToolContext) -> Path:
    out_dir = Path(ctx.project_dir) / "harness_exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def get_optional_enhancers_status() -> dict[str, dict[str, Any]]:
    """Report availability of optional pure-CPU geospatial/physics enhancers without eagerly importing them."""
    status: dict[str, dict[str, Any]] = {}
    for key, (import_name, pip_name) in _OPTIONAL_ENHANCER_PACKAGES.items():
        try:
            found = importlib.util.find_spec(import_name) is not None
        except Exception:
            found = False
        status[key] = {
            "installed": found,
            "import_name": import_name,
            "package": pip_name,
        }
    return status


def register_extension_pack(
    pack: ToolPack,
    tools: Sequence[ToolDef],
    *,
    registry: ToolRegistry | None = None,
) -> ToolRegistry | None:
    """Plugin hook reserved for L5-B (CAD/SU/Blender) and L5-C (DOCX/PPTX/Video) extension packs."""
    tool_tuple = tuple(tools)
    if registry is not None:
        registry.register_pack(pack)
        for t in tool_tuple:
            registry.register_tool(t)
        return registry
    _EXTENSION_PACKS.append((pack, tool_tuple))
    return None


def build_default_registry(
    *,
    include_extensions: bool = True,
    include_platform_packs: bool = False,
) -> ToolRegistry:
    """Assemble the professional urban planning catalog.

    - `include_extensions=False, include_platform_packs=False`: base 7 packs / 37 tools.
    - `include_extensions=True, include_platform_packs=False`: 15 packs / 88 tools (L5/L6 core+ext).
    - `include_platform_packs=True`: additionally mounts the 5 platform 0->1 workflow packs
      (`pack_workspace_bootstrap`, `pack_data_acquisition`, `pack_core_workflow_stages`,
      `pack_ui_navigation`, `pack_aigc_studio`, +15 tools -> 20 packs / 103 tools).
    """
    from desktop.backend.harness_core.tool_packs import (
        diagnosis,
        editing_massing,
        meta,
        perception,
        statutory,
        strategy_collab,
        visual_delivery,
    )

    reg = ToolRegistry()
    for mod in (
        meta,
        perception,
        diagnosis,
        editing_massing,
        statutory,
        strategy_collab,
        visual_delivery,
    ):
        mod.register(reg)

    if include_extensions:
        try:
            from desktop.backend.harness_modeling.tool_pack import register as register_modeling_dcc

            register_modeling_dcc(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_delivery.tool_pack import register as register_reporting_media

            register_reporting_media(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_planning.tool_pack import register as register_global_regulations

            register_global_regulations(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_district.tool_pack import register as register_district_economics_rural

            register_district_economics_rural(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_engineering.tool_pack import register as register_terrain_underground_infra

            register_terrain_underground_infra(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_health.tool_pack import register as register_urban_health_check

            register_urban_health_check(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_cartography.tool_pack import register as register_planning_cartography

            register_planning_cartography(reg)
        except ImportError:
            pass
        try:
            from desktop.backend.harness_cognition.tool_pack import register as register_l6_cognition_benchmark

            register_l6_cognition_benchmark(reg)
        except ImportError:
            pass
        for pack, tools in _EXTENSION_PACKS:
            if reg.get_pack(pack.pack_id) is None:
                reg.register_pack(pack)
            for t in tools:
                if reg.get(t.name) is None:
                    reg.register_tool(t)

    if include_platform_packs:
        from desktop.backend.harness_core.tool_packs import workspace_bootstrap

        workspace_bootstrap.register(reg)

    return reg
