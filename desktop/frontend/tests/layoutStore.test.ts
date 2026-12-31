import assert from "node:assert/strict";
import test from "node:test";
import {
  AUX_DEFAULT_WIDTH,
  AUX_HIDE_THRESHOLD,
  CENTER_MAP_DEFAULT_RATIO,
  LAYOUT_STORAGE_KEY,
  MIN_CENTER_WORKSPACE_WIDTH,
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_HIDE_THRESHOLD,
  computeResponsiveGridMetrics,
  loadPersistedLayout,
  useLayoutStore,
} from "../src/store/layoutStore.ts";

function resetStore() {
  useLayoutStore.setState({
    version: 1,
    activeProjectId: "proj-a",
    byProject: {},
    shellMode: "docked",
    preset: "balanced",
    sidebarCollapsed: false,
    sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
    lastExpandedSidebarWidth: SIDEBAR_DEFAULT_WIDTH,
    centerMapRatio: CENTER_MAP_DEFAULT_RATIO,
    lastExpandedMapRatio: CENTER_MAP_DEFAULT_RATIO,
    auxOpen: true,
    auxWidth: AUX_DEFAULT_WIDTH,
    lastExpandedAuxWidth: AUX_DEFAULT_WIDTH,
    activeAuxTabId: "inspector",
    auxTabs: [
      { id: "inspector", kind: "inspector", title: "属性检查器", closable: false },
      { id: "copilot", kind: "copilot", title: "AI 助手", closable: false },
    ],
    mainMaximized: false,
  });
}

test("layoutStore presets map cleanly to map / balanced / tool modes", () => {
  resetStore();
  const store = useLayoutStore.getState();

  store.setCenterMapRatio(0.62);
  store.applyPreset("map");
  assert.equal(useLayoutStore.getState().preset, "map");
  assert.equal(useLayoutStore.getState().centerMapRatio, 1);

  store.applyPreset("tool");
  assert.equal(useLayoutStore.getState().preset, "tool");
  assert.equal(useLayoutStore.getState().centerMapRatio, 0);
  assert.equal(useLayoutStore.getState().auxOpen, false);

  store.applyPreset("balanced");
  assert.equal(useLayoutStore.getState().preset, "balanced");
  assert.equal(useLayoutStore.getState().centerMapRatio, 0.62);
  assert.equal(useLayoutStore.getState().auxOpen, true);
});

test("drag-past-threshold auto-hides panes while preserving last expanded sizes", () => {
  resetStore();
  const store = useLayoutStore.getState();

  // Sidebar drag to 272, then drag below 96px threshold -> auto-hide, then restore -> 272
  store.setSidebarWidth(272);
  store.commitSidebarDrag(SIDEBAR_HIDE_THRESHOLD - 10);
  assert.equal(useLayoutStore.getState().sidebarCollapsed, true);
  assert.equal(useLayoutStore.getState().lastExpandedSidebarWidth, 272);
  store.toggleSidebar();
  assert.equal(useLayoutStore.getState().sidebarCollapsed, false);
  assert.equal(useLayoutStore.getState().sidebarWidth, 272);

  // AuxDock drag to 510, then drag below 180px threshold -> auto-hide, then restore -> 510
  store.setAuxWidth(510);
  store.commitAuxDrag(AUX_HIDE_THRESHOLD - 20);
  assert.equal(useLayoutStore.getState().auxOpen, false);
  assert.equal(useLayoutStore.getState().lastExpandedAuxWidth, 510);
  store.toggleAux();
  assert.equal(useLayoutStore.getState().auxOpen, true);
  assert.equal(useLayoutStore.getState().auxWidth, 510);

  // Center split drag below 0.14 -> tool, above 0.86 -> map, resetSplit -> 0.5
  store.setCenterMapRatio(0.45);
  store.commitCenterMapDrag(0.10);
  assert.equal(useLayoutStore.getState().preset, "tool");
  assert.equal(useLayoutStore.getState().lastExpandedMapRatio, 0.45);

  store.commitCenterMapDrag(0.91);
  assert.equal(useLayoutStore.getState().preset, "map");

  store.resetSplit("center");
  assert.equal(useLayoutStore.getState().preset, "balanced");
  assert.equal(useLayoutStore.getState().centerMapRatio, CENTER_MAP_DEFAULT_RATIO);
});

