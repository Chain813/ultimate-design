"""Schedule-Aware Multi-Modal GTFS Transit Isochrone Engine & Read-Only Store (L6-D Task 1A).

Hard invariants:
- Strict C3 missing-data honesty: missing transit feed/network (or zero stops/segments)
  immediately returns `status="insufficient_data"`, `reason_code="MISSING_TRANSIT_SCHEDULE"`,
  `missing_inputs=["transit_feed_or_schedule"]` (NEVER fabricates transit lines or coverage).
- Bounded, safe GTFS ZIP ingestion (`<= 25 MB` raw compressed, `<= 100 MB` decompressed via
  both ZIP-header check AND streaming read counter, member count cap, zip-slip & symlink
  rejection, UTF-8 BOM tolerance, GTFS >24:00:00 wrap-time support).
- Pure metric-CRS computation reusing `build_analysis_plane` and `safe_geojson_output`.
- All mutable transit feeds persist strictly inside `<project_dir>/harness-proposals.duckdb`
  (`gtfs_transit_feeds`) via `_DB_LOCK`, `_DB_CONFIG`, `_safe_rollback`; ALL read methods
  open DuckDB with `read_only=True` + `_table_exists_ro`, guaranteeing 0-byte SHA-256
  immutability on reads (and zero file/dir creation when DB does not exist).
- NEVER opens `workspace.duckdb` or `project-materials.duckdb` for writing.
"""
from __future__ import annotations

from bisect import bisect_left
from contextlib import closing
import csv
from decimal import Decimal
import heapq
import io
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4
import zipfile

import duckdb
import networkx as nx
import numpy as np
from shapely import force_2d, get_coordinates, make_valid
from shapely.geometry import LineString, Point, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

from desktop.backend.harness_core.rust_spatial_kernel import (
    is_rust_spatial_kernel_available,
    rust_csr_multi_source_dijkstra_cutoff,
    rust_transit_td_dijkstra,
)
from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    build_analysis_plane,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS, _Plane
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _digest,
    _encode,
    _init_tables,
    _now_iso,
    parse_store_limit,
)

TRANSIT_ISOCHRONE_REV = "l6d-transit-isochrone.v1"

# Bounded security limits for GTFS ZIP ingestion
MAX_GTFS_ZIP_BYTES = 25 * 1024 * 1024  # 25 MB compressed
MAX_GTFS_DECOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB decompressed total
MAX_GTFS_ZIP_MEMBERS = 256
_ZIP_READ_CHUNK_BYTES = 64 * 1024

# Multi-modal walking & transit routing constants (GB / 2025 Urban Health Check)
DEFAULT_WALK_SPEED_M_PER_MIN = 75.0  # 4.5 km/h
DEFAULT_MAX_WALK_ACCESS_M = 800.0
DEFAULT_DETOUR_FACTOR = 1.25
DEFAULT_THRESHOLDS_MIN: tuple[int, ...] = (15, 30, 45)
DEFAULT_PEAK_DEPARTURE_HHMM = "08:00"
DEFAULT_OFFPEAK_DEPARTURE_HHMM = "21:00"
TRANSFER_PENALTY_RAIL_RAIL_MIN = 4.0
TRANSFER_PENALTY_BUS_OTHER_MIN = 6.0
RAIL_COVERAGE_RADIUS_M = 800.0
NIGHT_TRANSIT_DESERT_RATIO_THRESHOLD = 0.50

# Peak service windows in minutes from midnight: 07:00-09:30 and 17:00-19:30
PEAK_WINDOWS_MIN: tuple[tuple[float, float], ...] = (
    (7.0 * 60.0, 9.5 * 60.0),
    (17.0 * 60.0, 19.5 * 60.0),
)

ALLOWED_TRANSIT_MODES = frozenset({"rail", "brt", "bus"})
ALLOWED_PERIOD_MODES = frozenset({"auto", "peak", "offpeak"})
_MODE_PRIORITY: dict[str, int] = {"rail": 3, "brt": 2, "bus": 1}
_REQUIRED_GTFS_TABLES = ("stops.txt", "routes.txt", "trips.txt", "stop_times.txt")
_OPTIONAL_GTFS_TABLES = ("frequencies.txt",)


# ── Strict Validation & Parsing Helpers ─────────────────────────────────────


def _validate_float(
    val: Any,
    name: str,
    *,
    allow_none: bool = False,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
) -> float | None:
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} 不能为空。")
    if isinstance(val, bool):
        raise ValueError(f"{name} 必须为有限数值，不能为布尔值。")
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            if allow_none:
                return None
            raise ValueError(f"{name} 不能为空字符串。")
        try:
            fv = float(cleaned)
        except ValueError as exc:
            raise ValueError(f"{name} 必须为有效数值，当前值: {val!r}。") from exc
    elif isinstance(val, (int, float, Decimal)):
        fv = float(val)
    else:
        raise ValueError(f"{name} 必须为有限数值。")

    if not math.isfinite(fv):
        raise ValueError(f"{name} 必须为有限数值（禁止 NaN / Inf）。")
    if min_val is not None:
        if (strict_min and fv <= min_val) or (not strict_min and fv < min_val):
            op = ">" if strict_min else ">="
            raise ValueError(f"{name} 必须满足 {op} {min_val}，当前值: {fv}。")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 超出上限 {max_val}，当前值: {fv}。")
    return fv


def _validate_positive_int(val: Any, name: str, *, max_val: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        raise ValueError(f"{name} 必须为正整数。")
    if max_val is not None and val > max_val:
        raise ValueError(f"{name} 超出上限 {max_val}。")
    return val


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_gtfs_time_min(raw: Any, field_name: str = "time") -> float:
    """Parse GTFS `HH:MM:SS` or `HH:MM` (including >24:00:00 wrap times up to 48:00:00) into minutes."""
    if not isinstance(raw, str):
        raise ValueError(f"{field_name} 必须为 HH:MM 或 HH:MM:SS 时间字符串。")
    text = raw.strip()
    parts = text.split(":")
    if len(parts) not in (2, 3) or not all(p and p.isascii() and p.isdigit() for p in parts):
        raise ValueError(f"{field_name} 时间格式无效: {raw!r}。")
    hours = int(parts[0])
    minutes = int(parts[1])
    seconds = int(parts[2]) if len(parts) == 3 else 0
    if (
        hours < 0
        or hours > 48
        or (hours == 48 and (minutes > 0 or seconds > 0))
        or minutes < 0
        or minutes >= 60
        or seconds < 0
        or seconds >= 60
    ):
        raise ValueError(f"{field_name} 时间超出有效范围: {raw!r}。")
    return hours * 60.0 + minutes + seconds / 60.0


def _format_hhmm(minutes_val: float) -> str:
    total_min = int(round(minutes_val))
    hh = total_min // 60
    mm = total_min % 60
    return f"{hh:02d}:{mm:02d}"


def _is_peak_time(minutes_from_midnight: float) -> bool:
    mod_min = minutes_from_midnight % 1440.0
    return any(start <= mod_min <= end for start, end in PEAK_WINDOWS_MIN)


def _normalize_mode(raw: Any, *, route_name_hint: str = "") -> str:
    if isinstance(raw, bool):
        raise ValueError("transit mode 不能为布尔值。")
    if raw is None:
        return "bus"
    text = str(raw).strip().lower()
    if text in ALLOWED_TRANSIT_MODES:
        return text
    if text in {"subway", "metro", "tram", "light_rail", "lightrail", "train", "railway", "轨道", "地铁"}:
        return "rail"
    if text in {"rapid_bus", "快速公交"}:
        return "brt"
    if text in {"公交", "常规公交", "trolleybus"}:
        return "bus"

    # Standard & extended GTFS numeric route_type mapping
    try:
        code = int(text)
    except ValueError as exc:
        raise ValueError(f"不支持的公共交通模式/route_type: {raw!r}。") from exc
    if code < 0:
        raise ValueError(f"不支持的负数 route_type: {raw!r}。")

    if code in {0, 1, 2, 5, 12} or (100 <= code <= 199) or (400 <= code <= 499) or (900 <= code <= 999):
        return "rail"
    hint = route_name_hint.lower()
    if code == 702 or ("brt" in hint) or ("快速公交" in hint):
        return "brt"
    return "bus"


def _transfer_penalty_min(prev_mode_group: str | None, next_mode: str) -> float:
    if prev_mode_group is None:
        return 0.0
    if prev_mode_group == "rail" and next_mode == "rail":
        return TRANSFER_PENALTY_RAIL_RAIL_MIN
    return TRANSFER_PENALTY_BUS_OTHER_MIN


def _prune_fifo_departures(pairs: list[tuple[float, float]]) -> tuple[list[float], list[float]]:
    """Sort `(dep, arr)` pairs and prune non-FIFO dominated departures so earliest dep >= t yields min arr."""
    if not pairs:
        return [], []
    sorted_pairs = sorted(pairs, key=lambda item: (item[0], item[1]))
    # Keep only entries strictly improving arrival over later departures (reverse scan)
    kept_rev: list[tuple[float, float]] = []
    min_arr_so_far = math.inf
    for dep, arr in reversed(sorted_pairs):
        if arr < min_arr_so_far - 1e-9:
            kept_rev.append((dep, arr))
            min_arr_so_far = arr
        elif abs(arr - min_arr_so_far) <= 1e-9 and kept_rev and dep > kept_rev[-1][0]:
            kept_rev[-1] = (dep, arr)
    kept_rev.reverse()
    # Deduplicate identical departure timestamps keeping earliest arrival
    dedup_deps: list[float] = []
    dedup_travels: list[float] = []
    for dep, arr in kept_rev:
        if dedup_deps and abs(dep - dedup_deps[-1]) <= 1e-9:
            continue
        dedup_deps.append(round(dep, 4))
        dedup_travels.append(round(max(0.0, arr - dep), 4))
    return dedup_deps, dedup_travels


def _build_network_summary(
    stops: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    scheduled_edges: list[dict[str, Any]],
    headway_edges: list[dict[str, Any]],
    scheduled_trip_count: int = 0,
) -> dict[str, int]:
    rail_stops = sum(1 for s in stops if s["mode"] == "rail")
    brt_stops = sum(1 for s in stops if s["mode"] == "brt")
    bus_stops = sum(1 for s in stops if s["mode"] == "bus")
    return {
        "stop_count": len(stops),
        "rail_stop_count": rail_stops,
        "brt_stop_count": brt_stops,
        "bus_stop_count": bus_stops,
        "line_count": len(lines),
        "scheduled_trip_count": int(scheduled_trip_count),
        "scheduled_edge_count": len(scheduled_edges),
        "headway_edge_count": len(headway_edges),
    }


def _assign_stop_modes(
    stops_by_id: dict[str, dict[str, Any]],
    edge_modes_by_stop: dict[str, set[str]],
) -> list[dict[str, Any]]:
    ordered: list[dict[str, Any]] = []
    for sid, st in stops_by_id.items():
        modes = set(edge_modes_by_stop.get(sid, set()))
        explicit = st.get("explicit_mode")
        if explicit in ALLOWED_TRANSIT_MODES:
            modes.add(explicit)
        if not modes:
            modes.add("bus")
        primary = max(modes, key=lambda m: _MODE_PRIORITY.get(m, 0))
        ordered.append({
            "stop_id": sid,
            "name": st["name"],
            "lon": round(float(st["lon"]), 7),
            "lat": round(float(st["lat"]), 7),
            "mode": primary,
            "modes": sorted(modes, key=lambda m: -_MODE_PRIORITY.get(m, 0)),
        })
    return ordered


# ── 1. Bounded Safe GTFS ZIP Parser ─────────────────────────────────────────


def _validate_zip_member_safety(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("GTFS_ZIP_UNSAFE_PATH: ZIP 条目名称无效或包含空字节。")
    if name.startswith("/") or name.startswith("\\"):
        raise ValueError(f"GTFS_ZIP_UNSAFE_PATH: 禁止绝对路径条目 ({name})。")
    # Reject Unix symlink entries stored in ZIP external attributes
    if ((info.external_attr >> 16) & 0o170000) == 0o120000:
        raise ValueError(f"GTFS_ZIP_UNSAFE_PATH: 禁止符号链接条目 ({name})。")
    normalized = name.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p]
    if not parts:
        raise ValueError(f"GTFS_ZIP_UNSAFE_PATH: 无效路径 ({name})。")
    if ":" in parts[0]:
        raise ValueError(f"GTFS_ZIP_UNSAFE_PATH: 禁止包含盘符路径 ({name})。")
    if any(p == ".." for p in parts):
        raise ValueError(f"GTFS_ZIP_UNSAFE_PATH: 检测到目录穿越路径 ({name})。")
    return normalized


def _read_bounded_zip_text(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    running_total: list[int],
    max_decompressed_bytes: int,
) -> str:
    chunks: list[bytes] = []
    try:
        with zf.open(info, "r") as stream:
            while True:
                chunk = stream.read(_ZIP_READ_CHUNK_BYTES)
                if not chunk:
                    break
                running_total[0] += len(chunk)
                if running_total[0] > max_decompressed_bytes:
                    raise ValueError(
                        f"GTFS_ZIP_BOMB_DETECTED: 解压体积超过安全上限 ({max_decompressed_bytes} bytes)。"
                    )
                chunks.append(chunk)
    except ValueError:
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise ValueError(f"CORRUPT_GTFS_ZIP: 读取 ZIP 条目失败 ({info.filename})。") from exc

    raw = b"".join(chunks)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"INVALID_GTFS_ENCODING: {info.filename} 必须为 UTF-8 编码。") from exc


