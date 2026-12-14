// node tests/desktop/osm_reference.cjs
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

const crypto = require("node:crypto");
const ID = "f".repeat(12), REV = "e".repeat(32);
const data = Buffer.from('{"type":"FeatureCollection","features":[{}]}');
const meta = {bytes:data.length,sha256:crypto.createHash("sha256").update(data).digest("hex")};
const owner = {project_id:"A",revision:REV,project_version:5};
const scope = {...owner,token:"b".repeat(32),layers:["buildings","roads"],
  bbox:["1.000000","2.000000","1.012000","2.010000"],endpoint:"https://overpass-api.de/api/interpreter"};
const result = {...owner,skipped:1,counts:{buildings:3,roads:0},files:{buildings:meta}};
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r});return {promise,resolve};};
const running = {job:{status:"running",category:"osm_reference",job_id:ID}};
const done = {job:{...running.job,status:"succeeded",result}};
const raw=fs.readFileSync(path.join(frontend, "src/features/site/OsmReferencePanel.tsx"),"utf8");
const js=ts.transpileModule(raw,{fileName:"OsmReferencePanel.tsx",compilerOptions:{
  target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
async function view(t) {
  const ctx={calls:[],tasks:[],downloads:[],get:()=>done};
  const state=ctx.state={activeProjectId:"A",projectViewport:{project_id:"A",fit_source:"boundary",fit_revision:REV},mapDrawMode:"none",mvtRevision:1};
  const useStudioStore=selector=>selector(state);
  useStudioStore.getState=()=>state;
  const api={buildApiUrl:p=>p,getSessionToken:()=>"fixture",ensureRuntimeInitialized:async()=>{},
    apiPost:async(path,body)=>{
      ctx.calls.push({path,body});
      if(path.endsWith("/osm/preflight")) return {...scope,layers:body.layers};
      assert.ok(path.endsWith("/ingest/osm"));
      return {status:"submitted",job_id:ID,...owner};
    },
    apiGet:async path=>{assert.ok(path.endsWith("/system/jobs/"+ID));return ctx.get();}};
  const deps={react:React,"react/jsx-runtime":dep("react/jsx-runtime"),
    "../../components/ui/InspectorSection":{InspectorSection:"section"},
    "../../services/apiClient":api,"../../store/useStudioStore":{useStudioStore}};
  const mod={};
  new Function("require","exports",js)(id=>{assert.ok(deps[id],id);return deps[id]},mod);
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  function Probe(){ctx.tree=mod.OsmReferencePanel({ingesting:false});return null}
  ctx.render=()=>act(()=>root.render(React.createElement(Probe)));
  ctx.click=label=>act(()=>button(ctx.tree,label).onClick());
  window.setTimeout=(cb,ms)=>ms<30000 ? ctx.tasks.push(cb) : cb();
  doc.body={appendChild(){}};
  doc.createElement=()=>({click(){ctx.downloads.push(this.download)},remove(){}});
  const oldFetch=global.fetch;
  global.fetch=async(path,opts)=>{
    assert.equal(opts.headers["X-UD-Token"],"fixture");
    assert.equal(opts.redirect,"error");
    assert.ok(path.includes("/osm/reference/"+ID+"/buildings?project_id=A&revision="+REV));
    return new Response(ctx.data || data,{headers:{"Content-Type":"application/geo+json",
      "Content-Disposition":'attachment; filename="osm_buildings_'+ID+'.geojson"'}});
  };
  t.after(async()=>{global.fetch=oldFetch;await act(()=>root.unmount());});
  await ctx.render();
  return ctx;
}
test("nothing on open, explicit bbox approval, queued is not done, authenticated digest-checked file only",async t=>{
  const d=await view(t);
  assert.deepEqual(d.calls,[]);
  await d.click("本地核对");
  assert.match(text(d.tree),/overpass-api.de.*1\.012000/);
  assert.equal(d.calls.length,1);
  await d.click("取消"); assert.equal(d.calls.length,1);
  await d.click("本地核对");
  d.get=()=>running;
  let promise;
  await act(()=>{const send=button(d.tree,"同意发送").onClick;promise=send();send();});
  assert.equal(d.calls.length,3);
  assert.deepEqual(d.calls[2].body,{...owner,token:scope.token,bbox:scope.bbox,layers:scope.layers,allow_bbox_transfer:true});
  assert.match(text(d.tree),/尚未完成/);assert.doesNotMatch(text(d.tree),/已就绪|下载 GeoJSON/);
  d.get=()=>done;
  await act(async()=>{d.tasks.shift()();await promise;});
  assert.match(text(d.tree),/未入库.*建筑轮廓 3 项.*道路 0 项/);
  assert.deepEqual(d.downloads,[]);
  d.data=Buffer.from("wrong");
  await d.click("下载 GeoJSON");assert.deepEqual(d.downloads,[]);
  delete d.data;
  await d.click("下载 GeoJSON");assert.deepEqual(d.downloads,["osm_buildings_"+ID+".geojson"]);
});
for(const change of ["project","revision","drawing","localVersion"]) test("ignore late receipt after "+change,async t=>{
  const d=await view(t);
  await d.click("本地核对");
  const gate=deferred(); d.get=()=>gate.promise;
  let promise;
  await act(()=>{promise=button(d.tree,"同意发送").onClick();});
  if(change==="project") d.state.activeProjectId="B";
  if(change==="revision") d.state.projectViewport.fit_revision="0".repeat(32);
  if(change==="drawing") d.state.mapDrawMode="boundary";
  if(change==="localVersion") d.state.mvtRevision++;
  await d.render();
  await act(async()=>{gate.resolve(done);await promise;});
  assert.doesNotMatch(text(d.tree),/已就绪|下载 GeoJSON|同意发送/);
});
test("bad polling envelopes, legacy success, false file metadata, empty / foreign results all fail closed",async t=>{
  const d=await view(t);
  for(const item of [{}, {job:{...done.job,status:"failed"}},{job:{...done.job,status:"cancelled"}},
      {job:{...done.job,job_id:"stale"}},{job:{...done.job,result:{}}},
      {job:{...done.job,result:{...result,project_id:"B"}}},{job:{...done.job,result:{...result,files:{}}}},
      {job:{...done.job,result:{...result,files:{buildings:{...meta,bytes:0}}}}}]) {
    await d.click("本地核对"); d.get=()=>item;
    await d.click("同意发送");
    assert.doesNotMatch(text(d.tree),/已就绪|下载 GeoJSON/);
  }
});
