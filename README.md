# UltimateDESIGN

[English](README_EN.md) · [文档中心](docs/README.md) · [功能与模块边界](docs/HARNESS_MODULES.md) · [安装与启动](docs/handover/GETTING_STARTED.md) · [版本记录](CHANGELOG.md) · [下载发布包](https://github.com/Chain813/ultimate-design/releases)

UltimateDESIGN 是一套面向城市更新与城市设计的三维桌面工作站，内置 **AI 规划助手**。你可以把基地红线、建筑和道路导入三维地图，在同一界面里完成现状分析、日照与消防校核、体块推敲和效果图生成，并直接导出可继续编辑的 **AutoCAD 图纸、SketchUp / Blender 三维模型**，以及能直接汇报的 **Word 完整设计文本和 PPT 演示文稿**。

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

## 内置 AI 规划助手能帮你做什么

在三维地图上方点「**方案推演**」、按 `Ctrl+K` 搜索操作，或按 `Ctrl+/` 打开右侧「**AI 助手**」，即可把对话和专业规划工具串在一起用：

| 规划环节 | 能帮你做什么 | 让人放心的地方 |
| --- | --- | --- |
| **现状分析与合规校核** | 在本机离线算空间句法、15 分钟步行生活圈、**日照时长**、**消防间距与车道**、**三区三线**、微气候和海绵径流，并检索规划规范条文 | 缺地形、缺红线或缺少调研数据时直接提示「数据不足」，绝不靠猜或补零；检索条文附原文出处 |
| **方案推敲与体块对比** | 根据控规退线和限高自动生成并对比 A/B 三维体块方案，实时核算容积率、建筑密度、绿地率和拆建比 | **不会乱改你的原始现状图**，所有方案都单开草稿；地块与体块全部按真尺寸算出来，不让 AI 瞎画歪掉的坐标 |
| **衔接常用建模与制图软件** | 一键导出国标分层的 **AutoCAD（`.dxf`）**、**SketchUp（`.dae/.obj/.rb`）**、**Blender（`.glb/.py`）** 和 **CGCS2000 GIS 文件（`.gpkg/.shp`）** | 没装 SketchUp/Blender/CAD 也能离线导出可编辑文件包；装了软件还可按需开启本机实时联动（见[建模联动说明](tools/dcc_bridges/README.md)） |
| **直接出汇报文本与 PPT** | 汇总当前项目真实计算结果，一键导出 **27 节完整设计文本（`.docx`）** 与 **8 页 16:9 汇报 PPT（`.pptx`）**（支持 4×2 预览） | 报告与 PPT 里的所有面积、指标全由程序自动回填核对，避免“图纸和文字对不上”；漫游视频默认收起，需要时再展开；重要改动与付费操作都会先弹窗请你确认 |

| AI 规划助手 · 按需调用专业规划工具 | 三维建模 · CAD / SketchUp / Blender 联动 |
| --- | --- |
| [![三维地图叠加 AI 规划助手面板，展示全部专业工具目录与模型设置](docs/handover/images/harness-agent-workstation.png)](docs/handover/images/harness-agent-workstation.png) | [![三维建模工作台实测加载长春示范工程 801 栋建筑与 173 万平方米指标，并衔接 CAD/SketchUp/Blender](docs/handover/images/harness-modeling-cad.png)](docs/handover/images/harness-modeling-cad.png) |

![完整汇报套件面板实测渲染长春工程 8 页汇报 PPT 4×2 版式预览，下方可选视频默认折叠](docs/handover/images/harness-reporting-pptx.png)

*以上三张实机截图均来自本仓库当前构建加载长春伪满皇宫示范工程的真实界面（点击图片可查看 `1606×996` 原图）。地图底图 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)、© [CARTO](https://carto.com/attributions)。*

> 想了解背后的工程架构、全部 53 项工具清单与接口边界，请看给开发者和审稿人准备的 [模块功能与边界约束](docs/HARNESS_MODULES.md)。

## 用自己的数据前，先确认三件事

- **数据范围**　仓库包含长春案例的 [GIS 文件](data/gis/)、[观测表](data/csv/)和[项目缓存](data/projects/changchun_default/)。16 个城市预设包含长春，其他预设提供项目名称和定位范围。其他城市的详细底图需要导入或下载。
- **服务与费用**　查看案例、导入本地图层、计算空间句法和调整规划参数无需购买模型额度。地图服务、数据下载、街景、云端模型和账号功能可能发出网络请求。使用前检查[数据去向](docs/handover/DATA_SOURCES.md)和[模型设置](docs/handover/AIGC_STUDIO_GUIDE.md)。
- **成果适用范围**　评分依赖输入和权重，协商与听证是模拟过程。自建项目只支持从红线直接生成区位和范围示意图，其他专题图要准备本项目成图。导则、图纸和报告均需专业复核。详见[功能边界](docs/ROADMAP_AND_STATUS.md)。

## 数据和模型怎么接入

| 使用场景 | 工作台入口 | 准备材料 |
| --- | --- | --- |
| 补充周边路网、建筑和行政边界 | 基地建库 → 导入 → 全国地理底图下载中心 | 按地区选择 OSM 数据或导入 ZIP。建筑可使用 GlobalBuildingAtlas、本地城市数据或已定位的正射影像，见[来源与提取步骤](docs/handover/NEW_SITE_TUTORIAL.md) |
| 使用 AI 规划助手、生成诊断文字或润色文本 | 设置 → 对话与文本推演模型 | 登录 UrbanDraw 账号即可一键使用（内置 Gemini / DeepSeek），也可填写自己的 API Key 或兼容接口 |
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
