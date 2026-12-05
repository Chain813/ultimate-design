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

## P1 · 清理瘦身与遗留分支处理

> **安全原则：** 所有删除先 `git grep` 确认引用，执行前再次向作者确认；每完成一个 Task 跑全量测试并单独提交。
> **分支：** `git checkout -b handover/p1-cleanup`

### Task 1.1：按 D12 清理 4 个旧分支与 2 个 worktree
- [ ] **Step 1**：为 `codex/dynamic-key-plots-gis` 打本地归档 tag（保留 `drawing_layout_engine.py` 以备将来参考）
  ```powershell
  git tag -a archive/codex-dynamic-key-plots-gis codex/dynamic-key-plots-gis -m "Archived 2026-07 experiment containing drawing_layout_engine.py"
  ```
- [ ] **Step 2**：移除 2 个 worktree（`deployment-assets-lazy-loading` 内含 62 个旧未提交文件，需 `--force`）
  ```powershell
  git worktree remove --force .worktrees/deployment-assets-lazy-loading
  git worktree remove .worktrees/dynamic-key-plots-gis
  if (Test-Path .worktrees) { Remove-Item .worktrees -Recurse -Force }
  ```
- [ ] **Step 3**：删除 4 个旧分支（仅本地；如需清理远端 `origin/codex/*`，另行确认）
  ```powershell
  git branch -d codex/deployment-assets-lazy-loading codex/image-prompt-workflow-ui
  git branch -D codex/a1-policy-board codex/dynamic-key-plots-gis
  ```
- [ ] **Step 4**：验证 `git worktree list` 仅剩主目录（释放 ~390 MB）。

### Task 1.2：移除已淘汰的旧便携包链路（`dist/` + Inno Setup）
**Files:** Remove `dist/`（未跟踪，1.2 GB）、`scripts/build_portable_env.py`、`scripts/compile_installer.iss`、`scripts/launcher.bat`；Modify 引用处（`scripts/package_skeleton.py`、`tools/secret_scan.py` 等）
- [ ] **Step 1**：全局排查引用 `git grep -n -E "python_embed|compile_installer|build_portable_env|launcher\.bat"`
- [ ] **Step 2**：删除上述文件与本地 `dist/` 目录，清理残留引用。
- [ ] **Step 3**：跑全量测试并提交 `chore: remove legacy embedded-python and Inno Setup packaging chain`。

### Task 1.3：移除 `.runtime-packages/`（750 MB）
**Files:** Modify `tools/render_analysis_single_sheets.py`、`scripts/package_skeleton.py`、`tools/secret_scan.py`
- [ ] **Step 1**：移除 `tools/render_analysis_single_sheets.py` 中硬编码插入 `.runtime-packages` 到 `sys.path` 的逻辑，改由当前 Python 环境提供依赖。
- [ ] **Step 2**：删除本地 `.runtime-packages/` 目录。
- [ ] **Step 3**：跑全量测试并提交 `chore: remove obsolete .runtime-packages dependency`。

### Task 1.4：去重 `static/buildings.geojson` 与退场 `static/building_shadows.geojson`（减重 70.8 MB）
> 实查确认：`static/buildings.geojson` 与 `data/gis/Building_Footprints.geojson` SHA256 哈希完全一致（32.9 MB）；`static/building_shadows.geojson`（37.9 MB）已在 v7.0 被 Deck.GL 实时光照替代（`tools/build_desktop_release.py:62`）。

**Files:**
- Remove: `static/buildings.geojson`, `static/building_shadows.geojson`
- Modify: `src/ui/asset_prefetch.py`, `src/ui/digital_twin.py`, `src/stages/stage15_aigc/page.py:687`, `tools/redraw_dr054_atlas_layout.py:134`, `tools/compress_geojson.py`, `tools/sync_building_landuse.py`, `tools/generate_building_shadows.py`
- Update tests: `tests/test_custom_site_pipeline.py`, `tests/unit/test_deployment_assets.py`

- [ ] **Step 1**：把 `static/buildings.geojson` 引用统一改为通过 `GIS_FILES["buildings"]`（`data/gis/Building_Footprints.geojson`）读取；在 `src/ui/digital_twin.py:224` 中对 `building_shadows.geojson` 加存在性判断（不存在时 `shadow_data_json = "null"`，保证 Streamlit 冻结模式也不报错）。
- [ ] **Step 2**：同步更新 `src/ui/asset_prefetch.py`、`tests/unit/test_deployment_assets.py` 与 `tests/test_custom_site_pipeline.py`（注意确认自定义场地同步逻辑是否写入 `static/buildings.geojson` — 若写入，保持运行时可按需写入到 ignored 路径而非提交 33 MB 示范文件）。
- [ ] **Step 3**：执行 `git rm static/buildings.geojson static/building_shadows.geojson`。
- [ ] **Step 4**：跑全量测试（含 `tests/unit/test_deployment_assets.py`、`tests/test_custom_site_pipeline.py`）并提交 `chore(assets): deduplicate buildings.geojson and retire static building_shadows.geojson`。

