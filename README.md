# UltimateDESIGN

[English](README_EN.md) · [文档中心](docs/README.md) · [模块功能与边界](docs/HARNESS_MODULES.md) · [安装与启动](docs/handover/GETTING_STARTED.md) · [版本记录](CHANGELOG.md) · [下载发布包](https://github.com/Chain813/ultimate-design/releases)

UltimateDESIGN 是一套面向城市更新与城市设计的桌面工作站与自主规划智能体平台（Urban Planning Harness）。你可以在三维地图上组织研究范围、建筑与路网，结合 9 个专业工具包（53 项确定性规划、建模与交付工具）完成现状定量诊断、法定规范求解、参数化体块推敲、CAD / SketchUp / Blender 三维建模联动，以及零矛盾完整文本（`.docx`）、设计院汇报 PPT（`.pptx`）与国标矢量交付。

![长春示范工程的空间句法视图，地图叠加建筑和路网，右侧显示不同半径的整合度与穿行度](docs/handover/images/diagnosis-syntax.png)

*长春伪满皇宫周边街区 · 空间诊断 → 空间句法。截图来自本仓库构建的工作台，右侧为当前工程的 1,062 段路网统计。地图底图 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)、© [CARTO](https://carto.com/attributions)。*

## 从哪里开始

| 你的目标 | 第一步 |
| --- | --- |
| 第一次打开工作台 | 在 [Releases](https://github.com/Chain813/ultimate-design/releases) 选择含 `UltimateDESIGN-Setup-…-x64.exe` 的版本，按[快速上手](docs/handover/GETTING_STARTED.md)查看长春工程。 |
| 研究自己的基地 | 在顶栏点「新建库」，取消复制示范底图，按[建库教程](docs/handover/NEW_SITE_TUTORIAL.md)导入研究范围和地块。 |
| 准备课程设计或研究 | 从[选题与实验设计](docs/handover/THESIS_TOPICS.md)选一个可以检验的问题，按[成果整理指南](docs/handover/THESIS_GUIDE.md)记录数据和参数。 |
| 检查图纸与报告 | 先读[交付检查表](docs/practitioner/DELIVERABLES_STANDARDS.md)与[模块功能与边界](docs/HARNESS_MODULES.md)，核对底图、CGCS2000 矢量、DXF 图层和 Word/PPT 内容。 |
| 运行或修改源码 | 按下方命令启动。模块关系见[架构说明](docs/handover/ARCHITECTURE.md)与[模块约束](docs/HARNESS_MODULES.md)，提交流程见[贡献指南](CONTRIBUTING.md)。 |

本分支的[源码版本](src/__version__.py)为 **7.3.9**。发布页可能同时有安装器、热更新 ZIP 和源码包。首次安装请选择 Windows x64 安装器，具体版本以该条发布记录的附件为准。

## 用长春工程走一遍设计流程

从「项目概览」进入任一工作室。左侧切换工作室，右侧「检查器」切换页签。按 `F1` 查看帮助，`Ctrl+K` 搜索命令。

| 工作室 | 可以尝试的操作 | 查看结果 |
| --- | --- | --- |
| 01 基地建库 | 检查红线、道路和建筑的相对位置，浏览文档与街景 | 图层、资料清单、质检提示 |
| 02 空间诊断 | 选定路网范围，比较 R400m、R800m 和全局整合度，再调整地块评分权重 | 路段统计、地块排序、锁定的目标 |
| 03 博弈共识 | 给政府、居民和实施主体设置同一个议题，调整话语权 | 模拟发言、争议点和策略矩阵 |
| 04 空间规划 | 改变用地比例和目标综合容积率，比较计容面积 | 用地平衡、空间结构与四大专项 |
| 05 地段生形 | 以白模或参考图组织提示词，将选中的结果送入卷帘对比 | 方案图与改造前后对照 |
| 06 导则与交付 | 编辑分期和导则，选择工程底图并逐项导出 | 带图框的 A3 PNG、米制 DXF、导则和说明书 DOCX |

| 空间规划 · 总图与平衡 | 博弈共识 · 三方协商 |
| --- | --- |
| [![调整用地比例和容积率](docs/handover/images/masterplan-landuse.png)](docs/handover/images/masterplan-landuse.png) | [![三方模拟发言、权重与共识摘要](docs/handover/images/strategy-negotiation.png)](docs/handover/images/strategy-negotiation.png) |

独立的 **Nano Banana 画室**（`Ctrl+7`）管理静帧和视频会话。**演示大屏**（`Ctrl+Shift+D`）单独打开。工作室与内部阶段 `00–16` 的对应关系见[工作流](docs/WORKFLOW.md)。

「盘点与质检」显示当前工程的记录数，未评定不算通过。从 Nano Banana 画室送图到卷帘前，先锁定目标地块。

在「地段生形」用白模生图时，程序会按当前工程、选区和视角重新生成底图；失败时不会改用旧图。画室可按 `1:1` 查看原图并下载保存的文件，缩放不改变分辨率。任务中断后先检查[会话和已保存的结果](docs/handover/AIGC_STUDIO_GUIDE.md)，不要直接重发。

## 规划智能体工作站（Urban Planning Harness）

在三维画布悬浮栏点击「**方案推演**」、按 `Ctrl+K` 或在右侧「**AI 助手**」（`Ctrl+/`）切换至智能体模式，即可使用全链路规划 Harness（详细职责、权限分级与禁区见 [模块功能与边界约束](docs/HARNESS_MODULES.md)）：

| 能力域 | 核心模块 | 关键约束 |
| --- | --- | --- |
| **自主编排与多模型网关** | 9 个工具包 / 53 项工具按需动态挂载，支持 SSE 流式追踪、预算/轮次护栏与费用台账 | 默认模型 `gemini-helium`（支持 `deepseek-flash` / `gemini-4-neon` / `gemini-4-carbon` / 自定义 OpenAI 接口）；现状 `workspace.duckdb` 严格只读，模型零坐标手写 |
| **法定规范与生态求解** | GB 50180 日照 / GB 50016 消防间距、三区三线合规、多地块肌理、多规合一村庄规划、Ladybug 微气候与 PySWMM 海绵径流 | 全部纯 CPU 本地计算；缺底图或统计分母一律标 `insufficient_data`，严禁补零 |
| **三维建模与 DCC 联动** | CityJSON 2.0 统一场景 IR、真 3D 光追、国标 5 层双向 CAD DXF、SketchUp (`.dae/.obj/.rb/.rbz`) 与 Blender (`.glb/.py`) 离线包及本机回环桥接 | 离线包零第三方依赖；实时桥接限 `127.0.0.1:19831–19833` 且强制令牌鉴权与人工审批（见 [DCC 桥接说明](tools/dcc_bridges/README.md)） |
| **全流程交付与合规** | 统一只读底账、27 节 Verifier-5 零矛盾完整文本 (`.docx`)、8 版式 16:9 设计院汇报 (`.pptx`) + 4×2 预览、CGCS2000 矢量导出、GB 45438-2025 合规标识 | 双轨汇报视频 (`.mp4`) 默认折叠为可选扩展，按需展开；Stage 11 落账、DCC 写入与付费 AI 视频均需人工确认 |

## 用自己的数据前，先确认三件事

- **数据范围**　仓库包含长春案例的 [GIS 文件](data/gis/)、[观测表](data/csv/)和[项目缓存](data/projects/changchun_default/)。16 个城市预设包含长春，其他预设提供项目名称和定位范围。其他城市的详细底图需要导入或下载。
- **服务与费用**　查看案例、导入本地图层、计算空间句法和调整规划参数无需购买模型额度。地图服务、数据下载、街景、云端模型和账号功能可能发出网络请求。使用前检查[数据去向](docs/handover/DATA_SOURCES.md)和[模型设置](docs/handover/AIGC_STUDIO_GUIDE.md)。
- **成果适用范围**　评分依赖输入和权重，协商与听证是模拟过程。自建项目只支持从红线直接生成区位和范围示意图，其他专题图要准备本项目成图。导则、图纸和报告均需专业复核。详见[功能边界](docs/ROADMAP_AND_STATUS.md)。

## 数据和模型怎么接入

| 使用场景 | 工作台入口 | 准备材料 |
| --- | --- | --- |
| 补充周边路网、建筑和行政边界 | 基地建库 → 导入 → 全国地理底图下载中心 | 按地区选择 OSM 数据或导入 ZIP。建筑可使用 GlobalBuildingAtlas、本地城市数据或已定位的正射影像，见[来源与提取步骤](docs/handover/NEW_SITE_TUTORIAL.md) |
| 自主规划推演、诊断文字或文本润色 | 设置 → 对话与文本推演模型 / 智能体编排总控 | 支持 UrbanDraw 云端账号（默认 `gemini-helium` / `deepseek-flash` / `gemini-4-neon` / `gemini-4-carbon`）、自有 DeepSeek / Gemini API Key 或自定义 OpenAI 兼容接口 |
| 生成方案图或视频 | 设置 → AI 效果图生图与视频接口 | 云端图像服务可供地段生形与画室使用。地段生形另支持本地 SD WebUI，详见[图像与视频指南](docs/handover/AIGC_STUDIO_GUIDE.md) |

## 在 Windows 从源码运行

使用 Python 3.13、Node.js 24、pnpm 11 和 npm。以下命令在 PowerShell 中执行。前端与 Electron 分别安装依赖。

```powershell
git clone https://github.com/Chain813/ultimate-design.git
Set-Location ultimate-design
.\scripts\setup_dev.ps1
npm --prefix desktop/electron ci
.\start.bat
```

只需在浏览器查看时，可跳过 Electron 依赖，改用 `.\start.bat --server-only`，再访问[本机工作台](http://127.0.0.1:8765/)。本机服务默认绑定 `127.0.0.1`。浏览器模式与桌面模式的区别见[启动指南](docs/handover/GETTING_STARTED.md)。

## 许可与引用

[LICENSE](LICENSE) 规定免费版使用 **CC BY-NC 4.0**，须署名、附上许可链接并说明修改。Chain813 另行提供适用商业条款的付费版和服务。第三方数据、组件和服务各有使用条件。请勿将个人密钥、授权信息或受限资料随工程分享，详见[安全说明](SECURITY.md)。

建议引用时标明实际使用的版本或提交，并另列所用数据来源。

> Chain813. UltimateDESIGN 城市更新与城市设计工作站 [CP/OL]. [项目仓库](https://github.com/Chain813/ultimate-design).
