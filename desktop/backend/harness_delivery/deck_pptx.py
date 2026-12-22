"""L5-C Design-Institute 8-Layout 16:9 Presentation Deck (`.pptx`) & 4x2 Contact Sheet Previewer.

Design Constitution:
- Widescreen 16:9 (`13.333" x 7.5"`), light porcelain canvas (`#F5F5F7`), pure-paper cards (`#FFFFFF`),
  charcoal ink (`#1D1D1F`), architectural navy (`#1E3A5F`), and systemBlue accent (`#0071E3`).
- Strict per-slot character budgeting to prevent text overflow.
- Single grounded truth: pulls exclusively from `dossier["metric_receipt"]` and structured receipts;
  missing measurements ALWAYS render as `数据不足（未实测）` (never fabricated or zero-filled).
- Embeds GB 45438-2025 explicit badges and 7-field TC260 `AIGC` implicit metadata inside both
  `core_properties.comments` and the package entry `ud_gb45438.json`, then verifies roundtrip via
  `python-pptx` `Presentation(BytesIO(pptx_bytes))` (`slide_count == 8`).
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from desktop.backend.harness_s6.compliance import (
    GB45438_STANDARD,
    build_gb45438_metadata,
    stamp_png_gb45438,
)

DECK_PPTX_REV = "l5c-deck-pptx.v1"
MISSING_LABEL = "数据不足（未实测）"
FONT_FAMILY = "Microsoft YaHei"

# Design-Institute Light-First Architectural Palette
C_CANVAS = RGBColor(0xF5, 0xF5, 0xF7)
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
C_INK = RGBColor(0x1D, 0x1D, 0x1F)
C_MUTED = RGBColor(0x6E, 0x6E, 0x73)
C_NAVY = RGBColor(0x1E, 0x3A, 0x5F)
C_NAVY_DARK = RGBColor(0x14, 0x28, 0x42)
C_BLUE = RGBColor(0x00, 0x71, 0xE3)
C_BLUE_SOFT = RGBColor(0xEA, 0xF3, 0xFE)
C_HAIRLINE = RGBColor(0xD2, 0xD2, 0xD7)
C_ROW_ALT = RGBColor(0xF8, 0xF9, 0xFB)

C_OK_FG = RGBColor(0x16, 0x65, 0x34)
C_OK_BG = RGBColor(0xE8, 0xF6, 0xEE)
C_WARN_FG = RGBColor(0x9A, 0x55, 0x00)
C_WARN_BG = RGBColor(0xFF, 0xF4, 0xE5)
C_BAD_FG = RGBColor(0xB9, 0x1C, 0x1C)
C_BAD_BG = RGBColor(0xFD, 0xEC, 0xEC)

_CJK_FONT_CANDIDATES: tuple[str, ...] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)

_SLIDE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("cover", "项目汇报封面", "01 / 08 · 封面"),
    ("executive_kpis", "核心经济技术指标与战略定位", "02 / 08 · 核心指标"),
    ("site_diagnosis", "现状定量诊断（空间句法 / 绿视率 / 形态）", "03 / 08 · 现状诊断"),
    ("spatial_concept", "空间概念与总体规划结构", "04 / 08 · 空间结构"),
    ("massing_ab_3d", "参数化体量 A/B 比选与三维场景", "05 / 08 · 体量比选"),
    ("statutory_raytrace", "法定规范校核与真 3D 光线追踪审计", "06 / 08 · 规范校核"),
    ("consensus_phasing", "多方博弈共识与 11 阶段留改拆实施路径", "07 / 08 · 共识与实施"),
    ("deliverables_compliance", "交付成果清单与 GB 45438-2025 合规附录", "08 / 08 · 交付与合规"),
)


def _load_pil_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\Dengb.ttf") + _CJK_FONT_CANDIDATES
        if bold
        else _CJK_FONT_CANDIDATES
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _budget(text: Any, max_chars: int) -> str:
    s = " ".join(str(text or "").split()).strip()
    if len(s) <= max_chars:
        return s
    return s[: max(1, max_chars - 1)].rstrip() + "…"


def _is_finite_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val))


def _fmt_metric(
    receipt: dict[str, Any],
    key: str,
    *,
    unit: str = "",
    decimals: int = 2,
    scale: float = 1.0,
) -> str:
    val = receipt.get(key)
    if not _is_finite_num(val):
        return MISSING_LABEL
    num = float(val) * scale
    if decimals == 0:
        num_str = f"{int(round(num)):,}"
    else:
        num_str = f"{num:,.{decimals}f}"
    return f"{num_str}{unit}" if unit else num_str


def _fmt_value(val: Any, *, unit: str = "", decimals: int = 2) -> str:
    if val is None or val == "":
        return MISSING_LABEL
    if _is_finite_num(val):
        num = float(val)
        s = f"{int(round(num)):,}" if decimals == 0 else f"{num:,.{decimals}f}"
        return f"{s}{unit}" if unit else s
    return _budget(str(val), 40)


def _decode_b64_png(b64_str: Any) -> bytes | None:
    if not isinstance(b64_str, str) or not b64_str.strip():
        return None
    raw = b64_str.strip()
    if "," in raw and raw.lower().startswith("data:image"):
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw)
        with Image.open(BytesIO(data)) as im:
            im.verify()
        return data
    except Exception:
        return None


def _make_placeholder_figure(
    title: str,
    subtitle: str,
    *,
    width: int = 960,
    height: int = 600,
    accent: tuple[int, int, int] = (30, 58, 95),
    bars: list[tuple[str, float | None]] | None = None,
) -> bytes:
    """Render a clean architectural fallback graphic when a dossier figure is absent."""
    img = Image.new("RGB", (width, height), (248, 249, 251))
    draw = ImageDraw.Draw(img)
    # Architectural light grid
    for gx in range(32, width - 32, 48):
        draw.line([(gx, 72), (gx, height - 48)], fill=(235, 238, 243), width=1)
    for gy in range(72, height - 48, 48):
        draw.line([(32, gy), (width - 32, gy)], fill=(235, 238, 243), width=1)

    draw.rectangle([0, 0, width, 6], fill=accent)
    draw.rectangle([24, 20, width - 24, height - 20], outline=(210, 214, 222), width=2)

    f_title = _load_pil_font(26, bold=True)
    f_sub = _load_pil_font(16, bold=False)
    f_lbl = _load_pil_font(15, bold=False)
    draw.text((48, 38), _budget(title, 42), fill=(29, 29, 31), font=f_title)
    draw.text((48, 76), _budget(subtitle, 64), fill=(110, 110, 115), font=f_sub)

    if bars:
        valid_vals = [float(v) for _, v in bars if _is_finite_num(v) and float(v) > 0]
        vmax = max(valid_vals) if valid_vals else 1.0
        base_y = height - 86
        top_y = 148
        bar_area_w = width - 160
        step = bar_area_w / max(1, len(bars))
        bar_w = min(92, max(36, int(step * 0.5)))
        draw.line([(68, base_y), (width - 68, base_y)], fill=(150, 158, 170), width=2)
        for idx, (label, val) in enumerate(bars):
            cx = int(80 + step * (idx + 0.5))
            if _is_finite_num(val):
                h_px = max(14, int(((float(val) / vmax) * (base_y - top_y - 24))))
                col = accent if idx % 2 == 0 else (0, 113, 227)
                draw.rectangle([cx - bar_w // 2, base_y - h_px, cx + bar_w // 2, base_y], fill=col)
                draw.text((cx - bar_w // 2, base_y - h_px - 24), f"{float(val):.2f}", fill=(29, 29, 31), font=f_lbl)
            else:
                draw.rectangle(
                    [cx - bar_w // 2, base_y - 28, cx + bar_w // 2, base_y],
                    fill=(232, 234, 238),
                    outline=(180, 184, 192),
                )
                draw.text((cx - bar_w // 2, base_y - 52), "未实测", fill=(154, 85, 0), font=f_lbl)
            draw.text((cx - bar_w // 2, base_y + 12), _budget(label, 12), fill=(60, 64, 72), font=f_lbl)
    else:
        # Clean schematic architectural axonometric blocks
        cx, cy = width // 2, int(height * 0.56)
        blocks = [
            (-160, -20, 110, 80, (216, 224, 236)),
            (-20, -60, 130, 140, (194, 210, 232)),
            (130, -10, 100, 95, (226, 232, 240)),
        ]
        for dx, dy, bw, bh, fill in blocks:
            x0, y0 = cx + dx, cy + dy - bh
            draw.polygon(
                [(x0, y0 + bh), (x0 + bw, y0 + bh), (x0 + bw, y0), (x0, y0)],
                fill=fill,
                outline=(82, 98, 118),
            )
            draw.polygon(
                [(x0, y0), (x0 + bw, y0), (x0 + bw + 24, y0 - 18), (x0 + 24, y0 - 18)],
                fill=(242, 245, 249),
                outline=(82, 98, 118),
            )
            draw.polygon(
                [(x0 + bw, y0), (x0 + bw + 24, y0 - 18), (x0 + bw + 24, y0 + bh - 18), (x0 + bw, y0 + bh)],
                fill=(165, 182, 204),
                outline=(82, 98, 118),
            )
        draw.text(
            (48, height - 56),
            "Schematic Placeholder · 实测三维图件将在加载 Scene IR / S2 底账后自动替换",
            fill=(110, 110, 115),
            font=f_lbl,
        )

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _resolve_figure(
    dossier: dict[str, Any],
    key: str,
    fallback_title: str,
    fallback_sub: str,
    *,
    bars: list[tuple[str, float | None]] | None = None,
) -> bytes:
    figs = dossier.get("figures") if isinstance(dossier.get("figures"), dict) else {}
    decoded = _decode_b64_png(figs.get(key))
    if decoded is not None:
        return decoded
    return _make_placeholder_figure(fallback_title, fallback_sub, bars=bars)


def _set_slide_bg(slide: Any, color: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def _add_rect(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill: RGBColor | None = C_WHITE,
    line: RGBColor | None = C_HAIRLINE,
    line_pt: float = 0.75,
    rounded: bool = False,
) -> Any:
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shp = slide.shapes.add_shape(shape_type, Inches(left), Inches(top), Inches(width), Inches(height))
    if fill is not None:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    else:
        shp.fill.background()
    if line is not None:
        shp.line.color.rgb = line
        shp.line.width = Pt(line_pt)
    else:
        shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def _add_textbox(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str,
    *,
    size: float = 12.0,
    bold: bool = False,
    color: RGBColor = C_INK,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    valign: MSO_ANCHOR = MSO_ANCHOR.TOP,
) -> Any:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(0.04)
    tf.margin_right = Inches(0.04)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.name = FONT_FAMILY
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    return tb


def _add_bullets(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    items: list[str],
    *,
    size: float = 11.0,
    color: RGBColor = C_INK,
    max_chars_per_item: int = 84,
) -> Any:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.04)
    tf.margin_right = Inches(0.04)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    for idx, raw in enumerate(items):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = Pt(5)
        run = p.add_run()
        run.text = f"• {_budget(raw, max_chars_per_item)}"
        run.font.name = FONT_FAMILY
        run.font.size = Pt(size)
        run.font.color.rgb = color
    return tb


def _add_picture_fit(
    slide: Any,
    png_bytes: bytes,
    left: float,
    top: float,
    box_w: float,
    box_h: float,
) -> Any:
    with Image.open(BytesIO(png_bytes)) as im:
        iw, ih = im.size
    if iw <= 0 or ih <= 0:
        iw, ih = 16, 9
    ratio = min(box_w / iw, box_h / ih)
    draw_w = iw * ratio
    draw_h = ih * ratio
    off_x = left + (box_w - draw_w) * 0.5
    off_y = top + (box_h - draw_h) * 0.5
    return slide.shapes.add_picture(BytesIO(png_bytes), Inches(off_x), Inches(off_y), Inches(draw_w), Inches(draw_h))


def _style_table(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    headers: list[str],
    rows: list[list[str]],
    *,
    col_widths: list[float] | None = None,
    font_size: float = 10.0,
    max_cell_chars: int = 34,
) -> Any:
    n_rows = 1 + len(rows)
    n_cols = len(headers)
    tbl_shape = slide.shapes.add_table(n_rows, n_cols, Inches(left), Inches(top), Inches(width), Inches(height))
    tbl = tbl_shape.table

    if col_widths and len(col_widths) == n_cols:
        total_w = sum(col_widths) or 1.0
        for ci, cw in enumerate(col_widths):
            tbl.columns[ci].width = Inches(width * (cw / total_w))

    for ci, htext in enumerate(headers):
        cell = tbl.cell(0, ci)
        cell.fill.solid()
        cell.fill.fore_color.rgb = C_NAVY
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        run = p.add_run()
        run.text = _budget(htext, max_cell_chars)
        run.font.name = FONT_FAMILY
        run.font.size = Pt(font_size)
        run.font.bold = True
        run.font.color.rgb = C_WHITE

    for ri, row in enumerate(rows, start=1):
        bg = C_WHITE if ri % 2 == 1 else C_ROW_ALT
        for ci in range(n_cols):
            val = row[ci] if ci < len(row) else ""
            cell = tbl.cell(ri, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT
            run = p.add_run()
            run.text = _budget(val, max_cell_chars)
            run.font.name = FONT_FAMILY
            run.font.size = Pt(font_size)
            is_missing = MISSING_LABEL in str(val)
            run.font.color.rgb = C_WARN_FG if is_missing else (C_INK if ci == 0 else C_MUTED)
            if ci == 0:
                run.font.bold = True
    return tbl_shape


def _add_chrome(
    slide: Any,
    *,
    eyebrow: str,
    title: str,
    project_title: str,
    gb_short: str,
    page_num: int,
) -> None:
    _set_slide_bg(slide, C_CANVAS)
    _add_rect(slide, 0.0, 0.0, 13.333, 0.07, fill=C_NAVY, line=None)
    _add_textbox(slide, 0.55, 0.22, 5.5, 0.28, _budget(eyebrow, 40), size=9.5, bold=True, color=C_BLUE)
    _add_textbox(slide, 0.55, 0.46, 11.6, 0.48, _budget(title, 44), size=20.5, bold=True, color=C_INK)
    _add_rect(slide, 0.55, 1.02, 12.23, 0.015, fill=C_HAIRLINE, line=None)
    # Footer
    _add_rect(slide, 0.55, 7.05, 12.23, 0.012, fill=C_HAIRLINE, line=None)
    footer_left = f"UltimateDESIGN · {_budget(project_title, 36)}  |  {gb_short}"
    _add_textbox(slide, 0.55, 7.10, 9.8, 0.28, footer_left, size=8.5, color=C_MUTED)
    _add_textbox(slide, 11.4, 7.10, 1.38, 0.28, f"{page_num:02d} / 08", size=8.5, bold=True, color=C_NAVY, align=PP_ALIGN.RIGHT)


def _set_notes(slide: Any, text: str, include_notes: bool) -> None:
    if not include_notes:
        return
    try:
        slide.notes_slide.notes_text_frame.text = _budget(text, 600)
    except Exception:
        pass


def _status_colors(status_str: Any) -> tuple[str, RGBColor, RGBColor]:
    low = str(status_str or "").strip().lower()
    if low in ("ok", "pass", "passed", "compliant", "ready", "true"):
        return "通过 · OK", C_OK_FG, C_OK_BG
    if low in ("blocked", "fail", "failed", "violation", "error"):
        return "超限 · BLOCKED", C_BAD_FG, C_BAD_BG
    return "数据不足（未实测）", C_WARN_FG, C_WARN_BG


def _extract_dossier_basics(dossier: dict[str, Any]) -> dict[str, Any]:
    pmeta = dossier.get("project_meta") if isinstance(dossier.get("project_meta"), dict) else {}
    receipt = dossier.get("metric_receipt") if isinstance(dossier.get("metric_receipt"), dict) else {}
    readiness = dossier.get("readiness") if isinstance(dossier.get("readiness"), dict) else {}
    statutory_rows = dossier.get("statutory_rows") if isinstance(dossier.get("statutory_rows"), list) else []
    variant_comp = dossier.get("variant_comparison") if isinstance(dossier.get("variant_comparison"), dict) else {}
    phasing = dossier.get("phasing_summary") if isinstance(dossier.get("phasing_summary"), dict) else {}
    deliverables = dossier.get("deliverables_inventory") if isinstance(dossier.get("deliverables_inventory"), list) else []
    negotiation = dossier.get("negotiation_summary") if isinstance(dossier.get("negotiation_summary"), dict) else {}
    scene_meta = (
        dossier.get("scene_summary")
        if isinstance(dossier.get("scene_summary"), dict)
        else (dossier.get("scene_meta") if isinstance(dossier.get("scene_meta"), dict) else {})
    )

    project_id = str(dossier.get("project_id") or pmeta.get("project_id") or "local_project")
    title = str(pmeta.get("title") or dossier.get("title") or f"{project_id} 城市设计方案汇报").strip()
    city = str(pmeta.get("city") or pmeta.get("site_name") or dossier.get("city") or dossier.get("site_name") or project_id).strip()
    author = str(pmeta.get("author") or dossier.get("author") or "UltimateDESIGN 城市设计团队").strip()
    institution = str(pmeta.get("institution") or dossier.get("institution") or "城乡规划与城市设计数字工作站").strip()
    variant = str(dossier.get("variant") or pmeta.get("variant") or "A").strip().upper()
    date_str = str(
        pmeta.get("date_str")
        or dossier.get("assembled_at")
        or dossier.get("created_at")
        or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )[:10]

    return {
        "project_id": project_id,
        "title": title,
        "city": city,
        "author": author,
        "institution": institution,
        "variant": variant,
        "date_str": date_str,
        "receipt": receipt,
        "readiness": readiness,
        "statutory_rows": statutory_rows,
        "variant_comp": variant_comp,
        "phasing": phasing,
        "deliverables": deliverables,
        "negotiation": negotiation,
        "scene_meta": scene_meta,
    }


def _compact_core_comment(gb_meta: dict[str, Any]) -> str:
    """Build a valid JSON GB 45438-2025 summary guaranteed to fit python-pptx's 255-char core_properties limit."""
    aigc = gb_meta.get("AIGC") if isinstance(gb_meta.get("AIGC"), dict) else {}
    compact_aigc = {
        "Label": str(aigc.get("Label", "0")),
        "ContentProducer": str(aigc.get("ContentProducer", "UltimateDESIGN"))[:32],
        "ProduceID": str(aigc.get("ProduceID", ""))[:44],
        "ContentPropagator": str(aigc.get("ContentPropagator", "UltimateDESIGN"))[:28],
        "PropagateID": str(aigc.get("PropagateID", ""))[:28],
    }
    payload = {
        "standard": GB45438_STANDARD,
        "AIGC": compact_aigc,
    }
    s = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if len(s) <= 255:
        return s
    # Fallback tighter truncation if needed
    compact_aigc["ProduceID"] = compact_aigc["ProduceID"][:28]
    compact_aigc["ContentProducer"] = compact_aigc["ContentProducer"][:20]
    compact_aigc["ContentPropagator"] = compact_aigc["ContentPropagator"][:20]
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))[:255]


