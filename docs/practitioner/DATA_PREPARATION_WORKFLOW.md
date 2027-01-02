# 导入前的数据检查

[文档中心](../README.md) · [空白工程练习](../handover/NEW_SITE_TUTORIAL.md) · [数据与存储](../handover/DATA_SOURCES.md)

建议保留只读原件和一份清洗副本。为每层记下文件版本、坐标系、时间、字段含义、单位、要素数和使用条件。下面按[工作台的导入选项](../../desktop/frontend/src/features/site/useSurveyWorkspace.tsx)和[实际入库函数](../../src/core/spatial_engine_v2.py)列出字段。

## 进场资料分三项验收

1. 核对提供方、采集时间、授权和红线确认人。底图只有年份时保留原精度。
2. 检查坐标、几何和记录数。A级几何记录仍要抽检位置、用途和时效。
3. 高度按原始字段、层数换算、缺省估高分别统计。记录未纳入求解的对象，临界建筑优先补测。只读调查后再批准替换工程图层。

## 矢量数据

| 目标 | 几何 | 建议保留的字段 |
| --- | --- | --- |
| `boundary` 研究范围 | Polygon / MultiPolygon | 范围名称和来源另存记录，保留完整面 |
| `plots` 重点地块 | Polygon / MultiPolygon | `OBJECTID` 用于地块编号，`name` 用于显示。缺失时可能按行生成 |
| `buildings` 建筑 | Polygon / MultiPolygon | `height_m` 或 `height` 用米，`floor`、`levels` 或 `building:levels` 用层数 |
| `landuse` 现状用地 | Polygon / MultiPolygon | `type`、`lu_type` 或 `landuse`，另附分类对照表 |
| `roads` 道路 | LineString / MultiLineString | 道路名称、`type` 或 `road_type`。检查断点、重复线、立交与平交 |

- GeoJSON、带空间几何的 JSON、SHP（含 CGCS2000 `EPSG:4490`/三度带与 Xi'an 80 `EPSG:4610` 自动投影识别）、KML/KMZ、GPKG 和 DXF 的可读性取决于本机 GDAL 驱动与图层内容（二进制 `.dwg` 须先在 AutoCAD 中另存为 `.dxf` 再导入）。多层文件先导出目标层。SHP 上传建议将同名 `.shp`、`.shx`、`.dbf`、`.prj` 及可选 `.cpg` 一起压成 ZIP，每包只放一个目标图层。
- 普通 CAD 线框可能没有地理参考或闭合面。先核实单位和控制点，做配准、分层和转面，再导入对应图层。给文件指定坐标系不能恢复未知的平移和旋转。
- 矢量导入会通过 GeoPandas 转到 `EPSG:4326`。手动填写的源 CRS 会覆盖文件声明。不要用目标 CRS 代替实际源 CRS。对投影坐标要确认带号和中央经线。对加偏坐标先查明来源，避免重复处理。
- 无效几何、空几何、错误几何类型或越界坐标会阻止入库。修复后复查总面积、孔洞和多部件。经纬度值在范围内也可能存在偏移，至少用两处相距较远的已知地物对照。

建筑字段缺失时，当前读取器可用每层 3.2 米估算，完全缺少层数和高度时会采用 2 层、6.4 米。将这些建筑标为估计值，保留实测高度与推演高度两份记录。

## 点位 CSV 与 Excel（`.xlsx`）

建议保存为 UTF-8 CSV（或使用工作台提供的中文表头 `.xlsx` 模板导入 POI），含首行表头，使用 WGS-84 十进制度（`.xlsx` POI 导入支持中文表头与常见坐标纠偏选项）。表格有独立读取逻辑，矢量导入框的源 CRS 不会转换表格坐标。

| 目标 | 推荐表头 | 复核重点 |
| --- | --- | --- |
| POI | `lng,lat,name,type,address` | 重复名称、同址多店、数据时间 |
| 交通 | `lng,lat,name,type,volume,congestion` | 时段、方向、流量单位和指标定义 |
| 街景指标 | `ID,lng,lat,GVI,SVF,building,Enclosure,Clutter` | 点号、影像时间、比例量纲和方向 |

POI 也识别 `lon`、`longitude` 与 `latitude`。其他两类建议用 `lng,lat`。新城市的 GVI 表请自带坐标，避免与示范点号表意外关联。

## 街景和文本

在「项目资料」挂载包含点位子目录的父目录。下面是一个点的文件结构。

```text
streetview/
  Point_001/
    coordinates.json
    heading_0.jpg
    heading_90.jpg
    heading_180.jpg
    heading_270.jpg
```

`coordinates.json` 的示例为 `{"lat":43.9,"lon":125.34}`。四个方向依次为北、东、南、西。未按标准命名的图片可能按文件名顺序填入空位。挂载后检查方向、坐标和点号。界面上的街景指标还可能来自仓库 CSV，须验证来源。

PDF、DOCX、Markdown 等文本导入后，选一条包含数字、否定词和适用范围的条款逐字对照。扫描页、跨页表格与图中的标注应回原件检查。

## 交给下一位使用者前

记录每层入库前后的数量、过滤原因与检查人。更换道路会使已有句法结果失效，更新图层之后还应重新检查融合地块、锁定目标和下游报告。批量脚本可能直接改写仓库数据，运行前阅读[脚本说明](../../scripts/README_数据获取.md)。
