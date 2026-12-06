# 数据来源、坐标系与合规说明 (Data Sources & Licensing)

本平台遵循「代码与数据解耦、隐私与版权隔离」原则。下表列出本项目涉及的所有数据类别、坐标系、分发方式与合规边界，供毕业设计撰写「数据来源」小节及二次分发审核时参照。

---

## 1. 四层数据分发边界

| 分发层级 | 路径 | 体积 | 坐标系 | 来源与说明 | 是否随仓 / 随包 |
|---|---|---:|---|---|---|
| **① 核心示范矢量** | `data/gis/Boundary_Scope.geojson`<br/>`data/gis/Building_Footprints.geojson`<br/>`data/gis/Key_Plots_District.json`<br/>`data/gis/landuse_clipped.geojson`<br/>`data/gis/road_clipped.geojson`<br/>`data/gis/rail_clipped.geojson`<br/>`static/water.geojson` | ~52 MB | **WGS-84 (`EPSG:4326`)** | 长春伪满皇宫周边 170.2 ha 示范街区裁剪后核心矢量（110,289 栋建筑、1,062 条道路、1,026 个用地斑块） | ✅ 随仓库 & 安装包 |
| **① 预烘焙空间缓存与演示输出** | `data/projects/changchun_default/cache_geoparquet/*.parquet`<br/>`data/projects/changchun_default/demo_outputs.json` | 18.6 MB + 70 KB | WGS-84 | 由核心矢量预转换的 GeoParquet 列式缓存（实现 <1s 冷启动）及脱敏离线演示输出 | ✅ 随仓库 & 安装包 |
| **① 业务指标与法定法规知识库** | `data/csv/*.csv`（19 份）<br/>`data/rag_knowledge.json`<br/>`data/policy_board_content.json` | ~1.5 MB | WGS-84 | 长春示范区统计指标样本（POI、交通、GVI、日照、房价/地价等）与国家/地方公开法规摘要库 | ✅ 随仓库 & 安装包 |
| **② 离线运行时与空间扩展** | 便携 Python 3.13 + `spatial.duckdb_extension` | ~450 MB（压缩后） | — | Python 官方/WinPython 3.13 及 DuckDB 官方 `spatial` 扩展（MIT） | ❌ 不进源码仓；✅ 内置 Windows 安装包 |
| **③ 公开规划与法规原始 PDF** | `docs/planning_materials/`（116 MB）<br/>`docs/regulations/`（18 MB） | ~134 MB | — | 政府公开总规、历史街区保护规划、国家标准（GB/T 50357、用地用海规范等） | ❌ 不进源码仓；✅ 另打**可选资料包**挂 Release |
| **④ 绝不分发的大数据与受限内容** | `data/raw/EULUC_China_20.gpkg`（3.0 GB）<br/>`data/gis/raw/road_network.json`（3.9 GB）<br/>`data/streetview/`（135 MB）<br/>`docs/essays/`（238 MB）<br/>`docs/academic/` | ~7.4 GB | 见下文 | 原始全国级公开数据、百度街景图片、知网学术论文 PDF、原作者个人开题材料 | ❌ 均不分发（详见下方合规与获取说明） |

---

## 2. 第三方数据来源与合规边界

### 2.1 OpenStreetMap (OSM) 路网、建筑与水系
- **获取方式**：软件内 Stage `00` 支持通过 Overpass API / Nominatim 在线拉取任意城市范围底图，也可自行前往 [Geofabrik](https://download.geofabrik.de/asia/china.html) 或 [BBBike](https://extract.bbbike.org/) 下载。
- **许可条款**：Open Database License (**ODbL 1.0**)。在毕业设计图面与论文中如使用 OSM 底图，请标注 `© OpenStreetMap contributors`。

### 2.2 EULUC-China 土地利用数据（未随仓分发）
- **来源**：清华大学宫鹏团队公开发布的中国基本城市土地利用制图数据集（*Essential Urban Land Use Categories in China*, Gong et al., *Science Bulletin*, 2020）。
- **获取方式**：学术用户可通过清华大学 STAR 平台公开渠道自行申请下载，再使用本仓库 `scripts/clip_city_data.py` 裁剪至你的研究范围。

### 2.3 百度地图 POI 与全景街景（BYOK 机制）
- **合规边界**：百度地图开放平台服务条款**禁止批量打包再分发原始街景图像与商业密钥**。因此本软件与安装包严格不内置街景照片和作者个人 AK。
- **合规用法**：
  1. 在软件设置页填入你个人在 [百度地图开放平台](https://lbsyun.baidu.com/) 申请的服务端 AK，仅面向个人毕业设计研究范围按需采集；
  2. 或在实地调研时用手机/全景相机自行拍摄街景，通过「挂载本地街景目录」直接接入平台完成 GVI/SVF 分析。
- **坐标说明**：国内地图服务（百度 BD-09 / 高德 GCJ-02）与国际 WGS-84 存在加密偏移。仓库提供了 `scripts/convert_gcj02_to_wgs84.py` 与 `src/utils/geo_transform.py`，所有入库矢量一律统一至 **WGS-84 (`EPSG:4326`)**，导出 CAD/面积核算时按研究区所在 UTM 带自动投影（米制）。

### 2.4 国家与地方政策法规知识库 (`data/rag_knowledge.json`)
- **来源**：住房和城乡建设部发布的国家标准（《历史文化名城保护规划标准》GB/T 50357-2018、《城市居住区规划设计标准》GB 50180-2018、《国土空间调查、规划、用途管制用地用海分类指南》等）及地方公开保护条例。
- **使用说明**：`data/rag_knowledge.json` 属于公开规范的结构化检索切片，系统在任何工程切换中均对其进行**只读保护**；你可在 Stage `03` 上传自己城市的上位规划文本叠加至自定义 RAG 索引。

### 2.5 学术参考文献（未随仓分发 PDF）
- 20 篇相关学位/期刊论文原文受知网/期刊版权保护，不随仓库分发，完整题录清单见 [REFERENCES.md](./REFERENCES.md)。
