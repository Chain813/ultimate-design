// Whole-window exit protection for unsaved settings (UDES-06):
// Tests both Electron main-process closeGuard state machine and real SettingsSheet IPC + browser beforeunload flows.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");

const repoRoot = path.resolve(__dirname, "../..");
const frontendRoot = path.join(repoRoot, "desktop/frontend");
const { createWindowCloseGuard } = require(path.join(repoRoot, "desktop/electron/closeGuard.cjs"));

const dep = (name) => require(path.join(frontendRoot, "node_modules", name));
const ts = dep("typescript");
const React = dep("react");
const { createRoot } = dep("react-dom/client");

const doc = { nodeType: 9, addEventListener() {}, removeEventListener() {}, documentElement: { nodeName: "HTML" } };
global.document = doc;
global.window = { document: doc, HTMLIFrameElement: class {} };
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = (fn) => React.act(async () => { await fn(); });

const transpiled = new Map();
function loadTs(name, deps = {}, win = {}, dom = {}) {
  const source = fs.readFileSync(path.join(frontendRoot, "src", name), "utf8");
  const { outputText } = transpiled.get(name) ?? ts.transpileModule(source, {
    fileName: name,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
  });
  transpiled.set(name, { outputText });
  const imports = {
    react: React,
    "react/jsx-runtime": dep("react/jsx-runtime"),
    "lucide-react": dep("lucide-react"),
    ...deps,
  };
  const exports = {};
  new Function("require", "exports", "window", "document", outputText)(
    (id) => {
      assert.ok(Object.hasOwn(imports, id), "unexpected dependency " + id);
      return imports[id];
    },
    exports,
    win,
    dom,
  );
  return exports;
}

const allNodes = (n) => (Array.isArray(n) ? n.flatMap(allNodes) : n?.props ? [n, ...allNodes(n.props.children)] : []);
function textOf(n) {
  if (Array.isArray(n)) return n.map(textOf).join("");
  if (n?.props) return textOf(n.props.children);
  return typeof n === "string" || typeof n === "number" ? String(n) : "";
}
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

const initialSettings = {
  status: "ok",
  model: "sample-model",
  llm_provider: "ollama",
  base_url: "http://localhost:11434",
  image_provider: "sd_webui",
  sd_url: "http://localhost:7860",
  gemini_image_model: "image-fixture",
  gemini_base_url: "https://mock.invalid",
  student_name: "示例",
  api_key_masked: "MASKED_FIXTURE",
};

function makeFakeWindow() {
  const sent = [];
  let destroyed = false;
  let minimized = false;
  let focused = 0;
  let restored = 0;
  let shown = 0;
  let closeCalls = 0;
  let crashed = false;
  const listeners = new Map();
  const win = {
    sent,
    setMinimized(v) { minimized = Boolean(v); },
    setCrashed(v) { crashed = Boolean(v); },
    setDestroyed(v) { destroyed = Boolean(v); },
    get metrics() { return { focused, restored, shown, closeCalls, destroyed }; },
    isDestroyed: () => destroyed,
    isMinimized: () => minimized,
    restore() { minimized = false; restored++; },
    show() { shown++; },
    focus() { focused++; },
    on(evt, fn) { listeners.set(evt, fn); },
    close() {
      closeCalls++;
      const event = { prevented: false, preventDefault() { this.prevented = true; } };
      const handler = listeners.get("close");
      if (handler) handler(event);
      if (!event.prevented) {
        destroyed = true;
        listeners.get("closed")?.();
      }
      return !event.prevented;
    },
    webContents: {
      isDestroyed: () => destroyed,
      isCrashed: () => crashed,
      send(channel, ...args) { sent.push({ channel, args }); },
    },
  };
  return win;
}

