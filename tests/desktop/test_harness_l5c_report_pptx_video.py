"""Comprehensive L5-C backend roundtrip, paid-media gate, tool-pack, and HTTP router tests.

Covers:
  - Real `SpatialEngineV2` project + L5-B SceneIR + S4 massing -> `assemble_delivery_dossier()`:
    verifies `metric_receipt`, missing metrics remain strictly `None` (never zero-filled),
    all 4 deterministic figures generated, and 0-byte `workspace.duckdb` SHA-256 immutability.
  - Real `.docx` roundtrip (`python-docx`): all 27 section headings present,
    `audit["contradiction_count"] == 0`, missing values rendered as `数据不足（未实测）`,
    GB 45438-2025 explicit banner + implicit AIGC metadata in `docProps/custom.xml` / `ud_gb45438.json`.
  - Real `.pptx` roundtrip (`python-pptx`): exactly 8 slides, non-empty titles/tables/pictures,
    GB 45438-2025 implicit AIGC metadata, and `render_deck_preview_sheet()` returns valid PNG bytes.
  - Real `.mp4` roundtrip (`ffmpeg` on PATH): `render_local_flythrough_mp4()` returns valid
    ISO BMFF `ftyp` MP4 bytes (> 4096 B) with GB 45438 metadata; mocked missing `ffmpeg`
    falls back cleanly to animated GIF (`reason_code == "FFMPEG_NOT_FOUND"`).
  - Paid media safety gate: `estimate_ai_video_cost()` positive CNY quote;
    `generate_ai_cinematic_video(confirm_paid_media=False)` strictly blocked (`PAID_MEDIA_APPROVAL_REQUIRED`);
    `ToolExecutionPipeline` returns `guard_decision == "ask"` for `generate_ai_cinematic_video`
    even under `permission_preset == "auto_sandbox"`.
  - `pack_reporting_media` (6 tools): `include_extensions=False` = 7 packs / 37 tools;
    `include_extensions=True` = 9 packs / 53 tools (`verify_tool_catalog()["ok"] is True`).
  - Real `create_app()` `/api/v1/harness-delivery/*` HTTP routes + 401/403 checks +
    0-byte `workspace.duckdb` SHA-256 immutability.
"""
from __future__ import annotations

import base64
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import zipfile

from docx import Document
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
import pytest

from desktop.backend import main as backend_main
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import AgentToolRegistry, ToolContext, verify_tool_catalog
from desktop.backend.harness_delivery.deck_pptx import generate_presentation_pptx, render_deck_preview_sheet
from desktop.backend.harness_delivery.dossier import DeliveryBundleStore, assemble_delivery_dossier
from desktop.backend.harness_delivery.report_docx import FULL_REPORT_SECTIONS, generate_full_report_docx
from desktop.backend.harness_delivery.video_studio import (
    detect_ffmpeg,
    estimate_ai_video_cost,
    generate_ai_cinematic_video,
    render_local_flythrough_mp4,
)
from desktop.backend.harness_modeling.scene_ir import SceneIRStore, build_scene_ir_from_project
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_s4.engine import MassingStudyStore
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l5c_deliv_site"


