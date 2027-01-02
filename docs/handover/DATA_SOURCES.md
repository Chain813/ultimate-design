# 数据从哪里来，保存在哪里

[文档中心](../README.md) · [导入字段](../practitioner/DATA_PREPARATION_WORKFLOW.md) · [安全说明](../../SECURITY.md)

## 交给智能体前先登记来源

按图层记录提供者、原始范围、授权、坐标系、资料年份、快照日期和导入时间。OSM 的 `data_year` 与 `snapshot_date` 分开保存。只有年份就只引用年份，未识别日期就写未知。下载时间不能代替数据时间。旧缓存的日期要回到原包核验。几何质检等级只适用于受检项目，不能证明资料精度或现状相符。

## 长春案例的统计口径

[工程模板](../../config/project.example.yaml)将研究范围标为长春市宽城区伪满皇宫周边历史街区，面积字段为 [170.2 公顷](../../data/meta/boundary_area.json)。不要把工程范围、选中地块面积、整份建筑底图覆盖范围混用。

| 数据层 | 仓库文件 | 本次检查的记录数 |
| --- | --- | --- |
| 建筑原件 | [Building_Footprints.geojson](../../data/gis/Building_Footprints.geojson) | 110,289 个 GeoJSON 要素 |
| 建筑缓存 | [buildings.parquet](../../data/projects/changchun_default/cache_geoparquet/buildings.parquet) | 109,905 行 |
| 研究范围与重点地块 | [GIS 原件](../../data/gis/) | 1 个范围、5 个地块 |
| 道路与句法 | [项目缓存](../../data/projects/changchun_default/cache_geoparquet/) | 道路 1,062 行、句法 1,062 行 |
| 兴趣点 | [POI 表](../../data/csv/Changchun_POI_Real.csv)与缓存 | 表格 384 行、缓存 382 行 |

这些数字用来核对仓库快照。[数据检查工具](../../tools/data_quality_check.py)还会报告样例要素缺少稳定标识等问题，使用前请检查生成的质检报告。原件、缓存、画面中可见的对象和按红线裁切后的统计可各不相同。研究区内建筑数需要指定数据版本、相交或中心点判定、去重方法后重新计算。平台不预置离线 AI 示例文本或假效果图，所有 AI 推演与生图成果均须实时连接云端模型或本地模型生成。

## 分省 Shapefile 从哪里下载

在「基地建库 → 全国地理底图下载中心 → 34 省 OSM」选择地区和下载源。[自动模式](../../src/engines/china_gis_catalog.py)先从 [Geofabrik](https://download.geofabrik.de/) 下载最新的 `.shp.zip`，失败后再尝试 [UltimateDESIGN 独立数据仓库的归档](https://github.com/Chain813/ultimate-design-gis-data/releases)。也可以指定其中一个来源，或导入已有的本地压缩包。独立数据仓库的 GitHub Releases 仅作为校园网波动时的低频教学回退与可复现研究归档，不应用于商业 CDN 热链或高频批量抓取。

需要复现实验时，记录地区、发布标签、包内 `README` 的快照日期和文件哈希。用同一版 Release 的 `SHA256SUMS.txt` 核对归档包。实时源可能已经更新。下载中心的行政区划和 3D 建筑另有来源，使用前分别核对许可。

分省 OSM 数据由 [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) 提供，按 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) 与 [DbCL 1.0](https://opendatacommons.org/licenses/dbcl/1-0/) 独立分发。再分发时保留原始声明，在数据包和配套文档中附上署名及许可全文或链接。公开使用衍生数据库时，按许可履行相同方式共享和提供数据的义务。主项目的 `CC BY-NC 4.0` 非商业使用限制不适用于这些 OSM 数据（遵循 ODbL 第 4.7 条）。详见[数据仓库许可](https://github.com/Chain813/ultimate-design-gis-data/blob/main/LICENSE)。

### 中国《测绘法》与《地图管理条例》制图合规边界

OpenStreetMap 分省矢量数据（坐标系 `EPSG:4326 / WGS-84`）仅面向高校课程设计、空间句法、局部城市肌理分析与教学建模，**不构成经国家主管部门审定的中国标准行政区划地图**。凡用于公开发表论文、正式出版物、公开竞赛展板、公网地图发布或正式汇报，且图面呈现中国国界线、省界、港澳台地区或南海诸岛等标准地理要素的，**必须替换为经审定并带审图号的标准底图**，并按《中华人民共和国测绘法》与《地图管理条例》规定履行送审手续：

- [自然资源部标准地图服务系统](https://bzdt.ch.mnr.gov.cn/)
- [国家地理信息公共服务平台（天地图）行政区划下载](https://cloudcenter.tianditu.gov.cn/administrativeDivision)（2024+ CGCS2000 带审图号）

## 在哪里找文件

| 内容 | 源码默认目录 | 设置 `UD_USER_DATA_DIR` 后 |
| --- | --- | --- |
| 工程数据库、原件与缓存 | `data/projects/<项目ID>/` | `<用户数据根>/projects/<项目ID>/` |
| 下载的 GIS 资料 | `data/gis_downloads/` | `<用户数据根>/gis_downloads/` |
| 自采街景默认目录 | `data/streetview/` | `<用户数据根>/streetview/` |
| 图纸、报告和图像 | `output/` | `<用户数据根>/output/` |

打包版通常使用 Electron 用户数据目录下的 `workspace`，具体以[桌面启动逻辑](../../desktop/electron/main.cjs)和[路径函数](../../src/config/paths.py)为准。外部挂载的目录和用户另选的下载位置要单独保存。

- 工程中可有 `workspace.duckdb`、`cache_geoparquet/` 和 `raw/`。退出程序后备份整个工程目录及对应输出，另存外部输入、数据清单和版本号。只备份图片无法还原阶段记录。
- `output/deliverables/` 及其工程子目录保存交付物。地段生形使用 `output/aigc/`。独立画室使用 `output/nano_banana/` 下的 `sessions.json`、`uploads/`、`outputs/`，不要把切换工程当成清除画室历史。
- [共享检索资料](../../data/rag_knowledge.json)用于查找候选依据。项目切换、删除和进度重置应保留它。提取的规划文本、法规检索结果和规范原文分别归档。
- `~/.ultimatedesign/config.json` 是本机用户配置，可含明文密钥与图签信息。`.env`、个人配置和设备授权文件不要随工程分发。

## 哪些操作可能联网

| 操作 | 可能发送或取得的内容 |
| --- | --- |
| 地名定位与在线地图 | 自定义建库未匹配预设时可能向 Nominatim 查询地名。地图瓦片服务可收到所请求的区域 |
| OSM、行政区划和建筑数据 | 地区、范围、资源包与下载请求。数据目录、镜像和本地已有文件决定实际可用性 |
| 百度街景 | 请求坐标、方向和服务凭据。已有照片可选择挂载本地目录 |
| 云端文字、图像与视频 | 可能包含提示词、项目上下文、参考图、白模或媒体。按所选服务处理 |
| UrbanDraw 与桌面更新 | 浏览器授权、会话、余额和订单请求，或向更新源查询清单和下载包 |

导出地图和截图后，检查图面或图注是否保留了[适用的署名和许可信息](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines)。公开发布前，核对地图内容和适用的审核要求。对第三方数据、照片、地图、文献和模型输出，逐项记录提供方、获取日期、适用范围及可否再分发。项目[许可](../../LICENSE)中的免费版条款和付费服务条款分别适用。

每次提交前，抽查截图中的账号、路径、标注和坐标，检查 DOCX 作者属性与图片元数据，并确认外发范围。
