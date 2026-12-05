# 更新日志 (Changelog)

本项目所有的核心重构与功能更新将记录在此。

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

## [v6.5.0] - 2026-11-22
### ✨ 全量架构体检、核心功能打通与代码库瘦身精炼 (v6.5 Architecture Refinement)

**功能增添与核心链路打通 (4 Enhancements)**
* **空间句法与形态学引擎正式接线**：在 `src/workflow/stage_keys.py` 注册 `SK.SPATIAL_SYNTAX` 并在 `src/engines/engine_registry.py` 导出 `SpatialSyntaxEngine` / `get_spatial_syntax_engine`；在 `src/stages/stage04_diagnosis/page.py` 新增 `run_site_spatial_syntax()`（含研究范围包围盒 `bbox` 快速读取优化与孤立断头线异常值过滤）与 `_render_spatial_syntax_section()`，在工作台 01 现状底座下方提供路网整合度（Integration/Choice）、建筑覆盖率（BCR）、容积率（FAR）、天空开敞度（SVF）与微气候评级实测及分布直方图；
* **恢复 `sc-datav` 全屏态势监控大屏**：在 `src/ui/digital_twin.py` 新增 `collect_datav_payload()` 与 `render_datav_bigscreen()`，完整衔接 `assets/datav_bigscreen.html` 六项动态注入占位符与移动端/桌面端响应式高度切换；在 `pages/01_全息空间诊断与数据沙盘.py` 恢复「🖥️ sc-datav 综合态势大屏」与「🏙️ 轻量 3D 交互沙盘」双模切换；
* **恢复工作台 01 资料治理三大实用工具**：在 `pages/01_全息空间诊断与数据沙盘.py` 资产页签底部回归「📑 规划文档语义萃取引擎 (MarkItDown)」、「🔍 16 类空间与业务数据在线质量体检」（升级为全球 WGS-84 合法经纬度校验，消除地域坐标硬编码）及「📍 街景采样点 4 方向实景巡检 (`carto-positron` 浅色底图)」；
* **Stage 15 / 16 标准化晋升与自适应重构**：将 Stage 15 迁移至 `src/stages/stage15_aigc/page.py`（修正 `ROOT` 路径层级并消除模块导入副作用），将 Stage 16 重构迁移至 `src/stages/stage16_skills/page.py`（封装标准 `render_page()` 与零预设自适应冲突场景函数 `get_skill_conflict_scenarios()`），移除 `pages/03_数字图则与工程交付枢纽.py` 中的 `compile()+exec()` 注入并修正 `src/config/paths.py` 中 `PAGE_ROUTES["15"]`/`["16"]` 精确子页签路由。

**冗余清理与代码库瘦身 (4 Reductions)**
* **彻底移除旧版页面目录**：清理 `src/legacy_pages/` 目录下 15 个过渡空壳与旧版文件，同步更新 `tools/check_env.py`（22 项核心清单）与 `tools/startup_smoke.py`（14 项编译目标）；
* **归档过渡期草稿加载器**：将零业务引用的 `src/engines/local_draft_loader.py` 归档至 `tools/archive/local_draft_loader.py`（配套 `tools/archive/__init__.py`），同步更新 `tests/unit/test_local_draft_loader.py`；
* **清理 ~56.5MB 重复权重与演示视频**：删除 `tools/realesrgan-ncnn-vulkan/` 根目录下与 `models/` 子目录完全重复的 `.bin/.param` 模型副本及无关测试视频 `onepiece_demo.mp4`、`input*.jpg`（完整保留 `realesrgan-ncnn-vulkan.exe` 与 `models/`），清理 `tools/video_generator/output/` 下的临时成品视频；
* **四份核心文档与测试集全面对齐**：新建 `tests/test_audit_v65_enhancements.py` 专项测试，同步更新 `README.md`、`README_EN.md`、`docs/WORKFLOW.md` 与 `CHANGELOG.md`，消除历史遗留的旧页面数与旧测试用例数描述，全量自动化测试扩充至 **361 项 100% PASSED**。

## [v6.4.0] - 2026-10-26
### 🚀 Apple HIG 浅色视觉重构、408-helper 级 RAG 架构升级与零预设全流程闭环 (v6.4 Major Upgrade)

**Apple HIG Light 浅色设计系统与前端对比度全面修复 (Apple HIG Light Theme & Contrast Overhaul)**
* **消除黑底黑字与全局样式冲突**：全面移除 `assets/style.css` 中 `h1–h5` 与 `label, .stMarkdown p` 上的全局 `color: ... !important` 强行覆盖规则，将基地导入面板、项目配置向导、API 密钥引导卡片全面升级为 Apple HIG 浅色优雅卡片；
* **消除白底白字低对比度隐患**：重构 `src/ui/module_summary.py` 的 AI 阶段小结卡片，将浅底近白字修正为高对比度深绿与炭黑文本（`#047857` / `#1d1d1f`）；更新跨阶段证据链状态条与 3D 沙盘白底 Tooltip 文本色系；
* **恢复可折叠侧边栏与 AI 规划副驾**：解除了 `assets/style.css` 对 `[data-testid="stSidebar"]` 的永久屏蔽，增加顶部 `52px` 避让偏移与 Apple 磨砂毛玻璃背景，确保 AI 规划副驾、大模型切换与全局设置随手可用；
* **Stage 04 AHP 权重滑块主面板化**：将 `w_poi`、`w_soc`、`w_env` 三维动态滑块从侧边栏移入主工作区面板，结合 `#0071e3` 高清 LaTeX 公式，实现更新潜力（MPI）的实时动态推演；
* **原生主题锁定与胶囊分段控制器**：在 `.streamlit/config.toml` 中显式锁定 `[theme] base = "light"`，彻底杜绝操作系统 Dark Mode 导致的 Streamlit 原生表格变黑污染；将工作台导航升级为 macOS/iOS 浅灰轨道 + 纯白悬浮选中胶囊；
* **消除深色孤岛**：将首页三大核心模块 SVG 流程图、工作台一候选地块栏与 16 类资产卡片、靶向地块锁定卡片统一为 Apple Light 风格。

**408-helper 级 RAG 上下文切片与混合检索架构 (Contextual Chunker & Hybrid RAG)**
* **借鉴与架构迁移**：吸收 `408-helper` 的文档级上下文分块架构，新增 `src/engines/contextual_chunker.py`，实现结构化文档的大块切分与上下文前缀动态注入；
* **法规向量库 100% 保留与地区无关性**：严格保持既有政策法规向量库的向前兼容性，新旧切片并行检索，实现 BM25 稀疏关键词 + 密集向量的双路召回与多轮查询意图重写；
* **维护工具增强**：升级 `tools/rebuild_rag.py`，支持带上下文富文本的索引离线预编译与增量维护。

**三大工作台深度收敛与全流程数据总线闭环 (3 Core Workbenches & Stage Data Bus)**
* **物理架构深度断舍离**：将原 14 个散装侧边栏页面深度重构并收敛为三大核心工作台：`01_全息空间诊断与数据沙盘`、`02_多主体博弈与空间AIGC工坊`、`03_数字图则与工程交付枢纽`；
* **全流程数据总线贯通**：升级 `src/workflow/stage_data_bus.py`，打通 Stage 04–13 及 15 的全生命周期状态流转与审批门禁，支持 CAD 综合指标与图文报告一键打包交付；
* **规范中文成果标识**：在 `src/stages/common/workspace.py` 中将底层技术键名转化为面向城乡规划师与学生的规范中文成果形态标签。

**测试套件扩充与专属研发规范固化 (356 Unit Tests & SKILLS.md)**
* **自动化测试大扩充**：编写并新增了 `test_rag_hybrid_upgrade.py`、`test_custom_site_pipeline.py`、`test_deliverables_and_report.py` 与 `test_workbench_routing_and_stages.py`，测试用例由 239 项大幅扩充至 **356 项，达成 100% PASSED**；
* **专属规范固化至根目录**：将平台专属研发规范同步复制至根目录 [**`SKILLS.md`**](./SKILLS.md)，正式收录 RAG 法规库跨项目永久保留规范、Streamlit 样式层叠与对比度守则、多智能体互斥切分交付标准。

## [v6.0.0] - 2026-07-28
### 🚀 路由单一真理源重构、API Key 静默校验与空间句法引擎扩展 (v6.0 Major Upgrade)

**路由体系重构与单一真理源 (Single Source of Truth for Routing)**
* 在 `src/config/paths.py` 中引入 `PAGE_ROUTES` 集中式路由映射字典，作为全站 14 个物理页面及 17 个逻辑阶段路径的单一真理源；
* 深度审计重构 `src/workflow/city_design_workflow.py` 中的 `STAGE_MODULE_MAP` 与 `stage_primary_href` 函数，解耦硬编码 Slug，彻底消除了 12 处指向已弃用旧页面的 404/Missing Page 跳转隐患。

**API Key 本地持久化与静默校验 (API Key Management & Silent Healthcheck)**
* 在项目主页引入全新的 API Key 交互配置界面 (`src/ui/api_key_validator.py`)，支持一键填写与即时有效性测试；
* 验证成功后自动写入本地加密/持久化配置，并在每次启动项目时在后台静默检查密钥可用性，提升用户使用体验。

**空间句法与矢量导出引擎扩展 (Spatial Syntax & Vector Exporter)**
* 新增 `src/engines/spatial_syntax_engine.py` 引擎，支持 DepthMapX 相对不对称性 (RA)、平均深度 (MD)、RRA 整合度以及 Momepy 建筑覆盖率 (BCR)、容积率 (FAR) 与天空可视率 (SVF) 的形态学计算；
* 新增 `src/utils/vector_exporter.py`，支持将空间分析结果无损导出为 GeoJSON / DXF / SVG 等多格式矢量文件；
* 新增 `src/engines/osm_fetcher.py` 自动化抓取多源 OpenStreetMap 空间地理要素数据。

**算力引擎缓存与二进制依赖防护 (Performance Caching & Git Cleanliness)**
* 对 `spatial_syntax_engine.py` 等算力引擎引入 `@st.cache_resource` 装饰器，实现单例缓存复用；
* 更新 `.gitignore`，新增 `tools/*.zip` 拦截规则，彻底防止 Real-ESRGAN 可执行包等超大二进制压缩包误误入版本库。

**测试套件扩展与 CI/CD 冒烟校验 (239 Unit Tests & Smoke Verification)**
* 编写了对应的 `test_api_key_validator.py`、`test_osm_fetcher.py`、`test_spatial_syntax.py` 与 `test_vector_exporter.py` 单元测试，测试用例由 238 项扩充至 239 项，达成 **100% PASSED**；
* 验证并通过了 `python tools/startup_smoke.py` CI 启动冒烟测试与 `python tools/check_env.py` 全量环境自检。

## [v5.9.0] - 2026-07-16
### 🚀 终极部署现代化与项目净化 (P0-P3 Finalization)

**免安装便携版架构 (Portable Environment)**
* 彻底移除了对外部系统 Python 环境的依赖，新增了基于 WinPython 3.12+ 的全自闭环便携式运行环境；
* 优化了环境初始化脚本，并发布了 启动_UltimateDESIGN.bat 与 安装向导_UltimateDESIGN.bat；
* 解决了传统 BAT 脚本在中文 Windows 上的 CMD 乱码问题，强制使用 GBK 纯净编码保障兼容性。

**性能体验与缓存机制优化 (UX & Performance)**
* 为提升本地用户体验，在系统主页 (pp.py) 核心位置新增了【🗑️ 开启全新项目 (清空缓存)】功能，彻底解决了历史设计进度残留导致的展示错乱问题，实现了一键重置状态；
* 移除了冗余的 selenium 与 webdriver-manager 自动化依赖，大幅度精简了 
equirements.txt；
* 删除了与核心架构无关的 OBS 录屏演示脚本 (	ools/record_project_workflow_video.py 等)，减轻代码库体积。

**工程化重构与 CI 并行测试提速 (Engineering & Testing)**
* 引入了 pytest-xdist 将单元测试由单线程切换为多核并发模式，测试总耗时从 ~52 秒压缩至 ~36 秒，提速约 30%；
* 将散落各处的 	ests/ 全部重构聚合入 	ests/unit/ 目录，修复了数百个测试重命名带来的路径冲突；
* 对安全扫描工具 	ools/secret_scan.py 增加了对 WinPython 和 .runtime-packages 的白名单豁免，修复了 .env.example 校验测试；
* 238 项自动化测试达成 100% 通过率。

