# 数据来源、坐标系与合规说明（Data Sources & Licensing）

> 本平台遵循 **「代码与数据解耦、隐私与版权隔离、凭据本地 BYOK」** 原则。下表梳理了 **UltimateDESIGN (`v7.3.0+`)** 涉及的所有数据层级、坐标系规范、分发边界与云端 API 隐私须知，供高校同学撰写毕业设计「数据来源」章节、规划从业人员进行合规审核与开源二次分发时参照。

---

## 一、四层数据分发边界

| 分发层级 | 路径 | 体积 | 坐标系 | 来源与说明 | 是否随仓 / 随包 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **① 核心示范矢量** | `data/gis/Boundary_Scope.geojson`<br/>`data/gis/Building_Footprints.geojson`<br/>`data/gis/Key_Plots_District.json`<br/>`data/gis/landuse_clipped.geojson`<br/>`data/gis/road_clipped.geojson`<br/>`data/gis/rail_clipped.geojson`<br/>`static/water.geojson` | ~52 MB | **WGS-84 (`EPSG:4326`)** | 长春伪满皇宫周边 170.2 ha 示范街区裁剪后核心矢量（110,289 栋建筑、1,062 条道路、1,026 个用地斑块） | ✅ 随仓库 & 安装包 |
| **① 预烘焙空间缓存与演示输出** | `data/projects/changchun_default/cache_geoparquet/*.parquet`<br/>`data/projects/changchun_default/demo_outputs.json` | ~18.7 MB | WGS-84 | 由核心矢量预转换的 GeoParquet 列式缓存（实现快速冷启动）及脱敏离线演示输出 | ✅ 随仓库 & 安装包 |
| **① 业务指标与法定法规库** | `data/csv/*.csv`（19 份）<br/>`data/rag_knowledge.json`<br/>`data/policy_board_content.json` | ~1.5 MB | WGS-84 | 长春示范区统计指标样本（POI、交通、GVI、日照、房价/地价等）与国家/行业公开法规摘要库 | ✅ 随仓库 & 安装包 |
| **② 桌面运行时与开场媒体** | 便携 Python 3.13 + `spatial.duckdb_extension` + Electron 35 + 6 张 2K 画面与 10 段 120fps 转场视频（`app.asar.unpacked`） | ~550 MB（安装包总计） | — | Python / WinPython 3.13、DuckDB 官方 `spatial` 扩展（MIT）与平台原生 2K/1080p 演示媒体 | 媒体随仓；运行时仅打入 Windows NSIS 安装包 |
| **③ 公开规划与法规原始 PDF** | `docs/planning_materials/`<br/>`docs/regulations/` | ~134 MB | — | 政府公开总规、历史街区保护规划、国家标准原文 PDF | ❌ 不进源码仓；可另作可选资料包或自行官网获取 |
| **④ 绝不分发的大数据与受限内容** | `data/raw/EULUC_China_20.gpkg`（3.0 GB）<br/>`data/gis/raw/road_network.json`（3.9 GB）<br/>`data/streetview/`（135 MB）<br/>`docs/essays/`（238 MB）<br/>`docs/academic/` | ~7.4 GB | 见下文 | 原始全国级公开数据、百度街景图片、知网学术论文 PDF、个人开题材料 | ❌ 均不分发（详见下方合规与获取说明） |

---

## 二、第三方数据来源与合规边界

