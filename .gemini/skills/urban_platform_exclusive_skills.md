# UltimateDESIGN 平台工程研发与专业校验规范 (`urban_platform_exclusive_skills.md`)

> 本文件与根目录 [`SKILLS.md`](../../SKILLS.md) 保持单一真理源同步，用于研发助手及工作流自动加载 **UltimateDESIGN (`urban-planning-system`)** 的工程、制图、空间计算与隐私合规规范。

---

## Part 0: Engineering Discipline & Verification Principles (研发自律与闭环校验准则)

### 触发条件

在 UltimateDESIGN 的功能开发、GIS 空间计算、自动制图、多主体博弈、前端 UI 重构与文档交付的全生命周期中适用。

### 执行动作

1. **先查证接口，再编码调用**：调用任何空间引擎、绘图模板或 API 路由前，必须先核对函数签名、GeoDataFrame 字段名及返回数据结构，杜绝凭印象猜测。
2. **需求歧义先确认**：涉及规划红线范围、法定指标口径、坐标系投影或交付图幅规格等存在歧义的问题，必须先与规划师或维护者确认后再实施。
3. **规划依据坚持真实数据与法规**：容积率、建筑密度、绿地率、日照间距系数（GB 50180）及历史保护控制要求必须来自真实数据或权威法规库，严禁臆造数值；若为离线启发式估算，须在界面与文档中如实标注边界。
4. **复用现有模块，禁止重复造轮子**：优先复用 `src/core/spatial_engine_v2.py`、`tools/drawings/` 独立图纸模板与 `desktop/frontend/src/components/ui/` Apple HIG 基础组件。
5. **修改必测、证据先行**：任何改动交付前必须实跑对应的后端 `pytest`、前端 `tsc -b` + `node --test`、文档断链校验与密钥扫描，以真实终端输出作为完成依据。
6. **严守四层解耦与可读性底线**：桌面端遵循 Electron 壳层 → React 19 6 工作室前端 → FastAPI Sidecar → DuckDB Spatial + rustworkx 内核的清晰分层，界面文字对比度满足 WCAG AA 标准。
7. **如实暴露局限与报错**：遇到坐标系异常、Shapely 拓扑断裂、DuckDB 扩展缺失或外部 API 限流，透明反馈真实堆栈与可操作排错指引，不静默吞错。
8. **文档与发版同步闭环**：涉及功能、快捷键、设置项或打包流程的变更，须同步更新核心说明文档并运行推送预检。

### 约束限制

- 严禁未经验证口头声明测试通过或功能完备。
- 严禁将离线演示模板或启发式占位能力包装为已完成的生产级功能。

---

## Part 1: Modular Drawing Code Management (自动化制图代码模块化规范)

### 触发条件

当需要为规划设计图册新增图纸、修改现有图纸绘制逻辑或扩展跨城市通用制图能力时。

### 执行动作

1. **单图单文件独立维护**：每张规划分析图或专题图的绘制逻辑必须独立存放在 `tools/drawings/` 目录下的专属文件中，严禁将多张图纸逻辑混写在同一脚本里。
2. **编号命名规范**：文件命名与图纸编号一一对应，例如 `dr_004.py`、`dr_014.py`、`dr_051.py`。
3. **统一函数接口**：
   - 导出 `draw_map(ax, roads, buildings, water, rails, key_plots, landuse, boundary, cx, cy, view_w, view_h, get_xy, font_prop)` 用于 Matplotlib 主绘图区渲染；
   - 导出 `legend_items` 列表定义图例项 `[("图例名称", "样式键值"), ...]`；
   - 导出 `description_lines` 列表定义图签导读（不超过 3 行）；
   - 无需地理底图的纯示意图（如技术路线图）可额外提供 `draw_map_early(output_path, view_w, view_h, STATIC_DIR)` 提前合成返回。
4. **主框架动态加载**：主制图入口 `tools/draw_scope_map.py` 通过 `importlib.import_module` 按 `drawing_type` 动态加载子模块，禁止在主框架中写入特定图纸的硬编码样式。
5. **跨城市解耦优先**：新编写或重构的图纸脚本必须优先从当前激活工程的 DuckDB 底座与配置中读取边界、地标与风玫瑰，逐步消除单一城市的硬编码依赖。

