# 贡献指南

[项目首页](README.md) · [工作台架构](docs/handover/ARCHITECTURE.md) · [工程规范](SKILLS.md) · [Agent 规则](AGENTS.md) · [安全报告](SECURITY.md)

## 规划任务变更如何验收

先用一个可复现的工程说明输入、受影响对象、审批路径、写入目标和缺数时的结果。新增耗时工具要验证取消、超时和重复提交。注册表变化后执行 `python -m tools.agent_tool_catalog --write`，复核[工具目录](docs/HARNESS_MODULES.md)和[任务教程](docs/handover/AGENT_GUIDE.md)。提交前按 [AGENTS.md](AGENTS.md) 第 6 条运行完整门禁。发布工作流会复用同一提交的 CI。

## 先确定改动位置

| 需求 | 先看哪里 |
| --- | --- |
| 工作室、页签或快捷键 | [导航注册表](desktop/frontend/src/store/studioRegistry.ts)、[App.tsx](desktop/frontend/src/App.tsx)、[引导组件](desktop/frontend/src/components/guide/) |
| 地图、图层与项目切换 | [空间引擎](src/core/spatial_engine_v2.py)、[后端路由](desktop/backend/routers/)、[地图组件](desktop/frontend/src/components/SpatialMap3D.tsx) |
| 模型、图像或文档生成 | [领域引擎](src/engines/)、[工作室组件](desktop/frontend/src/features/)和对应后端路由 |
| 原生窗口、账号授权或更新 | [Electron 主进程与预加载桥](desktop/electron/) |
| 教程、截图或参考卡片 | [文档中心](docs/README.md)、[阶段 16 说明](SKILLS.md) |

按[启动指南](docs/handover/GETTING_STARTED.md)准备环境。用新工程或副本复现问题。请保持改动集中，提交前检查 `git status --short` 和 `git diff`，避免带入其他人的改动、本机配置与生成文件。

## 开发与验证

在仓库根目录执行。调试 React 时，一个终端运行 `.\start.bat --server-only`，另一个终端执行 `pnpm --dir desktop/frontend dev`，访问 [Vite 工作台](http://127.0.0.1:5173/)。后端使用其他端口时，在启动 Vite 前设置 `UD_API_TARGET`。

按改动选择相关检查，在提交说明中列出实际执行结果。Python 示例使用 Windows 虚拟环境。

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe tools/check_env.py
.\.venv\Scripts\python.exe tools/startup_smoke.py
.\.venv\Scripts\python.exe tools/data_quality_check.py
```

`pyproject.toml` 默认启用 pytest-xdist（Windows 本地建议用 `-n 4` 控制内存占用，定位失败时用 `-n 0` 串行复现）。在 Linux 上测试 Rust 内核前，参考 [CI](.github/workflows/ci.yml) 编译并复制共享库。数据检查会生成本地报告。`startup_smoke.py` 校验桌面启动器、FastAPI Sidecar 主应用、核心路由及智能体执行循环能否编译，完整桌面启动与接口探活另行验证。

```powershell
Push-Location desktop/frontend
pnpm build
node --experimental-strip-types --test tests/*.test.ts
node --test tests/*.test.mjs src/features/delivery/*.test.mjs
Pop-Location
```

```powershell
.\.venv\Scripts\python.exe scripts/check_docs_links.py
.\.venv\Scripts\python.exe tools/secret_scan.py --strict-handover
git diff --check
```

文档检查器覆盖指定入口与公开说明，无法验证外部 URL 和所有锚点。严格扫描会遍历磁盘文件，包含部分 Git 忽略项。发布前应对实际分发目录再次扫描。

## 版本与热更新发布策略

- **纯三段语义化版本（`MAJOR.MINOR.PATCH`，永久禁止 `-hot.N` 后缀）**：
  - 普通修复、界面打磨或增量功能 → `PATCH + 1`（例如 `7.4.1 → 7.4.2`）；
  - 重大功能更新 → `MINOR + 1`、`PATCH = 0`（例如 `7.4.x → 7.5.0`）；
  - 跨代里程碑或破坏性架构调整 → `MAJOR + 1`、`MINOR = PATCH = 0`（例如 `7.x.x → 8.0.0`）。
- **热更新始终优先（解耦 `MIN_SHELL_VERSION`）**：[src/__version__.py](src/__version__.py) 中的 `MIN_SHELL_VERSION`（当前 `"7.4.0"`）与 `__version__` 独立维护。**只有 Electron 外壳（`main.cjs`/`preload.cjs`）或 Python 运行时发生破坏性变更时才允许上调 `MIN_SHELL_VERSION`**，确保普通/次版本/主版本迭代默认通过热更新无感升级而无需用户重装安装器。
- **发布工作流约束**：[Release 工作流](.github/workflows/release.yml) 强制校验 `bundle_version == __version__` 且为纯三段 `X.Y.Z`；桌面端 [hotUpdater.cjs](desktop/electron/hotUpdater.cjs) 仅对旧客户端遗留的 `-hot.N` 本地记录保持只读兼容。

## 提交内容

- 提供问题、复现步骤、修改范围、验证结果与已知限制。界面修改附当前构建截图，注明工程类型和操作路径，遮去账号与个人路径。
- 涉及工程生命周期时，检查默认工程、自建工程和切回后的数据一致性，确认共享 `data/rag_knowledge.json` 未被改写。
- 功能、路径或快捷键变更时，同步中英文入口、相关教程和[变更记录](CHANGELOG.md)。保持阶段号、手册文件名和引用有效。
- 发布工作流独立于普通贡献。涉及新运行依赖、原生桥和版本标签时先查看[维护手册](docs/handover/MAINTAINER_HANDOVER.md)。
