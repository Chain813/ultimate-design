// node tests/desktop/udes02_whitemodel_ui.cjs
// UDES-02 UI tests: separated parcel vs viewport counts, controllable redline overlay,
// "松手后更新" drag feedback, and stale-request race / AbortController protection.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep = id => require(path.join(frontend, "node_modules", id));
const ts = dep("typescript");
const React = dep("react");
const { createRoot } = dep("react-dom/client");
const act = cb => React.act(async () => { await cb(); });

const doc = { nodeType: 9, addEventListener() {}, documentElement: { nodeName: "HTML" } };
global.document = doc;
global.window = Object.assign(new EventTarget(), {
  document: doc,
  HTMLIFrameElement: class {},
  requestAnimationFrame: fn => fn(),
  setInterval,
  clearInterval,
});
window.removeEventListener = (name, fn, capture) =>
  EventTarget.prototype.removeEventListener.call(window, name, fn, { capture: !!capture });
global.IS_REACT_ACT_ENVIRONMENT = true;

function load(file, deps) {
  const src = fs.readFileSync(path.join(frontend, "src/features/studio", file), "utf8");
  const { outputText } = ts.transpileModule(src, {
    fileName: file,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
  });
  const out = {};
  const imports = {
    ...deps,
    react: React,
    "react/jsx-runtime": dep("react/jsx-runtime"),
    "react-dom": { createPortal: tree => tree },
    "lucide-react": {},
    "../../components/ui": {},
  };
  new Function("require", "exports", outputText)(id => {
    assert.ok(id in imports, "Unexpected dependency " + id);
    return imports[id];
  }, out);
  return out;
}

const { WhiteModelPickerModal } = load("WhiteModelPickerModal.tsx");
const { AigcInspectorPanel } = load("AigcInspectorPanel.tsx");

const find = (el, pred) => {
  if (Array.isArray(el)) return el.map(c => find(c, pred)).find(Boolean);
  if (!el?.props) return;
  return pred(el) ? el.props : find(el.props.children, pred);
};
const text = el =>
  Array.isArray(el)
    ? el.map(text).join("")
    : typeof el === "string" || typeof el === "number"
      ? String(el)
      : el?.props
        ? text(el.props.children)
        : el?.children !== undefined
          ? text(el.children)
          : "";

function layerConfig(project_id) {
  const ids = ["boundary", "plots", "buildings", "syntax", "landuse", "roads", "rails", "water", "gvi", "poi", "traffic"];
  return {
    project_id,
    revision: 7,
    layers: ids.map((id, order) => ({ id, order, visible: true, color: null, opacity: 1 })),
    sources: Object.fromEntries(ids.map(id => [id, { source_key: id, status: "loaded", record_count: 1 }])),
  };
}

function replyScene(body, n) {
  const supported = { boundary: true, buildings: true, roads: true, water: body.control_mode !== "canny" };
  const available = { ...supported, water: true };
  const effective = { ...body.scene?.overrides, water: !!(supported.water && body.scene?.overrides.water) };
  return {
    ...body.scene,
    supported,
    available,
    effective,
    source: { boundary: "boundary", buildings: "buildings", roads: "roads", water: "water" },
    data_revision: 3,
    geometry_sha256: "b".repeat(64),
    sha256: "a".repeat(64),
    token: effective.buildings ? "tok-" + n : null,
  };
}

