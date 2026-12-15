"""Bounded Overpass references. No primary data, stage, overlay or filesystem writes."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
import json
import math
import re
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from desktop.backend.boundary_export import _decode, _snapshot
from desktop.backend.job_manager import JobContext, get_job_manager
from desktop.backend.project_layer_settings import LayerConflict, ProjectId
from desktop.backend.project_overlays import MAX_BYTES, MAX_FEATURES, MAX_POINTS, TooLarge, prepare

ENDPOINT = "https://overpass-api.de/api/interpreter"
MAX_RESPONSE = 8 * 1024 * 1024
Layer = Literal["buildings", "roads"]
Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
Version = Annotated[int, Field(gt=0, le=2**53 - 1)]
_lock = Lock()
# Local confirmations live at most 3 minutes; reference files expire after 10 minutes.
_pending: OrderedDict = OrderedDict()
_files: OrderedDict = OrderedDict()


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    project_id: ProjectId
    revision: Revision
    layers: list[Layer] = Field(min_length=1, max_length=2)


class Confirm(Selection):
    project_version: Version
    token: Revision
    bbox: list[str] = Field(min_length=4, max_length=4)
    allow_bbox_transfer: bool


def _area(pid, revision):
    """Actual saved polygons, not a map viewport, translated place, demo or generated envelope."""
    from shapely import force_2d, from_geojson, get_num_coordinates, union_all
    from src.config.paths import GIS_DIR
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    try:
        rows = _snapshot(engine, pid, revision)
        with engine._get_project_lock(pid), engine._lock:
            if _snapshot(engine, pid, revision) != rows:
                raise HTTPException(409, "请重新核对当前研究红线。")
            version = engine.get_project_version(pid)
            with closing(engine._connections[pid].cursor()) as db:
                source = db.execute(
                    "SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key='layer_source_boundary'"
                ).fetchone()
            try:
                info = json.loads(source[0]) if source else {}
            except (TypeError, ValueError):
                info = {}
            filename = info.get("file") if isinstance(info, dict) else None
            if (not isinstance(filename, str) or not filename.strip() or type(info.get("count")) is not int
                    or info["count"] != len(rows) or info.get("origin") != "explicit_import"
                    or info.get("revision") != revision):
                raise HTTPException(409, "无法确认当前红线来源。请重新导入研究红线，或手绘并保存后重试。")
        if len(rows) > MAX_FEATURES or sum(len(wkb) for _, _, wkb in rows) > MAX_BYTES:
            raise HTTPException(413, "研究红线过于复杂，请使用本地数据。")
        shapes = _decode(rows)
        if sum(get_num_coordinates(g) for g in shapes) > MAX_POINTS:
            raise HTTPException(413, "研究红线坐标超限，请使用本地数据。")
        mask = union_all([force_2d(g) for g in shapes])
        if not mask.is_valid or mask.is_empty or mask.area <= 0:
            raise HTTPException(422, "研究范围无效。")
        # Compare the actual bundled geometry, not the name of the user's file.
        # A renamed file or reversed ring still represents the same demo.
        demo = force_2d(from_geojson((GIS_DIR / "Boundary_Scope.geojson").read_bytes()))
        if demo.is_empty or not demo.is_valid or demo.area <= 0:
            raise HTTPException(503, "无法核验示范红线，请检查安装包中的示范数据。")
        if mask.equals(demo):
            raise HTTPException(409, "无法用示范红线获取 OSM 参考。请导入或手绘自己的研究范围。")
    except HTTPException:
        raise
    except LayerConflict as exc:
        raise HTTPException(409, "工程已切换，请重新核对。") from exc
    except Exception as exc:
        raise HTTPException(503, "无法核验当前工程研究红线。") from exc
    # Send the EXACT outward-rounded coordinates displayed in the confirmation, nothing else.
    box = [Decimal(str(n)).quantize(Decimal("0.000001"), rounding=ROUND_FLOOR if i < 2 else ROUND_CEILING)
           for i, n in enumerate(mask.bounds)]
    if max(box[2] - box[0], box[3] - box[1]) > Decimal("0.05"):
        raise HTTPException(422, "单次外接框宽、高均不得超过 0.05°。请改用本地数据。")
    return version, [format(n, "f") for n in box], mask


def _purge(now):
    for entries in (_pending, _files):
        while entries and next(iter(entries.values()))[0] <= now:
            entries.popitem(last=False)


def preflight(req: Selection):
    if len(set(req.layers)) != len(req.layers):
        raise HTTPException(422, "不能重复选择图层。")
    version, bbox, _ = _area(req.project_id, req.revision)
    spec = {**req.model_dump(), "project_version": version, "bbox": bbox}
    token = uuid4().hex
    with _lock:
        now = monotonic()
        _purge(now)
        if len(_pending) >= 64:
            _pending.popitem(last=False)
        _pending[token] = now + 180, spec
    return {**spec, "token": token, "endpoint": ENDPOINT}


def _recheck(spec):
    version, bbox, mask = _area(spec["project_id"], spec["revision"])
    if version != spec["project_version"] or bbox != spec["bbox"]:
        raise HTTPException(409, "工程数据已变更，请重新核对。")
    return mask


def _fetch(spec, ctx):
    import requests

    west, south, east, north = spec["bbox"]
    filters = {"buildings": '["building"]["building"!="no"]', "roads": '["highway"]'}
    query = "".join(f"way{filters[key]}({south},{west},{north},{east});" for key in spec["layers"])
    started = monotonic()
    raw = bytearray()
    try:
        with requests.post(
            ENDPOINT, data={"data": "[out:json][timeout:20];(" + query + ");out body geom;"},
            timeout=(5, 25), allow_redirects=False, stream=True,
        ) as resp:
            if resp.status_code != 200:
                raise ValueError
            for part in resp.iter_content(65536):
                ctx.check_cancelled()
                if len(raw) + len(part) > MAX_RESPONSE or monotonic() - started > 40:
                    raise ValueError
                raw.extend(part)
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("remark") or not isinstance(data.get("elements"), list):
            raise ValueError
        return data["elements"]
    except (requests.RequestException, ValueError, RecursionError) as exc:
        raise HTTPException(502, "OSM 请求失败、超限或结果不完整，未生成文件。") from exc


def _dimension(geom, kind):
    from shapely import union_all
    if geom.geom_type != "GeometryCollection":
        return geom if geom.geom_type in (kind, "Multi" + kind) else None
    return union_all([part for part in geom.geoms if part.geom_type in (kind, "Multi" + kind)])


def _tags(tags, layer):
    result = {"source": "© OpenStreetMap contributors", "kind": layer}
    if layer == "buildings":
        height = str(tags.get("height", "")).strip()
        levels = str(tags.get("building:levels", "")).strip()
        match = re.fullmatch(r"(\d{1,4}(?:\.\d{1,4})?)\s*(m|ft)?", height, re.I)
        h = float(match[1]) * (0.3048 if (match[2] or "").lower() == "ft" else 1) if match else None
        floor = int(levels) if re.fullmatch(r"[1-9]\d{0,2}", levels) else None
        result.update(height_m=round(h, 5) if h and 0 < h <= 1000 else None, floor_count=floor,
                      height_tag=height[:100] or None, floor_tag=levels[:100] or None)
    else:
        result.update(highway=str(tags.get("highway", ""))[:100])
    return result


def _clip(elements, spec, mask, ctx):
    from shapely.errors import GEOSException
    from shapely.geometry import LineString, Polygon, mapping

    features = {key: [] for key in spec["layers"]}
    points = skipped = 0
    seen = set()
    for row in elements:
        ctx.check_cancelled()
        if not isinstance(row, dict) or row.get("type") != "way" or type(row.get("id")) is not int:
            raise HTTPException(502, "OSM 要素不是有效的路径。")
        ident = str(row["id"])
        if ident in seen or row["id"] <= 0:
            raise HTTPException(502, "OSM 路径编号异常。")
        seen.add(ident)
        coords = row.get("geometry")
        tags = row.get("tags")
        if not isinstance(coords, list) or not isinstance(tags, dict):
            raise HTTPException(502, "OSM 缺少几何或属性。")
        points += len(coords)
        if points > MAX_POINTS:
            raise HTTPException(413, "OSM 坐标点超限。")
        try:
            xy = [(pt["lon"], pt["lat"]) for pt in coords]
            if not all(type(n) in (float, int) and math.isfinite(n) and abs(n) <= limit
                       for pt in xy for n, limit in zip(pt, [180, 90])):
                raise ValueError
        except (TypeError, ValueError, OverflowError, KeyError) as exc:
            raise HTTPException(502, "OSM 坐标不完整或无效。") from exc
        for key, items in features.items():
            is_bldg = key == "buildings"
            tag = "building" if is_bldg else "highway"
            if not tags.get(tag) or tags[tag] == "no":
                continue
            if len(xy) < 2 or (is_bldg and (len(xy) < 4 or xy[0] != xy[-1])):
                skipped += 1
                continue
            try:
                geom = Polygon(xy) if is_bldg else LineString(xy)
                if not geom.is_valid or geom.is_empty:
                    skipped += 1
                    continue
                part = _dimension(geom.intersection(mask), geom.geom_type)
                if part is None or part.is_empty:
                    continue
                props = {**_tags(tags, key), "osm_way_id": ident, "clipped": not mask.covers(geom)}
                items.append({"type": "Feature", "properties": props, "geometry": mapping(part)})
            except GEOSException as exc:
                raise HTTPException(422, "无法按研究红线完整裁剪。") from exc
            if len(items) > MAX_FEATURES:
                raise HTTPException(413, "单层超过 5000 项，请改用本地数据。")
    files = {}
    for layer, items in features.items():
        if not items:
            continue
        body = json.dumps({"type": "FeatureCollection", "features": items}, allow_nan=False,
                          ensure_ascii=False, separators=(",", ":")).encode()
        try:
            # The same geometry and size rules apply when the user later chooses to add this file.
            prepare(layer + ".geojson", body)
        except (TooLarge, ValueError) as exc:
            raise HTTPException(422, "图层超出独立叠加限制，未生成文件。") from exc
        files[layer] = body
    if not files:
        raise HTTPException(422, "当前红线内没有可用的所选道路或建筑路径。")
    return files, {k: len(v) for k, v in features.items()}, skipped


def submit(req: Confirm):
    spec = req.model_dump(exclude={"token", "allow_bbox_transfer"})
    with _lock:
        _purge(monotonic())
        pending = _pending.pop(req.token, None)
    if not req.allow_bbox_transfer or not pending or pending[1] != spec:
        raise HTTPException(409, "未授权外发或范围已过期，请重新核对。")
    _recheck(spec)

    def worker(ctx: JobContext):
        ctx.check_cancelled()
        ctx.update(progress=5, message="仅查询已确认的 OSM 外接框…")
        mask = _recheck(spec)
        if pending[0] <= monotonic():
            raise HTTPException(409, "排队期间外发授权已过期，请重新核对。")
        ctx.check_cancelled()
        rows = _fetch(spec, ctx)
        ctx.update(progress=60, message="按已保存的研究红线裁剪参考图层…")
        files, counts, skipped = _clip(rows, spec, mask, ctx)
        _recheck(spec)
        result = {k: spec[k] for k in ("project_id", "revision", "project_version")}
        result.update(counts=counts, skipped=skipped, files={
            key: {"bytes": len(body), "sha256": sha256(body).hexdigest()} for key, body in files.items()
        })
        ctx.begin_commit()
        with _lock:
            now = monotonic()
            _purge(now)
            if len(_files) >= 6:
                _files.popitem(last=False)
            _files[ctx.job_id] = now + 600, spec, files
        ctx.update(progress=100, message="OSM 参考文件已准备，未写入工程。")
        return result

    job = get_job_manager().submit_job("OSM 参考图层", "osm_reference", worker)
    return {"status": "submitted", "job_id": job["job_id"],
            **{k: spec[k] for k in ("project_id", "revision", "project_version")}}


def download(job_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12}$")], layer: Layer,
             project_id: ProjectId, revision: Revision, project_version: Version):
    with _lock:
        _purge(monotonic())
        entry = _files.get(job_id)
    if not entry:
        raise HTTPException(410, "临时参考文件已过期或服务已重启。")
    _, spec, files = entry
    if (project_id, revision, project_version) != (spec["project_id"], spec["revision"], spec["project_version"]):
        raise HTTPException(409, "参考文件不属于当前工程或版本。")
    _recheck(spec)
    job = get_job_manager().get_job(job_id)
    body = files.get(layer)
    if not job or job["category"] != "osm_reference" or job["status"] != "succeeded" or not body:
        raise HTTPException(404, "没有已完成的对应参考文件。")
    if len(body) > MAX_BYTES or sha256(body).hexdigest() != job["result"]["files"][layer]["sha256"]:
        raise HTTPException(409, "参考文件校验失败。")
    name = f"osm_{layer}_{job_id}.geojson"
    return Response(body, media_type="application/geo+json", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })
