"""Authenticated project materials: no raw path input, original download or AI integration."""

import os
from typing import Annotated

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import TypeAdapter
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from desktop.backend import materials_parser as parser, project_materials as data
from desktop.backend.deps import verify_session_token
from desktop.backend.project_layer_settings import LayerConflict, ProjectId


def _private(response: Response):
    # The generic guard permits unauthenticated local development. Private documents do not.
    if not os.environ.get("UD_SESSION_TOKEN", "").strip():
        raise HTTPException(503, "请在已连接的桌面会话中使用项目资料。")
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/v1/project-materials",
    tags=["project-materials"],
    dependencies=[Depends(verify_session_token), Depends(_private)],
)
Project = Annotated[ProjectId, Query()]


def _access(pid, **kwargs):
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    try:
        return data.access(get_spatial_engine_v2(), pid, **kwargs)
    except LayerConflict as exc:
        raise HTTPException(409, "当前工程已切换或未就绪，请刷新项目资料。") from exc
    except data.SearchTimeout as exc:
        raise HTTPException(504, "本地检索超时，请稍后重试。") from exc
    except data.NotFound as exc:
        raise HTTPException(404, "此工程中找不到该资料。") from exc
    except parser.InvalidDocument as exc:
        raise HTTPException(422, "请检查文件名和内容，仅接收有效且未加密的 PDF、DOCX、PPTX。") from exc
    except parser.TooLarge as exc:
        raise HTTPException(413, "超过文件或解压限制，或当前工程原件已达 32 份 / 128 MiB 上限。") from exc
    except (OSError, ImportError, duckdb.Error, ValueError, TypeError, KeyError, MemoryError) as exc:
        raise HTTPException(503, "本地资料库或解析组件不可用，请刷新并检查桌面版本。") from exc


@router.get("")
def list_materials(project_id: Project) -> data.Catalog:
    return _access(project_id)


@router.post("/search")
async def search_materials(request: Request) -> data.SearchResult:
    # Do not put private search terms in URLs or reflect invalid document/query content in errors.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "请提交本地检索关键词。")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 2048:
            raise HTTPException(413, "检索请求过长。")
        raw.extend(chunk)
    try:
        body = data.SearchRequest.model_validate_json(raw)
    except ValueError as exc:
        raise HTTPException(422, "请选择工程并输入 1–64 个可见字符。") from exc
    return await run_in_threadpool(_access, body.project_id, query=body.query)


@router.get("/{material_id}")
def preview(material_id: data.MaterialId, project_id: Project) -> data.Preview:
    return _access(project_id, material_id=material_id)


class _BodyTooLarge(MultiPartException):
    """Allow Starlette to close any spooled parts on a streaming overflow."""


async def _bounded(request: Request):
    received = 0
    async for part in request.stream():
        received += len(part)
        if received > parser.MAX_BYTES + 64 * 1024:
            raise _BodyTooLarge("Body limit")
        yield part


@router.post("/upload")
async def upload_material(request: Request) -> data.Receipt:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
        raise HTTPException(415, "请直接选择本地文件。")
    try:
        form = await MultiPartParser(
            request.headers, _bounded(request), max_files=1, max_fields=1, max_part_size=512
        ).parse()
        try:
            if set(form) != {"project_id", "file"} or not isinstance(form["file"], UploadFile):
                raise ValueError
            pid = TypeAdapter(ProjectId).validate_python(form["project_id"])
            file = form["file"]
            name = file.filename
            raw = await file.read(parser.MAX_BYTES + 1)
            if len(raw) > parser.MAX_BYTES:
                raise _BodyTooLarge("File limit")
        finally:
            await form.close()
    except _BodyTooLarge as exc:
        raise HTTPException(413, "单个文件上限 20 MiB。") from exc
    except (MultiPartException, ValueError, TypeError) as exc:
        raise HTTPException(422, "请为当前工程选择一个 PDF、DOCX 或 PPTX 文件。") from exc
    return await run_in_threadpool(_access, pid, upload=(name, raw))
