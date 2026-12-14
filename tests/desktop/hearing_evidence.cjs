// node --test tests/desktop/hearing_evidence.cjs — real React hooks, no Electron or network.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep = id => require(path.join(frontend, "node_modules", id));
const React = dep("react");
const ts = dep("typescript");
const {createRoot} = dep("react-dom/client");
global.document = {nodeType:9, addEventListener(){}, documentElement:{nodeName:"HTML"}};
global.window = {document, HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => { await fn(); });
const src = fs.readFileSync(path.join(frontend,"src/features/delivery/NormsHearingView.tsx"),"utf8");
const {outputText} = ts.transpileModule(src,{fileName:"NormsHearingView.tsx",compilerOptions:{
  module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, jsx:ts.JsxEmit.ReactJSX,
}});
const find = (node, test) => Array.isArray(node) ? node.map(n=>find(n,test)).find(Boolean)
  : !node?.props ? null : test(node.props) ? node.props : find(node.props.children,test);
const text = node => Array.isArray(node) ? node.map(text).join("") : node?.props
  ? text(node.props.children) + (node.type==="textarea" ? node.props.value : "") : String(node??"");
const plot = {plot_id:"1",name:"同名地块"};
async function mount(t, initial=plot) {
  const store = {activeProjectId:"a",fusedPlots:initial?[initial]:[],lockedTargetPlot:initial};
  const useStudioStore = selector => selector(store);
  useStudioStore.getState = () => store;
  const calls = [], streams = new Set();
  const deps = {
    react:React, "react/jsx-runtime":dep("react/jsx-runtime"), "lucide-react":{},
    "../../utils/metrics":{percentPointValue:()=>0}, "../../components/ui":{},
    "../../store/useStudioStore":{useStudioStore}, "./DeliveryInspector":{},
    "../studioFeature":{useActiveStreams(){
      React.useEffect(()=>()=>{for(const ctrl of streams)ctrl.abort(); streams.clear();},[]);
      return {trackStream:c=>(streams.add(c),c),releaseStream:c=>streams.delete(c)};
    }},
    "../../services/apiClient":{apiGet:async()=>({}),streamSSE(url,body,event,done,fail) {
      assert.ok(url.endsWith("/stage16/hearing/stream"));
      const ctrl=new AbortController();
      calls.push({body,ctrl,event,done,fail});
      return ctrl;
    }},
  };
  const mod = {};
  new Function("require","exports",outputText)(id=>deps[id],mod);
  const root = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:document,addEventListener(){}});
  let tree;
  function Session({node}) { tree=node.type(node.props); return null; }
  function Harness() {
    const targetPlot = store.lockedTargetPlot || {plot_id:"待选择地块",name:"待选择地块",far:NaN};
    const node = mod.NormsHearingView({active:true,targetPlot});
    if (typeof node.type==="function") return React.createElement(Session,{key:node.key,node});
    tree=node;
    return null;
  }
  const render=()=>act(()=>root.render(React.createElement(Harness)));
  t.after(()=>act(()=>root.unmount()));
  await render();
  const button=()=>find(tree,p=>p.onClick && text(p.children).includes("开始模拟听证"));
  return {store,render,button,calls,view:()=>text(tree),setPlot:async p=>{
    store.lockedTargetPlot=p; store.fusedPlots=[p]; await render();
  }, start:async()=>{assert.ok(!button().disabled); await act(()=>button().onClick()); return calls.at(-1);},
  next:()=>act(()=>find(tree,p=>p["aria-pressed"]===false).onClick()),
  edit:()=>act(()=>find(tree,p=>p.rows===3).onChange({target:{value:"调整后的条件"}}))};
}
const context = c=>({project_id:"a",target_plot_id:"1",target_plot:plot.name,scenario_key:c.body.scenario_key});
function emit(c,overrides={}) {
  const scope=context(c), rag_citations=[{source:"本轮材料",clause:"材料摘要"}];
  c.event({...scope,type:"hearing_start",rag_citations});
  const dialogue=["甲","乙","丙"].map(role=>({role,text:"讨论意见",satisfaction:91}));
  dialogue.forEach(s=>c.event({...scope,type:"speaker_statement",...s}));
  c.event({...scope,type:"hearing_verdict",dialogue,rag_citations,reasoning:"本轮结论",
    passed:true,consensus_index:91,...overrides});
}
const clean = s=>assert.doesNotMatch(s,/84\.5%|裁定通过|已同步|GB 50180|FAR 1\.92|≤ 18m|91\.0%|本轮结论|本轮材料/);
test("empty workspace and first render have no invented minutes, law, score or sync",async t=>{
  const ui=await mount(t,null);
  clean(ui.view()); assert.ok(ui.button().disabled); assert.equal(ui.calls.length,0);
  await ui.setPlot(plot); clean(ui.view()); assert.ok(!ui.button().disabled);
});
test("a scoped run waits for EOF; references are retrieved, not regulatory approval",async t=>{
  const ui=await mount(t);
  const c=await ui.start(); assert.equal(c.body.project_id,"a"); assert.equal(String(c.body.target_plot_id),"1");
  await act(()=>emit(c)); assert.doesNotMatch(ui.view(),/91\.0%|已同步/);
  await act(c.done);
  assert.match(ui.view(),/91\.0%/); assert.match(ui.view(),/本轮材料/); assert.match(ui.view(),/本轮结论/);
  assert.doesNotMatch(ui.view(),/已同步|裁定通过|GB 50180/);
  await ui.next(); clean(ui.view());
  const next=await ui.start(); await act(()=>{emit(next,{passed:false,consensus_index:0});next.done();});
  assert.match(ui.view(),/0\.0%/); assert.match(ui.view(),/需再协商|需二次调解/);
  await ui.edit(); clean(ui.view());
});
test("retry, transport error after verdict, and empty stream cannot retain prior success",async t=>{
  const ui=await mount(t), first=await ui.start();
  await act(()=>{emit(first);first.done();}); assert.match(ui.view(),/91\.0%/);
  const retry=await ui.start(); clean(ui.view());
  await act(()=>{emit(first);first.done();}); clean(ui.view());
  await act(()=>{emit(retry);retry.fail(new Error("已断开"));});
  clean(ui.view()); assert.match(ui.view(),/已断开/);
  const empty=await ui.start(); await act(empty.done); clean(ui.view()); assert.match(ui.view(),/未完成|不完整/);
});
test("project, same-name plot and delayed prior stream cannot reuse another result",async t=>{
  const ui=await mount(t), first=await ui.start();
  await act(()=>{emit(first);first.done();}); assert.match(ui.view(),/91\.0%/);
  ui.store.activeProjectId="b"; await ui.render(); clean(ui.view());
  const other=await ui.start(); await ui.setPlot({...plot,plot_id:"2"});
  assert.equal(other.ctrl.signal.aborted,true);
  await act(()=>{emit(other);other.done();}); clean(ui.view());
  ui.store.activeProjectId="a"; await ui.setPlot(plot); clean(ui.view());
});
test("missing score, decision, reason, evidence or wrong response scope is not a verdict",async t=>{
  const ui=await mount(t);
  for (const bad of [{consensus_index:undefined},{consensus_index:101},{passed:null},{reasoning:" "},
    {rag_citations:[]},{rag_citations:[{source:"未具名"}]},{project_id:"b"},{target_plot_id:"2"},{scenario_key:"旧议题"}]) {
    const c=await ui.start(); await act(()=>{emit(c,bad);c.done();});
    assert.doesNotMatch(ui.view(),/共识\s*\d|裁定通过|已同步|84\.5%/);
    assert.match(ui.view(),/未核验|未完成|不完整|不匹配/);
  }
});
