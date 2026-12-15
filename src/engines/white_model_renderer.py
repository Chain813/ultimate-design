"""GIS白模渲染器 —— 从建筑轮廓+层数生成统一3D白模，保证AIGC出图建筑一致性

核心管线:
  Building_Footprints.geojson (2D polygon + Floor字段)
    → 挤出为3D体块 (Floor × 3.5m 层高)
    → 从多角度渲染白模 (鸟瞰 / 地块人视)
    → 输出 depth map + edge map → ControlNet 输入
    → SD img2img (低denoising保持形态, 高style注入材质)

Usage:
    from src.engines.white_model_renderer import WhiteModelRenderer
    renderer = WhiteModelRenderer()
    renderer.render_birdseye("output/birdseye_white.png")
    renderer.render_plot_view("老水产批发市场", "output/plot1_white.png")
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from src.config.site import geographic_extent, get_site_fallback_bbox
from src.config.white_model import WM_FILL_FRAC, WM_PLAN_PAD
from PIL import Image, ImageDraw, ImageFilter

logger = logging.getLogger("ultimateDESIGN")

# ══════════════════════════════════════════════════════════
# 建筑几何定义
# ══════════════════════════════════════════════════════════

FLOOR_HEIGHT = 3.5  # 标准层高 (m)
BUILDING_COLOR_LIGHT = (240, 240, 245)   # 白模亮面
BUILDING_COLOR_DARK = (200, 200, 210)     # 白模暗面
BUILDING_COLOR_ROOF = (255, 255, 255)     # 屋顶色
GROUND_COLOR = (180, 180, 185)            # 地面
ROAD_COLOR = (160, 160, 165)              # 道路
WATER_COLOR = (140, 180, 210)             # 水系
PLOT_BOUNDARY_COLOR = (255, 80, 80)       # 重点地块红线

# ══════════════════════════════════════════════════════════
# 视角定义
# ══════════════════════════════════════════════════════════

@dataclass
class CameraView:
    """相机视角定义"""
    name: str
    # 相机位置 (经度, 纬度, 高度m)
    eye_lng: float
    eye_lat: float
    eye_alt: float
    # 注视点 (经度, 纬度)
    target_lng: float
    target_lat: float
    # 视场角 (度)
    fov: float = 45.0
    # 图像分辨率
    width: int = 1024
    height: int = 768


@dataclass(frozen=True)
class CameraPreset:
    """A relative pose; no project's coordinates are baked into a shared preset."""
    name: str
    azimuth: float
    pitch: float
    altitude: float = 800
    fov: float = 35.0


PRESET_VIEWS = {
    "birdseye_sw": CameraPreset("鸟瞰_西南", -35, 38),
    "birdseye_se": CameraPreset("鸟瞰_东南", 35, 38),
    "birdseye_nw": CameraPreset("鸟瞰_西北", -145, 38, 600, 40),
    "overview_south": CameraPreset("鸟瞰_正南", 0, 38),
    "overview_southeast": CameraPreset("鸟瞰_东南概览", 35, 38),
    "overview_aerial": CameraPreset("鸟瞰_高空正射", -20, 62, 1200, 40),
}


# ══════════════════════════════════════════════════════════
# 一致的建筑风格提示词 (所有出图共用)
# ══════════════════════════════════════════════════════════

CONSISTENT_STYLE_PROMPT = """architectural visualization, urban renewal historic district,
consistent building style across all views:
- neo-classical mansard roofs with dark grey slate tiles,
- cream limestone facade with subtle horizontal banding,
- uniform window rhythm (tall rectangular windows, dark bronze frames, recessed 15cm),
- ground floor: transparent glass storefront with dark steel mullions,
- building heights strictly as modeled (no added floors),
- historic preservation district character, early 20th century industrial heritage adapted,
- tree-lined streets with ginkgo trees, wide pedestrian sidewalks,
- warm late afternoon sunlight, golden hour, soft shadows,
- 8k resolution, architectural photography, highly detailed, coherent across views"""

CONSISTENT_NEGATIVE_PROMPT = """different building heights, mismatched window styles,
modern glass curtain wall, skyscrapers, suburban sprawl, cartoon, watermark, text,
blurry, distorted geometry, buildings floating, inconsistent roof forms,
extra floors added, missing buildings, displaced buildings"""

# ══════════════════════════════════════════════════════════
# 建筑几何加载 & 挤出
# ══════════════════════════════════════════════════════════

@dataclass
class Building3D:
    """单栋建筑的3D表示"""
    building_id: str
    footprint: list[tuple[float, float]]  # 底面多边形 (lng, lat)
    floors: int
    height_m: float                        # floors × FLOOR_HEIGHT
    is_historical: bool = False
    prop_style: str = "normal"
    centroid: tuple[float, float] = (0, 0)


@dataclass
class PlotBoundary:
    """重点地块"""
    name: str
    boundary: list[tuple[float, float]]
    centroid: tuple[float, float]


