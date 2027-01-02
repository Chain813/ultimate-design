# 生活圈空间推演：首条可运行的 R1 工作流

范围：从已保存的研究边界和核实过的调查资料开始，做 15 分钟步行生活圈方案比选。程序把模型提案实际写成方案图层，不会修改原始项目图层。本阶段不承诺从零自动获取任意城市的调查或完成正式规划。

## 把生活圈用作选址证据

通用 Agent 可将生活圈分析与其他工具组合，R1 提供限定任务的推演流程。比较两个选址时固定步速、出入口、网络和时间阈值。逐点检查因河流、封闭街坊或缺路造成的断点。只有设施覆盖面时，把结论限定在覆盖范围。人口分组和服务能力需要另取数据。[完整选址示例](handover/AGENT_GUIDE.md)

## 使用路径

1. 建立独立项目，在「数据与底图」导入或绘制并保存研究边界。
2. 在主地图打开「生活圈推演」。可先点「盘点数据」查缺件。普通道路、建筑或地点图层显示为项目参考资料，不会自动升级为可通行证据。
3. 上传本地调查 JSON，确认可在本机使用。任务模式有三种：「本地规则（不是 AI）」用于参考试算；「DeepSeek API」在已配置 `DEEPSEEK_API_KEY` 且用户显式勾选脱敏外发确认后可用（仅发送匿名代号与统计摘要，单次硬限 ≤12 轮、每轮 ≤256 tokens，绝不发送坐标/几何/源路径）；「本机模型」仅在已有本机 Ollama 配置且服务就绪时可用，绝不自动转云端。规则模式选合格候选，不能说是最优选址。
4. 开始后可查看盘点、分页取证、写入 A/B、验算、比选轨迹。只有两个有效且不同的方案同时通过，才会自动保存一份可编辑草稿。
5. 选 A 或 B 查看服务入口、接入步道、服务用地。入口可在地图另点位置后重算；线和面可用高级 GeoJSON 几何编辑，重算不通过则保留旧修订。可撤销并在更换项目、重启后从项目档案重开。
6. 确认采用只记录决定，不覆盖原图层。导出 GeoPackage 或 GeoJSON 后可以在 GIS 中继续编辑。GeoPackage 包含分类型图层、A/B 字段及对象来源标识。

## 调查文件

空模板是提纲，下载不等于已有核验记录。采用 WGS84 经度/纬度二元坐标。几何使用标准 GeoJSON（传裸几何，非 Feature 包装）。资料来源清单须包含可追溯的来源编号、简短名称及 YYYY-MM-DD 日期。不在文件内填账号、密钥、私人标识或文件路径。

| 字段 | 输入说明 |
| --- | --- |
| source_manifest | 来源记录：ref、label、date。对象 evidence_refs 引用这些编号。 |
| profile | time（如 09:00）、speed_mps、minutes（固定 15）、user_group（pedestrian）。 |
| walk_network.nodes | node_ref、level、Point geometry。坐标和层级对应真实节点。 |
| walk_network.edges | edge_ref、from_ref、to_ref、level、bidirectional、access_status、open_conditions、LineString geometry、evidence_refs。只有符合时窗、方向和授权的有效边进入核验图。 |
| walk_network.barriers | 已查明的障碍 GeoJSON 几何。 |
| origins | ref、node_ref、evidence_refs；已知时填 population；不详时省略，不填 0 代替。 |
| facilities | ref、node_ref、verified、open_conditions、evidence_refs；确知容量时提供 capacity。 |
| candidates | ref、mode（reuse 或 new）、parcel_ref、parcel、gate_node_ref、from_node_ref、approved_corridor、width_m、evidence_refs、allowed。可提供获准 path；省略时，若轴线与全宽均符合已核验通道才生成直线，否则提示补证或改路。 |
| locked | 不允许方案侵占的空间 GeoJSON 几何。 |

可达人口不是实际服务量，缺人口时只使用空间可达口径，缺容量不声称能满足需求。现状路网与规划接入分开算；开放条件不确定不会自动算成可通行。锁定范围或算法口径更新后，旧稿可查、可导，不可继续采纳。首版不做真实路况实时校准或法定审批。

## 开发者与验收

受控工具协议包括盘点、分批证据、在方案域落入候选、重算、比选。模型拿本机调研摘要和对象引用，不算 GIS 数值、不能落任意系统路径、不能直接采用。GIS 对同一输入戳、坐标系、速度及时间窗计算；导出的方案几何、业务字段和证据 ID 可以对照。脚本替身、规则模式和真实模型验收必须分别记载；前两者不证明真实模型表现。