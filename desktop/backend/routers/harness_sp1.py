"""SP1 Harness workstation router: real-project drafts, working anchors, human spatial_ops and proposal tree."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from shapely import force_2d, union_all
from shapely.geometry import mapping

from desktop.backend.boundary_export import _decode, _snapshot
from desktop.backend.deps import verify_session_token
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_sp1.drafts import (
    compile_verified_r0_site_data,
    compile_verified_r1_survey,
    extract_project_draft,
)
from desktop.backend.harness_sp1.spatial_ops import run_spatial_op
from desktop.backend.harness_sp1.store import (
    ANCHOR_GEOM_TYPES,
    ProposalTreeStore,
    SpatialOpLogStore,
    StoreError,
    WorkingAnchorStore,
    snap_geometry,
)
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-sp1",
    tags=["harness-sp1"],
    dependencies=[Depends(verify_session_token)],
)

AnchorKind = Literal[
    "gate",
    "courtyard",
    "corridor",
    "survey_point",
    "locked",
    "work_point",
    "work_line",
    "work_polygon",
]
SkillId = Literal[
    "renewal_variants",
    "street_diagnosis",
    "neighborhood_15min",
    "massing_study",
    "negotiation",
]
OriginKind = Literal["human", "ai", "ai_edited"]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftExtractBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    project_version: int = Field(ge=0)
    boundary_revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class DraftCompileBody(DraftExtractBody):
    review: dict[str, Any]


class AnchorCreateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    kind: AnchorKind
    label: str = Field(min_length=1, max_length=120)
    geometry: dict[str, Any]
    properties: dict[str, Any] | None = None
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: int | None = Field(default=None, ge=0)
    expected_revision: int | None = Field(default=None, ge=0)
    anchor_id: str | None = Field(default=None, max_length=128)


class AnchorUpdateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    label: str | None = Field(default=None, min_length=1, max_length=120)
    geometry: dict[str, Any] | None = None
    properties: dict[str, Any] | None = None
    expected_revision: int | None = Field(default=None, ge=0)


class AnchorRevBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    expected_revision: int | None = Field(default=None, ge=0)


class SnapBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    geometry: dict[str, Any]
    snap_layers: list[Literal["boundary", "roads", "buildings", "anchors"]] = Field(
        default_factory=lambda: ["boundary", "roads", "buildings", "anchors"],
        min_length=1,
        max_length=4,
    )
    tolerance_m: float = Field(default=5.0, ge=0.1, le=100.0)


class SpatialOpRunBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    op: Literal[
        "measure",
        "buffer",
        "clip",
        "overlay",
        "dissolve",
        "spatial_join_nearest",
        "aggregate_stats",
        "split_polygon",
        "merge_polygons",
        "check_offset",
        "shortest_walk",
        "screen_crs",
    ]
    params: dict[str, Any] = Field(default_factory=dict)
    triggered_by: str = "human"
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: int | None = Field(default=None, ge=0)
    save_as_anchor: StrictBool = False
    save_anchor_kind: AnchorKind = "work_polygon"
    save_anchor_label: str | None = Field(default=None, max_length=120)


class TreeRegisterBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    skill_id: SkillId
    run_ref: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=120)
    snapshot_digest: str = Field(min_length=8, max_length=128)
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: int | None = Field(default=None, ge=0)
    parent_node_id: str | None = Field(default=None, max_length=128)
    branch_label: str = Field(default="main", min_length=1, max_length=60)
    origin: OriginKind = "human"
    status: str = Field(default="saved", min_length=1, max_length=40)
    metrics: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)


class TreeForkBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    title: str = Field(min_length=1, max_length=120)
    branch_label: str | None = Field(default=None, max_length=60)
    notes: str = Field(default="", max_length=400)
    payload_patch: dict[str, Any] | None = None
    metrics_override: dict[str, Any] | None = None


class TreeCompareBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    left_node_id: str = Field(min_length=1, max_length=128)
    right_node_id: str = Field(min_length=1, max_length=128)


class TreeRollbackBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    title: str | None = Field(default=None, max_length=120)


@contextmanager
def _project(project_id: str):
    engine, pid, folder = active_project(project_id)
    try:
        with engine._get_project_lock(pid), engine._lock:
            _active_dir(engine, pid)
            yield engine, pid, folder
    except (LayerConflict, OSError, ValueError, KeyError):
        raise HTTPException(409, detail="PROJECT_CHANGED") from None


def _run_store(fn):
    try:
        return fn()
    except StoreError as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from None


def _assert_fresh_boundary(engine, project_id: str, project_version: int, boundary_revision: str) -> None:
    vp = engine.get_project_viewport(project_id)
    if (engine.get_project_version(project_id) != project_version
            or vp.get("fit_source") != "boundary"
            or vp.get("fit_revision") != boundary_revision):
        raise HTTPException(409, detail="STALE_PROJECT_BOUNDARY")


def _collect_snap_targets(engine, project_id: str, folder, snap_layers: list[str]) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    if "anchors" in snap_layers:
        for item in WorkingAnchorStore(folder, project_id).list()["items"]:
            targets.append({"type": "Feature", "geometry": item["geometry"], "properties": {"layer": "anchors"}})
    with closing(engine._connections[project_id].cursor()) as db:
        if "boundary" in snap_layers and engine._table_exists(db, "boundary"):
            for (raw,) in db.execute("SELECT ST_AsGeoJSON(geom) FROM main.boundary WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 20").fetchall():
                targets.append({"type": "Feature", "geometry": json.loads(raw), "properties": {"layer": "boundary"}})
        if "roads" in snap_layers and engine._table_exists(db, "roads"):
            for (raw,) in db.execute("SELECT ST_AsGeoJSON(geom) FROM main.roads WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 300").fetchall():
                targets.append({"type": "Feature", "geometry": json.loads(raw), "properties": {"layer": "roads"}})
        if "buildings" in snap_layers and engine._table_exists(db, "buildings"):
            for (raw,) in db.execute("SELECT ST_AsGeoJSON(geom) FROM main.buildings WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 300").fetchall():
                targets.append({"type": "Feature", "geometry": json.loads(raw), "properties": {"layer": "buildings"}})
    return targets


# ---------------------------------------------------------------------------
# 1. Real-Project Draft Extraction & Explicit Verification Compilers
# ---------------------------------------------------------------------------

@router.post("/draft/extract")
def draft_extract(body: DraftExtractBody):
    with _project(body.project_id) as (engine, pid, folder):
        _assert_fresh_boundary(engine, pid, body.project_version, body.boundary_revision)
        return extract_project_draft(engine, pid, body.boundary_revision, body.project_version, folder)


@router.post("/draft/compile-r0")
def draft_compile_r0(body: DraftCompileBody):
    from desktop.backend.harness_r0.field_data import with_field_data
    from desktop.backend.harness_r0.scope import _scope_build

    with _project(body.project_id) as (engine, pid, folder):
        _assert_fresh_boundary(engine, pid, body.project_version, body.boundary_revision)
        draft = extract_project_draft(engine, pid, body.boundary_revision, body.project_version, folder)
        site_data = compile_verified_r0_site_data(draft, body.review)
        # Validate against live R0 scope + with_field_data if buildings are present so UI gets immediate feedback.
        validated_scope_ok = False
        validation_note = "已按 R0 现场资料格式编译。"
        try:
            live_scope = _scope_build(engine, pid, body.boundary_revision, body.project_version, "renewal_variants")
            merged = with_field_data(live_scope, site_data)
            validated_scope_ok = bool(merged.get("field_ref"))
            validation_note = "已通过 R0 核验校验，可直接用于拆改留双方案推演。"
        except HTTPException as exc:
            # If project lacks explicit buildings layer yet, surface note without silently faking validation.
            validation_note = str(exc.detail)
        return {
            "status": "ok",
            "validated_against_live_scope": validated_scope_ok,
            "validation_note": validation_note,
            "site_data": site_data,
        }


@router.post("/draft/compile-r1")
def draft_compile_r1(body: DraftCompileBody):
    from desktop.backend.harness_r1.gis_tools import inventory

    with _project(body.project_id) as (engine, pid, folder):
        _assert_fresh_boundary(engine, pid, body.project_version, body.boundary_revision)
        draft = extract_project_draft(engine, pid, body.boundary_revision, body.project_version, folder)
        survey = compile_verified_r1_survey(draft, body.review)
        inv_scope = {
            "crs": "EPSG:4326",
            "scope_ref": "draft_preview",
            "boundary": draft["boundary"],
            **survey,
        }
        inv = inventory(inv_scope)
        return {
            "status": "ok",
            "inventory": inv,
            "survey": survey,
        }


# ---------------------------------------------------------------------------
# 2. Isolated Working Anchors (Light Editor Persistence + Undo/Redo + Snap)
# ---------------------------------------------------------------------------

@router.get("/anchors")
def list_anchors(project_id: str):
    with _project(project_id) as (_, pid, folder):
        return _run_store(lambda: WorkingAnchorStore(folder, pid).list())


@router.post("/anchors")
def create_anchor(body: AnchorCreateBody):
    with _project(body.project_id) as (_, pid, folder):
        return _run_store(lambda: WorkingAnchorStore(folder, pid).create(
            kind=body.kind,
            label=body.label,
            geometry=body.geometry,
            properties=body.properties,
            boundary_revision=body.boundary_revision,
            project_version=body.project_version,
            expected_revision=body.expected_revision,
            anchor_id=body.anchor_id,
        ))


@router.put("/anchors/{anchor_id}")
def update_anchor(anchor_id: str, body: AnchorUpdateBody):
    with _project(body.project_id) as (_, pid, folder):
        return _run_store(lambda: WorkingAnchorStore(folder, pid).update(
            anchor_id,
            label=body.label,
            geometry=body.geometry,
            properties=body.properties,
            expected_revision=body.expected_revision,
        ))


@router.delete("/anchors/{anchor_id}")
def delete_anchor(anchor_id: str, project_id: str, expected_revision: int | None = None):
    with _project(project_id) as (_, pid, folder):
        return _run_store(lambda: WorkingAnchorStore(folder, pid).delete(
            anchor_id,
            expected_revision=expected_revision,
        ))


@router.post("/anchors/undo")
def undo_anchors(body: AnchorRevBody):
    with _project(body.project_id) as (_, pid, folder):
        return _run_store(lambda: WorkingAnchorStore(folder, pid).undo(expected_revision=body.expected_revision))


@router.post("/anchors/redo")
def redo_anchors(body: AnchorRevBody):
    with _project(body.project_id) as (_, pid, folder):
        return _run_store(lambda: WorkingAnchorStore(folder, pid).redo(expected_revision=body.expected_revision))


@router.post("/anchors/snap")
def snap_anchor_geometry(body: SnapBody):
    with _project(body.project_id) as (engine, pid, folder):
        targets = _collect_snap_targets(engine, pid, folder, body.snap_layers)
        return _run_store(lambda: snap_geometry(body.geometry, targets, tolerance_m=body.tolerance_m))


# ---------------------------------------------------------------------------
# 3. Human-Only Deterministic spatial_ops Toolbox
# ---------------------------------------------------------------------------

@router.post("/spatial-ops/run")
def run_spatial_op_route(body: SpatialOpRunBody):
    if body.triggered_by != "human":
        raise HTTPException(403, detail="HUMAN_TRIGGER_REQUIRED")
    with _project(body.project_id) as (engine, pid, folder):
        params = dict(body.params)
        # Allow convenient "use_project_boundary": true for clip/measure/overlay without duplicating large GeoJSON
        if params.pop("use_project_boundary", False):
            vp = engine.get_project_viewport(pid)
            rev = body.boundary_revision or vp.get("fit_revision")
            if vp.get("fit_source") != "boundary" or not rev:
                raise HTTPException(422, detail="CONFIRMED_BOUNDARY_REQUIRED")
            rows = _snapshot(engine, pid, rev)
            b_geom = mapping(union_all([force_2d(x) for x in _decode(rows)]))
            if body.op == "clip":
                params["mask_geometry"] = b_geom
            elif body.op == "measure" and not params.get("geometries"):
                params["geometries"] = [{"type": "Feature", "geometry": b_geom, "properties": {"feature_ref": "project_boundary"}}]
            elif body.op == "overlay" and not params.get("right_geometries"):
                params["right_geometries"] = [{"type": "Feature", "geometry": b_geom, "properties": {"feature_ref": "project_boundary"}}]

        result = run_spatial_op(body.op, params, triggered_by=body.triggered_by)

        saved_anchor_id = None
        if body.save_as_anchor and result.get("status") == "ok":
            feats = (result.get("features") or {}).get("features") or []
            geom_to_save = result.get("geometry") or (feats[0]["geometry"] if feats else None)
            if geom_to_save is not None:
                gtype = geom_to_save.get("type")
                kind = body.save_anchor_kind
                if gtype not in ANCHOR_GEOM_TYPES.get(kind, ()):
                    kind = "work_polygon" if gtype in ("Polygon", "MultiPolygon") else ("work_line" if gtype == "LineString" else "work_point")
                created = _run_store(lambda: WorkingAnchorStore(folder, pid).create(
                    kind=kind,
                    label=body.save_anchor_label or f"工具箱_{body.op}",
                    geometry=geom_to_save,
                    properties={"origin": "human", "op": body.op},
                    boundary_revision=body.boundary_revision,
                    project_version=body.project_version,
                ))
                saved_anchor_id = created.get("anchor_id")

        op_id = _run_store(lambda: SpatialOpLogStore(folder, pid).append(
            op_name=body.op,
            params=params,
            result=result,
            boundary_revision=body.boundary_revision,
            project_version=body.project_version,
            saved_anchor_id=saved_anchor_id,
        ))
        return {**result, "op_id": op_id, "saved_anchor_id": saved_anchor_id}


@router.get("/spatial-ops/logs")
def list_spatial_op_logs(project_id: str, limit: int = 30):
    with _project(project_id) as (_, pid, folder):
        return {"items": _run_store(lambda: SpatialOpLogStore(folder, pid).list(limit=limit))}


# ---------------------------------------------------------------------------
# 4. Unified Proposal Tree (Register, Fork, Same-Baseline Compare, Rollback)
# ---------------------------------------------------------------------------

@router.get("/tree")
def list_tree(project_id: str):
    with _project(project_id) as (engine, pid, folder):
        vp = engine.get_project_viewport(pid)
        cur_b = vp.get("fit_revision") if vp.get("fit_source") == "boundary" else None
        cur_v = engine.get_project_version(pid)
        nodes = _run_store(lambda: ProposalTreeStore(folder, pid).list_nodes(
            current_boundary_revision=cur_b,
            current_project_version=cur_v,
        ))
        return {"project_id": pid, "project_version": cur_v, "boundary_revision": cur_b, "items": nodes}


def _verify_tree_registration_provenance(
    folder,
    pid: str,
    *,
    skill_id: str,
    run_ref: str,
    requested_origin: str,
) -> dict[str, Any]:
    """Bind Proposal Tree registrations to server-computed provenance metadata.

    Checks authoritative server stores (`harness_r0._runs`, `massing_studies`,
    `negotiation_rounds`) for `run_ref`:
    - When backed by a known server artifact, derives authoritative `origin` and rejects
      forged downgrades (e.g., claiming `origin="human"` on an AI-produced run/study!).
    - When no matching server artifact exists, marks `server_verified=False` and
      `metrics_source="client_declared"` so unverified caller metrics are never mistaken
      for server-verified computation.
    """
    # 1. Check live R0 in-memory run sessions
    try:
        from desktop.backend.routers import harness_r0 as r0_api

        with r0_api._runs_lock:
            sess = r0_api._runs.get(run_ref)
        if sess is not None and sess.request.project_id == pid:
            derived_origin = "human" if sess.request.mode == "manual" else "ai"
            if derived_origin == "ai" and requested_origin == "human":
                raise HTTPException(403, detail="FORGED_ORIGIN_NOT_ALLOWED")
            eff_origin = "ai_edited" if (derived_origin == "ai" and requested_origin == "ai_edited") else derived_origin
            return {
                "server_verified": True,
                "metrics_source": "server_artifact",
                "verified_artifact_kind": "r0_session",
                "verified_artifact_ref": run_ref,
                "effective_origin": eff_origin,
                "origin_verified": True,
            }
    except HTTPException:
        raise
    except Exception:
        pass

    # 2. Check persisted S4 massing studies
    if skill_id == "massing_study" or run_ref.startswith("s4_"):
        try:
            from desktop.backend.harness_s4.engine import MassingStudyStore

            studies = MassingStudyStore(folder, pid).list_studies(limit=100)
            st = next((s for s in studies if s.get("study_id") == run_ref), None)
            if st is not None:
                src_origin = str(st.get("origin") or "human")
                if src_origin in ("ai", "ai_edited") and requested_origin == "human":
                    raise HTTPException(403, detail="FORGED_ORIGIN_NOT_ALLOWED")
                eff_origin = "ai_edited" if (src_origin == "ai" and requested_origin == "ai_edited") else src_origin
                return {
                    "server_verified": True,
                    "metrics_source": "server_artifact",
                    "verified_artifact_kind": "massing_study",
                    "verified_artifact_ref": run_ref,
                    "effective_origin": eff_origin,
                    "origin_verified": True,
                }
        except HTTPException:
            raise
        except Exception:
            pass

    # 3. Check persisted S5 negotiation rounds
    if skill_id == "negotiation" or run_ref.startswith("neg_"):
        try:
            from desktop.backend.harness_s5.negotiation import NegotiationStore

            rounds = NegotiationStore(folder, pid).list_rounds(limit=100)
            rd = next((r for r in rounds if r.get("round_id") == run_ref), None)
            if rd is not None:
                return {
                    "server_verified": True,
                    "metrics_source": "server_artifact",
                    "verified_artifact_kind": "negotiation_round",
                    "verified_artifact_ref": run_ref,
                    "effective_origin": requested_origin,
                    "origin_verified": True,
                }
        except Exception:
            pass

    # Unbacked client-submitted registration: mark explicitly as unverified client_declared
    return {
        "server_verified": False,
        "metrics_source": "client_declared",
        "verified_artifact_kind": None,
        "verified_artifact_ref": None,
        "effective_origin": requested_origin,
        "origin_verified": False,
    }


@router.post("/tree/register")
def register_tree_node(body: TreeRegisterBody):
    with _project(body.project_id) as (_, pid, folder):
        prov = _verify_tree_registration_provenance(
            folder,
            pid,
            skill_id=body.skill_id,
            run_ref=body.run_ref,
            requested_origin=body.origin,
        )
        # Never allow caller payload to spoof server_verified or metrics_source
        clean_payload = {
            k: v
            for k, v in (body.payload or {}).items()
            if k not in ("server_verified", "metrics_source", "provenance")
        }
        clean_payload["server_verified"] = prov["server_verified"]
        clean_payload["metrics_source"] = prov["metrics_source"]
        clean_payload["provenance"] = {
            "server_verified": prov["server_verified"],
            "metrics_source": prov["metrics_source"],
            "verified_artifact_kind": prov["verified_artifact_kind"],
            "verified_artifact_ref": prov["verified_artifact_ref"],
            "origin_verified": prov["origin_verified"],
        }
        node = _run_store(lambda: ProposalTreeStore(folder, pid).register_node(
            skill_id=body.skill_id,
            run_ref=body.run_ref,
            title=body.title,
            snapshot_digest=body.snapshot_digest,
            boundary_revision=body.boundary_revision,
            project_version=body.project_version,
            parent_node_id=body.parent_node_id,
            branch_label=body.branch_label,
            origin=prov["effective_origin"],
            status=body.status,
            metrics=body.metrics,
            payload=clean_payload,
        ))
        return {
            **node,
            "server_verified": prov["server_verified"],
            "metrics_source": prov["metrics_source"],
        }


@router.post("/tree/{node_id}/fork")
def fork_tree_node(node_id: str, body: TreeForkBody):
    with _project(body.project_id) as (_, pid, folder):
        store = ProposalTreeStore(folder, pid)
        parent = _run_store(lambda: store.get_node(node_id))
        parent_payload = parent.get("payload") or {}
        has_override = bool(body.metrics_override)
        # Reject forged origin override embedded inside payload_patch
        patch_raw = dict(body.payload_patch or {})
        if "origin" in patch_raw and parent["origin"] in ("ai", "ai_edited") and patch_raw["origin"] == "human":
            raise HTTPException(403, detail="FORGED_ORIGIN_NOT_ALLOWED")
        patch_clean = {
            k: v
            for k, v in patch_raw.items()
            if k not in ("origin", "server_verified", "metrics_source", "provenance")
        }
        server_verified = bool(parent_payload.get("server_verified", False)) and not has_override
        metrics_source = (
            "client_declared"
            if has_override
            else str(parent_payload.get("metrics_source") or ("server_artifact" if server_verified else "client_declared"))
        )
        patch_clean["server_verified"] = server_verified
        patch_clean["metrics_source"] = metrics_source
        patch_clean["provenance"] = {
            "server_verified": server_verified,
            "metrics_source": metrics_source,
            "forked_from_node_id": parent["node_id"],
            "metrics_overridden_by_client": has_override,
        }
        node = _run_store(lambda: store.fork_node(
            node_id,
            title=body.title,
            branch_label=body.branch_label,
            notes=body.notes,
            payload_patch=patch_clean,
            metrics_override=body.metrics_override,
        ))
        return {
            **node,
            "server_verified": server_verified,
            "metrics_source": metrics_source,
        }


@router.post("/tree/compare")
def compare_tree_nodes(body: TreeCompareBody):
    with _project(body.project_id) as (_, pid, folder):
        return _run_store(lambda: ProposalTreeStore(folder, pid).compare_nodes(
            body.left_node_id,
            body.right_node_id,
        ))


@router.post("/tree/{node_id}/rollback")
def rollback_tree_node(node_id: str, body: TreeRollbackBody):
    with _project(body.project_id) as (_, pid, folder):
        return _run_store(lambda: ProposalTreeStore(folder, pid).rollback_node(
            node_id,
            title=body.title,
        ))
