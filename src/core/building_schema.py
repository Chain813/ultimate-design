"""Unified building attribute schema and DuckDB-safe case-insensitive column normalizer.

DuckDB treats column identifiers case-insensitively, so input GeoJSON / Shapefile /
GeoParquet layers that contain both `floor` and `Floor` (or `height` and `Height`,
or any other case-colliding columns) raise `Binder Error: table "st_read" has duplicate
column name "..."` when queried via `ST_Read(...)`.

This module provides:
  1. Canonical building provenance constants (`ESTIMATED_HEIGHT_METHODS`,
     `FLOOR_DERIVED_HEIGHT_METHODS`, candidate attribute keys).
  2. Deterministic case-insensitive column deduplication for any GeoDataFrame,
     preserving valid non-null values with explicit precedence and structured conflict
     warnings (never silently dropping non-null data).
  3. Building attribute normalization before writing to GeoJSON / Parquet / DuckDB
     across all extraction engines (GBA 2025, Local 62-City, RS Imagery) and legacy caches.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

logger = logging.getLogger("ultimateDESIGN.building_schema")

# Methods representing heuristic/default fallback heights (NOT observed/measured heights).
ESTIMATED_HEIGHT_METHODS: frozenset[str] = frozenset({
    "default_fallback",
    "city62_default",
    "estimated",
    "fallback",
    "unknown",
    "osm_type_estimate",
})

# Methods where height_m is derived from floor count rather than directly observed height.
FLOOR_DERIVED_HEIGHT_METHODS: frozenset[str] = frozenset({
    "city62_floor",
    "user_floor",
})

FLOOR_CANDIDATE_KEYS: tuple[str, ...] = (
    "floor",
    "floors",
    "floor_count",
    "storey",
    "storeys",
    "levels",
    "building:levels",
    "层数",
    "楼层",
    "flr",
)

HEIGHT_CANDIDATE_KEYS: tuple[str, ...] = (
    "height_m",
    "height",
    "h",
    "elev",
    "elevation",
    "高度",
    "建筑高度",
)

_FLOOR_GROUP_NAMES = frozenset({"floor", "floors", "floor_count", "storey", "storeys", "levels", "building:levels", "flr"})
_HEIGHT_GROUP_NAMES = frozenset({"height_m", "height"})


def _is_missing_scalar(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return True
    try:
        if pd.isna(val):
            return True
    except (TypeError, ValueError):
        pass
    if isinstance(val, str) and not val.strip():
        return True
    return False


def _parse_valid_positive(val: Any, *, min_v: float, max_v: float) -> float | None:
    if _is_missing_scalar(val) or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < min_v or num > max_v:
        return None
    return num


def _parse_optional_bool(val: Any) -> bool | None:
    if _is_missing_scalar(val):
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        if math.isfinite(float(val)):
            return bool(int(val))
        return None
    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "y", "t"}:
        return True
    if s in {"0", "false", "no", "n", "f"}:
        return False
    return None


def is_estimated_height_method(method: Any) -> bool:
    return str(method or "").strip().lower() in ESTIMATED_HEIGHT_METHODS


def is_floor_derived_height_method(method: Any) -> bool:
    return str(method or "").strip().lower() in FLOOR_DERIVED_HEIGHT_METHODS


def _order_collision_candidates(cols: list[str], canonical_lower: str) -> list[str]:
    """Return deterministic priority order for case-colliding columns.

    Precedence:
      1. Exact canonical lowercase match (e.g. `floor`, `height_m`, `height`)
      2. Exact Title-case match (e.g. `Floor`, `Height`)
      3. Remaining variants in original appearance order.
    """
    ordered: list[str] = []
    if canonical_lower in cols:
        ordered.append(canonical_lower)
    title_variant = canonical_lower.capitalize()
    if title_variant in cols and title_variant not in ordered:
        ordered.append(title_variant)
    for col in cols:
        if col not in ordered:
            ordered.append(col)
    return ordered


def _merge_numeric_columns(
    gdf: gpd.GeoDataFrame,
    cols: list[str],
    *,
    canonical_name: str,
    min_v: float,
    max_v: float,
) -> tuple[pd.Series, int, list[dict[str, Any]]]:
    """Merge multiple numeric candidate columns with deterministic valid-value precedence.

    Rules:
      - Valid positive finite values always take precedence over null / NaN / <=0 / sentinel values.
      - Equal valid values (within 1e-6) merge cleanly without conflict.
      - When >=2 columns carry distinct valid values on a row, the highest-priority column wins
        deterministically and the conflict is recorded + logged (never silently dropped).
    """
    ordered = _order_collision_candidates(cols, canonical_name)
    raw_lists = [gdf[c].tolist() for c in ordered]
    merged: list[Any] = []
    conflict_count = 0
    conflict_samples: list[dict[str, Any]] = []

    for row_idx in range(len(gdf)):
        valid_pairs: list[tuple[str, float]] = []
        first_non_missing: Any = None
        for col_name, values in zip(ordered, raw_lists):
            raw = values[row_idx]
            if first_non_missing is None and not _is_missing_scalar(raw):
                first_non_missing = raw
            parsed = _parse_valid_positive(raw, min_v=min_v, max_v=max_v)
            if parsed is not None:
                valid_pairs.append((col_name, parsed))

        if not valid_pairs:
            merged.append(first_non_missing)
            continue

        chosen_col, chosen_val = valid_pairs[0]
        distinct_others = [
            (c, v) for c, v in valid_pairs[1:] if abs(v - chosen_val) > 1e-6
        ]
        if distinct_others:
            conflict_count += 1
            if len(conflict_samples) < 5:
                conflict_samples.append({
                    "row": row_idx,
                    "target": canonical_name,
                    "chosen_column": chosen_col,
                    "chosen_value": chosen_val,
                    "conflicting_values": {c: v for c, v in distinct_others},
                })
        merged.append(chosen_val)

    return pd.Series(merged, index=gdf.index), conflict_count, conflict_samples


def _merge_generic_columns(
    gdf: gpd.GeoDataFrame,
    cols: list[str],
    *,
    canonical_name: str,
) -> tuple[pd.Series, int, list[dict[str, Any]]]:
    """Merge non-numeric case-colliding columns by coalescing non-null values deterministically."""
    ordered = _order_collision_candidates(cols, canonical_name)
    raw_lists = [gdf[c].tolist() for c in ordered]
    merged: list[Any] = []
    conflict_count = 0
    conflict_samples: list[dict[str, Any]] = []

    for row_idx in range(len(gdf)):
        present: list[tuple[str, Any]] = []
        for col_name, values in zip(ordered, raw_lists):
            raw = values[row_idx]
            if not _is_missing_scalar(raw):
                present.append((col_name, raw))
        if not present:
            merged.append(None)
            continue
        chosen_col, chosen_val = present[0]
        others = [(c, v) for c, v in present[1:] if str(v) != str(chosen_val)]
        if others:
            conflict_count += 1
            if len(conflict_samples) < 5:
                conflict_samples.append({
                    "row": row_idx,
                    "target": canonical_name,
                    "chosen_column": chosen_col,
                    "chosen_value": chosen_val,
                    "conflicting_values": {c: v for c, v in others},
                })
        merged.append(chosen_val)

    return pd.Series(merged, index=gdf.index), conflict_count, conflict_samples


def deduplicate_dataframe_columns_case_insensitive(
    gdf: gpd.GeoDataFrame,
    *,
    fold_building_aliases: bool = False,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    """Return a DuckDB-safe GeoDataFrame with zero case-insensitive duplicate column names.

    When `fold_building_aliases=True`, also folds redundant `height` / `Height` into canonical
    `height_m` when `height_m` is present (and `Floor` into `floor`), using valid-value
    precedence and emitting structured conflict warnings.
    """
    geom_col = gdf.geometry.name if isinstance(gdf, gpd.GeoDataFrame) and gdf.geometry is not None else "geometry"

    # Preserve column order while grouping case-insensitive collisions.
    groups: dict[str, list[str]] = {}
    group_order: list[str] = []
    for col in gdf.columns:
        if col == geom_col:
            continue
        key = str(col).lower()
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(str(col))

    merged_collisions: dict[str, list[str]] = {}
    warnings_out: list[str] = []
    conflict_samples: list[dict[str, Any]] = []
    total_conflicts = 0

    new_data: dict[str, Any] = {}
    for key in group_order:
        col_list = groups[key]
        if len(col_list) == 1:
            col_name = col_list[0]
            target_name = key if (fold_building_aliases and key in {"floor", "height_m", "height", "height_estimated", "floor_estimated", "height_method", "height_confidence", "height_source", "data_source", "data_year"}) else col_name
            new_data[target_name] = gdf[col_name].values
            continue

        # Case-insensitive duplicate group detected!
        target_name = key if (key in {c.lower() for c in col_list} and (fold_building_aliases or key in col_list)) else col_list[0]
        if key in _FLOOR_GROUP_NAMES:
            series, c_cnt, c_samples = _merge_numeric_columns(
                gdf, col_list, canonical_name=key, min_v=0.1, max_v=180.0
            )
            target_name = key
        elif key in _HEIGHT_GROUP_NAMES:
            series, c_cnt, c_samples = _merge_numeric_columns(
                gdf, col_list, canonical_name=key, min_v=0.5, max_v=650.0
            )
            target_name = key
        else:
            series, c_cnt, c_samples = _merge_generic_columns(
                gdf, col_list, canonical_name=target_name
            )

        new_data[target_name] = series.values
        merged_collisions[target_name] = list(col_list)
        if c_cnt > 0:
            total_conflicts += c_cnt
            conflict_samples.extend(c_samples)
            ordered = _order_collision_candidates(col_list, target_name)
            msg = (
                f"检测到同名大小写冲突列 {col_list}（共 {c_cnt} 条记录值不一致），"
                f"已按确定性优先规则 {ordered}（有效非空值优先）合并至 '{target_name}'。"
            )
            warnings_out.append(msg)
            logger.warning(msg)

    out_gdf = gpd.GeoDataFrame(new_data, geometry=gdf[geom_col].values, crs=gdf.crs)

    # Fold redundant `height` alias into canonical `height_m` when both exist on a building layer.
    if fold_building_aliases and "height_m" in out_gdf.columns and "height" in out_gdf.columns:
        series, c_cnt, c_samples = _merge_numeric_columns(
            out_gdf,
            ["height_m", "height"],
            canonical_name="height_m",
            min_v=0.5,
            max_v=650.0,
        )
        out_gdf["height_m"] = series.values
        out_gdf = out_gdf.drop(columns=["height"])
        merged_collisions["height_m"] = ["height_m", "height"]
        if c_cnt > 0:
            total_conflicts += c_cnt
            conflict_samples.extend(c_samples)
            msg = (
                f"检测到建筑高度冗余列 ['height_m', 'height']（共 {c_cnt} 条记录值不一致），"
                "已按有效非空值优先规则 ['height_m', 'height'] 合并至 'height_m'。"
            )
            warnings_out.append(msg)
            logger.warning(msg)

    report = {
        "merged_collisions": merged_collisions,
        "conflict_count": total_conflicts,
        "conflict_samples": conflict_samples[:10],
        "warnings": warnings_out,
    }
    return out_gdf, report


def normalize_building_dataframe(
    gdf: gpd.GeoDataFrame,
    *,
    floor_height_m: float = 3.2,
    default_height_m: float = 12.0,
    default_source: str | None = None,
    default_year: str | None = None,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    """Normalize a building GeoDataFrame into the unified DuckDB-safe schema.

    Preserves height, floors, estimation flags (`height_estimated`, `floor_estimated`),
    provenance (`height_method`, `height_source`, `height_confidence`, `data_source`, `data_year`),
    and eliminates all case-colliding duplicate columns (e.g. `floor` vs `Floor`, `height` vs `Height`).
    """
    clean_gdf, report = deduplicate_dataframe_columns_case_insensitive(gdf, fold_building_aliases=True)
    if len(clean_gdf) == 0:
        return clean_gdf, report

    fh = max(2.4, min(5.0, float(floor_height_m or 3.2)))
    cols_lower = {str(c).lower(): str(c) for c in clean_gdf.columns if c != clean_gdf.geometry.name}

    floor_col = next((cols_lower[k] for k in FLOOR_CANDIDATE_KEYS if k in cols_lower), None)
    height_col = next((cols_lower[k] for k in HEIGHT_CANDIDATE_KEYS if k in cols_lower), None)
    est_col = cols_lower.get("height_estimated")
    flr_est_col = cols_lower.get("floor_estimated")
    method_col = cols_lower.get("height_method")
    conf_col = cols_lower.get("height_confidence")
    src_col = cols_lower.get("height_source") or cols_lower.get("data_source")
    year_col = cols_lower.get("data_year")

    if height_col and height_col != "height_m" and "height_m" not in clean_gdf.columns:
        clean_gdf["height_m"] = pd.to_numeric(clean_gdf[height_col], errors="coerce")
        height_col = "height_m"
    if floor_col and floor_col != "floor" and "floor" not in clean_gdf.columns:
        clean_gdf["floor"] = pd.to_numeric(clean_gdf[floor_col], errors="coerce")
        floor_col = "floor"

    # Normalize provenance flags row-by-row when partially present or missing.
    n = len(clean_gdf)
    h_raw_list = clean_gdf[height_col].tolist() if height_col else [None] * n
    f_raw_list = clean_gdf[floor_col].tolist() if floor_col else [None] * n
    est_raw_list = clean_gdf[est_col].tolist() if est_col else [None] * n
    fest_raw_list = clean_gdf[flr_est_col].tolist() if flr_est_col else [None] * n
    meth_raw_list = clean_gdf[method_col].tolist() if method_col else [None] * n
    conf_raw_list = clean_gdf[conf_col].tolist() if conf_col else [None] * n
    src_raw_list = clean_gdf[src_col].tolist() if src_col else [None] * n
    yr_raw_list = clean_gdf[year_col].tolist() if year_col else [None] * n

    h_est_out: list[bool] = []
    f_est_out: list[bool] = []
    meth_out: list[str] = []
    conf_out: list[float | None] = []
    src_out: list[str] = []
    yr_out: list[str] = []

    for i in range(n):
        h_v = _parse_valid_positive(h_raw_list[i], min_v=0.5, max_v=650.0)
        f_v = _parse_valid_positive(f_raw_list[i], min_v=0.1, max_v=180.0)
        est_flag = _parse_optional_bool(est_raw_list[i])
        fest_flag = _parse_optional_bool(fest_raw_list[i])
        meth = str(meth_raw_list[i] or "").strip()

        if est_flag is None:
            if meth and is_estimated_height_method(meth):
                est_flag = True
            elif h_v is None and f_v is None:
                est_flag = True
            else:
                est_flag = False
        elif meth and is_estimated_height_method(meth):
            est_flag = True
        elif h_v is None and f_v is None:
            est_flag = True

        if not meth:
            if est_flag:
                meth = "default_fallback"
            elif h_v is not None and f_v is not None:
                meth = "measured"
            elif h_v is not None:
                meth = "user_height"
            elif f_v is not None:
                meth = "user_floor"
            else:
                meth = "default_fallback"

        if fest_flag is None:
            if est_flag or f_v is None:
                fest_flag = True
            elif meth.lower() in {"gba_2025_lod1", "shadow_geometry", "shadow_gba_fused", "gba_2025_prior", "user_height"}:
                fest_flag = True
            else:
                fest_flag = False
        elif est_flag or f_v is None:
            fest_flag = True

        conf_v = _parse_valid_positive(conf_raw_list[i], min_v=0.0, max_v=1.0)
        if conf_v is None and est_flag:
            conf_v = 0.35

        src_v = str(src_raw_list[i] or "").strip() or (default_source or "user")
        yr_v = str(yr_raw_list[i] or "").strip() or (default_year or "")

        h_est_out.append(bool(est_flag))
        f_est_out.append(bool(fest_flag))
        meth_out.append(meth)
        conf_out.append(round(conf_v, 3) if conf_v is not None else None)
        src_out.append(src_v)
        yr_out.append(yr_v)

    clean_gdf["height_estimated"] = h_est_out
    clean_gdf["floor_estimated"] = f_est_out
    clean_gdf["height_method"] = meth_out
    clean_gdf["height_confidence"] = conf_out
    clean_gdf["height_source"] = src_out
    if default_year is not None or year_col is not None:
        clean_gdf["data_year"] = yr_out

    return clean_gdf, report


def normalize_vector_file_for_duckdb(
    src_path: Path,
    dst_path: Path,
    *,
    layer: str = "buildings",
) -> dict[str, Any]:
    """Read a vector file (GeoJSON/Shapefile/GPKG/Parquet), deduplicate case-colliding columns,
    and write a clean DuckDB-safe GeoJSON to `dst_path`.
    """
    src = Path(src_path)
    if src.suffix.lower() == ".parquet":
        gdf = gpd.read_parquet(src)
    else:
        gdf = gpd.read_file(src)

    if layer == "buildings":
        clean_gdf, report = normalize_building_dataframe(gdf)
    else:
        clean_gdf, report = deduplicate_dataframe_columns_case_insensitive(gdf, fold_building_aliases=False)

    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    clean_gdf.to_file(dst, driver="GeoJSON", index=False)
    return report
