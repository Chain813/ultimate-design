// Offline React + Zustand identity regressions. All accounts and amounts are synthetic.
// Run from repo root with: node --test tests/desktop/urban_draw_identity.cjs
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve("desktop/frontend");
const candidate = path.resolve(__dirname, "../../desktop/frontend/src");
const dep = id => require(path.join(root, "node_modules", id));
const ts = dep("typescript"), React = dep("react"), { createRoot } = dep("react-dom/client");
const doc = { nodeType: 9, addEventListener() {}, removeEventListener() {}, documentElement: { nodeName: "HTML" } };
global.document = doc;
global.window = { document: doc, HTMLIFrameElement: class {} };
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => { await fn(); });
const all = node => Array.isArray(node) ? node.flatMap(all) :
  node?.props ? [node, ...all(node.props.children)] : [];
const text = node => Array.isArray(node) ? node.map(text).join("") : node?.props ?
  text(node.props.children) : typeof node === "string" || typeof node === "number" ? String(node) : "";
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}
const compiled = new Map();
const storePath = "store/useStudioStore.ts";
const sheetPath = "components/shell/SettingsSheet.tsx";
function load(name, deps = {}, win = {}, dom = {}) {
  if (!compiled.has(name)) {
    const src = name === storePath || name === sheetPath ? candidate : path.join(root, "src");
    const source = fs.readFileSync(path.join(src, name), "utf8");
    const { outputText } = ts.transpileModule(source, {
      fileName: name, compilerOptions: {
        module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
      },
    });
    compiled.set(name, outputText);
  }
  const imports = { react: React, "react/jsx-runtime": dep("react/jsx-runtime"), "lucide-react": dep("lucide-react"), ...deps };
  const out = {};
  new Function("require", "exports", "window", "document", compiled.get(name))(id => {
    assert.ok(Object.hasOwn(imports, id), "Unexpected dependency: " + id);
    return imports[id];
  }, out, win, dom);
  return out;
}
const session = id => ({
  connected: !!id, device_id: id ? "fixture-" + id : "", device_name: id ? "Device-" + id : "",
  email_masked: id ? id + "***" : "", username: id || "",
});
const wallet = id => ({
  ...session(id), auth_mode: "device", available: !!id, balance_yuan: id === "A" ? "10.0101" : "20.0202",
});
async function mount(t) {
  const env = { active: "A", wallet: async () => wallet(env.active), shell: () => session(env.active),
    session: () => session(env.active), probe: async () => ({ ok: true, balance_yuan: "88.8888" }) };
  const win = { requestAnimationFrame: () => 1, cancelAnimationFrame() {}, setTimeout: () => 1, clearTimeout() {},
    udDesktop: { getUrbanDrawAccount: async () => env.shell(), disconnectUrbanDraw: async () => {
      env.active = null;
      return { ok: true, remoteRevoked: true };
    } }, location: { hash: "" } };
  const dom = { activeElement: null, contains: () => false };
  const api = {
    apiGet: async url => {
      assert.equal(url, "/api/v1/system/settings");
      return { status: "ok", image_provider: "gemini", gemini_base_url: "https://mock.invalid",
        llm_provider: "ollama", base_url: "http://localhost:11434", model: "fixture" };
    },
    apiPost: async url => {
      assert.equal(url, "/api/v1/system/settings/test-image");
      return env.probe();
    },
    getUrbanDrawSession: async () => env.session(),
    getUrbanDrawWallet: async () => env.wallet(),
  };
  const mod = load(storePath, {
    zustand: dep("zustand"), "./studioRegistry": load("store/studioRegistry.ts"),
    "./layoutStore": { useLayoutStore: { getState: () => ({ setAuxOpen() {}, setActiveAuxTab() {}, openAuxTab() {} }) } },
    "../services/apiClient": api,
  }, win, dom);
  const store = mod.useStudioStore;
  store.setState({ settingsOpen: true, introVisible: false, tourActive: false, refreshSystemHud: async () => {} });
  const { SettingsSheet } = load(sheetPath, {
    "../../store/useStudioStore": mod, "../../services/apiClient": api,
    "../../utils/metrics": {
      extractUrlOrigin: url => { try { return new URL(url).origin; } catch { return ""; } }, trapFocusOnKeyDown() {},
    },
    "../../utils/textModelCatalog": load("utils/textModelCatalog.ts"),
    "../../store/updateState": { useUpdateState: () => ({}), updateMonitor: { refresh: async () => ({}) } },
    "./UrbanDrawLedger": { UrbanDrawLedger: "ledger" },
    "./HarnessLedgerSection": { HarnessLedgerSection: () => null },
    "../ui": { AppleButton: "button" },
    "./settingsDraft": load("components/shell/settingsDraft.ts"),
  }, win, dom);
  const app = createRoot({ nodeType: 1, tagName: "DIV", nodeName: "DIV", ownerDocument: doc, addEventListener() {} });
  let tree;
  function Host() { tree = SettingsSheet(); return null; }
  t.after(() => act(() => app.unmount()));
  const find = id => all(tree).find(n => n.props["data-testid"] === id);
  env.show = (device, expectedWallet) => {
    const v = text(find("urbandraw-device-auth-card"));
    for (const id of ["A", "B"]) {
      assert.equal(v.includes("Device-" + id), id === device);
      assert.equal(v.includes(id + "***"), id === device);
    }
    const ledger = all(tree).find(n => n.type === "ledger");
    assert.equal(ledger?.props.wallet.balance_yuan, expectedWallet ? wallet(expectedWallet).balance_yuan : undefined);
    if (!expectedWallet) assert.equal(store.getState().urbanDrawWallet, null);
  };
  env.click = id => act(() => {
    const target = find(id);
    assert.ok(target, id);
    assert.ok(!target.props.disabled, id + " unavailable");
    target.props.onClick({ stopPropagation() {} });
  });
  env.text = () => text(tree);
  env.refresh = () => act(() => store.getState().refreshUrbanDrawState());
  env.begin = async () => {
    let task;
    await act(() => { task = store.getState().refreshUrbanDrawState(); });
    return { task };
  };
  env.close = () => act(() => store.getState().setSettingsOpen(false));
  env.open = () => act(() => store.getState().setSettingsOpen(true));
  env.raw = store.getState;
  await act(() => app.render(React.createElement(Host)));
  return env;
}
test("A → B wallet failure clears A; only a fresh B result restores the balance", async t => {
  const h = await mount(t);
  h.show("A", "A");
  await h.close();
  h.active = "B";
  h.wallet = async () => { throw Error("Synthetic timeout"); };
  await h.open();
  h.show("B", null);
  h.wallet = async () => wallet("B");
  await h.refresh();
  h.show("B", "B");
});
test("A response cannot overwrite B; pending and unannounced mid-flight changes stay unconfirmed", async t => {
  const h = await mount(t);
  const incoming = deferred();
  h.wallet = () => incoming.promise;
  const first = await h.begin();
  h.show(null, null);
  h.active = "B";
  h.wallet = async () => wallet("B");
  await h.refresh();
  h.show("B", "B");
  await act(() => { incoming.resolve(wallet("A")); return first.task; });
  h.show("B", "B");
  const late = deferred();
  h.wallet = () => late.promise;
  const second = await h.begin();
  h.active = "A";
  await act(() => { late.resolve(wallet("B")); return second.task; });
  h.show(null, null);
  h.wallet = async () => wallet("A");
  await h.refresh();
  h.show("A", "A");
});
test("failed metadata, missing device id and shell disagreement never expose money", async t => {
  const h = await mount(t);
  h.session = () => { throw Error("Synthetic sidecar failure"); };
  await h.refresh();
  h.show(null, null);
  h.session = () => ({ ...session("A"), device_id: "" });
  await h.refresh();
  h.show(null, null);
  h.session = () => session("A");
  h.shell = () => session("B");
  await h.refresh();
  h.show(null, null);
  h.shell = () => session("A");
  await h.refresh();
  h.show("A", "A");
});
test("unavailable, expired, mode or label mismatch do not unlock ledger; manual access stays separate", async t => {
  const h = await mount(t);
  for (const item of [{ ...wallet("A"), available: false }, { ...wallet("A"), auth_expired: true },
    { ...wallet("A"), auth_mode: "manual_key" }, wallet("B")]) {
    h.wallet = async () => item;
    await h.refresh();
    h.show("A", null);
  }
  h.active = null;
  h.wallet = async () => ({ ...wallet("M"), auth_mode: "manual_key" });
  await h.refresh();
  h.show(null, "M");
  h.wallet = async () => wallet("A");
  await h.refresh();
  h.show(null, null);
});
test("explicit disconnect alone clears current identity and any unsynced sidecar", async t => {
  const h = await mount(t);
  h.show("A", "A");
  await h.click("urbandraw-disconnect-btn");
  h.show(null, null);
  h.session = () => session("A");
  h.wallet = async () => wallet("A");
  await h.refresh();
  h.show(null, null);
});
test("late session or wallet callback after logout cannot revive the old account", async t => {
  const h = await mount(t);
  const late = deferred();
  h.wallet = () => late.promise;
  const first = await h.begin();
  h.active = null;
  h.wallet = async () => wallet(null);
  const second = await h.begin();
  await act(() => { late.resolve(wallet("A")); return Promise.all([first.task, second.task]); });
  h.show(null, null);
});
test("image connectivity is not an independently authorized account balance", async t => {
  const h = await mount(t);
  await h.click("settings-change-image");
  await h.click("test-image-conn-btn");
  assert.ok(h.text().includes("生图接口连接正常"));
  assert.ok(!h.text().includes("88.8888"));
  await h.click("urbandraw-disconnect-btn");
  assert.ok(!h.text().includes("88.8888"));
  h.show(null, null);
});
