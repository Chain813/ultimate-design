# 更新日志 (Changelog)

本项目核心版本变更记录于此。v6.5.0 及更早历史日志已归档至 [docs/history/CHANGELOG_ARCHIVE.md](./docs/history/CHANGELOG_ARCHIVE.md)。

## [7.3.0] - 2026-12-13
### 全国 34 省 GIS 底图中心、遥感 3D 建筑提取与 Rust 内核、独立 Nano Banana 画室
* **全国 34 省 GIS 数据中心、B2+ 三域 3D OSM 遮罩融合与 C2 O(N) 空间句法 (`china_gis_catalog.py` / `osm_context_fusion.py` / `syntax_solver.py` / `gis_catalog.py`)**：
  * 新增全国 34 省级行政区 OSM 底图与行政区划边界目录及断点续传下载中心（对接 `Chain813/ultimate-design-gis-data`），支持省域批量下载、本地压缩包导入与 Shapefile 质检。
  * 实现 B2+ 三域 DuckDB Spatial 3D OSM 遮罩融合架构：严格隔离用户权威业务表（Domain 1）与省域派生 OSM 环境层（Domain 2），一次性物化渲染/拓扑融合表（Domain 3），支持红线外 1–8 km 缓冲裁剪、过渡带外扩与平移微调，且不污染基地定量指标核算。
  * 升级 C2 O(N)-RAM 精确多半径空间句法求解器（`R400m` / `R800m` / 全局 `Rn` 与 `Choice`），支持自定义计算范围与缓冲区，并新增跨源路网互最优拓扑拼接。
* **遥感 3D 建筑基底与高度提取套件及纯 std Rust 原生内核 (`gba_buildings.py` / `city62_buildings.py` / `rs_imagery_extractor.py` / `native/rs_building_kernel/`)**：
  * 构建三引擎建筑提取流水线（`building_extract.py`）：支持 **GlobalBuildingAtlas 2025** 云原生 HTTP Range GeoParquet 按需抽取、**本地 62 城实测楼层压缩库**惰性转 Parquet 裁切导入，以及单景遥感/无人机正射影像提取（SegFormer-B0 / MBI 形态学建筑指数 + 阴影长度摄影测量 + 可选 GBA 2025 先验标定）。
  * 新增零外部依赖的纯标准库 Rust C-ABI 原生加速内核（`rs_building_kernel.dll`），加速 MBI、Moore 邻域轮廓追踪与阴影高程解算（较纯 Python/NumPy 实现提速 10–18×），并支持热更新补丁目录优先叠加加载。
* **独立 Nano Banana 画室 (`nano_banana.py` / `gemini_image_engine.py` / `gemini_video_engine.py` / `prompt_translator.py` / `features/nanoBanana/`)**：
  * 在左侧导航栏底部增设独立 **Nano Banana 画室**入口（快捷键 `Ctrl+7`），与 `05 地段生形` 解耦运行，支持多会话持久化、参考图/遮罩上传、GIS 白模视角截取及一键送入 Stage 10 卷帘对比。
  * 全面支持 **Nano Banana 3**（1K–8K 分辨率、硬遮罩局部重绘 Inpaint、RGBA 透明抠图、2K–8K 超分、分层 SVG 矢量生成、图层拆解与搜索增强）与 **Gemini Omni 1.2 Flash** 视频工作台（360p–4K、3–15s）。
  * 新增零预设模板的实时中译英提示词翻译引擎（优先复用已配置文本 LLM / Ollama，云端采用 `gemini-4-hydrogen` `LOW` 思考模式并自动回退 `gemini-3.5-flash-lite`，异常时不阻塞生成）。

