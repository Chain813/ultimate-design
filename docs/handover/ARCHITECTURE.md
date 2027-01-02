# 工作台架构与接口定位

[文档中心](../README.md) · [模块功能与边界约束](../HARNESS_MODULES.md) · [数据流图](../workflow_diagrams.md) · [维护手册](MAINTAINER_HANDOVER.md)

## 从入口追到结果

| 层次 | 入口 | 职责 |
| --- | --- | --- |
| 本机启动 | [start.bat](../../start.bat)、[run_desktop.py](../../run_desktop.py) | 选择 Python、检查前端产物、启动已编译程序、Electron 或本机服务 |
| 桌面外壳与分发 | [ud_launcher.rs](../../native/ud_launcher/src/bin/ud_launcher.rs)、[ud_installer.rs](../../native/ud_launcher/src/bin/ud_installer.rs)、[main.cjs](../../desktop/electron/main.cjs)、[preload.cjs](../../desktop/electron/preload.cjs)、[casUpdater.cjs](../../desktop/electron/casUpdater.cjs)、[runtimeManager.cjs](../../desktop/electron/runtimeManager.cjs)、[hotUpdater.cjs](../../desktop/electron/hotUpdater.cjs) | 原生 Win32 在线安装器与 A/B 槽位引导器（含 2 次崩溃回滚与 `ruzstd` 流式解压）、后台 NTFS 硬链接增量预装、拉起 Rust 快速网关（`ud-gateway.exe`）与后端、管理窗口、文件对话框、账号与任务栏固定绑定 |
| 工作台 | [App.tsx](../../desktop/frontend/src/App.tsx)、[WorkbenchShell.tsx](../../desktop/frontend/src/components/shell/WorkbenchShell.tsx)、[WorkspaceHeader.tsx](../../desktop/frontend/src/components/shell/WorkspaceHeader.tsx) | 停靠三栏网格与经典浮窗双模式、顶栏「返回主页」与 `[地图 \| 均衡 \| 工具]` 布局预设、路由、快捷键、侧栏、地图与检查器 |
| 前端状态 | [studioRegistry.ts](../../desktop/frontend/src/store/studioRegistry.ts)、[useStudioStore.ts](../../desktop/frontend/src/store/useStudioStore.ts) | 工作室与阶段映射、活动项目、任务和界面状态 |
| 请求层 | [apiClient.ts](../../desktop/frontend/src/services/apiClient.ts)、[main.py](../../desktop/backend/main.py) | 运行时地址、会话、HTTP、SSE、路由注册和静态资源 |
| 计算与存储 | [spatial_engine_v2.py](../../src/core/spatial_engine_v2.py)、[runtime_adapter.py](../../src/core/runtime_adapter.py)、[领域引擎](../../src/engines/) | 项目上下文、DuckDB 空间表、GeoParquet 缓存、模型与输出 |

桌面端通过 `window.udDesktop` 获取外壳提供的能力。基地建库、空间诊断、空间规划使用 [MapStageHost](../../desktop/frontend/src/components/shell/MapStageHost.tsx) 承载 [SpatialMap3D](../../desktop/frontend/src/components/SpatialMap3D.tsx)。其他工作室可独立渲染，切换工作室不意味着所有页面同时持有地图。

## 如何查看真实接口

运行 `.\start.bat --server-only` 后访问 [OpenAPI 交互页](http://127.0.0.1:8765/docs)或[接口定义](http://127.0.0.1:8765/openapi.json)。桌面外壳使用动态端口，端点和参数以运行实例为准。当前 `create_app()` 共装配 **32 个路由前缀 / 305 条 OpenAPI 路径**，分为基础工作台、项目底座与规划智能体（Harness L0–L6）三组。

### 1. 基础工作台与项目底座（15 组路由前缀）

| 前缀 | 模块 | 典型操作 |
| --- | --- | --- |
| `/api/v1/system` | [system](../../desktop/backend/routers/system.py) | 健康检查、引擎、设置、项目、阶段、后台作业 |
| `/api/v1/assets` | [site_assets](../../desktop/backend/routers/site_assets.py) | 预设、导入、质检、文本和街景 |
| `/api/v1/project-layers`、`/project-materials`、`/project-overlays`、`/regional-clip` | [project_layers](../../desktop/backend/routers/project_layers.py) 等 4 个路由 | 项目图层只读查询、资料入库检索、叠加层管理、区域裁切 |
| `/api/v1/gis-catalog` | [gis_catalog](../../desktop/backend/routers/gis_catalog.py) | 底图目录、下载、OSM 周边数据挂载 |
| `/api/v1/building-extract` | [building_extract](../../desktop/backend/routers/building_extract.py) | GBA、本地城市数据和影像提取 |
| `/api/v1/diagnosis` | [diagnosis](../../desktop/backend/routers/diagnosis.py) | MVT、二进制图层、地块、句法、评分与大屏数据 |
| `/api/v1/strategy` | [strategy_plan](../../desktop/backend/routers/strategy_plan.py) | 06–08 的愿景、协商、矩阵和总图 |
| `/api/v1/aigc` | [detail_aigc](../../desktop/backend/routers/detail_aigc.py) | 10、15 的地块画像、参考图、预览和渲染 |
| `/api/v1/delivery` | [delivery_skills](../../desktop/backend/routers/delivery_skills.py) | 09 专项、11–13 分期与交付、16 模拟听证 |
| `/api/v1/copilot` | [copilot](../../desktop/backend/routers/copilot.py) | 助手对话与历史 |
| `/api/v1/nano-banana` | [nano_banana](../../desktop/backend/routers/nano_banana.py) | 模型目录、会话、图像与视频 |
| `/api/urban-draw` | [urban_draw](../../desktop/backend/routers/urban_draw.py) | 账号会话、余额、产品与订单（无 `v1` 前缀） |

### 2. 规划智能体工作站 · Urban Planning Harness（17 组路由前缀）

从 [agent_loop.py](../../desktop/backend/harness_core/agent_loop.py) 追到 [tool_pipeline.py](../../desktop/backend/harness_core/tool_pipeline.py) 和 [tool_execution.py](../../desktop/backend/harness_core/tool_execution.py)。桌面配置在专业扩展上增加平台工具。[注册目录](../HARNESS_MODULES.md)按调用风险列出工具，单轮只挂载其中一部分。方案草稿与现状库分开，工程写工具可改变当前项目，审批要检查实际参数。

执行器拷贝调用上下文并绑定工程。耗时处理在分段间检查取消，在最后可撤销点进入提交。线程等待结束和后台完成是两个事件，外部结果需通过回执核实。

| 前缀 | 后端模块 | 对应阶段 / 职责 |
| --- | --- | --- |
| `/api/v1/harness-r0` | [harness_r0](../../desktop/backend/routers/harness_r0.py) | R0 拆改留/街段微更新（冻结内核 `harness_r0/kernel.py`） |
| `/api/v1/harness-r1` | [harness_r1](../../desktop/backend/routers/harness_r1.py) | R1 15 分钟生活圈推演（冻结内核 `harness_r1/runner.py`） |
| `/api/v1/harness-sp1` | [harness_sp1](../../desktop/backend/routers/harness_sp1.py) | SP1 进场草案、站内轻编辑、`spatial_ops` 与版本树 |
| `/api/v1/harness-sp2` | [harness_sp2](../../desktop/backend/routers/harness_sp2.py) | SP2 S2 定量诊断、YAML+RAG 规范校核与证据补调研闭环 |
| `/api/v1/harness-s4` | [harness_s4](../../desktop/backend/routers/harness_s4.py) | SP3 S4 参数化 3D 体块推敲与控规指标校验 |
| `/api/v1/harness-s6` | [harness_s6](../../desktop/backend/routers/harness_s6.py) | SP4 Stage 11 对账、专题展板、Verifier-5、CGCS2000 导出与 GB 45438 合规 |
| `/api/v1/harness-s5` | [harness_s5](../../desktop/backend/routers/harness_s5.py) | SP5 多方诉求协商、课程任务书模板与进程内只读 MCP |
| `/api/v1/harness-core` | [harness_orchestrator](../../desktop/backend/routers/harness_orchestrator.py)、[harness_agent](../../desktop/backend/routers/harness_agent.py) | L4 DAG 编排/模型网关/费用台账 + L5-A 自主规划 Agent（按需挂载工具、SSE 流与审批队列） |
| `/api/v1/harness-planning` | [harness_planning](../../desktop/backend/routers/harness_planning.py) | L4/L6-A 全球 12 套法规、双轨日照/消防、三区三线、上位规划条件离线抽取锁定与微气候/海绵求解器 |
| `/api/v1/harness-district` | [harness_district](../../desktop/backend/routers/harness_district.py) | L6-B 单元总容量平衡、容积率转移、路网拓扑与宗地分合、产权台账与更新财务 Pro Forma / 乡村全域整治 |
| `/api/v1/harness-engineering` | [harness_engineering](../../desktop/backend/routers/harness_engineering.py) | L6-C DEM 竖向土方、地下车库/覆土绿地/人防、D8 内涝/PySWMM5 海绵、FAI/LCP 通风廊道与市政四网容量 |
| `/api/v1/harness-health` | [harness_health](../../desktop/backend/routers/harness_health.py) | L6-D 2025 城乡体检：GTFS 等时圈、E2SFCA 公服供需、零 PII 昼夜活力潮汐与多期肌理演变 |
| `/api/v1/harness-cartography` | [harness_cartography](../../desktop/backend/routers/harness_cartography.py) | L6-E 法定控规分地块图则卡、参数化街道断面/沿街立面天际线与零漂移矢量空间结构意向图 |
| `/api/v1/harness-cognition` | [harness_cognition](../../desktop/backend/routers/harness_cognition.py) | L6-F 5 目标帕累托优化、4 专业并行会审仲裁、CAD/SU/SP1 双向 Diff 人工设计锁与 18 案例黄金评测基准 |
| `/api/v1/harness-modeling` | [harness_modeling](../../desktop/backend/routers/harness_modeling.py) | L5-B CityJSON 2.0 场景 IR、真 3D 光追、CAD/SketchUp/Blender 离线包与回环实时桥接（见 [DCC 桥接文档](../../tools/dcc_bridges/README.md)） |
| `/api/v1/harness-delivery` | [harness_delivery](../../desktop/backend/routers/harness_delivery.py) | L5-C 统一交付底账、需核实图文与指标的 `.docx` 与可选概要 `.pptx` / 双轨 `.mp4` |
| `/api/v1/harness-figures` | [harness_figures](../../desktop/backend/routers/harness_figures.py) | 过程分析图库（工具运行自动产出 300 DPI PNG + SVG、三维画布快照、自由勾选/全选直接写入自定义本地文件夹） |

`GET /api/v1/system/health` 用于启动探测。[会话依赖](../../desktop/backend/deps.py)在设置 `UD_SESSION_TOKEN` 后校验受保护的路由。独立服务默认可能没有会话令牌，请保留回环绑定。静态挂载还包括 `/static`、`/output`、`/legacy-assets` 及存在前端构建产物时的 `/assets` 和首页。

## 以一次上传为例

1. [基地导入面板](../../desktop/frontend/src/features/site/SiteIntakePanel.tsx)采集图层类型和源 CRS。[调查工作区](../../desktop/frontend/src/features/site/useSurveyWorkspace.tsx)选择本地路径或文件上传流程。
2. 后端检查活动工程，处理压缩包，调用空间引擎。矢量先转换并检查几何，CSV 走各自的读取器。成功导入会替换图层并写入来源。
3. 空间引擎更新表与缓存。道路变更会使 `road_syntax_v2` 失效，图层替换还影响 `fused_plots`。前端重新请求可见数据。
4. [任务管理器](../../desktop/backend/job_manager.py)处理长任务。[阶段键](../../src/workflow/stage_keys.py)用于识别工程结果。后台作业应绑定提交任务时的工程，避免用户切换后写错项目。

## 扩展注意事项

- 新增页签时同步路由、类型、导航、键盘操作、帮助和测试。工作室顺序与接口所属模块不同，例如阶段 09 在「空间规划」，接口位于 `delivery`。
- [路径配置](../../src/config/paths.py)区分程序资源和可写数据。[运行根目录](../../src/config/runtime.py)支持 `UD_WORKSPACE_ROOT`。用户设置另存于主目录，见[数据说明](DATA_SOURCES.md)。
- 阶段 16 按二级标题解析根目录 [SKILLS.md](../../SKILLS.md)，接口另读 `docs/skills/*.md`。界面卡片还使用内置摘要，修改手册时要核对显示内容。
- 旧版 Streamlit 入口（`app.py`、`pages/`、`src/ui/`、`src/stages/`）已正式移除，全仓统一采用 Electron/浏览器 React 工作台 + FastAPI Sidecar + DuckDB Spatial 架构。新增功能须同时核对 React 前端与 FastAPI 路由。
