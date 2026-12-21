"""SP4 Harness router: S6 Stage 11 phasing sync, thematic boards, camera comparison, Verifier 5 DOCX, CGCS2000 vectors."""
from __future__ import annotations

import base64
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_s5.course_templates import enforce_course_policy
from desktop.backend.harness_s6.camera_compare import compare_camera_params, compose_camera_comparison_png
from desktop.backend.harness_s6.cartography import render_thematic_board
from desktop.backend.harness_s6.narrative_v5 import (
    build_narrative_docx,
    draft_narrative_with_deepseek,
    verify_and_fill_narrative,
)
from desktop.backend.harness_s6.phasing_sync import build_phasing_diff, commit_phasing_sync
from desktop.backend.harness_s6.vector_export import export_vector_cgcs2000
from desktop.backend.harness_sp1.store import StoreError

router = APIRouter(
    prefix="/api/v1/harness-s6",
    tags=["harness-s6"],
    dependencies=[Depends(verify_session_token)],
)


def _enforce_policy(folder, pid: str, *, skill_id: str | None = None, ai_mode: str | None = None) -> None:
    try:
        enforce_course_policy(folder, pid, skill_id=skill_id, ai_mode=ai_mode)
    except StoreError as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from None


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhasingCommitBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    target_plot_id: str | int | None = None
    accepted_edits: list[dict[str, Any]] = Field(min_length=1)
    human_reviewed: StrictBool = False
    preserve_unselected_manual: StrictBool = False
    confirm_write_stage11: StrictBool = False


class ThematicBoardBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    title: str = Field(default="城市设计专题对比板", min_length=1, max_length=80)
    panels: list[dict[str, Any]] = Field(min_length=1, max_length=4)
    format: Literal["png", "svg", "pdf"] = "png"
    width_px: int = Field(default=1400, ge=400, le=4000)
    height_px: int = Field(default=800, ge=300, le=4000)
    dpi: int = Field(default=150, ge=72, le=300)
    origin: Literal["human", "ai", "ai_edited"] = "human"
    data_source_note: str = Field(default="", max_length=160)


class CameraCheckBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    white_camera: dict[str, Any]
    render_camera: dict[str, Any]
    white_model_png_b64: str | None = None
    ai_render_png_b64: str | None = None
    model_name: str = "gemini-nano-banana-3"


class NarrativeV5Body(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    title: str = Field(default="城市设计方案比选说明书（草稿）", min_length=1, max_length=100)
    template_text: str = Field(default="", max_length=2000)
    metric_receipt: dict[str, Any]
    units: dict[str, str] = Field(default_factory=dict)
    origin: Literal["human", "ai", "ai_edited"] = "ai"
    use_deepseek_draft: StrictBool = False
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False
    context_summary: str = Field(default="", max_length=160)
    export_docx: StrictBool = False


class VectorExportBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    features: dict[str, Any]
    format: Literal["gpkg", "geojson", "shp", "dxf"] = "gpkg"
    crs_mode: Literal["cgcs2000_3deg", "cgcs2000_6deg", "cgcs2000_geo"] = "cgcs2000_3deg"
    explicit_epsg: str | None = None
    origin: Literal["human", "ai", "ai_edited"] = "human"
    layer_name: str = Field(default="harness_proposal", min_length=1, max_length=32)
    return_receipt_only: StrictBool = False


@router.get("/stage11/diff")
def get_stage11_diff(project_id: str) -> dict[str, Any]:
    _engine, pid, folder = active_project(project_id)
    return build_phasing_diff(pid, folder)


@router.post("/stage11/commit")
def post_stage11_commit(body: PhasingCommitBody) -> dict[str, Any]:
    _engine, pid, _folder = active_project(body.project_id)
    return commit_phasing_sync(
        pid,
        revision=body.revision,
        target_plot_id=body.target_plot_id,
        accepted_edits=body.accepted_edits,
        human_reviewed=body.human_reviewed,
        preserve_unselected_manual=body.preserve_unselected_manual,
        confirm_write_stage11=body.confirm_write_stage11,
    )


@router.post("/cartography/export")
def post_cartography_export(body: ThematicBoardBody):
    _engine, pid, folder = active_project(body.project_id)
    if body.origin in ("ai", "ai_edited"):
        _enforce_policy(folder, pid, ai_mode="deepseek_redacted")
    try:
        raw, meta = render_thematic_board(
            body.panels,
            title=body.title,
            fmt=body.format,
            width_px=body.width_px,
            height_px=body.height_px,
            dpi=body.dpi,
            origin=body.origin,
            project_id=pid,
            data_source_note=body.data_source_note,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    media = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}[body.format]
    return Response(
        content=raw,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="thematic-board.{body.format}"',
            "X-UD-GB45438-Standard": meta["gb45438"]["standard"],
            "X-UD-GB45438-AI": str(meta["gb45438"]["ai_generated"]).lower(),
        },
    )