## [v7.2.1] - 2026-12-12
### 120 fps 1.5s 片头流畅度重构、工作台延迟挂载、全平台文档重构与轻量化热更新
* **120 fps · 1.50s 光流插帧与片头零卡顿架构重构 (`DesertRingIntro` & `App.tsx` & `MapStageHost.tsx`)**：
  * 使用 OpenCV `DISOpticalFlow` 双向密集光流与高码率 H.264（Level 5.1，`-crf 16 -preset slow -g 24 -bf 2`）将全部 10 段 1080p 过渡视频重制为 **120 fps · 1.50s（180 帧）**，总体积反由 67.4 MB 压缩至 48.9 MB；实机 165 Hz 屏幕中位帧间隔由 `42.4 ms` 降至 `6.1 ms`，单页转场稳定约 `1.51s`。
  * 修复开场片头期间后台同步挂载 `WorkbenchShell` / `SpatialMap3D`（触发 `vendor-maplibre` `418.9 ms` 同步 Shader 编译阻塞与 `cartocdn` 6 秒字体请求）及 67 MB 全量 Blob 预取争抢的问题；改为片头退场后再挂载工作台，并按需懒加载三维地图。
  * 重构 2K 底图邻页预驻留叠放与静态磨砂胶囊，消除转场中途换图重新解码与 `backdrop-filter` 合成层抖动。
* **全平台说明文档与多角色教程体系重构 (`README.md`、`docs/`、`SKILLS.md`、`GuideHubSheet.tsx`)**：
  * 全面对齐 `v7.2.1+` 6 大工作室、对话式 AI 生图工坊与自动轻量热更新现状，统一对外主仓口径为 `Chain813/urban-planning-system`；新增全平台导航中心 `docs/README.md`、实事求是标注功能边界的 `docs/ROADMAP_AND_STATUS.md`、对话式生图专篇 `docs/handover/AIGC_STUDIO_GUIDE.md` 以及面向城镇规划从业人员的 `docs/practitioner/` 3 篇实务教程。
  * 重构 `SKILLS.md`（保留 Stage 16 `Part 0`–`Part 11` 解析结构），清理误放模板与废弃草稿，归档历史文档至 `docs/history/`，升级 `scripts/check_docs_links.py` 覆盖全仓活跃文档。
* **轻量级热更新引擎 (`hotUpdater.cjs` & `tools/build_hot_bundle.py`)**：
  * 新增零依赖安全热更新模块，支持启动自动后台检测与拉取、SHA-256 + CRC-32 校验、`zip-slip` 防护、连续 2 次启动失败自动回退及离线 `.zip` 本地导入；优先从 `%APPDATA%/UltimateDESIGN/hot-bundles` 叠加加载前端静态包与 Python 后端 `PYTHONPATH` 增量补丁（约 2–6 MB，无需重复下载完整安装包）。
* **三维画布与云端打包修复**：
  * 修复 Windows ANGLE D3D11 下 `SpatialMap3D` GVI `ColumnLayer` 与 `_shadow` 引起的 `CONTEXT_LOST_WEBGL` 上下文丢失及高度单位比例问题。
  * 修复 `.github/workflows/release.yml` PowerShell tag 预检报错、GeoParquet 预热方法名与 `pnpm 11` / Node 24 环境初始化，新增 `hot-*` / `*-hot`（约 45 秒）增量发布快速通道与打包端 Python/DuckDB 离线自检。

## [v7.2.0] - 2026-12-08
### 空间之门六页 2K 启动片头、全应用 Apple HIG 重构与对话式 AI 效果图工坊
* **六页原画 2K + 五段原版 1080p 硬件视频整页片头 (`DesertRingIntro`)**：
  * 全部 6 张 `2752×1536` 建筑空间原图原生直出（零 Canvas 重采样降质），搭配 5 段正向无损直拷贝 + 5 段反向 1080p 硬件 `<video>` 过渡视频，单次滚轮即可按 1.0× 自然节奏顺畅飞越至下一全屏页面，内置触控板惯性过滤与右下角 6 步悬浮玻璃胶囊导航。
  * 中间 4 张 2K 建筑空间页面化作独立的产品叙事次级展示页，分别引导进入 `基地建库 / 空间诊断`、`博弈共识 / 空间规划`、`地段生形 AI 生图工坊` 与 `导则与交付`，末页汇聚全部 6 个工作室快捷入口、`开始设计`、`实机分步教程` 与 `下次直接进入工作台` 开关。