async function createHarness(t) {
  const requests = [];
  const signals = [];
  const deferred = [];
  const store = {
    activeProjectId: "p1",
    urbanDrawLastPaidAt: 0,
    mvtRevision: 1,
    showOsmContext: false,
    lockedTargetPlot: { plot_id: "A", name: "食品调料市场" },
    fusedPlots: [
      { plot_id: "A", name: "食品调料市场" },
      { plot_id: "B", name: "农贸水产市场" },
    ],
    refreshJobs: async () => {},
    refreshUrbanDrawState: () => {},
  };
  const useStudioStore = sel => (sel ? sel(store) : store);
  useStudioStore.getState = () => store;

  const controls = { holdNext: false };
  const plotStats = {
    A: { centroid: 85, intersecting: 86 },
    B: { centroid: 20, intersecting: 22 },
  };
  const viewVisibleByPreset = {
    birdseye_sw: 110,
    birdseye_se: 118,
    birdseye_nw: 104,
    custom_az25_p47: 121,
  };

  const api = {
    appendCacheBust: s => s,
    buildApiUrl: s => s,
    apiGet: async (url, args) => {
      if (url.endsWith("/stage15/config")) return { scene_spec_version: 1, project_id: "p1", gallery: [] };
      if (url.endsWith("/project-layers")) return layerConfig(args.project_id);
      if (url.includes("/plan-context")) {
        return {
          include_osm_context: args?.include_osm_context,
          data_revision: 3,
          project_id: "p1",
          plan_image_url: "plan.png",
          plan_bbox: [125.3, 43.8, 125.32, 43.82],
          total_buildings: 210,
          plots: [
            {
              plot_id: "A",
              name: "食品调料市场",
              bbox: [125.301, 43.801, 125.308, 43.808],
              bbox_norm: [0.1, 0.1, 0.4, 0.4],
              polygon_norm: [[0.1, 0.1], [0.4, 0.1], [0.4, 0.25], [0.25, 0.25], [0.25, 0.4], [0.1, 0.4]],
              bldg_count: 85,
              centroid_inside_count: 85,
              intersecting_count: 86,
            },
            {
              plot_id: "B",
              name: "农贸水产市场",
              bbox: [125.31, 43.81, 125.318, 43.818],
              bbox_norm: [0.5, 0.5, 0.8, 0.8],
              polygon_norm: [[0.5, 0.5], [0.8, 0.5], [0.8, 0.8], [0.5, 0.8]],
              bldg_count: 20,
              centroid_inside_count: 20,
              intersecting_count: 22,
            },
          ],
        };
      }
      return {};
    },
    streamSSE: () => new AbortController(),
    apiPost: async (url, body, opts) => {
      assert.ok(url.endsWith("/depth-preview"));
      const idx = requests.length + 1;
      requests.push(body);
      signals.push(opts?.signal ?? null);
      const makeReply = () => {
        const stats = plotStats[body.plot_id] ?? { centroid: 85, intersecting: 86 };
        const vis = viewVisibleByPreset[body.view_preset] ?? 112;
        return {
          ...body,
          scene: replyScene(body, idx),
          bldg_count: vis,
          visible_count: vis,
          intersecting_count: stats.intersecting,
          centroid_inside_count: stats.centroid,
          selection_outline_norm: [[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]],
          plot_name: body.target_plot_name,
          focus_bbox: body.bbox,
          file_path: `scene-${idx}-${body.plot_id}-${body.view_preset}.png`,
          preview_url: `scene-${idx}-${body.plot_id}-${body.view_preset}.png`,
        };
      };
      if (controls.holdNext) {
        controls.holdNext = false;
        return await new Promise(resolve => {
          deferred.push(() => resolve(makeReply()));
        });
      }
      return makeReply();
    },
  };

  const deps = {
    "../../services/apiClient": api,
    "../../components/projectLayers/useProjectLayers": load("../../components/projectLayers/useProjectLayers.ts", {
      "../../services/apiClient": api,
    }),
    "./whiteLayerScene": load("whiteLayerScene.ts"),
    "../../store/useStudioStore": { useStudioStore },
    "../studioFeature": {
      useTargetPlot: () => store.lockedTargetPlot,
      useActiveStreams: () => ({ trackStream: s => s, releaseStream: () => {} }),
    },
    "../../utils/metrics": {},
  };
  const hook = load("useVisualStudio.ts", deps);
  const { AigcStudio } = load("AigcStudio.tsx", {
    ...deps,
    "./useVisualStudio": hook,
    "../TargetPlotContext": {},
    "./DetailInspectorPanel": {},
    "./BeforeAfterSwipe": {},
    "./AigcInspectorPanel": { AigcInspectorPanel },
    "./AigcCanvas": { AigcCanvas: () => null },
    "./WhiteModelPickerModal": { WhiteModelPickerModal },
  });

  const root = createRoot({ nodeType: 1, tagName: "DIV", nodeName: "DIV", ownerDocument: doc, addEventListener() {} });
  const ctx = { requests, signals, deferred, controls, store };

  function Harness() {
    const slots = AigcStudio({ tab: "aigc", inspectorTarget: {} }).props;
    ctx.state = slots.inspector.props;
    ctx.picker = find(slots.stage, el => el.type === WhiteModelPickerModal);
    ctx.dialog = WhiteModelPickerModal(ctx.picker);
    return null;
  }

  ctx.render = () => act(() => root.render(React.createElement(Harness)));
  ctx.open = () => act(() => ctx.state.setPlanPickerOpen(true));
  t.after(async () => { await act(() => root.unmount()); });
  await ctx.render();
  return ctx;
}

