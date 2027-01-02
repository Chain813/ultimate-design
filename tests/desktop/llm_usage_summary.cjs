// node --test tests/desktop/llm_usage_summary.cjs. Actual component hooks, fake local API only.
const assert = require("node:assert/strict"), {test} = require("node:test");
const fs = require("node:fs"), path = require("node:path");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep = id => require(path.join(frontend,"node_modules",id));
const ts = dep("typescript"), React = dep("react"), {createRoot} = dep("react-dom/client");
global.document = {nodeType:9, addEventListener(){}, documentElement:{nodeName:"HTML"}};
global.window = Object.assign(new EventTarget(), {document, HTMLIFrameElement:class{}});
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async()=>{await fn();});
const text = x => Array.isArray(x) ? x.map(text).join("") : x?.props ? text(x.props.children) : String(x??"");
const dir = path.join(frontend,"src/features/overview");
const file = "LlmUsageSummary.tsx";
const js = ts.transpileModule(fs.readFileSync(path.join(dir,file),"utf8"),{fileName:file,
  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;

async function mount(t) {
  let tree;
  const requests = [];
  const deps = {
    "react":React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":{},
    "../../components/ui/AppleButton":{},"../../components/ui/InspectorSection":{},
    "../../services/apiClient":{apiGet:url=>new Promise((resolve,reject)=>requests.push({url,resolve,reject}))},
  };
  const mod = {};
  new Function("require","exports",js)(id=>{assert.ok(id in deps,id);return deps[id];},mod);
  function Probe(props) {tree=mod.LlmUsageSummary(props);return null;}
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:document,addEventListener(){}});
  t.after(()=>act(()=>root.unmount()));
  const show=id=>act(()=>root.render(React.createElement(Probe,{projectId:id})));
  await show("A");
  return {show, requests, view:()=>text(tree), refresh:()=>act(()=>tree.props.action.props.onClick()),
    send:payload=>act(()=>requests.at(-1).resolve(payload))};
}

function page(overrides={}) {
  const row = {provider:"urbandraw",model:"deepseek-flash",modality:"text",calls:2,completed_calls:2,
    paired_calls:2,paired_input_tokens:1000,paired_read_tokens:600,cache_hit_rate:0.6,
    input_tokens:1000,cache_read_tokens:600,cache_write_tokens:100,
    samples:{input_tokens:2,cache_read_tokens:2,cache_write_tokens:1},
    avg_ttft_ms:17,ttft_samples:1,...overrides};
  return {status:"ok",total_calls:row.calls,token_basis:"estimated",estimated_calls:2,total_tokens:75,
    records:[{prompt:"secret"}],usage_summary:{scope:"current_project_process",window_limit:100,
      calls:row.calls,per_model:row.calls?[row]:[]}};
}

test("current text only, verified paired counts and legacy estimates are distinct",async t=>{
  const ui=await mount(t);
  assert.match(fs.readFileSync(path.join(dir,"OverviewStudio.tsx"),"utf8"),/<LlmUsageSummary key=\{activeProjectId\}/);
  assert.deepEqual(ui.requests.map(x=>x.url),["/api/v1/system/llm-metrics"]);
  assert.match(ui.view(),/正在读取/);
  const data=page();
  data.total_calls=data.usage_summary.calls=3;
  data.usage_summary.per_model.push({modality:"multimodal",calls:1,model:"secret",input_tokens:999});
  await ui.send(data);
  for (const s of ["本工程","本次运行","未报告 ≠ 0","有缓存用量的请求 2 / 2","60%","1,000 tokens","缓存读取 600 tokens",
    "缓存写入 100 tokens（1 次）","17 ms","本地估算","约 75 tokens","deepseek-flash","UrbanDraw"]) assert.ok(ui.view().includes(s),s);
  assert.doesNotMatch(ui.view(),/secret|999|累计 Token/);
});

test("no percent with partial or contradictory counters, 0% only if actually reported",async t=>{
  const ui=await mount(t);
  for (const row of [{paired_calls:1},{paired_input_tokens:0,paired_read_tokens:0},
    {paired_input_tokens:null},{cache_hit_rate:null},{cache_hit_rate:0.8},{cache_read_tokens:NaN},
    {samples:{input_tokens:2,cache_read_tokens:0}},{paired_calls:0,cache_read_tokens:null}]) {
    await ui.send(page(row));
    assert.doesNotMatch(ui.view(),/%/);
    await ui.refresh();
  }
  await ui.send(page({paired_read_tokens:0,cache_read_tokens:0,cache_hit_rate:0,model:"secret",provider:"secret"}));
  assert.match(ui.view(),/缓存命中率 0%/);
  assert.doesNotMatch(ui.view(),/secret/);
});

test("late project, failed refresh and legacy responses never display old totals or a false empty state",async t=>{
  const ui=await mount(t), old=ui.requests[0];
  await ui.show("B");
  await ui.send(page());
  await act(()=>old.resolve(page({calls:90,model:"gemini-4-neon"})));
  assert.match(ui.view(),/完成 2 \/ 2/);assert.doesNotMatch(ui.view(),/neon|90/);
  await ui.refresh();assert.doesNotMatch(ui.view(),/60%/);
  await act(()=>ui.requests.at(-1).reject(new Error("secret")));
  assert.match(ui.view(),/暂时无法核验/);assert.doesNotMatch(ui.view(),/60%|暂无文本|secret/);
  await ui.refresh();await ui.send({total_calls:800,total_tokens:99999});
  assert.doesNotMatch(ui.view(),/800|99999|暂无文本/);
  await ui.refresh();await ui.send(page({calls:0}));assert.match(ui.view(),/暂无文本调用记录/);
  await ui.show("");assert.match(ui.view(),/切换工程/);
});