async function mountWithBridge(t, { withElectronCloseBridge = true } = {}) {
  const h = {
    writes: [],
    put: async () => ({ ...initialSettings, model: "edited" }),
    boundsSaved: 0,
    quitProceeded: 0,
    appQuitRequested: 0,
    beforeUnloadListeners: new Set(),
    rendererCloseListeners: new Set(),
  };

  const fakeWin = makeFakeWindow();
  const guard = createWindowCloseGuard({
    getWindow: () => fakeWin,
    onRequestRendererClose: (win) => {
      win.webContents.send("ud:window-close-requested");
      for (const fn of [...h.rendererCloseListeners]) fn();
    },
    onSaveWindowBounds: () => { h.boundsSaved++; },
    onQuitProceed: () => { h.quitProceeded++; },
    onRequestAppQuit: () => {
      h.appQuitRequested++;
      const ev = { prevented: false, preventDefault() { this.prevented = true; } };
      guard.handleBeforeQuit(ev);
      if (!ev.prevented) fakeWin.close();
    },
  });
  fakeWin.on("close", (ev) => guard.handleWindowClose(ev));
  fakeWin.on("closed", () => guard.handleWindowClosed());
  h.fakeWin = fakeWin;
  h.guard = guard;

  const udDesktop = withElectronCloseBridge
    ? {
        setUnsavedSettingsState: (dirty) => guard.setDirty(Boolean(dirty)),
        confirmWindowClose: () => guard.confirmClose(),
        cancelWindowClose: () => guard.cancelClose(),
        onWindowCloseRequested: (cb) => {
          h.rendererCloseListeners.add(cb);
          return () => h.rendererCloseListeners.delete(cb);
        },
      }
    : {};

  const win = {
    requestAnimationFrame: () => 1,
    cancelAnimationFrame() {},
    udDesktop,
    location: { hash: "" },
    addEventListener(type, fn) {
      if (type === "beforeunload") h.beforeUnloadListeners.add(fn);
    },
    removeEventListener(type, fn) {
      if (type === "beforeunload") h.beforeUnloadListeners.delete(fn);
    },
  };
  const dom = { activeElement: null, contains: () => false };
  const api = {
    apiGet: async () => initialSettings,
    apiPut: async (_url, data) => {
      h.writes.push(data);
      return h.put();
    },
    apiPost: async () => ({ ok: true }),
  };

  const storeMod = loadTs(
    "store/useStudioStore.ts",
    {
      zustand: dep("zustand"),
      "./studioRegistry": loadTs("store/studioRegistry.ts"),
      "./layoutStore": { useLayoutStore: { getState: () => ({ setAuxOpen() {}, setActiveAuxTab() {}, openAuxTab() {} }) } },
      "../services/apiClient": api,
    },
    win,
    dom,
  );
  storeMod.useStudioStore.setState({
    refreshSystemHud: async () => {},
    refreshUrbanDrawState: async () => {},
    settingsOpen: true,
    urbanDrawSession: null,
    urbanDrawWallet: null,
    introVisible: false,
    tourActive: false,
  });

  const deps = {
    "../../store/useStudioStore": storeMod,
    "../../services/apiClient": api,
    "../../utils/metrics": {
      extractUrlOrigin: (url) => { try { return new URL(url).origin; } catch { return ""; } },
      trapFocusOnKeyDown() {},
    },
    "../../utils/textModelCatalog": loadTs("utils/textModelCatalog.ts"),
    "../../store/updateState": {
      useUpdateState: () => ({}),
      updateMonitor: { refresh: async () => ({}) },
    },
    "./UrbanDrawLedger": { UrbanDrawLedger: "ledger" },
    "./HarnessLedgerSection": { HarnessLedgerSection: () => null },
    "../ui": { AppleButton: "button" },
    "./settingsDraft": loadTs("components/shell/settingsDraft.ts"),
  };

  const { SettingsSheet } = loadTs("components/shell/SettingsSheet.tsx", deps, win, dom);
  const root = createRoot({ nodeType: 1, tagName: "DIV", nodeName: "DIV", ownerDocument: doc, addEventListener() {} });
  t.after(() => act(() => root.unmount()));

  function Host() {
    h.tree = SettingsSheet();
    return null;
  }
  await act(() => root.render(React.createElement(Host)));

  h.state = storeMod.useStudioStore.getState;
  h.find = (id) => allNodes(h.tree).find(({ props: p }) => [p["data-testid"], p["aria-label"], p.id, p.placeholder].includes(id))?.props;
  h.click = (id) => act(() => { const p = h.find(id); assert.ok(p, id); p.onClick({ stopPropagation() {} }); });
  h.edit = (id, value) => act(() => h.find(id).onChange({ target: { value } }));
  h.confirm = () => allNodes(h.tree).find((n) => n.props.role === "alertdialog");
  h.save = () => act(() => { allNodes(h.tree).find((n) => n.type === "form").props.onSubmit({ preventDefault() {} }); });
  h.dirty = async () => {
    await h.click("settings-change-text");
    await h.edit("settings-llm-model", "edited");
  };
  h.fireBeforeUnload = () => {
    const ev = { defaultPrevented: false, returnValue: undefined, preventDefault() { this.defaultPrevented = true; } };
    for (const fn of [...h.beforeUnloadListeners]) fn(ev);
    return ev;
  };
  return h;
}

// ---------------------------------------------------------------------------
// 1. Electron Main-Process Close Guard State Machine
// ---------------------------------------------------------------------------

