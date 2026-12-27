"""Local Zero-Outbound Planning Conditions Extractor, Human-Only Lock Ledger,
Context Building Sensitivity Override Store, and Hard-Clamp Resolver (L6-A).

Hard invariants:
- Extraction reads ONLY via `desktop.backend.project_materials.access(engine, pid, ...)` (read-only)
  with strictly 0 outbound network bytes and 0 LLM calls.
- All mutable ledger & override state persists exclusively inside `<project_dir>/harness-proposals.duckdb`
  using `_DB_LOCK` & `_DB_CONFIG` from `desktop.backend.harness_sp1.store`.
- NEVER opens `workspace.duckdb` or `project-materials.duckdb` for writing, and NEVER creates
  project directories as a side effect of read-only path resolution.
- Missing numeric values remain strictly `None` (NEVER substituted with `0`).
- Human-locked planning conditions hard-clamp looser downstream bounds while preserving
  stricter exploratory sub-targets; saving a new draft after locking NEVER clears the active lock.
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from typing import Any

import duckdb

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
)

ALLOWED_SENSITIVITIES = frozenset({"residential", "special_sensitive", "commercial_exempt"})
ALLOWED_FACILITY_KEYS = frozenset({
    "kindergarten_m2",
    "elderly_care_m2",
    "community_center_m2",
    "health_station_m2",
})
ALLOWED_LEDGER_STATUSES = frozenset({"draft", "locked", "unlocked"})

_NUMERIC_BOUNDS: dict[str, tuple[float, float]] = {
    "max_far": (0.05, 30.0),
    "min_far": (0.01, 20.0),
    "max_density_pct": (1.0, 100.0),
    "min_green_ratio_pct": (0.0, 95.0),
    "max_height_m": (2.0, 650.0),
    "min_setback_m": (0.0, 100.0),
    "parking_per_100m2": (0.0, 10.0),
}
PLANNING_CONDITION_BOUNDS = _NUMERIC_BOUNDS

_UPPER_BOUND_FIELDS = ("max_far", "max_density_pct", "max_height_m")
_LOWER_BOUND_FIELDS = ("min_far", "min_green_ratio_pct", "min_setback_m", "parking_per_100m2")
_EXACT_BOOL_FIELDS = ("is_old_city_renewal", "allow_pops_bonus")

# Linear-time bounded building blocks (ZERO unbounded \s* / \s+ or overlapping quantifiers)
_WS = r"[ \t\u3000]{0,4}"
_WS1 = r"[ \t\u3000]{1,4}"
_SEP = r"[ \t\u3000]{0,4}(?:[:：为][ \t\u3000]{0,4})?"
_NUM = r"(?P<val>[0-9]{1,7}(?:\.[0-9]{1,4})?)(?![0-9]|\.[0-9])"
_FAR_NO_UNIT = (
    r"(?![ \t\u3000]{0,4}(?:%|％|米|m(?![a-zA-Z0-9])|m2|m²|㎡|平方米|个|车位|/[ \t\u3000]{0,4}100))"
)
_M_UNIT = r"[ \t\u3000]{0,4}(?:米|m(?![a-zA-Z0-9²]))"
_PCT_UNIT = r"[ \t\u3000]{0,4}[%％]"

# Bilingual CN/EN regex grammar for 《规划条件通知书》 / Zoning Brief extraction
_RE_LANDUSE = re.compile(
    rf"(?:用地代码|用地性质代码|土地用途代码|(?i:Zoning{_WS}Code)){_SEP}"
    r"(?P<val>[A-Z][0-9A-Z/-]{0,7}|0[1-9][0-9]{0,4}|1[0-7][0-9]{0,4})"
)
_RE_MAX_FAR_PREFIX = re.compile(
    rf"(?<![a-zA-Z])max(?:imum)?{_WS1}(?:FAR|Floor{_WS1}Area{_WS1}Ratio)"
    rf"(?:{_WS}(?:<=|≤|[:：]){_WS}|{_WS1}){_NUM}{_FAR_NO_UNIT}",
    re.IGNORECASE,
)
_RE_MAX_FAR = re.compile(
    rf"(?:容积率|(?<![a-zA-Z])FAR(?![a-zA-Z])|Floor{_WS1}Area{_WS1}Ratio)"
    rf"(?P<gap>[^。；;\n]{{0,18}}?)"
    rf"(?:不大于|不超过|上限|不高于|≤|<=|(?<![a-zA-Z])max(?:imum)?(?![a-zA-Z])){_SEP}{_NUM}{_FAR_NO_UNIT}",
    re.IGNORECASE,
)
_RE_MIN_FAR_PREFIX = re.compile(
    rf"(?<![a-zA-Z])min(?:imum)?{_WS1}(?:FAR|Floor{_WS1}Area{_WS1}Ratio)"
    rf"(?:{_WS}(?:>=|≥|[:：]){_WS}|{_WS1}){_NUM}{_FAR_NO_UNIT}",
    re.IGNORECASE,
)
_RE_MIN_FAR = re.compile(
    rf"(?:容积率|(?<![a-zA-Z])FAR(?![a-zA-Z])|Floor{_WS1}Area{_WS1}Ratio)"
    rf"(?P<gap>[^。；;\n]{{0,18}}?)"
    rf"(?:不小于|不低于|不少于|下限|≥|>=|(?<![a-zA-Z])min(?:imum)?(?![a-zA-Z])){_SEP}{_NUM}{_FAR_NO_UNIT}",
    re.IGNORECASE,
)
_RE_MAX_DENSITY = re.compile(
    rf"(?:建筑密度|基底覆盖率|Building{_WS1}Coverage|Site{_WS1}Coverage)"
    rf"(?P<gap>[^。；;\n]{{0,18}}?)"
    rf"(?:不大于|不超过|不高于|上限|≤|<=|(?<![a-zA-Z])max(?:imum)?(?![a-zA-Z])){_SEP}{_NUM}{_PCT_UNIT}",
    re.IGNORECASE,
)
_RE_MIN_GREEN = re.compile(
    rf"(?:绿地率|绿化率|Green{_WS1}Ratio|Open{_WS1}Space{_WS1}Ratio)"
    rf"(?P<gap>[^。；;\n]{{0,18}}?)"
    rf"(?:不小于|不低于|不少于|下限|≥|>=|(?<![a-zA-Z])min(?:imum)?(?![a-zA-Z])){_SEP}{_NUM}{_PCT_UNIT}",
    re.IGNORECASE,
)
_RE_MAX_HEIGHT = re.compile(
    rf"(?:建筑(?:限高|控制高度|高度上限)|(?<![a-zA-Z])Max(?:imum)?{_WS1}Height)"
    rf"(?P<gap>[^。；;，,\n]{{0,18}}?)"
    rf"(?:(?:不大于|不超过|不高于|≤|<=|[:：为]){_WS})?{_NUM}{_M_UNIT}",
    re.IGNORECASE,
)
_RE_MAX_HEIGHT_ALT = re.compile(
    rf"(?:建筑高度)(?P<gap>[^。；;，,\n]{{0,12}}?)"
    rf"(?:不大于|不超过|不高于|上限|≤|<=){_SEP}{_NUM}{_M_UNIT}",
    re.IGNORECASE,
)
_RE_MIN_SETBACK_PREFIX = re.compile(
    rf"(?<![a-zA-Z])min(?:imum)?{_WS1}setback"
    rf"(?:{_WS}(?:>=|≥|[:：]){_WS}|{_WS1}){_NUM}{_M_UNIT}",
    re.IGNORECASE,
)
_RE_MIN_SETBACK = re.compile(
    rf"(?:建筑退(?:规划道路红线|道路红线|红线|界|线)|(?<![a-zA-Z])Setback(?![a-zA-Z]))"
    rf"(?P<gap>[^。；;\n]{{0,20}}?)"
    rf"(?:不小于|不少于|不低于|≥|>=|(?<![a-zA-Z])min(?:imum)?(?![a-zA-Z])){_SEP}{_NUM}{_M_UNIT}",
    re.IGNORECASE,
)
_RE_PARKING = re.compile(
    rf"(?:机动车停车位|车位配建|停车位配建)"
    rf"(?P<gap>[^。；;\n]{{0,24}}?)"
    rf"(?:不少于|不低于|不小于|≥|>=|按){_WS}{_NUM}"
    rf"(?:{_WS}(?:个|车位))?{_WS}/{_WS}100{_WS}(?:㎡|m2|m²|平方米)",
    re.IGNORECASE,
)
_RE_OLD_CITY_RENEWAL = re.compile(r"(?:旧区改建|老旧小区更新|历史城区更新|城市更新旧改)")

# Intervening metric label boundary guard preventing cross-clause number theft
_ANY_METRIC_LABEL_RE = re.compile(
    rf"容积率|(?<![a-zA-Z])FAR(?![a-zA-Z])|Floor{_WS1}Area{_WS1}Ratio"
    rf"|建筑密度|基底覆盖率|Building{_WS1}Coverage|Site{_WS1}Coverage"
    rf"|绿地率|绿化率|Green{_WS1}Ratio|Open{_WS1}Space{_WS1}Ratio"
    rf"|建筑(?:限高|控制高度|高度上限|高度)|限高|控制高度|高度上限"
    rf"|(?<![a-zA-Z])Max(?:imum)?{_WS1}Height(?![a-zA-Z])|(?<![a-zA-Z])Height(?![a-zA-Z])"
    rf"|建筑退|退规划道路红线|退道路红线|退红线|退界|退线|(?<![a-zA-Z])Setback(?![a-zA-Z])"
    rf"|机动车停车位|车位配建|停车位配建",
    re.IGNORECASE,
)
_HEIGHT_MIN_GUARD_RE = re.compile(
    r"不低于|不小于|不少于|下限|≥|>=|(?<![a-zA-Z])min(?:imum)?(?![a-zA-Z])",
    re.IGNORECASE,
)

_FACILITY_LABELS: dict[str, str] = {
    "kindergarten_m2": r"幼儿园",
    "elderly_care_m2": r"(?:社区)?养老(?:服务)?(?:用房|设施)?|托老|日间照料",
    "community_center_m2": r"社区服务|党群服务|社区用房",
    "health_station_m2": r"卫生服务站|卫生室",
}
_FACILITY_LABEL_RES: dict[str, re.Pattern[str]] = {
    k: re.compile(pat) for k, pat in _FACILITY_LABELS.items()
}
_FACILITY_MATCH_RES: dict[str, re.Pattern[str]] = {
    k: re.compile(
        rf"(?:{pat})(?P<gap>[^。；;\n]{{0,16}}?)"
        rf"(?:(?:不少于|不小于|不低于|≥|>=){_WS})?{_NUM}"
        rf"{_WS}(?:㎡|m2|m²|平方米)",
        re.IGNORECASE,
    )
    for k, pat in _FACILITY_LABELS.items()
}


def _safe_rollback(db: duckdb.DuckDBPyConnection) -> None:
    try:
        db.execute("ROLLBACK")
    except Exception:
        pass


def _opt_float(val: Any) -> float | None:
    """Parse finite numeric or numeric-string values consistently without raising."""
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        fv = float(val)
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            fv = float(s)
        except ValueError:
            return None
    else:
        return None
    return fv if math.isfinite(fv) else None


def _parse_bounded_float(raw_val: Any, field: str, lo: float, hi: float) -> float | None:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, bool):
        raise ValueError(f"规划条件 {field} 必须为数值，不能为布尔值")
    if isinstance(raw_val, (int, float, Decimal)):
        fv = float(raw_val)
    elif isinstance(raw_val, str):
        s = raw_val.strip()
        if not s:
            return None
        try:
            fv = float(s)
        except ValueError as exc:
            raise ValueError(f"规划条件 {field} 数值格式无效: {raw_val!r}") from exc
    else:
        raise ValueError(f"规划条件 {field} 必须为数值")
    if not math.isfinite(fv) or not (lo <= fv <= hi):
        raise ValueError(f"规划条件 {field} 超出合法区间 [{lo}, {hi}]: {fv}")
    return round(fv, 4)


def _parse_opt_bool(raw_val: Any, field: str) -> bool | None:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, bool):
        return raw_val
    raise ValueError(f"规划条件 {field} 必须为布尔值或空")


def resolve_project_dir_readonly(
    engine,
    project_id: str | None,
    project_dir: Path | str | None = None,
) -> Path | None:
    """Validate `project_id` and resolve an existing project folder WITHOUT calling `mkdir`."""
    if not project_id:
        return None
    try:
        clean_pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    except StoreError:
        return None

    if isinstance(project_dir, (str, Path)):
        p = Path(project_dir)
        return p if p.is_dir() else None

    if engine is None:
        return None

    root = getattr(engine, "projects_root", None)
    if not isinstance(root, (str, Path)):
        root = getattr(engine, "base_dir", None)
    if not isinstance(root, (str, Path)):
        return None

    try:
        root_resolved = Path(root).resolve()
        raw_cand = root_resolved / clean_pid
        if raw_cand.is_symlink() or raw_cand.is_junction():
            return None
        cand = raw_cand.resolve()
    except OSError:
        return None
    if cand != raw_cand or cand.parent != root_resolved:
        return None
    return cand if cand.is_dir() else None


def normalize_conditions_dict(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and canonicalize planning conditions. Missing numeric fields stay None (NEVER 0)."""
    if raw is None:
        src: dict[str, Any] = {}
    elif isinstance(raw, dict):
        src = raw
    else:
        raise ValueError("规划条件必须为对象字典")

    # landuse_code: uppercase stripped, max 16 chars
    raw_lu = src.get("landuse_code")
    if raw_lu is None or (isinstance(raw_lu, str) and not raw_lu.strip()):
        landuse_code: str | None = None
    elif isinstance(raw_lu, str):
        cleaned_lu = raw_lu.strip().upper()[:16]
        landuse_code = cleaned_lu or None
    else:
        raise ValueError("规划条件 landuse_code 必须为字符串或空")

    # protected_heritage_notes: max 500 chars
    raw_notes = src.get("protected_heritage_notes")
    if raw_notes is None or (isinstance(raw_notes, str) and not raw_notes.strip()):
        heritage_notes: str | None = None
    elif isinstance(raw_notes, str):
        heritage_notes = raw_notes.strip()[:500] or None
    else:
        raise ValueError("规划条件 protected_heritage_notes 必须为字符串或空")

    out: dict[str, Any] = {"landuse_code": landuse_code}
    for key, (lo, hi) in _NUMERIC_BOUNDS.items():
        out[key] = _parse_bounded_float(src.get(key), key, lo, hi)

    if out["min_far"] is not None and out["max_far"] is not None and out["min_far"] > out["max_far"]:
        raise ValueError(f"规划条件 min_far ({out['min_far']}) 不得大于 max_far ({out['max_far']})")

    # road_setbacks_m: optional per road class dict[str, float], max() on case/whitespace collision
    raw_rs = src.get("road_setbacks_m")
    road_setbacks: dict[str, float] = {}
    if raw_rs is not None:
        if not isinstance(raw_rs, dict):
            raise ValueError("规划条件 road_setbacks_m 必须为字典")
        for rk, rv in raw_rs.items():
            if rv is None or rv == "":
                continue
            if isinstance(rk, bool):
                raise ValueError("road_setbacks_m 键名无效")
            rk_clean = ("" if rk is None else str(rk)).strip().lower()[:40]
            if not rk_clean:
                raise ValueError("road_setbacks_m 键名不能为空")
            fv = _parse_bounded_float(rv, f"road_setbacks_m.{rk_clean}", 0.0, 100.0)
            if fv is not None:
                prev = road_setbacks.get(rk_clean)
                road_setbacks[rk_clean] = fv if prev is None else max(prev, fv)
    out["road_setbacks_m"] = road_setbacks

    # required_facilities_m2: strictly validated subset of ALLOWED_FACILITY_KEYS
    raw_fac = src.get("required_facilities_m2")
    required_facilities: dict[str, float] = {}
    if raw_fac is not None:
        if not isinstance(raw_fac, dict):
            raise ValueError("规划条件 required_facilities_m2 必须为字典")
        for fk, fv_raw in raw_fac.items():
            fk_clean = fk.strip().lower()[:40] if isinstance(fk, str) else fk
            if fk_clean not in ALLOWED_FACILITY_KEYS:
                raise ValueError(f"不支持的配套设施键名: {fk}")
            if fv_raw is None or fv_raw == "":
                continue
            fv = _parse_bounded_float(fv_raw, f"required_facilities_m2.{fk_clean}", 0.0, 1_000_000.0)
            if fv is not None:
                prev = required_facilities.get(fk_clean)
                required_facilities[fk_clean] = fv if prev is None else max(prev, fv)
    out["required_facilities_m2"] = required_facilities

    out["protected_heritage_notes"] = heritage_notes
    out["is_old_city_renewal"] = _parse_opt_bool(src.get("is_old_city_renewal"), "is_old_city_renewal")
    out["allow_pops_bonus"] = _parse_opt_bool(src.get("allow_pops_bonus"), "allow_pops_bonus")
    return out


