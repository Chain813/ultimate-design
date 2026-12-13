[**English**](./README_EN.md) · [**简体中文**](./README.md) · [**Documentation Hub**](./docs/README.md)

# UltimateDESIGN (`urban-planning-system`)

**Local Native Urban Design & Micro-Renewal Decision Support Workstation for Planning Education, Research, and Practice**

[![Version](https://img.shields.io/badge/Version-v7.3.0-0071E3)](./CHANGELOG.md)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue?logo=python)](./pyproject.toml)
[![Desktop](https://img.shields.io/badge/Desktop-Electron%2035%20%2B%20React%2019-47848F?logo=electron)](./desktop/)
[![Spatial Engine](https://img.shields.io/badge/Spatial-DuckDB%20Spatial%20%2B%20rustworkx-F59E0B)](./src/core/spatial_engine_v2.py)
[![License](https://img.shields.io/badge/License-CC%20BY--NC%204.0-orange)](./LICENSE)

**UltimateDESIGN** organizes urban micro-renewal into **6 progressive design studios** plus a **Project Overview** and **Secondary-Monitor Presentation Cockpit** (covering **17 standardized planning stages `00`–`16`**) over a persistent WebGL2 3D urban canvas:

- **01 Site & GIS Intake** (`00`–`03`): 16 built-in Chinese university studio city presets, **China 34-Province GIS Data Center** with **B2+ Three-Domain 3D OSM Mask Fusion**, **Remote-Sensing 3D Building Footprint & Height Extraction Suite** (GlobalBuildingAtlas 2025 HTTP Range + Local 62-City archive + SegFormer/MBI/Shadow with pure-std Rust kernel `rs_building_kernel.dll`), GeoJSON/SHP/DXF ingestion, 16-category asset audit, MarkItDown policy extraction, and BYOK Baidu / local streetview inspection.
- **02 Spatial Diagnosis** (`04`–`05`): Millisecond `DuckDB Spatial` fusion (110,289 buildings in the Changchun demo site), **C2 O(N)-RAM** full-network Space Syntax (`R400m`/`R800m`/`Rn` Integration & Brandes `Choice` with custom scope & buffer), AHP-MPI priority targeting, and 0ms parametric 3D massing (coupled height/FAR & GB 50180 winter-solstice solar spacing).
- **03 Stakeholder Consensus** (`06`–`07`): Vision & international benchmarking, 3-round SSE multi-agent negotiation (government / residents / developers) anchored to a read-only statutory RAG knowledge base, and issue-goal-strategy matrices.
- **04 Spatial Masterplan** (`08`–`09`): Persistent 3D skyline sandbox, real-time GB 50137 land-use balance accounting, and four urban systems planning (mobility, public space, built form, landscape).
- **05 Conversational AI Visual Studio** (`15`, `10`): Web-chat style architectural rendering anchored to your 3D GIS white-model view, drag-and-drop / `Ctrl+V` up to 4 reference images, GPU-free **Google Gemini / UrbanDraw** 1K/2K cloud rendering, local Stable Diffusion ControlNet, iterative multi-turn refinement, and 1-click before/after swipe comparison.
- **06 Statutory Guidelines & Engineering Delivery** (`11`–`13`, `16`): Phasing Gantt schedules, 9-chapter statutory design guidelines, automated A3 presentation atlases, **AutoCAD 2000 2.5D DXF** (with group code `39` building extrusion heights for CAD / SketchUp / Rhino), full Word reports, and public hearing simulations.
- **Standalone Nano Banana Studio (`Ctrl+7`)**: Dedicated bottom-sidebar creative workbench supporting **Nano Banana 3** (1K–8K, hard mask inpaint, RGBA transparent cutout, 2K–8K upscale, layered SVG, layer decomposition, search grounding), **Gemini Omni 1.2 Flash** video generation (360p–4K, 3–15s), and real-time Chinese-to-English prompt translation (`gemini-4-hydrogen` LOW thinking with `gemini-3.5-flash-lite` fallback, zero preset templates).
- **Native Desktop Craftsmanship (`v7.3.0+`)**: 6-page 2K / 120 fps architectural portal intro (`DesertRingIntro`), 1-minute live interactive spotlight tour (`F1` Guide Hub), global Command Palette (`Ctrl+K`), Offline Demo Mode (zero API keys required), local **Ollama** intranet support, and automatic **lightweight delta Hot-Updates** (~2–6 MB ZIP patches with SHA-256 verification and crash-loop auto-rollback).

> **Honest Maturity Notice**: Core GIS fusion, space syntax, multi-city workspaces, and Offline Demo Mode are stable for education and planning assistance; offline LLM/image fallbacks, cross-city custom atlas sheets, conceptual DXF delivery, and non-Windows builds are still evolving. See **[Feature Status, Known Limitations & Roadmap](./docs/ROADMAP_AND_STATUS.md)** before production adoption.

---

## Quick Start by Role

### 🎓 Planning Students & Thesis Authors (Zero Coding, 10-Minute Setup)
1. Download the standalone Windows offline installer `UltimateDESIGN-Setup-7.3.0-x64.exe` from [**Releases**](https://github.com/Chain813/urban-planning-system/releases) (bundles Python 3.13 + offline DuckDB Spatial extension).
2. Install and launch — browse the 6-page intro, run the 1-minute live tour (`F1`), and explore the Changchun demonstration project immediately in **Offline Demo Mode**.
3. Press `Ctrl + ,` to open **Settings** and configure your own LLM key (DeepSeek / Qwen / OpenAI-compatible / local Ollama) and optional image gateway (UrbanDraw / Google Gemini / local SD WebUI).
4. Start reading: [Getting Started](./docs/handover/GETTING_STARTED.md) · [AI Visual Studio Guide](./docs/handover/AIGC_STUDIO_GUIDE.md) · [Thesis Workflow Guide](./docs/handover/THESIS_GUIDE.md).

### 🏛️ Urban Planning Practitioners & Design Institutes
- Run all core GIS analytics, Space Syntax, land-use balancing, DXF/A3/Word exports, and **Ollama** local LLM inference completely offline inside intranet environments.
- Export 2.5D DXF (`group code 39` extrusion thickness) directly into AutoCAD, SketchUp, and Rhino, and drive client/committee presentations via `Ctrl + Shift + D` secondary-monitor cockpit mode.
- Read the practitioner track: [Practitioner Workflow Guide](./docs/practitioner/PRACTITIONER_GUIDE.md) · [Production GIS/CAD Data Preparation](./docs/practitioner/DATA_PREPARATION_WORKFLOW.md) · [Statutory Deliverables & CAD/Rhino Standards](./docs/practitioner/DELIVERABLES_STANDARDS.md).

### 💻 Developers & Maintainers
Requires Windows 10/11, Python 3.13 (64-bit), and Node.js 24+ with `pnpm 11` (for frontend builds):

```powershell
git clone https://github.com/Chain813/urban-planning-system.git
cd urban-planning-system
.\scripts\setup_dev.ps1
.\start.bat
```

Verification commands:
```powershell
.venv\Scripts\python.exe -m pytest tests -q
pnpm --dir desktop/frontend exec tsc -b
node --experimental-strip-types --test desktop/frontend/tests/*.test.ts
node --test desktop/frontend/tests/*.test.mjs desktop/frontend/src/features/delivery/*.test.mjs
python scripts/check_docs_links.py
python tools/secret_scan.py --strict-handover
```

---

## Documentation Index

See the complete bilingual-friendly map in [**docs/README.md**](./docs/README.md):

- **Core Guides**: [Getting Started](./docs/handover/GETTING_STARTED.md) · [6-Studio & 17-Stage Manual](./docs/handover/USER_GUIDE.md) · [16-City New Site Tutorial](./docs/handover/NEW_SITE_TUTORIAL.md) · [Conversational AI Visual Studio Guide](./docs/handover/AIGC_STUDIO_GUIDE.md) · [Local Ollama Guide](./docs/handover/OLLAMA_GUIDE.md) · [FAQ](./docs/handover/FAQ.md)
- **Education & Thesis**: [Thesis Guide](./docs/handover/THESIS_GUIDE.md) · [8 Research & Thesis Topics](./docs/handover/THESIS_TOPICS.md) · [Academic References](./docs/handover/REFERENCES.md)
- **Practitioner Track**: [Practitioner Guide](./docs/practitioner/PRACTITIONER_GUIDE.md) · [GIS/CAD Data Preparation](./docs/practitioner/DATA_PREPARATION_WORKFLOW.md) · [Deliverables & CAD/Rhino Standards](./docs/practitioner/DELIVERABLES_STANDARDS.md)
- **Architecture & Operations**: [Status & Roadmap](./docs/ROADMAP_AND_STATUS.md) · [System Architecture](./docs/handover/ARCHITECTURE.md) · [Workflow Reference](./docs/WORKFLOW.md) · [Mermaid Diagrams](./docs/workflow_diagrams.md) · [Glossary](./docs/GLOSSARY.md) · [Maintainer & Hot-Update Release SOP](./docs/handover/MAINTAINER_HANDOVER.md) · [Data Sources & Licensing](./docs/handover/DATA_SOURCES.md) · [Security Policy](./SECURITY.md)

---

## License & Citation

Licensed under **[CC BY-NC 4.0](./LICENSE)** (non-commercial academic, educational, and research use with attribution). Third-party map/streetview datasets remain governed by their upstream licenses (see [DATA_SOURCES.md](./docs/handover/DATA_SOURCES.md)).

> **Legacy Streamlit UI**: Frozen in maintenance mode at `scripts/legacy/start_streamlit.bat`. All active development targets the Electron 35 + React 19 + FastAPI desktop workstation.
