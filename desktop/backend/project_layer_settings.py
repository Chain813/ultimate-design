"""Project-local map presentation only; never initialize or write the GIS or stage database."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
from typing import Annotated, Literal, TYPE_CHECKING, get_args

import duckdb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from src.core.runtime_adapter import get_active_project_id

if TYPE_CHECKING:
    from src.core.spatial_engine_v2 import SpatialEngineV2

ProjectId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
# SpatialMap3D.LayerKey. The stable identity is (project_id, id), never list position.
LayerId = Literal[
    "boundary", "plots", "buildings", "syntax", "landuse", "roads", "rails", "water", "gvi", "poi", "traffic"
]
LAYER_IDS = get_args(LayerId)
SOURCES = {key: "road_syntax_v2" if key == "syntax" else key for key in LAYER_IDS}
SETTINGS_DB = "layer-settings.duckdb"
_DB_CONFIG = {"enable_external_access": "false", "threads": "1"}


class LayerConflict(Exception):
    """The caller must refresh the active project and revision before trying again."""


class LayerStyle(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: LayerId
    visible: bool
    order: int = Field(ge=0, lt=len(LAYER_IDS))
    # Null preserves the renderer's semantic palette; opacity multiplies its native alpha.
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")] | None
    opacity: float = Field(ge=0, le=1, allow_inf_nan=False)


class LayerSettings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    project_id: ProjectId
    revision: int = Field(ge=0, le=2**53 - 1)
    layers: list[LayerStyle] = Field(min_length=len(LAYER_IDS), max_length=len(LAYER_IDS))

    @model_validator(mode="after")
    def validate_order(self):
        if {layer.id for layer in self.layers} != set(LAYER_IDS):
            raise ValueError("图层必须完整且不可重复")
        if len({layer.order for layer in self.layers}) != len(LAYER_IDS):
            raise ValueError("图层顺序不可重复")
        self.layers.sort(key=lambda layer: layer.order)
        return self

    @classmethod
    def defaults(cls, project_id: str) -> LayerSettings:
        return cls(project_id=project_id, revision=0, layers=[
            LayerStyle(id=key, order=i, visible=key not in {"gvi", "poi", "traffic"}, color=None, opacity=1.0)
            for i, key in enumerate(LAYER_IDS)
        ])


class LayerSource(BaseModel):
    source_key: str
    status: Literal["loaded", "empty", "missing", "unknown"]
    record_count: int | None


class LayerView(LayerSettings):
    sources: dict[LayerId, LayerSource]


def _checked_file(path: Path) -> Path:
    # Only fixed names in the registered project. Do not follow links to other workspaces.
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise ValueError("Unexpected project link")
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Unexpected project file")
    return path


def _active_dir(engine: SpatialEngineV2, project_id: str) -> Path:
    # Middleware binds the request's initial project. A later switch is visible only in the
    # unbound registry. Read it under engine._lock without _ensure_registry's repair writes.
    if get_active_project_id() != project_id:
        raise LayerConflict("工程已切换，请刷新图层。")
    root = engine.projects_root.resolve(strict=True)
    registry = json.loads(_checked_file(root / "registry.json").read_text(encoding="utf-8"))
    projects = registry["projects"]
    if not isinstance(projects, dict) or (os.name == "nt" and os.path.isreserved(project_id)):
        raise ValueError("Invalid project registry or reserved name")
    current = registry["active_project_id"]
    entry = projects.get(current)
    if current != project_id or not isinstance(entry, dict) or entry.get("project_id") != current:
        raise LayerConflict("当前工程未注册或已切换，请刷新图层。")
    folder = root / current
    if folder.parent != root or folder.is_symlink() or folder.is_junction() or folder.resolve() != folder:
        raise ValueError("Invalid project directory")
    if sum((root / key) == folder for key in projects) != 1:
        raise ValueError("Ambiguous project directory")
    return folder


def _sources(engine: SpatialEngineV2, project_id: str, folder: Path) -> dict[str, LayerSource]:
    """Count physical project tables only. No demo substitutes, views, OSM merges or analytics."""
    unknown = {k: LayerSource(source_key=t, status="unknown", record_count=None) for k, t in SOURCES.items()}
    live = engine._connections.get(project_id)
    path = _checked_file(folder / "workspace.duckdb")
    _checked_file(folder / "workspace.duckdb.wal")
    if live is None and not path.exists():
        return unknown
    try:
        # A separate cursor does not replace a live engine's pending query result.
        cursor = live.cursor() if live is not None else duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)
        with closing(cursor) as db:
            tables = {name for (name,) in db.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_catalog = current_database() "
                "AND table_schema = 'main' AND table_type = 'BASE TABLE'"
            ).fetchall()}
            result = {}
            for key, table in SOURCES.items():
                # Identifiers are server constants, not fields from the request or DB.
                count = db.execute(f'SELECT count(*) FROM main."{table}"').fetchone()[0] if table in tables else None
                status = "missing" if count is None else ("loaded" if count else "empty")
                result[key] = LayerSource(source_key=table, status=status, record_count=count)
            return result
    except duckdb.Error:
        # A locked or unavailable workspace must not be presented as an empty layer.
        return unknown


def _settings(folder: Path, project_id: str, update: LayerSettings | None) -> LayerSettings:
    # Deliberately separate from workspace.duckdb: SpatialEngine can fall back to an in-memory
    # connection on lock contention. Never acknowledge a style save that would vanish on restart.
    path = _checked_file(folder / SETTINGS_DB)
    _checked_file(folder / (SETTINGS_DB + ".wal"))
    exists = path.exists()
    if not exists:
        current = LayerSettings.defaults(project_id)
        if update is None:
            return current
        if update.revision != 0:
            raise LayerConflict("图层版本已变化，请重新加载。")
        if not folder.is_dir():
            raise LayerConflict("工程目录未就绪，请先打开工程。")
    with closing(duckdb.connect(str(path), read_only=update is None, config=_DB_CONFIG)) as db:
        # Closing on any exception rolls back the uncommitted transaction.
        db.execute("BEGIN TRANSACTION")
        if exists:
            rows = db.execute("SELECT snapshot FROM map_settings LIMIT 2").fetchall()
            if len(rows) != 1:
                raise ValueError("Invalid layer settings row count")
            current = LayerSettings.model_validate_json(rows[0][0])
            if current.project_id != project_id or current.revision == 0:
                raise ValueError("Wrong settings owner or revision")
        else:
            db.execute("CREATE TABLE map_settings (snapshot VARCHAR NOT NULL)")
        if update is not None:
            if update.revision != current.revision:
                raise LayerConflict("图层版本已变化，请重新加载。")
            # Revision zero means no user choice: even saving the native defaults must override a stage preset.
            if not exists or current.layers != update.layers:
                current = LayerSettings(project_id=project_id, revision=current.revision + 1, layers=update.layers)
                sql = "UPDATE map_settings SET snapshot = ?" if exists else "INSERT INTO map_settings VALUES (?)"
                db.execute(sql, [current.model_dump_json()])
        db.execute("COMMIT")
        return current


def project_layers(engine: SpatialEngineV2, project_id: str, update: LayerSettings | None = None) -> LayerView:
    if update is not None and update.project_id != project_id:
        raise LayerConflict("不能跨工程保存图层。")
    # Validate membership before allocating a lock. Follow the engine's project -> registry lock
    # order; the second check covers switches/deletes while queued behind a long GIS operation.
    with engine._lock:
        _active_dir(engine, project_id)
        lock = engine._get_project_lock(project_id)
    with lock, engine._lock:
        folder = _active_dir(engine, project_id)
        sources = _sources(engine, project_id, folder)
        settings = _settings(folder, project_id, update)
        return LayerView(**settings.model_dump(), sources=sources)