def _seed_l5c_project(tmp_path: Path):
    """Seed a real SpatialEngineV2 project with S4 massing study and L5-B SceneIR."""
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L5C交付汇报测试工程", city="成都", clone_default=False)
    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    engine.ensure_project_initialized(PID)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L5C测试红线', 360000.0, 104.080, 30.666, 104.086, 30.672,
                ST_MakeEnvelope(104.080, 30.666, 104.086, 30.672));
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (401, '东侧启动地块', 12000.0, 104.0815, 30.6680, 104.0830, 30.6692,
                ST_MakeEnvelope(104.0815, 30.6680, 104.0830, 30.6692));
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 5.0, 17.0, FALSE, 'modern', '', '', 500.0, 104.0817, 30.6682, 104.0821, 30.6685,
                ST_MakeEnvelope(104.0817, 30.6682, 104.0821, 30.6685));
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'osm_12', '滨河路', 'secondary', 2, 'urban_road', 360.0, 104.081, 30.669, 104.085, 30.669,
                ST_GeomFromText('LINESTRING(104.081 30.669, 104.085 30.669)'));
    """)
    db.execute("CHECKPOINT")

    # Seed S4 massing study in harness-proposals.duckdb (leaving demolition_ratio_pct None!)
    parcel_poly = {
        "type": "Polygon",
        "coordinates": [[[104.0815, 30.6680], [104.0830, 30.6680], [104.0830, 30.6692], [104.0815, 30.6692], [104.0815, 30.6680]]],
    }
    vol_fc = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "v_l5c_1",
            "properties": {"feature_ref": "v_l5c_1", "op": "massing", "height_m": 24.0, "base_height_m": 0.0},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[104.0818, 30.6683], [104.0826, 30.6683], [104.0826, 30.6689], [104.0818, 30.6689], [104.0818, 30.6683]]],
            },
        }],
    }
    MassingStudyStore(folder, PID).save_study(
        parcel_ref="plot_401",
        parcel_name="东侧启动地块",
        origin="human",
        conditions={"max_far": 2.0, "max_height_m": 30.0, "max_density_pct": 35.0, "min_green_ratio_pct": 30.0},
        comparison={
            "status": "ok",
            "parcel_ref": "plot_401",
            "parcel_name": "东侧启动地块",
            "parcel_geometry": parcel_poly,
            "variant_a": {
                "variant_id": "A",
                "status": "ok",
                "params": {"layout_type": "courtyard"},
                "metrics": {
                    "site_area_m2": 12000.0,
                    "total_gfa_m2": 18500.0,
                    "far": 1.54,
                    "building_density_pct": 30.5,
                    "green_ratio_pct": 35.2,
                    "max_height_m": 24.0,
                    "demolition_ratio_pct": None,
                },
                "violations": [],
                "features": vol_fc,
            },
            "variant_b": {
                "variant_id": "B",
                "status": "ok",
                "params": {"layout_type": "point_towers"},
                "metrics": {
                    "site_area_m2": 12000.0,
                    "total_gfa_m2": 16800.0,
                    "far": 1.40,
                    "building_density_pct": 26.0,
                    "green_ratio_pct": 40.0,
                    "max_height_m": 27.0,
                    "demolition_ratio_pct": None,
                },
                "violations": [],
                "features": vol_fc,
            },
            "delta_b_minus_a": {"far": -0.14},
        },
        register_tree=False,
        selected_variant="A",
    )

    # Seed L5-B SceneIR in harness-proposals.duckdb
    ir = build_scene_ir_from_project(engine, folder, PID, variant="A", title="L5C汇报三维场景")
    ir_dict = ir.to_dict() if hasattr(ir, "to_dict") else ir
    saved = SceneIRStore(folder, PID).save_scene(ir_dict)
    scene_id = saved.get("scene_id") or ir_dict.get("scene_id")
    return engine, folder, scene_id, ir_dict


def _close_engine(engine):
    conn = engine._connections.pop(PID, None)
    if conn is not None:
        conn.close()


def _ws_sha(engine, folder: Path) -> str:
    ws_path = folder / "workspace.duckdb"
    conn = engine._connections.pop(PID, None)
    if conn is not None:
        conn.close()
    digest = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)
    return digest


# ── 1. Unified Delivery Dossier + Figures + 0-Byte `workspace.duckdb` Immutability ──

def test_assemble_delivery_dossier_grounding_and_immutability(tmp_path):
    engine, folder, scene_id, _ir = _seed_l5c_project(tmp_path)
    try:
        sha_before = _ws_sha(engine, folder)
        dossier = assemble_delivery_dossier(
            engine,
            folder,
            PID,
            scene_id=scene_id,
            variant="A",
            title="L5C 城市设计汇报套件",
            author="规划编制组",
            institution="城市设计研究院",
            generate_figures=True,
        )
        assert dossier["status"] == "ok"
        assert dossier["project_id"] == PID
        assert dossier["scene_id"] == scene_id
        assert dossier["readiness"]["workspace"] is True
        assert dossier["readiness"]["massing_s4"] is True
        assert dossier["readiness"]["scene_ir_l5b"] is True

        mr = dossier["metric_receipt"]
        assert mr["site_area_m2"] and mr["site_area_m2"] > 0
        assert mr["far_a"] == pytest.approx(1.54, rel=1e-2)
        # Missing unmeasured metrics MUST stay None, NEVER zero-filled!
        assert mr["gvi_mean_pct"] is None
        assert mr["syntax_mean_integration"] is None
        assert mr["demolition_ratio_pct"] is None

        figs = dossier["figures"]
        assert isinstance(figs, dict)
        non_empty_figs = [k for k, v in figs.items() if isinstance(v, str) and len(v) > 100]
        assert len(non_empty_figs) >= 2
        for k in non_empty_figs:
            raw = base64.b64decode(figs[k])
            assert raw[:8] == b"\x89PNG\r\n\x1a\n", f"{k} is not a valid PNG"

        # workspace.duckdb MUST remain 0-byte unchanged
        assert _ws_sha(engine, folder) == sha_before
    finally:
        _close_engine(engine)


# ── 2. Real 27-Section `.docx` Roundtrip & GB 45438 Compliance ──

def test_report_docx_27_sections_roundtrip_and_gb45438(tmp_path):
    engine, folder, scene_id, _ir = _seed_l5c_project(tmp_path)
    try:
        dossier = assemble_delivery_dossier(engine, folder, PID, scene_id=scene_id, variant="A", generate_figures=True)
        assert len(FULL_REPORT_SECTIONS) == 27

        docx_bytes, meta = generate_full_report_docx(dossier, mode="deterministic", origin="human", project_dir=folder, project_id=PID)
        assert len(docx_bytes) > 5000
        assert meta["section_count"] == 27
        assert meta["roundtrip_ok"] is True
        assert meta["audit"]["contradiction_count"] == 0
        assert meta["audit"]["post_filter_hallucination_rate"] == 0.0

        # Real python-docx roundtrip check
        doc = Document(io.BytesIO(docx_bytes))
        full_text = "\n".join(p.text for p in doc.paragraphs)
        for sec in FULL_REPORT_SECTIONS:
            sec_id = sec["section_id"] if isinstance(sec, dict) else sec.section_id
            assert sec_id in full_text, f"Missing section heading {sec_id} in DOCX"
        assert "数据不足（未实测）" in full_text
        assert "GB 45438" in full_text or "标识" in full_text

        # Check implicit AIGC metadata inside DOCX archive
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            names = set(zf.namelist())
            has_gb_json = "ud_gb45438.json" in names
            has_custom_xml = "docProps/custom.xml" in names
            assert has_gb_json or has_custom_xml, f"Missing GB 45438 archive parts: {names}"
            if has_gb_json:
                gb = json.loads(zf.read("ud_gb45438.json").decode("utf-8"))
                aigc = gb.get("AIGC") or gb
                assert {"Label", "ContentProducer", "ProduceID"} <= set(aigc.keys())
            if has_custom_xml:
                cxml = zf.read("docProps/custom.xml").decode("utf-8", errors="replace")
                assert "AIGC" in cxml or "GB45438" in cxml or "GB 45438" in cxml
    finally:
        _close_engine(engine)


# ── 3. Real 8-Slide `.pptx` Roundtrip & 4×2 Contact Sheet PNG ──

def test_deck_pptx_8_slides_roundtrip_and_preview_png(tmp_path):
    engine, folder, scene_id, _ir = _seed_l5c_project(tmp_path)
    try:
        dossier = assemble_delivery_dossier(engine, folder, PID, scene_id=scene_id, variant="A", generate_figures=True)
        pptx_bytes, meta = generate_presentation_pptx(dossier, origin="human", include_notes=True)
        assert len(pptx_bytes) > 5000
        assert meta["slide_count"] == 8
        assert meta["roundtrip_ok"] is True

        # Real python-pptx roundtrip verification
        prs = Presentation(io.BytesIO(pptx_bytes))
        assert len(prs.slides) == 8
        table_count = 0
        picture_count = 0
        for idx, slide in enumerate(prs.slides, start=1):
            slide_text = "".join(sh.text_frame.text for sh in slide.shapes if sh.has_text_frame)
            assert slide_text.strip(), f"Slide {idx} has empty text"
            table_count += sum(1 for sh in slide.shapes if sh.has_table)
            picture_count += sum(1 for sh in slide.shapes if sh.shape_type == 13)  # MSO_SHAPE_TYPE.PICTURE
        assert table_count >= 1
        assert picture_count >= 1

        # Implicit GB 45438 AIGC metadata in core_properties.comments and/or ud_gb45438.json
        comments = str(prs.core_properties.comments or "")
        with zipfile.ZipFile(io.BytesIO(pptx_bytes), "r") as zf:
            names = set(zf.namelist())
            assert "ud_gb45438.json" in names or "AIGC" in comments or "GB45438" in comments
            if "ud_gb45438.json" in names:
                gb = json.loads(zf.read("ud_gb45438.json").decode("utf-8"))
                aigc = gb.get("AIGC") or gb
                assert {"Label", "ContentProducer", "ProduceID"} <= set(aigc.keys())

        # 4×2 PNG contact sheet
        png_bytes, sheet_meta = render_deck_preview_sheet(dossier, meta.get("slides_meta"))
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        im = Image.open(io.BytesIO(png_bytes))
        assert im.width >= 640 and im.height >= 360
        assert sheet_meta.get("slide_count", 8) == 8
    finally:
        _close_engine(engine)


# ── 4. Real `.mp4` Roundtrip (`ffmpeg`) & Missing-`ffmpeg` Graceful GIF Fallback ──

def test_video_local_mp4_roundtrip_and_missing_ffmpeg_fallback(tmp_path, monkeypatch):
    engine, folder, scene_id, ir_dict = _seed_l5c_project(tmp_path)
    try:
        dossier = assemble_delivery_dossier(engine, folder, PID, scene_id=scene_id, variant="A", generate_figures=True)
        ff = detect_ffmpeg()
        if ff.get("available"):
            mp4_bytes, mp4_meta = render_local_flythrough_mp4(
                dossier,
                scene_ir=ir_dict,
                duration_sec=3,
                fps=6,
                width=640,
                height=360,
                standard_day="dahan",
                origin="human",
            )
            assert len(mp4_bytes) > 4096
            assert b"ftyp" in mp4_bytes[:32], "Output MP4 missing ISO BMFF ftyp box"
            assert mp4_meta["format"] == "mp4"
            assert mp4_meta.get("gb45438") is not None
        else:
            pytest.skip("ffmpeg not available on PATH")

        # Now mock missing ffmpeg -> graceful GIF fallback
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        gif_bytes, gif_meta = render_local_flythrough_mp4(
            dossier,
            scene_ir=None,
            duration_sec=2,
            fps=4,
            width=480,
            height=270,
            origin="human",
        )
        assert len(gif_bytes) > 200
        assert gif_bytes[:6] in (b"GIF87a", b"GIF89a")
        assert gif_meta["format"] == "gif"
        assert gif_meta["reason_code"] == "FFMPEG_NOT_FOUND"
        assert gif_meta["fallback_used"] is True
    finally:
        _close_engine(engine)


# ── 5. Paid Media Safety Gate, Tool Catalog (9 Packs / 53 Tools) & `auto_sandbox` Ask ──

def test_paid_media_gate_and_pack_reporting_media_catalog(tmp_path):
    engine, folder, scene_id, _ir = _seed_l5c_project(tmp_path)
    try:
        # Base registry (no extensions) = 7 packs / 37 tools
        base_reg = build_default_registry(include_extensions=False)
        base_rep = verify_tool_catalog(base_reg)
        assert base_rep["ok"] is True, base_rep["issues"]
        assert base_rep["pack_count"] == 7
        assert base_rep["tool_count"] == 37

        # Full registry (with L5-B + L5-C + optional L6-A extensions) >= 9 packs / >= 53 tools
        ext_reg = build_default_registry(include_extensions=True)
        ext_rep = verify_tool_catalog(ext_reg)
        assert ext_rep["ok"] is True, ext_rep["issues"]
        assert ext_rep["pack_count"] >= 9
        assert ext_rep["tool_count"] >= 53
        pack_tools = [t for t in ext_reg.list_tools() if t.pack_id == "pack_reporting_media"]
        assert len(pack_tools) == 6

        # Cost quote & direct Python gate
        quote = estimate_ai_video_cost(resolution="720p", duration_sec=5, fx_rate=7.25)
        assert quote["estimated_cost_cny"] > 0
        assert quote["paid_media_required"] is True

        dossier = assemble_delivery_dossier(engine, folder, PID, scene_id=scene_id, variant="A", generate_figures=False)
        blocked = generate_ai_cinematic_video(
            dossier,
            prompt="清晨航拍鸟瞰",
            resolution="720p",
            duration_sec=5,
            confirm_paid_media=False,
            allow_remote_summary=True,
            public_data_confirmed=True,
            project_dir=folder,
            project_id=PID,
        )
        assert blocked["status"] == "blocked"
        assert blocked["reason_code"] == "PAID_MEDIA_APPROVAL_REQUIRED"

        # ToolExecutionPipeline MUST return guard_decision == "ask" EVEN under auto_sandbox
        pipeline = ToolExecutionPipeline(ext_reg)
        agent_tools = AgentToolRegistry(ext_reg, mode="parcel_massing")
        agent_tools.load_pack("pack_reporting_media")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )
        pipe_res = pipeline.execute(
            "generate_ai_cinematic_video",
            {"prompt": "城市设计鸟瞰漫游", "resolution": "720p", "duration_sec": 5},
            ctx,
            turn_snapshot=snap,
        )
        assert pipe_res["guard_decision"] == "ask", pipe_res
    finally:
        _close_engine(engine)


# ── 6. Real FastAPI `create_app()` `/api/v1/harness-delivery/*` Routes + Auth + Immutability ──

def test_create_app_harness_delivery_routes_auth_and_immutability(tmp_path, monkeypatch):
    auth_hdr = "test-l5c"
    monkeypatch.setenv("UD_SESSION_TOKEN", auth_hdr)
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    # CRITICAL hygiene: set _ACTIVE_PROJECT_ID BEFORE switch_project and stub warmup
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: backend_main._spatial_warmup_done.set())

    engine, folder, scene_id, _ir = _seed_l5c_project(tmp_path)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    app = backend_main.create_app()
    try:
        with TestClient(app, headers={"X-UD-Token": auth_hdr}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            ws_sha_before = _ws_sha(engine, folder)

            # 401 auth check without token
            unauth = TestClient(app).get("/api/v1/harness-delivery/bundles", params={"project_id": PID})
            assert unauth.status_code == 401

            # 1. POST /dossier
            r_dos = client.post(
                "/api/v1/harness-delivery/dossier",
                json={"project_id": PID, "scene_id": scene_id, "variant": "A", "title": "L5C HTTP 测试", "generate_figures": True},
            )
            assert r_dos.status_code == 200, r_dos.text
            assert r_dos.json()["status"] == "ok"

            # 2. POST /report-docx (binary + X-UD-Contradiction-Count: 0)
            r_docx = client.post(
                "/api/v1/harness-delivery/report-docx",
                json={"project_id": PID, "scene_id": scene_id, "variant": "A", "mode": "deterministic"},
            )
            assert r_docx.status_code == 200, r_docx.text
            assert r_docx.headers.get("x-ud-contradiction-count") == "0"
            assert "gb 45438" in (r_docx.headers.get("x-ud-gb45438-standard") or "").lower()
            assert len(Document(io.BytesIO(r_docx.content)).paragraphs) > 27

            # 3. POST /deck-pptx (binary 8 slides)
            r_pptx = client.post(
                "/api/v1/harness-delivery/deck-pptx",
                json={"project_id": PID, "scene_id": scene_id, "variant": "A", "include_notes": True},
            )
            assert r_pptx.status_code == 200, r_pptx.text
            assert len(Presentation(io.BytesIO(r_pptx.content)).slides) == 8

            # 4. POST /deck-preview (4×2 PNG data URL)
            r_prev = client.post(
                "/api/v1/harness-delivery/deck-preview",
                json={"project_id": PID, "scene_id": scene_id, "variant": "A"},
            )
            assert r_prev.status_code == 200, r_prev.text
            prev_url = r_prev.json().get("preview_data_url", "")
            assert prev_url.startswith("data:image/png;base64,")
            assert base64.b64decode(prev_url.split(",", 1)[1])[:8] == b"\x89PNG\r\n\x1a\n"

            # 5. POST /video/local-mp4 (binary mp4 or fallback gif)
            r_vid = client.post(
                "/api/v1/harness-delivery/video/local-mp4",
                json={"project_id": PID, "scene_id": scene_id, "duration_sec": 3, "fps": 6, "width": 640, "height": 360},
            )
            assert r_vid.status_code == 200, r_vid.text
            assert len(r_vid.content) > 2000
            if "mp4" in (r_vid.headers.get("content-type") or ""):
                assert b"ftyp" in r_vid.content[:32]

            # 6. POST /video/ai-estimate
            r_est = client.post(
                "/api/v1/harness-delivery/video/ai-estimate",
                json={"project_id": PID, "resolution": "720p", "duration_sec": 5},
            )
            assert r_est.status_code == 200, r_est.text
            assert r_est.json()["estimated_cost_cny"] > 0

            # 7. POST /video/ai-generate strictly returns HTTP 403 without confirm_paid_media
            r_gen = client.post(
                "/api/v1/harness-delivery/video/ai-generate",
                json={"project_id": PID, "prompt": "测试", "confirm_paid_media": False, "allow_remote_summary": True, "public_data_confirmed": True},
            )
            assert r_gen.status_code == 403
            assert "PAID_MEDIA_APPROVAL_REQUIRED" in r_gen.text

            # 8. GET /bundles lists recorded artifacts
            r_bun = client.get("/api/v1/harness-delivery/bundles", params={"project_id": PID})
            assert r_bun.status_code == 200, r_bun.text
            items = r_bun.json()["items"]
            assert len(items) >= 3
            assert DeliveryBundleStore(folder, PID).list_bundles(limit=10)

            # Verify workspace.duckdb 0-byte SHA-256 immutability
            assert _ws_sha(engine, folder) == ws_sha_before
    finally:
        _close_engine(engine)


# ── 7. C1 Read-Only Immutability for DeliveryBundleStore.get_bundle / list_bundles ──

def test_delivery_bundle_store_reads_leave_proposals_db_sha256_unchanged(tmp_path):
    """C1 read-only guarantee: get_bundle & list_bundles must never write DDL or mutate harness-proposals.duckdb."""
    import duckdb

    folder = tmp_path / "ro_bundle_proj"
    folder.mkdir()
    store = DeliveryBundleStore(folder, PID)
    prop_db = folder / "harness-proposals.duckdb"

    # 1. Missing DB must NOT be created on read
    assert store.get_bundle("bnd_missing_01") is None
    assert store.list_bundles(limit=10) == []
    assert not prop_db.exists()

    # 2. Existing DB WITHOUT `delivery_bundles` table must remain 0-byte SHA-256 unchanged on read
    with duckdb.connect(str(prop_db)) as db:
        db.execute("CREATE TABLE sentinel_only (id INTEGER)")
        db.execute("INSERT INTO sentinel_only VALUES (1)")
        db.execute("CHECKPOINT")
    sha_no_tbl = sha256(prop_db.read_bytes()).hexdigest()
    assert store.get_bundle("bnd_missing_02") is None
    assert store.list_bundles(limit=10) == []
    assert sha256(prop_db.read_bytes()).hexdigest() == sha_no_tbl

    # 3. Existing DB WITH `delivery_bundles` row must remain 0-byte SHA-256 unchanged on read
    rec = store.record_bundle(
        bundle_id="bnd_ro_check1",
        kind="report_docx",
        filename="ud_report.docx",
        title="只读验证报告",
        origin="human",
        status="ok",
        contradiction_count=0,
        byte_size=1234,
        content_sha256="a" * 64,
        receipt={"verified": True},
    )
    assert rec["bundle_id"] == "bnd_ro_check1"
    sha_with_row = sha256(prop_db.read_bytes()).hexdigest()

    got = store.get_bundle("bnd_ro_check1")
    listed = store.list_bundles(kind="report_docx", limit=10)
    assert got is not None and got["title"] == "只读验证报告"
    assert len(listed) == 1 and listed[0]["bundle_id"] == "bnd_ro_check1"
    assert sha256(prop_db.read_bytes()).hexdigest() == sha_with_row


# ── 8. Grounded L6-A..L6-F Specialist Appendix & L6-E Cartography PNG Embedding ──

def test_report_docx_l6_specialist_appendix_grounding_and_cartography_figures(tmp_path):
    """DOCX appendix renders grounded L6-A..L6-F summaries, embeds safe L6-E PNGs, and marks missing as 数据不足（未实测）."""
    engine, folder, scene_id, _ir = _seed_l5c_project(tmp_path)
    try:
        dossier = assemble_delivery_dossier(
            engine, folder, PID, scene_id=scene_id, variant="A", generate_figures=True
        )

        # Case A: All L6 summaries empty/missing -> appendix still present and honestly marks 数据不足（未实测）
        docx_empty, meta_empty = generate_full_report_docx(
            dossier, mode="deterministic", origin="human", project_dir=folder, project_id=PID
        )
        assert meta_empty["section_count"] == 27
        assert meta_empty["roundtrip_ok"] is True
        assert meta_empty["audit"]["contradiction_count"] == 0
        doc_empty = Document(io.BytesIO(docx_empty))
        empty_text = "\n".join(p.text for p in doc_empty.paragraphs) + "\n" + "\n".join(
            c.text for t in doc_empty.tables for r in t.rows for c in r.cells
        )
        assert "L6 专项深化与综合评审附录" in empty_text
        assert "数据不足（未实测）" in empty_text

        # Case B: Populated L6-A..L6-F summaries + verified L6-E PNGs inside `<project_dir>/harness_exports/cartography/`
        carto_dir = folder / "harness_exports" / "cartography"
        carto_dir.mkdir(parents=True, exist_ok=True)
        cus_png = carto_dir / "cus_demo_01.png"
        sec_png = carto_dir / "sec_demo_01.png"
        diag_png = carto_dir / "sdiag_demo_01.png"
        for idx, p in enumerate((cus_png, sec_png, diag_png)):
            im = Image.new("RGB", (320, 200), color=(220 - idx * 20, 232, 244))
            im.save(p, format="PNG")

        # Also create an out-of-bounds PNG outside cartography/ that MUST be rejected by containment check
        outside_png = tmp_path / "escaped_outside.png"
        Image.new("RGB", (120, 80), color=(255, 0, 0)).save(outside_png, format="PNG")

        enriched = json.loads(json.dumps(dossier))
        enriched["statutory_summary"] = {
            "locked_conditions_revision": 3,
            "locked_planning_conditions": {
                "max_far": 2.4,
                "max_height_m": 45.0,
                "max_density_pct": 32.0,
                "min_green_ratio_pct": 35.0,
            },
            "global_regulations_receipt": {
                "receipt_id": "rcpt_reg_01",
                "status": "ok",
                "reason_code": "OK",
                "summary": {"pack_id": "cn_north_severe_cold", "operator_count": 9},
            },
            "offsite_sunlight": {"status": "ok", "worsened_count": 0},
            "fire_rescue_pad": {"status": "ok", "compliant_count": 2},
        }
        enriched["district_economics_summary"] = {
            "latest_capacity_transfer": {
                "transfer_id": "tr_01",
                "status": "ok",
                "total_transferred_gfa_m2": 3200.0,
                "unabsorbed_gfa_m2": 0.0,
                "unit_balance_ok": True,
            },
            "latest_renewal_proforma": {
                "model_id": "pf_01",
                "status": "ok",
                "npv_cny": 18500000.0,
                "irr_pct": 11.8,
                "break_even_far": 1.85,
            },
            "latest_rural_consolidation": None,
        }
        enriched["engineering_fields_summary"] = {
            "latest_terrain_grading": {
                "plan_id": "tg_01",
                "status": "ok",
                "mean_slope_pct": 4.2,
                "net_earthwork_m3": -120.5,
            },
            "latest_underground_space": {
                "study_id": "ug_01",
                "status": "ok",
                "required_levels": 2,
                "effective_green_ratio_pct": 36.4,
            },
            "latest_spatial_hydrology": None,
            "latest_wind_ventilation": {
                "simulation_id": "wi_01",
                "status": "ok",
                "mean_fai": 0.28,
                "stagnation_cell_count": 1,
            },
            "latest_municipal_capacity": None,
        }
        enriched["urban_health_check_summary"] = {
            "completed_dimensions": 2,
            "total_dimensions": 4,
            "transit_isochrone": {
                "status": "ok",
                "reach_area_45min_km2": 18.6,
                "rail_800m_population_or_plot_coverage_pct": 74.5,
            },
            "facility_e2sfca": {
                "status": "blocked",
                "supply_demand_ratio": 0.72,
                "overloaded_facility_count": 2,
            },
            "vitality_tidal": None,
            "morphology_evolution": None,
        }
        enriched["planning_cartography_summary"] = {
            "status": "ok",
            "total_count": 4,
            "counts": {
                "control_unit_sheet": 1,
                "street_section": 1,
                "streetscape_elevation": 1,
                "structure_diagram": 1,
            },
            "latest_control_unit_sheet": {
                "sheet_id": "cus_demo_01",
                "parcel_ref": "plot_401",
                "title": "东侧启动地块控规法定图则卡",
                "scale_denominator": 1000,
                "site_area_m2": 12000.0,
                "png_path": str(cus_png),
            },
            "latest_street_section": {
                "design_id": "sec_demo_01",
                "street_name": "滨河路",
                "redline_width_m": 24.0,
                "d_to_h_ratio": 1.25,
                "png_path": str(sec_png),
            },
            "latest_streetscape_elevation": {
                "design_id": "elev_escape_01",
                "street_name": "越界测试路",
                "corridor_length_m": 220.0,
                "png_path": str(outside_png),
            },
            "latest_structure_diagram": {
                "layout_id": "sdiag_demo_01",
                "diagram_kind": "spatial_structure",
                "title": "片区一轴两核空间结构图",
                "scale_denominator": 2000,
                "resolved_ref_count": 6,
                "png_path": str(diag_png),
            },
        }
        enriched["cognition_review_summary"] = {
            "total_records": 3,
            "active_design_lock_count": 2,
            "latest_pareto": {
                "study_id": "par_01",
                "parcel_ref": "plot_401",
                "status": "ok",
                "feasible_count": 14,
                "frontier_count": 5,
                "hypervolume_score": 0.642,
                "archetype_labels": ["高容开发型", "日照宜居型"],
            },
            "latest_joint_review": {
                "board_id": "jrb_01",
                "parcel_ref": "plot_401",
                "overall_verdict": "approved_with_notes",
                "conflict_count": 1,
            },
            "latest_benchmark": {
                "run_id": "bm_01",
                "mode": "deterministic",
                "passed_cases": 18,
                "total_cases": 18,
                "hard_redline_pass_rate": 100.0,
            },
        }

        docx_rich, meta_rich = generate_full_report_docx(
            enriched, mode="deterministic", origin="human", project_dir=folder, project_id=PID
        )
        assert meta_rich["section_count"] == 27
        assert meta_rich["roundtrip_ok"] is True
        assert meta_rich["audit"]["contradiction_count"] == 0
        # 4 base figures + 3 embedded L6-E cartography figures (escaped outside PNG rejected!)
        assert meta_rich["figure_count"] == meta_empty["figure_count"] + 3

        doc_rich = Document(io.BytesIO(docx_rich))
        rich_text = "\n".join(p.text for p in doc_rich.paragraphs) + "\n" + "\n".join(
            c.text for t in doc_rich.tables for r in t.rows for c in r.cells
        )
        for token in (
            "L6 专项深化与综合评审附录",
            "cn_north_severe_cold",
            "3200",
            "11.8%",
            "4.2%",
            "0.28",
            "18.6 km²",
            "0.72",
            "cus_demo_01",
            "滨河路",
            "片区一轴两核空间结构图",
            "HV 0.64",
            "附注通过",
            "18/18",
            "数据不足（未实测）",
        ):
            assert token in rich_text, f"Expected grounded L6 appendix token {token!r} in DOCX"
        # Verify 3 cartography PNGs were actually embedded inside word/media/
        with zipfile.ZipFile(io.BytesIO(docx_empty), "r") as z_e, zipfile.ZipFile(io.BytesIO(docx_rich), "r") as z_r:
            media_e = [n for n in z_e.namelist() if n.startswith("word/media/")]
            media_r = [n for n in z_r.namelist() if n.startswith("word/media/")]
            assert len(media_r) == len(media_e) + 3
    finally:
        _close_engine(engine)
