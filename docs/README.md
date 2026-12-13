# UltimateDESIGN 文档中心（`v7.3.0+`）

> 面向 **高校城乡规划 / 建筑 / 风景园林专业学弟学妹**、**规划院 / 设计院 / 城市更新从业人员** 与 **平台二次开发者** 的一站式说明文档中心。  
> 官方开源仓库：`https://github.com/Chain813/urban-planning-system`

---

## 0. 开始之前：先看真实成熟度边界

**UltimateDESIGN (`v7.3.0+`)** 已从早期单脚本原型演进为 **Electron 35 + React 19（6 大工作室 + 独立 Nano Banana 画室）+ FastAPI + DuckDB Spatial + rustworkx + Rust 遥感原生内核** 原生桌面工作站，但项目仍在持续迭代中，**并非所有功能都已达到法定审图或零人工干预标准**。

- 想第一时间了解哪些模块已稳定可用、哪些模块依赖 API Key 或需人工精修、哪些仍处原型打磨阶段，请务必先阅读：
  👉 [**功能成熟度矩阵与演进路线图（ROADMAP_AND_STATUS.md）**](ROADMAP_AND_STATUS.md)

| 成熟度徽章 | 含义 | 典型代表 |
| :---: | :--- | :--- |
| ✅ **稳定可用** | 已具备自动化测试与实机验证，可在教学与日常方案推演中放心使用 | 6 工作室框架、DuckDB 多项目隔离、三维地图与 0ms 体块联动、空间句法 / AHP-MPI 诊断、对话式 AI 生图工作台、轻量化热更新 |
| 🟡 **条件可用 / 需人工精修** | 主流程已打通，但依赖外接 API/数据准备，或导出物需在 CAD / SketchUp / Word 中复核精修 | 16 城外任意自定义基地导入、深度博弈与导则成文（需 LLM）、2.5D DXF 导出、A3 图册跨城市自适应 |
| 🚧 **原型 / 持续完善中** | 演示逻辑可用，但仍存在硬编码偏好或简化假设，严禁直接替代法定专业软件 | 纯离线演示回退文本、概念级日照间距近似、macOS/Linux 原生打包 |

---

## 1. 按角色快速导航

### 🎓 路径 A：学弟学妹（课程设计 / 毕业设计 / 竞赛）

> 零代码门槛：支持 Windows 双击安装，无需配 Python 环境，也可零密钥先体验完整示范库。

1. [**快速上手与安装指南**](handover/GETTING_STARTED.md) — 安装、6 页 120fps 片头、实机分步教程、API / Ollama / AI 生图配置与轻量化自动热更新
2. [**六大工作室与 17 阶段操作手册**](handover/USER_GUIDE.md) — 从「项目概览」到「06 导则与交付」与「演示大屏」的逐功能操作与快捷键大全
3. [**AI 视觉生图工作台专题教程**](handover/AIGC_STUDIO_GUIDE.md) — 类网页对话框生图、4 图参考、GIS 白模空间锚定、UrbanDraw / Gemini / 本地 SD 配置与卷帘对比
4. [**跨城市与自定义基地迁移教程**](handover/NEW_SITE_TUTORIAL.md) — 16 套高校示范城市预设、新建空白项目、手绘地块与 OSM/GeoJSON/SHP 导入
5. [**本地离线大模型（Ollama）部署指南**](handover/OLLAMA_GUIDE.md) — 零费用、断网可用的 `qwen2.5:7b` / `deepseek-r1` 配置方案
6. [**毕业设计与课程设计实战手册**](handover/THESIS_GUIDE.md) — 毕设论文框架、脚手架生成、答辩大屏演示与 AI 辅助声明规范
7. [**推荐毕设选题与研究方向**](handover/THESIS_TOPICS.md) — 12 个覆盖空间句法、多主体博弈、可控 AIGC 与数据驱动更新的参考选题
8. [**常见问题与故障排除（FAQ）**](handover/FAQ.md) — 安装、片头性能、热更新、402/代理、三维 WebGL 黑屏与数据报错自助排查

