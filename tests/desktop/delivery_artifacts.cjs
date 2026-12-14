// node tests/desktop/delivery_artifacts.cjs
// Real React hooks and JSX callbacks; no native window, network, user project or model.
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
global.window = Object.assign(new EventTarget(), {document:doc, HTMLIFrameElement:class {}, setInterval, clearInterval});
global.IS_REACT_ACT_ENVIRONMENT = true;

function load(file, deps) {
  const src = fs.readFileSync(path.join(frontend, "src/features/delivery", file), "utf8");
  const {outputText} = ts.transpileModule(src, {fileName:file, compilerOptions:{
    target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS, jsx:ts.JsxEmit.ReactJSX}});
  const mod = {}, imports = {react:React, "react/jsx-runtime":dep("react/jsx-runtime"),
    "react-dom":{createPortal:tree => tree}, "lucide-react":{}, "../../components/ui":{},
    "./DeliveryInspector":{}, "../../utils/metrics":{bcrToPercent:()=>0,percentPointValue:()=>0}, ...deps};
  new Function("require", "exports", outputText)(id => {
    assert.ok(id in imports, "Unexpected dependency " + id);
    return imports[id];
  }, mod);
  return mod;
}
const text = node => Array.isArray(node) ? node.map(text).join("") :
  typeof node === "string" || typeof node === "number" ? String(node) :
  node?.props ? text(node.props.children) : "";
const find = (node, test) => {
  if (Array.isArray(node)) return node.map(item=>find(item,test)).find(Boolean);
  if (!node?.props) return;
  return test(node) ? node.props : find(node.props.children, test);
};
const button = (tree, label) => {
  const found = find(tree, node => node.props.onClick && text(node).includes(label));
  assert.ok(found, "button: " + label);
  return found;
};
const route = { "compose-a3":"a3", "export-dxf":"dxf", "export-docx":"guideline", "render-drawing":"drawing" };
const layers = ["01_BOUNDARY","02_EXISTING_BLDG","03_PROPOSED_BLDG","04_ROAD_CENTER","05_GREEN_SPACE"];
const keyed = values => Object.fromEntries(layers.map((name,i)=>[name,values[i]]));
function receipt(kind, project="one", plot="0") {
  const filename = {drawing:"dr_051_100_a.png", a3:"A3_DR-051_100_b.png", dxf:"qa.dxf",
    report:"report.docx", guideline:"guide.docx"}[kind];
  return {status:"ok", project_id:project, target_plot_id:plot, kind, filename, size_bytes:1789,
    output_path:"C:/QA/output/deliverables/" + project + "/" + filename, created_at:1700000000, sha256:"a".repeat(64),
    download_url:"/output/deliverables/" + project + "/" + filename, width:2240, height:1584,
    entity_counts:keyed([3,0,0,4,0]), layer_aci:keyed([1,8,2,5,3])};
}

const documentModel = load("guidelineDocument.ts");
async function view(t, initial={}) {
  const ctx = {calls:[], initial, history:[], files:[], ...initial};
  ctx.target = {name:"QA", plot_id:"0", area_m2:500, far:0};
  ctx.state = {activeProjectId:"one",lockedTargetPlot:ctx.target,fusedPlots:[ctx.target],jobs:[],
    refreshJobs:async()=>ctx.refresh?.()};
  const useStudioStore = selector => selector ? selector(ctx.state) : ctx.state;
  useStudioStore.getState = () => ctx.state;
  const api = {
    buildApiUrl:p => p, pickLocalFile:async()=>["C:/QA/owned.png"],
    apiGet:async url => {
      if (url.includes("/artifacts?")) return {project_id:ctx.state.activeProjectId,status:"ok",invalid_count:0,artifacts:ctx.history};
      if (url.includes("/stage12/state")) return {project_id:ctx.state.activeProjectId,status:"ok",design_guideline:ctx.full||"",
        chapters:[{id:"1",num:"第一章",title:"总则",content:"SOURCE_ONE"}]};
      if (url.includes("drawings")) return {project_id:ctx.state.activeProjectId,status:"ok",catalog:[]};
      return {};
    },
    apiPost:async(url,body)=>{
      const endpoint=url.split("/").pop();
      ctx.calls.push({endpoint,body});
      if (ctx.respond) return ctx.respond(endpoint,body);
      if (endpoint==="compile-report") return {status:"ok",project_id:ctx.state.activeProjectId,job_id:"job1"};
      return receipt(route[endpoint],ctx.state.activeProjectId);
    },
    streamSSE:(url,body,onEvent,onEnd)=>{
      queueMicrotask(()=>{ onEvent({job_id:"job1",status:"succeeded",result:receipt("report")}); onEnd(); });
      return new AbortController();
    },
  };
  const deps = {"../../store/useStudioStore":{useStudioStore},"../../services/apiClient":api,
    "../studioFeature":{useTargetPlot:()=>ctx.target,useActiveStreams:()=>({trackStream:ctrl=>ctrl, releaseStream:()=>{}})},
    "./guidelineDocument":documentModel};
  const shared=deps["./deliveryShared"]=load("deliveryShared.ts",deps);
  const {AtlasExportView}=load("AtlasExportView.tsx",deps);
  const {GuidelineEditorView}=load("GuidelineEditorView.tsx",deps);
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  function Probe() {
    const draft=shared.useGuidelineArtifact();
    const props={active:true,targetPlot:ctx.target,lockedTargetPlot:ctx.target,guidelineArtifact:draft,handleOpenDeliverableDir:async()=>{}};
    ctx.draft=draft;
    ctx.guide=GuidelineEditorView(props);
    ctx.atlas=AtlasExportView(props);
    return null;
  }
  ctx.render=()=>act(()=>root.render(React.createElement(Probe)));
  ctx.click=(label,page="atlas")=>act(()=>button(ctx[page],label).onClick());
  ctx.switch=async id=>{ctx.state.activeProjectId=id; await ctx.render();};
  await ctx.render();
  t.after(()=>act(()=>root.unmount()));
  return ctx;
}

