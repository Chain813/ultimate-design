"""Property Ownership Fragmentation Registry & Full-Cycle Urban Renewal Financial Pro Forma (L6-B).

Hard invariants:
- Persists `parcel_ownership_registry` and `renewal_proforma_models` exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` and `_DB_CONFIG`.
- NEVER opens `workspace.duckdb` or `project-materials.duckdb`, and NEVER runs DDL or
  mutates `harness-proposals.duckdb` during read methods (`read_only=True` + `_table_exists_ro`).
- Strict Input Honesty (C3): NEVER fabricates missing economic unit prices, rent rates,
  discount rates, or ownership consent rates — emits `status="insufficient_data"` with
  explicit `missing_inputs` and `None` KPIs instead.
- Respects L6-A human-locked planning conditions via `resolve_effective_planning_conditions`.
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb

from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    _table_exists_ro,
    resolve_effective_planning_conditions,
)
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

ALLOWED_OWNERSHIP_CLASSES = frozenset({
    "state_owned_allocated",
    "state_owned_granted",
    "collective_construction",
    "private_residential_strata",
    "public_institution",
    "mixed_unknown",
})

ALLOWED_RENEWAL_MODES = frozenset({
    "organic_mixed",
    "micro_renewal",
    "partial_demolition",
    "full_demolition",
})

_MAX_INT64 = (1 << 63) - 1

_COMPLEX_OWNERSHIP_CLASSES = frozenset({
    "private_residential_strata",
    "collective_construction",
    "mixed_unknown",
})

REQUIRED_PROFORMA_INPUTS: tuple[str, ...] = (
    "site_area_m2",
    "demolish_gfa_m2",
    "retain_renovate_gfa_m2",
    "new_build_gfa_m2",
    "relocation_cost_per_m2",
    "renovation_cost_per_m2",
    "new_build_cost_per_m2",
    "sale_price_per_m2",
    "annual_rent_per_m2",
    "discount_rate_pct",
    "horizon_years",
)

_IRR_MIN = -0.50
_IRR_MAX = 2.00
_IRR_TOL = 1e-11  # 1e-9 in percentage points


def _clean_zero(val: float) -> float:
    return 0.0 if val == 0.0 else val


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _init_renewal_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS parcel_ownership_registry (
            project_id VARCHAR NOT NULL,
            parcel_id VARCHAR NOT NULL,
            ownership_class VARCHAR NOT NULL,
            area_m2 DOUBLE NOT NULL,
            household_count BIGINT NOT NULL,
            owner_count BIGINT,
            consent_rate_pct DOUBLE,
            existing_gfa_m2 DOUBLE,
            verified_by VARCHAR NOT NULL,
            source_ref VARCHAR,
            note VARCHAR,
            updated_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, parcel_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS renewal_proforma_models (
            project_id VARCHAR NOT NULL,
            model_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            inputs_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            model_digest VARCHAR NOT NULL,
            created_by VARCHAR NOT NULL,
            note VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, model_id)
        )
    """)


def _clean_actor(actor: Any, code: str) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise StoreError(code)
    return actor.strip()[:64]


def _require_human_ui_ownership_actor(actor: Any) -> str:
    if not isinstance(actor, str) or actor != "human_ui":
        raise StoreError("HUMAN_ONLY_OWNERSHIP_SOVEREIGNTY", status_code=403)
    return "human_ui"


def _clean_opt_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise StoreError("INVALID_TEXT_FIELD")
    s = str(value).strip()[:limit]
    return s or None


