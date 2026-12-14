// node tests/desktop/white_model_picker.cjs
// Exercise the real Stage 15 hook and JSX callbacks with React's scheduler, no DOM UI,
// no Electron profile, network, sidecar, or image-generation service.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {test} = require("node:test");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep = id => require(path.join(frontend, "node_modules", id));
const ts = dep("typescript");
const React = dep("react");
const {createRoot} = dep("react-dom/client");
const act = callback => React.act(async () => { await callback(); });
const doc = {nodeType:9, addEventListener(){}, documentElement:{nodeName:"HTML"}};
global.document = doc;
global.window = Object.assign(new EventTarget(), {
  document:doc, HTMLIFrameElement:class {}, requestAnimationFrame:fn => fn(), setInterval, clearInterval,
});
// Node treats a boolean capture argument differently when removing DOM-style listeners.
window.removeEventListener = (name, fn, capture) =>
  EventTarget.prototype.removeEventListener.call(window, name, fn, {capture:!!capture});
global.IS_REACT_ACT_ENVIRONMENT = true;

function load(file, deps) {
  const src = fs.readFileSync(path.join(frontend, "src/features/studio", file), "utf8");
  const {outputText} = ts.transpileModule(src, {fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, jsx:ts.JsxEmit.ReactJSX,
  }});
  const out = {};
  const imports = {...deps, react:React, "react/jsx-runtime":dep("react/jsx-runtime"),
    "react-dom":{createPortal:tree => tree}, "lucide-react":{}, "../../components/ui":{}};
  new Function("require", "exports", outputText)(id => {
    assert.ok(id in imports, "Unexpected dependency " + id);
    return imports[id];
  }, out);
  return out;
}

const {WhiteModelPickerModal} = load("WhiteModelPickerModal.tsx");
const {AigcInspectorPanel} = load("AigcInspectorPanel.tsx");
const find = (el, predicate) => {
  if (Array.isArray(el)) return el.map(child => find(child, predicate)).find(Boolean);
  if (!el?.props) return;
  return predicate(el) ? el.props : find(el.props.children, predicate);
};

async function fixture(t) {
  const requests = [], renders = [];
  const store = {activeProjectId:"alpha", urbanDrawLastPaidAt:0};
  const target = {plot_id:"A", name:"Alpha"};
  const useStudioStore = selector => selector ? selector(store) : store;
  useStudioStore.getState = () => store;
  const controls = {hold:false, wrong:false};
  const api = {
    appendCacheBust:s=>s, buildApiUrl:s=>s,
    apiGet:async url => url.includes("/plan-context") ? {
      project_id:store.activeProjectId, plan_image_url:"plan.png", plan_bbox:[10,20,30,40],
      plots:[{plot_id:"B",name:"Beta",polygon_norm:[[0,0],[1,0],[1,1],[0,1]]}],
    } : {},
    apiPost:async (url, body) => {
      if (url.endsWith("/render")) { renders.push(body); return {image_url:"new.png"}; }
      assert.ok(url.endsWith("/depth-preview"));
      requests.push(body);
      const file = "scene-" + requests.length + ".png";
      if (controls.hold) await new Promise(done => {controls.release = done;});
      return {...body, plot_name:body.target_plot_name, focus_bbox:body.bbox,
        view_preset:controls.wrong ? "stale" : body.view_preset, file_path:file, preview_url:file};
    },
  };
  const deps = {"../../services/apiClient":api, "../../store/useStudioStore":{useStudioStore},
    "../studioFeature":{useTargetPlot:()=>target, useActiveStreams:()=>({})}, "../../utils/metrics":{}};
  const {useVisualStudio} = load("useVisualStudio.ts", deps);
  const {AigcStudio} = load("AigcStudio.tsx", {...deps, "./useVisualStudio":{useVisualStudio},
    "../TargetPlotContext":{}, "./DetailInspectorPanel":{}, "./BeforeAfterSwipe":{},
    "./AigcInspectorPanel":{AigcInspectorPanel}, "./AigcCanvas":{AigcCanvas:"canvas"},
    "./WhiteModelPickerModal":{WhiteModelPickerModal}});
  const root = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  const ctx = {requests,renders,store,controls,target};
  function Harness() {
    const slots = AigcStudio({tab:"aigc",inspectorTarget:{}}).props;
    ctx.state = slots.inspector.props;
    ctx.inspector = AigcInspectorPanel(ctx.state);
    ctx.picker = find(slots.stage, el => el.type === WhiteModelPickerModal);
    ctx.dialog = WhiteModelPickerModal(ctx.picker);
    return null;
  }
  ctx.render = () => act(() => root.render(React.createElement(Harness)));
  ctx.open = () => act(() => ctx.state.setPlanPickerOpen(true));
  ctx.apply = () => act(() => ctx.picker.onApplyToGeneration());
  t.after(async () => {await act(() => root.unmount());});
  await ctx.render();
  assert.equal(ctx.state.depthPreviewPath, "scene-" + requests.length + ".png");
  return ctx;
}

