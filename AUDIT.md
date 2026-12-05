# UltimateDESIGN 项目审计报告（交接前梳理 · 第 1 步）

> 审计日期：2026-12-05　｜　范围：只读扫描，未修改任何已有文件
> 目标：把项目整理成"学弟学妹装好就能做课程设计 / 毕设"的版本
> 已确认方向：① 以**使用**为主 ② **Electron 桌面端为主线**，Streamlit 降为维护模式

---

## 0. 一页结论

| 维度 | 评级 | 一句话 |
|---|---|---|
| 功能完整度 | 🟢 好 | 17 阶段 / 3 工作台 / 示范工程齐全，测试 361 项全绿 |
| 密钥与隐私 | 🟡 基本安全，有 3 个隐患 | 已跟踪文件里未扫到密钥；但需要为交接准备"干净包"（见 §3） |
| 仓库体量 | 🔴 严重 | 磁盘约 **19 GB**，`.git` 847 MB，无法直接拷给别人 |
| 入口与环境 | 🔴 混乱 | 3 个 `.bat` + 1 个 `.lnk` + 2 个 Python 入口；本地 `.venv` 已损坏；Python 版本 3.12 / 3.13 / 3.14 并存 |
| 文档 | 🟡 偏宣传 | README 438 行偏特性展示，缺"十分钟跑起来"；`docs/` 被 `.gitignore` 忽略但又有 11 个文件被跟踪 |
| 代码结构 | 🟡 可用但有技术债 | 多个 1000+ 行的大文件；`tools/` 与 `scripts/` 职责重叠；双前端并存 |

**最优先要做的三件事：**
1. 做一份"干净的学生发行版"（不含 `.env`、个人配置、你的论文素材、构建产物）。
2. 统一为一个入口、一个 Python 版本、一条安装路径。
3. 重写 README + 新增 `GETTING_STARTED.md`，面向"使用者"而不是"评审者"。

---

## 1. 仓库体量（磁盘占用）

| 目录 | 大小 | 是否进 git | 性质 | 建议 |
|---|---:|---|---|---|
| `data/` | 7.3 GB | 部分（32 个文件） | 数据 | 拆分：最小示例数据随仓库，完整数据走网盘/Release |
| `static/` | 3.8 GB | 部分（约 70 个文件） | 图片/导出物 | 只保留 README 与示例必需的图，其余视为产物 |
| `desktop/` | 2.3 GB | 39 个文件 | 源码 + `node_modules`(≈780 MB) + 内置工作区 | `node_modules` 不应分发；检查 `bundled/` 是否重复拷贝了数据 |
| `release/` | 2.2 GB | 否 | 构建产物（安装包 448 MB + `win-unpacked`） | 不进源码包；安装包放 GitHub Release / 网盘 |
| `WinPython/` | 1.8 GB | 否 | 便携 Python | 与 `.bat` 强绑定，见 §4 |
| `dist/` | 1.2 GB | 否 | 旧版便携包（`python_embed` 等） | 与 `release/` 重复，建议淘汰 |
| `.runtime-packages/` | 750 MB | 否 | 第三方包副本 | 用途不明，需确认是否仍被引用 |
| `.worktrees/` | 390 MB | 否 | 2 个 codex 分支的 worktree | 合并或删除 |
| `docs/` | 375 MB | 11 个文件 | 其中 `essays/` 238 MB、`planning_materials/` 116 MB | 见 §3，属于个人素材 |
| `tools/` | 55 MB | 105 个文件 | 脚本集合 | 见 §5 |
| `.git` | **847 MB** | — | 历史膨胀 | 说明曾提交过大文件；建议为学生发行版**重建干净历史**或只发源码快照 |

> 已跟踪文件中最大的是 `static/building_shadows.geojson`（37.9 MB）、`data/gis/Building_Footprints.geojson` 与 `static/buildings.geojson`（各 32.9 MB，**内容相同，重复存了两份**）、`static/water.geojson`（16.7 MB）。

---

## 2. 测试与基线

