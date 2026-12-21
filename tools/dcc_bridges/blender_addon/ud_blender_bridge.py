"""UltimateDESIGN Blender Live Bridge Add-on (Loopback 127.0.0.1:19832).

Install in Blender: Edit -> Preferences -> Add-ons -> Install... -> select `ud_blender_bridge.py`.

Security invariants:
- Strictly binds to `127.0.0.1` loopback interface (never remote interfaces).
- Mandatory authentication header/field checked with `hmac.compare_digest`.
- Main-thread safe execution via `bpy.app.timers` queue dispatch.
- Strictly allowlisted semantic commands; ZERO dynamic code execution.
"""
from __future__ import annotations

import base64
import hmac
import json
import math
import os
from pathlib import Path
import queue
import secrets
import socketserver
import tempfile
import threading
from typing import Any

try:
    import bpy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - allows syntax/module check outside Blender
    bpy = None

bl_info = {
    "name": "UltimateDESIGN Urban Modeling Bridge",
    "author": "UltimateDESIGN Team",
    "version": (1, 0, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar > UltimateDESIGN",
    "description": "Loopback JSON-RPC bridge for UltimateDESIGN Harness L5-B (127.0.0.1:19832).",
    "category": "Import-Export",
}

LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 19832
PROTOCOL_VERSION = "ud-dcc-rpc.v1"
MAX_REQUEST_BYTES = 16 * 1024 * 1024

ALLOWED_COMMANDS: frozenset[str] = frozenset({
    "ping",
    "get_scene_info",
    "sync_scene_ir",
    "modify_building_params",
    "set_camera_scene",
    "set_shadow_time",
    "capture_viewport_png",
})

COLLECTION_NAMES: tuple[str, ...] = (
    "UD_Boundary",
    "UD_Existing",
    "UD_Proposed",
    "UD_Roads",
    "UD_Landscape",
    "UD_Cameras",
)

MATERIAL_RGBA: dict[str, tuple[float, float, float, float]] = {
    "existing_gray": (0.78, 0.80, 0.82, 1.0),
    "proposed_podium": (0.91, 0.78, 0.60, 1.0),
    "proposed_tower": (0.73, 0.83, 0.93, 1.0),
    "proposed_roof": (0.58, 0.63, 0.68, 1.0),
    "road_asphalt": (0.36, 0.39, 0.43, 1.0),
    "green_park": (0.54, 0.74, 0.52, 1.0),
    "water_blue": (0.46, 0.69, 0.85, 1.0),
}

_WORK_QUEUE: queue.Queue[tuple[str, dict[str, Any], queue.Queue[dict[str, Any]]]] = queue.Queue()
_SERVER_LOCK = threading.Lock()
_SERVER_INSTANCE: _LoopbackBridgeServer | None = None
_SERVER_THREAD: threading.Thread | None = None
_ACTIVE_AUTH_KEY: str = ""


def _resolve_port() -> int:
    raw = os.environ.get("UD_BLENDER_BRIDGE_PORT", "").strip()
    if raw.isdigit() and 1024 <= int(raw) <= 65535:
        return int(raw)
    return DEFAULT_PORT


def _resolve_auth_key() -> str:
    global _ACTIVE_AUTH_KEY
    env_val = os.environ.get("UD_BRIDGE_TOKEN", "").strip()
    if env_val:
        _ACTIVE_AUTH_KEY = env_val
    elif not _ACTIVE_AUTH_KEY:
        _ACTIVE_AUTH_KEY = secrets.token_hex(16)
    return _ACTIVE_AUTH_KEY


def _verify_auth(provided: Any) -> bool:
    expected = _resolve_auth_key()
    cand = str(provided or "")
    if not expected or not cand:
        return False
    return hmac.compare_digest(cand.encode("utf-8"), expected.encode("utf-8"))


class _BridgeRequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        raw_line = self.rfile.readline(MAX_REQUEST_BYTES)
        if not raw_line or not raw_line.strip():
            self._send({"status": "error", "reason_code": "EMPTY_REQUEST"})
            return
        try:
            payload = json.loads(raw_line.decode("utf-8"))
        except Exception:
            self._send({"status": "error", "reason_code": "INVALID_JSON"})
            return
        if not isinstance(payload, dict):
            self._send({"status": "error", "reason_code": "INVALID_JSON_OBJECT"})
            return
        if not _verify_auth(payload.get("token")):
            self._send({"status": "error", "reason_code": "UNAUTHORIZED_BRIDGE_TOKEN"})
            return

        cmd = str(payload.get("command") or "")
        if cmd not in ALLOWED_COMMANDS:
            self._send({"status": "error", "reason_code": "COMMAND_NOT_ALLOWLISTED", "command": cmd})
            return

        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        reply_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        _WORK_QUEUE.put((cmd, params, reply_q))
        try:
            result = reply_q.get(timeout=25.0)
        except queue.Empty:
            result = {"status": "error", "reason_code": "MAIN_THREAD_TIMEOUT"}
        self._send(result)

    def _send(self, obj: dict[str, Any]) -> None:
        encoded = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        self.wfile.write(encoded)
        self.wfile.flush()


class _LoopbackBridgeServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _ensure_collection(name: str):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def _ensure_material(key: str):
    mat_name = f"UD_{key}"
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(name=mat_name)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        rgba = MATERIAL_RGBA.get(key, (0.8, 0.8, 0.8, 1.0))
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Roughness"].default_value = 0.65
    return mat


def _build_extruded_prism_mesh(
    name: str,
    ring: list[list[float]],
    z0: float,
    height_m: float,
    collection,
    material,
):
    pts = [(float(p[0]), float(p[1])) for p in ring if isinstance(p, (list, tuple)) and len(p) >= 2]
    if len(pts) > 3 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 3 or height_m <= 0.0:
        return None
    n = len(pts)
    z1 = z0 + height_m
    verts = [(x, y, z0) for x, y in pts] + [(x, y, z1) for x, y in pts]
    faces: list[tuple[int, ...]] = [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, n + j, n + i))
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(material)
    collection.objects.link(obj)
    return obj


