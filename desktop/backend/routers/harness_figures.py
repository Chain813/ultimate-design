"""Harness Process Figure Gallery Router (`/api/v1/harness-figures`).

Endpoints:
- GET    /api/v1/harness-figures/list
- GET    /api/v1/harness-figures/{figure_id}/image
- POST   /api/v1/harness-figures/snapshot
- POST   /api/v1/harness-figures/export-folder
- DELETE /api/v1/harness-figures/{figure_id}

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strictly READ-ONLY on `workspace.duckdb`.
- Direct folder export validates absolute local paths, blocks system directories & traversal,
  and never overwrites existing user files.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_figures import (
    ExportPathError,
    FigureGalleryStore,
    export_figures_to_folder,
    ingest_canvas_snapshot,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_s6.compliance import GB45438_STANDARD
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-figures",
    tags=["harness-figures"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CanvasSnapshotBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    image_data_url: str = Field(min_length=32, max_length=36_000_000)
    title: str = Field(default="三维地图视口快照", min_length=1, max_length=120)
    subtitle: str = Field(default="", max_length=240)
    camera: dict[str, Any] | None = None


class ExportFolderBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    figure_ids: list[str] = Field(min_length=1, max_length=200)
    target_dir: str = Field(min_length=2, max_length=500)
    formats: list[Literal["png", "svg"]] = Field(default_factory=lambda: ["png"], min_length=1, max_length=2)
    include_manifest: StrictBool = True


@contextmanager
def _project_locked(project_id: str):
    try:
        engine, pid, _folder = active_project(project_id)
    except LayerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with engine._get_project_lock(pid), engine._lock:
        try:
            folder = Path(_active_dir(engine, pid)).resolve()
        except (LayerConflict, OSError, ValueError, KeyError):
            raise HTTPException(status_code=409, detail="PROJECT_CHANGED") from None
        yield pid, folder


@router.get("/list")
def list_figures(
    project_id: str = Query(min_length=1, max_length=96),
    limit: int = Query(default=200, ge=1, le=200),
) -> dict[str, Any]:
    with _project_locked(project_id) as (pid, pdir):
        store = FigureGalleryStore(pdir, pid)
        items = store.list_figures(limit=limit, ascending=False)
        default_export_dir = str((pdir / "exported_figures").resolve())
        return {
            "status": "ok",
            "project_id": pid,
            "count": len(items),
            "default_export_dir": default_export_dir,
            "items": items,
        }


@router.get("/{figure_id}/image")
def get_figure_image(
    figure_id: str,
    project_id: str = Query(min_length=1, max_length=96),
    fmt: Literal["png", "svg"] = Query(default="png"),
) -> Response:
    with _project_locked(project_id) as (pid, pdir):
        store = FigureGalleryStore(pdir, pid)
        try:
            file_path, rec = store.resolve_figure_file(figure_id, fmt)
        except StoreError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc

        media = "image/png" if fmt == "png" else "image/svg+xml"
        return Response(
            content=file_path.read_bytes(),
            media_type=media,
            headers={
                "Cache-Control": "private, max-age=60",
                "X-UD-Figure-Id": rec["figure_id"],
                "X-UD-GB45438-Standard": GB45438_STANDARD,
            },
        )


@router.post("/snapshot")
def create_canvas_snapshot(body: CanvasSnapshotBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (pid, pdir):
        try:
            rec = ingest_canvas_snapshot(
                project_dir=pdir,
                project_id=pid,
                image_data_url=body.image_data_url,
                title=body.title,
                subtitle=body.subtitle,
                camera=body.camera,
            )
        except StoreError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
        return {
            "status": "ok",
            "project_id": pid,
            "figure": rec,
        }


@router.post("/export-folder")
def export_selected_to_folder(body: ExportFolderBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (pid, pdir):
        try:
            result = export_figures_to_folder(
                project_dir=pdir,
                project_id=pid,
                figure_ids=body.figure_ids,
                target_dir=body.target_dir,
                formats=body.formats,
                include_manifest=bool(body.include_manifest),
            )
        except ExportPathError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except StoreError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
        return result


@router.delete("/{figure_id}")
def delete_figure(
    figure_id: str,
    project_id: str = Query(min_length=1, max_length=96),
) -> dict[str, Any]:
    with _project_locked(project_id) as (pid, pdir):
        store = FigureGalleryStore(pdir, pid)
        try:
            deleted = store.delete_figure(figure_id)
        except StoreError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="FIGURE_NOT_FOUND")
        return {
            "status": "ok",
            "project_id": pid,
            "figure_id": figure_id,
            "deleted": True,
        }