- 用全局 Python 3.14.2 运行（排除 `tests/desktop`）：**361 passed / 31 s**。
- README 宣称 **385** 项；差额应是 `tests/desktop`（含尚未提交的 `test_student_custom_massing.py`），本次**未运行**，需要在下一步单独验证，并把 README 数字改成实际值。
- **本地 `.venv` 已损坏**：`pip` 无法导入，且没装 `pytest`。当前能跑通测试靠的是全局 Python。
- 当前工作区有 **18 个已修改文件 + 1 个未跟踪测试文件**未提交。动手整理前应先提交并打 tag（建议 `v7.0-baseline`）。

---

## 3. 密钥、隐私与分发风险

### ✅ 已核实安全
- 已跟踪文件中**未发现** `sk-…`、`AIza…`、`AKIA…` 形式的密钥，也未发现硬编码的 API Key 赋值。
- 已跟踪文件中**没有** `.env`、`config/author.json`、`config/project.yaml`、`student_info.json`。
- 项目已带 `tools/secret_scan.py` 与对应单测，可作为发布前闸门。

### ⚠️ 隐患
| # | 问题 | 风险 | 建议 |
|---|---|---|---|
| 1 | 本地存在 `.env`、`config/author.json`（含姓名与学号）、`config/project.yaml` | 直接压缩整个文件夹交接会**泄露 API Key 与个人信息** | 只通过 Git 或"发行版打包脚本"交接；为这两个 config 补 `*.example` 模板 |
| 2 | `docs/essays/`（238 MB）、`docs/planning_materials/`、`docs/regulations/` 在本地 | 含个人论文素材和第三方资料，可能有版权问题 | 明确哪些可共享；放进 `.gitignore` 并从发行版剔除 |
| 3 | `.gitignore` 同时写了 `docs/` 与 `*.parquet`，但仓库跟踪了 11 个 `docs/*.md`，README 又说安装包内置预烘焙 GeoParquet | 规则与事实自相矛盾，学生拉代码后文档缺失、缓存缺失 | 改为白名单：只忽略 `docs/essays`、`docs/planning_materials` 等子目录 |
| 4 | `.claude/`、`.gemini/`、`.codegraph/`、`.superpowers/`、`.idea/` 等个人 AI 工具痕迹 | 无害但暴露工作方式，且造成噪声 | 保持忽略，不进发行版 |
| 5 | `.env.example` 是 UTF-8，但在 Windows 默认编码下读出乱码；`.bat` 编码也不统一（`启动_UltimateDESIGN.bat` 为 GBK，其余为 UTF-8） | 学生双击可能出现乱码或闪退 | 统一 UTF-8 并加 `chcp 65001` |

---

## 4. 入口、环境与依赖

### 4.1 入口现状
| 入口 | 作用 | 依赖 |
|---|---|---|
| `启动_UltimateDESIGN.bat` | Streamlit 模式 | 要求仓库内有 `WinPython/` |
| `启动_UltimateDESIGN_Desktop.bat` | Electron 桌面模式 | 要求仓库内有 `WinPython/` |
| `安装向导_UltimateDESIGN.bat` | 创建桌面快捷方式 | 需要管理员权限 |
| `UltimateDESIGN.lnk` | 快捷方式 | 带本机绝对路径，换电脑即失效 |
| `run_desktop.py` / `app.py` | 代码入口 | 全局或 WinPython 的 Python |
| `release/UltimateDESIGN-Setup-7.0.0-x64.exe` | 离线安装包 | 内置 Python 3.13 |

**问题：** 新人面对 6 种启动方式，无从选择；其中 `.bat` 依赖 1.8 GB 的 `WinPython/`，而它不在 git 里，学生拉代码后会直接报"未找到便携式 Python"。

### 4.2 Python 版本不一致
- `requirements.txt` 注明验证于 **3.14.2**
- `pyproject.toml` 要求 **≥3.12**，README 写 **3.12+**
- `dist/` 内置 **3.12.3**，安装包内置 **3.13**
- 本机全局为 **3.14.2**

