[**English**](./README_EN.md) · [**简体中文**](./README.md)

# UltimateDESIGN (`urban-planning-system`)

**面向城乡规划课程设计与毕业设计的本地原生城市设计决策支持工作站**

[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue?logo=python)](./pyproject.toml)
[![Desktop](https://img.shields.io/badge/Desktop-Electron%20%2B%20React%2019-47848F?logo=electron)](./desktop/)
[![Spatial](https://img.shields.io/badge/Spatial-DuckDB%20%2B%20rustworkx-FFF000?logo=duckdb)](./src/core/spatial_engine_v2.py)
[![License](https://img.shields.io/badge/License-CC%20BY--NC%204.0-orange)](./LICENSE)

UltimateDESIGN 将城市更新与城市设计拆解为 **17 个标准化阶段（`00`–`16`）** 与 **3 大核心工作台**，打通「多源 GIS 空间融合 → 全路网空间句法与 AHP-MPI 诊断 → 三主体博弈推演 → 参数化 3D 控规体块与 AIGC 意向生形 → A3 图册 / AutoCAD DXF / Word 说明书交付」全链路。软件自带**长春伪满皇宫周边 170.2 公顷完整示范工程**与 **16 个全国高校高频教学更新基地预设**，**无需填写任何 API Key 即可开启离线演示模式**。

| 3D 数字孪生沙盘 | 空间诊断与句法分析 | 多主体博弈推演 |
| :---: | :---: | :---: |
| ![3D 沙盘](./static/03_digital_twin.png) | ![空间诊断](./static/04_urban_diagnosis.png) | ![博弈推演](./static/06_llm_consultation_v2.png) |

---

## 快速开始（请按身份二选一）

### 🎓 我是课程设计 / 毕业设计使用者（推荐，零代码、15 分钟上手）

1. 前往本仓库 **Releases** 页面下载全离线 Windows 安装包 `UltimateDESIGN-Setup-7.1.0-x64.exe`（内置 Python 3.13 与 DuckDB 离线空间扩展，无需安装任何编程环境）。
2. 双击安装后启动软件，**无需配置任何 API Key** 即可在「离线演示模式」下完整浏览长春示范工程的 3 大工作台。
3. 如需针对自己的毕业设计地块开展实时 AI 推演，点击顶部右上角 **设置（⚙️）** 填入自己申请的 DeepSeek API Key（可选填入百度地图 AK 抓取街景或直接挂载本地街景目录）。
4. 完整图文步骤见 👉 **[快速上手指南 (GETTING_STARTED.md)](./docs/handover/GETTING_STARTED.md)** 与 **[毕业设计使用指南 (THESIS_GUIDE.md)](./docs/handover/THESIS_GUIDE.md)**。

### 💻 我是源码开发者 / 二次开发课题组同学

> 需要 Windows 10/11、Python 3.13（64-bit）与 Node.js 22+（仅修改前端时需要）。

```powershell
git clone https://github.com/Chain813/urban-planning-system.git
cd urban-planning-system
.\scripts\setup_dev.ps1
.\start.bat
```

- 依赖以 [pyproject.toml](./pyproject.toml) 为唯一来源，精确锁定版本见 [requirements.lock.txt](./requirements.lock.txt)。
- 运行自动化测试：`.venv\Scripts\python.exe -m pytest tests -q`
- 代码架构与扩展指南见 👉 **[系统架构说明 (ARCHITECTURE.md)](./docs/handover/ARCHITECTURE.md)**。

---

## 核心能力一览

| 工作台 | 覆盖阶段 | 核心功能 |
|---|---|---|
| **工作台 01 · 全息空间诊断与数据沙盘** | `00`–`05`, `14` | 16 城教学基地独立建库（零串库）、GeoJSON/OSM 接入、DuckDB Spatial 11 万栋建筑毫秒融合、`rustworkx` 全路网空间句法、AHP-MPI 评估、3D 参数化控规体块（高度/FAR 双向耦合与大寒日照）、`sc-datav` 副屏大屏 |
| **工作台 02 · 多主体博弈与空间 AIGC 工坊** | `06`–`08`, `10`, `15` | 更新目标定位、居民/开发商/规划师三轮博弈 + 本地 RAG 法规校验、用地平衡沙盘、重点地段 Before/After 对比、GIS 骨架 ControlNet 空间对齐生图 |
| **工作台 03 · 数字图则与工程交付枢纽** | `09`, `11`–`13`, `16` | 四大专项规划、留改拆实施时序、9 章节法定城市设计导则、A3 图册拼装、AutoCAD 2000 2.5D DXF（含组码 `39` 建筑高度）与 Word 全本报告导出 |

---

## 文档导航

| 文档 | 适合谁看 | 说明 |
|---|---|---|
| [快速上手指南](./docs/handover/GETTING_STARTED.md) | 所有使用者 | 安装包安装、演示模式导览、DeepSeek Key 与百度 AK 申请图文指引 |
| [工作台与 17 阶段手册](./docs/handover/USER_GUIDE.md) | 使用者 | 每个阶段的输入、产出、是否必做、无 Key 离线表现 |
| [毕业设计实战指南](./docs/handover/THESIS_GUIDE.md) | 毕设同学 | 毕设章程映射、3 天最小完成路径、成果骨架生成与排版建议 |
| [毕设与科研延伸选题清单](./docs/handover/THESIS_TOPICS.md) | 毕设/科研 | 8 个可直接依托本平台展开的本科/硕士论文与课程选题 |
| [16 城新地块建库教程](./docs/handover/NEW_SITE_TUTORIAL.md) | 使用者 | 切换自己的城市地块、地图手绘建块、高度与 FAR 耦合推演 |
| [本地 Ollama 零费用推理指南](./docs/handover/OLLAMA_GUIDE.md) | 有独显/隐私需求 | 无需 API Key，用本机 `qwen2.5` / `deepseek-r1` 离线运行 AI 推演 |
| [常见问题与排错 (FAQ)](./docs/handover/FAQ.md) | 所有人 | 杀毒误报、日志位置、端口占用、DuckDB 扩展与 API 报错排查 |
| [数据来源与合规说明](./docs/handover/DATA_SOURCES.md) | 所有人 | 每份数据的来源、坐标系、分发范围与第三方版权条款 |
| [参考文献清单](./docs/handover/REFERENCES.md) | 毕设同学 | 20 篇相关学术论文题名、作者与检索出处（供自行合规下载） |
| [系统架构与二次开发](./docs/handover/ARCHITECTURE.md) | 开发者 | 模块结构、17 阶段代码对照表、`stage_bus` 数据流与扩展点 |
| [维护与发版交接手册](./docs/handover/MAINTAINER_HANDOVER.md) | 下任维护者 | 发版 SOP、版本同步、CI、离线安装包编译与技术债清单 |
| [变更日志](./CHANGELOG.md) | 所有人 | v7.0+ 近期更新（历史归档见 [CHANGELOG_ARCHIVE.md](./docs/history/CHANGELOG_ARCHIVE.md)） |

---

## 学术引用与许可

- 本项目采用 **[CC BY-NC 4.0](./LICENSE)** 许可协议（允许高校课程设计、毕业设计与非商业学术使用，须署名，禁止商用）。
- **GB/T 7714 建议引用格式**：
  > Chain813. UltimateDESIGN (`urban-planning-system`): 基于多源空间计算与大模型的城市微更新设计决策支持平台 [CP/OL]. (2026). GitHub.

> **旧版入口说明**：原 Streamlit 网页模式已进入冻结维护状态，归档于 `scripts/legacy/start_streamlit.bat`，日常使用与二次开发请统一采用 Electron 桌面工作站主线。