test("Electron closeGuard: clean exit closes immediately without prompt and saves window bounds", () => {
  const win = makeFakeWindow();
  let boundsSaved = 0;
  let quitProceeded = 0;
  const guard = createWindowCloseGuard({
    getWindow: () => win,
    onSaveWindowBounds: () => { boundsSaved++; },
    onQuitProceed: () => { quitProceeded++; },
  });
  win.on("close", (ev) => guard.handleWindowClose(ev));
  win.on("closed", () => guard.handleWindowClosed());

  const closed = win.close();
  assert.equal(closed, true);
  assert.equal(win.sent.length, 0);
  assert.equal(boundsSaved, 1);

  const quitEvent = { prevented: false, preventDefault() { this.prevented = true; } };
  guard.handleBeforeQuit(quitEvent);
  assert.equal(quitEvent.prevented, false);
  assert.equal(quitProceeded, 1);
});

test("Electron closeGuard: dirty before-quit prevents sidecar teardown until user confirms", () => {
  const win = makeFakeWindow();
  win.setMinimized(true);
  let quitProceeded = 0;
  let appQuitRequested = 0;
  const guard = createWindowCloseGuard({
    getWindow: () => win,
    onQuitProceed: () => { quitProceeded++; },
    onRequestAppQuit: () => {
      appQuitRequested++;
      const ev = { prevented: false, preventDefault() { this.prevented = true; } };
      guard.handleBeforeQuit(ev);
      assert.equal(ev.prevented, false);
    },
  });
  guard.setDirty(true);

  const quitEv = { prevented: false, preventDefault() { this.prevented = true; } };
  const res = guard.handleBeforeQuit(quitEv);
  assert.equal(res.prevented, true);
  assert.equal(quitEv.prevented, true);
  assert.equal(quitProceeded, 0, "sidecar must remain alive while user decides or saves");
  assert.equal(win.metrics.restored, 1);
  assert.equal(win.metrics.focused, 1);
  assert.equal(win.sent.length, 1);
  assert.equal(win.sent[0].channel, "ud:window-close-requested");

  // User cancels -> stays open and dirty
  guard.cancelClose();
  assert.equal(guard.getState().dirty, true);
  assert.equal(guard.getState().quitPending, false);
  assert.equal(quitProceeded, 0);

  // User triggers quit again and confirms -> app quits and stops sidecar
  const quitEv2 = { prevented: false, preventDefault() { this.prevented = true; } };
  guard.handleBeforeQuit(quitEv2);
  assert.equal(quitEv2.prevented, true);
  guard.confirmClose();
  assert.equal(appQuitRequested, 1);
  assert.equal(quitProceeded, 1);
});

test("Electron closeGuard: crashed webContents or relaunch never deadlocks window close", () => {
  const win = makeFakeWindow();
  const guard = createWindowCloseGuard({ getWindow: () => win });
  win.on("close", (ev) => guard.handleWindowClose(ev));
  guard.setDirty(true);
  win.setCrashed(true);
  assert.equal(win.close(), true);

  const win2 = makeFakeWindow();
  const guard2 = createWindowCloseGuard({ getWindow: () => win2 });
  win2.on("close", (ev) => guard2.handleWindowClose(ev));
  guard2.setDirty(true);
  guard2.allowImmediateExit();
  assert.equal(win2.close(), true);
});

// ---------------------------------------------------------------------------
// 2. Integrated SettingsSheet + Electron Window Close Flows (all 4+ paths)
// ---------------------------------------------------------------------------

test("Flow 1 (Clean & already-saved exit): closes immediately with zero prompt", async (t) => {
  const h = await mountWithBridge(t, { withElectronCloseBridge: true });
  assert.equal(h.guard.getState().dirty, false);

  // Edit then manually save -> clean again
  await h.dirty();
  assert.equal(h.guard.getState().dirty, true);
  await h.save();
  assert.equal(h.guard.getState().dirty, false);

  // Close window -> no prompt, closes immediately
  let closed = false;
  await act(() => { closed = h.fakeWin.close(); });
  assert.equal(closed, true);
  assert.equal(h.confirm(), undefined);
  assert.equal(h.boundsSaved, 1);
  assert.equal(h.writes.length, 1);
});

test("Flow 2 (Dirty -> Cancel exit): blocks close, shows 3-way prompt, Continue keeps edits and window open", async (t) => {
  const h = await mountWithBridge(t, { withElectronCloseBridge: true });
  await h.dirty();
  assert.equal(h.guard.getState().dirty, true);

  let closed = true;
  await act(() => { closed = h.fakeWin.close(); });
  assert.equal(closed, false, "dirty window close must be intercepted");
  assert.ok(h.confirm(), "confirmation dialog must appear");
  assert.match(textOf(h.confirm()), /放弃并退出/);
  assert.match(textOf(h.confirm()), /保存并退出/);

  // User clicks Continue Editing
  await h.click("settings-continue");
  assert.equal(h.confirm(), undefined);
  assert.equal(h.fakeWin.metrics.destroyed, false);
  assert.equal(h.find("settings-llm-model").value, "edited");
  assert.equal(h.guard.getState().dirty, true);
  assert.equal(h.writes.length, 0);

  // Attempting to close again still intercepts
  let closedAgain = true;
  await act(() => { closedAgain = h.fakeWin.close(); });
  assert.equal(closedAgain, false);
  assert.ok(h.confirm());
});

