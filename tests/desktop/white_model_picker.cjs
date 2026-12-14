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

function layerConfig(project_id, revision=7, hidden=[]) {
  const ids = ["boundary","plots","buildings","syntax","landuse","roads","rails","water","gvi","poi","traffic"];
  return {project_id,revision,
    layers:ids.map((id,order)=>({id,order,visible:!hidden.includes(id),color:null,opacity:1})),
    sources:Object.fromEntries(ids.map(id=>[id,{source_key:id,status:"loaded",record_count:1}]))};
}
function replyScene(body, n) {
  const supported = {boundary:true,buildings:true,roads:true,water:body.control_mode!=="canny"};
  const available = {...supported,water:true};
  const effective = {...body.scene?.overrides,water:!!(supported.water && body.scene?.overrides.water)};
  return {...body.scene,supported,available,effective,source:{boundary:"boundary",buildings:"buildings",roads:"roads",water:"water"},
    data_revision:3,geometry_sha256:"b".repeat(64),
    sha256:"a".repeat(64),token:effective.buildings?"mock-"+n:null};
}

async function fixture(t, options={}) {
  const requests = [], renders = [];
  const store = {activeProjectId:"alpha", urbanDrawLastPaidAt:0, mvtRevision:1,showOsmContext:false};
  const target = options.target ?? {plot_id:"A", name:"Alpha"};
  const useStudioStore = selector => selector ? selector(store) : store;
  useStudioStore.getState = () => store;
  const controls = {hold:false, wrong:false, revision:7, hidden:["roads"], planRevision:3,sceneVersion:1,...options};
  const api = {
    appendCacheBust:s=>s, buildApiUrl:s=>s,
    apiGet:async (url,args) => url.endsWith("/stage15/config") ? {scene_spec_version:controls.sceneVersion} : url.endsWith("/project-layers") ?
      layerConfig(args.project_id,controls.revision,controls.hidden) : url.includes("/plan-context") ? {
      include_osm_context:args?.include_osm_context,data_revision:controls.planRevision,
      project_id:store.activeProjectId, plan_image_url:"plan.png", plan_bbox:[10,20,30,40],
      plots:[{plot_id:"B",name:"Beta",polygon_norm:[[0,0],[1,0],[1,1],[0,1]]}],
    } : {},
    apiPost:async (url, body) => {
      if (url.endsWith("/render")) { renders.push(body); return {image_url:"new.png"}; }
      assert.ok(url.endsWith("/depth-preview"));
      requests.push(body);
      const file = "scene-" + requests.length + ".png";
      if (controls.hold) await new Promise(done => {controls.release = done;});
      const scene = replyScene(body, requests.length);
      controls.mutate?.(scene);
      return {...body, scene:controls.legacy?undefined:scene,bldg_count:scene.effective.buildings?3:0,
        plot_name:body.target_plot_name, focus_bbox:body.bbox,
        view_preset:controls.wrong ? "stale" : body.view_preset, file_path:file, preview_url:file};
    },
  };
  const deps = {"../../services/apiClient":api,
    "../../components/projectLayers/useProjectLayers":load("../../components/projectLayers/useProjectLayers.ts",{"../../services/apiClient":api}),
    "./whiteLayerScene":load("whiteLayerScene.ts"), "../../store/useStudioStore":{useStudioStore},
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
  if (controls.sceneVersion === 1 && String(target.plot_id ?? "").trim()) {
    assert.equal(ctx.state.depthPreviewPath, "scene-" + requests.length + ".png");
  }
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

const checkbox = (c,id) => find(c.dialog, e=>e.type==="input" && e.props["data-layer"]===id);
const toggle = (c,id,on) => act(()=>checkbox(c,id).onChange({currentTarget:{checked:on}, target:{checked:on}}));

test("Inherit, temporarily override, restore on Escape; send only the exact signed scene", async t => {
  const c=await fixture(t);
  await c.open();
  const initial = {revision:7,include_osm_context:false,
    overrides:{buildings:true,boundary:true,roads:false,water:true}};
  assert.deepEqual(c.requests.at(-1).scene,initial);
  assert.equal(checkbox(c,"roads").checked,false);
  assert.equal(checkbox(c,"landuse"),undefined);
  await toggle(c,"roads",true);
  assert.equal(c.requests.at(-1).scene.overrides.roads,true);
  await act(()=>window.dispatchEvent(Object.assign(new Event("keydown"),{key:"Escape"})));
  await c.open();
  assert.equal(checkbox(c,"roads").checked,false);
  await toggle(c,"roads",true);
  await toggle(c,"boundary",false);
  const changed=c.requests.at(-1).scene;
  assert.deepEqual(changed.overrides,{buildings:true,boundary:false,roads:true,water:true});
  await c.apply();
  assert.equal(c.renders.length,0);
  await act(()=>c.state.setAigcPrompt("site"));
  await act(()=>c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,1);
  assert.deepEqual(c.renders[0].scene,changed);
  assert.equal(c.renders[0].preview_token,"mock-"+c.requests.length);
  assert.equal(c.renders[0].draw_selection_outline,false);
});

test("Line-art water disabled; hiding buildings previews only and cannot apply", async t=>{
  const c=await fixture(t);
  await c.open();
  await act(()=>c.picker.onChangeControlMode("canny"));
  assert.equal(checkbox(c,"water").disabled,true);
  assert.equal(checkbox(c,"water").checked,false);
  await act(()=>c.picker.onChangeControlMode("plan_white"));
  assert.equal(checkbox(c,"water").checked,true);
  await toggle(c,"buildings",false);
  assert.ok(c.picker.depthPreviewUrl);
  assert.equal(c.picker.depthPreviewBldgCount,0);
  await c.apply();
  assert.ok(c.state.planPickerOpen);
  assert.equal(c.renders.length,0);
  await toggle(c,"buildings",true);
  await c.apply();
  assert.equal(c.state.planPickerOpen,false);
});

test("Ignore stale masks and reload changed project revisions, no silent billing", async t=>{
  const c=await fixture(t);
  await c.open();
  c.controls.hold=true;
  await toggle(c,"roads",true);
  c.controls.hold=false;
  await toggle(c,"water",false);
  const latest=c.picker.depthPreviewUrl;
  await act(()=>c.controls.release());
  assert.equal(c.picker.depthPreviewUrl,latest);
  assert.equal(checkbox(c,"roads").checked,true);
  assert.equal(checkbox(c,"water").checked,false);
  const prior=c.picker;
  c.controls.revision++; c.store.mvtRevision++; c.store.showOsmContext=true;
  await c.render();
  await act(()=>prior.onApplyToGeneration());
  assert.equal(c.requests.at(-1).scene.revision,8);
  assert.equal(c.requests.at(-1).scene.include_osm_context,true);
  assert.equal(c.requests.at(-1).scene.overrides.roads,false);
  assert.equal(c.renders.length,0);
});

test("Reject old backend, missing token, wrong project revision, different pixels and data before generation",async t=>{
  const c=await fixture(t);
  await act(()=>c.state.setAigcPrompt("site"));
  for(const mutate of [s=>{s.token=null;},s=>{s.revision++;},s=>{s.data_revision++;},
    s=>{s.sha256="f".repeat(64);},s=>{s.geometry_sha256="e".repeat(64);},s=>{s.effective.roads=true;},s=>{s.include_osm_context=true;}]) {
    c.controls.mutate=mutate;
    await act(()=>c.state.handleDispatchControlNetRender());
    assert.equal(c.renders.length,0);
  }
  c.controls.mutate=undefined;c.controls.legacy=true;
  await act(()=>c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,0);
  assert.equal(c.state.depthPreviewPath,"");
});

test("Older service gets no GIS call; text-only still works without any GIS fields",async t=>{
  const c=await fixture(t,{sceneVersion:0});
  await c.open();
  assert.equal(checkbox(c,"roads"),undefined);
  await act(()=>c.picker.onClose());
  await act(()=>c.state.setAigcPrompt("plain"));
  await act(()=>c.state.handleDispatchControlNetRender());
  assert.equal(c.requests.length,0);
  assert.equal(c.renders.length,0);
  await act(()=>c.state.setGenerationMode("text_only"));
  await act(()=>c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,1);
  assert.equal(c.renders[0].scene,undefined);
  assert.equal(c.renders[0].preview_token,undefined);
});

test("Saved hidden buildings cannot dispatch until enabled; resetting the draft never saves layers",async t=>{
  const c=await fixture(t,{hidden:["buildings"]});
  assert.equal(c.state.canGenerateWhite,false);
  await act(()=>c.state.setAigcPrompt("scene"));
  await act(()=>c.state.handleDispatchControlNetRender());
  assert.equal(c.renders.length,0);
  await c.open();
  await toggle(c,"buildings",true);
  assert.equal(c.picker.layers.canApply,true);
  await act(()=>c.picker.layers.reset());
  assert.equal(checkbox(c,"buildings").checked,false);
  await toggle(c,"buildings",true);
  await c.apply();
  assert.equal(c.state.canGenerateWhite,true);
  assert.equal(c.renders.length,0);
});

test("A mismatched selection plan or failed image load blocks Apply",async t=>{
  const c=await fixture(t,{planRevision:4});
  await c.open();
  assert.equal(c.picker.layers.stale,true);
  await c.apply();
  assert.ok(c.state.planPickerOpen);
  c.controls.planRevision=3;
  await act(()=>c.picker.onReloadPlanContext());
  assert.equal(c.picker.layers.canApply,true);
  await act(()=>c.picker.layers.rejectImage());
  await c.apply();
  assert.ok(c.state.planPickerOpen);
  assert.equal(c.renders.length,0);
});

test("A missing or blank parcel ID is not a by-name or full-site selection", async t=>{
  for (const id of [undefined, null, "", "   "]) {
    const c=await fixture(t,{target:{plot_id:id,name:"Alpha"}});
    assert.equal(c.requests.length,0);
    assert.match(c.state.depthPreviewError,/选择地块/);
    await act(()=>c.state.setAigcPrompt("site"));
    await act(()=>c.state.handleDispatchControlNetRender());
    assert.equal(c.renders.length,0);
    await c.open();
    await act(()=>c.picker.onSelectPlotScope("B","Beta"));
    await c.apply();
    assert.equal(c.state.selectedBasePlotId,"B");
    assert.equal(c.requests.length,1);
  }
});

test("Numeric zero and unnamed parcels keep exactly the preview ID and optional name on render", async t=>{
  const c=await fixture(t,{target:{plot_id:0,name:"Alpha"}});
  await act(()=>c.state.setAigcPrompt("site"));
  assert.equal(c.requests[0].plot_id,"0");
  await act(()=>c.state.handleDispatchControlNetRender());
  assert.equal(c.renders[0].base_plot_id,"0");
  await c.open();
  await act(()=>c.picker.onSelectPlotScope("B",""));
  await c.apply();
  await act(()=>c.state.handleDispatchControlNetRender());
  const preview=c.requests.at(-1), render=c.renders.at(-1);
  assert.equal(preview.plot_id,"B");
  assert.equal(render.base_plot_id,"B");
  assert.equal(preview.target_plot_name,undefined);
  assert.equal(render.target_plot_name,undefined);
});
