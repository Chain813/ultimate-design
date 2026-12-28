# 功能现状与适用范围

[文档中心](README.md) · [模块功能与边界约束](HARNESS_MODULES.md) · [变更记录](../CHANGELOG.md) · [工作流](WORKFLOW.md)

本文按当前源码（**7.4.0**）和示范数据说明可完成的操作、所需条件与限制。各模块详细约束与 **15 工具包 / 88 工具**权限矩阵（基础核心 **7 包 / 37 工具**，单轮活跃工具窗口上限 **`MAX_ACTIVE_TURN_TOOLS = 36`**）见 [模块功能与边界约束](HARNESS_MODULES.md)。安装包可能落后于分支，确认功能时先记录安装外壳、已启用的热更新或源码提交。

## 当前可以做什么

| 功能 | 当前实现 | 使用条件和限制 |
| --- | --- | --- |
| 运行 | Windows x64 Electron 安装器、本机 FastAPI + React | Linux CI 验证部分代码。仓库的桌面发布目标为 Windows x64 |
| 工程 | 创建、切换、重置阶段、管理独立项目数据 | 16 个预设含一个长春示范工程。其他城市需要当地数据。用户设置、共享检索资料和画室历史有各自存储范围 |
| GIS | 本地矢量和 CSV 导入、OSM 获取、周边底图挂载、行政区划下载 | 可用性受数据覆盖、网络、磁盘空间与驱动影响。导入会替换对应图层 |
| 建筑 | GlobalBuildingAtlas 提取、62 城本地资料转换、正射影像提取 | 各路径分别需要覆盖范围、本地原件或定位信息。估算层高和阴影结果应抽查 |
| 诊断 | 路网多半径整合度与穿行度、地块排序、三维体量参数 | 权重、数据缺失和范围都会影响比较。体量与日照提示仅用于方案研究 |
| 策略与空间规划 | 模拟协商、策略矩阵、用地比例和专项方案 | 面板可能含初始值、示例文本或规则生成内容。实际公众意见和规划条件需外部材料佐证 |
| 图像与视频 | 地段生形、卷帘对比、独立画室 | 生成任务依赖所选服务和模型。阶段 15 可先写入概念预览。独立画室云端任务需有效授权 |
| 交付 | 导则 DOCX、带框 PNG、打印 PDF、米制 DXF、报告编译、CGCS2000 矢量导出、控规分地块法定图则卡与参数化街道断面/立面/零漂移空间结构图（SVG / 300 DPI GB 45438-2025 PNG / R2010 米制 DXF）、27 节零矛盾完整文本 (.docx，含 `statutory_summary`、`district_economics_summary`、只读 `engineering_fields_summary`、只读 `urban_health_check_summary`、只读 `planning_cartography_summary`、只读 `cognition_review_summary`、`report_docx.py` 附录渲染的 L6-A..L6-F 专项深化与综合评审汇总及 L6-E 预编译图件嵌入，并向 `deliverables_inventory` 追加 L6-E/L6-F 条目)、过程图库 300 DPI PNG/SVG 直出（含 L6-E 预编译图件直通与 L6-F 4 项评审图件），以及可选概要提纲 PPT (.pptx) 与双轨漫游视频 (.mp4) | 完整文本基于本地实测底账生成并附 GB 45438-2025 合规标识，缺数项与未实测 L6 专项均显式标「数据不足（未实测）」绝不补零；L6-E 附图嵌入严格校验 `<project_dir>/harness_exports/cartography/` 目录包含关系与防硬链/符号链接逃逸；概要提纲 PPT（8 页精简版，非百页答辩稿）与视频模块均默认折叠按需启用，付费 AI 视频须经费用测算与人工明确确认 |
| 规划智能体 (Harness) | 自主多轮规划 Agent（**15 工具包 / 88 工具**按需挂载，核心基础保持 **7 包 / 37 工具**，单轮活跃窗口上限 **`MAX_ACTIVE_TURN_TOOLS = 36`**，`< 48` 转发上限，LRU 包淘汰并固定 `pack_meta`）、R0/R1 冻结比选、轻编辑与版本树、S2 定量诊断与动态城乡体检、YAML+RAG 规范校核、S4 参数化 3D 体块、法定控规图则与参数化制图编译、多目标帕累托优化/多工种会审/设计锁协同/黄金评测 | 默认模型 `gemini-helium`（支持 `deepseek-flash` / `gemini-4-neon` / `gemini-4-carbon` / 自定义 OpenAI 接口，L5 智能体默认不提供 Ollama）；现状 `workspace.duckdb` 与 `project-materials.duckdb` 严格只读，模型禁止手写坐标；双 C7 人工独占主权生效；预算/轮次/死循环护栏默认启用 |
| 专业求解器 (L4) | GB 50180 日照与 GB 50016 消防间距、三区三线合规、片区肌理协调、多规合一村庄规划、Ladybug 微气候与 PySWMM 海绵径流 | 全部纯 CPU 本地计算；缺三区三线、DEM 或样本图层时返回 `insufficient_data`；计算结果供方案研究与预审，正式报建须经规划部门与有资质机构复核 |
| 全球法规与上位规划条件 (L6-A) | 12 套全球本地化法定/区划规则包（中国 5 区 + 日/新/欧/英/美/中东/南半球）与 `OP1`–`OP9` 9 大动态几何算子；全球 4 标准日 / 5 键双轨（2.5D 裙房-塔楼扫描 ↔ L5-B 3D 光追）场内外日照不恶化终审；GB 50016 §7.2 高层消防登高操作场地；100% 本机离线《规划条件》中英文抽取与人工独占锁定台账；`pack_global_regulations`（5 工具）及「全球法规与规划条件」第 5 求解器页签 | 全部纯 CPU 本地离线计算，`project-materials.duckdb` 抽取零外发（`outbound_bytes=0`）；上位《规划条件》锁定/解锁严格限桌面 UI 人工触发，后端智能体仅只读解读且已锁定值硬钳位下游全部求解器；缺路宽、开敞空间、表层分母或未核验受影响周边客体时严格返回 `insufficient_data` 绝不补零；结果仅作规划研究与预审，正式报批须以法定规划条件与主管部门审核为准 |
| 片区统筹、城市更新财务算账与乡村全域整治 (L6-B) | 单元总容量锁定与跨地块容积率转移（严格遵守 L6-A 锁定上限并联动路网高峰交通与 GB 50180 公服承载力）；5 类语义路网断头路打通/拓宽扣减/切角与面积守恒宗地分合；人工核验产权碎片化只读诊断与城市更新全周期财务 Pro Forma 测算（NPV/IRR/动态回收期/峰值资金缺口/盈亏平衡容积率及锁定上限冲突阻断）；全域高标准农田整治、空心村宅基地复垦与点状供地指标、山洪/地灾缓冲/>25° 陡坡硬红线避让及老龄化/返乡峰值弹性乡村设施；`pack_district_economics_rural`（7 工具）、「片区统筹与更新算账」第 6 求解器子页签、4 项过程图库渲染与交付 `district_economics_summary` | 全部纯 CPU 本地离线计算，现状 `workspace.duckdb` 严格只读，新草案与台账隔离写入 `harness-proposals.duckdb`；`parcel_ownership_registry` 产权台账与上位《规划条件》均严格限桌面 UI 人工维护（`POST /api/v1/harness-district/ownership`），后端智能体严格只读；缺基准容积率、人口密度、市场单价、灾区红线图层或产权台账时严格返回 `insufficient_data` 绝不补零；测算与避让结果供规划研究与可行性预审，正式报批与投融资决策须经主管部门与专业机构复核 |
| 竖向地形、地下空间与市政物理场 (L6-C) | DEM/高程点竖向标高、Horn 3×3 坡度、防洪安全底线土方平衡、挡土墙限高、分级道路纵坡校核及可选 `ground_z_m` SceneIR 标高补丁；地下室净包络与 B1–B4 车库效率、覆土深度绿地率折算（严格联动 L6-A 人工锁定最低绿地率与配建车位下限）、人防配建面积与 TOD 地下连通道校核；真空间场 D8/Priority-Flood 内涝积水热点与多子汇水区 PySWMM5 海绵径流模拟、主导风迎风面积指数（FAI）与最小阻力（LCP）通风廊道；市政给水/污水/电力/北方采暖容量平衡与邻避缓冲/消防站覆盖半径选址校核；`pack_terrain_underground_infra`（7 工具）、「竖向地下与市政物理场」第 7 求解器子页签（13 类语义叠加图层）、5 项过程图库渲染与交付只读 `engineering_fields_summary` | 全部纯 CPU 本地离线计算，现状 `workspace.duckdb` 与 `project-materials.duckdb` 严格只读，DEM 读取严格限定于项目目录内，4 张新表（`terrain_grading_plans`、`underground_space_studies`、`spatial_field_simulations`、`municipal_capacity_audits`）隔离写入 `harness-proposals.duckdb`；后端智能体零工具可改写上位《规划条件》或产权台账；缺失 DEM/高程点、风玫瑰、上位管网余量或地下参数时严格返回 `insufficient_data` 绝不补零；物理场模拟与市政容量校核供方案研究与预审，正式工程设计与报批须经专业设计院所与主管部门复核 |
| 动态时空城乡体检 (L6-D) | 对标《国土空间规划城市体检评估规程》（2025 版）：多模式 GTFS（安全受限 ZIP ≤25 MB）与结构化时刻表公交/轨交 15/30/45 分钟等时圈、800m 轨道站点覆盖率与早晚峰衰减比评估；分龄人口与真实容量（学位/床位/全科医师/公园绿地面积）高斯 E2SFCA 公服设施供需匹配及「步行可达但超载」设施识别；零 PII 脱敏昼夜人群活力潮汐诊断（潮汐波幅、夜间活力留存率、24h 香农熵，识别空心化 CBD 与卧城潮汐外流区）；多期历史建筑与路网肌理演变分析（IoU 存留/改扩建/拆除/新建匹配、历史肌理存留率、基底粗化倍率与路网交叉口密度变化）；2025 城市体检综合评分卡归档；`/api/v1/harness-health`（9 路由）、`pack_urban_health_check`（5 工具）、`DiagnosisPane.tsx` 内置「动态城乡体检」切换视图（`DynamicHealthView.tsx` + 10 类语义叠加图层）、4 项过程图库渲染与交付只读 `urban_health_check_summary` | 全部纯 CPU 本地离线计算，现状 `workspace.duckdb` 与 `project-materials.duckdb` 严格只读，4 张新表（`gtfs_transit_feeds`、`health_check_assessments`、`vitality_tidal_profiles`、`morphology_epoch_snapshots`）隔离写入 `harness-proposals.duckdb`；昼夜活力接口与工具前置强制零 PII 拦截（任何手机号/IMSI/IMEI/MAC/身份证/用户 ID 等敏感列立即返回 HTTP 400 `PII_COLUMN_FORBIDDEN`）；GTFS ZIP 超 25 MB 严格返回 HTTP 413 并防 Zip Bomb/路径穿越/符号链接；后端智能体零工具可改写上位《规划条件》或产权台账；缺失时刻表、分龄人口/设施容量、少于 2 个活力时段或少于 2 期历史快照时严格返回 `insufficient_data` 绝不补零；体检评估结果供规划研究与诊断参考，正式城市体检报送须经主管部门复核 |
| 法定规划制图编译器 (L6-E) | 控规分地块法定图则卡（直连 L6-A 已锁定《规划条件》、自动生成交叉口机动车禁止开口段与推荐出入口箭头，输出分层 `SVG`、带 GB 45438-2025 显/隐式标识的 300 DPI `PNG` 与 6 层米制 AutoCAD R2010 `DXF`）；参数化街道横断面（U-Section，含 CJJ 37 红线宽度守恒校核、D/H 街谷高宽比与地下管槽剖面，输出 `SVG`/300 DPI `PNG`/米制 R2010 `DXF`）与连续街景立面及天际线限高剖面（输出 `SVG`/300 DPI `PNG`）；严格零漂移矢量空间结构意向图（空间结构/视线通廊天际线/慢行环网/更新行动 4 类专题，100% 锚定真实底图实体渲染 Illustrator 分层 `SVG` 与 300 DPI `PNG`）；`/api/v1/harness-cartography`（6 路由）、`pack_planning_cartography`（5 工具，叠加至 L6-E 时 14 包 / 82 工具）、`DeliveryLoopPane.tsx` 第 4 子页签「控规图则与断面」（`delivery-tab-cartography` / `CartographyStudioPane.tsx` / `CommandPalette.tsx` 快捷入口，XSS 安全 Blob `<img src={blobUrl}>` 预览）、4 项过程图库 `VISUAL_TOOL_SPECS` 与预编译 SVG/PNG 直通，以及交付只读 `planning_cartography_summary` 与 Word 附录集成 | 全部纯 CPU 本地离线编译，现状 `workspace.duckdb` 与 `project-materials.duckdb` 严格只读（`GET /artifacts` 与 `/download` 全库 `read_only=True` 零字节改动），3 张新表（`control_unit_sheets`、`street_section_designs`、`structure_diagram_layouts`）隔离写入 `harness-proposals.duckdb`，二进制导出落盘于 `<project_dir>/harness_exports/cartography/`；`/structure-diagram` 与 `compile_spatial_structure_diagram` 前置强执行 C2 零漂移校验，任何原始坐标字段立即返回 HTTP 400 `RAW_COORDINATES_FORBIDDEN`；后端智能体零工具可改写上位《规划条件》或产权台账；缺失地块边界、道路几何或指标字段时严格返回 `insufficient_data` 绝不补零；导出图件统一嵌入 GB 45438-2025 合规标识，正式法定控规报批须经规划主管部门复核 |
| 多目标优化、多工种会审、设计锁协同与黄金评测 (L6-F) | 5 目标受约束帕累托体块前沿搜索（`obj_far_attainment` / `obj_sunlight_margin` / `obj_open_green_svf` / `obj_economic_balance` / `obj_morphology_quality`、5 类原型与 5D 超体积）及独立空间形态几何 Critic（0–100 分、4 子分）；4 专业并行会审（`ThreadPoolExecutor(max_workers=4)`）+ 总规划师 4 类跨专业冲突确定性仲裁 + Verifier-5 占位符锁定摘要；CAD/SU/SP1 双向几何 Diff（5 类变更）→ 人工设计意图锁（4 类锁）+ 透明偏好记忆 + 锁定冻结下未锁定地块配平；18 案例确定性黄金评测基准（Suite A `CN01..CN05` / Suite B `GL01..GL07` / Suite C `SY01..SY04` + `AD01..AD02`，`mode="deterministic"` `¥0`）；`/api/v1/harness-cognition`（**14 路由**）、`pack_l6_cognition_benchmark`（6 工具，全量 **15 包 / 88 工具**，`MAX_ACTIVE_TURN_TOOLS = 36`）、`OrchestratorPane.tsx`「多工种会审与评测」子视图（`CognitionReviewPane.tsx`）、`ModelingStudioPane.tsx` 设计锁 Diff 面板、9 类叠加图层、4 项过程图库 `VISUAL_TOOL_SPECS` 与交付只读 `cognition_review_summary` | 全部纯 CPU 本地离线执行，`workspace.duckdb` 与 `project-materials.duckdb` 严格只读（全部 `GET` 与读方法 `read_only=True`，零字节 SHA-256 不变），5 张新表（`human_design_locks`、`planner_preference_memory`、`pareto_frontier_studies`、`disciplinary_review_boards`、`benchmark_eval_runs`）隔离写入 `harness-proposals.duckdb`；严格执行双 C7 人工独占主权（`confirm`/`delete` 精确要求 `human_ui`，否则 HTTP `403 HUMAN_ONLY_LOCK_SOVEREIGNTY`）；查询 `limit` 严格校验 ASCII 整数 `1..200`（否则 HTTP `400 INVALID_LIMIT`）；缺数返回 `insufficient_data` 绝不补零；`live_agent` 未配置实盘 runner 时诚实返回 `insufficient_data`；评测与会审结论供规划研究与预审参考 |
| 三维建模与 DCC 联动 (L5-B) | CityJSON 2.0 统一场景 IR、Trimesh 真 3D 光追、国标 5 层双向 CAD DXF、SketchUp (`.dae/.obj/.rb/.rbz`) 与 Blender (`.glb/.py`) 离线包及可选本机回环桥接 | 离线包无需安装第三方软件即可生成；实时桥接严格限 `127.0.0.1:19831–19833` 且强制 `UD_BRIDGE_TOKEN` 鉴权与人工审批，严禁动态执行任意代码 |
| 协商、教学与只读 MCP | 诉求-地块-动作双向矩阵、教师课程任务书策略模板与署名审计链、本机 stdio/HTTP 只读 MCP 窄接口 | 课程模板运行期硬拦截禁用能力；只读 MCP 仅允许快照查询，严禁任何写库、改图、删除或桌面操控 |
| 桌面集成 | 浏览器授权、账号余额、更新、独立大屏 | 原生能力取决于安装外壳与预加载接口。纯浏览器运行不能覆盖所有桌面行为 |

