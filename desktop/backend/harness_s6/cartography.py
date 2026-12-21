"""Memory-guarded thematic map & synchronized multi-panel comparison board exporter (PNG / vector SVG / vector PDF)."""
from __future__ import annotations

from io import BytesIO
import json
import math
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPolygon
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
from shapely import force_2d
from shapely.geometry import shape

from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_s6.compliance import (
    OSM_ODBL_NOTICE,
    build_gb45438_metadata,
    stamp_png_gb45438,
)

MAX_BOARD_PIXELS = 16_000_000  # 16 MP hard memory guardrail
MAX_BOARD_PANELS = 4
MIN_DPI, MAX_DPI = 72, 300


def _nice_scale_m(span_m: float) -> float:
    target = max(10.0, span_m * 0.22)
    exp = 10.0 ** math.floor(math.log10(target))
    for mult in (1.0, 2.0, 5.0, 10.0):
        if mult * exp >= target * 0.7:
            return mult * exp
    return exp


def _draw_feature(ax, feat: dict[str, Any], default_color: str = "#2563eb") -> None:
    geom_raw = feat.get("geometry")
    if not geom_raw:
        return
    try:
        g = force_2d(shape(geom_raw))
    except Exception:
        return
    if g.is_empty:
        return
    props = feat.get("properties") or {}
    op = str(props.get("op") or props.get("kind") or "")
    if props.get("kind") == "boundary":
        edge, face, lw, alpha = "#e11d48", "none", 2.0, 1.0
    elif props.get("status") == "blocked" or op == "discuss_removal":
        edge, face, lw, alpha = "#be123c", "#fda4af", 1.2, 0.55
    elif op == "massing" or props.get("height_m"):
        edge, face, lw, alpha = "#1d4ed8", "#60a5fa", 1.1, 0.72
    elif props.get("baseline"):
        edge, face, lw, alpha = "#64748b", "#e2e8f0", 0.9, 0.35
    else:
        edge, face, lw, alpha = default_color, "#93c5fd", 1.1, 0.45

    def _plot_geom(sub):
        gt = sub.geom_type
        if gt == "Polygon":
            pts = list(sub.exterior.coords)
            if len(pts) >= 3:
                poly = MplPolygon(pts, closed=True, facecolor=face, edgecolor=edge, linewidth=lw, alpha=alpha)
                ax.add_patch(poly)
        elif gt == "LineString":
            xs, ys = zip(*sub.coords)
            ax.plot(xs, ys, color=edge, linewidth=max(1.2, lw))
        elif gt == "Point":
            ax.scatter([sub.x], [sub.y], c=edge, s=28, zorder=5)
        elif hasattr(sub, "geoms"):
            for part in sub.geoms:
                _plot_geom(part)

    _plot_geom(g)


