import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { STUDIOS } from "../src/store/studioRegistry.ts";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const React = require("react");
const jsxRuntime = require("react/jsx-runtime");
const { createRoot } = require("react-dom/client");
const zustand = require("zustand");

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const srcRoot = path.join(frontendRoot, "src");

function loadTranspiledModule(relPath: string, mocks: Record<string, unknown>, win: Record<string, unknown> = {}) {
  const fullPath = path.join(srcRoot, relPath);
  const source = fs.readFileSync(fullPath, "utf8");
  const { outputText } = ts.transpileModule(source, {
    fileName: relPath,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
  });
  const exportsObj: Record<string, any> = {};
  const moduleTable: Record<string, unknown> = {
    react: React,
    "react/jsx-runtime": jsxRuntime,
    ...mocks,
  };
  const fn = new Function("require", "exports", "window", "document", outputText);
  fn(
    (id: string) => {
      assert.ok(Object.hasOwn(moduleTable, id), `Unexpected import in ${relPath}: ${id}`);
      return moduleTable[id];
    },
    exportsObj,
    win,
    { nodeType: 9, addEventListener() {}, removeEventListener() {}, documentElement: { nodeName: "HTML" } },
  );
  return exportsObj;
}

function collectText(node: any): string {
  if (Array.isArray(node)) return node.map(collectText).join("");
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (node.props) return collectText(node.props.children);
  return "";
}

function findNodes(node: any, pred: (n: any) => boolean, acc: any[] = []): any[] {
  if (Array.isArray(node)) {
    for (const item of node) findNodes(item, pred, acc);
    return acc;
  }
  if (!node || typeof node !== "object") return acc;
  if (pred(node)) acc.push(node);
  if (node.props?.children) findNodes(node.props.children, pred, acc);
  return acc;
}

test("navigateToStudio clears pending harnessLaunchRequest on non-map destinations to prevent kick-back deadlock", () => {
  const studioRegistry = loadTranspiledModule("store/studioRegistry.ts", {});
  const layoutState = {
    sidebarCollapsed: false,
    setSidebarCollapsed(v: boolean) {
      layoutState.sidebarCollapsed = v;
    },
  };
  const { useStudioStore } = loadTranspiledModule(
    "store/useStudioStore.ts",
    {
      zustand,
      "../services/apiClient": {},
      "./studioRegistry": studioRegistry,
      "./layoutStore": { useLayoutStore: { getState: () => layoutState } },
    },
    { location: { hash: "" }, history: { replaceState() {} } },
  );

  useStudioStore.getState().navigateToStudio("overview");
  assert.equal(useStudioStore.getState().activeStudio, "overview");
  assert.equal(useStudioStore.getState().harnessLaunchRequest, null);

  // Launching harness from overview moves into diagnosis/targeting and records a launch request.
  useStudioStore.getState().requestOpenHarness("orchestrator", "agent");
  assert.equal(useStudioStore.getState().activeStudio, "diagnosis");
  assert.equal(useStudioStore.getState().harnessLaunchRequest?.section, "orchestrator");

  // Switching to another map studio preserves the pending request while map initializes.
  useStudioStore.getState().navigateToStudio("masterplan", "landuse");
  assert.equal(useStudioStore.getState().activeStudio, "masterplan");
  assert.equal(useStudioStore.getState().harnessLaunchRequest?.section, "orchestrator");

  // Navigating back to overview (or any non-map studio) atomically clears harnessLaunchRequest.
  useStudioStore.getState().navigateToStudio("overview");
  assert.equal(useStudioStore.getState().activeStudio, "overview");
  assert.equal(useStudioStore.getState().harnessLaunchRequest, null);
});

