# UltimateDESIGN → `urban-planning-system` 学生交接版 · 总体实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 UltimateDESIGN 整理并发布为面向学弟学妹的干净仓库 **`urban-planning-system`** 与离线桌面安装包，使任何一台全新 Windows 10/11 电脑在 15 分钟内完成安装，**不配置任何 API Key 也能完整体验示范工程（长春）并测试新建地块**，配置个人 DeepSeek Key 后即可投入课程设计与毕业设计全流程。

**Architecture:** 以 Electron + React 19 + FastAPI + DuckDB Spatial 桌面端为唯一主线，Streamlit 冻结维护（P6 再解耦）。按「**P0 基线保护 → P1 清理瘦身 → P2 统一环境与入口 → P3 离线演示模式 → P4 文档与许可 → P5 打包、建新仓 `urban-planning-system` 与沙箱/真人验收 → P6 解耦 Streamlit（交接后） → P7 毕设增强（按需）**」推进；每个阶段在独立分支完成、测试全绿后合并并打 tag。

**Tech Stack:** Python 3.13（WinPython 3.13.12 / 内置 runtime）· FastAPI · DuckDB Spatial 2.0.1 · rustworkx · React 19 + TypeScript + Vite + MapLibre/Deck.GL · Electron + electron-builder（NSIS）· pytest · ruff

**关联文档：** [AUDIT.md](../../../AUDIT.md)（现状审计）

---

## 0. 交接完成标准（验收清单）

全部打勾才算交接完成：

- [ ] **装得上**：在全新断网 Windows 10/11（Windows Sandbox 实测）上双击 `UltimateDESIGN-Setup-7.1.0-x64.exe`，≤15 分钟启动进入工作台。
- [ ] **没 Key 能用**：不填任何 Key，能完整浏览长春示范工程 3 个工作台并查看预置高质量 AI 结果；新建其他城市地块时自动使用本地规则草稿，不报错、不把错误文案写入报告，顶部有清晰横幅引导配置 Key。
- [ ] **有 Key 更强**：在设置页填入个人 DeepSeek Key 后，实时 LLM 推演生效；百度街景支持自带 AK 或挂载本地街景目录。
- [ ] **能换地块**：按教程从 16 城教学基地任选一城新建工程，导出至少 1 张规划图纸和 1 份 Word 报告。
- [ ] **源码能跑**：从新仓库 `urban-planning-system` clone 后，运行 `scripts\setup_dev.ps1`，双击 `start.bat` 即可启动；`pytest` 全绿、GitHub Actions CI（Python 3.13）全绿。
- [ ] **零泄露**：仓库与安装包内无 `.env`、个人学籍/配置、个人论文与开题材料、知网 PDF、本机绝对路径（`C:\Users\23902` / `e:/AI-based-project`）；加强版 `tools/secret_scan.py` 通过。
- [ ] **文档齐备**：使用者只看 `README.md` + `docs/handover/GETTING_STARTED.md` 即可上手；下一任维护者只看 `MAINTAINER_HANDOVER.md` 即可接手；`LICENSE`（CC BY-NC 4.0）与 `DATA_SOURCES.md` 明确署名与数据条款。
- [ ] **真人验证**：至少 1 位没接触过代码的学弟/学妹仅凭文档独立走通上述前四项，反馈卡点已修复。

---

## 1. 已锁定的全部决策

| # | 议题 | 最终决定 | 状态 |
|---|---|---|---|
| D1 | 交接定位 | 以**使用**为主（装好做课程设计 / 毕设，少碰代码），同时保留干净源码供二次开发 | ✅ 已锁定 |
| D2 | 技术主线 | **Electron 桌面端**为主线；Streamlit 冻结维护，P6 解耦后再决定去留 | ✅ 已锁定 |
| D3 | 示范数据（长春） | 可以分发给学弟学妹（建筑、用地、路网、POI、CSV、预烘焙 GeoParquet 缓存）；百度街景仅走 BYOK | ✅ 已锁定 |
| D4 | API Key 策略 | 学生**各自申请** DeepSeek Key / 百度 AK；无 Key 时提供离线演示模式 | ✅ 已锁定 |
| D5 | `docs/essays/`（20 篇知网 PDF，238 MB） | **不分发**，提取生成 `docs/handover/REFERENCES.md` 参考文献清单 | ✅ 已锁定 |
| D6 | `docs/planning_materials/`（长春总规等政府文件，116 MB） | 不进源码仓库，打入**可选资料包**挂在 Release / 网盘 | ✅ 已锁定 |
| D7 | `docs/regulations/`（法规规范 PDF，18 MB） | 打入**可选资料包**；RAG 使用的 `data/rag_knowledge.json` 随仓库与安装包分发 | ✅ 已锁定 |
| D8 | `docs/academic/`（作者开题报告、任务书） | **不分发**，个人本地私有保留 | ✅ 已锁定 |
| D9 | Python 版本 | **统一为 3.13**（与 WinPython 3.13.12 及安装包内置 runtime 一致；CI 从 3.12 同步升级为 3.13） | ✅ 已锁定 |
| D10 | 学生版仓库与命名 | 新建干净历史的 GitHub 仓库 **`urban-planning-system`**；原 `urban-platform` 保留为作者开发仓库。应用产品名、安装包名、`%APPDATA%\UltimateDESIGN`、`appId` 等内部标识保持 `UltimateDESIGN` 不变以防破坏现有路径与测试 | ✅ 已锁定 |
| D11 | 许可证 | **CC BY-NC 4.0**（非商业学术使用 + 署名引用要求），附带 `DATA_SOURCES.md` 说明第三方数据条款 | ✅ 已锁定 |
| D12 | 4 个旧分支处理 | 经核查均**不合并**（详见 §2.1）：2 个已合并分支直接清理；`codex/a1-policy-board` 直接放弃删除；`codex/dynamic-key-plots-gis` 打本地归档 tag 后清理 | ✅ 已锁定 |

