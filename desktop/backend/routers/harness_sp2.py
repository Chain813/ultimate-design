"""SP2 Harness router: S2 quantitative diagnosis, YAML/RAG rule checker, and field evidence loop."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from shapely import force_2d, union_all
from shapely.geometry import mapping

from desktop.backend import project_materials as pm
from desktop.backend.boundary_export import _decode, _snapshot
from desktop.backend.deps import verify_session_token
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_s5.course_templates import enforce_course_policy
from desktop.backend.harness_sp1.store import ProposalTreeStore, StoreError
from desktop.backend.harness_sp2.evidence_loop import (
    FieldEvidenceStore,
    jump_to_material_paragraph,
    list_project_materials,
    render_numbered_survey_map,
    search_project_materials,
)
from desktop.backend.harness_sp2.rules_engine import (
    evaluate_rules_and_rag,
    explain_rules_with_deepseek,
    load_rules_catalog,
)
from desktop.backend.harness_sp2.s2_quantitative import (
    explain_diagnosis_with_deepseek,
    run_quantitative_diagnosis,
)
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-sp2",
    tags=["harness-sp2"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DiagnosisRunBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    project_version: int = Field(ge=0)
    boundary_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    analysis_polygon: dict[str, Any] | None = None
    buffer_m: float = Field(default=0.0, ge=0.0, le=500.0)
    max_distance_m: float = Field(default=20.0, gt=0.0, le=100.0)
    top_pct: float = Field(default=20.0, gt=0.0, le=100.0)
    low_gvi_pct: float = Field(default=15.0, ge=0.0, le=100.0)
    max_results: int = Field(default=5, ge=1, le=50)
    high_mpi_threshold: float = Field(default=60.0, ge=0.0, le=100.0)
    use_deepseek_summary: StrictBool = False
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False


class RulesCheckBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    skill_id: Literal["renewal_variants", "street_diagnosis", "neighborhood_15min", "massing_study"] = "renewal_variants"
    metrics: dict[str, Any] = Field(default_factory=dict)
    planning_conditions: dict[str, Any] = Field(default_factory=dict)
    source_study_id: str | None = Field(default=None, max_length=128)
    source_node_id: str | None = Field(default=None, max_length=128)
    rag_query: str | None = Field(default=None, max_length=200)
    top_k: int = Field(default=5, ge=1, le=12)
    use_deepseek_summary: StrictBool = False
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False


class MaterialSearchBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    query: str = Field(min_length=1, max_length=64)


class SurveyMapBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    project_version: int = Field(ge=0)
    boundary_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    survey_items: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    title: str = Field(default="Field Survey Map", min_length=1, max_length=80)
    format: Literal["png", "json"] = "png"


class EvidenceBackfillBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    target_ref: str = Field(min_length=1, max_length=128)
    verification_status: Literal["field_verified", "document_supported", "unverified", "conflict"]
    notes: str = Field(min_length=1, max_length=500)
    anchor_id: str | None = Field(default=None, max_length=128)
    access: Literal["open", "closed", "unknown"] | None = None
    open_conditions: str | None = Field(default=None, max_length=120)
    protection_status: Literal["clear", "protected", "unknown"] | None = None
    photo_name: str | None = Field(default=None, max_length=120)
    photo_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    photo_size_bytes: int | None = Field(default=None, ge=0, le=100 * 1024 * 1024)
    material_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    material_block: int | None = Field(default=None, ge=1, le=100000)
    material_start: int | None = Field(default=None, ge=0)
    material_end: int | None = Field(default=None, ge=1)
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: int | None = Field(default=None, ge=0)


@contextmanager
def _project_locked(project_id: str):
    engine, pid, folder = active_project(project_id)
    try:
        with engine._get_project_lock(pid), engine._lock:
            _active_dir(engine, pid)
            yield engine, pid, folder
    except (LayerConflict, OSError, ValueError, KeyError):
        raise HTTPException(409, detail="PROJECT_CHANGED") from None


def _assert_fresh_boundary(engine, project_id: str, project_version: int, boundary_revision: str) -> None:
    vp = engine.get_project_viewport(project_id)
    if (engine.get_project_version(project_id) != project_version
            or vp.get("fit_source") != "boundary"
            or vp.get("fit_revision") != boundary_revision):
        raise HTTPException(409, detail="STALE_PROJECT_BOUNDARY")


def _wrap_errors(fn):
    try:
        return fn()
    except StoreError as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from None
    except pm.NotFound:
        raise HTTPException(404, detail="MATERIAL_NOT_FOUND") from None
    except pm.SearchTimeout:
        raise HTTPException(504, detail="MATERIAL_SEARCH_TIMEOUT") from None
    except LayerConflict:
        raise HTTPException(409, detail="PROJECT_CHANGED") from None
    except ContractError as exc:
        code = 422 if exc.code == "OUTBOUND_CONSENT_REQUIRED" else 502
        raise HTTPException(code, detail=exc.code) from None


def _resolve_verified_rules_metrics(
    folder,
    pid: str,
    *,
    source_study_id: str | None,
    source_node_id: str | None,
    client_metrics: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind rule-check metrics to a server artifact when provided, or mark caller metrics client_declared."""
    if source_study_id:
        from desktop.backend.harness_s4.engine import MassingStudyStore

        studies = MassingStudyStore(folder, pid).list_studies(limit=100)
        matched = next((s for s in studies if s.get("study_id") == source_study_id), None)
        if matched is None:
            raise StoreError("SOURCE_ARTIFACT_NOT_FOUND", 404)
        comp = matched.get("comparison") or {}
        sel = "B" if str(comp.get("selected_variant") or "A").strip().upper() == "B" else "A"
        chosen = comp.get("variant_b" if sel == "B" else "variant_a") or {}
        m = dict(chosen.get("metrics") or {})
        merged = {
            "far": m.get("far"),
            "building_density_pct": m.get("building_density_pct"),
            "height_m": m.get("max_height_m"),
            "green_ratio_pct": m.get("green_open_ratio_pct"),
            "setback_m": (chosen.get("params") or {}).get("setback_m"),
            "discussion_removal_ratio_pct": m.get("demolition_ratio_pct"),
            "protected_conflict_count": m.get("protected_conflict_count"),
        }
        # Only expose non-None keys from the server artifact
        server_metrics = {k: v for k, v in merged.items() if v is not None}
        return server_metrics, {
            "server_verified": True,
            "metrics_source": "server_artifact",
            "artifact_kind": "massing_study",
            "artifact_id": source_study_id,
        }

    if source_node_id:
        node = ProposalTreeStore(folder, pid).get_node(source_node_id)
        node_metrics = dict(node.get("metrics") or {})
        return node_metrics, {
            "server_verified": bool((node.get("payload") or {}).get("server_verified", False)),
            "metrics_source": "server_artifact" if (node.get("payload") or {}).get("server_verified") else "tree_node",
            "artifact_kind": "proposal_tree_node",
            "artifact_id": source_node_id,
        }

    return dict(client_metrics or {}), {
        "server_verified": False,
        "metrics_source": "client_declared",
        "artifact_kind": None,
        "artifact_id": None,
    }