* **全应用 Apple Design HIG 界面与文案重构**：
  * 全面重构 7 大工作台页面（项目概览、01 基地建库、02 空间诊断、03 博弈共识、04 空间规划、05 地段生形、06 导则交付）及顶栏、设置面板、项目库切换、命令面板与三维画布控件，统一浅色瓷面、Liquid Glass 浮层与单一系统蓝 `#0071E3` 主色。
  * 同步按 Apple Writing HIG 精修全部可见文案、空态提示、操作引导与实机分步高亮教程，并补全顶部备用帮助手册入口；全量审计零空按钮、零空事件、零未匹配 API。
* **网页对话框式 AI 生图工坊与多城市项目库**：
  * `05 地段生形` 升级为网页聊天对话框形态，支持锁定当前三维白模视角、对话式多轮生图与卷帘对比，并在设置面板提供清晰的生图 API 配置与中转校验入口。
  * 完善多城市独立项目库新建与无缝切换体验。

## [v7.1.0] - 2026-12-05
### 🎓 面向高校学弟学妹的毕业设计交接版 (urban-planning-system)
* **统一工程底座与环境**：统一 Python 3.13 与单一版本号管理 (`src/__version__.py`)；收敛依赖至 `pyproject.toml` + `requirements.lock.txt`；新增一键建环境脚本 `scripts/setup_dev.ps1` 与唯一源码启动入口 `start.bat`；旧 Streamlit 入口归档至 `scripts/legacy/start_streamlit.bat`。
* **全离线演示模式 & 本地 Ollama 零费用推理**：`src/engines/llm_engine.py` 引入 `LLMNotConfiguredError` 杜绝错误文案污染报告，并原生支持本地 Ollama（`127.0.0.1:11434`，零 API Key 直连，支持 `/v1/chat/completions` 与 `/api/chat`）；新增长春示范工程脱敏预置结果 `data/projects/changchun_default/demo_outputs.json`；前端 `AppShell.tsx` 增加离线演示横幅、DeepSeek/Ollama 服务商一键预设切换与密钥申请指引。
* **桌面后端彻底解耦 Streamlit (P6)**：下沉 `src/stages/stage12_guideline/sections.py`、`src/stages/stage16_skills/logic.py` 与 `src/engines/gis_raster.py`，清除核心引擎与工作流模块的顶层 `streamlit` 导入；`desktop/backend/main.py` 移除 Streamlit 日志补丁并注入 `UD_DESKTOP_MODE=1`（顺带修复桌面端 `is_demo_mode()` 误判）；新增子进程测试 `tests/desktop/test_backend_no_streamlit.py` 强制守护桌面后端零加载 `streamlit`。
* **源码模式零网运行 & 双城端到端实测 (P7)**：`SpatialEngineV2` 支持源码模式自动加载内置 DuckDB Spatial 扩展并补齐 `get_active_project_id()`；去重 70.8 MB 静态重复 GeoJSON，纳入 18.6 MB 预烘焙 GeoParquet 缓存；加强 `tools/secret_scan.py` 支持 JSON/TS/隐私路径严格门禁；新增南京老门东 + 成都猛追湾双城全流程端到端测试 `tests/desktop/test_two_city_studio_e2e.py`。
* **完整交接文档体系、毕设骨架工具与许可**：正式采用 **CC BY-NC 4.0** 学术许可 (`LICENSE`)，精简 `README.md`，新增 `docs/handover/` 12 份全流程教学、毕设、Ollama、延伸选题、数据合规与维护文档；新增通用毕设目录/A3 图册/Word 说明书骨架生成器 `scripts/generate_thesis_scaffold.py`；扩展 `scripts/package_skeleton.py --student` 支持一键导出干净学生仓 `urban-planning-system`。

