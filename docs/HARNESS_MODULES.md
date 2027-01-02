# 规划智能体能调用哪些工具

[做一次选址比较](handover/AGENT_GUIDE.md) · [工作室入口](WORKFLOW.md) · [接口定位](handover/ARCHITECTURE.md) · [适用范围](ROADMAP_AND_STATUS.md)

## 从任务找到模块

| 目的 | 工作站与实现 | 先看什么 |
| --- | --- | --- |
| 分批调查和生活圈推演 | 编排总控、R0/R1、SP1、SP2 | 对象 ID、数量、缺项、来源、范围和输入快照 |
| 生成可修改的方案 | 轻编辑、方案树、SP3 体块、L4 专业求解 | 几何预览、退让、保护对象、锁定条件与方案差异 |
| 让模型连续调用工具 | L5-A Agent、工具注册表与执行管线 | 授权、预算、当前工程、实际调用与回执 |
| 接入建模软件 | L5-B Scene IR 和[本机桥接](../tools/dcc_bridges/README.md) | 软件依赖、坐标、单位、外部写入目标 |
| 比选与会审 | SP5 协商、L6-A 至 L6-F 专题 | 条文、数据精度、模拟前提、人工设计锁与决策记录 |
| 生成与验收成果 | SP4、L5-C、图则与过程图库 | 文件能否打开、图文一致性、实际来源、媒体费用 |

六个工作室提供人工入口。阶段号对应导航与结果保存，和 Agent 选择工具的顺序相互独立。只读 MCP 是单独的接口，不能据此推断桌面 Agent 的写入权限。

## 审批之前看什么

| 运行模式 | 可以直接执行 | 其余操作 |
| --- | --- | --- |
| 只读勘察 `read_only` | 只读工具 | 写入受限，先确认任务是否需要变更 |
| 平衡审批 `balanced`（默认） | 只读工具 | 写草案、改工程、外部写入和付费媒体需审批 |
| 沙箱自动 `auto_sandbox` | 只读、草案写入、工程写入 | 可修改当前工程。外部写入和付费媒体仍需审批 |

权限在新建会话时确定，更换时请新建会话，并附上之前选定的对象 ID 和参数。审批以本次调用的参数、实际风险和工程策略为准。确认上位条件或人工设计锁等专属操作仍由人完成。锁定评分目标地块与确认法定规划条件是两个动作。云端文本服务可能独立计费。

[模型网关](../desktop/backend/harness_core/gateway.py)支持自动选择、Gemini 直连、UrbanDraw 中转、DeepSeek 和自定义 OpenAI 兼容服务。凭证按服务隔离。Ollama 本机模式不在该 Agent 的提供方清单中。

## 注册目录与单轮可见范围

按[实际注册入口](../desktop/backend/harness_core/tool_packs/__init__.py)分三种配置。基础集含元工具和常规规划工具，专业扩展增加建模、交付及专题分析，桌面完整配置再加入建库、取数、工作流、界面和画室。可选依赖、当前权限和输入会进一步限制调用。通过 `search_tools` 查找、`load_tool_pack` 挂载。窗口大小与调研对象的数量无关。

表中按注册时的风险分组。星号表示风险可随参数变化。修改注册表后运行 `.\.venv\Scripts\python.exe -m tools.agent_tool_catalog --write` 并复核差异。无参数时仅比对。

<!-- registry:start -->

- 基础集共 7 包、37 项工具。
- 含专业扩展共 15 包、88 项工具。
- 桌面完整配置共 20 包、103 项工具。
- 单轮最多可见 36 项工具。

