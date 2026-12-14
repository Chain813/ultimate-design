"""Immutable user-selected materials, separate from public output, GIS, stage state and RAG."""

from contextlib import closing
import hashlib
from time import monotonic
import unicodedata
from typing import Annotated, Literal
from uuid import uuid4

import duckdb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator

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


MAX_QUERY = 64
WINDOW = 256
STEP = WINDOW - MAX_QUERY
MAX_HITS = 20
SEARCH_SECONDS = 5
_ASCII_FOLD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


class SearchTimeout(Exception):
    pass


class SearchRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    project_id: ProjectId
    query: str = Field(min_length=1, max_length=MAX_QUERY)

    @field_validator("query")
    @classmethod
    def literal(cls, value: str):
        if not value.strip() or any(unicodedata.category(ch).startswith("C") for ch in value):
            raise ValueError("Invalid search phrase")
        return value.strip()


class Hit(BaseModel):
    material_id: MaterialId
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    number: int = Field(ge=1, le=parser.MAX_PARAGRAPHS)
    start: int = Field(ge=0, lt=parser.MAX_CHARS)
    end: int = Field(ge=1, le=parser.MAX_CHARS)
    text: str = Field(min_length=1, max_length=WINDOW)


class SearchResult(BaseModel):
    project_id: ProjectId
    hits: list[Hit] = Field(default_factory=list, max_length=MAX_HITS)
    more: bool = False


def _blocks(db, pid: str, item: Material) -> list[parser.Block]:
    # Only a matching project's immutable text column; no original bytes or filenames.
    data = db.execute(
        "SELECT blocks FROM materials WHERE owner=? AND id=? AND digest=? AND length(blocks)<=?",
        [pid, item.id, item.sha256, 6 * parser.MAX_CHARS + 100 * parser.MAX_PARAGRAPHS],
    ).fetchone()
    if not data:
        raise ValueError("Missing or oversized material text")
    blocks = _TEXT.validate_json(data[0])
    if len(blocks) != item.text_units or sum(len(block.text) for block in blocks) != item.character_count:
        raise ValueError("Invalid material preview")
    previous = 0
    for block in blocks:
        if not previous < block.number <= item.processed_units:
            raise ValueError("Invalid source position")
        previous = block.number
    return blocks


def _fragments(item: Material, block: parser.Block, phrase: str, fold: bool):
    # Absolute Unicode scalar offsets within the original unit, never a re-numbered preview index.
    # The 64-character overlap covers every allowed phrase. Each match belongs to a single window
    # by its first character, even when it also appears in the overlapping text of its neighbour.
    source = block.text
    folded = source.translate(_ASCII_FOLD) if fold else source
    for start in range(0, len(source), STEP):
        end = min(start + WINDOW, len(source))
        last = end == len(source)
        found = folded.find(phrase, start, end)
        if found >= 0 and (last or found < start + STEP):
            yield Hit(
                material_id=item.id,
                sha256=item.sha256,
                number=block.number,
                start=start,
                end=end,
                text=source[start:end],
            )
        if last:
            break


def _search(db, pid: str, items: list[Material], query: str, deadline: float) -> SearchResult:
    result = SearchResult(project_id=pid)
    phrase = query.translate(_ASCII_FOLD)
    fold = any("a" <= ch <= "z" for ch in phrase)
    for item in items:
        if monotonic() >= deadline:
            raise SearchTimeout
        if (item.parse_status in ("parsed", "partial")) != bool(item.text_units):
            raise ValueError("Invalid text availability")
        if not item.text_units:
            continue
        for block in _blocks(db, pid, item):
            for hit in _fragments(item, block, phrase, fold):
                if len(result.hits) == MAX_HITS:
                    result.more = True
                    return result
                result.hits.append(hit)
    return result


def _store(folder, pid, *, material_id=None, insert=None, query=None, deadline=None):
    path = _checked_file(folder / DB)
    _checked_file(folder / (DB + ".wal"))
    exists = path.exists()
    if not exists and insert is None:
        if material_id:
            raise NotFound
        if query is not None:
            return SearchResult(project_id=pid)
        return Catalog(project_id=pid, items=[])

    with closing(duckdb.connect(str(path), read_only=insert is None, config=_DB_CONFIG)) as db:
        db.execute("BEGIN TRANSACTION")
        if not exists:
            db.execute("""CREATE TABLE materials(
                owner VARCHAR NOT NULL, id VARCHAR PRIMARY KEY, digest VARCHAR NOT NULL UNIQUE,
                metadata VARCHAR NOT NULL, blocks VARCHAR NOT NULL, original BLOB NOT NULL,
                created TIMESTAMPTZ NOT NULL DEFAULT current_timestamp)""")
        if db.execute("SELECT 1 FROM materials WHERE owner IS DISTINCT FROM ? LIMIT 1", [pid]).fetchone():
            raise ValueError("Mixed material owners")
        # Search reads metadata plus eligible text only; it does not even measure the original BLOB.
        size_sql = "NULL" if query is not None else "octet_length(original)"
        rows = db.execute(
            f"SELECT owner,id,digest,metadata,{size_sql} FROM materials WHERE owner=? ORDER BY created DESC,id LIMIT ?",
            [pid, MAX_FILES + 1],
        ).fetchall()
        if len(rows) > MAX_FILES:
            raise ValueError("Invalid catalog")
        items = []
        for owner, key, digest, meta, size in rows:
            item = Material.model_validate_json(meta)
            if (owner, key, digest) != (pid, item.id, item.sha256) or (query is None and size != item.size_bytes):
                raise ValueError("Invalid material owner or metadata")
            items.append(item)
        if query is not None:
            result = _search(db, pid, items, query, deadline)
        elif material_id is not None:
            item = next((row for row in items if row.id == material_id), None)
            if not item:
                raise NotFound
            result = Preview(project_id=pid, item=item, blocks=_blocks(db, pid, item))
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


def access(engine, pid, *, material_id=None, upload=None, query=None):
    deadline = None
    if query is not None:
        if upload is not None or material_id is not None:
            raise ValueError("Search is read-only")
        deadline = monotonic() + SEARCH_SECONDS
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
        result = _store(folder, pid, material_id=material_id, insert=insert, query=query, deadline=deadline)
        if deadline is not None:
            if _active_dir(engine, pid) != folder:
                raise LayerConflict
            if monotonic() >= deadline:
                raise SearchTimeout
        return result