## [v7.1.0-exp] - 2026-11-24
### 🎓 面向城乡规划专业学生分发的异地课程基地建库向导 & 三维地块自定义高度/参数化控规体块系统 (Experimental)

**诊断与解决学生分发五大卡点 + 自定义高度全链路闭环**
* **空间计算与参数化三维体块内核 (`src/core/spatial_engine_v2.py`)**：
  * 新增 DuckDB ACID 持久化表 `plot_massing_schemes` 与双向规划指标耦合求解器 `upsert_plot_massing`：支持「**定高推算容积率 (`height_driven`)**」与「**按目标 FAR 反算高度 (`far_driven`)**」双模实时联动计算，自动核算裙房/退台塔楼层数、计容总建面 `GFA` 及国标 GB50180 大寒日最小日照间距系数（随纬度自动分档 `1.0H` / `1.2H` / `1.5H` / `1.75H`）；
  * 新增 `generate_parametric_massing_geojson`：通过 Shapely 沿红线内缩生成退界裙房（`podium`）、缩比退台塔楼（`tower`，预生成全地块几何实现 0ms 滑块实时拔高）及法定限高包络盒（`envelope`）；新增四档全区一键天际线预设 `batch_apply_height_preset`（`heritage_stepped` / `human_scale` / `tod_intensive` / `reset_existing`）；
  * 新增交互式地图绘地引擎 `create_custom_plot` / `delete_custom_plot`（WGS-84 闭合校验与 `plots.parquet` 实时持久化）；
  * 修复异地学生建库默认污染隐患：`create_project(..., clone_default=False, bbox=...)` 彻底不再混入长春 11 万栋建筑底座，且支持基于任意城市 `bbox` 自动初始化研究红线与 `2×2` 可编辑网格示范地块，同时严格保护 `data/rag_knowledge.json` 零改动；新增 `get_project_viewport()` 自动适配不同城市的相机视野与太阳物理纬度。
* **后端多城教学基地库与 2.5D DXF 直出 (`desktop/backend/routers/` & `src/utils/vector_exporter.py` & `src/config/user_settings.py`)**：
  * `desktop/backend/routers/site_assets.py` 内置 **16 个全国高校城乡规划高频教学更新基地预设库**（京沪穗宁汉津蓉渝杭苏哈厦青长等）与 `GET /api/v1/assets/studio-presets`，修复 `POST /ingest/osm` 仅传城市名时静默回退长春经纬度的历史缺陷（支持预设模糊命中 + Nominatim 动态边界解析）；
  * `desktop/backend/routers/diagnosis.py` 扩展 `/fused-plots` 返回 `viewport`/`boundary_geojson`/`massing`，新增 `/plots/massing`、`PUT /plots/{plot_id}/massing`、`POST /plots/massing/preset`、`POST /plots/draw`、`DELETE /plots/{plot_id}` 五大接口，锁定地块参数变动实时回写下游 Stage 04/05/07 总线；
  * `src/config/user_settings.py` 与 `desktop/backend/routers/system.py` / `delivery_skills.py` 新增本机私密保存的「学生姓名 / 学号 / 院校院系 / 课程名称」课程图签配置（不入 Git），自动注入 Stage 13 A3 图框与 Word 报告封面；切换工程自动同步 `custom_site_context`；
  * `src/utils/vector_exporter.py` 与 Stage 13 `export-dxf` 升级支持输出 AutoCAD DXF 组码 `39`（三维拉伸厚度 Height）与 `H / FAR` 标签，直接拉入 CAD / SketchUp / Rhino 形成 2.5D/3D 体块。