---

## 2. 基线事实与代码实查结论（2026-12-05）

| 项 | 实测结果 |
|---|---|
| 全量测试 | **385 / 385 通过**（WinPython 3.13.12 + `UD_DUCKDB_EXT_DIR` 指向内置扩展目录） |
| 不设 `UD_DUCKDB_EXT_DIR` 时 | 桌面端 5 failed + 7 errors：源码模式下 DuckDB 尝试联网下载 `spatial` 扩展，无网/受限环境失败 → **P0 修复** |
| 全局 Python 3.14 / 本地 `.venv` | 全局 3.14 缺 `duckdb`；本地 `.venv` 已损坏（`pip` 无法导入）→ **P2 重建** |
| 前端 `tsc -b` | 通过（exit 0） |
| 当前跟踪体量 | 511 个文件，**193.4 MB**；`.git` 历史 **846.5 MB**；磁盘总占用 ~19 GB |
| 可立即减重的跟踪大文件 | `static/buildings.geojson`（32.9 MB，经 SHA256 验证与 `data/gis/Building_Footprints.geojson` **逐字节相同**）+ `static/building_shadows.geojson`（37.9 MB，v7.0 已由 Deck.GL 实时光照替代）→ 清理后跟踪体量降至 ~122 MB，纳入 18.6 MB `cache_geoparquet/*.parquet` 后约 **140 MB** |
| 桌面端现有离线回退基础 | 5 个路由（`diagnosis`、`strategy_plan`、`detail_aigc`、`delivery_skills`、`copilot`）**已内置站点自适应回退文本**，通过匹配 `"错误：未配置 DEEPSEEK_API_KEY"` 或捕获异常触发；但 `document_composer.py`、`deai_processor.py` 等非 SSE 调用方未做防护，可能把错误字符串静默写入 Word 报告 → **P3 统一收口** |
| 个人配置与隐私实查 | `config/author.json` 在代码中**零引用**（仅在 `.gitignore` 与打包黑名单里出现）；实际被代码读取的个人配置是 `config/project.yaml`（`src/config/site.py`）和 `config/student_info.json`（`src/engines/document_composer.py:708`）。另有 `data/meta/project_inventory.csv` 含 `C:\Users\23902\...`、`update_readme.py` 含 `e:/AI-based-project/...`、`CHANGELOG.md` 含 `file:///e:/...` |
| `tools/secret_scan.py` 盲区 | 当前只扫 `.py/.md/.txt/.yaml/.yml/.toml`，漏掉了 `.json/.ts/.tsx/.cjs/.ps1/.bat` 且不扫个人绝对路径 → **P3 补齐** |
| `scripts/package_skeleton.py` 盲区 | `FORCE_IGNORE_PATTERNS` 忽略了 `.github`，会导致新仓库丢掉 CI 工作流 → **P5 白名单模式显式保留 `.github/`** |

### 2.1 四个遗留分支核查结论（D12）

| 分支 | 状态 | 核查内容 | 处理方式 |
|---|---|---|---|
| `codex/deployment-assets-lazy-loading` | 已合并到 `main` | 挂着 `.worktrees/deployment-assets-lazy-loading`，且 worktree 内有 62 个未提交旧实验改动（与 `6f34203` 相同） | `git worktree remove --force` + `git branch -d` |
| `codex/image-prompt-workflow-ui` | 已合并到 `main` | 无 worktree | `git branch -d` |
| `codex/a1-policy-board` | 未合并（仅 1 提交 `6f34203`，2026-07-01） | A1 展板功能其实早已在 6 月合并进 `main`；该提交只是旧版 16 页架构下的脚本目录移动，且**误提交了 36 MB 二进制 `.doc`（`template.doc`、`template_large.doc`）与损坏的 worktree 子模块引用** | **不合并**，直接 `git branch -D` |
| `codex/dynamic-key-plots-gis` | 未合并（16 提交，2026-07-01~02，挂有 worktree） | 包含两部分：① `key_plot_engine.py`（已被 10 月零预设重构和 11 月 DuckDB `spatial_engine_v2.py` 彻底取代）；② `drawing_layout_engine.py`（A3 多版式 PIL 渲染器，450 行）；且把所有测试搬进了 `src/*/tests/`，与 `main` 的 `tests/` 结构冲突 | **不合并**；先打归档 tag `archive/codex-dynamic-key-plots-gis`（随时可找回 `drawing_layout_engine.py`），再 `git worktree remove` + `git branch -D` |

