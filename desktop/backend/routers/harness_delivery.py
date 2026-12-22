"""L5-C Full Report DOCX, 8-Layout PPTX & Dual-Track Video Delivery Router (`/api/v1/harness-delivery`).

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` at router level and bound via `active_project(project_id)`
  on EVERY endpoint.
- All JSON request bodies enforce `ConfigDict(extra="forbid")`.
- Strictly READ-ONLY on `workspace.duckdb`; all bundle metadata persists in `<project_dir>/harness-proposals.duckdb`
  and exported binary artifacts persist under `<project_dir>/harness_exports/delivery/`.
- Track 2 AI video generation (`POST /video/ai-generate`) strictly enforces HTTP 403
  `PAID_MEDIA_APPROVAL_REQUIRED` unless `confirm_paid_media is True`.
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
from desktop.backend.harness_delivery.deck_pptx import (
    generate_presentation_pptx,
    render_deck_preview_sheet,
)
from desktop.backend.harness_delivery.video_studio import (
    estimate_ai_video_cost,
    generate_ai_cinematic_video,
    render_local_flythrough_mp4,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_s6.compliance import GB45438_STANDARD
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-delivery",
    tags=["harness-delivery"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DossierBuildBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    title: str | None = Field(default=None, min_length=1, max_length=120)
    author: str | None = Field(default=None, min_length=1, max_length=80)
    institution: str | None = Field(default=None, min_length=1, max_length=100)
    generate_figures: StrictBool = True


class ReportDocxBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    title: str | None = Field(default=None, min_length=1, max_length=120)
    author: str | None = Field(default=None, min_length=1, max_length=80)
    institution: str | None = Field(default=None, min_length=1, max_length=100)
    mode: Literal["deterministic", "ai_assisted"] = "deterministic"
    origin: Literal["human", "ai", "ai_edited"] | None = None
    provider_mode: str = Field(default="auto", min_length=1, max_length=32)
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False
    return_receipt_only: StrictBool = False


class DeckPptxBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    title: str | None = Field(default=None, min_length=1, max_length=120)
    author: str | None = Field(default=None, min_length=1, max_length=80)
    institution: str | None = Field(default=None, min_length=1, max_length=100)
    origin: Literal["human", "ai", "ai_edited"] = "human"
    include_notes: StrictBool = True
    return_receipt_only: StrictBool = False


class DeckPreviewBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    title: str | None = Field(default=None, min_length=1, max_length=120)
    author: str | None = Field(default=None, min_length=1, max_length=80)
    institution: str | None = Field(default=None, min_length=1, max_length=100)


class LocalVideoBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    title: str | None = Field(default=None, min_length=1, max_length=120)
    author: str | None = Field(default=None, min_length=1, max_length=80)
    institution: str | None = Field(default=None, min_length=1, max_length=100)
    duration_sec: int = Field(default=6, ge=2, le=30)
    fps: int = Field(default=8, ge=4, le=24)
    width: int = Field(default=960, ge=480, le=1920)
    height: int = Field(default=540, ge=270, le=1080)
    standard_day: Literal["dahan", "dongzhi"] = "dahan"
    origin: Literal["human", "ai", "ai_edited"] = "human"
    return_receipt_only: StrictBool = False


class AiVideoEstimateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    resolution: Literal["360p", "720p", "1080p", "4k"] = "720p"
    duration_sec: int = Field(default=5, ge=3, le=15)
    fx_rate: float = Field(default=7.25, gt=1.0, le=20.0)


class AiVideoGenerateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    scene_id: str | None = Field(default=None, min_length=1, max_length=96)
    variant: Literal["A", "B", "C"] = "A"
    prompt: str = Field(min_length=1, max_length=2000)
    resolution: Literal["360p", "720p", "1080p", "4k"] = "720p"
    duration_sec: int = Field(default=5, ge=3, le=15)
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    confirm_paid_media: StrictBool = False
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False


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


def _safe_filename_slug(pid: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in str(pid or "project"))
    return cleaned[:48] or "project"


def _load_scene_optional(folder: Path, pid: str, scene_id: str | None) -> dict[str, Any] | None:
    try:
        from desktop.backend.harness_modeling.scene_ir import SceneIRStore

        store = SceneIRStore(folder, pid)
        if scene_id:
            loaded = store.get_scene(scene_id)
            if loaded is not None:
                return loaded
        recent = store.list_scenes(limit=1)
        if recent:
            return store.get_scene(str(recent[0]["scene_id"]))
    except Exception:
        return None
    return None


def _persist_delivery_file(folder: Path, pid: str, filename: str, data: bytes) -> Path:
    try:
        from desktop.backend.harness_delivery.dossier import DeliveryBundleStore

        return DeliveryBundleStore(folder, pid).save_artifact_file(filename, data)
    except Exception:
        out_dir = Path(folder) / "harness_exports" / "delivery"
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / filename
        p.write_bytes(data)
        return p


def _record_bundle(
    folder: Path,
    pid: str,
    *,
    kind: str,
    filename: str,
    title: str,
    origin: str,
    status: str,
    contradiction_count: int,
    byte_size: int,
    content_sha256: str,
    receipt: dict[str, Any],
) -> str:
    from desktop.backend.harness_delivery.dossier import DeliveryBundleStore

    rec = DeliveryBundleStore(folder, pid).record_bundle(
        kind=kind,
        filename=filename,
        title=title,
        origin=origin,
        status=status,
        contradiction_count=contradiction_count,
        byte_size=byte_size,
        content_sha256=content_sha256,
        receipt=receipt,
    )
    return str(rec.get("bundle_id") or "")


# ---------------------------------------------------------------------------
# 1. Unified Delivery Dossier & Bundle History
# ---------------------------------------------------------------------------

@router.post("/dossier")
def post_delivery_dossier(body: DossierBuildBody) -> dict[str, Any]:
    from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier

    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            dossier = assemble_delivery_dossier(
                engine,
                folder,
                pid,
                scene_id=body.scene_id,
                variant=body.variant,
                title=body.title,
                author=body.author,
                institution=body.institution,
                generate_figures=body.generate_figures,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        pmeta = dossier.get("project_meta") if isinstance(dossier.get("project_meta"), dict) else {}
        figs = dossier.get("figures") if isinstance(dossier.get("figures"), dict) else {}
        figs_available = [k for k, v in figs.items() if isinstance(v, str) and len(v) > 32]
        return {
            "status": str(dossier.get("status") or "ok"),
            "reason_code": "OK",
            "project_id": pid,
            "dossier_id": str(dossier.get("dossier_id") or ""),
            "title": str(pmeta.get("title") or dossier.get("title") or pid),
            "variant": str(dossier.get("variant") or body.variant),
            "author": str(pmeta.get("author") or body.author or ""),
            "institution": str(pmeta.get("institution") or body.institution or ""),
            "readiness": dossier.get("readiness") or {},
            "readiness_score_pct": dossier.get("readiness_score_pct"),
            "metric_receipt": dossier.get("metric_receipt") or {},
            "units": dossier.get("units") or {},
            "statutory_rows": dossier.get("statutory_rows") or [],
            "variant_comparison": dossier.get("variant_comparison") or {},
            "phasing_summary": dossier.get("phasing_summary") or {},
            "deliverables_inventory": dossier.get("deliverables_inventory") or [],
            "figures_available": figs_available,
            "receipt_id": _rcpt("dossier"),
            "dossier": dossier,
        }


@router.get("/bundles")
def get_delivery_bundles(
    project_id: str,
    limit: int = Query(default=30, ge=1, le=200),
    kind: str | None = Query(default=None, max_length=64),
) -> dict[str, Any]:
    from desktop.backend.harness_delivery.dossier import DeliveryBundleStore

    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            items = DeliveryBundleStore(folder, pid).list_bundles(kind=kind, limit=limit)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        return {
            "project_id": pid,
            "items": items,
            "total": len(items),
        }


# ---------------------------------------------------------------------------
# 2. Full 27-Section Zero-Contradiction Report (.docx)
# ---------------------------------------------------------------------------

@router.post("/report-docx")
def post_report_docx(body: ReportDocxBody):
    from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier
    from desktop.backend.harness_delivery.report_docx import generate_full_report_docx

    with _project_locked(body.project_id) as (engine, pid, folder):
        dossier = assemble_delivery_dossier(
            engine,
            folder,
            pid,
            scene_id=body.scene_id,
            variant=body.variant,
            title=body.title,
            author=body.author,
            institution=body.institution,
            generate_figures=True,
        )
        eff_origin = body.origin or ("ai" if body.mode == "ai_assisted" else "human")
        try:
            docx_bytes, meta = generate_full_report_docx(
                dossier,
                mode=body.mode,
                origin=eff_origin,
                provider_mode=body.provider_mode,
                allow_remote_summary=body.allow_remote_summary,
                public_data_confirmed=body.public_data_confirmed,
                project_dir=folder,
                project_id=pid,
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        slug = _safe_filename_slug(pid)
        fname = f"ud_report_{slug}.docx"
        _persist_delivery_file(folder, pid, fname, docx_bytes)

        audit = meta.get("audit") if isinstance(meta.get("audit"), dict) else {}
        contradictions = int(audit.get("contradiction_count", 0))
        title = str(meta.get("title") or (dossier.get("project_meta") or {}).get("title") or pid)
        bundle_id = _record_bundle(
            folder,
            pid,
            kind="report_docx",
            filename=fname,
            title=title,
            origin=eff_origin,
            status=str(meta.get("status") or "ok"),
            contradiction_count=contradictions,
            byte_size=len(docx_bytes),
            content_sha256=str(meta.get("content_sha256") or ""),
            receipt=meta,
        )

        if body.return_receipt_only:
            return {
                **meta,
                "bundle_id": bundle_id,
                "filename": fname,
                "contradiction_count": contradictions,
                "receipt_id": _rcpt("rep_docx"),
            }

        gb_std = str(((meta.get("gb45438") or {}).get("standard")) or GB45438_STANDARD)
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-UD-GB45438-Standard": gb_std,
                "X-UD-Contradiction-Count": str(contradictions),
                "X-UD-Bundle-Id": bundle_id,
                "X-UD-Export-Format": "report_docx",
                "X-UD-Roundtrip-Passed": "true" if meta.get("roundtrip_ok", True) else "false",
            },
        )


# ---------------------------------------------------------------------------
# 3. 8-Layout Design-Institute Presentation Deck (.pptx) & 4x2 Visual Preview
# ---------------------------------------------------------------------------

@router.post("/deck-pptx")
def post_deck_pptx(body: DeckPptxBody):
    from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier

    with _project_locked(body.project_id) as (engine, pid, folder):
        dossier = assemble_delivery_dossier(
            engine,
            folder,
            pid,
            scene_id=body.scene_id,
            variant=body.variant,
            title=body.title,
            author=body.author,
            institution=body.institution,
            generate_figures=True,
        )
        pptx_bytes, meta = generate_presentation_pptx(
            dossier,
            origin=body.origin,
            include_notes=body.include_notes,
        )
        slug = _safe_filename_slug(pid)
        fname = f"ud_deck_{slug}.pptx"
        _persist_delivery_file(folder, pid, fname, pptx_bytes)

        contradictions = int(meta.get("contradiction_count", 0))
        bundle_id = _record_bundle(
            folder,
            pid,
            kind="deck_pptx",
            filename=fname,
            title=str(meta.get("title") or pid),
            origin=body.origin,
            status="ok",
            contradiction_count=contradictions,
            byte_size=len(pptx_bytes),
            content_sha256=str(meta.get("content_sha256") or ""),
            receipt=meta,
        )

        if body.return_receipt_only:
            return {
                **meta,
                "bundle_id": bundle_id,
                "filename": fname,
                "receipt_id": _rcpt("deck_pptx"),
            }

        gb_std = str(((meta.get("gb45438") or {}).get("standard")) or GB45438_STANDARD)
        return Response(
            content=pptx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-UD-GB45438-Standard": gb_std,
                "X-UD-Contradiction-Count": str(contradictions),
                "X-UD-Bundle-Id": bundle_id,
                "X-UD-Export-Format": "deck_pptx",
                "X-UD-Roundtrip-Passed": "true" if meta.get("roundtrip_ok", True) else "false",
            },
        )


@router.post("/deck-preview")
def post_deck_preview(body: DeckPreviewBody) -> dict[str, Any]:
    from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier

    with _project_locked(body.project_id) as (engine, pid, folder):
        dossier = assemble_delivery_dossier(
            engine,
            folder,
            pid,
            scene_id=body.scene_id,
            variant=body.variant,
            title=body.title,
            author=body.author,
            institution=body.institution,
            generate_figures=True,
        )
        png_bytes, meta = render_deck_preview_sheet(dossier, origin="human")
        fname = f"ud_deck_preview_{_safe_filename_slug(pid)}.png"
        saved_path = _persist_delivery_file(folder, pid, fname, png_bytes)
        b64_png = base64.b64encode(png_bytes).decode("ascii")
        return {
            "status": "ok",
            "reason_code": "OK",
            "project_id": pid,
            "slide_count": int(meta.get("slide_count") or 8),
            "width": int(meta.get("width") or 0),
            "height": int(meta.get("height") or 0),
            "preview_data_url": f"data:image/png;base64,{b64_png}",
            "image_path": str(saved_path),
            "slides_meta": meta.get("slides_meta") or [],
            "gb45438": meta.get("gb45438"),
            "receipt_id": _rcpt("deck_prev"),
        }


# ---------------------------------------------------------------------------
# 4. Dual-Track Presentation Video Studio (Local ¥0 MP4 & Paid-Gated AI Video)
# ---------------------------------------------------------------------------

@router.post("/video/local-mp4")
def post_video_local_mp4(body: LocalVideoBody):
    from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier

    with _project_locked(body.project_id) as (engine, pid, folder):
        dossier = assemble_delivery_dossier(
            engine,
            folder,
            pid,
            scene_id=body.scene_id,
            variant=body.variant,
            title=body.title,
            author=body.author,
            institution=body.institution,
            generate_figures=True,
        )
        scene_ir = _load_scene_optional(folder, pid, body.scene_id or dossier.get("scene_id"))
        media_bytes, meta = render_local_flythrough_mp4(
            dossier,
            scene_ir=scene_ir,
            duration_sec=body.duration_sec,
            fps=body.fps,
            width=body.width,
            height=body.height,
            standard_day=body.standard_day,
            origin=body.origin,
        )
        fmt = str(meta.get("format") or "mp4")
        ext = "mp4" if fmt == "mp4" else "gif"
        media_type = "video/mp4" if ext == "mp4" else "image/gif"
        slug = _safe_filename_slug(pid)
        fname = f"ud_flythrough_{slug}.{ext}"
        _persist_delivery_file(folder, pid, fname, media_bytes)

        kind = "video_local_mp4" if ext == "mp4" else "video_local_gif"
        bundle_id = _record_bundle(
            folder,
            pid,
            kind=kind,
            filename=fname,
            title=str(meta.get("title") or pid),
            origin=body.origin,
            status=str(meta.get("status") or "ok"),
            contradiction_count=0,
            byte_size=len(media_bytes),
            content_sha256=str(meta.get("content_sha256") or ""),
            receipt=meta,
        )

        if body.return_receipt_only:
            return {
                **meta,
                "bundle_id": bundle_id,
                "filename": fname,
                "receipt_id": _rcpt("vid_local"),
            }

        gb_std = str(((meta.get("gb45438") or {}).get("standard")) or GB45438_STANDARD)
        return Response(
            content=media_bytes,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-UD-GB45438-Standard": gb_std,
                "X-UD-Bundle-Id": bundle_id,
                "X-UD-Export-Format": kind,
            },
        )


@router.post("/video/ai-estimate")
def post_video_ai_estimate(body: AiVideoEstimateBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, _folder):
        try:
            quote = estimate_ai_video_cost(
                resolution=body.resolution,
                duration_sec=body.duration_sec,
                fx_rate=body.fx_rate,
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        return {
            **quote,
            "project_id": pid,
            "receipt_id": _rcpt("vid_est"),
        }


@router.post("/video/ai-generate")
def post_video_ai_generate(body: AiVideoGenerateBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        # Hard HTTP 403 gate before any dossier assembly or provider call
        if body.confirm_paid_media is not True:
            raise HTTPException(403, detail="PAID_MEDIA_APPROVAL_REQUIRED")
        if not (body.allow_remote_summary is True and body.public_data_confirmed is True):
            raise HTTPException(403, detail="OUTBOUND_CONSENT_REQUIRED")

        from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier

        dossier = assemble_delivery_dossier(
            engine,
            folder,
            pid,
            scene_id=body.scene_id,
            variant=body.variant,
            generate_figures=True,
        )
        res = generate_ai_cinematic_video(
            dossier,
            prompt=body.prompt,
            resolution=body.resolution,
            duration_sec=body.duration_sec,
            aspect_ratio=body.aspect_ratio,
            confirm_paid_media=body.confirm_paid_media,
            allow_remote_summary=body.allow_remote_summary,
            public_data_confirmed=body.public_data_confirmed,
            project_dir=folder,
            project_id=pid,
        )
        if res.get("status") == "ok" and res.get("filename"):
            res["bundle_id"] = _record_bundle(
                folder,
                pid,
                kind="video_ai_mp4",
                filename=str(res["filename"]),
                title=str((dossier.get("project_meta") or {}).get("title") or pid),
                origin="ai",
                status="ok",
                contradiction_count=0,
                byte_size=int(res.get("bytes") or 0),
                content_sha256=str(res.get("content_sha256") or ""),
                receipt=res,
            )
        res.setdefault("receipt_id", _rcpt("vid_ai"))
        return res
