# UltimateDESIGN

[![License: CC BY-NC 4.0 + No Claude (MITNC-1.0)](https://img.shields.io/badge/License-CC_BY--NC_4.0_%2B_No_Claude_%28MITNC--1.0%29-red.svg)](LICENSE)

[English](README_EN.md) · [文档中心](docs/README.md) · [功能与模块边界](docs/HARNESS_MODULES.md) · [安装与启动](docs/handover/GETTING_STARTED.md) · [版本记录](CHANGELOG.md) · [国内极速安装器 (~416 KB)](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe) · [GitHub 发布页](https://github.com/Chain813/ultimate-design/releases)

UltimateDESIGN 是一套**专用于城市设计、城市更新与城镇规划的开源 Agent Harness（智能体工作底座）**与三维桌面工作站。

它不是只会空谈建议的 AI 聊天框，而是把三维地图、现状分析、规范校核、体块推敲、**AutoCAD / SketchUp / Blender 建模**与 **Word 完整设计说明书**封装成可供大模型自主调用的专业工具底座——同时锁死原始底图只读，让几何尺寸与指标全部由本地专业引擎算出，不靠 AI 瞎猜坐标和数字。

![长春示范工程的空间句法视图，地图叠加建筑和路网，右侧显示不同半径的整合度与穿行度](docs/handover/images/diagnosis-syntax.png)

*长春伪满皇宫周边街区 · 空间诊断 → 空间句法。截图来自本仓库构建的工作台，右侧为当前工程的 1,062 段路网统计。地图底图 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)、© [CARTO](https://carto.com/attributions)。*

## 从哪里开始

| 你的目标 | 第一步 |
| --- | --- |
| 第一次打开工作台 | **国内推荐直接下载** [UltimateDESIGN-Installer.exe（约 416 KB · 原生极速在线安装器，直连阿里云北京 OSS）](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe)（[SHA256SUMS.txt](https://github.com/Chain813/ultimate-design/releases/download/v7.4.1/SHA256SUMS.txt)），海外或备用可访问 [GitHub Releases](https://github.com/Chain813/ultimate-design/releases)，按[快速上手](docs/handover/GETTING_STARTED.md)查看长春工程。 |
| 研究自己的基地 | 在顶栏点「新建库」，取消复制示范底图，按[建库教程](docs/handover/NEW_SITE_TUTORIAL.md)导入研究范围和地块。 |
| 准备课程设计或研究 | 从[选题与实验设计](docs/handover/THESIS_TOPICS.md)选一个可以检验的问题，按[成果整理指南](docs/handover/THESIS_GUIDE.md)记录数据和参数。 |
| 检查图纸与报告 | 先读[交付检查表](docs/practitioner/DELIVERABLES_STANDARDS.md)与[模块功能与边界](docs/HARNESS_MODULES.md)，核对底图、CGCS2000 矢量、DXF 图层和 Word 说明书内容。 |
| 运行或修改源码 | 按下方命令启动。模块关系见[架构说明](docs/handover/ARCHITECTURE.md)与[模块约束](docs/HARNESS_MODULES.md)，提交流程见[贡献指南](CONTRIBUTING.md)。 |

本分支的[源码版本](src/__version__.py)为 **7.4.2**。桌面端采用**极速原生在线安装器 + 5 层 Zstd-19 内容寻址分层 + A/B 原子双槽更新架构**：首次安装仅需下载 **~416 KB** 的 [UltimateDESIGN-Installer.exe](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe)，自由选择 `D:/E:` 等安装盘后即并发拉取全部 5 个高压缩分层（共约 **449 MB**，含外壳 128.8 MB 与精简桌面 Python 3.13 + DuckDB 底座 320.2 MB），一次装齐并**直进三维工作台（已移除 98 MB 过场动画）**；此后每次更新（含 Electron、Rust 与后端变更）均在后台无感只拉变更层（日常仅 **~7.4 MB**），未变层通过 **NTFS 硬链接 0 字节复用**，就绪后点「重启」**1–2 秒瞬切新版**且支持崩溃自动回滚。具体版本与摘要以发布页及 `SHA256SUMS.txt` 为准。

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

## 核心定位：专用于城市设计、城市更新与城镇规划的 Agent Harness

### 1. 具备哪些核心功能

| 模块 | 具体能做什么 | 工程底线 |
| --- | --- | --- |
| **自主规划 Agent Harness（L0–L6）** | 在三维地图上直接给 AI 下达规划任务（如“先查日照消防，再做地块体块比选并导出模型”），内置 **15 大工具包 / 88 项专业工具**（基础核心 **7 包 / 37 工具**，单轮活跃窗口上限 `MAX_ACTIVE_TURN_TOOLS = 36`），覆盖空间诊断、全球 12 套法规、片区更新算账、竖向地下与物理场、动态城乡体检、控规图则制图、**5 目标帕累托优化、4 专业联合会审、改图 Diff 人工设计锁与 18 案例确定性黄金评测基准**，实时展示依据与费用 | 内置轮次与费用上限；写入正式分期表、修改外部建模软件等动作强制人工审批；**上位法定规划条件与人工设计意图锁执行双 C7 人工独占主权**（智能体仅只读解读，严禁篡改） |
| **现状诊断与法定规范校核** | 本机离线运行**空间句法**、**15 分钟生活圈**、**大寒/冬至日照时长**、**消防间距与车道**、**三区三线**、多地块肌理、**村庄规划**、微气候与海绵径流测算，并检索规划规范条文 | 缺地形、缺红线或缺少调研数据时直接提示「数据不足」，绝不靠猜或补零；条文引用附出处 |
| **方案推敲与原图保护** | 根据控规退线和限高生成 A/B 三维体块方案，同视角无漂移对比容积率、建筑密度、绿地率与拆建比；支持站内轻编辑、人工空间工具箱与方案版本树回退 | **原始现状红线、建筑和道路始终只读锁定**；所有方案单开草稿，地块与体块均按真实尺寸计算 |
| **专业软件衔接与过程图库交付** | 每次跑完分析/求解/建模工具自动沉淀 300 DPI 高清专题图与矢量图（**PNG / SVG**），支持三维地图一键抓图，并在「**过程图库导出**」中自由勾选、一键全选，直接导出到你自定义的本地汇报文件夹（方便直接拖进百页 PPT）；另支持导出国标分层 **AutoCAD（`.dxf`）**、**SketchUp（`.dae/.obj/.rb`）**、**Blender（`.glb/.py`）**、**CGCS2000 GIS 文件**与 **27 节 Word 设计说明书（`.docx`）** | 没装 SketchUp/Blender/CAD 也能离线导出可编辑包（已装可按需联动，见[联动指南](tools/dcc_bridges/README.md)）；写入自定义文件夹时同名自动编号，绝不覆盖已有素材；概要提纲 PPT 与漫游视频默认收起按需展开 |

### 2. 具体怎么使用（三步跑通）

1. **导入基地，或先用内置长春示范工程**：下载安装后直接打开内置的「长春伪满皇宫周边街区」示范工程熟悉界面；做自己的项目时，在顶栏点「新建库」，拖入红线/地块 GeoJSON 或 Shapefile，或在「01 基地建库」一键拉取 OSM 路网、建筑白模与行政边界。
2. **启动 Agent Harness 开始分析与推敲**：在三维地图上方点「**方案推演**」、按 `Ctrl+K` 搜索操作，或按 `Ctrl+/` 打开右侧「**AI 助手**」。
   - **纯本地零费用**：直接在「专业求解」「体块推敲」「三维建模」里离线跑日照、消防、三区三线、强排比选和模型导出；
   - **让 AI 自动串联多步任务**：在「设置」（`Ctrl+,`）中登录 UrbanDraw 账号或填入个人 Gemini / DeepSeek / 兼容 API Key，输入你的规划目标，AI 会自己按步骤调用工具并把方案叠到三维地图上供你对比。
3. **人工审阅并带走工程成果**：在三维画布切换对比方案与合规红绿灯，打开「成果交付 → 过程图库导出」自由勾选或一键全选过程分析图，直接写入你的本地汇报配图目录（PNG / SVG）；同时可按需导出可继续深化的 **CAD / SketchUp / Blender 模型包**、**CGCS2000 GIS 矢量**和数字全部核对一致的 **Word 说明书**。

| Agent Harness 编排台 · 工具目录与模型控制 | 专业求解 · 日照时长与消防间距实机校核 |
| --- | --- |
| [![三维地图叠加规划 Agent Harness 面板，展示专业工具包目录、模型与软预算控制](docs/handover/images/harness-agent-workstation.png)](docs/handover/images/harness-agent-workstation.png) | [![专业求解器实测运行长春示范工程日照与消防校核，实时输出太阳高度角、影长系数与合规判定](docs/handover/images/harness-solvers-sunlight.png)](docs/handover/images/harness-solvers-sunlight.png) |

![三维建模工作台实测加载长春示范工程 801 栋建筑与 173 万平方米指标，无缝衔接 AutoCAD、SketchUp 与 Blender](docs/handover/images/harness-modeling-cad.png)

*以上三张实机截图均来自本仓库当前构建加载长春伪满皇宫示范工程的真实界面（点击图片可查看 `1606×996` 原图）。地图底图 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)、© [CARTO](https://carto.com/attributions)。*

> 开发者与审稿人如需查看完整 L0–L6 模块边界、**15 大工具包 / 88 项工具清单**（核心基础 7 包 / 37 工具，`MAX_ACTIVE_TURN_TOOLS = 36`）与双 C7 主权及接口规范，请见 [模块功能与边界约束](docs/HARNESS_MODULES.md) 与 [功能现状与适用范围](docs/ROADMAP_AND_STATUS.md)。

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

[LICENSE](LICENSE) 规定免费版使用 **CC BY-NC 4.0** 并附加 **No Claude（MITNC-1.0 排除与 TDM 权利保留）**条款（保留 ODbL 1.0 外部 OpenStreetMap 数据独立豁免），须署名、附上许可链接并说明修改。Chain813 另行提供适用商业条款的付费版和服务。第三方数据、组件和服务各有使用条件。请勿将个人密钥、授权信息或受限资料随工程分享，详见[安全说明](SECURITY.md)。

建议引用时标明实际使用的版本或提交，并另列所用数据来源。

> Chain813. UltimateDESIGN 城市更新与城市设计工作站 [CP/OL]. [项目仓库](https://github.com/Chain813/ultimate-design).
