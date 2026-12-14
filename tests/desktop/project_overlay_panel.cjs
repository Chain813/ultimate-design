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

const {ProjectOverlayPanel}=load("components/projectLayers/ProjectOverlayPanel.tsx");
function row(i) {
  return {id:"layer-"+i,name:"sample-"+i+".geojson",order:i,visible:true,opacity:0.8,color:"#aa2255",
    feature_count:3,geometry_types:["Point","Polygon"],bbox:[100+i,30,101+i,31]};
}
async function fixture(t) {
  const h={picks:0,files:[],events:[],input:{click:()=>h.picks++}};
  const model=h.model={projectId:"north", revision:2, layers:[row(0),row(1)],phase:"ready",error:"",
    canUpload:true,dirty:false,editable:true,canSave:false,upload:async file=>{h.files.push(file);},
    patch:(id,style)=>h.events.push(["patch",id,style]),move:(id,step)=>h.events.push(["move",id,step]),
    save:async()=>h.events.push(["save"]),reload:async()=>h.events.push(["reload"])};
  h.render=mount(t,()=>{
    h.tree=ProjectOverlayPanel({model,onLocate:bbox=>h.events.push(["locate",bbox])});
    h.control=all(h.tree).find(el=>el.props.type==="file").props;
    h.control.ref.current=h.input;
    return null;
  });
  h.add=()=>all(h.tree).find(el=>el.props.children?.includes?.("添加叠加文件") && el.type==="button").props;
  h.find=name=>all(h.tree).find(el=>el.props["aria-label"]===name || el.props.children===name)?.props;
  h.choose=()=>act(()=>h.add().onClick());
  h.select=(...files)=>act(()=>h.control.onChange({currentTarget:{files}}));
  h.alert=()=>all(h.tree).find(el=>el.props.role==="alert")?.props.children;
  await h.render();
  return h;
}

test("only the deliberately selected GeoJSON File is sent, once; no path, analysis or auto-locate",async t=>{
  const h=await fixture(t);
  assert.equal(h.control.accept,".geojson,.json,.zip");
  assert.ok(!h.control.multiple);
  const file=new File(['{"type":"Point","coordinates":[102,31]}'],"test.GEOJSON");
  await h.select(file);
  assert.equal(h.files.length,0);
  await h.choose(); await h.select();
  assert.equal(h.files.length,0);
  await h.choose(); await h.select(file); await h.select(file);
  assert.equal(h.picks,2);
  assert.equal(h.files.length,1);
  assert.equal(h.files[0],file);
  assert.deepEqual(h.events,[]);
  await h.choose(); await h.select(new File(["{}"],"x.json"));
  assert.equal(h.files.length,2);
  const zip=new File(["selected"],"方案.ZIP");
  await h.choose(); await h.select(zip); await h.select(zip);
  assert.equal(h.files.length,3);
  assert.equal(h.files[2],zip);
  assert.deepEqual(h.events,[]);
});

test("unsupported, empty, oversized, multiple and dropped files cannot enter the survey flow",async t=>{
  const h=await fixture(t);
  const ok=new File(["{}"],"point.geojson");
  for(const files of [[new File(["x"],"test.shp")],[new File(["x"],"test.gpkg")],[new File([],"empty.json")],
    [new File([new Uint8Array(4194305)],"big.json")],[ok,ok]]) {
    await h.choose(); await h.select(...files);
    assert.ok(h.alert());
  }
  const event={preventDefault(){this.prevented=true;},stopPropagation(){this.stopped=true;}};
  await act(()=>h.tree.props.onDrop(event));
  assert.ok(event.stopped && event.prevented);
  assert.equal(h.files.length,0);
  assert.deepEqual(h.events,[]);
});

test("stale choices, another project, pending drafts, capacity and active saves are guarded",async t=>{
  const h=await fixture(t);
  const file=new File(["{}"],"x.json");
  await h.choose();
  h.model.revision++; await h.render(); await h.select(file);
  assert.match(h.alert(),/变化/);
  await h.choose();
  h.model.projectId="south";await h.render();await h.select(file);
  assert.equal(h.files.length,0);
  h.model.dirty=true;await h.render();
  assert.equal(h.add().disabled,true);
  h.model.dirty=false;h.model.phase="saving";await h.render();
  assert.equal(h.add().disabled,true);
  h.model.phase="ready"; h.model.layers=Array.from({length:16},(_,i)=>row(i));await h.render();
  assert.equal(h.add().disabled,true);
  h.model.layers=[]; await h.render();
  const wait=deferred();
  h.model.upload=file=>{h.files.push(file);return wait.promise;};
  await h.choose();await h.select(file);await h.choose();await h.select(file);
  assert.equal(h.files.length,1);
  await act(()=>wait.resolve());
  h.model.upload=async()=>{throw Error("offline");};
  await h.choose(); await h.select(file);
  assert.match(h.alert(),/未确认/);
});

test("styles are manual, ordered by stable ID, and only the explicit locate action moves the camera",async t=>{
  const h=await fixture(t);
  assert.equal(h.find("上移sample-0.geojson").disabled,true);
  assert.equal(h.find("下移sample-1.geojson").disabled,true);
  await act(()=>{
    h.find("sample-0.geojson可见").onChange({currentTarget:{checked:false}});
    h.find("sample-0.geojson颜色").onChange({currentTarget:{value:"#10a2bb"}});
    h.find("sample-0.geojson不透明度").onChange({currentTarget:{value:"0"}});
    h.find("上移sample-1.geojson").onClick();
    h.find("定位sample-1.geojson").onClick();
  });
  assert.deepEqual(h.events,[["patch","layer-0",{visible:false}],["patch","layer-0",{color:"#10a2bb"}],
    ["patch","layer-0",{opacity:0}],["move","layer-1",-1],["locate",row(1).bbox]]);
  h.model.dirty=true;h.model.canSave=true;await h.render();
  await act(()=>h.find("保存样式").onClick());
  await act(()=>h.find("放弃预览并重载").onClick());
  assert.deepEqual(h.events.slice(-2),[["save"],["reload"]]);
});
