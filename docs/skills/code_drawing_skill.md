# 城乡规划标准图册代码制图技能手册 (Urban Planning Code-Based Drawing Skill Manual)

本手册详细规范了城市更新平台中**基于 Python 代码绘制高保真规划图册图纸**的技术标准、架构设计和扩展规范。它作为 AI 开发智能体及开发者的制图技能基准（Skill File），用以指导后续图纸模块的维护与开发。

---

## 1. 核心定位与制图目标

- **定位**：取代传统的外部 GIS/CAD 手动排版与出图流程，通过纯 Python 代码从矢量空间数据库中直接渲染出符合国家标准 A3 排版要求的专业级规划图纸。
- **最终交付物**：分辨率为 `2240 x 1584` 的高清 PNG 规划图纸，每张图纸标准结构如下：
  - **主绘图区**：展示地块现状/规划的空间底图，经地理坐标投影转换，比例尺精确。
  - **风玫瑰与指北针**：位于图面右上角，直观标明朝向与当地风玫瑰。
  - **比例尺**：动态比例尺，根据主绘图区实际显示的地理宽度自动计算并绘制线段比例尺。
  - **图例栏**：位于图面右侧中段，自动解析图纸对应的图例样式，渲染出规范一致的颜色块或线型。
  - **规划说明卡**：位于图面左下角，固定位置排版三条精炼的规划设计说明或规划指标。
  - **红头标准图签**：位于图面右下角，规范印有图纸标题、项目名称、学校班级、设计人及学号。

---

## 2. 制图技术栈与坐标系规范

- **核心库**：
  - `geopandas`：负责读取与操作地理空间矢量数据（GeoJSON、Shapefile）。
  - `matplotlib`：负责主绘图区的地理要素几何绘制、样式设置、文字标注和图纸渲染。
  - `Pillow (PIL)`：负责 A3 图纸模板的读取、各版块的拼接剪裁、矢量比例尺与几何图例绘制、以及高精度文字排版印字。
- **地理坐标系与投影**：
  - 原始地理数据统一采用 **WGS-84 经度纬度坐标系**（`EPSG:4326`），便于与卫星遥感影像及多源城市大数据（如火车站位置、名胜坐标）进行无缝叠加。
  - 为了保证绘图时真实的几何长度度量与比例尺，**在绘图前必须统一投影转换至 Web 墨卡托投影坐标系**（`EPSG:3857`），此时坐标单位为“米”。
  - 坐标投影映射辅助方法：
    ```python
    from shapely.geometry import Point
    import geopandas as gpd

    def get_xy(lon, lat):
        p = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(epsg=3857)
        return p.iloc[0].x, p.iloc[0].y
    ```

---

## 3. 绘图引擎核心架构

绘图系统划分为明确的三层流水线架构（Pipeline）：

```mermaid
graph TD
    A["数据源 GeoJSON / DuckDB"] --> B["Matplotlib 空间地图绘制 (draw_spatial_map)"]
    B -->|"动态加载子模块"| C["图纸特定子模块 (tools/drawings/dr_XXX.py)"]
    C -->|"输出要素色彩 / 线型与图例项"| B
    B -->|"输出 17.05x13.69 英寸主图"| D["Pillow A3 框架拼装 (process_a3_layout)"]
    D -->|"集成风玫瑰 / 动态比例尺 / 图例渲染 / 图签文字"| E["输出最终 A3 封装图纸 (static/atlas/)"]
```

### 3.1 层次一：空间底图绘制（Matplotlib）
位于 `tools/draw_scope_map.py` 中的 `draw_spatial_map` 函数：
1. **载入基础底图要素**：统一加载规划范围红线（`Boundary_Scope`）、水系（`water`）、道路网（`road_clipped`）、铁路线（`rail_clipped`）和建筑轮廓（`buildings`）。
2. **计算视口范围**：获取研究范围的外包矩形，按高度方向外扩 $1.55$ 倍、长宽比 $1.2454$ 计算视口宽度 `view_w` 和高度 `view_h`，设置 X/Y 轴范围以保证图面居中且纵横比为 `equal`（等比例）。
3. **导入子模块执行专项绘制**：
   根据传入的 `drawing_type`，映射到对应的图纸模块 `tools/drawings/dr_XXX.py`：
   ```python
   # 动态加载子图纸配置模块
   module = get_drawing_module(drawing_type)
   if module and hasattr(module, "draw_map"):
       module.draw_map(ax, roads, buildings, water, rails, key_plots, landuse, boundary, cx, cy, view_w, view_h, get_xy, font_prop)
   ```
4. **标注关键地标**：在主图要素之上统一叠加如“伪满皇宫博物院”等地标的定位点与白色描边文字。
5. **保存临时主图**：将绘制好的主绘图区存为临时图片，返回 `view_w` 用于后续比例尺计算。

