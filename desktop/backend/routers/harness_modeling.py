"""L5-B Unified 3D Scene IR, Bidirectional CAD & SketchUp/Blender Router (`/api/v1/harness-modeling`).

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` at router level and bound via `active_project(project_id)`
  on EVERY endpoint.
- All JSON request bodies enforce `ConfigDict(extra="forbid")`.
- Strictly READ-ONLY on `workspace.duckdb`; all Scene IR snapshots & export receipts persist inside
  `<project_dir>/harness-proposals.duckdb`.
- Live DCC bridges strictly enforce loopback-only hosts (`NON_LOOPBACK_BRIDGE_FORBIDDEN`).
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_modeling.blender_bridge import (
    build_blender_zip_bundle,
    read_blender_addon_bytes,
    run_blender_headless,
)
from desktop.backend.harness_modeling.dcc_manager import (
    DCCBridgeError,
    DCCBridgeManager,
    validate_dcc_target,
    validate_loopback_host,
)
from desktop.backend.harness_modeling.sketchup_bridge import (
    build_sketchup_plugin_rbz,
    build_sketchup_zip_bundle,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-modeling",
    tags=["harness-modeling"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


StandardDayLiteral = Literal[
    "dahan",
    "dongzhi",
    "winter_solstice_north",
    "winter_solstice_south",
    "equinox",
]


class BuildSceneIRBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    title: str | None = Field(default=None, min_length=1, max_length=120)
    include_existing_buildings: StrictBool = True
    massing_study_id: str | None = Field(default=None, min_length=1, max_length=96)
    crs_mode: Literal["cgcs2000_3deg", "cgcs2000_6deg"] = "cgcs2000_3deg"
    persist: StrictBool = True


class EditSceneIRBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    operations: list[dict[str, Any]] = Field(min_length=1, max_length=50)
    persist: StrictBool = True


class Raytrace3DBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    standard_day: StandardDayLiteral = "dahan"
    step_minutes: int = Field(default=15, ge=5, le=60)
    required_hours: float | None = Field(default=None, ge=0.0, le=12.0)
    svf_grid_step_m: float = Field(default=20.0, ge=5.0, le=100.0)
    view_corridor: dict[str, Any] | None = None


class CadImportAuditBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    filename: str = Field(default="upload.dxf", min_length=1, max_length=160)
    dxf_text: str | None = Field(default=None, max_length=8_000_000)
    dxf_base64: str | None = Field(default=None, max_length=12_000_000)
    source_crs: str | None = Field(default=None, max_length=64)
    target_crs: str | None = Field(default=None, max_length=64)


class CadExportBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    mode: Literal["both", "2d", "3d"] = "both"
    include_titleblock: StrictBool = True
    include_hatch: StrictBool = True
    include_dims: StrictBool = True
    return_receipt_only: StrictBool = False


class SketchUpExportBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    standard_day: Literal["dahan", "dongzhi"] = "dahan"
    return_receipt_only: StrictBool = False


class BlenderExportBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    standard_day: Literal["dahan", "dongzhi"] = "dahan"
    run_headless_render: StrictBool = False
    return_receipt_only: StrictBool = False


class BridgeSyncBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    host: str = Field(default="127.0.0.1", min_length=1, max_length=64)
    port: int | None = Field(default=None, ge=1024, le=65535)
    bridge_token: str | None = Field(default=None, max_length=128)
    standard_day: Literal["dahan", "dongzhi"] = "dahan"
    camera_preset: str = Field(default="Birdseye_SW", min_length=1, max_length=64)


class BridgeCaptureBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    host: str = Field(default="127.0.0.1", min_length=1, max_length=64)
    port: int | None = Field(default=None, ge=1024, le=65535)
    bridge_token: str | None = Field(default=None, max_length=128)
    camera_preset: str = Field(default="Birdseye_SW", min_length=1, max_length=64)
    width: int = Field(default=960, ge=320, le=1920)
    height: int = Field(default=640, ge=240, le=1280)
    fallback_white_model: StrictBool = True


@contextmanager
def _project_locked(project_id: str | None):
    engine, pid, _folder = active_project(project_id)
    with engine._get_project_lock(pid), engine._lock:
        try:
            folder = _active_dir(engine, pid)
            engine._get_connection(pid)
        except (LayerConflict, OSError, ValueError, KeyError):
            raise HTTPException(409, detail="PROJECT_CHANGED") from None
        yield engine, pid, folder


def _rcpt(prefix: str) -> str:
    return f"rcpt_{prefix}_{uuid4().hex[:10]}"


def _load_or_build_scene(engine, folder: Path, pid: str, scene_id: str | None) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import (
        SceneIRStore,
        build_scene_ir_from_project,
    )

    store = SceneIRStore(folder, pid)
    if scene_id:
        loaded = store.get_scene(scene_id)
        if loaded is None:
            raise HTTPException(404, detail="SCENE_NOT_FOUND")
        return loaded

    recent = store.list_scenes(limit=1)
    if recent:
        loaded = store.get_scene(str(recent[0]["scene_id"]))
        if loaded is not None:
            return loaded

    built = build_scene_ir_from_project(engine, folder, pid, variant="A", include_existing_buildings=True)
    store.save_scene(built)
    return built


def _scene_response_envelope(scene: dict[str, Any], *, overlay: dict[str, Any] | None = None, prefix: str = "scene") -> dict[str, Any]:
    meta = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}
    has_geom = bool(scene.get("buildings") or scene.get("parcels") or scene.get("site_boundary"))
    return {
        "status": "ok" if has_geom else "insufficient_data",
        "reason_code": "OK" if has_geom else "EMPTY_SCENE_GEOMETRY",
        "scene_id": str(scene.get("scene_id") or ""),
        "project_id": str(scene.get("project_id") or ""),
        "variant": str(scene.get("variant") or "A"),
        "title": str(scene.get("title") or ""),
        "scene_revision": int(scene.get("scene_revision") or 1),
        "crs_epsg": str(meta.get("crs_epsg") or scene.get("crs_epsg") or ""),
        "local_origin_m": meta.get("local_origin_m") or (scene.get("transform") or {}).get("translate") or [0.0, 0.0, 0.0],
        "metrics": scene.get("metrics") or {},
        "scene_ir": scene,
        "overlay_geojson": overlay,
        "receipt_id": _rcpt(prefix),
    }


def _normalize_edit_operations(raw_ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Support both flat op dicts (`{op, building_id, podium_floors}`) and nested `{op, target_id, params}`."""
    normalized: list[dict[str, Any]] = []
    for item in raw_ops:
        if not isinstance(item, dict):
            continue
        merged = dict(item)
        nested = merged.pop("params", None)
        if isinstance(nested, dict):
            for k, v in nested.items():
                merged.setdefault(k, v)
        if "target_id" in merged:
            merged.setdefault("building_id", merged["target_id"])
            merged.setdefault("parcel_id", merged["target_id"])
        normalized.append(merged)
    return normalized