test("Flow 3 (Dirty -> Discard & exit): skips save API and closes window cleanly", async (t) => {
  const h = await mountWithBridge(t, { withElectronCloseBridge: true });
  await h.dirty();

  await act(() => { h.fakeWin.close(); });
  assert.ok(h.confirm());
  assert.equal(h.fakeWin.metrics.destroyed, false);

  await h.click("settings-discard");
  assert.equal(h.writes.length, 0);
  assert.equal(h.fakeWin.metrics.destroyed, true);
  assert.equal(h.boundsSaved, 1);
});

test("Flow 4a (Dirty -> Save & exit succeeds): waits for single confirmed PUT before closing", async (t) => {
  const h = await mountWithBridge(t, { withElectronCloseBridge: true });
  const gate = deferred();
  h.put = () => gate.promise;
  await h.dirty();

  await act(() => { h.fakeWin.close(); });
  assert.ok(h.confirm());

  // Click Save & Exit (even twice -> only 1 PUT)
  const saveClick = h.find("settings-save-close").onClick;
  await act(() => { saveClick(); saveClick(); });
  assert.equal(h.writes.length, 1);
  assert.equal(h.writes[0].model, "edited");
  assert.equal(h.fakeWin.metrics.destroyed, false, "must NOT close before save resolves");

  await act(() => gate.resolve({ ...initialSettings, model: "edited" }));
  assert.equal(h.fakeWin.metrics.destroyed, true, "window closes once save succeeds");
  assert.equal(h.boundsSaved, 1);
});

test("Flow 4b (Dirty -> Save & exit FAILS): NEVER silently closes, preserves draft, surfaces error", async (t) => {
  const h = await mountWithBridge(t, { withElectronCloseBridge: true });
  await h.dirty();

  for (const failingPut of [
    async () => ({ status: "error" }),
    async () => { throw new Error("disk full"); },
  ]) {
    h.put = failingPut;
    let closed = true;
    await act(() => { closed = h.fakeWin.close(); });
    assert.equal(closed, false);
    assert.ok(h.confirm());

    await h.click("settings-save-close");
    assert.equal(h.fakeWin.metrics.destroyed, false, "failed save MUST keep window open");
    assert.equal(h.confirm(), undefined, "alertdialog dismisses to show inline error");
    assert.equal(h.state().settingsOpen, true, "SettingsSheet remains open");
    assert.equal(h.find("settings-llm-model").value, "edited", "unsaved draft preserved");
    assert.match(textOf(h.tree), /保存失败/);
    assert.equal(h.guard.getState().dirty, true, "guard stays dirty after failed save");
    assert.equal(h.guard.getState().awaitingDecision, false);
  }
  assert.equal(h.writes.length, 2);
});

test("Flow 5 (Browser / legacy-shell beforeunload fallback): guards only when dirty, cleans up on save", async (t) => {
  const h = await mountWithBridge(t, { withElectronCloseBridge: false });

  // Clean state: beforeunload NOT prevented
  const evClean = h.fireBeforeUnload();
  assert.equal(evClean.defaultPrevented, false);
  assert.equal(evClean.returnValue, undefined);

  // Dirty state: beforeunload prevented
  await h.dirty();
  const evDirty = h.fireBeforeUnload();
  assert.equal(evDirty.defaultPrevented, true);
  assert.equal(evDirty.returnValue, "");

  // Save succeeds: beforeunload detached again
  await h.save();
  const evSaved = h.fireBeforeUnload();
  assert.equal(evSaved.defaultPrevented, false);
  assert.equal(evSaved.returnValue, undefined);
});

test("Static wiring contract: main.cjs and preload.cjs expose & wire windowCloseGuard", () => {
  const mainSrc = fs.readFileSync(path.join(repoRoot, "desktop/electron/main.cjs"), "utf8");
  const preloadSrc = fs.readFileSync(path.join(repoRoot, "desktop/electron/preload.cjs"), "utf8");

  assert.match(mainSrc, /createWindowCloseGuard/);
  assert.match(mainSrc, /ud:unsaved-settings-state/);
  assert.match(mainSrc, /ud:confirm-window-close/);
  assert.match(mainSrc, /ud:cancel-window-close/);
  assert.match(mainSrc, /windowCloseGuard\.handleWindowClose/);
  assert.match(mainSrc, /windowCloseGuard\.handleBeforeQuit/);

  assert.match(preloadSrc, /setUnsavedSettingsState/);
  assert.match(preloadSrc, /confirmWindowClose/);
  assert.match(preloadSrc, /cancelWindowClose/);
  assert.match(preloadSrc, /onWindowCloseRequested/);
});
