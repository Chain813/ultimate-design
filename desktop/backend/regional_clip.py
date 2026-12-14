"""One explicitly supplied small vector layer, clipped read-only against a saved project scope."""
from __future__ import annotations

from collections import Counter
from datetime import date
from hashlib import sha256
import hmac
from io import BytesIO
import json
import math
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from desktop.backend import osm_reference, overlay_shapefile, project_overlays
from desktop.backend.project_layer_settings import ProjectId

_KEY = secrets.token_bytes(32)  # Preview approvals are local to this process, never saved.
MAX_BYTES = project_overlays.MAX_BYTES
Role = Literal["buildings", "roads", "rails", "water", "landuse"]
Zone = Literal["core", "halo"]
_CLASSES = {"roads": "highway", "rails": "railway", "landuse": "landuse", "water": "water", "buildings": "building"}


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project_id: ProjectId
    revision: osm_reference.Revision
    role: Role
    source: Literal["local", "osm"]
    license: Literal["unknown", "internal", "CC-BY-4.0", "CC-BY-NC-4.0", "ODbL-1.0"] = "unknown"
    source_date: str = Field(default="", max_length=10)
    format: Literal["geojson", "shp"]
    buffer_m: int = Field(ge=0, le=1000)

    @model_validator(mode="after")
    def check(self):
        if self.source_date and date.fromisoformat(self.source_date).isoformat() != self.source_date:
            raise ValueError
        if self.source == "osm" and self.license != "ODbL-1.0":
            raise ValueError
        return self


def _scope(req):
    # Same registered-project, original WKB, CRS, stage-source, size and 0.05° scope checks
    # as the reference query. This helper does not call its network provider.
    try:
        version, _, mask = osm_reference._area(req.project_id, req.revision)
    except HTTPException as exc:
        if exc.status_code == 422 and "0.05°" in str(exc.detail):
            raise HTTPException(422, "首期仅支持宽、高均不超过 0.05° 的已保存红线。请先在 GIS 软件中分区。") from exc
        raise
    return (version, sha256(mask.normalize().wkb).hexdigest()), mask


def _halo(mask, meters):
    if not meters:
        return None
    from pyproj import CRS, Transformer
    from shapely import get_parts, union_all
    from shapely.geometry import Polygon
    from shapely.ops import transform

    west, south, east, north = mask.bounds
    if max(abs(south), abs(north)) > 80 or west < -179.9 or east > 179.9:
        raise HTTPException(422, "高纬或日界线附近暂不支持外围缓冲，请设为 0 米。")
    # Strip holes only from the EXCLUSION mask. Courtyards are neither core nor outside context.
    shells = union_all([Polygon(g.exterior) for g in get_parts(mask)])
    lon, lat = (west + east) / 2, (south + north) / 2
    metric = CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +ellps=WGS84 +units=m")
    forward = Transformer.from_crs(4326, metric, always_xy=True)
    inverse = Transformer.from_crs(metric, 4326, always_xy=True)
    outer = transform(inverse.transform, transform(forward.transform, shells).buffer(meters, quad_segs=32))
    halo = outer.difference(shells)
    if halo.is_empty or not halo.is_valid or not outer.covers(shells):
        raise HTTPException(422, "无法生成可靠外围环，请减小缓冲范围。")
    return halo


def _positive(value, cap):
    if isinstance(value, str):
        if not re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,10})?", value.strip()):
            return None
        value = float(value)
    if type(value) in (int, float) and 0 < value <= cap:
        return float(value)
    return None


def _height(p, osm):
    # A declared measured source is not independent verification. Never reuse a generated
    # 'floor' column, multiply storeys by a constant or substitute a model default.
    method = str(p.get("height_method") or p.get("height_source") or p.get("h_kind") or "").lower()
    h = _positive(p.get("height_m"), 2000)
    floors = _positive(p.get("floor_count", p.get("floors")), 999)
    if osm:
        tags = osm_reference._tags(p, "buildings")
        h = h or tags["height_m"]
        floors = floors or tags["floor_count"]
    if method in {"default_fallback", "city62_default", "unknown", "fallback"}:
        h = None
    if h is None:
        origin = "unknown"
    elif method.startswith(("shadow_", "gba_")) or method == "remote":
        origin = "remote"
    elif method in {"estimated", "city62_floor"} or p.get("height_estimated"):
        origin = "estimated"
    elif osm or method == "osm":
        origin = "osm"
    else:
        origin = "measured" if method == "measured" else "field"
    return {"height_m": h, "h_kind": origin, "floors": int(floors) if floors and float(floors).is_integer() else None}


def _label(value):
    if value is None:
        return ""
    value = str(value).strip()
    if len(value.encode("utf8")) > 240 or (value and not value.isprintable()):
        raise HTTPException(422, "名称、编号或分类过长或含控制字符，无法无损写入 DBF。")
    return value