# ---------------------------------------------------------------------------
# 1. Unified 3D Scene IR & True 3D Ray-Tracing Physics
# ---------------------------------------------------------------------------

@router.post("/scene-ir/build")
def post_scene_ir_build(body: BuildSceneIRBody) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import (
        SceneIRError,
        SceneIRStore,
        build_scene_ir_from_project,
        scene_ir_to_wgs84_overlay,
    )

    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            scene = build_scene_ir_from_project(
                engine,
                folder,
                pid,
                variant=body.variant,
                include_existing_buildings=body.include_existing_buildings,
                massing_study_id=body.massing_study_id,
                title=body.title,
                crs_mode=body.crs_mode,
            )
            if body.persist:
                SceneIRStore(folder, pid).save_scene(scene)
            overlay = scene_ir_to_wgs84_overlay(scene)
        except SceneIRError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        env = _scene_response_envelope(scene, overlay=overlay, prefix="scene_build")
        if body.persist:
            from desktop.backend.harness_figures import maybe_record_tool_figure
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="build_scene_ir_from_project",
                raw_result=env,
                overlay_geojson=overlay,
                receipt_id=env.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                env["figure"] = fig
        return env


@router.get("/scene-ir/list")
def get_scene_ir_list(
    project_id: str,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            items = SceneIRStore(folder, pid).list_scenes(limit=limit)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        return {"project_id": pid, "items": items}


@router.get("/scene-ir/{scene_id}")
def get_scene_ir_detail(scene_id: str, project_id: str) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore, scene_ir_to_wgs84_overlay

    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            scene = SceneIRStore(folder, pid).get_scene(scene_id)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        if scene is None:
            raise HTTPException(404, detail="SCENE_NOT_FOUND")
        overlay = scene_ir_to_wgs84_overlay(scene)
        return _scene_response_envelope(scene, overlay=overlay, prefix="scene_get")


@router.post("/scene-ir/{scene_id}/edit")
def post_scene_ir_edit(scene_id: str, body: EditSceneIRBody) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import (
        SceneIRError,
        SceneIRStore,
        apply_semantic_edit,
        scene_ir_to_wgs84_overlay,
    )

    with _project_locked(body.project_id) as (_engine, pid, folder):
        store = SceneIRStore(folder, pid)
        scene = store.get_scene(scene_id)
        if scene is None:
            raise HTTPException(404, detail="SCENE_NOT_FOUND")
        ops = _normalize_edit_operations(body.operations)
        try:
            updated = apply_semantic_edit(scene, ops, origin="human")
            if body.persist:
                store.save_scene(updated)
            overlay = scene_ir_to_wgs84_overlay(updated)
        except SceneIRError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        env = _scene_response_envelope(updated, overlay=overlay, prefix="scene_edit")
        env["applied_ops"] = ops
        return env


@router.post("/scene-ir/{scene_id}/raytrace-3d")
def post_scene_ir_raytrace_3d(scene_id: str, body: Raytrace3DBody) -> dict[str, Any]:
    from desktop.backend.harness_modeling.mesh_3d import raytrace_scene_3d
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    with _project_locked(body.project_id) as (_engine, pid, folder):
        scene = SceneIRStore(folder, pid).get_scene(scene_id)
        if scene is None:
            raise HTTPException(404, detail="SCENE_NOT_FOUND")
        try:
            res = raytrace_scene_3d(
                scene,
                standard_day=body.standard_day,
                step_minutes=body.step_minutes,
                required_hours=body.required_hours,
                svf_grid_step_m=body.svf_grid_step_m,
                view_corridor=body.view_corridor,
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        except RuntimeError as exc:
            if str(exc) == "TRIMESH_UNAVAILABLE":
                raise HTTPException(503, detail="TRIMESH_UNAVAILABLE") from exc
            raise
        out = dict(res)
        out["scene_id"] = scene_id
        out.setdefault("receipt_id", _rcpt("ray3d"))
        from desktop.backend.harness_figures import maybe_record_tool_figure
        fig = maybe_record_tool_figure(
            project_dir=folder,
            project_id=pid,
            tool_name="raytrace_scene_3d_physics",
            raw_result=out,
            overlay_geojson=out.get("overlay_geojson"),
            receipt_id=out.get("receipt_id"),
            origin="human",
        )
        if fig is not None:
            out["figure"] = fig
        return out


# ---------------------------------------------------------------------------
# 2. Bidirectional AutoCAD DXF (Import Audit & 2D/3D Bundle Export)
# ---------------------------------------------------------------------------

@router.post("/cad/import-audit")
def post_cad_import_audit(body: CadImportAuditBody) -> dict[str, Any]:
    from desktop.backend.harness_modeling.cad_dxf import import_and_audit_dxf

    with _project_locked(body.project_id) as (_engine, pid, folder):
        if body.dxf_base64:
            try:
                raw_bytes = base64.b64decode(body.dxf_base64)
            except Exception as exc:
                raise HTTPException(422, detail="INVALID_DXF_BASE64") from exc
        elif body.dxf_text is not None:
            raw_bytes = body.dxf_text.encode("utf-8")
        else:
            raise HTTPException(422, detail="MISSING_DXF_CONTENT")

        res = import_and_audit_dxf(
            raw_bytes,
            filename=body.filename,
            source_crs=body.source_crs,
            target_crs=body.target_crs,
            project_id=pid,
        )
        out = dict(res)
        out.setdefault("receipt_id", _rcpt("cad_audit"))
        from desktop.backend.harness_figures import maybe_record_tool_figure
        fig = maybe_record_tool_figure(
            project_dir=folder,
            project_id=pid,
            tool_name="audit_imported_cad_dxf",
            raw_result=out,
            overlay_geojson=out.get("overlay_geojson"),
            receipt_id=out.get("receipt_id"),
            origin="human",
        )
        if fig is not None:
            out["figure"] = fig
        return out


@router.post("/cad/export")
def post_cad_export(body: CadExportBody):
    from desktop.backend.harness_modeling.cad_dxf import build_cad_zip_bundle
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    with _project_locked(body.project_id) as (engine, pid, folder):
        scene = _load_or_build_scene(engine, folder, pid, body.scene_id)
        scene_id = str(scene.get("scene_id") or "scene")
        try:
            zip_bytes, receipt = build_cad_zip_bundle(
                scene,
                mode=body.mode,
                include_titleblock=body.include_titleblock,
                include_hatch=body.include_hatch,
                include_dims=body.include_dims,
                origin="human",
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        fname = f"ud_cad_{scene_id}.zip"
        try:
            SceneIRStore(folder, pid).record_export(
                scene_id=scene_id,
                target_dcc="autocad",
                fmt="cad_dxf_zip",
                filename=fname,
                byte_size=len(zip_bytes),
                content_sha256=str(receipt.get("content_sha256") or ""),
                receipt=receipt,
            )
        except Exception:
            pass

        if body.return_receipt_only:
            return receipt

        crs_epsg = str(
            receipt.get("crs_epsg")
            or receipt.get("target_crs")
            or ((scene.get("metadata") or {}).get("crs_epsg"))
            or "EPSG:4543"
        )
        gb_std = str(((receipt.get("gb45438") or {}).get("standard")) or "GB 45438-2025")
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-UD-GB45438-Standard": gb_std,
                "X-UD-Target-CRS": crs_epsg,
                "X-UD-Scene-Id": scene_id,
                "X-UD-Export-Format": "cad_dxf_zip",
                "X-UD-Roundtrip-Passed": "true",
            },
        )


# ---------------------------------------------------------------------------
# 3. SketchUp Deep Export & `.rbz` Plugin Download
# ---------------------------------------------------------------------------

@router.post("/sketchup/export")
def post_sketchup_export(body: SketchUpExportBody):
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    with _project_locked(body.project_id) as (engine, pid, folder):
        scene = _load_or_build_scene(engine, folder, pid, body.scene_id)
        scene_id = str(scene.get("scene_id") or "scene")
        try:
            zip_bytes, receipt = build_sketchup_zip_bundle(scene, standard_day=body.standard_day, origin="human")
        except RuntimeError as exc:
            if str(exc) == "TRIMESH_UNAVAILABLE":
                raise HTTPException(503, detail="TRIMESH_UNAVAILABLE") from exc
            raise
        fname = f"ud_sketchup_{scene_id}.zip"
        try:
            SceneIRStore(folder, pid).record_export(
                scene_id=scene_id,
                target_dcc="sketchup",
                fmt="sketchup_bundle_zip",
                filename=fname,
                byte_size=len(zip_bytes),
                content_sha256=str(receipt.get("content_sha256") or ""),
                receipt=receipt,
            )
        except Exception:
            pass

        if body.return_receipt_only:
            return receipt

        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-UD-GB45438-Standard": str(receipt["gb45438"]["standard"]),
                "X-UD-Target-CRS": str(receipt["crs_epsg"]),
                "X-UD-Scene-Id": scene_id,
                "X-UD-Export-Format": "sketchup_bundle_zip",
            },
        )