## 当前版本中容易误读的结果

- **工作室完成比例** 来自阶段状态。资料已有、步骤运行过和成果验收通过是三个不同判断。
- **建筑数量** 有源文件、缓存、可视范围和研究区裁切四种口径。详见[数据来源](handover/DATA_SOURCES.md)。
- **模型输出** 要核对目标地块、服务、任务结果和生成时间。检索片段不能单独证明条款有效，模拟听证不能代替实际调研。
- **图纸预览** 可能是示意图或已有静态图。默认工程缺图时可能复用研究范围图。自建项目的自动底图限 `dr_004` 和 `dr_005`。请逐张打开导出文件。

## L6 规划智能体路线图与阶段状态

以下列出 L6 完整城乡规划智能体工作站的阶段划分；**L6-A** 至 **L6-F** 均已完成实现并通过离线全栈端到端验证。

| 阶段 | 状态 | 核心能力范围 |
| --- | --- | --- |
| **L6-A · 全球法规与法定条件底座** | **已实现** | 12 套全球本地化规划规则包与 `OP1`–`OP9` 几何算子、双轨（2.5D/3D）场内外日照不恶化与 GB 50016 §7.2 消防登高场地、100% 本机离线《规划条件》抽取与人工独占锁定台账、`pack_global_regulations`（5 工具）及交付 `statutory_summary` 联动 |
| **L6-B · 片区容量、城市更新与乡村整治** | **已实现** | 单元总容量锁定与跨地块容积率转移、5 类语义路网拓扑连通与面积守恒宗地分合、人工独占产权碎片化台账与城市更新全周期财务 Pro Forma 测算（NPV / IRR / 动态回收期 / 盈亏平衡容积率）、全域农田/宅基地复垦与山洪地灾避让、弹性乡村设施、`pack_district_economics_rural`（7 工具）、「片区统筹与更新算账」第 6 子页签及交付 `district_economics_summary` 联动 |
| **L6-C · 竖向地形、地下空间与物理场** | **已实现** | DEM 竖向高程/纵坡、防洪安全底线土方平衡与可选 SceneIR 标高补丁、地下车库效率/覆土绿地折算（严格联动 L6-A 人工锁定条件）/人防/TOD 地下连通道、D8 内涝积水热点与多子汇水区 PySWMM5 海绵径流、主导风迎风面积指数（FAI）与最小阻力（LCP）通风廊道、市政给水/污水/电力/北方采暖负荷与邻避/消防选址校核、`pack_terrain_underground_infra`（7 工具）、「竖向地下与市政物理场」第 7 子页签（13 类语义叠加图层）、5 项过程图库渲染及交付只读 `engineering_fields_summary` 联动 |
| **L6-D · 动态时空城市体检** | **已实现** | 多模式 GTFS/时刻表公交与轨交 15/30/45 分钟等时圈及 800m 轨道覆盖率评估、分龄人口与真实容量（学位/床位/全科医师/公园绿地）高斯 E2SFCA 公服设施供需匹配、严格零 PII 脱敏（HTTP 400 `PII_COLUMN_FORBIDDEN`）昼夜人群活力潮汐诊断、多期历史建筑与路网肌理演变（IoU 存留率与基底粗化倍率）、2025 城市体检综合评分卡归档、`/api/v1/harness-health`（9 路由）、`pack_urban_health_check`（5 工具）、`DiagnosisPane.tsx`「动态城乡体检」切换视图（10 类语义叠加图层）、4 项过程图库渲染及交付只读 `urban_health_check_summary` 联动 |
| **L6-E · 法定规划制图编译器** | **已实现** | 控规分地块法定图则卡（直连 L6-A 已锁定条件、禁开口线与推荐出入口箭头，SVG/300 DPI GB 45438-2025 PNG/6 层 R2010 米制 DXF）、参数化街道 U 型断面（CJJ 37 宽度守恒、D/H 高宽比、地下管槽）与连续沿街立面天际线剖面、零漂移矢量空间结构意向图（前置 C2 HTTP 400 `RAW_COORDINATES_FORBIDDEN` 强拦截，Illustrator 分层 SVG/300 DPI PNG）、`/api/v1/harness-cartography`（6 路由）、`pack_planning_cartography`（5 工具，叠加至 L6-E 时 14 工具包 / 82 工具）、`DeliveryLoopPane.tsx` 第 4 子页签「控规图则与断面」（`delivery-tab-cartography` / XSS 安全 Blob 预览）、4 项过程图库 `VISUAL_TOOL_SPECS` 预编译直通及交付只读 `planning_cartography_summary` 与 Word 附录联动 |
| **L6-F · 多目标优化、总工会审与黄金评测** | **已实现** | 5 目标帕累托体块前沿（5 原型 / 5D 超体积）与独立空间形态 Critic（0–100 / 4 子分）、4 专业并行会审（`ThreadPoolExecutor(max_workers=4)`）+ 总规划师 4 类跨专业冲突仲裁 + Verifier-5 摘要、CAD/SU/SP1 双向几何 Diff → 双 C7 人工独占设计意图锁（`human_ui` / HTTP `403 HUMAN_ONLY_LOCK_SOVEREIGNTY`）与未锁定地块配平、18 案例确定性黄金评测基准（`CN01..CN05`、`GL01..GL07`、`SY01..SY04`、`AD01..AD02`，`¥0`）、`/api/v1/harness-cognition`（14 路由，query `limit` HTTP `400 INVALID_LIMIT`）、`pack_l6_cognition_benchmark`（6 工具，全量 **15 工具包 / 88 工具**，`MAX_ACTIVE_TURN_TOOLS = 36`）、5 张隔离 DuckDB 表、9 类语义叠加图层、4 项过程图库渲染、只读 `cognition_review_summary` 及离线全栈 E2E（`tests/desktop/harness_l6f_cognition_workstation.cjs`） |

## 后续验证重点

以下是根据现有限制整理的验证建议，不代表发版时间表。

1. 用不同城市的小型数据集回归测试图层替换、项目切换、地块关联和报告引用，检查是否混入案例值。
2. 对比源几何与 DXF 实体数，增加对缺层、截断和缺少专题底图的提示验证。
3. 在兼容与不兼容的安装外壳上分别核对登录、热更新、重启和回退，记录实际结果。

复现问题见[排错指南](handover/FAQ.md)。提交改进建议时注明工程类型、输入和可以检查的结果。