### Task 1.5：清理根目录杂项与个人路径痕迹
- [ ] **Step 1**：`git rm update_readme.py`（一次性脚本，硬编码 `e:/AI-based-project/...`）。
- [ ] **Step 2**：删除本地 `UltimateDESIGN.lnk` 与无代码引用的本地 `config/author.json`。
- [ ] **Step 3**：核查 `data/meta/project_inventory.csv` 引用（`git grep -n project_inventory`）；无代码引用则 `git rm data/meta/project_inventory.csv`，有引用则剔除 `C:\Users\23902\...` 前缀改为相对路径。
- [ ] **Step 4**：替换 `CHANGELOG.md` 中的本机绝对路径链接为相对路径：
  ```powershell
  (Get-Content CHANGELOG.md -Raw -Encoding UTF8) -replace 'file:///e:/AI-based-project/urban-platform/', './' | Set-Content CHANGELOG.md -Encoding UTF8
  ```
- [ ] **Step 5**：清理本地可再生缓存（`logs/*`、`.pytest_cache`、`.ruff_cache`）。
- [ ] **Step 6**：跑全量测试并提交 `chore: remove personal paths, stray shortcut, and one-off readme script`。

### Task 1.6：重写 `.gitignore` 并统一编码规范
**Files:** Modify `.gitignore`；Create `.gitattributes`、`.editorconfig`
- [ ] **Step 1**：重写 `.gitignore`，将粗粒度的 `docs/` 替换为精准私有/资料目录黑名单：
  ```gitignore
  # 私有/版权资料（不进源码仓库；其中 planning_materials/regulations 另打资料包）
  docs/essays/
  docs/academic/
  docs/planning_materials/
  docs/regulations/
  docs/example/

  # 构建产物、便携环境与测试残留
  *.lnk
  dist/
  release/
  WinPython/
  desktop/electron/bundled/
  desktop/**/node_modules/
  desktop/frontend/dist/
  data/projects/pytest_*

  # 静态运行时可生成大文件（不入库）
  static/buildings.geojson
  static/building_shadows.geojson

  # Parquet 默认忽略，但放行示范工程 18.6 MB 预烘焙缓存（冷启动 <1s）
  *.parquet
  !data/projects/changchun_default/cache_geoparquet/
  !data/projects/changchun_default/cache_geoparquet/*.parquet
  ```
- [ ] **Step 2**：新建 `.gitattributes`（`*.bat` / `*.ps1` 用 CRLF，`*.py` / `*.ts` / `*.tsx` 用 LF，`*.geojson` / `*.png` / `*.duckdb` / `*.parquet` 标为二进制/不换行转换）和 `.editorconfig`（`charset = utf-8`）。
- [ ] **Step 3**：将 `启动_UltimateDESIGN.bat` 从 GBK 转为 UTF-8 并加 `chcp 65001 >nul`。
- [ ] **Step 4**：将 `data/projects/changchun_default/cache_geoparquet/*.parquet` 纳入 git 跟踪（18.6 MB，验证总大小 ≤ 25 MB）。
- [ ] **Step 5**：验证 `git status --ignored --short` 符合预期，跑全量测试并提交，合并回 `main`。

**P1 验收：** 全量测试全绿；跟踪体量从 193.4 MB 降至 ~140 MB；本地释放 >2.3 GB 空间；`git worktree list` 仅剩主目录。

---

## P2 · 统一环境、配置模板与唯一入口

> **分支：** `git checkout -b handover/p2-env-entry`

### Task 2.1：统一 Python 3.13 与单一版本号 `7.1.0`（D9）
**Files:** Create `src/__version__.py`；Modify `pyproject.toml`、`desktop/backend/main.py`、`desktop/backend/routers/system.py`、`desktop/electron/package.json`、`desktop/frontend/package.json`、`tools/build_desktop_release.py`、`.github/workflows/ci.yml`、`.github/workflows/release.yml`；Test `tests/unit/test_version_consistency.py`

- [ ] **Step 1：先写版本一致性失败测试**
  ```python
  # tests/unit/test_version_consistency.py
  import json
  import tomllib
  from pathlib import Path

  ROOT = Path(__file__).resolve().parents[2]


  def test_versions_are_consistent_across_manifests():
      from src.__version__ import __version__

      pyproj = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
      electron_pkg = json.loads((ROOT / "desktop/electron/package.json").read_text(encoding="utf-8"))
      frontend_pkg = json.loads((ROOT / "desktop/frontend/package.json").read_text(encoding="utf-8"))

      assert pyproj["project"]["version"] == __version__
      assert electron_pkg["version"] == __version__
      assert frontend_pkg["version"] == __version__
  ```