---

### 🏗️ 路径 B：城镇规划从业人员（规划院 / 设计院 / 更新专班）

> 强调**数据合规、内网安全部署、多方汇报追溯**与**现行国标对接**，明确工具在真实业务中的“辅助推演工作站”定位。

1. [**从业人员实务应用指南**](practitioner/PRACTITIONER_GUIDE.md) — 城市更新专班 / 规划院作业流程、内网离线 + Ollama 隐私部署、多方协商与副屏评审汇报
2. [**实务数据准备与坐标标准化流程**](practitioner/DATA_PREPARATION_WORKFLOW.md) — CGCS2000 / 地方坐标系 / 火星坐标向 WGS-84 转换、QGIS 拓扑修复、建筑字段规范与政策 PDF/DOCX 入库
3. [**成果交付与现行国标衔接规范**](practitioner/DELIVERABLES_STANDARDS.md) — GB 50137 用地分类、GB 50180 日照边界、AutoCAD / SketchUp / Rhino 二次接续与 A3 图册 / Word 导则精修指南
4. [**AI 视觉生图工作台专题教程**](handover/AIGC_STUDIO_GUIDE.md) — 现状照片微更新、GIS 白模控形出图与更新前后卷帘评审汇报
5. [**数据来源与知识产权合规声明**](handover/DATA_SOURCES.md) & [**参考文献与现行国标清单**](handover/REFERENCES.md)

---

### 🛠️ 路径 C：开发者与项目维护者

1. [**系统架构总览（v7.3 四层桌面架构）**](handover/ARCHITECTURE.md) — Electron 35 + `hotUpdater.cjs`、React 19 6 工作室与懒加载三维画布、FastAPI Sidecar、DuckDB Spatial + rustworkx + Rust 内核
2. [**维护者交接与双轨发版 SOP**](handover/MAINTAINER_HANDOVER.md) — 45 秒 `hot-*` 增量热更新与 `v*` 完整 NSIS 编译、测试门禁、学生分发仓脱敏
3. [**六大工作室与 17 阶段端到端工作流**](WORKFLOW.md) & [**架构与数据流图集（Mermaid）**](workflow_diagrams.md)
4. [**项目核心术语表**](GLOSSARY.md)
5. [**工程与专业校验规范（SKILLS.md）**](../SKILLS.md) & [**AI 制图与智能体规范集**](skills/code_drawing_skill.md)
6. [**工具脚本说明（tools/README.md）**](../tools/README.md) & [**辅助脚本说明（scripts/README_数据获取.md）**](../scripts/README_数据获取.md)
7. [**贡献指南（CONTRIBUTING.md）**](../CONTRIBUTING.md) & [**安全与隐私策略（SECURITY.md）**](../SECURITY.md)

---

## 2. 按六大工作室速查对应文档

