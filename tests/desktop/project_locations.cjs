// node --test tests/desktop/project_locations.cjs
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path");
const root = path.resolve(__dirname, "../../desktop/frontend");
const dep = name => require(path.join(root, "node_modules", name));
const ts = dep("typescript"), React = dep("react"), {createRoot} = dep("react-dom/client");
const source = file => fs.readFileSync(path.join(root, "src", file), "utf8");
const doc = global.document = {nodeType:9,documentElement:{nodeName:"HTML"},addEventListener(){}};
global.window = {location:{hash:String()},document:doc,HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => {await fn()});
function load(file, deps={}) {
  const js = ts.transpileModule(source(file), {fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, jsx:ts.JsxEmit.ReactJSX,
  }});
  const out = {};
  Function("exports","require", js.outputText)(out, key => {assert.ok(key in deps, key);return deps[key]});
  return out;
}
const view = (id="a") => ({project_id:id, fit_source:"empty", fit_bbox:null,
  nav_center:[104.06667,30.66667], nav_zoom:10});
const receipt = id => ({status:"ok",project_id:id,active_project_id:id,viewport:view(id)});
test("Navigation only applies to empty matching projects, never to real boundaries or points",()=>{
  const {projectFrame, locate} = load("utils/projectCamera.ts");
  const map = {stop(){},jumpTo:v=>v,fitBounds:b=>b,getPadding:()=>({}),
    getContainer:()=>({clientWidth:960,clientHeight:720})};
  const position = v => locate(map,projectFrame("a",v),false,52);
  assert.deepEqual(position(view()),{center:view().nav_center,zoom:10,pitch:0,bearing:0});
  assert.equal(projectFrame("a",view()).bounds,null);
  assert.equal(projectFrame("b",view()),null);
  assert.equal(position({...view(),nav_center:[31,104]}).zoom,1);
  assert.equal(position({...view(),nav_zoom:Infinity}).zoom,1);
  assert.deepEqual(position({...view(),fit_source:"layers",fit_bbox:[8,1,8,1]}).center,[8,1]);
  const box = [3,2,5,6];
  assert.deepEqual(position({...view(),fit_source:"boundary",fit_revision:"R",fit_bbox:box}),box);
});

function store(apiPost) {
  const {useStudioStore:s} = load("store/useStudioStore.ts", {
    zustand:dep("zustand"), "./studioRegistry":{resolveStudioHash:()=>null}, "../services/apiClient":{apiPost},
  });
  s.setState({activeProjectId:"old", refreshSystemHud:async()=>{}, refreshFusedPlots:async()=>{}});
  return s;
}
test("A delayed or mismatched receipt cannot replace a newer project or viewport",async()=>{
  let release;
  const s = store(url=>url.endsWith("/switch") ? receipt("b") : new Promise(r=>release=r));
  const create = s.getState().createProject({name:"A"});
  await s.getState().switchProject("b");
  release(receipt("a"));
  assert.equal(await create,false);
  assert.equal(s.getState().activeProjectId,"b");
  assert.deepEqual(s.getState().projectViewport,view("b"));
  const wrong = store(async()=>({...receipt("a"), viewport:view("c")}));
  await assert.rejects(wrong.getState().createProject({name:"wrong"}),/回执/);
  assert.equal(wrong.getState().activeProjectId,"old");
});