test("OverviewStudio renders scoped diagnosis evidence visibly, preserves a11y ARIA/focus states, and avoids content-layer blur", async () => {
  const overviewSource = fs.readFileSync(path.join(srcRoot, "features/overview/OverviewStudio.tsx"), "utf8");
  assert.doesNotMatch(overviewSource, /backdrop-blur/, "Content-layer OverviewStudio must not apply backdrop-blur");

  // Verify all 6 preview WebP assets exist and carry valid RIFF...WEBP headers.
  for (const studio of STUDIOS) {
    const previewPath = path.join(frontendRoot, "public/studio-previews", `${studio.id}.webp`);
    assert.ok(fs.existsSync(previewPath), `Missing preview asset: ${previewPath}`);
    const head = fs.readFileSync(previewPath).subarray(0, 12);
    assert.equal(head.subarray(0, 4).toString("ascii"), "RIFF");
    assert.equal(head.subarray(8, 12).toString("ascii"), "WEBP");
  }

  // Verify both docked WorkspaceHeader and floating UnifiedToolbar expose back-to-home button with aria-current.
  const headerSrc = fs.readFileSync(path.join(srcRoot, "components/shell/WorkspaceHeader.tsx"), "utf8");
  const floatingToolbarSrc = fs.readFileSync(path.join(srcRoot, "components/shell/UnifiedToolbar.tsx"), "utf8");
  assert.match(headerSrc, /data-testid="header-back-home"/);
  assert.match(headerSrc, /aria-current=\{activeStudio === "overview" \? "page" : undefined\}/);
  assert.match(floatingToolbarSrc, /data-testid="toolbar-back-home"/);
  assert.match(floatingToolbarSrc, /aria-current=\{activeStudio === "overview" \? "page" : undefined\}/);

  // Verify WorkbenchShell deduplicates harnessLaunchRequest nonces via handledHarnessNonceRef.
  const shellSrc = fs.readFileSync(path.join(srcRoot, "components/shell/WorkbenchShell.tsx"), "utf8");
  assert.match(shellSrc, /handledHarnessNonceRef/);

  // Mount OverviewStudio and verify visible diagnosis evidence + project description + ARIA states.
  (globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
  const pending: Array<{ url: string; resolve: (val: any) => void }> = [];
  const state: Record<string, any> = {
    activeProjectId: "p1",
    mvtRevision: 0,
    projects: [{ id: "p1", name: "长春历史街区微更新", city: "长春", description: "兼顾风貌保护与社区活力提升。" }],
    jobs: [],
    fusedPlots: [{ plot_id: 1 }],
    stageBus: { "04": { completed: true }, "05": { completed: true, status: "completed", progress: 100 } },
    lockedTargetPlot: null,
    projectViewport: { project_id: "p1", project_version: 2 },
    enginesHud: { status: "ok", duckdb_version: "v1.4.0" },
    spatialSyntaxSummary: null,
    navigateToStudio() {},
    navigateToStage() {},
    setCopilotOpen() {},
    startTour() {},
    setGuideOpen() {},
    switchProject: async () => {},
    refreshSystemHud: async () => {},
    refreshJobs: async () => {},
  };

  const iconProxy = new Proxy({}, { get: () => () => null });
  const studioRegistry = loadTranspiledModule("store/studioRegistry.ts", {});
  const OverviewStudio = loadTranspiledModule("features/overview/OverviewStudio.tsx", {
    "react-dom": { createPortal: (tree: unknown) => tree },
    "lucide-react": iconProxy,
    "../../store/studioRegistry": studioRegistry,
    "../../store/useStudioStore": { useStudioStore: Object.assign(() => state, { getState: () => state }) },
    "../../store/layoutStore": { useLayoutStore: () => ({ shellMode: "docked", setActiveAuxTab() {} }) },
    "../../utils/uiActionBus": { executeUiAction() {} },
    "../../services/apiClient": {
      apiGet: (url: string) => new Promise((resolve) => pending.push({ url, resolve })),
      apiPost: async () => ({}),
      openInExplorer: async () => true,
      streamSSE: () => ({ abort() {} }),
    },
    "../../components/shell/ProjectCreateForm": { ProjectCreateForm: () => null },
    "../../components/ui/AppleButton": { AppleButton: "button" },
    "../../components/ui/EmptyState": { EmptyState: "div" },
    "../../components/ui/InspectorSection": { InspectorSection: "section" },
    "../../components/ui/MetricRow": { MetricRow: "div", StatusDot: () => null },
    "../delivery/deliveryShared": {
      deliveryLabels: {},
      formatBytesTabular: () => "0 B",
      readArtifacts: async () => ({ items: [], invalid: 0 }),
    },
    "./LlmUsageSummary": { LlmUsageSummary: () => null },
  }).default;

  let renderedTree: any = null;
  const doc = { nodeType: 9, addEventListener() {}, documentElement: { nodeName: "HTML" } };
  const prevWindow = (globalThis as any).window;
  const prevDocument = (globalThis as any).document;
  (globalThis as any).document = doc;
  (globalThis as any).window = { document: doc, performance, HTMLIFrameElement: class {} };
  const root = createRoot({ nodeType: 1, tagName: "DIV", nodeName: "DIV", ownerDocument: doc, addEventListener() {} });
  function Probe() {
    renderedTree = OverviewStudio({ tab: "projects", stageTarget: {} as HTMLElement, inspectorTarget: null });
    return null;
  }

  try {
    await React.act(async () => {
      root.render(React.createElement(Probe));
    });

    const fullTextBefore = collectText(renderedTree);
    assert.match(fullTextBefore, /兼顾风貌保护与社区活力提升。/);
    assert.match(fullTextBefore, /待计算 →/);

    const findDiagButton = () =>
      findNodes(renderedTree, (n) => n.type === "button" && collectText(n).startsWith("02空间诊断"))[0];
    assert.ok(findDiagButton(), "Diagnosis card button must start with 02空间诊断");
    assert.match(collectText(findDiagButton()), /进度待核验/);

    // Verify spotlight toggle and color-temperature presets expose ARIA pressed states.
    const sunToggle = findNodes(renderedTree, (n) => n.type === "button" && n.props?.["aria-label"] === "关闭聚光灯")[0];
    assert.ok(sunToggle);
    assert.equal(sunToggle.props["aria-pressed"], true);
    const warmPreset = findNodes(renderedTree, (n) => n.type === "button" && collectText(n) === "暖阳")[0];
    assert.ok(warmPreset);
    assert.equal(warmPreset.props["aria-pressed"], true);

    assert.equal(pending.length, 1);
    await React.act(async () => {
      pending[0].resolve({
        stages: {
          "04": { completed: true, reason: "句法已计算" },
          "05": { completed: false, reason: "MPI 待补数据" },
        },
      });
    });

    assert.match(collectText(findDiagButton()), /空间诊断50%句法已计算 · MPI 待补数据/);
  } finally {
    await React.act(async () => {
      root.unmount();
    });
    if (prevWindow === undefined) delete (globalThis as any).window;
    else (globalThis as any).window = prevWindow;
    if (prevDocument === undefined) delete (globalThis as any).document;
    else (globalThis as any).document = prevDocument;
  }
});
