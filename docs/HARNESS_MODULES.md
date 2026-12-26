# UltimateDESIGN 模块功能说明与边界约束（L0–L6-C）

[项目首页](../README.md) · [文档中心](README.md) · [架构与接口](handover/ARCHITECTURE.md) · [功能现状与适用范围](ROADMAP_AND_STATUS.md)

本文档为 UltimateDESIGN（当前源码版本 **7.3.9**）全量模块的单一权威功能约束说明，界定**基础工作台（六大工作室）**与**规划智能体工作站（Urban Planning Harness L0–L6-C）**各模块的职责、输入输出、权限边界与禁区。

---

## 一、全局硬性约束（所有模块共同遵守）

| 编号 | 约束名称 | 强制规则 |
| --- | --- | --- |
| C1 | **现状底座默认只读** | 工程现状库 `workspace.duckdb` 对所有 AI 与推演模块只读；方案草稿、体块比选、三维 IR、会话追踪与交付中间态全部隔离写入独立 `harness-proposals.duckdb`。 |
| C2 | **模型零坐标手写** | 大模型只输出脱敏对象 ID（`stable_uid` / `action_ref`）、布局类型与设计参数；所有 2D/3D 多边形坐标、退线、体块与路径均由本机确定性几何引擎计算。 |
| C3 | **缺数严禁补零** | 缺少地形 DEM、现状采样、三区三线底图、统计分母或容量字段时，一律返回 `insufficient_data` / `null` 并在界面显式提示，绝不静默填 `0`。 |
| C4 | **数值零矛盾与零虚构引用** | 规范校核仅返回命中条文原文出处并附免责声明（过滤后虚构引用率为 `0`）；完整文本与导则说明书经校核器 5（Verifier-5）用本地实测回执强制回填并校验全部数字（矛盾数为 `0`）。 |
| C5 | **高风险动作强制人工审批** | 即使会话权限设为 `auto_sandbox`，以下 3 类高风险动作仍 100% 触发 `waiting_approval` 等待人工明确批准：`stage11_phasing_sync(mode="commit")`（落账写入）、`sync_live_dcc_scene`（外部建模软件写入）、`generate_ai_cinematic_video`（付费媒体生成）。 |
| C6 | **国标坐标与合规可追溯** | 矢量交付严格支持 CGCS2000（EPSG:4490 及标准 3° 带 4513–4533 / 6° 带 4491–4512）并做 GDAL/OGR 往返坐标核验；AI 辅助产物统一写入 GB 45438-2025 显式与隐式元数据标识。 |
| C7 | **上位法定规划条件与权属台账人工独占主权** | 后端智能体工具对 `planning_conditions_ledger`（上位《规划条件》）与 `parcel_ownership_registry`（地块产权与搬迁意愿台账）严格**只读/解读**（全量 `ToolRegistry` 中**零个** Agent 工具可锁定、改写、新建草案或解锁 `planning_conditions_ledger`，亦**零个**工具可写入、更新或删除 `parcel_ownership_registry`）；从 `project-materials.duckdb`（经 `project_materials.access` 只读访问）抽取《规划条件通知书》/任务书指标 100% 本机离线完成（`outbound_bytes=0`，绝不外发远程大模型）；锁定/解锁上位条件与维护产权台账仅限规划师在桌面端 UI 触发（`POST /api/v1/harness-planning/conditions/lock`、`/unlock` 与 `POST /api/v1/harness-district/ownership`），锁定条件作为不可松弛硬边界强制钳位下游全部求解器（S4 体块、SP2 规则、日照/消防、全球规划法系、片区容量转移、城市更新财务算账及地下空间覆土绿地与配建车位）。 |

---

## 二、模块功能与职责边界总表

### A. 基础工作台（六大工作室 + 独立画室与大屏）

