# 02 · 国际事务所叙事框架与城市更新工作流

[工作流总览](README.md) · [设计辅助示例](../skills/urban_design_ai_agent_skill.md) · [协商与听证规范](../skills/open_source_urban_planning_agent_specs.md)

高密度老城微更新与滨水复兴项目最常见的问题是“有分析但没有主线、有图纸但缺乏经济与实施闭环”。本工作流提炼国际一线城市设计事务所（以跨学科生态与城市更新实践为代表）经典的 **6 步叙事骨架**，结合国内顶院更新实务与分析图色彩规范，直接映射到 UltimateDESIGN 的全流程工具链。

---

## 一、六步城市更新叙事链与工具映射

```text
[1 区域水文地理溯源] → [2 现状痛点与冲突诊断] → [3 极简愿景与策略共识]
         ↓                                                    ↓
[6 分期实施与财务闭环] ← [5 催化性锚点与微观剖切] ← [4 蓝/绿/灰/红分层系统推导]
```

### 阶段 1 · 区域水文地理与历史肌理溯源
- **规划逻辑**：不从红线孤立起笔，先讲清片区在更大尺度的水系脉络、交通走廊与历史演进逻辑。
- **推荐工具**：
  - `get_authorized_project_meta`、`query_site_features`
  - `analyze_historical_morphology_evolution`（如有历史多期快照，量化存留率与肌理粗化倍率）
  - `analyze_terrain_slope`（识别自然地势与低洼汇水格局）
- **输出要求**：交代片区范围、底图来源、历史肌理特征与宏观结构关系。

### 阶段 2 · 现状痛点与核心冲突诊断
- **规划逻辑**：用可核验的定量指标呈现空间张力（如高整合度路网却缺乏可达慢行、高密老城绿视率偏低、昼夜活力失衡）。
- **推荐工具**：
  - `run_s2_quantitative_diagnosis`、`compute_spatial_syntax_metrics`（多半径 R400m / R800m / 全局整合度与穿行度）
  - `inspect_streetview_gvi`、`measure_urban_morphology`、`compute_ahp_mpi_ranking`、`lock_target_plot`
  - `analyze_diurnal_vitality_tidal`（识别空心化或潮汐外流区）
- **输出要求**：每个痛点必须附观测口径、样本范围与缺失值说明，禁止把模拟估计写作实测现状。

### 阶段 3 · 极简愿景隐喻与多方博弈共识
- **规划逻辑**：凝练一句直指核心矛盾的片区愿景，并在政府、居民与实施主体三方诉求之间建立透明的权衡矩阵。
- **推荐工具**：
  - `inspect_strategy_and_sandbox`、`evaluate_stakeholder_negotiation`
  - `inspect_parcel_ownership_fragmentation`（只读核查人工维护的产权碎片化台账，评估改造阻力）
- **输出要求**：区分“已锁定法定条件”与“可协商弹性条款”，明确争议点与补充调研需求。

### 阶段 4 · 蓝 / 绿 / 灰 / 红分层系统推导
- **规划逻辑**：按 **水系统（蓝）→ 生态绿网与微气候（绿）→ 道路与慢行体系（灰）→ 土地利用与开发体块（红/黄）** 的顺序逐层推导，避免本末倒置。
- **推荐工具**：
  - 蓝/绿系统：`estimate_sponge_city_runoff`、`simulate_spatial_sponge_inundation`、`simulate_wind_ventilation_fai`、`estimate_solar_microclimate`
  - 灰系统：`preview_network_and_parcel_subdivision`（打通断头路、微循环慢行织补）
  - 红/黄系统：`run_pareto_massing_frontier`、`run_spatial_morphology_critic`、`check_district_fabric`
- **输出要求**：各系统之间做冲突交叉检查，必要时调用 `run_disciplinary_joint_review` 执行四专业并行会审。

### 阶段 5 · 催化性锚点与微观剖切表达
- **规划逻辑**：挑选 1–2 个最具示范效应的启动地块或滨水/街巷节点，用剖面、沿街立面与改造前后对照落地空间尺度。
- **推荐工具**：
  - `compile_street_cross_section`（街道 U 型断面、D/H 高宽比、地下管槽）
  - `compile_streetscape_elevation`（连续沿街立面与天际线限高剖面）
  - `compile_spatial_structure_diagram`（严格零漂移矢量空间结构/视线通廊/慢行环网/更新行动图）
  - `render_white_model_view`、`verify_camera_consistency`、`compose_thematic_board`

### 阶段 6 · 分期时序、财务算账与交付闭环
- **规划逻辑**：回答“钱从哪来、先拆先建哪块、指标是否自洽”。
- **推荐工具**：
  - `evaluate_renewal_financial_proforma`（全周期 NPV / IRR / 动态回收期 / 盈亏平衡容积率，受 L6-A 锁定上限约束）
  - `estimate_renewal_balance`
  - `stage11_phasing_sync`（注意 `mode="commit"` 属 C5 高风险动作，须人工审批）
  - `assemble_delivery_dossier`、`generate_full_report_docx`、`generate_presentation_pptx`

---

## 二、专题分析图谱系与出图视觉规范（参考标准）

在 `compose_thematic_board`、过程图库导出及后期 AI/PS 深化时，建议遵循以下通用视觉层次原则，避免“高饱和度彩虹图”破坏专业可读性：

| 分析图类型 | 推荐视觉组织 | 色彩与图层纪律 |
| --- | --- | --- |
| **底图与建筑体块** | 低对比暖灰/米白基底 + 轻量化现状建筑 | 建筑阴影忌用纯黑 `#000000`，建议浅冷灰叠加约 `40%–45%` 透明度 |
| **交通流线图** | 车行细实线（冷灰）+ 慢行长虚线（高辨识暖色） | 立体交通或 TOD 分流优先采用等轴测分层表达 |
| **蓝绿生态网络** | 水系低饱和青蓝（如 `#7CA595` / `#87B8B5`）+ 绿地灰豆绿（如 `#B6C9BE`） | 保持底图退后，突出水陆交界与生态廊道连续性 |
| **功能业态分区** | 黑白图底 + 莫兰迪色块（如珊瑚粉 `#F3709A`、暖黄 `#EFC41F`、赤陶橙 `#EB7334`） | 色块间保留细白边界，避免相邻高饱和色冲突 |
| **视线通廊与微气候** | 半透明视域扇形（`20%–30%` 透明度）+ 流线型风道箭头 | 所有通廊与节点必须锚定真实底图 `stable_uid`，严禁漂移手绘（C2） |

---

## 三、实用 Prompt 模板（历史街区 / 城市更新）

```text
请以「6 步城市更新叙事工作流」推进当前工程的方案诊断与策略推演：
1. 先用只读工具汇总现状底图、空间句法与地块评分，指出 3 个最核心的空间冲突（注明数据口径与缺失项）；
2. 结合产权与规划条件约束，按蓝-绿-灰-红顺序提出分系统更新策略，并运行日照/消防/肌理校验；
3. 对重点启动地块执行更新财务 Pro Forma 预演与四专业联合会审；
4. 输出结构化 6 步汇报提纲，并列出下一步需要人工确认的审批或锁定项。
```
