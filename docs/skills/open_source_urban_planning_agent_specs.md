# 开源社区城市设计与城市更新 AI 智能体规范手册 (Community Open-Source Specs)

本手册整理并集成了开源社区及学术界（如清华 CityAgent、Stanford Generative Agents、开源 GIS 社区 OSMnx / rustworkx 等）关于**城乡规划与城市更新 AI 辅助设计**的技能与工作流范式，作为本平台六大工作室（Stage 00 – Stage 16）底层算法和智能体的演进规范。

---

## 技能一：多主体民主协商与利益博弈模型 (Participatory Planning Town Hall)

### 1.1 开源思想来源
- **参考项目**：*Generative Agents* (Stanford/Google), *CityAgent* (Tsinghua).
- **核心逻辑**：在城市更新（Stage 07）中，利用大语言模型（LLM）驱动的智能体模拟社区利益相关者（居民、商户、开发商、规划局）。通过“模拟听证会”的形式，就地块容积率、公共绿地占比、拆迁补偿等冲突问题进行多轮迭代协商。

### 1.2 可复用 Skill 架构
1. **记忆流系统 (Memory Stream)**：
   每个智能体拥有长期记忆数据库。例如，居民智能体读取其设定的“在此居住 20 年的历史印记”、“日常通勤路径”；开发商智能体读取“项目资金回报模型”。
2. **反思与提取机制 (Reflection & Retrieval)**：
   智能体在听到其他主体的提案时，不只是简单回应，而是运行反思指令：`“针对该提案，我过去的担忧是什么？它如何影响我的核心利益度量（如日照/投资额）？”`
3. **共识量化雷达 (Satisfaction Radar Index)**：
   定义多维效用函数（Utility Functions），计算各方满意度指标：
   - 居民：$S_{res} = w_1 \cdot \text{GreenSpace} + w_2 \cdot \text{Sunlight} - w_3 \cdot \text{Noise}$
   - 开发商：$S_{dev} = w_4 \cdot \text{FAR} - w_5 \cdot \text{GreenSpaceCost} - w_6 \cdot \text{RenovationCost}$
   - 规划师（政府）：$S_{gov} = 1.0$ (若符合总体规划与紫线限制) 否则 $0.0$。
   通过 AI 智能体多轮调整参数，当且仅当 $\min(S_{res}, S_{dev}, S_{gov}) \ge 0.6$ 时，判定共识达成，自动生成博弈结论并写入 Stage 07 数据总线。

---

## 技能二：空间图计算与结构可达性分析 (Graph-Based Spatial Syntax)

### 2.1 开源思想来源与当前实现
- **参考项目**：*OSMnx* (Geoff Boeing), *Momepy* (Urban Morphology Library), *rustworkx* / *NetworkX*。
- **核心逻辑**：将城市的物理路网、公共空间转化为拓扑图结构（Nodes & Edges），在 `02 空间诊断`（Stage 04–05）中优先使用 Rust 加速的 `rustworkx` 计算全局整合度与穿行度，毫秒级诊断片区空间结构短板。

### 2.2 可复用 Skill 架构
1. **自动路网拓扑纠错 (Topology Cleaning)**：
   调用开源 `OSMnx` 的简化算法，合并过于接近的交叉口，清除悬挂线（Dead-ends），生成高精度的拓扑无向图 $G(V, E)$。
2. **空间句法度量指标计算 (Spatial Syntax Engine)**：
   - **全局整合度 (Global Integration)**：表征路网中某街道吸引全局车流的能力。
   - **穿行度 (Betweenness Centrality/Choice)**：表征人流通过该街道穿行的概率。
3. **AI 连通性织补 (AI Network Repair)**：
   若 AI 检测到两处高更新地块（MPI高）之间可达性极低，则调用 LLM 生成 Python 代码，在 $G(V, E)$ 中“虚拟插建”一条慢行街道或人行天桥，重新计算可达性，若提升显著则自动写入 Stage 08 道路交通规划中作为“规划建议道路（`line_proposed_road`）”。

