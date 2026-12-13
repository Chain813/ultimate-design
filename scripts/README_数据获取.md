# 辅助脚本与数据预处理目录说明（`scripts/README_数据获取.md`）

> 本目录提供 **UltimateDESIGN (`v7.3.0+`)** 的开发环境一键初始化、毕业设计目录骨架生成、文档断链校验、跨城市 GIS 坐标纠偏与裁切、脱敏学生版分发打包等命令行脚本。  
> 提示：绝大多数日常城市建库（16 城预设、OSM 拉取、自有 GeoJSON/SHP 导入、政策 PDF 解析、本地街景挂载）均已直接内置在软件界面 **「01 基地建库」** 中，无需手写命令；本目录脚本主要供**自定义大范围 GIS 预处理**、**毕业设计脚手架生成**与**开源维护**使用。

---

## 一、常用研发、教学与维护脚本

| 脚本 | 用途说明 | 推荐命令 |
| :--- | :--- | :--- |
| `scripts/setup_dev.ps1` | Windows 开发环境体检与一键准备（检测 Python 3.13 / Node 24 / pnpm 11 与依赖） | `powershell -ExecutionPolicy Bypass -File scripts/setup_dev.ps1` |
| `scripts/generate_thesis_scaffold.py` | 一键生成标准 5 级毕业设计成果目录、A3 图册清单与 6 章节 Word 说明书骨架 | `python scripts/generate_thesis_scaffold.py --city 南京市 --site 老门东历史地段 --out-dir output/my_thesis` |
| `scripts/check_docs_links.py` | 全仓 Markdown 相对路径断链扫描与个人绝对路径防泄露检测 | `python scripts/check_docs_links.py` |
| `scripts/package_skeleton.py` | 构建脱敏教学/学生源码分发包（自动剔除 `.env`、个人隐私与超大原始数据） | `python scripts/package_skeleton.py --student --out-dir release/student_skeleton` |
| `scripts/export_demo_outputs.py` | 导出脱敏后的离线演示快照 `demo_outputs.json` | `python scripts/export_demo_outputs.py` |
| `scripts/run_portable.bat` | 便携式本地环境启动辅助批处理 | `scripts\run_portable.bat` |
| `scripts/legacy/start_streamlit.bat` | **冻结态历史入口**：早期 Streamlit 原型留档（日常请使用根目录 `start.bat` 启动 v7.3 桌面端） | — |

---

## 二、跨城市 GIS 坐标转换与裁切脚本

在把外部地图或全市级大数据导入 **「01 基地建库」** 之前，可使用以下脚本完成清洗（详细规范见 [实务数据准备与坐标标准化流程](../docs/practitioner/DATA_PREPARATION_WORKFLOW.md)）：

| 脚本 | 用途说明 |
| :--- | :--- |
| `scripts/convert_gcj02_to_wgs84.py` | 将高德/腾讯 **GCJ-02（火星坐标）** GeoJSON / CSV 批量纠偏转换为标准 **WGS-84 (`EPSG:4326`)** |
| `scripts/clip_city_data.py` | 将全市级或省级大体积矢量（如 EULUC-China、全市建筑/路网）按研究区红线 `Boundary_Scope.geojson` 裁切至合理体积 |
| `scripts/verify_clipped.py` | 校验裁切后各图层的坐标系、要素数量与边界一致性 |
| `scripts/optimize_data.py` | 优化并预生成 GeoParquet 缓存以加速冷启动 |
| `scripts/export_high_precision_gis.py` | 导出高精度配准矢量图层供外部 GIS/CAD 复核 |

---

## 三、多源调研数据补充与离线批处理脚本

> **合规提醒**：涉及第三方在线接口（POI、房产/评论等）时，请务必遵守平台服务条款与《数据安全法》，使用个人合规密钥（BYOK），且**严禁将原始抓取的第三方受限数据提交至公开 Git 仓库**（详见 [DATA_SOURCES.md](../docs/handover/DATA_SOURCES.md)）。

| 脚本 | 用途说明 |
| :--- | :--- |
| `scripts/fetch_expanded_poi.py` / `fetch_supplementary_data.py` | 按研究区范围补充 POI 与配套基础设施样本（需配置自有密钥或使用 OSM 公开接口） |
| `scripts/fetch_real_estate_data.py` / `fetch_social_sentiment.py` | 调研阶段采集脱敏地价参考与公众情感评价样本（仅供学术研究参考） |
| `scripts/render_white_model.py` | 命令行离线渲染目标地块三维白模底图 |
| `scripts/run_drawing_export.py` / `rename_atlas_sheets.py` | 命令行触发专题图批量导出与图幅重命名 |
| `scripts/run_real_negotiation.py` / `generate_negotiation_infographic.py` / `generate_negotiation_replay.py` | 命令行批跑多主体博弈与生成协商信息图/回放素材 |
| `scripts/generate_report.py` / `enhance_report.py` / `rebuild_all.py` | 命令行离线生成/润色评估报告与全管线重算 |
