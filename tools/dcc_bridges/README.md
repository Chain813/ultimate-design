# UltimateDESIGN Harness L5-B — Local DCC Loopback Bridges

UltimateDESIGN supports **Dual-Mode 3D/CAD Modeling**:

1. **Offline Zero-Dependency Mode (Default)**: Works on any machine without SketchUp, Blender, or AutoCAD installed. Compiles deterministic editable deliverables directly from `UrbanDesignSceneIR`:
   - **AutoCAD**: 2D GB/T `.dxf` + 3D `3DFACE` `.dxf` + CGCS2000 `.prj` + AutoLISP `build_cad_scene.lsp`
   - **SketchUp**: Semantic Collada `.dae` + `.obj`/`.mtl` + native Ruby `build_urban_scene.rb`
   - **Blender**: Binary glTF 2.0 `.glb` + native `bpy` Python `build_urban_scene.py`
2. **Live DCC Loopback Bridge Mode (Optional)**: Connects to running local desktop modeling software over strictly loopback TCP (`127.0.0.1` / `::1`) using newline-delimited JSON-RPC.

## Before sending a planning proposal

Check the project, proposal ID, coordinate system, units and destination in the [agent workflow](../../docs/handover/AGENT_GUIDE.md). Approve the external write only after previewing the geometry. If the call times out, inspect the target application and output files before retrying. A local draft rollback cannot undo changes in another application.

## Default Loopback Ports

| Target Software | Plugin / Bridge File | Loopback Port | Environment Override |
| --- | --- | ---: | --- |
| **SketchUp** | `sketchup_bridge/` (packaged as `.rbz`) | `127.0.0.1:19831` | `UD_SKETCHUP_BRIDGE_PORT` |
| **Blender** | `blender_addon/ud_blender_bridge.py` | `127.0.0.1:19832` | `UD_BLENDER_BRIDGE_PORT` |
| **AutoCAD** | `autocad_bridge/ud_autocad_bridge.py` | `127.0.0.1:19833` | `UD_AUTOCAD_BRIDGE_PORT` |

## Security Architecture

- **Loopback Only**: Non-loopback hosts are unconditionally rejected (`NON_LOOPBACK_BRIDGE_FORBIDDEN`).
- **Mandatory Authentication**: Set `UD_BRIDGE_TOKEN` in your local environment (or copy the generated session key shown in the plugin UI). Requests without a matching key are rejected with `UNAUTHORIZED_BRIDGE_TOKEN`.
- **Zero Dynamic Code Execution**: Bridges accept only strictly allowlisted semantic commands (`ping`, `get_scene_info`, `sync_scene_ir`, `modify_building_params`, `set_camera_scene`, `set_shadow_time`, `capture_viewport_png` / `import_dxf`, `zoom_extents`, `capture_viewport`). Arbitrary scripts are never executed over the socket.
- **Human-in-the-Loop Gating**: In the autonomous planning agent (`pack_modeling_dcc`), `sync_live_dcc_scene` is classified as `external_write` and ALWAYS pauses for explicit user approval even in `auto_sandbox` mode.

## Installation Quickstart

### 1. SketchUp (`.rbz`)
1. Download `ud_sketchup_bridge.rbz` from **三维建模 -> SketchUp 深度导出与联动** (or `GET /api/v1/harness-modeling/sketchup/plugin-rbz`).
2. In SketchUp: **Window -> Extension Manager -> Install Extension...** and select `ud_sketchup_bridge.rbz`.
3. Open **Extensions -> UltimateDESIGN Bridge -> Start Loopback Bridge**.

### 2. Blender (`ud_blender_bridge.py`)
1. Download `ud_blender_bridge.py` from **三维建模 -> Blender 导出与实时桥接** (or `GET /api/v1/harness-modeling/blender/addon`).
2. In Blender: **Edit -> Preferences -> Add-ons -> Install...**, enable **UltimateDESIGN Urban Modeling Bridge**.
3. Open the 3D Viewport right sidebar (`N`) -> **UltimateDESIGN** tab -> **Start UltimateDESIGN Bridge**.

### 3. AutoCAD (`ud_autocad_bridge.py`)
1. Open AutoCAD with a drawing active on Windows.
2. Start the local bridge daemon with your session key set via `UD_BRIDGE_TOKEN`:
   ```powershell
   $env:UD_BRIDGE_TOKEN = "ud-dev"
   python tools/dcc_bridges/autocad_bridge/ud_autocad_bridge.py
   ```