def clip(req, raw, mask):
    from shapely import get_num_coordinates
    from shapely.geometry import shape

    zip_input = req.format == "shp"
    layer, normalized = project_overlays.prepare("source.zip" if zip_input else "source.geojson", raw)
    epsg = overlay_shapefile._projection(overlay_shapefile._bundle(raw)["prj"]) if zip_input else 4326
    kind = "LineString" if req.role in ("roads", "rails") else "Polygon"
    if not set(layer.geometry_types) <= {kind, "Multi" + kind}:
        raise HTTPException(422, "类型不匹配。道路、铁路需要线；建筑、用地、水面需要面。不能混合。")
    halo = _halo(mask, req.buffer_m)
    zones = {"core": mask, "halo": halo}
    outputs = {"core": [], "halo": []}
    heights = Counter()
    matched = split = points = work = 0
    complexity = get_num_coordinates(mask) + (get_num_coordinates(halo) if halo is not None else 0)
    for index, row in enumerate(json.loads(normalized)["features"], 1):
        p = row["properties"]
        # Do not remove attribution from a saved OSM reference or a previous local export.
        if (p.get("source") == "© OpenStreetMap contributors" or p.get("src_kind") == "osm") and req.source != "osm":
            raise HTTPException(422, "发现 OSM 署名，请核对并选择 OpenStreetMap 来源。")
        licence = p.get("license")
        if licence in ("internal", "CC-BY-4.0", "CC-BY-NC-4.0", "ODbL-1.0") and req.license != licence:
            raise HTTPException(422, f"许可声明与来源不一致，请核对 {licence}。")
        stamp = p.get("src_date") or p.get("snapshot_date")
        if isinstance(stamp, str) and re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", stamp) and req.source_date != stamp:
            raise HTTPException(422, f"来源日期与文件不一致，请核对 {stamp}。")
        geom = shape(row["geometry"])
        work += int(get_num_coordinates(geom)) * int(complexity)
        if work > 50_000_000:
            raise project_overlays.TooLarge
        hits = []
        for zone, area in zones.items():
            if area is None or not area.intersects(geom):
                continue
            # Remove boundary-coincident road segments from the halo; assign them only to core.
            source = geom.difference(mask) if zone == "halo" and kind == "LineString" else geom
            part = osm_reference._dimension(source.intersection(area), kind)
            if part is None or part.is_empty:
                continue
            if not part.is_valid or part.geom_type not in (kind, "Multi" + kind):
                raise HTTPException(422, "交集几何无效，未修补、未导出。")
            points += int(get_num_coordinates(part))
            if points > project_overlays.MAX_POINTS:
                raise project_overlays.TooLarge
            hits.append((zone, part))
        if not hits:
            continue
        matched += 1
        split += len(hits) == 2
        props = row["properties"]
        ident = row.get("id", props.get("osm_way_id", props.get("osm_id", props.get("id", props.get("src_id")))))
        fields = {"src_row": index, "src_id": _label(ident), "name": _label(props.get("name")),
                  "fclass": _label(props.get("fclass") or props.get(_CLASSES[req.role]))}
        if req.role == "buildings":
            fields.update(_height(props, req.source == "osm"))
            heights[fields["h_kind"]] += 1
        for zone, part in hits:
            outputs[zone].append((part, fields))
    attributes = ["src_row", "src_id", "name", "fclass"]
    if req.role == "buildings":
        attributes += ["height_m", "floors", "h_kind"]
    return outputs, {
        "source_epsg": epsg, "source_count": layer.feature_count,
        "counts": {key: len(rows) for key, rows in outputs.items()},
        "matched": matched, "split": split, "heights": dict(heights), "attributes": attributes,
        "coverage": "unknown", "output_epsg": 4326,
        "credit": "© OpenStreetMap contributors" if req.source == "osm" else "user-declared",
    }, halo


def diagram(mask, halo, rows):
    """Bounded thumbnail in geographic orientation. Never simplify the exported features."""
    from shapely import get_num_coordinates

    west, south, east, north = (halo if halo is not None else mask).bounds
    factor = math.cos(math.radians((north + south) / 2))
    scale = min(300 / ((east - west) * factor), 164 / (north - south))
    budget = 6000

    def path(g):
        nonlocal budget
        if g is None:
            return ""
        g = g.simplify(0.5 / scale, preserve_topology=True)
        size = int(get_num_coordinates(g))
        if size > budget:
            return ""
        budget -= size
        parts = []
        for geom in getattr(g, "geoms", [g]):
            closed = geom.geom_type == "Polygon"
            for ring in ([geom.exterior, *geom.interiors] if closed else [geom]):
                coords = " ".join(f"{160+(x-(west+east)/2)*factor*scale:.1f},{92-(y-(north+south)/2)*scale:.1f}"
                                  for x, y in ring.coords)
                parts.append("M" + coords + ("Z" if closed else ""))
        return "".join(parts)

    result = {"boundary": path(mask), "ring": path(halo)}
    for key, data in rows.items():
        result[key] = [s for g, _ in data[:80] if (s := path(g))]
    return result