| 模块 | 前端入口 | 核心职责 | 主要产出 | 明确边界 |
| --- | --- | --- | --- | --- |
| **01 基地建库** | `#/site/*` | 导入研究红线、地块、建筑、路网、街景与文档；OSM / GBA / 行政区划获取；数据盘点与几何质检 | 工程只读现状库 `workspace.duckdb`、资料库 `project-materials.duckdb` | 导入会替换同名图层；未评定或请求失败一律不算质检通过 |
| **02 空间诊断** | `#/diagnosis/*` | 路网多半径空间句法、AHP-MPI 地块评分锁定、体块基线参数 | 路网热力、地块排名、锁定靶点 | 依赖真实输入与权重；无数据时保持空值不伪造分数 |
| **03 博弈共识** | `#/strategy/*` | 愿景对标、政府/居民/市场三方模拟协商、更新策略矩阵 | 协商纪要与策略表 | 属辅助推演，不替代法定公众听证与真实民意调查 |
| **04 空间规划** | `#/masterplan/*` | 用地配比与综合容积率平衡、四大专项系统方案编排 | 用地平衡表与专项文本 | 建议值与阈值须对照项目规划条件人工复核 |
| **05 地段生形** | `#/studio/*` | 白模锚定或参考图驱动生图、改造前后卷帘对比 | 方案效果图与卷帘视图 | 白模渲染失败即中止，绝不偷换旧图；卷帘送图须先锁定目标地块 |
| **06 导则与交付** | `#/delivery/*` | 分期时序、九章导则编辑、A3 图册/DXF/Word 导出、规范听证 | 传统工程交付包 | 正式报批前须按 [交付验收标准](practitioner/DELIVERABLES_STANDARDS.md) 人工逐项复核 |
| **独立工具** | `#/nano-banana`、`#/datav-popout` | Nano Banana 静帧/视频画室（`Ctrl+7`）、独立汇报大屏（`Ctrl+Shift+D`） | 原始分辨率图像/视频、汇报大屏 | 云端生成受账号额度与授权约束，按 `1:1` 保存原图 |

### B. 规划智能体工作站（Urban Planning Harness L0–L6-C）

入口：三维地图画布悬浮栏「**方案推演**」按钮、`Ctrl+K` 命令面板，或右侧「**AI 助手**」（`Ctrl+/`）切换至智能体模式。