- [ ] **Step 2：确认失败** → 创建 `src/__version__.py`（`__version__ = "7.1.0"`），更新 `pyproject.toml`（`version = "7.1.0"`，`requires-python = ">=3.13,<3.14"`，keywords 去掉 `streamlit` 加入 `electron`、`duckdb`）、`desktop/*/package.json`、`desktop/backend/main.py`、`desktop/backend/routers/system.py`、`tools/build_desktop_release.py`（从 `src.__version__` 读取版本）。
- [ ] **Step 3**：把 `.github/workflows/ci.yml` 三个 job 及 `release.yml` skeleton job 全部升级为 `python-version: "3.13"`。
- [ ] **Step 4**：跑测试确认 PASS，提交 `chore: unify Python 3.13 and single-source version 7.1.0`。

### Task 2.2：`pyproject.toml` 单一依赖源 + 锁定清单
**Files:** Modify `pyproject.toml`、`tools/check_env.py`、`tests/unit/test_check_env.py`（如有）、`.github/workflows/ci.yml`、`.github/workflows/release.yml`、`app.py:480`；Create `requirements.lock.txt`；Remove `requirements.txt`、`requirements_gis.txt`、`scripts/setup_env.bat`

- [ ] **Step 1**：校对 `pyproject.toml`：确保所有运行时包（含 `duckdb`、`rustworkx`、`fastapi`、`uvicorn`、`geopandas` 等）都在主依赖或明确分组里，`torch/torchvision/transformers` 保留在 `[gpu]` 可选组。
- [ ] **Step 2**：从已全绿的 WinPython 3.13 导出 `requirements.lock.txt`（剔除本地路径与非项目杂包，仅保留项目依赖树锁定版本）。
- [ ] **Step 3**：更新 `tools/check_env.py` 直接读取 `pyproject.toml`（标准库 `tomllib`）而非 `requirements.txt`；更新 CI 与 `release.yml` 改用 `pip install -e ".[dev,gis]"`；删除 `requirements.txt`、`requirements_gis.txt`、`scripts/setup_env.bat`。
- [ ] **Step 4**：跑 `WinPython\python\python.exe tools/check_env.py` 及全量测试，提交 `build: consolidate dependencies into pyproject.toml and requirements.lock.txt`。

### Task 2.3：一键开发环境搭建脚本 `scripts/setup_dev.ps1`
**Files:** Create `scripts/setup_dev.ps1`

- [ ] **Step 1**：编写 `scripts/setup_dev.ps1`（UTF-8 with BOM 或显式 `[Console]::OutputEncoding = [Text.UTF8Encoding]::new()`），执行流程：
  1. 定位 Python 3.13（优先 `py -3.13`，其次 `WinPython\python\python.exe`；未找到则打印中文安装链接并退出）。
  2. 重建 `.venv`（若已损坏则自动清理重建）。
  3. `.venv\Scripts\python.exe -m pip install -r requirements.lock.txt` + `pip install -e ".[dev]" --no-deps`。
  4. **预装 DuckDB `spatial` 扩展**（联网执行 `INSTALL spatial; LOAD spatial;` 到 `~/.duckdb/extensions/`；若离线且存在本地扩展，自动打印手动拷贝提示）。
  5. 若 `.env`、`config/project.yaml`、`config/student_info.json` 不存在，从对应 `*.example*` 模板复制（绝不覆盖已有文件）。
  6. 若检测到 `npm`，执行 `desktop/frontend` 与 `desktop/electron` 的 `npm ci` + `npm run build`。
  7. 运行 `.venv\Scripts\python.exe tools/check_env.py` 与快速冒烟检测，输出「环境就绪，请运行 `start.bat`」。
- [ ] **Step 2**：用 `scripts\setup_dev.ps1` 重建本机已损坏的 `.venv`，并在新 `.venv` 中跑通全量测试。
- [ ] **Step 3**：提交 `feat(dev): add one-command setup_dev.ps1 bootstrap script`。

### Task 2.4：收敛为唯一源码启动入口 `start.bat`
**Files:** Create `start.bat`；Move `启动_UltimateDESIGN.bat` → `scripts/legacy/start_streamlit.bat`；Remove `启动_UltimateDESIGN_Desktop.bat`、`安装向导_UltimateDESIGN.bat`；Modify 引用处（`run_desktop.py`、`tools/secret_scan.py`、`scripts/package_skeleton.py`）

- [ ] **Step 1**：编写根目录 `start.bat`（UTF-8 + `chcp 65001 >nul`）：依次探测 `.venv\Scripts\python.exe` → `WinPython\python\python.exe` → `py -3.13`，启动 `run_desktop.py`；均未找到时提示运行 `scripts\setup_dev.ps1` 或直接使用离线安装包。
- [ ] **Step 2**：`git mv 启动_UltimateDESIGN.bat scripts/legacy/start_streamlit.bat` 并修正 `REPO_ROOT` 为 `%~dp0..\..`。
- [ ] **Step 3**：`git rm 启动_UltimateDESIGN_Desktop.bat 安装向导_UltimateDESIGN.bat`。
- [ ] **Step 4**：验证 `start.bat --help` / 冒烟启动及全量测试，提交 `chore: unify source launcher to start.bat and archive Streamlit bat`。

