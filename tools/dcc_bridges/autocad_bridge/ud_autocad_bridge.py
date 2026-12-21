"""UltimateDESIGN AutoCAD Windows Loopback Bridge (127.0.0.1:19833).

Run locally alongside an open AutoCAD session on Windows:
    python tools/dcc_bridges/autocad_bridge/ud_autocad_bridge.py

Security invariants:
- Strictly binds to `127.0.0.1` loopback interface (never remote interfaces).
- Mandatory per-session auth key verified with `hmac.compare_digest`.
- Strictly allowlisted semantic commands (`ping`, `get_scene_info`, `import_dxf`,
  `zoom_extents`, `capture_viewport`); ZERO dynamic code execution.
"""
from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
from pathlib import Path
import secrets
import socketserver
import tempfile
from typing import Any

LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 19833
PROTOCOL_VERSION = "ud-dcc-rpc.v1"
MAX_REQUEST_BYTES = 16 * 1024 * 1024

ALLOWED_COMMANDS: frozenset[str] = frozenset({
    "ping",
    "get_scene_info",
    "import_dxf",
    "zoom_extents",
    "capture_viewport",
})


def _attach_autocad():
    """Lazy COM attachment to a running AutoCAD instance on Windows."""
    try:
        import win32com.client  # type: ignore[import-not-found]

        return win32com.client.GetActiveObject("AutoCAD.Application")
    except Exception:
        return None


def _safe_local_dxf_path(raw_path: Any) -> Path | None:
    text = str(raw_path or "").strip()
    if not text or "\x00" in text or ".." in Path(text).parts:
        return None
    p = Path(text).resolve()
    if p.suffix.lower() != ".dxf" or not p.is_file():
        return None
    return p


class AutoCADBridgeState:
    def __init__(self, *, port: int = DEFAULT_PORT, auth_key: str | None = None) -> None:
        self.port = int(port)
        env_key = os.environ.get("UD_BRIDGE_TOKEN", "").strip()
        self.auth_key = (auth_key or env_key or secrets.token_hex(16)).strip()

    def verify_auth(self, provided: Any) -> bool:
        cand = str(provided or "")
        if not self.auth_key or not cand:
            return False
        return hmac.compare_digest(cand.encode("utf-8"), self.auth_key.encode("utf-8"))

    def dispatch(self, command: str, params: dict[str, Any]) -> dict[str, Any]:
        if command not in ALLOWED_COMMANDS:
            return {"status": "error", "reason_code": "COMMAND_NOT_ALLOWLISTED", "command": command}

        if command == "ping":
            acad = _attach_autocad()
            return {
                "status": "ok",
                "reason_code": "OK",
                "target": "autocad",
                "protocol": PROTOCOL_VERSION,
                "autocad_attached": acad is not None,
                "version": str(getattr(acad, "Version", "detached")) if acad is not None else "detached",
                "port": self.port,
            }

        acad = _attach_autocad()
        if acad is None:
            return {
                "status": "offline",
                "reason_code": "AUTOCAD_NOT_ATTACHED",
                "message": "未检测到正在运行的 AutoCAD COM 实例，请先打开 AutoCAD。",
            }

        if command == "get_scene_info":
            doc = acad.ActiveDocument
            return {
                "status": "ok",
                "reason_code": "OK",
                "target": "autocad",
                "document_name": str(getattr(doc, "Name", "")),
                "layer_count": int(getattr(doc.Layers, "Count", 0)),
            }

        if command == "import_dxf":
            dxf_path = _safe_local_dxf_path(params.get("dxf_path"))
            if dxf_path is None:
                return {"status": "error", "reason_code": "INVALID_DXF_PATH"}
            doc = acad.ActiveDocument
            safe_posix = dxf_path.as_posix().replace('"', "")
            doc.SendCommand(f'_.-INSERT "{safe_posix}" 0,0,0 1 1 0\n')
            acad.ZoomExtents()
            return {"status": "ok", "reason_code": "OK", "imported_dxf": str(dxf_path)}

        if command == "zoom_extents":
            acad.ZoomExtents()
            return {"status": "ok", "reason_code": "OK"}

        if command == "capture_viewport":
            doc = acad.ActiveDocument
            tmp_stem = Path(tempfile.gettempdir()) / f"ud_acad_cap_{secrets.token_hex(6)}"
            bmp_path = Path(f"{tmp_stem}.bmp")
            try:
                sset = doc.SelectionSets.Add(f"UD_CAP_{secrets.token_hex(4)}")
                doc.Export(str(tmp_stem), "BMP", sset)
                sset.Delete()
            except Exception as exc:
                return {"status": "error", "reason_code": "AUTOCAD_CAPTURE_FAILED", "message": str(exc)[:240]}
            if not bmp_path.is_file():
                return {"status": "error", "reason_code": "AUTOCAD_CAPTURE_EMPTY"}
            raw = bmp_path.read_bytes()
            try:
                bmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return {
                "status": "ok",
                "reason_code": "OK",
                "target": "autocad",
                "mime_type": "image/bmp",
                "image_base64": base64.b64encode(raw).decode("ascii"),
            }

        return {"status": "error", "reason_code": "COMMAND_NOT_ALLOWLISTED"}


class _AutoCADTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, state: AutoCADBridgeState) -> None:
        self.bridge_state = state
        super().__init__((LOOPBACK_HOST, state.port), _AutoCADRequestHandler)


class _AutoCADRequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        srv: _AutoCADTCPServer = self.server  # type: ignore[assignment]
        raw = self.rfile.readline(MAX_REQUEST_BYTES)
        if not raw or not raw.strip():
            self._send({"status": "error", "reason_code": "EMPTY_REQUEST"})
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send({"status": "error", "reason_code": "INVALID_JSON"})
            return
        if not isinstance(payload, dict):
            self._send({"status": "error", "reason_code": "INVALID_JSON_OBJECT"})
            return
        if not srv.bridge_state.verify_auth(payload.get("token")):
            self._send({"status": "error", "reason_code": "UNAUTHORIZED_BRIDGE_TOKEN"})
            return
        cmd = str(payload.get("command") or "")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        res = srv.bridge_state.dispatch(cmd, params)
        self._send(res)

    def _send(self, obj: dict[str, Any]) -> None:
        self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        self.wfile.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UltimateDESIGN AutoCAD Loopback Bridge")
    parser.add_argument("--port", type=int, default=int(os.environ.get("UD_AUTOCAD_BRIDGE_PORT", DEFAULT_PORT)))
    args = parser.parse_args(argv)
    state = AutoCADBridgeState(port=args.port)
    print(f"[UltimateDESIGN AutoCAD Bridge] Listening on {LOOPBACK_HOST}:{state.port}")
    with _AutoCADTCPServer(state) as srv:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