class WhiteModelRenderer:
    """从GIS建筑数据生成统一白模的渲染器"""

    def __init__(self, data_dir: Path | None = None):
        from src.config import DATA_DIR
        self.data_dir = data_dir or DATA_DIR
        self._explicit_data_dir = data_dir is not None
        self._scene_boundary: list[tuple[float, float]] = []
        self._scene_project: str | None = None
        self.buildings: list[Building3D] = []
        self.plots: list[PlotBoundary] = []
        self.bounds: tuple[float, float, float, float] = (0, 0, 0, 0)
        self.buildings_gdf = None
        self.boundary_gdf = None
        self.last_camera_view: CameraView | None = None
        self._loaded = False

    # ── 数据加载 ──

    def load_data(self, max_buildings: int = 20000):
        """加载建筑轮廓和重点地块数据

        Args:
            max_buildings: 最大加载建筑数 (110k全量会慢, 采样保证性能)
        """
        from src.core.runtime_adapter import DEFAULT_PROJECT_ID, get_active_project_id

        pid = get_active_project_id()
        if not self._explicit_data_dir and self._scene_project != pid and self.buildings_gdf is None:
            self._loaded = False
            self.buildings.clear()
            self.plots.clear()
            self._scene_boundary = []
            self.bounds = (0, 0, 0, 0)
            self._scene_project = pid
        if self._loaded:
            if self.bounds == (0, 0, 0, 0):
                self._refresh_bounds()
            return

        # 如果外部直接注入了 GeoDataFrame (如测试或自定义场地)，优先解析
        if self.buildings_gdf is not None and not getattr(self.buildings_gdf, "empty", True) and not self.buildings:
            try:
                data = json.loads(self.buildings_gdf.to_json())
                for feat in data.get("features", [])[:max_buildings]:
                    props = feat.get("properties", {}) or {}
                    coords = self._extract_polygon(feat.get("geometry", {}))
                    if not coords or len(coords) < 3:
                        continue
                    floors = int(props.get("Floor") or props.get("floors") or 3)
                    self.buildings.append(Building3D(
                        building_id=str(props.get("building_id", "")),
                        footprint=coords,
                        floors=max(1, floors),
                        height_m=max(1, floors) * FLOOR_HEIGHT,
                        is_historical=bool(props.get("is_historical", False)),
                        prop_style=str(props.get("prop_style", "normal")),
                        centroid=self._centroid(coords),
                    ))
            except Exception as e:
                logger.debug(f"Failed to parse injected buildings_gdf: {e}")

        if not self._explicit_data_dir and (self.buildings_gdf is not None or self.boundary_gdf is not None):
            self._loaded = True
            self._refresh_bounds()
            return
        if not self._explicit_data_dir and pid != DEFAULT_PROJECT_ID:
            from src.core.spatial_engine_v2 import get_spatial_engine_v2

            scene = get_spatial_engine_v2().get_white_model_scene(project_id=pid, max_buildings=max_buildings)
            self.buildings = [Building3D(**item) for item in scene["buildings"]]
            self.plots = [PlotBoundary(item["name"], ring, self._centroid(ring))
                          for item in scene["plots"] for ring in item["rings"] if ring]
            self.bounds = tuple(scene["boundary_bbox"])
            self._scene_boundary = next(iter(scene["boundary_rings"]), [])
            self._loaded = True
            return

        # 加载建筑
        building_path = self.data_dir / "gis" / "Building_Footprints.geojson"
        if not building_path.exists():
            alt_bldg = self.data_dir / "buildings.geojson"
            if alt_bldg.exists():
                building_path = alt_bldg
        if not self.buildings and building_path.exists():
            with open(building_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            features = data["features"]
            # 对大量建筑进行采样 (均匀采样保持空间分布)
            total = len(features)
            if total > max_buildings:
                step = total // max_buildings
                sampled = features[::step]
                logger.info(f"Sampled {len(sampled)} buildings from {total}")
            else:
                sampled = features

            for feat in sampled:
                props = feat["properties"]
                geom = feat["geometry"]
                coords = self._extract_polygon(geom)
                if not coords or len(coords) < 3:
                    continue

                floors = props.get("Floor", 1)
                if floors is None or floors < 1:
                    floors = 1

                bld = Building3D(
                    building_id=props.get("building_id", ""),
                    footprint=coords,
                    floors=int(floors),
                    height_m=int(floors) * FLOOR_HEIGHT,
                    is_historical=props.get("is_historical", False),
                    prop_style=props.get("prop_style", "normal"),
                    centroid=self._centroid(coords),
                )
                self.buildings.append(bld)

        # 加载重点地块
        plots_path = self.data_dir / "gis" / "Key_Plots_District.json"
        if plots_path.exists():
            with open(plots_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for feat in data["features"]:
                name = feat["properties"].get("name", feat["properties"].get("Name", ""))
                coords = self._extract_polygon(feat["geometry"])
                if name and coords:
                    self.plots.append(PlotBoundary(
                        name=name,
                        boundary=coords,
                        centroid=self._centroid(coords),
                    ))

        self._refresh_bounds()
        self._loaded = True
        logger.info(f"Loaded {len(self.buildings)} buildings, {len(self.plots)} plots")

    def _refresh_bounds(self):
        """从注入的 GeoDataFrame、建筑列表或边界文件刷新 bounds"""
        if self._scene_boundary:
            return
        for gdf in (self.boundary_gdf, self.buildings_gdf):
            if gdf is not None and not getattr(gdf, "empty", True):
                self.bounds = tuple(float(v) for v in gdf.total_bounds)
                return
        if self._scene_project and not self._explicit_data_dir:
            from src.core.runtime_adapter import DEFAULT_PROJECT_ID
            if self._scene_project != DEFAULT_PROJECT_ID:
                return
        if self.buildings:
            polygons = self._read_boundary()
            if polygons:
                points = [pt for ring in polygons for pt in ring]
                self.bounds = (min(p[0] for p in points), min(p[1] for p in points),
                               max(p[0] for p in points), max(p[1] for p in points))
                return
        if self.buildings:
            all_lngs = [c[0] for b in self.buildings for c in b.footprint]
            all_lats = [c[1] for b in self.buildings for c in b.footprint]
            self.bounds = (min(all_lngs), min(all_lats), max(all_lngs), max(all_lats))
            return
        polygons = self._read_boundary()
        if polygons:
            points = [pt for ring in polygons for pt in ring]
            self.bounds = (min(p[0] for p in points), min(p[1] for p in points),
                           max(p[0] for p in points), max(p[1] for p in points))

    def _read_boundary(self) -> list[list[tuple[float, float]]]:
        if self._scene_boundary:
            return [self._scene_boundary]
        if self.boundary_gdf is not None and not getattr(self.boundary_gdf, "empty", True):
            data = json.loads(self.boundary_gdf.to_json())
        else:
            from src.core.runtime_adapter import DEFAULT_PROJECT_ID

            if not self._explicit_data_dir and (self.buildings_gdf is not None
                                                 or self._scene_project not in (None, DEFAULT_PROJECT_ID)):
                return []
            path = self.data_dir / "gis" / "Boundary_Scope.geojson"
            if not path.is_file():
                return []
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        return [ring for feature in data.get("features", [])
                if (ring := self._extract_polygon(feature.get("geometry") or {}))]

    @staticmethod
    def _extract_polygon(geom: dict) -> list[tuple[float, float]]:
        """从 GeoJSON geometry 提取外环坐标"""
        try:
            if geom["type"] == "Polygon":
                rings = geom.get("coordinates", [])
                if rings and len(rings) > 0 and len(rings[0]) > 0:
                    return [(p[0], p[1]) for p in rings[0] if len(p) >= 2]
            elif geom["type"] == "MultiPolygon":
                best = []
                for ring in geom.get("coordinates", []):
                    if ring and len(ring) > 0 and len(ring[0]) > 0:
                        coords = [(p[0], p[1]) for p in ring[0] if len(p) >= 2]
                        if len(coords) > len(best):
                            best = coords
                return best
        except (IndexError, TypeError):
            pass
        return []

    @staticmethod
    def _centroid(coords: list[tuple[float, float]]) -> tuple[float, float]:
        x = sum(c[0] for c in coords) / len(coords)
        y = sum(c[1] for c in coords) / len(coords)
        return (x, y)

    # ── 坐标转换 (2.5D 等距投影) ──

    def _make_transform(self, view: CameraView):
        """创建 2.5D 等距投影变换"""
        cx, cy = view.target_lng, view.target_lat
        cos_lat = math.cos(math.radians(cy))
        scale_x = 111320.0 * cos_lat  # m/deg longitude
        scale_y = 111320.0            # m/deg latitude

        # 等距投影角度
        angle_deg = 30  # 标准等距视角
        angle_rad = math.radians(angle_deg)
        cos_a = math.cos(angle_rad)
        sin_a = math.sin(angle_rad)

        return {
            "cx": cx, "cy": cy,
            "scale_x": scale_x, "scale_y": scale_y,
            "cos_a": cos_a, "sin_a": sin_a,
            "z_scale": 0.3,   # 高度缩放因子 (m→pixel, 增大使建筑高度更明显)
            "global_scale": 2.0,  # 全局缩放 (增大使建筑体块更大)
        }

    def _project_2d(self, lng: float, lat: float, T: dict) -> tuple[float, float]:
        """2.5D 等距投影: (lng, lat) → (sx, sy)"""
        wx = (lng - T["cx"]) * T["scale_x"] * T["global_scale"]
        wy = (lat - T["cy"]) * T["scale_y"] * T["global_scale"]
        sx = (wx - wy) * T["cos_a"]
        sy = (wx + wy) * T["sin_a"]
        return (sx, sy)

    def _project_3d(self, lng: float, lat: float, alt: float, T: dict) -> tuple[float, float]:
        """2.5D 等距投影: (lng, lat, alt) → (sx, sy)"""
        sx, sy = self._project_2d(lng, lat, T)
        sy -= alt * T["z_scale"]  # 高度向上偏移 (屏幕y轴向下)
        return (sx, sy)

    # ═══════════════════════════════════════════════
    # 核心渲染 (2.5D 等距)
    # ═══════════════════════════════════════════════

    def render_view(self, view: CameraView, output_path: str,
                    highlight_plots: list[str] | None = None,
                    outline_only: bool = False) -> str:
        """从指定视角渲染 2.5D 等距白模

        使用 painter's algorithm: 远→近顺序绘制, 保证遮挡正确
        """
        self.load_data()
        T = self._make_transform(view)

        # 计算画布大小和偏移
        w, h = view.width, view.height
        ox, oy = w // 2, h // 2  # 画面中心

        img = Image.new("RGB", (w, h), (220, 225, 230))  # 淡蓝灰底
        draw = ImageDraw.Draw(img)

        # ── 1. 收集所有建筑投影并排序 (painter's algorithm: 远→近) ──
        projected = []
        for bld in self.buildings:
            # 投影底面中心
            bx, by = self._project_2d(bld.centroid[0], bld.centroid[1], T)
            # 投影底面所有点
            base_pts = []
            for lng, lat in bld.footprint:
                sx, sy = self._project_2d(lng, lat, T)
                base_pts.append((sx, sy))
            # 投影顶面
            roof_pts = []
            for lng, lat in bld.footprint:
                sx, sy = self._project_3d(lng, lat, bld.height_m, T)
                roof_pts.append((sx, sy))

            # 裁剪: 跳过完全在画布外的建筑
            in_view = any(
                -w < sx < w*2 and -h < sy < h*2
                for sx, sy in base_pts
            )
            if not in_view:
                continue

            # 深度键: 用于远→近排序 (等距投影中, x+y 越大越近)
            depth_key = bx + by
            projected.append((depth_key, bld, base_pts, roof_pts))

        # 远→近排序
        projected.sort(key=lambda x: x[0])

        # ── 2. 渲染建筑 ──
        for _depth_key, bld, base_pts, roof_pts in projected:
            self._draw_building_25d(
                draw, bld, base_pts, roof_pts,
                ox, oy, w, h, outline_only,
            )

        # ── 3. 渲染地块边界 ──
        if highlight_plots:
            for plot in self.plots:
                if plot.name in highlight_plots:
                    plot_pts = []
                    for lng, lat in plot.boundary:
                        sx, sy = self._project_2d(lng, lat, T)
                        plot_pts.append((ox + sx, oy + sy))
                    if len(plot_pts) >= 3:
                        draw.polygon(plot_pts, outline=(220, 30, 30), width=5)

        # ── 4. 保存 ──
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")
        logger.info(f"White model rendered: {output_path} ({len(projected)} buildings)")
        return output_path

    def _draw_building_25d(self, draw: ImageDraw.ImageDraw, bld: Building3D,
                           base_pts: list[tuple[float, float]],
                           roof_pts: list[tuple[float, float]],
                           ox: float, oy: float, w: int, h: int,
                           outline_only: bool):
        """绘制单栋建筑的 2.5D 体块

        绘制顺序: 底面 → 暗面(左) → 亮面(右) → 顶面
        """
        # 偏移到画布中心
        base = [(ox + x, oy + y) for x, y in base_pts]
        roof = [(ox + x, oy + y) for x, y in roof_pts]

        if len(base) < 3 or len(roof) < 3:
            return

        # 楼高配色
        floor_count = bld.floors
        if bld.is_historical:
            base_color = (250, 245, 235)
            dark_color = (220, 210, 195)
            light_color = (255, 250, 242)
            roof_color = (240, 230, 215)
        elif floor_count <= 2:
            base_color = (230, 228, 225)
            dark_color = (200, 198, 195)
            light_color = (245, 244, 242)
            roof_color = (250, 248, 245)
        elif floor_count <= 5:
            base_color = (225, 222, 218)
            dark_color = (190, 186, 180)
            light_color = (240, 238, 235)
            roof_color = (248, 245, 240)
        else:
            base_color = (218, 214, 208)
            dark_color = (180, 175, 168)
            light_color = (235, 232, 228)
            roof_color = (245, 242, 235)

        if outline_only:
            # 仅轮廓
            draw.polygon(base, outline=(80, 80, 90))
            draw.polygon(roof, outline=(60, 60, 70))
            # 连接底面和顶面的对应顶点作为侧边
            for bpt, rpt in zip(base, roof):
                draw.line([bpt, rpt], fill=(90, 90, 100), width=1)
            return

        # ── 体块渲染 (精确逐边挤出) ──
        # 1. 底面阴影
        shadow_offset = [(x + 3, y + 3) for x, y in base]
        draw.polygon(shadow_offset, fill=(168, 172, 178))

        # 2. 逐边绘制侧面墙体 (确保多边形闭合且无自交扭曲)
        pts_b = base[:-1] if len(base) > 3 and base[0] == base[-1] else base
        pts_r = roof[:-1] if len(roof) > 3 and roof[0] == roof[-1] else roof
        n = min(len(pts_b), len(pts_r))
        if n >= 3:
            area2 = sum(
                pts_b[i][0] * pts_b[(i + 1) % n][1] - pts_b[(i + 1) % n][0] * pts_b[i][1]
                for i in range(n)
            )
            if area2 < 0:
                pts_b = list(reversed(pts_b[:n]))
                pts_r = list(reversed(pts_r[:n]))
            wall_quads = []
            for i in range(n):
                j = (i + 1) % n
                dx = pts_b[j][0] - pts_b[i][0]
                dy = pts_b[j][1] - pts_b[i][1]
                if dx < -1e-4:
                    mid_y = 0.5 * (pts_b[i][1] + pts_b[j][1])
                    face_color = light_color if dy <= 0 else dark_color
                    wall_quads.append((mid_y, [pts_b[i], pts_b[j], pts_r[j], pts_r[i]], face_color))
            wall_quads.sort(key=lambda item: item[0])
            for _my, quad, col in wall_quads:
                draw.polygon(quad, fill=col, outline=(156, 162, 172))

        # 3. 顶面
        draw.polygon(roof, fill=roof_color, outline=(136, 142, 152))

    # ── 深度图渲染 ──

    def render_depth_map(self, view: CameraView, output_path: str) -> str:
        """渲染 2.5D 深度图 (用于 ControlNet Depth)

        深度编码: 近处=白(255), 远处=黑(0)
        """
        self.load_data()
        T = self._make_transform(view)
        w, h = view.width, view.height
        ox, oy = w // 2, h // 2

        img = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(img)

        # 收集建筑的屏幕位置和深度
        entries = []
        for bld in self.buildings:
            bx, by = self._project_2d(bld.centroid[0], bld.centroid[1], T)
            roof_pts = []
            for lng, lat in bld.footprint:
                sx, sy = self._project_3d(lng, lat, bld.height_m, T)
                roof_pts.append((ox + sx, oy + sy))
            if roof_pts and any(0 <= x < w and 0 <= y < h for x, y in roof_pts):
                entries.append((bx + by, roof_pts))

        if not entries:
            img.save(output_path, "PNG")
            return output_path

        # 归一化深度
        depths = [e[0] for e in entries]
        d_min, d_max = min(depths), max(depths)
        d_range = d_max - d_min if d_max > d_min else 1

        for depth, roof_pts in entries:
            depth_val = int(255 * (depth - d_min) / d_range)
            depth_val = max(40, min(255, depth_val))

            if len(roof_pts) >= 3:
                # 用膨胀多边形确保小建筑可见
                cx_p = sum(p[0] for p in roof_pts) / len(roof_pts)
                cy_p = sum(p[1] for p in roof_pts) / len(roof_pts)
                # 将屋顶各点向外扩展 2px
                inflated = []
                for px, py in roof_pts:
                    dx = px - cx_p
                    dy = py - cy_p
                    mag = max(math.sqrt(dx*dx + dy*dy), 0.1)
                    inflated.append((px + 2*dx/mag, py + 2*dy/mag))
                draw.polygon(inflated, fill=depth_val)
                # 同时绘制圆形以确保覆盖
                radius = max(3, int(math.sqrt(len(roof_pts))))
                draw.ellipse(
                    [cx_p - radius, cy_p - radius, cx_p + radius, cy_p + radius],
                    fill=depth_val,
                )

        # 高斯模糊使深度连续
        img = img.filter(ImageFilter.GaussianBlur(radius=5))

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")
        return output_path

    def _get_boundary_polygon(self) -> list[tuple[float, float]]:
        """获取研究范围边界多边形"""
        # Never invent a red line by inflating a footprint extent.
        return next(iter(self._read_boundary()), [])

    # ═══════════════════════════════════════════════
    # 快捷渲染方法
    # ═══════════════════════════════════════════════

    def _resolve_camera_view(self, direction: str = "sw") -> CameraView:
        """Center every camera, including same-city projects, on the loaded GIS extent."""
        self.load_data()
        self._refresh_bounds()
        extent = geographic_extent(self.bounds) or get_site_fallback_bbox()
        if not extent:
            raise ValueError("当前工程尚未定位，无法设置白模相机。")
        x0, y0, x1, y1 = extent
        lon, lat = (x0 + x1) / 2, (y0 + y1) / 2
        key = direction
        if not is_valid_view_preset(key):
            key = f"overview_{key}" if key in ("south", "southeast", "aerial") else f"birdseye_{key}"
        preset = PRESET_VIEWS.get(key, PRESET_VIEWS["birdseye_sw"])
        azimuth, pitch = resolve_camera_angles(key)
        radius = 0.2 if key == "overview_aerial" else 0.75
        return CameraView(
            name=preset.name if key in PRESET_VIEWS else key,
            eye_lng=lon + (x1 - x0) * radius * math.sin(math.radians(azimuth)),
            eye_lat=lat - (y1 - y0) * radius * math.cos(math.radians(azimuth)),
            eye_alt=preset.altitude if key in PRESET_VIEWS else max(1, (y1 - y0) * 111132.95 * radius * math.tan(math.radians(pitch))),
            target_lng=lon, target_lat=lat, fov=preset.fov, width=1280, height=960,
        )

    def render_birdseye(self, output_path: str, direction: str = "sw") -> str:
        """渲染鸟瞰白模"""
        view = self._resolve_camera_view(direction)
        self.last_camera_view = view
        return self.render_view(view, output_path,
                                highlight_plots=[p.name for p in self.plots])

    def render_plot_view(self, plot_name: str, output_path: str,
                         zoom_scale: float = 3.0) -> str:
        """渲染特定地块的放大 2.5D 白模

        放大到地块级别, 展示地块内建筑的形态关系
        """
        self.load_data()

        # 找到目标地块
        target_plot = None
        for plot in self.plots:
            if plot.name == plot_name:
                target_plot = plot
                break

        if target_plot is None:
            raise ValueError(f"Plot not found: {plot_name}")

        # 以地块为中心, 放大视图
        cx, cy = target_plot.centroid
        view = CameraView(
            name=f"地块_{plot_name}",
            eye_lng=0, eye_lat=0, eye_alt=0,  # 2.5D不需要eye参数
            target_lng=cx, target_lat=cy,
            fov=30.0, width=1024, height=768,
        )
        # 临时增大全局缩放来放大地块
        return self.render_view(view, output_path,
                                highlight_plots=[plot_name])

    def render_all_birdseye(self, output_dir: str) -> list[str]:
        """渲染所有预定义鸟瞰角度"""
        paths = []
        for direction in ["sw", "se", "nw"]:
            path = str(Path(output_dir) / f"birdseye_{direction}.png")
            self.render_birdseye(path, direction)
            paths.append(path)
        return paths

    def render_all_plots(self, output_dir: str) -> list[str]:
        """渲染所有重点地块的白模"""
        self.load_data()
        paths = []
        for plot in self.plots:
            safe_name = plot.name.replace("/", "_").replace(" ", "_")
            path = str(Path(output_dir) / f"plot_{safe_name}.png")
            self.render_plot_view(plot.name, path)
            paths.append(path)
        return paths

    def render_edge_map(self, view: CameraView, output_path: str) -> str:
        """渲染边缘图 (用于 ControlNet Canny 模式)

        白底黑线, 直接从 2.5D 投影绘制建筑轮廓
        """
        self.load_data()
        T = self._make_transform(view)
        w, h = view.width, view.height
        ox, oy = w // 2, h // 2

        img = Image.new("L", (w, h), 255)  # 白底
        draw = ImageDraw.Draw(img)

        for bld in self.buildings:
            # 只画顶面轮廓和底面外轮廓
            roof_pts = []
            base_pts = []
            for lng, lat in bld.footprint:
                sx, sy = self._project_3d(lng, lat, bld.height_m, T)
                roof_pts.append((ox + sx, oy + sy))
                sx2, sy2 = self._project_2d(lng, lat, T)
                base_pts.append((ox + sx2, oy + sy2))

            if len(roof_pts) >= 3:
                # 顶面轮廓 (较粗)
                draw.polygon(roof_pts, outline=30, width=2)
                # 底面轮廓 (较细)
                draw.polygon(base_pts, outline=60, width=1)
                # 连接顶面和底面的可见边
                if len(roof_pts) == len(base_pts):
                    for rpt, bpt in zip(roof_pts, base_pts):
                        draw.line([rpt, bpt], fill=45, width=1)

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")
        logger.info(f"Edge map rendered: {output_path}")
        return output_path


# ══════════════════════════════════════════════════════════
# AIGC 生成管线集成
# ══════════════════════════════════════════════════════════

def build_consistent_aigc_prompt(style: str = "historic_renewal") -> tuple[str, str]:
    """Build a consistent prompt from the current project's context, never city-name heuristics."""
    from src.config.site import get_site_center, get_site_city, get_site_config, get_site_name

    s_cfg = get_site_config() or {}
    s_city = get_site_city() or s_cfg.get("city", "")
    s_name = get_site_name() or s_cfg.get("name", "")
    s_center = get_site_center() or s_cfg.get("center")

    from src.engines.context_adaptive_engine import generate_adaptive_aigc_prompt

    site_ctx = {
        "city": s_city,
        "name": s_name,
        "center": s_center,
    }
    adaptive = generate_adaptive_aigc_prompt(site_context=site_ctx)
    base_pos = adaptive.get("prompt", "architectural visualization, high quality urban design renewal")
    base_neg = adaptive.get("negative_prompt", CONSISTENT_NEGATIVE_PROMPT)

    generic_additions = {
        "historic_renewal": (
            "context-sensitive urban renewal, mixed-use neighborhood, "
            "ground floor active retail with residential or office above, "
            "pedestrian-friendly streetscape, green infrastructure, pocket parks, "
            "building heights strictly as modeled, architectural coherence enforced",
            ""
        ),
        "birdseye": (
            "aerial bird's eye view, isometric perspective, urban masterplan, "
            "city block scale, roof gardens visible, street network clearly defined, "
            "unified architectural language across all blocks",
            "distorted perspective, floating buildings, inconsistent building heights"
        ),
        "street_view": (
            "street level perspective, eye level view, human scale, "
            "active street frontage, outdoor seating, street trees, "
            "consistent facade rhythm, uniform window proportions, "
            "cohesive material palette across all visible buildings",
            "empty streets, different building styles on same block, suburban character"
        ),
    }
    add_pos, add_neg = generic_additions.get(style, generic_additions["historic_renewal"])
    pos = f"{base_pos}, {add_pos}" if add_pos else base_pos
    neg = f"{base_neg}, {add_neg}" if add_neg else base_neg
    return pos, neg


def create_controlnet_payload(
    white_model_path: str,
    depth_map_path: str,
    edge_map_path: str,
    style: str = "historic_renewal",
) -> dict:
    """构建完整的 AIGC 请求 payload (本地 SD WebUI API 格式)

    供 SDPipeline 或 云端 API 使用
    """
    pos_prompt, neg_prompt = build_consistent_aigc_prompt(style)

    return {
        "prompt": pos_prompt,
        "negative_prompt": neg_prompt,
        "init_image": white_model_path,       # img2img 输入
        "denoising_strength": 0.45,            # 保留形态, 注入材质
        "width": 1024,
        "height": 768,
        "controlnet_units": [
            {
                "input_image": depth_map_path,
                "module": "depth",
                "model": "control_v11f1p_sd15_depth",
                "weight": 0.7,
                "guidance_start": 0.0,
                "guidance_end": 1.0,
            },
            {
                "input_image": edge_map_path,
                "module": "canny",
                "model": "control_v11p_sd15_canny",
                "weight": 0.5,
                "guidance_start": 0.0,
                "guidance_end": 0.8,
            },
        ],
    }


# ══════════════════════════════════════════════════════════
# DuckDB 驱动的高精度建筑白模 (3D 轴测 / 2D 平面白模 / 建筑线稿)
# ══════════════════════════════════════════════════════════

_VIEW_CAMERA_ANGLES = {key: (preset.azimuth, preset.pitch) for key, preset in PRESET_VIEWS.items()}

_CUSTOM_VIEW_RE = re.compile(r"^custom_az(-?\d{1,3})_p(\d{1,2})$")


def is_valid_view_preset(view_preset: str | None) -> bool:
    key = str(view_preset or "")
    match = _CUSTOM_VIEW_RE.fullmatch(key)
    return key in PRESET_VIEWS or bool(match and -180 <= int(match[1]) <= 180 and 15 <= int(match[2]) <= 85)


def resolve_camera_angles(view_preset: str | None) -> tuple[float, float]:
    """Resolve (azimuth_deg, pitch_deg); supports free orbit presets ``custom_az-35_p38``."""
    key = str(view_preset or "birdseye_sw")
    m = _CUSTOM_VIEW_RE.fullmatch(key)
    if m:
        az = max(-180.0, min(180.0, float(m.group(1))))
        pitch = max(15.0, min(85.0, float(m.group(2))))
        return az, pitch
    return _VIEW_CAMERA_ANGLES.get(key, _VIEW_CAMERA_ANGLES["birdseye_sw"])


def _lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t_clamped = max(0.0, min(1.0, float(t)))
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * t_clamped)),
        int(round(c0[1] + (c1[1] - c0[1]) * t_clamped)),
        int(round(c0[2] + (c1[2] - c0[2]) * t_clamped)),
    )


