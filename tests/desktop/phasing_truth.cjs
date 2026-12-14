// Real React hooks, mocked HTTP and ECharts. No native UI or user data.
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
async function mount(t, rows, init={}) {
  const c={reads:[],writes:[],frames:[],charts:new Map(),rows, ...init};
  c.state={activeProjectId:"north",lockedTargetPlot:init.noLock?null:{project_id:"north",plot_id:0,name:"同名"}};
  const useStudioStore=sel=>sel?sel(c.state):c.state;
  useStudioStore.getState=()=>c.state;
  const packet=(plots,revision)=>({status:"ok",project_id:c.state.activeProjectId,
    target_plot_id:c.state.lockedTargetPlot==null?null:String(c.state.lockedTargetPlot.plot_id),
    target_plot:c.state.lockedTargetPlot,plots,revision:revision.repeat(64),read_only:false});
  const apiGet=async url=>{c.reads.push(url);return c.read?c.read():packet(c.rows,"a");};
  const apiPut=async (url,body)=>{c.writes.push(body);if(c.send)return c.send(body);
    c.rows=c.rows.map(r=>({...r,...body.plots.find(p=>p.plot_id===String(r.plot_id))}));return packet(c.rows,"b");};
  const echarts={getInstanceByDom(){},init:()=>{let dead=false,kind;return {
    setOption(data){kind=data.series[0].type;c.charts.set(kind,data);},isDisposed:()=>dead,resize(){},
    dispose(){dead=true;c.charts.delete(kind);},
  }}};
  const {PhasingGanttView}=load("PhasingGanttView.tsx",{
    "../../store/useStudioStore":{useStudioStore},"../../services/apiClient":{apiGet,apiPut},echarts});
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  function Probe(){
    c.tree=PhasingGanttView({active:true,targetPlot:c.state.lockedTargetPlot??{plot_id:"",name:"全项目"}});
    find(c.tree,node=>{if(node.props.ref)node.props.ref.current={};return false});
    c.text=text(c.tree);c.frames.push(c.text);
    return null;
  }
  c.render=()=>act(()=>root.render(React.createElement(Probe)));
  c.button=()=>button(c.tree,"保存分期台账");
  c.save=()=>act(()=>c.button().onClick());
  c.field=(id,field)=>{
    const match=find(c.tree,n=>n.props["aria-label"]?.includes("("+id+") "+field));
    assert.ok(match,"editable "+id+" "+field);return match;
  };
  c.change=(id,field,value)=>act(()=>c.field(id,field).onChange({target:{value}}));
  t.after(()=>act(()=>root.unmount()));
  await c.render();return c;
}
const row=(plot_id,overrides={})=>({plot_id,name:"同名",phase:"",renewal_mode:"",
  start_year:null,duration_years:null,investment_wan:null,funding_source:"",macro_role:"",...overrides});