### Task 2.5：个人配置模板化与安全回退
**Files:** Create `config/project.example.yaml`、`config/student_info.example.json`；Modify `src/engines/document_composer.py:708-733`、`src/config/site.py`（核验已有回退）；Test `tests/unit/test_config_template_fallback.py`

- [ ] **Step 1**：从脱敏后的字段生成：
  - `config/student_info.example.json`：`{"student_name": "张三", "student_id": "2023000001", "major": "城乡规划", "college": "建筑与城市规划学院", "advisor": "指导教师", "thesis_title": "城市微更新设计研究"}`
  - `config/project.example.yaml`：保留场地结构键名与示范工程默认值，不含个人姓名/学号。
- [ ] **Step 2**：先写失败测试 `tests/unit/test_config_template_fallback.py`：在 `tmp_path` 下不创建 `student_info.json`，断言 `load_student_info()` 返回有效默认字典且不抛异常；同时断言不创建 `project.yaml` 时 `get_site_config()` 正常回退到 `config.yaml`。
- [ ] **Step 3**：确保 `src/engines/document_composer.py` 在 `config/student_info.json` 缺失时自动回退读取 `config/student_info.example.json`（再回退内置默认值）并记 `logger.info`。
- [ ] **Step 4**：跑测试全绿，提交并合并 `handover/p2-env-entry` 回 `main`。

**P2 验收：** 新 `.venv` 下全量测试全绿；删掉本地 `project.yaml` / `student_info.json` 后应用与测试均不报错；版本一致性测试通过。

---

## P3 · 无 Key 离线演示模式与安全门禁

> **设计原则（结合代码实查）：** 桌面端 5 个路由已具备站点自适应离线回退文本；本阶段要做三件事：① 用结构化异常 `LLMNotConfiguredError` 堵住非 SSE 调用方把错误文案写进文档的漏洞；② 为长春示范工程注入真实高质量预置输出 `demo_outputs.json`；③ 前端清晰呈现「离线演示模式」状态与 Key 配置入口，并加固打包与密钥扫描。
> **分支：** `git checkout -b handover/p3-offline-demo`

### Task 3.1：`llm_engine.py` 结构化未配置异常与全调用方收口
**Files:** Modify `src/engines/llm_engine.py` + 所有调用方（5 个桌面路由、`src/engines/document_composer.py`、`deai_processor.py`、`design_description_engine.py`、`copilot_engine.py`、`pages/`）；Test `tests/unit/test_llm_not_configured.py`

- [ ] **Step 1**：写失败测试 `tests/unit/test_llm_not_configured.py`：
  ```python
  import pytest
  from src.engines import llm_engine


  def test_is_llm_configured_false_without_key(monkeypatch):
      monkeypatch.setattr(llm_engine, "get_effective_setting", lambda k, default="": "")
      assert llm_engine.is_llm_configured() is False


  def test_is_llm_configured_true_with_key(monkeypatch):
      monkeypatch.setattr(llm_engine, "get_effective_setting", lambda k, default="": "sk-test-1234567890")
      assert llm_engine.is_llm_configured() is True


  def test_call_llm_engine_raises_when_not_configured(monkeypatch):
      monkeypatch.setattr(llm_engine, "get_effective_setting", lambda k, default="": "")
      with pytest.raises(llm_engine.LLMNotConfiguredError):
          llm_engine.call_llm_engine("hi")


  def test_call_llm_engine_stream_raises_when_not_configured(monkeypatch):
      monkeypatch.setattr(llm_engine, "get_effective_setting", lambda k, default="": "")
      with pytest.raises(llm_engine.LLMNotConfiguredError):
          list(llm_engine.call_llm_engine_stream("hi"))
  ```
- [ ] **Step 2**：在 `src/engines/llm_engine.py` 新增 `class LLMNotConfiguredError(RuntimeError): pass` 与 `def is_llm_configured() -> bool`（检查 `DEEPSEEK_API_KEY` 非空且不为 `YOUR_DEEPSEEK_API_KEY` 占位符）；把第 105 行与第 197 行的字符串返回改为 `raise LLMNotConfiguredError("未配置 DEEPSEEK_API_KEY")`。
- [ ] **Step 3**：收口全部调用方：
  - **5 个桌面 SSE 路由**（`diagnosis.py`、`strategy_plan.py`、`detail_aigc.py`、`delivery_skills.py`、`copilot.py`）：显式捕获 `LLMNotConfiguredError`，以 `INFO` 日志记录并走离线演示/自适应回退分支，在 SSE `meta` 或 `chunk` 事件中附带 `"mode": "demo"`；
  - **非 SSE 接口与后端引擎**（`document_composer.py`、`deai_processor.py`、`design_description_engine.py`、`copilot_engine.py`、`strategy_plan.py:679`、`detail_aigc.py:876`）：捕获 `LLMNotConfiguredError`，优先读取预置演示输出或返回结构化降级草稿 / FastAPI `HTTP 412 {"code": "LLM_NOT_CONFIGURED"}`，**严禁写入报错文案**；
  - **Streamlit 页面**：捕获后用 `st.info("当前为离线演示模式，请在系统设置中填写 DeepSeek API Key 解锁实时 AI 推演。")` 展示。