test("per-project snapshots stay isolated and corrupt persisted JSON falls back safely", () => {
  resetStore();
  const store = useLayoutStore.getState();

  store.setSidebarWidth(280);
  store.setAuxWidth(520);
  store.switchProject("proj-b");
  assert.equal(useLayoutStore.getState().sidebarWidth, SIDEBAR_DEFAULT_WIDTH);
  assert.equal(useLayoutStore.getState().auxWidth, AUX_DEFAULT_WIDTH);

  store.switchProject("proj-a");
  assert.equal(useLayoutStore.getState().sidebarWidth, 280);
  assert.equal(useLayoutStore.getState().auxWidth, 520);

  const corrupt = loadPersistedLayout({
    getItem: (key: string) => (key === LAYOUT_STORAGE_KEY ? "{broken-json" : null),
  });
  assert.equal(corrupt.version, 1);
  assert.deepEqual(corrupt.byProject, {});
});

test("responsive grid metrics keep primary workspace >= 480px across 1200/1440/1920 viewports", () => {
  const baseState = {
    sidebarCollapsed: false,
    sidebarWidth: 256,
    auxOpen: true,
    auxWidth: 448,
    mainMaximized: false,
  };

  // 1920x1080 & 1440x900: both sidebar and AuxDock stay docked
  for (const vw of [1920, 1440]) {
    const m = computeResponsiveGridMetrics(vw, baseState);
    assert.equal(m.sidebarOverlay, false);
    assert.equal(m.auxOverlay, false);
    assert.equal(m.sidebarCol, 256);
    assert.equal(m.auxCol, 448);
    assert.ok(vw - m.sidebarCol - m.auxCol >= MIN_CENTER_WORKSPACE_WIDTH);
  }

  // 1200x720 (< 1320px): AuxDock narrows to <= 400px while center stays >= 480px
  const m1200 = computeResponsiveGridMetrics(1200, baseState);
  assert.equal(m1200.sidebarCol, 256);
  assert.ok(m1200.auxCol <= 400);
  assert.ok(1200 - m1200.sidebarCol - m1200.auxCol >= MIN_CENTER_WORKSPACE_WIDTH);

  // 1000px (< 1320px and too tight for docked both): AuxDock promotes to overlay
  const m1000 = computeResponsiveGridMetrics(1000, baseState);
  assert.equal(m1000.sidebarCol, 256);
  assert.equal(m1000.auxCol, 0);
  assert.equal(m1000.auxOverlay, true);
  assert.ok(1000 - m1000.sidebarCol >= MIN_CENTER_WORKSPACE_WIDTH);

  // Maximized main pane collapses both columns
  const mMax = computeResponsiveGridMetrics(1440, { ...baseState, mainMaximized: true });
  assert.equal(mMax.sidebarCol, 0);
  assert.equal(mMax.auxCol, 0);
});

test("ensureSplitVisible expands map-only preset to balanced while preserving auxOpen state", () => {
  resetStore();
  const store = useLayoutStore.getState();

  store.setCenterMapRatio(0.58);
  store.setAuxOpen(false);
  store.applyPreset("map");
  assert.equal(useLayoutStore.getState().preset, "map");
  assert.equal(useLayoutStore.getState().auxOpen, false);

  store.ensureSplitVisible();
  assert.equal(useLayoutStore.getState().preset, "balanced");
  assert.equal(useLayoutStore.getState().centerMapRatio, 0.58);
  assert.equal(useLayoutStore.getState().auxOpen, false);
});