def _handle_ping(_params: dict[str, Any]) -> dict[str, Any]:
    ver = ".".join(str(x) for x in bpy.app.version) if bpy is not None else "0.0.0"
    return {
        "status": "ok",
        "reason_code": "OK",
        "target": "blender",
        "protocol": PROTOCOL_VERSION,
        "version": ver,
        "port": _resolve_port(),
    }


def _handle_get_scene_info(_params: dict[str, Any]) -> dict[str, Any]:
    if bpy is None:
        return {"status": "error", "reason_code": "BLENDER_UNAVAILABLE"}
    ud_objs = [o.name for o in bpy.data.objects if o.get("ud_stable_uid")]
    cams = [o.name for o in bpy.data.objects if o.type == "CAMERA"]
    return {
        "status": "ok",
        "reason_code": "OK",
        "target": "blender",
        "scene_name": bpy.context.scene.name,
        "ud_object_count": len(ud_objs),
        "cameras": cams,
    }


def _handle_sync_scene_ir(params: dict[str, Any]) -> dict[str, Any]:
    if bpy is None:
        return {"status": "error", "reason_code": "BLENDER_UNAVAILABLE"}
    scene = params.get("scene_ir") if isinstance(params.get("scene_ir"), dict) else params
    cols = {name: _ensure_collection(name) for name in COLLECTION_NAMES}

    # Clear previously managed UltimateDESIGN objects
    for obj in list(bpy.data.objects):
        if obj.get("ud_managed"):
            bpy.data.objects.remove(obj, do_unlink=True)

    buildings = scene.get("buildings") if isinstance(scene.get("buildings"), list) else []
    built = 0
    for idx, b in enumerate(buildings):
        if not isinstance(b, dict):
            continue
        uid = str(b.get("stable_uid") or b.get("building_id") or f"bldg_{idx + 1}")
        role = str(b.get("role") or "proposed")
        fp = b.get("footprint_local_m")
        if not isinstance(fp, list) or len(fp) < 3:
            continue
        podium_h = float(b.get("podium_height_m") or 0.0)
        tower_h = float(b.get("tower_height_m") or 0.0)
        total_h = float(b.get("height_m") or (podium_h + tower_h) or 12.0)
        if podium_h <= 0.0 and tower_h <= 0.0:
            podium_h = total_h

        col = cols["UD_Existing"] if role == "existing" else cols["UD_Proposed"]
        mat = _ensure_material("existing_gray" if role == "existing" else "proposed_podium")
        obj = _build_extruded_prism_mesh(f"UD_{uid}", fp, 0.0, podium_h, col, mat)
        if obj is not None:
            obj["ud_managed"] = True
            obj["ud_stable_uid"] = uid
            obj["ud_height_m"] = total_h
            built += 1
        if role != "existing" and tower_h > 0.0:
            tfp = b.get("tower_footprint_local_m") if isinstance(b.get("tower_footprint_local_m"), list) else fp
            tobj = _build_extruded_prism_mesh(
                f"UD_{uid}_Tower", tfp, podium_h, tower_h, col, _ensure_material("proposed_tower")
            )
            if tobj is not None:
                tobj["ud_managed"] = True
                tobj["ud_stable_uid"] = uid

    _handle_set_shadow_time(params)
    return {
        "status": "ok",
        "reason_code": "OK",
        "target": "blender",
        "scene_id": str(scene.get("scene_id") or ""),
        "synced_buildings": built,
    }