- [ ] **Step 4**：修正依赖旧错误字符串的单元测试，跑全量测试全绿，提交 `feat(llm): raise structured LLMNotConfiguredError and harden offline fallbacks`。

### Task 3.2：长春示范工程高质量预置输出 `demo_outputs.json`
**Files:** Create `scripts/export_demo_outputs.py`、`data/projects/changchun_default/demo_outputs.json`；Modify `src/workflow/stage_data_bus.py`（或新增只读示范回退层）；Test `tests/unit/test_demo_outputs_fallback.py`

- [ ] **Step 1**：由作者用个人 Key 跑完长春示范工程各 AI 阶段（或从已有高完成度 `workspace.duckdb` stage_bus 读取），运行 `scripts/export_demo_outputs.py` 导出为纯文本、可 diff、可审阅的 `data/projects/changchun_default/demo_outputs.json`（自动剔除学号、作者名、本机路径）。
- [ ] **Step 2**：作者人工审阅 `demo_outputs.json`，确认无任何个人信息。
- [ ] **Step 3**：在 `stage_data_bus.py` 的 `load_stage_output()` 与桌面路由回退处接入：当 `not is_llm_configured()` 且当前活动工程为 `changchun_default` 且实时 stage_bus 中该项为空时，自动加载 `demo_outputs.json` 中对应内容（用户新建其他城市工程时则走站点自适应草稿，不串库到长春）。
- [ ] **Step 4**：写单元测试验证「长春无 Key → 命中 `demo_outputs.json`；新城市无 Key → 不串长春数据；有 Key 且已有新输出 → 优先新输出」，跑全量测试并提交。

### Task 3.3：前后端「离线演示模式」状态提示与 Key 申请引导
**Files:** Modify `desktop/backend/routers/system.py`、`desktop/frontend/src/types/api.ts`、`desktop/frontend/src/components/AppShell.tsx`、`desktop/frontend/src/views/HomeView.tsx`；Test `tests/desktop/test_backend_api.py`（追加断言）

- [ ] **Step 1**：后端 `routers/system.py` 的 `GET /api/v1/system/health` 和 `GET /api/v1/system/engines` 增加字段：`llm_configured: bool`、`mode: "online" | "demo"`。
- [ ] **Step 2**：前端 `AppShell.tsx` 顶栏下方增加简洁浅色提示条（遵循 Apple HIG 浅色主题）：当 `mode === "demo"` 时显示「当前为离线演示模式（示范工程展示预置结果，新建地块使用本地草稿） · [配置 DeepSeek Key]」，点击直接打开设置面板；配置有效 Key 后提示条自动消失。
- [ ] **Step 3**：在设置面板的 `DEEPSEEK_API_KEY` 与 `Baidu_Map_AK` 输入框旁增加外部文档指引（DeepSeek 开放平台申请入口 + 百度地图开放平台 AK 申请说明，保留本地街景目录挂载入口）。
- [ ] **Step 4**：跑 `cd desktop/frontend; npm run build`（验证 `tsc -b` + Vite 打包无报错）与全量 pytest，提交。

### Task 3.4：同步打包脚本与加强版密钥/隐私扫描门禁
**Files:** Modify `tools/build_desktop_release.py`、`tools/secret_scan.py`；Test `tests/unit/test_secret_scan.py`

- [ ] **Step 1**：在 `tools/build_desktop_release.py` 中同步纳入 `data/projects/changchun_default/demo_outputs.json`、`LICENSE` 与 `docs/handover/`，版本号改为动态读取 `src/__version__.py`。
- [ ] **Step 2**：加强 `tools/secret_scan.py`：
  - 扫描后缀新增 `.json`（跳过 `>2 MB` 的 GIS/RAG 数据文件与 `package-lock.json`）、`.ts`、`.tsx`、`.cjs`、`.ps1`、`.bat`；
  - 新增**本机隐私路径检测规则**（匹配 `[A-Za-z]:[\\/]+Users[\\/]+23902`、`[A-Za-z]:[\\/]+AI-based-project`，支持 `--target <dir>` 参数扫描任意导出目录）。