| 层次与模块 | 后端路由前缀 | 前端页签 / 入口 | 核心职责与能力 | 明确约束与禁区 |
| --- | --- | --- | --- | --- |
| **M1 · R0/R1 冻结内核** | `/api/v1/harness-r0`、`/api/v1/harness-r1` | `拆改留/街段`、`生活圈` | 拆改留/街段微更新（R0）与 15 分钟步行生活圈（R1）受控多方案比选 | `kernel.py` 与 `runner.py` 状态机长期冻结，严禁直接写现状图层；仅双方案有效且通过核验时自动存档 |
| **M2 · SP1 进场、轻编辑与工具箱** | `/api/v1/harness-sp1` | `进场草案`、`轻编辑`、`工具箱`、`方案树` | 真项目一键生成进场草案、点/线/面站内轻编辑、无手写坐标 `spatial_ops`（缓冲/退线/分割/合并/求交）与版本树分支回滚 | 一切几何变更仅存于方案草稿与版本树，支持随时撤销与分支比对 |
| **M3 · SP2 定量诊断、规则与证据闭环** | `/api/v1/harness-sp2` | `定量诊断`、`规范校核`、`证据闭环` | 复用句法/绿视率/AHP-MPI 执行 S2 联合诊断；Python/YAML 规则库 + 本地 RAG 条文校核；关联本地资料原文并支持补调研回填 | 缺样点标 `insufficient_data`；补调研回填照片/状态后自动将依赖旧证据的方案标 `stale`；存在已锁定《规划条件》时按 C7 硬边界校核 |
| **M4 · SP3 参数化体块推敲** | `/api/v1/harness-s4` | `体块推敲` | 模型只输出脱敏布局与参数，本地引擎按退线、保护锁区与已锁定上位《规划条件》生成合法 3D 体块并核算 FAR/建筑密度/绿地率/限高/拆建比；同视角零漂移切换 `现状｜方案 A｜方案 B` | 任意指标超限 100% 判 `blocked`，仅允许 ≤2 轮受控局部回修；模型参数严禁突破 C7 已锁定上下限 |
| **M5 · L4+L6-A+L6-B+L6-C 法定规划、全球法系、片区统筹、全域整治与工程物理场求解器** | `/api/v1/harness-planning`（含 `/sunlight-fire`、`/three-lines`、`/district-fabric`、`/rural-village`、`/rural-consolidation`、`/regulations/packs`、`/regulations/profile`、`/regulations/evaluate`、`/conditions`、`/conditions/extract`、`/conditions/lock`、`/conditions/unlock`、`/context-buildings/override`）、`/api/v1/harness-district`（含 `/capacity-transfer`、`/network-subdivision`、`/ownership`、`/renewal-proforma`）与 `/api/v1/harness-engineering`（5 条 POST 路由：`/vertical-grading`、`/underground-space`、`/spatial-hydrology`、`/wind-ventilation`、`/municipal-capacity`） | 核心页签 `专业求解`（`PlanningSolversPane.tsx` 含 7 子页签：`日照与消防`、`三区三线`、`多地块肌理`、`乡村与村庄`[含全域整治卡片]、`全球法规与规划条件`、`片区统筹与更新算账` [`DistrictRenewalTab.tsx` / `districtClient.ts`]、**`竖向地下与市政物理场`** [`EngineeringFieldsTab.tsx` / `engineeringClient.ts`，支持 13 类语义叠加图层]） | ① **全球日照与消防（`sunlight_fire.py`）**：全球 4 标准日 / 5 键（`dahan`、`dongzhi` / `winter_solstice_north`、`winter_solstice_south`、`equinox`）与南北半球/赤道自适应采样、Track-1 2.5D 裙房-塔楼分体扫描 ↔ Track-2 L5-B 3D 光追**场内外日照不恶化**终审、客体敏感度覆盖及 GB 50016 §7.2 高层消防登高操作场地与分体防火间距；② **全球 12 套法规包与 9 大几何算子（`local_regulations.py` + `local_packs/*.yaml`）**：覆盖中国五大区与日/新/欧/英/美/中东/南半球法系，按坐标/区划自动推荐并求解 `OP1`–`OP9`；③ **上位《规划条件》本地抽取与锁定台账（`conditions_ledger.py`）**：中英文双语零外发离线抽取及原文出处追溯；④ **片区容量统筹、语义路网宗地重构与城市更新算账（`harness_district/{capacity_transfer.py,network_subdivision.py,renewal_proforma.py}`）**：单元总建面锁定与跨地块容积率转移（联动路网交通与 GB 50180 公服承载力）、5 类语义路网拓扑打通/拓宽扣减/切角与面积守恒宗地分合、地块产权碎片化只读诊断，以及拆改建全周期财务 Pro Forma 测算（NPV/IRR/动态回收期/峰值资金缺口/盈亏平衡容积率与 C7 锁定上限冲突阻断）；⑤ **全域土地综合整治与灾害红线避让（`harness_planning/rural_consolidation.py`）**：高标准农田连片度与等别占补平衡、空心村宅基地复垦与点状供地指标、山洪/地灾缓冲/>25° 陡坡硬红线避让及老龄化/返乡峰值弹性乡村设施；⑥ **竖向地形、地下空间、真空间物理场与市政容量（`harness_engineering/{vertical_grading.py,underground_space.py,spatial_fields.py,municipal_capacity.py}`）**：DEM/高程点 Horn 3×3 坡度、防洪安全底线约束下台地标高与土方平衡、挡土墙限高、分级道路纵坡校核及可选 `ground_z_m` SceneIR 标高补丁；地下室净包络与 B1–B4 车库效率、覆土深度绿地率折算（严格联动 C7 已锁定最低绿地率与配建车位下限）、人防配建面积与 TOD 地下连通道校核；真空间场 D8/Priority-Flood 内涝积水热点与多子汇水区 PySWMM5 海绵径流模拟、主导风迎风面积指数（FAI）与最小阻力（LCP）通风廊道分析；市政给水/污水/电力/北方采暖容量平衡与邻避缓冲/消防站覆盖半径选址校核；⑦ 三区三线合规、多地块片区肌理、多规合一村庄规划、Ladybug 太阳微气候 & PySWMM 海绵径流 | 全部纯 CPU 本地离线计算；缺三区三线、地形 DEM/高程点、风玫瑰、路宽、分母、基准容积率、市场单价、灾区红线图层、上位管网余量、地下参数或产权台账时严格返回 `insufficient_data` 绝不补零；`workspace.duckdb` 与 `project-materials.duckdb` 严格只读，DEM 读取严格限定于 `<project_dir>` 目录内（严禁路径越界与符号链接逃逸），新状态统一写入 `<project_dir>/harness-proposals.duckdb`（含 L6-C 4 张表：`terrain_grading_plans`、`underground_space_studies`、`spatial_field_simulations`、`municipal_capacity_audits`）；`conditions/lock`、`/unlock` 与 `POST /api/v1/harness-district/ownership` 仅限桌面 UI 人工操作，绝不暴露为 Agent 工具 |
| **M6 · L4+L5-A+L6-A+L6-B+L6-C 自主智能体与多模型编排** | `/api/v1/harness-core` | 核心页签 `编排总控`、右侧 `Copilot` 智能体模式 | 统一多轮自主规划 Agent（**12 工具包 / 72 工具**按需动态挂载，含 `harness_planning/tool_pack.py` 注册的 L6-A 全球法系扩展包、`harness_district/tool_pack.py` 注册的 L6-B 片区统筹与全域整治扩展包，以及 `harness_engineering/tool_pack.py` 注册的 L6-C 竖向地下与市政物理场扩展包）、DAG 流水线与断点续跑、实时 SSE 流与费用追踪台账 | 默认模型 `gemini-helium`（支持 `deepseek-flash`、`gemini-4-neon`、`gemini-4-carbon` 及自定义 OpenAI 兼容接口；**L5 智能体默认不提供 Ollama**）；硬预算与轮次护栏（默认 ≤12 轮 / ¥0.30 上限）、死循环熔断与上下文自动压缩；单轮活跃工具窗口 ≤20 |
| **M7 · L5-B 三维场景 IR 与 CAD / SU / Blender 联动** | `/api/v1/harness-modeling` + `tools/dcc_bridges/` | 核心页签 `三维建模` | CityJSON 2.0 统一三维场景 IR、语义参数编辑、Trimesh 真 3D 光线追踪（支持全球 4 标准日 / 5 键、南北半球朝向自适应及场外日照不恶化 `offsite_sunlight_3d` / SVF / 视廊）；国标 5 层双向 CAD DXF 读写校核；SketchUp（`.dae+.obj+.rb/.rbz`）与 Blender（`.glb+.py`）零依赖离线包；可选本机回环实时桥接（`127.0.0.1:19831–19833`） | 离线包无需安装第三方建模软件即可生成；实时桥接严禁非回环地址、强制 `UD_BRIDGE_TOKEN` 鉴权、禁止 `eval/exec` 动态执行，写操作强审批 |
| **M8 · SP5 多方协商、教学模板与只读 MCP** | `/api/v1/harness-s5` + `scripts/harness_mcp_readonly.py` | `协商与教学` | 利益相关者诉求绑定 `stable_uid` 与方案动作的双向追溯矩阵；教师课程任务书 JSON/YAML 策略约束与 `ai/ai_edited/human` 署名审计链；本机 stdio/HTTP 只读 MCP 窄接口 | 课程模板在运行期硬拦截禁用的技能与 AI 模式；只读 MCP 严禁任何写库、改图、删除或桌面操控 |
| **M9 · SP4+L5-C+L6-A+L6-B+L6-C 全流程成果交付与过程图库** | `/api/v1/harness-s6`、`/api/v1/harness-delivery`、`/api/v1/harness-figures` | `成果交付`（`专题图与矢量` + `完整文本 (.docx)` + `过程图库导出`） | Stage 11 分期台账乐观锁三方确认同步；专题展板 PNG/SVG/PDF；同机位白模/效果图校验；CGCS2000 GPKG/GeoJSON/SHP/DXF 导出；**过程图库**（`harness_figures/renderer.py` 的 `VISUAL_TOOL_SPECS` 覆盖 L6-A 全球法规/双轨日照、L6-B 4 项片区更新/全域整治视觉工具 `solve_district_capacity_transfer`、`preview_network_and_parcel_subdivision`、`evaluate_renewal_financial_proforma`、`evaluate_rural_consolidation_and_hazards`，以及 L6-C 5 项竖向地下与物理场视觉工具 `evaluate_terrain_vertical_grading`、`evaluate_underground_space_and_green_discount`、`simulate_spatial_sponge_inundation`、`simulate_wind_ventilation_fai`、`audit_municipal_capacity_and_nimby`，自动产出 300 DPI PNG + SVG + 三维画布快照，自由勾选/一键全选直出自定义本地目录）；**27 节 Verifier-5 零矛盾完整文本 `.docx`**（`harness_delivery/dossier.py` 的 `DeliveryDossier` 集成 `statutory_summary`、`district_economics_summary` 与只读 `engineering_fields_summary`，统一汇总人工锁定《规划条件》、全球法规校核、场外日照/消防、片区容量转移、更新财务算账、全域土地综合整治及竖向土方/地下空间/内涝通风物理场/市政容量回执）；**可选扩展（默认折叠）**：8 页方案概要提纲 `.pptx` 与双轨漫游视频 `.mp4` | 默认聚焦过程分析图直出、CGCS2000 矢量与完整设计文本（`.docx`）；直出本地文件夹严禁相对路径/系统目录且遇同名自动编号绝不覆盖已有文件；概要 PPT 与视频模块均默认折叠按需展开；付费 AI 视频须先测算费用并显式勾选 `confirm_paid_media` + 外发确认 |