test("UDES-02: parcel counts stay invariant on camera rotation while viewport visible count updates", async t => {
  const c = await createHarness(t);
  await c.open();

  const parcelBadgeBefore = find(c.dialog, el => el.props["data-testid"] === "parcel-bldg-count");
  const viewportBadgeBefore = find(c.dialog, el => el.props["data-testid"] === "viewport-visible-count");
  assert.match(text(parcelBadgeBefore), /质心 85 \/ 相交 86/);
  assert.match(text(viewportBadgeBefore), /视口可见 110/);

  // Rotate camera: viewport visible count changes (110 -> 118), parcel counts remain 85/86!
  await act(() => c.picker.onChangeViewPreset("birdseye_se"));
  const parcelBadgeAfter = find(c.dialog, el => el.props["data-testid"] === "parcel-bldg-count");
  const viewportBadgeAfter = find(c.dialog, el => el.props["data-testid"] === "viewport-visible-count");
  assert.match(text(parcelBadgeAfter), /质心 85 \/ 相交 86/);
  assert.match(text(viewportBadgeAfter), /视口可见 118/);
});

test("UDES-02: controllable redline overlay in 2D and 3D preview & drag shows 松手后更新", async t => {
  const c = await createHarness(t);
  await c.open();

  // Redline overlay is ON by default in 3D preview
  assert.ok(find(c.dialog, el => el.props["data-testid"] === "preview-redline-overlay"));

  // Toggle redline overlay OFF -> SVG overlay removed; toggle ON -> restored
  const redlineBox = () => find(c.dialog, el => el.type === "input" && el.props["data-layer"] === "selection_outline");
  assert.equal(redlineBox().checked, true);
  await act(() => redlineBox().onChange({ currentTarget: { checked: false }, target: { checked: false } }));
  assert.equal(find(c.dialog, el => el.props["data-testid"] === "preview-redline-overlay"), undefined);
  await act(() => redlineBox().onChange({ currentTarget: { checked: true }, target: { checked: true } }));
  assert.ok(find(c.dialog, el => el.props["data-testid"] === "preview-redline-overlay"));

  // Also present in 2D plan_white mode
  await act(() => c.picker.onChangeControlMode("plan_white"));
  assert.ok(find(c.dialog, el => el.props["data-testid"] === "preview-redline-overlay"));

  // Switch back to 3D and drag preview image -> "松手后更新" pill shown while dragging, request fires only on release!
  await act(() => c.picker.onChangeControlMode("white_model"));
  const reqBeforeDrag = c.requests.length;
  const img = find(c.dialog, el => el.type === "img" && el.props.alt === "选中区域建筑白模预览");
  const fakeTarget = { setPointerCapture() {}, hasPointerCapture: () => true, releasePointerCapture() {} };
  await act(() => img.onPointerDown({ button: 0, pointerId: 1, clientX: 100, clientY: 100, currentTarget: fakeTarget }));
  await act(() => img.onPointerMove({ pointerId: 1, clientX: 140, clientY: 120, currentTarget: fakeTarget }));
  assert.equal(c.requests.length, reqBeforeDrag); // no premature render during drag
  const hint = find(c.dialog, el => el.props["data-testid"] === "orbit-drag-hint");
  assert.ok(hint);
  assert.match(text(hint), /松手后更新/);
  await act(() => img.onPointerUp({ pointerId: 1, clientX: 140, clientY: 120, currentTarget: fakeTarget }));
  assert.equal(c.requests.length, reqBeforeDrag + 1); // fires on release
  assert.equal(find(c.dialog, el => el.props["data-testid"] === "orbit-drag-hint"), undefined);
});

test("UDES-02: stale slow parcel/angle response is aborted and never overwrites newer selection", async t => {
  const c = await createHarness(t);
  await c.open();

  // Start slow request for Plot B (held)
  c.controls.holdNext = true;
  await act(() => c.picker.onSelectPlotScope("B", "农贸水产市场"));
  const slowSignal = c.signals.at(-1);
  assert.ok(slowSignal && slowSignal.aborted === false);

  // Immediately switch to newer angle/plot A (completes right away)
  await act(() => {
    c.picker.onSelectPlotScope("A", "食品调料市场");
    c.picker.onChangeViewPreset("birdseye_se");
  });
  // Earlier in-flight AbortController was aborted!
  assert.equal(slowSignal.aborted, true);
  const newerUrl = c.picker.depthPreviewUrl;
  assert.match(newerUrl, /-A-birdseye_se\.png$/);

  // Now resolve the stale slow Plot B response -> MUST NOT overwrite Plot A!
  assert.equal(c.deferred.length, 1);
  await act(() => c.deferred.shift()());
  assert.equal(c.picker.depthPreviewUrl, newerUrl);
  assert.equal(c.picker.selectedBasePlotId, "A");
  assert.equal(c.picker.depthPreviewCentroidInsideCount, 85);
});
