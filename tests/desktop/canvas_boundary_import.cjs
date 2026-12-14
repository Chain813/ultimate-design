// Real React callbacks in a headless test root. All desktop, HTTP and SSE boundaries are isolated.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../desktop/frontend");
const dep = name => require(path.join(root, "node_modules", name));
const ts = dep("typescript");
const React = dep("react");
const {createRoot} = dep("react-dom/client");
const doc = {nodeType:9, addEventListener(){}, removeEventListener(){}, documentElement:{nodeName:"HTML"}};
global.document = doc;
global.window = {document:doc,HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => {await fn();});
function load(file,deps) {
  const src = fs.readFileSync(path.join(root,"src",file),"utf8");
  const {outputText} = ts.transpileModule(src,{fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,
  }});
  const imports = {react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":{},...deps};
  const exports = {};
  new Function("require","exports",outputText)(id => {
    assert.ok(Object.hasOwn(imports,id),"Unexpected dependency: "+id);
    return imports[id];
  },exports);
  return exports;
}
function all(el) {
  if (Array.isArray(el)) return el.flatMap(all);
  return el?.props ? [el,...all(el.props.children)] : [];
}
function deferred() {
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {promise,resolve};
}
function mount(t, component) {
  const tree = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  t.after(()=>act(()=>tree.unmount()));
  return (key) => act(()=>tree.render(React.createElement(component,{key})));
}

async function survey(t) {
  const ctx={requests:[], bumps:[], refresh:[], picks:0, clicks:0, tab:"intake", pick:async()=>["fixture.geojson"]};
  const store={activeProjectId:"north", fusedPlots:[], mapDrawMode:"none", inspectorOpen:false, copilotOpen:false,
    bumpMvtRevision:number=>ctx.bumps.push(number), refreshSystemHud:async()=>{},
    refreshFusedPlots:async force=>ctx.refresh.push(force)};
  const useStudioStore=Object.assign(()=>store,{getState:()=>store});
  ctx.store=store;
  const submit=async (path,payload) => {
    const data = payload instanceof FormData ? Object.fromEntries(payload) : payload;
    ctx.requests.push({path,data});
    return ctx.reply ? ctx.reply(data) : {status:"ok",project_id:data.project_id,layer_type:data.layer_type,
      project_version:31,result:{feature_count:2}};
  };
  window.udDesktop={pickFile:()=>{ctx.picks++;return ctx.pick();}};
  const api={buildApiUrl:path=>path,pickLocalFile:async opts=>window.udDesktop?.pickFile?.(opts) || [],resolveDroppedFilePath:()=>"",
    apiPost:submit,apiUpload:submit,apiGet:async path=>({project_id:store.activeProjectId,items:[],points:[]})};
  const survey=load("features/site/useSurveyWorkspace.tsx",{
    "../../store/useStudioStore":{useStudioStore},"../../services/apiClient":api,"../../utils/metrics":{},
    "./assetAudit":load("features/site/assetAudit.ts"),echarts:{},
  });
  const {SiteIntakePanel}=load("features/site/SiteIntakePanel.tsx",{
    "../site/useSurveyWorkspace":survey,"../../components/ui/AppleButton":{AppleButton:"button"},
    "../../components/ui/InspectorSection":{InspectorSection:"section"},"./ChinaGisDownloadPanel":{},
  });
  const {SurveyWorkspace}=load("features/site/SurveyWorkspace.tsx",{
    "./useSurveyWorkspace":survey,"react-dom":{createPortal:node=>{ctx.model=node.props.model;return null;}},
    "./SiteStudio":{SiteStudio:"site"},"../diagnosis/DiagnosisStudio":{},
  });
  ctx.render=mount(t,()=>{
    const tree=SurveyWorkspace({studio:"site",tab:ctx.tab,inspectorTarget:{hidden:true}});
    ctx.card=all(tree).find(e=>e.props["data-testid"]==="boundary-drop-target")?.props;
    ctx.button=all(tree).find(e=>e.props["data-testid"]==="canvas-import-boundary")?.props;
    ctx.input=all(SiteIntakePanel({model:ctx.model})).find(e=>e.type==="input" && e.props.type==="file")?.props;
    return null;
  });
  await ctx.render();
  ctx.model.fileInputRef.current={click:()=>{ctx.clicks++;}};
  return ctx;
}

