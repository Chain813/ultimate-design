"""Unified Loopback-Only DCC Bridge Manager for SketchUp / Blender / AutoCAD.

Security & reliability invariants:
- Strictly enforces loopback host (`127.0.0.1`, `::1`, `localhost`), unconditionally
  rejecting any non-loopback host with `NON_LOOPBACK_BRIDGE_FORBIDDEN`.
- Validates target software (`sketchup`, `blender`, `autocad`) and strictly allowlisted
  JSON-RPC commands (ZERO arbitrary script execution).
- Sends newline-delimited JSON-RPC over TCP with `token` authentication and bounded timeouts.
- Gracefully reports offline status (`connected: False, mode: "offline"`) when local desktop
  modeling software isn't running, and supports deterministic white-model PNG fallback in
  `capture_viewport` so `gemini-helium` multimodal vision always works.
"""
from __future__ import annotations

import base64
from io import BytesIO
import json
import math
import os
from pathlib import Path
import socket
import tempfile
from typing import Any
from uuid import uuid4

from PIL import Image, ImageDraw

from desktop.backend.harness_modeling.blender_bridge import detect_local_blender
from desktop.backend.harness_planning.sunlight_fire import STANDARD_DAYS, solar_position
from desktop.backend.harness_s6.compliance import build_gb45438_metadata, stamp_png_gb45438

ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
ALLOWED_DCC_TARGETS: frozenset[str] = frozenset({"sketchup", "blender", "autocad"})

DEFAULT_BRIDGE_PORTS: dict[str, int] = {
    "sketchup": 19831,
    "blender": 19832,
    "autocad": 19833,
}

_PORT_ENV_VARS: dict[str, str] = {
    "sketchup": "UD_SKETCHUP_BRIDGE_PORT",
    "blender": "UD_BLENDER_BRIDGE_PORT",
    "autocad": "UD_AUTOCAD_BRIDGE_PORT",
}

ALLOWED_RPC_COMMANDS: frozenset[str] = frozenset({
    "ping",
    "get_scene_info",
    "sync_scene_ir",
    "modify_building_params",
    "set_camera_scene",
    "set_shadow_time",
    "capture_viewport_png",
    "import_dxf",
    "zoom_extents",
    "capture_viewport",
})

MAX_RPC_RESPONSE_BYTES = 24 * 1024 * 1024


class DCCBridgeError(ValueError):
    """Structured error raised on policy violations (non-loopback host, unknown target/cmd)."""

    def __init__(self, code: str, message: str = "", *, status_code: int = 422) -> None:
        self.code = code
        self.message = message or code
        self.status_code = status_code
        super().__init__(f"{code}: {self.message}" if message else code)


def validate_loopback_host(host: str | None) -> str:
    """Strictly allow only loopback hosts (`127.0.0.1`, `::1`, `localhost`)."""
    cleaned = str(host or "127.0.0.1").strip().lower()
    if cleaned not in ALLOWED_LOOPBACK_HOSTS:
        raise DCCBridgeError(
            "NON_LOOPBACK_BRIDGE_FORBIDDEN",
            f"DCC 实时桥接严格限定本机回环地址 (127.0.0.1 / ::1 / localhost)，拒绝访问: {cleaned}",
            status_code=422,
        )
    return cleaned


def validate_dcc_target(target: str) -> str:
    cleaned = str(target or "").strip().lower()
    if cleaned not in ALLOWED_DCC_TARGETS:
        raise DCCBridgeError(
            "UNSUPPORTED_DCC_TARGET",
            f"不支持的建模软件目标: {cleaned}（仅支持 sketchup / blender / autocad）",
            status_code=422,
        )
    return cleaned


def _make_receipt(prefix: str) -> str:
    return f"rcpt_{prefix}_{uuid4().hex[:10]}"


