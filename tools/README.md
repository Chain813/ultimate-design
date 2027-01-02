# tools 维护工具

[文档中心](../docs/README.md) · [脚本与数据处理](../scripts/README_数据获取.md) · [发布手册](../docs/handover/MAINTAINER_HANDOVER.md)

从仓库根目录运行。示例使用当前项目的 Python 3.13 虚拟环境。批量处理、修复和打包工具可能覆盖产物，先核对脚本内的输入和输出路径。

## 工具目录与发布检查

在仓库根目录执行 `python -m tools.agent_tool_catalog` 比较桌面注册表与[工具目录](../docs/HARNESS_MODULES.md)。有意变更时追加 `--write` 更新标记之间的表格，再审查风险分组。`verify_release_assets.py` 为仅同步发布附件的流程核对文件名与摘要。目录检查、摘要比对和最终交付扫描分别执行。

## 诊断

```powershell
.\.venv\Scripts\python.exe tools/check_env.py
.\.venv\Scripts\python.exe tools/startup_smoke.py
.\.venv\Scripts\python.exe tools/data_quality_check.py
.\.venv\Scripts\python.exe tools/secret_scan.py --strict-handover
```

| 工具 | 能确认什么 | 还要检查什么 |
| --- | --- | --- |
| [check_env.py](check_env.py) | Python、核心依赖和关键文件 | Electron、WebGL 和外部服务需单独测试 |
| [startup_smoke.py](startup_smoke.py) | 桌面启动器、FastAPI Sidecar 主应用、核心路由与 Harness Agent 循环可编译 | 桌面服务需另查 `/api/v1/system/health` 并打开工作台 |
| [data_quality_check.py](data_quality_check.py) | 样例表格字段、空间文件统计、抽样问题与地块 POI 覆盖 | 会写 `docs/STAGE2_DATA_QUALITY_REPORT.md`。即使退出码为零也可能有 B 级警告 |
| [secret_scan.py](secret_scan.py) | 指定类型和大小范围内的凭据特征，严格模式还检查文档与个人路径 | `--target` 可指向交付副本。需要另查截图、压缩包与二进制材料 |

## 空间数据与知识库

- [sync_china_gis_archive.py](sync_china_gis_archive.py) 批量处理省级 GIS 资料。显式设置 `--out`，核对网络与磁盘容量。`--extract` 还会解压资源。普通用户可在工作台按地区下载。
- [clip_buildings.py](clip_buildings.py)、[prepare_landuse.py](prepare_landuse.py)、[fill_missing_landuse.py](fill_missing_landuse.py) 与 [sync_building_landuse.py](sync_building_landuse.py) 用于样例图层整理。记录裁切和补值方法。
- [get_streetview.py](get_streetview.py) 与 [process_site_data.py](process_site_data.py) 服务于调查资料处理。先确认授权及本地配置。
- [rebuild_rag.py](rebuild_rag.py) 会写入共享 `data/rag_knowledge.json`。仅在单独维护资料库时对副本使用。新建、切换或清理项目都不需要执行它。

## 图册与展板

| 需求 | 入口 |
| --- | --- |
| 查某一张图的分派方式 | [draw_scope_map.py](draw_scope_map.py) 中的 `MAP_TYPE_TO_MODULE`、[drawings](drawings/) |
| 批量图册、封面或目录 | [generate_atlas_sheets.py](generate_atlas_sheets.py)、[generate_atlas_ppt.py](generate_atlas_ppt.py) |
| 分析图与专题图 | [generate_urban_analysis_board.py](generate_urban_analysis_board.py)、[render_analysis_single_sheets.py](render_analysis_single_sheets.py)、[generate_tech_drawings.py](generate_tech_drawings.py) |
| 展板与排版 | [generate_policy_board_content.py](generate_policy_board_content.py)、[generate_policy_a3_diagrams.py](generate_policy_a3_diagrams.py)、[export_a1_editable_psd_package.py](export_a1_editable_psd_package.py) |

上述工具与桌面「图册导出」采用不同入口。增加独立绘图模块后仍需核对桌面图号和实际取图逻辑，见[制图手册](../docs/skills/code_drawing_skill.md)。

## 构建与发布

- [build_desktop_release.py](build_desktop_release.py) 负责 Windows 目录版与 NSIS 安装器打包（支持 `--runtime-mode cas` 极速目录构建、`slim` 轻量化 NSIS 与 `bundled` 全离线合体模式）。
- [cas_pack.py](cas_pack.py) 将 `win-unpacked/` 切分为 4 个 Zstd-19 内容寻址分层（`electron`/`demo-data`/`native`/`app`），生成 `channel-stable.json` 与 `slot-manifest.json`，支持 `--reuse-live-layers` 零重压复用、增量同步北京 OSS、在线巡检（`--check-only`）及引用计数安全 GC。
- [runtime_pack.py](runtime_pack.py) 根据 `requirements.lock.txt` 与桌面排除清单生成确定性 `runtimeId`，负责精简桌面 Python 3.13 + DuckDB 空间算力运行时包（Zstd-19 `.tar.zst`）的多线程打包、线上巡检与 OSS 同步。
- [build_hot_bundle.py](build_hot_bundle.py) 负责兼容旧版外壳的轻量热更新 `UltimateDESIGN-HotUpdate-*.zip` 与版本清单。
- [sync_release_to_oss.py](sync_release_to_oss.py) 负责将发布产物并发分片同步至阿里云北京 OSS、回填 `installerSha256`、线上 `HEAD` 巡检并自动清理旧版本安装包。

外壳或运行时发版流程请查[发版手册](../docs/handover/MAINTAINER_HANDOVER.md)。
