// Real React updates with in-memory API responses. node --test tests/desktop/urban_draw_ledger.cjs
const assert=require("node:assert/strict"), {test}=require("node:test");
const fs=require("node:fs"), path=require("node:path");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep=id=>require(path.join(frontend,"node_modules",id));
const ts=dep("typescript"),React=dep("react"),{createRoot}=dep("react-dom/client");
global.document={nodeType:9,addEventListener(){},documentElement:{nodeName:"HTML"}};
global.window=Object.assign(new EventTarget(),{document,HTMLIFrameElement:class{}});
global.IS_REACT_ACT_ENVIRONMENT=true;
const act=fn=>React.act(async()=>{await fn();});
function load(file,deps={}){
  const source=fs.readFileSync(path.join(frontend,"src/components/shell",file),"utf8");
  const js=ts.transpileModule(source,{fileName:file,compilerOptions:{
    target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
  const mod={},imports={"react":React,"react/jsx-runtime":dep("react/jsx-runtime"),...deps};
  new Function("require","exports",js)(key=>imports[key]||{},mod);
  return mod;
}
const text=x=>Array.isArray(x)?x.map(text).join(""):x?.props?text(x.props.children):String(x??"");
const find=(x,name)=>Array.isArray(x)?x.map(n=>find(n,name)).find(Boolean):
  !x?.props?null:x.type==="button"&&text(x)===name?x.props:find(x.props.children,name);
const row=(id,delta,settlement=null,fee=null)=>({id,delta_micro:delta,balance_after_micro:9876,
  kind:settlement?"prehold":"adjustment",settlement,settled_micro:fee,created_at:"2026-12-14T06:07:08Z"});
const page=rows=>({status:"ok",micro_per_yuan:10000,rows,partial:false,limit:20,next_before:null});
async function mount(t) {
  let tree;
  const requests=[];
  const {UrbanDrawLedger}=load("UrbanDrawLedger.tsx",{"../../services/apiClient":{
    apiGet:(path,q)=>new Promise(resolve=>requests.push({path,q,resolve})),
  }});
  function Probe({wallet}) {tree=UrbanDrawLedger({wallet});return null;}
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:document,addEventListener(){}});
  t.after(()=>act(()=>root.unmount()));
  const show=wallet=>act(()=>root.render(React.createElement(Probe,{wallet})));
  await show({available:true,balance_yuan:"12.3456"});
  return {show,requests,view:()=>text(tree),
    click:async name=>{const props=find(tree,name);assert.equal(props?.type,"button",name);
      await act(()=>props.onClick());return requests.at(-1);}};
}
test("on demand only; native scale, settlement, pending and reversal are distinct",async t=>{
  const ui=await mount(t);
  assert.equal(ui.requests.length,0);assert.match(ui.view(),/12\.3456/);
  const r=await ui.click("查看钱包流水");
  assert.equal(r.path,"/api/urban-draw/wallet/activity");assert.match(ui.view(),/正在查询/);
  await act(()=>r.resolve(page([row(6,1479),row(5,-4500,"settled",3021),row(4,-20,"preheld"),
    row(3,-1,"reconcile_needed"),row(2,-8,"refunded",0),{...row(1,0),balance_after_micro:null}])));
  for(const x of ["+¥0.1479","−¥0.4500","实扣 ¥0.3021","待结算","待对账","已退回","¥0.0001","¥0.9876","—"]) {
    assert.ok(ui.view().includes(x),x);
  }
  assert.equal(ui.view().split("实扣 ¥0.3021").length,2);
  await ui.click("收起");assert.doesNotMatch(ui.view(),/0\.3021/);
});
test("older page is bounded, a delayed response cannot cross accounts",async t=>{
  const ui=await mount(t);
  const req=await ui.click("查看钱包流水");
  await act(()=>req.resolve({...page(Array.from({length:20},(_,i)=>row(25-i,1))),next_before:6}));
  const old=await ui.click("查看更早流水");assert.equal(old.q.before,6);
  await ui.show({available:false,balance_yuan:null});
  await act(()=>old.resolve(page([row(2,-12345)])));
  assert.doesNotMatch(ui.view(),/12\.3456|1\.2345|暂无钱包流水|¥0/);
});
test("legacy or failed is not empty, no stale receipts and no raw errors",async t=>{
  const ui=await mount(t);
  const req=await ui.click("查看钱包流水");
  await act(()=>req.resolve(page([])));assert.match(ui.view(),/暂无钱包流水/);
  for(const data of [{status:"unsupported"}, {...page([]),micro_per_yuan:1000000},
    {status:"restricted",message:"private"}, {...page([]),partial:true}]) {
    const ref=await ui.click("刷新最新流水");await act(()=>ref.resolve(data));
    assert.doesNotMatch(ui.view(),/暂无钱包流水|实扣|private/);
  }
});
test("hardened statuses shortfall_open, pending_reconcile, reserved, dispatched, zero_cost_released render accurately",async t=>{
  const ui=await mount(t);
  const req=await ui.click("查看钱包流水");
  await act(()=>req.resolve(page([
    {...row(15,-4500,"shortfall_open",5000),shortfall_micro:4905},
    row(14,-4500,"partially_settled",3000),
    row(13,-4500,"pending_reconcile"),
    row(12,-4500,"reserved"),
    row(11,-4500,"dispatched"),
    row(10,-4500,"zero_cost_released",0),
  ])));
  const out=ui.view();
  for(const expected of [
    "部分实扣 ¥0.5000（待补 ¥0.4905）",
    "部分实扣 ¥0.3000（余额不足待补）",
    "待对账",
    "待结算",
    "已派发待结算",
    "已退回，实扣 ¥0.0000",
  ]) {
    assert.ok(out.includes(expected), "missing: " + expected + " in " + out);
  }
  assert.doesNotMatch(out,/暂无结算回执/);
});