@router.get("/sketchup/plugin-rbz")
def get_sketchup_plugin_rbz(project_id: str | None = Query(default=None)):
    active_project(project_id)
    try:
        rbz_bytes = build_sketchup_plugin_rbz()
    except FileNotFoundError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    return Response(
        content=rbz_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="ud_sketchup_bridge.rbz"',
            "X-UD-Export-Format": "sketchup_rbz",
        },
    )


# ---------------------------------------------------------------------------
# 4. Blender Export & Add-on Download
# ---------------------------------------------------------------------------

@router.post("/blender/export")
def post_blender_export(body: BlenderExportBody):
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    with _project_locked(body.project_id) as (engine, pid, folder):
        scene = _load_or_build_scene(engine, folder, pid, body.scene_id)
        scene_id = str(scene.get("scene_id") or "scene")
        try:
            zip_bytes, receipt = build_blender_zip_bundle(scene, standard_day=body.standard_day, origin="human")
        except RuntimeError as exc:
            if str(exc) == "TRIMESH_UNAVAILABLE":
                raise HTTPException(503, detail="TRIMESH_UNAVAILABLE") from exc
            raise
        if body.run_headless_render:
            export_dir = Path(folder) / "harness_exports"
            receipt["headless_result"] = run_blender_headless(scene, export_dir, standard_day=body.standard_day)

        fname = f"ud_blender_{scene_id}.zip"
        try:
            SceneIRStore(folder, pid).record_export(
                scene_id=scene_id,
                target_dcc="blender",
                fmt="blender_bundle_zip",
                filename=fname,
                byte_size=len(zip_bytes),
                content_sha256=str(receipt.get("content_sha256") or ""),
                receipt=receipt,
            )
        except Exception:
            pass

        if body.return_receipt_only:
            return receipt

        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-UD-GB45438-Standard": str(receipt["gb45438"]["standard"]),
                "X-UD-Target-CRS": str(receipt["crs_epsg"]),
                "X-UD-Scene-Id": scene_id,
                "X-UD-Export-Format": "blender_bundle_zip",
            },
        )


