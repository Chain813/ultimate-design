// node --test tests/desktop/studio_navigation.cjs
// Exercise the shell's actual JSX callbacks and keyboard bindings without starting the app.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../desktop/frontend");
const dep = (name) => require(path.join(root, "node_modules", name));
const ts = dep("typescript");

function load(file, modules = {}, win = {}) {
  const src = fs.readFileSync(path.join(root, "src", file), "utf8");
  const { outputText } = ts.transpileModule(src, { fileName: file, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
  } });
  const imports = { "react/jsx-runtime": dep("react/jsx-runtime"), ...modules };
  const exports = {};
  new Function("require", "exports", "window", "HTMLElement", "document", outputText)((id) => {
    assert.ok(Object.hasOwn(imports, id), "Unexpected dependency: " + id);
    return imports[id];
  }, exports, win, class {}, {querySelector:()=>null});
  return exports;
}

const registry = load("store/studioRegistry.ts");
const routes = {
  site: ["intake", "audit", "documents"],
  diagnosis: ["syntax", "targeting", "massing"],
  strategy: ["vision", "negotiation", "matrix"],
  masterplan: ["landuse", "systems"],
  studio: ["aigc", "detail"],
  delivery: ["atlas", "guideline", "phasing", "hearing"],
};
const shortcutOrder = ["overview", ...Object.keys(routes), "nano-banana"];

test("all existing tabs, stage destinations and legacy hashes retain their meanings", () => {
  const { STUDIOS, resolveStudioHash: parse, studioToHash: hash, STAGE_STUDIOS } = registry;
  assert.deepEqual(STUDIOS.map(({ id }) => id), Object.keys(routes));
  for (const { id, tabs } of STUDIOS) {
    assert.deepEqual(tabs.map((tab) => tab.id), routes[id]);
    for (const { id: tab } of tabs) {
      assert.equal(hash(id, tab), "#/" + id + "/" + tab);
      assert.deepEqual(parse(hash(id, tab)), { studio: id, tab });
      assert.deepEqual(parse("#/" + id + "?tab=" + tab), { studio: id, tab });
    }
  }
  const legacy = {
    "wb1/assets": "00", "wb1/diagnosis": "05", "wb2/strategy": "06", "wb2/master-plan": "08",
    "wb3/systems": "09", "wb2/detail": "10", "wb3/timing": "11", "wb3/guideline": "12",
    "wb3/delivery": "13", "wb1/datav": "14", "wb2/aigc": "15", "wb3/skills": "16",
  };
  for (const [route, stage] of Object.entries(legacy)) assert.deepEqual(parse("#/" + route), STAGE_STUDIOS[stage]);
  assert.deepEqual(parse("#/home"), {studio:"overview"});
  assert.deepEqual(parse("#/delivery"),STAGE_STUDIOS["13"]);
  assert.deepEqual(parse("#/wb3"),STAGE_STUDIOS["13"]);
  assert.equal(hash("delivery"),"#/delivery/atlas");
  assert.deepEqual(parse("#/nano-banana"), {studio:"nano-banana", tab:"image"});
  assert.deepEqual(parse("#/nano-banana/video"), {studio:"nano-banana", tab:"video"});
  assert.equal(hash("datav-popout"), null);
});

test("real App keydown keeps Ctrl+0–7, Ctrl+O and hashchange destinations", () => {
  const effects = [], listeners = {}, visits = [];
  const state = { activeStudio:"overview", introVisible:true, navigateToStudio:(...args) => visits.push(args) };
  state.copilotOpen = false;
  state.inspectorOpen = false;
  state.setCopilotOpen = value => {state.copilotOpen=value;};
  state.setInspectorOpen = value => {state.inspectorOpen=value;};
  const useStudioStore = Object.assign((selector) => selector(state), {getState:() => state});
  const win = {
    location:{hash:""}, udDesktop:{whenBackendReady:async () => false},
    addEventListener:(type, fn) => {listeners[type] = fn;}, removeEventListener:() => {},
  };
  const app = load("App.tsx", {
    react:{ ...dep("react"), useCallback:f=>f, useEffect:f=>effects.push(f), useRef:value=>({current:value}),
      useState:value=>[typeof value === "function" ? value() : value, () => {}] },
    "./components/intro/DesertRingIntro":{}, "./components/shell/AutoUpdateBanner":{},
    "./components/shell/WorkbenchShell":{}, "./services/apiClient":{},
    "./store/updateState":{updateMonitor:{confirmBoot() {}}},
    "./store/studioRegistry":registry, "./store/useStudioStore":{useStudioStore},
  }, win);
  app.App();
  const cleanups = effects.map((f) => f());
  state.introVisible = false;
  shortcutOrder.forEach((id, i) => {
    let handled = false;
    listeners.keydown({ctrlKey:true, key:String(i), preventDefault:() => {handled = true;}});
    assert.ok(handled);
    assert.deepEqual(visits.pop(), [id]);
  });
  listeners.keydown({ctrlKey:true,key:"o",preventDefault(){}});
  assert.deepEqual(visits.pop(), ["site","intake"]);
  listeners.keydown({ctrlKey:true,key:"/",preventDefault(){}});
  assert.equal(state.copilotOpen,true);
  assert.equal(state.inspectorOpen,false);
  listeners.keydown({ctrlKey:true,key:"i",preventDefault(){}});
  assert.equal(state.inspectorOpen,true);
  listeners.keydown({key:"Escape",preventDefault(){}});
  assert.equal(state.copilotOpen,false);
  assert.equal(state.inspectorOpen,true);
  win.location.hash = "#/wb2/detail";
  listeners.hashchange();
  assert.deepEqual(visits.pop(), ["studio","detail"]);
  cleanups.forEach((fn) => fn?.());
});

