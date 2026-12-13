> **[历史归档文档]** 本文档为早期版本工程快照，仅作历史溯源参考，不再代表当前 `v7.2.1+` 平台现状。请前往 [项目主页](../../README.md) 与 [全平台文档中心](../README.md) 查看最新文档。

# UltimateDESIGN 学生交接改造 · P0 基线指标快照

> 采集日期：2026-12-05
> 基线 Tag：`v7.0-baseline`（commit `4874089`）
> P0 修复提交：`b89306a`（源码模式自动定位内置 DuckDB Spatial 扩展）
> 运行环境：Windows 10/11 · `WinPython\python\python.exe`（Python 3.13.12）· `PYTHONNOUSERSITE=1`

---

## 1. 自动化验证基线（全部通过）

| 检查项 | 命令 | 结果 | 耗时 / 备注 |
|---|---|---|---|
| **全量 Pytest** | `WinPython\python\python.exe -m pytest tests -q -p no:cacheprovider -W ignore` | **388 passed**（exit 0） | 53.20s（16 workers；**无需设置 `UD_DUCKDB_EXT_DIR`**） |
| **Ruff 代码检查** | `WinPython\python\python.exe -m ruff check . --statistics` | **0 violations**（exit 0） | — |
| **密钥扫描** | `WinPython\python\python.exe tools/secret_scan.py` | **OK**（exit 0） | 现版本暂未覆盖 `.json/.ts/.tsx/.ps1/.bat` 及个人路径（P3 加固） |
| **环境诊断** | `WinPython\python\python.exe tools/check_env.py` | **OK**（exit 0） | Python 3.13.12 + 核心依赖 + 关键数据均通过 |
| **启动冒烟** | `WinPython\python\python.exe tools/startup_smoke.py` | **OK**（exit 0） | — |
| **数据质量检查** | `WinPython\python\python.exe tools/data_quality_check.py` | **OK**（exit 0） | 5 表格全 A；重点地块/道路/铁路/用地 A；边界/建筑轮廓 B |
| **前端 TypeScript** | `cd desktop/frontend; npx --no-install tsc -b --pretty false` | **OK**（exit 0） | 0 类型错误 |

---

## 2. 仓库体量与磁盘占用基线

| 维度 | P0 基线值 | 改造后目标（P1–P5） |
|---|---:|---|
| Git 跟踪文件数 | 513 个（含新增 2 个测试） | 剔除重复大文件与废弃脚本，纳入交接文档与 `cache_geoparquet` |
| Git 跟踪文件总大小 | ~193.4 MB | **≤ 200 MB**（预计 ~140 MB，单文件 ≤ 33 MB） |
| `.git` 历史体积 | **846.5 MB** | 原仓保留；新学生仓 `urban-planning-system` 干净历史 **≤ 150 MB** |
| 本地工作目录总占用 | ~19 GB | 清理 `dist/`、`.runtime-packages/`、`.worktrees/` 等后释放 >2.3 GB |

### 2.1 主要本地目录占用（P0 基线）

| 目录 | 大小 | Git 跟踪状态 | 计划去向 |
|---|---:|---|---|
| `data/` | 7,323.4 MB | 仅跟踪 32 个核心文件 | 大原始数据（`raw/`、`gis/raw/`、`streetview/`）留本地不分发；`cache_geoparquet/*.parquet`（18.6 MB）纳入仓库 |
| `static/` | 3,833.0 MB | 跟踪 ~70 个文件（含 32.9 MB 重复建筑与 37.9 MB 旧阴影） | P1 去重 `buildings.geojson` 并退场 `building_shadows.geojson`（减重 70.8 MB） |
| `desktop/` | 2,269.8 MB | 仅源码（39 文件） | 其余为 `node_modules`（779 MB）与 `bundled/`（1,482 MB），均不进学生源码仓 |
| `release/` | 2,217.9 MB | 未跟踪 | 构建产物，安装包发布至 GitHub Release |
| `WinPython/` | 1,790.4 MB | 未跟踪 | 本机开发便携环境，不进学生源码仓 |
| `dist/` | 1,198.7 MB | 未跟踪 | 旧版 Inno Setup 链路产物，P1 删除 |
| `.runtime-packages/` | 749.9 MB | 未跟踪 | 历史包副本，P1 解除引用后删除 |
| `.worktrees/` | 387.7 MB | 未跟踪 | 2 个旧 worktree，P1 清理 |
| `docs/` | 374.6 MB | 11 文件（整体被 `.gitignore` 忽略） | `essays/`（238 MB）与 `academic/`（2.7 MB）私有不分发；`planning_materials/`（116 MB）与 `regulations/`（18 MB）进可选资料包 |
| `tools/` | 55.1 MB | 105 文件 | 保留运行时所需出图与构建工具 |
| `src/` | 6.0 MB | 110 文件 | 核心领域逻辑 |
| `tests/` | 4.8 MB | 73 文件 | 388 项自动化测试 |

---

## 3. 已识别的基线环境状态

- **本地 `.venv`**：已损坏（`pip` 导入报错且缺 `pytest`），计划在 P2 通过 `scripts/setup_dev.ps1` 基于 Python 3.13 重建。
- **全局 Python 3.14.2**：缺少 `duckdb`，不作为项目标准版本；统一锁定 Python 3.13（决策 D9）。
- **分支状态**：`main` + 2 个已合并分支（`codex/deployment-assets-lazy-loading`、`codex/image-prompt-workflow-ui`）+ 2 个旧实验分支（`codex/a1-policy-board`、`codex/dynamic-key-plots-gis`），按决策 D12 在 P1 统一清理。