for (const mode of ["photo_guided", "text_only", "refine"]) {
  test("Apply replaces " + mode + " and dispatches only the freshly checked GIS base", async t => {
    const c = await fixture(t);
    await act(() => {
      if (mode === "refine") c.state.handleStartRefine({imageUrl:"old", outputPath:"old.png"});
      else c.state.setGenerationMode(mode);
      c.state.setStrictReference(false);
      c.state.setUploadedRefs(["1","2","3","4"].map(path => ({path})));
      c.state.setAigcPrompt("site");
    });
    await c.open();
    await act(() => c.picker.onSelectPlotScope("B","Beta"));
    await c.apply();
    assert.equal(c.state.generationMode,"gis_guided");
    assert.equal(c.state.refineSource,null);
    assert.equal(c.state.strictReference,true);
    const n = c.requests.length;
    assert.equal(c.renders.length,0);
    await act(() => c.state.handleDispatchControlNetRender());
    assert.equal(c.requests.length,n+1);
    assert.equal(c.renders.length,1);
    const [body] = c.renders;
    assert.equal(body.base_image_path,"scene-" + (n+1) + ".png");
    assert.equal(body.base_plot_id,"B");
    assert.equal(body.refine_source_path,undefined);
    assert.deepEqual(body.reference_image_paths,["1","2","3"]);
  });
}

for (const close of ["Cancel","Escape"]) {
  test(close + " restores scope, camera, control, and image; ignores late preview", async t => {
    const c = await fixture(t);
    await act(() => c.state.handleSelectAllScope());
    const original = c.state.depthPreviewUrl;
    await c.open();
    await act(() => c.picker.onChangeControlMode("canny"));
    c.controls.hold = true;
    await act(() => {
      c.picker.onSelectCustomBbox([12,22,24,34]);
      c.picker.onChangeViewPreset("custom_az25_p47");
    });
    assert.equal(c.picker.baseScopeMode,"bbox");
    assert.equal(c.picker.viewPreset,"custom_az25_p47");
    assert.equal(c.state.baseScopeMode,"all");
    c.controls.hold = false;
    await act(() => {
      if (close === "Cancel") c.picker.onClose();
      else window.dispatchEvent(Object.assign(new Event("keydown"),{key:"Escape"}));
    });
    await act(() => c.controls.release());
    assert.equal(c.state.planPickerOpen,false);
    assert.equal(c.state.baseScopeMode,"all");
    assert.equal(c.state.controlMode,"white_model");
    assert.equal(c.state.viewPreset,"birdseye_sw");
    assert.equal(c.state.customBbox,null);
    assert.equal(c.state.depthPreviewUrl,original);
    assert.equal(c.state.depthPreviewLoading,false);
  });
}

test("Stale project / invalid preview may neither apply nor leak a previous bbox", async t => {
  const c = await fixture(t);
  await act(() => c.state.setGenerationMode("photo_guided"));
  await c.open();
  c.controls.wrong = true;
  await act(() => c.picker.onSelectCustomBbox([12,22,28,34]));
  assert.ok(c.picker.depthPreviewError);
  await c.apply();
  assert.equal(c.state.generationMode,"photo_guided");
  c.controls.wrong = false;
  await act(() => c.picker.onChangeViewPreset("birdseye_nw"));
  const old = c.picker;
  const n = c.requests.length;
  c.store.activeProjectId = "beta";
  c.target.plot_id = "Z"; c.target.name = "Zeta";
  await c.render();
  await act(() => old.onApplyToGeneration());
  assert.equal(c.state.planPickerOpen,false);
  assert.equal(c.state.generationMode,"photo_guided");
  assert.equal(c.state.selectedBasePlotId,"Z");
  assert.ok(c.requests.length > n && c.requests.slice(n).every(r => r.project_id === "beta" &&
    r.plot_id === "Z" && !r.bbox && r.view_preset === "birdseye_sw"));
});