def _make_excerpt(text: str, start: int, end: int, limit: int = 220) -> str:
    if len(text) <= limit:
        return text
    match_len = end - start
    if match_len >= limit:
        return text[start : start + limit]
    pad = (limit - match_len) // 2
    lo = max(0, start - pad)
    hi = min(len(text), lo + limit)
    lo = max(0, hi - limit)
    return text[lo:hi]


def _provenance_entry(
    *,
    field: str,
    raw_match: str,
    value: Any,
    unit: str,
    item: Any,
    block_number: int,
    char_start: int,
    char_end: int,
    block_text: str,
) -> dict[str, Any]:
    return {
        "field": field,
        "raw_match": raw_match,
        "value": value,
        "unit": unit,
        "material_id": item.id,
        "material_name": item.name,
        "material_sha256": item.sha256,
        "block_number": block_number,
        "char_start": char_start,
        "char_end": char_end,
        "excerpt": _make_excerpt(block_text, char_start, char_end, limit=220),
    }


def _collect_numeric_hits(
    patterns: tuple[re.Pattern[str], ...],
    text: str,
    field: str,
    unit: str,
    item: Any,
    block_number: int,
) -> list[tuple[float, dict[str, Any]]]:
    lo, hi = _NUMERIC_BOUNDS[field]
    seen_val_spans: set[tuple[int, int]] = set()
    hits: list[tuple[float, dict[str, Any]]] = []
    for pat in patterns:
        pos = 0
        while pos < len(text):
            m = pat.search(text, pos)
            if m is None:
                break
            gap = m.groupdict().get("gap")
            if gap is not None:
                if _ANY_METRIC_LABEL_RE.search(gap):
                    pos = m.start() + 1
                    continue
                if field == "max_height_m" and _HEIGHT_MIN_GUARD_RE.search(gap):
                    pos = m.start() + 1
                    continue
            val_span = m.span("val")
            if val_span in seen_val_spans:
                pos = m.end()
                continue
            try:
                val = round(float(m.group("val")), 4)
            except (TypeError, ValueError):
                pos = m.start() + 1
                continue
            if not (math.isfinite(val) and lo <= val <= hi):
                pos = m.start() + 1
                continue
            seen_val_spans.add(val_span)
            hits.append((
                val,
                _provenance_entry(
                    field=field,
                    raw_match=m.group(0),
                    value=val,
                    unit=unit,
                    item=item,
                    block_number=block_number,
                    char_start=m.start(),
                    char_end=m.end(),
                    block_text=text,
                ),
            ))
            pos = m.end()
    return hits