def _draw_dashed_polyline(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    fill: tuple[int, ...],
    width: int = 2,
    dash_px: float = 12.0,
    gap_px: float = 8.0,
) -> None:
    if len(pts) < 2:
        return
    for idx in range(len(pts) - 1):
        x0, y0 = pts[idx]
        x1, y1 = pts[idx + 1]
        dx = x1 - x0
        dy = y1 - y0
        seg_len = math.hypot(dx, dy)
        if seg_len < 1e-3:
            continue
        ux = dx / seg_len
        uy = dy / seg_len
        pos = 0.0
        while pos < seg_len:
            end = min(pos + dash_px, seg_len)
            draw.line(
                [(x0 + ux * pos, y0 + uy * pos), (x0 + ux * end, y0 + uy * end)],
                fill=fill,
                width=width,
            )
            pos += dash_px + gap_px


from shapely.geometry import Point as _ShapelyPoint, Polygon as _ShapelyPolygon, box as _shapely_box, shape as _shapely_shape
from shapely.ops import unary_union as _shapely_unary_union
from shapely.validation import make_valid as _shapely_make_valid


def _point_in_bbox(lon: float, lat: float, bbox: tuple[float, float, float, float]) -> bool:
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


def _safe_polygon_from_rings(rings: list[list[tuple[float, float]]] | None):
    polys = []
    for ring in rings or []:
        if len(ring) >= 3:
            try:
                poly = _ShapelyPolygon(ring)
                if not poly.is_valid:
                    poly = _shapely_make_valid(poly)
                if not poly.is_empty:
                    polys.append(poly)
            except Exception:
                continue
    if not polys:
        return None
    merged = polys[0] if len(polys) == 1 else _shapely_unary_union(polys)
    return merged if not merged.is_empty else None