---

## 技能三：强约束 AIGC 城市设计生形 (Constraint-Satisfied Generative Design)

### 3.1 开源思想与双轨可控生图实现（`05 地段生形` · Stage 15 / 10）
- **参考技术**：*Gemini Interactions API* 多模态视觉锚定、*ControlNet* (Lvmin Zhang)、*Segment Anything (SAM)*。
- **核心逻辑**：解决 AI 绘图“脱离基地红线与建筑体块”的痛点。在 `UltimateDESIGN v7.2+` 中落地为双轨生图管线：
  1. **云端零显卡多模态锚定（默认推荐）**：将当前地块的 GIS 三维白模底图或实地街景照片作为第 1 槽空间基准，叠加最多 3 张材质/风貌参考图，通过 Gemini Interactions API（UrbanDraw 中转或 Google AI Studio）完成多轮对话式精修与卷帘对比；
  2. **本地 SD WebUI + Multi-ControlNet（涉密内网适用）**：通过 Canny / Depth / MLSD / Seg 通道在本机显存内离线锁定红线、天际线与用地分区。

### 3.2 可复用 Skill 架构
1. **多 ControlNet 管道编排 (Multi-ControlNet Orchestration)**：
   同时加载三个 ControlNet 权重进行多维度锁定：
   - **Channel 1 (Canny/Lineart)**：输入路网与地块边界线，锁定物理空间几何。
   - **Channel 2 (Segmentation Map / Ade20k)**：输入彩色规划用地红线（如红=商业，绿=绿地，黄=住宅），强制 AI 仅在指定颜色区域生成对应材质的景物，防止商住错位。
   - **Channel 3 (Depth Map)**：输入建筑现状/规划高度白模深度图，锁定天际线视廊。
2. **基于 SAM 的分景精准重绘 (SAM-based Inpainting)**：
   当用户需要修缮某个特定历史建筑时，利用 Meta 的 `SAM` 模型自动抠出该建筑轮廓，生成遮罩 (Mask)，仅在遮罩区域内运行局部重绘 (Inpaint)，使得周边现代背景和道路保持物理稳定不变，实现完美的“Before/After”渐进式城市微更新效果。

---

## 技能四：规划策略到法定控制条文的自动校核 (Zoning Policy Compliance Engine)

### 4.1 开源思想来源
- **参考项目**：*Policy-to-Code LLM Parsers*, *RegPy (Regulatory Compliance Engine)*.
- **核心逻辑**：自动将城市设计成果（Stage 11-13）转换并校核是否符合国家的城乡规划刚性控制规范（如《城市居住区规划设计标准》、《历史文化名城保护规划规范》）。

### 4.2 可复用 Skill 架构
1. **刚性指标自动抓取 (Metric Extractor)**：
   AI 智能体读取 Stage 08-11 的地块与建筑图层，自动计算：
   - 容积率（$\text{FAR} = \text{总建筑面积} / \text{地块面积}$）
   - 绿地率（$\text{GAR} = \text{绿地面积} / \text{地块面积}$）
   - 建筑退界距离（建筑外轮廓至道路红线的最小距离）。
2. **合规性逻辑引擎 (Zoning Verification Rules)**：
   将法律法规（如 PDF 格式的保护规划）输入 RAG 向量库。AI 自动构建规则链（Rule Chain）：
   - `IF 地块处于 "历史文化核心保护范围" (紫线) THEN 建筑新建高度 MUST <= 9米 (3层) AND 容积率 MUST <= 1.2`
   - `IF 建筑临近 "主干路" THEN 建筑退让红线距离 MUST >= 5米`
3. **自动诊断哨兵反馈 (Agent Feedback Loop)**：
   若计算出的实际指标违反规则链，AI 智能体自动标记该地块为“违规红区”，并在 UI 成果页面警告报错，同时将修改建议反馈至绘图引擎，触发地块高度自动降级重绘，完成全自动闭环校验。