def extract_conditions_from_project_materials(
    engine,
    project_id: str,
    *,
    material_ids: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, Any]:
    """Pure-local zero-outbound regex extractor over project-materials.duckdb (strictly read-only)."""
    empty_conditions = normalize_conditions_dict({})
    if engine is None or not project_id:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_MATERIALS",
            "outbound_bytes": 0,
            "scanned_materials": 0,
            "matched_field_count": 0,
            "conditions": empty_conditions,
            "provenance": [],
        }

    from desktop.backend import project_materials as pm

    catalog = pm.access(engine, project_id)
    items = list(catalog.items)
    if material_ids is not None:
        wanted = {str(mid) for mid in material_ids}
        items = [it for it in items if it.id in wanted]

    if not items:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_MATERIALS",
            "outbound_bytes": 0,
            "scanned_materials": 0,
            "matched_field_count": 0,
            "conditions": empty_conditions,
            "provenance": [],
        }

    raw_conditions: dict[str, Any] = {
        "required_facilities_m2": {},
        "road_setbacks_m": {},
    }
    provenance: list[dict[str, Any]] = []
    scanned_materials = 0

    # Prefix patterns listed first so value-span dedup prefers fuller prefix matches
    numeric_specs: tuple[tuple[str, str, str, tuple[re.Pattern[str], ...]], ...] = (
        ("max_far", "", "min", (_RE_MAX_FAR_PREFIX, _RE_MAX_FAR)),
        ("min_far", "", "max", (_RE_MIN_FAR_PREFIX, _RE_MIN_FAR)),
        ("max_density_pct", "%", "min", (_RE_MAX_DENSITY,)),
        ("min_green_ratio_pct", "%", "max", (_RE_MIN_GREEN,)),
        ("max_height_m", "m", "min", (_RE_MAX_HEIGHT, _RE_MAX_HEIGHT_ALT)),
        ("min_setback_m", "m", "max", (_RE_MIN_SETBACK_PREFIX, _RE_MIN_SETBACK)),
        ("parking_per_100m2", "/100m2", "max", (_RE_PARKING,)),
    )

    for item in items:
        scanned_materials += 1
        preview = pm.access(engine, project_id, material_id=item.id)
        for block in preview.blocks:
            text = block.text
            bnum = block.number

            # 1. landuse_code
            for m in _RE_LANDUSE.finditer(text):
                code = m.group("val").strip().upper()[:16]
                if not code:
                    continue
                if raw_conditions.get("landuse_code") is None:
                    raw_conditions["landuse_code"] = code
                provenance.append(_provenance_entry(
                    field="landuse_code",
                    raw_match=m.group(0),
                    value=code,
                    unit="",
                    item=item,
                    block_number=bnum,
                    char_start=m.start(),
                    char_end=m.end(),
                    block_text=text,
                ))

            # 2. Numeric control bounds
            for field, unit, agg, patterns in numeric_specs:
                hits = _collect_numeric_hits(patterns, text, field, unit, item, bnum)
                for val, prov in hits:
                    cur = raw_conditions.get(field)
                    if cur is None:
                        raw_conditions[field] = val
                    elif agg == "min":
                        raw_conditions[field] = min(cur, val)
                    else:
                        raw_conditions[field] = max(cur, val)
                    provenance.append(prov)

            # 3. Required public service facilities
            for fac_key, pat in _FACILITY_MATCH_RES.items():
                pos = 0
                while pos < len(text):
                    m = pat.search(text, pos)
                    if m is None:
                        break
                    gap = m.group("gap") or ""
                    # Guard against crossing into any facility keyword inside the gap
                    if any(other_re.search(gap) for other_re in _FACILITY_LABEL_RES.values()):
                        pos = m.start() + 1
                        continue
                    try:
                        val = round(float(m.group("val")), 4)
                    except (TypeError, ValueError):
                        pos = m.start() + 1
                        continue
                    if not (math.isfinite(val) and 0.0 <= val <= 1_000_000.0):
                        pos = m.start() + 1
                        continue
                    fac_map = raw_conditions["required_facilities_m2"]
                    cur = fac_map.get(fac_key)
                    fac_map[fac_key] = val if cur is None else max(cur, val)
                    provenance.append(_provenance_entry(
                        field=f"required_facilities_m2.{fac_key}",
                        raw_match=m.group(0),
                        value=val,
                        unit="m2",
                        item=item,
                        block_number=bnum,
                        char_start=m.start(),
                        char_end=m.end(),
                        block_text=text,
                    ))
                    pos = m.end()

            # 4. Old-city renewal flag
            for m in _RE_OLD_CITY_RENEWAL.finditer(text):
                raw_conditions["is_old_city_renewal"] = True
                provenance.append(_provenance_entry(
                    field="is_old_city_renewal",
                    raw_match=m.group(0),
                    value=True,
                    unit="",
                    item=item,
                    block_number=bnum,
                    char_start=m.start(),
                    char_end=m.end(),
                    block_text=text,
                ))

    # Avoid crashing extraction if noisy text produced min_far > max_far; drop min_far provenance too
    if (
        raw_conditions.get("min_far") is not None
        and raw_conditions.get("max_far") is not None
        and raw_conditions["min_far"] > raw_conditions["max_far"]
    ):
        raw_conditions["min_far"] = None
        provenance = [p for p in provenance if p.get("field") != "min_far"]

    normalized = normalize_conditions_dict(raw_conditions)

    scalar_keys = (
        "landuse_code",
        "max_far",
        "min_far",
        "max_density_pct",
        "min_green_ratio_pct",
        "max_height_m",
        "min_setback_m",
        "parking_per_100m2",
        "protected_heritage_notes",
        "is_old_city_renewal",
        "allow_pops_bonus",
    )
    matched_field_count = (
        sum(1 for k in scalar_keys if normalized.get(k) is not None)
        + len(normalized["required_facilities_m2"])
        + len(normalized["road_setbacks_m"])
    )

    if matched_field_count == 0:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_CONDITIONS_MATCHED",
            "outbound_bytes": 0,
            "scanned_materials": scanned_materials,
            "matched_field_count": 0,
            "conditions": normalized,
            "provenance": provenance,
        }

    return {
        "status": "ok",
        "reason_code": "OK",
        "outbound_bytes": 0,
        "scanned_materials": scanned_materials,
        "matched_field_count": matched_field_count,
        "conditions": normalized,
        "provenance": provenance,
    }