def _handle_modify_building_params(params: dict[str, Any]) -> dict[str, Any]:
    if bpy is None:
        return {"status": "error", "reason_code": "BLENDER_UNAVAILABLE"}
    uid = str(params.get("stable_uid") or params.get("building_id") or "")
    matches = [o for o in bpy.data.objects if str(o.get("ud_stable_uid") or "") == uid]
    if not matches:
        return {"status": "error", "reason_code": "BUILDING_NOT_FOUND", "stable_uid": uid}
    new_h = float(params.get("height_m") or 0.0)
    for obj in matches:
        old_h = float(obj.get("ud_height_m") or 0.0)
        if new_h > 0.0 and old_h > 0.0:
            obj.scale.z *= new_h / old_h
            obj["ud_height_m"] = new_h
    return {"status": "ok", "reason_code": "OK", "stable_uid": uid, "updated_objects": len(matches)}


def _handle_set_camera_scene(params: dict[str, Any]) -> dict[str, Any]:
    if bpy is None:
        return {"status": "error", "reason_code": "BLENDER_UNAVAILABLE"}
    preset = str(params.get("camera_preset") or params.get("name") or "")
    cam_obj = bpy.data.objects.get(preset) or bpy.data.objects.get(f"UD_Cam_{preset}")
    if cam_obj is not None and cam_obj.type == "CAMERA":
        bpy.context.scene.camera = cam_obj
        return {"status": "ok", "reason_code": "OK", "camera_preset": preset}
    return {"status": "error", "reason_code": "CAMERA_PRESET_NOT_FOUND", "camera_preset": preset}


def _handle_set_shadow_time(params: dict[str, Any]) -> dict[str, Any]:
    if bpy is None:
        return {"status": "error", "reason_code": "BLENDER_UNAVAILABLE"}
    alt_deg = float(params.get("solar_altitude_deg") or 30.0)
    az_deg = float(params.get("solar_azimuth_deg") or 180.0)
    sun_obj = bpy.data.objects.get("UD_Solar_Sun")
    if sun_obj is None:
        sun_data = bpy.data.lights.new(name="UD_Solar_Sun", type="SUN")
        sun_data.energy = 4.0
        sun_obj = bpy.data.objects.new(name="UD_Solar_Sun", object_data=sun_data)
        bpy.context.scene.collection.objects.link(sun_obj)
    sun_obj["ud_managed"] = True
    sun_obj.rotation_euler = (math.radians(90.0 - alt_deg), 0.0, math.radians(180.0 - az_deg))
    return {"status": "ok", "reason_code": "OK", "solar_altitude_deg": alt_deg, "solar_azimuth_deg": az_deg}


def _handle_capture_viewport_png(params: dict[str, Any]) -> dict[str, Any]:
    if bpy is None:
        return {"status": "error", "reason_code": "BLENDER_UNAVAILABLE"}
    width = max(320, min(1920, int(params.get("width") or 960)))
    height = max(240, min(1280, int(params.get("height") or 640)))
    scene = bpy.context.scene
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.image_settings.file_format = "PNG"
    tmp_path = Path(tempfile.gettempdir()) / f"ud_blender_capture_{secrets.token_hex(6)}.png"
    scene.render.filepath = str(tmp_path)
    bpy.ops.render.render(write_still=True)
    if not tmp_path.is_file():
        return {"status": "error", "reason_code": "VIEWPORT_CAPTURE_FAILED"}
    raw = tmp_path.read_bytes()
    try:
        tmp_path.unlink(missing_ok=True)
    except OSError:
        pass
    return {
        "status": "ok",
        "reason_code": "OK",
        "target": "blender",
        "width": width,
        "height": height,
        "mime_type": "image/png",
        "png_base64": base64.b64encode(raw).decode("ascii"),
    }


