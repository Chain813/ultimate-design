"""SketchUp, Blender, AutoCAD bridge, `pack_modeling_dcc` tool-pack, and HTTP router tests for L5-B.

Covers:
  - SketchUp: `generate_sketchup_ruby_script` balanced Ruby blocks (`start_operation`/`commit_operation`,
    Tags, `pushpull`, `shadow_info`, `pages`, safe escaping of quotes), `build_sketchup_zip_bundle`
    (`.dae`/`.obj`/`.mtl`/`.rb`/metadata), `build_sketchup_plugin_rbz` valid ZIP with zero `eval`.
  - Blender & AutoCAD: `generate_blender_bpy_script` passes `ast.parse()`, `build_blender_zip_bundle`
    contains valid `.glb` + `.py`; `ud_blender_bridge.py` & `ud_autocad_bridge.py` pass `py_compile`
    with zero `exec`/`eval`; headless Blender absence gracefully returns `BLENDER_NOT_INSTALLED`.
  - Real loopback `socketserver.TCPServer` mock bridge test for `DCCBridgeManager`: rejects non-loopback
    host (`NON_LOOPBACK_BRIDGE_FORBIDDEN`), rejects wrong token, succeeds on `ping`, `sync_scene_ir`,
    and `capture_viewport_png`, and falls back cleanly when bridge is offline.
  - `pack_modeling_dcc` (10 tools): `verify_tool_catalog(build_default_registry())` == `ok=True`
    (>= 8 packs, >= 47 tools); `sync_live_dcc_scene` returns `guard_decision == "ask"` EVEN under
    `permission_preset == "auto_sandbox"`; `capture_dcc_viewport` returns a real PNG readable by vision.
  - Real `create_app()` `/api/v1/harness-modeling/*` HTTP routes + 401 auth check + 0-byte
    `workspace.duckdb` immutability.
"""
from __future__ import annotations

import ast
import base64
from hashlib import sha256
import io
import json
from pathlib import Path
import py_compile
import re
import socketserver
import threading
import zipfile

import ezdxf
from fastapi.testclient import TestClient
from PIL import Image
import pytest
import trimesh

from desktop.backend import main as backend_main
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import AgentToolRegistry, ToolContext, verify_tool_catalog
from desktop.backend.harness_modeling.blender_bridge import (
    build_blender_zip_bundle,
    detect_local_blender,
    generate_autocad_lisp_script,
    generate_blender_bpy_script,
    run_blender_headless,
)
from desktop.backend.harness_modeling.dcc_manager import DCCBridgeError, DCCBridgeManager
from desktop.backend.harness_modeling.scene_ir import build_scene_ir_from_geometries
from desktop.backend.harness_modeling.sketchup_bridge import (
    build_sketchup_plugin_rbz,
    build_sketchup_zip_bundle,
    generate_sketchup_ruby_script,
)
from desktop.backend.harness_r0 import scope as r0_scope
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l5b_dcc_http_site"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_tiny_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color=(60, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_scene(*, title: str = "L5B O'Reilly \"Quoted\" Site") -> dict:
    def rect(x0, y0, dx, dy):
        return {"type": "Polygon", "coordinates": [[[x0, y0], [x0 + dx, y0], [x0 + dx, y0 + dy], [x0, y0 + dy], [x0, y0]]]}

    return build_scene_ir_from_geometries(
        project_id=PID,
        site_boundary_wgs84=rect(104.080, 30.666, 0.004, 0.004),
        parcels=[{"parcel_id": "P-101", "landuse_code": "R2", "setback_m": 6.0, "geometry": rect(104.081, 30.667, 0.002, 0.002)}],
        buildings=[
            {
                "building_id": "EX-1",
                "role": "existing",
                "podium_floors": 4,
                "tower_floors": 0,
                "floor_height_m": 3.2,
                "roof_type": "flat",
                "geometry": rect(104.0812, 30.6672, 0.0004, 0.0003),
            },
            {
                "building_id": "PR-1",
                "role": "proposed",
                "podium_floors": 2,
                "tower_floors": 8,
                "floor_height_m": 3.3,
                "roof_type": "gable",
                "material_id": "proposed_tower",
                "geometry": rect(104.0818, 30.6676, 0.0005, 0.0004),
            },
        ],
        roads=[{"road_id": "RD-1", "width_m": 14.0, "geometry": {"type": "LineString", "coordinates": [[104.0805, 30.6680], [104.0835, 30.6680]]}}],
        green_water=[{"id": "GW-1", "kind": "park", "geometry": rect(104.0825, 30.6672, 0.0005, 0.0004)}],
        title=title,
    )