def _iter_csv_rows(text: str) -> tuple[set[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return set(), []
    clean_headers = [h.strip() for h in reader.fieldnames if isinstance(h, str) and h.strip()]
    header_set = set(clean_headers)
    rows: list[dict[str, str]] = []
    for raw_row in reader:
        if not isinstance(raw_row, dict):
            continue
        cleaned: dict[str, str] = {}
        for k, v in raw_row.items():
            if not isinstance(k, str):
                continue
            key = k.strip()
            if not key:
                continue
            cleaned[key] = v.strip() if isinstance(v, str) else ""
        if any(cleaned.values()):
            rows.append(cleaned)
    return header_set, rows


def parse_gtfs_zip_bytes(
    raw_bytes: bytes | bytearray | memoryview,
    *,
    max_zip_bytes: int = MAX_GTFS_ZIP_BYTES,
    max_decompressed_bytes: int = MAX_GTFS_DECOMPRESSED_BYTES,
    max_members: int = MAX_GTFS_ZIP_MEMBERS,
) -> dict[str, Any]:
    """Safely parse bounded GTFS ZIP bytes into a compact canonical transit network dict."""
    if not isinstance(raw_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("INVALID_GTFS_ZIP: 必须提供字节流。")
    max_zip = _validate_positive_int(max_zip_bytes, "max_zip_bytes")
    max_decomp = _validate_positive_int(max_decompressed_bytes, "max_decompressed_bytes")
    max_mem = _validate_positive_int(max_members, "max_members")

    payload = bytes(raw_bytes)
    if not payload:
        raise ValueError("CORRUPT_GTFS_ZIP: GTFS ZIP 数据为空。")
    if len(payload) > max_zip:
        raise ValueError(f"GTFS_ZIP_TOO_LARGE: GTFS ZIP 体积 ({len(payload)} bytes) 超过上限 {max_zip} bytes。")

    try:
        zf = zipfile.ZipFile(io.BytesIO(payload), "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise ValueError("CORRUPT_GTFS_ZIP: 无效或损坏的 GTFS ZIP 文件。") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_mem:
            raise ValueError(f"GTFS_ZIP_TOO_MANY_MEMBERS: ZIP 条目数 ({len(infos)}) 超过上限 {max_mem}。")

        header_total_size = 0
        table_infos: dict[str, tuple[int, zipfile.ZipInfo]] = {}
        target_names = set(_REQUIRED_GTFS_TABLES) | set(_OPTIONAL_GTFS_TABLES)

        for info in infos:
            norm_name = _validate_zip_member_safety(info)
            if info.file_size < 0:
                raise ValueError("CORRUPT_GTFS_ZIP: ZIP 条目声明长度非法。")
            header_total_size += info.file_size
            if header_total_size > max_decomp:
                raise ValueError(
                    f"GTFS_ZIP_BOMB_DETECTED: ZIP 声明解压总大小 ({header_total_size} bytes) 超过上限 {max_decomp} bytes。"
                )
            if info.is_dir():
                continue
            parts = [p for p in norm_name.split("/") if p]
            if parts and parts[0] == "__MACOSX":
                continue
            base = parts[-1].lower()
            if base in target_names:
                depth = len(parts)
                prev = table_infos.get(base)
                if prev is None or depth < prev[0]:
                    table_infos[base] = (depth, info)

        missing_tables = [t for t in _REQUIRED_GTFS_TABLES if t not in table_infos]
        if missing_tables:
            raise ValueError(f"MISSING_GTFS_REQUIRED_TABLE: 缺少必需 GTFS 表: {', '.join(missing_tables)}。")

        running_decompressed = [0]
        texts: dict[str, str] = {}
        for tname in (*_REQUIRED_GTFS_TABLES, *_OPTIONAL_GTFS_TABLES):
            if tname in table_infos:
                texts[tname] = _read_bounded_zip_text(zf, table_infos[tname][1], running_decompressed, max_decomp)

    # 1) stops.txt
    stop_headers, stop_rows = _iter_csv_rows(texts["stops.txt"])
    if not {"stop_id", "stop_lat", "stop_lon"}.issubset(stop_headers):
        raise ValueError("INVALID_GTFS_SCHEMA: stops.txt 缺少 stop_id / stop_lat / stop_lon。")
    stops_by_id: dict[str, dict[str, Any]] = {}
    for row in stop_rows:
        sid = row.get("stop_id", "")
        if not sid:
            continue
        lat = float(_validate_float(row.get("stop_lat"), f"stops.txt[{sid}].stop_lat", min_val=-90.0, max_val=90.0))
        lon = float(_validate_float(row.get("stop_lon"), f"stops.txt[{sid}].stop_lon", min_val=-180.0, max_val=180.0))
        explicit_mode = _normalize_mode(row["mode"]) if row.get("mode") else None
        stops_by_id[sid] = {
            "stop_id": sid,
            "name": row.get("stop_name") or sid,
            "lon": lon,
            "lat": lat,
            "explicit_mode": explicit_mode,
        }

    # 2) routes.txt
    route_headers, route_rows = _iter_csv_rows(texts["routes.txt"])
    if "route_id" not in route_headers:
        raise ValueError("INVALID_GTFS_SCHEMA: routes.txt 缺少 route_id。")
    routes_by_id: dict[str, dict[str, str]] = {}
    for row in route_rows:
        rid = row.get("route_id", "")
        if not rid:
            continue
        rname = row.get("route_long_name") or row.get("route_short_name") or rid
        hint = " ".join(filter(None, [row.get("route_short_name", ""), row.get("route_long_name", ""), row.get("route_desc", "")]))
        rtype_raw = row.get("route_type") or "3"
        mode = _normalize_mode(rtype_raw, route_name_hint=hint)
        routes_by_id[rid] = {"route_id": rid, "name": rname, "mode": mode}

    # 3) trips.txt
    trip_headers, trip_rows = _iter_csv_rows(texts["trips.txt"])
    if not {"trip_id", "route_id"}.issubset(trip_headers):
        raise ValueError("INVALID_GTFS_SCHEMA: trips.txt 缺少 trip_id / route_id。")
    trips_by_id: dict[str, dict[str, str]] = {}
    for row in trip_rows:
        tid = row.get("trip_id", "")
        rid = row.get("route_id", "")
        if not tid or rid not in routes_by_id:
            continue
        trips_by_id[tid] = {
            "trip_id": tid,
            "route_id": rid,
            "direction_id": row.get("direction_id", ""),
            "mode": routes_by_id[rid]["mode"],
            "route_name": routes_by_id[rid]["name"],
        }

    # 4) optional frequencies.txt
    freq_by_trip: dict[str, list[dict[str, float]]] = {}
    if "frequencies.txt" in texts:
        f_headers, f_rows = _iter_csv_rows(texts["frequencies.txt"])
        if f_rows and not {"trip_id", "start_time", "end_time", "headway_secs"}.issubset(f_headers):
            raise ValueError("INVALID_GTFS_SCHEMA: frequencies.txt 缺少必需列。")
        for row in f_rows:
            tid = row.get("trip_id", "")
            if not tid or tid not in trips_by_id:
                continue
            start_min = _parse_gtfs_time_min(row.get("start_time", ""), f"frequencies[{tid}].start_time")
            end_min = _parse_gtfs_time_min(row.get("end_time", ""), f"frequencies[{tid}].end_time")
            hw_secs = float(
                _validate_float(row.get("headway_secs"), f"frequencies[{tid}].headway_secs", min_val=0.0, strict_min=True)
            )
            if end_min <= start_min:
                raise ValueError(f"INVALID_GTFS_FREQUENCY: trip={tid} 的 end_time 必须大于 start_time。")
            freq_by_trip.setdefault(tid, []).append({
                "start_min": round(start_min, 4),
                "end_min": round(end_min, 4),
                "headway_min": round(hw_secs / 60.0, 4),
            })

    # 5) stop_times.txt
    st_headers, st_rows = _iter_csv_rows(texts["stop_times.txt"])
    if not {"trip_id", "stop_id", "stop_sequence"}.issubset(st_headers):
        raise ValueError("INVALID_GTFS_SCHEMA: stop_times.txt 缺少 trip_id / stop_id / stop_sequence。")
    if "departure_time" not in st_headers and "arrival_time" not in st_headers:
        raise ValueError("INVALID_GTFS_SCHEMA: stop_times.txt 缺少 arrival_time / departure_time。")

    rows_by_trip: dict[str, list[tuple[int, str, float, float]]] = {}
    for row in st_rows:
        tid = row.get("trip_id", "")
        sid = row.get("stop_id", "")
        if tid not in trips_by_id or sid not in stops_by_id:
            continue
        seq_raw = row.get("stop_sequence", "")
        try:
            seq = int(seq_raw)
        except ValueError as exc:
            raise ValueError(f"INVALID_GTFS_STOP_SEQUENCE: trip={tid} stop_sequence={seq_raw!r}。") from exc
        if seq < 0:
            raise ValueError(f"INVALID_GTFS_STOP_SEQUENCE: stop_sequence 不能为负数 ({seq})。")
        arr_raw = row.get("arrival_time", "")
        dep_raw = row.get("departure_time", "")
        if not arr_raw and not dep_raw:
            continue
        arr_min = _parse_gtfs_time_min(arr_raw or dep_raw, f"stop_times[{tid}].arrival_time")
        dep_min = _parse_gtfs_time_min(dep_raw or arr_raw, f"stop_times[{tid}].departure_time")
        if dep_min < arr_min - 1e-6:
            raise ValueError(f"INVALID_GTFS_STOP_TIMES: trip={tid} stop={sid} departure_time 早于 arrival_time。")
        rows_by_trip.setdefault(tid, []).append((seq, sid, arr_min, dep_min))

    edge_modes_by_stop: dict[str, set[str]] = {}
    sched_buckets: dict[tuple[str, str, str, str], list[tuple[float, float]]] = {}
    hw_buckets: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    line_patterns: dict[str, dict[str, Any]] = {}
    scheduled_trip_count = 0

    for tid, seq_rows in rows_by_trip.items():
        if len(seq_rows) < 2:
            continue
        seq_rows.sort(key=lambda item: item[0])
        tmeta = trips_by_id[tid]
        rid = tmeta["route_id"]
        mode = tmeta["mode"]
        dir_tag = tmeta["direction_id"] if tmeta["direction_id"] != "" else f"{seq_rows[0][1]}_{seq_rows[-1][1]}"
        dir_line_id = f"{rid}::d{dir_tag}"

        stop_seq = [r[1] for r in seq_rows]
        seg_mins: list[float] = []
        trip_start_dep = seq_rows[0][3]

        for idx in range(len(seq_rows) - 1):
            _, u_stop, _, dep_u = seq_rows[idx]
            _, v_stop, arr_v, _ = seq_rows[idx + 1]
            travel = arr_v - dep_u
            if travel < -1e-6:
                raise ValueError(
                    f"INVALID_GTFS_STOP_TIMES: trip={tid} 站间 {u_stop}->{v_stop} 运行时间为负 ({travel:.2f} min)。"
                )
            travel = max(0.0, travel)
            seg_mins.append(round(travel, 4))
            edge_modes_by_stop.setdefault(u_stop, set()).add(mode)
            edge_modes_by_stop.setdefault(v_stop, set()).add(mode)

            if tid in freq_by_trip:
                offset_u = dep_u - trip_start_dep
                key = (u_stop, v_stop, dir_line_id, mode)
                bucket = hw_buckets.setdefault(key, {"travels": [], "windows": []})
                bucket["travels"].append(travel)
                for win in freq_by_trip[tid]:
                    bucket["windows"].append({
                        "start_min": round(win["start_min"] + offset_u, 4),
                        "end_min": round(win["end_min"] + offset_u, 4),
                        "headway_min": win["headway_min"],
                    })
            else:
                sched_buckets.setdefault((u_stop, v_stop, dir_line_id, mode), []).append((dep_u, arr_v))

        if tid not in freq_by_trip:
            scheduled_trip_count += 1

        if dir_line_id not in line_patterns or len(stop_seq) > len(line_patterns[dir_line_id]["stop_sequence"]):
            line_patterns[dir_line_id] = {
                "line_id": dir_line_id,
                "route_id": rid,
                "name": tmeta["route_name"],
                "mode": mode,
                "stop_sequence": stop_seq,
                "segment_minutes": seg_mins,
                "peak_headway_min": None,
                "offpeak_headway_min": None,
            }

    scheduled_edges: list[dict[str, Any]] = []
    for (u_stop, v_stop, dir_line_id, mode), pairs in sorted(sched_buckets.items()):
        deps, travels = _prune_fifo_departures(pairs)
        if deps:
            scheduled_edges.append({
                "from_stop_id": u_stop,
                "to_stop_id": v_stop,
                "line_id": dir_line_id,
                "mode": mode,
                "departures_min": deps,
                "travel_minutes": travels,
            })

    headway_edges: list[dict[str, Any]] = []
    for (u_stop, v_stop, dir_line_id, mode), bucket in sorted(hw_buckets.items()):
        avg_travel = sum(bucket["travels"]) / len(bucket["travels"])
        windows = sorted(bucket["windows"], key=lambda w: (w["start_min"], w["end_min"], w["headway_min"]))
        peak_hws = [w["headway_min"] for w in windows if _is_peak_time(0.5 * (w["start_min"] + w["end_min"]))]
        off_hws = [w["headway_min"] for w in windows if not _is_peak_time(0.5 * (w["start_min"] + w["end_min"]))]
        peak_hw = round(min(peak_hws), 4) if peak_hws else None
        off_hw = round(min(off_hws), 4) if off_hws else None
        headway_edges.append({
            "from_stop_id": u_stop,
            "to_stop_id": v_stop,
            "line_id": dir_line_id,
            "mode": mode,
            "travel_min": round(avg_travel, 4),
            "peak_headway_min": peak_hw,
            "offpeak_headway_min": off_hw,
            "windows": windows,
        })
        if dir_line_id in line_patterns:
            if peak_hw is not None:
                line_patterns[dir_line_id]["peak_headway_min"] = peak_hw
            if off_hw is not None:
                line_patterns[dir_line_id]["offpeak_headway_min"] = off_hw

    stops_out = _assign_stop_modes(stops_by_id, edge_modes_by_stop)
    lines_out = list(line_patterns.values())
    summary = _build_network_summary(
        stops_out,
        lines_out,
        scheduled_edges,
        headway_edges,
        scheduled_trip_count=scheduled_trip_count,
    )
    return {
        "source_format": "gtfs_zip",
        "has_exact_schedule": bool(scheduled_edges),
        "stops": stops_out,
        "lines": lines_out,
        "scheduled_edges": scheduled_edges,
        "headway_edges": headway_edges,
        "summary": summary,
    }


# ── 2. Structured JSON Schedule Normalizer ──────────────────────────────────


def _first_non_none(item: dict[str, Any], props: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """Look up canonical keys in priority order across top-level `item` then `props`, ignoring `None`."""
    for key in keys:
        for container in (item, props):
            val = container.get(key)
            if val is not None:
                return val
    return None


def _extract_stop_lon_lat(item: dict[str, Any], stop_id: str) -> tuple[float, float]:
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    if "geometry" in item and item["geometry"] is not None:
        gdict = item["geometry"]
        if not isinstance(gdict, dict) or gdict.get("type") != "Point":
            raise ValueError(f"stops[{stop_id}].geometry 必须为 GeoJSON Point。")
        coords = gdict.get("coordinates")
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            raise ValueError(f"stops[{stop_id}].geometry.coordinates 无效。")
        lon = float(_validate_float(coords[0], f"stops[{stop_id}].lon", min_val=-180.0, max_val=180.0))
        lat = float(_validate_float(coords[1], f"stops[{stop_id}].lat", min_val=-90.0, max_val=90.0))
        if len(coords) >= 3 and coords[2] is not None:
            _validate_float(coords[2], f"stops[{stop_id}].z")
        return lon, lat

    lon_raw = _first_non_none(item, props, ("lon", "lng"))
    lat_raw = _first_non_none(item, props, ("lat",))
    lon = float(_validate_float(lon_raw, f"stops[{stop_id}].lon", min_val=-180.0, max_val=180.0))
    lat = float(_validate_float(lat_raw, f"stops[{stop_id}].lat", min_val=-90.0, max_val=90.0))
    return lon, lat


def _validate_normalized_network(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate an already-canonicalized network dict (e.g. loaded from TransitFeedStore or parse_gtfs_zip_bytes)."""
    raw_stops = raw.get("stops")
    if not isinstance(raw_stops, list):
        raise ValueError("transit_network.stops 必须为列表。")
    stops_by_id: dict[str, dict[str, Any]] = {}
    for idx, st in enumerate(raw_stops):
        if not isinstance(st, dict):
            raise ValueError(f"transit_network.stops[{idx}] 必须为对象字典。")
        sid = str(st.get("stop_id") or "").strip()
        if not sid:
            raise ValueError(f"transit_network.stops[{idx}] 缺少 stop_id。")
        lon, lat = _extract_stop_lon_lat(st, sid)
        mode_raw = st.get("mode")
        explicit_mode = _normalize_mode(mode_raw) if mode_raw is not None else None
        stops_by_id[sid] = {
            "stop_id": sid,
            "name": str(st.get("name") or sid).strip() or sid,
            "lon": lon,
            "lat": lat,
            "explicit_mode": explicit_mode,
        }

    edge_modes_by_stop: dict[str, set[str]] = {}
    scheduled_edges: list[dict[str, Any]] = []
    for idx, edge in enumerate(raw.get("scheduled_edges") or []):
        if not isinstance(edge, dict):
            raise ValueError(f"scheduled_edges[{idx}] 必须为对象字典。")
        u = str(edge.get("from_stop_id") or "").strip()
        v = str(edge.get("to_stop_id") or "").strip()
        lid = str(edge.get("line_id") or "").strip()
        if u not in stops_by_id or v not in stops_by_id or not lid:
            raise ValueError(f"scheduled_edges[{idx}] 引用了无效站点或线路。")
        mode = _normalize_mode(edge.get("mode"))
        deps = edge.get("departures_min")
        travels = edge.get("travel_minutes")
        if not isinstance(deps, list) or not isinstance(travels, list) or len(deps) != len(travels):
            raise ValueError(f"scheduled_edges[{idx}] departures_min / travel_minutes 无效。")
        clean_deps = [float(_validate_float(d, f"scheduled_edges[{idx}].dep", min_val=0.0, max_val=3480.0)) for d in deps]
        clean_tr = [float(_validate_float(t, f"scheduled_edges[{idx}].travel", min_val=0.0, max_val=600.0)) for t in travels]
        pairs = [(d, d + t) for d, t in zip(clean_deps, clean_tr)]
        p_deps, p_tr = _prune_fifo_departures(pairs)
        if p_deps:
            scheduled_edges.append({
                "from_stop_id": u,
                "to_stop_id": v,
                "line_id": lid,
                "mode": mode,
                "departures_min": p_deps,
                "travel_minutes": p_tr,
            })
            edge_modes_by_stop.setdefault(u, set()).add(mode)
            edge_modes_by_stop.setdefault(v, set()).add(mode)

    headway_edges: list[dict[str, Any]] = []
    for idx, edge in enumerate(raw.get("headway_edges") or []):
        if not isinstance(edge, dict):
            raise ValueError(f"headway_edges[{idx}] 必须为对象字典。")
        u = str(edge.get("from_stop_id") or "").strip()
        v = str(edge.get("to_stop_id") or "").strip()
        lid = str(edge.get("line_id") or "").strip()
        if u not in stops_by_id or v not in stops_by_id or not lid:
            raise ValueError(f"headway_edges[{idx}] 引用了无效站点或线路。")
        mode = _normalize_mode(edge.get("mode"))
        travel = float(_validate_float(edge.get("travel_min"), f"headway_edges[{idx}].travel_min", min_val=0.0, max_val=600.0))
        peak_hw = _validate_float(
            edge.get("peak_headway_min"),
            f"headway_edges[{idx}].peak_headway_min",
            allow_none=True,
            min_val=0.0,
            strict_min=True,
        )
        off_hw = _validate_float(
            edge.get("offpeak_headway_min"),
            f"headway_edges[{idx}].offpeak_headway_min",
            allow_none=True,
            min_val=0.0,
            strict_min=True,
        )
        raw_wins = edge.get("windows") or []
        clean_wins: list[dict[str, float]] = []
        if not isinstance(raw_wins, list):
            raise ValueError(f"headway_edges[{idx}].windows 必须为列表。")
        for w in raw_wins:
            if not isinstance(w, dict):
                raise ValueError(f"headway_edges[{idx}].windows 元素必须为对象。")
            s_m = float(_validate_float(w.get("start_min"), "window.start_min", min_val=0.0, max_val=3480.0))
            e_m = float(_validate_float(w.get("end_min"), "window.end_min", min_val=0.0, max_val=3480.0))
            h_m = float(_validate_float(w.get("headway_min"), "window.headway_min", min_val=0.0, strict_min=True))
            if e_m <= s_m:
                raise ValueError("window.end_min 必须大于 start_min。")
            clean_wins.append({"start_min": round(s_m, 4), "end_min": round(e_m, 4), "headway_min": round(h_m, 4)})
        headway_edges.append({
            "from_stop_id": u,
            "to_stop_id": v,
            "line_id": lid,
            "mode": mode,
            "travel_min": round(travel, 4),
            "peak_headway_min": round(peak_hw, 4) if peak_hw is not None else None,
            "offpeak_headway_min": round(off_hw, 4) if off_hw is not None else None,
            "windows": clean_wins,
        })
        edge_modes_by_stop.setdefault(u, set()).add(mode)
        edge_modes_by_stop.setdefault(v, set()).add(mode)

    stops_out = _assign_stop_modes(stops_by_id, edge_modes_by_stop)
    lines_out = raw.get("lines") if isinstance(raw.get("lines"), list) else []
    src_fmt = str(raw.get("source_format") or "json_schedule")
    prev_summary = raw.get("summary") if isinstance(raw.get("summary"), dict) else {}
    summary = _build_network_summary(
        stops_out,
        lines_out,
        scheduled_edges,
        headway_edges,
        scheduled_trip_count=int(prev_summary.get("scheduled_trip_count") or 0),
    )
    return {
        "source_format": src_fmt,
        "has_exact_schedule": bool(scheduled_edges),
        "stops": stops_out,
        "lines": lines_out,
        "scheduled_edges": scheduled_edges,
        "headway_edges": headway_edges,
        "summary": summary,
    }


def normalize_transit_network(raw_network: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a structured JSON transit schedule (or canonical GTFS dict)."""
    if not isinstance(raw_network, dict):
        raise ValueError("transit_network 必须为字典对象。")

    # Fast-path for already-canonicalized network containing explicit edge lists
    if "scheduled_edges" in raw_network or "headway_edges" in raw_network:
        return _validate_normalized_network(raw_network)

    raw_stops = raw_network.get("stops")
    raw_lines = raw_network.get("lines")
    if raw_stops is None:
        raw_stops = []
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_stops, list):
        raise ValueError("transit_network.stops 必须为列表。")
    if not isinstance(raw_lines, list):
        raise ValueError("transit_network.lines 必须为列表。")

    stops_by_id: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(raw_stops):
        if not isinstance(item, dict):
            raise ValueError(f"stops[{idx}] 必须为对象字典。")
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        sid_raw = item.get("stop_id") or item.get("id") or props.get("stop_id") or props.get("id")
        if not isinstance(sid_raw, str) or not sid_raw.strip():
            raise ValueError(f"stops[{idx}] 缺少有效 stop_id。")
        sid = sid_raw.strip()
        lon, lat = _extract_stop_lon_lat(item, sid)
        name_raw = _first_non_none(item, props, ("name",)) or sid
        mode_raw = _first_non_none(item, props, ("mode",))
        explicit_mode = _normalize_mode(mode_raw) if mode_raw is not None else None
        stops_by_id[sid] = {
            "stop_id": sid,
            "name": str(name_raw).strip() or sid,
            "lon": lon,
            "lat": lat,
            "explicit_mode": explicit_mode,
        }

    edge_modes_by_stop: dict[str, set[str]] = {}
    scheduled_edges: list[dict[str, Any]] = []
    headway_edges: list[dict[str, Any]] = []
    lines_out: list[dict[str, Any]] = []
    scheduled_trip_count = 0

    for idx, line in enumerate(raw_lines):
        if not isinstance(line, dict):
            raise ValueError(f"lines[{idx}] 必须为对象字典。")
        lid_raw = line.get("line_id") or line.get("id")
        if not isinstance(lid_raw, str) or not lid_raw.strip():
            raise ValueError(f"lines[{idx}] 缺少有效 line_id。")
        lid = lid_raw.strip()
        lname = str(line.get("name") or lid).strip() or lid
        mode = _normalize_mode(line.get("mode"))

        stop_seq_raw = line.get("stop_sequence")
        if not isinstance(stop_seq_raw, list) or len(stop_seq_raw) < 2:
            raise ValueError(f"lines[{lid}].stop_sequence 必须包含至少 2 个站点。")
        stop_seq: list[str] = []
        for s_item in stop_seq_raw:
            if not isinstance(s_item, str) or s_item.strip() not in stops_by_id:
                raise ValueError(f"lines[{lid}].stop_sequence 包含未定义站点: {s_item!r}。")
            stop_seq.append(s_item.strip())

        seg_raw = line.get("segment_minutes")
        if not isinstance(seg_raw, list) or len(seg_raw) != len(stop_seq) - 1:
            raise ValueError(f"lines[{lid}].segment_minutes 长度必须等于 len(stop_sequence) - 1。")
        seg_mins = [
            float(_validate_float(v, f"lines[{lid}].segment_minutes[{k}]", min_val=0.0, max_val=600.0))
            for k, v in enumerate(seg_raw)
        ]

        bidir_raw = line.get("bidirectional", True)
        if not isinstance(bidir_raw, bool):
            raise ValueError(f"lines[{lid}].bidirectional 必须为布尔值。")

        deps_raw = line.get("departures_hhmm")
        departures_min: list[float] = []
        if deps_raw is not None:
            if not isinstance(deps_raw, list):
                raise ValueError(f"lines[{lid}].departures_hhmm 必须为字符串列表。")
            departures_min = sorted(
                _parse_gtfs_time_min(d, f"lines[{lid}].departures_hhmm")
                for d in deps_raw
            )

        has_peak_key = "peak_headway_min" in line
        has_off_key = "offpeak_headway_min" in line
        peak_hw = _validate_float(
            line.get("peak_headway_min"),
            f"lines[{lid}].peak_headway_min",
            allow_none=True,
            min_val=0.0,
            strict_min=True,
        )
        off_hw = _validate_float(
            line.get("offpeak_headway_min"),
            f"lines[{lid}].offpeak_headway_min",
            allow_none=True,
            min_val=0.0,
            strict_min=True,
        )
        if not departures_min:
            if peak_hw is None and off_hw is None:
                raise ValueError(
                    f"lines[{lid}] 必须提供正值 peak_headway_min / offpeak_headway_min 或 departures_hhmm。"
                )
            if peak_hw is not None and not has_off_key:
                off_hw = peak_hw
            elif off_hw is not None and not has_peak_key:
                peak_hw = off_hw

        for sid in stop_seq:
            edge_modes_by_stop.setdefault(sid, set()).add(mode)

        directions: list[tuple[str, list[str], list[float]]] = [(f"{lid}::fwd", stop_seq, seg_mins)]
        if bidir_raw:
            directions.append((f"{lid}::rev", list(reversed(stop_seq)), list(reversed(seg_mins))))

        if departures_min:
            for dir_lid, d_seq, d_segs in directions:
                scheduled_trip_count += len(departures_min)
                cum_offset = 0.0
                for k, seg_t in enumerate(d_segs):
                    u_s, v_s = d_seq[k], d_seq[k + 1]
                    pairs = [(dep + cum_offset, dep + cum_offset + seg_t) for dep in departures_min]
                    p_deps, p_tr = _prune_fifo_departures(pairs)
                    scheduled_edges.append({
                        "from_stop_id": u_s,
                        "to_stop_id": v_s,
                        "line_id": dir_lid,
                        "mode": mode,
                        "departures_min": p_deps,
                        "travel_minutes": p_tr,
                    })
                    cum_offset += seg_t
        else:
            for dir_lid, d_seq, d_segs in directions:
                for k, seg_t in enumerate(d_segs):
                    headway_edges.append({
                        "from_stop_id": d_seq[k],
                        "to_stop_id": d_seq[k + 1],
                        "line_id": dir_lid,
                        "mode": mode,
                        "travel_min": round(seg_t, 4),
                        "peak_headway_min": round(peak_hw, 4) if peak_hw is not None else None,
                        "offpeak_headway_min": round(off_hw, 4) if off_hw is not None else None,
                        "windows": [],
                    })

        lines_out.append({
            "line_id": lid,
            "name": lname,
            "mode": mode,
            "stop_sequence": stop_seq,
            "segment_minutes": [round(t, 4) for t in seg_mins],
            "peak_headway_min": round(peak_hw, 4) if peak_hw is not None else None,
            "offpeak_headway_min": round(off_hw, 4) if off_hw is not None else None,
            "departures_min": [round(d, 4) for d in departures_min],
        })

    stops_out = _assign_stop_modes(stops_by_id, edge_modes_by_stop)
    summary = _build_network_summary(
        stops_out,
        lines_out,
        scheduled_edges,
        headway_edges,
        scheduled_trip_count=scheduled_trip_count,
    )
    return {
        "source_format": "json_schedule",
        "has_exact_schedule": bool(scheduled_edges),
        "stops": stops_out,
        "lines": lines_out,
        "scheduled_edges": scheduled_edges,
        "headway_edges": headway_edges,
        "summary": summary,
    }


# ── 3. Geometry & Walking Road Network Extraction ───────────────────────────


def _unwrap_items(raw: Any, field_name: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError(f"{field_name} FeatureCollection 格式无效。")
            out_fc: list[dict[str, Any]] = []
            for idx, feat in enumerate(feats):
                if not isinstance(feat, dict):
                    raise ValueError(f"{field_name}.features[{idx}] 必须为对象字典。")
                out_fc.append(feat)
            return out_fc
        return [raw]
    if isinstance(raw, (list, tuple)):
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError(f"{field_name}[{idx}] 必须为对象字典。")
            out.append(item)
        return out
    raise ValueError(f"{field_name} 必须为要素列表、GeoJSON Feature 或 FeatureCollection。")


def _validate_geojson_pos(pos: Any, field_name: str) -> tuple[float, float]:
    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
        raise ValueError(f"{field_name} 坐标点必须为至少包含 [lon, lat] 的数组。")
    lon = float(_validate_float(pos[0], f"{field_name}.lon", min_val=-180.0, max_val=180.0))
    lat = float(_validate_float(pos[1], f"{field_name}.lat", min_val=-90.0, max_val=90.0))
    if len(pos) >= 3 and pos[2] is not None:
        _validate_float(pos[2], f"{field_name}.z")
    return lon, lat


def _validate_geojson_ring(ring: Any, field_name: str) -> None:
    if not isinstance(ring, (list, tuple)) or len(ring) < 4:
        raise ValueError(f"{field_name} 多边形环必须包含至少 4 个闭合顶点。")
    pts = [_validate_geojson_pos(p, field_name) for p in ring]
    if pts[0] != pts[-1]:
        raise ValueError(f"{field_name} 多边形环未闭合。")


def _validate_geojson_coords(gtype: str, coords: Any, field_name: str) -> None:
    if gtype == "Point":
        _validate_geojson_pos(coords, field_name)
    elif gtype == "MultiPoint":
        if not isinstance(coords, (list, tuple)) or not coords:
            raise ValueError(f"{field_name} MultiPoint 坐标不能为空。")
        for pos in coords:
            _validate_geojson_pos(pos, field_name)
    elif gtype == "LineString":
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            raise ValueError(f"{field_name} LineString 必须包含至少 2 个顶点。")
        for pos in coords:
            _validate_geojson_pos(pos, field_name)
    elif gtype == "MultiLineString":
        if not isinstance(coords, (list, tuple)) or not coords:
            raise ValueError(f"{field_name} MultiLineString 坐标不能为空。")
        for line in coords:
            if not isinstance(line, (list, tuple)) or len(line) < 2:
                raise ValueError(f"{field_name} MultiLineString 子线必须包含至少 2 个顶点。")
            for pos in line:
                _validate_geojson_pos(pos, field_name)
    elif gtype == "Polygon":
        if not isinstance(coords, (list, tuple)) or not coords:
            raise ValueError(f"{field_name} Polygon 必须包含至少一个闭合环。")
        for ring in coords:
            _validate_geojson_ring(ring, field_name)
    elif gtype == "MultiPolygon":
        if not isinstance(coords, (list, tuple)) or not coords:
            raise ValueError(f"{field_name} MultiPolygon 坐标不能为空。")
        for poly in coords:
            if not isinstance(poly, (list, tuple)) or not poly:
                raise ValueError(f"{field_name} MultiPolygon 子多边形必须包含至少一个闭合环。")
            for ring in poly:
                _validate_geojson_ring(ring, field_name)
    else:
        raise ValueError(f"{field_name} 不支持的 GeoJSON 几何类型: {gtype!r}。")


def _safe_rep_point(geom: Any, field_name: str) -> Point:
    try:
        pt = geom if geom.geom_type == "Point" else geom.representative_point()
    except _GEOM_ERRORS as exc:
        raise ValueError(f"{field_name} 无法计算代表点。") from exc
    if pt.is_empty or not (math.isfinite(float(pt.x)) and math.isfinite(float(pt.y))):
        raise ValueError(f"{field_name} 代表点坐标无效。")
    return pt


def _parcel_snap_points(gp: Any, field_name: str) -> list[Point]:
    """Return representative point(s) inside a parcel (one per polygonal part for MultiPolygon/GC)."""
    if gp.geom_type == "Point":
        return [gp]
    if gp.geom_type == "MultiPolygon":
        pts = [_safe_rep_point(sub, field_name) for sub in gp.geoms if not sub.is_empty and float(sub.area) > 0.0]
        return pts or [_safe_rep_point(gp, field_name)]
    if gp.geom_type == "GeometryCollection":
        poly_pts: list[Point] = []
        for sub in gp.geoms:
            if sub.is_empty:
                continue
            if sub.geom_type == "Polygon" and float(sub.area) > 0.0:
                poly_pts.append(_safe_rep_point(sub, field_name))
            elif sub.geom_type == "MultiPolygon":
                for p in sub.geoms:
                    if not p.is_empty and float(p.area) > 0.0:
                        poly_pts.append(_safe_rep_point(p, field_name))
        return poly_pts or [_safe_rep_point(gp, field_name)]
    return [_safe_rep_point(gp, field_name)]


def _parse_wgs84_geom(item: dict[str, Any], field_name: str):
    if "geometry" in item and item["geometry"] is not None:
        gdict = item["geometry"]
    elif item.get("type") in {"Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}:
        gdict = item
    else:
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        lon_raw = _first_non_none(item, props, ("lon", "lng"))
        lat_raw = _first_non_none(item, props, ("lat",))
        if lon_raw is not None and lat_raw is not None:
            lon = float(_validate_float(lon_raw, f"{field_name}.lon", min_val=-180.0, max_val=180.0))
            lat = float(_validate_float(lat_raw, f"{field_name}.lat", min_val=-90.0, max_val=90.0))
            return Point(lon, lat)
        raise ValueError(f"{field_name} 缺少有效 geometry 或 lon/lat。")

    if not isinstance(gdict, dict):
        raise ValueError(f"{field_name}.geometry 格式无效。")
    gtype = gdict.get("type")
    if not isinstance(gtype, str):
        raise ValueError(f"{field_name}.geometry 缺少有效 type。")
    _validate_geojson_coords(gtype, gdict.get("coordinates"), field_name)
    try:
        geom = force_2d(shape(gdict))
        if geom.is_empty:
            raise ValueError(f"{field_name} 几何为空。")
        if not geom.is_valid:
            geom = make_valid(geom)
        if geom.is_empty:
            raise ValueError(f"{field_name} 几何为空。")
        raw_coords = get_coordinates(geom)
        if raw_coords.size == 0 or not all(math.isfinite(float(v)) for xy in raw_coords for v in xy):
            raise ValueError(f"{field_name} 几何坐标包含非有限值。")
        bounds = geom.bounds
        if not all(math.isfinite(v) for v in bounds):
            raise ValueError(f"{field_name} 几何坐标无效。")
    except ValueError:
        raise
    except _GEOM_ERRORS as exc:
        raise ValueError(f"{field_name} 几何解析失败。") from exc
    return geom


def _iter_linestrings(geom: Any) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom] if float(geom.length) > 0.1 else []
    if geom.geom_type == "MultiLineString":
        return [g for g in geom.geoms if g.geom_type == "LineString" and float(g.length) > 0.1]
    if geom.geom_type == "GeometryCollection":
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_linestrings(sub))
        return out
    return []


def _extract_first_numeric(item: dict[str, Any], keys: tuple[str, ...], field_name: str) -> float | None:
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    for key in keys:
        for container in (item, props):
            val = container.get(key)
            if val is not None:
                return _validate_float(val, f"{field_name}.{key}", min_val=0.0)
    return None


def _build_road_walk_graph(
    road_lines_proj: list[LineString],
    snap_points: dict[str, Point],
    snap_cutoff_m: float,
) -> tuple[nx.Graph, dict[Any, tuple[float, float]], dict[str, float]]:
    """Build planar-noded metric walking graph with exact vertex preservation & projection snapping."""
    noded = unary_union(road_lines_proj)
    raw_segs = _iter_linestrings(noded)
    if not raw_segs:
        return nx.Graph(), {}, {}

    # Explode multi-vertex polylines & closed loops into straight 2-point segments so corners/loops never vanish
    straight_segs: list[LineString] = []
    for seg in raw_segs:
        coords = list(seg.coords)
        for i in range(len(coords) - 1):
            c0 = coords[i]
            c1 = coords[i + 1]
            if math.hypot(float(c1[0]) - float(c0[0]), float(c1[1]) - float(c0[1])) > 0.1:
                straight_segs.append(LineString([(float(c0[0]), float(c0[1])), (float(c1[0]), float(c1[1]))]))

    if not straight_segs:
        return nx.Graph(), {}, {}

    total_len = sum(float(s.length) for s in straight_segs)
    sub_step = max(50.0, total_len / 1500.0)

    # Subdivide only long individual straight 2-point segments (exact linear interpolation)
    segments: list[LineString] = []
    for seg in straight_segs:
        slen = float(seg.length)
        if slen <= sub_step:
            segments.append(seg)
        else:
            n_parts = max(2, int(math.ceil(slen / sub_step)))
            x0, y0 = float(seg.coords[0][0]), float(seg.coords[0][1])
            x1, y1 = float(seg.coords[-1][0]), float(seg.coords[-1][1])
            for k in range(n_parts):
                f0 = k / n_parts
                f1 = (k + 1) / n_parts
                sub = LineString([
                    (x0 + (x1 - x0) * f0, y0 + (y1 - y0) * f0),
                    (x0 + (x1 - x0) * f1, y0 + (y1 - y0) * f1),
                ])
                if float(sub.length) > 0.1:
                    segments.append(sub)

    if not segments:
        return nx.Graph(), {}, {}

    # Snap each point of interest onto its nearest road segment (within snap_cutoff_m)
    tree = STRtree(segments)
    snaps_per_seg: dict[int, list[tuple[float, str, float]]] = {}
    snap_dists: dict[str, float] = {}

    for key, pt in snap_points.items():
        seg_idx = int(tree.nearest(pt))
        seg = segments[seg_idx]
        d_perp = float(pt.distance(seg))
        if d_perp <= snap_cutoff_m + 1e-6:
            pos = float(seg.project(pt))
            snaps_per_seg.setdefault(seg_idx, []).append((pos, key, d_perp))
            snap_dists[key] = d_perp

    graph = nx.Graph()
    node_xy: dict[Any, tuple[float, float]] = {}
    coord_to_nid: dict[tuple[int, int], int] = {}
    next_nid = 0

    def get_road_nid(x: float, y: float) -> int:
        nonlocal next_nid
        qkey = (int(round(x * 10.0)), int(round(y * 10.0)))
        nid = coord_to_nid.get(qkey)
        if nid is None:
            nid = next_nid
            next_nid += 1
            coord_to_nid[qkey] = nid
            node_xy[nid] = (x, y)
            graph.add_node(nid, is_road=True)
        return nid

    for seg_idx, seg in enumerate(segments):
        slen = float(seg.length)
        p0 = seg.coords[0]
        p1 = seg.coords[-1]
        u0 = get_road_nid(float(p0[0]), float(p0[1]))
        u1 = get_road_nid(float(p1[0]), float(p1[1]))

        seg_snaps = snaps_per_seg.get(seg_idx)
        if not seg_snaps:
            if u0 != u1:
                prev = graph.get_edge_data(u0, u1)
                if prev is None or slen < prev["length_m"]:
                    graph.add_edge(u0, u1, length_m=slen, is_road=True)
            continue

        # Sort snapped projections along segment and insert split nodes so co-segment points connect directly
        seg_snaps.sort(key=lambda item: item[0])
        prev_nid = u0
        prev_pos = 0.0
        for pos, pkey, d_perp in seg_snaps:
            pos_c = max(0.0, min(slen, pos))
            if pos_c <= 0.05:
                proj_nid = u0
            elif pos_c >= slen - 0.05:
                proj_nid = u1
            else:
                proj_pt = seg.interpolate(pos_c)
                proj_nid = get_road_nid(float(proj_pt.x), float(proj_pt.y))

            if proj_nid != prev_nid:
                part_len = max(0.05, pos_c - prev_pos)
                prev_e = graph.get_edge_data(prev_nid, proj_nid)
                if prev_e is None or part_len < prev_e["length_m"]:
                    graph.add_edge(prev_nid, proj_nid, length_m=part_len, is_road=True)
                prev_nid = proj_nid
                prev_pos = pos_c

            pt = snap_points[pkey]
            node_xy[pkey] = (float(pt.x), float(pt.y))
            graph.add_node(pkey, is_road=False)
            prev_c = graph.get_edge_data(pkey, proj_nid)
            if prev_c is None or d_perp < prev_c["length_m"]:
                graph.add_edge(pkey, proj_nid, length_m=max(0.0, d_perp), is_road=False)

        if prev_nid != u1:
            rem_len = max(0.05, slen - prev_pos)
            prev_e = graph.get_edge_data(prev_nid, u1)
            if prev_e is None or rem_len < prev_e["length_m"]:
                graph.add_edge(prev_nid, u1, length_m=rem_len, is_road=True)

    return graph, node_xy, snap_dists


# ── 4. Time-Dependent Multi-Modal Dijkstra & Isochrone Solver ───────────────


def _pack_road_graph_csr(road_graph: nx.Graph, *, weight: str = "length_m") -> dict[str, Any]:
    """Convert an undirected NetworkX road graph into compact CSR arrays once for parallel Rust Dijkstra."""
    nodes_list = list(road_graph.nodes())
    n_nodes = len(nodes_list)
    node_to_idx = {node: i for i, node in enumerate(nodes_list)}
    row_ptr = np.empty(n_nodes + 1, dtype=np.uint32)
    row_ptr[0] = 0
    col_list: list[int] = []
    wt_list: list[float] = []
    adj = road_graph.adj
    for i, u in enumerate(nodes_list):
        for v, edata in adj[u].items():
            col_list.append(node_to_idx[v])
            wt_list.append(float(edata.get(weight, 1.0)))
        row_ptr[i + 1] = len(col_list)
    return {
        "nodes_list": nodes_list,
        "node_to_idx": node_to_idx,
        "n_nodes": n_nodes,
        "row_ptr": row_ptr,
        "col_idx": np.fromiter(col_list, dtype=np.uint32, count=len(col_list)),
        "weights": np.fromiter(wt_list, dtype=np.float64, count=len(wt_list)),
    }


def _batch_road_dijkstra_cutoff(
    road_graph: nx.Graph,
    source_keys: list[Any],
    cutoff: float,
    *,
    weight: str = "length_m",
    csr_pack: dict[str, Any] | None = None,
) -> dict[Any, dict[Any, float]]:
    """Run cutoff single-source shortest path lengths across `source_keys` in parallel via Rust CSR Dijkstra."""
    if not source_keys:
        return {}

    if is_rust_spatial_kernel_available():
        pack = csr_pack if csr_pack is not None else _pack_road_graph_csr(road_graph, weight=weight)
        node_to_idx = pack["node_to_idx"]
        nodes_list = pack["nodes_list"]
        valid_keys = [k for k in source_keys if k in node_to_idx]
        if not valid_keys:
            return {}
        src_indices = np.asarray([node_to_idx[k] for k in valid_keys], dtype=np.uint32)
        rust_res = rust_csr_multi_source_dijkstra_cutoff(
            pack["n_nodes"],
            pack["row_ptr"],
            pack["col_idx"],
            pack["weights"],
            src_indices,
            float(cutoff),
        )
        if rust_res is not None:
            out: dict[Any, dict[Any, float]] = {}
            for key, (n_arr, d_arr) in zip(valid_keys, rust_res, strict=True):
                out[key] = {
                    nodes_list[ni]: dist
                    for ni, dist in zip(n_arr.tolist(), d_arr.tolist(), strict=True)
                }
            return out

    return {
        key: nx.single_source_dijkstra_path_length(road_graph, key, cutoff=cutoff, weight=weight)
        for key in source_keys
        if key in road_graph
    }


def _encode_transit_mode_u8(mode: str) -> int:
    if mode == "rail":
        return 1
    if mode == "brt":
        return 2
    return 0


def _pack_td_transit_csr(
    *,
    origin_stop_walks: dict[str, float],
    stop_transfer_walks: dict[str, list[tuple[str, float]]],
    sched_adj: dict[str, list[dict[str, Any]]],
    hw_adj: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Pack multi-modal transit graph into CSR arrays for `rust_transit_td_dijkstra`."""
    stop_to_idx: dict[str, int] = {}
    stop_list: list[str] = []

    def _reg_stop(sid: str) -> int:
        idx = stop_to_idx.get(sid)
        if idx is None:
            idx = len(stop_list)
            stop_to_idx[sid] = idx
            stop_list.append(sid)
        return idx

    for sid in origin_stop_walks:
        _reg_stop(sid)
    for sid, xfers in stop_transfer_walks.items():
        _reg_stop(sid)
        for nxt_sid, _ in xfers:
            _reg_stop(nxt_sid)
    for sid, edges in sched_adj.items():
        _reg_stop(sid)
        for edge in edges:
            _reg_stop(edge["to_stop_id"])
    for sid, edges in hw_adj.items():
        _reg_stop(sid)
        for edge in edges:
            _reg_stop(edge["to_stop_id"])

    n_stops = len(stop_list)
    if n_stops == 0:
        return {"stop_list": stop_list, "n_stops": 0}

    orig_ids = np.asarray([stop_to_idx[sid] for sid in origin_stop_walks], dtype=np.uint32)
    orig_walks = np.asarray([float(w) for w in origin_stop_walks.values()], dtype=np.float64)

    # Transfer walk CSR
    has_xfers = any(stop_transfer_walks.values())
    if has_xfers:
        x_rp = np.empty(n_stops + 1, dtype=np.uint32)
        x_rp[0] = 0
        x_to_l: list[int] = []
        x_min_l: list[float] = []
        for i, sid in enumerate(stop_list):
            for nxt_sid, wt in stop_transfer_walks.get(sid, ()):
                x_to_l.append(stop_to_idx[nxt_sid])
                x_min_l.append(float(wt))
            x_rp[i + 1] = len(x_to_l)
        xfer_pack: dict[str, np.ndarray | None] = {
            "xfer_row_ptr": x_rp,
            "xfer_to_stop": np.asarray(x_to_l, dtype=np.uint32),
            "xfer_walk_min": np.asarray(x_min_l, dtype=np.float64),
        }
    else:
        xfer_pack = {"xfer_row_ptr": None, "xfer_to_stop": None, "xfer_walk_min": None}

    line_to_idx: dict[Any, int] = {}

    def _reg_line(lid: Any) -> int:
        idx = line_to_idx.get(lid)
        if idx is None:
            idx = len(line_to_idx)
            line_to_idx[lid] = idx
        return idx

    # Scheduled edges CSR
    has_sched = any(sched_adj.values())
    if has_sched:
        s_rp = np.empty(n_stops + 1, dtype=np.uint32)
        s_rp[0] = 0
        s_to_l: list[int] = []
        s_lid_l: list[int] = []
        s_mode_l: list[int] = []
        s_doff_l: list[int] = [0]
        s_deps_l: list[float] = []
        s_trav_l: list[float] = []
        for i, sid in enumerate(stop_list):
            for edge in sched_adj.get(sid, ()):
                s_to_l.append(stop_to_idx[edge["to_stop_id"]])
                s_lid_l.append(_reg_line(edge["line_id"]))
                s_mode_l.append(_encode_transit_mode_u8(str(edge["mode"])))
                deps = edge["departures_min"]
                travs = edge["travel_minutes"]
                s_deps_l.extend(deps)
                s_trav_l.extend(travs)
                s_doff_l.append(len(s_deps_l))
            s_rp[i + 1] = len(s_to_l)
        sched_pack: dict[str, np.ndarray | None] = {
            "sched_row_ptr": s_rp,
            "sched_to_stop": np.fromiter(s_to_l, dtype=np.uint32, count=len(s_to_l)),
            "sched_line_id": np.fromiter(s_lid_l, dtype=np.uint32, count=len(s_lid_l)),
            "sched_mode": np.fromiter(s_mode_l, dtype=np.uint8, count=len(s_mode_l)),
            "sched_dep_offsets": np.fromiter(s_doff_l, dtype=np.uint32, count=len(s_doff_l)),
            "sched_deps_min": np.fromiter(s_deps_l, dtype=np.float64, count=len(s_deps_l)),
            "sched_trav_min": np.fromiter(s_trav_l, dtype=np.float64, count=len(s_trav_l)),
        }
    else:
        sched_pack = {
            "sched_row_ptr": None,
            "sched_to_stop": None,
            "sched_line_id": None,
            "sched_mode": None,
            "sched_dep_offsets": None,
            "sched_deps_min": None,
            "sched_trav_min": None,
        }

    # Headway edges CSR + optional operating windows
    has_hw = any(hw_adj.values())
    if has_hw:
        h_rp = np.empty(n_stops + 1, dtype=np.uint32)
        h_rp[0] = 0
        h_to_l: list[int] = []
        h_lid_l: list[int] = []
        h_mode_l: list[int] = []
        h_trav_l: list[float] = []
        h_pk_l: list[float] = []
        h_opk_l: list[float] = []
        h_woff_l: list[int] = [0]
        h_ws_l: list[float] = []
        h_we_l: list[float] = []
        h_whw_l: list[float] = []
        for i, sid in enumerate(stop_list):
            for edge in hw_adj.get(sid, ()):
                h_to_l.append(stop_to_idx[edge["to_stop_id"]])
                h_lid_l.append(_reg_line(edge["line_id"]))
                h_mode_l.append(_encode_transit_mode_u8(str(edge["mode"])))
                h_trav_l.append(float(edge["travel_min"]))
                pk_v = edge.get("peak_headway_min")
                opk_v = edge.get("offpeak_headway_min")
                h_pk_l.append(float(pk_v) if pk_v is not None else math.nan)
                h_opk_l.append(float(opk_v) if opk_v is not None else math.nan)
                for win in edge.get("windows") or ():
                    h_ws_l.append(float(win["start_min"]))
                    h_we_l.append(float(win["end_min"]))
                    h_whw_l.append(float(win["headway_min"]))
                h_woff_l.append(len(h_ws_l))
            h_rp[i + 1] = len(h_to_l)
        has_wins = len(h_ws_l) > 0
        hw_pack: dict[str, np.ndarray | None] = {
            "hw_row_ptr": h_rp,
            "hw_to_stop": np.fromiter(h_to_l, dtype=np.uint32, count=len(h_to_l)),
            "hw_line_id": np.fromiter(h_lid_l, dtype=np.uint32, count=len(h_lid_l)),
            "hw_mode": np.fromiter(h_mode_l, dtype=np.uint8, count=len(h_mode_l)),
            "hw_travel_min": np.fromiter(h_trav_l, dtype=np.float64, count=len(h_trav_l)),
            "hw_peak_hw": np.fromiter(h_pk_l, dtype=np.float64, count=len(h_pk_l)),
            "hw_offpeak_hw": np.fromiter(h_opk_l, dtype=np.float64, count=len(h_opk_l)),
            "hw_win_offsets": np.fromiter(h_woff_l, dtype=np.uint32, count=len(h_woff_l)) if has_wins else None,
            "hw_win_start": np.fromiter(h_ws_l, dtype=np.float64, count=len(h_ws_l)) if has_wins else None,
            "hw_win_end": np.fromiter(h_we_l, dtype=np.float64, count=len(h_we_l)) if has_wins else None,
            "hw_win_hw": np.fromiter(h_whw_l, dtype=np.float64, count=len(h_whw_l)) if has_wins else None,
        }
    else:
        hw_pack = {
            "hw_row_ptr": None,
            "hw_to_stop": None,
            "hw_line_id": None,
            "hw_mode": None,
            "hw_travel_min": None,
            "hw_peak_hw": None,
            "hw_offpeak_hw": None,
            "hw_win_offsets": None,
            "hw_win_start": None,
            "hw_win_end": None,
            "hw_win_hw": None,
        }

    return {
        "stop_list": stop_list,
        "n_stops": n_stops,
        "origin_stop_ids": orig_ids,
        "origin_walk_mins": orig_walks,
        **xfer_pack,
        **sched_pack,
        **hw_pack,
    }


def _resolve_headway_min(
    edge: dict[str, Any],
    t_ready_min: float,
    period_mode: str,
) -> float | None:
    windows = edge.get("windows") or []
    if windows:
        # Match all active operating windows (exact first, then mod-1440 wrap) and take minimum headway
        exact_matches = [
            float(win["headway_min"])
            for win in windows
            if win["start_min"] <= t_ready_min < win["end_min"]
        ]
        if exact_matches:
            return min(exact_matches)
        mod_t = t_ready_min % 1440.0
        wrap_matches = [
            float(win["headway_min"])
            for win in windows
            if win["start_min"] <= mod_t < win["end_min"]
        ]
        if wrap_matches:
            return min(wrap_matches)
        return None

    if period_mode == "peak":
        return edge.get("peak_headway_min")
    if period_mode == "offpeak":
        return edge.get("offpeak_headway_min")
    return edge.get("peak_headway_min") if _is_peak_time(t_ready_min) else edge.get("offpeak_headway_min")


def _run_time_dependent_dijkstra(
    *,
    t0_min: float,
    max_budget_min: float,
    period_mode: str,
    origin_stop_walks: dict[str, float],
    stop_transfer_walks: dict[str, list[tuple[str, float]]],
    sched_adj: dict[str, list[dict[str, Any]]],
    hw_adj: dict[str, list[dict[str, Any]]],
    _packed_td: dict[str, Any] | None = None,
) -> tuple[dict[str, float], dict[str, float]]:
    """Run schedule-aware + headway multi-modal Dijkstra returning `(best_stop_elapsed, transit_alighted_elapsed)`.

    State tuples:
    - `("walk", stop_id, prev_mode_group, can_walk_transfer)` where `prev_mode_group` in `{None, "rail", "other"}`
    - `("board", stop_id, line_id, mode)` strictly reached after riding >= 1 transit segment
    """
    if is_rust_spatial_kernel_available():
        p_code = 1 if period_mode == "peak" else (2 if period_mode == "offpeak" else 0)
        td = (
            _packed_td
            if _packed_td is not None
            else _pack_td_transit_csr(
                origin_stop_walks=origin_stop_walks,
                stop_transfer_walks=stop_transfer_walks,
                sched_adj=sched_adj,
                hw_adj=hw_adj,
            )
        )
        n_stops = int(td["n_stops"])
        if n_stops == 0:
            return {}, {}
        rust_res = rust_transit_td_dijkstra(
            t0_min=t0_min,
            max_budget_min=max_budget_min,
            period_mode=p_code,
            n_stops=n_stops,
            origin_stop_ids=td["origin_stop_ids"],
            origin_walk_mins=td["origin_walk_mins"],
            xfer_row_ptr=td["xfer_row_ptr"],
            xfer_to_stop=td["xfer_to_stop"],
            xfer_walk_min=td["xfer_walk_min"],
            sched_row_ptr=td["sched_row_ptr"],
            sched_to_stop=td["sched_to_stop"],
            sched_line_id=td["sched_line_id"],
            sched_mode=td["sched_mode"],
            sched_dep_offsets=td["sched_dep_offsets"],
            sched_deps_min=td["sched_deps_min"],
            sched_trav_min=td["sched_trav_min"],
            hw_row_ptr=td["hw_row_ptr"],
            hw_to_stop=td["hw_to_stop"],
            hw_line_id=td["hw_line_id"],
            hw_mode=td["hw_mode"],
            hw_travel_min=td["hw_travel_min"],
            hw_peak_hw=td["hw_peak_hw"],
            hw_offpeak_hw=td["hw_offpeak_hw"],
            hw_win_offsets=td["hw_win_offsets"],
            hw_win_start=td["hw_win_start"],
            hw_win_end=td["hw_win_end"],
            hw_win_hw=td["hw_win_hw"],
        )
        if rust_res is not None:
            out_best, out_alighted = rust_res
            stop_list = td["stop_list"]
            best_map = {
                stop_list[i]: float(out_best[i])
                for i in np.flatnonzero(np.isfinite(out_best)).tolist()
            }
            alighted_map = {
                stop_list[i]: float(out_alighted[i])
                for i in np.flatnonzero(np.isfinite(out_alighted)).tolist()
            }
            return best_map, alighted_map

    t_limit = t0_min + max_budget_min
    best_state: dict[tuple[Any, ...], float] = {}
    best_stop_elapsed: dict[str, float] = {}
    transit_alighted_elapsed: dict[str, float] = {}
    pq: list[tuple[float, int, tuple[Any, ...]]] = []
    seq_counter = 0

    def push(state: tuple[Any, ...], arr_time: float) -> None:
        nonlocal seq_counter
        if arr_time > t_limit + 1e-6:
            return
        prev = best_state.get(state)
        if prev is not None and arr_time >= prev - 1e-9:
            return
        best_state[state] = arr_time
        seq_counter += 1
        heapq.heappush(pq, (arr_time, seq_counter, state))

    for sid, walk_min in origin_stop_walks.items():
        if walk_min <= max_budget_min + 1e-6:
            push(("walk", sid, None, False), t0_min + walk_min)

    while pq:
        cur_t, _, state = heapq.heappop(pq)
        if cur_t > best_state.get(state, math.inf) + 1e-9:
            continue

        kind = state[0]
        if kind == "walk":
            _, sid, prev_mode_group, can_walk_transfer = state
            elapsed = cur_t - t0_min
            prev_best = best_stop_elapsed.get(sid)
            if prev_best is None or elapsed < prev_best:
                best_stop_elapsed[sid] = elapsed

            # 1) Exact scheduled departures from stop `sid` (traverses >= 1 segment)
            for edge in sched_adj.get(sid, ()):
                mode = edge["mode"]
                penalty = _transfer_penalty_min(prev_mode_group, mode)
                t_ready = cur_t + penalty
                if t_ready > t_limit + 1e-6:
                    continue
                deps = edge["departures_min"]
                idx = bisect_left(deps, t_ready - 1e-9)
                if idx < len(deps):
                    arr_next = deps[idx] + edge["travel_minutes"][idx]
                    push(("board", edge["to_stop_id"], edge["line_id"], mode), arr_next)

            # 2) Headway-based boarding from stop `sid` (wait paid ONCE & directly traverses >= 1 segment)
            for edge in hw_adj.get(sid, ()):
                mode = edge["mode"]
                penalty = _transfer_penalty_min(prev_mode_group, mode)
                t_ready = cur_t + penalty
                if t_ready > t_limit + 1e-6:
                    continue
                hw = _resolve_headway_min(edge, t_ready, period_mode)
                if hw is None:
                    continue
                arr_next = t_ready + 0.5 * hw + edge["travel_min"]
                push(("board", edge["to_stop_id"], edge["line_id"], mode), arr_next)

            # 3) Single-hop walking transfer to nearby stops (only after alighting from transit)
            if prev_mode_group is not None and can_walk_transfer:
                for nxt_sid, walk_t in stop_transfer_walks.get(sid, ()):
                    push(("walk", nxt_sid, prev_mode_group, False), cur_t + walk_t)

        else:
            # Onboard state: ("board", sid, line_id, mode) — guaranteed >= 1 transit segment ridden
            _, sid, lid, mode = state
            elapsed = cur_t - t0_min
            prev_best = best_stop_elapsed.get(sid)
            if prev_best is None or elapsed < prev_best:
                best_stop_elapsed[sid] = elapsed
            prev_alighted = transit_alighted_elapsed.get(sid)
            if prev_alighted is None or elapsed < prev_alighted:
                transit_alighted_elapsed[sid] = elapsed

            mode_group = "rail" if mode == "rail" else "other"
            # Alight at `sid` (0.0 min cost for egress or one transfer walk)
            push(("walk", sid, mode_group, True), cur_t)

            # Stay onboard same directed line on exact scheduled segments (0 transfer penalty)
            for edge in sched_adj.get(sid, ()):
                if edge["line_id"] != lid:
                    continue
                deps = edge["departures_min"]
                idx = bisect_left(deps, cur_t - 1e-9)
                if idx < len(deps):
                    arr_next = deps[idx] + edge["travel_minutes"][idx]
                    push(("board", edge["to_stop_id"], lid, mode), arr_next)

            # Stay onboard same directed line on headway segments (0 extra headway wait, 0 transfer penalty)
            for edge in hw_adj.get(sid, ()):
                if edge["line_id"] != lid:
                    continue
                push(("board", edge["to_stop_id"], lid, mode), cur_t + edge["travel_min"])

    return best_stop_elapsed, transit_alighted_elapsed


def _build_isochrone_polygon(
    *,
    threshold_min: float,
    network_mode: str,
    origin_points: list[Point],
    stop_points: dict[str, Point],
    stop_elapsed: dict[str, float],
    walk_speed_m_per_min: float,
    max_walk_access_m: float,
    detour_factor: float,
    road_graph: nx.Graph | None,
    road_node_xy: dict[Any, tuple[float, float]],
    walk_snapped_keys: set[str],
    origin_road_dists: dict[int, dict[Any, float]],
    stop_road_dists: dict[str, dict[Any, float]],
) -> Any:
    """Build metric-CRS isochrone polygon for `threshold_min`, monotonically expanding with threshold."""
    parts: list[Any] = []

    if network_mode == "road_graph" and road_graph is not None:
        # Compute earliest arrival & remaining walk budget at every reachable road node
        node_best_time: dict[int, float] = {}
        node_best_rem_m: dict[int, float] = {}

        def update_from_source(base_elapsed: float, dist_map: dict[Any, float]) -> None:
            for nid, dist_m in dist_map.items():
                if not isinstance(nid, int):
                    continue
                t_arr = base_elapsed + dist_m / walk_speed_m_per_min
                if t_arr > threshold_min + 1e-6:
                    continue
                rem_walk = min(max_walk_access_m - dist_m, (threshold_min - t_arr) * walk_speed_m_per_min)
                rem_walk = max(0.0, rem_walk)
                prev_t = node_best_time.get(nid)
                if prev_t is None or t_arr < prev_t:
                    node_best_time[nid] = t_arr
                prev_r = node_best_rem_m.get(nid)
                if prev_r is None or rem_walk > prev_r:
                    node_best_rem_m[nid] = rem_walk

        for o_idx, dist_map in origin_road_dists.items():
            okey = f"orig:{o_idx}"
            if okey not in walk_snapped_keys:
                continue
            update_from_source(0.0, dist_map)
            rad = min(60.0, min(max_walk_access_m, threshold_min * walk_speed_m_per_min))
            parts.append(origin_points[o_idx].buffer(max(10.0, rad), quad_segs=16))

        for sid, e_min in stop_elapsed.items():
            if e_min > threshold_min + 1e-6:
                continue
            skey = f"stop:{sid}"
            if skey not in walk_snapped_keys or sid not in stop_road_dists:
                continue
            update_from_source(e_min, stop_road_dists[sid])
            rem = min(max_walk_access_m, (threshold_min - e_min) * walk_speed_m_per_min)
            if rem > 0.5:
                parts.append(stop_points[sid].buffer(max(10.0, min(60.0, rem)), quad_segs=16))

        for u, v, edata in road_graph.edges(data=True):
            if not edata.get("is_road", False):
                continue
            tu = node_best_time.get(u)
            tv = node_best_time.get(v)
            if tu is None and tv is None:
                continue
            xu, yu = road_node_xy[u]
            xv, yv = road_node_xy[v]
            seg_len = float(edata["length_m"])
            if seg_len <= 1e-6:
                continue

            if tu is not None and tv is not None:
                buf_w = max(10.0, min(60.0, max(node_best_rem_m.get(u, 0.0), node_best_rem_m.get(v, 0.0))))
                parts.append(LineString([(xu, yu), (xv, yv)]).buffer(buf_w, quad_segs=8))
            elif tu is not None:
                rem_u = node_best_rem_m.get(u, 0.0)
                if rem_u > 0.5:
                    frac = min(1.0, rem_u / seg_len)
                    xm = xu + (xv - xu) * frac
                    ym = yu + (yv - yu) * frac
                    buf_w = max(10.0, min(60.0, rem_u))
                    parts.append(LineString([(xu, yu), (xm, ym)]).buffer(buf_w, quad_segs=8))
            elif tv is not None:
                rem_v = node_best_rem_m.get(v, 0.0)
                if rem_v > 0.5:
                    frac = min(1.0, rem_v / seg_len)
                    xm = xv + (xu - xv) * frac
                    ym = yv + (yu - yv) * frac
                    buf_w = max(10.0, min(60.0, rem_v))
                    parts.append(LineString([(xv, yv), (xm, ym)]).buffer(buf_w, quad_segs=8))
    else:
        for pt in origin_points:
            rad = min(max_walk_access_m, threshold_min * walk_speed_m_per_min) / detour_factor
            if rad > 0.5:
                parts.append(pt.buffer(rad, quad_segs=16))
        for sid, e_min in stop_elapsed.items():
            if e_min > threshold_min + 1e-6:
                continue
            rad = min(max_walk_access_m, (threshold_min - e_min) * walk_speed_m_per_min) / detour_factor
            if rad > 0.5:
                parts.append(stop_points[sid].buffer(rad, quad_segs=16))

    if not parts:
        return None
    merged = unary_union(parts)
    if merged is None or merged.is_empty:
        return None
    if not merged.is_valid:
        merged = make_valid(merged)
    return merged


def _insufficient_result(
    *,
    reason_code: str,
    missing_inputs: list[str],
    departure_time_hhmm: str,
    peak_departure_hhmm: str,
    offpeak_departure_hhmm: str,
    thresholds_min: list[int | float],
    walk_speed_m_per_min: float,
    max_walk_access_m: float,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    comp_threshold = 30 if 30 in thresholds_min else max(thresholds_min)
    return {
        "operator_rev": TRANSIT_ISOCHRONE_REV,
        "analysis_crs": analysis_crs,
        "status": "insufficient_data",
        "reason_code": reason_code,
        "missing_inputs": missing_inputs,
        "network_mode": None,
        "schedule_mode": None,
        "departure_time_hhmm": departure_time_hhmm,
        "peak_departure_hhmm": peak_departure_hhmm,
        "offpeak_departure_hhmm": offpeak_departure_hhmm,
        "thresholds_min": thresholds_min,
        "walk_speed_m_per_min": round(walk_speed_m_per_min, 3),
        "max_walk_access_m": round(max_walk_access_m, 3),
        "transit_summary": {
            "stop_count": 0,
            "rail_stop_count": 0,
            "brt_stop_count": 0,
            "bus_stop_count": 0,
            "line_count": 0,
            "reachable_stop_count": 0,
            "origin_count": 0,
            "parcel_count": 0,
            "destination_count": 0,
        },
        "isochrone_areas_km2": {},
        "peak_isochrone_areas_km2": {},
        "offpeak_isochrone_areas_km2": {},
        "reach_area_45min_km2": None,
        "commute_45min_job_or_area_coverage_pct": None,
        "commute_45min_metric_basis": None,
        "rail_800m_population_or_plot_coverage_pct": None,
        "rail_800m_weight_basis": None,
        "rail_800m_method": None,
        "rail_stop_count": 0,
        "peak_vs_offpeak_reach_ratio": None,
        "comparison_threshold_min": comp_threshold,
        "reachable_stops": [],
        "warnings": [],
        "isochrone_polygons_geojson": {"type": "FeatureCollection", "features": []},
        "overlay_geojson": {"type": "FeatureCollection", "features": []},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def solve_multimodal_transit_isochrone(
    *,
    transit_network: dict[str, Any] | None = None,
    gtfs_zip_bytes: bytes | bytearray | memoryview | None = None,
    origins: Any = None,
    parcels: Any = None,
    demand_zones: Any = None,
    destinations: Any = None,
    employment_nodes: Any = None,
    roads: Any = None,
    departure_time_hhmm: str = DEFAULT_PEAK_DEPARTURE_HHMM,
    peak_departure_hhmm: str = DEFAULT_PEAK_DEPARTURE_HHMM,
    offpeak_departure_hhmm: str = DEFAULT_OFFPEAK_DEPARTURE_HHMM,
    period_mode: str = "auto",
    thresholds_min: list[int | float] | tuple[int | float, ...] = DEFAULT_THRESHOLDS_MIN,
    walk_speed_m_per_min: float = DEFAULT_WALK_SPEED_M_PER_MIN,
    max_walk_access_m: float = DEFAULT_MAX_WALK_ACCESS_M,
    detour_factor: float = DEFAULT_DETOUR_FACTOR,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Compute schedule-aware multi-modal transit isochrones, 800m rail coverage & peak/off-peak ratio."""
    # Validate numeric & string controls strictly before branching
    walk_speed = float(
        _validate_float(walk_speed_m_per_min, "walk_speed_m_per_min", min_val=0.0, max_val=300.0, strict_min=True)
    )
    max_walk = float(
        _validate_float(max_walk_access_m, "max_walk_access_m", min_val=0.0, max_val=5000.0, strict_min=True)
    )
    detour = float(_validate_float(detour_factor, "detour_factor", min_val=1.0, max_val=5.0))
    norm_crs = _normalize_analysis_crs(analysis_crs)

    if not isinstance(period_mode, str) or period_mode.strip().lower() not in ALLOWED_PERIOD_MODES:
        raise ValueError("period_mode 必须为 'auto'、'peak' 或 'offpeak'。")
    clean_period_mode = period_mode.strip().lower()

    dep_min = _parse_gtfs_time_min(departure_time_hhmm, "departure_time_hhmm")
    peak_min = _parse_gtfs_time_min(peak_departure_hhmm, "peak_departure_hhmm")
    offpeak_min = _parse_gtfs_time_min(offpeak_departure_hhmm, "offpeak_departure_hhmm")
    dep_hhmm_norm = _format_hhmm(dep_min)
    peak_hhmm_norm = _format_hhmm(peak_min)
    offpeak_hhmm_norm = _format_hhmm(offpeak_min)

    if not isinstance(thresholds_min, (list, tuple)) or not thresholds_min:
        raise ValueError("thresholds_min 必须为非空正数列表。")
    clean_thresholds_set: set[int | float] = set()
    for t_raw in thresholds_min:
        tv = float(_validate_float(t_raw, "thresholds_min", min_val=0.0, max_val=240.0, strict_min=True))
        clean_thresholds_set.add(int(round(tv)) if abs(tv - round(tv)) < 1e-9 else round(tv, 2))
    clean_thresholds = sorted(clean_thresholds_set)

    # 1) Ingest / normalize transit feed or schedule (C3 honest when missing/empty)
    normalized: dict[str, Any] | None = None
    if gtfs_zip_bytes is not None:
        normalized = parse_gtfs_zip_bytes(gtfs_zip_bytes)
    elif transit_network is not None:
        if not isinstance(transit_network, dict):
            raise ValueError("transit_network 必须为字典对象。")
        if transit_network:
            normalized = normalize_transit_network(transit_network)

    if (
        normalized is None
        or not normalized["stops"]
        or (not normalized["scheduled_edges"] and not normalized["headway_edges"])
    ):
        return _insufficient_result(
            reason_code="MISSING_TRANSIT_SCHEDULE",
            missing_inputs=["transit_feed_or_schedule"],
            departure_time_hhmm=dep_hhmm_norm,
            peak_departure_hhmm=peak_hhmm_norm,
            offpeak_departure_hhmm=offpeak_hhmm_norm,
            thresholds_min=clean_thresholds,
            walk_speed_m_per_min=walk_speed,
            max_walk_access_m=max_walk,
        )

    # 2) Parse spatial inputs (origins, parcels/demand_zones, destinations/employment_nodes, roads)
    raw_origin_items = _unwrap_items(origins, "origins")
    raw_parcel_items = _unwrap_items(parcels, "parcels") + _unwrap_items(demand_zones, "demand_zones")
    raw_dest_items = _unwrap_items(destinations, "destinations") + _unwrap_items(employment_nodes, "employment_nodes")
    raw_road_items = _unwrap_items(roads, "roads")

    origin_wgs: list[Point] = []
    for idx, item in enumerate(raw_origin_items):
        geom = _parse_wgs84_geom(item, f"origins[{idx}]")
        origin_wgs.append(_safe_rep_point(geom, f"origins[{idx}]"))

    parcel_records_wgs: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_parcel_items):
        geom = _parse_wgs84_geom(item, f"parcels[{idx}]")
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        pid = str(
            item.get("id")
            or item.get("parcel_id")
            or props.get("id")
            or props.get("parcel_id")
            or f"parcel_{idx + 1}"
        )
        pop = _extract_first_numeric(item, ("pop_total", "population", "pop"), f"parcels[{pid}]")
        parcel_records_wgs.append({"id": pid, "geom": geom, "pop": pop})

    # If caller omitted explicit origins, derive origins from parcel/demand_zone representative points
    if not origin_wgs and parcel_records_wgs:
        for rec in parcel_records_wgs:
            origin_wgs.append(_safe_rep_point(rec["geom"], f"parcels[{rec['id']}]"))

    if not origin_wgs:
        return _insufficient_result(
            reason_code="MISSING_ANALYSIS_ORIGINS",
            missing_inputs=["origins_or_parcels"],
            departure_time_hhmm=dep_hhmm_norm,
            peak_departure_hhmm=peak_hhmm_norm,
            offpeak_departure_hhmm=offpeak_hhmm_norm,
            thresholds_min=clean_thresholds,
            walk_speed_m_per_min=walk_speed,
            max_walk_access_m=max_walk,
        )

    dest_records_wgs: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_dest_items):
        geom = _parse_wgs84_geom(item, f"destinations[{idx}]")
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        did = str(
            item.get("id")
            or item.get("dest_id")
            or props.get("id")
            or props.get("dest_id")
            or f"dest_{idx + 1}"
        )
        wt = _extract_first_numeric(item, ("jobs", "employment", "weight", "demand", "count"), f"destinations[{did}]")
        dest_records_wgs.append({
            "id": did,
            "pt": _safe_rep_point(geom, f"destinations[{did}]"),
            "raw_weight": wt,
        })

    road_wgs_geoms = [_parse_wgs84_geom(item, f"roads[{idx}]") for idx, item in enumerate(raw_road_items)]
    stop_wgs_pts = [Point(st["lon"], st["lat"]) for st in normalized["stops"]]

    # 3) Build single metric analysis plane anchored over all features
    all_anchor_geoms = origin_wgs + stop_wgs_pts + [r["geom"] for r in parcel_records_wgs] + [d["pt"] for d in dest_records_wgs]
    plane: _Plane = build_analysis_plane(all_anchor_geoms, analysis_crs=norm_crs)
    crs_str = plane.dst.to_string()

    origin_proj: list[Point] = [plane.project(pt) for pt in origin_wgs]
    stop_proj: dict[str, Point] = {
        st["stop_id"]: plane.project(Point(st["lon"], st["lat"]))
        for st in normalized["stops"]
    }
    parcel_records: list[dict[str, Any]] = []
    for rec in parcel_records_wgs:
        gp = plane.project(rec["geom"])
        rep_pts = _parcel_snap_points(gp, f"parcels[{rec['id']}]")
        parcel_records.append({
            "id": rec["id"],
            "geom": gp,
            "rep_points": rep_pts,
            "area_m2": float(gp.area),
            "pop": rec["pop"],
        })
    dest_records: list[dict[str, Any]] = [
        {"id": d["id"], "pt": plane.project(d["pt"]), "raw_weight": d["raw_weight"]}
        for d in dest_records_wgs
    ]

    road_lines_proj: list[LineString] = []
    for rg in road_wgs_geoms:
        road_lines_proj.extend(_iter_linestrings(plane.project(rg)))

    # 4) Build walking network (road_graph vs detour_fallback)
    snap_points: dict[str, Point] = {}
    for idx, pt in enumerate(origin_proj):
        snap_points[f"orig:{idx}"] = pt
    for sid, pt in stop_proj.items():
        snap_points[f"stop:{sid}"] = pt
    parcel_snap_keys: list[list[str]] = []
    for idx, rec in enumerate(parcel_records):
        pkeys: list[str] = []
        for part_idx, rpt in enumerate(rec["rep_points"]):
            pkey = f"parcel:{idx}:{part_idx}"
            snap_points[pkey] = rpt
            pkeys.append(pkey)
        parcel_snap_keys.append(pkeys)
    for idx, d in enumerate(dest_records):
        snap_points[f"dest:{idx}"] = d["pt"]

    road_graph: nx.Graph | None = None
    road_node_xy: dict[Any, tuple[float, float]] = {}
    snap_dists: dict[str, float] = {}
    if road_lines_proj:
        snap_cutoff = max(max_walk, RAIL_COVERAGE_RADIUS_M)
        road_graph, road_node_xy, snap_dists = _build_road_walk_graph(road_lines_proj, snap_points, snap_cutoff)

    has_road_edges = road_graph is not None and any(
        edata.get("is_road", False) for _, _, edata in road_graph.edges(data=True)
    )
    network_mode = "road_graph" if has_road_edges else "detour_fallback"
    walk_snapped_keys: set[str] = {k for k, d in snap_dists.items() if d <= max_walk + 1e-6}
    rail_snapped_keys: set[str] = {k for k, d in snap_dists.items() if d <= RAIL_COVERAGE_RADIUS_M + 1e-6}

    # Precompute walking distance tables once (reused for primary, peak, and offpeak!)
    origin_road_dists: dict[int, dict[Any, float]] = {}
    stop_road_dists: dict[str, dict[Any, float]] = {}
    origin_stop_walks: dict[str, float] = {}
    stop_transfer_walks: dict[str, list[tuple[str, float]]] = {}
    road_csr_pack: dict[str, Any] | None = None

    if network_mode == "road_graph" and road_graph is not None:
        if is_rust_spatial_kernel_available():
            road_csr_pack = _pack_road_graph_csr(road_graph, weight="length_m")

        walk_batch_keys: list[str] = []
        for o_idx in range(len(origin_proj)):
            okey = f"orig:{o_idx}"
            if okey in walk_snapped_keys:
                walk_batch_keys.append(okey)
        for sid in stop_proj:
            skey = f"stop:{sid}"
            if skey in walk_snapped_keys:
                walk_batch_keys.append(skey)

        walk_batch_res = _batch_road_dijkstra_cutoff(
            road_graph, walk_batch_keys, cutoff=max_walk, weight="length_m", csr_pack=road_csr_pack
        )
        for o_idx in range(len(origin_proj)):
            okey = f"orig:{o_idx}"
            origin_road_dists[o_idx] = walk_batch_res.get(okey, {}) if okey in walk_snapped_keys else {}

        for sid in stop_proj:
            skey = f"stop:{sid}"
            stop_road_dists[sid] = walk_batch_res.get(skey, {}) if skey in walk_snapped_keys else {}

        # Origin -> Stop walking access time (strictly road_graph; unsnapped never teleports!)
        for o_idx in range(len(origin_proj)):
            okey = f"orig:{o_idx}"
            if okey not in walk_snapped_keys:
                continue
            dmap = origin_road_dists[o_idx]
            for sid in stop_proj:
                skey = f"stop:{sid}"
                if skey not in walk_snapped_keys:
                    continue
                walk_m = dmap.get(skey)
                if walk_m is not None:
                    t_min = walk_m / walk_speed
                    prev = origin_stop_walks.get(sid)
                    if prev is None or t_min < prev:
                        origin_stop_walks[sid] = t_min

        # Stop -> Stop walking transfers (strictly road_graph; unsnapped never teleports!)
        stop_ids = list(stop_proj.keys())
        for sid in stop_ids:
            skey = f"stop:{sid}"
            if skey not in walk_snapped_keys:
                continue
            dmap = stop_road_dists[sid]
            transfers: list[tuple[str, float]] = []
            for other_id in stop_ids:
                if other_id == sid:
                    continue
                other_key = f"stop:{other_id}"
                if other_key not in walk_snapped_keys:
                    continue
                walk_m = dmap.get(other_key)
                if walk_m is not None:
                    transfers.append((other_id, walk_m / walk_speed))
            if transfers:
                stop_transfer_walks[sid] = transfers
    else:
        for opt in origin_proj:
            for sid, spt in stop_proj.items():
                walk_m = float(opt.distance(spt)) * detour
                if walk_m <= max_walk + 1e-6:
                    t_min = walk_m / walk_speed
                    prev = origin_stop_walks.get(sid)
                    if prev is None or t_min < prev:
                        origin_stop_walks[sid] = t_min

        stop_ids = list(stop_proj.keys())
        for i, sid in enumerate(stop_ids):
            for j in range(i + 1, len(stop_ids)):
                other_id = stop_ids[j]
                walk_m = float(stop_proj[sid].distance(stop_proj[other_id])) * detour
                if walk_m <= max_walk + 1e-6:
                    t_min = walk_m / walk_speed
                    stop_transfer_walks.setdefault(sid, []).append((other_id, t_min))
                    stop_transfer_walks.setdefault(other_id, []).append((sid, t_min))

    # 5) Build transit adjacency indexes
    sched_adj: dict[str, list[dict[str, Any]]] = {}
    for edge in normalized["scheduled_edges"]:
        sched_adj.setdefault(edge["from_stop_id"], []).append(edge)
    hw_adj: dict[str, list[dict[str, Any]]] = {}
    for edge in normalized["headway_edges"]:
        hw_adj.setdefault(edge["from_stop_id"], []).append(edge)

    has_sched = bool(normalized["scheduled_edges"])
    has_hw = bool(normalized["headway_edges"])
    schedule_mode = "hybrid" if (has_sched and has_hw) else ("exact_schedule" if has_sched else "headway")

    max_budget = float(max(max(clean_thresholds), 45.0))
    comp_threshold = 30 if 30 in clean_thresholds else max(clean_thresholds)
    packed_td_csr = (
        _pack_td_transit_csr(
            origin_stop_walks=origin_stop_walks,
            stop_transfer_walks=stop_transfer_walks,
            sched_adj=sched_adj,
            hw_adj=hw_adj,
        )
        if is_rust_spatial_kernel_available()
        else None
    )

    def evaluate_departure(
        t_dep_min: float,
        p_mode: str,
        eval_thresholds: list[int | float],
    ) -> tuple[dict[str, float], dict[str, float], dict[str, float], dict[int | float, Any]]:
        stop_el, alighted_el = _run_time_dependent_dijkstra(
            t0_min=t_dep_min,
            max_budget_min=max_budget,
            period_mode=p_mode,
            origin_stop_walks=origin_stop_walks,
            stop_transfer_walks=stop_transfer_walks,
            sched_adj=sched_adj,
            hw_adj=hw_adj,
            _packed_td=packed_td_csr,
        )
        areas: dict[str, float] = {}
        polys: dict[int | float, Any] = {}
        for t_val in eval_thresholds:
            poly = _build_isochrone_polygon(
                threshold_min=float(t_val),
                network_mode=network_mode,
                origin_points=origin_proj,
                stop_points=stop_proj,
                stop_elapsed=alighted_el,
                walk_speed_m_per_min=walk_speed,
                max_walk_access_m=max_walk,
                detour_factor=detour,
                road_graph=road_graph,
                road_node_xy=road_node_xy,
                walk_snapped_keys=walk_snapped_keys,
                origin_road_dists=origin_road_dists,
                stop_road_dists=stop_road_dists,
            )
            polys[t_val] = poly
            area_km2 = float(poly.area) / 1_000_000.0 if (poly is not None and not poly.is_empty) else 0.0
            areas[str(t_val)] = round(area_km2, 4)
        return stop_el, alighted_el, areas, polys

    # Primary departure evaluation
    primary_stop_elapsed, primary_alighted_elapsed, primary_areas, primary_polys = evaluate_departure(
        dep_min, clean_period_mode, clean_thresholds
    )

    # Peak & off-peak evaluation (only reuse primary when period_mode matches or schedule is exact)
    if abs(peak_min - dep_min) < 1e-6 and (clean_period_mode == "peak" or schedule_mode == "exact_schedule"):
        peak_areas = dict(primary_areas)
    else:
        _, _, peak_areas, _ = evaluate_departure(peak_min, "peak", clean_thresholds)

    if abs(offpeak_min - dep_min) < 1e-6 and (clean_period_mode == "offpeak" or schedule_mode == "exact_schedule"):
        offpeak_areas = dict(primary_areas)
    else:
        _, _, offpeak_areas, _ = evaluate_departure(offpeak_min, "offpeak", clean_thresholds)

    peak_comp_area = peak_areas.get(str(comp_threshold), 0.0)
    offpeak_comp_area = offpeak_areas.get(str(comp_threshold), 0.0)
    if peak_comp_area > 1e-9:
        peak_vs_offpeak_ratio: float | None = round(offpeak_comp_area / peak_comp_area, 4)
    else:
        peak_vs_offpeak_ratio = None

    warnings: list[dict[str, Any]] = []
    if peak_vs_offpeak_ratio is not None and peak_vs_offpeak_ratio < NIGHT_TRANSIT_DESERT_RATIO_THRESHOLD:
        warnings.append({
            "code": "NIGHTTIME_TRANSIT_DESERT",
            "severity": "warning",
            "peak_vs_offpeak_reach_ratio": peak_vs_offpeak_ratio,
            "threshold": NIGHT_TRANSIT_DESERT_RATIO_THRESHOLD,
            "peak_departure_hhmm": peak_hhmm_norm,
            "offpeak_departure_hhmm": offpeak_hhmm_norm,
            "comparison_threshold_min": comp_threshold,
            "message": (
                f"夜间/平峰 ({offpeak_hhmm_norm}) {comp_threshold}分钟可达面积仅为高峰 ({peak_hhmm_norm}) 的 "
                f"{peak_vs_offpeak_ratio * 100:.1f}%，低于 50% 警戒线，存在夜间公交服务荒漠风险。"
            ),
        })

    # 6) 45-min Commute Job / Area Coverage (strict C3 honesty)
    if "45" in primary_areas:
        reach_area_45 = primary_areas["45"]
    else:
        poly_45 = _build_isochrone_polygon(
            threshold_min=45.0,
            network_mode=network_mode,
            origin_points=origin_proj,
            stop_points=stop_proj,
            stop_elapsed=primary_alighted_elapsed,
            walk_speed_m_per_min=walk_speed,
            max_walk_access_m=max_walk,
            detour_factor=detour,
            road_graph=road_graph,
            road_node_xy=road_node_xy,
            walk_snapped_keys=walk_snapped_keys,
            origin_road_dists=origin_road_dists,
            stop_road_dists=stop_road_dists,
        )
        reach_area_45 = round(float(poly_45.area) / 1_000_000.0, 4) if (poly_45 is not None and not poly_45.is_empty) else 0.0

    commute_45_pct: float | None = None
    commute_45_basis = "reach_area_km2"
    if dest_records:
        all_have_wt = all(d["raw_weight"] is not None for d in dest_records)
        total_raw_wt = sum(float(d["raw_weight"]) for d in dest_records if d["raw_weight"] is not None) if all_have_wt else 0.0
        if all_have_wt and total_raw_wt > 0.0:
            dest_weights = [float(d["raw_weight"]) for d in dest_records]
            commute_45_basis = "employment_nodes_weighted_pct"
        else:
            dest_weights = [1.0 for _ in dest_records]
            commute_45_basis = "employment_nodes_count_pct"

        total_wt = sum(dest_weights)
        if total_wt > 0.0:
            reached_wt = 0.0
            for d_idx, (d, d_wt) in enumerate(zip(dest_records, dest_weights)):
                dkey = f"dest:{d_idx}"
                dpt = d["pt"]
                best_t = math.inf

                # Option A: Direct walk from any origin
                for o_idx, opt in enumerate(origin_proj):
                    okey = f"orig:{o_idx}"
                    walk_m: float | None = None
                    if network_mode == "road_graph":
                        if okey in walk_snapped_keys and dkey in walk_snapped_keys:
                            walk_m = origin_road_dists[o_idx].get(dkey)
                    else:
                        cand = float(opt.distance(dpt)) * detour
                        if cand <= max_walk + 1e-6:
                            walk_m = cand
                    if walk_m is not None:
                        best_t = min(best_t, walk_m / walk_speed)

                # Option B: Transit alighting at stop `sid` (>= 1 segment ridden) + walk egress
                for sid, e_min in primary_alighted_elapsed.items():
                    if e_min > 45.0 + 1e-6:
                        continue
                    skey = f"stop:{sid}"
                    walk_m = None
                    if network_mode == "road_graph":
                        if skey in walk_snapped_keys and dkey in walk_snapped_keys:
                            walk_m = stop_road_dists[sid].get(dkey)
                    else:
                        cand = float(stop_proj[sid].distance(dpt)) * detour
                        if cand <= max_walk + 1e-6:
                            walk_m = cand
                    if walk_m is not None:
                        best_t = min(best_t, e_min + walk_m / walk_speed)

                if best_t <= 45.0 + 1e-6:
                    reached_wt += d_wt

            commute_45_pct = round((reached_wt / total_wt) * 100.0, 2)

    # 7) 800m Rail Coverage (2025 Urban Health Check Statutory Indicator)
    rail_stop_ids = [st["stop_id"] for st in normalized["stops"] if st["mode"] == "rail"]
    rail_stop_count = len(rail_stop_ids)
    rail_method = "road_network_800m" if network_mode == "road_graph" else "euclidean_800m"

    rail_cov_pct: float | None
    rail_weight_basis: str | None

    if parcel_records:
        all_have_pop = all(r["pop"] is not None for r in parcel_records)
        total_pop = sum(float(r["pop"]) for r in parcel_records if r["pop"] is not None) if all_have_pop else 0.0
        total_area = sum(r["area_m2"] for r in parcel_records)

        if all_have_pop and total_pop > 0.0:
            rail_weight_basis = "population"
            weights = [float(r["pop"]) for r in parcel_records]
        elif total_area > 0.0:
            rail_weight_basis = "plot_area"
            weights = [r["area_m2"] for r in parcel_records]
        else:
            rail_weight_basis = "plot_count"
            weights = [1.0 for _ in parcel_records]

        if rail_stop_count == 0:
            rail_cov_pct = 0.0
        else:
            # Precompute exact 800m road distances from rail stops when in road_graph mode
            rail_road_800: dict[str, dict[Any, float]] = {}
            if network_mode == "road_graph" and road_graph is not None:
                missing_rail_keys: list[str] = []
                for rsid in rail_stop_ids:
                    rkey = f"stop:{rsid}"
                    if rkey in rail_snapped_keys:
                        if abs(max_walk - RAIL_COVERAGE_RADIUS_M) < 1e-6 and rkey in walk_snapped_keys:
                            rail_road_800[rsid] = stop_road_dists.get(rsid, {})
                        else:
                            missing_rail_keys.append(rkey)
                if missing_rail_keys:
                    batch_800 = _batch_road_dijkstra_cutoff(
                        road_graph,
                        missing_rail_keys,
                        cutoff=RAIL_COVERAGE_RADIUS_M,
                        weight="length_m",
                        csr_pack=road_csr_pack,
                    )
                    for rkey in missing_rail_keys:
                        rail_road_800[rkey[5:]] = batch_800.get(rkey, {})

            covered_w = 0.0
            total_w = sum(weights)
            for p_idx, (rec, wt) in enumerate(zip(parcel_records, weights)):
                pkeys = parcel_snap_keys[p_idx]
                covered = False
                for rsid in rail_stop_ids:
                    rkey = f"stop:{rsid}"
                    if network_mode == "road_graph":
                        if rkey in rail_snapped_keys:
                            rmap = rail_road_800.get(rsid, {})
                            for pkey in pkeys:
                                if pkey in rail_snapped_keys:
                                    d_m = rmap.get(pkey)
                                    if d_m is not None and d_m <= RAIL_COVERAGE_RADIUS_M + 1e-6:
                                        covered = True
                                        break
                        if covered:
                            break
                    else:
                        if float(rec["geom"].distance(stop_proj[rsid])) <= RAIL_COVERAGE_RADIUS_M + 1e-6:
                            covered = True
                            break
                if covered:
                    covered_w += wt
            rail_cov_pct = round((covered_w / total_w) * 100.0, 2) if total_w > 0.0 else None
    else:
        rail_weight_basis = "origin_points"
        if rail_stop_count == 0:
            rail_cov_pct = 0.0
        else:
            rail_road_800_orig: dict[str, dict[Any, float]] = {}
            if network_mode == "road_graph" and road_graph is not None:
                missing_rail_keys_orig: list[str] = []
                for rsid in rail_stop_ids:
                    rkey = f"stop:{rsid}"
                    if rkey in rail_snapped_keys:
                        if abs(max_walk - RAIL_COVERAGE_RADIUS_M) < 1e-6 and rkey in walk_snapped_keys:
                            rail_road_800_orig[rsid] = stop_road_dists.get(rsid, {})
                        else:
                            missing_rail_keys_orig.append(rkey)
                if missing_rail_keys_orig:
                    batch_800_orig = _batch_road_dijkstra_cutoff(
                        road_graph,
                        missing_rail_keys_orig,
                        cutoff=RAIL_COVERAGE_RADIUS_M,
                        weight="length_m",
                        csr_pack=road_csr_pack,
                    )
                    for rkey in missing_rail_keys_orig:
                        rail_road_800_orig[rkey[5:]] = batch_800_orig.get(rkey, {})
            covered_cnt = 0
            for o_idx, opt in enumerate(origin_proj):
                okey = f"orig:{o_idx}"
                covered = False
                for rsid in rail_stop_ids:
                    rkey = f"stop:{rsid}"
                    if network_mode == "road_graph":
                        if rkey in rail_snapped_keys and okey in rail_snapped_keys:
                            d_m = rail_road_800_orig.get(rsid, {}).get(okey)
                            if d_m is not None and d_m <= RAIL_COVERAGE_RADIUS_M + 1e-6:
                                covered = True
                                break
                    else:
                        if float(opt.distance(stop_proj[rsid])) <= RAIL_COVERAGE_RADIUS_M + 1e-6:
                            covered = True
                            break
                if covered:
                    covered_cnt += 1
            rail_cov_pct = round((covered_cnt / len(origin_proj)) * 100.0, 2)

    # 8) Build Semantic GeoJSON Outputs (`transit_isochrone`, `transit_stop`)
    iso_features: list[dict[str, Any]] = []
    for t_val in reversed(clean_thresholds):
        poly = primary_polys.get(t_val)
        gj = safe_geojson_output(plane, poly) if poly is not None else None
        if gj is not None:
            iso_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "transit_isochrone",
                    "threshold_min": t_val,
                    "departure_time_hhmm": dep_hhmm_norm,
                    "area_km2": primary_areas[str(t_val)],
                    "network_mode": network_mode,
                },
            })

    max_threshold = float(max(clean_thresholds))
    stop_features: list[dict[str, Any]] = []
    reachable_stops_out: list[dict[str, Any]] = []
    for st in normalized["stops"]:
        sid = st["stop_id"]
        el = primary_stop_elapsed.get(sid)
        is_reachable = el is not None and el <= max_threshold + 1e-6
        reach_min = round(el, 2) if is_reachable else None
        if is_reachable and reach_min is not None:
            reachable_stops_out.append({
                "stop_id": sid,
                "name": st["name"],
                "mode": st["mode"],
                "reachable_min": reach_min,
            })
        pt_gj = safe_geojson_output(plane, stop_proj[sid])
        if pt_gj is not None:
            stop_features.append({
                "type": "Feature",
                "geometry": pt_gj,
                "properties": {
                    "layer": "transit_stop",
                    "stop_id": sid,
                    "name": st["name"],
                    "mode": st["mode"],
                    "reachable_min": reach_min,
                    "reachable": is_reachable,
                },
            })

    reachable_stops_out.sort(key=lambda item: (item["reachable_min"], item["stop_id"]))

    net_summary = normalized["summary"]
    return {
        "operator_rev": TRANSIT_ISOCHRONE_REV,
        "analysis_crs": crs_str,
        "status": "ok",
        "reason_code": "OK",
        "missing_inputs": [],
        "network_mode": network_mode,
        "schedule_mode": schedule_mode,
        "departure_time_hhmm": dep_hhmm_norm,
        "peak_departure_hhmm": peak_hhmm_norm,
        "offpeak_departure_hhmm": offpeak_hhmm_norm,
        "thresholds_min": clean_thresholds,
        "walk_speed_m_per_min": round(walk_speed, 3),
        "max_walk_access_m": round(max_walk, 3),
        "transit_summary": {
            "stop_count": net_summary["stop_count"],
            "rail_stop_count": net_summary["rail_stop_count"],
            "brt_stop_count": net_summary["brt_stop_count"],
            "bus_stop_count": net_summary["bus_stop_count"],
            "line_count": net_summary["line_count"],
            "reachable_stop_count": len(reachable_stops_out),
            "origin_count": len(origin_proj),
            "parcel_count": len(parcel_records),
            "destination_count": len(dest_records),
        },
        "isochrone_areas_km2": primary_areas,
        "peak_isochrone_areas_km2": peak_areas,
        "offpeak_isochrone_areas_km2": offpeak_areas,
        "reach_area_45min_km2": reach_area_45,
        "commute_45min_job_or_area_coverage_pct": commute_45_pct,
        "commute_45min_metric_basis": commute_45_basis,
        "rail_800m_population_or_plot_coverage_pct": rail_cov_pct,
        "rail_800m_weight_basis": rail_weight_basis,
        "rail_800m_method": rail_method,
        "rail_stop_count": rail_stop_count,
        "peak_vs_offpeak_reach_ratio": peak_vs_offpeak_ratio,
        "comparison_threshold_min": comp_threshold,
        "reachable_stops": reachable_stops_out,
        "warnings": warnings,
        "isochrone_polygons_geojson": {"type": "FeatureCollection", "features": iso_features},
        "overlay_geojson": {"type": "FeatureCollection", "features": iso_features + stop_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ── 5. Isolated DuckDB Persistence (`TransitFeedStore`) ─────────────────────


def _parse_store_limit(limit: Any) -> int:
    """Strictly validate list_feeds limit in [1, 200] via centralized `parse_store_limit`."""
    return parse_store_limit(limit, default=None)


def _init_transit_feed_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS gtfs_transit_feeds (
            project_id VARCHAR NOT NULL,
            feed_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            source_format VARCHAR NOT NULL,
            has_exact_schedule BOOLEAN NOT NULL,
            stop_count INTEGER NOT NULL,
            rail_stop_count INTEGER NOT NULL,
            line_count INTEGER NOT NULL,
            network_json VARCHAR NOT NULL,
            summary_json VARCHAR NOT NULL,
            feed_digest VARCHAR NOT NULL,
            note VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, feed_id)
        )
    """)


class TransitFeedStore:
    """Isolated DuckDB persistence for L6-D GTFS / JSON transit schedules (`gtfs_transit_feeds`).

    All writes go strictly to `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` & `_DB_CONFIG`.
    ALL read methods (`list_feeds`, `get_feed`, `get_latest_feed`) strictly check `path.exists()`,
    open DuckDB with `read_only=True`, and verify `_table_exists_ro` — guaranteeing 0-byte SHA-256
    immutability and zero file/directory creation on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "feed_id": row[1],
            "title": row[2],
            "source_format": row[3],
            "has_exact_schedule": bool(row[4]),
            "stop_count": int(row[5]),
            "rail_stop_count": int(row[6]),
            "line_count": int(row[7]),
            "summary": _safe_json_dict(row[8]),
            "feed_digest": row[9],
            "note": row[10],
            "created_at": row[11],
        }

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "feed_id": row[1],
            "title": row[2],
            "source_format": row[3],
            "has_exact_schedule": bool(row[4]),
            "stop_count": int(row[5]),
            "rail_stop_count": int(row[6]),
            "line_count": int(row[7]),
            "network": _safe_json_dict(row[8]),
            "summary": _safe_json_dict(row[9]),
            "feed_digest": row[10],
            "note": row[11],
            "created_at": row[12],
        }

    def save_feed(
        self,
        *,
        network: dict[str, Any] | None = None,
        gtfs_zip_bytes: bytes | bytearray | memoryview | None = None,
        feed_id: str | None = None,
        title: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if gtfs_zip_bytes is not None and network is not None:
            raise StoreError("AMBIGUOUS_TRANSIT_FEED_PAYLOAD", status_code=400)
        if gtfs_zip_bytes is not None:
            normalized = parse_gtfs_zip_bytes(gtfs_zip_bytes)
        elif network is not None:
            normalized = normalize_transit_network(network)
        else:
            raise StoreError("MISSING_TRANSIT_FEED_PAYLOAD", status_code=400)

        if (
            not normalized["stops"]
            or (not normalized["scheduled_edges"] and not normalized["headway_edges"])
        ):
            raise StoreError("EMPTY_TRANSIT_FEED", status_code=400)

        clean_feed_id = (
            _check_ref(feed_id, "INVALID_TRANSIT_FEED_ID")
            if feed_id is not None
            else f"tf_{uuid4().hex[:12]}"
        )
        now = _now_iso()
        clean_title = str(title or "多模式公交时刻表网络").strip()[:120] or "多模式公交时刻表网络"
        clean_note = (str(note).strip()[:500] or None) if note is not None else None

        summary = normalized["summary"]
        net_json = _encode(normalized)
        sum_json = _encode(summary)
        feed_digest = _digest(normalized)

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_transit_feed_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO gtfs_transit_feeds(
                            project_id, feed_id, title, source_format, has_exact_schedule,
                            stop_count, rail_stop_count, line_count, network_json, summary_json,
                            feed_digest, note, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_feed_id,
                            clean_title,
                            normalized["source_format"],
                            bool(normalized["has_exact_schedule"]),
                            int(summary["stop_count"]),
                            int(summary["rail_stop_count"]),
                            int(summary["line_count"]),
                            net_json,
                            sum_json,
                            feed_digest,
                            clean_note,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_TRANSIT_FEED_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "feed_id": clean_feed_id,
            "title": clean_title,
            "source_format": normalized["source_format"],
            "has_exact_schedule": bool(normalized["has_exact_schedule"]),
            "stop_count": int(summary["stop_count"]),
            "rail_stop_count": int(summary["rail_stop_count"]),
            "line_count": int(summary["line_count"]),
            "summary": summary,
            "feed_digest": feed_digest,
            "note": clean_note,
            "created_at": now,
        }

    def list_feeds(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "gtfs_transit_feeds"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, feed_id, title, source_format, has_exact_schedule,
                           stop_count, rail_stop_count, line_count, summary_json,
                           feed_digest, note, created_at
                    FROM gtfs_transit_feeds
                    WHERE project_id = ?
                    ORDER BY created_at DESC, rowid DESC, feed_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_summary(r) for r in rows]

    def get_feed(self, feed_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(feed_id, "INVALID_TRANSIT_FEED_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "gtfs_transit_feeds"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, feed_id, title, source_format, has_exact_schedule,
                           stop_count, rail_stop_count, line_count, network_json, summary_json,
                           feed_digest, note, created_at
                    FROM gtfs_transit_feeds
                    WHERE project_id = ? AND feed_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                return self._row_to_detail(row) if row is not None else None

    def get_latest_feed(self) -> dict[str, Any] | None:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "gtfs_transit_feeds"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, feed_id, title, source_format, has_exact_schedule,
                           stop_count, rail_stop_count, line_count, network_json, summary_json,
                           feed_digest, note, created_at
                    FROM gtfs_transit_feeds
                    WHERE project_id = ?
                    ORDER BY created_at DESC, rowid DESC, feed_id DESC
                    LIMIT 1
                    """,
                    [self.project_id],
                ).fetchone()
                return self._row_to_detail(row) if row is not None else None