test("no placeholders, automatic year, false payback, or write on an empty schedule",async t=>{
  const x=await mount(t,[],{noLock:true});
  assert.ok(x.frames.every(frame=>!/CC-CORE|35\.0%|财政 25%|8\.4 年|IRR|2026|优先启动/.test(frame)));
  assert.match(x.text,/暂无地块/);
  assert.equal(x.charts.size,0);assert.ok(x.button().disabled);
  await x.save();assert.equal(x.writes.length,0);
});
test("zero ID and true zero cost survive; unknown costs and periods stay blank",async t=>{
  const x=await mount(t,[row(0,{investment_wan:0}),row(1)]);
  assert.ok(x.reads[0].includes("project_id=north"));
  assert.equal(x.field(0,"投资额").value,0);assert.equal(x.field(1,"投资额").value,"");
  assert.match(x.text,/全周期总投资待补/);
  assert.ok(x.button().disabled);
  await x.change(0,"建设分期","近期");
  assert.equal(x.field(0,"开始年份").value,"");
  assert.equal(x.field(0,"工期").value,"");
  await x.save();
  const req=x.writes[0];
  assert.equal(req.project_id,"north");assert.equal(req.target_plot_id,"0");
  assert.equal(req.revision,"a".repeat(64));assert.equal(req.plots[0].plot_id,"0");
  assert.deepEqual(req.plots,[{plot_id:"0",name:"同名",phase:"近期"}]);
  assert.equal(x.field(0,"投资额").value,0);assert.equal(x.field(1,"投资额").value,"");
  assert.match(x.text,/已保存/);
  await x.change(1,"投资额","0");
  assert.match(x.text,/全周期总投资0 万元/);assert.doesNotMatch(x.text,/0\.0%|已保存/);
  await x.change(1,"投资额","");assert.match(x.text,/全周期总投资待补/);
});
test("real years and money, including out-of-window dates, drive both charts",async t=>{
  const x=await mount(t,[
    row(0,{phase:"近期",renewal_mode:"留",investment_wan:200,start_year:2045,duration_years:11}),
    row(1,{phase:"远期",renewal_mode:"拆",investment_wan:600,start_year:2057,duration_years:2})
  ],{noLock:true});
  assert.match(x.text,/25\.0%/);assert.match(x.text,/800 万元/);
  const gantt=x.charts.get("bar");
  assert.equal(gantt.xAxis.axisLabel.formatter(0),"2045");
  assert.deepEqual(gantt.series[0].data,[0,12]);assert.deepEqual(gantt.series[1].data,[11,2]);
  assert.deepEqual(x.charts.get("pie").series[0].data.map(d=>d.value),[200,0,600]);
  await x.change(0,"建设分期","中期");
  assert.equal(x.field(0,"开始年份").value,2045);assert.equal(x.field(0,"工期").value,11);
  await x.change(0,"投资额","-1"); await x.save(); assert.equal(x.writes.length,0);
  await x.change(0,"投资额","0.25");await x.change(1,"工期","0");
  await x.save();assert.equal(x.writes.length,0);
  await x.change(1,"工期","6");await x.save();assert.equal(x.writes.length,1);
  assert.equal(x.writes[0].target_plot_id,null);
  assert.equal(x.writes[0].plots[0].investment_wan,0.25);
  assert.equal(x.writes[0].plots[1].duration_years,6);
});
test("no success for empty, crossed, stale, modified or forbidden receipts",async t=>{
  const x=await mount(t,[row(0)]);
  const valid={status:"ok",project_id:"north",target_plot_id:"0",target_plot:x.state.lockedTargetPlot,revision:"b".repeat(64)};
  await x.change(0,"资金来源","草稿");
  for(const change of [null,{project_id:"south"},{target_plot_id:"1"},{status:"failed"},
                       {revision:undefined},{plots:[row(0)]},{revision:"a".repeat(64)},"403"]) {
    x.send=body=>{if(change==="403")throw Error("403");return change?{...valid,plots:[row(0,body.plots[0])],...change}:{}};
    await x.save();assert.doesNotMatch(x.text,/已保存/);
    assert.equal(x.field(0,"资金来源").value,"草稿");
  }
  assert.equal(x.writes.length,8);
});
test("a delayed save cannot overwrite B, a new lock or a return to A",async t=>{
  const x=await mount(t,[row(0),row(1)]);
  let release,wait;
  x.send=body=>new Promise(r=>{release=()=>r({...body,status:"ok",revision:"b".repeat(64)})});
  await x.change(0,"投资额","1919");
  await act(()=>{wait=x.button().onClick()});
  x.frames=[];
  x.state.activeProjectId="south";x.state.lockedTargetPlot=null;x.rows=[row(2,{name:"B"})];await x.render();
  x.state.activeProjectId="north";x.state.lockedTargetPlot={project_id:"north",plot_id:1,name:"同名"};
  x.rows=[row(0),row(1)];await x.render();
  await act(async()=>{release();await wait});
  assert.ok(x.frames.every(frame=>!/1919|1,919|已保存/.test(frame)));
  assert.equal(x.field(0,"投资额").value,"");
});
test("refuse a wrong project, an unversioned ledger, a missing ID or a read-only example",async t=>{
  const valid={status:"ok",project_id:"north",target_plot_id:"0",target_plot:{project_id:"north",plot_id:0,name:"同名"},revision:"a".repeat(64),plots:[row(0)]};
  for (const invalid of [{project_id:"south"},{revision:""}, {plots:[]},{plots:[row(1)]},{plots:[row(null)]},{plots:[row(0,{name:"异名"})]},{plots:[row(0,{phase:false})]},{target_plot:null},{plots:[row(0),row(0)]},
                         {read_only:true,example:true}]) {
    const x=await mount(t,[],{read:()=>({...valid,...invalid})});
    assert.ok(x.button().disabled);await x.save();assert.equal(x.writes.length,0);
    if(invalid.example)assert.match(x.text,/只读示例.*同名/);
  }
});
test("a late project A read cannot replace the new project B ledger",async t=>{
  let release;
  const x=await mount(t,[],{read:()=>new Promise(r=>{release=r})});
  x.read=null;x.state.activeProjectId="south";x.state.lockedTargetPlot=null;
  x.rows=[row(1,{name:"乙",investment_wan:6})];await x.render();
  await act(()=>release({status:"ok",project_id:"north",target_plot_id:"0",target_plot:{
    project_id:"north",plot_id:0,name:"同名"},revision:"c".repeat(64),plots:[row(0,{investment_wan:80})]}));
  assert.equal(x.field(1,"投资额").value,6);assert.doesNotMatch(x.text,/同名|80 万元/);
  assert.equal(x.writes.length,0);
});