* **前端三维控规交互面板、地图手绘建块与学生建库向导 (`desktop/frontend/src/`)**：
  * 重构 `SpatialMap3D.tsx`：移除固定 `6/16/22m` 拔高硬编码，接入本地 `liveHeightMap` 实现拖动高度/密度/退界/FAR 滑块时的 **WebGL2 0 延迟双层体块拔高、按国标 GB50137 用地分类着色、红色超限高警示包络盒、大寒日照时相及跨城 `fitBounds` 自动飞抵**；新增左上角「✏️ 绘地建块」左键点选多边形画地块工具与右上角参数化调节器；
  * 升级 `AppShell.tsx`、`HomeView.tsx`、`Workbench02View.tsx`、`Workbench01View.tsx`：新建工程升级为「16 城高校课程基地纯净建库向导」，Stage 08「总体城市设计」嵌入 3D 天际线实时沙盘。
* **专项自动化测试与全量回归验证 (`tests/desktop/test_student_custom_massing.py`)**：
  * 新增 3 项端到端测试（纯净异地建库零串库、手绘地块+双向耦合求解+天际线预设、16 城检索+学生图签+DXF 组码 `39` 三维导出），全量测试扩充至 **385 项 100% PASSED**；同步重编译更新本地免安装桌面可执行程序 `release/win-unpacked/UltimateDESIGN.exe`。

## [v7.0.0] - 2026-11-22
### 🖥️ 本地原生专业桌面工作站与 DuckDB Spatial / rustworkx 高性能空间计算融合重构 (v7.0 Native Desktop Studio & High-Performance Spatial Engine)

**四层本地原生桌面架构全面落地 (4-Layer Native Desktop Workstation Architecture)**
* **Layer 1 · Electron 独立桌面可执行程序与前瞻性双体分离编译流水线 (`desktop/electron/` & `tools/build_desktop_release.py`)**：
  * 新增 `desktop/electron/main.cjs`、`preload.cjs`、`package.json`、4× 超采样抗锯齿纯白底多分辨率 Windows 专属图标 `desktop/electron/build/icon.ico`（16–256px）及统一发布编译器 `tools/build_desktop_release.py`（同时保留原 Streamlit 入口 `启动_UltimateDESIGN.bat` 并存）；
  * 通过 **`electron-builder`** 正式编译生成 **PE32+ 原生 GUI 可执行程序 `release/win-unpacked/UltimateDESIGN.exe`**（`SUBSYSTEM:WINDOWS`，零 CMD 黑框、内嵌专属图标与版本元数据、单实例锁、原生中文 Windows 菜单栏、自定义 `.udproj` 文件关联）、**标准 Windows 安装向导 `release/UltimateDESIGN-Setup-7.0.0-x64.exe`** 与根目录一键快捷入口 `UltimateDESIGN.lnk`；
  * 前端产物整体打入二进制 `resources/app.asar` 并通过 Electron 特权本地协议 **`app://ultimatedesign/`** 实现 0ms 秒开（彻底脱离浏览器 URL 形态）；内置「跟随显示器原生高刷（120/144/240Hz）」与「**解除 VSync 帧率封顶（无上限满帧）**」双模切换开关及 3D 视口实时 FPS HUD；
  * 建立面向未来的**三级 Sidecar 发现与数据解耦架构**：优先加载 Nuitka C 独立编译二进制 `ud-sidecar.exe`（`--compile-sidecar nuitka` 预留企业闭源交付）→ 嵌入式隔离运行时 → 便携 `WinPython`，支持独立副屏自动识别弹出 `sc-datav` 全屏驾驶舱窗口；
