// node tests/desktop/diagnosis_evidence.cjs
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
  new Function("require", "exports", outputText)(id => {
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

global.cancelAnimationFrame=()=>{};
const axes=["土地开发潜力","建筑更新迫切度","商业业态活力","绿视与微气候","交通可达性","公众舆情期望"];
const scope={project_id:"one",active_project_id:"one",project_version:3,diagnosis_stamp:"18:3"};
const plot={project_id:"one",project_version:3,plot_id:0,name:"同名",observation_id:"a",area_m2:42,
  far:0,bcr:0,avg_floor:1,poi_count:0,poi_density:0,gvi_mean:0,svf_mean:0,syntax_int_mean:0,
  traffic_load_mean:0,nlp_sentiment_mean:0,hist_bldg_count:0,mpi_score:null};
const radar=Object.fromEntries(axes.map((name,i)=>[name,i*10]));
const row={...scope,...plot,radar,simulated:false,comparable:true,mpi_score:0,missing_layers:[],
  missing_observations:[],missing_metrics:[]};
const good={...scope,status:"ok",simulated:false,comparable:true,ranking:[row]};
async function inspect(t,initial=plot){
  const timers=new Set(), options=[], jobs=[];
  window.setTimeout=fn=>{timers.add(fn);return fn;};
  window.clearTimeout=fn=>timers.delete(fn);
  const viewport={project_id:"one",project_version:3};
  const api={apiPost:()=>new Promise(r=>jobs.push(r)),buildApiUrl:s=>s,apiGet:async url=>
    url.endsWith("fused-plots") ? {...scope,viewport,plots:[initial]} : null};
  const store=load("store/useStudioStore.ts",{
    zustand:dep("zustand"),"./studioRegistry":{resolveStudioHash:()=>null},"../services/apiClient":api
  }).useStudioStore;
  store.setState({activeProjectId:"one",activeRoute:"wb1",selectedPlotId:"0"});
  await store.getState().refreshFusedPlots();
  const useSurvey=load("features/site/useSurveyWorkspace.tsx",{
    echarts:{init:()=>({isDisposed:()=>false,dispose(){},clear(){},setOption:o=>options.push(o)})},
    "../../services/apiClient":api,"../../store/useStudioStore":{useStudioStore:store},
    "../../utils/metrics":metrics,"./assetAudit":{}
  }).useSurveyWorkspace;
  const {MpiTargetingPanel}=load("features/diagnosis/MpiTargetingPanel.tsx",{
    "../../components/ui/AppleButton":{AppleButton:"button"},
    "../../components/ui/InspectorSection":{InspectorSection:"section"},"../../utils/metrics":metrics,
  });
  const c=await mount(t,()=>{
    const model=useSurvey("diagnosis");
    model.radarContainerRef.current={};
    return MpiTargetingPanel({model});
  });
  c.flush=()=>act(()=>{for(const fn of timers)void fn();timers.clear();});
  c.options=options;
  c.jobs=jobs;
  c.change=patch=>act(()=>store.setState(p=>({mvtRevision:p.mvtRevision+1,...patch})));
  await c.flush();
  return c;
}
test("missing layers: keep real 0 / measured axes without creating a six-point chart or baseline",async t=>{
  const c=await inspect(t,{...plot,poi_count:null,traffic_load_mean:null,gvi_mean:null});
  assert.equal(c.options.length,0);
  const incomplete={...row,mpi_score:null,comparable:false,missing_layers:["traffic","poi","gvi"],
    missing_observations:["traffic_load_mean","poi_count","gvi_mean"]};
  await act(()=>c.jobs[0]({...good,status:"missing_data",comparable:false,ranking:[],incomplete:[incomplete]}));
  assert.equal(c.options.length,0);
  assert.match(c.text(),/土地开发潜力0\.0建筑更新迫切度10\.0/);
  assert.match(c.text(),/商业业态活力未计算绿视与微气候未计算交通可达性未计算公众舆情期望50\.0/);
  assert.match(c.text(),/片区基准：未计算/);
});
test("verified zero MPI and zero inputs draw exactly one real series; invalidate it immediately",async t=>{
  const c=await inspect(t);
  await act(()=>c.jobs[0](good));
  assert.equal(c.options.length,1);
  const o=c.options[0];
  assert.equal(o.series[0].data.length,1);
  assert.deepEqual(o.series[0].data[0].value,[0,10,20,30,40,50]);
  assert.doesNotMatch(JSON.stringify(o),/片区基准/);
  assert.match(c.text(),/绿视与微气候30\.0/);
  await c.change({});
  assert.match(c.text(),/绿视与微气候未计算/);
  await c.flush();
  await c.change({activeProjectId:"two"});
  await act(()=>c.jobs[1](good));
  assert.equal(c.options.length,1);
  assert.doesNotMatch(c.text(),/绿视与微气候30\.0/);
});
test("no cross-project, name-only, stale, simulated or incomplete chart",async t=>{
  const c=await inspect(t);
  for(const data of [{...good,project_id:"two"},{...good,diagnosis_stamp:"17:3"},
    {...good,ranking:[{...row,plot_id:1}]},{...good,ranking:[{...row,observation_id:"b"}]},
    {...good,ranking:[{...row,project_version:4}]},{...good,comparable:false,simulated:true},
    {...good,ranking:[{...row,radar:{...radar,[axes[3]]:NaN}}]},
    {...good,status:"missing_data",ranking:[],eligible_scores:[row]}]){
    await act(()=>c.jobs.shift()(data));
    assert.equal(c.options.length,0);
    if(data.simulated) assert.match(c.text(),/仿真分项/);
    if(data.eligible_scores) assert.match(c.text(),/土地开发潜力0\.0/);
    await c.change({});
    await c.flush();
  }
});
test("overview needs scoped evidence; ignore lock, obsolete flags, old owners and late versions",async t=>{
  const pending=[];
  const state={activeProjectId:"one",mvtRevision:0,projects:[],jobs:[],fusedPlots:[],
    stageBus:{"04":{completed:true},"05":{completed:true,status:"completed",progress:100}},
    lockedTargetPlot:plot,projectViewport:{project_id:"one",project_version:3}};
  const Page=load("features/overview/OverviewStudio.tsx",{
    "../../store/studioRegistry":load("store/studioRegistry.ts",{}),
    "../../store/useStudioStore":{useStudioStore:Object.assign(()=>state,{getState:()=>state})},
    "../../services/apiClient":{apiGet:url=>new Promise(resolve=>pending.push({url,resolve}))},
    "../../components/shell/ProjectCreateForm":{},"../../components/ui/AppleButton":{},
    "../../components/ui/MetricRow":{},"../../components/ui/EmptyState":{},"../../components/ui/InspectorSection":{},
    "../delivery/deliveryShared":{readArtifacts:async()=>({items:[]})},"./LlmUsageSummary":{}
  }).default;
  const c=await mount(t,()=>Page({tab:"overview",stageTarget:{},inspectorTarget:null}));
  const label=()=>content(find(c.tree,e=>e.type==="button"&&content(e).startsWith("02空间诊断"))?.children);
  const data=(a,b)=>({stages:{"04":{completed:a,reason:a?"句法已计算":"句法待计算"},
    "05":{completed:b,reason:b?"MPI 已评估":"MPI 待补数据"}}});
  assert.match(label(),/进度待核验/);
  assert.match(pending[0].url,/system\/stage-bus\?diagnosis_only=true&project_id=one&project_version=3$/);
  await act(()=>pending[0].resolve(data(false,false)));
  assert.match(label(),/空间诊断0%句法待计算 · MPI 待补数据/);
  state.mvtRevision++;await c.draw();
  await act(()=>pending[1].resolve(data(true,false)));
  assert.match(label(),/空间诊断50%句法已计算 · MPI 待补数据/);
  state.mvtRevision++;await c.draw();
  state.activeProjectId="two";await c.draw();
  await act(()=>pending[2].resolve(data(true,true)));
  assert.match(label(),/进度待核验/);
  assert.equal(pending.length,3);
  state.projectViewport={project_id:"two",project_version:5};await c.draw();
  state.projectViewport={project_id:"two",project_version:6};await c.draw();
  await act(()=>pending[3].resolve(data(true,true)));
  assert.match(label(),/进度待核验/);
  await act(()=>pending[4].resolve(data(true,true)));
  assert.match(label(),/空间诊断100%句法已计算 · MPI 已评估/);
});
