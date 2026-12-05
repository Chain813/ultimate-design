# 通用 Python 代码技术制图与排版拼装设计手册 (Generic Technical Map Drawing & Layout Composition Skill Manual)

本手册总结并规范了在**任何地理空间数据可视化或技术图册生成项目**中，使用 Python 代码实现“数据底图渲染 -> 标准版式/图签自动拼装 -> 图册导出”全流程自动化的通用设计模式（Design Patterns）与最佳实践。

---

## 1. 核心技术架构 (Architectural Pattern)

标准的通用代码制图系统应采用**解耦的三层架构**，以保障在新增图纸、更换底图、或修改版面规范时无需重写核心逻辑。

```
                    ┌────────────────────────┐
                    │ 1. 空间数据与配置定义  │
                    │   (GeoJSON / CSV / Config)│
                    └───────────┬────────────┘
                                │
                                ▼
                    ┌────────────────────────┐
                    │ 2. 空间制图层 (Plotting)│
                    │   (GeoPandas + Matplotlib)
                    └───────────┬────────────┘
                                │ (生成无边框高分辨率临时底图)
                                ▼
                    ┌────────────────────────┐
                    │ 3. 版式组装层 (Pillow) │
                    │   (PIL Canvas + Vector Details)
                    └───────────┬────────────┘
                                │
                                ▼
                        [ 最终高清 A3/A4 图纸 ]
```

---

## 2. 空间数据与投影规范

### 2.1 坐标系统一与对齐
1. **输入坐标系规范**：所有源地理矢量数据统一使用经纬度地理坐标系（如 `WGS-84` 或 `CGCS2000`, 常用 EPSG 代号 `EPSG:4326`），便于存储与多源合并。
2. **绘图投影规范**：在绘图前，必须统一转换至**投影坐标系**，以米为单位。
   - 全球或跨区域项目：推荐使用 Web 墨卡托投影（`EPSG:3857`）。
   - 中小尺度精细规划/工程项目：推荐使用当地对应的 UTM 投影带（如 `UTM Zone 51N`）或 3度分带的高斯克吕格投影，以保证几何面积与长度的绝对真实度。

### 2.2 比例尺比例与外包框自适应
- **自适应视口**：读取地理要素的外包边界（Bounding Box: `xmin, ymin, xmax, ymax`）。
- **长宽比锁死**：若拼装版面中主绘图区的长宽比为 $R$（如 A3 常用 $1705/1369 \approx 1.245$），需调整视口边界：
  $$\text{Width} = xmax - xmin,\quad \text{Height} = ymax - ymin$$
  - 若 $\text{Width}/\text{Height} < R$：外扩宽度 $\text{Width} = \text{Height} \times R$，重新居中。
  - 若 $\text{Width}/\text{Height} > R$：外扩高度 $\text{Height} = \text{Width} / R$，重新居中。

---

## 3. 空间绘图层规范 (Matplotlib Plotting)

在这一层，Matplotlib 仅作为一个“无边界地理要素渲染器”，输出纯净的主图。

### 3.1 核心配置原则
- **关闭所有图表多余装饰**：主图严禁带有任何坐标轴、刻度线、框线和轴背景色。
  ```python
  fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=dpi)
  ax.axis("off")
  fig.patch.set_visible(False)
  ax.patch.set_visible(False)
  ```
- **设置填充范围与纵横比**：
  ```python
  ax.set_aspect("equal", adjustable="box")
  ax.set_xlim(xmin, xmax)
  ax.set_ylim(ymin, ymax)
  plt.subplots_adjust(top=1, bottom=0, right=1, left=0, hspace=0, wspace=0)
  ```
- **矢量画法样式配置**：
  - **面状图层（水系、绿地）**：使用 `zorder` 决定遮挡关系。水系层在底层，建筑层在顶层。
  - **线状图层（道路、轨道）**：注意道路等级的线宽与层级，并定义合适的边缘线（Outline）效果以模拟路缘石。
  - **点状图层（地标、文字）**：文字应添加外描边（Path Effects），以防在深色底图下无法识别。

---

## 4. 版式组装层规范 (Pillow Composer)