def _build_focus_geometry(
    selected_plot: dict | None,
    focus_bbox: tuple[float, float, float, float],
    scope: str,
    boundary_rings: list[list[tuple[float, float]]] | None,
):
    """Build true Shapely polygon for planning counts and focus highlighting (never bbox-only when polygon exists)."""
    if scope == "plot" and selected_plot:
        raw_geojson = selected_plot.get("geojson")
        if isinstance(raw_geojson, dict) and raw_geojson.get("type"):
            try:
                geom = _shapely_shape(raw_geojson)
                if not geom.is_valid:
                    geom = _shapely_make_valid(geom)
                if not geom.is_empty:
                    return geom
            except Exception:
                pass
        poly = _safe_polygon_from_rings(selected_plot.get("rings"))
        if poly is not None:
            return poly
        return _shapely_box(*focus_bbox)
    if scope in ("bbox", "plot"):
        return _shapely_box(*focus_bbox)
    poly = _safe_polygon_from_rings(boundary_rings)
    return poly if poly is not None else _shapely_box(*focus_bbox)


def _compute_scope_building_counts(
    all_buildings: list[dict],
    scope_geom,
    scene: dict,
    selected_plot: dict | None,
) -> tuple[int, int]:
    """Return (intersecting_count, centroid_inside_count) independent of camera angle or viewport occlusion."""
    scope_metrics = scene.get("scope_metrics")
    if isinstance(scope_metrics, dict):
        ic = scope_metrics.get("intersecting_count")
        cc = scope_metrics.get("centroid_inside_count")
        if isinstance(ic, int) and isinstance(cc, int):
            return ic, cc
    if isinstance(selected_plot, dict):
        ic = selected_plot.get("intersecting_count")
        cc = selected_plot.get("centroid_inside_count")
        if isinstance(ic, int) and isinstance(cc, int):
            return ic, cc
    if scope_geom is None:
        unique_ids = {_BuildingCoverage._key(b) for b in all_buildings if len(b.get("footprint") or []) >= 3}
        n = len(unique_ids)
        return n, n
    intersecting_ids: set = set()
    centroid_ids: set = set()
    for bld in all_buildings:
        fp = bld.get("footprint") or []
        if len(fp) < 3:
            continue
        key = _BuildingCoverage._key(bld)
        try:
            bpoly = _ShapelyPolygon(fp)
            if not bpoly.is_valid:
                bpoly = _shapely_make_valid(bpoly)
            if not bpoly.is_empty:
                if scope_geom.intersects(bpoly):
                    intersecting_ids.add(key)
                c = bld.get("centroid")
                cpt = _ShapelyPoint(c[0], c[1]) if c is not None else bpoly.centroid
                if scope_geom.covers(cpt):
                    centroid_ids.add(key)
                continue
        except Exception:
            pass
        c = bld.get("centroid") or fp[0]
        if scope_geom.covers(_ShapelyPoint(c[0], c[1])):
            intersecting_ids.add(key)
            centroid_ids.add(key)
    return len(intersecting_ids), len(centroid_ids)