→ 需要选定一个版本（建议 **3.12**，生态兼容最稳），并在 CI、安装包、文档中统一。

### 4.3 依赖清单三处不同步
- `requirements.txt`、`requirements_gis.txt`、`pyproject.toml` 三份内容不同。
- `requirements.txt` 含 `torch/transformers`（重依赖，多数学生用不到），`pyproject.toml` 把它们放在 `gpu` 可选组，两边相反。
- `pyproject.toml` 的 `version = "2.1.0"` 与 README / Electron 的 **7.0.0** 不一致。
- `pyproject.toml` 的关键词仍是 `streamlit`，与"Electron 为主线"的定位不符。

### 4.4 推荐方案
- 以 `pyproject.toml` 作为唯一依赖来源，`requirements*.txt` 由它导出；
- 提供一个 `scripts/setup.ps1`：检测 Python → 建 venv → 装依赖 → 复制 `*.example` → 自检；
- 学生只需关心两件事：**装安装包**，或 **`setup` 后运行 `start`**。

---

## 5. 代码结构与技术债

### 5.1 目录职责
```
app.py / pages/            Streamlit 旧入口（3 个页面）          → 维护模式
src/                       核心逻辑（约 400 个 py）
  ├─ core/ (spatial_engine_v2.py 2905 行)  DuckDB+rustworkx 空间引擎
  ├─ engines/ (29)         LLM / SD / 制图 / 文档合成
  ├─ stages/  (32)         各阶段页面（Streamlit 页面逻辑）
  ├─ workflow/ (8)         流程编排
  ├─ ui/ (14)  utils/ (13)  config/ (7)  data/ (2)
desktop/
  ├─ backend/              FastAPI，7 个路由（diagnosis、strategy_plan、detail_aigc、delivery_skills、site_assets、copilot、system）
  ├─ frontend/             React 19 + MapLibre + Deck.GL + zustand
  └─ electron/             Electron 打包
tools/ (345 文件)          drawings/(157 个出图脚本) + 49 个顶层脚本 + archive/ + realesrgan 二进制
scripts/ (52 文件)         数据抓取 / 转换 / 打包脚本
tests/ (472 文件)          unit / integration / desktop / config
```

### 5.2 发现的问题
1. **`src/stages/*/page.py` 是 Streamlit 页面**。既然以 Electron 为主线，这 32 个文件里哪些逻辑仍被 FastAPI 复用，哪些只服务 Streamlit，需要逐个判定，否则不敢删也不敢改。
2. **大文件集中**：`spatial_engine_v2.py` 2905 行、`data_categories.py` 1484 行、`draw_scope_map.py` 1368 行、`site_ingestion_panel.py` 1243 行；后端路由 `delivery_skills.py` / `strategy_plan.py` / `detail_aigc.py` 都在 950–1060 行。这些就是学弟学妹最难读懂的地方。
3. **`tools/` 与 `scripts/` 职责重叠**：二者都有数据抓取、出图、打包脚本。`tools/` 顶层 49 个脚本没有分类，`tools/drawings/` 有 157 个 `dr_xxx.py`（疑似按图纸编号的一次性脚本）。
4. **`tools/archive/` 部分被 `.gitignore` 排除，却又白名单了 `local_draft_loader.py`**，说明有归档代码仍被主程序引用，属于"伪归档"，需要迁回 `src/`。
5. **重复数据**：`Building_Footprints.geojson` 与 `static/buildings.geojson` 同为 32.9 MB。
6. **残留的分支和 worktree**：`codex/*` 4 个分支，其中 2 个还挂着 worktree，不清楚是否已合并。
7. **`CHANGELOG.md` 106 KB**，几乎等同于开发日记；学生无法从中获取"当前能做什么"。
8. **`update_readme.py`**（根目录）：自动改 README 的脚本，容易让 README 变成不可控的生成物。
9. **项目名不一致**：`urban-platform`（目录）、`UltimateDESIGN`（产品名）、`ultimatedesign`（包名）、`Chain813`（作者）。