function buttons(node) {
  if (Array.isArray(node)) return node.flatMap(buttons);
  if (!node?.props) return [];
  return node.type === "button" ? [node.props] : buttons(node.props.children);
}

function fixture() {
  const state = {
    activeStudio:"overview", activeInspectorTab:"projects", sidebarCollapsed:false,
    inspectorOpen:false, copilotOpen:false, stageBus:{}, fusedPlots:[], fusedPlotsGeojson:null,
    navigateToStudio:(id, tab) => {state.activeStudio = id; state.activeInspectorTab = tab;},
    setSettingsOpen:(value) => {state.settingsOpen = value;},
    setInspectorOpen:(value) => {state.inspectorOpen = value;},
  };
  const deps = {"../../store/studioRegistry":registry, "../../store/useStudioStore":{useStudioStore:() => state}};
  const {FloatingSidebar} = load("components/shell/FloatingSidebar.tsx", {
    ...deps, "lucide-react":dep("lucide-react"),
  });
  const {InspectorDrawer} = load("components/shell/InspectorDrawer.tsx", {
    ...deps, "../ui/SegmentedControl":{SegmentedControl:"segment"},
  });
  const tree = () => FloatingSidebar({sidebarRef:null});
  const sidebar = () => buttons(tree());
  const find = (name) => sidebar().find((b) => b["aria-label"] === name || b.title === name);
  return {state, sidebar, find, tree, drawer:() => InspectorDrawer({})};
}

test("five task categories route directly, plus an independent fixed Nano Banana entry", () => {
  const {state, sidebar, find} = fixture();
  const targets = {
    "项目概览":["overview","projects"], "数据与底图":["site","intake"], "分析与策略":["diagnosis","syntax"],
    "设计与对比":["studio","aigc"], "成果交付":["delivery","atlas"], "Nano Banana 画室":["nano-banana","image"],
  };
  assert.deepEqual(sidebar().filter((b) => b["aria-label"] in targets).map((b) => b["aria-label"]), Object.keys(targets));
  for (const [name, destination] of Object.entries(targets)) {
    state.inspectorOpen = false;
    state.copilotOpen = true;
    const link = find(name);
    assert.equal(state.inspectorOpen, false, "render must not reopen the inspector");
    link.onClick();
    assert.deepEqual([state.activeStudio,state.activeInspectorTab], destination);
    assert.equal(state.inspectorOpen,!["site","studio","nano-banana"].includes(destination[0]));
    assert.equal(state.copilotOpen,true);
    assert.equal(find(name)["aria-current"], "page");
  }
  assert.equal(find("Nano Banana 画室")["data-testid"], "sidebar-nano-banana");
});

test("all task actions work with the inspector hidden and either sidebar width", () => {
  const {state, find, drawer} = fixture();
  const expected = [["overview"],["site"],["diagnosis","strategy"],["studio","masterplan"],["delivery"]];
  assert.deepEqual(registry.TASK_GROUPS.map((g) => g.studios.map((s) => s.id)), expected);
  for (const compact of [true,false]) {
    state.sidebarCollapsed = compact;
    for (const group of [...registry.TASK_GROUPS, {studios:[registry.NANO_TOOL]}]) {
      state.activeStudio = group.studios[0].id;
      state.activeInspectorTab = group.studios[0].tabs[0].id;
      for (const {id,tabs} of group.studios) for (const task of tabs) {
        state.inspectorOpen = false;
        assert.equal(drawer().props.hidden, true);
        const link = find(task.title);
        assert.ok(link, task.title);
        assert.ok(compact ? link.children.length === 2 : link.children === task.title);
        link.onClick();
        assert.deepEqual([state.activeStudio,state.activeInspectorTab], [id,task.id]);
        assert.equal(find(task.title)["aria-current"], "step");
        assert.ok(find(task.title).title.includes(" → " + task.title + " → "));
        assert.equal(drawer().props.hidden,["studio","nano-banana"].includes(id) || ["intake","documents"].includes(task.id));
      }
    }
  }
});