- [ ] **Step 3**：在 `tests/unit/test_secret_scan.py` 新增对 `.json` 密钥与个人绝对路径的拦截测试用例，跑 `python tools/secret_scan.py` 与全量测试，提交并合并 `handover/p3-offline-demo` 回 `main`。

**P3 验收：** 临时移走 `.env` 与个人设置启动桌面端，3 个工作台无弹窗报错、顶部显示演示横幅、长春示范工程内容完整展示；`tools/secret_scan.py` 全仓通过。

---

## P4 · 完整文档体系与 CC BY-NC 4.0 许可（发版前完成）

> **说明：** 文档与 `LICENSE` 必须在建新仓库与编译安装包**之前**完成，这样 `urban-planning-system` 首次提交、离线安装包与可选资料包都能一次性带齐全部文档。
> **分支：** `git checkout -b handover/p4-docs-license`

### Task 4.1：新增根目录 `LICENSE`（CC BY-NC 4.0，D11）
**Files:** Create `LICENSE`
- [ ] 写入正式 CC BY-NC 4.0 许可正文，在顶部附中文摘要说明：① 允许非商业教学、课程设计、毕业设计使用与二次修改；② 必须署名原作者与项目名；③ 禁止用于商业盈利；④ 第三方底图/街景/政策文件遵循各自原版权条款（见 `docs/handover/DATA_SOURCES.md`）。

### Task 4.2：重写 `README.md` 与 `README_EN.md`（精简至 ≤150 行）
**Files:** Modify `README.md`、`README_EN.md`、`CONTRIBUTING.md`；Move 历史记录至 `docs/history/CHANGELOG_ARCHIVE.md`
- [ ] `README.md` 结构（严格 ≤150 行，面向使用者优先）：
  1. 一句话定位 + 3 张核心界面截图（首页、3D 沙盘、成果交付）
  2. **两条快速上手路径**：
     - 🎓 **我是课程设计 / 毕设使用者（推荐）**：去 `urban-planning-system` Releases 下载 `UltimateDESIGN-Setup-7.1.0-x64.exe`，双击安装，无需配环境，无 Key 可直接演示 → 详见 [快速上手指南](./docs/handover/GETTING_STARTED.md)
     - 💻 **我是二次开发者**：`git clone .../urban-planning-system.git` → `scripts\setup_dev.ps1` → `start.bat` → 详见 [架构指南](./docs/handover/ARCHITECTURE.md)
  3. 核心功能一览（精简表格，不再堆砌版本广告语）
  4. 文档导航表（指向 `docs/handover/*`）
  5. 致谢、引用格式（GB/T 7714 + BibTeX）与 CC BY-NC 4.0 许可声明
  6. 底部一行注明：旧版 Streamlit 入口已归档至 `scripts/legacy/start_streamlit.bat`（冻结维护）
- [ ] 同步精简 `README_EN.md`；将 `CHANGELOG.md` 中 v7.0 之前的 100 KB 开发日志移至 `docs/history/CHANGELOG_ARCHIVE.md`，根目录仅保留 v7.0+ 清晰变更记录；更新 `CONTRIBUTING.md` 为 Python 3.13 + `pyproject.toml` + Electron 主线。

### Task 4.3：编写 `docs/handover/` 核心交接文档集
**Files:** Create 以下 9 份新文档（连同 P0 的 `BASELINE.md` 共 10 份）：

| 文件 | 目标读者 | 核心内容（具体到可照做） |
|---|---|---|
| `docs/handover/GETTING_STARTED.md` | 使用者 | 系统要求（Win10/11、无需独显说明）→ 安装包安装 → 首次启动（演示模式导览）→ 如何申请 DeepSeek Key 并充值少量测试额度（附截图步骤）→ 如何申请百度地图 AK 或挂载本地街景（可选） |
| `docs/handover/USER_GUIDE.md` | 使用者 | 3 大工作台 × 17 个逻辑阶段总表：每个阶段的「用途、所需输入、导出产物、是否必做、无 Key 表现」 |
| `docs/handover/THESIS_GUIDE.md` | 毕设学生 | 城乡规划毕设标准章程（开题 → 现状调研 → 问题诊断 → 策略定位 → 总平 → 专项 → 详细设计 → 图册与说明书）与平台 17 阶段的逐一映射；**3 天最小可用路径**；导出 DXF/PNG/Word 如何进 CAD/InDesign 排版；论文中如何规范引用与说明 AI 辅助边界 |
| `docs/handover/NEW_SITE_TUTORIAL.md` | 使用者 | 完整截图教程：从 16 城教学基地选择自己城市 → 独立建库（确认零长春数据串库）→ 地图交互手绘地块 + 高度/FAR 耦合推演 → 导出图纸与报告 |
| `docs/handover/FAQ.md` | 使用者 | 10+ 高频问题：Windows SmartScreen/杀毒误报如何放行、日志在哪（`%APPDATA%\UltimateDESIGN\logs`）、端口占用、高刷屏 VSync 解锁、DuckDB 扩展离线加载、API 余额不足/超时排查 |
| `docs/handover/DATA_SOURCES.md` | 所有人 | 完整数据血缘表：每类数据（建筑、路网、用地、POI、街景、EULUC、法规）的原始来源、坐标系（WGS84/GCJ02）、体积、是否随包分发、**许可与合规边界**（明确百度街景/OSM/EULUC 再分发与学术引用注意项） |
| `docs/handover/REFERENCES.md` | 毕设学生 | 从本地 `docs/essays/` 20 篇 PDF 自动提取整理规范参考文献表（题名、作者、来源/年份、建议检索平台如知网/万方），供学弟学妹自行合规下载（D5） |
| `docs/handover/ARCHITECTURE.md` | 开发者 | 系统架构图、17 阶段 ↔ `src/` & `desktop/backend/routers/` & `desktop/frontend/src/views/` 代码对照表、`stage_bus` 数据流、DuckDB 表结构简表、如何扩展新指标/新图纸模板 |
| `docs/handover/MAINTAINER_HANDOVER.md` | 下任维护者 | 维护与发版 SOP：版本号同步清单、CI 说明、`build_desktop_release.py` 打包步骤、`package_skeleton.py --student` 同步到 `urban-planning-system` 的方法、已知技术债清单（含 P6 Streamlit 解耦与大文件列表）、原作者联系方式 |

