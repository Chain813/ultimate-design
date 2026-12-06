[**English**](./README_EN.md) · [**简体中文**](./README.md)

# UltimateDESIGN (`urban-planning-system`)

**Local Native AI-Assisted Urban Design & Micro-Renewal Decision Support Workstation**

[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue?logo=python)](./pyproject.toml)
[![Desktop](https://img.shields.io/badge/Desktop-Electron%20%2B%20React%2019-47848F?logo=electron)](./desktop/)
[![Spatial](https://img.shields.io/badge/Spatial-DuckDB%20%2B%20rustworkx-FFF000?logo=duckdb)](./src/core/spatial_engine_v2.py)
[![License](https://img.shields.io/badge/License-CC%20BY--NC%204.0-orange)](./LICENSE)

UltimateDESIGN structures urban micro-renewal into **17 standardized stages (`00`–`16`)** across **3 core workbenches**, connecting multi-source GIS fusion (`DuckDB Spatial`), full-network space syntax (`rustworkx`), LLM multi-agent stakeholder negotiation with statutory RAG verification, parametric 3D massing (coupled height/FAR & winter-solstice solar checks), ControlNet spatially aligned rendering, and automated A3 atlas / AutoCAD 2000 2.5D DXF / Word report delivery.

It ships with a full **Changchun demonstration site (170.2 ha, 110,289 buildings)**, **16 built-in Chinese university studio city presets**, and an **Offline Demo Mode** that works out of the box with zero API keys.

---

## Quick Start

### 1. For Urban Planning Students (No Coding Required)
1. Download the standalone Windows offline installer `UltimateDESIGN-Setup-7.1.0-x64.exe` from **Releases** (bundles Python 3.13 + offline DuckDB Spatial extension).
2. Install and launch — explore the Changchun demo site immediately in **Offline Demo Mode**.
3. Open **Settings (⚙️)** in the top bar to enter your own DeepSeek API Key (and optional Baidu Map AK or local streetview folder) for live AI inference on your own thesis site.
4. Full guide: [GETTING_STARTED.md](./docs/handover/GETTING_STARTED.md) · [THESIS_GUIDE.md](./docs/handover/THESIS_GUIDE.md).

### 2. For Developers (Source Checkout)
Requires Windows 10/11, Python 3.13 (64-bit), and Node.js 22+ (for frontend builds):

```powershell
git clone https://github.com/Chain813/urban-planning-system.git
cd urban-planning-system
.\scripts\setup_dev.ps1
.\start.bat
```

Run tests:
```powershell
.venv\Scripts\python.exe -m pytest tests -q
```

---

## Documentation Index

- [Getting Started](./docs/handover/GETTING_STARTED.md) · [17-Stage User Guide](./docs/handover/USER_GUIDE.md) · [Thesis Workflow Guide](./docs/handover/THESIS_GUIDE.md) · [Thesis Topics](./docs/handover/THESIS_TOPICS.md)
- [16-City New Site Tutorial](./docs/handover/NEW_SITE_TUTORIAL.md) · [Local Ollama Guide](./docs/handover/OLLAMA_GUIDE.md) · [FAQ & Troubleshooting](./docs/handover/FAQ.md)
- [Data Sources & Licensing](./docs/handover/DATA_SOURCES.md) · [Academic References](./docs/handover/REFERENCES.md)
- [System Architecture](./docs/handover/ARCHITECTURE.md) · [Maintainer Handover SOP](./docs/handover/MAINTAINER_HANDOVER.md)

---

## License

Licensed under **[CC BY-NC 4.0](./LICENSE)** (non-commercial academic and teaching use with attribution). Third-party map/streetview datasets remain subject to their respective upstream terms (see [DATA_SOURCES.md](./docs/handover/DATA_SOURCES.md)).

> **Legacy Streamlit UI**: Frozen in maintenance mode at `scripts/legacy/start_streamlit.bat`. All active development targets the Electron + React 19 + FastAPI desktop workstation.