---

## 三、自主智能体 12 大工具包（72 项工具）与风险分级

| 工具包 ID | 名称 | 工具数 | 默认加载模式 | 风险分布 |
| --- | --- | ---: | --- | --- |
| `pack_meta` | 元工具与动态挂载 | 2 | 全部模式常驻 | `read_only` (2) |
| `pack_perception` | 场地感知与现状核查 | 6 | `general` / `urban_renewal` / `rural_village` | `read_only` (6) |
| `pack_diagnosis` | 现状定量诊断与空间形态 | 6 | `general` / `urban_renewal` | `read_only` (6) |
| `pack_editing_massing` | 空间编辑与参数化体块推敲 | 6 | `parcel_massing` | `read_only` (4), `proposal_write` (2) |
| `pack_statutory` | 法定规范求解与生态微气候 | 7 | `parcel_massing` / `rural_village` | `read_only` (7) |
| `pack_strategy_collab` | 策略沙盘与多方协同治理 | 4 | 按需 `load_tool_pack` | `read_only` (4) |
| `pack_visual_delivery` | 图面表达与法定交付同步 | 6 | 按需 `load_tool_pack` | `read_only` (3), `proposal_write` (2), `external_write` (1: `stage11_phasing_sync`) |
| `pack_modeling_dcc` | 三维场景 IR 与 CAD/SU/Blender 联动 | 10 | 按需 `load_tool_pack` | `read_only` (5), `proposal_write` (4), `external_write` (1: `sync_live_dcc_scene`) |
| `pack_reporting_media` | 完整文本与可选概要提纲/视频 | 6 | 按需 `load_tool_pack` | `read_only` (2), `proposal_write` (3), `paid_media` (1: `generate_ai_cinematic_video`) |
| `pack_global_regulations` | 全球规划法系与上位条件解读（L6-A） | 5 | 按需 `load_tool_pack` | `read_only` (4: `list_global_regulation_packs`, `evaluate_global_zoning_envelope`, `inspect_statutory_planning_conditions`, `compare_dual_track_sunlight_audit`), `proposal_write` (1: `tag_context_building_sensitivity`) |
| `pack_district_economics_rural` | 片区容量统筹、更新算账与全域整治（L6-B） | 7 | 按需 `load_tool_pack` | `read_only` (5: `solve_district_capacity_transfer`, `preview_network_and_parcel_subdivision`, `inspect_parcel_ownership_fragmentation`, `evaluate_renewal_financial_proforma`, `evaluate_rural_consolidation_and_hazards`), `proposal_write` (2: `save_network_subdivision_draft`, `save_rural_consolidation_plan`) |
| `pack_terrain_underground_infra` | 竖向土方、地下空间与市政物理场（L6-C） | 7 | 按需 `load_tool_pack` | `read_only` (5: `evaluate_terrain_vertical_grading`, `evaluate_underground_space_and_green_discount`, `simulate_spatial_sponge_inundation`, `simulate_wind_ventilation_fai`, `audit_municipal_capacity_and_nimby`), `proposal_write` (2: `save_terrain_grading_plan`, `save_underground_space_study`，平衡模式需确认) |

