# UltimateDESIGN

**Work with a planning agent on your own map.** You set the question, identify what must stay and choose the proposal. The agent can inspect spatial records, run analyses, test alternatives and prepare drawings and reports in the same urban or rural planning project.

[Windows installer · China mirror](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe) · [GitHub Releases](https://github.com/Chain813/ultimate-design/releases) · [Guided task in Chinese](docs/handover/AGENT_GUIDE.md) · [中文](README.md)

![Agent workstation with map and tool activity](docs/handover/images/harness-agent-workstation.png)

## Start with a decision

> We can improve one public space for older pedestrians. Check the boundary, paths, buildings, services and candidate parcels. Which records did you inspect? What evidence is missing? Keep the main roads and compare two sites. Explain who might benefit and which areas would remain underserved. Do not save any changes yet.

1. **Check coverage.** Open the Changchun example. Configure a text provider in Settings (`Ctrl+,`). Use `Ctrl+K`, search for “打开规划智能体编排工作站” and select “自主规划 Agent”. Start in `read_only`. Check object IDs, counts, dates and extent. Without age data, report walking coverage and leave the number of older residents unknown.
2. **Locate both options.** Compare the sites on the same network with the same assumptions. Inspect the parcels on the map. Check missing crossings and entrances before choosing.
3. **Choose what to keep.** Permissions are fixed per session. Start a new `balanced` session, provide the selected parcel IDs and constraints, then approve the draft. Open the exported drawing or report and check the boundary, legend, figures and sources. Recompute affected results after changing the network or boundary.

This is a sample brief. The demo may lack some inputs. The agent should identify gaps and pause when a decision depends on missing evidence.

## Work through the agent or the six studios

The **Planning Harness** connects project data, models, analysis tools and deliverables (**20 tool packs / 103 domain tools** in the full desktop configuration, dynamically mounted up to 36 active tools per turn). The agent can discover tools, inspect their results and continue across steps, while pausing on missing inputs, bounded timeouts or human approvals. Start with a blank workspace, follow the [4 end-to-end planning workflow playbooks](docs/workflows/README.md), or open an existing project. Use the six studios (or the adaptive **Back to Home** pill and `[Map | Balanced | Tool]` layout presets in the top bar) for data intake, diagnosis, negotiation, spatial planning, visualization and delivery. Basic GIS work can begin without a text model.

| Decision | Available work | Check before adoption |
| --- | --- | --- |
| Where to improve services | Network analysis, walking catchments and parcel rankings | Coverage, entrances, radii and weights |
| How to distribute new development | Subdivision, capacity, massing and sunlight studies | Local conditions, surveyed heights and protected objects |
| Which rural or renewal option to pursue | Parcel fragmentation, cost estimates and simulated stakeholder views | Ownership records, interviews and costs |
| What to take to review | Planning sheets, CAD, atlases, reports and optional concept images | Open the files, reconcile figures and label simulations |

| Network diagnosis | Sunlight study |
| --- | --- |
| ![Network analysis](docs/handover/images/diagnosis-syntax.png) | ![Massing and sunlight](docs/handover/images/harness-solvers-sunlight.png) |
| **CAD handoff** | **Atlas review** |
| ![Modeling and CAD](docs/handover/images/harness-modeling-cad.png) | ![Atlas export](docs/handover/images/delivery-atlas.png) |

Changchun demo. Basemaps © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) · © [CARTO](https://carto.com/attributions).

## Decisions that stay with you

- **Scope.** Presets support exploration. Confirm the preset or draw or import a verified boundary before automatic DR-004 or DR-005 base-map production. Unknown dates stay unknown.
- **Permissions and cost.** The default `balanced` mode requests approval for writes. `auto_sandbox` can change workspace data. Back up first. External writes and paid media require approval. Cloud text calls can also incur charges and transmit project material.
- **Judgment.** Identify estimated heights, reference values, simulated opinions and generated images. Use sunlight and fire checks for comparing options. Formal review requires applicable local rules, verified inputs and professional judgment.

[Tools and permissions](docs/HARNESS_MODULES.md) · [Workflow playbooks](docs/workflows/README.md) · [Scope and limitations](docs/ROADMAP_AND_STATUS.md) · [Data intake](docs/handover/NEW_SITE_TUTORIAL.md) · [Delivery checklist](docs/practitioner/DELIVERABLES_STANDARDS.md) · [Documentation in Chinese](docs/README.md)

## Install or run from source

Desktop builds target Windows x64. The installer needs the shell and runtime. Check files against the matching release checksums. A hot-update ZIP needs a compatible shell. The [source version](src/__version__.py) can differ from installed builds. See the [changelog](CHANGELOG.md).

For development use Python 3.13, Node.js 24, pnpm 11 and npm in PowerShell.

```powershell
git clone https://github.com/Chain813/ultimate-design.git
Set-Location ultimate-design
.\scripts\setup_dev.ps1
npm --prefix desktop/electron ci
.\start.bat
```

For browser-only use, skip Electron installation and run `.\start.bat --server-only`. Open [the local workspace](http://127.0.0.1:8765/). See [architecture](docs/handover/ARCHITECTURE.md), [contributing](CONTRIBUTING.md) and [security](SECURITY.md).

## License and citation

The free edition is covered by [CC BY-NC 4.0 with the No Claude (MITNC-1.0) exclusion & TDM reservation addendum](LICENSE) (preserving the ODbL 1.0 carve-out for external OpenStreetMap datasets). Credit Chain813 and UltimateDESIGN, link to the license and note modifications. Separate commercial terms apply to the paid edition and paid services. Third-party terms apply to external components and data. When citing [UltimateDESIGN](https://github.com/Chain813/ultimate-design), include the version or commit used and credit data sources separately.
