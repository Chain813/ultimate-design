# Analysis map PNG Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show current project measurements in one local analysis view and re-render the exact preview to a user-sized PNG.

**Architecture:** A stamped read-only project snapshot feeds a shared vector scene and Canvas2D renderer. Use MapLibre's project() for the current camera or north-up Web Mercator for the boundary frame. Reject stale payloads before publish. The normal Deck scene consumes canonical percentage points.

**Tech Stack:** FastAPI, DuckDB Spatial, React/TypeScript, MapLibre, Canvas2D, pytest, Node test, Electron.

---

### 1. Source units and ownership
- [x] Add tests/desktop/test_analysis_map.py. Assert GVI=0.5 maps to 0.5, GVI_ratio=0.5 maps to 50, zero survives, null gives NaN in binary; stale project returns HTTP 409. Run `python -m pytest -o addopts='' -q tests/desktop/test_analysis_map.py` first (expect failing assertions).
- [x] In src/core/spatial_engine_v2.py parse one named GVI column, only valid finite [0,100] points; do not coerce missing to 0 in binary. In desktop/backend/routers/diagnosis.py validate request project and owner on read and on final verification. Read only local road lines, valid boundary polygons, measured points, and syntax with matching receipt and segment count. Never run syntax from GET.
- [x] Re-run Python suite including test_plot_observations.py and test_diagnosis_ownership.py.

### 2. Legend and projected scene
- [x] Add tests/desktop/analysis_map.cjs; run `node --test tests/desktop/analysis_map.cjs` to see failure for missing scene. Assert observed breaks, invalid values, projection padding and crop, boundary fit, hit-testing, locked dimensions, memory cap and stale receipt.
- [x] Implement desktop/frontend/src/features/analysis/analysisScene.ts and drawMap.ts. Use one scene for points/lines, sampling count, observed legend, hit-testing, current map and study-area frames. Render into the requested canvas resolution without image scaling; reject invalid dimensions or empty view. Re-run the Node suite.

### 3. Tool and delivery
- [x] Exercise the actual map toolbar in isolated Electron with a synthetic scene and a replay of the real FastAPI response for the bundled example. Before integration expect no analysis button. Verify real PNG pixel locations and image header after download.
- [x] Add desktop/frontend/src/features/analysis/AnalysisMap.tsx, integrate into desktop/frontend/src/components/SpatialMap3D.tsx, correct old prism values, and bound late syntax responses in desktop/frontend/src/features/site/useSurveyWorkspace.tsx and desktop/frontend/src/store/useStudioStore.ts. Apply an ownership check immediately after encoding, not just at initial load.
- [x] Run `node --test tests/desktop/analysis_map.cjs tests/desktop/map_layer_style.cjs tests/desktop/project_camera.cjs tests/desktop/diagnosis_ownership.cjs tests/desktop/diagnosis_evidence.cjs`; run TypeScript/Vite build and Electron readback tests. Commit only verified source/tests in the feature worktree. No deployment.

### Local verification (2026-12-15)
- PASS: 48 Python tests in fresh user-data storage, covering data ingestion, scope, ownership, diagnosis, legacy MVT/binary and the spatial engine. An isolated cold demo tile initially failed; the fix loads the shipped demo cache for that layer only, never a new automatic calculation.
- PASS: 26 Node tests in the named suite above, including street/observation retention outside the study polygon, unit conversion, nulls, stale results, relative legend and boundary marker.
- PASS: frontend TypeScript build and Vite production build. No changes to Electron, the installed application, or the update channel.
- PASS: `UD_TEST_ELECTRON=<electron executable> node tests/desktop/analysis_map_layout.cjs` in a temporary profile with isolated network and synthetic API, PNG download and decode at 960×540 and 7680×4320. Rejected oversized/no-value outputs, stale confirmation and project switch.
- PASS: run `python -m pytest -o addopts='' -s -q tests/desktop/test_analysis_map.py::test_bundled_demo_recompute_and_export_snapshot`; give the printed temporary fixture path as `UD_ANALYSIS_SAMPLE` to the Electron test. The real FastAPI recomputation was replayed at the renderer boundary. Downloaded and decoded 3840×2160 GVI (447 valid), 3840×2160 R800 m (311 valid + 2 unavailable in frame) and 4097×2161 legend-free output. Spot-checked the original downloads without a screenshot or resize.
- Not a test of the live installed build, external tile services, or all machines' memory capacities.

### 4. Optional elevation layer
- [x] Add a local-only GeoTIFF endpoint and project-stamp checks. Test known terrain orientation, NoData transparency, GeoTIFF pixel offsets, projected equivalents, empty and mismatching inputs.
- [x] Add the local file control, footprint matching and underlay in the existing vector renderer. Keep effective sampling and data attribution separate from requested PNG pixels. Offer a scale and north only on an aligned map.
- [x] Verify computed GLO-30 over the bundled Changchun project, inspect revised exports and rerun the no-elevation checks. No source raster committed.

Local result: 54 Python and 29 Node tests passed, TypeScript + Vite build passed. Run the local-only optional integration case with `UD_TEST_GLO30` and comma-separated WGS84 `UD_TEST_VIEW`; supply the resulting `relief.json` as `UD_RELIEF_SAMPLE` to the Electron test above. Full-width north-up frame with both legend and attribution: [125.31567334358,43.89109498075,125.36753665642,43.90917275853]. Its wider context contains 381 road segments (379 valid, two missing), confirmed independently with Shapely. A 187 × 65 source-resolution derivative underlays both 3840 × 2160 maps. The original study polygon and GVI point count did not change.