| 工具包 | 风险 | 工具名 |
| --- | --- | --- |
| 元工具与动态挂载 · `pack_meta` | 只读 | `load_tool_pack`、`search_tools` |
| 场地感知与现状核查 · `pack_perception` | 只读 | `get_authorized_project_meta`、`query_site_features`、`inspect_site_data_quality`、`analyze_terrain_slope`、`inspect_building_extraction_status`、`search_project_materials_summary` |
| 现状定量诊断与空间形态 · `pack_diagnosis` | 只读 | `get_diagnosis_summary`、`run_s2_quantitative_diagnosis`、`compute_spatial_syntax_metrics`、`analyze_15min_life_circle`、`measure_urban_morphology`、`inspect_streetview_gvi` |
| 空间编辑与参数化体块推敲 · `pack_editing_massing` | 只读 | `run_spatial_op_preview`、`evaluate_s4_massing`、`optimize_s4_massing_params`、`get_adopted_proposals` |
| 空间编辑与参数化体块推敲 · `pack_editing_massing` | 写草案 | `save_s4_massing_study`、`fork_or_rollback_proposal` |
| 法定规范求解与生态微气候 · `pack_statutory` | 只读 | `check_sunlight_and_fire`、`check_three_lines_compliance`、`check_district_fabric`、`evaluate_rural_village_plan`、`check_planning_rules_and_rag`、`estimate_solar_microclimate`、`estimate_sponge_city_runoff` |
| 策略沙盘与多方协同治理 · `pack_strategy_collab` | 只读 | `inspect_strategy_and_sandbox`、`estimate_renewal_balance`、`evaluate_stakeholder_negotiation`、`get_course_template_policy` |
| 图面表达与法定交付同步 · `pack_visual_delivery` | 只读 | `render_white_model_view`、`verify_camera_consistency`、`verify_and_draft_narrative` |
| 图面表达与法定交付同步 · `pack_visual_delivery` | 写草案 | `compose_thematic_board`、`export_cgcs2000_vector` |
| 图面表达与法定交付同步 · `pack_visual_delivery` | 外部写入 | `stage11_phasing_sync`∗ |
| 三维场景 IR 与 CAD/SketchUp/Blender 建模联动 · `pack_modeling_dcc` | 只读 | `build_scene_ir_from_project`、`raytrace_scene_3d_physics`、`audit_imported_cad_dxf`、`inspect_dcc_bridges`、`capture_dcc_viewport` |
| 三维场景 IR 与 CAD/SketchUp/Blender 建模联动 · `pack_modeling_dcc` | 写草案 | `edit_scene_ir_semantic`、`export_cad_dxf_bundle`、`export_sketchup_bundle`、`export_blender_bundle` |
| 三维场景 IR 与 CAD/SketchUp/Blender 建模联动 · `pack_modeling_dcc` | 外部写入 | `sync_live_dcc_scene` |
| 完整成果文本、设计院汇报 PPT 与双轨视频交付 · `pack_reporting_media` | 只读 | `assemble_delivery_dossier`、`render_deck_visual_preview` |
| 完整成果文本、设计院汇报 PPT 与双轨视频交付 · `pack_reporting_media` | 写草案 | `generate_full_report_docx`、`generate_presentation_pptx`、`render_flythrough_video_local` |
| 完整成果文本、设计院汇报 PPT 与双轨视频交付 · `pack_reporting_media` | 付费媒体 | `generate_ai_cinematic_video` |
| 全球规划法系与上位条件解读 · `pack_global_regulations` | 只读 | `list_global_regulation_packs`、`evaluate_global_zoning_envelope`、`inspect_statutory_planning_conditions`、`compare_dual_track_sunlight_audit` |
| 全球规划法系与上位条件解读 · `pack_global_regulations` | 写草案 | `tag_context_building_sensitivity` |
| 片区容量统筹、更新算账与全域整治 · `pack_district_economics_rural` | 只读 | `solve_district_capacity_transfer`、`preview_network_and_parcel_subdivision`、`inspect_parcel_ownership_fragmentation`、`evaluate_renewal_financial_proforma`、`evaluate_rural_consolidation_and_hazards` |
| 片区容量统筹、更新算账与全域整治 · `pack_district_economics_rural` | 写草案 | `save_network_subdivision_draft`、`save_rural_consolidation_plan` |
| 竖向土方、地下空间与市政物理场 · `pack_terrain_underground_infra` | 只读 | `evaluate_terrain_vertical_grading`、`evaluate_underground_space_and_green_discount`、`simulate_spatial_sponge_inundation`、`simulate_wind_ventilation_fai`、`audit_municipal_capacity_and_nimby` |
| 竖向土方、地下空间与市政物理场 · `pack_terrain_underground_infra` | 写草案 | `save_terrain_grading_plan`、`save_underground_space_study` |
| 动态城乡体检与时空诊断 · `pack_urban_health_check` | 只读 | `evaluate_multimodal_transit_isochrone`、`evaluate_facility_supply_demand_e2sfca`、`analyze_diurnal_vitality_tidal`、`analyze_historical_morphology_evolution` |
| 动态城乡体检与时空诊断 · `pack_urban_health_check` | 写草案 | `save_urban_health_check_scorecard` |
| 控规法定图则与参数化制图 · `pack_planning_cartography` | 只读 | `list_cartography_artifacts` |
| 控规法定图则与参数化制图 · `pack_planning_cartography` | 写草案 | `compile_control_unit_sheet`、`compile_street_cross_section`、`compile_streetscape_elevation`、`compile_spatial_structure_diagram` |
| 多目标帕累托优化、多工种会审、设计锁协同与评测基准 · `pack_l6_cognition_benchmark` | 只读 | `run_pareto_massing_frontier`、`run_spatial_morphology_critic`、`run_disciplinary_joint_review`、`inspect_human_design_locks_and_diff`、`run_planning_eval_benchmark` |
| 多目标帕累托优化、多工种会审、设计锁协同与评测基准 · `pack_l6_cognition_benchmark` | 写草案 | `rebalance_around_human_design_locks` |
| 工程建库与红线引导 · `pack_workspace_bootstrap` | 只读 | `list_projects`、`get_workspace_readiness`、`geocode_place_and_propose_redline` |
| 工程建库与红线引导 · `pack_workspace_bootstrap` | 写工程 | `create_project_workspace`、`switch_project`、`confirm_preset_redline` |
| 底图与资料自动获取 · `pack_data_acquisition` | 只读 | `extract_conditions_from_materials` |
| 底图与资料自动获取 · `pack_data_acquisition` | 写工程 | `auto_hydrate_site_context`、`fetch_osm_reference_for_redline` |
| 核心工作流阶段执行 · `pack_core_workflow_stages` | 写工程 | `run_spatial_syntax_analysis`、`compute_ahp_mpi_ranking`、`lock_target_plot` |
| 界面引导与法定法规检索 · `pack_ui_navigation` | 只读 | `propose_ui_action`、`query_statutory_rag` |
| 空间 AIGC 影像工坊 · `pack_aigc_studio` | 付费媒体 | `generate_nano_banana_image` |