_COMMAND_DISPATCH = {
    "ping": _handle_ping,
    "get_scene_info": _handle_get_scene_info,
    "sync_scene_ir": _handle_sync_scene_ir,
    "modify_building_params": _handle_modify_building_params,
    "set_camera_scene": _handle_set_camera_scene,
    "set_shadow_time": _handle_set_shadow_time,
    "capture_viewport_png": _handle_capture_viewport_png,
}


def _drain_main_thread_queue() -> float | None:
    for _ in range(8):
        try:
            cmd, params, reply_q = _WORK_QUEUE.get_nowait()
        except queue.Empty:
            break
        handler = _COMMAND_DISPATCH.get(cmd)
        if handler is None:
            reply_q.put({"status": "error", "reason_code": "COMMAND_NOT_ALLOWLISTED"})
        else:
            try:
                reply_q.put(handler(params))
            except Exception as exc:
                reply_q.put({"status": "error", "reason_code": "BLENDER_EXEC_ERROR", "message": str(exc)[:300]})
    return 0.05 if _SERVER_INSTANCE is not None else None


def start_bridge_server() -> bool:
    global _SERVER_INSTANCE, _SERVER_THREAD
    with _SERVER_LOCK:
        if _SERVER_INSTANCE is not None:
            return True
        _resolve_auth_key()
        port = _resolve_port()
        srv = _LoopbackBridgeServer((LOOPBACK_HOST, port), _BridgeRequestHandler)
        _SERVER_INSTANCE = srv
        _SERVER_THREAD = threading.Thread(target=srv.serve_forever, name="ud_blender_bridge", daemon=True)
        _SERVER_THREAD.start()
        if bpy is not None and not bpy.app.timers.is_registered(_drain_main_thread_queue):
            bpy.app.timers.register(_drain_main_thread_queue, persistent=True)
        return True


def stop_bridge_server() -> bool:
    global _SERVER_INSTANCE, _SERVER_THREAD
    with _SERVER_LOCK:
        srv = _SERVER_INSTANCE
        _SERVER_INSTANCE = None
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        _SERVER_THREAD = None
        return True


if bpy is not None:

    class UD_OT_StartBridge(bpy.types.Operator):
        bl_idname = "ud_bridge.start_server"
        bl_label = "Start UltimateDESIGN Bridge"

        def execute(self, context):
            start_bridge_server()
            self.report({"INFO"}, f"UltimateDESIGN Bridge listening on {LOOPBACK_HOST}:{_resolve_port()}")
            return {"FINISHED"}

    class UD_OT_StopBridge(bpy.types.Operator):
        bl_idname = "ud_bridge.stop_server"
        bl_label = "Stop UltimateDESIGN Bridge"

        def execute(self, context):
            stop_bridge_server()
            self.report({"INFO"}, "UltimateDESIGN Bridge stopped")
            return {"FINISHED"}

    class UD_PT_BridgePanel(bpy.types.Panel):
        bl_label = "UltimateDESIGN Bridge"
        bl_idname = "UD_PT_bridge_panel"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "UltimateDESIGN"

        def draw(self, context):
            layout = self.layout
            running = _SERVER_INSTANCE is not None
            layout.label(text=f"Status: {'LIVE' if running else 'OFFLINE'} ({LOOPBACK_HOST}:{_resolve_port()})")
            if not running:
                layout.operator(UD_OT_StartBridge.bl_idname)
            else:
                layout.operator(UD_OT_StopBridge.bl_idname)

    _CLASSES = (UD_OT_StartBridge, UD_OT_StopBridge, UD_PT_BridgePanel)
else:
    _CLASSES = ()


def register() -> None:
    if bpy is None:
        return
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    stop_bridge_server()
    if bpy is None:
        return
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
