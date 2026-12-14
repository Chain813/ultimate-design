# UltimateDESIGN

[简体中文](README.md) · [Documentation](docs/README.md) · [Releases](https://github.com/Chain813/ultimate-design/releases) · [Changes](CHANGELOG.md)

UltimateDESIGN is a desktop workspace for urban renewal and urban design. Bring site boundaries, buildings and streets onto a 3D map, compare potential interventions, then carry a selected plot into land-use studies, visual design and reporting.

![Changchun street network and buildings with multi-radius space syntax results in the inspector](docs/handover/images/diagnosis-syntax.png)

*The workspace running from this repository. The Changchun example shows 1,062 street segments and their local and global integration metrics. Basemap © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and © [CARTO](https://carto.com/attributions).*

## Get started

**Windows x64** · Choose a [release](https://github.com/Chain813/ultimate-design/releases) that includes an `UltimateDESIGN-Setup-…-x64.exe` installer. A hot-update ZIP requires a compatible desktop installation. The [source version](src/__version__.py) is **7.3.0**. Check the attached files for the version actually distributed.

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

## Before starting a new site

- The repository includes a [Changchun dataset](data/projects/changchun_default/). The 16 location presets include Changchun. The other presets supply names and extents. Leave the sample-copy option unchecked and import your own layers or download suitable data.
- Browsing the example and running local spatial analysis do not require paid AI services. Network requests can include map tiles, place searches, downloads, model inputs, account services and updates. Review the [data guide](docs/handover/DATA_SOURCES.md) before working with restricted material.
- Scores depend on data and weights. Simulations cannot establish public consent. For custom sites, automated base drawings cover location and extent sketches from the imported boundary. Supply project-specific artwork for other sheets. Verify DXF coverage, drawing scale, sources and all draft text before use.

## Data and model options

The site download panel offers regional OSM data, administrative boundaries and three building workflows. Select GlobalBuildingAtlas, a local city dataset or georeferenced imagery according to coverage and data quality. Check estimated heights against observations.

Open settings with `Ctrl+,`. Text services include UrbanDraw, DeepSeek, DashScope, OpenAI-compatible endpoints and [local Ollama](docs/handover/OLLAMA_GUIDE.md). Configure image generation separately. The visualization studio can also use a local Stable Diffusion WebUI. Check the actual engine after a job finishes, since a preview may appear before the final result.

## Documentation and license

The detailed guides are in Chinese. Start with [installation](docs/handover/GETTING_STARTED.md), [site import](docs/handover/NEW_SITE_TUTORIAL.md), [image generation](docs/handover/AIGC_STUDIO_GUIDE.md), [delivery checks](docs/practitioner/DELIVERABLES_STANDARDS.md) or [troubleshooting](docs/handover/FAQ.md). For development, see [architecture](docs/handover/ARCHITECTURE.md), [contributing](CONTRIBUTING.md) and [security](SECURITY.md).

The free edition is covered by [CC BY-NC 4.0](LICENSE). Credit Chain813 and UltimateDESIGN, link to the license and note modifications. Separate commercial terms apply to the paid edition and paid services. Third-party terms apply to external components and data. When citing [UltimateDESIGN](https://github.com/Chain813/ultimate-design), include the version or commit used and credit data sources separately.
