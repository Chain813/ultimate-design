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
    navigateToStudio:(studio,tab)=>ctx.route=[studio,tab],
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
    apiPost:submit,apiUpload:submit,apiGet:async path=>({project_id:store.activeProjectId,categories:ctx.catalog??[],additional_layers:ctx.extra??[],points:ctx.points??[]})};
  const survey=load("features/site/useSurveyWorkspace.tsx",{
    "../../store/useStudioStore":{useStudioStore},"../../services/apiClient":api,"../../utils/metrics":{},
    "./assetAudit":load("features/site/assetAudit.ts"),echarts:{},
  });
  const {SiteIntakePanel}=load("features/site/SiteIntakePanel.tsx",{
    "../site/useSurveyWorkspace":survey,"../../components/ui/AppleButton":{AppleButton:"button"},
    "../../components/ui/InspectorSection":{InspectorSection:"section"},"./ChinaGisDownloadPanel":{ChinaGisDownloadPanel:"download"},
    "./OsmReferencePanel":{OsmReferencePanel:"osm"},"./RegionalClipPanel":{RegionalClipPanel:"clip"},
  });
  const {AssetAuditPanel}=load("features/site/AssetAuditPanel.tsx",{
    "../../store/useStudioStore":{useStudioStore},"../../components/ui/AppleButton":{AppleButton:"button"},
    "../../components/ui/InspectorSection":{InspectorSection:"section"},"../../components/ui/MetricRow":{StatusDot:"dot"},
  });
  const {DocsStreetviewPanel}=load("features/site/DocsStreetviewPanel.tsx",{
    "../site/useSurveyWorkspace":survey,"../../services/apiClient":api,
    "../../components/ui/AppleButton":{AppleButton:"button"},
    "../../components/ui/InspectorSection":{InspectorSection:"section"},
  });
  ctx.render=mount(t,()=>{
    ctx.model=survey.useSurveyWorkspace("assets");
    ctx.intake=SiteIntakePanel({model:ctx.model});
    ctx.audit=AssetAuditPanel({model:ctx.model});
    ctx.docs=DocsStreetviewPanel({model:ctx.model});
    return null;
  });
  await ctx.render();
  return ctx;
}
const label=node=>Array.isArray(node)?node.map(label).join(""):node?.props?label(node.props.children)
  :typeof node==="string"||typeof node==="number"?String(node):"";

test("intake shows the current target, only explicit actions; advanced tools remain mounted",async t=>{
 const h=await survey(t);
 assert.ok(h.intake);
 const options=all(h.intake).filter(n=>n.type==="option");
 assert.deepEqual(options.map(n=>n.props.value),["plots","buildings","landuse","roads","boundary","poi","traffic","gvi"]);
 const panels=all(h.intake).filter(n=>n.type==="details");
 assert.equal(panels.length,2);assert.ok(panels.every(n=>!n.props.open));
 assert.ok(["download","osm"].every(id=>all(panels[0]).some(el=>el.type===id)));
 assert.equal(h.requests.length,0);
 let stopped=false,prevented=false;
 const target=all(h.intake).find(n=>n.props["data-testid"]==="layer-drop-target");
 await act(()=>target.props.onDrop({preventDefault(){prevented=true},stopPropagation(){stopped=true},
 dataTransfer:{files:[new File(["fixture"],"fixture.geojson")]}}));
 assert.ok(stopped&&prevented);
 assert.equal(h.requests.length,1);assert.equal(h.requests[0].data.layer_type,"plots");
});
test("inventory is not a quality score; explicit check uses real counts, actions and unavailable states",async t=>{
  const h=await survey(t);
  assert.match(label(h.audit),/尚未检查/);assert.doesNotMatch(label(h.audit),/已通过/);
  h.catalog=[{id:"a",name:"红线",exists:true,record_count:0},{id:"b",name:"建筑",exists:false}];
  await act(()=>h.model.loadAssetsCatalogAndStreetview());
  assert.match(label(h.audit),/已导入 1 \/ 2 类资料/);assert.match(label(h.audit),/0 条/);
  const button=name=>all(h.audit).find(n=>n.type==="button"&&label(n)===name).props;
  await act(()=>button("去导入图层").onClick());assert.deepEqual(h.route,["site","intake"]);assert.equal(h.requests.length,0);
  h.reply=()=>({project_id:"north",items:[{id:"a",name:"红线",status:"unchecked",record_count:0},
    {id:"b",name:"建筑",status:"pass",record_count:12,valid_geom_ratio:1}]});
  await act(()=>button("开始检查").onClick());
  assert.equal(h.requests.length,1);assert.match(label(h.audit),/未评定/);assert.match(label(h.audit),/记录 12/);
  h.reply=()=>({project_id:"wrong",items:[]});await act(()=>button("重新检查").onClick());
  assert.match(label(h.audit),/质检失败/);assert.doesNotMatch(label(h.audit),/记录 12/);
});

test("inventory and check both include roads without inferring building heights",async t=>{
  const h=await survey(t);
  h.catalog=Array.from({length:16},(_,i)=>({
    id:i===0?"boundary":i===1?"buildings":"empty_"+i,exists:i<2,record_count:i<2?1:0,
  }));
  h.extra=["roads","landuse","rails","water"].map((id,i)=>({id,exists:i===0,record_count:i===0?84:0}));
  await act(()=>h.model.loadAssetsCatalogAndStreetview());
  assert.ok(label(h.audit).includes("已导入 3 项（资料 2/16，其他图层 1/4）"));
  assert.ok(label(h.audit).includes("不确认楼层等属性"));
  const report=row=>({...row,check_status:row.exists?"pass":"missing",valid_geom_ratio:row.exists?1:null});
  h.reply=()=>({project_id:"north",items:h.catalog.map(report),additional_layers:h.extra.map(report)});
  await act(()=>h.model.handleRunQualityCheck());
  assert.match(label(h.audit),/已通过 3 项/);
});