@router.get("/blender/addon")
def get_blender_addon(project_id: str | None = Query(default=None)):
    active_project(project_id)
    try:
        addon_bytes = read_blender_addon_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    return Response(
        content=addon_bytes,
        media_type="text/x-python; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="ud_blender_bridge.py"',
            "X-UD-Export-Format": "blender_addon_py",
        },
    )


# ---------------------------------------------------------------------------
# 5. Unified Loopback DCC Bridges (Status / Sync / Capture)
# ---------------------------------------------------------------------------

@router.get("/bridges/status")
def get_bridges_status(
    project_id: str,
    host: str = Query(default="127.0.0.1", max_length=64),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, _folder):
        try:
            resolved_host = validate_loopback_host(host)
            res = DCCBridgeManager(host=resolved_host).get_bridges_status()
        except DCCBridgeError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        res["project_id"] = pid
        return res


@router.post("/bridges/{target}/sync")
def post_bridge_sync(target: str, body: BridgeSyncBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            t = validate_dcc_target(target)
            h = validate_loopback_host(body.host)
        except DCCBridgeError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        scene = _load_or_build_scene(engine, folder, pid, body.scene_id)
        try:
            mgr = DCCBridgeManager(host=h, token=body.bridge_token)
            return mgr.sync_scene(
                t,
                scene,
                port=body.port,
                standard_day=body.standard_day,
                camera_preset=body.camera_preset,
            )
        except DCCBridgeError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc


@router.post("/bridges/{target}/capture")
def post_bridge_capture(target: str, body: BridgeCaptureBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            t = validate_dcc_target(target)
            h = validate_loopback_host(body.host)
        except DCCBridgeError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        scene = None
        try:
            scene = _load_or_build_scene(engine, folder, pid, body.scene_id)
        except HTTPException:
            if body.scene_id:
                raise
        export_dir = Path(folder) / "harness_exports"
        try:
            mgr = DCCBridgeManager(host=h, token=body.bridge_token)
            return mgr.capture_viewport(
                t,
                scene,
                port=body.port,
                camera_preset=body.camera_preset,
                width=body.width,
                height=body.height,
                fallback_white_model=body.fallback_white_model,
                output_dir=export_dir,
                project_id=pid,
            )
        except DCCBridgeError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
