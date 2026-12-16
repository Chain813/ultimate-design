"""Stage 15: short-lived single-use receipts for an exact, server-rendered white-model PNG."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import threading
from time import monotonic

from fastapi import HTTPException
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file, _settings
from src.__version__ import __version__ as APP_VERSION


def __getattr__(name: str):
    if name == "spatial_engine_v2":
        from src.core import spatial_engine_v2

        return spatial_engine_v2
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

SCENE_VERSION = 1
_TTL = 300
_MAX_BYTES = 16 * 1024 * 1024
_STALE = "工程、图层或白模预览已变化或失效，请重新预览并确认后再生成。"


class WhiteMask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    boundary: bool
    buildings: bool
    roads: bool
    water: bool


class SceneSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    revision: int = Field(ge=0, le=2**53 - 1)
    include_osm_context: bool
    overrides: WhiteMask


@dataclass(frozen=True)
class Selection:
    project_id: str
    spec: SceneSpec
    scope: str
    plot_id: str | None
    plot_name: str | None
    bbox: tuple[float, ...] | None
    mode: str
    view: str
    width: int
    height: int
    outline: bool


@dataclass(frozen=True)
class Stamp:
    data_revision: int
    identity: bytes


@dataclass(frozen=True)
class Approved:
    selection: Selection
    stamp: Stamp
    geometry_sha256: str
    path: Path
    png: bytes
    expires: float


# The desktop runs one backend. A restart, app/session switch or eviction invalidates
# an old handle by design. Never store credentials or tickets in the gallery or stage bus.
_tickets: OrderedDict[str, Approved] = OrderedDict()
_lock = threading.Lock()


def stamp(pid: str, revision: int | None = None) -> Stamp:
    """Check the *live* registry, not merely the middleware's request-scoped binding."""
    if not pid or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", pid):
        raise HTTPException(409, _STALE)
    import duckdb
    from src.core import spatial_engine_v2

    engine = spatial_engine_v2.get_spatial_engine_v2()
    try:
        with engine._lock:
            _active_dir(engine, pid)
            lock = engine._get_project_lock(pid)
        with lock, engine._lock:
            folder = _active_dir(engine, pid)
            settings = _settings(folder, pid, None)
            if revision is not None and revision != settings.revision:
                raise HTTPException(409, _STALE)
            # Include settings content as well as the revision, so replacing a workspace
            # with another one at the same revision cannot reuse an approval.
            identity = (APP_VERSION, SCENE_VERSION, id(engine), str(folder), engine.registry_path.stat().st_mtime_ns,
                        settings.model_dump_json(), os.environ.get("UD_SESSION_TOKEN", ""))
            return Stamp(engine.get_project_version(pid), sha256(repr(identity).encode()).digest())
    except LayerConflict:
        raise HTTPException(409, _STALE) from None
    except (OSError, ValueError, TypeError, KeyError, duckdb.Error):
        raise HTTPException(503, "无法核对当前工程和图层，请重新加载。") from None


def selection(pid: str | None, spec: SceneSpec, scope: str | None, plot_id: str | int | None,
              plot_name: str | None, bbox: list[float] | None, mode: str | None, view: str,
              width: int, height: int, outline: bool) -> Selection:
    if (not pid or scope not in ("all", "plot", "bbox") or mode not in ("white_model", "plan_white", "canny")
            or (scope == "plot" and (plot_id is None or not str(plot_id).strip()))
            or (scope != "plot" and (plot_id is not None or plot_name is not None))
            or (scope == "bbox") != (bbox is not None)
            or not (256 <= width <= 2048 and 256 <= height <= 2048)):
        raise HTTPException(422, "请选择有效的工程、范围、画幅和白模模式。")
    return Selection(pid, spec, scope, str(plot_id) if plot_id is not None else None, plot_name,
                     tuple(bbox) if bbox is not None else None, mode, view, width, height, outline)