---

## 3. 三类交付物与流向

```mermaid
flowchart LR
    Dev["作者开发仓库<br/>urban-platform（保留完整历史）"] -->|P4 文档 + P5 白名单导出| Repo["① 学生源码仓库<br/>urban-planning-system<br/>干净历史 · 约 140 MB"]
    Dev -->|P5 build_desktop_release| Setup["② 全离线 Windows 安装包<br/>UltimateDESIGN-Setup-7.1.0-x64.exe<br/>≤ 500 MB + SHA256SUMS.txt"]
    Dev -->|P5 打包资料| Data["③ 可选规划资料包<br/>UltimateDESIGN-Materials-7.1.0.zip<br/>规划文件 + 法规 + REFERENCES.md"]
    Repo --> Student(("学弟学妹"))
    Setup --> Student
    Data --> Student
```

- **课程设计 / 毕设纯使用者**：下载 ② 安装包（可选下 ③ 资料包），零代码、零环境配置。
- **想读代码 / 做二次开发毕设**：clone ① `urban-planning-system`，运行一条脚本即可搭建环境。

---

## 4. 目标目录结构（`urban-planning-system` 导出视图）

```text
urban-planning-system/
├─ .github/
│  ├─ workflows/ci.yml                 # Python 3.13 lint + secret_scan + pytest + smoke
│  ├─ workflows/release.yml            # Python 3.13 双轨发版
│  └─ ISSUE_TEMPLATE/                  # 中文 Issue 模板（使用问题 / Bug / 建议）
├─ start.bat                           # 唯一源码模式启动入口 → run_desktop.py
├─ run_desktop.py                      # Electron / FastAPI 启动器
├─ README.md  README_EN.md             # ≤150 行，面向使用者与开发者双路径
├─ LICENSE                             # CC BY-NC 4.0（含学术引用模板）
├─ CHANGELOG.md  CONTRIBUTING.md  SECURITY.md  SKILLS.md
├─ pyproject.toml                      # 唯一依赖定义源（version = 7.1.0, Python 3.13）
├─ requirements.lock.txt               # 测试全绿环境导出的精确锁定清单
├─ .env.example  .gitignore  .gitattributes  .editorconfig
├─ config/
│  ├─ config.yaml                      # 全局默认引擎参数
│  ├─ config_daemon.json
│  ├─ project.example.yaml             # 场地/项目信息模板
│  └─ student_info.example.json        # 学籍/图签信息模板
├─ src/                                # 领域内核（含 src/__version__.py）
├─ desktop/                            # backend/ frontend/ electron/（不含 node_modules、runtime）
├─ app.py  pages/                      # Streamlit（冻结维护，P6 再决定去留）
├─ data/
│  ├─ gis/                             # 6 个核心裁剪 GeoJSON（不含 4.1 GB raw/）
│  ├─ csv/                             # 19 个指标与样本表
│  ├─ rag_knowledge.json  policy_board_content.json
│  └─ projects/changchun_default/
│     ├─ cache_geoparquet/*.parquet    # 18.6 MB 预烘焙缓存，冷启动 <1s
│     └─ demo_outputs.json             # 无 Key 演示模式高质量预置 AI 输出
├─ static/                             # water.geojson + 必需预览图（不含重复建筑与旧阴影）
├─ scripts/
│  ├─ setup_dev.ps1                    # 一键搭建开发环境 + 预装 DuckDB spatial 扩展
│  ├─ package_skeleton.py              # 支持 --student 白名单导出与安全门禁
│  ├─ export_demo_outputs.py           # 导出示范工程预置 AI 结果
│  └─ legacy/start_streamlit.bat       # 旧 Streamlit 启动器归档
├─ tools/                              # drawings/（运行时依赖）+ build_desktop_release.py + secret_scan.py 等
├─ tests/                              # unit / integration / desktop / config
└─ docs/
   ├─ handover/                        # 面向学弟学妹与维护者的 10 份核心文档
   ├─ history/CHANGELOG_ARCHIVE.md     # v7.0 之前历史归档
   └─ guides/  superpowers/            # 设计与实施记录
```

开发机 `urban-platform` 本地清理移除：`dist/`（1.2 GB）、`.runtime-packages/`（750 MB）、`.worktrees/`（390 MB）、`UltimateDESIGN.lnk`、`update_readme.py`、无用的本地 `config/author.json`。

---

## 5. 阶段总览（修正顺序：先文档后发版）

```mermaid
flowchart LR
    P0["P0 基线与安全网<br/>0.5 天"] --> P1["P1 清理瘦身<br/>1 天"] --> P2["P2 环境与入口<br/>1.5 天"] --> P3["P3 离线演示模式<br/>1.5 天"] --> P4["P4 文档与许可<br/>2 天"] --> P5["P5 打包·新仓·实测<br/>1.5 天"] --> P6["P6 解耦 Streamlit<br/>1.5 天（交接后）"] --> P7["P7 毕设增强<br/>按需"]
```