def _render_fallback_white_model_png(
    scene_ir: dict[str, Any] | None,
    *,
    width: int = 960,
    height: int = 640,
    camera_preset: str = "Birdseye_SW",
) -> bytes:
    """Render deterministic white-model PNG using `mesh_3d.render_scene_preview_png` or PIL isometric fallback."""
    if isinstance(scene_ir, dict):
        try:
            from desktop.backend.harness_modeling.mesh_3d import render_scene_preview_png

            return render_scene_preview_png(
                scene_ir,
                width=width,
                height=height,
                camera_name=camera_preset,
            )
        except Exception:
            pass

    w = max(320, min(1920, int(width)))
    h = max(240, min(1280, int(height)))
    img = Image.new("RGB", (w, h), (245, 246, 248))
    draw = ImageDraw.Draw(img)

    buildings = (scene_ir.get("buildings") if isinstance(scene_ir, dict) else None) or []
    rings: list[tuple[list[tuple[float, float]], float, str]] = []
    xs: list[float] = []
    ys: list[float] = []
    for b in buildings:
        if not isinstance(b, dict):
            continue
        fp = b.get("footprint_local_m") or []
        pts = [(float(p[0]), float(p[1])) for p in fp if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) >= 3:
            bh = float(b.get("height_m") or b.get("podium_height_m") or 12.0)
            role = str(b.get("role") or "proposed")
            rings.append((pts, bh, role))
            for x, y in pts:
                xs.append(x)
                ys.append(y)

    if rings and xs and ys:
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        cx, cy = (minx + maxx) * 0.5, (miny + maxy) * 0.5
        span = max(maxx - minx, maxy - miny, 40.0)
        scale = min(w, h) * 0.55 / span
        angle = math.radians(35.0 if camera_preset != "Birdseye_SE" else -35.0)
        cos_a, sin_a = math.cos(angle), math.sin(angle)

        def proj(x: float, y: float, z: float) -> tuple[float, float]:
            dx, dy = x - cx, y - cy
            rx = dx * cos_a - dy * sin_a
            ry = dx * sin_a + dy * cos_a
            sx = w * 0.5 + rx * scale
            sy = h * 0.62 - ry * scale * 0.52 - z * scale * 0.85
            return sx, sy

        for pts, bh, role in sorted(rings, key=lambda item: sum(p[1] for p in item[0]) / len(item[0]), reverse=True):
            base_2d = [proj(x, y, 0.0) for x, y in pts]
            top_2d = [proj(x, y, bh) for x, y in pts]
            side_fill = (182, 198, 218) if role != "existing" else (196, 200, 206)
            top_fill = (224, 232, 242) if role != "existing" else (218, 222, 226)
            for i in range(len(pts)):
                j = (i + 1) % len(pts)
                quad = [base_2d[i], base_2d[j], top_2d[j], top_2d[i]]
                draw.polygon(quad, fill=side_fill, outline=(110, 120, 134))
            draw.polygon(top_2d, fill=top_fill, outline=(96, 108, 122))
    else:
        draw.rectangle([w * 0.15, h * 0.20, w * 0.85, h * 0.80], outline=(180, 186, 196), width=2)

    draw.rectangle([0, h - 32, w, h], fill=(238, 240, 244))
    scene_label = str((scene_ir or {}).get("scene_id") or "scene") if isinstance(scene_ir, dict) else "scene"
    draw.text((14, h - 22), f"UltimateDESIGN White-Model Fallback | {scene_label} | {camera_preset}", fill=(64, 72, 84))
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