> **说明**：
> - 当外部测试或轻量集成需要仅挂载核心规划工具（不含 L5-B / L5-C / L6-A / L6-B / L6-C 扩展包）时，`build_default_registry(include_extensions=False)` 严格保持前 **7 个核心包 / 37 项工具**；生产环境默认调用 `build_default_registry(include_extensions=True)`，挂载全量 **12 包 / 72 项工具**。
> - `pack_global_regulations`、`pack_district_economics_rural` 与 `pack_terrain_underground_infra` 严格遵守约束 **C7**（人工独占主权）：全量工具注册表不包含任何锁定、编辑或解锁 `planning_conditions_ledger`（仅限 UI 触发 `POST /api/v1/harness-planning/conditions/lock` 与 `/unlock`）的工具，亦不包含任何写入、更新或删除 `parcel_ownership_registry`（仅限 UI 触发 `POST /api/v1/harness-district/ownership`）的工具；`inspect_statutory_planning_conditions` 仅提供只读查询与 100% 本机零外发（`outbound_bytes=0`）资料预览，`inspect_parcel_ownership_fragmentation` 严格只读（零字节改动底库），`tag_context_building_sensitivity`、`save_network_subdivision_draft`、`save_rural_consolidation_plan`、`save_terrain_grading_plan` 与 `save_underground_space_study` 仅向 `<project_dir>/harness-proposals.duckdb` 写入隔离草案/研究记录且在平衡模式下须经人工确认（`requires_approval_in_balanced=True`）。
> - **L6-A 核心模块与端到端回归**：后端模块位于 `desktop/backend/harness_planning/`（`conditions_ledger.py`、`local_regulations.py`、`local_packs/*.yaml` [12 套全球规则包]、升级版 `sunlight_fire.py`、`tool_pack.py`）与 `desktop/backend/routers/harness_planning.py`；图库与交付集成位于 `desktop/backend/harness_figures/renderer.py` 与 `desktop/backend/harness_delivery/dossier.py`（`statutory_summary`）；前端入口位于 `desktop/frontend/src/features/harness/PlanningSolversPane.tsx`（第 5 子页签「全球法规与规划条件」）；桌面端工作站 E2E 回归套件见 `tests/desktop/harness_l6a_global_statutory_workstation.cjs`。
> - **L6-B 核心模块与端到端回归**：后端模块位于 `desktop/backend/harness_district/`（`capacity_transfer.py`、`network_subdivision.py`、`renewal_proforma.py`、`tool_pack.py`）、`desktop/backend/harness_planning/rural_consolidation.py`、`desktop/backend/routers/harness_district.py`（`/api/v1/harness-district/*`）与 `desktop/backend/routers/harness_planning.py`（`/api/v1/harness-planning/rural-consolidation`）；图库与交付集成位于 `desktop/backend/harness_figures/renderer.py`（4 项 L6-B `VISUAL_TOOL_SPECS`：`solve_district_capacity_transfer`、`preview_network_and_parcel_subdivision`、`evaluate_renewal_financial_proforma`、`evaluate_rural_consolidation_and_hazards`）与 `desktop/backend/harness_delivery/dossier.py`（`district_economics_summary`）；前端入口位于 `desktop/frontend/src/features/harness/DistrictRenewalTab.tsx` / `districtClient.ts`（第 6 子页签「片区统筹与更新算账」）及 `PlanningSolversPane.tsx`（「乡村与村庄」子页签全域整治卡片）；桌面端工作站 E2E 回归套件见 `tests/desktop/harness_l6b_district_renewal_workstation.cjs`。
> - **L6-C 核心模块、持久化底账与回归验证**：后端模块位于 `desktop/backend/harness_engineering/`（`vertical_grading.py`、`underground_space.py`、`spatial_fields.py`、`municipal_capacity.py`、`tool_pack.py`）与 `desktop/backend/routers/harness_engineering.py`（`/api/v1/harness-engineering/*`，5 条 POST 路由：`/vertical-grading`、`/underground-space`、`/spatial-hydrology`、`/wind-ventilation`、`/municipal-capacity`）；4 张新表（`terrain_grading_plans`、`underground_space_studies`、`spatial_field_simulations`、`municipal_capacity_audits`）严格隔离写入 `<project_dir>/harness-proposals.duckdb`；图库与交付集成位于 `desktop/backend/harness_figures/renderer.py`（5 项 L6-C `VISUAL_TOOL_SPECS`：`evaluate_terrain_vertical_grading`、`evaluate_underground_space_and_green_discount`、`simulate_spatial_sponge_inundation`、`simulate_wind_ventilation_fai`、`audit_municipal_capacity_and_nimby`）与 `desktop/backend/harness_delivery/dossier.py`（`DeliveryDossier` 只读 `engineering_fields_summary`）；前端入口位于 `desktop/frontend/src/features/harness/EngineeringFieldsTab.tsx` / `engineeringClient.ts`（`PlanningSolversPane.tsx` 第 7 子页签「竖向地下与市政物理场」，并在 `overlay.ts` 中提供 13 类语义叠加图层）；后端与前端回归测试见 `tests/test_harness_l6c_vertical_grading.py`、`tests/test_harness_l6c_underground_space.py`、`tests/test_harness_l6c_spatial_fields_and_municipal.py`、`tests/test_harness_l6c_router_and_agent_pack.py` 与 `desktop/frontend/tests/l6cEngineeringFields.test.ts`。
