# UltimateDESIGN 项目研发指引

本文件是本仓库的开发指引入口。[根目录工程规范](../../SKILLS.md)集中维护 Part 0–11，阶段 16 直接解析该文件。修改规范时同步检查后端返回的标题、编号和桌面卡片显示。

## 规划任务与验证

以[工作站实操](../../docs/handover/AGENT_GUIDE.md)核对入口、只读调查、变更审批与交付回执。工具变更按[贡献指南](../../CONTRIBUTING.md)同步注册目录与实际执行权限。

## 接手一个任务时

1. 确定所用入口是 Electron、浏览器模式还是历史 Streamlit 页面。记录活动项目、地块、数据来源和问题复现步骤。
2. 根据[架构表](../../docs/handover/ARCHITECTURE.md)定位组件、路由和数据层。改动阶段编号前核对[导航表](../../docs/WORKFLOW.md)。
3. 保留用户已有修改与原始资料。项目切换、重置和导入过程中保持共享 `data/rag_knowledge.json` 不变。不要把用户目录、授权或个人图签写入示例。
4. 涉及图号时分别核对[制图工具](../../docs/skills/code_drawing_skill.md)和[交付界面](../../docs/practitioner/DELIVERABLES_STANDARDS.md)。模型任务分别检查初始预览、最终结果和失败信息。
5. 依照[贡献指南](../../CONTRIBUTING.md)运行相关检查。说明验证范围、实际观察和未测部分。发布前核对[分发范围与版本](../../docs/handover/MAINTAINER_HANDOVER.md)。