def _parse_finite_float(
    val: Any,
    field: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{field} must be a finite number")
    try:
        fv = float(val)
    except OverflowError as exc:
        raise ValueError(f"{field} must be finite") from exc
    if not math.isfinite(fv):
        raise ValueError(f"{field} must be finite")
    if min_val is not None:
        if strict_min and fv <= min_val:
            raise ValueError(f"{field} must be > {min_val}")
        if not strict_min and fv < min_val:
            raise ValueError(f"{field} must be >= {min_val}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{field} must be <= {max_val}")
    return fv


def _parse_int(
    val: Any,
    field: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{field} must be an integer")
    if min_val is not None and val < min_val:
        raise ValueError(f"{field} must be >= {min_val}")
    if max_val is not None and val > max_val:
        raise ValueError(f"{field} must be <= {max_val}")
    return int(val)


def _parse_store_float(
    val: Any,
    code: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
) -> float:
    try:
        return _parse_finite_float(
            val,
            code,
            min_val=min_val,
            max_val=max_val,
            strict_min=strict_min,
        )
    except ValueError as exc:
        raise StoreError(code) from exc


def _parse_store_int(
    val: Any,
    code: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    try:
        return _parse_int(val, code, min_val=min_val, max_val=max_val)
    except ValueError as exc:
        raise StoreError(code) from exc


class ParcelOwnershipStore:
    """Human-audited parcel ownership registry persisted in `<project_dir>/harness-proposals.duckdb`."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "parcel_id": row[1],
            "ownership_class": row[2],
            "area_m2": float(row[3]),
            "household_count": int(row[4]),
            "owner_count": int(row[5]) if row[5] is not None else None,
            "consent_rate_pct": float(row[6]) if row[6] is not None else None,
            "existing_gfa_m2": float(row[7]) if row[7] is not None else None,
            "verified_by": row[8],
            "source_ref": row[9],
            "note": row[10],
            "updated_at": row[11],
        }

    def _read_records(self, db: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
        rows = db.execute(
            """
            SELECT project_id, parcel_id, ownership_class, area_m2, household_count,
                   owner_count, consent_rate_pct, existing_gfa_m2, verified_by,
                   source_ref, note, updated_at
            FROM parcel_ownership_registry
            WHERE project_id = ?
            ORDER BY parcel_id ASC
            """,
            [self.project_id],
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def upsert_records(
        self,
        records: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        *,
        verified_by: str = "human_ui",
    ) -> list[dict[str, Any]]:
        default_actor = _require_human_ui_ownership_actor(verified_by)
        if not isinstance(records, (list, tuple)):
            raise StoreError("INVALID_RECORDS_LIST")

        validated: list[tuple[Any, ...]] = []
        seen_parcel_ids: set[str] = set()
        for item in records:
            if not isinstance(item, dict):
                raise StoreError("INVALID_OWNERSHIP_RECORD")
            raw_pid = item.get("parcel_id")
            if not isinstance(raw_pid, str):
                raise StoreError("INVALID_PARCEL_ID")
            parcel_id = _check_ref(raw_pid.strip(), "INVALID_PARCEL_ID")
            if parcel_id in seen_parcel_ids:
                raise StoreError("DUPLICATE_PARCEL_ID")
            seen_parcel_ids.add(parcel_id)

            raw_cls = item.get("ownership_class")
            if not isinstance(raw_cls, str) or raw_cls.strip() not in ALLOWED_OWNERSHIP_CLASSES:
                raise StoreError("INVALID_OWNERSHIP_CLASS")
            ownership_class = raw_cls.strip()

            area_m2 = _parse_store_float(
                item.get("area_m2"),
                "INVALID_AREA_M2",
                min_val=0.0,
                strict_min=True,
            )

            raw_hh = item.get("household_count", 0)
            household_count = (
                0
                if raw_hh is None
                else _parse_store_int(
                    raw_hh,
                    "INVALID_HOUSEHOLD_COUNT",
                    min_val=0,
                    max_val=_MAX_INT64,
                )
            )

            raw_owners = item.get("owner_count")
            owner_count = (
                None
                if raw_owners is None
                else _parse_store_int(
                    raw_owners,
                    "INVALID_OWNER_COUNT",
                    min_val=0,
                    max_val=_MAX_INT64,
                )
            )

            raw_consent = item.get("consent_rate_pct")
            consent_rate_pct = (
                None
                if raw_consent is None
                else _parse_store_float(
                    raw_consent,
                    "INVALID_CONSENT_RATE_PCT",
                    min_val=0.0,
                    max_val=100.0,
                )
            )

            raw_egfa = item.get("existing_gfa_m2")
            existing_gfa_m2 = (
                None
                if raw_egfa is None
                else _parse_store_float(raw_egfa, "INVALID_EXISTING_GFA_M2", min_val=0.0)
            )

            raw_actor = item.get("verified_by")
            actor = (
                _require_human_ui_ownership_actor(raw_actor)
                if raw_actor is not None
                else default_actor
            )
            source_ref = _clean_opt_text(item.get("source_ref"), 200)
            note = _clean_opt_text(item.get("note"), 500)
            validated.append((
                parcel_id,
                ownership_class,
                area_m2,
                household_count,
                owner_count,
                consent_rate_pct,
                existing_gfa_m2,
                actor,
                source_ref,
                note,
            ))

        if not validated:
            return self.list_records()

        now = _now_iso()
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_renewal_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    for row in validated:
                        db.execute(
                            """
                            INSERT INTO parcel_ownership_registry(
                                project_id, parcel_id, ownership_class, area_m2,
                                household_count, owner_count, consent_rate_pct,
                                existing_gfa_m2, verified_by, source_ref, note, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT (project_id, parcel_id) DO UPDATE SET
                                ownership_class = excluded.ownership_class,
                                area_m2 = excluded.area_m2,
                                household_count = excluded.household_count,
                                owner_count = excluded.owner_count,
                                consent_rate_pct = excluded.consent_rate_pct,
                                existing_gfa_m2 = excluded.existing_gfa_m2,
                                verified_by = excluded.verified_by,
                                source_ref = excluded.source_ref,
                                note = excluded.note,
                                updated_at = excluded.updated_at
                            """,
                            [self.project_id, *row, now],
                        )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
                return self._read_records(db)

    def list_records(self) -> list[dict[str, Any]]:
        """Strictly read-only query; never runs DDL or mutates `harness-proposals.duckdb`."""
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "parcel_ownership_registry"):
                    return []
                return self._read_records(db)

    def get_record(self, parcel_id: str) -> dict[str, Any] | None:
        """Strictly read-only single-parcel lookup."""
        if not isinstance(parcel_id, str):
            raise StoreError("INVALID_PARCEL_ID")
        pid = _check_ref(parcel_id.strip(), "INVALID_PARCEL_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "parcel_ownership_registry"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, parcel_id, ownership_class, area_m2, household_count,
                           owner_count, consent_rate_pct, existing_gfa_m2, verified_by,
                           source_ref, note, updated_at
                    FROM parcel_ownership_registry
                    WHERE project_id = ? AND parcel_id = ?
                    """,
                    [self.project_id, pid],
                ).fetchone()
                return None if row is None else self._row_to_dict(row)


def analyze_ownership_fragmentation(
    records: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
    *,
    renewal_mode: str = "organic_mixed",
    consent_threshold_pct: float | None = None,
) -> dict[str, Any]:
    """Compute ownership fragmentation index, Shannon entropy, consent rate, and holdout risk."""
    if not isinstance(renewal_mode, str) or renewal_mode.strip().lower() not in ALLOWED_RENEWAL_MODES:
        raise ValueError(
            f"renewal_mode must be one of {sorted(ALLOWED_RENEWAL_MODES)}, got {renewal_mode!r}"
        )
    mode = renewal_mode.strip().lower()

    if consent_threshold_pct is not None:
        threshold = _parse_finite_float(
            consent_threshold_pct,
            "consent_threshold_pct",
            min_val=0.0,
            max_val=100.0,
        )
    else:
        threshold = 95.0 if mode == "full_demolition" else 80.0

    if records is None:
        items: list[dict[str, Any]] = []
    elif isinstance(records, (list, tuple)):
        items = list(records)
    else:
        raise ValueError("records must be a sequence of parcel ownership dicts")

    if not items:
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_OWNERSHIP_REGISTRY",
            "missing_inputs": ["ownership_records"],
            "renewal_mode": mode,
            "consent_threshold_pct": round(threshold, 2),
            "parcel_count": 0,
            "total_area_m2": None,
            "total_households": None,
            "households_per_ha": None,
            "ownership_class_shares": {},
            "shannon_entropy": None,
            "normalized_entropy": None,
            "fragmentation_index": None,
            "weighted_consent_rate_pct": None,
            "household_weighted_consent_rate_pct": None,
            "consent_coverage_pct": 0.0,
            "relocation_risk_tier": None,
            "holdout_parcels": [],
            "missing_consent_parcels": [],
        }

    parsed: list[dict[str, Any]] = []
    seen_parcel_ids: set[str] = set()
    for idx, rec in enumerate(items):
        if not isinstance(rec, dict):
            raise ValueError(f"ownership record #{idx} must be a dict")
        raw_pid = rec.get("parcel_id")
        if not isinstance(raw_pid, str) or not raw_pid.strip():
            raise ValueError(f"ownership record #{idx} missing valid parcel_id")
        parcel_id = raw_pid.strip()
        if parcel_id in seen_parcel_ids:
            raise ValueError(f"DUPLICATE_PARCEL_ID:{parcel_id}")
        seen_parcel_ids.add(parcel_id)

        raw_cls = rec.get("ownership_class")
        if not isinstance(raw_cls, str) or raw_cls.strip() not in ALLOWED_OWNERSHIP_CLASSES:
            raise ValueError(f"invalid ownership_class for parcel {parcel_id}: {raw_cls!r}")
        ownership_class = raw_cls.strip()

        area_m2 = _parse_finite_float(
            rec.get("area_m2"),
            f"records[{parcel_id}].area_m2",
            min_val=0.0,
            strict_min=True,
        )
        raw_hh = rec.get("household_count", 0)
        household_count = (
            0
            if raw_hh is None
            else _parse_int(
                raw_hh,
                f"records[{parcel_id}].household_count",
                min_val=0,
                max_val=_MAX_INT64,
            )
        )
        raw_consent = rec.get("consent_rate_pct")
        consent_rate_pct = (
            None
            if raw_consent is None
            else _parse_finite_float(
                raw_consent,
                f"records[{parcel_id}].consent_rate_pct",
                min_val=0.0,
                max_val=100.0,
            )
        )
        parsed.append({
            "parcel_id": parcel_id,
            "ownership_class": ownership_class,
            "area_m2": area_m2,
            "household_count": household_count,
            "consent_rate_pct": consent_rate_pct,
        })

    total_area_m2 = sum(r["area_m2"] for r in parsed)
    total_households = sum(r["household_count"] for r in parsed)
    households_per_ha = (total_households * 10_000.0) / total_area_m2

    class_areas: dict[str, float] = {}
    for r in parsed:
        cls = r["ownership_class"]
        class_areas[cls] = class_areas.get(cls, 0.0) + r["area_m2"]

    class_shares = {
        cls: round(area / total_area_m2, 6)
        for cls, area in sorted(class_areas.items())
    }
    shannon_entropy = _clean_zero(
        max(
            0.0,
            -sum(
                (area / total_area_m2) * math.log(area / total_area_m2)
                for area in class_areas.values()
                if area > 0.0
            ),
        )
    )
    max_entropy = math.log(len(ALLOWED_OWNERSHIP_CLASSES))
    normalized_entropy = min(1.0, max(0.0, shannon_entropy / max_entropy))

    hh_density_score = households_per_ha / (households_per_ha + 60.0) if households_per_ha > 0.0 else 0.0
    complex_class_share = sum(
        area / total_area_m2
        for cls, area in class_areas.items()
        if cls in _COMPLEX_OWNERSHIP_CLASSES
    )
    fragmentation_index = min(
        1.0,
        max(
            0.0,
            0.45 * normalized_entropy + 0.35 * hh_density_score + 0.20 * complex_class_share,
        ),
    )

    missing_consent_parcels = [r["parcel_id"] for r in parsed if r["consent_rate_pct"] is None]
    known_area = sum(r["area_m2"] for r in parsed if r["consent_rate_pct"] is not None)
    consent_coverage_pct = round(100.0 * known_area / total_area_m2, 2)

    if missing_consent_parcels:
        holdout_known = [
            r["parcel_id"]
            for r in parsed
            if r["consent_rate_pct"] is not None and r["consent_rate_pct"] < threshold - 1e-9
        ]
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_CONSENT_DATA",
            "missing_inputs": ["consent_rate_pct"],
            "renewal_mode": mode,
            "consent_threshold_pct": round(threshold, 2),
            "parcel_count": len(parsed),
            "total_area_m2": round(total_area_m2, 2),
            "total_households": total_households,
            "households_per_ha": round(households_per_ha, 4),
            "ownership_class_shares": class_shares,
            "shannon_entropy": round(shannon_entropy, 6),
            "normalized_entropy": round(normalized_entropy, 6),
            "fragmentation_index": round(fragmentation_index, 6),
            "weighted_consent_rate_pct": None,
            "household_weighted_consent_rate_pct": None,
            "consent_coverage_pct": consent_coverage_pct,
            "relocation_risk_tier": None,
            "holdout_parcels": holdout_known,
            "missing_consent_parcels": missing_consent_parcels,
        }

    weighted_consent = sum(r["area_m2"] * float(r["consent_rate_pct"]) for r in parsed) / total_area_m2
    hh_weighted_consent = (
        sum(r["household_count"] * float(r["consent_rate_pct"]) for r in parsed) / total_households
        if total_households > 0
        else None
    )
    holdout_parcels = [
        r["parcel_id"]
        for r in parsed
        if float(r["consent_rate_pct"]) < threshold - 1e-9
    ]

    if weighted_consent < threshold - 1e-9:
        status = "blocked"
        reason_code = "CRITICAL_HOLDOUT_RISK"
        risk_tier = "critical_holdout_risk"
    else:
        status = "ok"
        reason_code = "OK"
        if fragmentation_index >= 0.60 or weighted_consent < threshold + 5.0:
            risk_tier = "high"
        elif fragmentation_index >= 0.30 or holdout_parcels:
            risk_tier = "medium"
        else:
            risk_tier = "low"

    return {
        "status": status,
        "reason_code": reason_code,
        "missing_inputs": [],
        "renewal_mode": mode,
        "consent_threshold_pct": round(threshold, 2),
        "parcel_count": len(parsed),
        "total_area_m2": round(total_area_m2, 2),
        "total_households": total_households,
        "households_per_ha": round(households_per_ha, 4),
        "ownership_class_shares": class_shares,
        "shannon_entropy": round(shannon_entropy, 6),
        "normalized_entropy": round(normalized_entropy, 6),
        "fragmentation_index": round(fragmentation_index, 6),
        "weighted_consent_rate_pct": round(weighted_consent, 4),
        "household_weighted_consent_rate_pct": (
            round(hh_weighted_consent, 4) if hh_weighted_consent is not None else None
        ),
        "consent_coverage_pct": consent_coverage_pct,
        "relocation_risk_tier": risk_tier,
        "holdout_parcels": holdout_parcels,
        "missing_consent_parcels": [],
    }


def _default_phasing_weights(horizon_years: int) -> list[float]:
    n = horizon_years + 1
    weights = [0.0] * n
    if horizon_years == 1:
        weights[0] = 1.0
    elif horizon_years == 2:
        weights[0], weights[1] = 0.6, 0.4
    else:
        weights[0], weights[1], weights[2] = 0.4, 0.35, 0.25
    return weights


def _default_absorption_weights(horizon_years: int) -> list[float]:
    n = horizon_years + 1
    weights = [0.0] * n
    if horizon_years == 1:
        weights[1] = 1.0
    elif horizon_years == 2:
        weights[1], weights[2] = 0.4, 0.6
    elif horizon_years == 3:
        weights[2], weights[3] = 0.5, 0.5
    else:
        weights[2], weights[3], weights[4] = 0.35, 0.40, 0.25
    return weights


def _validate_raw_schedule(
    raw: list[float] | tuple[float, ...] | None,
    field: str,
    horizon_years: int | None,
) -> list[float] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) == 0:
        raise ValueError(f"{field} must be a non-empty list of non-negative weights")
    if horizon_years is not None and len(raw) > horizon_years + 1:
        raise ValueError(f"{field} length ({len(raw)}) exceeds horizon_years + 1 ({horizon_years + 1})")
    parsed = [_parse_finite_float(v, f"{field}[{i}]", min_val=0.0) for i, v in enumerate(raw)]
    total = sum(parsed)
    if total <= 0.0:
        raise ValueError(f"{field} must sum to a positive number")
    return [v / total for v in parsed]