### Task 4.4：补齐中文 Issue 模板与全文档断链检查
**Files:** Update `.github/ISSUE_TEMPLATE/`；Create `scripts/check_docs_links.py`
- [ ] 在 `.github/ISSUE_TEMPLATE/` 增加 3 个面向学弟学妹的中文模板：`01_usage_question.md`（使用咨询）、`02_bug_report.md`（报错反馈，提醒附带日志与截图）、`03_feature_request.md`（毕设需求建议）。
- [ ] 运行文档检查脚本，验证所有 `.md` 内无 `file:///e:` / `C:\Users\` 绝对路径、内部相对链接全部指向真实存在的文件。
- [ ] 跑全量测试 + `python tools/secret_scan.py`，提交并合并 `handover/p4-docs-license` 回 `main`，打预发布 tag `v7.1.0-rc1`。

**P4 验收：** 所有 10 份交接文档、精简 `README.md`、`LICENSE` 与 Issue 模板就绪；断链与隐私扫描 0 告警。

---

## P5 · 发行物打包、建新仓 `urban-planning-system` 与实测验收

> **分支：** `git checkout -b handover/p5-release`

### Task 5.1：核对四层数据边界

| 分发层级 | 具体内容 | 去向 |
|---|---|---|
| ① 随源码仓库 | `data/gis/` 6 个裁剪 GeoJSON、`data/csv/`、`data/rag_knowledge.json`、`data/policy_board_content.json`、`data/projects/changchun_default/cache_geoparquet/*.parquet`（18.6 MB）、`data/projects/changchun_default/demo_outputs.json` | `urban-planning-system` 仓库 |
| ② 随离线安装包 | ① 的全部 + 便携 Python 3.13 运行时 + 79.8 MB DuckDB Spatial 扩展 + 前端 `app.asar` + `LICENSE` + `docs/handover/` | `UltimateDESIGN-Setup-7.1.0-x64.exe` |
| ③ 可选资料包 | `docs/planning_materials/`（长春总规、保护规划等）+ `docs/regulations/`（法规规范 PDF）+ `docs/handover/REFERENCES.md` | `UltimateDESIGN-Materials-7.1.0.zip`（挂 Release / 网盘） |
| ④ 绝不分发 | `data/raw/EULUC_China_20.gpkg`（3.0 GB）、`data/gis/raw/road_network.json`（3.9 GB）、`data/streetview/`（135 MB）、`docs/essays/`（238 MB）、`docs/academic/`、`.env`、个人 config | 仅留作者本机；公开来源写入 `DATA_SOURCES.md` |

### Task 5.2：扩展 `scripts/package_skeleton.py` 增加 `--student` 白名单导出模式
**Files:** Modify `scripts/package_skeleton.py`；Test `tests/unit/test_student_package.py`

- [ ] **Step 1**：写失败测试 `tests/unit/test_student_package.py`：
  - 在 `tmp_path` 构造迷你目录树（含 `.env`、`config/author.json`、`config/student_info.json`、`docs/essays/a.pdf`、`docs/academic/thesis.pdf`、`data/streetview/1.jpg`、`.github/workflows/ci.yml`、`LICENSE`、`docs/handover/GETTING_STARTED.md`、`data/projects/changchun_default/demo_outputs.json`）；
  - 调用导出函数导出到目标目录；
  - 断言：`.env`、个人 config、`essays`、`academic`、`streetview` **全部被排除**；`.github/workflows/ci.yml`、`LICENSE`、`docs/handover/*`、`demo_outputs.json` **全部被保留**；若源中存在泄露文件，安全门禁准确拦截。
- [ ] **Step 2**：在 `scripts/package_skeleton.py` 新增 `--student --out-dir <path>` 模式：
  1. 严格白名单拷贝（含 `.github/`、`src/`、`desktop/` 源码、`tests/`、`scripts/`、`tools/` 源码、`config/*.example*` + `config/config.yaml`、`data/` 精简层、`static/` 精简层、`docs/handover/`、`docs/guides/`、`docs/history/`、根目录清单与 `LICENSE`、`start.bat`）；
  2. 强制排除 `node_modules`、`bundled/runtime`、`realesrgan` 未跟踪大二进制、所有私有目录与 `.env`；
  3. 导出完成后自动调用 `tools/secret_scan.py --target <out-dir>`（含密钥 + 本机绝对路径检查），失败即退出非零；
  4. 自动打印体量报告，校验**总大小 ≤ 200 MB** 且**单文件 ≤ 50 MB**（避免 GitHub 大文件警告）。
- [ ] **Step 3**：跑测试并本地试导出到临时目录验证体积与扫描结果，提交。

### Task 5.3：初始化并发布新仓库 `urban-planning-system`（D10）
> ⚠️ **执行前须由你确认：** 在 GitHub 创建空仓库 `urban-planning-system` 并确认推送地址。

- [ ] **Step 1**：运行导出脚本到独立目录（如 `E:\AI-based-project\urban-planning-system`）：
  ```powershell
  .venv\Scripts\python.exe scripts/package_skeleton.py --student --out-dir E:\AI-based-project\urban-planning-system
  ```
- [ ] **Step 2**：在新目录初始化干净的单一提交历史：
  ```powershell
  Set-Location E:\AI-based-project\urban-planning-system
  git init -b main
  git add .
  git commit -m "feat: initial public student release of UltimateDESIGN (v7.1.0)"
  git tag -a v7.1.0 -m "UltimateDESIGN v7.1.0 Student Handover Release"
  ```
- [ ] **Step 3**：推送到 GitHub `urban-planning-system`（由你确认后执行），建议在 GitHub 仓库设置中勾选 **Template repository**。
- [ ] **Step 4**：确认新仓库 GitHub Actions `ci.yml`（lint + secret_scan + pytest + smoke）**全部绿灯**。

### Task 5.4：编译全离线安装包与可选资料包
- [ ] **Step 1**：先构建最新前端 `cd desktop/frontend; npm run build`，再执行全离线编译：
  ```powershell
  WinPython\python\python.exe tools/build_desktop_release.py --target all
  ```
  预期产出：`release/UltimateDESIGN-Setup-7.1.0-x64.exe`（≤500 MB）+ `release/SHA256SUMS.txt`。
- [ ] **Step 2**：打包可选资料包 `release/UltimateDESIGN-Materials-7.1.0.zip`（含 `docs/planning_materials/`、`docs/regulations/`、`docs/handover/REFERENCES.md`），将其哈希追加至 `SHA256SUMS.txt`。

### Task 5.5：断网 Windows Sandbox 全流程实测
- [ ] 在断网的 Windows Sandbox（或一台未装 Python/Node 的干净 Windows 电脑）里验证：
  1. 双击 `UltimateDESIGN-Setup-7.1.0-x64.exe` 安装到默认 `Program Files`，验证 `%APPDATA%\UltimateDESIGN` 读写隔离正常；
  2. 断网首次启动，计时确认 ≤15 分钟（理想 ≤30 秒冷启动）；
  3. 不填任何 Key，依次打开 3 个工作台，验证长春示范工程 3D 沙盘、预置 AI 诊断/博弈/纲要结果、横幅提示正常；
  4. 从 16 城教学基地任选一城新建工程，手绘地块 + 调高度/FAR，导出 1 张图纸与 1 份报告，确认零长春数据串库；
  5. 联网填入测试 DeepSeek Key，验证设置页连通性测试通过且 AI 实时推演正常。
- [ ] 实测通过后，将安装包、`SHA256SUMS.txt` 与可选资料包上传至 `urban-planning-system` 的 `v7.1.0` Release（大附件可同时备一份网盘链接写入 Release Notes）。

### Task 5.6：真人试用闭环与正式定版
- [ ] 请至少 1 位学弟/学妹在**无人口头指导**的前提下，仅看 `README.md` 和 `GETTING_STARTED.md` 完成安装、浏览示范工程、新建自己的地块。
- [ ] 收集每处卡壳点（文案不清、报错提示晦涩、界面引导缺失），直接在 `urban-planning-system` 与开发仓同步修复，必要时发 `v7.1.1`。
- [ ] 合并 `handover/p5-release` 回 `urban-platform` 的 `main`，打 tag `v7.1.0`。

**P5 验收：** §0 验收清单全部打勾 → **可以正式大规模交给学弟学妹使用！**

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