* **Layer 2 · React 19 + MapLibre GL / Deck.GL + ECharts 5 专业规划前端 (`desktop/frontend/`)**：构建 Apple HIG Light 浅色高对比桌面框架 `AppShell.tsx`（固定磨砂顶栏、首页与三大工作台导航、17 阶段 `00`–`16` 完成度速达矩阵、DuckDB 多工程切换器、右侧全局混合 RAG SSE AI 副驾抽屉、左下角后台异步任务队列托盘 `JobTray`）与统一 3D 空间引擎 `SpatialMap3D.tsx`（MapLibre GL + Deck.GL `MapboxOverlay` 交错 WebGL2 渲染、11 图层开关、GPU `SunLight` 0–24h 实时日照阴影模拟、离线纯矢量底图自动兜底、3D 地块拾取与右侧雷达/MPI 面板双向联动）；全量实现 `HomeView.tsx`、`Workbench01View.tsx`、`Workbench02View.tsx`、`Workbench03View.tsx` 与 `DatavPopoutView.tsx`，100% 覆盖全部 17 个标准化规划阶段；
* **Layer 3 · FastAPI 本地异步 Sidecar 服务 (`desktop/backend/`)**：新增 `desktop/backend/main.py`、`deps.py`、`job_manager.py` 及 7 大领域路由（`system.py`、`site_assets.py`、`diagnosis.py`、`strategy_plan.py`、`detail_aigc.py`、`delivery_skills.py`、`copilot.py`），提供 ORJSON 高速序列化、SSE 流式推流（AI 空间诊断、三主体三轮博弈、全局 RAG 副驾、公众听证会模拟）、本地动态 MVT `.pbf` 矢量瓦片服务、零拷贝二进制 `Float32Array` 缓冲流，以及后台异步作业线程池（Word 报告编译、AutoCAD 2000 DXF 导出、A3 图册拼装、SD ControlNet 生图、OSM 抓取）；
* **Layer 4 · DuckDB Spatial + rustworkx 空间计算与多源融合内核 (`src/core/`)**：
  * 新增 `src/core/runtime_adapter.py` 双模运行时适配层，对 `src/engines/`、`src/config/`、`src/workflow/`、`src/utils/` 等 16 个模块完成无损解耦，使既有 29 个 Python 领域引擎在 Streamlit 与 FastAPI Sidecar 双环境下 100% 兼容复用；
  * 新增 `src/core/spatial_engine_v2.py`：引入 `DuckDB >= 1.4` + `spatial` 扩展构建 ACID 多工程隔离工作库（`data/projects/<project_id>/workspace.duckdb` + `cache_geoparquet/`），非破坏性挂载 110,289 栋建筑与 19 份多源统计表，通过向量化 C++ SIMD SQL 一键生成 `fused_plots` 18 维真实地块融合宽表，并原生支持 `ST_TileEnvelope` + `ST_AsMVTGeom` + `ST_AsMVT` 动态矢量瓦片生成；在新建、切换或删除工程时严格遵守 `SKILLS.md` Part 9 **永久保护 `data/rag_knowledge.json` 法规库只读不重置**；
  * 引入 Rust 并行图算法引擎 **`rustworkx`**，彻底打破旧版 300 路段截断限制与孤立段 `100000.0` 异常值，毫秒级完成全路网 1,062+ 路段的多半径 DepthMapX 拓扑整合度（`R400m` / `R800m` / 全局 `R_n`）及真实最短路 Brandes 介数穿行度（`Choice`）计算；
* **GitHub Actions CI 全绿修复 (`lint` / `test` / `smoke` 3/3 全通过) 与双轨里程碑 Release 流水线升级**：
  * 修复 `tests/config/test_config_validation.py` 中 `load_global_config` 临时配置测试未在 `finally` 中清缓存导致同进程后续 `test_guideline_prompt.py` 命中污染缓存的历史缺陷；
  * 修正 `.gitignore` 中未锚定的 `archive/` 规则改为 `/archive/` + `tools/archive/*` 并显式放行 `tools/archive/__init__.py` 与 `tools/archive/local_draft_loader.py` 入库，消除 CI 中 `ModuleNotFoundError: No module named 'tools.archive'`；
  * 优化 `tests/desktop/test_backend_api.py` 街景接口断言及 `tests/test_audit_v65_enhancements.py` 本地可选 Real-ESRGAN 二进制存在性判断，全面适配无本地忽略二进制的 Ubuntu GitHub Actions CI 环境；
  * 升级 `.github/workflows/release.yml` 与 `tools/build_desktop_release.py`（支持 `--python-dir` / `sys.base_prefix` 自动回退、CI 自动拉取 DuckDB `spatial` 扩展与无国内镜像直连），建立严格锁定 **`v*` 标签 / 手动触发**（日常提交零触发）的双轨 Release 流水线：同步产出 Ubuntu 源码骨架包与 `windows-latest` 全离线 NSIS 安装包及 `SHA256SUMS.txt` 校验文件；
