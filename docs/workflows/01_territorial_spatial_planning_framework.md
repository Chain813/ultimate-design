# 01 · 国土空间规划与控规编制工作流

[工作流总览](README.md) · [模块功能与边界](../HARNESS_MODULES.md) · [数据准备规范](../practitioner/DATA_PREPARATION_WORKFLOW.md)

本工作流依据我国“五级三类”国土空间规划体系与控制性详细规划编制实务，将底线管控、用地适用性评价、控规强条/引导条校核、片区容量统筹与法定图则编译映射到 UltimateDESIGN 的确定性工具链中。

---

## 一、规划体系与平台能力对应关系

| 规划层次 / 编制内容 | 核心规划任务 | UltimateDESIGN 对应工具包与工具 | 硬性红线与输出要求 |
| --- | --- | --- | --- |
| **上位底线管控**（双评价 / 三区三线） | 核查生态保护红线、永久基本农田、城镇开发边界与用地兼容性 | `pack_statutory`：`check_three_lines_compliance`、`check_planning_rules_and_rag` | 缺三区三线底图时必须返回 `insufficient_data`，不得默认放行 |
| **法定规划条件建账**（强条锁定） | 抽取《规划条件通知书》中的用地性质、容积率上限、建筑密度、绿地率、限高、退线 | `pack_data_acquisition`：`extract_conditions_from_materials`<br>`pack_global_regulations`：`inspect_statutory_planning_conditions` | 抽取 100% 本机离线完成；**锁定/解锁仅限桌面 UI 人工操作（C7）** |
| **用地适用性与竖向工程** | 坡度分析、防洪安全标高、土方平衡、市政给排水/电力/采暖承载力与邻避校核 | `pack_perception`：`analyze_terrain_slope`<br>`pack_terrain_underground_infra`：`evaluate_terrain_vertical_grading`、`audit_municipal_capacity_and_nimby` | 缺 DEM 或上位管网余量数据时显式标注缺口 |
| **控规单元容量统筹与分合** | 单元总容量锁定、跨地块容积率转移、路网断头路打通与面积守恒宗地分合 | `pack_district_economics_rural`：`solve_district_capacity_transfer`、`preview_network_and_parcel_subdivision`、`save_network_subdivision_draft` | 受 L6-A 已锁定上限硬钳位，并联动高峰交通与 GB 50180 公服承载力 |
| **地方技术规定与日照消防终审** | 按气候区/地方规则包校核退线、建筑间距、日照不恶化、高层消防登高场地 | `pack_global_regulations`：`list_global_regulation_packs`、`evaluate_global_zoning_envelope`、`compare_dual_track_sunlight_audit`<br>`pack_statutory`：`check_sunlight_and_fire` | 优先匹配对应气候区规则包（如长三角 `cn_east_yangtze`）；场内外日照双轨复核 |
| **法定控规图则与断面编译** | 输出控规分地块图则卡、CJJ 37 街道横断面、空间结构意向图 | `pack_planning_cartography`：`compile_control_unit_sheet`、`compile_street_cross_section`、`compile_spatial_structure_diagram` | 禁止手写原始坐标（C2）；同步输出 SVG / 300 DPI PNG / R2010 米制 DXF |

---

## 二、标准 6 步执行链路

### Step 1 · 基地底账与资料盘点
1. 调用 `get_authorized_project_meta`、`inspect_site_data_quality` 核对红线、地块、现状建筑与路网图层。
2. 调用 `search_project_materials_summary` 检索项目资料库中是否已上传上位总规/控规文本或《规划条件通知书》。

### Step 2 · 底线与上位条件锁定（不可跳过）
1. 调用 `check_three_lines_compliance` 核查生态保护红线、永久基本农田及城镇开发边界冲突。
2. 若资料库含规划条件文件，调用 `extract_conditions_from_materials` 离线抽取候选指标；**提醒用户在桌面端 UI 核对并人工锁定**，再以 `inspect_statutory_planning_conditions` 读取已锁定的硬边界。

### Step 3 · 地方规范包与用地容量校核
1. 调用 `list_global_regulation_packs` 选择与基地匹配的区域规则包（例如长三角选用 `cn_east_yangtze`，严寒地区选用 `cn_northeast_severe_cold`）。
2. 调用 `evaluate_global_zoning_envelope` 生成退线与包络约束；若涉及多地块统筹，调用 `solve_district_capacity_transfer` 校核单元总计容面积与容积率转移边界。

### Step 4 · 竖向、地下空间与市政工程复核
1. 如有 DEM/高程点数据，调用 `evaluate_terrain_vertical_grading` 校验道路纵坡与土方平衡。
2. 如涉及地下室与绿地折算，调用 `evaluate_underground_space_and_green_discount` 核对覆土深度与 L6-A 锁定绿地率下限。
3. 调用 `audit_municipal_capacity_and_nimby` 检查市政设施负荷与消防站/邻避缓冲约束。

### Step 5 · 体块与日照消防双轨校验
1. 调用 `evaluate_s4_massing` / `optimize_s4_massing_params` 生成合规体块草案。
2. 调用 `check_sunlight_and_fire` 与 `compare_dual_track_sunlight_audit` 校核 GB 50180 日照及 GB 50016 消防间距与登高操作场地。

### Step 6 · 法定图则与成果交付
1. 调用 `compile_control_unit_sheet` 生成分地块控规图则卡（自动标注交叉口禁开口段与推荐出入口）。
2. 调用 `compile_street_cross_section` 核对 CJJ 37 红线宽度守恒与街谷高宽比（D/H）。
3. 调用 `export_cgcs2000_vector` 与 `generate_full_report_docx` 导出 CGCS2000 矢量及零矛盾设计说明书。

---

## 三、控规指标核查与资料准备清单

| 数据/指标类别 | 必需字段或文件 | 缺失时平台行为 | 复核要点 |
| --- | --- | --- | --- |
| 规划范围与宗地 | 红线、地块多边形（含用地代码与面积） | 阻断容量与图则编译 | 核对 CGCS2000 投影带号，避免经纬度直接算面积 |
| 法定规划条件 | 容积率上限、建筑密度、绿地率、限高、退线 | 仅作方案研究，不具硬钳位 | 区分强制性指标（不可突破）与引导性指标 |
| 三区三线底图 | 生态红线/基本农田/开发边界矢量 | `insufficient_data` | 禁止在无底图时默认标注“合规” |
| 道路红线与等级 | 路网中心线/红线宽度/道路等级 | 缺路宽时退线算子报缺数 | 核对主干路、次干路、支路红线宽度守恒 |
| 地形与市政资料 | DEM/高程点、上位管网余量 | 工程专项标「数据不足（未实测）」 | 正式报建须经有资质设计院所复核 |

---

## 四、实用 Prompt 模板（可直接粘贴到 AI 助手）

```text
请按「国土空间规划与控规编制工作流」对当前工程执行合规预审：
1. 先检查项目元数据、数据质量与已锁定的上位规划条件；
2. 匹配对应气候区规则包，执行三区三线、退线包络、日照消防与片区容量校核；
3. 明确区分「已实测数据」「规则校验结果」和「缺数待补项（insufficient_data）」，绝不补零或虚构条文号；
4. 最后列出阻塞报批的关键冲突点与下一步需人工确认的硬边界。
```
