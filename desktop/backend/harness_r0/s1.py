"""S1: side-effect-free object actions on a frozen renewal scope.

The model proposes references, never geometries. Only the caller can persist a
human-confirmed *composite*. In particular, an A/B receipt is not an approval.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from math import isfinite

from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import transform

from . import spatial
from .contracts import ContractError, digest, validate_proposal

_ALLOWED = {
    "repair": {"building"},
    "reuse": {"building"},
    "open_existing_gate": {"gate"},
    "connect": {"corridor"},
    "organize_courtyard": {"courtyard"},
    "discuss_removal": {"building"},
    "needs_verification": {"building", "gate", "courtyard", "corridor", "road"},
}
_NOTES = {"discuss_removal", "needs_verification"}
_GEOM = {
    "building": {"Polygon", "MultiPolygon"},
    "road": {"LineString", "MultiLineString"},
    "gate": {"Point"},
    "courtyard": {"Polygon", "MultiPolygon"},
    "corridor": {"Polygon", "MultiPolygon"},
}
_SURVEY = {
    "ACCESS_UNVERIFIED": "核实入口、通行权、开放时段和整条路径，附现场证据。",
    "PROTECTION_UNVERIFIED": "核实建筑来源、保护名录与权属资料，不能据此拆除。",
    "ANCHOR_UNVERIFIED": "在图上复核锚点位置和资料有效期，附记录。",
    "WALK_NETWORK_MISSING": "补充经核实的步行边、起终点、通行时段与障碍。",
    "DISCUSSION_ONLY": "仅讨论：请记录保护、权属、结构和腾退条件，不能据此审批。",
    "VERIFY_ON_SITE": "现场复核对象和要解决的问题，登记证据来源。",
}


def demo_scope() -> dict:
    """Explicit synthetic market only. Design in metres, display in WGS84.

    A detour around a 100 m by 30 m block is 160 m. The proposed central
    passage would take 100 m; the northern passage would take 130 m. Neither
    proposal alters the measured current-day network. West gate is unknown.
    """
    to_map = Transformer.from_crs("EPSG:32651", "EPSG:4326", always_xy=True)
    def geo(geom):
        return mapping(transform(to_map.transform, transform(
            lambda x, y: (x + 684000, y + 4854000), geom
        )))

    features, evidence = [], {}

    def add(ref, kind, geom, *, verified=True, locked=False, **attrs):
        refs = ["ev_" + ref]
        props = dict(feature_ref=ref, kind=kind, evidence_refs=refs,
                     verified=verified, locked=locked, source_dataset_ref="synthetic_market_v1",
                     source_feature_ref=ref, business_id=True, **attrs)
        features.append(dict(type="Feature", properties=props, geometry=geo(geom)))
        key = {"gate": "gate_access", "building": "protection_status", "road": "syntax_coverage",
               "gvi": "gvi_coverage", "courtyard": "courtyard_access"}.get(kind, "corridor_permission")
        evidence[ref] = {key: dict(authorized=True, verified=verified, evidence_refs=refs,
                                  access="open" if verified else "unknown")}

    points = {"gate_01": (20, 50), "gate_02": (120, 50), "gate_03": (20, 65),
              "gate_04": (120, 65), "gate_05": (8, 50), "turn_1": (20, 20), "turn_2": (120, 20)}
    for ref, coord in points.items():
        if ref.startswith("gate_"):
            add(ref, "gate", Point(coord), verified=ref != "gate_05",
                open_conditions="always" if ref != "gate_05" else None)
    add("bldg_01", "building", box(40, 75, 110, 95), locked=True, protected=True)
    add("bldg_02", "building", box(60, 29, 105, 41), protected=False)
    add("area_03", "corridor", box(17, 46, 123, 54), open_conditions="always")
    add("area_05", "corridor", box(17, 61, 123, 69), open_conditions="always")
    add("area_06", "corridor", box(5, 46, 23, 54), verified=False)
    add("court_04", "courtyard", box(30, 44, 55, 56))
    # Two of ten streets are in the upper quintile, one lacks a sample.
    for index in range(10):
        y = 105 + index * 8
        add(f"road_{index:02}", "road", LineString([(12, y), (128, y)]), r800=10 - index)
        if index != 1:
            add(f"gvi_{index:02}", "gvi", Point(70, y + 1), gvi_pct=8.0 if index == 0 else 20.0)
    add("gvi_extra", "gvi", Point(95, 106), gvi_pct=12.0)
    nodes = [dict(node_ref=ref, level=0, geometry=geo(Point(coord))) for ref, coord in points.items()]
    pairs = [("gate_01", "turn_1"), ("turn_1", "turn_2"), ("turn_2", "gate_02"),
             ("gate_01", "gate_03"), ("gate_02", "gate_04")]
    edges = [dict(edge_ref=f"e{i}", from_ref=a, to_ref=b, level=0,
                  geometry=geo(LineString([points[a], points[b]])), bidirectional=True,
                  access_status="verified", open_conditions="always", evidence_refs=[f"ev_walk_{i}"])
             for i, (a, b) in enumerate(pairs)]
    return {
        "scope_ref": "scope_01", "source": "synthetic_market_v1", "confirmed": True,
        "crs": "EPSG:4326", "boundary": geo(box(0, 0, 140, 190)),
        "features": _fc(features), "evidence": evidence,
        "walk_network": {"crs": "EPSG:4326", "nodes": nodes, "edges": edges, "barriers": []},
        "walk_request": {"start_ref": "gate_01", "end_ref": "gate_02", "time": "09:00"},
    }


def demo_proposal() -> dict:
    """Synthetic A2 and B1 clash only after mixing. No real project fallback."""
    return {
        "scope_ref": "scope_01", "mode": "full_proposal",
        "variants": [
            {"label": "保留优先", "actions": [
                {"op": "open_existing_gate", "feature_ref": "gate_01", "evidence_refs": ["ev_gate_01"]},
                {"op": "connect", "start_ref": "gate_01", "end_ref": "gate_02",
                 "corridor_ref": "area_03", "width_m": 2.5},
            ]},
            {"label": "改造强化", "actions": [
                {"op": "organize_courtyard", "feature_ref": "court_04", "evidence_refs": ["ev_court_04"]},
                {"op": "connect", "start_ref": "gate_03", "end_ref": "gate_04",
                 "corridor_ref": "area_05", "width_m": 2.5},
            ]},
        ],
    }


def _fc(features):
    return {"type": "FeatureCollection", "features": features}



def _refs(props):
    return [v for v in props.get("evidence_refs", []) if isinstance(v, str) and v]


def _read_scope(run, scope, skill_id="renewal_variants"):
    """Resolve local records only, never user-supplied GeoJSON in actions."""
    if not run.can_preview:
        return None, run.receipt("blocked", "PREVIEW_DENIED")
    if run.skill_id != skill_id:
        return None, run.receipt("blocked", "WRONG_SKILL")
    if not isinstance(scope, dict) or scope.get("scope_ref") != run.scope_ref:
        return None, run.receipt("stale", "SCOPE_MISMATCH")
    if scope.get("confirmed") is not True or not scope.get("boundary"):
        return None, run.receipt("insufficient_data", "BOUNDARY_UNCONFIRMED")
    if not scope.get("crs"):
        return None, run.receipt("insufficient_data", "MISSING_CRS")
    if scope.get("offset_suspected") or scope.get("stale"):
        return None, run.receipt("stale", "SOURCE_MISMATCH")
    try:
        current_digest = digest(scope)
    except ContractError:
        return None, run.receipt("insufficient_data", "INVALID_FEATURE_GEOMETRY")
    if run.versions.get("scope_digest", current_digest) != current_digest:
        run.invalidate()
        return None, run.receipt("stale", "SOURCE_MISMATCH")
    checked = spatial.validate_geometry(scope["boundary"], scope["boundary"], [], scope["crs"])
    if checked["status"] != "ok":
        return None, run.receipt(checked["status"], "INVALID_BOUNDARY_OR_CRS")
    records = {}
    collection = scope.get("features") or {}
    if (not isinstance(collection, dict) or collection.get("type") != "FeatureCollection"
            or not isinstance(collection.get("features"), list) or not collection["features"]):
        return None, run.receipt("insufficient_data", "EMPTY_FEATURES")
    for f in collection["features"]:
        if not isinstance(f, dict) or not isinstance(f.get("properties"), dict):
            return None, run.receipt("insufficient_data", "INVALID_FEATURE")
        props = f["properties"]
        ref = props.get("feature_ref")
        if not isinstance(ref, str) or not ref or ref in records:
            return None, run.receipt("blocked", "INVALID_OR_DUPLICATE_REF")
        if ref not in run.feature_refs:
            return None, run.receipt("stale", "SOURCE_MISMATCH")
        if not set(_refs(props)).issubset(run.evidence_refs):
            return None, run.receipt("blocked", "EVIDENCE_DENIED")
        records[ref] = f
    if set(records) != run.feature_refs:
        return None, run.receipt("stale", "SOURCE_MISMATCH")
    if skill_id == "renewal_variants" and scope.get("walk_network"):
        edges = scope["walk_network"].get("edges") or []
        if any(not isinstance(edge, dict) or not set(_refs(edge)).issubset(run.evidence_refs) for edge in edges):
            return None, run.receipt("blocked", "EVIDENCE_DENIED")
    return records, None


def stable_uid(layer_id, source_dataset_ref, source_feature_ref, geometry, crs, *, unique, business_id):
    """Candidate for exact same-source matches only. Never inherit a FID/row number.

    Host supplies a trusted business key and has to prove its uniqueness. No
    tolerance snapping or nearest-name match: split/merged/changed geometries
    get a different fingerprint. Persist the UID together with the snapshot.
    """
    keys = (layer_id, source_dataset_ref, source_feature_ref)
    if not (unique is True and business_id is True and all(isinstance(k, str) and k.strip() for k in keys)):
        return None
    if not crs or not isinstance(geometry, dict):
        return None
    try:
        g = shape(geometry)
        if g.is_empty or not g.is_valid:
            return None
        payload = [*keys, CRS.from_user_input(crs).to_string(), g.normalize().wkb_hex, "exact-v1"]
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, CRSError, GEOSException):
        return None
    return "uid_" + digest(payload)[:32]


def _bind_sources(catalog, scope, snapshot_ref):
    """Retain stable matches only when identity and geometry agree.

    Other objects remain addressable *only* in this snapshot; never silently
    rebind them on a later import, even where the same row ID reappears.
    """
    def identity(props):
        return (props.get("layer_id") or props.get("kind"), props.get("source_dataset_ref"),
                props.get("source_feature_ref"))

    counts = Counter(identity(f["properties"]) for f in catalog.values())
    bound = {}
    for key, f in catalog.items():
        props = f["properties"]
        source = identity(props)
        uid = stable_uid(*source, f.get("geometry"), scope["crs"], unique=counts[source] == 1,
                         business_id=props.get("business_id") is True)
        bound[key] = {**f, "properties": {
            **props, "stable_uid": uid,
            "anchor_ref": uid or "anchor_" + digest([snapshot_ref, key, f.get("geometry")])[:24],
            "identity_status": "exact" if uid else "snapshot_only",
        }}
    return bound


def _survey(ref, reason, evidence):
    return {"feature_ref": ref, "reason_code": reason, "evidence_refs": list(evidence),
            "next_action": _SURVEY.get(reason, "核实对象几何、限制条件、来源和记录有效期。")}


def _rollup(rows):
    for status in ("stale", "blocked", "insufficient_data"):
        for row in rows:
            if row["status"] == status:
                return status, row["reason_code"]
    return "ok", "OK"


def _action_ref(action):
    return action.get("feature_ref") or action.get("corridor_ref")


def _access_status(scope, ref, props):
    """Apply explicit denials before missing-evidence rules, in local time."""
    key = {"gate": "gate_access", "corridor": "corridor_permission", "courtyard": "courtyard_access"}[props["kind"]]
    record = (scope.get("evidence") or {}).get(ref, {}).get(key, {})
    denied = {"closed", "forbidden", "private"}
    if record.get("access") in denied or props.get("access") in denied:
        return "blocked", "ACCESS_CLOSED"
    request = scope.get("walk_request") or {}
    hours = props.get("open_conditions")
    if props["kind"] == "courtyard" and hours is None:
        # A concept-area estimate is not a statement about opening hours.
        hours = "always"
    admitted = True if hours == "always" else spatial.is_open_at(hours, request.get("time"))
    if admitted is False:
        return "blocked", "ACCESS_CLOSED"
    if (admitted is not True or record.get("authorized") is not True or record.get("verified") is not True
            or record.get("expired") or record.get("stale")
            or not set(_refs(record)).intersection(_refs(props))
            or record.get("access") != "open" or props.get("verified") is not True):
        return "insufficient_data", "ACCESS_UNVERIFIED"
    return "ok", "OK"


def _compile(scope, catalog, action, action_ref, variant, origin):
    op, ref = action["op"], _action_ref(action)
    target = catalog[ref]
    p = target["properties"]
    refs = [ref]
    if op == "connect":
        refs += [action["start_ref"], action["end_ref"]]
    provenance = sorted({ev for r in refs for ev in _refs(catalog[r]["properties"])})
    row = dict(id=action_ref, action_ref=action_ref, feature_ref=ref, op=op, kind=p.get("kind"),
               origin=origin, variant=variant, action=deepcopy(action), evidence_refs=provenance,
               source_refs=refs, stable_uid=p.get("stable_uid"), anchor_ref=p["anchor_ref"],
               identity_status=p["identity_status"], status="ok", reason_code="OK")
    geom, footprint = target.get("geometry"), None

    def stop(status, code):
        row.update(status=status, reason_code=code)
        return row, geom, footprint

    if p.get("kind") not in _ALLOWED.get(op, ()):
        return stop("blocked", "WRONG_ACTION_TARGET")
    if not set(action.get("evidence_refs", [])).issubset(provenance):
        return stop("blocked", "EVIDENCE_OBJECT_MISMATCH")
    for key in refs:
        obj = catalog[key]
        props = obj["properties"]
        # A survey note on a straddling building is not a spatial intervention.
        # Keep the authoritative footprint intact; never grant editing rights.
        boundary_note = (op == "needs_verification" and props.get("kind") == "building"
                         and props.get("crosses_boundary") is True and props.get("locked") is True)
        if ((props.get("locked") and not boundary_note) or props.get("protected")
                or props.get("protection_status") == "protected"):
            return stop("blocked", "LOCKED_OR_PROTECTED")
        data = obj.get("geometry")
        if (not isinstance(data, dict) or data.get("type") not in _GEOM.get(props.get("kind"), ())
                or not isinstance(data.get("coordinates"), (list, tuple)) or not data["coordinates"]):
            return stop("insufficient_data", "INVALID_FEATURE_GEOMETRY")
    if p.get("kind") == "building":
        protection = (scope.get("evidence") or {}).get(ref, {}).get("protection_status", {})
        if protection.get("protected") or protection.get("status") == "protected":
            return stop("blocked", "LOCKED_OR_PROTECTED")
        if boundary_note:
            try:
                building, boundary = shape(geom), shape(scope["boundary"])
                if (building.is_valid and not building.is_empty and boundary.intersects(building)
                        and not boundary.covers(building)):
                    row.update(read_only=True, crosses_boundary=True)
                    return row, geom, None
            except (GEOSException, ValueError, KeyError, TypeError, IndexError):
                pass
            return stop("blocked", "LOCKED_OR_PROTECTED")
        if op not in _NOTES and (
                protection.get("verified") is not True or protection.get("authorized") is not True
                or protection.get("expired") or protection.get("stale")
                or not set(_refs(protection)).intersection(_refs(p))
                or not (p.get("protected") is False or p.get("protection_status") == "clear")):
            return stop("insufficient_data", "PROTECTION_UNVERIFIED")
    if op == "connect":
        if any(catalog[r]["properties"].get("kind") != "gate" for r in refs[1:]) or refs[1] == refs[2]:
            return stop("blocked", "INVALID_GATE_PAIR")
        geom = {"type": "LineString", "coordinates": [catalog[r]["geometry"]["coordinates"] for r in refs[1:]]}
    obstacles = []
    if op not in _NOTES:
        for key, feat in catalog.items():
            info = feat["properties"]
            if key != ref and (info.get("locked") or info.get("protected") or
                              info.get("kind") in {"barrier", "building", "restriction"}):
                # In-place work does not occupy neighbouring plots along a common
                # wall. Do not relax buffers for paths, protected sites or overlaps.
                if (op in {"repair", "reuse"} and p.get("verified") is True
                        and info.get("kind") == "building" and not info.get("locked")
                        and not info.get("protected") and info.get("protection_status") != "protected"):
                    neighbour = (scope.get("evidence") or {}).get(key, {}).get("protection_status", {})
                    if not neighbour.get("protected") and neighbour.get("status") != "protected":
                        try:
                            candidate = shape(feat["geometry"])
                            if (candidate.geom_type in {"Polygon", "MultiPolygon"} and candidate.is_valid
                                    and shape(geom).touches(candidate)):
                                continue
                        except (GEOSException, ValueError, KeyError, TypeError, IndexError):
                            pass
                obstacles.append({"feature_ref": key, "geometry": feat.get("geometry")})
        obstacles.extend((scope.get("walk_network") or {}).get("barriers") or [])
    width = action.get("width_m", 0.0)
    check = spatial.validate_geometry(geom, scope["boundary"], obstacles, scope["crs"], width_m=width)
    if check["status"] != "ok":
        return stop(check["status"], check["reason_code"].upper())
    footprint = check["footprint"]
    row.update(analysis_crs=check["analysis_crs"], area_m2=check["area_m2"], length_m=check["length_m"])
    if op == "connect":
        # The entire buffered path, not just its centerline, must fit the approved corridor.
        in_area = spatial.validate_geometry(geom, target["geometry"], [], scope["crs"], width_m=width,
                                            projection_anchor=scope["boundary"])
        if in_area["status"] != "ok":
            return stop(in_area["status"], "OUTSIDE_CORRIDOR")
        network = scope.get("walk_network")
        if (not network or not scope.get("walk_request") or network.get("crs") != scope["crs"]
                or not isinstance(network.get("nodes"), list) or not isinstance(network.get("edges"), list)):
            return stop("insufficient_data", "WALK_NETWORK_MISSING")
    if op in {"open_existing_gate", "connect", "organize_courtyard"}:
        checks = {key: _access_status(scope, key, catalog[key]["properties"]) for key in refs}
        row["access_review_refs"] = [key for key, (status, _) in checks.items() if status != "ok"]
        # Never report a conditional path if a later gate is positively closed.
        for state in ("blocked", "insufficient_data"):
            for status, reason in checks.values():
                if status == state:
                    return stop(status, reason)
    if op not in _NOTES and (p.get("verified") is not True or not _refs(p)):
        return stop("insufficient_data", "ANCHOR_UNVERIFIED")
    row["requires_feature_refs"] = list(p.get("requires_feature_refs", ()))
    return row, geom, footprint


def _resolve_conflicts(compiled):
    """Check the full selected set again even when both parents passed."""
    targets = {r["feature_ref"] for r, _, _ in compiled if r["status"] == "ok" and r["op"] not in _NOTES}
    for i, (left, _, a) in enumerate(compiled):
        if not set(left.get("requires_feature_refs", ())).issubset(targets):
            left.update(status="blocked", reason_code="DEPENDENCY_MISSING")
        if not a:
            continue
        for right, _, b in compiled[i + 1:]:
            if not b:
                continue
            pair = {left["op"], right["op"]}
            reason = None
            if left["feature_ref"] == right["feature_ref"]:
                if len(pair) == 1:
                    reason = "DUPLICATE_ACTION"
                elif "discuss_removal" in pair and pair.intersection({"repair", "reuse"}):
                    reason = "KEEP_REMOVE_CONFLICT"
            if pair == {"connect", "organize_courtyard"} and shape(a).intersects(shape(b)):
                reason = "PATH_COURTYARD_CONFLICT"
            if reason:
                for row, other in [(left, right), (right, left)]:
                    row.update(status="blocked", reason_code=reason, conflict_ref=other["id"])



def _walking(scope, catalog, compiled):
    """Baseline excludes proposed edges; compare only like-for-like OD and time."""
    network, request = scope.get("walk_network"), scope.get("walk_request")
    if (not network or not request or network.get("crs") != scope["crs"]
            or not isinstance(network.get("nodes"), list) or not isinstance(network.get("edges"), list)):
        return {}, {}
    start, end = request.get("start_ref"), request.get("end_ref")
    # Existing edge admission cannot override a gate closure. Work on a copy:
    # replaying the other variant must not inherit even a temporary closure.
    network = deepcopy(network)
    # The field survey may omit buildings present in the authoritative project.
    # Apply them to both routes here, not as self-blockers on building repairs.
    network["barriers"] = list(network.get("barriers") or []) + [
        f.get("geometry") for f in catalog.values() if f["properties"].get("kind") in {"building", "barrier", "restriction"}
    ]
    gates = {k: _access_status(scope, k, f["properties"])[0] for k, f in catalog.items()
             if f["properties"].get("kind") == "gate"}
    for edge in network["edges"]:
        if not isinstance(edge, dict):
            return {}, {}
        states = {gates.get(edge.get(k)) for k in ("from_ref", "to_ref")}
        if "blocked" in states:
            edge["access_status"] = "closed"
        elif "insufficient_data" in states and edge.get("access_status") == "verified":
            edge["access_status"] = "unverified"
    baseline = spatial.shortest_walk(network, start, end, request)
    candidate = deepcopy(network)
    levels = {n.get("node_ref"): n.get("level") for n in network["nodes"] if isinstance(n, dict)}
    candidates = {}
    for row, geom, _ in compiled:
        if row["op"] != "connect" or row["reason_code"] not in {"OK", "ACCESS_UNVERIFIED"} or not geom:
            continue
        action = row["action"]
        a, b = action["start_ref"], action["end_ref"]
        edge_ref = "candidate_" + row["id"]
        candidates[edge_ref] = row
        candidate["edges"].append({
            "edge_ref": edge_ref, "from_ref": a, "to_ref": b, "geometry": geom,
            "level": levels.get(a), "bidirectional": True,
            "access_status": "proposed", "open_conditions": "always", "evidence_refs": row["evidence_refs"],
        })
    after = spatial.shortest_walk(candidate, start, end, request)
    if after["status"] != "ok" and after.get("conditional_distance_m") is None:
        for row in candidates.values():
            if row["status"] == "ok":
                row.update(status="insufficient_data", reason_code="WALK_NETWORK_MISSING")
    for rejection in after.get("excluded", []):
        row = candidates.get(rejection["edge_ref"])
        reason = rejection["reason_code"]
        if row is not None and reason != "unverified_access":
            row.update(status="blocked" if reason in {"barrier", "grade_separation"} else "insufficient_data",
                       reason_code=reason.upper())
    return baseline, after


def _delta(value, baseline):
    return value - baseline if value is not None and baseline is not None else None


def _metrics(scope, catalog, compiled, baseline, after, survey_count):
    current, proposed = baseline.get("distance_m"), after.get("distance_m")
    condition = after.get("conditional_distance_m")
    courts = [fp for row, _, fp in compiled if row["op"] == "organize_courtyard" and row["status"] == "ok"]
    area = spatial.union_area(courts, scope["crs"]).get("area_m2") if courts else 0.0
    if any(row["op"] == "organize_courtyard" and row["status"] != "ok" for row, _, _ in compiled):
        area = None
    buildings = [f["properties"] for f in catalog.values() if f["properties"].get("kind") == "building"]
    discussed = {r["feature_ref"] for r, _, _ in compiled if r["op"] == "discuss_removal" and r["status"] == "ok"}
    discussion_ratio = None
    if (scope.get("building_inventory_complete") is True and buildings and
            all(p.get("floor_area_verified") is True and isinstance(p.get("floor_area_m2"), (int, float))
                and not isinstance(p["floor_area_m2"], bool) and isfinite(p["floor_area_m2"])
                and p["floor_area_m2"] > 0 for p in buildings)):
        discussion_ratio = (sum(p["floor_area_m2"] for p in buildings if p["feature_ref"] in discussed)
                            / sum(p["floor_area_m2"] for p in buildings))
    invalid = any(row["status"] == "blocked" for row, _, _ in compiled)
    if invalid:
        proposed = condition = area = discussion_ratio = None
    return {
        "baseline_distance_m": current, "walk_distance_m": proposed,
        "walk_delta_m": _delta(proposed, current), "conditional_distance_m": condition,
        "conditional_delta_m": _delta(condition, current),
        "walk_edge_refs": after.get("edge_refs", []), "walk_evidence_refs": after.get("evidence_refs", []),
        "conditional_edge_refs": after.get("conditional_edge_refs", []),
        "walk_status": after.get("status", "insufficient_data"), "walk_request": deepcopy(scope.get("walk_request")),
        "public_space_m2": area, "public_space_is_proposed": True,
        "discussion_ratio_hypothetical": discussion_ratio,
        "footprint_delta_m2": 0.0, "survey_count": survey_count,
        "analysis_crs": baseline.get("analysis_crs") or next(
            (r["analysis_crs"] for r, _, _ in compiled if r.get("analysis_crs")), None),
        "tolerance_m": spatial.TOLERANCE_M, "operator_rev": spatial.SPATIAL_REV,
        "notice": "通行改造只给假设条件值；公共空间为提案意向，拆除仅供讨论。校核提示不等于审批。",
    }


def _evaluate(scope, catalog, variant, label, spec):
    compiled = [_compile(scope, catalog, action, key, variant, origin) for key, action, origin in spec]
    _resolve_conflicts(compiled)
    baseline, after = _walking(scope, catalog, compiled)
    features, rows, surveys = [], [], []
    for row, geometry, _ in compiled:
        rows.append(row)
        if row["status"] == "insufficient_data" or row["op"] in _NOTES:
            reason = row["reason_code"] if row["status"] != "ok" else (
                "DISCUSSION_ONLY" if row["op"] == "discuss_removal" else "VERIFY_ON_SITE")
            for ref in row.get("access_review_refs") or [row["feature_ref"]]:
                surveys.append(_survey(ref, reason, _refs(catalog[ref]["properties"])))
        if geometry is not None and row["reason_code"] not in {"INVALID_FEATURE_GEOMETRY", "INVALID_GEOMETRY_OR_CRS"}:
            props = {k: v for k, v in row.items() if k != "action"}
            features.append({"type": "Feature", "id": row["id"], "properties": props, "geometry": geometry})
    if baseline.get("distance_m") is None:
        surveys.append(_survey(scope["scope_ref"], "WALK_NETWORK_MISSING", []))
    status, code = _rollup(rows)
    return {"variant": variant, "label": label, "status": status, "reason_code": code,
            "action_receipts": rows, "action_refs": [r["id"] for r in rows],
            "metrics": _metrics(scope, catalog, compiled, baseline, after, len(surveys)),
            "features": _fc(features), "survey_items": surveys}


def _origin(origin):
    if origin not in {"human", "ai", "ai_edited"}:
        raise ValueError("Invalid origin")
    return origin


def _evidence(rows, results):
    return sorted({e for row in rows for e in row["evidence_refs"]}
                  | {e for result in results for e in result["metrics"]["walk_evidence_refs"]})


def preview_variants(run, scope, proposal, *, origin="human"):
    """Compare two proposals on one immutable local snapshot; no save or network I/O."""
    run.invalidate_composite()
    catalog, error = _read_scope(run, scope)
    if error:
        return error
    catalog = _bind_sources(catalog, scope, run.snapshot_ref)
    known_evidence = {ev for f in catalog.values() for ev in _refs(f["properties"])}
    try:
        accepted = validate_proposal(proposal, run.scope_ref, set(catalog), known_evidence)
    except ContractError as exc:
        return run.receipt("blocked", exc.code)
    variants = []
    for index, data in enumerate(accepted["variants"]):
        tag = ("A", "B")[index]
        spec = [(f"{tag}{k}", action, _origin(origin)) for k, action in enumerate(data["actions"], 1)]
        variants.append(_evaluate(scope, catalog, tag, data["label"], spec))
    rows = [r for v in variants for r in v["action_receipts"]]
    status, code = _rollup(rows)
    proposal_digest = digest([run.snapshot_ref, scope, accepted, origin])
    return run.receipt(
        status, code, artifact_ref="preview_" + proposal_digest[:20], evidence_refs=_evidence(rows, variants),
        scope_digest=digest(scope), variants=variants, action_receipts=rows,
        features=_fc([f for v in variants for f in v["features"]["features"]]),
        action_refs=[r["id"] for r in rows], metrics={v["variant"]: v["metrics"] for v in variants},
        survey_items=[item for v in variants for item in v["survey_items"]],
    )


def validate_composite(run, scope, selected_action_refs, *, preview):
    """Derive C from a server-side preview, then recompile **all** selected actions."""
    run.invalidate_composite()
    catalog, error = _read_scope(run, scope)
    if error:
        return error
    catalog = _bind_sources(catalog, scope, run.snapshot_ref)
    if (not isinstance(preview, dict) or preview.get("run_ref") != run.run_ref or
            preview.get("snapshot_ref") != run.snapshot_ref or preview.get("scope_ref") != run.scope_ref or
            preview.get("scope_digest") != digest(scope)):
        return run.receipt("stale", "PREVIEW_STALE")
    lookup = {r["id"]: r for r in preview.get("action_receipts", [])}
    if (not isinstance(selected_action_refs, list) or not selected_action_refs or
            not all(isinstance(k, str) and k in lookup for k in selected_action_refs)
            or len(set(selected_action_refs)) != len(selected_action_refs)):
        return run.receipt("blocked", "UNKNOWN_OR_DUPLICATE_ACTION")
    selected = [lookup[k] for k in sorted(selected_action_refs)]
    spec = [(r["id"], r["action"], r["origin"]) for r in selected]
    result = _evaluate(scope, catalog, "C", "人工组合", spec)
    actions = [{"action_ref": key, "origin": origin, **action} for key, action, origin in spec]
    rec = run.issue_composite(
        actions, status=result["status"], reason_code=result["reason_code"],
        evidence_refs=_evidence(result["action_receipts"], [result]),
        artifact_ref="composite_" + digest([run.snapshot_ref, actions])[:20],
    )
    if not run.can_preview:
        return rec
    rec["adoption_receipt"] = deepcopy(rec)
    rec.update({k: v for k, v in result.items() if k not in {"status", "reason_code"}})
    rec.update(actions=actions, stage11_preview=[
        {"action_ref": r["id"], "feature_ref": r["feature_ref"], "op": r["op"], "status": r["status"],
         "investment": None, "mode": "discussion_only" if r["op"] in _NOTES else "concept_only"}
        for r in result["action_receipts"]
    ])
    return rec