def _selection_rings_for_overlay(
    is_subregion: bool,
    selected_plot: dict | None,
    focus_bbox: tuple[float, float, float, float],
    raw_boundary_rings: list[list[tuple[float, float]]],
) -> list[list[tuple[float, float]]]:
    if is_subregion:
        if selected_plot and selected_plot.get("rings"):
            return [r for r in selected_plot["rings"] if len(r) >= 3]
        return [[
            (focus_bbox[0], focus_bbox[1]),
            (focus_bbox[2], focus_bbox[1]),
            (focus_bbox[2], focus_bbox[3]),
            (focus_bbox[0], focus_bbox[3]),
        ]]
    return [r for r in raw_boundary_rings if len(r) >= 3]


def _draw_redline_outline(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    *,
    ss: int,
    is_canny: bool = False,
) -> None:
    """Draw a clearly distinguishable planning redline boundary without clipping buildings."""
    if len(pts) < 3:
        return
    closed = pts + [pts[0]]
    halo_col = (18, 22, 30, 210) if is_canny else (255, 255, 255, 210)
    line_col = (248, 113, 113, 245) if is_canny else (220, 38, 38, 240)
    _draw_dashed_polyline(draw, closed, fill=halo_col, width=max(4, int(3.5 * ss)), dash_px=12 * ss, gap_px=6 * ss)
    _draw_dashed_polyline(draw, closed, fill=line_col, width=max(2, int(2.2 * ss)), dash_px=12 * ss, gap_px=6 * ss)