---

## 6. 面向"使用者"的缺口

学生拿到项目后，最先会遇到的问题（目前文档都没有回答）：

- 我需要装什么？要不要显卡？没有 DeepSeek Key 能不能用？哪些功能会降级？
- 示范工程（长春）和"我自己的地块"怎么切换？16 城教学基地数据在哪？
- 17 个阶段我必须按顺序做吗？毕设最少要完成哪几个？
- 导出的图纸 / 报告在哪里？怎么放进毕设成果？
- 出错了看哪个日志？常见报错有哪些？
- 项目许可是 "Academic"，**引用与署名要求**是什么？数据来源（百度地图、OSM 等）有无使用限制？

---

## 7. 整理路线图（建议顺序）

| 阶段 | 内容 | 产出 | 风险 |
|---|---|---|---|
| **P0 基线** | 提交 18 个改动 → 打 tag → 跑全量测试（含 `tests/desktop`） | `v7.0-baseline` | 低 |
| **P1 清理** | 删除 `dist/`、旧 worktree、缓存目录；合并重复 geojson；处理 `.venv` | 体积降到数 GB 内 | 中：删除前逐项确认 |
| **P2 统一入口** | 选定 Python 3.12；`pyproject.toml` 作为唯一依赖源；写 `scripts/setup.ps1` 与 `start.ps1`；`.bat` 只保留一个 | 单一入口 | 中 |
| **P3 发行版** | 编写 `scripts/make_student_release.py`：白名单拷贝 + 密钥扫描 + 体积报告；数据拆为"最小示例包 + 完整包" | 可直接发给学弟学妹的 zip | 低 |
| **P4 文档** | 精简 README（≤150 行）；新增 `GETTING_STARTED`、`ARCHITECTURE`（阶段 ↔ 代码对照）、`TEACHING_GUIDE`（毕设用法）、`FAQ`；`CHANGELOG` 拆出历史归档 | 文档集 | 低 |
| **P5 代码瘦身** | 判定 Streamlit 与 FastAPI 的共用逻辑；把共享部分下沉到 `src/`；拆分 3–4 个最大文件；归并 `tools/` 与 `scripts/` | 更易读的结构 | 高，需靠测试保护 |
| **P6 毕设增强** | 换城市向导打磨、成果模板（图册 + 报告）、从零复现示范工程教程、扩展点示例 | 面向毕设的特性 | 视需求 |

> 建议先完成 **P0 → P4**（不动核心逻辑，风险低、收益最大），再决定是否做 P5/P6。

---

## 8. 需要你拍板的事项

1. **示范数据能否公开？** 长春 11 万栋建筑、街景、百度 POI 等是否允许给学弟学妹？是否需要脱敏或换成公开数据（如 OSM）？
2. **`docs/essays`、`planning_materials`** 是你的个人论文素材，是否随项目交接？
3. **LLM 方案**：目前依赖 DeepSeek Key。学生各自申请，还是由课题组提供统一额度？没有 Key 时是否需要"离线演示模式"？
4. **Python 版本** 统一到 3.12 是否可接受？（需确认当前 Python 3.14 下才有的特性未被使用）
5. **许可与署名**：`Academic` 许可的具体条款是否需要写成 `LICENSE` 文件？
6. **Streamlit 模式**：是"冻结维护"还是在 P5 中直接移除？

---

## 附录 A：本次检查方式

- 目录体量：`Get-ChildItem -Recurse` 统计文件数与大小。
- git 状态：`git ls-files`、`git status`、`git worktree list`、`git branch -a`。
- 密钥扫描：`git grep` 查找常见密钥格式与硬编码赋值（仅输出文件名，未打印任何密钥内容）。
- 测试：`python -m pytest tests --ignore=tests/desktop -n auto`。
- **未做**：`tests/desktop` 与前端 `tsc` / `vite build` 的验证；未检查 `desktop/electron/bundled/` 的具体内容；未检查 `.runtime-packages` 是否被引用。这些放在 P0/P1 补做。
