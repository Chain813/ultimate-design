"""Memory-guarded projected-metric thematic map & synchronized multi-panel comparison board exporter (PNG / SVG / PDF)."""
from __future__ import annotations

from io import BytesIO
import json
import math
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPolygon
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
from pyproj import Transformer
from shapely import force_2d
from shapely.geometry import shape
from shapely.ops import transform as shapely_transform

from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_HUMAN_SHORT,
    GB45438_STANDARD,
    GB45438_XMP_NS,
    OSM_ODBL_NOTICE,
    build_gb45438_metadata,
    stamp_pdf_gb45438,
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


def _project_geom(g, plane, fallback_fn):
    try:
        return plane.project(g)
    except Exception:
        return shapely_transform(fallback_fn, g)


def _draw_projected_geom(ax, g, props: dict[str, Any], default_color: str = "#2563eb") -> None:
    if g is None or g.is_empty:
        return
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
    title: str = "城市设计专题对比板",
    fmt: str = "png",
    width_px: int = 1600,
    height_px: int = 900,
    dpi: int = 150,
    origin: str = "human",
    project_id: str = "",
    data_source_note: str = "",
) -> tuple[bytes, dict[str, Any]]:
    """Render synchronized projected-metric 1:1 multi-panel board with scale bar, north arrow, legend & GB 45438-2025."""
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

    # 1. Parse WGS84 features and establish local metric CRS via spatial._plane("EPSG:4326", anchor)
    parsed_panels: list[list[tuple[Any, dict[str, Any]]]] = []
    anchor_geom = None
    for panel in panels:
        items: list[tuple[Any, dict[str, Any]]] = []
        fc = panel.get("features") or {}
        for feat in (fc.get("features") or []):
            geom_raw = feat.get("geometry")
            if not geom_raw:
                continue
            try:
                g = force_2d(shape(geom_raw))
                if not g.is_empty:
                    if anchor_geom is None:
                        anchor_geom = g
                    items.append((g, dict(feat.get("properties") or {})))
            except Exception:
                continue
        parsed_panels.append(items)

    if anchor_geom is None:
        raise ValueError("面板中不包含有效几何要素，无法排版制图。")

    plane = spatial._plane("EPSG:4326", anchor_geom)
    analysis_crs = plane.dst.to_string()
    fallback_tf = Transformer.from_crs(plane.src, plane.dst, always_xy=True).transform

    # 2. Project ALL features into metric CRS BEFORE bbox computation & plotting -> true 1:1 aspect ratio at all latitudes!
    projected_panels: list[list[tuple[Any, dict[str, Any]]]] = []
    minx, miny, maxx, maxy = math.inf, math.inf, -math.inf, -math.inf
    for items in parsed_panels:
        p_items: list[tuple[Any, dict[str, Any]]] = []
        for g_wgs, props in items:
            try:
                g_m = _project_geom(g_wgs, plane, fallback_tf)
                if g_m.is_empty:
                    continue
                b = g_m.bounds
                if not all(math.isfinite(v) for v in b):
                    continue
                minx, miny = min(minx, b[0]), min(miny, b[1])
                maxx, maxy = max(maxx, b[2]), max(maxy, b[3])
                p_items.append((g_m, props))
            except Exception:
                continue
        projected_panels.append(p_items)

    if not math.isfinite(minx):
        raise ValueError("投影转换后未得到有效平面几何要素，无法排版制图。")

    pad_x = max(5.0, (maxx - minx) * 0.08)
    pad_y = max(5.0, (maxy - miny) * 0.08)
    vx0, vx1 = minx - pad_x, maxx + pad_x
    vy0, vy1 = miny - pad_y, maxy + pad_y

    # Exact projected metric span & scale bar (meters directly on projected axes!)
    span_m = max(1.0, vx1 - vx0)
    scale_m = _nice_scale_m(span_m)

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
        for g_m, props in projected_panels[idx]:
            _draw_projected_geom(ax, g_m, props)
        ax.set_xlim(vx0, vx1)
        ax.set_ylim(vy0, vy1)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor("#cbd5e1")
            sp.set_linewidth(1.0)
        panel_title = str(p.get("title") or f"图幅 {idx + 1}")[:48]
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
        # Exact metric scale bar (bottom-left inside panel, true projected meters!)
        sx0 = vx0 + (vx1 - vx0) * 0.05
        sy0 = vy0 + (vy1 - vy0) * 0.06
        ax.plot([sx0, sx0 + scale_m], [sy0, sy0], color="#0f172a", linewidth=2.4)
        ax.plot([sx0, sx0], [sy0 - (vy1 - vy0) * 0.008, sy0 + (vy1 - vy0) * 0.008], color="#0f172a", linewidth=1.4)
        ax.plot([sx0 + scale_m, sx0 + scale_m], [sy0 - (vy1 - vy0) * 0.008, sy0 + (vy1 - vy0) * 0.008], color="#0f172a", linewidth=1.4)
        ax.text(sx0, sy0 + (vy1 - vy0) * 0.025, f"{int(scale_m)} m", fontsize=8, fontweight="bold", color="#0f172a")

    meta_preview = build_gb45438_metadata(origin=origin, content_type=fmt_clean, project_id=project_id)
    src_bar = data_source_note or "数据来源：本地核验快照 | 含 OSM 路网时遵循 ODbL 1.0"
    legend_str = "图例：红线=研究范围 | 蓝=拟建体块 | 玫红=阻断/待核查 | 灰=现状底图"
    ai_tag = GB45438_EXPLICIT_SHORT if meta_preview["ai_generated"] else GB45438_HUMAN_SHORT
    fig.suptitle(f"{title[:64]}", fontsize=12.5, fontweight="bold", color="#0f172a", y=0.975)
    # Prominent Chinese explicit GB 45438-2025 pill label
    fig.text(
        0.975,
        0.968,
        ai_tag,
        ha="right",
        va="center",
        fontsize=9,
        fontweight="bold",
        color="#991b1b" if meta_preview["ai_generated"] else "#1e293b",
        bbox={
            "boxstyle": "round,pad=0.28",
            "facecolor": "#fee2e2" if meta_preview["ai_generated"] else "#e2e8f0",
            "edgecolor": "#dc2626" if meta_preview["ai_generated"] else "#94a3b8",
            "linewidth": 0.9,
        },
    )
    fig.text(0.02, 0.045, f"{legend_str}  |  等比平面投影：{analysis_crs} (1:1 米制)", fontsize=8, color="#334155")
    fig.text(
        0.02,
        0.015,
        f"{src_bar}  |  【{ai_tag}】程序校核与方案比选参考，不构成法定审批结论。",
        fontsize=7.5,
        color="#475569",
    )
    fig.subplots_adjust(left=0.03, right=0.97, top=0.89, bottom=0.10, wspace=0.08, hspace=0.16)

    buf = BytesIO()
    if fmt_clean == "pdf":
        fig.savefig(
            buf,
            format="pdf",
            dpi=dpi,
            metadata={
                "Title": title[:80],
                "Subject": json.dumps(meta_preview["AIGC"], ensure_ascii=True, sort_keys=True),
                "Keywords": f"{GB45438_STANDARD},origin={origin},ai_generated={meta_preview['ai_generated']}",
                "Creator": "UltimateDESIGN-Harness-SP4",
            },
        )
        raw0 = buf.getvalue()
        final_meta = build_gb45438_metadata(origin=origin, content_type="pdf", content_bytes=raw0, project_id=project_id)
        raw = stamp_pdf_gb45438(raw0, final_meta, title=title[:80])
    elif fmt_clean == "svg":
        fig.savefig(buf, format="svg", dpi=dpi)
        svg_text = buf.getvalue().decode("utf-8")
        final_meta = build_gb45438_metadata(origin=origin, content_type="svg", content_text=svg_text, project_id=project_id)
        aigc = final_meta["AIGC"]
        aigc_json = json.dumps(aigc, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        attr_esc = lambda s: xml_escape(str(s), {'"': "&quot;"})
        meta_xml = (
            f'<metadata id="gb45438-2025" xmlns:aigc="{GB45438_XMP_NS}">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            f'<rdf:Description rdf:about="" '
            f'aigc:Standard="{attr_esc(GB45438_STANDARD)}" '
            f'aigc:Label="{attr_esc(aigc["Label"])}" '
            f'aigc:ContentProducer="{attr_esc(aigc["ContentProducer"])}" '
            f'aigc:ProduceID="{attr_esc(aigc["ProduceID"])}" '
            f'aigc:ReservedCode1="{attr_esc(aigc["ReservedCode1"])}" '
            f'aigc:ContentPropagator="{attr_esc(aigc["ContentPropagator"])}" '
            f'aigc:PropagateID="{attr_esc(aigc["PropagateID"])}" '
            f'aigc:ReservedCode2="{attr_esc(aigc["ReservedCode2"])}">'
            f"<aigc:AIGC>{xml_escape(aigc_json)}</aigc:AIGC>"
            "</rdf:Description>"
            "</rdf:RDF>"
            "</metadata>"
        )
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
        "extent_bbox": [round(vx0, 2), round(vy0, 2), round(vx1, 2), round(vy1, 2)],
        "projected_metric": True,
        "analysis_crs": analysis_crs,
        "gb45438": final_meta,
        "license_notice": OSM_ODBL_NOTICE,
    }