| 阶段 | 分支 | Tag | 风险 | 能否跳过 |
|---|---|---|---|---|
| P0 基线与安全网 | `main` | `v7.0-baseline` | 低 | ❌ 必做 |
| P1 清理瘦身 | `handover/p1-cleanup` | — | 中（涉及删除） | ❌ |
| P2 环境、模板与入口 | `handover/p2-env-entry` | — | 中 | ❌ |
| P3 无 Key 离线演示模式 | `handover/p3-offline-demo` | — | 中 | ❌ |
| P4 文档体系与许可 | `handover/p4-docs-license` | `v7.1.0-rc1` | 低 | ❌ |
| P5 打包、建新仓与验收 | `handover/p5-release` | `v7.1.0` | 低 | ❌ |
| P6 解耦后端与 Streamlit | `handover/p6-decouple-st` | — | 高 | ✅ 交接后做 |
| P7 毕设增强与交接会 | 按项建分支 | — | 低–中 | ✅ 按需挑选 |

**核心交付里程碑（P0–P5）：约 8 个工作日（每天 4–6 小时）。** P0–P5 全部验收通过即可正式交付学弟学妹。

---

## P0 · 基线与安全网（✅ 已完成）

### Task 0.1：提交现有改动并打基线 tag

**Files:** 当前工作区 18 个已修改文件 + `tests/desktop/test_student_custom_massing.py`

- [x] **Step 1：核对工作区改动**
  ```powershell
  git status --short
  git diff --stat
  ```
  Expected: 18 个 `M`、1 个 `??`（`tests/desktop/test_student_custom_massing.py`），以及 `AUDIT.md` 和本计划文件。
- [x] **Step 2：提交业务改动（不含 AUDIT 与本计划）**
  ```powershell
  git add -A -- . ':!AUDIT.md' ':!docs/superpowers/plans/2026-12-05-student-handover.md'
  git commit -m "feat(desktop): student custom massing & spatial engine refinements (pre-handover snapshot)"
  ```
- [x] **Step 3：打本地基线 tag（暂不推送远程）**
  ```powershell
  git tag -a v7.0-baseline -m "Baseline before urban-planning-system student handover"
  ```

### Task 0.2：源码模式下自动定位离线 DuckDB Spatial 扩展

**问题：** `_load_spatial_extension` 只检查 `UD_DUCKDB_EXT_DIR` 与 `sys.executable/../../duckdb_extensions`，源码运行 WinPython 时均未命中，尝试在线 `INSTALL spatial` 在无网环境报 403；且此前 `SET extension_directory` 未重置，可能污染打包目录。

**Files:**
- Modify: `src/core/spatial_engine_v2.py:315-346`
- Test: `tests/desktop/test_duckdb_extension_resolution.py`

- [x] **Step 1：写失败测试**
  ```python
  # tests/desktop/test_duckdb_extension_resolution.py
  from pathlib import Path

  from src.core import spatial_engine_v2 as se

  REPO_ROOT = Path(se.__file__).resolve().parents[2]
  REPO_EXT = REPO_ROOT / "desktop" / "electron" / "bundled" / "runtime" / "duckdb_extensions"


  def test_env_dir_has_highest_priority(monkeypatch, tmp_path):
      monkeypatch.setenv("UD_DUCKDB_EXT_DIR", str(tmp_path))
      cands = se.SpatialEngineV2._extension_dir_candidates()
      assert cands[0] == tmp_path


  def test_repo_bundled_dir_is_a_candidate(monkeypatch):
      monkeypatch.delenv("UD_DUCKDB_EXT_DIR", raising=False)
      cands = se.SpatialEngineV2._extension_dir_candidates()
      assert REPO_EXT in cands
  ```
- [x] **Step 2：运行测试确认失败**
  ```powershell
  $env:PYTHONNOUSERSITE='1'; WinPython\python\python.exe -m pytest tests/desktop/test_duckdb_extension_resolution.py -v -p no:cacheprovider
  ```
  Expected: FAIL (`AttributeError: type object 'SpatialEngineV2' has no attribute '_extension_dir_candidates'`)
