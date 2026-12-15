# Analysis map PNG Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show current project measurements in one local analysis view and re-render the exact preview to a user-sized PNG.

**Architecture:** A stamped read-only project snapshot feeds a shared vector scene and Canvas2D renderer. Use MapLibre's project() for the current camera or north-up Web Mercator for the boundary frame. Reject stale payloads before publish. The normal Deck scene consumes canonical percentage points.

**Tech Stack:** FastAPI, DuckDB Spatial, React/TypeScript, MapLibre, Canvas2D, pytest, Node test, Edge.

---

### 1. Source units and ownership
- [ ] Add tests/desktop/test_analysis_map.py. Assert GVI=0.5 maps to 0.5, GVI_ratio=0.5 maps to 50, zero survives, null gives NaN in binary; stale project returns HTTP 409. Run `python -m pytest -n 0 -q tests/desktop/test_analysis_map.py` first (expect failing assertions).
- [ ] In src/core/spatial_engine_v2.py parse one named GVI column, only valid finite [0,100] points; do not coerce missing to 0 in binary. In desktop/backend/routers/diagnosis.py validate request project and owner on read and on final verification. Read only local road lines, valid boundary polygons, measured points, and syntax with matching receipt and segment count. Never run syntax from GET.
- [ ] Re-run Python suite including test_plot_observations.py and test_diagnosis_ownership.py.

### 2. Legend and projected scene
- [ ] Add tests/desktop/analysis_map.cjs; run `node --test tests/desktop/analysis_map.cjs` to see failure for missing scene. Assert observed breaks, invalid values, projection padding and crop, boundary fit, hit-testing, locked dimensions, memory cap and stale receipt.
- [ ] Implement desktop/frontend/src/features/analysis/analysisMap.ts and drawMap.ts. Use one scene for points/lines, sampling count, observed legend, hit-testing, current map and study-area frames. Render into the requested canvas resolution without image scaling; reject invalid dimensions or empty view. Re-run the Node suite.

### 3. Tool and delivery
- [ ] Exercise the actual map toolbar in isolated Edge with a synthetic FastAPI scene. Before integration expect no analysis button. Verify real PNG pixel locations and image header after download.
- [ ] Add desktop/frontend/src/features/analysis/AnalysisMap.tsx, integrate into desktop/frontend/src/components/SpatialMap3D.tsx, correct old prism values, and bound late syntax responses in desktop/frontend/src/features/site/useSurveyWorkspace.tsx and desktop/frontend/src/store/useStudioStore.ts. Apply an ownership check immediately after encoding, not just at initial load.
- [ ] Run `node --test tests/desktop/analysis_map.cjs tests/desktop/map_layer_style.cjs tests/desktop/project_camera.cjs tests/desktop/diagnosis_ownership.cjs tests/desktop/diagnosis_evidence.cjs`; run TypeScript/Vite build and Edge readback tests. Commit only verified source/tests in the feature worktree. No deployment.