def _table_exists_ro(db: duckdb.DuckDBPyConnection, table_name: str) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        LIMIT 1
        """,
        [table_name],
    ).fetchone()
    return row is not None


def _init_conditions_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS planning_conditions_ledger (
            project_id VARCHAR NOT NULL,
            revision BIGINT NOT NULL,
            status VARCHAR NOT NULL,
            conditions_json VARCHAR NOT NULL,
            provenance_json VARCHAR NOT NULL,
            conditions_digest VARCHAR NOT NULL,
            locked_by VARCHAR,
            note VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS context_building_overrides (
            project_id VARCHAR NOT NULL,
            building_id VARCHAR NOT NULL,
            sensitivity VARCHAR NOT NULL,
            verified_by VARCHAR NOT NULL,
            note VARCHAR,
            updated_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, building_id)
        )
    """)


def _clean_actor(actor: Any, code: str) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise StoreError(code)
    return actor.strip()[:64]


def _require_human_ui_condition_actor(actor: Any) -> str:
    if not isinstance(actor, str) or actor != "human_ui":
        raise StoreError("HUMAN_ONLY_CONDITION_LOCK_SOVEREIGNTY", status_code=403)
    return "human_ui"


def _clean_note(note: Any) -> str | None:
    if note is None:
        return None
    s = str(note).strip()[:500]
    return s or None


