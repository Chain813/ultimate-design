# UltimateDESIGN 架构与数据流图集（`v7.3.0+`）

> 本文档使用 Mermaid 图表直观呈现 **UltimateDESIGN (`urban-planning-system`)** 的四层原生桌面架构、六大工作室与 17 阶段业务数据流、对话式 AI 生图管线以及轻量化热更新校验与回滚时序。

---

## 一、四层原生桌面系统架构

```mermaid
flowchart TB
    subgraph L1["L1 · Electron 35 原生壳层 (desktop/electron)"]
        E1["main.cjs · 窗口 / 副屏大屏 / 令牌注入"]
        E2["hotUpdater.cjs · SHA-256 校验 / 叠加加载 / 2次失败回滚"]
        E3["app.asar.unpacked · 6张2K画幅 + 10段120fps视频"]
    end

    subgraph L2["L2 · React 19 工作台前端 (desktop/frontend)"]
        F1["DesertRingIntro · 6页120fps开场导航"]
        F2["WorkbenchShell · 6大工作室 + 快捷键 + GuideHub"]
        F3["MapStageHost · 懒加载持久化 SpatialMap3D (MapLibre+Deck.gl)"]
        F4["AigcCanvas · 类网页对话框 AI 生图与卷帘对比"]
    end

    subgraph L3["L3 · FastAPI Sidecar 服务层 (desktop/backend · 91接口)"]
        B1["system.py (18) & copilot.py (3) · 设置 / 工程 / SSE RAG"]
        B2["site_assets.py (13) & diagnosis.py (17) · 建库 / MVT / 句法 / 体块"]
        B3["strategy_plan.py (12) & detail_aigc.py (12) · 博弈 / 总图 / 生图"]
        B4["delivery_skills.py (16) · 导则 / 2.5D DXF / 图册 / SKILLS解析"]
    end

    subgraph L4["L4 · 空间计算、AI 与存储内核 (src/ + data/)"]
        D1["单项目 workspace.duckdb + GeoParquet 缓存"]
        D2["全局只读 data/rag_knowledge.json (国标/行标)"]
        D3["rustworkx 空间句法 + AHP-MPI + GB 50180 日照估算"]
        D4["BYOK 引擎: DeepSeek / Qwen / Ollama / Gemini / SD WebUI"]
    end

    E1 --> F1
    E2 -. "覆盖前端 dist" .-> F2
    E3 --> F1
    F1 -->|"点击开始设计后才挂载"| F2
    F2 --> F3
    F2 --> F4
    F2 & F3 & F4 -->|"127.0.0.1 + X-UD-Session-Token"| B1 & B2 & B3 & B4
    E2 -. "前置 PYTHONPATH" .-> B1
    B1 & B2 & B3 & B4 --> D1 & D2 & D3 & D4
```

---

## 二、六大工作室与 17 阶段端到端数据流

```mermaid
flowchart LR
    S0["项目概览 (Ctrl+0)\n新建库 / 工程隔离"] --> S1["01 基地建库 (Ctrl+1)\nStage 00-03\n16城预设 · OSM · 矢量 · 政策PDF"]
    S1 --> S2["02 空间诊断 (Ctrl+2)\nStage 04-05\nrustworkx句法 · AHP-MPI · 体块参数"]
    S2 --> S3["03 博弈共识 (Ctrl+3)\nStage 06-07\n愿景对标 · 三方协商 · 策略矩阵"]
    S3 --> S4["04 空间规划 (Ctrl+4)\nStage 08-09\n总图与GB 50137平衡 · 四大专项"]
    S4 --> S5["05 地段生形 (Ctrl+5)\nStage 15 / 10\nGIS白模锁形 · 对话生图 · 卷帘对比"]
    S5 --> S6["06 导则与交付 (Ctrl+6)\nStage 11-13 / 16\n分期 · 9章Word · 2.5D DXF · A3图册 · 规范听证"]
    S6 --> S7["独立副屏演示大屏\nCtrl+Shift+D · Stage 14"]
    S2 -. "共享持久化 SpatialMap3D" .- S4
    S1 -. "共享持久化 SpatialMap3D" .- S2
```

---

## 三、对话式 AI 视觉生图管线（`05 地段生形`）

```mermaid
flowchart LR
    I1["目标地块 GIS 3D 白模\n(可选空间锚定)"] --> P["AigcCanvas 对话工作台\n模式: gis_guided / photo_guided / text_only"]
    I2["最多 4 张参考图\n拖拽 / Ctrl+V 粘贴"] --> P
    I3["自然语言提示词\n+ 4套学生范例 / LLM润色"] --> P
    P --> R{"IMAGE_PROVIDER 路由"}
    R -->|"1. 云端推荐 (零显卡)"| G["Gemini Interactions API\nUrbanDraw / Google AI Studio\n1K 或 2K 输出"]
    R -->|"2. 内网保密 (本地显卡)"| SD["本地 SD WebUI + ControlNet\nhttp://127.0.0.1:7860"]
    R -->|"3. 零配置兜底"| OF["离线概念合成引擎"]
    G & SD & OF --> GAL["画廊卡片 + 全屏灯箱"]
    GAL -->|"点击「继续修改」锁定基准图"| P
    GAL -->|"一键「设为对比」"| SW["Stage 10 卷帘对比\n改造前 vs 改造后"]
```

---

## 四、轻量化热更新与双次失败自动回滚时序（`hotUpdater.cjs`）

```mermaid
sequenceDiagram
    participant User as 用户 / 桌面壳 (Electron)
    participant Updater as hotUpdater.cjs
    participant Feed as GitHub Releases / 内网镜像
    participant App as React 前端 + FastAPI 后端

    User->>Updater: 启动 UltimateDESIGN
    Updater->>Updater: 检查 %APPDATA%/UltimateDESIGN/hot-bundles 激活态
    alt 存在待确认补丁且连续失败 >= 2 次
        Updater->>Updater: 自动撤销坏补丁并回滚至原始安装基座
    else 补丁正常有效
        Updater->>App: 优先加载 hot-bundles 前端 dist 与 PYTHONPATH 补丁
    end
    App->>Updater: 页面渲染完成 -> IPC confirmHotBundleBoot()
    Updater->>Updater: 清零失败计数，标记补丁稳定
    Note over User,Updater: 启动 9 秒后低优先级静默检查更新（不卡首屏）
    Updater->>Feed: GET hot-update-manifest.json (数 KB)
    alt 发现新版且满足 minShellVersion
        Feed-->>Updater: 返回下载地址与 SHA-256
        User->>Updater: 确认拉取更新（或手动导入本地 .zip）
        Updater->>Updater: 校验 SHA-256 + 逐条 CRC-32 + Zip-Slip 防护
        Updater->>User: 写入 hot-bundles 并提示重启生效
    end
```
