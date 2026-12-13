# UltimateDESIGN 系统架构总览（`v7.3.0+` 四层原生桌面架构）

> 本文件面向二次开发者、高校科研合作者与平台维护者，系统阐述 **UltimateDESIGN (`urban-planning-system`)** 的四层架构设计、91 条 FastAPI 路由分布、持久化懒加载三维画布、对话式 AI 生图管线、多项目 DuckDB 空间隔离以及轻量化热更新叠加加载机制。  
> 配套可视化架构与时序图请查阅 [**workflow_diagrams.md**](../workflow_diagrams.md)。

---

## 一、四层原生桌面架构总览

| 层级 | 核心技术栈 | 目录与入口 | 核心职责 |
| :--- | :--- | :--- | :--- |
| **L1 · Electron 原生壳层** | Electron 35 + Node.js + `hotUpdater.cjs` + NSIS | `desktop/electron/main.cjs`<br/>`desktop/electron/preload.cjs`<br/>`desktop/electron/hotUpdater.cjs` | 原生窗口管理、副屏演示大屏探测、三级 Python Sidecar 启动与存活监控、一次性 `UD_SESSION_TOKEN` 注入、`app.asar.unpacked` 2K/120fps 片头流式加载、轻量化热更新校验与双次失败自动回滚 |
| **L2 · React 19 工作台前端** | React 19 + TypeScript + Vite 6 + Tailwind v4 + Zustand + MapLibre GL + Deck.gl | `desktop/frontend/src/App.tsx`<br/>`desktop/frontend/src/components/shell/`<br/>`desktop/frontend/src/features/` | Apple HIG 浅色瓷面体系、6 页 120fps 片头导航（`DesertRingIntro`）、延迟挂载 `WorkbenchShell`、6 大工作室与 17 阶段路由、懒加载持久化三维画布（`MapStageHost` / `SpatialMap3D`）、类网页对话框 AI 生图台、内置实机分步教程与 `F1` GuideHub |
| **L3 · FastAPI Sidecar 接口层** | FastAPI + Uvicorn + SSE + JobManager + DuckDB MVT | `desktop/backend/main.py`<br/>`desktop/backend/routers/*.py` | 绑定 `127.0.0.1` 回环地址与 `X-UD-Session-Token` 鉴权、7 大业务路由共 **91 条端点**、长任务异步进度总线、Hybrid RAG SSE 流式问答、二进制 Float32Array & MVT `.pbf` 矢量切片输出 |
| **L4 · 空间计算与 AI 内核层** | DuckDB Spatial + GeoParquet + `rustworkx` + Shapely + Matplotlib + `python-docx` + MarkItDown + Gemini / LLM 引擎 | `src/core/`<br/>`src/engines/`<br/>`tools/drawings/` | 单项目独立 `workspace.duckdb` 空间底座、跨城 UTM 自动投影、Rust 加速空间句法、AHP-MPI 综合评价、0ms 高度/容积率耦合求解、GB 50180 日照近似、Gemini Interactions API / SD WebUI / 离线概念生图、AutoCAD 2000 2.5D DXF 与 A3 图册渲染 |

---

## 二、后端 7 大路由模块与 91 条接口分布

后端位于 `desktop/backend/routers/`，统一通过 `verify_session_token` 校验 Electron 主进程下发的会话令牌（源码 `--server-only` 模式下本地开发可透传）：

| 路由文件 | 路由前缀 | 端点数 | 核心能力 |
| :--- | :--- | :---: | :--- |
| `system.py` | `/api/v1/system` | **18** | 健康检查、运行时信息、模型与生图设置读写（BYOK `~/.ultimatedesign/config.json`）、多项目创建/切换/克隆/删除、任务状态查询、日志与本地目录打开 |
| `site_assets.py` | `/api/v1/assets` | **13** | 16 套高校示范城市预设、Nominatim + Overpass OSM 在线拉取、GeoJSON/SHP/CSV 导入、16 类资产盘点与拓扑质检、MarkItDown 政策 PDF/DOCX 解析入库、街景与绿视率接入 |
| `diagnosis.py` | `/api/v1/diagnosis` | **17** | MVT `.pbf` 矢量瓦片服务、二进制 Float32Array 建筑高程流、`rustworkx` 空间句法计算、AHP-MPI 地块更新潜力评分、手绘地块（`draw`）、0ms 高度/容积率双向耦合求解与天际线预设 |
| `strategy_plan.py` | `/api/v1/strategy` | **12** | 愿景与对标管理、三方（政府/开发主体/社区）多轮协商模拟、策略矩阵编辑、总图与 GB 50137 用地平衡实时汇总、交通/绿地/海绵/文保四大专项 |
| `detail_aigc.py` | `/api/v1/aigc` | **12** | 地块 GIS 三维白模底图渲染、多参考图上传（最多 4 张）、提示词 LLM 润色、Gemini Interactions API（UrbanDraw / Google 官方）/ SD WebUI / 离线合成四通道生图、历史画廊、多轮精修与 Stage 10 卷帘对比绑定 |
| `delivery_skills.py` | `/api/v1/delivery` | **16** | 分期时序甘特数据、9 章设计导则生成与 `.docx` 导出、AutoCAD 2000 2.5D DXF（组码 `39`）导出、A3 图册批量渲染、演示大屏（Stage 14）汇总数据、`SKILLS.md` Part 0–11 结构化解析（`_parse_skills_md`） |
| `copilot.py` | `/api/v1/copilot` | **3** | Hybrid RAG 混合检索（全局只读国标库 + 项目增量上位规划文本 + 实时指标上下文）与 SSE 流式对话 |

