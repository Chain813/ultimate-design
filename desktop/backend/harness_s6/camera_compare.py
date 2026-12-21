"""Same-camera white-model + AI render comparison validator & GB 45438-2025 composite exporter."""
from __future__ import annotations

from io import BytesIO
import math
from typing import Any

from PIL import Image, ImageDraw

from desktop.backend.harness_s6.compliance import build_gb45438_metadata, stamp_png_gb45438

_CAMERA_TOL = {
    "center_deg": 1e-5,
    "zoom": 0.05,
    "pitch": 0.5,
    "bearing": 0.5,
    "fov": 0.5,
}


def _f(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return float(val) if math.isfinite(float(val)) else None


def compare_camera_params(white_cam: dict[str, Any], render_cam: dict[str, Any]) -> dict[str, Any]:
    """Strictly verify camera parity (center, zoom, pitch, bearing, fov, width, height).

    Returns mode='overlay_slider' ONLY when all camera parameters align within strict tolerances;
    otherwise forces mode='side_by_side_forced' with explicit Chinese warning!
    """
    wc = white_cam if isinstance(white_cam, dict) else {}
    rc = render_cam if isinstance(render_cam, dict) else {}
    mismatches: list[str] = []

    # 1. Center [lon, lat]
    w_ctr = wc.get("center")
    r_ctr = rc.get("center")
    if (
        not isinstance(w_ctr, (list, tuple)) or len(w_ctr) != 2
        or not isinstance(r_ctr, (list, tuple)) or len(r_ctr) != 2
        or _f(w_ctr[0]) is None or _f(w_ctr[1]) is None
        or _f(r_ctr[0]) is None or _f(r_ctr[1]) is None
        or abs(float(w_ctr[0]) - float(r_ctr[0])) > _CAMERA_TOL["center_deg"]
        or abs(float(w_ctr[1]) - float(r_ctr[1])) > _CAMERA_TOL["center_deg"]
    ):
        mismatches.append("center")

    # 2. Scalar camera angles / zoom
    for key in ("zoom", "pitch", "bearing", "fov"):
        wv, rv = _f(wc.get(key)), _f(rc.get(key))
        if wv is None or rv is None or abs(wv - rv) > _CAMERA_TOL[key]:
            mismatches.append(key)

    # 3. Canvas dimensions (exact pixel match required for same-camera overlay)
    ww, wh = _f(wc.get("width")), _f(wc.get("height"))
    rw, rh = _f(rc.get("width")), _f(rc.get("height"))
    if ww is None or wh is None or rw is None or rh is None or int(round(ww)) != int(round(rw)) or int(round(wh)) != int(round(rh)):
        mismatches.append("canvas_size")

    aligned = len(mismatches) == 0
    return {
        "aligned": aligned,
        "mode": "overlay_slider" if aligned else "side_by_side_forced",
        "mismatched_fields": mismatches,
        "white_model_pinned": True,
        "warning": None if aligned else f"视角不一致（差异项：{', '.join(mismatches)}），已强制降级为并排对照，禁止同机位叠合。",
    }


def compose_camera_comparison_png(
    white_model_png: bytes,
    ai_render_png: bytes,
    white_cam: dict[str, Any],
    render_cam: dict[str, Any],
    *,
    project_id: str = "",
    model_name: str = "gemini-nano-banana-3",
) -> tuple[bytes, dict[str, Any]]:
    """Compose paired white-model + AI render comparison sheet with mandatory GB 45438-2025 explicit + implicit labels."""
    parity = compare_camera_params(white_cam, render_cam)
    with Image.open(BytesIO(white_model_png)) as w_raw, Image.open(BytesIO(ai_render_png)) as r_raw:
        w_img = w_raw.convert("RGB")
        r_img = r_raw.convert("RGB")
        target_h = min(560, max(w_img.height, r_img.height))
        w_w = max(120, int(round(w_img.width * (target_h / max(1, w_img.height)))))
        r_w = max(120, int(round(r_img.width * (target_h / max(1, r_img.height)))))
        w_res = w_img.resize((w_w, target_h))
        r_res = r_img.resize((r_w, target_h))

        pad = 20
        header_h = 44
        footer_h = 46
        canvas_w = w_w + r_w + pad * 3
        canvas_h = target_h + header_h + footer_h
        out_img = Image.new("RGB", (canvas_w, canvas_h), (248, 250, 252))
        draw = ImageDraw.Draw(out_img)

        status_tag = "SAME-CAMERA ALIGNED (Overlay Eligible)" if parity["aligned"] else f"VIEW MISMATCH - FORCED SIDE-BY-SIDE ({','.join(parity['mismatched_fields'])})"
        draw.text((pad, 14), f"White Model (Pinned Base)  vs  AI Render  |  {status_tag}", fill=(15, 23, 42))
        out_img.paste(w_res, (pad, header_h))
        out_img.paste(r_res, (pad * 2 + w_w, header_h))
        draw.rectangle([pad, header_h, pad + w_w, header_h + target_h], outline=(148, 163, 184), width=2)
        draw.rectangle([pad * 2 + w_w, header_h, pad * 2 + w_w + r_w, header_h + target_h], outline=(37, 99, 235), width=2)
        draw.text(
            (pad, header_h + target_h + 14),
            "GB 45438-2025 EXPLICIT AI LABEL: Right image contains AI-generated visual rendering; left white-model is authoritative geometry reference.",
            fill=(153, 27, 27) if not parity["aligned"] else (30, 41, 59),
        )

        buf = BytesIO()
        out_img.save(buf, format="PNG")
        raw_png = buf.getvalue()

    meta = build_gb45438_metadata(
        origin="ai",
        content_type="png",
        content_bytes=raw_png,
        model_name=model_name,
        project_id=project_id,
    )
    stamped = stamp_png_gb45438(raw_png, meta)
    return stamped, {"parity": parity, "gb45438": meta}
