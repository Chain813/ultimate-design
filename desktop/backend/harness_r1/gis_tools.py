"""Read a locally authorized survey; compile and check 15-minute spatial alternatives.

The model chooses *references*, never source facts or coordinates. The caller binds
scope to an immutable project snapshot. Coordinates are WGS84 x,y; one local metric
plane, one departure profile and one origin denominator per comparison. A new link
is a conditional terminal path to the proposed entrance, not evidence of an existing
public shortcut. No disk, network, model or project writes occur in this module.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import heapq
import json
import math

from shapely import STRtree
from shapely.geometry import Point

from desktop.backend.harness_r0.spatial import (
    TOLERANCE_M, _GEOM_ERRORS, _edge_reason, _geometry, _id, _num, _open_now, _plane,
    _time_minutes,
)

REVISION = "service-access.v1"
_KINDS = ("entrance", "walk_link", "service_use")
_POLYS = ("Polygon", "MultiPolygon")
_MISSING = {
    "no_verified_network", "missing_profile", "no_eligible_pair", "missing_origins",
    "missing_candidate_evidence", "missing_network_evidence", "offset_review_required",
    "no_verified_route", "missing_boundary", "insufficient_anchors",
}


class _Invalid(ValueError):
    pass


def _require(test, code):
    if not test:
        raise _Invalid(code)


def _code(exc):
    return str(exc) if isinstance(exc, _Invalid) else "invalid_geometry_or_input"


def _failure(code):
    status = "insufficient_data" if code in _MISSING else "blocked"
    return {"status": status, "reason_code": code, "gaps": [code], "planning_only": True}


def _records(obj, key, cap, ref="ref"):
    rows = obj.get(key, [])
    _require(isinstance(rows, list) and len(rows) <= cap, "invalid_or_oversize_" + key)
    result = {}
    for row in rows:
        uid = row.get(ref)
        _require(_id(uid) and len(uid) <= 128 and uid not in result, "invalid_or_duplicate_" + key)
        result[uid] = row
    return dict(sorted(result.items()))


def _evidence(row):
    refs = row.get("evidence_refs")
    return (isinstance(refs, list) and 0 < len(refs) <= 128 and
            all(_id(ref) and len(ref) <= 256 for ref in refs))


def _allows(row, group):
    groups = row.get("allowed_groups", ["pedestrian"])
    return (isinstance(groups, list) and 0 < len(groups) <= 128
            and all(_id(g) and len(g) <= 128 for g in groups) and group in groups)


def _count(x):
    return type(x) is int and 0 <= x <= 10**10


def _available(row, minute, minutes):
    """Conservative guarantee over the entire journey, including arrival."""
    rule = row.get("open_conditions")
    return (rule == "always" or
            all(_open_now(rule, (minute + i) % 1440) is True for i in range(minutes + 1)))


def _covers(region, obj):
    # Millimetre tolerance only for projected coincident boundaries, not snapping.
    return region.covers(obj) or region.buffer(0.001).covers(obj)


def _identity(scope_ref, candidate_ref, kind):
    raw = json.dumps([scope_ref, candidate_ref, kind], ensure_ascii=False, separators=(",", ":"))
    return "r1_" + sha256(raw.encode("utf-8")).hexdigest()[:24]


def _distance_to_services(reverse_graph, services):
    """One reverse multi-source traversal, respecting original directional travel."""
    best = dict(services)
    queue = [(distance, node) for node, distance in best.items()]
    heapq.heapify(queue)
    while queue:
        distance, node = heapq.heappop(queue)
        if distance != best[node]:
            continue
        for source, length in reverse_graph.get(node, ()):
            trial = distance + length
            if trial < best.get(source, math.inf):
                best[source] = trial
                heapq.heappush(queue, (trial, source))
    return best


def _index(scope, key, plane):
    records = scope.get(key, [])
    _require(isinstance(records, list) and len(records) <= 100_000, "invalid_or_oversize_" + key)
    return STRtree([plane.project(_geometry(row)) for row in records])


def _blocked(tree, footprint):
    return len(tree.query(footprint, predicate="intersects")) > 0


class _Study:
    def __init__(self, scope):
        _require(_id(scope.get("scope_ref")), "missing_scope_ref")
        _require(scope.get("crs") in ("EPSG:4326", "OGC:CRS84"), "invalid_crs")
        _require(scope.get("boundary"), "missing_boundary")
        self.scope_ref = scope["scope_ref"]
        boundary = _geometry(scope["boundary"], _POLYS)
        self.plane = _plane(scope["crs"], boundary)
        self.boundary = self.plane.project(boundary)
        self.locked = _index(scope, "locked", self.plane)
        net = scope.get("walk_network") or {}
        _require(net.get("crs", scope["crs"]) in ("EPSG:4326", "OGC:CRS84"), "invalid_crs")
        _require(net.get("offset_status", "ok") == "ok", "offset_review_required")
        self.barriers = _index(net, "barriers", self.plane)
        self.raw_nodes = _records(net, "nodes", 100_000, "node_ref")
        self.edges = _records(net, "edges", 200_000, "edge_ref")
        self.candidates = _records(scope, "candidates", 10_000)
        self.facilities = _records(scope, "facilities", 50_000)
        self.origins = _records(scope, "origins", 100_000)
        self.nodes = {}
        for uid, node in self.raw_nodes.items():
            level = node.get("level")
            _require(level is None or type(level) is int or _id(level), "invalid_level")
            self.nodes[uid] = (self.plane.project(_geometry(node, ("Point",))), level)
        self.profile = scope.get("profile") or {}
        self.minutes = self.profile.get("minutes", 15)
        self.speed = self.profile.get("speed_mps")
        self.group = self.profile.get("user_group", "pedestrian")
        _require(type(self.minutes) is int and self.minutes == 15 and _num(self.speed)
                 and 0 < self.speed <= 3 and _id(self.group), "missing_profile")
        _require(_id(self.profile.get("time")), "missing_profile")
        self.minute = _time_minutes(self.profile["time"])
        self.threshold_m = self.minutes * 60 * self.speed
        self.reverse = defaultdict(list)
        self.connected = set()
        self.rejected = {}
        for uid, edge in self.edges.items():
            a, b = edge.get("from_ref"), edge.get("to_ref")
            if a not in self.nodes or b not in self.nodes or a == b:
                self.rejected[uid] = "invalid_endpoints"
                continue
            try:
                line = self.plane.project(_geometry(edge, ("LineString",)))
                reason = _edge_reason(edge, self.nodes, line, (), self.minute, self.group)
                if not reason and not _allows(edge, self.group):
                    reason = "group_restricted"
                if not reason and not _evidence(edge):
                    reason = "missing_evidence"
                if not reason and _blocked(self.barriers, line):
                    reason = "barrier"
                if not reason and not _available(edge, self.minute, self.minutes):
                    reason = "not_open_full_window"
            except _GEOM_ERRORS:
                reason = "invalid_edge"
            if reason:
                self.rejected[uid] = reason
                continue
            self.reverse[b].append((a, line.length))
            if edge["bidirectional"]:
                self.reverse[a].append((b, line.length))
            self.connected.update((a, b))
        self.active = {}
        self.ineligible = {}
        self.gaps = []
        if not self.connected:
            self.gaps.append("no_verified_network")
        if self.rejected:
            self.gaps.append("network_incomplete")
        for uid, row in self.facilities.items():
            node = row.get("node_ref")
            if row.get("verified") is not True or not _evidence(row):
                self.ineligible[uid] = "unverified_facility"
            elif node not in self.connected:
                self.ineligible[uid] = "unlinked_facility"
            elif not _available(row, self.minute, self.minutes):
                self.ineligible[uid] = "facility_not_open_full_window"
            elif not _allows(row, self.group):
                self.ineligible[uid] = "group_restricted"
            else:
                self.active[uid] = row
        if not self.active:
            self.gaps.append("no_verified_existing_facilities")
        if self.ineligible:
            self.gaps.append("facility_inventory_incomplete")
        if not self.active or any(not _count(f.get("capacity")) for f in self.active.values()):
            self.gaps.append("capacity_unknown")
        self.sources = {row["node_ref"]: 0.0 for row in self.active.values()}
        self.basis = "origins" if self.origins else "network_nodes"
        self.demand = {}
        self.outside = set()
        if self.origins:
            for uid, origin in self.origins.items():
                ref = origin.get("node_ref")
                if ref in self.nodes and not _covers(self.boundary, self.nodes[ref][0]):
                    self.outside.add(uid)
                    continue
                valid = ref in self.connected and _evidence(origin) and origin.get("verified", True) is True
                pop = origin.get("population")
                self.demand[uid] = (ref if valid else None, pop if valid and _count(pop) else None)
        else:
            self.gaps.append("node_sample_only")
            self.demand = {uid: (uid, None) for uid in sorted(self.connected)
                           if self.boundary.covers(self.nodes[uid][0])}
        if not any(ref for ref, _ in self.demand.values()):
            self.gaps.append("missing_origins")
        if any(ref is None for ref, _ in self.demand.values()):
            self.gaps.append("origins_unlinked")
        if not self.demand or any(pop is None for _, pop in self.demand.values()):
            self.gaps.append("population_unknown")

    def counts(self):
        return dict(nodes=len(self.nodes), edges=len(self.edges), verified_edges=len(self.edges)-len(self.rejected),
                    facilities=len(self.facilities), verified_facilities=len(self.active),
                    origins=len(self.origins), origins_outside=len(self.outside),
                    demand_points=len(self.demand), candidates=len(self.candidates))

    def candidate(self, ref):
        _require(ref in self.candidates, "unknown_candidate")
        c = self.candidates[ref]
        _require(c.get("mode") in ("reuse", "new"), "invalid_mode")
        _require(c.get("allowed") is True and not c.get("locked") and
                 not c.get("protected"), "site_not_permitted")
        _require(_id(c.get("parcel_ref")) and _evidence(c), "missing_candidate_evidence")
        _require(self.connected, "no_verified_network")
        a, b = c.get("from_node_ref"), c.get("gate_node_ref")
        _require(a in self.connected and b in self.nodes and a != b, "insufficient_anchors")
        level = self.nodes[a][1]
        _require(level is not None and level == self.nodes[b][1], "grade_separation")
        _require(_num(c.get("width_m")) and 0 < c["width_m"] <= 100, "invalid_width")
        if "open_conditions" in c:
            _require(_available(c, self.minute, self.minutes), "not_open_full_window")
        _require(_allows(c, self.group), "group_restricted")
        return c

    def canonical(self, c):
        gate = self.raw_nodes[c["gate_node_ref"]]["geometry"]
        if "path" in c:
            # A supplied path must pass as-is. Never auto-repair a bad survey.
            path = c["path"]
        else:
            # A *proposal* between authorized anchors only. checked() validates
            # the swept width, not just the endpoints. It never enters the graph.
            anchor = self.raw_nodes[c["from_node_ref"]]["geometry"]
            path = dict(type="LineString", coordinates=[anchor["coordinates"], gate["coordinates"]])
        originals = (gate, path, c["parcel"])
        collection = []
        for kind, original in zip(_KINDS, originals):
            uid = _identity(self.scope_ref, c["ref"], kind)
            props = dict(feature_ref=uid, kind=kind, candidate_ref=c["ref"], mode=c["mode"],
                         source_ref=c["parcel_ref"], evidence_refs=list(c["evidence_refs"]), planning_only=True)
            if kind == "walk_link":
                props.update(from_node_ref=c["from_node_ref"], width_m=c["width_m"],
                             path_origin="supplied" if "path" in c else "generated_straight")
            collection.append(dict(type="Feature", id=uid, geometry=deepcopy(original), properties=props))
        return {"type": "FeatureCollection", "features": collection}

    def checked(self, collection):
        _require(collection.get("type") == "FeatureCollection" and
                 isinstance(collection.get("features"), list) and
                 len(collection["features"]) == 3, "invalid_feature_set")
        records = {f["properties"]["kind"]: f for f in collection["features"]}
        _require(set(records) == set(_KINDS), "invalid_feature_set")
        c = self.candidate(records["entrance"]["properties"]["candidate_ref"])
        for expected in self.canonical(c)["features"]:
            item = records[expected["properties"]["kind"]]
            _require(item.get("type") == "Feature" and item.get("id") == expected["id"] and
                     item["properties"] == expected["properties"] and
                     item["properties"]["planning_only"] is True and
                     _num(item["properties"].get("width_m", 1)), "feature_lineage_mismatch")
        point = self.plane.project(_geometry(records["entrance"], ("Point",)))
        path = self.plane.project(_geometry(records["walk_link"], ("LineString",)))
        land = self.plane.project(_geometry(records["service_use"], _POLYS))
        parcel = self.plane.project(_geometry(c["parcel"], _POLYS))
        corridor = self.plane.project(_geometry(c["approved_corridor"], _POLYS))
        anchor = self.nodes[c["from_node_ref"]][0]
        _require(path.length > TOLERANCE_M and path.is_simple
                 and anchor.distance(Point(path.coords[0])) <= TOLERANCE_M
                 and point.distance(Point(path.coords[-1])) <= TOLERANCE_M, "disconnected_link")
        footprint = path.buffer(c["width_m"]/2, cap_style="flat")
        _require(not footprint.is_empty and footprint.is_valid, "invalid_walk_footprint")
        _require(_covers(self.boundary, land) and _covers(self.boundary, footprint)
                 and _covers(self.boundary, point), "outside_scope")
        _require(land.area > 0 and _covers(parcel, land) and _covers(land, point), "outside_parcel")
        _require(_covers(corridor, footprint), "outside_corridor")
        for obj in (point, path, footprint, land):
            _require(not _blocked(self.locked, obj), "locked_conflict")
            _require(not _blocked(self.barriers, obj), "barrier_conflict")
        return c, (point, path, land)

    def materialize(self, ref):
        result = self.canonical(self.candidate(ref))
        self.checked(result)
        return result

    def candidate_summary(self, ref, *, include_coverage=False):
        row = self.candidates[ref]
        mode = row.get("mode") if row.get("mode") in ("reuse", "new") else None
        try:
            checked = self.checked(self.canonical(self.candidate(ref)))
            _, (_, line, land) = checked
            result = dict(ref=ref, mode=mode, eligible=True, reason_code="ok",
                          proposed_walk_m=line.length, service_use_area_m2=land.area)
            if include_coverage:
                result["coverage"] = self.metrics(checked, details=False)["coverage"]
            return result
        except _GEOM_ERRORS as exc:
            return dict(ref=ref, mode=mode, eligible=False, reason_code=_code(exc))

    def metrics(self, checked=None, *, details=True):
        c, geometries = checked or ({}, None)
        length = geometries[1].length if c else None
        area = geometries[2].area if c else None
        sources = self.sources.copy()
        capacities = [f.get("capacity") for f in self.active.values()]
        if c:
            # A terminal plant/entrance. The proposed point cannot teleport to a
            # nearby road or open a shortcut at a mere visual line crossing.
            access = c["from_node_ref"]
            sources[access] = min(length, sources.get(access, math.inf))
            capacities.append(c.get("capacity"))
        distances = _distance_to_services(self.reverse, sources)
        results = []
        matched = covered = served_population = population = 0
        for uid, (ref, pop) in self.demand.items():
            distance = distances.get(ref)
            status = "unknown"
            if pop is not None:
                population += pop
            if distance is not None:
                matched += 1
                if distance <= self.threshold_m + 1e-6:
                    status = "covered"
                    covered += 1
                    if pop is not None:
                        served_population += pop
                else:
                    status = "outside"
            if details:
                results.append(dict(ref=uid, distance_m=distance,
                                    seconds=distance/self.speed if distance is not None else None,
                                    status=status))
        total = len(self.demand)
        unknown = total - matched
        pop_known = "population_unknown" not in self.gaps
        capacity = sum(capacities) if (not self.ineligible and capacities and
                                      all(map(_count, capacities))) else None
        coverage = dict(basis=self.basis, total=total, covered=covered if matched else None,
                        unknown=unknown, ratio=covered/total if matched and not unknown else None,
                        people=served_population if pop_known and not unknown else None,
                        population=population if pop_known else None)
        reason = "ok" if matched else ("no_verified_route" if sources else "no_verified_existing_facilities")
        return dict(status="ok" if matched else "insufficient_data", reason_code=reason,
                    mode=c.get("mode", "baseline"), candidate_ref=c.get("ref"), planning_only=bool(c),
                    service_use_area_m2=area, proposed_walk_m=length,
                    coverage=coverage, origins=results, capacity=capacity, adequacy=None,
                    capacity_reason="allocation_not_modelled" if capacity is not None else "capacity_unknown",
                    assumptions=["proposed_access_open_full_window"] if c and "open_conditions" not in c else [],
                    threshold_s=self.minutes * 60, speed_mps=self.speed, local_time=self.profile["time"],
                    user_group=self.group, analysis_crs=self.plane.dst.to_string(), scope_ref=self.scope_ref,
                    operator_rev=REVISION)

    def summarize(self, kind, ref):
        if kind == "edges":
            code = self.rejected.get(ref, "ok")
        elif kind == "nodes":
            code = "ok" if ref in self.connected else "unlinked_node"
        elif kind == "origins":
            code = ("outside_scope" if ref in self.outside else
                    ("ok" if self.demand[ref][0] else "unlinked_origin"))
        else:
            code = self.ineligible.get(ref, "ok")
        return dict(ref=ref, eligible=code == "ok", reason_code=code)


def inventory(scope):
    """Survey counts, exclusions, and prerequisites; no coordinates or raw text."""
    try:
        study = _Study(scope)
        eligible = [c for c in study.candidates if study.candidate_summary(c)["eligible"]]
        modes = {study.candidates[uid]["mode"] for uid in eligible}
        gaps = study.gaps.copy()
        if modes != {"reuse", "new"}:
            gaps.append("no_eligible_pair")
        reason = next((gap for gap in gaps if gap in _MISSING), "ok")
        return dict(status="ok" if reason == "ok" else "insufficient_data", reason_code=reason,
                    gaps=gaps, counts=study.counts(), eligible_candidates=len(eligible),
                    exclusions=dict(Counter(study.rejected.values())), planning_only=True)
    except _GEOM_ERRORS as exc:
        return {**_failure(_code(exc)), "counts": {}, "eligible_candidates": 0}


def evidence_page(scope, kind, offset=0, limit=50):
    """Bounded deterministic evidence windows; local geometry does not leave GIS."""
    try:
        _require(kind in ("candidates", "facilities", "edges", "nodes", "origins"), "invalid_kind")
        _require(type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= 256,
                 "invalid_pagination")
        study = _Study(scope)
        refs = list(getattr(study, kind))
        page = refs[offset:offset+limit]
        if kind == "candidates":
            # Reuse this study's graph. Bound *additional* preview work for a
            # page; smaller pages or evaluate() always allow exact results.
            scale = len(study.nodes)+len(study.edges)+len(study.demand)+len(study.facilities)
            preview = len(page)*scale <= 1_000_000 and "missing_origins" not in study.gaps
            rows = [study.candidate_summary(ref, include_coverage=preview) for ref in page]
        else:
            rows = [study.summarize(kind, ref) for ref in page]
        more = offset + len(rows) < len(refs)
        return dict(status="ok", reason_code="ok", kind=kind, items=rows, offset=offset,
                    total=len(refs), has_more=more, next_offset=offset+len(rows) if more else None)
    except _GEOM_ERRORS as exc:
        return dict(_failure(_code(exc)), items=[], has_more=False, next_offset=None)


def materialize(scope, candidate_ref):
    """Return an editable local feature collection or fail with a safe reason code."""
    try:
        return _Study(scope).materialize(candidate_ref)
    except _GEOM_ERRORS as exc:
        raise ValueError(_code(exc)) from None


def _receipt(study, proposals):
    _require(study.connected, "no_verified_network")
    _require("missing_origins" not in study.gaps, "missing_origins")
    checked = {key: study.checked(fc) for key, fc in proposals.items()}
    if len(checked) == 2:
        _require({c["mode"] for c, _ in checked.values()} == {"reuse", "new"}, "distinct_modes_required")
        _require(len({c["ref"] for c, _ in checked.values()}) == 2, "distinct_sites_required")
        left, right = (geometry_set for _, geometry_set in checked.values())
        _require(not all(x.equals(y) for x, y in zip(left, right)), "duplicate_geometry")
    base = study.metrics()
    alternatives = {key: study.metrics(args) for key, args in checked.items()}
    gaps = study.gaps.copy()
    for metrics in alternatives.values():
        if metrics["status"] != "ok":
            gaps.append(metrics["reason_code"])
        if metrics["capacity"] is None and "capacity_unknown" not in gaps:
            gaps.append("capacity_unknown")
        if metrics["coverage"]["unknown"] and "unreachable_origins" not in gaps:
            gaps.append("unreachable_origins")
    ok = all(m["status"] == "ok" for m in alternatives.values())
    return dict(status="ok" if ok else "insufficient_data", reason_code="ok" if ok else "no_verified_route",
                planning_only=True, gaps=sorted(set(gaps)), baseline=base,
                alternatives=alternatives, comparable=ok)


def evaluate(scope, features):
    """Validate every edit, even if the caller claims it was already checked."""
    try:
        result = _receipt(_Study(scope), {"variant": features})
        result["metrics"] = result.pop("alternatives")["variant"]
        result.pop("comparable")
        return result
    except _GEOM_ERRORS as exc:
        return {**_failure(_code(exc)), "metrics": None}


def compare(scope, alternatives):
    """Evaluate both proposals from one source network; never union A and B."""
    try:
        _require(isinstance(alternatives, dict) and alternatives.keys() == {"A", "B"}, "invalid_variants")
        return _receipt(_Study(scope), alternatives)
    except _GEOM_ERRORS as exc:
        return {**_failure(_code(exc)), "comparable": False}