def _png(path: Path, size: tuple[int, int] | None = None) -> bytes:
    try:
        if _checked_file(path).stat().st_size > _MAX_BYTES:
            raise ValueError
        raw = path.read_bytes()
        with Image.open(BytesIO(raw), formats=["PNG"]) as image:
            if max(image.size) > 2048 or (size and image.size != size):
                raise ValueError
            image.verify()
        return raw
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(409, _STALE) from None


def extra_uploads(folder: Path, supplied: list[str]) -> list[bytes]:
    """Accept only images uploaded into this project's Stage 15 upload directory."""
    if len(supplied) > 3:
        raise HTTPException(422, "白模最多附加 3 张参考图。")
    result = []
    for value in supplied:
        path = Path(value)
        # Do not touch an arbitrary path, including remote/UNC paths, even for an exists check.
        if path.parent != folder or not re.fullmatch(r"ref_[0-9]+_[A-Za-z0-9_\u4e00-\u9fa5-]{1,40}\.png", path.name):
            raise HTTPException(422, "请使用当前工程内上传的参考图。")
        result.append(_png(folder / path.name))
    return result


def issue(key: Selection, before: Stamp, path: Path, meta: dict) -> dict:
    if before != stamp(key.project_id, key.spec.revision):
        raise HTTPException(409, _STALE)
    if (meta["project_id"], meta["scope"], meta["mode"], meta["view_preset"], meta["width"], meta["height"]) != (
            key.project_id, key.scope, key.mode, key.view, key.width, key.height):
        raise HTTPException(409, _STALE)
    raw = _png(path, (key.width, key.height))
    fields = {k: meta[k] for k in ("available", "effective", "supported", "source", "geometry_sha256")}
    token = None
    if key.spec.overrides.buildings and fields["effective"]["buildings"] and meta["buildings_count"] > 0:
        token = secrets.token_urlsafe(32)
        now = monotonic()
        receipt = Approved(key, before, fields["geometry_sha256"], path, raw, now + _TTL)
        with _lock:
            _tickets[token] = receipt
            while _tickets and (
                len(_tickets) > 16 or sum(len(item.png) for item in _tickets.values()) > 48 * 1024 * 1024
                or next(iter(_tickets.values())).expires <= now
            ):
                _tickets.popitem(last=False)
    return {**key.spec.model_dump(), **fields, "data_revision": before.data_revision,
            "sha256": sha256(raw).hexdigest(), "token": token}


def verify(approved: Approved) -> None:
    """Check unchanged input geometry, not counts or rounded extents; never re-render a substitute."""
    key = approved.selection
    if approved.expires <= monotonic() or approved.stamp != stamp(key.project_id, key.spec.revision):
        raise HTTPException(409, _STALE)
    import duckdb
    from src.core import spatial_engine_v2
    from src.engines.white_model_renderer import scene_geometry_sha256

    engine = spatial_engine_v2.get_spatial_engine_v2()
    try:
        current = engine.get_white_model_scene(
            project_id=key.project_id, scope=key.scope, plot_id=key.plot_id, plot_name=key.plot_name,
            bbox=key.bbox, include_osm_context=key.spec.include_osm_context,
        )
        digest = scene_geometry_sha256(current)
    except (OSError, ValueError, TypeError, KeyError, duckdb.Error):
        raise HTTPException(409, _STALE) from None
    if digest != approved.geometry_sha256 or approved.stamp != stamp(key.project_id, key.spec.revision):
        raise HTTPException(409, _STALE)


def consume(key: Selection, token: str) -> Approved:
    # Pop under a short lock before any preflight or enqueue. Replays and concurrent
    # double submissions fail closed, even if the first request later times out.
    with _lock:
        approved = _tickets.pop(token, None)
    if not approved or key != approved.selection:
        raise HTTPException(409, _STALE)
    verify(approved)
    if _png(approved.path) != approved.png:
        raise HTTPException(409, _STALE)
    return approved
