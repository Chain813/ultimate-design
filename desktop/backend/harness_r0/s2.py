"""Read-only street screening. R800 describes integration, not observed traffic."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from math import ceil, fsum, isfinite

from shapely.errors import GEOSException
from shapely.geometry import shape

from . import spatial
from .contracts import digest
from .s1 import _fc, _read_scope, _refs

# Teaching parameters, not regulatory thresholds. No network, database or model I/O.
_DEFAULTS = {"max_distance_m": 20, "top_pct": 20, "low_gvi_pct": 15, "max_results": 3}
_SURVEY = {
    "MISSING_R800": "核实现状街段来源并重新计算 R800 整合度。",
    "NO_MATCHED_SAMPLES": "沿街段补采同一时期的绿视率样点，避免在交叉口混配。",
    "PRIORITY_CHECK": "现场核对步行环境、时段和绿视遮挡；另行实测人流。",
}
_NOTICE = ("R800 是街段整合度，并非实测人流。绿视率是已匹配样点的算术均值，不等于绿地率。"
           "筛查阈值仅供教学；未采样不记为 0%，结论需踏勘。")


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _params(args):
    if args is None:
        args = {}
    if type(args) is not dict or set(args) - set(_DEFAULTS):
        return None
    p = {**_DEFAULTS, **args}
    if (not all(_number(v) for v in p.values()) or not 0 < p["top_pct"] <= 100
            or not 0 <= p["low_gvi_pct"] <= 100 or not 0 < p["max_distance_m"] <= 100
            or type(p["max_results"]) is not int or not 1 <= p["max_results"] <= 100):
        return None
    return p


def _measured(props, key):
    value = props.get(key)
    # The syntax solver emits 0 for undefined integration (e.g. <3 streets).
    # Screen it as unmeasured, consistent with the map. A measured 0% GVI is valid.
    if (not _number(value) or value < 0 or (key == "r800" and value == 0)
            or (key == "gvi_pct" and value > 100)
            or props.get("verified") is not True or not _refs(props)):
        return None
    return value


def _gather(catalog, boundary):
    roads, points, excluded = [], [], []
    area = shape(boundary)
    for ref, feature in catalog.items():
        props = feature["properties"]
        kind = props.get("kind")
        if kind not in ("road", "gvi"):
            continue
        geom = feature.get("geometry")
        try:
            g = shape(geom)
            if g.is_empty or not g.is_valid:
                raise ValueError
            if kind == "road":
                if g.geom_type not in {"LineString", "MultiLineString"}:
                    raise ValueError
                if g.intersects(area) and g.intersection(area).length > 0:
                    # Retain unmapped R800 streets as join candidates: otherwise their
                    # samples would silently migrate to a neighbouring measured street.
                    roads.append({"road_ref": ref, "geometry": geom})
            elif g.geom_type != "Point":
                raise ValueError
            elif not area.covers(g):
                excluded.append({"point_ref": ref, "reason_code": "outside_scope"})
            elif _measured(props, "gvi_pct") is None:
                excluded.append({"point_ref": ref, "reason_code": "invalid_or_unverified_sample"})
            else:
                points.append({"point_ref": ref, "geometry": geom})
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, GEOSException):
            if kind == "road":
                # Never silently reassign samples when the intended street is corrupt.
                return None, None, None
            excluded.append({"point_ref": ref, "reason_code": "invalid_geometry"})
    return roads, points, excluded


def _summary(road, samples, catalog):
    ref = road["road_ref"]
    source = catalog[ref]["properties"]
    r800 = _measured(source, "r800")
    samples = sorted(samples, key=lambda s: s["point_ref"])
    values, evidence = [], set(_refs(source))
    for m in samples:
        sample = catalog[m["point_ref"]]["properties"]
        evidence.update(_refs(sample))
        values.append(sample["gvi_pct"])
    mean = fsum(values) / len(values) if values else None
    reason = "MISSING_R800" if r800 is None else "NO_MATCHED_SAMPLES" if not values else "OK"
    return {"feature_ref": ref, "kind": "road", "op": "diagnose", "priority": False,
            "status": "ok" if reason == "OK" else "insufficient_data", "reason_code": reason,
            "r800": r800, "gvi_pct": mean, "sample_count": len(values),
            "sample_refs": [m["point_ref"] for m in samples], "evidence_refs": sorted(evidence)}


def run_diagnostic(run, scope, job_args=None):
    """Apply a deterministic selection rule on a local, confirmed diagnostic scope.

    Percentile cutoff includes ties; the cap is applied *after* screening and
    sorted by descending R800, ascending mean GVI, then immutable road ID.
    """
    catalog, error = _read_scope(run, scope, "street_diagnosis")
    if error:
        return error
    params = _params(job_args)
    if not params:
        return run.receipt("blocked", "INVALID_SCREEN_PARAMETERS")
    roads, points, excluded = _gather(catalog, scope["boundary"])
    if not roads:
        return run.receipt("insufficient_data", "INVALID_ROAD_GEOMETRY" if roads is None else "NO_ROADS")
    joined = spatial.spatial_join_nearest(points, roads, scope["crs"], params["max_distance_m"])
    if joined["status"] != "ok" and joined["reason_code"] != "no_matches":
        return run.receipt("insufficient_data", joined["reason_code"].upper())
    excluded.extend(joined["excluded"])
    by_road = defaultdict(list)
    for m in joined["matched"]:
        by_road[m["road_ref"]].append(m)
    rows = [_summary(r, by_road[r["road_ref"]], catalog) for r in roads]
    valid = sorted((s["r800"] for s in rows if s["r800"] is not None), reverse=True)
    cutoff = valid[ceil(len(valid) * params["top_pct"] / 100) - 1] if valid else None
    ranked = sorted((r for r in rows if r["status"] == "ok" and r["r800"] >= cutoff
                     and r["gvi_pct"] < params["low_gvi_pct"]),
                    key=lambda r: (-r["r800"], r["gvi_pct"], r["feature_ref"]))
    issues = ranked[:params["max_results"]]
    for rank, row in enumerate(issues, 1):
        row.update(priority=True, rank=rank, reason_code="PRIORITY_CHECK")
    unknown = [r for r in rows if r["status"] != "ok"]
    surveys = [{"feature_ref": row["feature_ref"], "reason_code": row["reason_code"],
                "evidence_refs": row["evidence_refs"], "next_action": _SURVEY[row["reason_code"]]}
               for row in issues + unknown]
    features = [{"type": "Feature", "id": r["feature_ref"], "properties": r,
                 "geometry": deepcopy(catalog[r["feature_ref"]]["geometry"])} for r in rows]
    total = len(joined["matched"]) + len(excluded)
    coverage = {"total": total, "matched": len(joined["matched"]), "excluded": len(excluded)}
    metrics = {"road_count": len(rows), "matched_count": coverage["matched"],
               "sample_count": total, "unknown_count": len(unknown), "issue_count": len(issues),
               "eligible_count": len(ranked), "coverage": coverage, "r800_cutoff": cutoff,
               "measured_road_count": len(rows) - len(unknown), "survey_count": len(surveys),
               "parameters": params, "analysis_crs": joined["analysis_crs"],
               "tolerance_m": spatial.TOLERANCE_M, "operator_rev": spatial.SPATIAL_REV,
               "notice": _NOTICE}
    status, code = "ok", "OK"
    if len(unknown) == len(rows):
        status, code = "insufficient_data", "MISSING_R800" if not valid else "NO_MATCHED_SAMPLES"
    return run.receipt(
        status, code, artifact_ref="issues_" + digest([run.snapshot_ref, params, features, excluded])[:20],
        evidence_refs=sorted({e for r in rows for e in r["evidence_refs"]}),
        metrics=metrics, survey_items=surveys, action_receipts=[], features=_fc(features),
        issues=[i["feature_ref"] for i in issues], excluded_samples=excluded,
        sample_matches=joined["matched"], notice=_NOTICE, artifact_type="issue_list",
    )