### 约束限制

- 修改任何子图纸后，必须运行 `tools/generate_atlas_sheets.py` 或对应制图回归脚本确认无 `NameError` 与字体渲染异常。

---

## Part 2: UI Visual & Runtime Verification Guidelines (界面视觉与实机运行校验规范)

### 触发条件

当修改前端工作室界面、三维空间画布（`SpatialMap3D`）、启动片头（`DesertRingIntro`）或导则/图册预览组件，需要进行视觉和性能核验时。

### 执行动作

1. **按需选择轻量验证**：逻辑、路由、状态流转与计算改动优先通过 `tsc -b`、`node --test` 与 `pytest` 自动化单测验证，避免无必要的重量级浏览器拉起造成进程残留与算力浪费。
2. **真机/视觉核验需清理残留进程**：确需启动本地服务或 Electron/CDP 采样核验动画帧率、WebGL2 渲染或页面布局时，必须使用独立临时用户目录，并在结束时彻底回收子进程与 Sidecar。
3. **关键视觉体验结合人工复核**：对于片头清晰度、A3 图册审美构图、高刷新率体感流畅度等主观视觉维度，主动提供实测指标并引导使用者结合实际界面截图反馈。

### 约束限制

- 严禁在自动化测试或校验后遗留僵尸 `UltimateDESIGN.exe`、`uvicorn` 或无头浏览器进程。

---

## Part 3: Changelog & Release Notes Maintenance (变更日志维护规范)

### 触发条件

每当完成涉及核心功能新增、架构重构、性能突破、重要 Bug 修复或发版准备时。

### 执行动作

1. **及时记录 `CHANGELOG.md`**：在根目录 `CHANGELOG.md` 顶部对应版本下追加条目（历史 v6.5.0 及更早日志归档在 `docs/history/CHANGELOG_ARCHIVE.md`）。
2. **写清真实改动范围**：使用简体中文、标准 Markdown 列表，写明受影响模块、用户可感知的变化以及关键技术修复。
3. **版本单一真理源同步**：正式升版时同步保持 `src/__version__.py`、`pyproject.toml`、`desktop/electron/package.json`、`desktop/frontend/package.json` 四处版本号一致。

### 约束限制

- 禁止出现版本号跨文件漂移或虚报未落地的特性。

---

## Part 4: Professional Communication & Copywriting Standards (专业文案与交互表达规范)

### 触发条件

编写面向用户的软件界面文案、空态提示、引导教程、错误反馈以及项目文档时。

### 执行动作

1. **客观、清晰、去术语化**：软件界面面向高校学生与城乡规划从业人员，采用简洁直白的规划业务语言，遵循 Apple Writing HIG 克制、直接的表达习惯。
2. **杜绝底层代码标识外露**：界面与用户手册中避免裸露 `stage_bus`、`04_diagnosis_report`、`artifact` 等内部键名，统一映射为清晰的中文业务名称（如「空间诊断报告」「三维体块参数」）。
3. **报错给出可执行下一步**：遇到 API 401/402、网络超时、坐标系异常或端口占用时，同时说明原因与具体排错路径（如检查 `Ctrl+,` 设置或改用离线演示模式）。

### 约束限制

- 公开软件界面与公开文档严禁混入内部调试口癖、非正式称呼或未脱敏的研发临时备注。

---

## Part 5: Design Spec & Implementation Plan Standards (中文设计与实施计划规范)

### 触发条件

在启动中大型重构、跨模块新功能或文档平台升级，编写设计规格与实施计划时。

### 执行动作

1. **以简体中文为主体语言**：设计规格（`docs/superpowers/specs/`）与实施计划（`docs/superpowers/plans/`）应以简体中文编写背景、目标、架构取舍、受影响文件清单及验收标准，必要时保留英文技术专有名词与代码符号。
2. **明确验证命令与验收门禁**：每份计划均须列出具体的自动化测试命令、链接检查命令与预期结果，杜绝“TBD/后续补充”等占位写法。

### 约束限制

- 严禁跳过需求边界与风险评估直接大面积改写核心架构。

