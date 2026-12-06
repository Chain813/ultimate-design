# 系统架构与二次开发指南 (Architecture)

> 本文面向计划阅读源码、修改指标权重、新增图纸模板或基于本平台做二次开发毕业设计的同学。

---

## 1. 四层本地原生桌面架构

```mermaid
flowchart TB
    subgraph L1["Layer 1 · Electron 桌面外壳 (desktop/electron/)"]
        Main["main.cjs / preload.cjs<br/>单实例锁 · app:// 零延迟静态协议 · 副屏弹窗 · Sidecar 托管"]
    end

    subgraph L2["Layer 2 · React 19 前端工作台 (desktop/frontend/)"]
        UI["AppShell + HomeView + Workbench01/02/03 + SpatialMap3D<br/>MapLibre GL + Deck.GL WebGL2 + ECharts 5 + Zustand"]
    end

    subgraph L3["Layer 3 · FastAPI 本地 Sidecar (desktop/backend/)"]
        API["main.py + 7 大领域路由 (ORJSON · SSE 流式推流 · MVT .pbf 瓦片 · 异步作业队列)"]
    end

    subgraph L4["Layer 4 · Python 领域引擎与空间计算内核 (src/ + tools/)"]
        Core["SpatialEngineV2 (DuckDB Spatial + rustworkx)<br/>runtime_adapter · stage_data_bus · 29 个领域引擎 · tools/drawings/"]
    end

    L1 --> L2
    L2 <-->|Loopback HTTP / SSE / MVT| L3
    L3 --> L4
```

- **双模式运行**：日常开发可运行 `start.bat`（Electron 模式）或 `.venv\Scripts\python.exe run_desktop.py --server-only`（纯浏览器访问 `http://127.0.0.1:8765`）；原 Streamlit 入口（`app.py`、`pages/`、`scripts/legacy/start_streamlit.bat`）已冻结维护。
- **安装版读写隔离**：安装到只读 `C:\Program Files\UltimateDESIGN` 后，`main.cjs` 自动设置 `UD_USER_DATA_DIR=%APPDATA%\UltimateDESIGN\workspace`，使 DuckDB 工程库、设置文件与导出成果全部写入用户可写目录，同时通过 `UD_DUCKDB_EXT_DIR` 加载内置离线 DuckDB 空间扩展。

---

## 2. 17 个阶段 ↔ 核心代码对照表

| 阶段 | 桌面前端视图 (`desktop/frontend/src/`) | 后端路由 (`desktop/backend/routers/`) | 核心领域引擎 (`src/`) |
|---|---|---|---|
| `00`–`03` 资料建库与质检 | `views/Workbench01View.tsx` (`assets`) | `site_assets.py`（16 城预设、OSM、街景 BYOK、MarkItDown） | `src/engines/osm_fetcher.py`、`src/data/data_categories.py` |
| `04`–`05` 空间诊断与 MPI | `views/Workbench01View.tsx` (`diagnosis`) + `components/SpatialMap3D.tsx` | `diagnosis.py`（融合宽表、AHP-MPI、全路网句法、MVT、3D 体块与绘地） | `src/core/spatial_engine_v2.py`、`src/engines/spatial_syntax_engine.py` |
| `06`–`07` 定位与三方博弈 | `views/Workbench02View.tsx` (`strategy`) | `strategy_plan.py`（SSE 三轮博弈、RAG 锚定、策略矩阵） | `src/engines/rag_engine.py`、`src/engines/llm_engine.py` |
| `08` 总平与用地平衡 | `views/Workbench02View.tsx` (`master-plan`) + `SpatialMap3D.tsx` | `strategy_plan.py` + `diagnosis.py`（3D 体块耦合） | `src/core/spatial_engine_v2.py` |
| `09` 四大专项策划 | `views/Workbench03View.tsx` (`systems`) | `delivery_skills.py` | `src/engines/llm_engine.py` |
| `10` 重点地段深化 | `views/Workbench02View.tsx` (`detail`) | `detail_aigc.py` | `src/engines/site_diagnostic_engine.py` |
| `11` 实施时序甘特图 | `views/Workbench03View.tsx` (`timing`) | `delivery_skills.py` | `src/workflow/stage_data_bus.py` |
| `12` 九章节法定导则 | `views/Workbench03View.tsx` (`guideline`) | `delivery_skills.py` | `src/engines/guideline_prompt.py`、`src/stages/stage12_guideline/` |
| `13` A3 图册 / DXF / Word | `views/Workbench03View.tsx` (`delivery`) | `delivery_skills.py` + `job_manager.py` | `src/utils/vector_exporter.py`、`src/engines/document_composer.py`、`tools/drawings/` |
| `14` `sc-datav` 大屏 | `views/Workbench01View.tsx` (`datav`) + `views/DatavPopoutView.tsx` | `diagnosis.py` (`/datav`) | `src/core/spatial_engine_v2.py` |
| `15` ControlNet AIGC | `views/Workbench02View.tsx` (`aigc`) | `detail_aigc.py` | `src/engines/drawing_pipeline.py`、`src/engines/stable_diffusion_engine.py` |
| `16` Skill 手册与听证会 | `views/Workbench03View.tsx` (`skills`) | `delivery_skills.py` | `src/stages/stage16_skills/` |
| 全局 AI 副驾 | `components/AppShell.tsx` | `copilot.py` | `src/engines/rag_engine.py`、`src/engines/contextual_chunker.py` |
| 系统与工程管理 | `components/AppShell.tsx` + `views/HomeView.tsx` | `system.py`（`/health`、`/engines`、`/settings`、`/projects`） | `src/config/user_settings.py`、`src/__version__.py` |

