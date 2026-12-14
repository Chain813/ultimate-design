"""Session-authenticated small regional files. No user paths, no multipart spool or network."""
from hashlib import sha256
from threading import BoundedSemaphore
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from desktop.backend import regional_clip as clip
from desktop.backend.deps import verify_session_token


router = APIRouter(prefix="/api/v1/regional-clip", tags=["regional-clip"], dependencies=[Depends(verify_session_token)])
_capacity = BoundedSemaphore(2)


@router.post("/{step}")
async def process(step: Literal["preview", "core", "halo"], request: Request):
    if (request.headers.get("content-type") != "application/octet-stream"
            or request.headers.get("content-encoding", "identity") != "identity"):
        raise HTTPException(415, "请提供未编码的单个本机文件。")
    params = request.query_params
    try:
        buf = params["buffer_m"]
        if len(params.multi_items()) != len(params) or len(buf) > 4 or str(int(buf)) != buf:
            raise ValueError
        cfg = clip.Selection.model_validate({**params, "buffer_m": int(buf)})
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, "工程、图层、日期或外围距离无效。") from exc
    if not _capacity.acquire(blocking=False):
        raise HTTPException(429, "正在处理其他图层，请稍后重试。")
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > clip.MAX_BYTES:
                raise clip.project_overlays.TooLarge
            raw.extend(chunk)
        approved = request.headers.get("X-UD-Clip-Preview", "")
        data = await run_in_threadpool(clip.run, cfg, bytes(raw), step, approved)
    except HTTPException:
        raise
    except clip.project_overlays.TooLarge as exc:
        raise HTTPException(413, "超出单层 4 MiB、5000 个要素、10 万点或裁剪复杂度限制。请拆分文件。") from exc
    except clip.overlay_shapefile.BadShape as exc:
        raise HTTPException(422, "单层 Shapefile：" + str(exc)) from exc
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise HTTPException(422, "请核对单层二维几何、源坐标系和属性。") from exc
    except Exception as exc:
        raise HTTPException(503, "本机裁剪不可用，未导出。") from exc
    finally:
        _capacity.release()
    if step == "preview":
        return data
    name = f"clip_{cfg.role}_{step}_{sha256(data).hexdigest()}.zip"
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })
