# 工作台架构与接口定位

[文档中心](../README.md) · [数据流图](../workflow_diagrams.md) · [维护手册](MAINTAINER_HANDOVER.md)

## 从入口追到结果

| 层次 | 入口 | 职责 |
| --- | --- | --- |
| 本机启动 | [start.bat](../../start.bat)、[run_desktop.py](../../run_desktop.py) | 选择 Python、检查前端产物、启动已编译程序、Electron 或本机服务 |
| 桌面外壳 | [main.cjs](../../desktop/electron/main.cjs)、[preload.cjs](../../desktop/electron/preload.cjs) | 启动后端、传递运行配置、管理窗口、文件对话框、账号与更新 |
| 工作台 | [App.tsx](../../desktop/frontend/src/App.tsx)、[WorkbenchShell.tsx](../../desktop/frontend/src/components/shell/WorkbenchShell.tsx) | 开场、路由、快捷键、侧栏、地图与检查器 |
| 前端状态 | [studioRegistry.ts](../../desktop/frontend/src/store/studioRegistry.ts)、[useStudioStore.ts](../../desktop/frontend/src/store/useStudioStore.ts) | 工作室与阶段映射、活动项目、任务和界面状态 |
| 请求层 | [apiClient.ts](../../desktop/frontend/src/services/apiClient.ts)、[main.py](../../desktop/backend/main.py) | 运行时地址、会话、HTTP、SSE、路由注册和静态资源 |
| 计算与存储 | [spatial_engine_v2.py](../../src/core/spatial_engine_v2.py)、[runtime_adapter.py](../../src/core/runtime_adapter.py)、[领域引擎](../../src/engines/) | 项目上下文、DuckDB 空间表、GeoParquet 缓存、模型与输出 |

桌面端通过 `window.udDesktop` 获取外壳提供的能力。基地建库、空间诊断、空间规划使用 [MapStageHost](../../desktop/frontend/src/components/shell/MapStageHost.tsx) 承载 [SpatialMap3D](../../desktop/frontend/src/components/SpatialMap3D.tsx)。其他工作室可独立渲染，切换工作室不意味着所有页面同时持有地图。

## 如何查看真实接口

运行 `.\start.bat --server-only` 后访问 [OpenAPI 交互页](http://127.0.0.1:8765/docs)或[接口定义](http://127.0.0.1:8765/openapi.json)。桌面外壳使用动态端口。端点和参数以运行实例为准。下表按后端装配的 11 个路由模块列出相对入口。

| 前缀 | 模块 | 典型操作 |
| --- | --- | --- |
| `/api/v1/system` | [system](../../desktop/backend/routers/system.py) | 健康检查、引擎、设置、项目、阶段、后台作业 |
| `/api/v1/assets` | [site_assets](../../desktop/backend/routers/site_assets.py) | 预设、导入、质检、文本和街景 |
| `/api/v1/gis-catalog` | [gis_catalog](../../desktop/backend/routers/gis_catalog.py) | 底图目录、下载、OSM 周边数据挂载 |
| `/api/v1/building-extract` | [building_extract](../../desktop/backend/routers/building_extract.py) | GBA、本地城市数据和影像提取 |
| `/api/v1/diagnosis` | [diagnosis](../../desktop/backend/routers/diagnosis.py) | MVT、二进制图层、地块、句法、评分与大屏数据 |
| `/api/v1/strategy` | [strategy_plan](../../desktop/backend/routers/strategy_plan.py) | 06–08 的愿景、协商、矩阵和总图 |
| `/api/v1/aigc` | [detail_aigc](../../desktop/backend/routers/detail_aigc.py) | 10、15 的地块画像、参考图、预览和渲染 |
| `/api/v1/delivery` | [delivery_skills](../../desktop/backend/routers/delivery_skills.py) | 09 专项、11–13 分期与交付、16 规范听证 |
| `/api/v1/copilot` | [copilot](../../desktop/backend/routers/copilot.py) | 助手对话与历史 |
| `/api/v1/nano-banana` | [nano_banana](../../desktop/backend/routers/nano_banana.py) | 模型目录、会话、图像与视频 |
| `/api/urban-draw` | [urban_draw](../../desktop/backend/routers/urban_draw.py) | 账号会话、余额、产品与订单。此处没有 `v1` |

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
- [app.py](../../app.py) 和 [pages](../../pages/) 留作旧版 Streamlit 入口。桌面端共享部分业务代码，新增桌面功能需检查 React 与 FastAPI 两端。
