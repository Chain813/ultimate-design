[**English**](./README_EN.md) · [**简体中文**](./README.md) · [**全平台文档中心**](./docs/README.md)

# UltimateDESIGN (`urban-planning-system`)

**面向高校城乡规划教学科研与规划行业实务的本地原生城市更新与城市设计决策支持工作站**

[![Version](https://img.shields.io/badge/Version-v7.3.0-0071E3)](./CHANGELOG.md)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue?logo=python)](./pyproject.toml)
[![Desktop](https://img.shields.io/badge/Desktop-Electron%2035%20%2B%20React%2019-47848F?logo=electron)](./desktop/)
[![Spatial Engine](https://img.shields.io/badge/Spatial-DuckDB%20Spatial%20%2B%20rustworkx-F59E0B)](./src/core/spatial_engine_v2.py)
[![License](https://img.shields.io/badge/License-CC%20BY--NC%204.0-orange)](./LICENSE)

**UltimateDESIGN** 将复杂的城市微更新与城市设计全过程收敛为 **「项目概览 + 6 大设计工作室 + 独立演示大屏」**（完整映射 **17 个标准化规划阶段 `00`–`16`**），在同一张持久化 WebGL2 三维画布上打通：

> **多源 GIS 基地建库 → 全路网空间句法与 AHP-MPI 靶向诊断 → 多主体博弈共识与 RAG 法规校核 → 参数化 3D 控规沙盘 → 锁定白模的对话式 AI 效果图生形 → 法定九章导则 / A3 汇报图册 / AutoCAD 2.5D DXF / Word 全本报告离线直出**

软件内置 **长春伪满皇宫周边 170.2 公顷完整示范工程（110,289 栋建筑）** 与 **16 个全国高频更新基地预设**，支持 **零 API Key 离线演示模式**、**本地 Ollama 涉密内网零费用推理**、**免显卡云端对话式 AI 生图** 以及 **启动自动检测的增量轻量热更新**。

> **项目成熟度与能力边界说明**：本平台已完成原生桌面程序化（`v7.3.0+`），核心三维底座、全国 34 省 GIS 底图与遥感 3D 建筑提取、空间句法、多城建库与离线演示已可稳定用于教学科研与方案辅助；但部分模块（如无密钥离线文本/生图兜底、异地专题图册全自动套打、概念级 DXF 交付与跨平台支持）仍在持续完善中。详见 👉 **[功能成熟度矩阵、已知局限与演进路线图 (`docs/ROADMAP_AND_STATUS.md`)](./docs/ROADMAP_AND_STATUS.md)**。

| 三维数字孪生与参数化控规沙盘 | 全路网空间句法与多维靶向诊断 | 多主体博弈协商与法规校验 |
| :---: | :---: | :---: |
| ![3D 数字孪生沙盘](./static/03_digital_twin.png) | ![空间句法与靶向诊断](./static/04_urban_diagnosis.png) | ![三方博弈协商](./static/06_llm_consultation_v2.png) |

---

## 按你的身份，选择最快入口

### 🎓 我是学弟学妹（城乡规划 / 建筑 / 风景园林课程设计与毕业设计）
> **零编程基础，10 分钟跑通示范工程，3 天完成自己地块的毕设最小闭环。**

1. 前往仓库 [**Releases 页面**](https://github.com/Chain813/urban-planning-system/releases) 下载全离线 Windows 安装包 `UltimateDESIGN-Setup-7.3.0-x64.exe`（内置 Python 3.13 运行时与 DuckDB 离线空间扩展，无需安装任何编程环境）。
2. 双击安装后启动软件：先浏览 **6 页 2K / 120 fps 空间之门导览**，进入工作台后点击顶部 **「实机分步教程」**（或随时按 `F1` 打开帮助手册），无需填写任何密钥即可在离线演示模式下完整体验 6 大工作室。
3. 如需做自己的城市地块与对话式 AI 效果图：点击顶栏 **`新建库`** 选用 16 城预设或导入自己的 GeoJSON/SHP/OSM，按 `Ctrl + ,` 打开设置填入 DeepSeek / 通义千问 / Ollama 与 Gemini / UrbanDraw 生图密钥。
4. 推荐阅读路径：
   - 👉 [**零基础快速上手指南**](./docs/handover/GETTING_STARTED.md)
   - 👉 [**16 城新地块建库与三维体块教程**](./docs/handover/NEW_SITE_TUTORIAL.md)
   - 👉 [**对话式 AI 生图工坊全攻略**](./docs/handover/AIGC_STUDIO_GUIDE.md)
   - 👉 [**毕业设计实战路线与骨架生成**](./docs/handover/THESIS_GUIDE.md) · [**8 大毕设延伸选题**](./docs/handover/THESIS_TOPICS.md)

### 🏛️ 我是城镇规划从业人员（规划设计院 / 城市更新专班 / 咨询团队）
> **支持纯内网离线部署、规范校核留痕、AutoCAD/Rhino/SketchUp 2.5D 衔接与甲方大屏汇报。**

- **生产级数据底板**：支持 CGCS2000/地方坐标系转 WGS-84、SHP/GeoJSON/DXF 拓扑质检、11 万栋级建筑 DuckDB Spatial 毫秒级 MVT 渲染、上位规划 PDF/DOCX 语义萃取与自采街景目录挂载。
- **内网保密运行**：全部 GIS 空间计算、空间句法、用地平衡、导则与图纸导出均在本地运行；搭配 [本地 Ollama 离线大模型](./docs/handover/OLLAMA_GUIDE.md) 可在断网内网完成 AI 推演与文本辅助起草。
- **工程与汇报交付**：一键导出含组码 `39` 拉伸高度的 AutoCAD 2000 2.5D DXF（直接导入 CAD / SketchUp / Rhino）、GB 50137 / GB 50180 指标校核结果、九章法定城市设计导则、A3 汇报图册、Word 全本说明书，并支持 `Ctrl + Shift + D` 独立副屏驾驶舱汇报。
- 推荐阅读路径：
  - 👉 [**城镇规划从业人员实战工作流**](./docs/practitioner/PRACTITIONER_GUIDE.md)
  - 👉 [**生产级 GIS / CAD / 调研数据清洗与建库规范**](./docs/practitioner/DATA_PREPARATION_WORKFLOW.md)
  - 👉 [**法定成果规范与 CAD / SketchUp / Rhino 工程交付指南**](./docs/practitioner/DELIVERABLES_STANDARDS.md)

### 💻 我是源码开发者 / 课题组维护者
> **环境要求**：Windows 10/11、Python 3.13（64-bit）、Node.js 24+ 与 `pnpm 11`（仅构建前端时需要）。

```powershell
git clone https://github.com/Chain813/urban-planning-system.git
cd urban-planning-system
.\scripts\setup_dev.ps1
.\start.bat
```

- 依赖以 [pyproject.toml](./pyproject.toml) 为单一真理源，精确锁版本见 [requirements.lock.txt](./requirements.lock.txt)。
- 后端测试：`.venv\Scripts\python.exe -m pytest tests -q`
- 前端测试：`pnpm --dir desktop/frontend exec tsc -b` 与 `node --experimental-strip-types --test desktop/frontend/tests/*.test.ts`
- 文档与隐私门禁：`python scripts/check_docs_links.py` 与 `python tools/secret_scan.py --strict-handover`
- 推荐阅读路径：👉 [**四层系统架构与 91 接口手册**](./docs/handover/ARCHITECTURE.md) · 👉 [**发版与 45 秒增量热更新维护 SOP**](./docs/handover/MAINTAINER_HANDOVER.md) · 👉 [**贡献指南**](./CONTRIBUTING.md)

---

## 核心功能与 6 大工作室全景

UltimateDESIGN 采用 Apple HIG 浅色高对比桌面设计，左侧固定导航按城市设计创作顺序排布 6 大工作室，右侧抽屉在「上下文检查器（`Ctrl + I`）」与「全局混合 RAG AI 助手（`Ctrl + /`）」之间无缝切换，顶栏支持 `Ctrl + K` 全局命令速达与自动轻量热更新：

| 工作室 | 覆盖阶段 | 核心能力与主要产出 |
|---|---|---|
| **项目概览** (`overview`) | 全局总控 | 全流程进度雷达、多城市独立项目库管理、后台异步任务队列、一键进入实机教程 |
| **01 基地建库** (`site`) | `00`–`03` | 16 城预设/空白新库、**全国 34 省 GIS 底图下载中心与 B2+ 三域 3D OSM 遮罩融合**、**遥感 3D 建筑提取套件（GlobalBuildingAtlas 2025 + 62 城库 + Rust 内核加速）**、SHP/GeoJSON/DXF 导入、16 大类资料盘点、MarkItDown 规划文本萃取与街景挂载 |
| **02 空间诊断** (`diagnosis`) | `04`–`05` | `C2` O(N)-RAM 多半径空间句法（`R400m`/`R800m`/`Rn` + `Choice`，支持自定义范围与缓冲）、AHP-MPI 权重靶向锁定、WebGL2 0 延迟参数化 3D 体块（高度/FAR 双向耦合、大寒日照间距与超限高包络盒） |
| **03 博弈共识** (`strategy`) | `06`–`07` | 片区更新愿景与国内外标杆对标、政府/居民/开发商三主体三轮 SSE 实时博弈 + 本地法规 RAG 锚定、问题-目标-策略落地矩阵 |
| **04 空间规划** (`masterplan`) | `08`–`09` | 持久化 3D 天际线沙盘、GB 50137 用地平衡实时核算（居住/商业/公服/绿地配比）、综合交通/公共空间/建筑形态/风貌景观四大专项系统 |
| **05 地段生形** (`studio`) | `15`, `10` | **网页对话框式 AI 效果图工坊**（锁定三维白模基底、拖拽/`Ctrl+V` 最多 4 张参考图、UrbanDraw/Google Gemini 1K/2K 免显卡生图、本地 SD ControlNet、多轮「继续修改」）、一键送入改造前后卷帘对比 |
| **06 导则与交付** (`delivery`) | `11`–`13`, `16` | 留改拆实施分期与甘特图、九章节法定城市设计导则编辑与导出、A3 汇报图册拼装、AutoCAD 2000 2.5D DXF（组码 `39`）、Word 全本报告、Skill 规范手册与公众听证模拟 |
| **Nano Banana 画室** (`nano-banana`) | 独立创作 (`Ctrl+7`) | 左侧栏底部独立创作空间：支持 **Nano Banana 3**（1K–8K、硬遮罩局部重绘、RGBA 透明抠图、2K–8K 超分、分层 SVG、图层拆解与搜索增强）、**Gemini Omni 1.2 Flash** 视频（360p–4K、3–15s）与实时中译英提示词翻译 |
| **演示大屏** (`datav-popout`) | `14` | `Ctrl + Shift + D` 自动识别副屏弹出的 `sc-datav` 全域空间态势驾驶舱（答辩与甲方汇报专用） |

---

## 全平台文档导航地图

完整按身份与工作流编排的文档索引请见 👉 [**全平台文档中心 (`docs/README.md`)**](./docs/README.md)。

| 类别 | 文档 | 适合人群 | 核心内容 |
|---|---|---|---|
| **入门与通用** | [快速上手指南](./docs/handover/GETTING_STARTED.md) | 所有用户 | 安装包部署、6 页片头与实机教程、密钥配置、自动热更新与离线 `.zip` 升级 |
| **入门与通用** | [6 大工作室与 17 阶段手册](./docs/handover/USER_GUIDE.md) | 所有用户 | 每个工作室的标签页、输入产出、离线演示表现、3D 手势与快捷键速查 |
| **入门与通用** | [多城市新地块建库教程](./docs/handover/NEW_SITE_TUTORIAL.md) | 所有用户 | 16 城预设建库、自定义城市接入、手绘地块与高度/FAR 耦合推演 |
| **AI 与生图** | [对话式 AI 生图工坊全攻略](./docs/handover/AIGC_STUDIO_GUIDE.md) | 学生 / 规划师 | 锁定白模基底、UrbanDraw/Gemini/SD 配置、多轮对话微调与规划提示词模板 |
| **AI 与生图** | [本地 Ollama 零费用离线指南](./docs/handover/OLLAMA_GUIDE.md) | 独显 / 涉密内网 | 零 API Key 接入本机 `qwen2.5` / `deepseek-r1` 离线大模型 |
| **高校毕设** | [毕业设计实战指南](./docs/handover/THESIS_GUIDE.md) | 课程 / 毕设学生 | 毕设章程映射、3 天最小闭环、课程图签自动注入与骨架生成器 |
| **高校毕设** | [毕设与科研延伸选题清单](./docs/handover/THESIS_TOPICS.md) | 本科 / 硕士生 | 8 个高区分度论文与课程设计研究切入点 |
| **高校毕设** | [学术参考文献清单](./docs/handover/REFERENCES.md) | 课程 / 毕设学生 | 19 篇中文学术文献题录与 5 项国家/行业核心规范（供合规检索） |
| **规划实务** | [城镇规划从业人员实战指南](./docs/practitioner/PRACTITIONER_GUIDE.md) | 设计院 / 规划师 | 更新专班与投标汇报全流程、内网保密部署、多方共识留痕与大屏汇报 |
| **规划实务** | [生产级数据清洗与建库规范](./docs/practitioner/DATA_PREPARATION_WORKFLOW.md) | GIS / 规划工程师 | CGCS2000 转 WGS-84、SHP/DXF 拓扑质检、建筑高度补齐与文档入库 |
| **规划实务** | [法定成果与 CAD/SU/Rhino 交付](./docs/practitioner/DELIVERABLES_STANDARDS.md) | 规划师 / 设计师 | GB 50137/50180 校核、2.5D DXF 组码 `39` 建模衔接与 A3/Word 排版规范 |
| **架构与开发** | [系统架构与二次开发指南](./docs/handover/ARCHITECTURE.md) | 开发者 | 四层原生桌面架构、6 工作室源码地图、91 个 API 路由与 `stage_bus` |
| **架构与开发** | [端到端工作流规范](./docs/WORKFLOW.md) · [系统流程图谱](./docs/workflow_diagrams.md) | 规划师 / 开发者 | 17 阶段数据流转与新版 Mermaid 架构、生图、热更新时序图 |
| **架构与开发** | [维护与发版交接手册](./docs/handover/MAINTAINER_HANDOVER.md) | 维护者 | 完整 NSIS 编译、45 秒 `hot-*` 增量热更新 CI 流水线与版本同步 SOP |
| **运维与合规** | [常见问题与排错 (FAQ)](./docs/handover/FAQ.md) · [术语表](./docs/GLOSSARY.md) | 所有人 | 安装/热更新/生图/WebGL/DuckDB/街景排错及中英规划技术术语 |
| **运维与合规** | [数据来源与合规说明](./docs/handover/DATA_SOURCES.md) · [安全政策](./SECURITY.md) | 所有人 | 四层数据分发边界、OSM/百度/云端生图合规边界与零密钥泄露规范 |
| **脚本与规范** | [研发与校验规范 (SKILLS.md)](./SKILLS.md) · [工具手册](./tools/README.md) · [脚本说明](./scripts/README_数据获取.md) | 开发者 | 平台研发规范（Stage 16 同步解析）、绘图/构建/打包工具索引 |
| **版本演进** | [功能现状与演进路线图](./docs/ROADMAP_AND_STATUS.md) · [变更日志](./CHANGELOG.md) | 所有人 | 各模块真实成熟度、已知局限与后续规划；v7.0–v7.3.0+ 更新记录（早期见 [归档](./docs/history/CHANGELOG_ARCHIVE.md)） |

---

## 学术引用与许可协议

- 本项目采用 **[CC BY-NC 4.0](./LICENSE)** 许可协议（允许高校课程设计、毕业设计、教学科研及非商业学术演示使用，须保留署名，禁止未经授权的商业闭源分发）。第三方地图/街景与学术文献仍受各自上游条款约束，详见 [数据来源与合规说明](./docs/handover/DATA_SOURCES.md)。
- **GB/T 7714-2015 建议引用格式**：
  > Chain813. UltimateDESIGN (`urban-planning-system`): 基于多源空间计算与大模型的城市微更新设计决策支持工作站 [CP/OL]. (2026). https://github.com/Chain813/urban-planning-system.

> **旧版 Streamlit 入口说明**：原 Streamlit 网页模式已进入冻结维护状态并归档于 `scripts/legacy/start_streamlit.bat`，日常教学、行业实务与二次开发请统一使用 Electron 桌面工作站主线。
