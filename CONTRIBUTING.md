# 贡献指南 (Contributing Guide)

欢迎高校师生、城乡规划从业者及开源开发者参与 **UltimateDESIGN** (`urban-planning-system`) 的改进与共建。

---

## 1. 开发环境搭建

### 系统要求
- **操作系统**：Windows 10 / 11（64-bit）
- **Python**：`3.13`（以 [pyproject.toml](./pyproject.toml) 为唯一依赖真理源，锁版本见 [requirements.lock.txt](./requirements.lock.txt)）
- **Node.js / 包管理器**：Node.js `24+` 与 `pnpm 11`（修改前端或 Electron 桌面壳时需要）

### 一键初始化

```powershell
git clone https://github.com/Chain813/urban-planning-system.git
cd urban-planning-system
.\scripts\setup_dev.ps1
.\start.bat
```

启动参数说明（通过 `.\start.bat` 透传给 `run_desktop.py`）：
- 默认启动原生 Electron 桌面工作站（若存在较新的 `release/win-unpacked/UltimateDESIGN.exe` 会优先启动，否则调用本地 Electron 二进制）。
- `.\start.bat --web` 或 `--server-only`：仅启动 FastAPI 空间后端（默认 `http://127.0.0.1:8765`）并在浏览器打开。
- `.\start.bat --rebuild-frontend`：强制重编 `desktop/frontend/dist` 后再启动。

---

## 2. 开发规范与架构红线

提交 PR 前请先阅读 [项目研发与校验规范 (`SKILLS.md`)](./SKILLS.md) 与 [系统架构说明 (`docs/handover/ARCHITECTURE.md`)](./docs/handover/ARCHITECTURE.md)，尤其注意以下底线：

1. **禁止硬编码个人路径与密钥**：绝不向仓库提交 `.env`、`config/author.json`、`config/student_info.json`、`config/project.yaml` 或任何形如 `C:\Users\<username>\...` 的绝对路径；统一使用 `src.config.paths` 与 `os.path.expanduser("~")`。
2. **禁止破坏法规知识库**：任何项目新建、切换、重置或导入流程**严禁修改或清空** `data/rag_knowledge.json`（参见 `SKILLS.md` Part 9）。
3. **桌面后端零耦合 Streamlit**：`desktop/backend/`、`src/core/` 与核心引擎严禁在顶层引入 `streamlit`（由 `tests/desktop/test_backend_no_streamlit.py` 守护）。
4. **独立制图模块**：每张自动规划图纸独立维护在 `tools/drawings/dr_*.py`，不得在主框架中硬编码特定图纸逻辑。
5. **文档与代码同步**：涉及新功能、工作室交互、设置字段或发版流程的改动，需同步更新 `CHANGELOG.md` 及对应 `docs/` 文档。

---

## 3. 提交前必须通过的验证门禁

```powershell
# 1. Python 代码规范与启动冒烟
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe tools/startup_smoke.py

# 2. 后端与核心引擎自动化测试
.venv\Scripts\python.exe -m pytest tests -q

# 3. 前端 TypeScript 类型检查与 Node 单元测试（涉及前端/Electron 时必跑）
pnpm --dir desktop/frontend exec tsc -b
node --experimental-strip-types --test desktop/frontend/tests/*.test.ts
node --test desktop/frontend/tests/*.test.mjs desktop/frontend/src/features/delivery/*.test.mjs

# 4. 文档断链与严格隐私/密钥扫描
.venv\Scripts\python.exe scripts/check_docs_links.py
.venv\Scripts\python.exe tools/secret_scan.py --strict-handover
```

---

## 4. 分支与 Pull Request 约定

- **分支命名**：`feat/<简述>`、`fix/<简述>`、`docs/<简述>`、`refactor/<简述>`。
- **提交信息**：推荐 Conventional Commits 风格，例如：
  - `feat(studio): add reference image drag-and-drop preview`
  - `fix(map): prevent ANGLE D3D11 WebGL context loss on GVI layer`
  - `docs(practitioner): add CGCS2000 to WGS-84 workflow guide`
- **拉取请求**：填写 [PR 模板](./.github/PULL_REQUEST_TEMPLATE.md)，附上测试输出摘要；若涉及 UI 视觉变更，建议附前后对比截图。

---

## 5. 问题反馈与建议

- 使用疑问与课程配置问题：请先查阅 [快速上手指南](./docs/handover/GETTING_STARTED.md) 与 [FAQ](./docs/handover/FAQ.md)，未解决再提交 [使用咨询 Issue](https://github.com/Chain813/urban-planning-system/issues/new?template=01_usage_question.md)。
- 程序缺陷反馈：请使用 [Bug 报告模板](https://github.com/Chain813/urban-planning-system/issues/new?template=02_bug_report.md) 并附上版本号（含热更新版本号）与日志。
- 新需求与行业实务建议：请使用 [功能建议模板](https://github.com/Chain813/urban-planning-system/issues/new?template=03_feature_request.md)。
