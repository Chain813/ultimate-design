# 维护者交接手册与双轨发版 SOP（`v7.3.0+`）

> 本手册供项目后续维护者、助教与核心贡献者使用，完整记录开发机环境搭建、版本单一真理源、**全链路测试门禁**、**45 秒 `hot-*` 增量热更新与 `v*` 完整 NSIS 双轨发版流程**以及面向学弟学妹的脱敏仓库分发 SOP。  
> 官方统一仓库：`https://github.com/Chain813/urban-planning-system`

---

## 一、研发环境基线要求

| 组件 | 推荐版本 | 说明 |
| :--- | :--- | :--- |
| **操作系统** | Windows 10 / 11（64 位） | 桌面端编译、NSIS 打包与 DXVA 动画核验均以 Windows 为主目标平台 |
| **Python** | **3.13**（推荐仓库便携 `WinPython\python\python.exe` 或 `.venv`） | 含 `fastapi`、`uvicorn`、`duckdb`、`geopandas`、`rustworkx`、`pytest`、`pytest-xdist` |
| **Node.js & 包管理** | **Node 24** + **pnpm 11** | 用于 `desktop/frontend`（React 19 + Vite 6）与 `desktop/electron`（Electron 35） |
| **Git & GitHub CLI** | Git 2.40+ & `gh` | 用于发版打标与验证 Releases 资产 |

一键初始化或检查研发环境：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup_dev.ps1
```

---

## 二、版本单一真理源（升版必同步的 4 个文件）

每次发布新的正式基座版本（`vX.Y.Z`）时，必须同步更新以下 4 处版本号，避免前端显示、打包文件名与热更新 `minShellVersion` 校验漂移：

1. `src/__version__.py`（`__version__`）
2. `pyproject.toml`（`[project].version`）
3. `desktop/electron/package.json`（`"version"`）
4. `desktop/frontend/package.json`（`"version"`）

同时在根目录 [`CHANGELOG.md`](../../CHANGELOG.md) 顶部追加该版本的真实改动摘要。

---

## 三、发版前必须全绿的 6 道自动化质量门禁

在执行任意 `git push`、打 `hot-*` 热更新标签或打 `v*` 正式标签之前，必须在本地依次运行并确认全绿：

```powershell
# 1. 文档全仓零断链与个人路径检查
python scripts/check_docs_links.py

# 2. 严格隐私与密钥防泄露扫描（0 findings）
python tools/secret_scan.py --strict-handover

# 3. SKILLS.md Stage 16 解析器契约检查（确保 12 个 Part 0–11 完整解析）
python -c "from desktop.backend.routers.delivery_skills import _parse_skills_md; p = _parse_skills_md(); assert len(p) == 12, len(p); print('SKILLS OK:', len(p))"

