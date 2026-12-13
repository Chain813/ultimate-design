# 城市更新与城市设计数字化平台 AI 辅助设计指南 (AI-Assisted Urban Design & Renewal Platform Skill Manual)

本手册规范了在**城市更新数字化与 AI 辅助设计平台**中，AI 智能体（Agents）与算法如何与城乡规划专业逻辑、空间约束及出图系统进行对接的通用规则与业务方法（Domain-Specific Skill）。

---

## 1. 从数据量化诊断到空间决策的映射逻辑

在城市更新前期（Stage 04-05），AI 辅助决策必须基于数据分析（如 POI、空间句法、街道品质街景数据），将定量的“分析指标”自动映射为定性的“更新决策”。

### 1.1 指标映射矩阵标准
当 AI 智能体读取现状量化报告时，应遵循以下推理规则：

| 输入量化指标状态 | 空间句法可达性 | 对应诊断结论 | 推荐更新动作 (Stage 11) | 用地/建筑控制引导 (Stage 12) |
| :--- | :--- | :--- | :--- | :--- |
| **MPI (更新潜力) 高** | 低 (空间凹陷) | 活力极低、交通阻隔的低效资产 | **功能置换/改造** (置换为青年文创、口袋公园) | 适度提高开发强度，加密人行微循环支路，打破封闭围墙。 |
| **MPI (更新潜力) 低** | 高 (全局红区) | 街区结构稳固，历史文化价值高 | **保护修缮/保留** (历史建筑、传统院落) | 限制新建高度（限高9-12m），禁止大拆大建，保持原有肌理。 |
| **GVI (绿视率) < 10%** | 任意 | 绿化严重缺失，街道消极硬质 | **微更新织补** (插建口袋公园) | 划定 300 米服务缓冲绿带，增加垂直绿化与透水铺装。 |

---

## 2. 城市更新多智能体博弈决策模型 (Stage 07)

在城市更新中，空间利益冲突复杂。平台利用三个 AI 智能体扮演不同的利益主体，进行 RAG（检索增强生成）政策约束下的协同协商。智能体在对话交互中必须遵循以下专业角色逻辑：

### 2.1 角色提示词工程规范 (Agent Personas)
- **居民智能体 (Community Representative)**:
  - **核心诉求**：生活便利性、日照采光、公共绿地、社区养老、平价商业。
  - **抗拒行为**：高强度商业开发带来的噪声、遮光、租金暴涨和传统邻里关系的瓦解。
- **开发商智能体 (Real Estate Developer)**:
  - **核心诉求**：投资回报率 (ROI)、高容积率 (FAR)、商业配比、临街铺面活力、开发周期。
  - **抗拒行为**：过分严格的限高、极低容积率的无偿绿化要求、过长的保护审批流程。
- **规划师智能体 (Urban Planner & Government)**:
  - **核心诉求**：上位规划合规、历史风貌协调（紫线/高度红线控制）、生态韧性、交通连通性。
  - **博弈机制**：利用“动态共识雷达”监控各方满意度，通过指标置换（如“开发商增加地下公共停车场以交换 0.2 的容积率奖励”）引导博弈走向多赢。

---

## 3. AIGC 城市设计生图控制与提示词工程（`05 地段生形` · Stage 15 & Stage 10）

城市设计生图绝非随意的艺术创作，必须受到规划刚性边界与既有肌理的空间约束。在 `UltimateDESIGN v7.2+` 中支持 **云端零显卡多模态锚定（Gemini Interactions API：UrbanDraw / Google 官方）** 与 **本地涉密离线引擎（Stable Diffusion + ControlNet）** 双轨并行（无配置时自动回退为离线概念合成图）：

### 3.1 物理约束锁定（空间锚定层）
- **GIS 三维白模底图锚定（`gis_guided`）**：自动渲染当前选中地块的体块深度/白模视角作为基准底图，保证建筑退界、体量高低与街道轴线不发生大面积漂移；
- **现状照片微更新（`photo_guided`）**：锁定实地踏勘街景，支持多轮「继续修改」与 Stage 10「卷帘对比」；
- **本地 ControlNet 通道（可选）**：接入本地 SD WebUI 时，可按需组合 Canny / Depth / MLSD / Seg 权重（`0.5–1.8`）与重绘幅度（`0.25–0.85`）。

### 3.2 历史遗产“绝对保护紫线”叠加机制 (Alpha Composite)
对于法定保护的历史保护区，AI 生成底图后，系统必须提取原始 `Building_Footprints.geojson` 中标记为 `Heritage = True` 的地块多边形，生成二值化 Mask，将原始高精度照片/现状复原图通过 `Image.composite` **强制像素级覆盖**回 AI 渲染的结果图，确保历史保护建筑的像素绝对不可被 AI 篡改或泛化。

### 3.3 城乡规划专用 Prompt 控制语素集
当调用 Stable Diffusion 生成总图或透视时，提示词必须符合以下行业语素：

- **概念总平面图生成 (Stage 08)**:
  > *Prompt: masterplan of urban design, top-down view, functional zoning map, professional urban planning atlas, clean land use color patch, WGS-84 coordinate aligned vector style, highly detailed GIS map, architectural planning layouts, green network connectivity, 8k resolution, photorealistic.*
- **历史街区微更新透视 (Stage 10)**:
  > *Prompt: urban renewal, street level perspective, historical preservation area, brick facades combined with modern light steel structure, micro-regeneration, pedestrian friendly pocket park, vibrant community, active storefronts, warm lighting, architectural rendering style.*

---

## 4. 城市设计导则文本自动生成规范 (Stage 12)

博弈得出的定量指标需自动转化为可落地的控制条文。AI 在生成导则文本时，必须采用**规范的控制性详细规划句式**：

### 4.1 自动生成句式模板
- **用地功能引导**：
  > “本街区主导功能为 [主导功能]，兼容 [兼容功能]；严禁建设 [禁止功能] 等与历史文化风貌冲突的项目。”
- **开发强度与高度控制**：
  > “地块编号 [地块号] 规划容积率不应大于 [容积率]，建筑密度不应大于 [建筑密度]%。靠近历史核心保护区的建筑高度严格控制在 [高度限制] 米以下（约 [层数] 层），屋顶形式宜采用 [屋顶形式]。”
- **公共空间与慢行系统**：
  > “规划沿 [道路名称] 打造慢行友好界面，人行道宽度不得小于 [宽度] 米，且必须保证沿街首层界面开放度达 [百分比]% 以上，禁止设置封闭式实体围墙。”

---

## 5. 智能体交互与系统测试校验规范 (Interaction & Validation Specifications)

与根目录 [`SKILLS.md`](../../SKILLS.md) Part 2 保持一致：
- **优先采用轻量自动化验证**：后端逻辑与接口优先以 `pytest` 验证，前端类型与交互逻辑优先以 `tsc -b` 与 `node --test` 验证；
- **视觉/真机采样严格隔离与回收**：确需启动本地服务或实机桌面进行帧率与布局核验时，须使用独立临时用户目录，并在结束时彻底回收所有子进程；
- **透明反馈、不伪造断言**：涉及主观视觉审美与跨城市出图效果时，须结合实机截图与人工复核确认。

