# UltimateDESIGN

[![License: CC BY-NC 4.0 + No Claude (MITNC-1.0)](https://img.shields.io/badge/License-CC_BY--NC_4.0_%2B_No_Claude_%28MITNC--1.0%29-red.svg)](LICENSE)

[简体中文](README.md) · [Documentation](docs/README.md) · [Technical Module Specs](docs/HARNESS_MODULES.md) · [China OSS Direct Download (v7.4.0)](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe) · [GitHub Releases](https://github.com/Chain813/ultimate-design/releases) · [Changes](CHANGELOG.md)

UltimateDESIGN is an open-source **Agent Harness dedicated to urban design, urban renewal, and urban/rural planning**, built as a 3D desktop workstation.

Rather than a text-only chat wrapper, it gives AI models a structured, verifiable workspace of deterministic planning tools—keeping your baseline site strictly read-only while letting you run spatial diagnosis, regulatory code checks, parametric 3D massing, **AutoCAD / SketchUp / Blender model export**, and number-checked **Word design reports** in one place.

![Changchun street network and buildings with multi-radius space syntax results in the inspector](docs/handover/images/diagnosis-syntax.png)

*The workspace running from this repository. The Changchun example shows 1,062 street segments and their local and global integration metrics. Basemap © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and © [CARTO](https://carto.com/attributions).*

## Get started

**Windows x64** · Download the slim `~256 MB` `UltimateDESIGN-Setup-7.4.0-x64.exe` directly via the [Mainland China OSS Mirror (Aliyun Beijing)](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe) ([SHA256SUMS.txt](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/SHA256SUMS.txt)) or from [GitHub Releases](https://github.com/Chain813/ultimate-design/releases). First-time installs let you pick any drive (`D:` / `E:`); subsequent shell and hot updates download in-app with resumable HTTP Range + SHA-256 verification and upgrade directly in place without bouncing files through `C:\`. On first launch, the slim client downloads the decoupled Python 3.13 + DuckDB Spatial runtime pack (`~447 MB`, Aliyun Beijing OSS primary with GitHub fallback and offline `.tar.gz` import) once onto your chosen install drive, runs 100% offline thereafter, and preserves the runtime across future upgrades with zero-copy NTFS rename. The [source version](src/__version__.py) is **7.4.0**. Check the attached files for the version actually distributed.

**From source** · Use Python 3.13, Node.js 24, pnpm 11 and npm. Run these commands in PowerShell. The setup script handles the Python environment and builds the web interface when missing. Install Electron separately.

```powershell
git clone https://github.com/Chain813/ultimate-design.git
Set-Location ultimate-design
.\scripts\setup_dev.ps1
npm --prefix desktop/electron ci
.\start.bat
```

For browser access, skip the Electron install, run `.\start.bat --server-only` and open [the local workspace](http://127.0.0.1:8765/). Keep the server bound to loopback. Desktop integration such as account authorization, native file dialogs and hot updates depends on Electron.

## Try the Changchun project

Use the left sidebar to switch studios and the right inspector to select a tab. Press `F1` for help or `Ctrl+K` for commands. The table includes the Chinese labels shown in the app.

| Studio | A useful first task | What to inspect |
| --- | --- | --- |
| 01 基地建库 · Site | Compare the boundary with roads and buildings | Layer inventory, data checks and street views |
| 02 空间诊断 · Diagnosis | Compare R400m, R800m and global integration, then adjust the scoring weights | Street metrics, plot ranking and selected target |
| 03 博弈共识 · Strategy | Set a common question for the public authority, residents and developer | Simulated discussion and strategy matrix |
| 04 空间规划 · Master plan | Change the land-use mix and target floor area ratio | Floor area estimates and spatial structure |
| 05 地段生形 · Visualization | Prepare a massing view and reference images | Generated or preview images and a comparison slider |
| 06 导则与交付 · Delivery | Edit phasing and guidelines, then export individual files | Framed A3 PNG, metric DXF and DOCX documents |

[![Land-use mix, proposed floor area and 3D view of Changchun](docs/handover/images/masterplan-landuse.png)](docs/handover/images/masterplan-landuse.png)

The separate Nano Banana studio (`Ctrl+7`) manages image and video sessions. Use `Ctrl+Shift+D` for the dashboard. The [workflow table](docs/WORKFLOW.md) maps the interface to stage IDs `00–16`.

Site checks use the current project's records. An unverified layer is not a pass. Lock the target plot before sending an image from Nano Banana to the comparison slider.

In GIS-guided mode, the design studio renders a fresh reference for the current project, selection and view. If that fails, generation stops. In Nano Banana, `1:1` and download use the saved image without increasing its resolution. After an interruption, check [the session and saved files](docs/handover/AIGC_STUDIO_GUIDE.md) before resubmitting.

## An Open-Source Agent Harness for Urban Design & Planning

### Core Capabilities

- **Autonomous Planning Agent Harness**: Give the agent a planning goal on the 3D canvas (e.g., check sunlight & fire spacing, compare massing options, and export a SketchUp model). It dynamically calls domain tools with live step traces, budget guardrails, and human approval before any high-impact write.
- **Offline Quantitative Analysis & Code Checks**: Run space syntax, 15-minute walkability, winter sunlight hours, fire-lane spacing, land-use compliance, district fabric, village planning, solar microclimate, and stormwater checks locally on CPU—reporting missing data honestly instead of fabricating zeros.
- **Read-Only Baseline & Parametric Massing**: Your original site boundary, buildings, and roads are never overwritten. Every AI proposal stays in an isolated draft with version rollback, and building footprints, setbacks, heights, and floor-area ratios are computed geometrically rather than guessed by the model.
- **Process Figure Gallery & Direct Folder Export**: Every spatial, solver, or modeling tool run automatically captures a 300 DPI PNG + editable SVG into the project's **Figure Gallery**, alongside 1-click 3D map canvas snapshots. Select individual figures or click **Select All**, pick any custom local folder, and write numbered figures directly into your presentation assets folder without overwriting existing files—ready to drop into 100+ slide review decks.
- **CAD / SketchUp / Blender & Verified Reports**: Export layered `.dxf` drawings, `.dae/.obj/.rb` SketchUp bundles, `.glb/.py` Blender scenes, CGCS2000 GIS vectors, and automatically number-checked 27-section `.docx` reports without needing external software installed—or optionally connect to locally running CAD/SU/Blender ([Bridge Guide](tools/dcc_bridges/README.md)).

### How to Use It (3 Steps)

1. **Open the bundled Changchun example or import your own site**: Launch the desktop app to explore the built-in Changchun site right away, or click **新建库** to import your own GeoJSON/Shapefile boundary and fetch OSM roads & 3D buildings.
2. **Launch the Harness (`方案推演`, `Ctrl+K`, or `Ctrl+/`)**: Run offline solvers, massing comparisons, and CAD/3D exports at zero API cost—or sign in with an UrbanDraw account / enter your own Gemini, DeepSeek, or OpenAI-compatible API key in Settings (`Ctrl+,`) to let the agent chain multi-step planning workflows automatically.
3. **Review on the 3D map and export deliverables**: Compare options side by side on the 3D canvas, verify compliance indicators, and export editable CAD/SketchUp/Blender packages, georeferenced GIS layers, and verified Word design reports.

| Agent Harness · Tool Catalog & Budget Guardrails | Statutory Solvers · Live Sunlight & Fire Checks |
| --- | --- |
| [![Agent Harness panel over the 3D Changchun site with domain tool packs and budget controls](docs/handover/images/harness-agent-workstation.png)](docs/handover/images/harness-agent-workstation.png) | [![Sunlight hours and fire-spacing solver running on the 3D Changchun site](docs/handover/images/harness-solvers-sunlight.png)](docs/handover/images/harness-solvers-sunlight.png) |

![3D modeling studio loading 801 real buildings from the Changchun example with AutoCAD, SketchUp, and Blender workflows](docs/handover/images/harness-modeling-cad.png)

*Live screenshots captured from the current build running the bundled Changchun example (`1606×996`, click to view full size). Basemap © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and © [CARTO](https://carto.com/attributions).*

> For developers and reviewers: see the full engineering specification, **15-pack / 88-tool catalog** (`MAX_ACTIVE_TURN_TOOLS = 36`), and safety boundaries in [Technical Module Specs](docs/HARNESS_MODULES.md).

## Before starting a new site

- The repository includes a [Changchun dataset](data/projects/changchun_default/). The 16 location presets include Changchun. The other presets supply names and extents. Leave the sample-copy option unchecked and import your own layers or download suitable data.
- Browsing the example and running local spatial analysis do not require paid AI services. Network requests can include map tiles, place searches, downloads, model inputs, account services and updates. Review the [data guide](docs/handover/DATA_SOURCES.md) before working with restricted material.
- Scores depend on data and weights. Simulations cannot establish public consent. For custom sites, automated base drawings cover location and extent sketches from the imported boundary. Supply project-specific artwork for other sheets. Verify DXF coverage, drawing scale, sources and all draft text before use.

## Data and model options

The site download panel offers regional OSM data, administrative boundaries and three building workflows. Select GlobalBuildingAtlas, a local city dataset or georeferenced imagery according to coverage and data quality. Check estimated heights against observations.

Open settings with `Ctrl+,`. Sign in with an UrbanDraw account (Gemini / DeepSeek built in) or enter your own API key / OpenAI-compatible endpoint. Configure image generation separately; the visualization studio can also use a local Stable Diffusion WebUI. Check the actual engine after a job finishes, since a preview may appear before the final result.

## Documentation and license

The detailed guides are in Chinese. Start with [installation](docs/handover/GETTING_STARTED.md), [site import](docs/handover/NEW_SITE_TUTORIAL.md), [image generation](docs/handover/AIGC_STUDIO_GUIDE.md), [delivery checks](docs/practitioner/DELIVERABLES_STANDARDS.md) or [troubleshooting](docs/handover/FAQ.md). For development, see [architecture](docs/handover/ARCHITECTURE.md), [contributing](CONTRIBUTING.md) and [security](SECURITY.md).

The free edition is covered by [CC BY-NC 4.0 with the No Claude (MITNC-1.0) exclusion & TDM reservation addendum](LICENSE) (preserving the ODbL 1.0 carve-out for external OpenStreetMap datasets). Credit Chain813 and UltimateDESIGN, link to the license and note modifications. Separate commercial terms apply to the paid edition and paid services. Third-party terms apply to external components and data. When citing [UltimateDESIGN](https://github.com/Chain813/ultimate-design), include the version or commit used and credit data sources separately.
