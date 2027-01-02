import assert from "node:assert/strict";
import test from "node:test";
import {
  createDefaultAuxTabs,
  createDefaultLayoutSnapshot,
  sanitizeLayoutSnapshot,
  useLayoutStore,
} from "../src/store/layoutStore.ts";

test("AI Copilot tab is first by default and activeAuxTabId defaults to copilot", () => {
  const tabs = createDefaultAuxTabs();
  assert.equal(tabs[0].id, "copilot");
  assert.equal(tabs[0].title, "AI 助手");
  assert.equal(tabs[1].id, "inspector");

  const snap = createDefaultLayoutSnapshot();
  assert.equal(snap.activeAuxTabId, "copilot");
  assert.equal(snap.auxOpen, true);

  const sanitized = sanitizeLayoutSnapshot({ auxTabs: [] });
  assert.equal(sanitized.auxTabs[0].id, "copilot");
  assert.equal(sanitized.activeAuxTabId, "copilot");
});

test("ensureMapVisible restores map visibility from tool preset and mainMaximized state", () => {
  const store = useLayoutStore.getState();
  store.setCenterMapRatio(0.55);
  store.applyPreset("tool");
  assert.equal(useLayoutStore.getState().preset, "tool");
  assert.equal(useLayoutStore.getState().centerMapRatio, 0);

  store.ensureMapVisible();
  assert.equal(useLayoutStore.getState().preset, "balanced");
  assert.equal(useLayoutStore.getState().centerMapRatio, 0.55);
  assert.equal(useLayoutStore.getState().mainMaximized, false);

  store.setMainMaximized(true);
  store.ensureMapVisible();
  assert.equal(useLayoutStore.getState().mainMaximized, false);
});
