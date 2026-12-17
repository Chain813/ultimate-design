"""Import explicitly user-reviewed local anchors; never infer walk permissions."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re

from fastapi import HTTPException
from desktop.backend.harness_r0.spatial import is_open_at
from shapely import force_2d
from shapely.errors import ShapelyError
from shapely.geometry import mapping, shape

_REF = re.compile(r"^[A-Za-z0-9_-]{2,60}$")
_KINDS = {"gate": {"Point"}, "courtyard": {"Polygon", "MultiPolygon"},
          "corridor": {"Polygon", "MultiPolygon"}}


def with_field_data(scope, field_data):
    def reject():
        raise HTTPException(422, "核实场地数据必须使用本项目范围内的 WGS84 点线面，并明确入口、分段开放时段和确认来源。")

    required = {"source_ref", "human_verified", "features"}
    if not isinstance(field_data, dict) or set(field_data) not in (
            required, required | {"walk_network", "walk_request"}):
        return reject()
    with_walk = "walk_network" in field_data
    if field_data["human_verified"] is not True or not isinstance(field_data["source_ref"], str) or not field_data["source_ref"].strip():
        return reject()
    try:
        raw = json.dumps(field_data, allow_nan=False, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return reject()
    if len(raw) > 512 * 1024 or len(field_data["source_ref"]) > 160:
        raise HTTPException(413, "核实场地文件超出预览限额。")
    out = deepcopy(scope)
    fc = field_data["features"]
    if (not isinstance(fc, dict) or fc.get("type") != "FeatureCollection"
            or not isinstance(fc.get("features"), list) or len(fc["features"]) > 128
            or (not with_walk and not fc["features"])):
        return reject()
    if with_walk:
        net, req = (deepcopy(field_data[x]) for x in ("walk_network", "walk_request"))
        if (not isinstance(net, dict) or set(net)-{"crs","nodes","edges","barriers"}
                or net.get("crs") not in ("EPSG:4326","OGC:CRS84")
                or not isinstance(req, dict) or set(req) != {"time","start_ref","end_ref"}
                or is_open_at("always", req.get("time")) is not True
                or not isinstance(net.get("nodes"), list) or not isinstance(net.get("edges"), list)
                or len(net["nodes"]) > 256 or len(net["edges"]) > 512
                or not isinstance(net.get("barriers", []), list) or len(net.get("barriers", [])) > 128):
            return reject()
    try:
        boundary = shape(scope["boundary"])
        def valid(raw_geom):
            g=force_2d(shape(raw_geom))
            if g.is_empty or not g.is_valid or not boundary.covers(g):
                raise ValueError("Geometry outside effective scope")
            return g
        ref = "ev_field_" + sha256(raw).hexdigest()[:20]
        existing = {x["properties"]["feature_ref"]: x for x in out["features"]["features"]}
        ids, reviewed = set(existing), set()
        for item in fc["features"]:
            p = item["properties"]
            kind, uid = p["kind"],p["feature_ref"]
            if kind == "building":
                # A field note can corroborate, never create or relocate, an existing building.
                target = existing.get(uid)
                props = target["properties"] if target else {}
                status = p.get("protection_status")
                source = p.get("evidence_source")
                if (uid in reviewed or props.get("kind") != "building" or props.get("locked")
                        or props.get("protected") or props.get("protection_status") != "unknown"
                        or p.get("verified") is not True or p.get("condition_verified") is not True
                        or status not in ("clear", "protected") or not isinstance(source, str)
                        or not source.strip() or len(source) > 160
                        or not valid(item["geometry"]).equals_exact(shape(target["geometry"]), 0, normalize=True)):
                    raise HTTPException(422, "建筑编号或轮廓与本项目不符、已锁定，或缺少现状和保护核实依据。")
                reviewed.add(uid)
                props.update(verified=True, protection_status=status, locked=status == "protected",
                             field_assertion="confirmed_by_user", verification="document_supported")
                props["evidence_refs"].append(ref)
                proof = {"authorized": True, "verified": True, "evidence_refs": [ref]}
                out["evidence"][uid] = {
                    "building_condition": proof,
                    "protection_status": {**proof, "status": status, "protected": status == "protected"},
                }
                continue
            if not with_walk or not _REF.fullmatch(uid) or uid in ids or kind not in _KINDS:
                return reject()
            g=valid(item["geometry"])
            if g.geom_type not in _KINDS[kind] or type(p.get("verified",False)) is not bool:
                return reject()
            ids.add(uid)
            verified=p.get("verified") is True
            access_src = p.get("access")
            opening = is_open_at(p.get("open_conditions"), req["time"]) if verified else None
            access = ("open" if opening else "closed") if (opening is not None and access_src in ("open","closed")) else "unknown"
            if access_src == "closed" and verified:
                access="closed"
            out["features"]["features"].append({"type":"Feature","geometry":mapping(g),"id":uid,"properties":{
                "feature_ref":uid,"kind":kind,"verified":verified,
                "locked":p.get("locked") is not False if not verified else p.get("locked") is True, "evidence_refs":[ref],
                "field_assertion":"confirmed_by_user" if verified else "unverified",
                "verification":"document_supported" if verified else "unverified",
                "open_conditions":p.get("open_conditions") if verified and access!="unknown" else None,
                "access":access,
                }})
            category={"gate":"gate_access","corridor":"corridor_permission","courtyard":"courtyard_access"}[kind]
            out["evidence"][uid]={category:{"authorized":True,"verified":verified,
                                     "evidence_refs":[ref],"access":access}}
        if not with_walk:
            out["field_ref"] = ref
            return out
        nodes={}
        for node in net["nodes"]:
            uid = node["node_ref"]
            if not _REF.fullmatch(uid) or uid in nodes or type(node.get("level",0)) is not int:
                return reject()
            g=valid(node["geometry"])
            if g.geom_type!="Point":
                return reject()
            nodes[uid]={"node_ref":uid,"geometry":mapping(g),"level":node.get("level")}
        edges=[]
        edge_ids=set()
        for edge in net["edges"]:
            uid, a, b = edge["edge_ref"],edge["from_ref"],edge["to_ref"]
            adm = edge.get("access_status","unknown")
            open_rule=edge.get("open_conditions")
            if (not _REF.fullmatch(uid) or uid in edge_ids or a not in nodes or b not in nodes or a==b or
                type(edge.get("level",0)) is not int or not isinstance(adm,str) or adm not in ("verified","unknown","closed") or
                (adm=="verified" and is_open_at(open_rule, req["time"]) is None) or
                type(edge.get("bidirectional",True)) is not bool):
                return reject()
            g=valid(edge["geometry"])
            if g.geom_type!="LineString":
                return reject()
            edge_ids.add(uid)
            # Preserve all restrictions enforced by shortest_walk. Missing direction
            # or grade means unknown, never a surveyed two-way ground-level link.
            groups = edge.get("allowed_groups", ["pedestrian"])
            if (not isinstance(groups, list) or any(not isinstance(group, str) for group in groups)
                    or any(type(edge.get(flag, False)) is not bool for flag in ("stitched", "inferred"))):
                return reject()
            edges.append({"edge_ref":uid,"from_ref":a,"to_ref":b,"geometry":mapping(g),"level":edge.get("level"),
                          "bidirectional":edge.get("bidirectional"),"access_status":adm,
                          "stitched":edge.get("stitched",False),"inferred":edge.get("inferred",False),
                          "allowed_groups":groups,"open_conditions":open_rule,"evidence_refs":[ref]})
        if any(x not in nodes for x in (req["start_ref"],req["end_ref"])) or req["start_ref"]==req["end_ref"]:
            return reject()
        barriers=[mapping(valid(item)) for item in net.get("barriers",[])]
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, ShapelyError):
        return reject()
    out["walk_network"]={"crs":"EPSG:4326","nodes":list(nodes.values()),"edges":edges,"barriers":barriers}
    out["walk_request"]=req
    out["field_ref"]=ref
    return out
