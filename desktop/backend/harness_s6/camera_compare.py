"""Same-camera white-model + AI render comparison validator & GB 45438-2025 composite exporter."""
from __future__ import annotations

from io import BytesIO
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    build_gb45438_metadata,
    stamp_png_gb45438,
)

_CAMERA_TOL = {
    "center_deg": 1e-5,
    "zoom": 0.05,
    "pitch": 0.5,
    "bearing": 0.5,
    "fov": 0.5,
}
_CJK_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def _load_cjk_font(size: int = 14) -> ImageFont.ImageFont:
    for path_str in _CJK_FONT_CANDIDATES:
        if Path(path_str).is_file():
            try:
                return ImageFont.truetype(path_str, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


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
    """Compose paired white-model + AI render comparison sheet with prominent Chinese GB 45438-2025 explicit + implicit labels."""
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
        header_h = 48
        footer_h = 54
        canvas_w = max(560, w_w + r_w + pad * 3)
        canvas_h = target_h + header_h + footer_h
        out_img = Image.new("RGB", (canvas_w, canvas_h), (248, 250, 252))
        draw = ImageDraw.Draw(out_img)
        font_hdr = _load_cjk_font(14)
        font_ftr = _load_cjk_font(13)

        status_tag = (
            "同机位已对齐（可叠合对照）"
            if parity["aligned"]
            else f"视角不一致 · 强制并排（差异：{','.join(parity['mismatched_fields'])}）"
        )
        draw.text((pad, 14), f"白模几何基准（锁定） vs AI辅助渲染  |  {status_tag}", fill=(15, 23, 42), font=font_hdr)
        out_img.paste(w_res, (pad, header_h))
        out_img.paste(r_res, (pad * 2 + w_w, header_h))
        draw.rectangle([pad, header_h, pad + w_w, header_h + target_h], outline=(148, 163, 184), width=2)
        draw.rectangle([pad * 2 + w_w, header_h, pad * 2 + w_w + r_w, header_h + target_h], outline=(37, 99, 235), width=2)

        # Prominent GB 45438-2025 explicit Chinese banner at bottom
        bar_y0 = header_h + target_h + 10
        bar_y1 = canvas_h - 8
        draw.rectangle([pad, bar_y0, canvas_w - pad, bar_y1], fill=(254, 226, 226), outline=(220, 38, 38), width=1)
        draw.text(
            (pad + 10, bar_y0 + 9),
            f"【显式标识】{GB45438_EXPLICIT_SHORT} — 右侧含AI辅助生成内容，左侧白模为权威几何基准，仅供方案比选。",
            fill=(153, 27, 27),
            font=font_ftr,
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