class DCCBridgeManager:
    """Loopback-only TCP JSON-RPC client manager for SketchUp, Blender, and AutoCAD bridges."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        token: str | None = None,
        ports: dict[str, int] | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.host = validate_loopback_host(host)
        self.token = token if token is not None else os.environ.get("UD_BRIDGE_TOKEN", "")
        self.ports: dict[str, int] = dict(DEFAULT_BRIDGE_PORTS)
        if ports:
            for k, v in ports.items():
                tk = validate_dcc_target(k)
                self.ports[tk] = int(v)
        self.timeout_s = max(0.5, float(timeout_s))

    def resolve_port(self, target: str, port: int | None = None) -> int:
        t = validate_dcc_target(target)
        if port is not None:
            p = int(port)
            if not (1024 <= p <= 65535):
                raise DCCBridgeError("INVALID_BRIDGE_PORT", f"端口必须在 1024..65535 之间: {p}")
            return p
        env_raw = os.environ.get(_PORT_ENV_VARS[t], "").strip()
        if env_raw.isdigit() and 1024 <= int(env_raw) <= 65535:
            return int(env_raw)
        return self.ports[t]

    def send_rpc(
        self,
        target: str,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        host: str | None = None,
        port: int | None = None,
        token: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Send a strictly allowlisted newline-delimited JSON-RPC command over loopback TCP."""
        resolved_host = validate_loopback_host(host if host is not None else self.host)
        resolved_target = validate_dcc_target(target)
        cmd = str(command or "").strip()
        if cmd not in ALLOWED_RPC_COMMANDS:
            raise DCCBridgeError("COMMAND_NOT_ALLOWLISTED", f"命令未在白名单中: {cmd}")

        resolved_port = self.resolve_port(resolved_target, port)
        resolved_token = str(token if token is not None else (self.token or ""))
        eff_timeout = max(0.5, float(timeout_s if timeout_s is not None else self.timeout_s))

        req_obj = {
            "command": cmd,
            "token": resolved_token,
            "params": params if isinstance(params, dict) else {},
        }
        wire = (json.dumps(req_obj, ensure_ascii=False) + "\n").encode("utf-8")

        try:
            with socket.create_connection((resolved_host, resolved_port), timeout=eff_timeout) as sock:
                sock.settimeout(eff_timeout)
                sock.sendall(wire)
                chunks: list[bytes] = []
                total = 0
                while total < MAX_RPC_RESPONSE_BYTES:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                    if b"\n" in chunk:
                        break
            raw_reply = b"".join(chunks).split(b"\n", 1)[0].strip()
            if not raw_reply:
                return {
                    "status": "error",
                    "reason_code": "EMPTY_BRIDGE_RESPONSE",
                    "connected": True,
                    "mode": "live",
                    "target": resolved_target,
                    "host": resolved_host,
                    "port": resolved_port,
                }
            parsed = json.loads(raw_reply.decode("utf-8"))
            if not isinstance(parsed, dict):
                return {
                    "status": "error",
                    "reason_code": "INVALID_BRIDGE_RESPONSE",
                    "connected": True,
                    "mode": "live",
                    "target": resolved_target,
                    "host": resolved_host,
                    "port": resolved_port,
                }
            parsed.setdefault("target", resolved_target)
            parsed["host"] = resolved_host
            parsed["port"] = resolved_port
            parsed["connected"] = parsed.get("status") == "ok"
            parsed["mode"] = "live" if parsed.get("status") == "ok" else "error"
            return parsed
        except (ConnectionRefusedError, TimeoutError, socket.timeout, OSError) as exc:
            return {
                "status": "offline",
                "reason_code": "BRIDGE_OFFLINE",
                "connected": False,
                "mode": "offline",
                "target": resolved_target,
                "host": resolved_host,
                "port": resolved_port,
                "message": f"{resolved_target} 桥接服务未在 {resolved_host}:{resolved_port} 启动（{type(exc).__name__}）。",
            }
        except json.JSONDecodeError:
            return {
                "status": "error",
                "reason_code": "INVALID_BRIDGE_JSON",
                "connected": False,
                "mode": "error",
                "target": resolved_target,
                "host": resolved_host,
                "port": resolved_port,
            }

    def ping(
        self,
        target: str,
        *,
        host: str | None = None,
        port: int | None = None,
        token: str | None = None,
        timeout_s: float = 1.5,
    ) -> dict[str, Any]:
        res = self.send_rpc(target, "ping", {}, host=host, port=port, token=token, timeout_s=timeout_s)
        return {
            "target": validate_dcc_target(target),
            "host": res.get("host", self.host),
            "port": res.get("port", self.resolve_port(target, port)),
            "connected": bool(res.get("connected")),
            "mode": "live" if res.get("connected") else str(res.get("mode") or "offline"),
            "status": str(res.get("status") or "offline"),
            "reason_code": str(res.get("reason_code") or "BRIDGE_OFFLINE"),
            "version": res.get("version"),
            "protocol": res.get("protocol"),
            "message": res.get("message", ""),
        }

    def get_bridges_status(
        self,
        *,
        host: str | None = None,
        token: str | None = None,
        timeout_s: float = 0.75,
    ) -> dict[str, Any]:
        resolved_host = validate_loopback_host(host if host is not None else self.host)
        su = self.ping("sketchup", host=resolved_host, token=token, timeout_s=timeout_s)
        bl = self.ping("blender", host=resolved_host, token=token, timeout_s=timeout_s)
        bl["headless_blender"] = detect_local_blender()
        ac = self.ping("autocad", host=resolved_host, token=token, timeout_s=timeout_s)
        return {
            "status": "ok",
            "reason_code": "OK",
            "host": resolved_host,
            "bridges": {
                "sketchup": su,
                "blender": bl,
                "autocad": ac,
            },
        }

    def sync_scene(
        self,
        target: str,
        scene_ir: dict[str, Any] | Any,
        *,
        host: str | None = None,
        port: int | None = None,
        token: str | None = None,
        standard_day: str = "dahan",
        camera_preset: str = "Birdseye_SW",
        dxf_path: str | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        resolved_target = validate_dcc_target(target)
        resolved_host = validate_loopback_host(host if host is not None else self.host)
        scene = scene_ir.to_dict() if hasattr(scene_ir, "to_dict") else (dict(scene_ir) if isinstance(scene_ir, dict) else {})
        scene_id = str(scene.get("scene_id") or "")

        meta = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}
        lat = float(meta.get("site_latitude_deg") or 30.67)
        lon = float(meta.get("site_longitude_deg") or 104.08)
        day_key = "dongzhi" if str(standard_day or "dahan").lower() == "dongzhi" else "dahan"
        alt_deg, az_deg = solar_position(lat, float(STANDARD_DAYS[day_key]["declination_deg"]), 12.0)

        if resolved_target == "autocad":
            if dxf_path:
                res = self.send_rpc(
                    "autocad",
                    "import_dxf",
                    {"dxf_path": str(dxf_path)},
                    host=resolved_host,
                    port=port,
                    token=token,
                    timeout_s=timeout_s,
                )
            else:
                res = self.send_rpc(
                    "autocad",
                    "ping",
                    {},
                    host=resolved_host,
                    port=port,
                    token=token,
                    timeout_s=min(timeout_s, 5.0),
                )
        else:
            res = self.send_rpc(
                resolved_target,
                "sync_scene_ir",
                {
                    "scene_ir": scene,
                    "standard_day": day_key,
                    "latitude": lat,
                    "longitude": lon,
                    "solar_altitude_deg": round(alt_deg, 3),
                    "solar_azimuth_deg": round(az_deg, 3),
                    "camera_preset": camera_preset,
                },
                host=resolved_host,
                port=port,
                token=token,
                timeout_s=timeout_s,
            )

        return {
            "status": str(res.get("status") or "offline"),
            "reason_code": str(res.get("reason_code") or "BRIDGE_OFFLINE"),
            "target": resolved_target,
            "host": resolved_host,
            "port": res.get("port", self.resolve_port(resolved_target, port)),
            "connected": bool(res.get("connected")),
            "mode": "live" if res.get("connected") else str(res.get("mode") or "offline"),
            "scene_id": scene_id,
            "bridge_response": res,
            "receipt_id": _make_receipt(f"sync_{resolved_target[:4]}"),
        }

    def capture_viewport(
        self,
        target: str,
        scene_ir: dict[str, Any] | Any = None,
        *,
        host: str | None = None,
        port: int | None = None,
        token: str | None = None,
        camera_preset: str = "Birdseye_SW",
        width: int = 960,
        height: int = 640,
        fallback_white_model: bool = True,
        output_dir: str | Path | None = None,
        project_id: str | None = None,
        timeout_s: float = 20.0,
    ) -> dict[str, Any]:
        resolved_target = validate_dcc_target(target)
        resolved_host = validate_loopback_host(host if host is not None else self.host)
        scene = scene_ir.to_dict() if hasattr(scene_ir, "to_dict") else (dict(scene_ir) if isinstance(scene_ir, dict) else None)
        scene_id = str((scene or {}).get("scene_id") or "scene")
        w = max(320, min(1920, int(width)))
        h = max(240, min(1280, int(height)))

        cmd = "capture_viewport" if resolved_target == "autocad" else "capture_viewport_png"
        rpc_res = self.send_rpc(
            resolved_target,
            cmd,
            {"camera_preset": camera_preset, "width": w, "height": h},
            host=resolved_host,
            port=port,
            token=token,
            timeout_s=timeout_s,
        )

        png_bytes: bytes | None = None
        capture_mode = "offline"
        reason_code = str(rpc_res.get("reason_code") or "BRIDGE_OFFLINE")
        connected = bool(rpc_res.get("connected"))

        if rpc_res.get("status") == "ok":
            raw_b64 = rpc_res.get("png_base64") or rpc_res.get("image_base64")
            if isinstance(raw_b64, str) and raw_b64.strip():
                try:
                    decoded = base64.b64decode(raw_b64)
                    # Normalize BMP (AutoCAD) or any valid image into PNG
                    with Image.open(BytesIO(decoded)) as im:
                        buf = BytesIO()
                        im.convert("RGB").save(buf, format="PNG")
                        png_bytes = buf.getvalue()
                        w, h = im.size
                    capture_mode = "live"
                    reason_code = "OK"
                    connected = True
                except Exception:
                    png_bytes = None

        if png_bytes is None:
            if not fallback_white_model:
                return {
                    "status": "offline",
                    "reason_code": reason_code,
                    "target": resolved_target,
                    "mode": "offline",
                    "connected": False,
                    "scene_id": scene_id,
                    "bridge_response": rpc_res,
                    "receipt_id": _make_receipt("cap_off"),
                }
            png_bytes = _render_fallback_white_model_png(
                scene,
                width=w,
                height=h,
                camera_preset=camera_preset,
            )
            capture_mode = "fallback_white_model"
            reason_code = "FALLBACK_WHITE_MODEL"

        gb_meta = build_gb45438_metadata(
            origin="human",
            content_type="image",
            content_bytes=png_bytes,
            project_id=project_id or str((scene or {}).get("project_id") or ""),
        )
        stamped_png = stamp_png_gb45438(png_bytes, gb_meta)

        out_root = Path(output_dir) if output_dir is not None else Path(tempfile.gettempdir())
        out_root.mkdir(parents=True, exist_ok=True)
        fname = f"dcc_{resolved_target}_{camera_preset}_{uuid4().hex[:8]}.png"
        out_file = out_root / fname
        out_file.write_bytes(stamped_png)
        data_url = "data:image/png;base64," + base64.b64encode(stamped_png).decode("ascii")

        return {
            "status": "ok",
            "reason_code": reason_code,
            "target": resolved_target,
            "mode": capture_mode,
            "connected": connected,
            "scene_id": scene_id,
            "camera_preset": camera_preset,
            "filename": fname,
            "image_path": str(out_file),
            "artifact_path": str(out_file),
            "vision_image_path": str(out_file),
            "vision_data_url": data_url,
            "artifact_images": [str(out_file)],
            "width": w,
            "height": h,
            "bytes": len(stamped_png),
            "gb45438": gb_meta,
            "receipt_id": _make_receipt(f"cap_{resolved_target[:4]}"),
        }
