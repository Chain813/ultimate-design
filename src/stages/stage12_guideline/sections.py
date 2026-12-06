"""Stage 12 statutory urban design guideline section metadata (UI-agnostic)."""

from __future__ import annotations

GUIDELINE_SECTIONS = [
    {
        "id": "1",
        "title": "总则与基本原则",
        "description": "编制目的、适用范围、规划依据（含法规文件清单）、术语定义、基本设计原则",
        "data_hint": "引用 Boundary_Scope 研究范围、项目背景",
    },
    {
        "id": "2",
        "title": "空间结构与功能布局",
        "description": "空间结构规划（一核多轴多片区）、功能分区、用地规划调整建议、开发强度控制",
        "data_hint": "引用 landuse_clipped.geojson 的用地分类统计",
    },
    {
        "id": "3",
        "title": "建筑风貌控制导则",
        "description": "高度分区控制（核心区/协调过渡区/一般发展区）、色彩材质规范、"
                       "屋顶形式、立面改造标准、街墙界面连续性、重点保护建筑清单",
        "data_hint": "引用 Building_Footprints 的层高统计和天际线数据",
    },
    {
        "id": "4",
        "title": "道路交通与慢行系统导则",
        "description": "道路等级规划、断面设计标准、慢行网络贯通、"
                       "公共交通组织、停车规划、断头路打通计划",
        "data_hint": "引用 road_clipped.geojson 路网结构和 Traffic_Flow.csv",
    },
    {
        "id": "5",
        "title": "公共空间与景观绿化导则",
        "description": "三级公共空间体系、绿地系统规划、口袋公园设置标准、"
                       "广场节点设计导引、街道家具规范、GVI 提升目标",
        "data_hint": "引用 GVI_Results_Analysis.csv 绿视率数据",
    },
    {
        "id": "6",
        "title": "历史文化保护与活化导则",
        "description": "保护对象清单与分级、保护范围划定、风貌协调区管控、"
                       "活化利用策略、工业遗产活化方案",
        "data_hint": "引用属地历史文脉保护规划、建筑遗产名录",
    },
    {
        "id": "7",
        "title": "业态管控与经济策划导则",
        "description": "业态引导清单（鼓励/限制/禁止）、商业运营模式、"
                       "文旅产业链构建、社区商业配比标准",
        "data_hint": "引用 POI 分布数据和 Stage 07 策略矩阵",
    },
    {
        "id": "8",
        "title": "基础设施与市政工程导则",
        "description": "给排水规划、电力通信、环卫设施、消防设施、无障碍设施标准",
        "data_hint": "引用城市基础设施规范",
    },
    {
        "id": "9",
        "title": "实施保障与管理机制",
        "description": "分期实施计划要点、资金保障机制、管理机制、"
                       "公众参与渠道、监督评估体系",
        "data_hint": "引用 Stage 11 实施路径数据",
    },
]