### 3.2 层次二：图纸子模块配置（Declarative Sub-Modules）
每个放置于 `tools/drawings/` 下的子模块（例如 `dr_048.py`）必须为声明式配置，并输出以下标准接口：
- `draw_map(ax, ...)`：操纵 matplotlib 轴对象，根据业务规则过滤要素并上色（如通过 `np.select` 对不同风貌、更新方式的建筑填充不同色值）。
- `legend_items = [(label, style), ...]`：图例项声明列表。`label` 为显示文字，`style` 为样式标识键名。
- `description_lines = [line1, line2, line3]`：默认的设计说明与核心指标。

### 3.3 层次三：图纸拼装与标准封装（Pillow）
位于 `tools/draw_scope_map.py` 中的 `process_a3_layout` 函数：
1. **加载 A3 背景底板**：打开 `static/a3_layout_preview_full.png` 作为 A3 拼装画布（包含了精美的灰色边框与空白网格）。
2. **粘贴主图要素**：将 Matplotlib 渲染的临时主图缩放为 `(1705, 1369)` 像素，覆盖到画布 `(183, 289)` 处。
3. **重绘右上角指北针**：在 `(1891, 292, 2309, 605)` 区域贴入风玫瑰图元（示范库默认使用 `assets/长春市风玫瑰.png`，跨城市扩展时应按当前项目配置动态替换）。
4. **动态绘制矢量比例尺**：
   - 根据主图的真实地理宽度 `view_w` 计算 $1$ 像素代表的实际米数：`m_per_px = view_w / 1705`。
   - 动态计算 $500$ 米对应的像素宽度：`scale_bar_px = int(round(500 / m_per_px))`。
   - 在图面右侧下方通过 `draw.line` 绘制带两端竖线刻度的比例尺长条，并标上“0”与“500m”字样。
   - 计算真实比例尺数值（如“比例尺 1:3000”），居中显示在比例尺上方。
5. **矢量渲染图例卡片**：
   - 擦除图例栏原背景。在 `(1891, 608, 2309, 1390)` 范围内，循环遍历 `legend_items`。
   - 根据 `style` 键值调用 Pillow 对应的几何绘制指令（详细参数见第四节）。
   - 在色块或线型右侧 `(1965, y)` 对齐写入图例标签文字，垂直间距根据图例项数动态调整。
6. **填充规划说明卡**：在左下角卡片中自动换行绘制 3 条规划说明，提供优雅的前景色与行高。
7. **填充右下角图签信息**：利用 `ImageFont` 自动计算尺寸，写入项目信息、学校班级、姓名、学号等。
8. **精确剪裁**：裁剪画布的 `(100, 260, 2340, 1844)` 核心区域，输出标准的 `(2240, 1584)` 比例图纸。

---

## 4. 图例样式库标准清单 (Legend Style Library)

为保障多张图纸的图例规范一致，系统建立了一个全局图例样式库。在 `tools/draw_scope_map.py` 的图例循环中，所有样式标识必须严格遵守以下配色与线宽规范：

### 4.1 边框与范围类图例
- **`rect_red_border`（规划研究范围）**：
  - 图标：空心矩形，红色粗边框
  - 参数：`fill=(255, 255, 255)`, `outline=(255, 59, 48)`, `width=3`
- **`rect_orange_border`（重点更新地块/红线）**：
  - 图标：淡橙填充，橙色细边框
  - 参数：`fill=(255, 245, 230)`, `outline=(255, 149, 0)`, `width=2`

### 4.2 城市底色与环境要素类图例
- **`rect_water`（城市水系）**：
  - 图标：无边框水蓝色填充矩形
  - 参数：`fill=(208, 230, 247)`
- **`rect_road`（城市道路）**：
  - 图标：无边框淡灰色填充矩形
  - 参数：`fill=(229, 229, 234)`
- **`rect_building`（现状建筑底座）**：
  - 图标：灰白色填充，深灰超细边框
  - 参数：`fill=(255, 255, 255)`, `outline=(229, 229, 231)`, `width=1`
- **`rect_building_light`（现状普通建筑）**：
  - 图标：淡灰蓝填充，淡灰色边框
  - 参数：`fill=(241, 245, 249)`, `outline=(226, 232, 240)`, `width=1`
- **`rect_building_outline`（现状建筑轮廓）**：
  - 图标：空心矩形，灰色细边框
  - 参数：`fill=(255, 255, 255)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_sat_base`（卫星底图图例）**：
  - 图标：灰蓝色填充，深灰色边框
  - 参数：`fill=(148, 163, 184)`, `outline=(100, 116, 139)`, `width=1`

### 4.3 道路交通线型类图例
- **`line_rail`（现状铁路线）**：
  - 图标：黑色双间断轨线线段
  - 绘制：三段黑色实线相间，中间留白
- **`line_proposed_road`（规划建议道路/步行街）**：
  - 图标：红色虚线段
  - 参数：`fill=(225, 29, 72)`, `width=2`, 配合循环绘制白色间隔块以实现虚线效果。
- **`line_primary_road`（现状城市主干路）**：
  - 图标：红色实线段
  - 参数：`fill=(225, 29, 72)`, `width=3`
- **`line_secondary_road`（现状城市次干路）**：
  - 图标：橙色实线段
  - 参数：`fill=(217, 119, 6)`, `width=2`