def _normalize_ccw_uv(
    uv_pts: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    pts = list(uv_pts)
    if len(pts) > 3 and abs(pts[0][0] - pts[-1][0]) < 1e-9 and abs(pts[0][1] - pts[-1][1]) < 1e-9:
        pts = pts[:-1]
    n = len(pts)
    if n < 3:
        return []
    area2 = 0.0
    for i in range(n):
        j = (i + 1) % n
        area2 += pts[i][0] * pts[j][1] - pts[j][0] * pts[i][1]
    if abs(area2) < 1e-6:
        return []
    if area2 < 0:
        pts.reverse()
    return pts


def compute_plan_fit_bbox(
    focus_bbox: tuple[float, float, float, float],
    width: int,
    height: int,
    pad_ratio: float = 0.06,
) -> tuple[float, float, float, float]:
    """Expand focus_bbox with metric-preserving aspect fit so pixel corners map linearly to lon/lat."""
    min_lon, min_lat, max_lon, max_lat = focus_bbox
    cx = 0.5 * (min_lon + max_lon)
    cy = 0.5 * (min_lat + max_lat)
    m_per_lon = 111319.49 * max(0.05, math.cos(math.radians(cy)))
    m_per_lat = 111132.95

    span_x_m = max((max_lon - min_lon) * m_per_lon, 80.0) * (1.0 + 2.0 * pad_ratio)
    span_y_m = max((max_lat - min_lat) * m_per_lat, 80.0) * (1.0 + 2.0 * pad_ratio)

    target_aspect = float(max(1, width)) / float(max(1, height))
    cur_aspect = span_x_m / span_y_m
    if cur_aspect < target_aspect:
        span_x_m = span_y_m * target_aspect
    else:
        span_y_m = span_x_m / target_aspect

    half_lon = 0.5 * span_x_m / m_per_lon
    half_lat = 0.5 * span_y_m / m_per_lat
    return (cx - half_lon, cy - half_lat, cx + half_lon, cy + half_lat)


def _context_expansion(
    buildings: list[dict], to_uv: Callable[[float, float], tuple[float, float]],
    width: float, height: float, *, center_y: float = 0.5, depth: float = 1.0, elevation: float = 0.0,
) -> float:
    """Fit nearby bases and roofs around the original target, not the entire SQL search radius.

    U points right and V points up. Fit only features that need at most 1.75x
    the original span, so a distant outlier cannot dominate the selection.
    """
    margin = 0.025
    side = width * (0.5 - margin)
    top = height * (center_y - margin)
    bottom = height * (1.0 - center_y - margin)
    expansion = 1.0
    for bld in buildings:
        footprint = bld.get("footprint") or []
        if len(footprint) < 3:
            continue
        roof = max(3.0, float(bld.get("height_m") or 10.5)) * elevation
        required = 1.0
        for lon, lat in footprint:
            u, v = to_uv(lon, lat)
            required = max(required, abs(u) / side, (v * depth + roof) / top, -v * depth / bottom)
        if required <= 1.75:
            expansion = max(expansion, required)
    return expansion


def _offscreen(points: list[tuple[float, float]], width: int, height: int) -> bool:
    # A wall can cross the canvas even when all its vertices are outside.
    return (all(x < 0 for x, _ in points) or all(x >= width for x, _ in points)
            or all(y < 0 for _, y in points) or all(y >= height for _, y in points))


class _BuildingCoverage:
    """One ID buffer in painter order. Shadows and fully occluded parts are not buildings."""

    def __init__(self, buildings: list[dict], size: tuple[int, int]):
        self.labels = {}
        for bld in buildings:
            self.labels.setdefault(self._key(bld), len(self.labels) + 1)
        self.focused = set()
        self.mask = Image.new("L" if len(self.labels) <= 255 else "I", size, 0)
        self.draw = ImageDraw.Draw(self.mask)

    @staticmethod
    def _key(bld):
        key = bld.get("building_id")
        return key if key is not None else id(bld)

    def paint(self, bld, in_focus, roof, walls=()):
        label = self.labels[self._key(bld)]
        if in_focus:
            self.focused.add(label)
        for _, quad, _ in walls:
            self.draw.polygon(quad, fill=label)
        self.draw.polygon(roof, fill=label)

    def counts(self) -> dict[str, int]:
        colors = self.mask.getcolors(maxcolors=len(self.labels) + 1)
        visible = {label for _, label in colors if label}
        return {
            "buildings_count": len(visible),
            "focused_buildings_count": len(visible & self.focused),
            "queried_buildings_count": len(self.labels),
        }


_WHITE_MODEL_LAYERS = ("boundary", "buildings", "roads", "water")


def scene_geometry_sha256(scene: dict) -> str:
    """Identify the exact, unfiltered engine snapshot, before display rounding or visibility changes."""
    # Sort object fields but preserve SQL painter order and every vertex of each ring.
    payload = json.dumps(scene, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _validate_layer_overrides(overrides: dict[str, bool] | None) -> None:
    if overrides is not None and (
        not isinstance(overrides, dict) or set(overrides) != set(_WHITE_MODEL_LAYERS)
        or not all(isinstance(value, bool) for value in overrides.values())
    ):
        raise ValueError("白模图层需要研究边界、建筑、道路和水面四个布尔开关。")


def _layer_metadata(scene: dict, mode: str, overrides: dict[str, bool]) -> dict:
    # Availability is about the query result, not projected pixel visibility.
    supported = {key: key != "water" or mode != "canny" for key in _WHITE_MODEL_LAYERS}
    available = {
        "boundary": any(len(ring) >= 3 for ring in scene.get("boundary_rings") or []),
        "buildings": any(len(b.get("footprint") or []) >= 3 for b in scene.get("buildings") or []),
        "roads": any(len(line) >= 2 for road in scene.get("roads") or [] for line in road.get("lines") or []),
        "water": any(len(ring) >= 3 for lake in scene.get("water") or [] for ring in lake.get("rings") or []),
    }
    source = scene.get("source") or {}
    return {
        "supported": supported,
        "available": available,
        "effective": {k: supported[k] and available[k] and overrides[k] for k in _WHITE_MODEL_LAYERS},
        "source": {k: source.get(k) if available[k] else None for k in _WHITE_MODEL_LAYERS},
        "geometry_sha256": scene_geometry_sha256(scene),
    }


def render_scene_white_model(
    scene: dict,
    output_path: str | Path,
    *,
    mode: str = "white_model",
    view_preset: str = "birdseye_sw",
    width: int = 1024,
    height: int = 768,
    draw_selection_outline: bool = False,
    layer_overrides: dict[str, bool] | None = None,
) -> dict:
    """Render studio-grade anti-aliased architectural white model from a DuckDB spatial scene.

    Supported modes:
      - ``white_model`` (aliases ``depth``, ``normal``): 2.5D axonometric extruded clay white-model
      - ``plan_white`` (alias ``plan``): 2D orthographic architectural figure-ground plan with height shadows
      - ``canny``: crisp high-contrast architectural 2.5D building + road lineart
    """
    _validate_layer_overrides(layer_overrides)
    eff_mode = (mode or "white_model").strip().lower()
    if eff_mode in ("depth", "normal", "3d", "white"):
        eff_mode = "white_model"
    elif eff_mode in ("plan", "2d", "plan_white", "orthographic"):
        eff_mode = "plan_white"
    elif eff_mode != "canny":
        eff_mode = "white_model"

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if not is_valid_view_preset(view_preset):
        raise ValueError("请选择有效相机角度，水平角 -180° 至 180°、俯仰角 15° 至 85°。")
    focus_raw = geographic_extent(scene.get("focus_bbox") or scene.get("boundary_bbox"))
    if not focus_raw:
        raise ValueError("当前白模缺少有效的工程或选区范围。")
    focus_bbox = tuple(focus_raw)
    boundary_bbox = tuple(geographic_extent(scene.get("boundary_bbox")) or focus_raw)
    scope = str(scene.get("scope") or "all")
    is_subregion = scope in ("plot", "bbox")

    # Visibility is a paint decision. Never alter the engine snapshot, camera fit or red-line mask.
    layer_meta = _layer_metadata(scene, eff_mode, layer_overrides) if layer_overrides is not None else {}
    visible = layer_meta.get("effective", {})
    all_buildings = scene.get("buildings") or []
    buildings = all_buildings if visible.get("buildings", True) else []
    roads = (scene.get("roads") or []) if visible.get("roads", True) else []
    water = (scene.get("water") or []) if visible.get("water", True) else []
    raw_boundary_rings = scene.get("boundary_rings") or []
    boundary_rings = raw_boundary_rings if visible.get("boundary", True) else []
    selected_plot = scene.get("selected_plot")
    focus_geom = _build_focus_geometry(selected_plot, focus_bbox, scope, raw_boundary_rings)
    intersecting_count, centroid_inside_count = _compute_scope_building_counts(
        all_buildings, focus_geom, scene, selected_plot,
    )
    overlay_rings = _selection_rings_for_overlay(is_subregion, selected_plot, focus_bbox, raw_boundary_rings)
    selection_outline_norm: list[list[list[float]]] = []

    ss = 2 if max(width, height) <= 1200 else 1
    rw, rh = width * ss, height * ss

    cx_lon = 0.5 * (focus_bbox[0] + focus_bbox[2])
    cy_lat = 0.5 * (focus_bbox[1] + focus_bbox[3])
    m_per_lon = 111319.49 * max(0.05, math.cos(math.radians(cy_lat)))
    m_per_lat = 111132.95

    render_bbox = focus_bbox

    if eff_mode == "plan_white":
        pad = WM_PLAN_PAD.get(scope, WM_PLAN_PAD["all"])
        plan_bbox = compute_plan_fit_bbox(focus_bbox, width, height, pad_ratio=pad)
        lon0, lat0, lon1, lat1 = plan_bbox
        expansion = _context_expansion(
            all_buildings, lambda lon, lat: (lon - cx_lon, lat - cy_lat), lon1 - lon0, lat1 - lat0,
        )
        if expansion > 1.0:
            dx, dy = (lon1 - lon0) * expansion / 2, (lat1 - lat0) * expansion / 2
            lon0, lat0, lon1, lat1 = cx_lon - dx, cy_lat - dy, cx_lon + dx, cy_lat + dy
        # The plan picker normalizes its plot polygons and drag box using this same extent.
        render_bbox = (lon0, lat0, lon1, lat1)
        lon_span = max(lon1 - lon0, 1e-6)
        lat_span = max(lat1 - lat0, 1e-6)
        px_per_m = rw / max(lon_span * m_per_lon, 1.0)

        def to_px_plan(lon: float, lat: float) -> tuple[float, float]:
            return (
                (lon - lon0) / lon_span * rw,
                (lat1 - lat) / lat_span * rh,
            )

        canvas = Image.new("RGBA", (rw, rh), (238, 240, 244, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")

        # 1. Water bodies
        for w_item in water:
            for ring in w_item.get("rings") or []:
                pts = [to_px_plan(lon, lat) for lon, lat in ring]
                if len(pts) >= 3:
                    draw.polygon(pts, fill=(208, 226, 242, 255), outline=(182, 206, 228, 255))

        # 2. Road network (casing + inner fill)
        for r_item in roads:
            lvl = int(r_item.get("level") or 3)
            fcls = str(r_item.get("fclass") or "").lower()
            is_major = lvl <= 2 or any(k in fcls for k in ("primary", "trunk", "secondary", "motorway"))
            base_w = max(2, int(round((10.5 if is_major else 5.2) * px_per_m)))
            base_w = max(2 * ss, min(18 * ss, base_w))
            for line in r_item.get("lines") or []:
                pts = [to_px_plan(lon, lat) for lon, lat in line]
                if len(pts) >= 2:
                    draw.line(pts, fill=(210, 215, 224, 255), width=base_w + 2 * ss, joint="curve")
        for r_item in roads:
            lvl = int(r_item.get("level") or 3)
            fcls = str(r_item.get("fclass") or "").lower()
            is_major = lvl <= 2 or any(k in fcls for k in ("primary", "trunk", "secondary", "motorway"))
            base_w = max(2, int(round((10.5 if is_major else 5.2) * px_per_m)))
            base_w = max(2 * ss, min(18 * ss, base_w))
            fill_col = (248, 249, 252, 255) if is_major else (243, 245, 248, 255)
            for line in r_item.get("lines") or []:
                pts = [to_px_plan(lon, lat) for lon, lat in line]
                if len(pts) >= 2:
                    draw.line(pts, fill=fill_col, width=base_w, joint="curve")

        # 3. Study boundary dashed outline
        for ring in boundary_rings:
            pts = [to_px_plan(lon, lat) for lon, lat in ring]
            if len(pts) >= 3:
                _draw_dashed_polyline(draw, pts + [pts[0]], fill=(120, 132, 148, 210), width=max(1, int(1.5 * ss)), dash_px=10 * ss, gap_px=6 * ss)

        # 4. Building drop shadows on a unified transparent layer (height-proportional SE shadow)
        shadow_mask = Image.new("L", (rw, rh), 0)
        sdraw = ImageDraw.Draw(shadow_mask)
        prepared_plan: list[tuple[list[tuple[float, float]], bool, dict]] = []
        for bld in buildings:
            fp = bld.get("footprint") or []
            if len(fp) < 3:
                continue
            pts = [to_px_plan(lon, lat) for lon, lat in fp]
            if _offscreen(pts, rw, rh):
                continue
            c_lon, c_lat = bld.get("centroid") or fp[0]
            in_focus = (not is_subregion) or bool(focus_geom.covers(_ShapelyPoint(c_lon, c_lat)))
            h_m = float(bld.get("height_m") or 10.5)
            sh_px = max(1.0 * ss, min(7.0 * ss, h_m * px_per_m * 0.25))
            # Sweep the footprint along the light vector so the shadow stays attached to the base
            steps = max(2, int(sh_px // max(1, ss)) + 1)
            for k in range(steps + 1):
                t = sh_px * k / steps
                sdraw.polygon(
                    [(x + t * 0.78, y + t * 0.72) for x, y in pts],
                    fill=255 if in_focus else 150,
                )
            prepared_plan.append((pts, in_focus, bld))

        shadow_layer = Image.new("RGBA", (rw, rh), (116, 128, 146, 0))
        shadow_layer.putalpha(shadow_mask.point(lambda v: v * 70 // 255))
        canvas = Image.alpha_composite(canvas, shadow_layer)
        draw = ImageDraw.Draw(canvas, "RGBA")

        # 5. Building architectural white-model roofs (sorted by height so tall towers draw crisply)
        prepared_plan.sort(key=lambda item: float(item[2].get("height_m") or 10.5))
        del sdraw, shadow_mask, shadow_layer
        coverage = _BuildingCoverage(all_buildings, (rw, rh) if buildings else (1, 1))
        for pts, in_focus, bld in prepared_plan:
            coverage.paint(bld, in_focus, pts)
            floors = int(bld.get("floors") or 3)
            is_hist = bool(bld.get("is_historical"))
            if not in_focus:
                fill_c = (232, 235, 240, 255)
                out_c = (176, 183, 194, 255)
            elif is_hist:
                fill_c = (252, 244, 232, 255)
                out_c = (158, 128, 94, 255)
            elif floors >= 10:
                fill_c = (234, 240, 249, 255)
                out_c = (86, 98, 118, 255)
            elif floors >= 5:
                fill_c = (244, 247, 252, 255)
                out_c = (100, 112, 130, 255)
            else:
                fill_c = (254, 254, 255, 255)
                out_c = (112, 122, 138, 255)
            draw.polygon(pts, fill=fill_c, outline=out_c)

        # 6. Project selection redline outline (for preview overlay) and optionally bake into PNG
        for ring in overlay_rings:
            pts = [to_px_plan(lon, lat) for lon, lat in ring]
            if len(pts) >= 3:
                selection_outline_norm.append([[round(px / rw, 5), round(py / rh, 5)] for px, py in pts])
                if draw_selection_outline and is_subregion:
                    _draw_redline_outline(draw, pts, ss=ss, is_canny=False)

        final_img = canvas.convert("RGB")
        if ss > 1:
            final_img = final_img.resize((width, height), Image.Resampling.LANCZOS)
        final_img.save(out_path, "PNG")
    else:
        # 2.5D Axonometric Architectural White Model (`white_model`) OR Architectural Lineart (`canny`)
        az_deg, pitch_deg = resolve_camera_angles(view_preset)
        az = math.radians(az_deg)
        cos_az, sin_az = math.cos(az), math.sin(az)
        pitch = math.radians(pitch_deg)
        sin_p, cos_p = math.sin(pitch), math.cos(pitch)
        z_exag = 1.25 if is_subregion else 1.15

        def to_uv(lon: float, lat: float) -> tuple[float, float]:
            wx = (lon - cx_lon) * m_per_lon
            wy = (lat - cy_lat) * m_per_lat
            return (wx * cos_az + wy * sin_az, -wx * sin_az + wy * cos_az)

        f_corners = [
            to_uv(focus_bbox[0], focus_bbox[1]),
            to_uv(focus_bbox[2], focus_bbox[1]),
            to_uv(focus_bbox[2], focus_bbox[3]),
            to_uv(focus_bbox[0], focus_bbox[3]),
        ]
        u_vals = [p[0] for p in f_corners]
        v_vals = [p[1] for p in f_corners]
        u_min, u_max = min(u_vals), max(u_vals)
        v_min, v_max = min(v_vals), max(v_vals)
        u_mid = 0.5 * (u_min + u_max)
        v_mid = 0.5 * (v_min + v_max)
        u_span = max(u_max - u_min, 60.0)
        v_screen_span = max((v_max - v_min) * sin_p + 28.0 * cos_p * z_exag, 50.0)

        # Start at the configured focus scale; only back off for nearby projected geometry.
        fill_frac = WM_FILL_FRAC.get(scope, WM_FILL_FRAC["all"])
        scale = min((rw * fill_frac) / u_span, (rh * fill_frac) / v_screen_span)
        expansion = _context_expansion(
            all_buildings, to_uv, rw / scale, rh / scale, center_y=0.54, depth=sin_p, elevation=cos_p * z_exag,
        )
        scale /= expansion
        z_px_per_m = scale * cos_p * z_exag
        ox = rw * 0.5
        oy = rh * 0.54

        def project_screen(u: float, v: float, z_m: float = 0.0) -> tuple[float, float]:
            return (
                ox + (u - u_mid) * scale,
                oy - (v - v_mid) * scale * sin_p - z_m * z_px_per_m,
            )

        is_canny = eff_mode == "canny"
        bg_rgba = (18, 22, 30, 255) if is_canny else (235, 238, 243, 255)
        canvas = Image.new("RGBA", (rw, rh), bg_rgba)
        draw = ImageDraw.Draw(canvas, "RGBA")

        if not is_canny:
            for w_item in water:
                for ring in w_item.get("rings") or []:
                    pts = [project_screen(*to_uv(lon, lat)) for lon, lat in ring]
                    if len(pts) >= 3:
                        draw.polygon(pts, fill=(208, 225, 240, 255), outline=(186, 208, 228, 255))

        for r_item in roads:
            lvl = int(r_item.get("level") or 3)
            fcls = str(r_item.get("fclass") or "").lower()
            is_major = lvl <= 2 or any(k in fcls for k in ("primary", "trunk", "secondary", "motorway"))
            rw_px = max(2 * ss, min(14 * ss, int(round((8.5 if is_major else 4.2) * scale))))
            for line in r_item.get("lines") or []:
                pts = [project_screen(*to_uv(lon, lat)) for lon, lat in line]
                if len(pts) >= 2:
                    if is_canny:
                        draw.line(pts, fill=(92, 108, 130, 220) if is_major else (58, 70, 86, 190), width=max(1, ss))
                    else:
                        draw.line(pts, fill=(214, 219, 227, 255), width=rw_px + ss, joint="curve")
                        draw.line(pts, fill=(246, 248, 251, 255) if is_major else (240, 242, 246, 255), width=max(1, rw_px - ss), joint="curve")

        for ring in boundary_rings:
            pts = [project_screen(*to_uv(lon, lat)) for lon, lat in ring]
            if len(pts) >= 3:
                b_col = (115, 130, 152, 210) if not is_canny else (120, 145, 178, 220)
                _draw_dashed_polyline(draw, pts + [pts[0]], fill=b_col, width=max(1, int(1.5 * ss)), dash_px=10 * ss, gap_px=6 * ss)

        sun_u, sun_v = -0.68, -0.52
        sun_len = math.hypot(sun_u, sun_v)
        sun_u /= sun_len
        sun_v /= sun_len

        prepared_3d: list[tuple[float, list[tuple[float, float]], list[tuple[float, float]], list[tuple[float, float]], bool, dict]] = []
        for bld in buildings:
            fp = bld.get("footprint") or []
            if len(fp) < 3:
                continue
            uv_raw = [to_uv(lon, lat) for lon, lat in fp]
            uv_ccw = _normalize_ccw_uv(uv_raw)
            if len(uv_ccw) < 3:
                continue
            h_m = max(3.0, float(bld.get("height_m") or 10.5))
            base_scr = [project_screen(u, v, 0.0) for u, v in uv_ccw]
            roof_scr = [project_screen(u, v, h_m) for u, v in uv_ccw]
            if _offscreen(base_scr + roof_scr, rw, rh):
                continue
            c_lon, c_lat = bld.get("centroid") or fp[0]
            in_focus = (not is_subregion) or bool(focus_geom.covers(_ShapelyPoint(c_lon, c_lat)))
            v_cent = sum(pt[1] for pt in uv_ccw) / len(uv_ccw)
            v_max_b = max(pt[1] for pt in uv_ccw)
            sort_depth = v_cent * 0.65 + v_max_b * 0.35
            prepared_3d.append((sort_depth, uv_ccw, base_scr, roof_scr, in_focus, bld))

        prepared_3d.sort(key=lambda item: -item[0])

        if not is_canny and prepared_3d:
            shadow_mask = Image.new("L", (rw, rh), 0)
            sdraw = ImageDraw.Draw(shadow_mask)
            for _depth, uv_ccw, _base_scr, _roof_scr, in_focus, bld in prepared_3d:
                h_m = max(3.0, float(bld.get("height_m") or 10.5))
                sh_du = -sun_u * h_m * 0.62
                sh_dv = -sun_v * h_m * 0.62
                # Swept (continuous) ground shadow anchored to the building base
                for k in range(0, 7):
                    f = k / 6.0
                    sh_pts = [project_screen(u + sh_du * f, v + sh_dv * f, 0.0) for u, v in uv_ccw]
                    sdraw.polygon(sh_pts, fill=255 if in_focus else 150)
            shadow_layer = Image.new("RGBA", (rw, rh), (116, 128, 146, 0))
            shadow_layer.putalpha(shadow_mask.point(lambda v: v * 70 // 255))
            canvas = Image.alpha_composite(canvas, shadow_layer)
            draw = ImageDraw.Draw(canvas, "RGBA")

            del sdraw, shadow_mask, shadow_layer

        coverage = _BuildingCoverage(all_buildings, (rw, rh) if buildings else (1, 1))
        edge_w = max(1, ss)
        for _depth, uv_ccw, base_scr, roof_scr, in_focus, bld in prepared_3d:
            n = len(uv_ccw)
            is_hist = bool(bld.get("is_historical"))

            visible_walls: list[tuple[float, list[tuple[float, float]], float]] = []
            for i in range(n):
                j = (i + 1) % n
                du = uv_ccw[j][0] - uv_ccw[i][0]
                dv = uv_ccw[j][1] - uv_ccw[i][1]
                if du <= 1e-5:
                    continue
                elen = math.hypot(du, dv)
                if elen < 1e-5:
                    continue
                nu = dv / elen
                nv = -du / elen
                ndotl = nu * sun_u + nv * sun_v
                shade = 0.5 + 0.5 * ndotl
                mid_v = 0.5 * (uv_ccw[i][1] + uv_ccw[j][1])
                quad = [base_scr[i], base_scr[j], roof_scr[j], roof_scr[i]]
                visible_walls.append((mid_v, quad, shade))

            visible_walls.sort(key=lambda item: -item[0])
            coverage.paint(bld, in_focus, roof_scr, visible_walls)

            if is_canny:
                wall_fill = (24, 30, 42, 255)
                wall_edge = (224, 234, 248, 255) if in_focus else (130, 144, 164, 220)
                roof_edge = (252, 254, 255, 255) if in_focus else (156, 170, 188, 220)
                for _mv, quad, _sh in visible_walls:
                    draw.polygon(quad, fill=wall_fill, outline=wall_edge)
                draw.polygon(roof_scr, fill=(30, 38, 52, 255), outline=roof_edge)
                if edge_w > 1 and in_focus:
                    draw.line(roof_scr + [roof_scr[0]], fill=roof_edge, width=edge_w)
            else:
                if not in_focus:
                    col_dark = (188, 195, 206)
                    col_light = (224, 228, 236)
                    col_roof = (237, 240, 245)
                    col_edge = (158, 166, 178)
                elif is_hist:
                    col_dark = (206, 194, 178)
                    col_light = (246, 238, 224)
                    col_roof = (254, 249, 240)
                    col_edge = (138, 122, 102)
                else:
                    col_dark = (186, 194, 208)
                    col_light = (242, 245, 250)
                    col_roof = (254, 255, 255)
                    col_edge = (118, 128, 144)

                for _mv, quad, shade in visible_walls:
                    wcol = _lerp_rgb(col_dark, col_light, shade)
                    draw.polygon(quad, fill=(*wcol, 255), outline=(*col_edge, 235))
                draw.polygon(roof_scr, fill=(*col_roof, 255), outline=(*col_edge, 255))
                if edge_w > 1:
                    draw.line(roof_scr + [roof_scr[0]], fill=(*col_edge, 210), width=edge_w)

        for ring in overlay_rings:
            pts = [project_screen(*to_uv(lon, lat)) for lon, lat in ring]
            if len(pts) >= 3:
                selection_outline_norm.append([[round(px / rw, 5), round(py / rh, 5)] for px, py in pts])
                if draw_selection_outline and is_subregion:
                    _draw_redline_outline(draw, pts, ss=ss, is_canny=is_canny)

        final_img = canvas.convert("RGB")
        if ss > 1:
            final_img = final_img.resize((width, height), Image.Resampling.LANCZOS)
        final_img.save(out_path, "PNG")

    cov_counts = coverage.counts()
    return {
        "output_path": str(out_path),
        "mode": eff_mode,
        "view_preset": view_preset,
        "width": width,
        "height": height,
        **cov_counts,
        "visible_count": cov_counts["buildings_count"],
        "intersecting_count": intersecting_count,
        "centroid_inside_count": centroid_inside_count,
        "selection_outline_norm": selection_outline_norm,
        **layer_meta,
        "frame_expansion": round(expansion, 5),
        "plots_count": len(scene.get("plots") or []),
        "render_bbox": [round(v, 7) for v in render_bbox],
        "focus_bbox": [round(v, 7) for v in focus_bbox],
        "boundary_bbox": [round(v, 7) for v in boundary_bbox],
        "scope": scope,
        "project_id": scene.get("project_id"),
        "plot_id": (selected_plot or {}).get("plot_id"),
        "plot_name": (selected_plot or {}).get("name"),
        "selected_plot_name": (selected_plot or {}).get("name"),
        "engine": "DuckDB_WhiteModelRenderer_v2",
    }


def render_project_white_model(
    output_path: Path, *, project_id: str, scope: str | None, plot_id: str | int | None,
    plot_name: str | None, bbox: list[float] | None, mode: str, view_preset: str, width: int,
    height: int, draw_selection_outline: bool = False,
    layer_overrides: dict[str, bool] | None = None, include_osm_context: bool = True, preview_only: bool = False,
) -> dict:
    """Render and verify one immutable selection before an image may leave the local machine."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if project_id != engine.get_active_project_id():
        raise ValueError("工程已切换，请重新选择白模。")
    if mode not in {"white_model", "white", "normal", "3d", "depth", "plan", "2d", "plan_white", "orthographic", "canny"}:
        raise ValueError("不支持的白模模式。")
    if not is_valid_view_preset(view_preset):
        raise ValueError("请重新选择相机角度。")
    _validate_layer_overrides(layer_overrides)
    if not isinstance(preview_only, bool) or not isinstance(include_osm_context, bool):
        raise ValueError("白模预览与周边数据开关必须为布尔值。")
    hide_buildings = layer_overrides is not None and not layer_overrides["buildings"]
    if hide_buildings and not preview_only:
        raise ValueError("隐藏建筑时仅可预览。请开启建筑图层后再应用或生成。")
    scope = scope or ("bbox" if bbox is not None else "plot" if plot_id is not None or plot_name else "all")
    scene = engine.get_white_model_scene(
        project_id=project_id, scope=scope, plot_id=plot_id, plot_name=plot_name, bbox=bbox,
        include_osm_context=include_osm_context,
    )
    if scene.get("project_id") != project_id:
        raise ValueError("工程已切换，请重新选择白模。")
    if not hide_buildings and not scene.get("buildings"):
        raise ValueError("当前选区没有可用建筑数据，请导入建筑图层或重新选择范围。")
    meta = render_scene_white_model(scene, output_path, mode=mode, view_preset=view_preset,
                                    width=width, height=height, draw_selection_outline=draw_selection_outline,
                                    layer_overrides=layer_overrides)
    if not hide_buildings and not meta.get("buildings_count"):
        raise ValueError("当前视角未渲染出建筑，请调整范围或视角。")
    with Image.open(output_path) as rendered:
        if rendered.format != "PNG" or rendered.size != (width, height):
            raise ValueError("白模图像校验失败。")
        rendered.verify()
    meta["available_plots"] = [
        {
            "plot_id": p["plot_id"],
            "name": p["name"],
            "bbox": p["bbox"],
            "bldg_count": int(p.get("bldg_count") or 0),
            "intersecting_count": int(p.get("intersecting_count", p.get("bldg_count") or 0)),
            "centroid_inside_count": int(p.get("centroid_inside_count", p.get("bldg_count") or 0)),
        }
        for p in scene["plots"]
    ]
    return meta