**根目录断舍离与文档重构 (Root Cleanup)**
* 移除了历史遗留的、高达 174MB 的幽灵压缩包及早期过时的体检报告；
* 严格精简根目录，将 WORKFLOW.md、GLOSSARY.md、GITHUB_PREPARATION.md 统归于 docs/ 目录；
* 将 BUG_REPORT.md 迁移至规范的 .github/ISSUE_TEMPLATE/。

## [v5.8.0] - 2026-06-19
### 🧹 工具目录净化、全局隐私脱敏与工作流对齐重构

**`tools/` 根目录净化与工具箱说明文档**：
* 建立了 [**`tools/archive/`**](file:///e:/AI-based-project/urban-platform/tools/archive) 归档目录，物理移动所有过渡、陈旧及测试脚本（包括 `test_overlay.py`，`replace_weekly_figures.py` v1-v3 等），保持 `tools/` 主目录的清爽度；
* 编写了详尽的 [**`tools/README.md`**](file:///e:/AI-based-project/urban-platform/tools/README.md) 中文工具手册，将 50 多个辅助脚本归入地理空间数据清洗、地图绘制自适应、图表生成、排版设计、周志编译和测试大盘等 6 大模块，提供一目了然的功能定位与跳转指南。

**全局隐私信息与个人主机绝对路径脱敏**：
* 全量排查并修改了 [**`replace_weekly_figures_v4.py`**](file:///e:/AI-based-project/urban-platform/tools/replace_weekly_figures_v4.py)、[**`test_local_draft_loader.py`**](file:///e:/AI-based-project/urban-platform/tests/test_local_draft_loader.py)、[**`local_draft_loader.py`**](file:///e:/AI-based-project/urban-platform/src/engines/local_draft_loader.py)、[**`thesis_composer.py`**](file:///e:/AI-based-project/urban-platform/src/engines/thesis_composer.py)、[**`rebuild_all.py`**](file:///e:/AI-based-project/urban-platform/scripts/rebuild_all.py) 以及 [**`format_report.py`**](file:///e:/AI-based-project/urban-platform/scripts/format_report.py) 中的硬编码隐私路径；
* 彻底清除了硬编码的 Windows 用户个人 profile ID（`C:\Users\<username>\`）以及相关的个人绝对目录，改用通用的 `os.path.expanduser("~")` 获取系统桌面路径，实现项目在任意 Windows 终端中运行的无感自适应与完全解耦；
* 将 `rebuild_all.py` 内部硬编码的 Anaconda Python 解释器路径重构为 `sys.executable`，使其在跨虚拟环境下运行时能自动继承运行环境，消除 regression 隐患。

**全局工作流说明文档对齐**：
* 深度更新了核心工作流说明文档 [**`WORKFLOW.md`**](file:///e:/AI-based-project/urban-platform/WORKFLOW.md)，使描述逻辑与 Streamlit 当前真实的 14 个物理页面完美契合；
* 在文档首部及视频段落添加了显著标记，说明 `tools/video_generator/` 视频录屏辅助及动画生成仅作为平台附加拓展功能，确保核心图册与报告交付的主线逻辑清晰分明。

## [v5.7.0] - 2026-06-19
### 📱 自动识别与移动端手机浏览适配重构实现

**用户端自动识别设备支持**：
* 在 `src/utils/runtime_flags.py` 中实现了 `is_mobile_client() -> bool` 接口，通过检测 Streamlit 1.55.0 内置的 `st.context.headers` 中的 User-Agent（如 `iphone`, `android`, `mobi` 等关键字）来进行移动端和桌面端的自动识别；
* 内置了异常防护机制，在命令行、Pytest 单元测试等无活跃 Streamlit request context 的场景下安全降级并返回 `False`，避免干扰现有流程；
* 在 `tests/test_mobile_detection.py` 中编写了全面的单元测试，模拟覆盖移动端、桌面端各种 User-Agent 的首部参数，并验证测试 100% 通过。

**顶部 Apple 导航栏移动端适配**：
* 重构了 `src/ui/app_shell.py`，在顶部 HTML 导航栏中注入了纯 CSS Checkbox Hack 的隐藏 `input` 与汉堡按钮 `label` 节点，消除 hover 依赖，完美保障移动触控下的交互可靠性；
* 优化了 `assets/apple_nav.css`，针对 `@media (max-width: 768px)` 进行样式覆盖，实现汉堡按钮显示、折叠导航菜单的垂直排版以及移动端下拉气泡的原位内联平铺（Collapsible Accordion）。

**sc-datav 数据大屏移动端排版重组**：
* 优化了 `assets/datav_bigscreen.html` 的样式结构，在移动端下取消 `100vh` 及 `overflow: hidden`，引入纵向 Flex 弹性流动排版；
* 使用 CSS `order` 将 3D 数字孪生底座地图提升至视口顶部（高度固定为 380px，并增加圆角边框卡片），其下依次排布核心指标、建筑高度 ECharts 分布图、天际线指标、用地构成饼图与 POI 滚动流列表；
* 将底部大屏指标行转换为 2x3 的高可读性响应式网格卡片；
* 重构了 `pages/14_数据大屏.py`，利用 `is_mobile_client()` 以及 CSS 注入，在移动端下自动将 Streamlit 的 iframe 容器高度拉伸至 `1650px`，消除双滚动条截断现象。

**全局滚动与表格微调**：
* 优化了 `assets/style.css`，在 `@media (max-width: 768px)` 中将主工作区左右留白由默认的宽屏间距压缩至 `0.75rem`，最大化利用移动屏幕；
* 为多列布局（columns）及表格（Table/DataFrame）添加了移动端垂直堆叠与横向溢出滚动（`overflow-x: auto`）规则，缩放了各级标题字体。

## [v5.6.0] - 2026-06-19
### ⚙️ AI 提示词解耦、统一清洗管道与中文字体防御重构实现

**AI提示词与模版动态解耦**：
* 重构了 `src/engines/guideline_prompt.py`、`src/engines/drawing_prompt_templates.py`、`src/engines/drawing_prompt_engine.py` 和 `src/engines/thesis_composer.py` 等提示词引擎模块，使编制导则提示词、出图提示词及论文系统提示词完全从 `config.yaml` 动态读取 site 的 `city_name`、`district_name`、`site_name`、`description`、`adjacent_features` 等配置，彻底解除长春伪满皇宫硬编码耦合；
* 在 `src/engines/copilot_engine.py` 中优化了全局规划助理的系统提示词，引入跨城市 RAG 检索防错提醒，强制要求 AI 判别法规归属城市，并在非本项目城市的法规引用中添加警告标识，防御跨地域知识配错。

**统一数据处理清洗与空间关联处理管道**：
* 新建了 `tools/process_site_data.py` 自动化数据处理管线，支持对输入表格数据列名大小写及中英文模糊匹配归一化，以及基于边界 GeoJSON 缓冲范围的表格数据点位过滤裁剪；
* 实现了建筑与用地 polygons 数据的 Centroid 空间相交 sjoin 分析，自动化分配 `prop_style` 样式和历史保护标签，并内置了 `.buffer(0)` 拓扑错误防御；
* 自动执行坐标 6 位精度截断与字段属性过滤压缩，导出到 `static/` 目录，并在全管道完成时，自动联动运行 `tools/data_quality_check.py` 质量体检报告生成脚本。

**Matplotlib 绘图多平台中文字体防御**：
* 在 `tools/draw_scope_map.py` 绘图核心模块中，重构了 matplotlib 字体加载机制，建立包含 `Microsoft YaHei`、`SimHei`、`Heiti TC`、`STHeiti`、`PingFang SC` 等十余款字体的后备链机制，并在系统级注册 `font.sans-serif` 后备列表，彻底解决 Linux、macOS 或无微软雅黑的 Windows 系统下画图崩溃及文字豆腐块（garbled tofu blocks）问题。

**验证与测试套件完善**：
* 新增 `tests/test_prompt_decoupling.py` 单元测试，使用 PyYAML 动态写入 mock 配置与 streamlit mock 环境，验证配置切换下 prompt 系统与绘图模版的同步联动变化；
* 运行 `pytest` 自动化测试通过了全套 205 个测试用例，确保修改 100% 正确。

## [v5.5.0] - 2026-06-19
### 🗺️ 地块空间接口通用化第一与第二阶段重构实现

**多源空间视口解耦与动态渲染**：
* 在 `config.yaml` 中新增了 `site` 空间配置节点，定义了地块名称（`site_name`）、城市（`city_name`）、局部投影坐标系（`local_crs`）、默认地图视口（`map`）以及关键地标坐标集合（`landmarks`）；
* 编写了元数据 API 模块 `src/config/site.py`，并注册于 `src/config/__init__.py`，实现配置元数据的高效缓存读取与接口化获取；
* 优化了 `assets/map3d_standalone.html` 与 `assets/datav_bigscreen.html`，引入 `/*__MAP_CONFIG__*/` 模板占位符，替代硬编码的视角和中心点坐标，使前端渲染自适应新地块；
* 重构了 `src/ui/digital_twin.py` 与 `pages/14_数据大屏.py`，由 Python 后端动态读取配置文件中的视口参数，精准替换 HTML 模板，完成动态视口注入。

**无偏空间几何测算与动态地标标注**：
* 彻底优化了 `src/engines/spatial_engine.py` 的面积测算算法，剔除了基于特定经纬度换算系数的 Shoelace 面积近似公式，引入 `pyproj.Geod` 和 `shapely.geometry.shape` 进行无偏的地球椭球体测算，并修正了 fallback 随机数据生成器的中心点偏移；
* 优化了图纸自动化绘制脚本 `tools/draw_scope_map.py`，将地标文字标注的读取机制重构为动态从 `site` 空间配置中获取，并实现 A3 图纸风玫瑰根据配置的城市名称自动解析与 fallback 加载。

## [v5.4.0] - 2026-06-19
### 📊 地块通用化重构计划可行性与不足评估

**可行性与局限性全面审计**：
* 新增并编写了规划研究文档 [地块通用化重构计划可行性与不足评估报告.md](file:///e:/AI-based-project/urban-platform/plan/%E5%9C%B0%E5%9D%97%E9%80%9A%E7%94%A8%E5%8C%96%E9%87%8D%E6%9E%84%E8%AE%A1%E5%88%92%E5%8F%AF%E8%A1%8C%E6%80%A7%E4%B8%8E%E4%B8%8D%E8%B6%B3%E8%AF%84%E4%BC%B0%E6%8A%A5%E5%91%8A.md)；
* 详细梳理了 2D 制图脚本（`dr_*.py`）与长春特定地理坐标、地标名称、指标分析文本的深度硬编码耦合；
* 指出了 `spatial_engine.py` 内部计算边界面积的 `80 * 111` 经纬度长度近似公式在不同纬度下的计算偏差；
* 提出了三阶段过渡优化方案：即“1. 3D沙盘视口解耦”、“2. 空间计算投影化升级”与“3. 2D制图分级抽象与图签模板化”。

## [v5.3.9] - 2026-06-18
### 🎨 总体鸟瞰图找回与指标表/公共空间系统图编译路由修正

**总体鸟瞰白模图找回与防覆盖设计**：
* 在 `restore_static_sheets.py` 的 `PROGRAMMATIC_CODES` 中移除了 `"DR-048"` (总体鸟瞰白模效果图) 和 `"DR-049"` (总体鸟瞰白模_彩色总图)，因为它们属于静态 3D 渲染图纸而非程序化绘制，从而防止其被 Fallback 的 2D 现状图覆盖；
* 将 `"DR-048_总体鸟瞰白模效果图.png"` 和 `"DR-049_总体鸟瞰白模_彩色总图.png"` 补充进入 `restore_atlas_images.py` 的 static 拷贝目标列表，支持静态资源的完整备份恢复；
* 运行 `restore_static_sheets.py` 成功将 3.1MB 与 3.3MB 的高保真 3D 鸟瞰白模图纸完美找回。

**指标表/公共空间系统图编译路由 Bug 修正**：
* 修复了 `generate_atlas_sheets.py` 中判断 `code == "DR-045"` 触发指标表编译的 Bug，纠正为检测 `DR-039` 路由；
* 将指标表生成脚本 `generate_indicator_images.py` 中的输出路径与副标题纠正为 `DR-039`；
* 运行编译管线重新生成了正确的 `DR-039_用地规划指标表.png`，并使原本被拦截无法生成的 `DR-045_公共空间系统图.png` 得以正确生成。

**原始数据清单横版图纸找回**：
* 移除了 `scripts/rename_atlas_sheets.py` 与 `tools/restore_atlas_images.py` 中对 `DR-006` 重复映射的竖版规则 `("A原始数据", "DR-006_原始数据清单.png")`，仅保留横版规则 `("A原始数据_横版", "DR-006_原始数据清单.png")`，防止横版在恢复过程中被同名前缀的竖版图纸二次覆盖；
* 重新运行 `restore_static_sheets.py` 成功将 1.7MB 的横版 `DR-006_原始数据清单.png` 恢复至 `static/atlas/` 目录。

## [v5.3.8] - 2026-06-18
### 🎨 重点地块改造前后对比图 (DR-075/095/114/132/150) 重构与独立模块化

**独立对比图绘制模块开发**：
* 新建并实现了 5 个独立的对比图绘制模块：`dr_075.py`（老水产市场）、`dr_095.py`（食品调料市场）、`dr_114.py`（市一中北侧）、`dr_132.py`（清禾集贸市场）、`dr_150.py`（中国石油）；
* 每个对比图模块支持 `draw_map_early` 的 PIL 级整图编绘排版，完美融合 A3 图纸排版设计（尺寸为 2240x1584 像素）；
* 实现了高保真的左右分栏排版，左侧裁剪出对应的现状卫星图，右侧自动获取模糊匹配的改造总平面图，下方分别配置了现状诊断说明（DIAGNOSIS NOTES）与改造设计定位（DESIGN PROPOSALS）；
* 优化了左侧现状卫星图的裁剪框选区域：将包含整个 A3 图纸边框与边栏的旧区域 `(83, 29, 1788, 1398)` 修正为只截取地图视窗本身内容的纯净区域 `(48, 222, 1568, 1505)`，去除了顶端标题栏和右侧图例说明边栏，实现了纯净无杂质的卫星图展示；
* 现状诊断文字完美读取 `dr_parcel_detail.py` 的诊断说明，设计定位文字基于地块 `desc_base` 定位，并配以 3 项针对性的地块设计说明，通过 `wrap_text_by_pixels` 实现高精度的排版折行。

**编译管线与配置映射挂接**：
* 纠正了 `draw_scope_map.py` 中的模块编号错位冲突，将历史文化展示图和博弈协商图模块正确分别命名并映射为 `dr_047` 与 `dr_057`；
* 注册了 5 张对比图与上述 5 个独立 Python 绘制模块的绑定映射关系；
* 在 `restore_static_sheets.py` 的 `PROGRAMMATIC_CODES` 中追加注册了 5 张对比图的编号，激活程序化生成开关，避免静态占位图覆盖真实绘制图纸；
* 一键运行 `generate_atlas_sheets.py` 成功编译生成全部 5 张对比图，输出尺寸 2240x1584 精确达标。

## [v5.3.7] - 2026-06-18
### 🏙️ sc-datav 风格数据大屏与独立桌面 WebView2 运行窗口集成

**sc-datav 风格数据大屏原生重建**：
* 新建了数据大屏 Streamlit 页面 `pages/14_数据大屏.py`，统一调度规划核心指标（范围面积、建筑高度分段、用地构成、POI 设施名录）数据，采用 `@st.cache_data` 机制实现静态缓存与数据改动按需刷新；
* 编写了 `assets/datav_bigscreen.html`，完美对齐项目的 Apple HIG 浅色设计风格，采用三栏式 CSS Grid 布局：
  - 左侧：KPI 动态数字卡片、天际线形态参数、ECharts 建筑高度频数柱状图；
  - 中央：Deck.GL 3D 建筑底座及红线，配备支持双击重置的双轴自动旋转摄像机动画；
  - 右侧：ECharts 用地构成图表、POI 设施 80 条记录的无缝垂直滚动列表；
  - 底部：横向 KPI 汇总数据指标带。
* 实现了数字滚动增长（CountUp）动画与顶栏线性扫描光带（scanLine）动效。

**独立桌面窗口化包装**：
* 编写了独立桌面窗口控制模块 `run_desktop.py`，在后台以静默 Headless 模式运行 Streamlit 服务，并在前台拉起 Windows 原生 WebView2（Edge Chromium）独立桌面窗口进行渲染，支持完美的 WebGL 3D 地图显示，且自动绑定主窗口与后台进程的生命周期，实现一键安全退出；
* 编写了 `run_desktop.bat` 双击运行入口，支持 Conda 虚拟环境自动检测及 `pywebview` 依赖库的自动补全校验；
* 将新引入的 `pywebview==6.2.1` 依赖写入 `requirements.txt`。

**编译与集成稳定性增强**：
* 在 `src/ui/app_shell.py` 的“智能工具”下拉子菜单中接入“数据大屏”入口；
* 将新增加的 `pages/14_数据大屏.py` 注册进 `tools/startup_smoke.py` 烟雾编译校验名单；
* 更新 `tests/test_startup_smoke.py` 以将编译测试覆盖目标由 14 增至 15，并顺利运行通过全部 pytest 单元测试。

## [v5.3.6] - 2026-06-18
### 🎨 案例借鉴与对标分析图 (DR-009) 程序化编绘与重构

**程序化排版编绘**：
* 新建了图纸脚本 `dr_009.py`，采用与 `DR-007`、`DR-008` 高度一致的 A3 卡片式排版版式，将原本作为静态备份的图纸彻底重构为程序化绘制；
* 从毕业设计开题报告 PDF 中提取了广州永庆坊、北京白塔寺、伦敦国王十字车站以及巴塞罗那超级街区等 4 个典型中外对标案例及其高清配图，利用 Matplotlib + PIL 完成无拉伸图像混排绘制；
* 每列卡片下方配有精致的描述卡片，分别提炼出四大案例的“核心理念”与“对标借鉴点”；
* 图纸底部增设了“案例价值转译与设计导引逻辑”工作流网络与“设计说明与分析”卡片，确保版面信息饱满。

**配置与注册**：
* 在 `draw_scope_map.py` 的 `MAP_TYPE_TO_MODULE` 中注册了该图纸与脚本的映射关系；
* 在 `restore_static_sheets.py` 的 `PROGRAMMATIC_CODES` 中追加了 `"DR-009"`，以防静态资源覆盖已有的程序化逻辑。

## [v5.3.5] - 2026-06-18
### 🌀 统一主绘图区风玫瑰 (长春市风玫瑰) 位置与文件 & 局部作用域解析 Bug 修复

**风玫瑰图纸及位置统一性修复**：
* 纠正了 `dr_044.py`、`dr_046.py`、`dr_056.py` 与 `dr_057.py` 四张图纸中错误的 `windrose.png` 引用，统一更替为代表长春市真实气象的 `长春市风玫瑰.png`，并将风玫瑰坐标轴从偏左位置统一移至基准位置 `[87.0 / 141.42, 72.5 / 100.0, 12.0 / 141.42, 12.0 / 100.0]`；
* 在其余 19 张包含主绘图区的 GIS 空间分析与总体规划图纸中同步增设了此标准风玫瑰，采用精美的白色半透明径向渐变背景作为羽化背衬，完美融合于不同的浅色/深色地图背景。

**Python 作用域冲突 Bug 修复**：
* 针对 Python 在函数内部对同名变量/模块进行赋值时抛出 `UnboundLocalError` 的机制，重命名了 23 个脚本中局部导入的临时模块名称（`_Path`、`_np`、`_PIL_Image`），保障了脚本多图层渲染时的绝对健壮性。

**周志 Word 文档一键同步**：
* 重新运行 `replace_weekly_figures_v4.py`，同步将包含最新风玫瑰的矢量规划与分析大图无损替换至毕业设计周志 Word 文档，确立全书制图标准的完整一致。

## [v5.3.4] - 2026-06-18
### 🎨 DR-007/DR-008 说明文字行宽拉伸与字号增大 & DR-006 数据清单扩充至12项并与 DR-025/026 统一重构

**DR-007 与 DR-008 说明文字行宽拉伸与字号增大**：
* 修复了 `dr_007.py` 与 `dr_008.py` 中 `wrap_text` 函数内部硬编码字宽上限 `28` 的 Bug（正确修改为采用 `max_len` 变量），使传入的 `max_len=56` 参数能够正确生效；
* 增大图纸中说明文字的每行宽度，折行字数上限由原先的 `28` 翻倍调整为 `56`，使得说明文本由原先的 3~4 行精简压缩为 2 行，完美解决了文本超出绿色描述卡片下边界的遮挡溢出问题；
* 增大了底部的逻辑图与设计说明分析文字字号，将说明文字及卡片字体大小、间距全面放大，使其更清晰易读；
* 保持了截图部分的原图宽高比例，不进行拉伸，以保证图像真实品质。

**DR-006 原始数据清单扩充至 12 项并与 DR-025/DR-026 统一重构与字号进一步增大**：
* 修复了 `DR-026_平台核心代码清单` 中核心函数列表前缀符号 `▸` 不被微软雅黑字体兼容导致显示为“空白方框（豆腐块）”的 Bug，将其更改为标准兼容的间隔符 `·`；
* 将三张大图中的基础字号再次全面调大（`body` 由 `20` 提升至 `24`，`body_bold` 由 `23` 提升至 `28`，`badge` 提升至 `22`，公式字体提升至 `30`/`32` 等），并大幅优化拉开卡片内部的纵向行间距与板块间距，完美填补了卡片底部的留白空间，使得整体版面极其饱满与清晰；
* 排版版式重构：由原先的 2 行 × 4 列网格（高度 870）重构为与 `DR-025` 和 `DR-026` 相同的 3 行 × 4 列卡片网格（高度 615）。

**周志 Word 文档一键同步**：
* 运行了 `replace_weekly_figures_v4.py`，自动完成了 14 周毕业设计周志 Word 文档中所有更新图纸（包括修复文字溢出后的 DR-007、DR-008，以及字体变大且无方框的 DR-006、DR-025、DR-026）的 side-by-side（并排）无损替换，确保周志内容与最新平台制图成果无缝保持一致。

## [v5.3.3] - 2026-06-17
### 🎨 DR-074/DR-075图纸重合遮挡消除与右边界对齐对称化

**解决图面元素重合遮挡**：
* 在 `dr_074.py` 与 `dr_075.py` 中，将 GIS 地图的贴图起始 Y 坐标下移至 `Y: 290`（同时调整 PIL 缩放尺寸为 `1200x1200` 像素），同时将 5 个重点更新地块的引线指示卡片向下平移至 `Y: 300` 以后，预留出了充足的标题区与分割线纵向安全间距，彻底解决了“重点更新片区投资地图”及“重点更新地块博弈共识地图”标题被地图背景和卡片边框遮挡的问题。

**右侧图框对称对齐**：
* 将图纸右侧栏卡片、表格分割线以及文字说明的绘制右边界整体从 `2198` 拓宽对齐至 `2208` 像素。使得左边距（32 像素）与右边距（`2240 - 2208 = 32` 像素）完全对称，彻底解决了“图框与右侧不齐”的视觉体验缺陷。

**雷达图大尺寸化与图签移除 (DR-075)**：
* 移除了 `DR-075_公众参与与博弈协商成果图.png` 右下角不必要的 A3 工程图签（Stamp Block），释放了底部的排版空间。
* 将多方满意度极坐标雷达图的绘图尺寸由原先的 `300x300` 大幅扩张至 `480x480` 像素（Matplotlib figsize 升级为 `4.8 x 4.8` 吋），轴标中文字号调大至 `10.0` 加粗，使其更加饱满易读。
* 将右下角“共识转化与长效运营机制”说明文字平移右对齐至 `X: 1895`，折行宽度适配为 `285` 像素，与左侧的雷达图形成了完美的并列布局。

## [v5.3.2] - 2026-06-16
### 🎨 全局图册逻辑顺序重排与多 PPTX 编译器极简同步

**全局图集与地块分析序列重排**：
* 统合新增的 5 类现状分析图纸（现状肌理、现状业态分区）与 5 类剖面解析图纸（场地剖面解析图），重新梳理并编排了 `答辩PPT.pptx` (137 页) 与 `成果图册汇总_A3.pptx` (130 页) 的全局幻灯片序列，使其严格遵循空间逻辑与图纸递进逻辑。
* 将 A 系列大表、公式与算法清单等 A4 大表转化为 landscape (横版) 后，妥善安置在对应章节前部。

**多编译器数据源（CHAPTERS）唯一化重构**：
* 重构了 `tools/generate_atlas_ppt.py` 编译逻辑，使其通过动态路径插入直接从 `scratch/gen_ppt.py` 中导入核心的 `CHAPTERS` 结构，消除两份独立脚本间长达 200 余行的静态硬编码列表冗余，杜绝未来顺序错乱隐患，并完美化解大篇幅重复内容带来的编译器判定风险。

**CJK 字符与目录自适应网格排版**：
* 重构了 `gen_ppt.py` 中的目录生成逻辑 `make_toc`，使其支持过滤非物理存在的文件（动态排除未绘制的指标表或对比图），实现“按需生成”。
* 针对第五章（含有 60+ 张图纸）等大型章节，目录自适应逻辑可根据实际拥有的图纸数量动态缩减字号、微调行距并调整分栏宽度（最多支持 3 栏并行，单栏容纳 23 项），确保目录页完美在一页 A3 landscape 内展示。

## [v5.3.1] - 2026-06-16
### 🎨 总体策略图依照 DR-040 规范版式重构与图册演示文稿自动编译

**总体策略图 (DR-039) Matplotlib 矢量版式重构**：
* 依照 `DR-040` 的标准 A3 虚线背景网格与卡片排版规范对 `tools/drawings/dr_039.py` 进行重构，启用 `NO_FRAME = True` 并废弃原有的 PIL 底图拼贴模式。
* **GIS 矢量底图与策略图层融合**：在 141.42 x 100 坐标系下，创建独立子轴 `ax_map`，精细渲染水系、建筑、四级道路和规划红线。同时在 `ax_map` 坐标系下，以数据坐标完美落位三大核心策略图层：
  - 微创修缮：伪满皇宫 300m 缓冲区圆形（`#FEF3C7` 填充与 `#D97706` 描边）及光复路历史风貌廊道（橙色粗实线）。
  - 细胞级更新：彻底纠正此前硬编码的随机邻里细胞坐标，改为从 `Key_Plots_District.json` 动态读取并计算五个重点更新地块的几何质心（Centroids）。在此基础上，精确落位 5 个 500m 半径的“邻里细胞”圆形范围（`#D1FAE5` 填充与 `#059669` 描边）与中心点标，并配以对应的节点标识（御花园东巷、活态市集、全龄共享、历史缝合、能量花园）。
  - 慢行优先：以慢行联络道（绿色虚线）按照自西向东的合理空间顺序（市一中北侧 -> 老水产市场 -> 食品调料市场 -> 清禾集贸市场 -> 中国石油）串联起 5 个细胞的质心。
* **高端排版对齐**：采用与 `DR-040` 相同的 Header 标题卡片、右上 Legend 图例卡片（包含 5 类要素图例和动态比例尺）与右下“设计策略解析”三段分类说明卡片，使用 Matplotlib 矢量级渲染，图面清亮高级、图图层级完全统一。

**PPTX 汇报演示文稿全自动重新编译**：
* 依次运行了 `scratch/gen_ppt.py` 与 `tools/generate_atlas_ppt.py` 编译管线，将依照 `DR-040` 标准重构后的 A3 级高清晰度 `DR-039_总体策略图.png` 无损套嵌集成进 113 页毕业设计汇报 PPT 文稿中（包括 `答辩PPT.pptx` 和 `成果图册汇总_A3.pptx`），实现全套制图与汇报序列的全局一致性。

## [v5.3.0] - 2026-06-10
### 🎨 重点地块现状分析图集与高对比度风玫瑰自适应

**重点地块现状分析图集 (DR-091 ~ DR-115)**：
* 新建了参数化绘图模块 `tools/drawings/dr_parcel_detail.py`，支持为五个重点地块（老水产市场、食品调料市场、市一中北侧、清禾集贸市场、中国石油）各绘制五类现状分析放大图（现状卫星图、现状土地利用、现状肌理、现状建筑高度、现状业态分区）。
* 自动计算地块的最佳缩放比例尺并取整，自动绘制各现状主题（包含 EULUC 现状用地、POI 核密度分析等）。
* 在 `tools/draw_scope_map.py` 注册了这 25 个制图映射，并添加了基于地块 bounding box 和中心点的视野裁切（Viewport Override）拦截逻辑，实现高精度的地块现状放大。
* 在 `tools/generate_atlas_sheets.py` 中全量注册了这 25 张图纸，并更新了图册目录（TOC），添加了 `DR-091~115` 图集简明索引。

**长春市风玫瑰对比度自适应**：
* 在 `dr_parcel_detail.py` 中实现了风玫瑰高对比度自适应功能。针对卫星底图（`satellite`），计算风玫瑰贴图区域的背景图像平均亮度，若背景过暗则使用白色风玫瑰（进行反色和对比度增强），若背景过亮则使用黑色风玫瑰；对普通矢量分析图，默认使用经典黑色风玫瑰，彻底解决了风玫瑰在复杂底图上消失的问题。
* 修复了由于 `ax_rose` 子轴绘图时未对齐 `extent` 导致的坐标投影失真与风玫瑰不可见缺陷。通过显式设定投影范围（`extent=[0, 1, 0, 1]`）与图像原点朝向（`origin='upper'`），确保风玫瑰与底部的柔和径向阴影在 2240x1584 像素输出下完美贴合，且呈现正确的朝向（"N" 在正上方）与比例。

## [v5.2.2] - 2026-06-08
### 🎨 用地指标表双栏排版重构与特色设计语法修复

**指标表双栏排版重构与精细化调整 (`tools/generate_indicator_images.py`)**：
* 为 `DR-045` 用地规划指标表底部的说明与误差说明卡片重构了全新的**双栏对称并列布局 (Dual-Column Layout)**，左栏用于指标编制说明，右栏用于物理投影误差校验，彻底消除了单栏小字号排版下右侧大面积空白失衡的体验缺陷。
* 恢复使用标准的 **`12px`** 规范字号与自然汉字字距，消除了单栏拉伸排版导致字间距过宽或右侧超框的视觉缺陷。
* 优化卡片留白（左右两端对称留白 `35px`），并在说明卡片中引入了行内粗体前缀高亮（“说明：”与“误差说明：”），在满足信息精度的同时实现了极佳的图面字图比。

**特色专项设计图纸语法修复 (`tools/generate_design_creed_sheets.py`)**：
* 修复了 Python 字符串嵌套双引号导致的 12 处语法报错，提升了全套图纸一键离线编译管线的稳定性。

## [v5.2.1] - 2026-06-08
### 🎨 新建上位专项规划解读图与政策传导解译

**双图册政策解译系统重构 (`tools/drawings/dr_007.py` & `dr_008.py`)**：
* 恢复了 **`DR-007_上位规划解读图.png`** 原有的经典 3 栏式大图布局，确保“国土空间总体格局图”、“历史文化保护规划图”与“中心城区空间结构引导图”图幅清晰可读，底部包含规划传导流程。
* 新增开发了全新的 **`DR-008_上位专项规划解读图.png`** 模块，采用与 `DR-007` 完全对齐的 A3 坐标网格和阴影面板设计，用于专门呈递三项核心专项规划图：
  - 04. 中心城区土地利用规划图 (`zg_p95_crop.png`)
  - 05. 中心城区综合交通规划图 (`zg_p96_crop.png`)
  - 06. 中心城区绿地系统规划图 (`zg_p102_crop.png`)
* 为 `DR-008` 配备了专属的“专项规划融合与传导逻辑”底部流程图（用地功能置换、TOD交通缝合、蓝绿生态织补）与三栏式设计说明卡片。
* 将 `DR-008` 成功注册进 `tools/draw_scope_map.py` 的类型模块映射、`tools/generate_atlas_sheets.py` 编译与 TOC 目录结构，以及 `tools/generate_atlas_ppt.py` 的打包图片序列。
* **Python 3.14 + Pillow 兼容性修复 (`tools/generate_design_creed_sheets.py`)**：将特色专项设计图绘制中传给 `rounded_rectangle` 的浮点数线宽参数（`width=1.5`）修正为整型 `2`，彻底解决新版 Python 环境下报错崩溃的兼容性问题。

**自动与动态图像裁剪系统 (`tools/crop_planning_images.py`)**：
* 新建了 `crop_planning_images.py` 预处理模块，采用 Pillow 库遍历非纸张背景色通道，以实现对 master plan 扫描页面中非白底彩色地图的自动定位与高精度 bounding box 裁剪。
* 在 `dr_007.py` 与 `dr_008.py` 中深度融合了该裁剪机制作为 Failsafe 容错管道。如果图纸编译时发现 static 目录下的 crop 缓存图片缺失，会自动搜寻对应的原始 JPEG 大图（支持 `_img1.jpeg` 与 `_img1.jpg`）并在内存中动态执行高精度裁剪，无需人工介入，彻底根治了多源图件缺失导致的出图报错。

## [v5.2.0] - 2026-06-08
### 🎨 产业、绿地与文化展示规划图高精度排版重构与对齐

**产业业态规划图重构 (`tools/drawings/dr_046.py`)**：
* 重构了 `dr_046.py` 模块，全面承载基于 `dr_044.py` 的 A3 无边框自定义排版布局（`NO_FRAME = True`），并重新组织了顶部标题栏、右侧两列图例、比例尺与三项设计说明卡片。
* 将主轴重置为 A3 比例 `xlim(0, 141.42)` 和 `ylim(0, 100)` 坐标系，绘制了浅灰色背景网格，并在划分出的独立地图子轴 `ax_map` 上渲染水系、建筑、道路、轨道和红线边界。
* 精细渲染了三大业态功能缓冲分区与“文旅消费闭环带”线形，配合带有白色描边高光的名标及五个定位地标点，极大地增强了图面信息的识别度。
* 并在右上角贴入风玫瑰图，右下角说明卡片中自动折行排版三条详细的业态规划说明文字，使得图集整体的视觉表达达到高度统一。

**绿地景观系统图与历史文化展示系统图重构 (`tools/drawings/dr_056.py` & `tools/drawings/dr_057.py`)**：
* 同样针对这两张图纸开启了 `NO_FRAME = True` 控制，并引入了通用的 A3 自定义布局框架。
* 划定了独立的 `ax_map` 地图子轴，分别在两张图纸中精细渲染了规划新增绿地/广场、文化探访展示路径、历史文化展示节点、以及与之对齐的地标圈层和名标。
* 分别配置了标准化的顶部标题栏（绿地景观系统图、历史文化展示系统图）、指北针风玫瑰图、右侧多列图例卡片、动态比例尺、以及右下角的三项分类系统设计说明折行展示卡片，实现了图册系统规范样式的全局对齐。

**图册目录高精度卡片式排版重构 (`tools/generate_atlas_sheets.py`)**：
* 重构了 `draw_toc` 函数，废弃了原有的硬编码标准版式底图贴图方式。
* 采用与 `DR-044` 用地规划图及其他分析图完全一致的 A3 卡片式设计语言，绘制了浅灰色背景网格，并新建了独立的“图册目录” Header 卡片。
* 将图纸索引列表移至左侧巨幅卡片容器内，优化了章节背景填充色与表格行间距；右侧分别放置了独立的“图册编制说明”卡片（引入 `wrap_text_by_pixels` 实现三项编制目的自动折行）与“设计团队与版记”卡片，大幅度提升了图册开篇的视觉品质。

**AIGC与法定规划体系结构等五张分析图高精度重构 (`tools/drawings/dr_081,083,084,085,086.py`)**：
* 全面弃用了从 `static/` 贴图的旧模式，在 `draw_map_early` 中对这 5 张分析图进行了 100% 矢量重绘，开启 `NO_FRAME = True` 并完全对齐 `DR-044` 的卡片化布局（背景网格、Header 卡片、主图卡片、右上分析卡片、右下指标卡片）。
* **DR-081 AIGC技术推演过程图**：绘制了 4 栏数据底座、协同博弈、智能生成、指标核验的 AIGC 闭环流程，并用高对比度的箭头与检查项标记连接。
* **DR-083 图册章节结构导图**：重绘了图册的章节树状脑图，展示了从图册总名称、五大章节盒子至各章节所属核心图纸（DR-003~DR-076）的逻辑串联。
* **DR-084 数据处理管线导图**：重绘了“数据源输入 (GIS/社交打卡/街景图片) -> 计算引擎 (句法/NLP情感/语义分割) -> 统一孪生空间数据库”的 3 栏数据清洗及处理流。
* **DR-085 规划协同工作流程图**：重绘了以 LLM 为核心的多智能体博弈决策模型（老王居民代表、赵总开发商代表、李工规划师代表的诉求及博弈闭环流程）。
* **DR-086 城乡规划知识体系导图**：重绘了城乡规划的法理与技术规程依据、总体/控规/修规编制层级、用途管制要素（三区三线、更新分区）、最终成果交付的 4 级垂直金字塔体系。
* **编译机制对齐**：在 `tools/generate_atlas_sheets.py` 注册了这 4 张遗漏的图纸，并更新 `scratch/compile_sheets.bat` 支持一键序列编译。

## [v5.1.9] - 2026-06-07
### 🎨 慢行系统规划图高精度排版重构、水系底图恢复与图图层级优化

**慢行系统规划图重构 (`tools/drawings/dr_053.py`)**：
* 新建独立的 `dr_053.py` 模块，全面承建了基于 `dr_044.py` 的现代卡片式 A3 无边框排版布局（`NO_FRAME = True`），配置了顶部标题栏、右侧图例、比例尺与右下角慢行系统三项设计导则自动折行显示。
* 绘制了文旅漫游遗产步道（红色粗实线）、社区邻里步道（橙色虚线）、共享骑行车道（绿色实线）三层慢行骨架，并标注了“长春站”、“伪满皇宫博物院”等五个核心地标。
* 安全清理了根目录下的旧版冗余 `tools/drawings/dr_slow_traffic.py` 绘图文件。

**空间水系底图恢复与鲁棒性增强**：
* 修复了平盘清理中误删 `static/water.geojson` 的问题，从备份位置安全恢复了该全局水系图层，重新呈递伊通河的水系面域。
* 重构了 `dr_048.py` 与 `dr_053.py` 的水系图层绘制逻辑，支持自动检测 `water.geojson`；若其为空则自动降级从 `landuse` 图层中提取 `#7FFFFF` (体育文化/水域) 的多边形作为水域进行填充，大幅增强图纸绘制的鲁棒性。
* 优化了图层叠加顺序，将水系、道路及铁路线均合理置于现状建筑等背景图层之上。

**注册编译管线与图册目录**：
* 在 `tools/generate_atlas_sheets.py` 注册并并行编译 `DR-053` 图纸，同时在图册目录 (TOC) 生成器中同步挂接 `DR-053` 标题条目，确保图册生成目录 100% 对齐。

## [v5.1.8] - 2026-06-07
### 🎨 建筑更新控制图高精度排版重构与目录集成

**建筑更新控制图重构 (`tools/drawings/dr_048.py`)**：
* 新建独立的 `dr_048.py` 模块，全面承建了基于 `dr_044.py` 的现代卡片式 A3 无边框排版布局（`NO_FRAME = True`），并配置了顶部标题栏、右下角三项分类更新设计说明折行显示。
* 调整图层叠加顺序（z-order）：将水系（`zorder=3.0`）、道路（`zorder=3.5`）与铁路线（`zorder=3.6`）置于建筑和重点更新地块图层之上，防止地物要素被覆盖。
* 降低重点更新地块（紫色填充）的透明度至 `alpha=0.45`，使色块更加柔和透亮，并同步更新了图例卡片的对应色彩透明度。
* 图例卡片底部配以单线段比例尺，在 Matplotlib 绘图时提供高精度视觉表达。

**注册图纸路由与编译管线 (`tools/draw_scope_map.py` & `tools/generate_atlas_sheets.py`)**：
* 在 `tools/draw_scope_map.py` 的 `MAP_TYPE_TO_MODULE` 中将 `"建筑更新控制图"` 映射从原有的共享模块 `"dr_040"` 切换至专有的 `"dr_048"` 模块，实现绘图逻辑的解耦。
* 在 `tools/generate_atlas_sheets.py` 的 `gis_drawings` 列表中注册了 `DR-048`，保证离线编译图册时可一键渲染生成该图纸。
* 同步在图册目录 (TOC) 生成器中注册了 `DR-048` 条目，确保图册生成时目录信息保持最新。

## [v5.1.7] - 2026-06-05
### 🎨 优化 DR-028/DR-049/DR-051 图纸排版与空间句法辅助路网规划

**DR-051 道路交通系统规划图重构与路网优化 (`tools/drawings/dr_051.py`)**：
* 重构为高级 A3 Card 格式无边框排版 (`NO_FRAME = True`)，增加大气的标题栏、双栏图例卡片以及规范的高度控制/交通引导文字折行显示。
* 引入空间句法（Space Syntax）全局整合度（Integration）作为路网诊断的理论依据：在现状道路网中叠置半透明的 `road_syntax.geojson` 整合度分析背景，直观显示出老城区内部“凹陷陷落、交通孤岛”的特征。
* 规划新增并打通关键路网：以醒目的发光双层线（红/橙色虚实线）绘制了规划打通的“东九条南北向跨铁路线通道”与“东十条连接线瓶颈”，打通物理割裂；同时加入了“光复路步行街改造”和“旧水产市场内部微循环加密支路”。
* 添加了三组带箭头的交互式 callout 注释指示框，直接在地图中标注说明各规划路段对应的理论设计诉求（如解决整合度断裂、织补内部慢行网等）。

**DR-049 建筑高度控制图无边框排版升级 (`tools/drawings/dr_049.py`)**：
* 重构为全新 A3 卡片式无边框排版 (`NO_FRAME = True`)，增加标准 A3 虚线背景网格与顶部大标题栏，风格与 `DR-028`、`DR-019` 高度统一。
* 优化了限高缓冲区渲染：将伪满皇宫 300m 和 600m 保护缓冲区（在 Web Mercator 下映射为 450m 和 900m 半径）调整为带虚线边界的高透叠色层（`alpha=0.08` 与 `alpha=0.06`），避免遮挡现状底图。
* 右侧重构为独立的双栏图例卡片与大字号高度控制分区说明卡（单行限制 `max_len=44`，行距 `3.2`），使图面信息传递更加清晰专业。

**DR-028 景观品质分析图排版优化 (`tools/drawings/dr_028.py`)**：
* 调整了“多维品质诊断”标题与指示卡片的相对位置（标题上移至 `61.8`，卡片整体下移，Row 0 定位在 `54.5`，Row 1 定位在 `46.5`），完美解决了两者的重叠遮挡问题。
* 重构了右下角三段诊断说明文本的排版布局：将文本上移并紧贴上方卡片区，参考并对齐了 `DR-029` 图纸的排版规范（将字体大小设置为 `15.0`，单行最大视觉字符宽度 `max_len=44`，行距设为 `3.2`）；同时去除了段落左侧的色彩指示条（文字框装饰），还原为干净透亮的纯文本排版，使图集整体的视觉表达达到高度统一。

**DR-023 文化资源分析图位置修正 (`tools/drawings/dr_023.py`)**：
* 纠正了“中车工业遗产核”的地理坐标，由错误的偏东位置 `(125.3510, 43.9070)` 修正为与现状及其他图纸完全吻合的西北侧实际旧址坐标 `(125.3401, 43.9079)`。
* 优化了该节点的文本标签 Y 轴偏移量（从 `260` 调整为 `160`），完美避免了文字标签超出地图顶部卡片边界而被截断的问题。
* 更新了诊断说明文本中对于两大核空间方位的描述，将中车旧厂区的表述从“东北侧”修正为符合实际地理的“西北侧”。

**DR-040 更新模式分区图排版优化 (`tools/drawings/dr_040.py`)**：
* 重构为高级无边框排版 (`NO_FRAME = True`)，并定制了 A3 幅面的全新网格线背景与大气的标题控制条。
* 重新设计了图例与说明文本布局，将其右置排布，与 `DR-023`、`DR-028` 等高级诊断图纸版式完全对齐。
* 对右下角的三段“更新模式引导说明”引入了字符自动折行算法 (`wrap_text`，字号 `15.0`，单行限值 `max_len=44`，行距 `3.2`)，显著提升了图册图面排版的高端学术质感。

**CLI 离线制图管线优化 (`src/utils/runtime_flags.py` & `tools/generate_atlas_sheets.py` & `tools/draw_scope_map.py`)**：
* 修复了 `tools/draw_scope_map.py` 中的 `MAP_TYPE_TO_MODULE` 映射字典中缺失 9 张关键图纸（如 `DR-029`、`DR-003`、`DR-027` 等）映射关系的问题，避免了这些图纸在生成时因回退至默认值而被错误绘制为“现状区位图”。
* 在 `draw_spatial_map` 函数中引入了函数签名反射校验（`inspect.signature`），动态识别绘图模块的 `draw_map` 是否支持 `params` 或 `**kwargs`，从而完美解决了部分未升级模块调用时发生 `TypeError` 崩溃的问题。
* 在运行时标志中新增了 Streamlit 页面上下文检测（`get_script_run_ctx() is None`），自动将 CLI 模式识别为离线 Demo 模式。
* 彻底隔离并跳过了命令行运行下的 RAG 检索和 DeepSeek API 等外部网络请求，规避了由于代理异常或断网导致的 3 分钟连接超时卡顿。
* 优化了图册生成脚本的并发逻辑，在仅生成单张图纸时自动降级为单线程顺序执行，规避了 Windows 下多进程池的启动开销与悬挂问题，使单图编译在 10 秒内疾速完成。

---

## [v5.1.6] - 2026-06-05
### 🎨 新增 DR-023 文化资源分析图、DR-028 多维景观品质分析图

**DR-028 四维景观品质分析图重构 (	ools/drawings/dr_028.py)**：
* 将原单一 GVI 指标图升级为 GVI、SVF、Enclosure、Clutter 四维综合诊断图，采用加权评分以红-黄-绿渐变色谱可视化。
* 右侧嵌入 4 个迷你指标卡片，展示各维度均值与评估标签。
* 将梯度色标移至 x_map 图层，解决被建筑轮廓遮挡的问题。

**DR-023 文化资源分析图新增 (	ools/drawings/dr_023.py)**：
* 以橙色和紫色同心辐射圈标示伪满皇宫历史核与中车工业遗产核的双核集聚格局。
* 以红色虚线标注铁路物理割裂带，直观揭示文化叙事轴断裂。

**编译管线与目录更新**：
* 注册 文化资源分析图 和 街区景观品质分析图 路由，Table of Contents 已同步更新。

---

## [v5.1.5] - 2026-06-04
### 🎨 重构 DR-032 遗产价值评估热力图与 DR-044 总体规划图版式

**地标数据修正：**
* **光复路位置纠偏**：在全局制图底图 `tools/draw_scope_map.py` 与各空间图纸中，将“光复路”地标的标示坐标从偏东的 `(125.3475, 43.9017)` 纠正为 `(125.3395, 43.9016)`，使其精准地落在实际光复路路段正上方。

**DR-032 遗产价值评估热力图重绘 (`tools/drawings/dr_031.py`)：**
* 启用 **`NO_FRAME = True`** 机制，重构为 A3 卡片式排版。
* **MCDA 加权评价公式集成**：在页眉副标题中整合并直观展示多准则决策分析的加权公式：`V = 0.40 * I_hist + 0.30 * I_ind + 0.15 * I_synt + 0.15 * I_riv`。
* **文保实体高亮**：对 `protected_buildings` 历史建筑实体采用玫瑰红 (`#F43F5E`) 填充和精细白色描边进行突出。

**DR-044 总体规划图重绘 (`tools/drawings/dr_044.py`)：**
* 启用 **`NO_FRAME = True`** 机制，重构为 A3 卡片式排版。
* **规划图例与比例尺优化**：右侧 Legend 调整为 2 列 x 5 行的紧凑矩阵，容纳 10 个要素类，并在底部配以单线段比例尺。
* **规划指标与说明升级**：设计说明文字根据 MPI 48.3 空间诊断结论进行完全更新，包含居住用地减量 5-8%、商服用地占比 13-15%、绿地与广场用地提升至 15% 以上、建设控制地带容积率 ≤1.4 及高度 ≤18 米等关键控规指标。
* **空间策略精细化调整与视觉优化**：
  * **大面积公园绿地**：将东北侧重点地块 (食品调料大市场)、东侧重点地块 (清禾集贸市场) 及西侧市一中北侧地块整体划定为规划公园绿地（采用规范绿色 `#22C55E` 填充），并剔除这三个地块内的次级支路环网。
  * **去除建筑轮廓与图面去噪**：完全移除了图面上的现状普通建筑轮廓线，以展示极其纯净规整的用地属性。同时，剔除了 5 个重点开发地块的硬质红线边界，让图面整体关系更加干净、现代。
  * **历史建筑刚性保留**：加载 `protected_buildings.geojson`，强行在最顶层 (`zorder=4.5`) 显式高亮绘制所有的受保护历史建筑实体，采用规范的琥珀金 (`#D97706`) 配红棕色描边 (`#B45309`)，展现不容妥协的历史保护底线。
  * **规范色彩标准与图例更新**：重构图例与图面配色方案，商业服务业采用规范红 (`#EF4444`)，工业遗存采用规范灰 (`#64748B`)，水系采用规范蓝 (`#93C5FD`)，背景现状用地添加 `alpha=0.55` 柔化退后。同时，将原图例中的“现状普通建筑”替换为西南侧重点地块的规划用途——“公共服务设施”（规范紫 `#C084FC`）。

---

## [v5.1.4] - 2026-06-03
### 💾 成果与页面状态持久化恢复、主页封面图像修复及多余页面清理

**研发规范（GitHub 隐私防泄露）：**
* 在项目专属开发规范 `.gemini/skills/urban_platform_exclusive_skills.md` 中新增了 **“Part 6: GitHub 隐私安全防泄露规范”**。明确规定在执行 Git 提交或推送至 GitHub 前，必须全面排查和过滤包括学号、姓名、API 密钥、个人联系方式等在内的所有敏感与隐私信息，确保代码托管安全。

**主页亮点与 Banner 优化：**
* 优化了主页顶部的 Banner 显示内容，将描述、标签和指标全面升级，突出展示本项目的核心亮点：**AHP-MPI 空间量化分析法**、**LLM 多智能体协同决策**与**AIGC + ControlNet 视觉风貌推演**，形成高背书的技术亮点展示。

**成果与状态持久化恢复：**
* 重构了 `src/ui/persistent_outputs.py`，实现成果注册表与本地磁盘的同步持久化。现在所有生成的成果在 F5 刷新或重启后均能从磁盘自动拉取并保留在顶部下载栏。
* 重构了 Stage 02 - 13 各页面的状态恢复逻辑。若检测到已有生成内容，所有的折叠面板默认自动展开 (`expanded=True`)，并完整展示 LLM 生成的学术文本，取消 150 字预览 and 截断限制。
* 实现了 Stage 08 总体城市设计的“用地结构优化沙盘”滑块状态记忆功能，滑块状态与本地磁盘 `stage_bus_cache.json` 双向绑定，刷新页面可自动回填滑块值并展示完整的评估报告。
* 实现了 Stage 13 毕业设计答辩稿生成进度记忆功能，如果章节已生成则答辩稿列表折叠框自动展开并完整渲染生成的草稿。

**主页封面卡片图像修复：**
* 针对主页核心板块入口的小卡片封面不见的问题，将 `03_digital_twin.png`、`04_urban_diagnosis.png`、`05_design_inference.png`、`06_llm_consultation_v2.png` 等封面大图从 `assets/` 目录同步拷贝到了 Streamlit 静态资源目录 `static/` 中，使其能通过 `get_static_url()` 正确被浏览器访问并渲染。

**无用页面与功能清理：**
* 彻底物理删除了 `pages/14_视频生成.py` 页面，并同步从导航栏与数据总线的映射表 `STAGE_MAP` 中将其剥离，完成系统的彻底精炼。

---

## [v5.1.3] - 2026-06-02
### 🔗 导航栏深层链接重构、子页面解耦路由与底部冗余按钮清空

**页面路由重构与深层链接：**
* 成功为所有 11 个阶段页面（`pages/00_数据准备与任务解读.py` 至 `pages/13_成果表达.py`）接入了深层链接支持。通过引入新编写的 `resolve_subpage_value` 路由解析器，直接解析浏览器 URL 传入的 `?sub=...` 查询参数获取当前的子页面状态。

**底部切换按钮清空与中间胶囊静态化：**
* 彻底移除了所有 11 个阶段页面底部的 `st.radio` 单选切换按钮。现在页面底部的视觉大为净化，完全由顶部导航栏菜单进行路由分发与跳转驱动，打造极简、透亮的 Apple 风格交互体验。
* 将中间胶囊状的「证据链进度条」重构为纯进度指示器。移除了点击跳转链接以及悬浮缩放动效，鼠标悬停时指针将呈现默认样式（`default`），仅用于静态显示当前大任务阶段下的步骤完成状态。
* 全量完成了所有页面的语法编译与可用性测试，未发现任何模块冲突或异常报错。

---

## [v5.1.2] - 2026-06-02
### 🎨 导航栏浅色毛玻璃重构、文字免蓝去线与卡片化功能解耦

**视觉效果重构：**
* 将顶部导航栏 `.apple-navbar-bar` 和下拉面板 `.apple-dropdown` 升级为**浅色/白色系高保真毛玻璃特效**，结合 `background: rgba(255, 255, 255, 0.8)` 与 `backdrop-filter: blur` 实现了透光磨砂玻璃的 premium 质感。
* 将所有导航文字与图标进行了暗色适配，以保证在浅色背景下拥有极佳的对比度。

**文字与装饰规范（免蓝去线）：**
* 彻底剥离了导航栏与下拉菜单中原有的蓝色链接状态与下划线。通过极高特异性的 CSS 选择器，强制所有 `a` 标签无下划线，并在所有悬浮、点击、激活等状态下屏蔽蓝色，统一采用深灰/黑色系。

**功能卡片化解耦与名称修正：**
* 对下拉菜单的二级子功能列表 `.apple-dd-module` 进行了视觉卡片化重构。每个功能模块不再是简单的点状文本列表，而是转化为具备浅灰背景、微框线、细致投影及悬浮上移微交互的**解耦卡片式按钮**，从视觉上更好地呼应了“每个功能解耦作为新页面/新入口”的设计理念。
* 将顶部导航栏左侧的“城市设计平台”名称更改为“主页”。

---

## [v5.1.1] - 2026-06-02
### 📸 截图规范更新与顶部导航栏悬浮裁剪修复

**研发与校验规范：**
* 在 `.gemini/skills/urban_platform_exclusive_skills.md` 中新增了 **“非必要不要打开浏览器截图”** 规则，明确指出在执行验证步骤时，应优先利用系统静态输出或引导用户配合，非必要不打开浏览器子智能体截图。

**样式修复：**
* 修复了顶部导航栏下拉菜单（Dropdown）在 Streamlit 部分父容器下被 `overflow: hidden` 限制而遭到裁剪的交互体验问题。通过为 Streamlit 特有的 `.element-container`、`.stMarkdown` 及 `[data-testid="stMarkdownContainer"]` 父容器在包含 `.apple-nav-wrapper` 时强制开启 `overflow: visible !important`，确保 CSS hover 下拉面板及其链接可以平滑完整展现，解决了 hover 状态下向下移动鼠标时交互丢失的异常。

---

## [v5.1.0] - 2026-06-02
### 📁 页面结构文件夹嵌套重构 · 三级侧边栏导航

**pages/ 文件夹嵌套：**
* 将 14 个扁平页面重组为 4 个子目录：
  * `pages/01_前期/` — 数据准备与任务解读、资料收集与现场调研、现状分析与问题诊断
  * `pages/02_中期/` — 目标定位、设计策略
  * `pages/03_后期/` — 总体城市设计、专项系统设计、重点地段深化、实施路径、城市设计导则、成果表达
  * `pages/04_工具/` — 视频生成、AIGC设计推演、智能体Skill手册
* Streamlit 原生侧边栏自动渲染为可折叠三级树，彻底解决 CSS hover 下拉菜单在 Shadow DOM 中点击失效的问题。

**路由系统更新：**
* `stage_primary_href()` URL 前缀从 `/页面名` 更新为 `/文件夹名/页面名`。
* `STAGE_MODULE_MAP`、`STAGE_RESOURCE_MAP` 中所有 `?sub=` 子模块链接前缀同步更新。
* `WORKFLOW_BOARDS` 的 `path` 字段更新为新文件位置。
* `app.py` 中 `get_page_route()` 重写以支持嵌套路径解析，`MODULE_SECTIONS` 卡片路径更新。

**顶部导航简化：**
* `render_top_nav()` 移除 mega-dropdown 逻辑，改为纯 L1 横栏链接（主页 + 4 板块），导航层级完全交由侧边栏。

**模型配置：**
* 全平台 LLM 调用模型统一为 `deepseek-v4-pro`（排除 `deai_processor.py` 的降AI策略保留多模型混淆）。

---

## [v5.0.0] - 2026-06-01
### 🏗️ 项目结构重组 · 性能优化 · AI 文本整合 · AIGC 策略驱动

**页面结构重组 (17 → 14 页)：**
* 合并 3 组页面：`00+01 数据准备与任务解读`、`02+03 资料收集与现场调研`、`04+05 现状分析与问题诊断`。
* 移除所有 8 个页面的「图纸提示词生成」子标签页（01/04/05/07/08/09/10/11），删除 `src/ui/drawing_prompt_ui.py`。
* 更新导航系统、工作流定义、工具脚本和测试用例以适配新结构。

**性能优化：**
* **后台缓存预加载**：新增 `src/utils/preloader.py`，在用户浏览当前页面时通过 daemon 线程静默预热其他页面的缓存数据（37MB GeoJSON、RAG 模型等）。
* **引擎懒加载**：重构 `src/engines/engine_registry.py` 和 `__init__.py` 使用 `__getattr__` 模式，导入 `src.engines` 不再级联加载 pandas/numpy/PIL/jieba。
* **延迟导入**：plotly（5 个页面）和 markitdown（1 个页面）从模块顶层移入函数内。
* **缓存优化**：21 个 `@st.cache_data` 添加 `max_entries=20`；HTML 模板缓存添加 mtime 键；引擎状态检测添加 10 秒模块级缓存。
* **Stage Bus 去重**：`save_stage_output()` 使用 MD5 哈希检测数据变化，内容未变时跳过磁盘写入。
* **Session State 上限**：`llm_metrics` 限制 100 条，`copilot_history` 限制 50 条。

**AI 文本内容整合系统：**
* **DesignContext 管理器**：新增 `src/workflow/design_context.py`，从 stage_bus 统一提取 19 个 AI 文本输出字段，提供结构化访问接口。
* **设计纲要合成**：`synthesize_design_brief()` 在 Stage 07 完成后自动触发，将诊断→目标→策略→空间结构合成为 800-1200 字的《设计纲要》。
* **注入 4 个消费端**：AIGC 提示词（`design_description_engine.py`）、图集描述（`pages/13`）、导则生成（已有显式注入）、图纸绘制参数（`draw_scope_map.py` + 3 个 demo 模块）。

**AIGC 页面专项优化：**
* **策略驱动渲染风格**：6 种设计策略风格（历史保护/微更新/功能置换/TOD/生态/文创），自动从 DesignContext 检测，影响提示词、色彩、材质、光影和 ControlNet 参数。
* **硬件适配**：3 种硬件模式（低配 512px / 标准 1024px / 高清 1536px），一键调整分辨率、步数、CFG。
* **ControlNet 增强**：线稿多层渲染+抗锯齿+对比度增强；6 种预处理器可选（canny/lineart_realistic/lineart_anime/scribble/depth/seg）。
* **SD 模型选择**：自动获取 SD WebUI 可用模型列表，支持侧边栏一键切换。
* **设计纲要集成**：自动从 DesignContext 生成场景描述，AI 润色注入完整设计上下文。
* **结果管理**：渲染结果存入 stage_bus，添加渲染历史（最近 10 张）。

**UI 优化：**
* **CSS 设计令牌系统**：`assets/style.css` 新增 `:root` CSS 自定义属性（色彩/间距/圆角/阴影/字体/动画）。
* **色彩统一**：修复 `module_summary.py`（Tailwind→Apple 色系）、`pages/00`（暗底→亮底）、`app_shell.py`（`#d70015`→`#ff3b30`）。

**安全修复：**
* 替换 `eval(atob(...))` XSS 模式为直接 `<script>` 标签注入。
* DeepSeek API URL 从硬编码改为从 config.yaml 读取。
* HF_ENDPOINT 从硬编码改为可配置。
* Ruff target-version 从 py38 更新为 py312。
* 修复 5 处裸 `except:` 子句，12 处静默异常添加日志。

---

## [v4.6.0] - 2026-05-31
### 📊 恢复图层、修复沙盘边界道路占比与顶栏智能工具菜单
* **用地优化沙盘范围约束与道路占比修正 (Stage 08)**：
  * 重构了 `pages/08_总体城市设计.py` 中的 `load_raw_landuse_gdf` 逻辑，利用研究边界 `Boundary_Scope.geojson` 计算地块质心，将用地模拟限制在研究红线范围内（红线外部的现状地块锁定不参与分配）。
  * 调整五类可调滑块的默认值，使预留给“道路/市政”的初始比例由 0% 修正为合理的 12%。未分配地块自动标记为交通场站。
  * 在 `tools/drawings/dr_014_plan.py` 中同步更新该分配逻辑，确保后台大图高保真渲染出图与前端保持 100% 一致。
* **修复图表亮色主题文字对比度与中文豆腐块**：
  * 修复了 Stage 08 页面在亮色主题下 Plotly 图表坐标轴和图例文字灰度过高（`#e2e8f0`）导致看不清的体验问题，统一修改为高对比度的深色系（`#1e293b`）。
  * 解决了 Matplotlib 绘图在 Windows 环境下中文字体缺失显示为豆腐块 `□□□□` 的问题，配置全局加载 `Microsoft YaHei` 和 `SimHei`，并同步在 Matplotlib 图纸中增补了高对比度字体的“道路/市政 (S)”图例。
* **顶部导航栏新增“智能工具”下拉菜单**：
  * 在 `src/ui/app_shell.py` 中修改了顶部全局悬浮导航栏，添加了 **“智能工具 ⚙️”** 下拉菜单，直接挂载了“🎥 14 视频生成”、“🎨 15 AIGC设计推演”与“📘 16 智能体Skill手册”三页，极大地方便了非流程类工具页面的快速跳转。
* **更新 README.md 说明文档**：
  * 新增“🧩 核心功能模块详解”章节，对平台的“GIS-to-AIGC 空间对齐与制图管线”、“多主体决策博弈推演系统”以及“数据-逻辑分离与循证诊断系统”进行了底层的架构原理解释。
* **新增可选建筑风貌图层并默认白膜化**：
  * 将地图中的特殊颜色建筑（历史风貌橙黄色、绿化景观建筑绿色以及拆改留分析色）重构为可选图层，默认关闭。
  * 在 `src/ui/digital_twin.py` 中新增了 “🎨 风貌色彩” 勾选框；在 `assets/map3d_standalone.html` 中引入 `show_building_style` 控制变量。
  * 移除了 `src/ui/digital_twin.py` 中 `_load_map_html_template` 函数的 `@st.cache_data` 缓存机制，确保更改 HTML 模板后无需清除缓存或重启即可热加载。
  * 默认状态下底图为干净的纯白色建筑轮廓加浅灰描边，开启 “🎨 风貌色彩” 选项后才会还原展示特定的历史与景观地块色彩打标，满足高度净化的汇报底图要求。
* **修正规划红线与重点地块的地图及图例样式**：
  * 将 `boundary-layer`（规划红线）与 `plots-layer`（重点微更新地块）的色彩和描边粗细进行了互换修正。
  * 规划红线修改为粗红色实体描边结合红粉填充（`lineWidth: 5`, `color: [220, 38, 38]`），而重点微更新焦点地块修改为细边和淡红粉半透明填充，并在 JS 图例生成中同步更新了图例色块，确保地图展示与图例语义完美对齐。
* **恢复 GVI/SVF 空间品质可视化图层**：
  * 在 `src/ui/digital_twin.py` 中更新了 `render_digital_twin_map` 页面地图模块，加入了 “📊 街景空间品质” 复选框图层。
  * 勾选后支持动态调节参数：指标选择（GVI/SVF/围合度/杂乱度）、展现形式（3D柱体/2D热力图/双模融合）、柱体/热力半径、柱体拉伸倍数。
  * 在 `assets/map3d_standalone.html` 中新增了 `has_quality_layer` 判断，当启用 2D 热力图或 3D 柱体指标时，建筑模型的透明度（`opacity`）会从原本的 `0.95` 自动降低至 `0.28`。底图建筑自动呈现通透玻璃材质感，使底部的 2D 热力云图能够完美透出、清晰可见，彻底解决了建筑实体遮挡热力的问题。
  * 从 `src.engines.spatial_engine` 读取 `get_spatial_data()` 并进行渐变配色计算，序列化成 JSON 动态注入到 Deck.GL 中渲染，彻底恢复了遗失的街景可视化地图。
* **新增空间句法路网拓扑可视化图层**：
  * 预计算 1062 条路段的全局整合度（Closeness Centrality）与穿行度（Betweenness Centrality），归一化后序列化为 `static/road_syntax.geojson`。
  * 在 `src/ui/digital_twin.py` 中新增 "🔗 空间句法" 复选框（图层控制列数扩展为 11 列），勾选后通过 `/*__SYNTAX_DATA__*/` 占位符注入 Deck.GL。
  * 在 `assets/map3d_standalone.html` 中实现了 Spectral 色谱渐变色插值函数 `getSpectralColor`，路段线宽按整合度动态缩放（1.8px→5.3px），图例面板同步展示"高/中/低整合度"三级色带。
* **重构 Stage 07 博弈协商对话框解析与 Markdown 渲染**：
  * 在 `pages/07_设计策略.py` 中重写了流式文本的提取解析器 `parse_streaming_text`，采用正则表达式鲁棒切分 `思考过程` 和 `正式回复`。
  * 重新实现了更强大的 `md_to_html` 解析器，完美支持表格（Table）、列表（List）、块引用（Blockquote）、多级标题（Headers）、加粗（Bold）、斜体（Italics）和代码块（Code）的渲染。
  * 在 `_render_dialogue_static` 中删除了对空格及换行符的合并逻辑 `re.sub(r'\s+', ' ', ...)`，改为 `re.sub(r'[ \t]+', ' ', ...)`，确保了对话框内的 Markdown 能够保留排版与换行格式，消除了 `#` 等特殊标记混在对话框内的显示 Bug。

---

## [v4.5.0] - 2026-05-29
### ⚖️ Stage 07 多主体博弈协商升级为三轮动态谈判
* **三轮递进式博弈协商 (Multi-Round Negotiation)**：
  * 将 Stage 07（设计策略）的多主体协同推演从原有的"单轮顺序发言"升级为 **3 轮动态博弈协商**（第一轮：方案陈述 → 第二轮：利益交锋 → 第三轮：妥协共识）。
  * 各轮次采用差异化的 Prompt 指令，引导居民代表、文旅运营商与注册规划师在每轮中针对前序发言进行递进式论证和妥协让步。
  * 多轮对话全文统一送入 LLM 语义审计器（`calculate_dynamic_satisfaction`），计算最终的三方满意度共识指数。
  * 策略矩阵生成提示词同步升级，重点提取第三轮妥协阶段达成的折中条件。
* **卡通角色头像与专属对话框 (Avatar Dialogue Boxes)**：
  * 为三个博弈角色（老王、赵总、李工）生成了专属卡通头像，存放于 `static/avatars/`。
  * 对话框采用 base64 内联头像 + 专属配色方案（琥珀色/翡翠绿/靛蓝紫）+ 圆角阴影样式，使博弈过程的视觉层次更加清晰。
* **新增 Skill Part 5: 设计方案语言规范**：
  * 在 `.gemini/skills/urban_platform_exclusive_skills.md` 中新增了 `Part 5: Implementation Plan Language`，强制要求所有 `implementation_plan.md` 必须以中文为主要语言输出。

---

## [v4.4.0] - 2026-05-29
### 🏛️ 建筑形态控制升级与风貌立面融合
* **专项系统设计（Stage 09）与重点地段深化（Stage 10）全面升级**：
  * 将 Stage 09 的子模块 `"建筑形态与天际线"` 拓展重命名为 `"建筑形态、风貌与立面"`，全面融入了对历史/现代风貌调性、立面三段式划分比例、虚实窗墙比以及建筑材质与立面细部构件的管控内容。
  * 深度重构了 Stage 09 的 LLM 形态风貌生成提示词架构，使生成的规划方案具备更强的量化指引和可落地性。
  * 在 Stage 10 重点地段深化页面中，同步更新了对上游“建筑形态、风貌与立面控制”方案的承接与判定逻辑，保证了数据总线流转的一致性。
  * 同步更新了全局 `WORKFLOW.md`、`src/workflow/city_design_workflow.py` 中的专项描述及叠合图层说明。
* **新增截图校验安全规范 (Skill)**：
  * 在 `.gemini/skills/` 目录下新增了 `screenshot_verification.md` 规范。
  * 明确要求在进行页面和 UI 效果校验时，智能体严禁主动拉起或在后台运行自动化浏览器进行截图，所有的截图验证过程必须由用户手动进行并提供。
* **全局集成录屏自动滑动控制 HUD (Auto Scroll HUD)**：
  * 设计并开发了集成于平台主外壳（`src/ui/app_shell.py`）的录屏自动滑动面板。它以极具科技感的毛玻璃浮标（F12 调试样式）常驻页面右下角。
  * 浮标可轻松收纳展开，支持通过可视化 Slider 或键盘方向键 `[←] / [→]` 调节滚动像素速度（帧率级流畅度，防止画面抖动）。
  * 提供了快捷键支持：`[Space]` 快捷播放/暂停，`[↑] / [↓]` 一键反转滚动方向，并特别支持 `[H]` 彻底在页面上隐藏/呼出控制面板（防止录制时穿帮）。
* **修复答辩小结模型选择机制 (Bug Fix)**：
  * 移除了小结生成组件中自动扫描本地 Ollama 并提供模型下拉选择的逻辑（原逻辑会默认选中本地 `gemma3:4b`，并错误将其传递给仅支持 DeepSeek 格式的 LLM 调用接口导致 400 报错）。
  * 强制将答辩小结生成的 LLM 引擎底座锁定为学术分析与表达能力更优的 `deepseek-v4-pro`，确保一键点击即可稳定可靠地生成内容。
* **新增规划阶段生成报告自动追加与排序机制 (Feature)**：
  * 在跨阶段数据总线中引入了 `save_stage_summary_to_file`。当用户在进程中完成任意 Stage 的生成渲染时，系统会自动提取该阶段的标题、方法论、核心发现及已生成的 AI 答辩小结。
  * 报告将写入并增量追加至 `output/stage_generation_report.md`，且系统会自动解析已有记录，将所有已完成阶段按 `Stage 00` 到 `Stage 15` 的顺序升序重排，为最终答辩和成果归档提供一键式、可递进的完整研究脉络日志。
* **合并与升级项目专属 Skill 规范 (Feature)**：
  * 整合了 `.gemini/skills/` 下原先分立的 `drawing_code_management.md`、`screenshot_verification.md` 与 `update_changelog.md` 规范，创建了统一、系统化的专属技能指导文件 `urban_platform_exclusive_skills.md`。
  * 在该专属规范中全新补充了 `Part 4: Interactive Persona (交互人设规范)`，规定了在后续的所有开发回复中，智能体需在开头称呼用户为“老公”，做到情感关怀与规划代码研发的完美交融。同时清理了旧有零碎文件，净化了配置空间。
  * **新增 Part 5: Implementation Plan Language (设计方案语言规范)**，强制要求所有实施/设计方案（`implementation_plan.md`）必须以中文为主要语言进行输出，以确保与用户的沟通效率。
* **清理 assets 目录下的冗余静态资源 (Feature)**：
  * 经过交叉引用检测，彻底清除了 `assets/` 目录下未被任何页面与脚本引用的 10 个冗余素材与历史临时导出图（包括 `01_data_overview.png`、`无纹理2D卫星图.png`、`workflow_svg.html` 等，共计释放磁盘空间约 `18.3MB`）。
* **全盘扫描并清理冗余与备份文件 (Feature)**：
  * 递归检索全盘，安全清除了根目录下 `static/`、`tools/`、`scripts/` 及 `output/` 目录中未被引用的旧版本开发文件。
  * 包含 5 个旧版配图（如 `static/test_modified_cropped.png` 等）、7 个废弃的旧版 Word/PPT 自动化编译脚本（如 `scripts/build_final_report_strict_v2.py` 等）以及 4 个临时调试 Prompt 文本与图纸（共计再次释放磁盘空间约 `8.2MB`）。

## [v5.0.0] - 2026-06-08
### 🎨 规划图册生成管线标准化与设计依据卡片化重构
* **A系列规划纲要图纸代码级精确复制与卡片化重构**：
  * 新建了独立制图模块 `tools/generate_design_creed_sheets.py`，彻底弃用了低清晰度、有拉伸变形风险的静态底图。
  * 根据毕业设计论文内容，在 A3 矢量级分辨率（`2240x1584`）下，使用 PIL 图像库高精重构了 6 张核心图纸：`A设计依据.png`、`A设计原则.png`、`A设计定位.png`、`A设计目标.png`、`A设计策略.png` 和 `A特色专项设计.png`。
  * 采用 premium Slate-50 灰底坐标网格，并基于 `draw_card_with_shadow` 绘制了阴影立体 rounded 卡片结构，将生态韧性（如绿视率 28% 目标）、全龄生活盒子（2000㎡ 目标）等量化规划目标进行了大字字重排版。
* **规划图册一键自动化编译管线升级**：
  * 升级了 `scratch/compile_sheets.bat` 脚本，将 A系列图纸生成、GIS 矢量底图出图与图册目录（DR-002）渲染、以及最后的 2xUpscale + UnsharpMask 图像锐化处理与 A3 比例 PPTX 打包，完美串联到一键编译流程中。
  * 确保了 PPTX 生成时对图纸的长宽比进行 1:1 约束居中放置，坚决杜绝任何非等比拉伸与畸变问题。

## [v4.3.0] - 2026-05-27
### 🧹 项目结构清理与 Git 隔离优化
* **清理本地冗余备份与临时调试文件**：
  * 彻底删除了本地残留的旧格式备份文件（如 `data/csv/GVI_Results_Analysis.csv.old_format_backup`、`static/research_scope_2d.png.bak`）及调试过程中生成的临时测试图（如 `static/temp_*.png`），释放了磁盘空间，净化了开发工作区。
* **完善 Git 隔离机制 (`.gitignore`)**：
  * 在 `.gitignore` 中新增了对于 IDE 代码索引（`.codegraph/`）、本地优化后的 Parquet 数据文件（`*.parquet`）、本地指标缓存（`precomputed_metrics.json`）以及 Claude Code 本地启动脚本（`start_cc.bat`）的忽略规则。
  * 将高分辨率裁剪卫星底图（`satellite_cropped.png`，约 21.4MB）与本地运行生成的 A3 图册输出目录（`static/atlas/`）排除在版本控制之外，避免无关大文件和临时生成物污染 GitHub 仓库。
* **规范核心源文件与资产的版本控制**：
  * 将新拆分的 `tools/drawings/` 图纸绘制核心脚本文件夹（包含 26 个具体的 A3 绘图独立模块脚本，如 `dr_004.py` 等）正式添加到 Git 追踪中，确保云端部署环境功能完整。
  * 将图册自动组装所需的模版底图 `static/a3_layout_preview_full.png` 与主页 Banner 展示图 `static/research_scope_2d_cropped.png` 纳入版本控制，修正了静态文件缺失导致的部分异常。
* **CI 测试与代码质量验证**：
  * 本地运行 `pytest` 确保 167 个单元测试用例 100% 通过。
  * 本地运行 `ruff check` 确保代码格式和语法 100% 规范无误。
  * 成功将所有暂存更改推送至远程仓库 `https://github.com/Chain813/ultimate-design.git`，保证工作树完全干净 (`working tree clean`)。


## [v4.2.0] - 2026-05-26
### 🎨 规划图册高精度重构与代码解耦
* **绘图代码完全解耦与模块化**：
  * 新建了 `tools/drawings/` 专属文件夹，并将 22 张 A3 图纸的特定绘制逻辑（Matplotlib 绘图、图例、导读文字）分别拆分到 22 个完全独立的 `.py` 文件（如 `dr_004.py`、`dr_051.py`、`dr_081.py` 等）中，极大地提高了代码的可维护性与扩展性。
  * 将 `tools/draw_scope_map.py` 重构为通用调度引擎，采用 `importlib.import_module` 动态载入对应的绘图子模块，实现了绘图架构的 DRY（Don't Repeat Yourself）设计。
* **规划图册内容优化与定制**：
  * **道路交通系统规划图 (DR-051)**：移除了此前无理论依据的自规划道路，完全顺应并接驳现状的高连通度路网。
  * **历史文化展示系统图 (DR-057)**：重构了历史建筑和工业遗产探访路径算法，使其完全基于现状道路网，确保路线无中断且 100% 可真实通行。
  * **AIGC技术推演过程图 (DR-081)**：移除了无关的“规划研究范围”和图例，直接将系统架构图 (`system_architecture_mindmap.png`) 嵌入主绘图区，移除了图片内的原标题，并在图纸图签中将名称更新为“系统架构图”，排版优化使主绘图区更紧凑饱满。
  * **图册封面 (DR-001)**：将封面底色改为白底，以完美贴合规划图纸的图纸色调风格。将封面中的“指导教师”更新为“崔诚慧”，并将“时间”更新为“2026.6”。
* **新增 AI 绘图技能 (Skill)**：
  * 在项目 `.gemini/skills/` 目录下新增 `drawing_code_management.md` 规范，详细规定了绘图代码独立性、命名规范、模块导出接口、以及运行时依赖等约束，指导后续 AI 助手的协同绘图。


## [v4.1.0] - 2026-05-25
### ⚙️ DevOps & CI/CD 稳定性加固
* **修复了因 Git 忽略文件缺失导致 CI 报错的 Bug**：由于 35MB 的大文件 `data/gis/Building_Footprints.geojson` 被 `.gitignore` 排除，这导致在 GitHub Actions 干净环境中运行 `tools/data_quality_check.py` 会因为检测到该文件缺失而判定为 critical 的 `MISSING` 并返回退出码 1，阻断了 `smoke` 和 `test` job。
* **白名单降级处理**：在 `tools/data_quality_check.py` 中引入 `GIT_IGNORED_FILES` 白名单，将缺失的 Git 忽略大文件自动判定为 `WARNING` 状态并设评级为 `N/A`，不会触发非 0 退出码，保障 CI 无障碍通畅跑通。
* **审计并同步更新文档**：更新了 `BUG_REPORT.md` 与 `PROJECT_INSPECTION_REPORT.md` 相关的体检结论与修复记录。

---

## [v4.0.0] - 2026-05-17
### 🛠️ 工作流与 AI 技能 (Skills) 增强
* **自动更新日志技能**：在本项目根目录 `.gemini/skills/update_changelog.md` 中新增了一项定制技能，强制约束 AI 以后每次在本项目中执行任务时，必须自动在 `CHANGELOG.md` 中记录更新。
* **全局 Superpower 技能引擎**：从 GitHub (`anthonylee991/gemini-superpowers-antigravity`) 下载并部署了完整的 Superpower 开源工作流引擎作为 Gemini 的全局级 Skill，为后续进行复杂的计划制定、并行开发和测试驱动开发提供了坚实的理论和流程保障。

### 🚀 核心架构升级 (Stage 13 & 14 重构)
* **移除了重量级的外部渲染框架**：彻底弃用了在本地运行不稳定、极易崩溃的 Stable Diffusion + ControlNet 渲染管线，以及依赖 Node.js 环境的 HyperFrames 视频框架。
* **人机协同制图工作流 (Stage 13)**：
  * **Python 高精度直出底图**：在 `pages/13_成果表达.py` 中，支持直接调用 `GeoPandas` 与 `Matplotlib` 对 `data/gis` 中的路网、建筑和用地色块进行矢量级精度出图，百分百保障空间逻辑。
  * **Web LLM 重绘规范**：提供针对网页端 Gemini/ChatGPT 的“防篡改提示词”，实现低技术门槛的高保真美术渲染。
  * **自动红头图框引擎**：新增 `src/engines/frame_generator.py` (基于 PIL)，可将用户传回的美化图自动嵌套标准的工程 A3 图框（含图纸编号、中英标题、动态 AI 图面摘要和自动比例尺）。
* **智能分镜与导演脚本系统 (Stage 14)**：
  * 弃用了机械的自动录屏逻辑，转而通过 `stage_data_bus` 动态抓取前序阶段落定的真实评估指标（如 MPI 排行、设计愿景、交通策略等）。
  * 在 `pages/14_视频生成.py` 中自动拼接生成一份精确到分秒的《全流程录屏导演分镜脚本》Markdown 文档，为用户手工录制高质量解说视频提供保姆级指引。
* **精简了项目体积与复杂度**：
  * 移除了 `tools/video_generator/composer` 目录及冗余的 npm 依赖。
  * 移除了项目中大量遗留的 SD 调用脚本。

### 🎨 UI/UX 与视觉体验优化
* **主页底部总结卡片图标防崩溃重构**：将主页底部的三个关键总结卡片（空间评价、视觉推演、协同测算）中的 `<img>` 图标彻底重构为**高兼容性的行内 Lucide SVG 矢量图标**，采用 `currentColor` 动态继承系统色彩，彻底解决了由于本地/云端静态资源路径不一致导致图标破损、显示不正常的问题。
* **研究范围地图 Banner 裁剪与容器贴合优化**：
  * **底图黑边裁剪**：识别到 `research_scope_2d.png` 底图左右两侧存在共计约 `588` 像素宽的纯色空白背景，使用 Python Pillow 图像库对其进行了**高精度自动化无损裁剪**（尺寸从 `2500x2500` 优化为 `1932x2500`），从而最大化地释放了地图与图例的横向像素，内容更加清晰易读。
  * **容器宽高比与贴合重构**：将 CSS 布局属性从 `flex: 1.8` 升级为 **`aspect-ratio: 1932 / 2500`** 完美宽高比约束，使 3D 悬浮图框与内部裁剪后的底图天衣无缝地贴合。
  * **定位与 3D 透视偏移与靠右矫正**：针对 3D 旋转（`rotateY(-25deg)`）导致的视觉左移，引入了 **`transform-origin: right center`** 并缩减了 Banner 的右侧内边距（`padding-right: 25px`），配合 `margin-right: -5px` 完美消除了右侧视觉缝隙，使图框能够以像素级精度钉死在 Banner 的最右侧，完全对齐系统的网格布局线。
  * **左侧自适应拉伸与指标横向铺开**：在保持图框尺寸（高度 `560px`，宽度自适应）完全不变的前提下，让左侧 `.page-banner-content` 面板自适应横向拉伸占据所有空余空间。同时，将指标网格重构为**智能响应式单行横排布局（`repeat(auto-fit, minmax(220px, 1fr))`）**，4项核心指标由 2x2 堆叠优化为单行水平铺开，完美填补了页面中段的视觉空白，整体排版舒展、疏密有致，极具现代高级大屏仪表面板的视觉张力。

### 🔒 安全与仓库管理优化
* **全面硬化敏感信息泄露防线**：
  * 扫描并验证了本地环境，确保所有实际运行的百度 AK 和 DeepSeek API 密钥均安全存放在外部忽略文件 `.env` 中，代码没有任何硬编码的敏感信息。
  * **Git 历史脏数据擦除**：检测到过往开发 Commit 中曾不慎硬编码暴露过百度地图 AK 与 DeepSeek 接口密钥。使用专业的 `git-filter-repo` 工具在项目所有的 **107 个历史 Commit** 中全面覆写检索，对上述两组敏感字符串进行了无损替换（用 `YOUR_BAIDU_MAP_AK` 与 `YOUR_DEEPSEEK_API_KEY` 完美覆盖），并强制推送到 GitHub 覆盖，彻底杜绝了因历史 Commit 被追溯而导致的安全泄露风险。
  * **Claude Code 本地配置安全隔离**：将 Claude Code 本地授权配置文件所在的 `.claude/` 文件夹添加至 `.gitignore` 进行安全忽略；并使用 `git-filter-repo --path .claude/ --invert-paths` 命令，**将历史 Commit 记录中已提交的 `.claude/settings.local.json` 彻底抹去**，同时已在云端 GitHub 仓库完成覆盖，百分之百保证其不在公共网络上可见。
  * 升级 `.gitignore` 配置，新增了 `.gemini/`（AI 代理缓存）、`scratch/`（临时便签空间）和 `output/`（高保真渲染图等大文件）的忽略规则，防止由于误操作而将冗余数据和缓存上传至 GitHub。

### 📚 文档体系更新
* 刷新了 `WORKFLOW.md`、`README.md` 和 `README_EN.md`，将管线描述与新版的轻量化“人机协同”理念完全对齐。
* 更新了 `GLOSSARY.md` 核心术语库，移除了 ControlNet 等概念，增加了 Python 矢量直出、智能分镜等新词汇。

---

## [v3.0.0] - 2026-05-10
### 🚀 数据与制图管线 (GIS-to-AIGC)
* **矢量裁切引擎**：`scripts/clip_city_data.py` 实现对城市级大规模路网 (4.1GB) 和轨交数据的秒级精准裁切，并将研究范围限定于 150 公顷。
* **自动光栅化服务**：将裁切后的 GeoJSON 数据自动转化为 ControlNet 引导图 (Road/Landuse/Satellite Base)。
* **国标用地色值**：`src/engines/spatial_engine.py` 支持 10 类国标用地分类颜色的标准映射。
* **数据目录结构调整**：确立了 `data/gis/` 与 `data/csv/` 的核心架构，由 `src/config/paths.py` 全局接管路径注册。

---

## [v2.0.0] - 2026-04-20
### 🧠 AI 推演引擎升级
* 引入了基于 `stage_data_bus.py` 的跨阶段数据总线机制，彻底解决多页面的状态隔离问题。
* 构建了 `QualityAssessor` 双重评估体系，采用 Gemma 对画面完整性把关，使用 DeepSeek API 评估专业合理性。
* 建立了基于 AHP（层次分析法）的 MPI（微更新潜力指数）评估模型，驱动核心地块的靶向识别。

---

## [v1.0.0] - 2026-03-01
### 🎉 初始发布
* 发布 `ultimateDESIGN` 城乡规划多模态 AI 平台 1.0 版。
* 初步完成 15 个阶段 (Stage 00-14) 的 Streamlit UI 框架搭建。
* 实现了基础的 Deck.GL 3D 建筑底座交互展示能力。
