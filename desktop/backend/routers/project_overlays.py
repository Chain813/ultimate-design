"""Authenticated standalone map overlays, never the semantic GIS ingestion endpoints."""

from typing import Annotated

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import StringConstraints, TypeAdapter
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from desktop.backend import project_overlays as data
from desktop.backend.deps import verify_session_token
from desktop.backend.overlay_shapefile import BadShape
from desktop.backend.project_layer_settings import LayerConflict, ProjectId

router = APIRouter(
    prefix="/api/v1/project-overlays", tags=["project-overlays"], dependencies=[Depends(verify_session_token)]
)
Project = Annotated[ProjectId, Query()]
Revision = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,15})$")]
LIMIT = data.MAX_BYTES + 64 * 1024


def _access(pid, revision=None, **kw):
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    try:
        return data.access(get_spatial_engine_v2(), pid, revision, **kw)
    except LayerConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except data.TooLarge as exc:
        raise HTTPException(413, "工程最多支持 16 个独立叠加层。") from exc
    except data.NoLayer as exc:
        raise HTTPException(404, "当前工程无此叠加层。") from exc
    except (OSError, duckdb.Error, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(503, "工程叠加图层不可用，请检查文件占用或工程完整性。") from exc


@router.get("")
def list_overlays(project_id: Project) -> data.Snapshot:
    return _access(project_id)


@router.get("/{layer_id}")
def query_overlay(layer_id: data.LayerId, project_id: Project, revision: Revision):
    if int(revision) > data.SAFE_INT:
        raise HTTPException(422, "图层版本无效。")
    return _access(project_id, int(revision), layer_id=layer_id)


@router.post("/styles")
def save_styles(settings: data.Settings) -> data.Snapshot:
    return _access(settings.project_id, settings.revision, settings=settings)


async def _bounded(request: Request):
    received = 0
    async for part in request.stream():
        received += len(part)
        if received > LIMIT:
            raise HTTPException(413, "文件或附加表单过大。")
        yield part


@router.post("/upload")
async def upload_overlay(request: Request) -> data.Snapshot:
    # Authenticate BEFORE multipart parsing and bound the stream even without Content-Length.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
        raise HTTPException(415, "仅支持上传本地 GeoJSON 或单图层 Shapefile ZIP。")
    try:
        parser = MultiPartParser(request.headers, _bounded(request), max_files=1, max_fields=2, max_part_size=512)
        form = await parser.parse()
        try:
            if set(form) != {"project_id", "revision", "file"} or not isinstance(form["file"], UploadFile):
                raise ValueError
            pid = TypeAdapter(ProjectId).validate_python(form["project_id"])
            rev = int(TypeAdapter(Revision).validate_python(form["revision"]))
            file = form["file"]
            raw = await file.read(data.MAX_BYTES + 1)
            name = file.filename
        finally:
            await form.close()
        if rev > data.SAFE_INT:
            raise ValueError
        if name and name.lower().endswith(".zip"):
            await run_in_threadpool(_access, pid, rev)  # also rechecked under the lock on commit
        prepared = await run_in_threadpool(data.prepare, name, raw)
    except BadShape as exc:
        raise HTTPException(422, f"Shapefile：{exc}") from exc
    except ImportError as exc:
        raise HTTPException(503, "当前环境缺少几何校验组件。") from exc
    except data.TooLarge as exc:
        raise HTTPException(413, "超过文件、ZIP 展开或图形上限（上传 4 MiB、5000 个要素、10 万个点）。") from exc
    except (MultiPartException, ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise HTTPException(422, "请检查文件名、工程参数、GeoJSON 或 Shapefile 的二维几何及简单属性。") from exc
    return await run_in_threadpool(_access, pid, rev, upload=prepared)