# ---------------------------------------------------------------------------
# 1. S2 Quantitative Diagnosis (road_syntax_v2 + GVI + AHP-MPI)
# ---------------------------------------------------------------------------

@router.post("/diagnosis/run")
def diagnosis_run(body: DiagnosisRunBody):
    with _project_locked(body.project_id) as (engine, pid, folder):
        _wrap_errors(
            lambda: enforce_course_policy(
                folder,
                pid,
                skill_id="street_diagnosis",
                ai_mode="deepseek_redacted" if body.use_deepseek_summary else None,
            )
        )
        _assert_fresh_boundary(engine, pid, body.project_version, body.boundary_revision)
        receipt = run_quantitative_diagnosis(
            engine,
            pid,
            body.boundary_revision,
            body.project_version,
            analysis_polygon=body.analysis_polygon,
            buffer_m=body.buffer_m,
            max_distance_m=body.max_distance_m,
            top_pct=body.top_pct,
            low_gvi_pct=body.low_gvi_pct,
            max_results=body.max_results,
            high_mpi_threshold=body.high_mpi_threshold,
        )
    if body.use_deepseek_summary:
        receipt["ai_commentary"] = _wrap_errors(
            lambda: explain_diagnosis_with_deepseek(
                receipt,
                opt_in=body.allow_remote_summary,
                public_data=body.public_data_confirmed,
            )
        )
    from desktop.backend.harness_figures import maybe_record_tool_figure
    fig = maybe_record_tool_figure(
        project_dir=folder,
        project_id=pid,
        tool_name="run_s2_quantitative_diagnosis",
        raw_result=receipt,
        overlay_geojson=receipt.get("overlay_geojson") if isinstance(receipt, dict) else None,
        origin="ai_edited" if body.use_deepseek_summary else "human",
    )
    if fig is not None and isinstance(receipt, dict):
        receipt["figure"] = fig
    return receipt


# ---------------------------------------------------------------------------
# 2. YAML Rules Catalog + RAG-Grounded Compliance Checker
# ---------------------------------------------------------------------------

@router.get("/rules/catalog")
def rules_catalog():
    return load_rules_catalog()


@router.post("/rules/check")
def rules_check(body: RulesCheckBody):
    engine, pid, folder = active_project(body.project_id)
    _wrap_errors(
        lambda: enforce_course_policy(
            folder,
            pid,
            skill_id=body.skill_id,
            ai_mode="deepseek_redacted" if body.use_deepseek_summary else None,
        )
    )
    resolved_metrics, provenance = _wrap_errors(
        lambda: _resolve_verified_rules_metrics(
            folder,
            pid,
            source_study_id=body.source_study_id,
            source_node_id=body.source_node_id,
            client_metrics=body.metrics,
        )
    )
    result = _wrap_errors(
        lambda: evaluate_rules_and_rag(
            engine,
            pid,
            skill_id=body.skill_id,
            metrics=resolved_metrics,
            planning_conditions=body.planning_conditions,
            rag_query=body.rag_query,
            top_k=body.top_k,
        )
    )
    result["server_verified"] = provenance["server_verified"]
    result["metrics_source"] = provenance["metrics_source"]
    result["provenance"] = provenance
    if body.use_deepseek_summary:
        result["ai_commentary"] = _wrap_errors(
            lambda: explain_rules_with_deepseek(
                result,
                opt_in=body.allow_remote_summary,
                public_data=body.public_data_confirmed,
            )
        )
    return result