| 快捷键 | 工作室 | 涵盖阶段 | 核心实操文档 |
| :---: | :--- | :--- | :--- |
| `Ctrl+0` | **项目概览** | 全局总览 / 建库切换 | [快速上手](handover/GETTING_STARTED.md) · [操作手册](handover/USER_GUIDE.md) |
| `Ctrl+1` | **01 基地建库** | Stage 00–03（导入 / 盘点与质检 / 文档与街景） | [跨城市迁移](handover/NEW_SITE_TUTORIAL.md) · [数据准备流程](practitioner/DATA_PREPARATION_WORKFLOW.md) |
| `Ctrl+2` | **02 空间诊断** | Stage 04–05（空间句法 / 地块评分 / 体块参数） | [操作手册 §02](handover/USER_GUIDE.md) · [参考文献与算法](handover/REFERENCES.md) |
| `Ctrl+3` | **03 博弈共识** | Stage 06–07（愿景与对标 / 三方协商 / 策略矩阵） | [操作手册 §03](handover/USER_GUIDE.md) · [从业者指南](practitioner/PRACTITIONER_GUIDE.md) |
| `Ctrl+4` | **04 空间规划** | Stage 08–09（总图与平衡 / 四大专项） | [操作手册 §04](handover/USER_GUIDE.md) · [国标衔接规范](practitioner/DELIVERABLES_STANDARDS.md) |
| `Ctrl+5` | **05 地段生形** | Stage 15 / 10（AI 生图 / 卷帘对比） | [AI 生图教程](handover/AIGC_STUDIO_GUIDE.md) |
| `Ctrl+6` | **06 导则与交付** | Stage 11–13 / 16（分期 / 导则 / 图册 / 听证） | [国标衔接规范](practitioner/DELIVERABLES_STANDARDS.md) · [毕设实战](handover/THESIS_GUIDE.md) |
| `Ctrl+7` | **Nano Banana 画室** | 独立 AI 图像 / 视频创作（NB3 + Omni 1.2 Flash） | [AI 生图教程](handover/AIGC_STUDIO_GUIDE.md) · [成熟度说明](ROADMAP_AND_STATUS.md) |
| `Ctrl+Shift+D` | **演示大屏** | Stage 14（独立副屏汇报） | [操作手册 §演示大屏](handover/USER_GUIDE.md) · [毕设答辩](handover/THESIS_GUIDE.md) |

---

## 3. 文档目录全览

```text
docs/
├── README.md                          # 本文档：中央文档导航枢纽
├── ROADMAP_AND_STATUS.md              # 真实功能成熟度矩阵与演进路线图
├── WORKFLOW.md                        # 六大工作室与 17 阶段端到端数据流
├── workflow_diagrams.md               # Mermaid 系统架构、工作流与热更新图集
├── GLOSSARY.md                        # 规划业务与工程架构术语表
├── handover/                          # 通用用户、学生与开发者核心手册（兼容路径）
│   ├── GETTING_STARTED.md             # 零基础安装、配置与热更新快速上手
│   ├── USER_GUIDE.md                  # 完整操作手册与快捷键大全
│   ├── AIGC_STUDIO_GUIDE.md           # 对话式 AI 生图工作台全攻略
│   ├── NEW_SITE_TUTORIAL.md           # 16 城预设与自定义基地建库教程
│   ├── OLLAMA_GUIDE.md                # 本地离线大模型 Ollama 部署指南
│   ├── FAQ.md                         # 常见问题与排错手册
│   ├── THESIS_GUIDE.md                # 毕业设计与课程设计实战手册
│   ├── THESIS_TOPICS.md               # 12 个毕设与科研选题建议
│   ├── REFERENCES.md                  # 19 篇学术文献与 5 项国家/行业标准
│   ├── DATA_SOURCES.md                # 数据来源与知识产权说明
│   ├── ARCHITECTURE.md                # v7.3 四层桌面架构深度文档
│   └── MAINTAINER_HANDOVER.md         # 维护者交接与 CI/热更新发版 SOP
├── practitioner/                      # 城镇规划从业人员实战手册
│   ├── PRACTITIONER_GUIDE.md          # 规划院/更新专班实战与内网部署指南
│   ├── DATA_PREPARATION_WORKFLOW.md   # 坐标转换、QGIS 清洗与政策文本入库
│   └── DELIVERABLES_STANDARDS.md      # 国标核对与 CAD/SU/Rhino/Word 交付衔接
├── skills/                            # AI 自动化制图与规划智能体专业规范
│   ├── code_drawing_skill.md
│   ├── generic_code_drawing_skill.md
│   ├── open_source_urban_planning_agent_specs.md
│   └── urban_design_ai_agent_skill.md
└── history/                           # 已封存的早期版本归档（仅作溯源参考）
    └── CHANGELOG_ARCHIVE.md 等
```

> 返回项目主页：[README.md（中文）](../README.md) · [README_EN.md（English）](../README_EN.md) · [CHANGELOG.md](../CHANGELOG.md)