test("real store, context controls and inspector are independent and never substitute AI for the task panel", () => {
  const {useStudioStore} = load("store/useStudioStore.ts", {
    zustand:dep("zustand"), "../services/apiClient":{}, "./studioRegistry":registry,
  },{location:{hash:""}});
  const get = useStudioStore.getState;
  const deps = {
    "../../store/studioRegistry":registry,"../../store/useStudioStore":{useStudioStore:get},
    "lucide-react":dep("lucide-react"),
  };
  const {ContextTools} = load("components/shell/UnifiedToolbar.tsx",{
    ...deps, react:{useEffect(){}}, "../../services/apiClient":{},
    "../../store/updateState":{useUpdateState:()=>({})},
    "../ui/AppleButton":{AppleButton:"button"},"./ProjectSwitcherMenu":{},
  });
  const {InspectorDrawer} = load("components/shell/InspectorDrawer.tsx",{
    ...deps,"../ui/SegmentedControl":{SegmentedControl:"segment"},
  });
  const toggle=()=>buttons(ContextTools({})).find(b=>b["data-testid"]==="toolbar-copilot");
  for(const folded of [true,false]) {
    get().setInspectorOpen(!folded);
    assert.equal(toggle()["aria-expanded"],false);
    toggle().onClick();
    assert.equal(get().copilotOpen,true);
    assert.equal(InspectorDrawer({}).props.hidden,folded);
    assert.ok(!JSON.stringify(InspectorDrawer({})).includes("AI 助手"));
    get().setInspectorOpen(folded);
    assert.equal(get().copilotOpen,true);
    toggle().onClick();
    assert.equal(get().copilotOpen,false);
    assert.equal(get().inspectorOpen,folded);
    get().setInspectorPaneMode("copilot");
    assert.equal(get().copilotOpen,true);
    assert.equal(get().inspectorOpen,folded);
    get().setCopilotOpen(false);
  }
});

test("the warm independent tool sits above real settings in both sidebar widths", () => {
  const {state, sidebar, find, tree} = fixture();
  for (const compact of [true,false]) {
    state.sidebarCollapsed = compact;
    state.settingsOpen = false;
    const [tool, settings] = sidebar().slice(-2);
    assert.equal(tool["data-testid"],"sidebar-nano-banana");
    assert.equal(settings["data-testid"],"sidebar-settings");
    assert.equal(settings["aria-haspopup"],"dialog");
    assert.match(tool.className,/rounded-full/);
    assert.match(tool.className,/focus-visible:outline/);
    assert.match(settings.className,/focus-visible:outline/);
    assert.ok(!JSON.stringify(tree()).includes("工作室整体进度"));
    assert.equal(tool.className.includes("w-9 justify-center"),compact);
    tool.onClick();
    assert.equal(find("Nano Banana 画室")["aria-current"],"page");
    settings.onClick();
    assert.equal(state.settingsOpen,true);
    assert.deepEqual([state.activeStudio,state.activeInspectorTab],["nano-banana","image"]);
  }
});

test("missing-data shortcuts require a loaded empty collection or known plots without a lock", () => {
  const {state, find} = fixture();
  Object.assign(state, {activeStudio:"studio", activeInspectorTab:"detail"});
  assert.equal(find("导入地块数据"), undefined);
  state.fusedPlotsGeojson = {type:"FeatureCollection", features:[]};
  state.loading = true;
  assert.equal(find("导入地块数据"), undefined);
  state.loading = false;
  find("导入地块数据").onClick();
  assert.deepEqual([state.activeStudio,state.activeInspectorTab], ["site","intake"]);
  Object.assign(state, {activeStudio:"studio", activeInspectorTab:"detail", fusedPlots:[{plot_id:"a"}]});
  assert.equal(find("导入地块数据"), undefined);
  state.lockedTargetPlot = state.fusedPlots[0];
  assert.equal(find("选择对比地块"), undefined);
  state.lockedTargetPlot = null;
  find("选择对比地块").onClick();
  assert.deepEqual([state.activeStudio,state.activeInspectorTab], ["diagnosis","targeting"]);
});