def _normalize_schedule(
    raw: list[float] | tuple[float, ...] | None,
    field: str,
    horizon_years: int | None,
    default_fn,
) -> list[float] | None:
    normalized = _validate_raw_schedule(raw, field, horizon_years)
    if horizon_years is None:
        return None
    if normalized is None:
        return default_fn(horizon_years)
    n = horizon_years + 1
    if len(normalized) < n:
        normalized.extend([0.0] * (n - len(normalized)))
    return normalized


def _parse_occupancy_curve(
    raw: list[float] | tuple[float, ...] | None,
) -> list[float] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) == 0:
        raise ValueError("occupancy_curve must be a non-empty list of ratios in [0, 1]")
    return [
        _parse_finite_float(v, f"occupancy_curve[{i}]", min_val=0.0, max_val=1.0)
        for i, v in enumerate(raw)
    ]


def _npv_at_rate(cash_flows: list[float], rate: float) -> float:
    base = 1.0 + rate
    return sum(cf / (base**t) for t, cf in enumerate(cash_flows))


def _pv_weight_sum(weights: list[float], rate: float) -> float:
    base = 1.0 + rate
    return sum(w / (base**t) for t, w in enumerate(weights))


def _opposite_signs(a: float, b: float) -> bool:
    return (a < 0.0) != (b < 0.0)


