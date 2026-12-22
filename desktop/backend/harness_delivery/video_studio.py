"""L5-C Dual-Track Presentation Video Engine (`video_studio.py`).

Track 1 — Zero-Cost Deterministic Flythrough & Sun-Study (`render_local_flythrough_mp4`, ¥0):
- Renders multi-angle 3D white-model orbit frames + GB 50180 solar-hour shadow sweep (`09:00 -> 15:00`)
  + architectural lower-third KPI bar + explicit GB 45438-2025 watermark using PIL (reusing Scene IR
  geometry & `solar_position` physics).
- Encodes clean H.264 `yuv420p` `.mp4` via local `ffmpeg` with `-metadata comment="GB45438-2025:..."`
  embedding the 7-field TC260 AIGC JSON, verifying valid ISO BMFF `ftyp` box and byte size > 4096.
- Falls back cleanly to an animated `.gif` (`format="gif"`, `reason_code="FFMPEG_NOT_FOUND"`,
  `fallback_used=True`) whenever `ffmpeg` is absent or unavailable.

Track 2 — Approval-Gated AI Cinematic Video (`estimate_ai_video_cost`, `generate_ai_cinematic_video`):
- Computes exact transparent RMB quotes from `OMNI_VIDEO_TOKENS_PER_SEC` & `OMNI_VIDEO_USD_PER_1M`.
- Strictly blocks with `status="blocked", reason_code="PAID_MEDIA_APPROVAL_REQUIRED"` unless
  `confirm_paid_media is True`.
- Enforces outbound consent (`allow_remote_summary=True` and `public_data_confirmed=True`), delegates
  to `src/engines/gemini_video_engine.py`, records cost in `UsageLedgerStore`, and attaches GB 45438-2025
  compliance metadata.
"""
from __future__ import annotations

import base64
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont

from desktop.backend.harness_core.observability import UsageLedgerStore
from desktop.backend.harness_modeling.scene_ir import MATERIAL_PALETTE, normalize_scene_ir
from desktop.backend.harness_planning.sunlight_fire import STANDARD_DAYS, solar_position
from desktop.backend.harness_s6.compliance import (
    GB45438_STANDARD,
    build_gb45438_metadata,
)
from src.engines.gemini_video_engine import (
    OMNI_VIDEO_MODEL,
    OMNI_VIDEO_TOKENS_PER_SEC,
    OMNI_VIDEO_USD_PER_1M,
    GeminiVideoEngine,
    GeminiVideoError,
)

VIDEO_STUDIO_REV = "l5c-video-studio.v1"
MISSING_SHORT = "未实测"

_CJK_FONT_CANDIDATES: tuple[str, ...] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    cands = (
        (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\Dengb.ttf") + _CJK_FONT_CANDIDATES
        if bold
        else _CJK_FONT_CANDIDATES
    )
    for fp in cands:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _is_num(v: Any) -> bool:
    return (not isinstance(v, bool)) and isinstance(v, (int, float)) and math.isfinite(float(v))


def _fmt_kpi(receipt: dict[str, Any], key: str, *, unit: str = "", decimals: int = 2, scale: float = 1.0) -> str:
    val = receipt.get(key)
    if not _is_num(val):
        return MISSING_SHORT
    n = float(val) * scale
    s = f"{int(round(n)):,}" if decimals == 0 else f"{n:,.{decimals}f}"
    return f"{s}{unit}" if unit else s


def detect_ffmpeg() -> dict[str, Any]:
    """Detect whether `ffmpeg` is available on PATH."""
    found = shutil.which("ffmpeg")
    return {
        "available": bool(found),
        "path": str(found or ""),
    }


def _material_rgb(material_id: str | None) -> list[int]:
    spec = MATERIAL_PALETTE.get(str(material_id or "proposed_concrete"), MATERIAL_PALETTE["proposed_concrete"])
    return list(spec.get("rgb255") or [210, 205, 195])


def _shade_rgb(rgb: list[int], factor: float) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(rgb[0] * factor))),
        max(0, min(255, int(rgb[1] * factor))),
        max(0, min(255, int(rgb[2] * factor))),
    )


