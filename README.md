# UltimateDESIGN

**让 AI 在你的地图上做城乡规划。** 你提出问题、划定不可改的边界、决定采纳哪个方案。规划智能体在同一个工程里查资料、逐批核对空间对象、调用分析工具、试排方案，再把结果交给你在地图和图表上复核。

[国内 Windows 在线安装器](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe) · [GitHub Releases](https://github.com/Chain813/ultimate-design/releases) · [第一次运行](docs/handover/GETTING_STARTED.md) · [跟做一个规划任务](docs/handover/AGENT_GUIDE.md) · [English](README_EN.md)

![规划智能体编排工作站，查看任务、工具调用与地图](docs/handover/images/harness-agent-workstation.png)

## 从一个需要做决定的问题开始

> 片区里只能优先改善一处老年人步行可达的公共空间。请先查红线、路网、现状建筑、公共服务设施和候选地块。列出查到了哪些对象、还缺哪些证据。保留现状主路，给我两个选择，说明哪些人受益、哪些地方仍然不方便。先别写入工程。

1. **先看证据。** 打开长春示范工程，按 `Ctrl+K` 搜索「打开规划智能体编排工作站」，进入「自主规划 Agent」。配置文本模型，在新会话里选择「只读勘察」。看清已查数量、对象 ID、年份和范围。缺少年龄分布时，只能讨论步行覆盖，无法算出受益老人数量。
2. **让选择落到地图上。** 核对候选地块和必须保留的道路。让 Agent 用同一套路网条件比较两个选址，给出可定位的地块、服务缺口和取舍。在工作台点查对应位置，必要时调整范围重算。
3. **决定写入什么。** 新建「平衡审批」会话，附上选定的地块 ID 和方案要求，再批准保存草案。用图则、体块或报告工具输出所需成果，打开文件核对边界、图例、指标和引用。更换路网或红线后重新计算受影响的结果。

这是任务示例。示范工程不保证具备全部输入。遇到缺数时，合理的下一步可以是补资料、缩小问题，或暂停决策。[分步提示词、授权与失败恢复](docs/handover/AGENT_GUIDE.md)

## 一套工程，两种工作方式

**交给 Agent 连续做。** 工作台把工程数据、规划算法、模型和成果工具接在一起，这套执行环境叫 Planning Harness（桌面完整配置共 **20 个工具包 / 103 项工具**，按需动态挂载，单轮最多可见 36 项）。Agent 可以按任务查找工具、读取结果、继续调用，也可以在缺少条件或需要授权时暂停。你可以从空工程建库开始，也能接着已有方案工作，或对照[四篇城乡规划专题工作流手册](docs/workflows/README.md)按课题推进。

**在六个工作室里自己做。** 基地建库、空间诊断、博弈共识、空间规划、地段生形、导则与交付都能从首页实景画廊或左侧栏单独打开，顶栏随时可一键「返回主页」或切换 `[地图 | 均衡 | 工具]` 布局预设。用它们修正输入、复算指标、比较方案或检查输出。基础 GIS 操作可以先不接模型。[入口与快捷键](docs/handover/USER_GUIDE.md) · [工作流](docs/WORKFLOW.md)

| 你要决定什么 | 工具可以帮你做什么 | 需要你核对什么 |
| --- | --- | --- |
| 哪个街区先补服务 | 查路网与设施，比较生活圈、地块排序和空间句法 | 样本覆盖、出入口、分析半径和权重 |
| 新区怎样分地、安排容量 | 推演道路和地块划分，比较容量分配、体块及日照 | 规划条件、真实高度、保留对象与方案取舍 |
| 村庄建设或更新如何取舍 | 检查用地碎片、估算收支、做多方意见模拟 | 权属材料、当地规则、实地访谈与成本依据 |
| 评审时拿什么说明方案 | 编制图则、导出 CAD、组织图册和报告，按需生成意向图 | 文件能否打开，图文指标是否一致，哪些属于模拟 |

| 查路网和服务范围 | 比较体块与日照 |
| --- | --- |
| ![空间句法工作台](docs/handover/images/diagnosis-syntax.png) | ![日照条件研究](docs/handover/images/harness-solvers-sunlight.png) |
| **把方案带到 CAD** | **核对交付图册** |
| ![建模与 CAD 输出](docs/handover/images/harness-modeling-cad.png) | ![图册交付](docs/handover/images/delivery-atlas.png) |

截图为长春示范工程。地图底图 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) · © [CARTO](https://carto.com/attributions)。

## 你保留哪些决定

- **数据和范围。** 教学预设可用于试算。正式自动生成 DR-004、DR-005 底图前，需要核实并确认预设，或手绘、导入自己的红线。没有出处的年份保持未知。
- **授权和费用。** 默认「平衡审批」会为写入请求确认。「沙箱自动」可直接修改工程，请先备份。外部写入和付费媒体另需审批。云端文本调用也可能计费，发送前先核对资料权限。
- **专业判断。** 估算高度、参考阈值、模拟意见和生成图都应标明来源。日照、消防等结果用于方案比选。正式报审仍需适用条文、实测资料和专业复核。

[工具目录与权限](docs/HARNESS_MODULES.md) · [四大专题工作流](docs/workflows/README.md) · [当前能力与限制](docs/ROADMAP_AND_STATUS.md) · [自己的地段怎样建库](docs/handover/NEW_SITE_TUTORIAL.md) · [交付检查表](docs/practitioner/DELIVERABLES_STANDARDS.md) · [全部文档](docs/README.md)

## 安装与版本

桌面目标为 Windows x64。首次安装需要获取外壳和运行时。已有安装请核对当前外壳、实际加载的更新及对应版本校验文件。仅含热更新的 ZIP 供兼容外壳使用。[源码版本](src/__version__.py)与已发布安装包可能不同，详见[变更记录](CHANGELOG.md)和[故障排除](docs/handover/FAQ.md)。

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