test("canvas imports a boundary through the existing picker even while both panels are closed",async t=>{
  const h=await survey(t);
  assert.equal(h.requests.length,0);
  assert.equal(h.model.ingestLayerType,"plots");
  assert.ok(h.button,"boundary shortcut must be on the canvas, not in the hidden portal");
  await act(()=>h.model.setSourceCrs(" EPSG:32650 "));
  await act(()=>{ h.button.onClick();h.button.onClick(); });
  assert.equal(h.picks,1);
  assert.deepEqual(h.requests,[{path:"/api/v1/assets/ingest/local",
    data:{file_path:"fixture.geojson",layer_type:"boundary",project_id:"north",source_crs:"EPSG:32650"}}]);
  assert.deepEqual(h.bumps,[31]);
  assert.equal(h.refresh.at(-1),true);
  assert.match(h.model.ingestStatusMsg,/boundary.+2/);
  assert.equal(h.model.ingestLayerType,"plots");
  assert.equal(h.store.inspectorOpen,false);
  await act(()=>h.model.handlePickNativeLocalFile());
  assert.equal(h.requests.at(-1).data.layer_type,"plots");
  h.tab="audit";await h.render();
  assert.equal(h.button,undefined);
});

test("native cancel, invalid receipt and project switch never fall back or report a false success",async t=>{
  const h=await survey(t);
  h.pick=async()=>[];
  await act(()=>h.button.onClick());
  assert.equal(h.requests.length,0);
  assert.equal(h.clicks,0);
  h.pick=async()=>["fault.geojson"];
  h.reply=()=>({status:"ok",project_id:"wrong",layer_type:"plots"});
  await act(()=>h.button.onClick());
  assert.equal(h.bumps.length,0);
  assert.match(h.model.ingestStatusMsg,/不匹配/);
  const wait=deferred(); h.pick=()=>wait.promise;
  await act(()=>h.button.onClick());
  h.store.activeProjectId="south"; await h.render();
  await act(()=>wait.resolve(["north.geojson"]));
  assert.equal(h.requests.length,1);
  assert.equal(h.model.ingestStatusMsg,"");
  const post=deferred();h.pick=async()=>["south.geojson"];h.reply=()=>post.promise;
  await act(()=>h.button.onClick());
  h.store.activeProjectId="east";await h.render();
  await act(()=>post.resolve({status:"ok",project_id:"south",layer_type:"boundary"}));
  assert.equal(h.model.ingestStatusMsg,"");
  assert.equal(h.bumps.length,0);
});

test("browser fallback shares one input and the frozen target; ordinary file drops keep their own selection",async t=>{
  const h=await survey(t);
  window.udDesktop=undefined;
  await act(()=>h.button.onClick());
  assert.equal(h.clicks,1);
  assert.equal(h.requests.length,0);
  await act(()=>h.model.setIngestLayerType("roads"));
  const files=[new File(["{}"],"synthetic.geojson")];
  await act(()=>h.input.onChange({target:{files}}));
  assert.equal(h.requests[0].path,"/api/v1/assets/ingest/upload");
  assert.equal(h.requests[0].data.layer_type,"boundary");
  await act(()=>h.model.handleFilesSelected(files));
  assert.equal(h.requests[1].data.layer_type,"roads");
  await act(()=>h.button.onClick());
  h.store.activeProjectId="east"; await h.render();
  await act(()=>h.input.onChange({target:{files}}));
  assert.equal(h.requests.length,2);
});

test("boundary card consumes the drop exactly once and never sends documents or ambiguous groups",async t=>{
  const h=await survey(t);
  assert.ok(h.card?.onDrop,"the boundary card needs its own drop target");
  let prevented=0, stopped=0;
  const drop=files=>act(()=>{
    const event={dataTransfer:{files},preventDefault(){prevented++;},stopPropagation(){stopped++;}};
    h.card.onDragOver(event);
    h.card.onDrop(event);
  });
  const vector=new File(["{}"],"redline.GEOJSON");
  for (const files of [[vector,vector],[new File(["x"],"site.pdf")],[new File(["x"],"data.png")],[new File([],"empty.shp")]]) {
    await drop(files);
    assert.match(h.model.ingestStatusMsg,/单个|一个|格式|空文件/);
    assert.equal(h.requests.length,0);
  }
  await act(()=>h.model.setSourceCrs(" EPSG:32650 "));
  await drop([vector]);
  assert.equal(prevented,10);
  assert.equal(stopped,10);
  assert.equal(h.requests.length,1);
  assert.equal(h.requests[0].data.layer_type,"boundary");
  assert.equal(h.requests[0].data.source_crs,"EPSG:32650");
  assert.equal(h.requests[0].data.file.name,"redline.GEOJSON");
  assert.equal(h.model.ingestLayerType,"plots");
  assert.equal(h.refresh.at(-1),true);
  await act(()=>h.model.handleFilesSelected([vector]));
  assert.equal(h.requests.at(-1).data.layer_type,"plots");
  const late=h.card.onDrop;
  h.store.activeProjectId="south";
  await h.render();
  await act(()=>late({dataTransfer:{files:[vector]},preventDefault(){},stopPropagation(){}}));
  assert.equal(h.requests.length,2,"old project callback cannot write into a new project");
});