def _render_scene_frame_pil(
    doc: dict[str, Any],
    *,
    width: int,
    height: int,
    azimuth_rad: float,
    pitch_rad: float,
    sun_hour: float,
    standard_day: str,
) -> Image.Image:
    """Render one isometric 3D white-model frame with directional solar shadows."""
    img = Image.new("RGB", (width, height), (242, 244, 248))
    draw = ImageDraw.Draw(img)

    # Subtle horizon sky band
    sky_h = int(height * 0.24)
    for y in range(sky_h):
        t = y / max(1, sky_h)
        r = int(226 + (242 - 226) * t)
        g = int(233 + (244 - 233) * t)
        b = int(244 + (248 - 244) * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    meta = doc.get("metadata") or {}
    ext = meta.get("local_extent_m") or [0.0, 0.0, 0.0, 100.0, 100.0, 20.0]
    cx = (float(ext[0]) + float(ext[3])) * 0.5
    cy = (float(ext[1]) + float(ext[4])) * 0.5
    span = max(float(ext[3]) - float(ext[0]), float(ext[4]) - float(ext[1]), 40.0)
    scale = min(width, height) * 0.52 / span

    ca, sa = math.cos(azimuth_rad), math.sin(azimuth_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)

    def _proj(x: float, y: float, z: float) -> tuple[float, float, float]:
        dx, dy = x - cx, y - cy
        rx = dx * ca - dy * sa
        ry = dx * sa + dy * ca
        sx = width * 0.5 + rx * scale
        sy = height * 0.53 - (ry * sp + z * cp) * scale
        depth = ry * cp - z * sp
        return sx, sy, depth

    # Solar shadow projection vector on ground (z = 0)
    day_cfg = STANDARD_DAYS.get(standard_day, STANDARD_DAYS["dahan"])
    site_lat = float(meta.get("site_latitude_deg") or 30.67)
    alt_deg, az_deg = solar_position(site_lat, float(day_cfg["declination_deg"]), sun_hour)
    alt_clamped = max(8.0, alt_deg)
    az_r = math.radians(az_deg)
    tan_alt = math.tan(math.radians(alt_clamped))
    # Shadow points opposite the sun direction
    sh_dx_per_m = -math.sin(az_r) / max(0.14, tan_alt)
    sh_dy_per_m = -math.cos(az_r) / max(0.14, tan_alt)

    # 1. Site boundary pad
    sb = doc.get("site_boundary")
    if isinstance(sb, dict) and sb.get("rings_local_m"):
        ring = sb["rings_local_m"][0]
        pts = [_proj(p[0], p[1], 0.0)[:2] for p in ring]
        if len(pts) >= 3:
            draw.polygon(pts, fill=(236, 238, 242), outline=(210, 52, 62))

    # 2. Green & water
    for gw in doc.get("green_water") or []:
        ring = gw.get("footprint_local_m") or []
        if len(ring) >= 3:
            mat_rgb = _material_rgb("water_blue" if gw.get("kind") == "water" else "green_park")
            pts = [_proj(p[0], p[1], 0.1)[:2] for p in ring]
            draw.polygon(pts, fill=tuple(mat_rgb), outline=(120, 140, 120))

    # 3. Roads
    for rd in doc.get("roads") or []:
        ring = rd.get("polygon_local_m") or []
        if len(ring) >= 3:
            pts = [_proj(p[0], p[1], 0.1)[:2] for p in ring]
            draw.polygon(pts, fill=(142, 148, 158))

    # 4. Projected ground shadows (soft architectural slate-blue)
    for b in doc.get("buildings") or []:
        ring = b.get("footprint_local_m") or []
        total_h = float(b.get("total_height_m") or (float(b.get("podium_height_m") or 0.0) + float(b.get("tower_height_m") or 0.0)) or 9.0)
        if len(ring) < 3 or total_h <= 0.5:
            continue
        pts_raw = ring[:-1] if ring[0] == ring[-1] else ring
        ox_s = max(-85.0, min(85.0, sh_dx_per_m * total_h))
        oy_s = max(-85.0, min(85.0, sh_dy_per_m * total_h))
        sh_pts = [_proj(p[0] + ox_s, p[1] + oy_s, 0.05)[:2] for p in pts_raw]
        if len(sh_pts) >= 3:
            draw.polygon(sh_pts, fill=(198, 206, 218))

    # 5. Painter's algorithm 3D building solids
    faces: list[tuple[float, list[tuple[float, float]], tuple[int, int, int], tuple[int, int, int]]] = []
    sun_x = math.sin(az_r)
    sun_y = math.cos(az_r)

    def _add_prism(ring: list[list[float]], z0: float, z1: float, rgb: list[int]) -> None:
        if len(ring) < 3 or z1 <= z0:
            return
        pts_raw = ring[:-1] if ring[0] == ring[-1] else ring
        n = len(pts_raw)
        for i in range(n):
            p0 = pts_raw[i]
            p1 = pts_raw[(i + 1) % n]
            ex, ey = p1[0] - p0[0], p1[1] - p0[1]
            elen = math.hypot(ex, ey) or 1.0
            nx, ny = ey / elen, -ex / elen
            ndotl = max(0.0, nx * sun_x + ny * sun_y)
            factor = 0.62 + 0.34 * ndotl
            q0 = _proj(p0[0], p0[1], z0)
            q1 = _proj(p1[0], p1[1], z0)
            q2 = _proj(p1[0], p1[1], z1)
            q3 = _proj(p0[0], p0[1], z1)
            d = (q0[2] + q1[2] + q2[2] + q3[2]) * 0.25
            faces.append((d, [q0[:2], q1[:2], q2[:2], q3[:2]], _shade_rgb(rgb, factor), (95, 102, 114)))
        top_q = [_proj(p[0], p[1], z1) for p in pts_raw]
        d_top = sum(q[2] for q in top_q) / len(top_q) - 0.1
        faces.append((d_top, [q[:2] for q in top_q], _shade_rgb(rgb, 1.0), (80, 88, 100)))

    for b in doc.get("buildings") or []:
        mat_rgb = _material_rgb(b.get("material_id"))
        ph = float(b.get("podium_height_m") or 0.0)
        th = float(b.get("tower_height_m") or 0.0)
        if ph <= 0.0 and th <= 0.0:
            ph = max(3.0, float(b.get("total_height_m") or 9.0))
        if ph > 0:
            _add_prism(b.get("footprint_local_m") or [], 0.0, ph, mat_rgb)
        if th > 0:
            t_rgb = _material_rgb(b.get("tower_material_id") or "proposed_glass")
            _add_prism(b.get("tower_footprint_local_m") or b.get("footprint_local_m") or [], ph, ph + th, t_rgb)

    faces.sort(key=lambda item: item[0], reverse=True)
    for _, poly_pts, fill_c, out_c in faces:
        draw.polygon(poly_pts, fill=fill_c, outline=out_c)

    return img


def _render_fallback_schematic_frame(
    hero_im: Image.Image | None,
    *,
    width: int,
    height: int,
    progress: float,
    sun_hour: float,
) -> Image.Image:
    """Deterministic Ken-Burns / solar-arc animation frame when no Scene IR geometry is supplied."""
    if hero_im is not None:
        base = hero_im.convert("RGB")
        # Smooth subtle zoom & horizontal drift across [0, 1]
        zoom = 1.0 + 0.08 * math.sin(progress * math.pi)
        target_w = int(width * zoom)
        target_h = int(height * zoom)
        resized = base.resize((target_w, target_h), Image.Resampling.LANCZOS)
        max_x = max(0, target_w - width)
        max_y = max(0, target_h - height)
        ox = int(max_x * progress)
        oy = int(max_y * 0.5)
        return resized.crop((ox, oy, ox + width, oy + height))

    img = Image.new("RGB", (width, height), (242, 244, 248))
    draw = ImageDraw.Draw(img)
    cx = int(width * 0.5 + math.sin(progress * math.tau * 0.5) * 40)
    cy = int(height * 0.54)
    # Animated shadow angle driven by sun_hour (9..15)
    sh_ang = (sun_hour - 12.0) * 0.35
    sh_x = int(math.sin(sh_ang) * 75)
    sh_y = int(-abs(math.cos(sh_ang)) * 38)

    blocks = [
        (-180, -10, 110, 75, (212, 222, 236)),
        (-35, -35, 125, 130, (190, 208, 232)),
        (115, 0, 100, 90, (224, 230, 240)),
    ]
    for dx, dy, bw, bh, _ in blocks:
        x0, y0 = cx + dx, cy + dy
        draw.polygon([(x0, y0), (x0 + bw, y0), (x0 + bw + sh_x, y0 + sh_y), (x0 + sh_x, y0 + sh_y)], fill=(198, 206, 218))
    for dx, dy, bw, bh, fill in blocks:
        x0, y0 = cx + dx, cy + dy - bh
        draw.rectangle([x0, y0, x0 + bw, y0 + bh], fill=fill, outline=(86, 98, 116))
        draw.polygon([(x0, y0), (x0 + bw, y0), (x0 + bw + 20, y0 - 16), (x0 + 20, y0 - 16)], fill=(242, 245, 250), outline=(86, 98, 116))
        draw.polygon([(x0 + bw, y0), (x0 + bw + 20, y0 - 16), (x0 + bw + 20, y0 + bh - 16), (x0 + bw, y0 + bh)], fill=(166, 182, 204), outline=(86, 98, 116))
    return img


def _stamp_video_hud(
    frame: Image.Image,
    *,
    title: str,
    phase_label: str,
    sun_label: str,
    kpi_bar_text: str,
    gb_watermark: str,
    progress: float,
) -> Image.Image:
    """Draw clean Apple-HIG lower-third subtitle bar, phase pill, and GB 45438 watermark."""
    w, h = frame.size
    rgba = frame.convert("RGBA")
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    f_title = _load_font(max(14, int(h * 0.032)), bold=True)
    f_sub = _load_font(max(12, int(h * 0.024)), bold=False)
    f_pill = _load_font(max(11, int(h * 0.022)), bold=True)

    # Top-left phase badge
    odraw.rounded_rectangle([18, 16, min(w - 260, 420), 50], radius=10, fill=(255, 255, 255, 224), outline=(205, 210, 220, 255))
    odraw.text((30, 24), f"{phase_label}  ·  {sun_label}", fill=(30, 58, 95, 255), font=f_pill)

    # Top-right explicit GB 45438 watermark
    wm_w = min(260, max(190, len(gb_watermark) * 11 + 24))
    odraw.rounded_rectangle([w - wm_w - 18, 16, w - 18, 48], radius=10, fill=(20, 40, 66, 214))
    odraw.text((w - wm_w - 6, 24), gb_watermark, fill=(226, 238, 255, 255), font=f_pill)

    # Bottom architectural lower-third bar
    bar_h = max(72, int(h * 0.145))
    by0 = h - bar_h - 14
    odraw.rounded_rectangle([18, by0, w - 18, h - 14], radius=12, fill=(255, 255, 255, 232), outline=(208, 212, 220, 255))
    odraw.rectangle([18, by0, 26, h - 14], fill=(0, 113, 227, 255))
    odraw.text((38, by0 + 10), title[:44], fill=(29, 29, 31, 255), font=f_title)
    odraw.text((38, by0 + int(bar_h * 0.52)), kpi_bar_text[:78], fill=(90, 96, 108, 255), font=f_sub)

    # Subtle progress hairline at bottom
    prog_w = int((w - 56) * max(0.0, min(1.0, progress)))
    odraw.rectangle([28, h - 20, w - 28, h - 17], fill=(224, 228, 235, 255))
    odraw.rectangle([28, h - 20, 28 + prog_w, h - 17], fill=(0, 113, 227, 255))

    return Image.alpha_composite(rgba, overlay).convert("RGB")


def render_local_flythrough_mp4(
    dossier: dict[str, Any],
    *,
    scene_ir: dict[str, Any] | None = None,
    duration_sec: int = 6,
    fps: int = 8,
    width: int = 960,
    height: int = 540,
    standard_day: str = "dahan",
    origin: str = "human",
) -> tuple[bytes, dict[str, Any]]:
    """Track 1 (¥0 deterministic): render white-model orbit + GB 50180 shadow sweep into H.264 MP4 (or GIF fallback)."""
    dur = max(2, min(30, int(duration_sec or 6)))
    eff_fps = max(4, min(24, int(fps or 8)))
    # H.264 yuv420p strictly requires even dimensions
    w = max(480, min(1920, int(width or 960))) & ~1
    h = max(270, min(1080, int(height or 540))) & ~1
    day_key = "dongzhi" if str(standard_day or "dahan").strip().lower() == "dongzhi" else "dahan"
    day_label = "冬至日" if day_key == "dongzhi" else "大寒日"

    pmeta = dossier.get("project_meta") if isinstance(dossier.get("project_meta"), dict) else {}
    project_id = str(dossier.get("project_id") or pmeta.get("project_id") or "local_project")
    title = str(pmeta.get("title") or dossier.get("title") or f"{project_id} 城市设计三维漫游汇报").strip()
    variant = str(dossier.get("variant") or pmeta.get("variant") or "A").strip().upper()
    receipt = dossier.get("metric_receipt") if isinstance(dossier.get("metric_receipt"), dict) else {}

    # Resolve Scene IR if provided or embedded in dossier
    raw_scene = scene_ir if isinstance(scene_ir, dict) else (dossier.get("scene_ir") if isinstance(dossier.get("scene_ir"), dict) else None)
    norm_scene: dict[str, Any] | None = None
    if raw_scene and (raw_scene.get("buildings") or raw_scene.get("site_boundary")):
        try:
            norm_scene = normalize_scene_ir(raw_scene)
        except Exception:
            norm_scene = None

    hero_im: Image.Image | None = None
    if norm_scene is None:
        figs = dossier.get("figures") if isinstance(dossier.get("figures"), dict) else {}
        hero_b64 = figs.get("hero_white_model_png_b64")
        if isinstance(hero_b64, str) and hero_b64.strip():
            raw_b = hero_b64.split(",", 1)[1] if "," in hero_b64 else hero_b64
            try:
                hero_im = Image.open(BytesIO(base64.b64decode(raw_b))).convert("RGB")
            except Exception:
                hero_im = None

    kpi_bar_text = (
        f"Variant {variant}  |  用地 {_fmt_kpi(receipt, 'site_area_m2', unit='ha', decimals=2, scale=0.0001)}  |  "
        f"建面 {_fmt_kpi(receipt, 'total_gfa_m2', unit='m²', decimals=0)}  |  "
        f"FAR {_fmt_kpi(receipt, 'far_a')}  |  "
        f"最短日照 {_fmt_kpi(receipt, 'sunlight_min_hours', unit='h')}"
    )

    pre_gb = build_gb45438_metadata(
        origin=origin,
        content_type="video",
        content_text=f"{project_id}:{title}:{day_key}:{dur}s",
        provider="UltimateDESIGN-Harness-L5C",
        model_name="local-deterministic-flythrough",
        project_id=project_id,
    )
    gb_watermark = str(pre_gb["explicit_short_label"])
    aigc_json = json.dumps(pre_gb["AIGC"], ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    meta_comment = f"GB45438-2025:{aigc_json}"

    n_frames = max(6, dur * eff_fps)
    orbit_frames = max(3, int(round(n_frames * 0.55)))
    frames: list[Image.Image] = []

    for fi in range(n_frames):
        progress = fi / max(1, n_frames - 1)
        if fi < orbit_frames:
            sub_t = fi / max(1, orbit_frames - 1)
            az_rad = math.radians(-55.0 + 100.0 * sub_t)
            pitch_rad = 0.58 + 0.08 * math.sin(sub_t * math.pi)
            sun_h = 11.5
            phase_label = "三维白模环绕巡航"
            sun_label = f"{day_label} 11:30"
        else:
            sub_t = (fi - orbit_frames) / max(1, n_frames - orbit_frames - 1)
            az_rad = math.radians(45.0)
            pitch_rad = 0.64
            sun_h = 9.0 + 6.0 * sub_t  # 09:00 -> 15:00
            hh = int(sun_h)
            mm = int(round((sun_h - hh) * 60))
            if mm >= 60:
                hh += 1
                mm = 0
            phase_label = f"GB 50180 {day_label}日照推演"
            sun_label = f"{hh:02d}:{mm:02d}"

        if norm_scene is not None:
            raw_frame = _render_scene_frame_pil(
                norm_scene,
                width=w,
                height=h,
                azimuth_rad=az_rad,
                pitch_rad=pitch_rad,
                sun_hour=sun_h,
                standard_day=day_key,
            )
        else:
            raw_frame = _render_fallback_schematic_frame(
                hero_im,
                width=w,
                height=h,
                progress=progress,
                sun_hour=sun_h,
            )

        stamped = _stamp_video_hud(
            raw_frame,
            title=title,
            phase_label=phase_label,
            sun_label=sun_label,
            kpi_bar_text=kpi_bar_text,
            gb_watermark=gb_watermark,
            progress=progress,
        )
        frames.append(stamped)

    ff = detect_ffmpeg()
    if ff["available"] and ff["path"]:
        try:
            with tempfile.TemporaryDirectory(prefix="ud_l5c_mp4_") as tmpdir:
                tmp_path = Path(tmpdir)
                for idx, im in enumerate(frames, start=1):
                    im.save(tmp_path / f"frame_{idx:04d}.png", format="PNG")
                out_mp4 = tmp_path / "flythrough.mp4"
                cmd = [
                    ff["path"],
                    "-y",
                    "-loglevel",
                    "error",
                    "-framerate",
                    str(eff_fps),
                    "-i",
                    str(tmp_path / "frame_%04d.png"),
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "23",
                    "-metadata",
                    f"comment={meta_comment}",
                    "-metadata",
                    f"title={title[:64]}",
                    str(out_mp4),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
                if proc.returncode == 0 and out_mp4.is_file():
                    mp4_bytes = out_mp4.read_bytes()
                    has_ftyp = b"ftyp" in mp4_bytes[:32]
                    if has_ftyp and len(mp4_bytes) > 4096:
                        final_gb = build_gb45438_metadata(
                            origin=origin,
                            content_type="video",
                            content_bytes=mp4_bytes,
                            provider="UltimateDESIGN-Harness-L5C",
                            model_name="local-deterministic-flythrough",
                            project_id=project_id,
                        )
                        return mp4_bytes, {
                            "operator_rev": VIDEO_STUDIO_REV,
                            "status": "ok",
                            "reason_code": "OK",
                            "project_id": project_id,
                            "title": title,
                            "format": "mp4",
                            "media_type": "video/mp4",
                            "fallback_used": False,
                            "valid_ftyp": True,
                            "ffmpeg_path": ff["path"],
                            "duration_sec": dur,
                            "fps": eff_fps,
                            "frame_count": len(frames),
                            "width": w,
                            "height": h,
                            "standard_day": day_key,
                            "origin": origin,
                            "estimated_cost_cny": 0.0,
                            "byte_size": len(mp4_bytes),
                            "content_sha256": sha256(mp4_bytes).hexdigest(),
                            "gb45438": final_gb,
                            "embedded_metadata_comment": meta_comment,
                        }
        except Exception:
            pass

    # Graceful animated GIF fallback when ffmpeg is absent or fails
    gif_buf = BytesIO()
    gif_frames = [im.quantize(colors=128) for im in frames]
    gif_frames[0].save(
        gif_buf,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=max(40, int(round(1000.0 / eff_fps))),
        loop=0,
        comment=meta_comment.encode("utf-8"),
    )
    gif_bytes = gif_buf.getvalue()
    final_gb = build_gb45438_metadata(
        origin=origin,
        content_type="video",
        content_bytes=gif_bytes,
        provider="UltimateDESIGN-Harness-L5C",
        model_name="local-deterministic-flythrough-gif",
        project_id=project_id,
    )
    return gif_bytes, {
        "operator_rev": VIDEO_STUDIO_REV,
        "status": "ok",
        "reason_code": "FFMPEG_NOT_FOUND",
        "message": "本机未检测到 ffmpeg，已自动降级为确定性动画 GIF 漫游成果。",
        "project_id": project_id,
        "title": title,
        "format": "gif",
        "media_type": "image/gif",
        "fallback_used": True,
        "valid_ftyp": False,
        "ffmpeg_path": "",
        "duration_sec": dur,
        "fps": eff_fps,
        "frame_count": len(frames),
        "width": w,
        "height": h,
        "standard_day": day_key,
        "origin": origin,
        "estimated_cost_cny": 0.0,
        "byte_size": len(gif_bytes),
        "content_sha256": sha256(gif_bytes).hexdigest(),
        "gb45438": final_gb,
        "embedded_metadata_comment": meta_comment,
    }


def estimate_ai_video_cost(
    *,
    resolution: str = "720p",
    duration_sec: int = 5,
    fx_rate: float = 7.25,
) -> dict[str, Any]:
    """Compute exact transparent RMB quote for Gemini Omni 1.2 Flash AI video generation."""
    res = str(resolution or "720p").strip().lower()
    if res not in OMNI_VIDEO_TOKENS_PER_SEC:
        raise ValueError(f"Unsupported video resolution: {resolution!r} (expected one of {sorted(OMNI_VIDEO_TOKENS_PER_SEC)})")
    dur = max(3, min(15, int(duration_sec or 5)))
    fx = float(fx_rate)
    if not math.isfinite(fx) or fx <= 0.0:
        raise ValueError(f"Invalid fx_rate: {fx_rate!r}")

    tok_per_sec = int(OMNI_VIDEO_TOKENS_PER_SEC[res])
    total_tokens = tok_per_sec * dur
    usd_per_sec = round(tok_per_sec * OMNI_VIDEO_USD_PER_1M / 1_000_000.0, 4)
    est_usd = round(total_tokens * OMNI_VIDEO_USD_PER_1M / 1_000_000.0, 4)
    est_cny = round(est_usd * fx, 4)
    return {
        "status": "ok",
        "reason_code": "OK",
        "model": OMNI_VIDEO_MODEL,
        "resolution": res,
        "duration_sec": dur,
        "tokens_per_sec": tok_per_sec,
        "total_tokens": total_tokens,
        "usd_per_sec": usd_per_sec,
        "estimated_cost_usd": est_usd,
        "fx_rate": fx,
        "estimated_cost_cny": est_cny,
        "cny_ref": round(est_cny, 2),
        "unit_label": f"{res} · {dur}s · 约 ${est_usd:.4f} (¥{est_cny:.2f})",
        "paid_media_required": True,
        "note": "含 24fps 原生音效；调用前需显式勾选付费媒体审批确认（paid_media）。",
    }


def generate_ai_cinematic_video(
    dossier: dict[str, Any],
    *,
    prompt: str,
    resolution: str = "720p",
    duration_sec: int = 5,
    aspect_ratio: str = "16:9",
    confirm_paid_media: bool = False,
    allow_remote_summary: bool = False,
    public_data_confirmed: bool = False,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Track 2 (Approval-Gated Paid Media): generate AI cinematic presentation video via Omni 1.2 Flash."""
    quote = estimate_ai_video_cost(resolution=resolution, duration_sec=duration_sec)
    pid = str(project_id or dossier.get("project_id") or "local_project")

    # Hard Gate 1: Explicit paid-media approval MUST be True
    if confirm_paid_media is not True:
        return {
            "status": "blocked",
            "reason_code": "PAID_MEDIA_APPROVAL_REQUIRED",
            "message": f"AI 电影级漫游视频属于付费媒体调用（预估 ¥{quote['estimated_cost_cny']:.2f}），必须显式确认 confirm_paid_media=True 后方可发起。",
            "project_id": pid,
            "quote": quote,
            "estimated_cost_cny": quote["estimated_cost_cny"],
        }

    # Hard Gate 2: Explicit outbound consent required
    if not (allow_remote_summary is True and public_data_confirmed is True):
        return {
            "status": "blocked",
            "reason_code": "OUTBOUND_CONSENT_REQUIRED",
            "message": "发起云端 AI 视频生成前，必须确认允许外发脱敏摘要（allow_remote_summary=True）且不涉密（public_data_confirmed=True）。",
            "project_id": pid,
            "quote": quote,
            "estimated_cost_cny": quote["estimated_cost_cny"],
        }

    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {
            "status": "error",
            "reason_code": "MISSING_PROMPT",
            "message": "请提供清晰的 AI 漫游镜头描述词。",
            "project_id": pid,
            "quote": quote,
            "estimated_cost_cny": quote["estimated_cost_cny"],
        }

    video_engine = GeminiVideoEngine()
    if not video_engine.api_key:
        return {
            "status": "blocked",
            "reason_code": "VIDEO_PROVIDER_NOT_CONFIGURED",
            "message": "当前环境尚未配置云端视频生成密钥，请先在「系统设置」中配置或使用零成本本地 MP4 漫游引擎。",
            "project_id": pid,
            "quote": quote,
            "estimated_cost_cny": quote["estimated_cost_cny"],
        }

    out_root = Path(project_dir) / "harness_exports" / "delivery" if project_dir else Path(tempfile.gettempdir()) / "ud_l5c_video"
    out_root.mkdir(parents=True, exist_ok=True)
    out_path = out_root / f"ud_ai_video_{pid}_{uuid4().hex[:8]}.mp4"

    # Ground image_to_video in hero white model when available
    ref_paths: list[Path] = []
    temp_ref: Path | None = None
    figs = dossier.get("figures") if isinstance(dossier.get("figures"), dict) else {}
    hero_b64 = figs.get("hero_white_model_png_b64")
    if isinstance(hero_b64, str) and hero_b64.strip():
        raw_b = hero_b64.split(",", 1)[1] if "," in hero_b64 else hero_b64
        try:
            temp_ref = out_root / f"_ref_{uuid4().hex[:8]}.png"
            temp_ref.write_bytes(base64.b64decode(raw_b))
            ref_paths.append(temp_ref)
        except Exception:
            temp_ref = None

    mode = "image_to_video" if ref_paths else "text_to_video"
    try:
        res = video_engine.generate(
            clean_prompt,
            out_path,
            mode=mode,
            resolution=quote["resolution"],
            aspect_ratio="9:16" if aspect_ratio == "9:16" else "16:9",
            duration_sec=quote["duration_sec"],
            reference_images=ref_paths or None,
        )
    except GeminiVideoError as exc:
        if project_dir:
            try:
                UsageLedgerStore(project_dir, pid).record_call(
                    trace_id=f"tr_vid_{uuid4().hex[:10]}",
                    skill_id="l5c_ai_video",
                    provider="gemini_video",
                    model=OMNI_VIDEO_MODEL,
                    output_tokens=0,
                    estimated_cost_cny=0.0,
                    status="error",
                    error_code=exc.code,
                )
            except Exception:
                pass
        return {
            "status": "error",
            "reason_code": str(exc.code or "VIDEO_GENERATION_FAILED").upper(),
            "message": str(exc)[:300],
            "project_id": pid,
            "quote": quote,
            "estimated_cost_cny": quote["estimated_cost_cny"],
        }
    finally:
        if temp_ref is not None and temp_ref.exists():
            temp_ref.unlink(missing_ok=True)

    mp4_bytes = out_path.read_bytes() if out_path.is_file() else b""
    gb_meta = build_gb45438_metadata(
        origin="ai",
        content_type="video",
        content_bytes=mp4_bytes,
        provider="UltimateDESIGN-Harness-L5C",
        model_name=OMNI_VIDEO_MODEL,
        project_id=pid,
    )
    sidecar_path = out_path.with_suffix(".gb45438.json")
    sidecar_path.write_text(json.dumps(gb_meta, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    charged_cny = quote["estimated_cost_cny"]
    raw_charged = (res.metadata or {}).get("charged_yuan")
    if raw_charged:
        try:
            charged_cny = float(raw_charged)
        except Exception:
            pass

    if project_dir:
        try:
            UsageLedgerStore(project_dir, pid).record_call(
                trace_id=f"tr_vid_{uuid4().hex[:10]}",
                skill_id="l5c_ai_video",
                provider="gemini_video",
                model=res.model,
                input_tokens=0,
                output_tokens=quote["total_tokens"],
                total_tokens=quote["total_tokens"],
                estimated_cost_cny=charged_cny,
                latency_ms=res.latency_ms,
                status="ok",
            )
        except Exception:
            pass

    return {
        "operator_rev": VIDEO_STUDIO_REV,
        "status": "ok",
        "reason_code": "OK",
        "project_id": pid,
        "video_path": str(out_path),
        "filename": out_path.name,
        "sidecar_path": str(sidecar_path),
        "bytes": res.file_size_bytes,
        "content_sha256": gb_meta["content_sha256"],
        "interaction_id": res.interaction_id,
        "mode": mode,
        "quote": quote,
        "estimated_cost_cny": charged_cny,
        "gb45438": gb_meta,
        "metadata": res.metadata,
    }