def _bisect_irr_bracket(
    scaled_cfs: list[float],
    lo: float,
    hi: float,
    f_lo: float,
) -> float:
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        f_mid = _npv_at_rate(scaled_cfs, mid)
        if f_mid == 0.0 or (hi - lo) <= _IRR_TOL:
            return _clean_zero(round(mid * 100.0, 8))
        if _opposite_signs(f_lo, f_mid):
            hi = mid
        else:
            lo = mid
            f_lo = f_mid
    return _clean_zero(round(0.5 * (lo + hi) * 100.0, 8))


def _solve_irr_pct(cash_flows: list[float]) -> float | None:
    """Deterministic scale-invariant bracketed bisection over [-50%, +200%]."""
    scale = max((abs(cf) for cf in cash_flows), default=0.0)
    if scale == 0.0:
        return None

    scaled = [cf / scale for cf in cash_flows]
    f_tol = 1e-12
    has_pos = any(c > f_tol for c in scaled)
    has_neg = any(c < -f_tol for c in scaled)
    if not (has_pos and has_neg):
        return None

    steps = 500
    step = (_IRR_MAX - _IRR_MIN) / steps
    rs = [_IRR_MIN + i * step for i in range(steps)]
    rs.append(_IRR_MAX)
    fs = [_npv_at_rate(scaled, rv) for rv in rs]

    inv_candidates: list[tuple[str, Any]] = []
    other_candidates: list[tuple[str, Any]] = []

    for i, (rv, fv) in enumerate(zip(rs, fs)):
        if abs(fv) <= f_tol:
            if (
                fv != 0.0
                and 0 < i < steps
                and abs(fs[i - 1]) > f_tol
                and abs(fs[i + 1]) > f_tol
                and _opposite_signs(fs[i - 1], fs[i + 1])
            ):
                if fs[i - 1] > 0.0 and fs[i + 1] < 0.0:
                    inv_candidates.append(("bracket", (rs[i - 1], rs[i + 1], fs[i - 1])))
                else:
                    other_candidates.append(("bracket", (rs[i - 1], rs[i + 1], fs[i - 1])))
            else:
                left_pos = i > 0 and fs[i - 1] > f_tol
                right_neg = i < steps and fs[i + 1] < -f_tol
                if left_pos or right_neg:
                    inv_candidates.append(("exact", rv))
                else:
                    other_candidates.append(("exact", rv))
        if i < steps:
            nxt = fs[i + 1]
            if abs(fv) > f_tol and abs(nxt) > f_tol and _opposite_signs(fv, nxt):
                if fv > 0.0 and nxt < 0.0:
                    inv_candidates.append(("bracket", (rv, rs[i + 1], fv)))
                else:
                    other_candidates.append(("bracket", (rv, rs[i + 1], fv)))

    chosen = inv_candidates[0] if inv_candidates else (other_candidates[0] if other_candidates else None)
    if chosen is None:
        return None
    kind, payload = chosen
    if kind == "exact":
        return _clean_zero(round(float(payload) * 100.0, 8))
    lo, hi, f_lo = payload
    return _bisect_irr_bracket(scaled, lo, hi, f_lo)


def _solve_dynamic_payback_years(
    discounted_cfs: list[float],
    cumulative_discounted_cfs: list[float],
) -> float | None:
    """Exact linear interpolation when cumulative discounted CF crosses from < 0 to >= 0."""
    if not cumulative_discounted_cfs:
        return None
    scale = max((abs(c) for c in discounted_cfs), default=0.0)
    tol = 1e-12 * scale
    if cumulative_discounted_cfs[-1] < -tol:
        return None
    if all(c >= -tol for c in cumulative_discounted_cfs):
        return 0.0

    last_neg = -1
    for t, cum in enumerate(cumulative_discounted_cfs):
        if cum < -tol:
            last_neg = t
    if last_neg < 0 or last_neg >= len(discounted_cfs) - 1:
        return None

    dcf_next = discounted_cfs[last_neg + 1]
    if dcf_next <= tol:
        return None
    frac = (-cumulative_discounted_cfs[last_neg]) / dcf_next
    return round(last_neg + min(1.0, max(0.0, frac)), 6)


