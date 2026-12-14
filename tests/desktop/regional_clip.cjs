// node --test tests/desktop/regional_clip.cjs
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

const {createHash} = require("node:crypto");
const {File} = require("node:buffer");
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const rev="a".repeat(32), token="b".repeat(64), hash="c".repeat(64);
const source=Buffer.from('{"type":"FeatureCollection","features":[]}');
const file=new File([source],"private-source.geojson");
// Deliberate transport-only fixture. test_regional_clip.py exercises complete real ZIPs twice.
const archive=Buffer.concat([Buffer.from([80,75,3,4]),Buffer.alloc(30)]);
const pathData="M1,1 20,5 100,100Z";
const raw=fs.readFileSync(path.join(frontend,"src/features/site/RegionalClipPanel.tsx"),"utf8");
const js=ts.transpileModule(raw,{fileName:"RegionalClipPanel.tsx",compilerOptions:{
  target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;

async function harness(t){
  const ctx={calls:[],downloads:[],blobs:[],patch:{}};
  const state=ctx.state={activeProjectId:"A",projectViewport:{project_id:"A",fit_source:"boundary",fit_revision:rev},
    mapDrawMode:"none",mvtRevision:1};
  const useStudioStore=f=>f(state);
  useStudioStore.getState=()=>state;
  const services={buildApiUrl:path=>"http://127.0.0.1"+path,ensureRuntimeInitialized:async()=>{},getSessionToken:()=>"test-only"};
  const deps={react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"../../services/apiClient":services,
    "../../components/ui/InspectorSection":{InspectorSection:"section"},"../../store/useStudioStore":{useStudioStore}};
  const mod={};
  new Function("require","exports",js)(id=>{assert.ok(deps[id],id);return deps[id]},mod);
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  function Probe(){
    ctx.main=mod.RegionalClipPanel({ingesting:!!ctx.ingesting});
    const p=find(ctx.main,n=>typeof n.type==="function" && n.type.name==="ClipResult");
    ctx.tree=[ctx.main,p?React.isValidElement(ctx.main)&&getResult(ctx.main,p):null];
    return null;
  }
  function getResult(node,props){
    if(Array.isArray(node))return node.map(n=>getResult(n,props)).find(Boolean);
    if(!node?.props)return;
    if(node.props===props)return node.type(props);
    return getResult(node.props.children,props);
  }
  ctx.render=()=>act(()=>root.render(React.createElement(Probe)));
  ctx.click=label=>act(()=>button(ctx.tree,label).onClick());
  ctx.select=(label,value)=>act(()=>find(ctx.tree,n=>n.type==="select"&&text(n).includes(label)).onChange({target:{value}}));
  ctx.set=(type,value)=>act(()=>find(ctx.tree,n=>n.type==="input"&&n.props.type===type)
    .onChange(type==="file"?{currentTarget:{files:[value],value:""}}:{target:{value}}));
  ctx.open=async()=>{
    await ctx.select("选择图层","buildings");await ctx.set("file",file);await ctx.set("number","100");
  };
  const old=global.fetch,oldUrl=URL.createObjectURL;
  doc.body={appendChild(){}};
  doc.createElement=()=>({click(){ctx.downloads.push(this.download)},remove(){}});
  URL.createObjectURL=blob=>{ctx.blobs.push(blob);return "blob:example";};
  window.setTimeout=()=>{};
  global.fetch=async(url,opts)=>{
    const {pathname,searchParams}=new URL(url),step=pathname.split("/").pop(),params=Object.fromEntries(searchParams);
    ctx.calls.push({url,opts,step,params});
    if(ctx.hold){ctx.enter();await ctx.hold;}
    if(ctx.failed)return new Response("{}",{status:ctx.failed});
    if(step==="preview"){
      const body={...params,buffer_m:+params.buffer_m,project_version:7,source_sha256:sha(source),
        source_bytes:source.length,boundary_sha256:hash,preview_token:token,source_epsg:4326,output_epsg:4326,
        credit:params.source==="osm"?"© OpenStreetMap contributors":"user-declared",coverage:"unknown",
        source_count:3,matched:2,split:1,counts:{core:2,halo:1},heights:{unknown:1,remote:1},
        attributes:["src_row","src_id","name","fclass","height_m","floors","h_kind"],
        diagram:{boundary:pathData,ring:pathData,core:[pathData],halo:[pathData]},...ctx.patch};
      return new Response(JSON.stringify(body),{headers:{"Content-Type":"application/json"}});
    }
    const name="clip_buildings_"+step+"_"+sha(archive)+".zip";
    return new Response(ctx.bytes || archive,{headers:{"Content-Type":"application/zip",
      "Content-Disposition":'attachment; filename="'+name+'"'}});
  };
  t.after(async()=>{global.fetch=old;URL.createObjectURL=oldUrl;await act(()=>root.unmount());});
  await ctx.render();
  return ctx;
}

test("manual single source, local preflight before either verified output, private receipt, clear",async t=>{
  const q=await harness(t);
  assert.ok(button(q.tree,"本机裁剪预览").disabled);
  await q.open(); await q.select("OpenStreetMap","osm"); await q.set("date","2026-03-04");
  assert.deepEqual(q.calls,[]);
  await q.click("本机裁剪预览");
  assert.match(text(q.tree),/命中 2 条.*覆盖完整性未知/);
  assert.deepEqual(q.calls.map(c=>c.step),["preview"]);
  assert.deepEqual(q.calls[0].params,{project_id:"A",revision:rev,role:"buildings",source:"osm",
    license:"ODbL-1.0",source_date:"2026-03-04",buffer_m:"100",format:"geojson"});
  assert.equal(q.downloads.length,0);
  await q.click("红线内 2");await q.click("外围环 1");
  assert.equal(q.downloads.length,2);
  assert.deepEqual(q.calls.map(c=>c.step),["preview","core","halo"]);
  for(const {url,opts,step} of q.calls){
    assert.ok(url.startsWith("http://127.0.0.1/api/v1/regional-clip/"));
    assert.equal(opts.headers["X-UD-Token"],"test-only");assert.equal(opts.redirect,"error");
    assert.deepEqual(Buffer.from(opts.body),source);
    assert.ok(!url.includes("private")&&!url.includes(token));
    if(step!=="preview")assert.equal(opts.headers["X-UD-Clip-Preview"],token);
  }
  await q.click("下载来源");
  const raw=await q.blobs[2].text();
  assert.ok(!raw.includes(token)&&!raw.includes("private-source")&&!raw.includes(pathData));
  const receipt=JSON.parse(raw);
  assert.equal(receipt.outputs.halo.sha256,sha(archive));
  assert.equal(receipt.source_date,"2026-03-04");assert.equal(receipt.source_sha256,sha(source));
  await q.click("清空选择");
  assert.doesNotMatch(text(q.tree),/下载来源|私有|private-source|下载 SHP/);
});
test("reject no scope, over-limit, wrong types, wrong revision, changed options and corrupt downloads",async t=>{
  const q=await harness(t);
  await q.open();await q.set("number","1001");assert.ok(button(q.tree,"本机裁剪预览").disabled);
  await q.set("number","100");
  for(const f of [{name:"bad.rar",size:4},{name:"huge.zip",size:4194305}]){
    await q.set("file",f);assert.ok(button(q.tree,"本机裁剪预览").disabled);
  }
  await q.set("file",file);
  for(const patch of [{revision:"0".repeat(32)},{project_id:"B"},{counts:{core:0,halo:0}},{source_sha256:hash},
                      {coverage:"complete"},{heights:{real:2}},{diagram:{}}]){
    q.patch=patch;await q.click("本机裁剪预览");
    assert.doesNotMatch(text(q.tree),/下载 SHP/);
  }
  q.patch={matched:0,split:0,counts:{core:0,halo:0},heights:{},diagram:{boundary:pathData,ring:pathData,core:[],halo:[]}};
  await q.click("本机裁剪预览");
  assert.match(text(q.tree),/无相交内容/);assert.ok(button(q.tree,"红线内").disabled);
  q.patch={};await q.click("本机裁剪预览");
  await q.set("number","101");assert.doesNotMatch(text(q.tree),/下载 SHP/);
  await q.click("本机裁剪预览");q.bytes=Buffer.alloc(30);await q.click("红线内");
  assert.equal(q.downloads.length,0);assert.doesNotMatch(text(q.tree),/下载来源/);
  await q.click("本机裁剪预览");q.failed=409;await q.click("红线内");
  assert.doesNotMatch(text(q.tree),/下载 SHP/);
  q.state.projectViewport.fit_source="layers";await q.render();
  assert.ok(button(q.tree,"本机裁剪预览").disabled);
});
for(const change of ["project","revision","draw","version","clear"])test("late output discarded: "+change,async t=>{
  const q=await harness(t);await q.open();await q.click("本机裁剪预览");
  let pending,release;
  const entered=new Promise(resolve=>{q.enter=resolve});q.hold=new Promise(r=>{release=r});
  await act(async()=>{pending=button(q.tree,"红线内").onClick();await entered;});
  if(change==="project")q.state.activeProjectId="B";
  if(change==="revision")q.state.projectViewport.fit_revision="0".repeat(32);
  if(change==="draw")q.state.mapDrawMode="boundary";
  if(change==="version")q.state.mvtRevision++;
  if(change==="clear")await q.click("清空选择");
  await q.render();
  await act(async()=>{release();await pending;});
  assert.deepEqual(q.downloads,[]);assert.doesNotMatch(text(q.tree),/private-source|下载 SHP|下载来源/);
});
