"""Comprehensive backend tests for Harness Process Figure Gallery (`/api/v1/harness-figures`)."""
from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
import sys
import types

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from desktop.backend import main as backend_main
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import ToolContext, ToolDef, ToolPack, ToolRegistry
from desktop.backend.harness_figures import (
    ExportPathError,
    FigureGalleryStore,
    export_figures_to_folder,
    maybe_record_tool_figure,
    validate_export_directory,
)


def _sample_png_data_url(width: int = 120, height: int = 80) -> str:
    buf = BytesIO()
    im = Image.new("RGB", (width, height), color=(240, 245, 250))
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _sample_overlay_fc() -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[125.330, 43.890], [125.334, 43.890], [125.334, 43.893], [125.330, 43.893], [125.330, 43.890]]],
                },
                "properties": {"layer": "boundary", "name": "研究范围"},
            },
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[125.331, 43.891], [125.332, 43.891], [125.332, 43.892], [125.331, 43.892], [125.331, 43.891]]],
                },
                "properties": {"layer": "massing", "role": "proposed", "height_m": 24.0},
            },
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[125.3315, 43.8915], [125.3322, 43.8915]],
                },
                "properties": {"layer": "fire_conflict", "status": "blocked"},
            },
        ],
    }


def test_auto_figure_rendering_spatial_chart_and_skip_metadata(tmp_path: Path):
    proj_dir = tmp_path / "proj_fig"
    proj_dir.mkdir()
    ws = proj_dir / "workspace.duckdb"
    ws.write_bytes(b"READONLY_BASELINE_SENTINEL")
    ws_before = ws.read_bytes()

    # 1. Non-visual metadata tool MUST be skipped (zero junk figures)
    skipped = maybe_record_tool_figure(
        project_dir=proj_dir,
        project_id="proj_fig",
        tool_name="load_tool_pack",
        raw_result={"status": "ok", "loaded_packs": ["pack_statutory"]},
    )
    assert skipped is None

    # 2. Spatial tool renders both high-res PNG (stamped GB 45438) and vector SVG
    fig1 = maybe_record_tool_figure(
        project_dir=proj_dir,
        project_id="proj_fig",
        tool_name="check_sunlight_and_fire",
        raw_result={
            "status": "blocked",
            "receipt_id": "rcpt_sun_001",
            "site_latitude_deg": 43.89,
            "noon_solar_altitude_deg": 26.0,
            "noon_shadow_factor": 2.05,
            "min_sunshine_hours": 0.0,
            "violation_count": 3,
        },
        overlay_geojson=_sample_overlay_fc(),
    )
    assert fig1 is not None
    assert fig1["seq_no"] == 1
    assert fig1["has_svg"] is True
    assert fig1["png_bytes"] > 10_000
    assert fig1["svg_bytes"] > 500
    assert fig1["metrics"]["min_sunshine_hours"] == 0.0  # Real zero preserved!

    store = FigureGalleryStore(proj_dir, "proj_fig")
    png_path, _ = store.resolve_figure_file(fig1["figure_id"], "png")
    svg_path, _ = store.resolve_figure_file(fig1["figure_id"], "svg")
    png_bytes = png_path.read_bytes()
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"GB 45438" in png_bytes
    assert "<svg" in svg_path.read_text(encoding="utf-8")

    # 3. Chart-only analytical tool renders cleanly with missing metric kept None (never 0)
    fig2 = maybe_record_tool_figure(
        project_dir=proj_dir,
        project_id="proj_fig",
        tool_name="estimate_sponge_city_runoff",
        raw_result={
            "status": "ok",
            "receipt_id": "rcpt_sponge_002",
            "runoff_coeff": 0.42,
            "annual_control_rate_pct": 78.5,
            "peak_reduction_pct": 31.2,
            "demolition_ratio": None,
        },
    )
    assert fig2 is not None
    assert fig2["seq_no"] == 2
    assert fig2["has_svg"] is True
    assert fig2["metrics"]["demolition_ratio"] is None

    # workspace.duckdb strictly untouched
    assert ws.read_bytes() == ws_before


def test_tool_pipeline_auto_records_figure_without_polluting_artifact_images(tmp_path: Path):
    proj_dir = tmp_path / "proj_pipe"
    proj_dir.mkdir()
    reg = ToolRegistry()
    reg.register_pack(
        ToolPack(
            pack_id="pack_statutory",
            title="法定规范",
            description="test",
            default_loaded_for_modes=("general",),
        )
    )
    reg.register_tool(
        ToolDef(
            name="check_sunlight_and_fire",
            pack_id="pack_statutory",
            title="日照与消防校核",
            description="test",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=lambda _ctx, _args: {
                "status": "ok",
                "receipt_id": "rcpt_pipe_sun",
                "min_sunshine_hours": 2.5,
                "violation_count": 0,
                "overlay_geojson": _sample_overlay_fc(),
            },
        )
    )
    pipe = ToolExecutionPipeline(reg)
    ctx = ToolContext(
        project_id="proj_pipe",
        project_dir=proj_dir,
        session_id="sess_1",
        permission_preset="balanced",
    )
    out = pipe.execute("check_sunlight_and_fire", {}, ctx)
    assert out["status"] == "ok"
    assert out["artifact_images"] == []  # Vision token budget not inflated!
    assert out["result"]["figure"]["figure_id"].startswith("fig_")
    assert out["llm_result"]["figure"]["seq_no"] == 1

    listed = FigureGalleryStore(proj_dir, "proj_pipe").list_figures()
    assert len(listed) == 1
    assert listed[0]["receipt_id"] == "rcpt_pipe_sun"


