# 维护与发版交接手册 (Maintainer Handover SOP)

> 本文面向接手 `urban-planning-system` 后续维护、升级与发版的学弟/学妹或课题组管理员。

---

## 1. 双仓库模型说明

| 仓库 | 定位 | 历史状态 |
|---|---|---|
| `urban-platform`（原作者私有/开发仓） | 保留完整历史（含实验分支归档标签 `archive/codex-dynamic-key-plots-gis` 与 `v7.0-baseline`）与全部本地大数据 | 完整开发历史 |
| **`urban-planning-system`（面向学弟学妹的公开/教学仓）** | 干净单提交起点、体量 ~140 MB、单文件 ≤ 33 MB、零个人隐私与版权 PDF | 干净发布历史 |

日常对外发放源码、收集 Issue、挂载安装包 Release，均以 **`urban-planning-system`** 为唯一入口。

---

## 2. 版本号同步清单（每次发版必做）

本项目设有自动化测试 `tests/unit/test_version_consistency.py` 强制校验版本一致。升级版本号（例如 `7.1.0` → `7.2.0`）时，需同步修改以下 **4 处**：

1. `src/__version__.py`（`__version__ = "7.2.0"` — 后端 FastAPI、`/health`、`build_desktop_release.py` 自动从此处读取）
2. `pyproject.toml`（`version = "7.2.0"`）
3. `desktop/electron/package.json`（`"version": "7.2.0"` — Electron `app.getVersion()` 自动读取）
4. `desktop/frontend/package.json`（`"version": "7.2.0"`）

同步后运行校验：
```powershell
.venv\Scripts\python.exe -m pytest tests/unit/test_version_consistency.py -v -n 0
```

---

## 3. 完整发版 SOP（从代码定稿到 Release 上线）

### 步骤 1：本地全量质量闸门
```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe tools/secret_scan.py --strict-handover
.venv\Scripts\python.exe scripts/check_docs_links.py
.venv\Scripts\python.exe -m pytest tests -q
Push-Location desktop\frontend; npx --no-install tsc -b; npx --no-install vite build; Pop-Location
```

### 步骤 2：导出干净学生仓库快照（如从开发仓同步）
```powershell
.venv\Scripts\python.exe scripts/package_skeleton.py --student --out-dir E:\AI-based-project\urban-planning-system
```
脚本会自动执行：白名单拷贝 → 严格密钥与隐私路径扫描（`--strict-handover`）→ 体量门禁校验（总大小 ≤ 200 MB、单文件 ≤ 50 MB）。

### 步骤 3：编译全离线 Windows NSIS 安装包
```powershell
WinPython\python\python.exe tools/build_desktop_release.py --target all
```
（若本地便携 Python 3.13 运行时未变动，可加 `--skip-runtime-sync` 提速。）
预期产物位于 `release/`：
- `UltimateDESIGN-Setup-<version>-x64.exe`（≤ 500 MB）
- `UltimateDESIGN-Setup-<version>-x64.exe.blockmap`
- `SHA256SUMS.txt`

### 步骤 4：断网 Windows Sandbox 实测（严禁跳过）
在未装 Python/Node 且断开网络的 Windows Sandbox 中验证：
1. 安装至默认 `C:\Program Files\UltimateDESIGN` 无报错；
2. 断网首次启动进入长春示范工程，顶部显示「离线演示模式」横幅；
3. 浏览 3 个工作台、导出 1 份 DXF 与 1 份 Word 报告；
4. 新建一个非长春城市（如南京老门东），确认零长春数据串库。

### 步骤 5：推送 Tag 与 GitHub Release
- `.github/workflows/ci.yml` 在每次 Push / PR 上运行 Python 3.13 的 `lint` + `secret_scan` + `test` + `smoke`。
- `.github/workflows/release.yml` 仅在推送 `v*` 标签或手动 `workflow_dispatch` 时触发，日常推送绝不自动发版。
- 发布 Release 时建议附带 3 件资产：`UltimateDESIGN-Setup-<version>-x64.exe`、`SHA256SUMS.txt`、可选规划资料包 `UltimateDESIGN-Materials-<version>.zip`（含 `planning_materials` + `regulations` + `REFERENCES.md`）。

---

## 4. 已知技术债与后续演进方向（P6 / P7）

| 优先级 | 事项 | 现状说明 | 建议做法 |
|---|---|---|---|
| **中** | **解耦后端对 Streamlit 页面的 3 处引用（P6）** | `delivery_skills.py` 导入了 `stage12_guideline/page.py`（`GUIDELINE_SECTIONS`）与 `stage16_skills/page.py`（2 个纯函数）；`detail_aigc.py` 导入了 `stage15_aigc/page.py`（4 个栅格渲染函数）；`main.py` 保留 6 行压制 Streamlit 日志补丁 | 将这 3 处纯逻辑下沉至独立 `.py` 模块并加子进程测试断言 `streamlit not in sys.modules`，此后即可彻底移除 Streamlit 依赖并大幅缩减安装包体积 |
| **中** | **核心大文件拆分** | `src/core/spatial_engine_v2.py`（~3200 行）、`src/data/data_categories.py`（~1480 行）、`desktop/backend/routers/{delivery_skills,strategy_plan,detail_aigc}.py`（~1000 行）体量偏大 | 未来新增功能时优先拆分为职责单一的子模块，避免继续往大文件堆叠 |
| **低** | **本地 Ollama 零费用推理引导** | `config/config.yaml` 与设置页已预留 `ollama_url` 选项 | 可补充一篇本地 Ollama 部署教程，方便有独显的同学零费用跑本地大模型 |
| **低** | **旧版 A3 多版式引擎参考** | 原开发仓保留了归档标签 `archive/codex-dynamic-key-plots-gis`（含 `src/engines/drawing_layout_engine.py`） | 如未来希望在 Stage 13 增加 A3 多版式自动拼版，可直接从该归档标签提取参考 |

---

## 5. 依赖更新说明

- 修改 `pyproject.toml` 后，在全量测试通过的 Python 3.13 环境中重新生成 `requirements.lock.txt`（参考 `git log -p -n 1 b593ee8` 中的依赖树解析脚本）。
- 若升级 `duckdb` 主版本，须重新下载对应版本的 `spatial.duckdb_extension` 再编译离线安装包。
