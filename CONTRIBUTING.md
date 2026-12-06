# 参与贡献 (Contributing to UltimateDESIGN / `urban-planning-system`)

欢迎课题组同学与学弟学妹提交 Bug 反馈、文档改进或功能 PR。项目主线已收敛为 **Electron + React 19 + FastAPI + DuckDB Spatial 桌面工作站**（原 Streamlit 入口处于冻结维护状态）。

## 开发环境搭建（Windows / Python 3.13）

1. 克隆仓库并一键初始化虚拟环境与配置模板：
   ```powershell
   git clone https://github.com/Chain813/urban-planning-system.git
   cd urban-planning-system
   .\scripts\setup_dev.ps1
   ```
2. 启动桌面工作站：
   ```powershell
   .\start.bat
   ```
   - 仅启动后端 + 浏览器访问（无需 Electron）：`.venv\Scripts\python.exe run_desktop.py --server-only`
3. 依赖管理：
   - 唯一声明源为 [pyproject.toml](./pyproject.toml)，精确锁定版本见 [requirements.lock.txt](./requirements.lock.txt)。
   - 新增 Python 依赖请同步更新 `pyproject.toml` 并重新导出锁定文件。

## 代码质量与提交前检查

提交 PR 前请确认以下 4 项命令全部 0 报错通过：

```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe tools/secret_scan.py --strict-handover
.venv\Scripts\python.exe -m pytest tests -q
cd desktop\frontend; npx --no-install tsc -b
```

## 安全与隐私红线

- **绝不提交** `.env`、`config/project.yaml`、`config/student_info.json`、个人开题/论文 PDF 或任何真实 API Key / 百度 AK。
- **绝不硬编码**本机绝对路径（如 `C:\Users\...` 或 `E:\...`），一律使用 `pathlib.Path`、`os.path.expanduser("~")` 与 `src.config.runtime.resolve_path`。
- **永久保护法规库**：任何工程切换或测试严禁删除/覆写 `data/rag_knowledge.json`（详见 [SKILLS.md](./SKILLS.md)）。

## 提交 Pull Request 流程

1. 从 `main` 切出特性分支：`git checkout -b feat/your-topic`
2. 编写对应单元测试（放在 `tests/unit/` 或 `tests/desktop/`）
3. 确认全量测试、Ruff、密钥扫描与 TypeScript 校验通过
4. 提交清晰的 Commit Message（如 `feat(diagnosis): ...`、`fix(docs): ...`）并发起 PR
