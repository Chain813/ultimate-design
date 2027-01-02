# 04 · 外部 SketchUp 城市白模接入与 DCC 协同工作流

[工作流总览](README.md) · [本地 DCC 桥接说明](../../tools/dcc_bridges/README.md) · [模块功能与边界](../HARNESS_MODULES.md)

在实际城市设计与课程作业中，规划师常需要将外部整理好的 SketchUp（`.skp`）城市白模、现状周边体块或手工推敲方案与 UltimateDESIGN 的三维场景 IR（CityJSON 2.0）、日照光追、控规校核及人工设计意图锁（C7）打通。本工作流提供从外部白模清洗、图层标准化到双向桥接与几何 Diff 锁定的完整操作规程。

> **合规提醒**：第三方商业素材库或未获授权的 `.skp` 白模文件仅限本地项目目录使用，严禁提交至公开开源仓库或随交付包二次分发。

---

## 一、UltimateDESIGN SketchUp 标准图层（Tags）与材质契约

`desktop/backend/harness_modeling/sketchup_bridge.py` 定义了 7 层标准语义标签（`SKETCHUP_TAGS`）。外部白模在进入工作台或通过实时桥接同步前，建议按以下语义归层，以便下游自动识别现状、退线与拟建体块：

| 标准 Tag 名称 | 语义职责 | 默认参考材质键 | 关键注意点 |
| --- | --- | --- | --- |
| `UD_01_Boundary` | 项目研究红线 / 宗地边界 | `boundary_red` | 闭合平面多边形，严禁随意缩放偏移 |
| `UD_02_Setback` | 退线控制线 / 可建包络边界 | `setback_amber` | 对应 L6-A 法规退线基准，勿与建筑实体混层 |
| `UD_03_Existing` | 周边保留/现状白模建筑 | `existing_gray` | 仅作日照遮挡与肌理上下文，勿与拟建体块合并成单组 |
| `UD_04_Proposed_Podium` | 拟建裙房体块 | `proposed_podium` | 按独立 Group/Component 组织，便于 Diff 追踪 |
| `UD_05_Proposed_Tower` | 拟建塔楼体块 | `proposed_tower` | 与裙房分体分组，确保塔楼覆盖率与退台校验准确 |
| `UD_06_Roads` | 道路红线与路网面域 | `road_asphalt` | 贴合基底标高，避免与建筑底面 Z-fighting |
| `UD_07_GreenWater` | 公园绿地与水体 | `green_park` / `water_blue` | 区分开放空间与水体，便于绿地率与蓝线核查 |

---

## 二、外部城市白模接入前 6 项清洗检查表

拿到外部 `.skp` 城市白模（尤其是多来源拼合的基地白模）时，按顺序完成清洗再导出或桥接：

1. **单位与尺度核验**：在 SketchUp「窗口 → 模型信息 → 单位」中强制设为 **米（Meters）**；抽测一栋标准住宅层高（约 2.9–3.1m）或主干道宽（24–40m），排除毫米/英尺误缩放导致的 1000 倍偏差。
2. **坐标原点归零**：避免模型距离世界原点 `(0, 0, 0)` 数百公里（CGCS2000 原始大坐标直接进 SU 会引发视图破面与浮点抖动）；使用工作台导出包附带的 `origin_meta.json` 保持局部原点与地理坐标的可逆映射。
3. **清理冗余资产**：清除未使用的组件、高面数配景树/人物/车辆、商业贴图材质与 `.skb` 自动备份文件，仅保留干净体块几何。
4. **法线方向统一**：检查建筑外立面是否为正面（白色默认面），翻转反面（蓝灰色面），防止 3D 光追日照与导出 `.dae/.obj` 出现法线穿透。
5. **实体闭合与独立成组**：每栋独立建筑（尤其是拟建裙房与塔楼）各自成独立 Group/Component，避免整片街区炸散成粘连散面导致体积/面积无法统计。
6. **按 `UD_01..07` 归层**：将现状建筑、拟建体块、红线、道路和绿地水系归入上表 7 个标准 Tag。

---

## 三、端到端双向协同工具链（`pack_modeling_dcc` + `pack_l6_cognition_benchmark`）

### 路径 A · 离线包工作流（无需开启实时桥接，最稳妥）
1. 在工作台调用 `build_scene_ir_from_project` 构建当前工程的 CityJSON 2.0 统一场景 IR。
2. 调用 `export_sketchup_bundle` 生成离线 ZIP（内含 `scene_sketchup.dae`、`scene_sketchup.obj`、`scene_sketchup.mtl`、`build_urban_scene.rb`、`origin_meta.json` 与 `gb45438_metadata.json`）。
3. 在 SketchUp 中运行 `build_urban_scene.rb` 或导入 `.dae`，叠加外部白模上下文完成手工体块推敲。
4. 如同步输出 CAD 线稿，调用 `export_cad_dxf_bundle` 与 `audit_imported_cad_dxf` 核验国标 5 层米制 DXF。

### 路径 B · 本地实时桥接与人工设计意图锁（C5 + C7 双护栏）
1. 在 SketchUp 扩展管理器安装工作台生成的 `.rbz` 插件，并确保本机回环桥接运行在 `127.0.0.1:19831–19833` 且配置有效 `UD_BRIDGE_TOKEN`。
2. 调用 `inspect_dcc_bridges` 确认桥接在线。
3. 需要把工作台方案推送到 SketchUp 时，调用 `sync_live_dcc_scene`（**属 C5 高风险外部写入，必然触发 `waiting_approval` 等待人工批准**）。
4. 当规划师在 SketchUp 中手工调整了关键体块位置、高度或退线后：
   - 调用 `inspect_human_design_locks_and_diff` 识别双向几何 Diff（5 类变更）；
   - 由规划师在桌面端 UI 人工确认锁定核心设计意图（**C7 人工独占，Agent 无权修改或解锁**）；
   - 调用 `rebalance_around_human_design_locks` 在冻结人工锁定体块的前提下，自动配平其余未锁定地块的指标；
   - 最后调用 `raytrace_scene_3d_physics` 与 `capture_dcc_viewport` 复核真 3D 日照光追并截取方案视口。

---

## 四、实用 Prompt 模板（白模联动与设计锁）

```text
请协助执行「SketchUp 白模协同与设计锁复核」工作流：
1. 调用 build_scene_ir_from_project 与 inspect_dcc_bridges 检查当前场景 IR 与本机桥接状态；
2. 导出离线 SketchUp 场景包（export_sketchup_bundle）并核对 UD_01..UD_07 分层完整性；
3. 若检测到手工体块修改，调用 inspect_human_design_locks_and_diff 列出差异清单，等待我在 UI 中确认设计锁后再执行未锁定地块指标配平与 3D 日照光追复核。
```
