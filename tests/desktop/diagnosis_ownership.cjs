// node tests/desktop/diagnosis_ownership.cjs
// Real React hooks + store with in-memory API replies. No browser, user profile or provider.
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
  document:doc, location:{hash:""}, HTMLIFrameElement:class {}, requestAnimationFrame:fn => fn(), setInterval, clearInterval,
});
// Node treats a boolean capture argument differently when removing DOM-style listeners.
window.removeEventListener = (name, fn, capture) =>
  EventTarget.prototype.removeEventListener.call(window, name, fn, {capture:!!capture});
global.IS_REACT_ACT_ENVIRONMENT = true;

function load(file, deps) {
  const src = fs.readFileSync(path.join(frontend, "src", file), "utf8");
  const {outputText} = ts.transpileModule(src, {fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, jsx:ts.JsxEmit.ReactJSX,
  }});
  const out = {};
  const imports = {react:React, "react/jsx-runtime":dep("react/jsx-runtime"),
    "react-dom":{createPortal:tree => tree}, "lucide-react":{}, "../../components/ui":{},...deps};
  // These isolated CJS probes have no Vite build-time environment.
  new Function("require", "exports", outputText.replaceAll("import.meta.env", "({})"))(id => {
    assert.ok(id in imports, "Unexpected dependency " + id);
    return imports[id];
  }, out);
  return out;
}

const find = (el, predicate) => {
  if (Array.isArray(el)) return el.map(child => find(child, predicate)).find(Boolean);
  if (!el?.props) return;
  return predicate(el) ? el.props : find(el.props.children, predicate);
};


const content = el => Array.isArray(el) ? el.map(content).join("") : el?.props ? content(el.props.children) : String(el??"");
const metrics = load("utils/metrics.ts");
async function mount(t, render) {
  const root = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  const ctx={};
  function Probe(){ctx.tree=render();return null;}
  ctx.text=()=>content(ctx.tree);
  ctx.button=label=>find(ctx.tree,el=>el.type==="button"&&content(el).replaceAll("false","").trim()===label);
  ctx.draw=()=>act(()=>root.render(React.createElement(Probe)));
  t.after(()=>act(()=>root.unmount()));
  await ctx.draw();
  return ctx;
}
function env(){
  const A={plot_id:0,name:"Parcel A",mpi_score:0}, B={plot_id:1,name:"Parcel B",mpi_score:null};
  const state={activeProjectId:"one",activeRoute:"wb1",mvtRevision:1,projects:[],fusedPlots:[A,B],
    selectedPlotId:null,lockedTargetPlot:null,loading:false,refreshFusedPlots:()=>{}, refreshSystemHud:()=>{}};
  const useStudioStore=Object.assign(()=>state,{getState:()=>state});
  return {state,useStudioStore,A,B};
}
function mapView(useStudioStore){
  return load("components/SpatialMap3D.tsx", {
    // Keep React renders and event callbacks real; the WebGL effects never mount.
    react:{...React,useEffect(){},useLayoutEffect(){}},
    "../features/analysis/analysisScene":load("features/analysis/analysisScene.ts"),
    "../features/analysis/AnalysisMap":{},
    "../features/harness/HarnessPanel":{}, "../features/harness/NeighborhoodPanel":{}, "../features/harness/nativeOverlay":{},
    "./DrawPreview":{canClose:()=>false}, "./projectLayers/FloatingLayerPanel":{},
    "maplibre-gl":{},"@deck.gl/mapbox":{},"@deck.gl/core":{},"@deck.gl/layers":{},"@deck.gl/aggregation-layers":{},
    "../utils/projectCamera":{projectFrame:()=>null},"../services/apiClient":{},"../utils/metrics":metrics,
    "../store/useStudioStore":{useStudioStore}, "./projectLayers/ProjectLayerPanel":{},
    "./projectLayers/mapLayerStyle":{mapLayerPlan:(_,visible)=>({styles:{},visible})},
    "./projectLayers/ProjectOverlayPanel":{},
    "./projectLayers/useProjectOverlays":{useProjectOverlays:id=>({projectId:id,layers:[],shapes:new Map()})},
    "./projectLayers/useProjectLayers":{useProjectLayers:()=>({layers:[]})},
  }).SpatialMap3D;
}
function dashboard(useStudioStore,apiGet){
  return load("views/DatavPopoutView.tsx",{
    echarts:{},"../components/SpatialMap3D":{SpatialMap3D:"map"},
    "../services/apiClient":{apiGet},"../store/useStudioStore":{useStudioStore},"../utils/metrics":metrics
  }).DatavPopoutView;
}
function workspace(useStudioStore,apiPost){
  return load("features/site/useSurveyWorkspace.tsx",{
    echarts:{},"../../services/apiClient":{apiPost, buildApiUrl:s=>s},"../../store/useStudioStore":{useStudioStore},
    "../../utils/metrics":metrics,"./assetAudit":{}
  }).useSurveyWorkspace;
}
function storeFixture(post){
  const {state,A,B}=env();
  const {useStudioStore:store}=load("store/useStudioStore.ts",{
    zustand:dep("zustand"),"./studioRegistry":{resolveStudioHash:()=>null},
    "../services/apiClient":{
      apiPost:(url,b)=>url.endsWith("/switch") ? {active_project_id:b.project_id} : post(b),
      apiGet:async()=>({})
    }
  });
  const {refreshFusedPlots, refreshSystemHud, ...initial}=state;
  store.setState({...initial,stageBus:{existing:true}});
  return {store,get:store.getState,A,B};
}
const receipt=(p,name=p.plot_name)=>({status:"ok",project_id:p.project_id,
  target_plot:{project_id:p.project_id,plot_id:p.plot_id,name}});