def _seed_http_project(tmp_path: Path):
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L5B路由测试工程", city="成都", clone_default=False)
    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    engine.ensure_project_initialized(PID)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L5B路由红线', 360000.0, 104.080, 30.666, 104.086, 30.672,
                ST_MakeEnvelope(104.080, 30.666, 104.086, 30.672));
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (301, '核心地块', 12000.0, 104.0815, 30.6680, 104.0830, 30.6692,
                ST_MakeEnvelope(104.0815, 30.6680, 104.0830, 30.6692));
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 5.0, 17.0, FALSE, 'modern', '', '', 500.0, 104.0817, 30.6682, 104.0821, 30.6685,
                ST_MakeEnvelope(104.0817, 30.6682, 104.0821, 30.6685));
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'osm_9', '中心路', 'secondary', 2, 'urban_road', 320.0, 104.081, 30.669, 104.085, 30.669,
                ST_GeomFromText('LINESTRING(104.081 30.669, 104.085 30.669)'));
    """)
    db.execute("CHECKPOINT")
    return engine, folder


def _has_forbidden_eval_exec(text: str) -> bool:
    return bool(re.search(r"\b(?:eval|exec)\s*\(", text))


# ── 1. SketchUp Ruby Script, ZIP Bundle & `.rbz` Plugin ──

def test_sketchup_ruby_bundle_and_rbz_safety():
    ir = _make_sample_scene(title="Site \"A\" & 'B'")
    rb = generate_sketchup_ruby_script(ir, standard_day="dahan")
    assert "start_operation" in rb
    assert "commit_operation" in rb
    assert "pushpull" in rb
    assert "shadow_info" in rb
    assert "pages" in rb
    assert "UD_01_Boundary" in rb
    assert "UD_04_Proposed_Podium" in rb
    assert "UD_05_Proposed_Tower" in rb
    assert not _has_forbidden_eval_exec(rb)
    # Quotes inside title must not break Ruby string literal syntax
    assert 'Site "A"' not in rb or '\\"A\\"' in rb or "Site \\\"A\\\"" in rb or "Site A" in rb
    # Ensure balanced module/def/end-style operation pairing
    assert rb.count("start_operation") == rb.count("commit_operation")

    zip_bytes, receipt = build_sketchup_zip_bundle(ir, standard_day="dahan")
    assert receipt.get("format", "").startswith("sketchup") or len(zip_bytes) > 500
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        for req in ("scene_sketchup.dae", "scene_sketchup.obj", "scene_sketchup.mtl", "build_urban_scene.rb", "origin_meta.json"):
            assert req in names, f"Missing {req} in SketchUp ZIP: {names}"
        assert b"<node" in zf.read("scene_sketchup.dae")

    rbz = build_sketchup_plugin_rbz()
    with zipfile.ZipFile(io.BytesIO(rbz), "r") as zf:
        names = set(zf.namelist())
        assert "ud_sketchup_bridge.rb" in names
        assert any(n.endswith("server.rb") for n in names)
        for n in names:
            if n.endswith(".rb"):
                body = zf.read(n).decode("utf-8")
                assert not _has_forbidden_eval_exec(body), f"Forbidden eval/exec in {n}"
                assert "127.0.0.1" in body or "localhost" in body or n == "ud_sketchup_bridge.rb"


# ── 2. Blender `bpy`, ZIP Bundle, Add-on & AutoCAD Bridge Safety ──

def test_blender_autocad_artifacts_ast_compile_and_headless_guard(tmp_path, monkeypatch):
    ir = _make_sample_scene()
    py_script = generate_blender_bpy_script(ir, standard_day="dahan")
    ast.parse(py_script)
    assert "bpy" in py_script
    assert not _has_forbidden_eval_exec(py_script)

    zip_bytes, _receipt = build_blender_zip_bundle(ir, standard_day="dahan")
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "scene_blender.glb" in names
        assert "build_urban_scene.py" in names
        ast.parse(zf.read("build_urban_scene.py").decode("utf-8"))
        glb_bytes = zf.read("scene_blender.glb")
        assert glb_bytes[:4] == b"glTF"
        loaded = trimesh.load(io.BytesIO(glb_bytes), file_type="glb")
        assert loaded is not None

    # AutoCAD AutoLISP generator
    lsp = generate_autocad_lisp_script(ir, dxf_path_hint="plan_2d.dxf")
    assert "(" in lsp and ")" in lsp
    assert lsp.count("(") == lsp.count(")")

    # Compile & safety-audit repo bridge Python files
    bridge_files = [
        REPO_ROOT / "tools" / "dcc_bridges" / "blender_addon" / "ud_blender_bridge.py",
        REPO_ROOT / "tools" / "dcc_bridges" / "autocad_bridge" / "ud_autocad_bridge.py",
    ]
    for bf in bridge_files:
        assert bf.exists(), f"Missing bridge file: {bf}"
        py_compile.compile(str(bf), doraise=True)
        src = bf.read_text(encoding="utf-8")
        assert not _has_forbidden_eval_exec(src), f"Forbidden eval/exec in {bf}"

    # Headless Blender absent -> graceful BLENDER_NOT_INSTALLED
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.delenv("UD_BLENDER_PATH", raising=False)
    det = detect_local_blender()
    assert det.get("installed") is False or det.get("available") is False
    hl_res = run_blender_headless(ir, tmp_path / "blender_out", standard_day="dahan")
    assert hl_res["status"] in {"unavailable", "blocked", "insufficient_data", "error"}
    assert hl_res["reason_code"] == "BLENDER_NOT_INSTALLED"


# ── 3. Real Loopback `TCPServer` Mock Bridge for `DCCBridgeManager` ──

def test_dcc_bridge_manager_real_loopback_tcp_auth_and_offline(tmp_path):
    expected_tok = "br-tok-9"
    bad_tok = "bad-tok"
    sample_png_b64 = base64.b64encode(_make_tiny_png_bytes()).decode("ascii")
    received_commands: list[str] = []

    class _BridgeHandler(socketserver.StreamRequestHandler):
        def handle(self):
            line = self.rfile.readline()
            if not line:
                return
            req = json.loads(line.decode("utf-8"))
            req_tok = req.get("token")
            cmd = req.get("command")
            received_commands.append(str(cmd))
            if req_tok != expected_tok:
                resp = {"status": "error", "error": "UNAUTHORIZED", "reason_code": "INVALID_BRIDGE_TOKEN"}
            elif cmd == "ping":
                resp = {"status": "ok", "app": "SketchUp-Mock", "version": "2024"}
            elif cmd == "sync_scene_ir":
                resp = {"status": "ok", "synced": True, "scene_id": (req.get("params") or {}).get("scene_ir", {}).get("scene_id")}
            elif cmd == "capture_viewport_png":
                resp = {"status": "ok", "png_base64": sample_png_b64, "width": 16, "height": 16}
            else:
                resp = {"status": "error", "error": "UNKNOWN_COMMAND"}
            self.wfile.write((json.dumps(resp) + "\n").encode("utf-8"))
            self.wfile.flush()

    class _ReusableTCPServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

    with _ReusableTCPServer(("127.0.0.1", 0), _BridgeHandler) as srv:
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ir = _make_sample_scene()

            # Non-loopback host MUST be rejected
            with pytest.raises((DCCBridgeError, ValueError)) as exc_info:
                DCCBridgeManager(host="192.0.2.10", token=expected_tok, ports={"sketchup": port}).ping("sketchup")
            assert "NON_LOOPBACK_BRIDGE_FORBIDDEN" in str(exc_info.value) or getattr(exc_info.value, "code", "") == "NON_LOOPBACK_BRIDGE_FORBIDDEN"

            # Wrong token rejected
            bad_mgr = DCCBridgeManager(host="127.0.0.1", token=bad_tok, ports={"sketchup": port}, timeout_s=3.0)
            bad_ping = bad_mgr.ping("sketchup")
            assert bad_ping.get("ok") is False or bad_ping.get("connected") is False

            # Valid token succeeds on ping, sync_scene_ir, capture_viewport_png
            mgr = DCCBridgeManager(host="127.0.0.1", token=expected_tok, ports={"sketchup": port}, timeout_s=3.0)
            p_res = mgr.ping("sketchup")
            assert p_res.get("connected") is True or p_res.get("ok") is True

            s_res = mgr.sync_scene("sketchup", ir)
            assert s_res.get("status") == "ok" and s_res.get("connected") is True

            c_res = mgr.capture_viewport("sketchup", ir, output_dir=tmp_path / "caps", fallback_white_model=False)
            assert c_res.get("status") == "ok"
            img_path = Path(c_res["image_path"])
            assert img_path.exists()
            img = Image.open(img_path)
            assert img.size == (16, 16)
            assert "ping" in received_commands and "sync_scene_ir" in received_commands and "capture_viewport_png" in received_commands
        finally:
            srv.shutdown()

    # After server shutdown, offline fallback works cleanly
    offline_mgr = DCCBridgeManager(host="127.0.0.1", token=expected_tok, ports={"sketchup": port}, timeout_s=1.0)
    off_ping = offline_mgr.ping("sketchup")
    assert off_ping.get("connected") is False
    off_cap = offline_mgr.capture_viewport("sketchup", _make_sample_scene(), output_dir=tmp_path / "caps_off", fallback_white_model=True)
    assert off_cap.get("status") == "ok"
    assert Path(off_cap["image_path"]).exists()


# ── 4. `pack_modeling_dcc` (10 Tools), Guard Enforcement & Vision PNG ──

def test_pack_modeling_dcc_catalog_auto_sandbox_ask_and_vision_png(tmp_path):
    engine, folder = _seed_http_project(tmp_path)
    reg = build_default_registry(include_extensions=True)
    report = verify_tool_catalog(reg)
    assert report["ok"] is True, report["issues"]
    assert report["pack_count"] >= 8
    assert report["tool_count"] >= 47
    pack = reg.get_pack("pack_modeling_dcc")
    assert pack is not None
    pack_tools = [t for t in reg.list_tools() if t.pack_id == "pack_modeling_dcc"]
    assert len(pack_tools) == 10

    pipeline = ToolExecutionPipeline(reg)
    agent_tools = AgentToolRegistry(reg, mode="parcel_massing")
    agent_tools.load_pack("pack_modeling_dcc")
    snap = agent_tools.capture_turn_snapshot()

    ctx = ToolContext(
        project_id=PID,
        project_dir=folder,
        engine=engine,
        permission_preset="auto_sandbox",
        agent_tools=agent_tools,
    )
    try:
        # Build scene IR
        b_res = pipeline.execute("build_scene_ir_from_project", {"variant": "A"}, ctx, turn_snapshot=snap)
        assert b_res["status"] == "ok", b_res
        b_payload = b_res.get("data") if isinstance(b_res.get("data"), dict) else (b_res.get("result") if isinstance(b_res.get("result"), dict) else b_res)
        scene_id = b_res.get("scene_id") or b_payload["scene_id"]

        # sync_live_dcc_scene MUST return guard_decision == "ask" EVEN under auto_sandbox
        sync_res = pipeline.execute(
            "sync_live_dcc_scene",
            {"target": "sketchup", "scene_id": scene_id},
            ctx,
            turn_snapshot=snap,
        )
        assert sync_res["guard_decision"] == "ask", sync_res

        # capture_dcc_viewport returns a real vision-readable PNG
        cap_res = pipeline.execute(
            "capture_dcc_viewport",
            {"target": "sketchup", "scene_id": scene_id, "fallback_white_model": True},
            ctx,
            turn_snapshot=snap,
        )
        assert cap_res["status"] == "ok", cap_res
        cap_payload = cap_res.get("data") if isinstance(cap_res.get("data"), dict) else (cap_res.get("result") if isinstance(cap_res.get("result"), dict) else cap_res)
        img_raw = (
            cap_res.get("vision_image_path")
            or cap_res.get("image_path")
            or cap_res.get("artifact_path")
            or cap_payload.get("vision_image_path")
            or cap_payload.get("image_path")
            or cap_payload.get("artifact_path")
        )
        img_path = Path(img_raw)
        assert img_path.exists()
        png_data = img_path.read_bytes()
        assert png_data[:8] == b"\x89PNG\r\n\x1a\n"
        im = Image.open(io.BytesIO(png_data))
        assert im.width > 0 and im.height > 0
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()


# ── 5. Real FastAPI `create_app()` `/api/v1/harness-modeling/*` HTTP Routes ──

def test_create_app_harness_modeling_routes_auth_and_immutability(tmp_path, monkeypatch):
    auth_hdr = "test-l5b"
    monkeypatch.setenv("UD_SESSION_TOKEN", auth_hdr)
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    # CRITICAL hygiene: set _ACTIVE_PROJECT_ID BEFORE switch_project and stub warmup
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: backend_main._spatial_warmup_done.set())

    engine, folder = _seed_http_project(tmp_path)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    ws_path = folder / "workspace.duckdb"
    app = backend_main.create_app()

    try:
        with TestClient(app, headers={"X-UD-Token": auth_hdr}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            engine._connections.pop(PID).close()
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 401 auth check without token
            unauth = TestClient(app).get("/api/v1/harness-modeling/scene-ir/list", params={"project_id": PID})
            assert unauth.status_code == 401

            # 1. Build Scene IR
            r_build = client.post("/api/v1/harness-modeling/scene-ir/build", json={"project_id": PID, "variant": "A"})
            assert r_build.status_code == 200, r_build.text
            built = r_build.json()
            assert built["status"] == "ok"
            scene_id = built["scene_id"]
            rev0 = built["scene_revision"]

            # 2. List & Get
            r_list = client.get("/api/v1/harness-modeling/scene-ir/list", params={"project_id": PID})
            assert r_list.status_code == 200
            assert any(item["scene_id"] == scene_id for item in r_list.json()["items"])
            r_get = client.get(f"/api/v1/harness-modeling/scene-ir/{scene_id}", params={"project_id": PID})
            assert r_get.status_code == 200 and r_get.json()["scene_id"] == scene_id

            # 3. Semantic Edit
            r_edit = client.post(
                f"/api/v1/harness-modeling/scene-ir/{scene_id}/edit",
                json={
                    "project_id": PID,
                    "operations": [{"op": "set_roof_type", "building_id": built["scene_ir"]["buildings"][0]["building_id"], "roof_type": "gable"}],
                },
            )
            assert r_edit.status_code == 200, r_edit.text
            assert r_edit.json()["scene_revision"] > rev0

            # 4. 3D Raytrace
            r_ray = client.post(
                f"/api/v1/harness-modeling/scene-ir/{scene_id}/raytrace-3d",
                json={"project_id": PID, "standard_day": "dahan", "step_minutes": 30, "svf_grid_step_m": 40.0},
            )
            assert r_ray.status_code == 200, r_ray.text
            assert r_ray.json()["status"] == "ok"

            # 5. CAD import-audit (DXF text + binary DWG guard)
            dxf = ezdxf.new("R2010")
            dxf.header["$INSUNITS"] = 6
            dxf.modelspace().add_lwpolyline([(0, 0), (50, 0), (50, 50), (0, 50)], close=True)
            sbuf = io.StringIO()
            dxf.write(sbuf)
            r_audit = client.post(
                "/api/v1/harness-modeling/cad/import-audit",
                json={"project_id": PID, "filename": "check.dxf", "dxf_text": sbuf.getvalue()},
            )
            assert r_audit.status_code == 200, r_audit.text
            assert r_audit.json()["status"] in {"ok", "warning"}

            # 6. CAD export ZIP
            r_cad = client.post("/api/v1/harness-modeling/cad/export", json={"project_id": PID, "scene_id": scene_id, "mode": "both"})
            assert r_cad.status_code == 200, r_cad.text
            assert r_cad.headers.get("content-type", "").startswith("application/zip")
            assert r_cad.headers.get("x-ud-roundtrip-passed", "").lower() == "true"
            with zipfile.ZipFile(io.BytesIO(r_cad.content), "r") as zf:
                assert "plan_2d.dxf" in zf.namelist() and "massing_3d.dxf" in zf.namelist()

            # 7. SketchUp export ZIP & plugin RBZ
            r_su = client.post("/api/v1/harness-modeling/sketchup/export", json={"project_id": PID, "scene_id": scene_id})
            assert r_su.status_code == 200, r_su.text
            with zipfile.ZipFile(io.BytesIO(r_su.content), "r") as zf:
                assert "build_urban_scene.rb" in zf.namelist() and "scene_sketchup.dae" in zf.namelist()

            r_rbz = client.get("/api/v1/harness-modeling/sketchup/plugin-rbz", params={"project_id": PID})
            assert r_rbz.status_code == 200, r_rbz.text
            with zipfile.ZipFile(io.BytesIO(r_rbz.content), "r") as zf:
                assert "ud_sketchup_bridge.rb" in zf.namelist()

            # 8. Blender export ZIP & add-on .py
            r_bl = client.post("/api/v1/harness-modeling/blender/export", json={"project_id": PID, "scene_id": scene_id})
            assert r_bl.status_code == 200, r_bl.text
            with zipfile.ZipFile(io.BytesIO(r_bl.content), "r") as zf:
                assert "scene_blender.glb" in zf.namelist() and "build_urban_scene.py" in zf.namelist()

            r_addon = client.get("/api/v1/harness-modeling/blender/addon", params={"project_id": PID})
            assert r_addon.status_code == 200, r_addon.text
            ast.parse(r_addon.content.decode("utf-8"))

            # 9. Bridges status + non-loopback rejection
            r_br = client.get("/api/v1/harness-modeling/bridges/status", params={"project_id": PID})
            assert r_br.status_code == 200, r_br.text
            assert {"sketchup", "blender", "autocad"} <= set(r_br.json()["bridges"].keys())

            r_bad_host = client.post(
                "/api/v1/harness-modeling/bridges/sketchup/sync",
                json={"project_id": PID, "scene_id": scene_id, "host": "198.51.100.5"},
            )
            assert r_bad_host.status_code == 422

            # Verify workspace.duckdb untouched
            engine._connections.pop(PID).close()
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
            engine._get_connection(PID)
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()