test("real counts and ACI come from receipt, empty and forged results never succeed", async t=>{
  const x=await view(t);
  assert.match(text(x.atlas),/暂无已核验的 DXF/);
  assert.doesNotMatch(text(x.atlas),/386|300DPI|161 页|164条/);
  x.respond=()=>({});
  for(const label of ["渲染单图","拼装 A3","导出 DXF","批量导出","编译说明书"]) {
    await x.click(label);
    assert.match(text(x.atlas),/导出未完成/);
  }
  x.respond=()=>receipt("dxf","two");
  await x.click("导出 DXF");
  assert.match(text(x.atlas),/导出未完成/);
  x.respond=()=>({...receipt("dxf"),entity_counts:keyed([0,0,0,0,0])});
  await x.click("导出 DXF");
  assert.match(text(x.atlas),/导出未完成/);
  x.respond=null;
  await x.click("导出 DXF");
  const s=text(x.atlas);
  assert.match(s,/文件已核验/);
  assert.match(s,/01_BOUNDARY规划研究范围ACI 13/);
  assert.match(s,/04_ROAD_CENTER道路中心线ACI 54/);
  assert.equal(find(x.atlas, n=>n.type==="span" && n.props.children==="ACI 30"), undefined);
  assert.equal(find(x.atlas, n=>n.type==="td" && n.props.children==="386"), undefined);
});

test("A → B → A while first step pending cannot submit steps 2-4",async t=>{
  const x=await view(t);
  let release,wait;
  x.respond=()=>new Promise(resolve=>{release=resolve;});
  await act(()=>{wait=button(x.atlas,"批量导出").onClick();});
  assert.equal(x.calls.length,1);
  assert.deepEqual([x.calls[0].body.project_id,x.calls[0].body.target_plot_id],["one","0"]);
  await x.switch("two");
  await x.switch("one");
  await act(async()=>{release(receipt("a3"));await wait;});
  assert.equal(x.calls.length,1);
  assert.doesNotMatch(text(x.atlas),/A3_DR-051_100|文件已核验|已分别导出/);
});

test("a late success after job refresh never lands in a new project",async t=>{
  const x=await view(t);
  let release,wait;
  x.refresh=()=>new Promise(resolve=>{release=resolve;});
  await act(()=>{wait=button(x.atlas,"导出 DXF").onClick();});
  await x.switch("two");
  await act(async()=>{release();await wait;});
  assert.doesNotMatch(text(x.atlas),/qa\.dxf|文件已核验/);
});