Pillow 扮演“桌面排版软件”的角色，负责将主图粘贴到标准模板上，并用数学方法精确计算并绘制周边规范图例、比例尺与图签。

### 4.1 比例尺动态数学映射机制
这是从代码自动换算物理比例尺的核心逻辑：
```python
# 1. 计算当前视口的实际地理宽度 (单位: 米)
world_width_meters = xmax - xmin

# 2. 获取主绘图区在 Pillow 画布上的像素宽度 (px)
canvas_map_width_px = 1705

# 3. 计算 1 像素对应的实际米数
meters_per_pixel = world_width_meters / canvas_map_width_px

# 4. 根据实际米数自适应选择一个合适的整数标尺数值 (例如: 100m, 500m, 1000m)
scale_target_meters = 500  # 可根据 meters_per_pixel * 100 自动进位选择

# 5. 计算该物理长度在画布上对应的像素宽度
scale_bar_width_px = int(round(scale_target_meters / meters_per_pixel))

# 6. 绘图：在画布指定坐标上，利用 ImageDraw 绘制对应像素宽度的比例尺线段与文字
```

### 4.2 矢量图例自动渲染系统
为了避免静态图片图例与地图要素脱节，图例应由代码根据每个样式声明动态绘制。
- **列表驱动**：图纸定义 `legend_items = [("主干路", "line_primary"), ("公共水系", "rect_water")]`。
- **符号绘制器（Symbol Renderers）**：
  - **面状图例 (`rect_` 开头)**：绘制 `(w, h)` 的矩形色块。支持设置 `fill`（填充）、`outline`（边框）与 `width`（边框宽）。
  - **线状图例 (`line_` 开头)**：绘制穿过中心水平线的线段。支持设置线宽、颜色、虚线模式。
  - **混合图例**：根据图纸的特定需求重写符号绘制器（如点状符号、带描边的图标）。
- **坐标递增**：图例起点坐标 $(X_0, Y_0)$，每画完一项，Y 坐标自增 $Spacing$。

### 4.3 高精度的中文排版换行逻辑
在绘制规划设计说明等段落性文字时，Pillow 默认不支持自动换行。需封装中文折行机制：
```python
def wrap_text_by_width(text, max_char_count_per_line=30):
    lines = []
    current_line = ""
    for char in text:
        current_line += char
        # 可进一步结合字体尺寸精确计算像素宽，此处以字符数简化说明
        if len(current_line) >= max_char_count_per_line:
            lines.append(current_line)
            current_line = ""
    if current_line:
        lines.append(current_line)
    return lines
```

---

## 5. 解耦与可扩展性设计模式 (Registry Pattern)

为了保持代码的可维护性，应实施**注册表模式**，隔离主调度逻辑与具体的绘图配置。

1. **配置注册表**：定义主图纸配置索引，例如用 Python 字典映射绘图指令与子模块：
   ```python
   DRAWING_REGISTRY = {
       "001": "cover",
       "010": "landuse_map",
       "020": "road_network",
   }
   ```
2. **动态反射导入**：核心引擎不需要修改，当传入代号时动态查找对应的 `draw` 函数并反射执行。
3. **参数上下文传递 (Context Object)**：所有的中间状态参数（如 `ax, boundary, get_xy, font`）统一封装进一个上下文对象中传递给子绘图函数，以防 API 接口发生变化导致所有图纸子模块都要修改。

---

## 6. 工程化与性能优化规范

- **并行生成 (Concurrency)**：大量图纸生成时为 CPU 密集型任务（Matplotlib 渲染非常消耗 CPU 周期）。必须在最外层使用进程池（`multiprocessing.Pool`）进行并行处理。
- **中文字体缓存隔离**：Matplotlib 在某些环境下（如 Windows / Linux 容器）寻找系统内置中文字体时常因 font cache 损坏而崩溃。推荐在项目中直接放置 `.ttf` 格式字体文件，并显式指定其路径：
  ```python
  from matplotlib.font_manager import FontProperties
  font_prop = FontProperties(fname="assets/fonts/Inter-Regular.ttf")
  ```
- **临时文件安全性**：拼装底图时，应将 Matplotlib 输出的中间图片放入 `tempfile`，并在 Pillow 合成完成后显式销毁，防止硬盘堆积大量废图。