---

## Part 6: Privacy, Credentials & Open-Source Hygiene (开源隐私与密钥防泄露规范)

### 触发条件

准备执行 Git 提交、推送至公开仓库、构建学生分发仓（`--student`）或编译离线安装包与热更新包前。

### 执行动作

1. **严守凭据隔离（BYOK）**：所有真实 API 密钥（DeepSeek / 通义千问 / Google Gemini / UrbanDraw / 百度地图 AK）及个人身份信息仅允许存于本机 `~/.ultimatedesign/config.json` 或未跟踪的 `.env`、`config/student_info.json`、`config/author.json` 中。
2. **执行严格隐私扫描门禁**：提交或发版前必须执行 `python tools/secret_scan.py --strict-handover` 与 `python scripts/check_docs_links.py`，确保 0 密钥泄露、0 个人本机绝对路径（如 `C:\Users\<username>\...`）、0 断链。
3. **第三方版权数据绝不随仓打包**：知网/期刊论文 PDF、百度原始街景照片、全国级原始大数据与个人涉密调研资料不得纳入 Git 或公开 Release。

### 约束限制

- 绝对禁止将明文密钥、真实个人学号/姓名或受版权限制的原文件提交至公开 Git 仓库。

---

## Part 7: Desktop Responsive Layout & Multi-Viewport Adaptation (桌面多分辨率与分屏适配规范)

### 触发条件

开发或重构 React 19 桌面端 6 大工作室界面、三维地图画布、检查器抽屉、弹窗表单及独立副屏演示大屏（`DatavPopoutView`）时。

### 执行动作

1. **适配主流桌面视口与高 DPI 缩放**：支持从 `1200×720` 最小窗口到 `2560×1600`（150% DPI）乃至 4K 屏幕的自适应布局；支持 `Ctrl + \` 一键折叠左侧导航与 `Ctrl + I` 折叠右侧检查器，为三维地图与对话生图留出最大化工作画幅。
2. **持久化三维画布安全区测量**：通过 `MapStageHost.tsx` 中的 `measureMapPadding` 动态感知浮层侧栏与检查器宽度，确保 `SpatialMap3D` 视角居中与控件不被遮挡。
3. **副屏汇报大屏自动识别**：`Ctrl + Shift + D` 弹出 `sc-datav` 态势大屏时自动探测外接副屏并适配全屏投影分辨率。
4. **旧版移动端兼容层隔离**：冻结态 Streamlit 入口中保留的 `src/utils/runtime_flags.py` 需保持无 Streamlit 上下文时安全返回 `False`，不得向桌面后端泄漏依赖。

### 约束限制

- 任何桌面面板与表格在 `1280×760` 窗口下不得出现操作按钮被截断、弹窗溢出屏幕或横向死锁。

---

## Part 8: Cross-Platform Path, Packaging & Environment Portability (跨环境可移植性与依赖管理规范)

### 触发条件

编写涉及文件读写、DuckDB 工程存储、子进程调用、热更新叠加加载或打包编译脚本的代码时。

### 执行动作

1. **零硬编码绝对路径**：严禁在代码或文档中硬编码任何开发者本机路径，统一通过 `src/config/paths.py`、`os.path.expanduser("~")` 与 `UD_USER_DATA_DIR` 解析可写目录（确保软件安装至只读 `Program Files` 时仍可正常读写工程与导出成果）。
2. **动态解释器与三级 Sidecar 发现**：子进程统一调用 `sys.executable`；Electron 主进程按「Nuitka 编译内核 → 嵌入式 Python 运行时 → 便携 WinPython / 系统 Python 3.13」顺序自动探测。
3. **依赖单一真理源**：Python 依赖统一声明于 `pyproject.toml` 并通过 `requirements.lock.txt` 锁版本；前端依赖统一声明于 `desktop/frontend/package.json` 与 `pnpm-lock.yaml`；Electron 打包配置以 `desktop/electron/package.json` 为准。

### 约束限制

- 所有构建脚本与自动化测试必须在任意全新 Windows 机器上零手动改路径即可复现运行。

---

## Part 9: Statutory RAG Knowledge Base Persistence (法定 RAG 法规库跨项目永久保留规范)

### 触发条件

进行跨城市地块迁移、新建空白项目、切换/删除项目库、重置进度总线或重构 RAG 检索管线时。

### 执行动作

1. **法规知识库地区无关与只读保护**：国家标准与行业规划规范（如 GB 50180 日照间距、GB 50137 用地分类、GB/T 50357 名城保护等）具备跨城市普适性。无论新建、切换或重置何种地块项目，**严禁删除、清空或覆写 `data/rag_knowledge.json`**。
2. **空间底座与文本法规解耦**：项目切换仅切换 `data/projects/<project_id>/workspace.duckdb` 与 GeoParquet 缓存，确保零串库；用户上传的地方上位规划文本仅做增量叠加索引。
3. **自动化测试守护**：保持 `tests/desktop/test_backend_api.py` 对 `data/rag_knowledge.json` 字节级只读不变性的持续断言。

### 约束限制

- 任何项目清理、建库或导入接口绝对禁止修改或覆盖 `data/rag_knowledge.json`。

---

## Part 10: Apple HIG Light Design System, Layering & GPU Performance (Apple HIG 浅色设计体系与渲染性能规范)

### 触发条件

编写或调整 React 19 前端组件、CSS 材质系统（`tokens.css` / `materials.css`）、三维 WebGL2 图层及启动片头动画时。

### 执行动作

1. **统一浅色瓷面与克制主色**：桌面工作台统一采用浅色瓷面底板（`#F5F5F7` / `#FFFFFF`）、细微发丝分割线与单一系统蓝（`#0071E3`）强调色；浮层导航按需使用 `.apple-glass-regular` / `.apple-glass-clear`，内容卡片保持纯净无过度阴影与堆叠模糊。
2. **保障 WCAG AA 对比度与焦点可达**：禁止使用全局 `!important` 击穿内联卡片色值；所有可交互控件提供清晰 `:focus-visible` 焦点环并支持键盘操作。
3. **WebGL2 与高刷动画性能隔离**：
   - 开场片头展示期间延迟挂载重型三维地图与后台大接口轮询，并在切入地图工作室时按需懒加载 `SpatialMap3D`；
   - 规避 Windows ANGLE D3D11 下可能导致 `CONTEXT_LOST_WEBGL` 的不稳定阴影/柱体管线，视频层避免与高频开关的 `backdrop-filter` 抢占 DirectComposition 合成通道。