@router.post("/camera-compare")
def post_camera_compare(body: CameraCheckBody) -> dict[str, Any]:
    _engine, pid, folder = active_project(body.project_id)
    if body.white_model_png_b64 and body.ai_render_png_b64:
        _enforce_policy(folder, pid, ai_mode="deepseek_redacted")
    parity = compare_camera_params(body.white_camera, body.render_camera)
    if body.white_model_png_b64 and body.ai_render_png_b64:
        try:
            w_bytes = base64.b64decode(body.white_model_png_b64)
            r_bytes = base64.b64decode(body.ai_render_png_b64)
            stamped, meta = compose_camera_comparison_png(
                w_bytes, r_bytes, body.white_camera, body.render_camera,
                project_id=pid, model_name=body.model_name,
            )
            return {
                **parity,
                "composite_png_b64": base64.b64encode(stamped).decode("ascii"),
                "gb45438": meta["gb45438"],
            }
        except Exception as exc:
            raise HTTPException(422, f"对照图拼装失败：{exc}") from exc
    return parity


@router.post("/narrative/verify")
def post_narrative_v5(body: NarrativeV5Body):
    _engine, pid, folder = active_project(body.project_id)
    if body.use_deepseek_draft:
        _enforce_policy(folder, pid, ai_mode="deepseek_redacted")
    try:
        if body.use_deepseek_draft:
            res = draft_narrative_with_deepseek(
                body.metric_receipt,
                units=body.units,
                context_summary=body.context_summary,
                project_id=pid,
                opt_in=body.allow_remote_summary,
                public_data=body.public_data_confirmed,
            )
        else:
            res = verify_and_fill_narrative(
                body.template_text,
                body.metric_receipt,
                units=body.units,
                origin=body.origin,
                project_id=pid,
            )
    except ContractError as exc:
        status = 403 if str(exc) == "OUTBOUND_CONSENT_REQUIRED" else 422
        raise HTTPException(status, str(exc)) from exc

    if body.export_docx:
        docx_bytes, gb = build_narrative_docx(
            body.title,
            res,
            body.metric_receipt,
            units=body.units,
            origin="ai" if body.use_deepseek_draft else body.origin,
            project_id=pid,
        )
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={
                "Content-Disposition": 'attachment; filename="harness-report-draft.docx"',
                "X-UD-GB45438-Standard": gb["standard"],
            },
        )
    return res


@router.post("/vector/export")
def post_vector_export(body: VectorExportBody):
    _engine, pid, _folder = active_project(body.project_id)
    try:
        payload, filename, media_type, receipt = export_vector_cgcs2000(
            body.features,
            fmt=body.format,
            crs_mode=body.crs_mode,
            explicit_epsg=body.explicit_epsg,
            origin=body.origin,
            project_id=pid,
            layer_name=body.layer_name,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.return_receipt_only:
        return receipt
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-UD-Target-CRS": receipt["target_crs"],
            "X-UD-Roundtrip-Passed": "true",
            "X-UD-GB45438-Standard": receipt["gb45438"]["standard"],
        },
    )