<!-- registry:end -->

## 超时、取消和结果核查

[执行器](../desktop/backend/harness_core/tool_execution.py)为工具调用设置等待期限。工具仍在后台时保留执行位置，同一工程的写工具不会同时运行。收到 `TOOL_TIMEOUT`、`TOOL_CANCELLED` 或 `TOOL_BUSY`，先检查任务和成果，再决定是否重新提交。接入取消检查的计算可在提交前停止。已提交的调用、外部服务或未接入检查的线程可能继续执行。

## 桌面端 Electron E2E 工作站脚本索引（`tests/desktop/harness_*.cjs`）

当前仓库已入库的 17 个工作站 E2E 脚本：

| 层次 / 范围 | 脚本路径 |
| --- | --- |
| 通用布局与过程图库 | `tests/desktop/harness_brief_layout.cjs`、`tests/desktop/harness_figures_gallery_workstation.cjs` |
| SP1–SP5 工作站 | `tests/desktop/harness_sp1_workstation.cjs`、`tests/desktop/harness_sp2_workstation.cjs`、`tests/desktop/harness_sp3_workstation.cjs`、`tests/desktop/harness_sp4_workstation.cjs`、`tests/desktop/harness_sp5_workstation.cjs` |
| L4 专业求解器 | `tests/desktop/harness_l4_workstation.cjs` |
| L5-A / L5-B / L5-C | `tests/desktop/harness_l5a_agent_workstation.cjs`、`tests/desktop/harness_l5b_modeling_workstation.cjs`、`tests/desktop/harness_l5c_delivery_workstation.cjs` |
| L6-A / L6-B / L6-C / L6-D / L6-E / L6-F | `tests/desktop/harness_l6a_global_statutory_workstation.cjs`、`tests/desktop/harness_l6b_district_renewal_workstation.cjs`、`tests/desktop/harness_l6c_engineering_workstation.cjs`、`tests/desktop/harness_l6d_urban_health_workstation.cjs`、`tests/desktop/harness_l6e_cartography_workstation.cjs`、`tests/desktop/harness_l6f_cognition_workstation.cjs` |