# 4. 前端 TypeScript 严格类型检查与 24+ 项单测
pnpm --dir desktop/frontend exec tsc -b
node --experimental-strip-types --test desktop/frontend/tests/*.test.ts
node --test desktop/frontend/tests/*.test.mjs desktop/frontend/src/features/delivery/*.test.mjs

# 5. 后端关键集成测试与学生分发包测试
python -m pytest tests/unit/test_student_package.py tests/unit/test_secret_scan.py tests/test_workbench_routing_and_stages.py tests/test_audit_v65_enhancements.py -q
# 全量回归（发大版本前必跑）：
# python -m pytest tests/ -n auto -q

# 6. 启动路径与导入自检
python tools/startup_smoke.py
```

---

## 四、双轨发版 SOP：45 秒轻量化热更新 vs 完整 Windows NSIS 安装器

`.github/workflows/release.yml` 已原生支持双轨云端发版，**请按改动性质选择最轻量的通道**：

### 轨道 A：日常代码补丁 → 轻量化热更新（约 45 秒，Ubuntu 云端构建）

**适用范围**：修改了前端页面/文案/样式/逻辑（`desktop/frontend/src/`）或 Python 后端路由/算法/制图脚本（`desktop/backend/`、`src/`、`tools/drawings/`），**未改动** Electron 主进程依赖、Python 第三方库与片头大视频。

1. 确保所有门禁通过并推送到主分支；
2. 打形如 `v7.3.0-hot.1` 或 `hot-7.3.0.1` 的 Git 标签并推送：
   ```powershell
   git tag -a v7.3.0-hot.1 -m "hotfix: update docs and workbench UX"
   git push origin main --tags
   ```
3. GitHub Actions 会自动命中轻量快速通道，在 Ubuntu Runner 上编译前端并调用 `tools/build_hot_bundle.py`，约 **45 秒**即自动上传 `UltimateDESIGN-hot-*.zip` 与 `hot-update-manifest.json` 至 GitHub Releases；
4. 所有已安装 `v7.2.0+` 的用户下次打开软件 9 秒后会自动收到升级提示，几秒拉取生效。

> **本地手动构建热更新包（用于内网离线群发测试）**：
> ```powershell
> pnpm --dir desktop/frontend build
> python tools/build_hot_bundle.py --bundle-version 7.3.0+hot.1 --min-shell-version 7.2.0 --repo Chain813/urban-planning-system
> # 如本次热更新也包含开场 2K/120fps 视频改动，请追加 --include-intro
> ```

---

### 轨道 B：基座大版本 → 完整 Windows NSIS 离线安装器

**适用范围**：升级了 Electron 35 / `hotUpdater.cjs` / `main.cjs`、新增 Python 依赖、更新 DuckDB 空间扩展、替换了 2K/120fps 开场视频或升级主次版本号。

1. 同步前述 4 处版本号与 `CHANGELOG.md`；
2. 推送形如 `v7.2.2` 或 `v7.3.0` 的正式标签（不含 `hot` 后缀）：
   ```powershell
   git tag -a v7.2.2 -m "Release v7.2.2"
   git push origin main --tags
   ```
3. GitHub Actions 会同时产出：
   - `UltimateDESIGN-Setup-7.2.2-x64.exe`（完整 Windows NSIS 离线安装包）；
   - 配套的 `UltimateDESIGN-hot-7.2.2.zip` + `hot-update-manifest.json`；
   - 脱敏学生源码骨架压缩包（`scripts/package_skeleton.py --student`）。

> **本地手动打包验证（调试安装器或本地运行 `win-unpacked`）**：
> ```powershell
> # 仅构建免安装解包目录 release/win-unpacked/UltimateDESIGN.exe（便于快速实机测试）
> python tools/build_desktop_release.py --target dir
> # 构建完整 NSIS 安装包
> python tools/build_desktop_release.py --target nsis
> ```

---

## 五、脱敏学生版仓库导出与核验

若需要将最新代码同步给高校课程教学环境或导出干净的学生骨架包：

```powershell
python scripts/package_skeleton.py --student --out-dir release/student_skeleton
```

导出机制会自动：
- 保留 `docs/handover/GETTING_STARTED.md` 等完整教程、核心长春示范库与只读 `data/rag_knowledge.json`；
- 剔除 `.env`、真实个人 `config/student_info.json`、`docs/academic/`、`docs/superpowers/`、`WinPython/`、`release/`、`node_modules/` 与受版权限制的原始资料；
- 可再对该导出目录运行 `python tools/secret_scan.py --strict-handover` 做二次复核。

---

## 六、关键维护契约（切勿破坏）

1. **`SKILLS.md` 章节标题格式**：`desktop/backend/routers/delivery_skills.py` 中的 `_parse_skills_md()` 按 `\n(?=##\s+)` 与 `Part\s+(\d+)\s*:\s*(.+)` 解析，必须保持 `## Part 0:` 至 `## Part 11:` 的标题前缀格式。
2. **`docs/handover/` 路径兼容性**：`start.bat`、`scripts/generate_thesis_scaffold.py`、`tools/build_desktop_release.py` 与 `tests/unit/test_student_package.py` 均显式引用 `docs/handover/*.md`，切勿随意移动或重命名。
3. **`data/rag_knowledge.json` 全局只读**：任何新建项目、重置总线或导入数据逻辑严禁覆盖该文件（由 `tests/desktop/test_backend_api.py` 持续断言守护）。
4. **文档同步义务**：新增功能、快捷键或设置项后，须同步更新 `docs/ROADMAP_AND_STATUS.md`、对应教程以及前端内置的 `GuideHubSheet.tsx` / `tourSteps.ts`。
