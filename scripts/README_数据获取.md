# scripts 使用说明

[文档中心](../docs/README.md) · [新建工程](../docs/handover/NEW_SITE_TUTORIAL.md) · [维护工具](../tools/README.md)

日常建库从「基地建库 → 导入」开始。这里的脚本还包含为长春案例编写的批处理工具，其中一部分会直接改写文件，路径也未必跟随桌面工作台当前工程。以下命令均从仓库根目录执行。

## 将资料交给工作台

保留下载包的来源、许可、区域、原始说明与哈希。导入前核实坐标和覆盖范围，提取能确认的快照日期。没有日期时记录未知。运行后按[工程资料清单](../docs/handover/DATA_SOURCES.md)核实要素数和图层来源，再让智能体做分批调查。

## 环境、文档和教学

| 脚本 | 实际作用 | 注意事项 |
| --- | --- | --- |
| [setup_dev.ps1](setup_dev.ps1) | 准备 Python 3.13、依赖、空间扩展和配置模板，需要时构建前端 | Electron 依赖另装。参数见[启动指南](../docs/handover/GETTING_STARTED.md) |
| [check_docs_links.py](check_docs_links.py) | 检查指定 Markdown 文档的相对路径和个人目录 | 只检查本地目标是否存在，忽略代码块与外部 URL |
| [generate_thesis_scaffold.py](generate_thesis_scaffold.py) | 创建五个分类目录、图册目录、DOCX 骨架和整理说明 | 可能覆盖同名文件。参阅[字段说明](../docs/handover/THESIS_GUIDE.md) |

```powershell
.\.venv\Scripts\python.exe scripts/check_docs_links.py
.\.venv\Scripts\python.exe scripts/generate_thesis_scaffold.py --city 南京市 --site 老门东 --out-dir output/thesis_trial
```

## 数据处理与采集

- [convert_gcj02_to_wgs84.py](convert_gcj02_to_wgs84.py) 的主程序会备份并**原地转换** `Key_Plots_District.json` 和 `Boundary_Scope.geojson`，之后读取 POI 表辅助核对。输入已经是 WGS-84 时不要再转换。它没有通用的 CSV 批量转换命令。
- [clip_city_data.py](clip_city_data.py)、[verify_clipped.py](verify_clipped.py) 和 [export_high_precision_gis.py](export_high_precision_gis.py) 用于专题裁切、检查与导出。先核对源目录、研究范围和目标文件，尤其注意脚本内的固定路径。
- [optimize_data.py](optimize_data.py) 处理表格转 Parquet、面积和统计预计算。桌面工程的图层缓存由[空间引擎](../src/core/spatial_engine_v2.py)管理。
- [fetch_expanded_poi.py](fetch_expanded_poi.py)、[fetch_supplementary_data.py](fetch_supplementary_data.py)、[fetch_real_estate_data.py](fetch_real_estate_data.py) 与 [fetch_social_sentiment.py](fetch_social_sentiment.py) 是专题采集脚本。使用前核对数据提供方授权、凭据、请求范围、浏览器依赖和输出位置。区分采集值、样例与估算值。

实际导入字段、坐标和街景目录结构见[数据准备](../docs/practitioner/DATA_PREPARATION_WORKFLOW.md)。敏感工程请先阅读[网络与存储说明](../docs/handover/DATA_SOURCES.md)。

## 图纸、报告和汇报素材

| 用途 | 入口 |
| --- | --- |
| 白模与专题图 | [render_white_model.py](render_white_model.py)、[run_drawing_export.py](run_drawing_export.py)、[rename_atlas_sheets.py](rename_atlas_sheets.py) |
| 协商与汇报 | [run_real_negotiation.py](run_real_negotiation.py)、[generate_negotiation_infographic.py](generate_negotiation_infographic.py)、[generate_negotiation_replay.py](generate_negotiation_replay.py)、[generate_video_data.py](generate_video_data.py) |
| 报告与批处理 | [generate_report.py](generate_report.py)、[enhance_report.py](enhance_report.py)、[rebuild_all.py](rebuild_all.py) |

部分脚本会调用模型、读取工作区现有素材或重写图件。先用副本检查小样，授权和费用由实际调用的服务决定。

## 源码包与历史入口

[package_skeleton.py](package_skeleton.py) 默认生成 `ultimate_design_skeleton.zip`，大文件可能以占位信息代替。`--student` 模式使用单独的白名单和大小限制。**目标必须在仓库之外，脚本会清空已有目录中除 `.git` 之外的内容。** 请使用专门的新目录，避免指向现有项目。检查交付副本的依赖、原生内核、数据、媒体和说明文件。

[legacy/start_streamlit.bat](legacy/start_streamlit.bat) 保留早期网页入口。[run_portable.bat](run_portable.bat) 依赖名为 `gis_ai` 的 Conda 环境及旧文件布局。当前桌面启动使用根目录 [start.bat](../start.bat)。