---

## 3. 核心数据流与离线降级机制

1. **空间存储 (`SpatialEngineV2`)**：
   - 每个工程对应 `data/projects/<project_id>/workspace.duckdb` 与 `cache_geoparquet/*.parquet`。
   - 核心表包括 `boundary`、`buildings`、`roads`、`rails`、`water`、`landuse`、`plots`、`poi`、`gvi`、`traffic`、`nlp`、`fused_plots`、`road_syntax_v2`、`plot_massing_schemes` 与 `stage_bus`。
   - 保护红线：`data/rag_knowledge.json` 永久全局共享只读，任何工程操作严禁修改。
2. **阶段总线 (`src/workflow/stage_data_bus.py`)**：
   - 统一使用 `save_stage_output(stage_code, key, data)` 与 `load_stage_output(stage_code, key)` 读写。
   - **离线演示降级链**：实时 `stage_bus` → 跨阶段别名 → （无 API Key 且处于 `changchun_default` 时）`data/projects/changchun_default/demo_outputs.json` → 站点自适应基准数据。
3. **LLM 调用与无 Key 保护 (`src/engines/llm_engine.py`)**：
   - `is_llm_configured()` 检查是否存在非占位符 `DEEPSEEK_API_KEY`。
   - 无 Key 时 `call_llm_engine` / `call_llm_engine_stream` 立即抛出 `LLMNotConfiguredError`（跳过 RAG 模型加载，毫秒级失败），由桌面路由与文档合成器优雅切换到预置结果或站点自适应草稿，杜绝把错误文案写入 Word 报告。

---

## 4. 常见二次开发切入点

- **新增一个教学城市预设**：在 `desktop/backend/routers/site_assets.py` 的 `UNIVERSITY_STUDIO_CITY_PRESETS` 列表追加一条 `{id, city, name, center, bbox, clone_default: False}`。
- **修改 AHP-MPI 评价维度或公式**：查看 `src/core/spatial_engine_v2.py` 中的 `compute_ahp_mpi_ranking()` 与 `build_fused_plots_table()`。
- **新增一张专业矢量图纸模板**：参考 `tools/drawings/dr_004.py` 的绘图签名，在 `tools/drawings/` 新增模板并在 `desktop/backend/routers/delivery_skills.py` 注册。
- **新增测试**：后端/引擎单测放 `tests/unit/`，桌面 API 与 DuckDB 集成测试放 `tests/desktop/`，运行 `.venv\Scripts\python.exe -m pytest tests -q` 验证全绿。