def test_custom_folder_export_selection_no_overwrite_and_path_guards(tmp_path: Path):
    proj_dir = tmp_path / "proj_exp"
    proj_dir.mkdir()
    fig1 = maybe_record_tool_figure(
        project_dir=proj_dir,
        project_id="proj_exp",
        tool_name="check_sunlight_and_fire",
        raw_result={"status": "ok", "min_sunshine_hours": 3.0},
        overlay_geojson=_sample_overlay_fc(),
    )
    fig2 = maybe_record_tool_figure(
        project_dir=proj_dir,
        project_id="proj_exp",
        tool_name="estimate_solar_microclimate",
        raw_result={"status": "ok", "annual_solar_kwh_m2": 1320.5, "svf_mean": 0.64},
    )
    assert fig1 is not None and fig2 is not None

    export_dir = tmp_path / "my_ppt_assets"
    export_dir.mkdir()
    # Pre-existing user file with same name MUST NEVER be overwritten
    existing = export_dir / "01_日照时长与消防间距校核.png"
    existing.write_bytes(b"USER_CUSTOM_PPT_ASSET_DO_NOT_TOUCH")

    # Export ONLY fig1 (selective export) in both PNG + SVG
    res = export_figures_to_folder(
        project_dir=proj_dir,
        project_id="proj_exp",
        figure_ids=[fig1["figure_id"]],
        target_dir=str(export_dir),
        formats=["png", "svg"],
        include_manifest=True,
    )
    assert res["status"] == "ok"
    assert res["exported_figure_count"] == 1
    assert res["exported_file_count"] == 2
    assert existing.read_bytes() == b"USER_CUSTOM_PPT_ASSET_DO_NOT_TOUCH"
    assert (export_dir / "01_日照时长与消防间距校核_2.png").is_file()
    assert (export_dir / "01_日照时长与消防间距校核.svg").is_file()
    assert res["manifest_path"] and Path(res["manifest_path"]).is_file()
    manifest = json.loads(Path(res["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["figure_count"] == 1
    assert manifest["items"][0]["figure_id"] == fig1["figure_id"]

    # Security guards on target directory
    with pytest.raises(ExportPathError):
        validate_export_directory("relative/folder")
    with pytest.raises(ExportPathError):
        validate_export_directory(str(tmp_path / "a" / ".." / "b"))
    with pytest.raises(ExportPathError):
        validate_export_directory("C:\\Windows\\TempExport")


def test_figures_http_routes_snapshot_list_image_export_delete(tmp_path: Path, monkeypatch):
    from threading import RLock

    proj_dir = tmp_path / "proj_http"
    proj_dir.mkdir()
    export_dir = tmp_path / "custom_out"

    class _DummyEngine:
        _lock = RLock()

        def _get_project_lock(self, _pid: str):
            return self._lock

    dummy_engine = _DummyEngine()

    monkeypatch.setattr(
        "desktop.backend.routers.harness_figures.active_project",
        lambda pid: (dummy_engine, pid, proj_dir),
    )
    monkeypatch.setattr(
        "desktop.backend.routers.harness_figures._active_dir",
        lambda engine, pid: proj_dir,
    )
    monkeypatch.setattr("desktop.backend.deps.verify_session_token", lambda: None)

    app = backend_main.create_app()
    client = TestClient(app)

    # 1. Empty list
    r0 = client.get("/api/v1/harness-figures/list", params={"project_id": "proj_http"})
    assert r0.status_code == 200
    assert r0.json()["count"] == 0

    # 2. Reject invalid canvas snapshot (long enough to pass schema length, rejected by PNG check)
    bad = client.post(
        "/api/v1/harness-figures/snapshot",
        json={"project_id": "proj_http", "image_data_url": "data:image/jpeg;base64," + ("A" * 40), "title": "bad"},
    )
    assert bad.status_code == 400

    # 3. Valid canvas snapshot
    ok_snap = client.post(
        "/api/v1/harness-figures/snapshot",
        json={
            "project_id": "proj_http",
            "image_data_url": _sample_png_data_url(200, 120),
            "title": "长春三维画布视角",
            "camera": {"zoom": 15.2, "pitch": 55.0, "bearing": -18.5},
        },
    )
    assert ok_snap.status_code == 200
    fig = ok_snap.json()["figure"]
    fid = fig["figure_id"]
    assert fig["width_px"] == 200 and fig["height_px"] == 120

    # 4. Fetch image bytes
    img_res = client.get(f"/api/v1/harness-figures/{fid}/image", params={"project_id": "proj_http", "fmt": "png"})
    assert img_res.status_code == 200
    assert img_res.headers["content-type"].startswith("image/png")
    assert img_res.content.startswith(b"\x89PNG\r\n\x1a\n")

    # 5. Export selected snapshot to custom folder
    exp_res = client.post(
        "/api/v1/harness-figures/export-folder",
        json={
            "project_id": "proj_http",
            "figure_ids": [fid],
            "target_dir": str(export_dir),
            "formats": ["png", "svg"],
            "include_manifest": True,
        },
    )
    assert exp_res.status_code == 200
    exp_body = exp_res.json()
    assert exp_body["exported_figure_count"] == 1
    assert exp_body["exported_file_count"] == 1  # canvas snapshot is PNG-only, svg cleanly skipped
    assert exp_body["skipped_svg_count"] == 1
    assert Path(exp_body["files"][0]["path"]).is_file()

    # 6. Delete figure cleans DB & disk
    del_res = client.delete(f"/api/v1/harness-figures/{fid}", params={"project_id": "proj_http"})
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True
    r_after = client.get("/api/v1/harness-figures/list", params={"project_id": "proj_http"})
    assert r_after.json()["count"] == 0


def test_semantic_style_status_alerts_l6_layers_and_overlay_parity():
    from desktop.backend.harness_figures.renderer import _semantic_style

    sentinel = "#123456"

    # 1. S4 massing_volume alert states MUST NOT be hijacked as blue Pareto
    blocked_mv = _semantic_style({"kind": "massing_volume", "status": "blocked"}, sentinel)
    assert blocked_mv[0] == "#DC2626", f"Expected crimson for blocked massing_volume, got {blocked_mv}"
    assert blocked_mv[0] != "#0071E3"

    insuff_mv = _semantic_style({"kind": "massing_volume", "status": "insufficient_data"}, sentinel)
    assert insuff_mv[0] == "#CA7000", f"Expected amber for insufficient_data massing_volume, got {insuff_mv}"
    assert insuff_mv[0] != "#0071E3"

    # Explicit Pareto frontier layer remains #0071E3; non-alert massing_volume retains proposed blue
    pareto_edge = _semantic_style({"layer": "pareto_frontier_building"}, sentinel)[0]
    assert pareto_edge == "#0071E3"
    ok_mv = _semantic_style({"kind": "massing_volume"}, sentinel)
    assert ok_mv[0] == "#0071E3"

    # 2. fire_rescue_pad is status-aware BEFORE generic "fire" crimson
    pad_ok = _semantic_style({"layer": "fire_rescue_pad", "status": "ok"}, sentinel)
    assert pad_ok[0] == "#059669" and pad_ok[1] == "#A7F3D0"
    pad_blocked = _semantic_style({"layer": "fire_rescue_pad", "status": "blocked"}, sentinel)
    assert pad_blocked[0] == "#DC2626" and pad_blocked[1] == "#FECACA"
    pad_insuff = _semantic_style({"layer": "fire_rescue_pad", "status": "insufficient_data"}, sentinel)
    assert pad_insuff[0] == "#CA7000"

    # 3. Explicit crimson rules for slant_plane_breach, protected_lock_collision, landuse_incompatibility & severity="blocked"
    for props in (
        {"layer": "slant_plane_breach"},
        {"layer": "protected_lock_collision"},
        {"layer": "landuse_incompatibility"},
        {"layer": "landuse_incompatibility", "severity": "blocked"},
        {"kind": "massing_volume", "severity": "blocked"},
    ):
        edge, _face, _lw, _alpha, label = _semantic_style(props, sentinel)
        assert edge == "#DC2626", f"Expected crimson for {props}, got {edge}"
        assert label != "分析图层要素"

    # 4. L6-B semantic strip/branch road rules BEFORE generic "road" blue
    assert _semantic_style({"layer": "parcel_deducted_strip"}, sentinel)[0] == "#D97706"
    assert _semantic_style({"layer": "road_widening_strip"}, sentinel)[0] == "#EA580C"
    assert _semantic_style({"layer": "internal_branch_road"}, sentinel)[0] == "#F59E0B"

    # 5. Shared 5 color-family parity with Track 3 (overlay.ts)
    assert _semantic_style({"layer": "tod_concourse"}, sentinel)[0] == "#7C3AED"
    assert _semantic_style({"layer": "basement_envelope"}, sentinel)[0] == "#0F766E"
    vt_default = _semantic_style({"layer": "vitality_tidal_zone", "typology": "transitional_mixed"}, sentinel)
    assert vt_default[0] == "#7C3AED" and vt_default[1] == "#DDD6FE"
    assert _semantic_style({"layer": "inundation_hotspot", "severity": "high"}, sentinel)[0] == "#BE123C"
    assert _semantic_style({"layer": "inundation_hotspot", "severity": "blocked"}, sentinel)[0] == "#BE123C"
    assert _semantic_style({"layer": "inundation_hotspot", "severity": "moderate"}, sentinel)[0] == "#0284C7"
    shadow_style = _semantic_style({"layer": "sunlight_shadow"}, sentinel)
    assert shadow_style[0] == "#334155" and shadow_style[1] == "#CBD5E1"