const dir = "components/shell/";
test("Both create entry points share the same project-keyed chooser",()=>{
  for(const file of ["features/overview/OverviewStudio.tsx",dir+"ProjectSwitcherMenu.tsx"]) {
    assert.match(source(file),/<ProjectCreateForm key=\{activeProjectId\}/);
    assert.doesNotMatch(source(file),/bbox:|createProject\(/);
  }
});
const all = node => Array.isArray(node) ? node.flatMap(all) : node?.props ? [node,...all(node.props.children)] : [];
async function form(t, result="ok") {
  const calls=[], visits=[], closed=[];
  const s = store(async (url,payload)=>{
    assert.equal(url,"/api/v1/system/projects");
    calls.push(payload);
    return receipt("new");
  });
  s.setState({navigateToStudio:(...args)=>visits.push(args)});
  if(result==="stale") s.setState({createProject:async()=>false});
  const provinces = [
    {code:"510000",name:"四川省",cities:[{id:"1815286",name:"成都市"}]},
    {code:"440000",name:"广东省",cities:[{id:"1795565",name:"深圳市"}]},
  ];
  const presets = ["example","clone"].map((id,i)=>({id,name:id,clone_default:!!i,bbox:[1,2,3,4]}));
  const apiGet = async url => {
    if(result==="offline") throw Error("offline");
    if(url==="/api/v1/system/project-locations") return {provinces};
    assert.equal(url,"/api/v1/assets/studio-presets");
    return {presets};
  };
  const {ProjectCreateForm} = load(dir+"ProjectCreateForm.tsx",{
    react:React,"react/jsx-runtime":dep("react/jsx-runtime"),
    "../../services/apiClient":{apiGet},"../../store/useStudioStore":{useStudioStore:s}
  });
  let tree;
  const app = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  function Host(){tree=ProjectCreateForm({onCreated:()=>closed.push(true)});return null}
  t.after(()=>act(()=>app.unmount()));
  await act(()=>app.render(React.createElement(Host)));
  const field = id => all(tree).find(n=>n.props["data-testid"]==="new-project-"+id)?.props;
  const change = (id,value)=>act(()=>field(id).onChange({target:{value}}));
  const submit = ()=>act(()=>Promise.all([1,2].map(()=>field("form").onSubmit({preventDefault(){}}))));
  return {s,calls,visits,closed,field,change,submit};
}
test("Real form and store clear city on province change, avoid double submit, no preset geometry",async t=>{
  const h=await form(t);
  await h.change("name"," A ");
  await h.change("province","510000");
  await h.change("city-id","1815286");
  await h.change("province","440000");
  assert.equal(h.field("city-id").value,"");
  const options=all(h.field("city-id").children).map(n=>n.props.value);
  assert.ok(options.includes("1795565") && !options.includes("1815286"));
  await h.submit();
  assert.deepEqual(h.calls,[{action:"create",name:"A",clone_default:false,location:{province_code:"440000"}}]);
  assert.deepEqual(h.closed,[true]);
  assert.deepEqual(h.visits,[["site","intake"]]);
  assert.equal(h.s.getState().activeProjectId,"new");
  assert.equal(h.s.getState().lockedTargetPlot,null);
});
test("Selected and free-text cities use separate semantics",async t=>{
  for(const city of ["1815286","other"]) {
    const h=await form(t);
    await h.change("province","510000");
    await h.change("city-id",city);
    await h.change("name","B");
    if(city==="other") await h.change("city","绵阳市");
    await h.submit();
    const body=h.calls[0];
    assert.deepEqual(body.location,city==="other"?{province_code:"510000"}:{province_code:"510000",city_id:city});
    assert.equal(body.city,city==="other"?"绵阳市":undefined);
    assert.ok(!("bbox" in body));
  }
});
test("Explicit template and clone never forward UI bbox or stale ordinary location",async t=>{
  for(const id of ["example","clone"]) {
    const h=await form(t);
    await h.change("province","510000");
    await h.change("preset",id);
    await h.submit();
    assert.deepEqual(h.calls,[{action:"create",name:id,preset_id:id,clone_default:id==="clone"}]);
    assert.equal(h.visits.length,id==="clone"?0:1);
  }
});
test("Stale submit does not navigate; catalog failure still permits a blank project",async t=>{
  const h=await form(t,"stale");
  await h.change("name","A");
  await h.submit();
  assert.equal(h.closed.length+h.visits.length,0);
  const b=await form(t,"offline");
  assert.equal(b.field("province").disabled,true);
  await b.change("name","Blank");
  await b.submit();
  assert.deepEqual(b.calls,[{action:"create",name:"Blank",clone_default:false}]);
});
