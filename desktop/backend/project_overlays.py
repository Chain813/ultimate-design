"""Bounded WGS84 file overlays. No GIS ingestion, external I/O, or stage-bus writes."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import math
from typing import Annotated, Literal
import unicodedata
from uuid import uuid4

import duckdb
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

from desktop.backend.project_layer_settings import LayerConflict, ProjectId, _active_dir, _checked_file, _DB_CONFIG

DB = "project-overlays.duckdb"
MAX_BYTES = 4 * 1024 * 1024
MAX_LAYERS = 16
MAX_FEATURES = 5000
MAX_POINTS = 100_000
SAFE_INT = 2**53 - 1
LayerId = Annotated[
    str, StringConstraints(pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$")
]
Kind = Literal["Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"]
_DEPTH = {"Point": 0, "MultiPoint": 1, "LineString": 1, "MultiLineString": 2, "Polygon": 2, "MultiPolygon": 3}
_CRS = {"EPSG:4326", "OGC:CRS84", "CRS84", "URN:OGC:DEF:CRS:EPSG::4326", "URN:OGC:DEF:CRS:OGC:1.3:CRS84"}


class TooLarge(Exception):
    pass


class NoLayer(Exception):
    pass


class Style(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: LayerId
    order: int = Field(ge=0, lt=MAX_LAYERS)
    visible: bool
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
    opacity: float = Field(ge=0, le=1, allow_inf_nan=False)


class Layer(Style):
    name: str = Field(min_length=1, max_length=160)
    feature_count: int = Field(ge=1, le=MAX_FEATURES)
    geometry_types: list[Kind] = Field(min_length=1, max_length=6)
    bbox: list[FiniteFloat] = Field(min_length=4, max_length=4)


class Settings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    project_id: ProjectId
    revision: int = Field(ge=0, le=SAFE_INT)
    layers: list[Style] = Field(max_length=MAX_LAYERS)

    @model_validator(mode="after")
    def check_list(self):
        self.layers.sort(key=lambda item: item.order)
        if len({row.id for row in self.layers}) != len(self.layers) or any(
            row.order != n for n, row in enumerate(self.layers)
        ):
            raise ValueError("图层重复或顺序不连续")
        return self


class Snapshot(Settings):
    layers: list[Layer] = Field(max_length=MAX_LAYERS)


def _check(condition):
    if not condition:
        raise ValueError("Invalid GeoJSON")


def _pairs(pairs):
    data = dict(pairs)
    _check(len(data) == len(pairs))
    return data


def _number(value):
    return (type(value) is int and abs(value) <= SAFE_INT) or (type(value) is float and math.isfinite(value))


def _scalar(value):
    return value is None or type(value) is bool or _number(value) or (type(value) is str and len(value) <= 8192)


def _crs(item):
    _check(type(item) is dict)
    if "crs" in item:
        crs = item["crs"]
        _check(type(crs) is dict and crs.get("type") == "name" and type(crs.get("properties")) is dict)
        name = crs["properties"].get("name")
        _check(isinstance(name, str) and name.upper() in _CRS)


def _coords(coords, depth, polygon, budget):
    _check(type(coords) is list and coords)
    if depth == 0:
        _check(len(coords) == 2 and all(_number(v) for v in coords))
        _check(abs(coords[0]) <= 180 and abs(coords[1]) <= 90)
        budget[0] -= 1
        if budget[0] < 0:
            raise TooLarge
        return
    if polygon and depth == 1:
        _check(len(coords) >= 4 and coords[0] == coords[-1])
    for child in coords:
        _coords(child, depth - 1, polygon, budget)


def prepare(name: str, raw: bytes) -> tuple[Layer, str]:
    """No path handling. Preserve coordinate order, holes and scalar properties, not foreign directives."""
    from shapely.errors import GEOSException
    from shapely.geometry import shape

    if len(raw) > MAX_BYTES:
        raise TooLarge
    _check(isinstance(name, str) and 1 <= len(name) <= 160 and name == name.strip())
    _check(name.lower().endswith((".geojson", ".json", ".zip")) and not name.startswith("."))
    _check(not any(c in "/\\:" or unicodedata.category(c).startswith("C") for c in name))
    if name.lower().endswith(".zip"):
        from desktop.backend.overlay_shapefile import decode

        doc = decode(raw)
    else:
        doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=lambda _: _check(False))
    _crs(doc)
    items = doc.get("features") if doc.get("type") == "FeatureCollection" else [doc]
    _check(isinstance(items, list) and items)
    if len(items) > MAX_FEATURES:
        raise TooLarge
    features, kinds = [], set()
    bounds = [180.0, 90.0, -180.0, -90.0]
    budget = [MAX_POINTS]
    for item in items:
        _crs(item)
        if item.get("type") == "Feature":
            geom = item.get("geometry")
            props = item.get("properties")
            props = {} if props is None else props
            _check(isinstance(props, dict) and len(props) <= 128)
            _check(
                all(
                    0 < len(k) <= 128 and k not in ("__proto__", "constructor", "prototype") and _scalar(v)
                    for k, v in props.items()
                )
            )
        else:
            _check(item is doc)
            geom, props = item, {}
        _crs(geom)
        kind, coords = geom.get("type"), geom.get("coordinates")
        _check(type(kind) is str and kind in _DEPTH)
        _coords(coords, _DEPTH[kind], kind.endswith("Polygon"), budget)
        geometry = {"type": kind, "coordinates": coords}
        try:
            obj = shape(geometry)
            _check(not obj.is_empty and obj.is_valid and obj.geom_type == kind)
            west, south, east, north = obj.bounds
        except (GEOSException, IndexError) as exc:
            raise ValueError("Invalid geometry") from exc
        bounds = [min(west, bounds[0]), min(south, bounds[1]), max(east, bounds[2]), max(north, bounds[3])]
        feature = {"type": "Feature", "geometry": geometry, "properties": props}
        if "id" in item:
            _check(_number(item["id"]) or isinstance(item["id"], str) and len(item["id"]) <= 256)
            feature["id"] = item["id"]
        kinds.add(kind)
        features.append(feature)
    data = json.dumps(
        {"type": "FeatureCollection", "features": features}, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    if len(data.encode("utf8")) > 2 * MAX_BYTES:
        raise TooLarge
    row = Layer(
        id=str(uuid4()),
        name=name,
        order=0,
        color="#2563eb",
        opacity=1.0,
        visible=True,
        feature_count=len(features),
        geometry_types=sorted(kinds),
        bbox=bounds,
    )
    return row, data


def _store(folder, pid, revision, layer_id, upload, settings):
    path = _checked_file(folder / DB)
    _checked_file(folder / (DB + ".wal"))
    exists = path.exists()
    write = upload is not None or settings is not None
    if not exists:
        current = Snapshot(project_id=pid, revision=0, layers=[])
        if revision not in (None, 0) or settings and settings.layers:
            raise LayerConflict("图层版本已更改。")
        if layer_id is not None:
            raise NoLayer
        if upload is None:
            return current
        if not folder.is_dir():
            raise LayerConflict("工程目录未就绪。")

    with closing(duckdb.connect(str(path), read_only=not write, config=_DB_CONFIG)) as db:
        db.execute("BEGIN TRANSACTION")
        if exists:
            rows = db.execute("SELECT snapshot FROM catalog LIMIT 2").fetchall()
            if len(rows) != 1:
                raise ValueError("Bad overlay catalog")
            current = Snapshot.model_validate_json(rows[0][0])
            if current.project_id != pid or not current.revision or not current.layers:
                raise ValueError("Bad overlay owner")
        else:
            db.execute("CREATE TABLE catalog(snapshot VARCHAR NOT NULL)")
            db.execute("CREATE TABLE content(id VARCHAR PRIMARY KEY, body VARCHAR NOT NULL, digest VARCHAR NOT NULL)")
        if revision is not None and current.revision != revision:
            raise LayerConflict("图层版本已更改。")
        by_id = {row.id: row for row in current.layers}
        stored = db.execute("SELECT id FROM content LIMIT ?", [MAX_LAYERS + 1]).fetchall()
        if {r[0] for r in stored} != set(by_id) or len(stored) != len(by_id):
            raise ValueError("Invalid overlay inventory")
        if layer_id is not None:
            if layer_id not in by_id:
                raise NoLayer
            row = db.execute("SELECT body,digest FROM content WHERE id=?", [layer_id]).fetchone()
            if row is None or hashlib.sha256(row[0].encode()).hexdigest() != row[1]:
                raise ValueError("Damaged overlay")
            db.execute("COMMIT")
            return {"project_id": pid, "revision": revision, "id": layer_id, "geojson": json.loads(row[0])}
        layers = current.layers
        if upload is not None:
            if len(layers) >= MAX_LAYERS:
                raise TooLarge
            layer, data = upload
            layers = [layer, *(r.model_copy(update={"order": r.order + 1}) for r in layers)]
            db.execute(
                "INSERT INTO content VALUES (?,?,?)", [layer.id, data, hashlib.sha256(data.encode()).hexdigest()]
            )
        if settings is not None:
            if {r.id for r in settings.layers} != set(by_id):
                raise LayerConflict("请重载完整的工程图层。")
            layers = [by_id[r.id].model_copy(update=r.model_dump()) for r in settings.layers]
        if layers != current.layers:
            current = Snapshot(project_id=pid, revision=current.revision + 1, layers=layers)
            sql = "UPDATE catalog SET snapshot=?" if exists else "INSERT INTO catalog VALUES (?)"
            db.execute(sql, [current.model_dump_json()])
        db.execute("COMMIT")
        return current


def access(engine, pid, revision=None, *, layer_id=None, upload=None, settings=None):
    """Match the request binding and actual registry, again after queuing for the project lock."""
    if settings is not None and (settings.project_id != pid or settings.revision != revision):
        raise LayerConflict("工程或版本已更改。")
    with engine._lock:
        _active_dir(engine, pid)
        lock = engine._get_project_lock(pid)
    with lock, engine._lock:
        return _store(_active_dir(engine, pid), pid, revision, layer_id, upload, settings)
