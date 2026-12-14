"""Authenticated project map style snapshots. No importing, path selection or geometry edits."""

from typing import Annotated

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query

from desktop.backend.deps import verify_session_token
from desktop.backend.project_layer_settings import LayerConflict, LayerSettings, LayerView, ProjectId, project_layers

router = APIRouter(prefix="/api/v1/project-layers", tags=["project-layers"], dependencies=[Depends(verify_session_token)])


def _snapshot(project_id: str, update: LayerSettings | None = None) -> LayerView:
    from src.core import spatial_engine_v2

    try:
        return project_layers(spatial_engine_v2.get_spatial_engine_v2(), project_id, update)
    except LayerConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (duckdb.Error, OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(503, "工程图层配置不可用，请检查工程目录、文件占用或配置损坏。") from exc


@router.get("")
def read_layers(project_id: Annotated[ProjectId, Query()]) -> LayerView:
    """Fetch existing sources and presentation preferences without seeding a workspace."""
    return _snapshot(project_id)


@router.post("")
def save_layers(payload: LayerSettings) -> LayerView:
    """Explicit save only: revision 0 becomes 1 even for defaults. Equal later saves are no-ops. Omit sources."""
    return _snapshot(payload.project_id, payload)