test("three task names preserve direct URLs, legacy maps and stage IDs",()=>{
  const registry=load("store/studioRegistry.ts",{});
  const tabs=registry.shellStudio("site").tabs;
  assert.deepEqual(tabs.map(t=>t.title),["导入图层","数据检查","项目资料"]);
  assert.deepEqual(tabs.map(t=>t.id),["intake","audit","documents"]);
  for(const {id} of tabs){
    assert.deepEqual(registry.resolveStudioHash("#/site/"+id),{studio:"site",tab:id});
    assert.equal(registry.studioToHash("site",id),"#/site/"+id);
  }
  assert.deepEqual(registry.resolveStudioHash("#/wb1/assets"),{studio:"site",tab:"intake"});
  assert.deepEqual(registry.STAGE_STUDIOS["03"],{studio:"site",tab:"documents"});
});

const receipt={status:"ok",project_id:"north",parse_status:"parsed",markdown:"口袋公园",keywords:["口袋公园"]};
test("empty or canceled input never submits; failures and invalid receipts invent no indicators",async t=>{
  const h=await survey(t);
  h.pick=async()=>[];
  await act(()=>h.model.handleRunMarkitdown(false));
  await act(()=>h.model.setMarkitdownInputText("fixture"));
  await act(()=>h.model.handleRunMarkitdown(true));
  assert.equal(h.requests.length,0);
  for(const reply of [()=>{throw Error("not public")},()=>({}),()=>({...receipt,project_id:"south"}),
    ()=>({...receipt,keywords:["not in text"]}),()=>({...receipt,markdown:" "}),()=>({...receipt,parse_status:"failed"})]){
    h.reply=reply;await act(()=>h.model.handleRunMarkitdown(false));assert.equal(h.model.markitdownResult,null);
    assert.match(label(h.docs),/未取得有效/);assert.doesNotMatch(label(h.docs),/2\.2|35%|25%|not public/);
  }
  assert.equal(h.requests.length,6);
});
test("only explicit text, native file, or a deliberate drop; no RAG flags, partial notice and no hidden duplicate",async t=>{
  const h=await survey(t);
  h.reply=()=>({...receipt,parse_status:"partial"});
  await act(()=>h.model.setMarkitdownInputText("口袋公园"));
  await act(()=>{void h.model.handleRunMarkitdown();void h.model.handleRunMarkitdown();});
  assert.deepEqual(h.requests,[{path:"/api/v1/assets/markitdown",data:{project_id:"north",text:"口袋公园"}}]);
  assert.match(label(h.docs),/仅提取了部分文字/);
  h.pick=async()=>["synthetic.pdf"];
  await act(()=>h.model.handleRunMarkitdown(true));
  assert.deepEqual(h.requests[1].data,{project_id:"north",file_path:"synthetic.pdf"});
  const file=new File(["fixture"],"synthetic.md");
  await act(()=>h.model.handleFilesSelected([file]));
  assert.deepEqual(Object.keys(h.requests[2].data).sort(),["file","project_id"]);
  assert.deepEqual(h.route,["site","documents"]);
  assert.equal(h.model.markitdownResult.markdown,"口袋公园");
  await act(()=>h.model.setMarkitdownInputText("different"));
  assert.equal(h.model.markitdownResult,null);
});
test("a switched project rejects old native picks, late text and late file replies, including A/B/A",async t=>{
  for(const method of ["picker","text","drop"]) {
    const h=await survey(t),gate=deferred();
    await act(()=>h.model.setMarkitdownInputText("fixture"));
    h.pick=()=>gate.promise;h.reply=()=>gate.promise;
    await act(()=>{void (method==="drop" ? h.model.handleFilesSelected([new File(["x"],"note.md")])
      :h.model.handleRunMarkitdown(method==="picker"));});
    h.store.activeProjectId="south";await h.render();
    assert.equal(h.model.runningMarkitdown,false);assert.equal(h.model.markitdownInputText,"");
    h.store.activeProjectId="north";await h.render();
    await act(()=>gate.resolve(method==="picker"?["stale.pdf"]:receipt));
    assert.equal(h.requests.length,method==="picker"?0:1);assert.equal(h.model.markitdownResult,null);
    assert.equal(h.model.markitdownError,"");
  }
});
test("street/photographs have their own view, distinguish missing and zero, use only point-specific local images",async t=>{
  const h=await survey(t);
  h.points=[{id:"1",point_id:"Point_1",gvi:null,svf:0,bvi:0.8,
    directions:{N:"heading_0.jpg",E:"east.jpg",S:"",W:""},
    image_urls:{N:"/api/v1/assets/streetview/image/Point_1/heading_0.jpg",S:"",W:"https://example.invalid/a.jpg"}}];
  await act(()=>h.model.loadAssetsCatalogAndStreetview());
  const open=title=>act(()=>all(h.docs).find(el=>el.type==="button"&&label(el)===title).props.onClick());
  await act(()=>h.model.setMarkitdownInputText("draft"));await open("街景与照片");
  assert.equal(all(h.docs).some(x=>x.type==="textarea"),false);
  assert.deepEqual(all(h.docs).filter(x=>x.type==="dd").map(label),["未测","0.0%","0.8%"]);
  assert.deepEqual(h.model.streetviewDirections.map(x=>x.url),[
    "/api/v1/assets/streetview/image/Point_1/heading_0.jpg","/api/v1/assets/streetview/image/Point_1/east.jpg","",""]);
  assert.equal(h.requests.length,0);
  await open("提取文本");assert.equal(h.model.markitdownInputText,"draft");assert.equal(h.requests.length,0);
});