def render_thematic_board(
    panels: list[dict[str, Any]],
    *,
    title: str = "Urban Design Thematic Comparison Board",
    fmt: str = "png",
    width_px: int = 1600,
    height_px: int = 900,
    dpi: int = 150,
    origin: str = "human",
    project_id: str = "",
    data_source_note: str = "",
) -> tuple[bytes, dict[str, Any]]:
    """Render synchronized same-extent multi-panel board with scale bar, north arrow, legend, attribution & GB 45438-2025."""
    fmt_clean = str(fmt or "png").strip().lower()
    if fmt_clean not in ("png", "svg", "pdf"):
        raise ValueError(f"不支持的制图导出格式：{fmt_clean}（仅支持 png / svg / pdf）")
    if not panels or len(panels) > MAX_BOARD_PANELS:
        raise ValueError(f"多图对比板数量必须在 1–{MAX_BOARD_PANELS} 之间。")
    if not (MIN_DPI <= int(dpi) <= MAX_DPI):
        raise ValueError(f"DPI 必须在 {MIN_DPI}–{MAX_DPI} 之间。")
    if int(width_px) < 400 or int(height_px) < 300:
        raise ValueError("画幅尺寸过小（最小 400×300 px）。")
    total_pixels = int(width_px) * int(height_px)
    if total_pixels > MAX_BOARD_PIXELS:
        raise ValueError(f"图幅像素总数 {total_pixels:,} 超过内存护栏上限 {MAX_BOARD_PIXELS:,}，请降低尺寸或 DPI。")

    # Compute unified bounding box across ALL panels -> guaranteed same-extent comparison!
    minx, miny, maxx, maxy = math.inf, math.inf, -math.inf, -math.inf
    sample_geom = None
    for panel in panels:
        fc = panel.get("features") or {}
        for feat in (fc.get("features") or []):
            geom_raw = feat.get("geometry")
            if not geom_raw:
                continue
            try:
                g = force_2d(shape(geom_raw))
                if not g.is_empty:
                    if sample_geom is None:
                        sample_geom = g
                    b = g.bounds
                    minx, miny = min(minx, b[0]), min(miny, b[1])
                    maxx, maxy = max(maxx, b[2]), max(maxy, b[3])
            except Exception:
                continue
    if not math.isfinite(minx):
        raise ValueError("面板中不包含有效几何要素，无法排版制图。")

    pad_x = max(1e-4, (maxx - minx) * 0.08)
    pad_y = max(1e-4, (maxy - miny) * 0.08)
    vx0, vx1 = minx - pad_x, maxx + pad_x
    vy0, vy1 = miny - pad_y, maxy + pad_y

    # Metric width for authoritative scale bar
    mid_lat = 0.5 * (vy0 + vy1)
    m_per_lon = 111319.49 * max(0.05, math.cos(math.radians(mid_lat)))
    span_m = (vx1 - vx0) * m_per_lon
    scale_m = _nice_scale_m(span_m)
    scale_deg = scale_m / m_per_lon
    try:
        analysis_crs = spatial._plane("EPSG:4326", sample_geom).dst.to_string() if sample_geom is not None else "EPSG:4326"
    except Exception:
        analysis_crs = "EPSG:4326"

    n = len(panels)
    ncols = n if n <= 2 else 2
    nrows = math.ceil(n / ncols)
    fig = plt.figure(figsize=(width_px / dpi, height_px / dpi), dpi=dpi, facecolor="#f8fafc")
    axes = fig.subplots(nrows, ncols, squeeze=False)

    for idx in range(nrows * ncols):
        r, c = divmod(idx, ncols)
        ax = axes[r][c]
        if idx >= n:
            ax.axis("off")
            continue
        p = panels[idx]
        ax.set_facecolor("#ffffff")
        for feat in ((p.get("features") or {}).get("features") or []):
            _draw_feature(ax, feat)
        ax.set_xlim(vx0, vx1)
        ax.set_ylim(vy0, vy1)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor("#cbd5e1")
            sp.set_linewidth(1.0)
        panel_title = str(p.get("title") or f"Panel {idx + 1}")[:48]
        ax.set_title(panel_title, fontsize=10, fontweight="bold", color="#0f172a", pad=6)

        # North arrow (top-right inside panel)
        ax.annotate(
            "N",
            xy=(0.94, 0.94),
            xytext=(0.94, 0.80),
            xycoords="axes fraction",
            textcoords="axes fraction",
            ha="center",
            va="center",
            fontsize=8,
            fontweight="bold",
            color="#0f172a",
            arrowprops={"arrowstyle": "-|>", "color": "#0f172a", "lw": 1.2},
        )
        # Metric scale bar (bottom-left inside panel)
        sx0 = vx0 + (vx1 - vx0) * 0.05
        sy0 = vy0 + (vy1 - vy0) * 0.06
        ax.plot([sx0, sx0 + scale_deg], [sy0, sy0], color="#0f172a", linewidth=2.2)
        ax.text(sx0, sy0 + (vy1 - vy0) * 0.025, f"{int(scale_m)} m", fontsize=7.5, color="#0f172a")

    meta_preview = build_gb45438_metadata(origin=origin, content_type=fmt_clean, project_id=project_id)
    src_bar = data_source_note or "Data: Verified Local Snapshot | OSM ODbL 1.0"
    legend_str = "Legend: Red=Boundary | Blue=Proposed/Massing | Rose=Blocked | Slate=Baseline"
    ai_tag = "GB 45438-2025 AI-Assisted" if meta_preview["ai_generated"] else "Human-Authored Deterministic"
    fig.suptitle(f"{title[:68]}  [{ai_tag}]", fontsize=12, fontweight="bold", color="#0f172a", y=0.97)
    fig.text(0.02, 0.045, f"{legend_str}  |  CRS: EPSG:4326 (Scale CRS: {analysis_crs})", fontsize=8, color="#334155")
    fig.text(0.02, 0.015, f"{src_bar}  |  {ai_tag}  |  Program check hint only, not statutory approval.", fontsize=7.5, color="#475569")
    fig.subplots_adjust(left=0.03, right=0.97, top=0.90, bottom=0.10, wspace=0.08, hspace=0.16)

    buf = BytesIO()
    if fmt_clean == "pdf":
        fig.savefig(
            buf,
            format="pdf",
            dpi=dpi,
            metadata={
                "Title": title[:80],
                "Subject": json.dumps(meta_preview, ensure_ascii=True, sort_keys=True),
                "Keywords": f"GB 45438-2025,origin={origin},ai_generated={meta_preview['ai_generated']}",
                "Creator": "UltimateDESIGN-Harness-SP4",
            },
        )
        raw = buf.getvalue()
        final_meta = build_gb45438_metadata(origin=origin, content_type="pdf", content_bytes=raw, project_id=project_id)
    elif fmt_clean == "svg":
        fig.savefig(buf, format="svg", dpi=dpi)
        svg_text = buf.getvalue().decode("utf-8")
        final_meta = build_gb45438_metadata(origin=origin, content_type="svg", content_text=svg_text, project_id=project_id)
        meta_xml = f"<metadata id=\"gb45438-2025\">{json.dumps(final_meta, ensure_ascii=True, sort_keys=True)}</metadata>"
        svg_stamped = svg_text.replace("</svg>", f"{meta_xml}</svg>", 1) if "</svg>" in svg_text else svg_text + meta_xml
        raw = svg_stamped.encode("utf-8")
    else:
        fig.savefig(buf, format="png", dpi=dpi)
        raw0 = buf.getvalue()
        final_meta = build_gb45438_metadata(origin=origin, content_type="png", content_bytes=raw0, project_id=project_id)
        raw = stamp_png_gb45438(raw0, final_meta)

    plt.close(fig)
    return raw, {
        "format": fmt_clean,
        "panel_count": n,
        "width_px": int(width_px),
        "height_px": int(height_px),
        "dpi": int(dpi),
        "scale_bar_m": int(scale_m),
        "extent_bbox": [round(vx0, 6), round(vy0, 6), round(vx1, 6), round(vy1, 6)],
        "analysis_crs": analysis_crs,
        "gb45438": final_meta,
        "license_notice": OSM_ODBL_NOTICE,
    }