def _clean_provenance(provenance: Any) -> list[dict[str, Any]]:
    if provenance is None:
        return []
    if not isinstance(provenance, (list, tuple)):
        raise StoreError("INVALID_PROVENANCE")
    cleaned: list[dict[str, Any]] = []
    for item in provenance:
        if not isinstance(item, dict):
            raise StoreError("INVALID_PROVENANCE")
        cleaned.append(dict(item))
    return cleaned


class PlanningConditionsLedgerStore:
    """Append-only revision ledger for extracted drafts and human-locked planning conditions."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "revision": int(row[1]),
            "status": row[2],
            "conditions": json.loads(row[3]),
            "provenance": json.loads(row[4]),
            "conditions_digest": row[5],
            "locked_by": row[6],
            "note": row[7],
            "created_at": row[8],
        }

    def _append_revision_tx(
        self,
        db: duckdb.DuckDBPyConnection,
        *,
        status: str,
        conditions: dict[str, Any],
        provenance: list[dict[str, Any]],
        locked_by: str | None,
        note: str | None,
    ) -> dict[str, Any]:
        if status not in ALLOWED_LEDGER_STATUSES:
            raise StoreError("INVALID_LEDGER_STATUS")
        cond_json = _encode(conditions)
        prov_json = _encode(provenance)
        cond_digest = _digest(conditions)
        now = _now_iso()
        next_rev = int(
            db.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 FROM planning_conditions_ledger WHERE project_id = ?",
                [self.project_id],
            ).fetchone()[0]
        )
        db.execute(
            """
            INSERT INTO planning_conditions_ledger(
                project_id, revision, status, conditions_json, provenance_json,
                conditions_digest, locked_by, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                self.project_id,
                next_rev,
                status,
                cond_json,
                prov_json,
                cond_digest,
                locked_by,
                note,
                now,
            ],
        )
        return {
            "project_id": self.project_id,
            "revision": next_rev,
            "status": status,
            "conditions": conditions,
            "provenance": provenance,
            "conditions_digest": cond_digest,
            "locked_by": locked_by,
            "note": note,
            "created_at": now,
        }

    def _insert_revision(
        self,
        *,
        status: str,
        conditions: dict[str, Any],
        provenance: list[dict[str, Any]],
        locked_by: str | None,
        note: str | None,
    ) -> dict[str, Any]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_conditions_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    entry = self._append_revision_tx(
                        db,
                        status=status,
                        conditions=conditions,
                        provenance=provenance,
                        locked_by=locked_by,
                        note=note,
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
        return entry

    def save_draft(
        self,
        *,
        conditions: dict[str, Any],
        provenance: list[dict[str, Any]] | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Append a new draft revision without touching any active locked revision."""
        norm = normalize_conditions_dict(conditions)
        prov = _clean_provenance(provenance)
        return self._insert_revision(
            status="draft",
            conditions=norm,
            provenance=prov,
            locked_by=None,
            note=_clean_note(note),
        )

    def lock_conditions(
        self,
        *,
        conditions: dict[str, Any],
        provenance: list[dict[str, Any]] | None = None,
        note: str | None = None,
        locked_by: str = "human_ui",
    ) -> dict[str, Any]:
        """Append a human-verified locked revision that hard-clamps downstream solvers."""
        actor = _require_human_ui_condition_actor(locked_by)
        norm = normalize_conditions_dict(conditions)
        prov = _clean_provenance(provenance)
        return self._insert_revision(
            status="locked",
            conditions=norm,
            provenance=prov,
            locked_by=actor,
            note=_clean_note(note),
        )

    def unlock_conditions(
        self,
        *,
        note: str | None = None,
        locked_by: str = "human_ui",
    ) -> dict[str, Any]:
        """Append an unlocked revision clearing active enforcement while preserving audit trail."""
        actor = _require_human_ui_condition_actor(locked_by)
        clean_note = _clean_note(note)

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_conditions_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    prior = self._read_locked(db)
                    conditions = prior["conditions"] if prior is not None else normalize_conditions_dict({})
                    provenance = prior["provenance"] if prior is not None else []
                    entry = self._append_revision_tx(
                        db,
                        status="unlocked",
                        conditions=conditions,
                        provenance=provenance,
                        locked_by=actor,
                        note=clean_note,
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
        return entry

    def _read_locked(self, db: duckdb.DuckDBPyConnection) -> dict[str, Any] | None:
        row = db.execute(
            """
            SELECT project_id, revision, status, conditions_json, provenance_json,
                   conditions_digest, locked_by, note, created_at
            FROM planning_conditions_ledger
            WHERE project_id = ? AND status IN ('locked', 'unlocked')
            ORDER BY revision DESC
            LIMIT 1
            """,
            [self.project_id],
        ).fetchone()
        if row is None or row[2] != "locked":
            return None
        return self._row_to_dict(row)

    def _read_latest_draft(self, db: duckdb.DuckDBPyConnection) -> dict[str, Any] | None:
        row = db.execute(
            """
            SELECT project_id, revision, status, conditions_json, provenance_json,
                   conditions_digest, locked_by, note, created_at
            FROM planning_conditions_ledger
            WHERE project_id = ? AND status = 'draft'
            ORDER BY revision DESC
            LIMIT 1
            """,
            [self.project_id],
        ).fetchone()
        if row is None:
            return None
        return self._row_to_dict(row)

    def get_locked(self) -> dict[str, Any] | None:
        """Return active locked revision (latest of locked/unlocked must be locked); drafts never clear lock."""
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "planning_conditions_ledger"):
                    return None
                return self._read_locked(db)

    def get_latest_draft(self) -> dict[str, Any] | None:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "planning_conditions_ledger"):
                    return None
                return self._read_latest_draft(db)

    def get_state(self) -> dict[str, Any]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return {
                    "project_id": self.project_id,
                    "locked": None,
                    "latest_draft": None,
                    "history_count": 0,
                }
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "planning_conditions_ledger"):
                    return {
                        "project_id": self.project_id,
                        "locked": None,
                        "latest_draft": None,
                        "history_count": 0,
                    }
                locked = self._read_locked(db)
                latest_draft = self._read_latest_draft(db)
                history_count = int(
                    db.execute(
                        "SELECT COUNT(*) FROM planning_conditions_ledger WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()[0]
                )
                return {
                    "project_id": self.project_id,
                    "locked": locked,
                    "latest_draft": latest_draft,
                    "history_count": history_count,
                }


class ContextBuildingOverrideStore:
    """Human-verified sensitivity classification overrides for surrounding context buildings."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def _read_overrides(self, db: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
        rows = db.execute(
            """
            SELECT building_id, sensitivity, verified_by, note, updated_at
            FROM context_building_overrides
            WHERE project_id = ?
            ORDER BY building_id ASC
            """,
            [self.project_id],
        ).fetchall()
        return [
            {
                "project_id": self.project_id,
                "building_id": r[0],
                "sensitivity": r[1],
                "verified_by": r[2],
                "note": r[3],
                "updated_at": r[4],
            }
            for r in rows
        ]

    def upsert_overrides(
        self,
        overrides: list[dict[str, Any]],
        *,
        verified_by: str = "human_ui",
    ) -> list[dict[str, Any]]:
        if not isinstance(overrides, (list, tuple)):
            raise StoreError("INVALID_OVERRIDES_LIST")
        default_actor = _clean_actor(verified_by, "INVALID_VERIFIED_BY")
        validated: list[tuple[str, str, str, str | None]] = []
        for item in overrides:
            if not isinstance(item, dict):
                raise StoreError("INVALID_OVERRIDE_ITEM")
            raw_bid = item.get("building_id")
            if raw_bid is None or isinstance(raw_bid, bool):
                raise StoreError("INVALID_BUILDING_ID")
            bid = _check_ref(str(raw_bid).strip(), "INVALID_BUILDING_ID")
            sens = str(item.get("sensitivity") or "").strip()
            if sens not in ALLOWED_SENSITIVITIES:
                raise StoreError("INVALID_SENSITIVITY")
            raw_actor = item.get("verified_by")
            actor = _clean_actor(raw_actor, "INVALID_VERIFIED_BY") if raw_actor is not None else default_actor
            note = _clean_note(item.get("note"))
            validated.append((bid, sens, actor, note))

        if not validated:
            return self.list_overrides()

        now = _now_iso()
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_conditions_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    for bid, sens, actor, note in validated:
                        db.execute(
                            """
                            INSERT INTO context_building_overrides(
                                project_id, building_id, sensitivity, verified_by, note, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT (project_id, building_id) DO UPDATE SET
                                sensitivity = excluded.sensitivity,
                                verified_by = excluded.verified_by,
                                note = excluded.note,
                                updated_at = excluded.updated_at
                            """,
                            [self.project_id, bid, sens, actor, note, now],
                        )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
                return self._read_overrides(db)

    def list_overrides(self) -> list[dict[str, Any]]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "context_building_overrides"):
                    return []
                return self._read_overrides(db)

    def get_overrides_map(self) -> dict[str, dict[str, Any]]:
        return {row["building_id"]: row for row in self.list_overrides()}


def expand_context_overrides_map(raw_map: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Allow matching context building overrides keyed by either `ws_bldg_{id}` or bare `{id}`."""
    if not isinstance(raw_map, dict):
        return {}
    expanded = dict(raw_map)
    for key, val in raw_map.items():
        if not isinstance(key, str) or not key:
            continue
        if key.startswith("ws_bldg_"):
            bare = key[len("ws_bldg_") :]
            if bare and bare not in expanded:
                expanded[bare] = val
        else:
            prefixed = f"ws_bldg_{key}"
            if prefixed not in expanded:
                expanded[prefixed] = val
    return expanded


def resolve_effective_planning_conditions(
    folder: Path | str | None,
    project_id: str | None,
    caller_conditions: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Hard-clamp caller planning conditions against the project's active human-locked ledger row.

    - Upper bounds (`max_far`, `max_density_pct`, `max_height_m`): looser caller > locked -> clamped;
      stricter caller <= locked -> preserved; missing caller -> filled from locked.
    - Lower bounds (`min_far`, `min_green_ratio_pct`, `min_setback_m`, `parking_per_100m2`):
      looser caller < locked -> clamped; stricter caller >= locked -> preserved; missing -> filled.
    - `landuse_code`, `is_old_city_renewal`, `allow_pops_bonus`: locked wins when non-None.
    - `required_facilities_m2` and `road_setbacks_m`: canonicalized caller keys, conservative
      `max()` aggregation on duplicates, hard-clamped per sub-key against locked.
    """
    base = dict(caller_conditions) if isinstance(caller_conditions, dict) else {}
    unlocked_meta = {
        "locked_active": False,
        "locked_revision": None,
        "conditions_digest": None,
        "clamped_fields": [],
        "locked_condition_enforced": False,
    }

    locked: dict[str, Any] | None = None
    if isinstance(folder, (str, Path)) and project_id:
        folder_path = Path(folder)
        if folder_path.is_dir():
            try:
                locked = PlanningConditionsLedgerStore(folder_path, str(project_id)).get_locked()
            except StoreError:
                locked = None

    if locked is None:
        return base, unlocked_meta

    locked_cond = locked["conditions"]
    effective = dict(base)
    clamped_fields: list[str] = []

    # Upper bounds: smaller is stricter
    for key in _UPPER_BOUND_FIELDS:
        lv = _opt_float(locked_cond.get(key))
        if lv is None:
            continue
        cv = _opt_float(effective.get(key))
        if cv is None:
            effective[key] = lv
        elif cv > lv + 1e-9:
            effective[key] = lv
            clamped_fields.append(key)
        else:
            effective[key] = cv

    # Lower bounds: larger is stricter
    for key in _LOWER_BOUND_FIELDS:
        lv = _opt_float(locked_cond.get(key))
        if lv is None:
            continue
        cv = _opt_float(effective.get(key))
        if cv is None:
            effective[key] = lv
        elif cv < lv - 1e-9:
            effective[key] = lv
            clamped_fields.append(key)
        else:
            effective[key] = cv

    # landuse_code: locked wins when non-None
    locked_lu = locked_cond.get("landuse_code")
    if locked_lu is not None:
        caller_lu_raw = effective.get("landuse_code")
        caller_lu = (
            caller_lu_raw.strip().upper()
            if isinstance(caller_lu_raw, str) and caller_lu_raw.strip()
            else None
        )
        if caller_lu is not None and caller_lu != locked_lu:
            clamped_fields.append("landuse_code")
        effective["landuse_code"] = locked_lu

    # Boolean policy flags: locked wins when non-None
    for key in _EXACT_BOOL_FIELDS:
        lv = locked_cond.get(key)
        if lv is None:
            continue
        cv = effective.get(key)
        if cv is not None and cv != lv:
            clamped_fields.append(key)
        effective[key] = lv

    # Heritage notes: fill from locked if caller omitted or supplied whitespace-only string
    locked_notes = locked_cond.get("protected_heritage_notes")
    if locked_notes is not None:
        caller_notes = effective.get("protected_heritage_notes")
        if not isinstance(caller_notes, str) or not caller_notes.strip():
            effective["protected_heritage_notes"] = locked_notes

    # Dict lower-bound subkeys: canonicalize caller keys, conservative max() aggregation, hard-clamp
    for dict_key in ("required_facilities_m2", "road_setbacks_m"):
        locked_map = locked_cond.get(dict_key) or {}
        caller_raw = effective.get(dict_key)
        canonical_caller: dict[str, float] = {}
        caller_raw_values: dict[str, list[float]] = {}
        if isinstance(caller_raw, dict):
            for raw_k, raw_v in caller_raw.items():
                if raw_k is None or isinstance(raw_k, bool):
                    continue
                ck = str(raw_k).strip().lower()[:40]
                if not ck:
                    continue
                cv = _opt_float(raw_v)
                if cv is None:
                    continue
                caller_raw_values.setdefault(ck, []).append(cv)
                prev = canonical_caller.get(ck)
                canonical_caller[ck] = cv if prev is None else max(prev, cv)

        if not locked_map and not canonical_caller:
            if dict_key in effective and isinstance(caller_raw, dict):
                effective[dict_key] = {}
            continue

        merged: dict[str, float] = {}
        dict_clamped = False
        for sub_key in sorted(set(locked_map.keys()) | set(canonical_caller.keys())):
            lv = _opt_float(locked_map.get(sub_key))
            cv = canonical_caller.get(sub_key)
            if lv is not None:
                if any(rv < lv - 1e-9 for rv in caller_raw_values.get(sub_key, ())):
                    dict_clamped = True
                if cv is None or cv < lv - 1e-9:
                    merged[sub_key] = lv
                else:
                    merged[sub_key] = cv
            elif cv is not None:
                merged[sub_key] = cv

        effective[dict_key] = merged
        if dict_clamped:
            clamped_fields.append(dict_key)

    return effective, {
        "locked_active": True,
        "locked_revision": locked["revision"],
        "conditions_digest": locked["conditions_digest"],
        "clamped_fields": sorted(set(clamped_fields)),
        "locked_condition_enforced": True,
    }