- **`line_tertiary_road`（现状城市支路）**：
  - 图标：灰色实线段
  - 参数：`fill=(148, 163, 184)`, `width=1`
- **`line_primary_road_blue`（主干路蓝色方案）**：
  - 图标：深蓝色粗线段
  - 参数：`fill=(59, 130, 246)`, `width=3`
- **`line_secondary_road_blue`（次干路蓝色方案）**：
  - 图标：中蓝色中粗线段
  - 参数：`fill=(96, 165, 250)`, `width=2`
- **`line_tertiary_road_blue`（支路蓝色方案）**：
  - 图标：浅蓝色细线段
  - 参数：`fill=(147, 197, 253)`, `width=1`

### 4.4 绿地与景观类图例
- **`rect_green`（现状公园绿地）**：
  - 图标：淡绿色填充，绿色边框
  - 参数：`fill=(167, 243, 208)`, `outline=(4, 120, 87)`, `width=1`
- **`rect_green_planned`（规划新增绿地/广场）**：
  - 图标：亮绿色填充，深绿色细边框
  - 参数：`fill=(16, 185, 129)`, `outline=(4, 120, 87)`, `width=1`

### 4.5 更新策略、风貌与高度控制类图例
- **`rect_style_hist`（历史保护核心/历史风貌）**：
  - 图标：古铜金填充，暗灰细边框（代表保留修缮区要素）
  - 参数：`fill=(180, 83, 9)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_style_park`（公建及附属风貌）**：
  - 图标：青绿色填充，暗灰细边框
  - 参数：`fill=(15, 118, 110)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_style_norm`（普通住宅/现代风貌）**：
  - 图标：淡灰色填充，暗灰细边框
  - 参数：`fill=(226, 232, 240)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_heritage`（历史/工业遗产建筑）**：
  - 图标：琥珀色填充，古铜金色细边框
  - 参数：`fill=(217, 119, 6)`, `outline=(180, 83, 9)`, `width=1`
- **`rect_purple_fill`（重点更新地块-拆改建）**：
  - 图标：紫罗兰色填充，深紫色边框
  - 参数：`fill=(168, 85, 247)`, `outline=(126, 34, 206)`, `width=1`
- **`rect_style_orange`（整治提升区）**：
  - 图标：橙黄色填充，暗灰细边框
  - 参数：`fill=(245, 158, 11)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_style_blue`（功能置换区）**：
  - 图标：天蓝色填充，暗灰细边框
  - 参数：`fill=(59, 130, 246)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_style_green`（微更新修补区）**：
  - 图标：翠绿色填充，暗灰细边框
  - 参数：`fill=(16, 185, 129)`, `outline=(71, 85, 105)`, `width=1`
- **`rect_h1` 至 `rect_h5`（建筑高度现状分区）**：
  - 用于现状高度直观图，从低层到高层呈黄色到暗红色深浅过渡。
  - `rect_h1`：`fill=(253, 230, 138)`, `outline=(71, 85, 105)` (黄，1-3层)
  - `rect_h2`：`fill=(249, 115, 22)`, `outline=(71, 85, 105)` (橙，4-7层)
  - `rect_h3`：`fill=(239, 68, 68)`, `outline=(71, 85, 105)` (红，8-14层)
  - `rect_h4`：`fill=(185, 28, 28)`, `outline=(71, 85, 105)` (深红，15-20层)
  - `rect_h5`：`fill=(127, 29, 29)`, `outline=(71, 85, 105)` (褐红，21层以上)

---

## 5. 开发扩展步骤 (Extensibility Specification)

若要向系统新增一张图纸要素（例如添加“慢行系统规划图” `DR-053`），开发人员应遵循以下标准步骤：

1. **新建子模块**：
   在 `tools/drawings/` 下创建新文件 `dr_slow_traffic.py`，实现标准的 `draw_map` 函数，并在其中定义 `legend_items` 与 `description_lines`。
2. **注册图纸映射**：
   在 `tools/draw_scope_map.py` 的顶部配置字典 `MAP_TYPE_TO_MODULE` 中添加新记录：
   ```python
   "慢行系统规划图": "dr_slow_traffic",
   ```
3. **补充图例（若有新样式）**：
   若该图纸引入了未实现的图例样式，需在 `tools/draw_scope_map.py` 的 `process_a3_layout` 图例循环分支中，为该 `style` 补充定义 Pillow 的绘制色值与线宽。
4. **加入编译清单**：
   在 `tools/generate_atlas_sheets.py` 内部的 `gis_drawings` 数组中添加对应的元组：
   ```python
   ("慢行系统规划图", "DR-053_慢行系统规划图.png", "DR-053"),
   ```
5. **桌面端 UI 与后端接口注册展示**：
   在 `desktop/backend/routers/delivery_skills.py` 与 `desktop/frontend/src/features/delivery/` 对应图册导出列表中同步注册新图纸，使桌面用户可在 **「06 导则与交付 → 图册导出」** 直接预览与导出。
6. **命令行按需验证编译**：
   在控制台运行以下命令验证绘制与图签封装无报错：
   ```powershell
   python tools/generate_atlas_sheets.py DR-053
   ```