# ---------------------------------------------------------------------------
# 3. Evidence Jump to project-materials.duckdb, Numbered Survey Map & Backfill
# ---------------------------------------------------------------------------

@router.get("/evidence/materials")
def evidence_materials_list(project_id: str):
    engine, pid, _folder = active_project(project_id)
    return _wrap_errors(lambda: list_project_materials(engine, pid))


@router.post("/evidence/materials/search")
def evidence_materials_search(body: MaterialSearchBody):
    engine, pid, _folder = active_project(body.project_id)
    return _wrap_errors(lambda: search_project_materials(engine, pid, body.query))


@router.get("/evidence/materials/{material_id}/jump")
def evidence_materials_jump(
    material_id: str,
    project_id: str,
    block_number: int | None = None,
    start: int | None = None,
    end: int | None = None,
):
    engine, pid, _folder = active_project(project_id)
    return _wrap_errors(
        lambda: jump_to_material_paragraph(
            engine,
            pid,
            material_id,
            block_number=block_number,
            start=start,
            end=end,
        )
    )


@router.post("/evidence/survey-map")
def evidence_survey_map(body: SurveyMapBody):
    with _project_locked(body.project_id) as (engine, pid, _folder):
        _assert_fresh_boundary(engine, pid, body.project_version, body.boundary_revision)
        rows = _snapshot(engine, pid, body.boundary_revision)
        boundary_geom = union_all([force_2d(x) for x in _decode(rows)])
        boundary_geojson = mapping(boundary_geom)
        roads: list[dict[str, Any]] = []
        buildings: list[dict[str, Any]] = []
        with closing(engine._connections[pid].cursor()) as db:
            if engine._table_exists(db, "roads"):
                roads = [
                    json.loads(raw)
                    for (raw,) in db.execute(
                        "SELECT ST_AsGeoJSON(geom) FROM main.roads WHERE geom IS NOT NULL AND ST_IsValid(geom) AND ST_Intersects(geom, ST_GeomFromText(?)) LIMIT 300",
                        [boundary_geom.wkt],
                    ).fetchall()
                ]
            if engine._table_exists(db, "buildings"):
                buildings = [
                    json.loads(raw)
                    for (raw,) in db.execute(
                        "SELECT ST_AsGeoJSON(geom) FROM main.buildings WHERE geom IS NOT NULL AND ST_IsValid(geom) AND ST_Intersects(geom, ST_GeomFromText(?)) LIMIT 300",
                        [boundary_geom.wkt],
                    ).fetchall()
                ]

    items = body.survey_items
    if body.format == "json":
        return {
            "status": "ok",
            "project_id": body.project_id,
            "boundary_revision": body.boundary_revision,
            "count": len(items),
            "items": [
                {
                    "survey_no": int(it.get("survey_no") or idx),
                    "feature_ref": it.get("feature_ref"),
                    "kind": it.get("kind"),
                    "reason_code": it.get("reason_code"),
                    "coord": it.get("coord"),
                    "next_action": it.get("next_action"),
                }
                for idx, it in enumerate(items, 1)
            ],
        }

    png_bytes = render_numbered_survey_map(
        boundary_geojson,
        items,
        context_roads=roads,
        context_buildings=buildings,
        title=body.title,
    )
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Content-Disposition": 'attachment; filename="field_survey_numbered_map.png"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/evidence/records")
def evidence_records_list(project_id: str, limit: int = 100):
    with _project_locked(project_id) as (_engine, pid, folder):
        return _wrap_errors(lambda: FieldEvidenceStore(folder, pid).list_records(limit=limit))


@router.post("/evidence/backfill")
def evidence_backfill(body: EvidenceBackfillBody):
    with _project_locked(body.project_id) as (_engine, pid, folder):
        return _wrap_errors(
            lambda: FieldEvidenceStore(folder, pid).record_backfill(
                target_ref=body.target_ref,
                verification_status=body.verification_status,
                notes=body.notes,
                anchor_id=body.anchor_id,
                access=body.access,
                open_conditions=body.open_conditions,
                protection_status=body.protection_status,
                photo_name=body.photo_name,
                photo_sha256=body.photo_sha256,
                photo_size_bytes=body.photo_size_bytes,
                material_id=body.material_id,
                material_block=body.material_block,
                material_start=body.material_start,
                material_end=body.material_end,
                boundary_revision=body.boundary_revision,
                project_version=body.project_version,
            )
        )