- [x] **Step 3：修改 `src/core/spatial_engine_v2.py:315-346`**
  ```python
      @staticmethod
      def _extension_dir_candidates() -> list[Path]:
          """Ordered offline extension directories: env > bundled runtime > repo dev copy."""
          cands: list[Path] = []
          env_ext = os.environ.get("UD_DUCKDB_EXT_DIR", "").strip()
          if env_ext:
              cands.append(Path(env_ext))
          # Installed app: resources/runtime/python/python.exe -> resources/runtime/duckdb_extensions
          cands.append(Path(sys.executable).resolve().parent.parent / "duckdb_extensions")
          # Source checkout (dev mode): repo/desktop/electron/bundled/runtime/duckdb_extensions
          repo_root = Path(__file__).resolve().parents[2]
          cands.append(repo_root / "desktop" / "electron" / "bundled" / "runtime" / "duckdb_extensions")
          return cands

      def _load_spatial_extension(self, conn: duckdb.DuckDBPyConnection) -> None:
          """Load DuckDB spatial extension with bundled offline extension priority (zero internet needed)."""
          for ext_dir in self._extension_dir_candidates():
              if not ext_dir.exists():
                  continue
              posix_dir = str(ext_dir.resolve()).replace("\\", "/")
              try:
                  conn.execute(f"SET extension_directory = '{posix_dir}';")
                  conn.execute("LOAD spatial;")
                  return
              except Exception:
                  for ext_file in ext_dir.rglob("spatial.duckdb_extension"):
                      try:
                          posix_file = str(ext_file.resolve()).replace("\\", "/")
                          conn.execute(f"LOAD '{posix_file}';")
                          return
                      except Exception:
                          pass

          # Never let an online INSTALL write into a bundled/repo directory.
          try:
              conn.execute("RESET extension_directory;")
          except Exception:
              pass
          try:
              conn.execute("LOAD spatial;")
          except Exception:
              conn.execute("INSTALL spatial; LOAD spatial;")
  ```
- [x] **Step 4：不设任何环境变量，跑全量测试**
  ```powershell
  Remove-Item Env:UD_DUCKDB_EXT_DIR -ErrorAction SilentlyContinue
  $env:PYTHONNOUSERSITE='1'; WinPython\python\python.exe -m pytest tests -q -p no:cacheprovider -W ignore
  ```
  Expected: `388 passed`（实测 388 passed / 53.20s）
- [x] **Step 5：提交**
  ```powershell
  git add src/core/spatial_engine_v2.py tests/desktop/test_duckdb_extension_resolution.py
  git commit -m "fix(spatial): resolve bundled DuckDB spatial extension in source checkouts"
  ```

### Task 0.3：归档审计、计划与基线快照

**Files:** Create `docs/handover/BASELINE.md`

- [x] **Step 1**：写入 `docs/handover/BASELINE.md`，记录：全量测试（388 passed）、`ruff check .` 统计、`tsc -b` 结果、跟踪文件数与体积（513 files / ~193.4 MB）、`.git` 体积（846.5 MB）、磁盘各目录占用。
- [x] **Step 2**：提交（此时 `.gitignore` 仍忽略 `docs/`，需 `-f`）
  ```powershell
  git add -f docs/handover/BASELINE.md AUDIT.md docs/superpowers/plans/2026-12-05-student-handover.md
  git commit -m "docs: record handover audit, implementation plan, and baseline metrics"
  ```

**P0 验收：** 不设环境变量 `pytest` 全绿（388 passed）；`git tag` 中存在 `v7.0-baseline`。

---

## P1 · 清理瘦身与遗留分支处理（✅ 已完成）

> **安全原则：** 所有删除先 `git grep` 确认引用，执行前再次向作者确认；每完成一个 Task 跑全量测试并单独提交。
> **分支：** `git checkout -b handover/p1-cleanup`

### Task 1.1：按 D12 清理 4 个旧分支与 2 个 worktree
- [x] **Step 1**：为 `codex/dynamic-key-plots-gis` 打本地归档 tag（保留 `drawing_layout_engine.py` 以备将来参考）
- [x] **Step 2**：移除 2 个 worktree（`deployment-assets-lazy-loading` 用 `--force`）并删除 `.worktrees/`
- [x] **Step 3**：删除 4 个本地旧分支
- [x] **Step 4**：验证 `git worktree list` 仅剩主目录（释放 ~390 MB）。

### Task 1.2：移除已淘汰的旧便携包链路（`dist/` + Inno Setup）
- [x] **Step 1–3**：删除 `dist/`（1.2 GB）、`scripts/build_portable_env.py`、`scripts/compile_installer.iss`、`scripts/launcher.bat`、`scripts/install_inno_setup.ps1` 并提交（`86910e0`）。

### Task 1.3：移除 `.runtime-packages/`（750 MB）
- [x] **Step 1–3**：移除 `tools/render_analysis_single_sheets.py` 中的 `.runtime-packages` `sys.path` 注入、删除本地 `.runtime-packages/` 并提交（`5db55fb`）。

### Task 1.4：去重 `static/buildings.geojson` 与退场 `static/building_shadows.geojson`（减重 70.8 MB）
- [x] **Step 1–4**：更新 `src/ui/asset_prefetch.py`、`src/ui/digital_twin.py`、`src/stages/stage15_aigc/page.py`、`tests/unit/test_deployment_assets.py` 与 5 个出图/处理脚本，移除两份静态 GeoJSON 并提交（`7c74515`）。

### Task 1.5：清理根目录杂项与个人路径痕迹
- [x] **Step 1–6**：删除 `update_readme.py`、`data/meta/project_inventory.csv`、`UltimateDESIGN.lnk`、无用 `config/author.json`；替换 `CHANGELOG.md`、`docs/WORKFLOW.md`、`plan/*.md` 绝对路径并匿名化 `SKILLS.md` 用户 ID 示例；清理本地缓存并提交（`c1d4386`、`792e4a9`）。

