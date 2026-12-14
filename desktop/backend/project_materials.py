"""Immutable user-selected materials, separate from public output, GIS, stage state and RAG."""

from contextlib import closing
import hashlib
from typing import Annotated, Literal
from uuid import uuid4

import duckdb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from desktop.backend import materials_parser as parser
from desktop.backend.project_layer_settings import LayerConflict, ProjectId, _active_dir, _checked_file, _DB_CONFIG

DB = "project-materials.duckdb"
MAX_FILES = 32
MAX_PROJECT_BYTES = 128 * 1024**2
MaterialId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
_TEXT = TypeAdapter(list[parser.Block])


class NotFound(Exception):
    pass


class Material(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: MaterialId
    name: str = Field(min_length=1, max_length=160)
    kind: parser.Kind
    size_bytes: int = Field(ge=1, le=parser.MAX_BYTES)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    upload_status: Literal["stored"] = "stored"
    ai_status: Literal["disconnected"] = "disconnected"
    parse_status: parser.ParseStatus
    total_units: int = Field(ge=0)
    processed_units: int = Field(ge=0)
    text_units: int = Field(ge=0)
    image_units: int = Field(ge=0)
    failed_units: int = Field(ge=0)
    character_count: int = Field(ge=0, le=parser.MAX_CHARS)
    truncated: bool


class Catalog(BaseModel):
    project_id: ProjectId
    items: list[Material]


class Receipt(BaseModel):
    project_id: ProjectId
    item: Material
    duplicate: bool


class Preview(BaseModel):
    project_id: ProjectId
    item: Material
    blocks: list[parser.Block]


def _store(folder, pid, *, material_id=None, insert=None):
    path = _checked_file(folder / DB)
    _checked_file(folder / (DB + ".wal"))
    exists = path.exists()
    if not exists and insert is None:
        if material_id:
            raise NotFound
        return Catalog(project_id=pid, items=[])

    with closing(duckdb.connect(str(path), read_only=insert is None, config=_DB_CONFIG)) as db:
        db.execute("BEGIN TRANSACTION")
        if not exists:
            db.execute("""CREATE TABLE materials(
                owner VARCHAR NOT NULL, id VARCHAR PRIMARY KEY, digest VARCHAR NOT NULL UNIQUE,
                metadata VARCHAR NOT NULL, blocks VARCHAR NOT NULL, original BLOB NOT NULL,
                created TIMESTAMPTZ NOT NULL DEFAULT current_timestamp)""")
        rows = db.execute(
            "SELECT owner,id,digest,metadata,octet_length(original) FROM materials ORDER BY created DESC,id LIMIT ?",
            [MAX_FILES + 1],
        ).fetchall()
        if len(rows) > MAX_FILES:
            raise ValueError("Invalid catalog")
        items = []
        for owner, key, digest, meta, size in rows:
            item = Material.model_validate_json(meta)
            if (owner, key, digest, size) != (pid, item.id, item.sha256, item.size_bytes):
                raise ValueError("Invalid material owner or metadata")
            items.append(item)
        if material_id is not None:
            item = next((row for row in items if row.id == material_id), None)
            if not item:
                raise NotFound
            data = db.execute("SELECT blocks FROM materials WHERE id=?", [material_id]).fetchone()[0]
            blocks = _TEXT.validate_json(data)
            if len(blocks) != item.text_units or sum(len(block.text) for block in blocks) != item.character_count:
                raise ValueError("Invalid material preview")
            result = Preview(project_id=pid, item=item, blocks=blocks)
        elif insert is not None:
            item, blocks, raw = insert
            duplicate = next((row for row in items if row.sha256 == item.sha256), None)
            if not duplicate:
                if len(items) >= MAX_FILES or sum(row.size_bytes for row in items) + len(raw) > MAX_PROJECT_BYTES:
                    raise parser.TooLarge
                # One append-only transaction: no public path, temp original or partially visible metadata.
                db.execute(
                    "INSERT INTO materials(owner,id,digest,metadata,blocks,original) VALUES (?,?,?,?,?,?)",
                    [pid, item.id, item.sha256, item.model_dump_json(), blocks, raw],
                )
            result = Receipt(project_id=pid, item=duplicate or item, duplicate=duplicate is not None)
        else:
            result = Catalog(project_id=pid, items=items)
        db.execute("COMMIT")
        return result


def access(engine, pid, *, material_id=None, upload=None):
    # Validate both the request binding and the registry; allow project switches during parsing.
    with engine._lock:
        if not _active_dir(engine, pid).is_dir():
            raise LayerConflict
        lock = engine._get_project_lock(pid)
    insert = None
    if upload is not None:
        name, raw = upload
        kind = parser.file_kind(name, raw)
        parsed = parser.parse(kind, raw)
        item = Material(
            id=uuid4().hex,
            name=name,
            kind=kind,
            size_bytes=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
            parse_status=parsed.status,
            total_units=parsed.total_units,
            processed_units=parsed.processed_units,
            text_units=len(parsed.blocks),
            image_units=parsed.image_units,
            failed_units=parsed.failed_units,
            character_count=parsed.character_count,
            truncated=parsed.truncated,
        )
        insert = item, _TEXT.dump_json(parsed.blocks).decode("utf-8"), raw
    with lock, engine._lock:
        folder = _active_dir(engine, pid)
        if not folder.is_dir():
            raise LayerConflict
        return _store(folder, pid, material_id=material_id, insert=insert)
