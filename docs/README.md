# UltimateDESIGN 文档中心

[项目首页](../README.md) · [English](../README_EN.md) · [模块功能与边界](HARNESS_MODULES.md) · [版本记录](../CHANGELOG.md) · [功能边界](ROADMAP_AND_STATUS.md)

从一个规划问题开始，跟着[智能体选址实操](handover/AGENT_GUIDE.md)查清数据、比较方案并决定是否保存。第一次运行先看[安装与启动](handover/GETTING_STARTED.md)。不接模型时也可以用[六个工作室](handover/USER_GUIDE.md)手动建库和分析。

## 按任务查阅

| 现在要做什么 | 阅读顺序 |
| --- | --- |
| 查找工具名、运行模式、写入风险与取消行为 | [模块功能与边界约束](HARNESS_MODULES.md) → [本地 DCC 桥接](../tools/dcc_bridges/README.md) → [功能边界](ROADMAP_AND_STATUS.md) |
| 找入口、快捷键或阶段编号 | [工作室手册](handover/USER_GUIDE.md) → [工作流与阶段表](WORKFLOW.md) → [术语表](GLOSSARY.md) |
| 按真实规划课题串起 103 项工具与资料规范 | [专题工作流总览](workflows/README.md) → [国土空间与控规](workflows/01_territorial_spatial_planning_framework.md) · [城市更新叙事](workflows/02_sasaki_narrative_and_urban_renewal_workflow.md) · [动态体检与生活圈](workflows/03_urban_health_and_15min_life_circle_workflow.md) · [SU 白模协同](workflows/04_sketchup_white_model_and_dcc_workflow.md) |
| 导入 GIS、下载底图或提取建筑 | [建库教程](handover/NEW_SITE_TUTORIAL.md) → [字段与坐标检查](practitioner/DATA_PREPARATION_WORKFLOW.md) → [数据来源与存储](handover/DATA_SOURCES.md) |
| 接入文本模型、生成图像或视频 | [地段生形与 Nano Banana](handover/AIGC_STUDIO_GUIDE.md) · [账号和隐私](../SECURITY.md) · [旧版 Ollama 参考](handover/OLLAMA_GUIDE.md) |
| 组织研究和课程作业 | [可复核的选题](handover/THESIS_TOPICS.md) → [课程与毕设成果](handover/THESIS_GUIDE.md) → [引用与检索](handover/REFERENCES.md) |
| 组织方案评审和交付 | [项目协作与复核](practitioner/PRACTITIONER_GUIDE.md) → [A3、DXF 和 Word 验收](practitioner/DELIVERABLES_STANDARDS.md) |
| 找到实现或扩展接口 | [架构与接口](handover/ARCHITECTURE.md) → [数据流图](workflow_diagrams.md) → [贡献指南](../CONTRIBUTING.md) |
| 跑批处理、排查构建与发布 | [脚本目录](../scripts/README_数据获取.md) · [工具目录](../tools/README.md) · [维护与发版](handover/MAINTAINER_HANDOVER.md) |

## 工作台内的参考手册

「导则与交付 → 规范听证」读取[工程规范](../SKILLS.md)。源码版的阶段 16 接口还会返回以下四份专题手册。界面卡片使用内置摘要，安装包可用内容由打包清单决定。

- [从图号到成图](skills/code_drawing_skill.md)和[通用制图与排版](skills/generic_code_drawing_skill.md)介绍如何准备图件、检查比例和图例。
- [协商与听证的输入输出](skills/open_source_urban_planning_agent_specs.md)和[设计辅助工作示例](skills/urban_design_ai_agent_skill.md)介绍如何核对模型回答。

## 如何辨认版本

本目录面向当前桌面工作台。文中的操作名称按中文界面书写，`00–16` 是内部阶段号。截图来自本仓库编译的 React 前端和本机 FastAPI 服务，使用长春示范工程。地图底图 © OpenStreetMap contributors、© CARTO。不同工程、窗口大小和安装版本会影响显示。

[历史记录](history/README.md)收录旧界面、审核快照、设计提案和实施计划。还原旧版本时再查阅这些资料。安装包只复制部分说明，缺少源码链接目标时可查看[仓库文档](https://github.com/Chain813/ultimate-design/tree/main/docs)。
