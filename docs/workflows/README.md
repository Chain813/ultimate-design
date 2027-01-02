# 城乡规划专题工作流与实务资料包

[文档中心](../README.md) · [工作流与阶段编号](../WORKFLOW.md) · [模块功能与边界](../HARNESS_MODULES.md) · [架构与接口](../handover/ARCHITECTURE.md)

本目录面向城乡规划专业学生、规划师与智能体编排贡献者，将 UltimateDESIGN 底座现有的 **20 个工具包 / 103 项专业工具** 按真实规划业务场景组织为端到端可执行工作流，并配套核心指标底账、缺数处理边界与外部模型接入规范。

> 所有工作流严格遵守 [HARNESS_MODULES.md](../HARNESS_MODULES.md) 的 **C1–C7 硬性约束**：现状库只读（C1）、模型零手写坐标（C2）、缺数返回 `insufficient_data` 绝不补零（C3）、数字经本地实测回填零矛盾（C4）、高风险动作人工审批（C5）、CGCS2000 与 GB 45438-2025 合规（C6）、上位规划条件/人工设计意图锁/产权台账严格人工独占（C7）。

---

## 按规划任务快速选型

| 规划任务场景 | 推荐工作流文档 | 核心挂载工具包（`pack_id`） | 典型最终交付物 |
| --- | --- | --- | --- |
| 国土空间规划底线核查、控规指标校核与用地平衡 | [01 国土空间规划与控规编制工作流](01_territorial_spatial_planning_framework.md) | `pack_statutory`、`pack_global_regulations`、`pack_district_economics_rural`、`pack_planning_cartography` | 三区三线合规报告、控规分地块法定图则卡（SVG/PNG/DXF）、容量转移平衡表 |
| 历史街区/滨水城市更新、方案叙事与专题分析图 | [02 国际事务所叙事框架与城市更新工作流](02_sasaki_narrative_and_urban_renewal_workflow.md) | `pack_diagnosis`、`pack_strategy_collab`、`pack_editing_massing`、`pack_visual_delivery`、`pack_l6_cognition_benchmark` | 6 步叙事汇报骨架、专题分析图谱、三方协商策略矩阵、四专业会审与说明书 |
| 2025 动态城市体检、15 分钟生活圈与公服补短板 | [03 动态城市体检与 15 分钟生活圈工作流](03_urban_health_and_15min_life_circle_workflow.md) | `pack_urban_health_check`、`pack_diagnosis`、`pack_district_economics_rural`、`pack_reporting_media` | 多模式等时圈、E2SFCA 供需缺口清单、昼夜潮汐图、2025 体检评分卡 |
| 外部 SketchUp 城市白模清洗、体块联动与设计锁协同 | [04 外部 SketchUp 城市白模接入与 DCC 协同工作流](04_sketchup_white_model_and_dcc_workflow.md) | `pack_modeling_dcc`、`pack_editing_massing`、`pack_l6_cognition_benchmark` | 标准化 `UD_01..07` 分层白模、离线 `.dae/.obj/.rb` 包、双向几何 Diff 与人工设计锁 |

---

## 通用前置检查（启动任何工作流前）

1. **确认当前工程与就绪度**：优先调用 `get_authorized_project_meta`、`get_workspace_readiness` 与 `inspect_site_data_quality`，核实红线、地块、路网、建筑图层是否就绪及坐标系口径。
2. **明确“已实测 / 缺数待补”边界**：遇缺图层（如缺 DEM、三区三线、GTFS 时刻表、市场单价或历史多期快照）时，如实记录 `insufficient_data` 与待补数据清单，严禁估算填零。
3. **先锁定硬边界，再做方案推演**：如项目存在法定《规划条件通知书》或任务书硬指标，须先经桌面 UI 人工锁定上位条件（C7），再启动下游体块生成、容积率转移或帕累托寻优。