* **零遗漏全离线自包含安装包与 BYOK 百度街景接入 (`v7.0.1` 打包强化)**：
  * 升级 `tools/build_desktop_release.py` 与 `desktop/electron/package.json`（`extraResources`）：全量打入前端 `app.asar`、完整后端与 29 个领域引擎、精简核心 GIS/CSV/RAG/预烘焙 GeoParquet 缓存（94.3 MB，严格剔除 7.9 GB 原始废档与 `.env`/个人配置）、便携 Python 3.13 空间运行时及 **79.8 MB 离线 DuckDB `spatial.duckdb_extension`**，产出仅 **448.1 MB** 的全断网零依赖 Windows 安装包 `UltimateDESIGN-Setup-7.0.0-x64.exe`；
  * 改造 `src/config/paths.py`、`src/core/spatial_engine_v2.py`、`src/workflow/stage_data_bus.py` 与 `desktop/electron/main.cjs`，支持 `UD_USER_DATA_DIR`（`%APPDATA%\UltimateDESIGN\workspace`）只读权限隔离与 `UD_DUCKDB_EXT_DIR` 全断网扩展直载，安装至只读 `Program Files` 亦可零权限报错读写 DuckDB 工程与导出 DXF/Word；
  * 街景模块改为 **BYOK（用户自带百度地图开放平台 AK / 挂载本地街景目录）**：在 `src/config/user_settings.py`、`desktop/backend/routers/system.py`、`site_assets.py`、`AppShell.tsx` 与 `Workbench01View.tsx` 新增 `BAIDU_MAP_AK` 掩码配置、在线按经纬度抓取百度全景 4 向街景接口（`POST /api/v1/assets/streetview/fetch`）与原生文件夹挂载（`POST /api/v1/assets/streetview/set-folder`），安装包不预置示范街景与个人密钥；
* **全量深度自检与性能/兼容性/隐私闭环修复**：
  * 优化 `src/core/spatial_engine_v2.py`：消除查询热路径上多余的 `CREATE OR REPLACE TABLE` CRS 覆写循环（改为基于 `DESCRIBE` 类型比对的按需一次归一化），并启用 `fused_plots` 缓存表读取，实测 11 万栋建筑 z14 MVT 瓦片热响应 **3.5ms**、多源融合地块查询 **233ms**、二进制 GVI 流 **65.8ms**；
  * 修复 `src/stages/stage07_strategy/page.py` 中 `_load_avatar_b64` 对 `Path("")` 误判 `.exists()` 引发 `PermissionError` 的隐藏缺陷（改为 `path.is_file()`），Streamlit 四大页面 `AppTest` 实测 **0 异常、0 错误** 100% 共存通过；
  * 优化 `desktop/backend/main.py` 屏蔽 FastAPI 线程中无害的 Streamlit bare-mode 警告与废弃响应类警告；
  * 彻底脱敏清理 `tools/archive/` 下 4 个历史归档脚本中残留的个人路径硬编码，全仓库个人路径扫描 **0 命中**；
* **桌面端专项测试与性能优化**：修复 `desktop/backend/main.py` 静态路径 `/assets` 拦截构建产物的问题，新增 `tests/desktop/test_runtime_adapter.py`、`tests/desktop/test_spatial_engine_v2.py`、`tests/desktop/test_backend_api.py` 共 21 项内核、SPA 静态资产与全链路 API 集成测试，优化 `tools/secret_scan.py` 目录树剪枝遍历性能，全量自动化测试扩充至 **382 项 100% PASSED**。