test("one A3 form for single and batch; explicit chapter choice reaches both Word exports",async t=>{
  const x=await view(t,{full:"SOURCE_ONE"});
  const chapter=find(x.guide,n=>n.type==="textarea" && !n.props["aria-label"]);
  await act(()=>chapter.onChange({target:{value:"EDITED_NEW"}}));
  assert.ok(button(x.guide,"导出 Word").disabled);
  await x.click("批量导出");
  assert.equal(x.calls.length,0);
  const choose=find(x.guide,n=>n.props["aria-label"]==="导则导出版本");
  await act(()=>choose.onChange({target:{value:"chapters"}}));
  await x.click("导出 Word","guide");
  assert.match(x.calls[0].body.content,/EDITED_NEW/);
  assert.doesNotMatch(x.calls[0].body.content,/SOURCE_ONE/);
  await x.click("选择工程底图");
  await x.click("拼装 A3");
  await x.click("批量导出");
  assert.deepEqual(x.calls.map(c=>c.endpoint),["export-docx","compose-a3","compose-a3","export-dxf","export-docx","compile-report"]);
  assert.deepEqual(x.calls[1].body,x.calls[2].body);
  assert.equal(x.calls[2].body.image_path,"C:/QA/owned.png");
  assert.equal(x.calls[2].body.scale_text,"1:1,500");
  assert.equal(x.calls[0].body.content,x.calls[4].body.content);
  assert.equal(x.calls[0].body.content,x.calls[5].body.guideline_draft);
  assert.match(text(x.atlas),/已分别导出 4 个文件/);
});

test("partial batch stops at the failure, does not bill or report full completion",async t=>{
  const x=await view(t);
  x.respond=endpoint=>endpoint==="compose-a3"?receipt("a3"):{};
  await x.click("批量导出");
  assert.deepEqual(x.calls.map(c=>c.endpoint),["compose-a3","export-dxf"]);
  assert.match(text(x.atlas),/批量导出未完成，已保存 1 个文件/);
});

test("verified history is restored and old project files hidden after switch",async t=>{
  const x=await view(t,{history:[receipt("dxf")]});
  assert.match(text(x.atlas),/qa\.dxf/);
  await x.switch("two");
  assert.doesNotMatch(text(x.atlas),/qa\.dxf/);
  assert.match(text(x.atlas),/未能读取本工程交付记录/);
});

test("overview reopens receipt after remount even without jobs; rechecks deleted and cross-project entries",async t=>{
  const live = process.env.UD_SYNTHETIC_RECEIPT ? JSON.parse(process.env.UD_SYNTHETIC_RECEIPT) : receipt("dxf");
  const state={activeProjectId:live.project_id,projects:[{id:live.project_id,name:"QA"}],jobs:[],fusedPlots:[],stageBus:{}};
  const useStudioStore=selector=>selector?selector(state):state;
  useStudioStore.getState=()=>state;
  let history=[live],tree,opened=[];
  const api={apiGet:async url=>url.includes("/artifacts?")?
    {status:"ok",project_id:state.activeProjectId,artifacts:history,invalid_count:0}:{},
    openInExplorer:async path=>{opened.push(path);return true;}};
  const deps={"../../store/useStudioStore":{useStudioStore},"../../services/apiClient":api,
    "./guidelineDocument":documentModel,"../studioFeature":{}};
  const shared=load("deliveryShared.ts",deps);
  const Page=load("../overview/OverviewStudio.tsx",{...deps, "../delivery/deliveryShared":shared,
    "../../components/shell/ProjectCreateForm":{ProjectCreateForm:()=>null},
    "../../components/ui/AppleButton":{}, "../../components/ui/EmptyState":{},
    "../../components/ui/InspectorSection":{}, "../../components/ui/MetricRow":{},
    "../../store/studioRegistry":{STUDIOS:[{id:"delivery",label:"Delivery"}],
      computeStudioCompletion:()=>({progress:0})},
  }).default;
  function Probe(){tree=Page({tab:"overview",stageTarget:{},inspectorTarget:null});return null;}
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  const render=key=>act(()=>root.render(React.createElement(Probe,{key})));
  const entry=()=>find(tree,n=>typeof n.props.label==="string"&&n.props.label.startsWith("DXF · "));
  t.after(()=>act(()=>root.unmount()));
  await render(1);
  assert.ok(entry());
  await render(2);
  assert.equal(entry().label,"DXF · "+shared.formatBytesTabular(live.size_bytes));
  await act(()=>entry().value.props.onClick());
  assert.deepEqual(opened,[live.output_path]);
  history=[];
  await act(()=>entry().value.props.onClick());
  assert.equal(opened.length,1);
  assert.equal(entry(),undefined);
  state.activeProjectId="other";
  history=[live];
  await render(2);
  assert.equal(entry(),undefined);
  assert.match(text(tree),/暂时无法核对交付记录/);
});
