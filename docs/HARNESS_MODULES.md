# UltimateDESIGN 模块功能说明与边界约束（L0–L5）

[项目首页](../README.md) · [文档中心](README.md) · [架构与接口](handover/ARCHITECTURE.md) · [功能现状与适用范围](ROADMAP_AND_STATUS.md)

本文档为 UltimateDESIGN（当前源码版本 **7.3.9**）全量模块的单一权威功能约束说明，界定**基础工作台（六大工作室）**与**规划智能体工作站（Urban Planning Harness L0–L5）**各模块的职责、输入输出、权限边界与禁区。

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

### B. 规划智能体工作站（Urban Planning Harness L0–L5）

入口：三维地图画布悬浮栏「**方案推演**」按钮、`Ctrl+K` 命令面板，或右侧「**AI 助手**」（`Ctrl+/`）切换至智能体模式。

| 层次与模块 | 后端路由前缀 | 前端页签 / 入口 | 核心职责与能力 | 明确约束与禁区 |
| --- | --- | --- | --- | --- |
| **M1 · R0/R1 冻结内核** | `/api/v1/harness-r0`、`/api/v1/harness-r1` | `拆改留/街段`、`生活圈` | 拆改留/街段微更新（R0）与 15 分钟步行生活圈（R1）受控多方案比选 | `kernel.py` 与 `runner.py` 状态机长期冻结，严禁直接写现状图层；仅双方案有效且通过核验时自动存档 |
| **M2 · SP1 进场、轻编辑与工具箱** | `/api/v1/harness-sp1` | `进场草案`、`轻编辑`、`工具箱`、`方案树` | 真项目一键生成进场草案、点/线/面站内轻编辑、无手写坐标 `spatial_ops`（缓冲/退线/分割/合并/求交）与版本树分支回滚 | 一切几何变更仅存于方案草稿与版本树，支持随时撤销与分支比对 |
| **M3 · SP2 定量诊断、规则与证据闭环** | `/api/v1/harness-sp2` | `定量诊断`、`规范校核`、`证据闭环` | 复用句法/绿视率/AHP-MPI 执行 S2 联合诊断；Python/YAML 规则库 + 本地 RAG 条文校核；关联本地资料原文并支持补调研回填 | 缺样点标 `insufficient_data`；补调研回填照片/状态后自动将依赖旧证据的方案标 `stale` |
| **M4 · SP3 参数化体块推敲** | `/api/v1/harness-s4` | `体块推敲` | 模型只输出脱敏布局与参数，本地引擎按退线与保护锁区生成合法 3D 体块并核算 FAR/建筑密度/绿地率/限高/拆建比；同视角零漂移切换 `现状｜方案 A｜方案 B` | 任意指标超限 100% 判 `blocked`，仅允许 ≤2 轮受控局部回修 |
| **M5 · L4 法定规划专业求解器** | `/api/v1/harness-planning` | 核心页签 `专业求解` | ① GB 50180 大寒/冬至日照与 GB 50016 消防间距/车道；② 三区三线（永农/生态红线/开发边界）合规；③ 多地块片区肌理协调；④ 多规合一村庄规划（宅基地/占补平衡）；⑤ Ladybug 太阳微气候 & PySWMM 海绵径流 | 全部纯 CPU 本地离线计算；缺三区三线或地形层严格返回 `insufficient_data` |
| **M6 · L4+L5-A 自主智能体与多模型编排** | `/api/v1/harness-core` | 核心页签 `编排总控`、右侧 `Copilot` 智能体模式 | 统一多轮自主规划 Agent（9 工具包 / 53 工具按需动态挂载）、DAG 流水线与断点续跑、实时 SSE 流与费用追踪台账 | 默认模型 `gemini-helium`（支持 `deepseek-flash`、`gemini-4-neon`、`gemini-4-carbon` 及自定义 OpenAI 兼容接口；**L5 智能体默认不提供 Ollama**）；硬预算与轮次护栏（默认 ≤12 轮 / ¥0.30 上限）、死循环熔断与上下文自动压缩 |
| **M7 · L5-B 三维场景 IR 与 CAD / SU / Blender 联动** | `/api/v1/harness-modeling` + `tools/dcc_bridges/` | 核心页签 `三维建模` | CityJSON 2.0 统一三维场景 IR、语义参数编辑、Trimesh 真 3D 光线追踪（日照/SVF/视廊）；国标 5 层双向 CAD DXF 读写校核；SketchUp（`.dae+.obj+.rb/.rbz`）与 Blender（`.glb+.py`）零依赖离线包；可选本机回环实时桥接（`127.0.0.1:19831–19833`） | 离线包无需安装第三方建模软件即可生成；实时桥接严禁非回环地址、强制 `UD_BRIDGE_TOKEN` 鉴权、禁止 `eval/exec` 动态执行，写操作强审批 |
| **M8 · SP5 多方协商、教学模板与只读 MCP** | `/api/v1/harness-s5` + `scripts/harness_mcp_readonly.py` | `协商与教学` | 利益相关者诉求绑定 `stable_uid` 与方案动作的双向追溯矩阵；教师课程任务书 JSON/YAML 策略约束与 `ai/ai_edited/human` 署名审计链；本机 stdio/HTTP 只读 MCP 窄接口 | 课程模板在运行期硬拦截禁用的技能与 AI 模式；只读 MCP 严禁任何写库、改图、删除或桌面操控 |
| **M9 · SP4+L5-C 全流程成果交付与过程图库** | `/api/v1/harness-s6`、`/api/v1/harness-delivery`、`/api/v1/harness-figures` | `成果交付`（`专题图与矢量` + `完整文本 (.docx)` + `过程图库导出`） | Stage 11 分期台账乐观锁三方确认同步；专题展板 PNG/SVG/PDF；同机位白模/效果图校验；CGCS2000 GPKG/GeoJSON/SHP/DXF 导出；**过程图库**（各工具自动产出 300 DPI PNG + SVG + 三维画布快照，自由勾选/一键全选直出自定义本地目录）；**27 节 Verifier-5 零矛盾完整文本 `.docx`**；**可选扩展（默认折叠）**：8 页方案概要提纲 `.pptx` 与双轨漫游视频 `.mp4` | 默认聚焦过程分析图直出、CGCS2000 矢量与完整设计文本（`.docx`）；直出本地文件夹严禁相对路径/系统目录且遇同名自动编号绝不覆盖已有文件；概要 PPT 与视频模块均默认折叠按需展开；付费 AI 视频须先测算费用并显式勾选 `confirm_paid_media` + 外发确认 |

---

## 三、自主智能体 9 大工具包（53 项工具）与风险分级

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

> **说明**：当外部测试或轻量集成需要仅挂载核心规划工具（不含 L5-B/L5-C 扩展包）时，可通过 `build_default_registry(include_extensions=False)` 获取前 7 个核心包（37 项工具）；生产环境默认启用全量 9 包 / 53 项工具。
