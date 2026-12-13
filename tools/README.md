# 工具脚本目录说明（`tools/README.md`）

> 本目录存放 **UltimateDESIGN (`v7.2.1+`)** 的桌面端编译打包、轻量化热更新构建、安全扫描、环境体检、数据质检以及 A3 规划专题自动制图引擎。  
> 返回 [文档中心](../docs/README.md) · [维护者发版 SOP](../docs/handover/MAINTAINER_HANDOVER.md)

---

## 一、核心工程、打包与质量门禁脚本

| 脚本 | 核心用途 | 常用运行命令 |
| :--- | :--- | :--- |
| `tools/build_desktop_release.py` | Windows 桌面端零遗漏编译与 NSIS 安装器打包器（聚合前端、文档平台、核心示范库与嵌入式运行环境） | `python tools/build_desktop_release.py --target dir`（或 `--target nsis`） |
| `tools/build_hot_bundle.py` | 轻量化热更新构建器：打包数 MB `UltimateDESIGN-hot-*.zip` 并生成带 SHA-256 的 `hot-update-manifest.json`（可选 `--include-intro`） | `python tools/build_hot_bundle.py --bundle-version 7.2.1+hot.2 --repo Chain813/urban-planning-system` |
| `tools/secret_scan.py` | 隐私与凭据安全扫描门禁：检测 API Key、个人绝对路径、敏感残留文件 | `python tools/secret_scan.py --strict-handover` |
| `tools/startup_smoke.py` | 启动与核心后端模块导入冒烟测试 | `python tools/startup_smoke.py` |
| `tools/check_env.py` | 检查 Python 版本、DuckDB Spatial、GeoPandas、`rustworkx` 等核心依赖就绪度 | `python tools/check_env.py` |
| `tools/data_quality_check.py` | 校验核心 GIS 矢量坐标系、空几何与业务 CSV 完整性 | `python tools/data_quality_check.py` |
| `tools/rebuild_rag.py` | 依据公开法规源文件重建 `data/rag_knowledge.json` 索引切片（日常业务中该文件只读） | `python tools/rebuild_rag.py` |

---

## 二、A3 规划专题自动制图引擎（`tools/drawings/`）

遵循 [`SKILLS.md`](../SKILLS.md) Part 1 的 **单图单文件模块化规范**（详细技术约定见 [code_drawing_skill.md](../docs/skills/code_drawing_skill.md)）：

| 脚本 / 目录 | 核心用途 |
| :--- | :--- |
| `tools/draw_scope_map.py` | 空间专题图主绘图框架：统一加载投影底图、动态加载 `tools/drawings/dr_*.py` 并使用 Pillow 拼装 `2240×1584` A3 标准图签、比例尺、图例与风玫瑰 |
| `tools/drawings/` | 49 个独立专题子图模块（`dr_003.py` 至 `dr_158.py`、`dr_parcel_detail.py`），每个文件声明 `draw_map()`、`legend_items` 与 `description_lines` |
| `tools/generate_atlas_sheets.py` | 批量生成全套 A3 规划分析图册并同步至成果目录 |
| `tools/generate_atlas_ppt.py` | 将批量渲染的专题图纸自动组装为汇报 PPT 演示文稿 |
| `tools/export_a1_editable_psd_package.py` | 导出可用于后期精排的分层 A1 展板素材包 |
| `tools/generate_all_diagrams.py` / `generate_technical_route.py` / `generate_workflow_flowchart.py` | 生成技术路线图、工作流框图、指标统计图表与板块分析图 |
| `tools/add_real_wind_rose.py` / `generate_building_shadows.py` / `generate_parcel_control_tables.py` | 叠加风玫瑰、阴影分析与地块控制指标表 |

---

## 三、GIS 预处理、街景与多媒体辅助工具

| 脚本 / 目录 | 核心用途 |
| :--- | :--- |
| `tools/process_site_data.py` | 示范片区矢量与指标数据批处理 |
| `tools/clip_buildings.py` / `prepare_landuse.py` / `fill_missing_landuse.py` / `sync_building_landuse.py` | 建筑裁切、用地属性补全与建筑-用地空间挂接 |
| `tools/compress_geojson.py` | 压缩精简 GeoJSON 几何精度以减小前端传输体积 |
| `tools/get_streetview.py` | 基于个人 BYOK 百度地图 AK 的命令行街景抽样抓取脚本（严禁分发原始街景图像） |
| `tools/video_generator/` | 历史演示视频生成与预览辅助脚本（`generate_video.py`、`preview.py`） |
| `tools/codegraph_tool.py` | 仓库模块依赖结构分析辅助工具 |
| `tools/archive/` | 早期内部草稿加载器归档（仅保留兼容） |