### 2.1 OpenStreetMap (OSM) 路网、建筑与水系（全国 34 省按需下载 + 3D 周边语境融合）
- **获取方式**：
  1. 软件内 **`01 基地建库 → 导入 → 全国地理底图下载中心`** 内置全国 **34 个省级行政区（含港澳台）** OSM Shapefile 双源下载器：默认优先直连 [Geofabrik](https://download.geofabrik.de/asia/china.html) 获取每日最新快照，断连时自动回退至独立纯数据仓库 [`Chain813/ultimate-design-gis-data`](https://github.com/Chain813/ultimate-design-gis-data) 的固定归档镜像（同时支持机房/网盘拷贝 `.shp.zip` 离线导入）。所有下载包均保留原始不可变目录并自动写入精确快照日期与年份元数据（`dataset_metadata.json`）。
  2. 支持将已下载的省级 OSM 裁切挂载为 **3D 地图周边语境底图（1 / 2 / 5 km）**：采用三域隔离与物化空间掩膜融合（红线内严格以用户精测数据为准且不污染基地容积率/密度指标，红线外由 OSM 补全城市肌理）。
- **许可条款**：Open Database License (**ODbL 1.0**)。在界面、数据仓库、图面与论文中如使用 OSM 底图，请规范标注 `© OpenStreetMap contributors`。

### 2.1.1 全国省 / 市 / 县三级行政区划（教学研究直拉与官方底图指引）
- **教学快速拉取**：软件内支持直接从阿里云 DataV.GeoAtlas 源站拉取 **2021 年版（审图号 GS(2020)4619，高德基线）** 省市县面状边界并自动按大陆加密区边界安全纠偏为 **WGS-84 (`EPSG:4326`)**（支持同时导出 GeoJSON 与 Shapefile），**本平台不公开打包再分发 DataV 数据**。
- **公开发表合规要求**：DataV 数据仅供高校教学与学习交流，且修改或坐标转换后的衍生图不自动继承原审图号。如需公开发表、出版或获取 **2024+ 最新 CGCS2000 官方行政区划**，请前往 [天地图行政区域可视化](https://cloudcenter.tianditu.gov.cn/administrativeDivision) 或 [自然资源部标准地图服务系统](https://bzdt.ch.mnr.gov.cn/) 下载并按规定履行送审程序。

### 2.1.2 3D 建筑基底与真实层高遥感提取（A1 + A2 + C 三引擎与 Rust 原生加速内核）
- **引擎 A1 — GlobalBuildingAtlas (Zhu et al., 2025, *ESSD*)**：
  - **来源与许可**：慕尼黑工业大学（TUM）朱晓香团队发表于 *Earth System Science Data (ESSD)* 的全球 LoD1 3D 建筑开源数据集（`CC BY-NC 4.0`），通过 [Source Cooperative](https://source.coop/tge-labs/globalbuildingatlas-lod1) GeoParquet 瓦片提供 HTTP Range 按需裁剪拉取。覆盖全国 34 省至所有地级市、县城与乡镇，包含独立建筑基底、卫星反演真实高度（RMSE 约 3 m）与不确定性方差。
  - **学术引用**：Zhu, X. X. et al. (2025). *GlobalBuildingAtlas: An Open Global and Complete Dataset of Building Polygons, Heights and LoD1 3D Models*. Earth System Science Data (ESSD).
- **引擎 A2 — 本地 62 城真实楼层建筑白模（严格离线使用）**：
  - **合规边界**：用户自备的 62 城建筑矢量压缩包（含真实整数 `Floor` 字段，约 2018–2020 基线）**仅限本机/院系内部教学研究离线按需解压转换至本地 GeoParquet 缓存，绝不上传至任何公开 GitHub Release 或对外再分发**。
- **引擎 C — 单张遥感/无人机正射影像 AI 提取与阴影层高反演**：
  - **基底分割**：支持预训练遥感 `SegFormer-B0`（Xie et al., *NeurIPS* 2021，`mipedro1/segformer-buildings-segmentation`，按需下载至用户目录并支持国内 `hf-mirror.com` 自动镜像）与纯离线形态学建筑指数 **MBI**（Huang & Zhang, 2011, *IEEE JSTARS*）。
  - **层高反演**：基于 NOAA 天文太阳高度角/方位角的阴影几何摄影测量（$H = L_{\text{shadow}} \cdot \tan\alpha$），并可选叠加 GlobalBuildingAtlas 2025 高度先验校准遮挡/无阴影建筑。
  - **可选 Rust 原生加速内核（`native/rs_building_kernel`）**：纯 `std` 零外部依赖编译为 `168 KB` C-ABI 动态库（`rs_building_kernel.dll`），多线程加速 MBI、Moore 边界矢量化与批量阴影射线扫描；缺失 DLL 时自动无缝回退至纯 Python/SciPy 实现，完全兼容轻量热更新。

### 2.2 EULUC-China 土地利用数据（未随仓分发）
- **来源**：清华大学宫鹏团队公开发布的中国基本城市土地利用制图数据集（*Essential Urban Land Use Categories in China*, Gong et al., *Science Bulletin*, 2020）。
- **获取方式**：学术用户可通过清华大学 STAR 平台公开渠道申请下载，再使用本仓库 `scripts/clip_city_data.py` 裁剪至你的研究范围。

### 2.3 百度地图 POI 与全景街景（BYOK 机制）
- **合规边界**：百度地图开放平台服务条款**禁止批量打包再分发原始街景图像与商业密钥**。因此本软件与安装包严格不内置任何街景照片和作者个人 AK。
- **合规用法**：
  1. 在 `Ctrl + ,` 填入个人向 [百度地图开放平台](https://lbsyun.baidu.com/) 申请的服务端 AK，仅面向个人研究范围按需采集；
  2. 或在实地踏勘时自行拍摄街景，在 **`01 基地建库 → 文档与街景`** 挂载本地照片目录直接接入分析与 AI 生图。
- **坐标统一规范**：国内地图服务（百度 BD-09 / 高德 GCJ-02）与国际 WGS-84 存在加密偏移，规划院测绘底图常为 CGCS2000 投影坐标。仓库提供 `scripts/convert_gcj02_to_wgs84.py` 与 `src/utils/geo_transform.py`，所有入库矢量一律统一至 **WGS-84 (`EPSG:4326`)**，面积核算与 CAD 导出按研究区所在 UTM 分带自动投影（米制）。详见 [**实务数据准备与坐标标准化流程**](../practitioner/DATA_PREPARATION_WORKFLOW.md)。

### 2.4 国家与行业政策法规知识库（`data/rag_knowledge.json`）
- **来源**：住房和城乡建设部与自然资源部公开发布的国家标准（GB 50137-2011、GB/T 50357-2018、GB 50180-2018、CJJ 83-2016、JGJ 37-2016 及 2023 年《国土空间调查、规划、用途管制用地用海分类指南》等）与地方公开保护条例摘要。
- **只读保护**：`data/rag_knowledge.json` 在任何建库、切换与重置项目中均为**跨项目永久只读共享资产**；用户在「01 基地建库 → 文档与街景」上传的地方上位规划文本仅以项目级增量方式索引。

### 2.5 学术参考文献（未随仓分发 PDF）
- **19 篇**相关学位/期刊论文原文受知网/期刊版权保护，不随仓库分发，完整题录清单与国家标准列表见 [**REFERENCES.md**](REFERENCES.md)。

### 2.6 云端对话模型与 AI 生图通道的数据隐私边界
- 当你在 `Ctrl + ,` 中启用了 **DeepSeek / 通义千问 / Google AI Studio / UrbanDraw** 等公网 API 时，发送给模型的提示词、指标摘要以及你在「05 地段生形」中主动上传或勾选的白模/参考图片会通过 HTTPS 传输至对应服务商用于本次推理；
- **涉密与未公开规划项目合规红线**：若处理涉密测绘底图、未公开征拆数据或涉密政府文件，**请务必关闭公网 API，全程使用本地/内网 Ollama 与本地 Stable Diffusion WebUI / 离线模式**（详见 [从业人员实务指南](../practitioner/PRACTITIONER_GUIDE.md) 与 [SECURITY.md](../../SECURITY.md)）。