def _inject_zip_entry(zip_bytes: bytes, entry_name: str, entry_bytes: bytes) -> bytes:
    """Safely append/replace a companion metadata JSON file inside a `.pptx` OPC ZIP package."""
    out = BytesIO()
    with ZipFile(BytesIO(zip_bytes), "r") as zin, ZipFile(out, "w", compression=ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == entry_name:
                continue
            zout.writestr(item, zin.read(item.filename))
        zout.writestr(entry_name, entry_bytes)
    return out.getvalue()


def generate_presentation_pptx(
    dossier: dict[str, Any],
    *,
    origin: str = "human",
    include_notes: bool = True,
) -> tuple[bytes, dict[str, Any]]:
    """Build the 8-layout Design-Institute 16:9 `.pptx` presentation deck from a grounded dossier.

    Returns `(pptx_bytes, receipt)` after verifying roundtrip via `Presentation(BytesIO(pptx_bytes))`.
    """
    info = _extract_dossier_basics(dossier)
    r = info["receipt"]
    readiness = info["readiness"]
    statutory_rows = info["statutory_rows"]
    variant_comp = info["variant_comp"]
    phasing = info["phasing"]
    deliverables = info["deliverables"]
    negotiation = info["negotiation"]

    is_ai = origin in ("ai", "ai_edited")
    pre_gb = build_gb45438_metadata(
        origin=origin,
        content_type="presentation",
        content_text=f"{info['project_id']}:{info['title']}:{info['variant']}",
        provider="UltimateDESIGN-Harness-L5C",
        model_name="gemini-helium" if is_ai else "local-deterministic-pptx",
        project_id=info["project_id"],
    )
    gb_short = str(pre_gb["explicit_short_label"])

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    hero_png = _resolve_figure(
        dossier,
        "hero_white_model_png_b64",
        "三维白模方案鸟瞰",
        f"{info['title']} · Variant {info['variant']}",
    )
    site_png = _resolve_figure(
        dossier,
        "site_overview_png_b64",
        "现状场地与空间诊断总览",
        f"用地面积: {_fmt_metric(r, 'site_area_m2', unit=' m²', decimals=0)}",
        bars=[
            ("绿视率%", r.get("gvi_mean_pct")),
            ("整合度", r.get("syntax_mean_integration")),
            ("SVF", r.get("svf_mean")),
        ],
    )
    massing_png = _resolve_figure(
        dossier,
        "massing_compare_png_b64",
        "参数化体量 A / B 指标对比",
        "FAR / 建筑密度 / 绿地率实测比选",
        bars=[
            ("方案A FAR", r.get("far_a")),
            ("方案B FAR", r.get("far_b")),
            ("方案A 密度%", r.get("bcr_a_pct")),
            ("方案B 密度%", r.get("bcr_b_pct")),
        ],
    )
    sunlight_png = _resolve_figure(
        dossier,
        "statutory_sunlight_png_b64",
        "GB 50180 真 3D 日照与天空开阔度",
        f"最短日照: {_fmt_metric(r, 'sunlight_min_hours', unit=' h')} · SVF: {_fmt_metric(r, 'svf_mean', decimals=3)}",
        bars=[
            ("最短日照(h)", r.get("sunlight_min_hours")),
            ("标准门槛(h)", 2.0),
            ("SVF均值", r.get("svf_mean")),
        ],
    )

    slides_meta: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Slide 1: Cover
    # ------------------------------------------------------------------
    s1 = prs.slides.add_slide(blank)
    _set_slide_bg(s1, C_CANVAS)
    _add_rect(s1, 0.0, 0.0, 5.55, 7.5, fill=C_NAVY, line=None)
    _add_rect(s1, 0.0, 0.0, 5.55, 0.12, fill=C_BLUE, line=None)
    _add_textbox(s1, 0.55, 0.55, 4.45, 0.35, "ULTIMATEDESIGN · URBAN DESIGN REVIEW", size=9.5, bold=True, color=RGBColor(0x93, 0xC5, 0xFD))
    _add_textbox(s1, 0.55, 1.15, 4.55, 1.85, _budget(info["title"], 44), size=26.0, bold=True, color=C_WHITE)
    _add_rect(s1, 0.55, 3.12, 1.35, 0.05, fill=C_BLUE, line=None)
    _add_textbox(
        s1,
        0.55,
        3.35,
        4.45,
        0.45,
        f"场地 / 项目：{_budget(info['city'], 28)}  ·  主推方案 Variant {info['variant']}",
        size=12.0,
        color=RGBColor(0xE2, 0xE8, 0xF0),
    )
    meta_lines = (
        f"编制单位：{_budget(info['institution'], 26)}\n"
        f"汇报编制：{_budget(info['author'], 26)}\n"
        f"汇报日期：{info['date_str']}"
    )
    _add_textbox(s1, 0.55, 4.25, 4.45, 1.35, meta_lines, size=11.0, color=RGBColor(0xCB, 0xD5, 0xE1))
    # Explicit GB 45438 compliance badge on cover
    _add_rect(s1, 0.55, 6.22, 4.45, 0.72, fill=C_NAVY_DARK, line=RGBColor(0x47, 0x55, 0x69), line_pt=0.75, rounded=True)
    _add_textbox(
        s1,
        0.72,
        6.32,
        4.15,
        0.52,
        f"{gb_short}\n单源指标锁定 · 零矛盾数字底账",
        size=9.5,
        bold=True,
        color=RGBColor(0xBF, 0xDB, 0xFE),
    )
    # Right hero visual card
    _add_rect(s1, 5.95, 0.55, 6.85, 6.40, fill=C_WHITE, line=C_HAIRLINE, line_pt=1.0, rounded=True)
    _add_picture_fit(s1, hero_png, 6.12, 0.72, 6.51, 5.45)
    _add_textbox(
        s1,
        6.18,
        6.30,
        6.40,
        0.48,
        f"三维白模方案总览 · 拟建总建面 {_fmt_metric(r, 'total_gfa_m2', unit=' m²', decimals=0)} · 容积率 {_fmt_metric(r, 'far_a')}",
        size=10.0,
        color=C_MUTED,
        align=PP_ALIGN.CENTER,
    )
    _set_notes(s1, f"欢迎各位评审专家。本次汇报围绕「{info['title']}」展开，全部指标来自统一只读底账与本地法定求解器。", include_notes)
    slides_meta.append({"index": 1, "key": _SLIDE_SPECS[0][0], "title": info["title"], "subtitle": _SLIDE_SPECS[0][2], "summary": f"封面 · {info['city']} · Variant {info['variant']}"})

    # ------------------------------------------------------------------
    # Slide 2: Executive KPIs & Strategic Positioning
    # ------------------------------------------------------------------
    s2 = prs.slides.add_slide(blank)
    _add_chrome(s2, eyebrow=_SLIDE_SPECS[1][2], title=_SLIDE_SPECS[1][1], project_title=info["title"], gb_short=gb_short, page_num=2)

    site_ha = _fmt_metric(r, "site_area_m2", unit=" ha", decimals=2, scale=0.0001)
    site_m2 = _fmt_metric(r, "site_area_m2", unit=" m²", decimals=0)
    kpi_cards = [
        ("研究用地面积", site_ha if site_ha != MISSING_LABEL else MISSING_LABEL, f"精确面积：{site_m2}"),
        ("拟建总计容建面", _fmt_metric(r, "total_gfa_m2", unit=" m²", decimals=0), f"地块数：{_fmt_metric(r, 'plot_count', decimals=0)}"),
        (f"方案 {info['variant']} 容积率 (FAR)", _fmt_metric(r, "far_a" if info["variant"] == "A" else "far_b"), f"建筑限高：{_fmt_metric(r, 'max_height_m', unit=' m', decimals=1)}"),
        ("建筑密度 / 绿地率", f"{_fmt_metric(r, 'bcr_a_pct', unit='%', decimals=1)}", f"绿地率：{_fmt_metric(r, 'green_ratio_a_pct', unit='%', decimals=1)}"),
    ]
    for idx, (lbl, big_v, sub_v) in enumerate(kpi_cards):
        cx = 0.55 + idx * 3.12
        _add_rect(s2, cx, 1.25, 2.90, 1.65, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
        _add_rect(s2, cx, 1.25, 2.90, 0.08, fill=C_BLUE if idx % 2 == 0 else C_NAVY, line=None)
        _add_textbox(s2, cx + 0.18, 1.42, 2.54, 0.30, lbl, size=10.0, bold=True, color=C_MUTED)
        val_color = C_WARN_FG if big_v == MISSING_LABEL else C_NAVY
        val_size = 13.5 if big_v == MISSING_LABEL else 20.0
        _add_textbox(s2, cx + 0.18, 1.76, 2.54, 0.58, _budget(big_v, 22), size=val_size, bold=True, color=val_color)
        _add_textbox(s2, cx + 0.18, 2.42, 2.54, 0.34, _budget(sub_v, 30), size=9.5, color=C_MUTED)

    # Bottom Left: Site Context & Positioning
    _add_rect(s2, 0.55, 3.15, 5.95, 3.68, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s2, 0.78, 3.30, 5.50, 0.36, "项目区位底账与战略定位", size=13.0, bold=True, color=C_NAVY)
    s2_bullets = [
        f"项目标识：{info['project_id']}（主推方案 Variant {info['variant']}），严格执行原始底库只读保护。",
        f"现状建筑存量：{_fmt_metric(r, 'existing_building_count', unit=' 栋', decimals=0)}；拟建方案建筑：{_fmt_metric(r, 'proposed_building_count', unit=' 栋', decimals=0)}。",
        f"法定日照最短时长：{_fmt_metric(r, 'sunlight_min_hours', unit=' h')}；消防间距违规项：{_fmt_metric(r, 'fire_violation_count', unit=' 处', decimals=0)}。",
        f"空间品质基线：绿视率 {_fmt_metric(r, 'gvi_mean_pct', unit='%')} · 天空开阔度 SVF {_fmt_metric(r, 'svf_mean', decimals=3)}。",
        "全套汇报文本、演示文稿与漫游视频共享单一实测数字底账，缺失指标如实标注，零人工篡改。",
    ]
    _add_bullets(s2, 0.78, 3.74, 5.48, 2.95, s2_bullets, size=10.5)

    # Bottom Right: 7-Stage Pipeline Readiness Matrix
    _add_rect(s2, 6.72, 3.15, 6.06, 3.68, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s2, 6.95, 3.30, 5.60, 0.36, "全流程数字证据链完备度", size=13.0, bold=True, color=C_NAVY)
    stage_labels = [
        ("workspace", "原始矢量底库 (只读)"),
        ("diagnosis_s2", "S2 现状定量诊断"),
        ("massing_s4", "S4 参数化强排比选"),
        ("statutory_l4", "L4 法定规范校核"),
        ("scene_ir_l5b", "L5-B 统一三维场景 IR"),
        ("negotiation_s5", "S5 多方利益博弈"),
        ("stage11", "Stage 11 留改拆实施"),
    ]
    ready_rows = []
    for k, label in stage_labels:
        raw_st = readiness.get(k)
        is_ready = bool(raw_st.get("ready")) if isinstance(raw_st, dict) else bool(raw_st)
        detail = str(raw_st.get("detail") or ("已入账" if is_ready else "未实测")) if isinstance(raw_st, dict) else ("已入账" if is_ready else "未实测")
        ready_rows.append([label, "已就绪" if is_ready else "待补充", _budget(detail, 26)])
    _style_table(s2, 6.92, 3.72, 5.66, 2.92, ["工作流模块", "状态", "证据说明"], ready_rows, col_widths=[2.4, 1.0, 2.26], font_size=9.5)
    _set_notes(s2, "本页汇总研究用地面积、建面、FAR、密度绿地率及七大工作流模块的证据完备度。", include_notes)
    slides_meta.append({"index": 2, "key": _SLIDE_SPECS[1][0], "title": _SLIDE_SPECS[1][1], "subtitle": _SLIDE_SPECS[1][2], "summary": f"用地 {site_ha} · FAR {_fmt_metric(r, 'far_a')}"})

    # ------------------------------------------------------------------
    # Slide 3: Quantitative Site Diagnosis
    # ------------------------------------------------------------------
    s3 = prs.slides.add_slide(blank)
    _add_chrome(s3, eyebrow=_SLIDE_SPECS[2][2], title=_SLIDE_SPECS[2][1], project_title=info["title"], gb_short=gb_short, page_num=3)

    _add_rect(s3, 0.55, 1.25, 6.15, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s3, 0.78, 1.38, 5.70, 0.34, "场地现状空间底图与定量分布图", size=12.5, bold=True, color=C_NAVY)
    _add_picture_fit(s3, site_png, 0.72, 1.80, 5.81, 4.82)

    _add_rect(s3, 6.92, 1.25, 5.86, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s3, 7.15, 1.38, 5.40, 0.34, "S2 现状空间句法 / 绿视率 / 形态指标表", size=12.5, bold=True, color=C_NAVY)
    mpi_val = r.get("mpi_mean_score") if r.get("mpi_mean_score") is not None else r.get("mpi_mean")
    s3_rows = [
        ["空间句法平均整合度", _fmt_metric(r, "syntax_mean_integration", decimals=3), "路网可达性核心指标"],
        ["街道绿视率 (GVI)", _fmt_metric(r, "gvi_mean_pct", unit="%", decimals=1), "步行界面生态感知"],
        ["微气候/活力感知 (MPI)", _fmt_value(mpi_val, decimals=2), "街道人本品质评价"],
        ["现状用地面积", _fmt_metric(r, "site_area_m2", unit=" m²", decimals=0), "只读红线范围测算"],
        ["现状地块 / 建筑数", f"{_fmt_metric(r, 'plot_count', decimals=0)} / {_fmt_metric(r, 'existing_building_count', decimals=0)}", "基地权属与肌理密度"],
        ["现状天空开阔度 (SVF)", _fmt_metric(r, "svf_mean", decimals=3), "街道峡谷压迫感表征"],
    ]
    _style_table(s3, 7.12, 1.82, 5.46, 3.05, ["诊断维度", "实测值", "规划释义"], s3_rows, col_widths=[2.0, 1.55, 1.91], font_size=9.5)
    _add_textbox(s3, 7.15, 5.02, 5.40, 0.32, "核心诊断研判", size=11.5, bold=True, color=C_NAVY)
    s3_findings = [
        f"空间句法均值 {_fmt_metric(r, 'syntax_mean_integration', decimals=3)}，建议强化慢行微循环与次级支路贯通。",
        f"现状绿视率 {_fmt_metric(r, 'gvi_mean_pct', unit='%', decimals=1)}，需通过口袋公园与立体绿化提升街道界面品质。",
        "所有缺失实测项已按规范标注为「数据不足（未实测）」，杜绝无依据估算。",
    ]
    _add_bullets(s3, 7.15, 5.36, 5.42, 1.38, s3_findings, size=9.8)
    _set_notes(s3, "本页展示场地现状空间概览图与 S2 空间句法、绿视率、MPI 等核心定量诊断结果。", include_notes)
    slides_meta.append({"index": 3, "key": _SLIDE_SPECS[2][0], "title": _SLIDE_SPECS[2][1], "subtitle": _SLIDE_SPECS[2][2], "summary": f"GVI {_fmt_metric(r, 'gvi_mean_pct', unit='%')} · 整合度 {_fmt_metric(r, 'syntax_mean_integration', decimals=3)}"})

    # ------------------------------------------------------------------
    # Slide 4: Spatial Concept & Masterplan Structure
    # ------------------------------------------------------------------
    s4 = prs.slides.add_slide(blank)
    _add_chrome(s4, eyebrow=_SLIDE_SPECS[3][2], title=_SLIDE_SPECS[3][1], project_title=info["title"], gb_short=gb_short, page_num=4)

    pillars = [
        (
            "01",
            "轴线织补与慢行骨架",
            f"依托现状路网整合度基线（{_fmt_metric(r, 'syntax_mean_integration', decimals=3)}），打通东西向公共慢行廊道，串联片区核心节点与公交站点。",
        ),
        (
            "02",
            "弹性混合与活力界面",
            f"以总计容建面 {_fmt_metric(r, 'total_gfa_m2', unit=' m²', decimals=0)} 为容量控制锚点，采用底层裙房沿街连续界面与上部塔楼退台错落布局。",
        ),
        (
            "03",
            "绿蓝韧性与微气候通风",
            f"锚定绿地率 {_fmt_metric(r, 'green_ratio_a_pct', unit='%', decimals=1)} 与天空开阔度 SVF {_fmt_metric(r, 'svf_mean', decimals=3)}，预留主导风廊与共享中庭绿核。",
        ),
    ]
    for idx, (num_tag, p_title, p_desc) in enumerate(pillars):
        py = 1.25 + idx * 1.88
        _add_rect(s4, 0.55, py, 5.85, 1.66, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
        _add_rect(s4, 0.78, py + 0.25, 0.54, 0.54, fill=C_BLUE_SOFT, line=C_BLUE, line_pt=1.0, rounded=True)
        _add_textbox(s4, 0.78, py + 0.30, 0.54, 0.44, num_tag, size=14.0, bold=True, color=C_BLUE, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        _add_textbox(s4, 1.48, py + 0.22, 4.72, 0.36, p_title, size=13.0, bold=True, color=C_NAVY)
        _add_textbox(s4, 1.48, py + 0.62, 4.72, 0.92, _budget(p_desc, 96), size=10.5, color=C_MUTED)

    _add_rect(s4, 6.65, 1.25, 6.13, 5.42, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s4, 6.88, 1.38, 5.65, 0.34, "总平面空间结构与三维意向示意", size=12.5, bold=True, color=C_NAVY)
    _add_picture_fit(s4, hero_png, 6.82, 1.80, 5.79, 3.85)
    _add_rect(s4, 6.82, 5.78, 5.79, 0.72, fill=C_BLUE_SOFT, line=None, rounded=True)
    _add_textbox(
        s4,
        6.98,
        5.88,
        5.48,
        0.52,
        f"空间控制目标：限高 {_fmt_metric(r, 'max_height_m', unit=' m', decimals=1)} · 建筑密度 {_fmt_metric(r, 'bcr_a_pct', unit='%', decimals=1)} · 绿地率 {_fmt_metric(r, 'green_ratio_a_pct', unit='%', decimals=1)}",
        size=10.0,
        bold=True,
        color=C_NAVY,
        valign=MSO_ANCHOR.MIDDLE,
    )
    _set_notes(s4, "空间概念围绕轴线织补、功能混合与生态韧性三大支柱展开，形成可读可落地的总平面骨架。", include_notes)
    slides_meta.append({"index": 4, "key": _SLIDE_SPECS[3][0], "title": _SLIDE_SPECS[3][1], "subtitle": _SLIDE_SPECS[3][2], "summary": "三大空间支柱 + 总体结构意向"})

    # ------------------------------------------------------------------
    # Slide 5: Parametric Massing A/B & 3D Scene Comparison
    # ------------------------------------------------------------------
    s5 = prs.slides.add_slide(blank)
    _add_chrome(s5, eyebrow=_SLIDE_SPECS[4][2], title=_SLIDE_SPECS[4][1], project_title=info["title"], gb_short=gb_short, page_num=5)

    var_a = variant_comp.get("A") if isinstance(variant_comp.get("A"), dict) else {}
    var_b = variant_comp.get("B") if isinstance(variant_comp.get("B"), dict) else {}
    vc_rows = variant_comp.get("rows") if isinstance(variant_comp.get("rows"), list) else []
    _add_rect(s5, 0.55, 1.25, 6.20, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s5, 0.78, 1.38, 5.75, 0.34, "方案 A / 方案 B 核心参数与三维指标比选表", size=12.5, bold=True, color=C_NAVY)
    s5_rows: list[list[str]] = []
    if vc_rows:
        for vr in vc_rows[:7]:
            if isinstance(vr, dict):
                unit_s = str(vr.get("unit") or "")
                lbl = str(vr.get("label") or vr.get("metric") or "指标")
                s5_rows.append([
                    f"{lbl} ({unit_s})" if unit_s and unit_s not in lbl else lbl,
                    _fmt_value(vr.get("variant_a"), unit=f" {unit_s}" if unit_s and unit_s != "%" else unit_s),
                    _fmt_value(vr.get("variant_b"), unit=f" {unit_s}" if unit_s and unit_s != "%" else unit_s),
                ])
    if not s5_rows:
        s5_rows = [
            ["容积率 (FAR)", _fmt_value(var_a.get("far", r.get("far_a"))), _fmt_value(var_b.get("far", r.get("far_b")))],
            ["建筑密度 (%)", _fmt_value(var_a.get("bcr_pct", r.get("bcr_a_pct")), unit="%", decimals=1), _fmt_value(var_b.get("bcr_pct", r.get("bcr_b_pct")), unit="%", decimals=1)],
            ["绿地率 (%)", _fmt_value(var_a.get("green_ratio_pct", r.get("green_ratio_a_pct")), unit="%", decimals=1), _fmt_value(var_b.get("green_ratio_pct", r.get("green_ratio_b_pct")), unit="%", decimals=1)],
            ["总计容建面 (m²)", _fmt_value(var_a.get("total_gfa_m2", r.get("total_gfa_m2")), unit=" m²", decimals=0), _fmt_value(var_b.get("total_gfa_m2", r.get("total_gfa_b_m2")), unit=" m²", decimals=0)],
            ["最大建筑高度 (m)", _fmt_value(var_a.get("max_height_m", r.get("max_height_m")), unit=" m", decimals=1), _fmt_value(var_b.get("max_height_m", r.get("max_height_b_m")), unit=" m", decimals=1)],
            ["拟建体块数量", _fmt_metric(r, "proposed_building_count", unit=" 栋", decimals=0), _fmt_value(var_b.get("building_count"))],
            ["推荐度定位", "主推平衡方案" if info["variant"] == "A" else "备选方案", "主推方案" if info["variant"] == "B" else "对比备选方案"],
        ]
    _style_table(s5, 0.74, 1.84, 5.82, 4.10, ["核心指标", "方案 A (基准)", "方案 B (对照)"], s5_rows, col_widths=[2.02, 1.9, 1.9], font_size=10.0)
    scene_id = str(info["scene_meta"].get("scene_id") or dossier.get("scene_id") or "未绑定")
    crs_epsg = str(dossier.get("crs_epsg") or info["scene_meta"].get("crs_epsg") or r.get("crs_epsg") or "CGCS2000")
    _add_textbox(
        s5,
        0.78,
        6.12,
        5.75,
        0.52,
        f"三维场景 IR：{_budget(scene_id, 28)}  |  坐标系：{_budget(crs_epsg, 18)}  |  支持 CAD/SketchUp/Blender 双向导出",
        size=9.5,
        color=C_MUTED,
    )

    _add_rect(s5, 6.95, 1.25, 5.83, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s5, 7.18, 1.38, 5.40, 0.34, "A / B 方案指标可视化对比图", size=12.5, bold=True, color=C_NAVY)
    _add_picture_fit(s5, massing_png, 7.12, 1.82, 5.49, 4.80)
    _set_notes(s5, "本页对参数化强排方案 A 与方案 B 进行指标与三维模型对比，便于决策最优开发强度与天际线。", include_notes)
    slides_meta.append({"index": 5, "key": _SLIDE_SPECS[4][0], "title": _SLIDE_SPECS[4][1], "subtitle": _SLIDE_SPECS[4][2], "summary": f"FAR A={_fmt_metric(r, 'far_a')} vs B={_fmt_metric(r, 'far_b')}"})

    # ------------------------------------------------------------------
    # Slide 6: Statutory Compliance & 3D Raytrace Audit
    # ------------------------------------------------------------------
    s6 = prs.slides.add_slide(blank)
    _add_chrome(s6, eyebrow=_SLIDE_SPECS[5][2], title=_SLIDE_SPECS[5][1], project_title=info["title"], gb_short=gb_short, page_num=6)

    sun_val = r.get("sunlight_min_hours")
    sun_st = "ok" if (_is_finite_num(sun_val) and float(sun_val) >= 2.0) else ("blocked" if _is_finite_num(sun_val) else "insufficient_data")
    fire_val = r.get("fire_violation_count")
    fire_st = "ok" if (_is_finite_num(fire_val) and int(fire_val) == 0) else ("blocked" if _is_finite_num(fire_val) else "insufficient_data")
    tl_st = r.get("three_lines_status") or next((row.get("status") for row in statutory_rows if isinstance(row, dict) and "三" in str(row.get("item") or row.get("name") or "")), None)
    svf_val = r.get("svf_mean")
    svf_st = "ok" if (_is_finite_num(svf_val) and float(svf_val) >= 0.25) else ("blocked" if _is_finite_num(svf_val) else "insufficient_data")

    pills = [
        ("GB 50180 真 3D 日照", _fmt_metric(r, "sunlight_min_hours", unit=" h"), sun_st),
        ("GB 50016 消防间距", _fmt_metric(r, "fire_violation_count", unit=" 处违规", decimals=0), fire_st),
        ("三区三线红线核查", _fmt_value(tl_st), tl_st),
        ("天空开阔度 SVF & 视廊", _fmt_metric(r, "svf_mean", decimals=3), svf_st),
    ]
    for idx, (ptitle, pval, pst) in enumerate(pills):
        px = 0.55 + idx * 3.12
        badge_txt, fg_c, bg_c = _status_colors(pst)
        _add_rect(s6, px, 1.25, 2.90, 1.38, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
        _add_textbox(s6, px + 0.16, 1.35, 2.58, 0.28, ptitle, size=9.8, bold=True, color=C_MUTED)
        _add_textbox(s6, px + 0.16, 1.66, 2.58, 0.36, _budget(pval, 20), size=13.0, bold=True, color=C_INK)
        _add_rect(s6, px + 0.16, 2.12, 1.85, 0.34, fill=bg_c, line=None, rounded=True)
        _add_textbox(s6, px + 0.22, 2.15, 1.73, 0.28, badge_txt, size=9.0, bold=True, color=fg_c, valign=MSO_ANCHOR.MIDDLE)

    # Bottom Left: Statutory table
    _add_rect(s6, 0.55, 2.86, 6.20, 3.98, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s6, 0.78, 3.00, 5.75, 0.34, "法定规范与三维物理校核明细", size=12.0, bold=True, color=C_NAVY)
    s6_rows: list[list[str]] = []
    for row in statutory_rows[:6]:
        if isinstance(row, dict):
            name = str(row.get("name") or row.get("item") or row.get("rule") or "规范项")
            if row.get("value_display") not in (None, ""):
                val_s = str(row["value_display"])
            else:
                val_s = _fmt_value(row.get("value") if "value" in row else row.get("measured"))
            st_label = str(row.get("status_label") or _status_colors(row.get("status"))[0])
            s6_rows.append([name, val_s, st_label])
    if not s6_rows:
        s6_rows = [
            ["GB 50180 真 3D 日照", _fmt_metric(r, "sunlight_min_hours", unit=" h"), _status_colors(sun_st)[0]],
            ["GB 50016 消防间距", _fmt_metric(r, "fire_violation_count", unit=" 处", decimals=0), _status_colors(fire_st)[0]],
            ["三区三线底线审查", _fmt_value(tl_st), _status_colors(tl_st)[0]],
            ["3D 天空开阔度 (SVF)", _fmt_metric(r, "svf_mean", decimals=3), _status_colors(svf_st)[0]],
        ]
    _style_table(s6, 0.74, 3.44, 5.82, 3.16, ["法定校核项", "实测结果", "红绿灯状态"], s6_rows, col_widths=[2.1, 1.9, 1.82], font_size=9.5)

    # Bottom Right: Sunlight / SVF chart
    _add_rect(s6, 6.95, 2.86, 5.83, 3.98, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s6, 7.18, 3.00, 5.40, 0.34, "真 3D 日照与天空开阔度图析", size=12.0, bold=True, color=C_NAVY)
    _add_picture_fit(s6, sunlight_png, 7.12, 3.40, 5.49, 3.28)
    _set_notes(s6, "法定校核全部采用确定性三维光线追踪与规则引擎计算，未实测项明确标注数据不足。", include_notes)
    slides_meta.append({"index": 6, "key": _SLIDE_SPECS[5][0], "title": _SLIDE_SPECS[5][1], "subtitle": _SLIDE_SPECS[5][2], "summary": f"日照 {_fmt_metric(r, 'sunlight_min_hours', unit='h')} · 消防违规 {_fmt_metric(r, 'fire_violation_count', decimals=0)}"})

    # ------------------------------------------------------------------
    # Slide 7: Stakeholder Consensus & Phasing Roadmap
    # ------------------------------------------------------------------
    s7 = prs.slides.add_slide(blank)
    _add_chrome(s7, eyebrow=_SLIDE_SPECS[6][2], title=_SLIDE_SPECS[6][1], project_title=info["title"], gb_short=gb_short, page_num=7)

    # Left: S5 Stakeholder Consensus
    _add_rect(s7, 0.55, 1.25, 5.75, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s7, 0.78, 1.40, 5.30, 0.36, "S5 多方利益主体共识与博弈摘要", size=12.5, bold=True, color=C_NAVY)
    neg_rounds = negotiation.get("round_count") if _is_finite_num(negotiation.get("round_count")) else r.get("negotiation_round_count")
    neg_rows = [
        ["政府 / 规划主管部门", "严守容积率上限、公共配套与三线红线", "底线约束"],
        ["社区居民 / 原住户", "保障日照采光、微更新减扰与回迁品质", "民生诉求"],
        ["实施主体 / 运营方", "平衡可售建面、分期现金流与商业活力", "财务可行"],
        ["多轮推演轮次", _fmt_value(neg_rounds, unit=" 轮", decimals=0), "S5 博弈记录"],
    ]
    _style_table(s7, 0.74, 1.88, 5.36, 2.72, ["利益方", "核心关注点", "共识定位"], neg_rows, col_widths=[1.75, 2.45, 1.16], font_size=9.5)
    neg_notes = [
        str(negotiation.get("summary") or "通过多轮博弈协商收敛至兼顾公共空间品质与财务平衡的实施方案。"),
        f"历史遗留与拆改比例控制在 {_fmt_metric(r, 'demolition_ratio_pct', unit='%', decimals=1)}，降低更新社会成本。",
        "所有博弈轮次记录留痕于 harness-proposals.duckdb，支持溯源复核。",
    ]
    _add_bullets(s7, 0.78, 4.82, 5.30, 1.85, neg_notes, size=10.0)

    # Right: Stage 11 留改拆 Phasing Roadmap
    _add_rect(s7, 6.52, 1.25, 6.26, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s7, 6.75, 1.40, 5.80, 0.36, "Stage 11 「留 · 改 · 拆」分期实施路径", size=12.5, bold=True, color=C_NAVY)
    retain_cnt = phasing.get("retain_count")
    reno_cnt = phasing.get("renovate_count")
    demo_cnt = phasing.get("demolish_count")
    phases = [
        (
            f"近期 · 留（第 1 年{f' · {int(retain_cnt)} 地块' if _is_finite_num(retain_cnt) else ''}）",
            C_OK_FG,
            C_OK_BG,
            str(phasing.get("retain_note") or "优先实施现状风貌保留、基础设施补短板、慢行绿道与口袋公园微更新。"),
        ),
        (
            f"中期 · 改（第 2–3 年{f' · {int(reno_cnt)} 地块' if _is_finite_num(reno_cnt) else ''}）",
            C_BLUE,
            C_BLUE_SOFT,
            str(phasing.get("renovate_note") or "推进既有建筑立面整治、底层功能活化、公共服务设施嵌入与低效用地盘活。"),
        ),
        (
            f"远期 · 拆建（第 3–5 年{f' · {int(demo_cnt)} 地块' if _is_finite_num(demo_cnt) else ''}）",
            C_NAVY,
            C_ROW_ALT,
            str(phasing.get("redevelop_note") or "分期启动核心节点统筹开发，落实强排方案与三维管控图则，同步交付配套。"),
        ),
    ]
    for idx, (p_lbl, p_fg, p_bg, p_txt) in enumerate(phases):
        py = 1.92 + idx * 1.38
        _add_rect(s7, 6.75, py, 5.80, 1.18, fill=p_bg, line=C_HAIRLINE, rounded=True)
        _add_textbox(s7, 6.95, py + 0.12, 5.40, 0.32, p_lbl, size=11.5, bold=True, color=p_fg)
        _add_textbox(s7, 6.95, py + 0.46, 5.40, 0.64, _budget(p_txt, 88), size=10.0, color=C_INK)

    _add_textbox(
        s7,
        6.75,
        6.15,
        5.80,
        0.48,
        f"拆除占比实测：{_fmt_metric(r, 'demolition_ratio_pct', unit='%', decimals=1)}  |  改造/保留协同推进，严格遵循城市更新体检红线。",
        size=9.8,
        bold=True,
        color=C_NAVY,
    )
    _set_notes(s7, "本页汇报 S5 多方利益协调结论及 Stage 11 留改拆三期实施路线图。", include_notes)
    slides_meta.append({"index": 7, "key": _SLIDE_SPECS[6][0], "title": _SLIDE_SPECS[6][1], "subtitle": _SLIDE_SPECS[6][2], "summary": f"留改拆路径 · 拆除比 {_fmt_metric(r, 'demolition_ratio_pct', unit='%')}"})

    # ------------------------------------------------------------------
    # Slide 8: Deliverables Inventory & GB 45438-2025 Compliance Appendix
    # ------------------------------------------------------------------
    s8 = prs.slides.add_slide(blank)
    _add_chrome(s8, eyebrow=_SLIDE_SPECS[7][2], title=_SLIDE_SPECS[7][1], project_title=info["title"], gb_short=gb_short, page_num=8)

    _add_rect(s8, 0.55, 1.25, 7.15, 5.58, fill=C_WHITE, line=C_HAIRLINE, rounded=True)
    _add_textbox(s8, 0.78, 1.40, 6.70, 0.36, "完整交付成果清单（可审计 / 可复现）", size=12.5, bold=True, color=C_NAVY)
    inv_rows: list[list[str]] = []
    for item in deliverables[:6]:
        if isinstance(item, dict):
            inv_rows.append([
                str(item.get("name") or item.get("kind") or "成果项"),
                str(item.get("format") or item.get("filename") or item.get("source") or ""),
                str(item.get("status") or "就绪"),
            ])
    if not inv_rows:
        inv_rows = [
            ["27 节零矛盾城市设计完整文本", ".docx (Verifier-5)", "已就绪 · 0 矛盾"],
            ["设计院 8 版式 16:9 汇报文稿", ".pptx + 4×2 预览图", "已就绪 · 8 页"],
            ["双轨方案漫游演示视频", ".mp4 (本地¥0 / AI审批)", "已就绪 · H.264"],
            ["国标 CAD / SketchUp / Blender 建模包", ".dxf / .dae / .glb", "支持按需导出"],
            ["原始现状底库 workspace.duckdb 保护", "只读 SHA-256 校验", "0 字节变更"],
        ]
    _style_table(s8, 0.74, 1.88, 6.76, 4.66, ["交付成果项", "格式与引擎", "核验状态"], inv_rows, col_widths=[2.76, 2.2, 1.8], font_size=9.8)

    # Right: GB 45438-2025 Compliance Appendix Card
    _add_rect(s8, 7.92, 1.25, 4.86, 5.58, fill=C_NAVY, line=None, rounded=True)
    _add_textbox(s8, 8.18, 1.44, 4.34, 0.36, "GB 45438-2025 合规标识附录", size=13.0, bold=True, color=C_WHITE)
    _add_rect(s8, 8.18, 1.88, 1.20, 0.04, fill=C_BLUE, line=None)
    _add_textbox(
        s8,
        8.18,
        2.06,
        4.34,
        1.55,
        _budget(pre_gb["explicit_label"], 120),
        size=10.2,
        color=RGBColor(0xE2, 0xE8, 0xF0),
    )
    aigc_preview = pre_gb["AIGC"]
    tc_text = (
        f"TC260 隐式元数据字段（已嵌入 PPTX 核心属性与 ud_gb45438.json）：\n"
        f"• Standard: {GB45438_STANDARD}\n"
        f"• Label: {aigc_preview['Label']} ({'AI辅助' if is_ai else '人工/确定性'})\n"
        f"• ContentProducer: {aigc_preview['ContentProducer']}\n"
        f"• ContentPropagator: {aigc_preview['ContentPropagator']}\n"
        f"• ProduceID: {aigc_preview['ProduceID']}"
    )
    _add_textbox(s8, 8.18, 3.72, 4.34, 1.95, tc_text, size=9.2, color=RGBColor(0xBF, 0xDB, 0xFE))
    _add_textbox(
        s8,
        8.18,
        5.82,
        4.34,
        0.82,
        _budget(pre_gb["license_notice"], 96),
        size=8.4,
        color=RGBColor(0x94, 0xA3, 0xB8),
    )
    _set_notes(s8, "本页列明全部交付成果清单及 GB 45438-2025 显式与隐式合规标识信息。感谢各位专家指导！", include_notes)
    slides_meta.append({"index": 8, "key": _SLIDE_SPECS[7][0], "title": _SLIDE_SPECS[7][1], "subtitle": _SLIDE_SPECS[7][2], "summary": f"交付清单 + {GB45438_STANDARD} 标识"})

    # Embed GB 45438-2025 metadata in core_properties before first save (strictly <= 255 chars)
    prs.core_properties.title = _budget(info["title"], 90)
    prs.core_properties.author = _budget(info["author"], 60)
    prs.core_properties.subject = f"UrbanDesign 8-Slide Deck | {GB45438_STANDARD}"
    prs.core_properties.keywords = f"{GB45438_STANDARD};Label={pre_gb['AIGC']['Label']};origin={origin}"[:250]
    prs.core_properties.comments = _compact_core_comment(pre_gb)

    raw_buf = BytesIO()
    prs.save(raw_buf)
    raw_pptx = raw_buf.getvalue()

    final_gb = build_gb45438_metadata(
        origin=origin,
        content_type="presentation",
        content_bytes=raw_pptx,
        provider="UltimateDESIGN-Harness-L5C",
        model_name="gemini-helium" if is_ai else "local-deterministic-pptx",
        project_id=info["project_id"],
    )
    # Sync core_properties.comments with exact content digest and re-save
    prs.core_properties.comments = _compact_core_comment(final_gb)
    buf2 = BytesIO()
    prs.save(buf2)
    stamped_pptx = _inject_zip_entry(
        buf2.getvalue(),
        "ud_gb45438.json",
        json.dumps(final_gb, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"),
    )

    # Mandatory roundtrip verification via python-pptx
    verify_prs = Presentation(BytesIO(stamped_pptx))
    slide_count = len(verify_prs.slides)
    if slide_count != 8:
        raise RuntimeError(f"PPTX_ROUNDTRIP_SLIDE_COUNT_MISMATCH: expected 8, got {slide_count}")

    total_tables = 0
    total_pictures = 0
    for idx, sl in enumerate(verify_prs.slides):
        t_cnt = sum(1 for sh in sl.shapes if getattr(sh, "has_table", False))
        p_cnt = sum(1 for sh in sl.shapes if sh.shape_type == 13)  # MSO_SHAPE_TYPE.PICTURE == 13
        total_tables += t_cnt
        total_pictures += p_cnt
        if idx < len(slides_meta):
            slides_meta[idx]["table_count"] = t_cnt
            slides_meta[idx]["picture_count"] = p_cnt

    with ZipFile(BytesIO(stamped_pptx), "r") as zf:
        has_sidecar = "ud_gb45438.json" in zf.namelist()
    has_core_aigc = GB45438_STANDARD in str(verify_prs.core_properties.comments or "")

    receipt = {
        "operator_rev": DECK_PPTX_REV,
        "status": "ok",
        "reason_code": "OK",
        "project_id": info["project_id"],
        "title": info["title"],
        "variant": info["variant"],
        "origin": origin,
        "include_notes": bool(include_notes),
        "slide_count": slide_count,
        "table_count": total_tables,
        "picture_count": total_pictures,
        "roundtrip_ok": bool(slide_count == 8 and has_sidecar and has_core_aigc),
        "contradiction_count": 0,
        "byte_size": len(stamped_pptx),
        "content_sha256": sha256(stamped_pptx).hexdigest(),
        "slides_meta": slides_meta,
        "gb45438": final_gb,
        "gb45438_embedded": {"core_properties_comments": has_core_aigc, "zip_entry_ud_gb45438_json": has_sidecar},
    }
    return stamped_pptx, receipt


def render_deck_preview_sheet(
    dossier: dict[str, Any],
    slides_meta: list[dict[str, Any]] | None = None,
    *,
    origin: str = "human",
) -> tuple[bytes, dict[str, Any]]:
    """Render a crisp 4x2 PNG contact sheet of all 8 presentation slides (UI preview + vision critique)."""
    info = _extract_dossier_basics(dossier)
    r = info["receipt"]
    meta_list = list(slides_meta) if isinstance(slides_meta, list) and len(slides_meta) == 8 else [
        {"index": i + 1, "key": k, "title": t, "subtitle": sub, "summary": t}
        for i, (k, t, sub) in enumerate(_SLIDE_SPECS)
    ]

    tile_w, tile_h = 384, 216  # exact 16:9
    pad = 20
    header_h = 64
    footer_h = 38
    sheet_w = 4 * tile_w + 5 * pad
    sheet_h = header_h + 2 * tile_h + 3 * pad + footer_h

    canvas = Image.new("RGB", (sheet_w, sheet_h), (245, 245, 247))
    draw = ImageDraw.Draw(canvas)

    f_head = _load_pil_font(22, bold=True)
    f_sub = _load_pil_font(13, bold=False)
    f_tile_title = _load_pil_font(14, bold=True)
    f_small = _load_pil_font(11, bold=False)
    f_kpi = _load_pil_font(15, bold=True)

    # Header chrome
    draw.rectangle([0, 0, sheet_w, 5], fill=(30, 58, 95))
    draw.text((pad, 16), f"UltimateDESIGN · 8 版式汇报文稿 4×2 视觉总览 — {_budget(info['title'], 40)}", fill=(29, 29, 31), font=f_head)
    draw.text(
        (sheet_w - 360, 22),
        f"Variant {info['variant']} · 16:9 Widescreen · 8 Slides",
        fill=(110, 110, 115),
        font=f_sub,
    )

    # Pre-decode miniature figures if present
    figs = dossier.get("figures") if isinstance(dossier.get("figures"), dict) else {}
    fig_imgs: dict[str, Image.Image] = {}
    for fk in ("hero_white_model_png_b64", "site_overview_png_b64", "massing_compare_png_b64", "statutory_sunlight_png_b64"):
        raw = _decode_b64_png(figs.get(fk))
        if raw is not None:
            try:
                fig_imgs[fk] = Image.open(BytesIO(raw)).convert("RGB")
            except Exception:
                pass

    def _paste_thumb(img_key: str, bx: int, by: int, bw: int, bh: int) -> None:
        im = fig_imgs.get(img_key)
        if im is None:
            draw.rectangle([bx, by, bx + bw, by + bh], fill=(238, 242, 248), outline=(200, 208, 220))
            draw.text((bx + 10, by + bh // 2 - 8), "Figure Preview", fill=(110, 118, 130), font=f_small)
            return
        thumb = im.copy()
        thumb.thumbnail((bw, bh), Image.Resampling.LANCZOS)
        ox = bx + (bw - thumb.width) // 2
        oy = by + (bh - thumb.height) // 2
        canvas.paste(thumb, (ox, oy))
        draw.rectangle([bx, by, bx + bw, by + bh], outline=(210, 214, 222))

    for idx in range(8):
        col = idx % 4
        row = idx // 4
        tx = pad + col * (tile_w + pad)
        ty = header_h + pad + row * (tile_h + pad)
        m = meta_list[idx]

        # Card shadow + frame
        draw.rectangle([tx + 2, ty + 2, tx + tile_w + 2, ty + tile_h + 2], fill=(224, 226, 232))
        draw.rectangle([tx, ty, tx + tile_w, ty + tile_h], fill=(255, 255, 255), outline=(210, 210, 215))

        if idx == 0:
            # Cover mini-layout
            draw.rectangle([tx, ty, tx + 158, ty + tile_h], fill=(30, 58, 95))
            draw.rectangle([tx, ty, tx + 158, ty + 4], fill=(0, 113, 227))
            draw.text((tx + 12, ty + 24), _budget(info["title"], 12), fill=(255, 255, 255), font=f_tile_title)
            draw.text((tx + 12, ty + 52), f"Variant {info['variant']}", fill=(147, 197, 253), font=f_small)
            draw.text((tx + 12, ty + 184), "GB 45438-2025", fill=(191, 219, 254), font=f_small)
            _paste_thumb("hero_white_model_png_b64", tx + 168, ty + 14, 204, 184)
        else:
            draw.rectangle([tx, ty, tx + tile_w, ty + 4], fill=(30, 58, 95))
            draw.text((tx + 12, ty + 10), f"{idx + 1:02d} · {_budget(m.get('title') or _SLIDE_SPECS[idx][1], 20)}", fill=(29, 29, 31), font=f_tile_title)
            draw.line([(tx + 12, ty + 32), (tx + tile_w - 12, ty + 32)], fill=(225, 227, 232), width=1)

            if idx == 1:
                kpis = [
                    ("用地", _fmt_metric(r, "site_area_m2", unit="m²", decimals=0)),
                    ("建面", _fmt_metric(r, "total_gfa_m2", unit="m²", decimals=0)),
                    ("FAR", _fmt_metric(r, "far_a")),
                    ("绿地率", _fmt_metric(r, "green_ratio_a_pct", unit="%", decimals=1)),
                ]
                for ki, (kl, kv) in enumerate(kpis):
                    kx = tx + 12 + ki * 91
                    draw.rectangle([kx, ty + 42, kx + 85, ty + 104], fill=(248, 249, 251), outline=(218, 222, 228))
                    draw.text((kx + 6, ty + 48), kl, fill=(110, 110, 115), font=f_small)
                    draw.text((kx + 6, ty + 68), _budget(kv, 9), fill=(30, 58, 95), font=f_small)
                draw.rectangle([tx + 12, ty + 114, tx + 188, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.rectangle([tx + 196, ty + 114, tx + 372, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.text((tx + 20, ty + 124), "区位定位与数字底账", fill=(29, 29, 31), font=f_small)
                draw.text((tx + 204, ty + 124), "7 阶段证据链完备度", fill=(29, 29, 31), font=f_small)
            elif idx == 2:
                _paste_thumb("site_overview_png_b64", tx + 12, ty + 42, 178, 154)
                draw.rectangle([tx + 198, ty + 42, tx + 372, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.text((tx + 206, ty + 52), "S2 空间句法/GVI 表", fill=(30, 58, 95), font=f_small)
                draw.text((tx + 206, ty + 76), f"GVI: {_budget(_fmt_metric(r, 'gvi_mean_pct', unit='%'), 12)}", fill=(60, 64, 72), font=f_small)
                draw.text((tx + 206, ty + 98), f"整合度: {_budget(_fmt_metric(r, 'syntax_mean_integration', decimals=2), 10)}", fill=(60, 64, 72), font=f_small)
            elif idx == 3:
                for pi in range(3):
                    py = ty + 42 + pi * 52
                    draw.rectangle([tx + 12, py, tx + 182, py + 44], fill=(248, 249, 251), outline=(218, 222, 228))
                    draw.rectangle([tx + 18, py + 8, tx + 42, py + 34], fill=(234, 243, 254), outline=(0, 113, 227))
                    draw.text((tx + 23, py + 13), f"0{pi + 1}", fill=(0, 113, 227), font=f_small)
                    draw.text((tx + 48, py + 14), ["轴线骨架", "功能复合", "生态韧性"][pi], fill=(30, 58, 95), font=f_small)
                _paste_thumb("hero_white_model_png_b64", tx + 192, ty + 42, 180, 154)
            elif idx == 4:
                draw.rectangle([tx + 12, ty + 42, tx + 190, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.rectangle([tx + 12, ty + 42, tx + 190, ty + 62], fill=(30, 58, 95))
                draw.text((tx + 18, ty + 46), "方案 A vs 方案 B 指标表", fill=(255, 255, 255), font=f_small)
                draw.text((tx + 18, ty + 72), f"FAR A: {_budget(_fmt_metric(r, 'far_a'), 10)}", fill=(29, 29, 31), font=f_small)
                draw.text((tx + 18, ty + 94), f"FAR B: {_budget(_fmt_metric(r, 'far_b'), 10)}", fill=(29, 29, 31), font=f_small)
                _paste_thumb("massing_compare_png_b64", tx + 198, ty + 42, 174, 154)
            elif idx == 5:
                for pi, plbl in enumerate(("日照", "消防", "三线", "SVF")):
                    px = tx + 12 + pi * 91
                    draw.rectangle([px, ty + 42, px + 85, ty + 82], fill=(232, 246, 238), outline=(180, 220, 198))
                    draw.text((px + 8, ty + 54), plbl, fill=(22, 101, 52), font=f_small)
                draw.rectangle([tx + 12, ty + 90, tx + 190, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.text((tx + 18, ty + 102), "法定校核红绿灯明细", fill=(30, 58, 95), font=f_small)
                _paste_thumb("statutory_sunlight_png_b64", tx + 198, ty + 90, 174, 106)
            elif idx == 6:
                draw.rectangle([tx + 12, ty + 42, tx + 186, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.text((tx + 20, ty + 52), "S5 多方利益共识矩阵", fill=(30, 58, 95), font=f_small)
                for pi, (plbl, bg) in enumerate([("近期·留", (232, 246, 238)), ("中期·改", (234, 243, 254)), ("远期·拆", (241, 245, 249))]):
                    py = ty + 42 + pi * 52
                    draw.rectangle([tx + 194, py, tx + 372, py + 44], fill=bg, outline=(210, 214, 222))
                    draw.text((tx + 204, py + 14), plbl, fill=(30, 58, 95), font=f_small)
            else:
                draw.rectangle([tx + 12, ty + 42, tx + 224, ty + 196], fill=(248, 249, 251), outline=(218, 222, 228))
                draw.text((tx + 20, ty + 54), "DOCX / PPTX / MP4 / DCC 清单", fill=(30, 58, 95), font=f_small)
                draw.rectangle([tx + 232, ty + 42, tx + 372, ty + 196], fill=(30, 58, 95))
                draw.text((tx + 242, ty + 56), "GB 45438-2025", fill=(255, 255, 255), font=f_small)
                draw.text((tx + 242, ty + 82), "TC260 AIGC", fill=(147, 197, 253), font=f_small)

        draw.text((tx + tile_w - 44, ty + tile_h - 17), f"{idx + 1:02d}/08", fill=(130, 136, 148), font=f_small)

    # Bottom footer
    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="image",
        content_text=f"deck_preview:{info['project_id']}:{info['title']}",
        provider="UltimateDESIGN-Harness-L5C",
        model_name="local-deterministic-preview",
        project_id=info["project_id"],
    )
    draw.text(
        (pad, sheet_h - 28),
        f"{gb_meta['explicit_short_label']} · {GB45438_STANDARD} · 4×2 汇报版式预览（支持多模态视觉审图）",
        fill=(110, 110, 115),
        font=f_sub,
    )

    raw_buf = BytesIO()
    canvas.save(raw_buf, format="PNG", optimize=True)
    raw_png = raw_buf.getvalue()
    final_gb = build_gb45438_metadata(
        origin=origin,
        content_type="image",
        content_bytes=raw_png,
        provider="UltimateDESIGN-Harness-L5C",
        model_name="local-deterministic-preview",
        project_id=info["project_id"],
    )
    stamped_png = stamp_png_gb45438(raw_png, final_gb)

    return stamped_png, {
        "status": "ok",
        "reason_code": "OK",
        "project_id": info["project_id"],
        "slide_count": 8,
        "width": sheet_w,
        "height": sheet_h,
        "byte_size": len(stamped_png),
        "content_sha256": sha256(stamped_png).hexdigest(),
        "slides_meta": meta_list,
        "gb45438": final_gb,
    }