### Task 1.6：重写 `.gitignore` 并统一编码规范
- [x] **Step 1–5**：重写分区 `.gitignore`、新增 `.gitattributes` 与 `.editorconfig`、`启动_UltimateDESIGN.bat` 转 UTF-8、纳入 `data/projects/changchun_default/cache_geoparquet/*.parquet`（18.57 MB）并提交（`8cc060b`）。

**P1 验收：** 全量测试全绿（388 passed / 48.65s）；`ruff` / `secret_scan` / `check_env` / `startup_smoke` 全通过；跟踪体量从 193.4 MB 降至 **140.8 MB**；本地释放 ~2.3 GB；`git worktree list` 仅剩主目录。

---

## P2 · 统一环境、配置模板与唯一入口（✅ 已完成）

> **分支：** `handover/p2-env-entry`（已合并回 `main`）

- [x] **Task 2.1**：统一 Python 3.13 与单一版本号 `7.1.0`（`src/__version__.py` + `pyproject.toml` + `desktop/*/package.json` + 后端 + CI + `tests/unit/test_version_consistency.py`）（`38c7090`）。
- [x] **Task 2.2**：以 `pyproject.toml` 为唯一依赖源 + 导出 128 项锁定依赖 `requirements.lock.txt`；`tools/check_env.py` 改读 `pyproject.toml`；删除 `requirements.txt`、`requirements_gis.txt`、`scripts/setup_env.bat`（`b593ee8`）。
- [x] **Task 2.3**：新增 `scripts/setup_dev.ps1`（支持在线/离线重建 `.venv`、校验 DuckDB spatial 扩展、补齐配置模板、自检）并完成本机 `.venv` 重建验证（`c3c066e`）。
- [x] **Task 2.4**：统一源码启动入口 `start.bat`（CRLF UTF-8 实测通过）、优化 `run_desktop.py` 解释器发现与 npm 回退、归档 `scripts/legacy/start_streamlit.bat`、删除冗余 `.bat`（`c3c066e`）。
- [x] **Task 2.5**：新增 `config/project.example.yaml`、`config/student_info.example.json`，补齐 `document_composer.py` 回退逻辑及 `tests/unit/test_config_template_fallback.py`（`bcb4065`）。

**P2 验收：** 新建 `.venv` 下全量测试 **392 passed**（54.22s），`ruff` / `secret_scan` / `check_env` 全通过，`start.bat --help` 实测退出码 0。

---

## P3 · 无 Key 离线演示模式与安全门禁（✅ 已完成）

> **分支：** `handover/p3-offline-demo`（已合并回 `main`）

- [x] **Task 3.1**：`src/engines/llm_engine.py` 新增 `LLMNotConfiguredError` 与 `is_llm_configured()`（在 RAG 之前快速校验，离线回退零开销）；收口 `deai_processor.py`、`copilot_engine.py`、`document_composer.py`（7 处调用全部优雅降级，严禁写入报错文案）；新增 `tests/unit/test_llm_not_configured.py`（`58506ed`）。
- [x] **Task 3.2**：新增 `scripts/export_demo_outputs.py` 导出脱敏后的 `data/projects/changchun_default/demo_outputs.json`（33 项，69.9 KB，零隐私路径）；在 `src/workflow/stage_data_bus.py` 接入离线演示回退且严防串库至异地新工程；新增 `tests/unit/test_demo_outputs_fallback.py`（`74d81e4`）。
- [x] **Task 3.3**：`desktop/backend/routers/system.py` 的 `/health` 与 `/engines` 返回 `llm_configured` 与 `mode: "online" | "demo"`；`AppShell.tsx` 新增 Apple HIG 浅色「离线演示模式」顶栏横幅与 DeepSeek Key / 百度 AK 申请外链指引；前端 `tsc -b` + `vite build` 0 报错通过（`08cd479`）。
- [x] **Task 3.4**：同步更新 `tools/build_desktop_release.py`（打入 `demo_outputs.json`、`LICENSE`、`docs/handover/` 并动态读取 `src/__version__`）；加固 `tools/secret_scan.py`（扩扫 `.json/.ts/.tsx/.cjs/.ps1/.bat` + `--strict-handover` 隐私路径扫描 + `--target` 支持）；补齐 `tests/unit/test_secret_scan.py`（`08cd479`）。

**P3 验收：** 全量测试 **403 passed**（73.78s），`ruff` / `secret_scan` / `tsc -b` / `vite build` 全部 0 报错通过。

---

## P4 · 完整文档体系与 CC BY-NC 4.0 许可（✅ 已完成）

> **分支：** `handover/p4-docs-license`（已合并回 `main`，标签 `v7.1.0-rc1`）