test("A verified design lock needs a real parcel; 0 is valid, and no stale receipt is accepted",async()=>{
  const calls=[];
  let reply;
  const {get,A,B}=storeFixture(async p=>{calls.push(p);return reply(p)});
  reply=receipt;
  for(const value of ["", "missing", {plot_id:0,name:"stale"}, {...B,project_id:"other"}]){
    assert.equal(await get().lockTargetPlot(value),false);
  }
  assert.equal(calls.length,0);
  assert.equal(await get().lockTargetPlot(A),true);
  assert.deepEqual(calls,[{project_id:"one",plot_id:"0",plot_name:"Parcel A"}]);
  const prev=get().lockedTargetPlot;
  assert.equal(prev.name,A.name);
  assert.equal(get().stageBus["05"].completed,false);
  for(reply of [()=>({}),()=>Promise.reject(Error("offline")),p=>({...receipt(p),status:"error"}),
      p=>({...receipt(p),project_id:"other"}),p=>receipt({...p,plot_id:"0"}),p=>receipt(p,"wrong"),
      p=>({...receipt(p),target_plot:{...receipt(p).target_plot,project_id:"other"}})]){
    assert.equal(await get().lockTargetPlot(B),false);
    assert.equal(get().lockedTargetPlot,prev);
    assert.equal(get().stageBus.existing,true);
    assert.equal(get().stageBus["05"].target_plot_id,"0");
  }
});
test("Old design lock cannot overwrite a new project, A-B-A return, or a more recent same-owner lock",async()=>{
  for(const mode of ["switch","aba","revision","newer","view"]){
    let release;
    const {store,get,A,B}=storeFixture(p=>p.plot_id==="0"?new Promise(r=>{release=()=>r(receipt(p))}):receipt(p));
    get().setSelectedPlotId("0");
    const held=get().lockTargetPlot(A);
    if(mode==="switch")store.setState({activeProjectId:"two",fusedPlots:[B],stageBus:{keep:true}});
    if(mode==="aba"){
      await get().switchProject("two");await get().switchProject("one");
      store.setState({fusedPlots:[A,B],stageBus:{keep:true}});
    }
    if(mode==="revision")store.setState({mvtRevision:2});
    if(mode==="newer")assert.equal(await get().lockTargetPlot(B),true);
    if(mode==="view"){get().setSelectedPlotId("1");store.setState({stageBus:{keep:true}});}
    assert.equal(typeof release,"function");
    release();
    assert.equal(await held,mode==="view",mode);
    if(mode==="view"){assert.equal(get().selectedPlotId,"1");assert.equal(get().lockedTargetPlot.name,A.name);}
    else if(mode==="newer")assert.equal(get().lockedTargetPlot.name,B.name);
    else assert.equal(get().lockedTargetPlot,null);
    if(["switch","aba","view"].includes(mode))assert.equal(get().stageBus.keep,true);
  }
});
test("Only active receipts populate rankings; a missing measurement never leaves the old score behind",()=>{
  const {get}=storeFixture(assert.fail);
  const row={status:"ok",project_id:"one",ranking:[{plot_id:0,mpi_score:0},{plot_id:1,mpi_score:65}]};
  get().setMpiResult(row);
  assert.deepEqual(get().fusedPlots.map(p=>p.mpi_score),[0,65]);
  for(const invalid of [{...row,project_id:"other"},{...row,status:"error"},{...row,ranking:[{plot_id:5,mpi_score:77}]},
    {...row,ranking:[{plot_id:1,mpi_score:8},{plot_id:1,mpi_score:77}]}]){
    get().setMpiResult(invalid);
    assert.deepEqual(get().fusedPlots.map(p=>p.mpi_score),[0,65]);
  }
  get().setMpiResult({status:"missing_data",project_id:"one",ranking:[]});
  assert.equal(get().mpiResult,null);
  assert.ok(get().fusedPlots.every(p=>p.mpi_score==null&&p.rank==null));
});
test("Map distinguishes viewing and choosing; failure never advances, success has one optional navigation",async t=>{
  const {state,useStudioStore,A,B}=env();
  const Map=mapView(useStudioStore);
  const calls=[],routes=[],events=[];
  window.setTimeout=()=>0;
  state.setActiveRoute=(...a)=>routes.push(a);
  state.lockTargetPlot=async p=>{calls.push(p);return false};
  const c=await mount(t,()=>Map({paused:true,onLockPlot:p=>events.push(p)}));
  assert.match(c.text(),/正在查看：未选择/);
  assert.match(c.text(),/当前设计地块：未指定/);
  assert.ok(!c.button("设为设计地块"));
  state.lockedTargetPlot={...A,project_id:"one"};
  state.selectedPlotId="1";
  await c.draw();
  assert.match(c.text(),/正在查看：Parcel B #1/);
  assert.match(c.text(),/当前设计地块：Parcel A #0/);
  assert.match(c.text(),/MPI暂无/);
  assert.doesNotMatch(c.text(),/82\.5|靶向检视单元/);
  await act(()=>c.button("设为设计地块").onClick());
  assert.equal(calls.length,1);
  assert.equal(routes.length,0);
  assert.equal(events.length,0);
  assert.match(c.text(),/未能设置设计地块/);
  state.selectedPlotId=null;await c.draw();
  assert.match(c.text(),/正在查看：未选择/);
  assert.match(c.text(),/当前设计地块：Parcel A #0/);
  state.selectedPlotId=0;await c.draw();
  assert.match(c.text(),/正在查看：Parcel A #0/);
  assert.match(c.text(),/MPI0\.0/);
  assert.ok(!c.button("设为设计地块"));
  state.selectedPlotId="1";state.lockTargetPlot=async p=>{
    calls.push(p);state.lockedTargetPlot={...p,project_id:"one"};return true;
  };
  await c.draw();
  await act(()=>c.button("设为设计地块").onClick());
  assert.equal(calls.length,2);
  assert.deepEqual(events,[B]);
  assert.equal(routes.length,0);
  await act(()=>c.button("进入博弈共识").onClick());
  assert.deepEqual(routes,[["wb2","strategy"]]);
  assert.equal(calls.length,2);
});
test("Dashboard keeps the current project when responses arrive backward; no duplicate POST via map",async t=>{
  const {state,useStudioStore,A}=env();const jobs=[];
  const View=dashboard(useStudioStore,()=>new Promise(r=>jobs.push(r)));
  const c=await mount(t,()=>View({embedded:true}));
  state.activeProjectId="two";state.mvtRevision++;state.projectViewport={project_id:"two"};await c.draw();
  await act(()=>jobs[1]({status:"ok",active_project_id:"two",site_name:"PROJECT-TWO"}));
  await act(()=>jobs[0]({status:"ok",active_project_id:"one",site_name:"PROJECT-ONE"}));
  assert.match(c.text(),/PROJECT-TWO/);assert.doesNotMatch(c.text(),/PROJECT-ONE|PLOT-01/);
  assert.match(c.text(),/正在查看：未选择/);
  assert.equal(find(c.tree,e=>e.type==="map").onLockPlot,undefined);
  state.selectedPlotId="1";state.lockedTargetPlot={...A,project_id:"two"};await c.draw();
  assert.match(c.text(),/正在查看：Parcel B/);assert.match(c.text(),/当前设计地块：Parcel A #0/);
  assert.doesNotMatch(c.text(),/84\.5/);
  state.activeProjectId="one";state.mvtRevision++;await c.draw();
  assert.doesNotMatch(c.text(),/PROJECT-TWO/);
  await act(()=>jobs[2]({status:"ok",active_project_id:"two",site_name:"WRONG-OWNER"}));
  assert.doesNotMatch(c.text(),/WRONG-OWNER/);
});
test("Live survey discards stale scoring, displays null honestly, and requires a separate next step",async t=>{
  const timers=new Set();
  window.setTimeout=fn=>{timers.add(fn);return fn;};window.clearTimeout=fn=>timers.delete(fn);
  const flush=()=>act(()=>{for(const fn of timers)void fn();timers.clear();});
  const {state,useStudioStore,A,B}=env();const calls=[],jobs=[],routes=[];
  state.setMpiResult=r=>calls.push(r);state.setActiveRoute=r=>routes.push(r);state.lockTargetPlot=async()=>false;
  const useSurvey=workspace(useStudioStore,(_,payload)=>new Promise((r,reject)=>jobs.push({r,reject,payload})));
  const {MpiTargetingPanel}=load("features/diagnosis/MpiTargetingPanel.tsx",{
    "../../components/ui/AppleButton":{AppleButton:"button"},
    "../../components/ui/InspectorSection":{InspectorSection:"section"},"../../utils/metrics":metrics,
  });
  const c=await mount(t,()=>MpiTargetingPanel({model:useSurvey("diagnosis")}));
  assert.match(c.text(),/正在查看：未选择/);
  assert.match(c.text(),/0\.0MPI/);assert.match(c.text(),/暂无MPI/);
  state.selectedPlotId="1";state.lockedTargetPlot={...A,project_id:"one"};await c.draw();
  await act(()=>c.button("设为设计地块").onClick());
  assert.equal(routes.length,0);assert.match(c.text(),/未能设置/);
  state.lockedTargetPlot={...B,project_id:"one"};await c.draw();
  await act(()=>c.button("进入博弈共识").onClick());assert.deepEqual(routes,["wb2"]);
  await flush();assert.equal(jobs.length,1);
  state.activeProjectId="two";state.mvtRevision++;await c.draw();await flush();
  await act(()=>jobs[0].r({status:"ok",project_id:"one",ranking:[{plot_id:1,mpi_score:65}]}));
  assert.deepEqual(calls,[]);
  await act(()=>jobs[1].r({status:"ok",project_id:"two",ranking:[{plot_id:0,mpi_score:0}]}));
  assert.equal(calls[0].project_id,"two");assert.equal(calls[0].ranking[0].mpi_score,0);
  state.activeProjectId="changchun_default";state.mvtRevision++;await c.draw();await flush();
  await act(()=>jobs[2].reject(Error("offline")));
  assert.equal(calls.length,1);assert.match(c.text(),/地块评分未更新/);
});