def _insufficient_proforma_response(
    missing_inputs: list[str],
    *,
    locked_max_far: float | None,
    lock_meta: dict[str, Any],
) -> dict[str, Any]:
    return {
        "status": "insufficient_data",
        "reason_code": "MISSING_PROFORMA_INPUTS",
        "missing_inputs": missing_inputs,
        "current_far": None,
        "total_site_far": None,
        "saleable_gfa_m2": None,
        "capex_breakdown": None,
        "total_capex_cny": None,
        "total_sales_revenue_cny": None,
        "total_operating_noi_cny": None,
        "total_terminal_value_cny": None,
        "total_subsidy_cny": None,
        "total_revenue_cny": None,
        "net_profit_cny": None,
        "static_profit_margin_pct": None,
        "npv_cny": None,
        "irr_pct": None,
        "dynamic_payback_years": None,
        "peak_funding_gap_cny": None,
        "break_even_far": None,
        "locked_max_far": locked_max_far,
        "feasible_under_locked_far": None,
        "needed_subsidy_cny": None,
        "needed_extra_far": None,
        "needed_cost_reduction_pct": None,
        "planning_conditions_meta": lock_meta,
        "cash_flow_table": [],
    }


def solve_renewal_proforma(
    *,
    site_area_m2: float | None = None,
    demolish_gfa_m2: float | None = None,
    retain_renovate_gfa_m2: float | None = None,
    new_build_gfa_m2: float | None = None,
    relocation_cost_per_m2: float | None = None,
    renovation_cost_per_m2: float | None = None,
    new_build_cost_per_m2: float | None = None,
    sale_price_per_m2: float | None = None,
    annual_rent_per_m2: float | None = None,
    discount_rate_pct: float | None = None,
    horizon_years: int | None = None,
    resettlement_return_gfa_m2: float = 0.0,
    public_handover_gfa_m2: float = 0.0,
    self_held_operating_gfa_m2: float = 0.0,
    underground_gfa_m2: float = 0.0,
    underground_cost_per_m2: float | None = None,
    transition_rent_per_m2_yr: float = 0.0,
    transition_years: float = 0.0,
    infra_share_cny: float = 0.0,
    land_premium_cny: float = 0.0,
    debt_ratio_pct: float = 0.0,
    debt_interest_rate_pct: float = 0.0,
    occupancy_curve: list[float] | tuple[float, ...] | None = None,
    opex_ratio_pct: float = 0.0,
    cap_rate_pct: float | None = None,
    government_subsidy_cny: float = 0.0,
    min_target_irr_pct: float | None = None,
    phasing_weights: list[float] | tuple[float, ...] | None = None,
    absorption_weights: list[float] | tuple[float, ...] | None = None,
    locked_max_far: float | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Full-cycle urban renewal financial Pro Forma engine with L6-A locked FAR feedback."""
    # 1. Validate all supplied non-None inputs strictly BEFORE missing-input checks.
    validated_required: dict[str, float | int | None] = {
        "site_area_m2": (
            None
            if site_area_m2 is None
            else _parse_finite_float(site_area_m2, "site_area_m2", min_val=0.0, strict_min=True)
        ),
        "demolish_gfa_m2": (
            None
            if demolish_gfa_m2 is None
            else _parse_finite_float(demolish_gfa_m2, "demolish_gfa_m2", min_val=0.0)
        ),
        "retain_renovate_gfa_m2": (
            None
            if retain_renovate_gfa_m2 is None
            else _parse_finite_float(retain_renovate_gfa_m2, "retain_renovate_gfa_m2", min_val=0.0)
        ),
        "new_build_gfa_m2": (
            None
            if new_build_gfa_m2 is None
            else _parse_finite_float(new_build_gfa_m2, "new_build_gfa_m2", min_val=0.0)
        ),
        "relocation_cost_per_m2": (
            None
            if relocation_cost_per_m2 is None
            else _parse_finite_float(relocation_cost_per_m2, "relocation_cost_per_m2", min_val=0.0)
        ),
        "renovation_cost_per_m2": (
            None
            if renovation_cost_per_m2 is None
            else _parse_finite_float(renovation_cost_per_m2, "renovation_cost_per_m2", min_val=0.0)
        ),
        "new_build_cost_per_m2": (
            None
            if new_build_cost_per_m2 is None
            else _parse_finite_float(new_build_cost_per_m2, "new_build_cost_per_m2", min_val=0.0)
        ),
        "sale_price_per_m2": (
            None
            if sale_price_per_m2 is None
            else _parse_finite_float(sale_price_per_m2, "sale_price_per_m2", min_val=0.0)
        ),
        "annual_rent_per_m2": (
            None
            if annual_rent_per_m2 is None
            else _parse_finite_float(annual_rent_per_m2, "annual_rent_per_m2", min_val=0.0)
        ),
        "discount_rate_pct": (
            None
            if discount_rate_pct is None
            else _parse_finite_float(
                discount_rate_pct,
                "discount_rate_pct",
                min_val=0.0,
                max_val=100.0,
            )
        ),
        "horizon_years": (
            None
            if horizon_years is None
            else _parse_int(horizon_years, "horizon_years", min_val=1, max_val=50)
        ),
    }

    resettle_gfa = _parse_finite_float(resettlement_return_gfa_m2, "resettlement_return_gfa_m2", min_val=0.0)
    handover_gfa = _parse_finite_float(public_handover_gfa_m2, "public_handover_gfa_m2", min_val=0.0)
    self_held_gfa = _parse_finite_float(self_held_operating_gfa_m2, "self_held_operating_gfa_m2", min_val=0.0)
    ug_gfa = _parse_finite_float(underground_gfa_m2, "underground_gfa_m2", min_val=0.0)
    ug_cost = (
        None
        if underground_cost_per_m2 is None
        else _parse_finite_float(underground_cost_per_m2, "underground_cost_per_m2", min_val=0.0)
    )
    trans_rent = _parse_finite_float(transition_rent_per_m2_yr, "transition_rent_per_m2_yr", min_val=0.0)
    trans_yrs = _parse_finite_float(transition_years, "transition_years", min_val=0.0, max_val=20.0)
    infra_cny = _parse_finite_float(infra_share_cny, "infra_share_cny", min_val=0.0)
    land_cny = _parse_finite_float(land_premium_cny, "land_premium_cny", min_val=0.0)
    debt_ratio = _parse_finite_float(debt_ratio_pct, "debt_ratio_pct", min_val=0.0, max_val=100.0)
    debt_rate = _parse_finite_float(debt_interest_rate_pct, "debt_interest_rate_pct", min_val=0.0, max_val=50.0)
    occ_curve = _parse_occupancy_curve(occupancy_curve)
    opex_ratio = _parse_finite_float(opex_ratio_pct, "opex_ratio_pct", min_val=0.0, max_val=100.0)
    cap_rate = (
        None
        if cap_rate_pct is None
        else _parse_finite_float(
            cap_rate_pct,
            "cap_rate_pct",
            min_val=0.0,
            max_val=100.0,
            strict_min=True,
        )
    )
    subsidy_cny = _parse_finite_float(government_subsidy_cny, "government_subsidy_cny", min_val=0.0)
    target_irr = (
        None
        if min_target_irr_pct is None
        else _parse_finite_float(min_target_irr_pct, "min_target_irr_pct", min_val=-50.0, max_val=200.0)
    )
    explicit_locked_far = (
        None
        if locked_max_far is None
        else _parse_finite_float(locked_max_far, "locked_max_far", min_val=0.0, strict_min=True)
    )

    # Validate phasing/absorption weights BEFORE missing-input checks (length check gated on horizon_years)
    horizon_opt = validated_required["horizon_years"]
    horizon_int = horizon_opt if isinstance(horizon_opt, int) else None
    phasing_opt = _normalize_schedule(
        phasing_weights,
        "phasing_weights",
        horizon_int,
        _default_phasing_weights,
    )
    absorption_opt = _normalize_schedule(
        absorption_weights,
        "absorption_weights",
        horizon_int,
        _default_absorption_weights,
    )

    # Resolve L6-A locked planning conditions (strictly read-only)
    caller_cond = {"max_far": explicit_locked_far} if explicit_locked_far is not None else {}
    effective_cond, lock_meta = resolve_effective_planning_conditions(
        project_dir,
        project_id,
        caller_cond,
    )
    resolved_locked_far = (
        float(effective_cond["max_far"])
        if effective_cond.get("max_far") is not None
        else None
    )

    # 2. Strict C3 missing-input check (ZERO fabricated default prices!)
    missing_inputs = [
        key for key in REQUIRED_PROFORMA_INPUTS if validated_required[key] is None
    ]
    if ug_gfa > 0.0 and ug_cost is None:
        missing_inputs.append("underground_cost_per_m2")
    if missing_inputs:
        return _insufficient_proforma_response(
            missing_inputs,
            locked_max_far=resolved_locked_far,
            lock_meta=lock_meta,
        )

    site_area = float(validated_required["site_area_m2"])
    demolish_gfa = float(validated_required["demolish_gfa_m2"])
    renovate_gfa = float(validated_required["retain_renovate_gfa_m2"])
    new_gfa = float(validated_required["new_build_gfa_m2"])
    reloc_cost = float(validated_required["relocation_cost_per_m2"])
    renov_cost = float(validated_required["renovation_cost_per_m2"])
    build_cost = float(validated_required["new_build_cost_per_m2"])
    sale_price = float(validated_required["sale_price_per_m2"])
    annual_rent = float(validated_required["annual_rent_per_m2"])
    disc_pct = float(validated_required["discount_rate_pct"])
    horizon = int(validated_required["horizon_years"])
    ug_unit_cost = 0.0 if ug_cost is None else ug_cost

    assert phasing_opt is not None and absorption_opt is not None
    phasing = phasing_opt
    absorption = absorption_opt
    r = disc_pct / 100.0

    # 3. Exact CapEx & Debt Interest Accounting
    relocation_capex = demolish_gfa * reloc_cost
    transition_rent_capex = resettle_gfa * trans_rent * trans_yrs
    renovation_capex = renovate_gfa * renov_cost
    underground_capex = ug_gfa * ug_unit_cost
    fixed_base_capex = (
        relocation_capex
        + transition_rent_capex
        + renovation_capex
        + underground_capex
        + infra_cny
        + land_cny
    )

    active_capex_years = max(1, sum(1 for w in phasing if w > 0.0))
    cap_interest_factor = max(1.0, 0.5 * active_capex_years)
    debt_multiplier = 1.0 + (debt_ratio / 100.0) * (debt_rate / 100.0) * cap_interest_factor

    # Operating schedule starts the year after final CapEx phasing year (clamped to horizon)
    last_capex_year = max((t for t, w in enumerate(phasing) if w > 0.0), default=0)
    op_start_year = min(horizon, last_capex_year + 1)

    non_saleable_gfa = resettle_gfa + handover_gfa + self_held_gfa

    # Precompute operating NOI & terminal value streams (independent of incremental saleable new_gfa)
    noi_stream = [0.0] * (horizon + 1)
    for t in range(op_start_year, horizon + 1):
        op_idx = t - op_start_year
        occ = occ_curve[min(op_idx, len(occ_curve) - 1)] if occ_curve is not None else 1.0
        noi_stream[t] = self_held_gfa * annual_rent * occ * (1.0 - opex_ratio / 100.0)
    terminal_stream = [0.0] * (horizon + 1)
    if cap_rate is not None and noi_stream[horizon] > 0.0:
        terminal_stream[horizon] = noi_stream[horizon] / (cap_rate / 100.0)

    def _compute_streams(gfa_new: float) -> dict[str, Any]:
        saleable = max(0.0, gfa_new - non_saleable_gfa)
        new_build_capex = gfa_new * build_cost
        base_capex = fixed_base_capex + new_build_capex
        cap_interest = base_capex * (debt_multiplier - 1.0)
        tot_capex = base_capex + cap_interest
        tot_sales = saleable * sale_price

        net_cfs: list[float] = []
        disc_cfs: list[float] = []
        cum_cfs: list[float] = []
        cum_dcfs: list[float] = []
        table: list[dict[str, Any]] = []
        cum_cf = 0.0
        cum_dcf = 0.0
        for t in range(horizon + 1):
            capex_t = tot_capex * phasing[t]
            sales_t = tot_sales * absorption[t]
            noi_t = noi_stream[t]
            term_t = terminal_stream[t]
            sub_t = subsidy_cny if t == 0 else 0.0
            net_t = sales_t + noi_t + term_t + sub_t - capex_t
            dcf_t = net_t / ((1.0 + r) ** t)
            cum_cf += net_t
            cum_dcf += dcf_t
            net_cfs.append(net_t)
            disc_cfs.append(dcf_t)
            cum_cfs.append(cum_cf)
            cum_dcfs.append(cum_dcf)
            table.append({
                "year": t,
                "capex_cny": round(capex_t, 2),
                "sales_revenue_cny": round(sales_t, 2),
                "operating_noi_cny": round(noi_t, 2),
                "terminal_value_cny": round(term_t, 2),
                "subsidy_cny": round(sub_t, 2),
                "net_cf_cny": round(net_t, 2),
                "discounted_cf_cny": round(dcf_t, 2),
                "cumulative_cf_cny": round(cum_cf, 2),
                "cumulative_discounted_cf_cny": round(cum_dcf, 2),
            })

        return {
            "saleable_gfa_m2": saleable,
            "new_build_capex_cny": new_build_capex,
            "capitalized_interest_cny": cap_interest,
            "total_capex_cny": tot_capex,
            "total_sales_revenue_cny": tot_sales,
            "total_operating_noi_cny": sum(noi_stream),
            "total_terminal_value_cny": terminal_stream[horizon],
            "total_revenue_cny": tot_sales + sum(noi_stream) + terminal_stream[horizon] + subsidy_cny,
            "net_cfs": net_cfs,
            "disc_cfs": disc_cfs,
            "cum_cfs": cum_cfs,
            "cum_dcfs": cum_dcfs,
            "npv_cny": cum_dcf,
            "table": table,
        }

    calc = _compute_streams(new_gfa)
    total_capex = calc["total_capex_cny"]
    total_revenue = calc["total_revenue_cny"]
    net_profit = total_revenue - total_capex
    static_margin = (net_profit / total_capex * 100.0) if total_capex > 0.0 else None
    npv_cny = calc["npv_cny"]
    irr_pct = _solve_irr_pct(calc["net_cfs"])
    payback = _solve_dynamic_payback_years(calc["disc_cfs"], calc["cum_dcfs"])
    peak_gap = min(calc["cum_cfs"])

    # 4. Exact Closed-Form Break-Even Total Site FAR (includes retain_renovate_gfa_m2)
    pv_capex_factor = _pv_weight_sum(phasing, r)
    pv_sales_factor = _pv_weight_sum(absorption, r)
    c_pv_per_m2 = build_cost * debt_multiplier * pv_capex_factor
    s_pv_per_m2 = sale_price * pv_sales_factor
    marginal_pv_per_m2 = s_pv_per_m2 - c_pv_per_m2
    g_min_calc = _compute_streams(non_saleable_gfa)

    if marginal_pv_per_m2 <= 1e-9:
        break_even_far: float | None = None
    else:
        npv_at_g_min = g_min_calc["npv_cny"]
        if npv_at_g_min <= 0.0:
            g_star = non_saleable_gfa + (-npv_at_g_min) / marginal_pv_per_m2
            break_even_far = round((g_star + renovate_gfa) / site_area, 10)
        else:
            break_even_far = round(renovate_gfa / site_area, 10)

    current_far = new_gfa / site_area
    total_site_far = (new_gfa + renovate_gfa) / site_area

    net_cfs = calc["net_cfs"]
    cf_scale = max((abs(cf) for cf in net_cfs), default=0.0)
    npv_tol = 1e-12 * cf_scale

    if resolved_locked_far is None:
        feasible_under_locked_far: bool | None = None
    elif break_even_far is not None:
        feasible_under_locked_far = bool(break_even_far <= resolved_locked_far + 1e-6)
    elif npv_cny >= -npv_tol:
        feasible_under_locked_far = bool(total_site_far <= resolved_locked_far + 1e-6)
    else:
        feasible_under_locked_far = False

    # 5. Status & Actionable Levers
    if target_irr is None:
        irr_ok = True
        npv_at_target = 0.0
    else:
        npv_at_target = _npv_at_rate(net_cfs, target_irr / 100.0)
        npv_at_irr_max = _npv_at_rate(net_cfs, _IRR_MAX)
        all_nonneg_pos = (
            cf_scale > 0.0
            and min(net_cfs) >= -npv_tol
            and max(net_cfs) > npv_tol
        )
        if all_nonneg_pos:
            irr_ok = True
        elif irr_pct is not None:
            irr_ok = (irr_pct >= target_irr - 1e-9) or (
                npv_at_target >= -npv_tol and npv_at_irr_max > npv_tol
            )
        else:
            irr_ok = (
                cf_scale > 0.0
                and npv_at_target >= -npv_tol
                and npv_at_irr_max > npv_tol
            )

    if npv_cny >= -npv_tol and irr_ok:
        status = "ok"
        reason_code = "OK"
        needed_subsidy = 0.0
        needed_cost_reduction_pct: float | None = 0.0
        needed_extra_far: float | None = 0.0
    else:
        status = "blocked"
        reason_code = "FINANCIAL_DEFICIT_UNBALANCED"
        deficit_disc = max(0.0, -npv_cny)
        deficit_target = max(0.0, -npv_at_target) if target_irr is not None else 0.0
        raw_subsidy = max(deficit_disc, deficit_target)
        needed_subsidy = math.ceil(raw_subsidy * 100.0) / 100.0 if raw_subsidy > 0.0 else 0.0

        pct_candidates: list[float] = []
        if deficit_disc > 0.0:
            pv_capex_disc = total_capex * pv_capex_factor
            if pv_capex_disc > 0.0:
                pct_candidates.append((deficit_disc / pv_capex_disc) * 100.0)
        if target_irr is not None and deficit_target > 0.0:
            pv_capex_target = total_capex * _pv_weight_sum(phasing, target_irr / 100.0)
            if pv_capex_target > 0.0:
                pct_candidates.append((deficit_target / pv_capex_target) * 100.0)
        if pct_candidates:
            raw_pct = max(pct_candidates)
            if raw_pct <= 100.0 + 1e-9:
                needed_cost_reduction_pct = min(
                    100.0,
                    math.ceil(raw_pct * 100.0 - 1e-9) / 100.0,
                )
            else:
                needed_cost_reduction_pct = None
        else:
            needed_cost_reduction_pct = None

        shortfall_rates: list[float] = []
        if deficit_disc > 0.0:
            shortfall_rates.append(r)
        if target_irr is not None and deficit_target > 0.0:
            shortfall_rates.append(target_irr / 100.0)

        extra_far_candidates: list[float] = []
        extra_far_impossible = False
        g_min_net_cfs = g_min_calc["net_cfs"]
        for rate_val in shortfall_rates:
            m_pv_rate = (
                sale_price * _pv_weight_sum(absorption, rate_val)
                - build_cost * debt_multiplier * _pv_weight_sum(phasing, rate_val)
            )
            if m_pv_rate <= 1e-9:
                extra_far_impossible = True
                break
            npv_g_min_rate = _npv_at_rate(g_min_net_cfs, rate_val)
            g_req = (
                non_saleable_gfa + (-npv_g_min_rate) / m_pv_rate
                if npv_g_min_rate <= 0.0
                else 0.0
            )
            extra_far_candidates.append(max(0.0, (g_req - new_gfa) / site_area))

        if extra_far_impossible or not extra_far_candidates:
            needed_extra_far = None
        else:
            raw_extra = max(extra_far_candidates)
            needed_extra_far = (
                math.ceil(raw_extra * 1_000_000.0 - 1e-9) / 1_000_000.0
                if raw_extra > 0.0
                else 0.0
            )

    return {
        "status": status,
        "reason_code": reason_code,
        "missing_inputs": [],
        "current_far": round(current_far, 6),
        "total_site_far": round(total_site_far, 6),
        "saleable_gfa_m2": round(calc["saleable_gfa_m2"], 2),
        "capex_breakdown": {
            "relocation_capex_cny": round(relocation_capex, 2),
            "transition_rent_capex_cny": round(transition_rent_capex, 2),
            "renovation_capex_cny": round(renovation_capex, 2),
            "new_build_capex_cny": round(calc["new_build_capex_cny"], 2),
            "underground_capex_cny": round(underground_capex, 2),
            "infra_share_cny": round(infra_cny, 2),
            "land_premium_cny": round(land_cny, 2),
            "capitalized_interest_cny": round(calc["capitalized_interest_cny"], 2),
        },
        "total_capex_cny": round(total_capex, 2),
        "total_sales_revenue_cny": round(calc["total_sales_revenue_cny"], 2),
        "total_operating_noi_cny": round(calc["total_operating_noi_cny"], 2),
        "total_terminal_value_cny": round(calc["total_terminal_value_cny"], 2),
        "total_subsidy_cny": round(subsidy_cny, 2),
        "total_revenue_cny": round(total_revenue, 2),
        "net_profit_cny": _clean_zero(round(net_profit, 2)),
        "static_profit_margin_pct": (
            _clean_zero(round(static_margin, 4)) if static_margin is not None else None
        ),
        "npv_cny": _clean_zero(round(npv_cny, 2)),
        "irr_pct": irr_pct,
        "dynamic_payback_years": payback,
        "peak_funding_gap_cny": _clean_zero(round(peak_gap, 2)),
        "break_even_far": break_even_far,
        "locked_max_far": resolved_locked_far,
        "feasible_under_locked_far": feasible_under_locked_far,
        "needed_subsidy_cny": needed_subsidy,
        "needed_extra_far": needed_extra_far,
        "needed_cost_reduction_pct": needed_cost_reduction_pct,
        "planning_conditions_meta": lock_meta,
        "cash_flow_table": calc["table"],
    }


class RenewalProFormaStore:
    """Persistent store for renewal Pro Forma models in `<project_dir>/harness-proposals.duckdb`."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "model_id": row[1],
            "title": row[2],
            "status": row[3],
            "reason_code": row[4],
            "inputs": _safe_json_dict(row[5]),
            "result": _safe_json_dict(row[6]),
            "model_digest": row[7],
            "created_by": row[8],
            "note": row[9],
            "created_at": row[10],
        }

    def save_model(
        self,
        *,
        title: str,
        inputs: dict[str, Any],
        result: dict[str, Any],
        created_by: str = "human_ui",
        note: str | None = None,
        model_id: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(title, str) or not title.strip():
            raise StoreError("INVALID_MODEL_TITLE")
        if not isinstance(inputs, dict):
            raise StoreError("INVALID_MODEL_INPUTS")
        if not isinstance(result, dict):
            raise StoreError("INVALID_MODEL_RESULT")
        if not isinstance(overwrite, bool):
            raise StoreError("INVALID_OVERWRITE_FLAG")
        actor = _clean_actor(created_by, "INVALID_CREATED_BY")
        clean_title = title.strip()[:120]
        clean_note = _clean_opt_text(note, 500)
        mid = (
            _check_ref(model_id, "INVALID_MODEL_ID")
            if model_id is not None
            else f"pf_{uuid4().hex[:12]}"
        )

        status = str(result.get("status") or "unknown")[:40]
        reason_code = str(result.get("reason_code") or "UNKNOWN")[:64]
        inputs_json = _encode(inputs)
        result_json = _encode(result)
        model_digest = _digest({"inputs": inputs, "result": result})
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_renewal_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    if not overwrite:
                        exists = db.execute(
                            "SELECT 1 FROM renewal_proforma_models WHERE project_id = ? AND model_id = ?",
                            [self.project_id, mid],
                        ).fetchone()
                        if exists is not None:
                            raise StoreError("DUPLICATE_MODEL_ID", 409)
                        db.execute(
                            """
                            INSERT INTO renewal_proforma_models(
                                project_id, model_id, title, status, reason_code,
                                inputs_json, result_json, model_digest, created_by,
                                note, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                self.project_id,
                                mid,
                                clean_title,
                                status,
                                reason_code,
                                inputs_json,
                                result_json,
                                model_digest,
                                actor,
                                clean_note,
                                now,
                            ],
                        )
                    else:
                        db.execute(
                            """
                            INSERT INTO renewal_proforma_models(
                                project_id, model_id, title, status, reason_code,
                                inputs_json, result_json, model_digest, created_by,
                                note, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT (project_id, model_id) DO UPDATE SET
                                title = excluded.title,
                                status = excluded.status,
                                reason_code = excluded.reason_code,
                                inputs_json = excluded.inputs_json,
                                result_json = excluded.result_json,
                                model_digest = excluded.model_digest,
                                created_by = excluded.created_by,
                                note = excluded.note,
                                created_at = excluded.created_at
                            """,
                            [
                                self.project_id,
                                mid,
                                clean_title,
                                status,
                                reason_code,
                                inputs_json,
                                result_json,
                                model_digest,
                                actor,
                                clean_note,
                                now,
                            ],
                        )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
        return {
            "project_id": self.project_id,
            "model_id": mid,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "inputs": json.loads(inputs_json),
            "result": json.loads(result_json),
            "model_digest": model_digest,
            "created_by": actor,
            "note": clean_note,
            "created_at": now,
        }

    def list_models(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Strictly read-only query; never runs DDL or mutates `harness-proposals.duckdb`."""
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "renewal_proforma_models"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, model_id, title, status, reason_code,
                           inputs_json, result_json, model_digest, created_by,
                           note, created_at
                    FROM renewal_proforma_models
                    WHERE project_id = ?
                    ORDER BY created_at ASC, model_id ASC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_dict(r) for r in rows]

    def get_model(self, model_id: str) -> dict[str, Any] | None:
        """Strictly read-only single-model lookup."""
        mid = _check_ref(model_id, "INVALID_MODEL_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "renewal_proforma_models"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, model_id, title, status, reason_code,
                           inputs_json, result_json, model_digest, created_by,
                           note, created_at
                    FROM renewal_proforma_models
                    WHERE project_id = ? AND model_id = ?
                    """,
                    [self.project_id, mid],
                ).fetchone()
                return None if row is None else self._row_to_dict(row)