- [x] **Task 4.1**：新增根目录 `LICENSE`（CC BY-NC 4.0 全文 + 中文摘要与第三方数据免责声明）。
- [x] **Task 4.2**：精简重写 `README.md`（79 行，≤150 行）与 `README_EN.md`（56 行）；更新 `CONTRIBUTING.md`（Python 3.13 + Electron 主线 + 安全红线）；拆分 `CHANGELOG.md`（63 行，v6.5.0 及之前 809 行归档至 `docs/history/CHANGELOG_ARCHIVE.md`）。
- [x] **Task 4.3**：补齐 `docs/handover/` 全套 10 份文档（`GETTING_STARTED.md`、`USER_GUIDE.md`、`THESIS_GUIDE.md`、`NEW_SITE_TUTORIAL.md`、`FAQ.md`、`DATA_SOURCES.md`、`REFERENCES.md`、`ARCHITECTURE.md`、`MAINTAINER_HANDOVER.md`、`BASELINE.md`）。
- [x] **Task 4.4**：新增 3 个中文 GitHub Issue 模板（`.github/ISSUE_TEMPLATE/01_usage_question.md`、`02_bug_report.md`、`03_feature_request.md`）与 `scripts/check_docs_links.py` 自动化断链与隐私路径检查。

**P4 验收：** 14 份核心/交接文档断链与隐私路径检查 0 告警；`secret_scan` 与 `ruff` 全通过。

---

## P5 · 发行物打包、建新仓 `urban-planning-system` 与实测验收（本地交付物 ✅ 已全部完成；待远端推送与真人实测）

> **分支：** `handover/p5-release`（已合并回 `main`）

- [x] **Task 5.1**：核对四层数据边界（核心示范矢量 + 18.6 MB GeoParquet + 70 KB `demo_outputs.json` 随仓；便携 Python 3.13 + DuckDB 扩展随安装包；`planning_materials` + `regulations` + `REFERENCES.md` 进可选资料包；隐私/论文/7 GB 原始大数据零泄露）。
- [x] **Task 5.2**：扩展 `scripts/package_skeleton.py` 新增 `--student --out-dir` 严格白名单模式（自动跑 `secret_scan --strict-handover` + 总大小 ≤200 MB + 单文件 ≤50 MB 门禁），补齐 `tests/unit/test_student_package.py` 并扫清最后 5 处残余本机路径（`bde0f2b`、`7da3fb6`）。
- [x] **Task 5.3（本地建仓）**：已导出并初始化干净历史仓库 `E:\AI-based-project\urban-planning-system`（542 文件，140.80 MB，`.git` 仅 **75.85 MB**，单提交 `v7.1.0`，安全门禁 0 告警）。
  - [ ] **待你执行**：在 GitHub 创建空仓库 `urban-planning-system`（勾选 Template repository），推送本地 `main` 与 `v7.1.0` 标签，验证 GitHub Actions CI 全绿。
- [x] **Task 5.4**：已编译 `release/UltimateDESIGN-Setup-7.1.0-x64.exe`（450.4 MB）、`release/win-unpacked/UltimateDESIGN.exe`（191.9 MB）、`release/UltimateDESIGN-Materials-7.1.0.zip`（122.4 MB）并生成 `release/SHA256SUMS.txt`。
- [ ] **Task 5.5（待你实测）**：在断网 Windows Sandbox 中安装 `UltimateDESIGN-Setup-7.1.0-x64.exe` 验证无 Key 演示、16 城新建地块与导出，随后上传 Release 资产。
- [ ] **Task 5.6（待你组织）**：邀请至少 1 位学弟/学妹仅凭文档独立走通，收集反馈微调后正式发布。

**P5 本地验收：** 全量测试 **405 passed**（`ruff` / `secret_scan` / 14 份文档断链校验全 0 告警）；三类本地交付物全部产出并通过校验。

---

## P6 · 解耦后端对 Streamlit 页面的依赖（交接后可选）

> **说明：** 当前仅 3 处后端导入了 `src/stages/*/page.py`，且 `desktop/backend/main.py` 有一段压制 Streamlit 日志的补丁。本阶段用目标测试兜底，把 3 处纯逻辑下沉，使桌面后端彻底摆脱 Streamlit 运行时依赖。
> **分支：** `git checkout -b handover/p6-decouple-st`

### Task 6.0：先写阶段级目标失败测试
**Files:** Create `tests/desktop/test_backend_no_streamlit.py`
```python
import subprocess
import sys


def test_backend_import_does_not_pull_streamlit():
    code = (
        "import sys; import desktop.backend.main as m; m.create_app(); "
        "import desktop.backend.routers.delivery_skills, desktop.backend.routers.detail_aigc; "
        "assert 'streamlit' not in sys.modules, 'streamlit was imported by desktop backend'"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
```
- [ ] 运行确认 FAIL（因 `delivery_skills.py` 导入了 `page.py` 进而拉起 `streamlit`）。

### Task 6.1：下沉 Stage 12 `GUIDELINE_SECTIONS`
- [ ] Create `src/stages/stage12_guideline/sections.py`，原样移入 `GUIDELINE_SECTIONS`。
- [ ] `src/stages/stage12_guideline/page.py` 改为 `from src.stages.stage12_guideline.sections import GUIDELINE_SECTIONS`。
- [ ] `desktop/backend/routers/delivery_skills.py:50` 改为从 `sections` 导入。