test("Drag starting on polygon wins over click in either direction; click still selects", async t => {
  const c = await fixture(t);
  await c.open();
  const svg = () => find(c.dialog, el => el.type === "svg");
  const polygon = () => find(c.dialog, el => el.type === "polygon");
  const host = {getBoundingClientRect:()=>({left:0,top:0,width:1000,height:750}),
    setPointerCapture(){}, hasPointerCapture:()=>true, releasePointerCapture(){}};
  async function gesture(x,y,x2,y2,cancel=false) {
    svg().ref.current = host;
    let stopped = false;
    const ev = {clientX:x,clientY:y,button:0,pointerId:3,currentTarget:host,
      target:{dataset:{plotId:polygon()["data-plot-id"]}},stopPropagation(){stopped=true;}};
    await act(() => {polygon().onPointerDown?.(ev); if (!stopped) svg().onPointerDown(ev);});
    await act(() => {
      if (cancel) svg().onPointerCancel(ev);
      else svg().onPointerUp({...ev,clientX:x2,clientY:y2});
    });
    if (!cancel) await act(() => polygon().onClick?.(ev));
  }
  await gesture(200,150,800,600);
  assert.deepEqual(c.picker.customBbox,[14,24,26,36]);
  await gesture(800,600,200,150);
  assert.deepEqual(c.picker.customBbox,[14,24,26,36]);
  await gesture(200,150,200,150,true);
  assert.equal(c.picker.baseScopeMode,"bbox");
  await gesture(200,150,201,151);
  assert.equal(c.picker.selectedBasePlotId,"B");
  assert.equal(c.picker.baseScopeMode,"plot");
});

test("White-model inspector and modal both fit the entire source", async t => {
  const c = await fixture(t);
  await c.open();
  for (const tree of [c.inspector,c.dialog]) {
    const img = find(tree, el => el.type === "img" && el.props.src === c.state.depthPreviewUrl);
    assert.match(img.className,/\bobject-contain\b/);
    assert.doesNotMatch(img.className,/\bobject-cover\b/);
  }
});

test("An older validation cannot apply or generate after a same-project change", async t => {
  const c = await fixture(t);
  await act(() => {c.state.setAigcPrompt("site"); c.state.setGenerationMode("photo_guided");});
  await c.open();
  await act(() => c.picker.onSelectPlotScope("B","Beta"));
  const stale = c.picker;
  const bbox = [13,21,25,32];
  await act(() => {
    c.picker.onChangeControlMode("canny");
    c.picker.onChangeViewPreset("custom_az25_p47");
    c.picker.onSelectCustomBbox(bbox);
  });
  await act(() => stale.onApplyToGeneration());
  assert.ok(c.state.planPickerOpen);
  assert.equal(c.state.generationMode,"photo_guided");
  await act(() => c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,0);
  const n = c.requests.length;
  const image = c.picker.depthPreviewUrl;
  await c.apply();
  assert.equal(c.requests.length,n);
  assert.equal(c.state.depthPreviewUrl,image);
  c.controls.wrong = true;
  await act(() => c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,0);
  c.controls.wrong = false;
  await act(() => c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,1);
  const [body] = c.renders;
  assert.deepEqual(body.base_bbox,bbox);
  assert.equal(body.base_scope,"bbox");
  assert.equal(body.control_mode,"canny");
  assert.equal(body.view_preset,"custom_az25_p47");
  assert.equal(body.base_plot_id,undefined);
  await c.open();
  await act(() => c.picker.onSelectAllScope());
  c.target.plot_id = "X"; c.target.name = "New target";
  await c.render();
  assert.equal(c.state.planPickerOpen,false);
  assert.equal(c.state.selectedBasePlotId,"X");
  assert.equal(c.state.customBbox,null);
});

test("Changing selection while checking the base cannot submit the previous scene", async t => {
  const c = await fixture(t);
  await act(() => c.state.setAigcPrompt("site"));
  c.controls.hold = true;
  let pending;
  await act(() => { pending = c.state.handleDispatchControlNetRender(); });
  c.controls.hold = false;
  await act(() => c.state.handleSelectPlotScope("B","Beta"));
  const current = c.state.depthPreviewPath;
  await act(async () => {c.controls.release(); await pending;});
  assert.equal(c.state.renderingAigc,false);
  assert.equal(c.renders.length,0);
  assert.equal(c.state.depthPreviewPath,current);
  await act(() => c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,1);
  assert.equal(c.renders[0].base_plot_id,"B");
});
