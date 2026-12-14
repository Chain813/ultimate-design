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
    "./OsmReferencePanel":{OsmReferencePanel:()=>null},
    "./RegionalClipPanel":{RegionalClipPanel:()=>null},
  });
  const {SurveyWorkspace}=load("features/site/SurveyWorkspace.tsx",{
    "./useSurveyWorkspace":survey,"react-dom":{createPortal:node=>{ctx.model=node.props.model;return null;}},
    "./BoundaryDownload":{BoundaryDownload:"boundary-download"},
    "./ProjectMaterialsPanel":{ProjectMaterialsPanel:"materials"},
    "./SiteStudio":{SiteStudio:"site"},"../diagnosis/DiagnosisStudio":{},
  });
  ctx.render=mount(t,()=>{
    const tree=SurveyWorkspace({studio:"site",tab:ctx.tab,inspectorTarget:{hidden:true}});
    ctx.card=all(tree).find(e=>e.props["data-testid"]==="boundary-drop-target")?.props;
    ctx.button=all(tree).find(e=>e.props["data-testid"]==="canvas-import-boundary")?.props;
    ctx.download=all(tree).find(e=>e.type==="boundary-download")?.props;
    ctx.materials=all(tree).find(e=>e.type==="materials")?.props;
    const intake=all(SiteIntakePanel({model:ctx.model}));
    ctx.input=intake.find(e=>e.type==="input" && e.props.type==="file")?.props;
    ctx.drop=intake.find(e=>e.props["data-testid"]==="layer-drop-target")?.props;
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
  assert.equal(h.download?.ingesting,false);
  await act(()=>h.model.setSourceCrs(" EPSG:32650 "));
  await act(()=>{ h.button.onClick();h.button.onClick(); });
  assert.equal(h.picks,1);
  assert.deepEqual(h.requests,[{path:"/api/v1/assets/ingest/local",
    data:{file_path:"fixture.geojson",layer_type:"boundary",project_id:"north",source_crs:undefined}}]);
  assert.equal(h.model.sourceCrs,"");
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
  assert.equal(h.requests[0].data.source_crs,undefined);
  assert.equal(h.model.sourceCrs,"");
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

test("panel CRS is consumed once by the selected file, even across cancellation and an invalid reply",async t=>{
  const h=await survey(t);
  await act(()=>h.model.setIngestLayerType("boundary"));
  await act(()=>h.model.setSourceCrs(" EPSG:3857 "));
  h.pick=async()=>["plain.shp"];
  await act(()=>h.model.handlePickNativeLocalFile());
  assert.equal(h.requests[0].data.source_crs,"EPSG:3857");
  assert.equal(h.model.sourceCrs,"");
  h.pick=async()=>["tagged.geojson"];
  await act(()=>h.button.onClick());
  assert.equal(h.requests[1].data.source_crs,undefined);
  await act(()=>h.model.setSourceCrs("EPSG:4326"));
  h.pick=async()=>[];
  await act(()=>h.model.handlePickNativeLocalFile());
  assert.equal(h.model.sourceCrs,"");
  await act(()=>h.model.setSourceCrs("EPSG:3857"));
  h.pick=async()=>["wrong.shp"];
  h.reply=()=>{throw Error("冲突");};
  await act(()=>h.model.handlePickNativeLocalFile());
  assert.match(h.model.ingestStatusMsg,/冲突/);
  assert.equal(h.model.sourceCrs,"");
  assert.equal(h.bumps.length,2);
  await act(()=>h.model.setSourceCrs("EPSG:3857"));
  await act(()=>h.model.setIngestLayerType("roads"));
  assert.equal(h.model.sourceCrs,"");
});

test("manual CRS is scoped to panel drop or its own browser picker, not the canvas or another project",async t=>{
  const h=await survey(t);
  window.udDesktop=undefined;
  const files=[new File(["shape"],"plain.zip")];
  const drop=list=>act(()=>h.drop.onDrop({preventDefault(){},stopPropagation(){},dataTransfer:{files:list}}));
  await act(()=>h.model.setSourceCrs("EPSG:3857"));
  await drop([...files,...files]);
  assert.equal(h.requests.length,0);
  assert.equal(h.model.sourceCrs,"");
  await act(()=>h.model.setSourceCrs(" EPSG:3857 "));
  await drop(files);
  assert.equal(h.requests[0].data.source_crs,"EPSG:3857");
  assert.equal(h.model.sourceCrs,"");
  await act(()=>h.model.setSourceCrs("EPSG:4326"));
  await act(()=>h.model.handleFilesSelected(files));
  assert.equal(h.requests[1].data.source_crs,undefined);
  await act(()=>h.model.setSourceCrs("EPSG:3857"));
  await act(()=>h.model.handlePickNativeLocalFile());
  assert.equal(h.model.sourceCrs,"");
  await act(()=>h.input.onChange({target:{files}}));
  assert.equal(h.requests[2].data.source_crs,"EPSG:3857");
  await act(()=>h.model.setSourceCrs("EPSG:3857"));
  await act(()=>h.button.onClick());
  await act(()=>h.input.onChange({target:{files}}));
  assert.equal(h.requests[3].data.source_crs,undefined);
  await act(()=>h.model.setSourceCrs("EPSG:3857"));
  await act(()=>h.model.handlePickNativeLocalFile());
  h.store.activeProjectId="south";await h.render();
  await act(()=>h.input.onChange({target:{files}}));
  assert.equal(h.requests.length,4);
});

test("saved-boundary download uses authenticated bytes; project changes and in-progress edits cannot leak a file",async t=>{
  const revision="0".repeat(32);
  const canvas={activeProjectId:"a",mapDrawMode:"none",
    projectViewport:{project_id:"a",fit_source:"boundary",fit_revision:revision}};
  const useStudioStore=Object.assign(select=>select(canvas),{getState:()=>canvas});
  const {BoundaryDownload}=load("features/site/BoundaryDownload.tsx",{
    "../../store/useStudioStore":{useStudioStore},
    "../../services/apiClient":{ensureRuntimeInitialized:async()=>{},getSessionToken:()=>"test",buildApiUrl:p=>p},
  });
  const clicks=[],requests=[],revoke=[],removed=[];
  doc.createElement=tag=>{
    assert.equal(tag,"a");
    return {click(){clicks.push([this.download,require("node:buffer").resolveObjectURL(this.href)])},
      remove(){removed.push(this.href)}};
  };
  doc.body={appendChild:a=>assert.match(a.href,/^blob:/)};
  window.setTimeout=fn=>revoke.push(fn);
  const file=kind=>"study_boundary_a_"+revision+"."+(kind==="geojson"?"geojson":"zip");
  const reply=(kind="geojson",name=file(kind),data="test bytes")=>new Response(data,{headers:{
    "Content-Type":kind==="geojson"?"application/geo+json":"application/zip",
    "Content-Disposition":'attachment; filename="'+name+'"',
  }});
  let res=reply(),ingesting=false,tree;
  t.mock.method(global,"fetch",async(path,opts)=>{requests.push([path,opts]);return res});
  const render=mount(t,()=>{tree=all(BoundaryDownload({ingesting}));return null});
  const controls=()=>tree.filter(e=>e.type==="button").map(e=>e.props);
  const click=i=>act(()=>{controls()[i].onClick()});
  await render();
  assert.deepEqual(controls().map(b=>b.children),["下载 GeoJSON","下载 Shapefile ZIP"]);
  await click(0);
  res=reply("shp",file("shp"),new Uint8Array([80,75,3,4,0,255]));
  await click(1);
  assert.equal(clicks.length,2);
  assert.equal(clicks[0][0],file("geojson")); assert.equal(await clicks[0][1].text(),"test bytes");
  assert.equal(clicks[1][0],file("shp"));
  assert.deepEqual([...new Uint8Array(await clicks[1][1].arrayBuffer())],[80,75,3,4,0,255]);
  assert.equal(removed.length,2);
  for(const release of revoke) release();
  assert.ok(removed.every(url=>!require("node:buffer").resolveObjectURL(url)));
  for(const [i,[path,opts]] of requests.entries()){
    assert.equal(path,"/api/v1/assets/boundary/export?project_id=a&revision="+revision+"&format="+(i?"shp":"geojson"));
    assert.equal(opts.headers["X-UD-Token"],"test");assert.equal(opts.cache,"no-store");
  }
  for(const invalid of [reply("shp"),reply("geojson","wrong.geojson"),reply("geojson",file("geojson"),""),
    Response.json({detail:"请刷新红线"},{status:409})]){
    res=invalid;await click(0);assert.ok(tree.find(e=>e.props.role==="alert"));
  }
  const count=requests.length;
  const saved=canvas.projectViewport;
  for(const view of [null,{...saved,project_id:"b"},{...saved,fit_source:"layers"},{...saved,fit_revision:null}]){
    canvas.projectViewport=view;await render();
    assert.ok(controls().every(b=>b.disabled));await click(0);
  }
  canvas.projectViewport=saved;ingesting=true;await render();await click(1);
  ingesting=false;canvas.mapDrawMode="boundary";await render();await click(1);
  assert.equal(requests.length,count);
  canvas.mapDrawMode="none";
  for(const change of [{activeProjectId:"b"},{projectViewport:{...saved,fit_revision:"1".repeat(32)}}]){
    const wait=deferred();res=wait.promise;
    await act(()=>{ controls()[0].onClick();controls()[1].onClick(); });
    assert.ok(controls().every(b=>b.disabled));
    Object.assign(canvas,change);await render();
    assert.ok(requests.at(-1)[1].signal.aborted);
    await act(()=>wait.resolve(reply()));
    Object.assign(canvas,{activeProjectId:"a",projectViewport:saved});await render();
  }
  assert.equal(requests.length,count+2);assert.equal(clicks.length,2);
});

test("the documents canvas owns project materials; drops outside do not invoke GIS or automatic extraction",async t=>{
  let drop;
  t.mock.method(doc,"addEventListener",(type,handler)=>{if(type==="drop") drop=handler;});
  const h=await survey(t);
  assert.equal(h.materials,undefined);
  h.tab="documents";
  await h.render();
  assert.ok(h.materials && !h.materials.misplaced);
  for(const name of ["方案.PDF","说明.docx","成果.pptx"]){
    let prevented=false;
    await act(()=>drop({dataTransfer:{types:["Files"],files:[new File(["synthetic"],name)]},
      preventDefault(){prevented=true;}}));
    assert.ok(prevented && h.materials.misplaced);
    assert.equal(h.requests.length,0);
    await act(()=>h.materials.onDismiss());
    assert.equal(h.materials.misplaced,false);
  }
  assert.equal(h.clicks+h.picks,0);
  h.tab="intake";await h.render();
  assert.equal(h.materials,undefined);
  await act(()=>drop({dataTransfer:{types:["Files"],files:[new File(["{}"],"地块.geojson")]},preventDefault(){}}));
  assert.equal(h.requests[0].data.layer_type,"plots");
});