### Task 6.2：下沉 Stage 16 模拟与冲突场景逻辑
- [ ] Create `src/stages/stage16_skills/logic.py`，原样移入 `_build_fallback_simulation_data`、`get_skill_conflict_scenarios` 及其纯 Python 依赖函数（确认不导入 `streamlit`）。
- [ ] `src/stages/stage16_skills/page.py` 重新导入；`desktop/backend/routers/delivery_skills.py:51-54` 改为从 `logic` 导入。

### Task 6.3：下沉 Stage 15 GIS 栅格渲染函数
- [ ] Create `src/engines/gis_raster.py`，原样移入 `_get_boundary_range`、`render_depth_map`、`render_geojson_to_image`、`render_landuse_overlay`（确认不导入 `streamlit`）。
- [ ] `src/stages/stage15_aigc/page.py` 重新导入；`desktop/backend/routers/detail_aigc.py:739` 改为从 `src.engines.gis_raster` 导入。

### Task 6.4：移除日志补丁并验收
- [ ] 删除 `desktop/backend/main.py:117-122` 中压制 Streamlit `ScriptRunContext` 日志的补丁。
- [ ] 运行 `tests/desktop/test_backend_no_streamlit.py` 确认 **PASS**，再跑全量测试全绿，提交。

### Task 6.5：评估 Streamlit 去留
- [ ] 若决定彻底移除：`git rm app.py pages/ src/stages/*/page.py src/ui/*`（仅移除 Streamlit 专用模块），更新 `tools/startup_smoke.py`、`pyproject.toml`（可移除 `streamlit`、`streamlit-folium`、`pywebview` 显著缩小安装包）。
- [ ] 若决定继续冻结保留：在文档中标为 Legacy。
- [ ] **大文件拆分**（`spatial_engine_v2.py` 2905 行、`data_categories.py` 1484 行等）独立另立重构计划，不混入本次交接。

---

## P7 · 毕设深度增强与正式交接（按需挑选）

| 候选增强 | 对学弟学妹的价值 | 规模 | 说明 |
|---|---|---|---|
| **16 城新地块向导双城实测** | 高 | 中 | 从 16 城任选 2 城从头跑完建库→分析→出图→导出，修掉潜在边角 Bug |
| **毕设成果目录骨架模板** | 高 | 中 | 参考通用城乡规划毕设结构（**不含个人任务书内容**）提供可一键导出的图册目录 + 说明书 Word 骨架 |
| **毕设延伸选题清单** `docs/handover/THESIS_TOPICS.md` | 高 | 小 | 列出 5–8 个可基于本平台延伸的毕设/科研选题（多城对比、新增形态指标、AIGC 控制策略评测等） |
| **本地 Ollama 无 Key 接入指南** | 中 | 小–中 | `config.yaml` 已预留 `ollama_url`，补齐设置页开关与文档，让有显卡的同学可零费用跑本地大模型 |
| **5 分钟上手录屏** | 高 | 小 | 录一段安装→演示→换地块→填 Key 的无废话视频，链接置顶于 README |
| **交接会与权限移交** | 高 | 小 | 面向课题组/学弟学妹做一次 30 分钟现场演示；指定 1–2 位维护者并赋予 `urban-planning-system` GitHub 协作者权限 |

---

## 6. 风险与对策

| 风险 | 对策 |
|---|---|
| 删除旧文件时误伤运行时或测试 | 每次删除前必做 `git grep`，删完立刻跑全量测试；P0 已打 `v7.0-baseline` 可一键回退 |
| 安装包在学弟学妹电脑上闪退/报缺文件 | P5 强制使用**断网 Windows Sandbox** 实测，严禁仅在本机开发机通过就算完成 |
| 预置演示结果或文档中残留个人隐私 | P3 人工审阅 `demo_outputs.json` + P3 加强版 `secret_scan.py` 自动扫密钥与本机路径 |
| 第三方数据（百度街景、OSM、EULUC）版权争议 | 百度街景仅走 BYOK、原始大数据与知网 PDF 均不分发、`DATA_SOURCES.md` 与 `LICENSE` 写清合规边界 |
| 新仓库因单文件 >100 MB 推送失败 | P5 导出门禁硬性限制总大小 ≤200 MB、单文件 ≤50 MB（最大跟踪文件 `Building_Footprints.geojson` 32.9 MB） |
| 作者毕业后项目断档无人维护 | `MAINTAINER_HANDOVER.md` 写透发版与排错 SOP + 交接会移交 GitHub 协作者权限 |

---

## 7. 执行协同规则

1. **分支与提交纪律**：每个阶段在独立 `handover/p*` 分支推进，每个 Task 结束后测试全绿并单独提交，阶段结束验收后合并回 `main`。
2. **高风险操作先确认**：凡涉及删除文件/分支、重建 `.venv`、推送远程、新建 GitHub 仓库、发布 Release，均在动手前再次征得你的确认。
3. **执行模式**：可在你确认计划后选择——
   - **子代理逐任务执行（推荐）**：每个 Task 派独立子代理实现并两阶段审查，进度清晰、上下文干净；
   - **当前会话分阶段执行**：按 P0 → P5 分阶段推进，每阶段停下汇报。
