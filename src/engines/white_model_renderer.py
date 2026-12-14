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

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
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


# 预定义视角 (默认对齐长春研究范围真实中心 125.3416, 43.9001)
PRESET_VIEWS: dict[str, CameraView] = {
    "birdseye_sw": CameraView(
        name="鸟瞰_西南",
        eye_lng=125.331, eye_lat=43.890, eye_alt=800,
        target_lng=125.3416, target_lat=43.9001,
        fov=35.0, width=1280, height=960,
    ),
    "birdseye_se": CameraView(
        name="鸟瞰_东南",
        eye_lng=125.352, eye_lat=43.890, eye_alt=800,
        target_lng=125.3416, target_lat=43.9001,
        fov=35.0, width=1280, height=960,
    ),
    "birdseye_nw": CameraView(
        name="鸟瞰_西北",
        eye_lng=125.331, eye_lat=43.910, eye_alt=600,
        target_lng=125.3416, target_lat=43.9001,
        fov=40.0, width=1280, height=960,
    ),
    "overview_south": CameraView(
        name="鸟瞰_正南",
        eye_lng=125.3416, eye_lat=43.888, eye_alt=800,
        target_lng=125.3416, target_lat=43.9001,
        fov=35.0, width=1280, height=960,
    ),
    "overview_southeast": CameraView(
        name="鸟瞰_东南概览",
        eye_lng=125.352, eye_lat=43.890, eye_alt=800,
        target_lng=125.3416, target_lat=43.9001,
        fov=35.0, width=1280, height=960,
    ),
    "overview_aerial": CameraView(
        name="鸟瞰_高空正射",
        eye_lng=125.3416, eye_lat=43.897, eye_alt=1200,
        target_lng=125.3416, target_lat=43.9001,
        fov=40.0, width=1280, height=960,
    ),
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
        if self.buildings_gdf is not None and not getattr(self.buildings_gdf, "empty", True):
            tb = self.buildings_gdf.total_bounds
            self.bounds = (float(tb[0]), float(tb[1]), float(tb[2]), float(tb[3]))
            return
        if self.boundary_gdf is not None and not getattr(self.boundary_gdf, "empty", True):
            tb = self.boundary_gdf.total_bounds
            self.bounds = (float(tb[0]), float(tb[1]), float(tb[2]), float(tb[3]))
            return
        if self.buildings:
            all_lngs = [c[0] for b in self.buildings for c in b.footprint]
            all_lats = [c[1] for b in self.buildings for c in b.footprint]
            self.bounds = (min(all_lngs), min(all_lats), max(all_lngs), max(all_lats))
            return
        boundary_path = self.data_dir / "gis" / "Boundary_Scope.geojson"
        if boundary_path.exists():
            try:
                with open(boundary_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("features"):
                    coords = self._extract_polygon(data["features"][0]["geometry"])
                    if coords:
                        lngs = [c[0] for c in coords]
                        lats = [c[1] for c in coords]
                        self.bounds = (min(lngs), min(lats), max(lngs), max(lats))
            except Exception:
                pass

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
        boundary_path = self.data_dir / "gis" / "Boundary_Scope.geojson"
        if boundary_path.exists():
            with open(boundary_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data["features"]:
                return self._extract_polygon(data["features"][0]["geometry"])

        # 回退: 用建筑的外包络
        if self.bounds != (0, 0, 0, 0):
            min_lng, min_lat, max_lng, max_lat = self.bounds
            pad = 0.002
            return [
                (min_lng - pad, min_lat - pad),
                (max_lng + pad, min_lat - pad),
                (max_lng + pad, max_lat + pad),
                (min_lng - pad, max_lat + pad),
            ]
        return []

    # ═══════════════════════════════════════════════
    # 快捷渲染方法
    # ═══════════════════════════════════════════════

    def _resolve_camera_view(self, direction: str = "sw") -> CameraView:
        """根据当前加载的场地边界动态计算或选择相机视角。

        若边界中心位于长春范围 (125.0..126.0, 43.5..44.5) 之外，则基于实际
        bounding box 的中心与跨度动态计算 eye_lng, eye_lat, target_lng, target_lat。
        """
        self.load_data()
        self._refresh_bounds()

        if direction in PRESET_VIEWS:
            view_key = direction
        elif direction in ("south", "southeast", "aerial"):
            view_key = f"overview_{direction}"
        else:
            view_key = f"birdseye_{direction}"

        default_view = PRESET_VIEWS.get(view_key, PRESET_VIEWS["birdseye_sw"])

        if self.bounds != (0, 0, 0, 0):
            min_lng, min_lat, max_lng, max_lat = self.bounds
            center_lng = (min_lng + max_lng) / 2.0
            center_lat = (min_lat + max_lat) / 2.0

            if not (125.0 <= center_lng <= 126.0 and 43.5 <= center_lat <= 44.5):
                span_lng = max(max_lng - min_lng, 0.004)
                span_lat = max(max_lat - min_lat, 0.004)

                if view_key in ("overview_south", "birdseye_south"):
                    eye_lng = center_lng
                    eye_lat = center_lat - span_lat * 0.7
                    eye_alt = 800.0
                    fov = 35.0
                elif view_key in ("overview_southeast", "birdseye_se"):
                    eye_lng = center_lng + span_lng * 0.6
                    eye_lat = center_lat - span_lat * 0.6
                    eye_alt = 800.0
                    fov = 35.0
                elif view_key in ("overview_aerial", "birdseye_aerial"):
                    eye_lng = center_lng
                    eye_lat = center_lat - span_lat * 0.2
                    eye_alt = 1200.0
                    fov = 40.0
                elif view_key == "birdseye_nw":
                    eye_lng = center_lng - span_lng * 0.6
                    eye_lat = center_lat + span_lat * 0.6
                    eye_alt = 600.0
                    fov = 40.0
                else:  # birdseye_sw or fallback
                    eye_lng = center_lng - span_lng * 0.6
                    eye_lat = center_lat - span_lat * 0.6
                    eye_alt = 800.0
                    fov = 35.0

                return CameraView(
                    name=default_view.name,
                    eye_lng=round(eye_lng, 6),
                    eye_lat=round(eye_lat, 6),
                    eye_alt=eye_alt,
                    target_lng=round(center_lng, 6),
                    target_lat=round(center_lat, 6),
                    fov=fov,
                    width=default_view.width,
                    height=default_view.height,
                )

        return default_view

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
    """构建统一的 AIGC 提示词 (保证所有出图风格一致)

    当当前激活场地为长春/伪满皇宫默认项目时，使用红砖坡屋顶与东侧伊通河、北侧铁路廊道提示词；
    当激活其他城市或自定义场地时，联动 context_adaptive_engine 生成自适应气候与城市风貌提示词。

    Returns:
        (positive_prompt, negative_prompt)
    """
    from src.config.site import get_site_center, get_site_city, get_site_config, get_site_name

    s_cfg = get_site_config() or {}
    s_city = get_site_city() or s_cfg.get("city", "")
    s_name = get_site_name() or s_cfg.get("name", "")
    s_center = get_site_center() or s_cfg.get("center") or [125.34064, 43.90095]

    is_changchun = ("伪满" in s_name) or ("长春" in s_city)
    if not s_city and not s_name and isinstance(s_center, (list, tuple)) and len(s_center) >= 2:
        is_changchun = (125.0 <= float(s_center[0]) <= 126.0 and 43.5 <= float(s_center[1]) <= 44.5)

    if not is_changchun:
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

    # 基于一致的风格基础 (长春默认历史街区), 根据场景微调
    style_additions = {
        "historic_renewal": (
            "historic district urban renewal, adaptive reuse of industrial heritage, "
            "mixed-use neighborhood, ground floor retail with residential above, "
            "pedestrian-friendly streetscape, green infrastructure, pocket parks, "
            "early 20th century warehouse conversion to creative offices, "
            "warm brick and limestone material palette, dark slate roofing, "
            "consistent across all views, architectural coherence enforced",
            ""
        ),
        "birdseye": (
            "aerial bird's eye view, isometric perspective, urban masterplan, "
            "city block scale, roof gardens visible, street network clearly defined, "
            "riverfront on east side, railway corridor on north, "
            "unified architectural language across all blocks",
            "distorted perspective, floating buildings, inconsistent building heights, "
            "missing river, extra roads"
        ),
        "street_view": (
            "street level perspective, eye level view, human scale, "
            "active street frontage, outdoor seating, street trees, "
            "consistent facade rhythm, uniform window proportions, "
            "cohesive material palette across all visible buildings",
            "empty streets, different building styles on same block, "
            "modern glass towers, suburban character"
        ),
    }

    pos = CONSISTENT_STYLE_PROMPT
    neg = CONSISTENT_NEGATIVE_PROMPT

    add = style_additions.get(style, style_additions["historic_renewal"])
    pos = pos + ", " + add[0] if add[0] else pos
    neg = neg + ", " + add[1] if add[1] else neg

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

_VIEW_CAMERA_ANGLES: dict[str, tuple[float, float]] = {
    "birdseye_sw": (-35.0, 38.0),
    "birdseye_se": (35.0, 38.0),
    "overview_southeast": (35.0, 38.0),
    "birdseye_nw": (-145.0, 38.0),
    "overview_south": (0.0, 38.0),
    "overview_aerial": (-20.0, 62.0),
}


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


def _point_in_bbox(lon: float, lat: float, bbox: tuple[float, float, float, float]) -> bool:
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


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


def render_scene_white_model(
    scene: dict,
    output_path: str | Path,
    *,
    mode: str = "white_model",
    view_preset: str = "birdseye_sw",
    width: int = 1024,
    height: int = 768,
    draw_selection_outline: bool = False,
) -> dict:
    """Render studio-grade anti-aliased architectural white model from a DuckDB spatial scene.

    Supported modes:
      - ``white_model`` (aliases ``depth``, ``normal``): 2.5D axonometric extruded clay white-model
      - ``plan_white`` (alias ``plan``): 2D orthographic architectural figure-ground plan with height shadows
      - ``canny``: crisp high-contrast architectural 2.5D building + road lineart
    """
    eff_mode = (mode or "white_model").strip().lower()
    if eff_mode in ("depth", "normal", "3d", "white"):
        eff_mode = "white_model"
    elif eff_mode in ("plan", "2d", "plan_white", "orthographic"):
        eff_mode = "plan_white"
    elif eff_mode != "canny":
        eff_mode = "white_model"

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    focus_raw = scene.get("focus_bbox") or scene.get("boundary_bbox") or [125.332143, 43.891999, 125.351067, 43.908269]
    focus_bbox = (float(focus_raw[0]), float(focus_raw[1]), float(focus_raw[2]), float(focus_raw[3]))
    boundary_raw = scene.get("boundary_bbox") or focus_raw
    boundary_bbox = (float(boundary_raw[0]), float(boundary_raw[1]), float(boundary_raw[2]), float(boundary_raw[3]))
    scope = str(scene.get("scope") or "all")
    is_subregion = scope in ("plot", "bbox")

    buildings = scene.get("buildings") or []
    roads = scene.get("roads") or []
    water = scene.get("water") or []
    boundary_rings = scene.get("boundary_rings") or []
    selected_plot = scene.get("selected_plot")

    ss = 2 if max(width, height) <= 1200 else 1
    rw, rh = width * ss, height * ss

    cx_lon = 0.5 * (focus_bbox[0] + focus_bbox[2])
    cy_lat = 0.5 * (focus_bbox[1] + focus_bbox[3])
    m_per_lon = 111319.49 * max(0.05, math.cos(math.radians(cy_lat)))
    m_per_lat = 111132.95

    rendered_count = 0
    focused_count = 0
    render_bbox = focus_bbox

    if eff_mode == "plan_white":
        pad = 0.055 if scope == "all" else (0.20 if scope == "plot" else 0.055)
        plan_bbox = compute_plan_fit_bbox(focus_bbox, width, height, pad_ratio=pad)
        render_bbox = plan_bbox
        lon0, lat0, lon1, lat1 = plan_bbox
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
            if not any(-40 * ss <= x <= rw + 40 * ss and -40 * ss <= y <= rh + 40 * ss for x, y in pts):
                continue
            c_lon, c_lat = bld.get("centroid") or fp[0]
            in_focus = (not is_subregion) or _point_in_bbox(c_lon, c_lat, focus_bbox)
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
        for pts, in_focus, bld in prepared_plan:
            rendered_count += 1
            if in_focus:
                focused_count += 1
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

        # 6. Optional subtle selection boundary outline
        if draw_selection_outline and is_subregion:
            if selected_plot and selected_plot.get("rings"):
                for ring in selected_plot["rings"]:
                    pts = [to_px_plan(lon, lat) for lon, lat in ring]
                    if len(pts) >= 3:
                        _draw_dashed_polyline(draw, pts + [pts[0]], fill=(0, 113, 227, 220), width=max(2, int(2.0 * ss)), dash_px=10 * ss, gap_px=6 * ss)
            else:
                bx0, by0 = to_px_plan(focus_bbox[0], focus_bbox[3])
                bx1, by1 = to_px_plan(focus_bbox[2], focus_bbox[1])
                _draw_dashed_polyline(
                    draw,
                    [(bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1), (bx0, by0)],
                    fill=(0, 113, 227, 220),
                    width=max(2, int(2.0 * ss)),
                    dash_px=10 * ss,
                    gap_px=6 * ss,
                )

        final_img = canvas.convert("RGB")
        if ss > 1:
            final_img = final_img.resize((width, height), Image.Resampling.LANCZOS)
        final_img.save(out_path, "PNG")
    else:
        # 2.5D Axonometric Architectural White Model (`white_model`) OR Architectural Lineart (`canny`)
        az_deg, pitch_deg = _VIEW_CAMERA_ANGLES.get(view_preset, _VIEW_CAMERA_ANGLES["birdseye_sw"])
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

        fill_frac = 0.80 if scope == "all" else (0.72 if scope == "plot" else 0.84)
        scale = min((rw * fill_frac) / u_span, (rh * fill_frac) / v_screen_span)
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
        margin = 120 * ss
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
            if not any(-margin <= x <= rw + margin and -margin <= y <= rh + margin for x, y in base_scr + roof_scr):
                continue
            c_lon, c_lat = bld.get("centroid") or fp[0]
            in_focus = (not is_subregion) or _point_in_bbox(c_lon, c_lat, focus_bbox)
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

        edge_w = max(1, ss)
        for _depth, uv_ccw, base_scr, roof_scr, in_focus, bld in prepared_3d:
            rendered_count += 1
            if in_focus:
                focused_count += 1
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

        if draw_selection_outline and is_subregion:
            sel_col = (0, 113, 227, 220) if not is_canny else (96, 165, 250, 230)
            if selected_plot and selected_plot.get("rings"):
                for ring in selected_plot["rings"]:
                    pts = [project_screen(*to_uv(lon, lat)) for lon, lat in ring]
                    if len(pts) >= 3:
                        _draw_dashed_polyline(draw, pts + [pts[0]], fill=sel_col, width=max(2, int(2.0 * ss)), dash_px=10 * ss, gap_px=6 * ss)
            else:
                pts = [
                    project_screen(*to_uv(focus_bbox[0], focus_bbox[1])),
                    project_screen(*to_uv(focus_bbox[2], focus_bbox[1])),
                    project_screen(*to_uv(focus_bbox[2], focus_bbox[3])),
                    project_screen(*to_uv(focus_bbox[0], focus_bbox[3])),
                ]
                _draw_dashed_polyline(draw, pts + [pts[0]], fill=sel_col, width=max(2, int(2.0 * ss)), dash_px=10 * ss, gap_px=6 * ss)

        final_img = canvas.convert("RGB")
        if ss > 1:
            final_img = final_img.resize((width, height), Image.Resampling.LANCZOS)
        final_img.save(out_path, "PNG")

    return {
        "output_path": str(out_path),
        "mode": eff_mode,
        "view_preset": view_preset,
        "width": width,
        "height": height,
        "buildings_count": rendered_count,
        "focused_buildings_count": focused_count,
        "plots_count": len(scene.get("plots") or []),
        "render_bbox": [round(v, 7) for v in render_bbox],
        "focus_bbox": [round(v, 7) for v in focus_bbox],
        "boundary_bbox": [round(v, 7) for v in boundary_bbox],
        "scope": scope,
        "selected_plot_name": (selected_plot or {}).get("name"),
        "engine": "DuckDB_WhiteModelRenderer_v2",
    }