def _parts(geom):
    return sorted(part.normalize().wkb for part in getattr(geom, "geoms", [geom]))


def _verify(records, decoded):
    """Compare both geometry and DBF, allowing only the standard null/empty string encoding."""
    if len(records) != len(decoded):
        raise ValueError("feature count changed")
    for (expected, fields), (actual, stored) in zip(records, decoded, strict=True):
        if _parts(expected) != _parts(actual) or fields.keys() != stored.keys():
            raise ValueError("feature changed")
        for name, value in fields.items():
            saved = stored[name]
            if value == "" and saved is None:
                continue
            if value != saved:
                raise ValueError("attribute changed")


def archive(records, evidence, zone):
    """GDAL only sees our generated geometry and fixed temporary names. Never unpack client data."""
    import geopandas as gpd
    import pandas as pd
    import pyogrio
    from shapely.geometry import shape

    if not records:
        raise HTTPException(422, "该分区没有与来源图层同维的几何，不创建空文件。")
    tags = {"zone": zone, "layer": evidence["role"], "buffer_m": evidence["buffer_m"],
            "src_epsg": evidence["source_epsg"], "src_date": evidence["source_date"] or "unknown",
            "src_kind": evidence["source"], "license": evidence["license"], "credit": evidence["credit"],
            "src_sha": evidence["source_sha256"], "bound_rev": evidence["revision"]}
    rows = [(geom, {**fields, **tags}) for geom, fields in records]
    frame = gpd.GeoDataFrame([fields for _, fields in rows], geometry=[g for g, _ in rows], crs=4326)
    if "height_m" in frame:
        frame["height_m"] = frame["height_m"].astype(float)
        frame["floors"] = pd.array(frame["floors"], dtype="Int64")
    result = BytesIO()
    with TemporaryDirectory(prefix="ud-clip-") as working:
        stem = f'{evidence["role"]}_{zone}'
        path = Path(working) / (stem + ".shp")
        pyogrio.write_dataframe(frame, path, driver="ESRI Shapefile", encoding="UTF-8")
        reopened = pyogrio.read_dataframe(path)
        if reopened.crs is None or reopened.crs.to_epsg() != 4326:
            raise ValueError("CRS changed")
        attributes = reopened.drop(columns="geometry").astype(object)
        attributes = attributes.where(pd.notna(attributes), None)
        _verify(rows, list(zip(reopened.geometry, attributes.to_dict("records"), strict=True)))
        with ZipFile(result, "w", ZIP_DEFLATED) as writer:
            for ext in ("shp", "shx", "dbf", "prj", "cpg"):
                writer.writestr(stem + "." + ext, path.with_suffix("." + ext).read_bytes())
    body = result.getvalue()
    # Re-read the archive itself through the independent low-level overlay validator.
    _, doc = project_overlays.prepare("clip.zip", body)
    _verify(rows, [(shape(f["geometry"]), f["properties"]) for f in json.loads(doc)["features"]])
    return body


def run(req: Selection, raw: bytes, step: Literal["preview", "core", "halo"], approved: str):
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "单个来源文件最多 4 MiB。")
    scope, mask = _scope(req)
    evidence = {**req.model_dump(), "project_version": scope[0], "boundary_sha256": scope[1],
                "source_sha256": sha256(raw).hexdigest(), "source_bytes": len(raw)}
    token = hmac.digest(_KEY, json.dumps(evidence, sort_keys=True).encode(), "sha256").hex()
    if step != "preview" and (not re.fullmatch("[0-9a-f]{64}", approved)
                               or not hmac.compare_digest(token, approved)):
        raise HTTPException(409, "工程、红线、文件或选项已变更，请重新预览。")
    rows, details, halo = clip(req, raw, mask)
    if step == "preview":
        result = {**evidence, **details, "preview_token": token, "diagram": diagram(mask, halo, rows)}
    else:
        try:
            result = archive(rows[step], {**evidence, **details}, step)
        except (HTTPException, project_overlays.TooLarge):
            raise
        except Exception as exc:
            raise HTTPException(503, "Shapefile 回读不一致或驱动不可用。没有导出，请检查属性或拆分图层。") from exc
    if _scope(req)[0] != scope:
        raise HTTPException(409, "工程或红线已变更，请重新预览。")
    return result
