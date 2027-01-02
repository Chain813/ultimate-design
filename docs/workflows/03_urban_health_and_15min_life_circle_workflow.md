# 03 · 动态城市体检与 15 分钟生活圈工作流

[工作流总览](README.md) · [模块功能与边界](../HARNESS_MODULES.md) · [交付验收标准](../practitioner/DELIVERABLES_STANDARDS.md)

本工作流对标《国土空间规划城市体检评估规程》（2025 版）与城市居住区规划设计标准（GB 50180），串联 UltimateDESIGN 的 `pack_urban_health_check` 与 `pack_diagnosis` 工具链，实现从“静态设施点位统计”向“考虑容量约束、高峰衰减与昼夜潮汐的动态时空体检”升级。

---

## 一、核心体检维度与工具链路

| 体检维度 | 规划评估问题 | 对应工具 | 典型缺数边界（C3） |
| --- | --- | --- | --- |
| **15 分钟生活圈基础覆盖** | 社区级教育、医疗、养老、商业、公园绿地步行可达性 | `analyze_15min_life_circle`、`get_diagnosis_summary` | 缺 POI 或路网时返回缺数，不伪造覆盖率 |
| **多模式公交/轨交等时圈** | 15/30/45 分钟公交可达范围、800m 轨道覆盖率、早晚峰衰减比 | `evaluate_multimodal_transit_isochrone` | 缺 GTFS（限 ≤25 MB 安全 ZIP）或时刻表时返回 `insufficient_data` |
| **公服设施真实供需匹配** | 识别「步行能走到、但学位/床位/绿地面积严重超载」的假达标设施 | `evaluate_facility_supply_demand_e2sfca` | 缺分龄人口或设施真实容量字段时不补零 |
| **昼夜人群活力潮汐** | 识别空心化商务区、卧城潮汐外流与夜间活力留存率（24h 香农熵） | `analyze_diurnal_vitality_tidal` | 少于 2 个时段返回 `insufficient_data`；**任何 PII 敏感列（手机号/IMSI/IMEI/MAC/身份证/用户 ID）强制 HTTP 400 拦截** |
| **多期历史肌理演变** | 对比历史与现状建筑/路网，计算存留/改扩建/拆除/新建 IoU 与基底粗化倍率 | `analyze_historical_morphology_evolution` | 少于 2 期历史快照时返回 `insufficient_data` |
| **体检综合评分卡归档** | 汇总上述已实测维度并写入隔离底账，供交付说明书只读引用 | `save_urban_health_check_scorecard` | 未实测维度在报告中显式标注「数据不足（未实测）」 |

---

## 二、常见公服设施与空间物理参考底账

在开展 E2SFCA 供需校核、方案补短板选址与街道断面设计时，可对照以下行业通用规划基准做快速合理性复核（正式报批须以当地现行控制性详规与最新地方技术规定为准）：

| 类别 | 关键规划控制项 | 常用参考区间 / 基准 | 复核关注点 |
| --- | --- | --- | --- |
| **基础教育** | 幼儿园 / 小学 / 中学服务半径 | 幼儿园 300m、小学 500m、中学 1000m | 核查是否跨越城市快速路/主干路，校门前须留缓冲集散空间 |
| **公园绿地** | 社区公园 / 游园步行可达 | 300m 见绿、500m 见园（5–10 分钟步行） | 结合 E2SFCA 检查人均有效绿地面积，避免“有绿地但进不去/过小” |
| **商业与街道** | 适人步行商业街断面与街谷高宽比（D/H） | 步行商业街宽宜 8–15m；宜人街谷 D/H 常见 1:1–1:2 | 街道过宽易失围合感，过窄易致日照与压迫感问题 |
| **建筑层高模数** | 住宅 / 办公 / 商业首层标准层高 | 住宅 ~3.0m、办公 ~4.2m、商业首层 ~5.4–6.0m | 用于体块推敲与白模估算时严禁脱离物理常识随意取值 |
| **无障碍与车库** | 无障碍坡道坡度 / 地下车库经济柱网 | 坡道极限 1:12；双车位经济柱网常见 8.1m×8.1m | 联动 `evaluate_underground_space_and_green_discount` 校核车位效率 |

---

## 三、标准 5 步执行链路

1. **数据合规与脱敏预检**：
   - 核对输入表格不含任何个人身份信息（PII）；GTFS 压缩包严格控制在 25 MB 以内。
   - 调用 `inspect_site_data_quality` 盘点路网、POI、分龄人口与设施容量字段完整度。
2. **静态 + 动态可达性双轨测算**：
   - 并行执行 `analyze_15min_life_circle` 与 `evaluate_multimodal_transit_isochrone`，对比纯步行与公交/轨交服务边界。
3. **容量约束供需诊断（E2SFCA）**：
   - 调用 `evaluate_facility_supply_demand_e2sfca`，输出「盲区清单」与「可达但超载设施清单」。
4. **活力潮汐与历史肌理叠加**：
   - 按数据可用性调用 `analyze_diurnal_vitality_tidal` 与 `analyze_historical_morphology_evolution`，识别“功能单一导致夜间空心”或“大拆大建导致肌理粗化”的片区。
5. **归档体检评分卡并转入更新补短板**：
   - 调用 `save_urban_health_check_scorecard` 归档结果；
   - 对缺口最突出的片区，衔接 `pack_district_economics_rural` 寻找可置换存量地块并评估微更新财务可行性。

---

## 四、实用 Prompt 模板（动态城市体检）

```text
请按「2025 动态城市体检与 15 分钟生活圈工作流」对当前工程开展体检诊断：
1. 检查当前工程已具备哪些体检输入（路网、POI、分龄人口、设施容量、GTFS、分时段活力、历史快照），明确列出缺失项；
2. 对已具备数据的维度依次调用 pack_urban_health_check 与 pack_diagnosis 工具，重点识别「服务盲区」与「步行可达但超载」两类短板；
3. 将已实测结果归档至城市体检评分卡，对未实测维度保持 insufficient_data，最后给出 3 条可落地的补短板选址建议。
```