---

## 三、前端架构关键性能设计（`v7.3.0+`）

### 1. 开场动画与工作台解耦（零首帧卡顿）
- `App.tsx` 在 `introVisible === true` 期间**延迟挂载 `<WorkbenchShell />`**，并延后后台大接口轮询与热更新检查（主进程延后至启动后 `9000ms`），彻底释放 CPU/GPU 与磁盘 I/O；
- `DesertRingIntro.tsx` 播放 6 张原生 2K 画面与 10 段 `DISOpticalFlow` 120fps / 1.50 秒 H.264 视频（位于 `app.asar.unpacked` 支持直接流式范围读取），移除早期大体积 Blob 预取风暴，并在空闲期做轻量化 DXVA 硬件解码预热，规避 Windows DirectComposition 合成掉帧。

### 2. 懒加载且视角持久化的三维空间画布
- `MapStageHost.tsx` 仅在用户首次进入地图类工作室（`site` / `diagnosis` / `masterplan`）时**按需懒加载 `SpatialMap3D`**；
- 一旦挂载，在这 3 个工作室之间切换时保持同一个 WebGL2 实例与相机状态常驻，通过 `measureMapPadding` 动态感知左右抽屉开合调整中心安全区，避免反复销毁/重建 WebGL 上下文引发的显存泄漏与 `CONTEXT_LOST_WEBGL`。

### 3. 6 大工作室映射与路由表
注册中心位于 `desktop/frontend/src/config/studioRegistry.ts`：
- `#/overview`：项目概览（`Ctrl+0`）
- `#/site`：01 基地建库（`Ctrl+1`，Stage `00`–`03`）
- `#/diagnosis`：02 空间诊断（`Ctrl+2`，Stage `04`–`05`）
- `#/strategy`：03 博弈共识（`Ctrl+3`，Stage `06`–`07`）
- `#/masterplan`：04 空间规划（`Ctrl+4`，Stage `08`–`09`）
- `#/studio`：05 地段生形（`Ctrl+5`，Stage `15` / `10`）
- `#/delivery`：06 导则与交付（`Ctrl+6`，Stage `11`–`13` / `16`）
- `#/datav-popout`：独立副屏演示大屏（`Ctrl+Shift+D`，Stage `14`）

---

## 四、空间存储隔离与只读法规保护

```text
%APPDATA%\UltimateDESIGN\               (安装版用户可写根目录；源码版为仓库内 data/)
├── projects/
│   ├── changchun_default/
│   │   ├── workspace.duckdb            # 当前工程独立 DuckDB Spatial 空间库
│   │   ├── cache_geoparquet/           # 预烘焙 GeoParquet 列式缓存
│   │   └── demo_outputs.json           # 脱敏离线演示快照
│   └── <custom_project_id>/
│       └── workspace.duckdb            # 完全隔离，切换工程零串库
├── hot-bundles/                        # 轻量化热更新叠加目录（含状态清单与回滚计数）
└── logs/                               # 主进程与 Sidecar 运行日志

~/.ultimatedesign/config.json           # 本机 BYOK 密钥与模型偏好（永不入仓）
<workspace>/data/rag_knowledge.json     # 跨项目永久只读国家/行业标准库（绝对不可写覆）
```

---

## 五、轻量化增量热更新叠加架构（`hotUpdater.cjs`）

为解决传统 Electron 全量安装包体积大（~550 MB）、小补丁发版慢的痛点，`v7.2.0+` 引入了安全可控的双层叠加加载机制：

1. **补丁包结构**：`tools/build_hot_bundle.py` 将前端编译产物 `desktop/frontend/dist/`（默认不含 ~52 MB 片头视频，可选 `--include-intro`）与后端纯代码补丁（`desktop/backend/`、`src/`、`tools/drawings/` 等）打包为仅数 MB 的 `UltimateDESIGN-hot-<ver>.zip`，并输出含 SHA-256 与 `minShellVersion` 的 `hot-update-manifest.json`。
2. **启动叠加优先级**：
   - Electron 主进程先检测 `%APPDATA%/UltimateDESIGN/hot-bundles/` 中是否存在已校验通过的激活补丁；
   - 若存在且满足 `minShellVersion`，静态前端优先从 `hot-bundles/<ver>/frontend-dist/` 加载（覆盖 `app.asar`），Python Sidecar 将 `hot-bundles/<ver>/workspace-patch/` 置于 `PYTHONPATH` 最前端（覆盖安装基座源码）。
3. **完整性校验与防变砖回滚**：
   - 解压前校验整包 SHA-256、逐条目 CRC-32 与 Zip-Slip 路径越界防护；
   - 激活新补丁后进入待确认状态，渲染进程成功就绪后通过 IPC 调用 `confirmHotBundleBoot()` 清零计数；若连续 **2 次**未完成启动确认，主进程自动回滚至原安装包基座。

---

## 六、冻结态遗留目录说明

- `pages/` 与 `scripts/legacy/start_streamlit.bat` 保留为早期 Streamlit 原型冻结归档，用于历史对照与兼容回归，**不再承载新功能迭代**；全部新能力统一在 `desktop/` 与 `src/` 四层桌面架构内演进。