4. **无障碍减动效兜底**：所有过渡动画尊重 `prefers-reduced-motion: reduce` 系统偏好设置。

### 约束限制

- 严禁在未评估帧率与显存开销的情况下于全局背景或视频上方大面积叠加动态高斯模糊滤镜。

---

## Part 11: Parallel Collaboration, Documentation Sync & Release Pre-Flight (并行协作、文档同步与发版预检规范)

### 触发条件

使用多智能体并行重构、完成重要里程碑准备提交代码或触发 GitHub Releases 打包前。

### 执行动作

1. **并行修改严格划分文件边界**：多任务并行时对写权限文件做排他切分，禁止多个并发任务同时写入同一文件。
2. **核心文档同步矩阵**：
   - 架构、功能或快捷键变化：同步更新 `README.md`、`README_EN.md`、`CHANGELOG.md`、`docs/ROADMAP_AND_STATUS.md`、`docs/WORKFLOW.md` 及对应 `docs/handover/` 或 `docs/practitioner/` 教程，并保持软件内置 `GuideHubSheet.tsx` / `tourSteps.ts` 文案一致；
   - 变更后统一运行 `python scripts/check_docs_links.py` 校验全仓零断链。
3. **双轨发版与推送前预检**：
   - 日常前后端代码补丁优先通过 `hot-*` / `*-hot` 标签走约 45 秒增量热更新通道；涉及 Electron 内核、Python 依赖或片头媒体大改时再走完整 `v*` 标签 NSIS 离线安装器编译；
   - 推送前执行全套自动化测试、`tools/secret_scan.py --strict-handover` 与 `git push --dry-run`。

### 约束限制

- 重大架构或用户可见交互改动不得遗漏文档同步与自动化校验门禁。
