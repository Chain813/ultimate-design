// node --test tests/desktop/project_layer_panel.cjs
// The real React hook + panel callbacks; no renderer window, map engine, disk project or HTTP service.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../desktop/frontend");
const dep = name => require(path.join(root, "node_modules", name));
const ts = dep("typescript");
const React = dep("react");
const {createRoot} = dep("react-dom/client");
const doc = {nodeType:9, addEventListener(){}, documentElement:{nodeName:"HTML"}};
global.document = doc;
global.window = {document:doc, HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => {await fn();});
const url = "/api/v1/project-layers";
const keys = ["boundary","plots","buildings","syntax","landuse","roads","rails","water","gvi","poi","traffic"];
function load(file, deps) {
  const text = fs.readFileSync(path.join(root, "src/components/projectLayers", file), "utf8");
  const {outputText} = ts.transpileModule(text, {fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, jsx:ts.JsxEmit.ReactJSX,
  }});
  const imports = {react:React, "react/jsx-runtime":dep("react/jsx-runtime"), "lucide-react":{}, ...deps};
  const exports = {};
  new Function("require","exports",outputText)(id => {
    assert.ok(Object.hasOwn(imports,id), "Unexpected dependency: "+id);
    return imports[id];
  },exports);
  return exports;
}
function snapshot(project_id,revision=0) {
  const layers = keys.map((id,order) => ({id,order,visible:order<8,color:null,opacity:1,metadata:"read only"}));
  const sources = Object.fromEntries(keys.map((id,i) => [id,{source_key:id,
    status:["loaded","empty","missing","unknown"][i%4],record_count:[12,0,null,null][i%4]}]));
  return {project_id,revision,layers,sources};
}
function all(el) {
  if (Array.isArray(el)) return el.flatMap(all);
  return el?.props ? [el,...all(el.props.children)] : [];
}
function delayed() {
  let release;
  const promise = new Promise(resolve => {release = resolve;});
  return {promise,release};
}

async function fixture(t, config={}) {
  const h = {
    id:"north", mvt:0, enabled:true, preset:{buildings:false, poi:true},
    reads:[], writes:[], get:key => snapshot(key),
    post:body => ({...body,revision:body.revision+1,sources:snapshot(body.project_id).sources}),
    ...config,
  };
  const api = {
    apiGet:async (path,query) => {
      assert.equal(path,url); h.reads.push(query);
      return h.get(query.project_id);
    },
    apiPost:async (path,body) => {
      assert.equal(path,url); h.writes.push(body);
      return h.post(body);
    },
  };
  const hook = load("useProjectLayers.ts", {"../../services/apiClient":api});
  const {ProjectLayerPanel} = load("ProjectLayerPanel.tsx", {"./useProjectLayers":hook});
  const labels = keys.map(key => ({key,label:key,color:"#ffffff"}));
  function Harness() {
    h.model = hook.useProjectLayers(h.id,h.mvt,h.enabled,h.preset);
    h.tree = ProjectLayerPanel({model:h.model,labels});
    return null;
  }
  const reactRoot = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  h.render = () => act(() => reactRoot.render(React.createElement(Harness)));
  h.row = id => h.model.layers.find(r => r.id === id);
  h.control = name => {
    const el = all(h.tree).find(el => el.props["aria-label"] === name || el.props.children === name);
    assert.ok(el,"Missing control "+name);
    return el.props;
  };
  h.click = name => act(() => h.control(name).onClick());
  h.set = (name, value) => act(() => h.control(name).onChange({currentTarget:{value,checked:value}}));
  t.after(() => act(() => reactRoot.unmount()));
  await h.render();
  return h;
}

test("a fresh project follows actual workspace presets without writing or inventing source counts", async t => {
  const h = await fixture(t);
  assert.deepEqual(h.reads,[{project_id:"north"}]);
  assert.equal(h.model.revision,0);
  assert.equal(h.control("buildings可见").checked,false);
  assert.equal(h.control("poi可见").checked,true);
  const markup = all(h.tree).map(el => el.props.children).filter(value => typeof value === "string").join(" ");
  for (const text of ["12 条","空表","无主表","未知"]) assert.ok(markup.includes(text),text);
  assert.ok(!markup.includes("0 条"));
  const previous = h.model.layers;
  h.preset = {...h.preset};
  await h.render();
  assert.equal(h.model.layers,previous,"FPS renders must not invalidate layer arrays");
  h.preset = {buildings:true};
  await h.render();
  assert.equal(h.row("buildings").visible,true);
  assert.equal(h.reads.length,1);
  assert.equal(h.writes.length,0);
  await h.click("保存到工程");
  assert.equal(h.model.revision,1,"explicit save of exact default must pin it");
  h.preset = {buildings:false};
  await h.render();
  assert.equal(h.row("buildings").visible,true);
});

test("checkbox, grouped order, color and opacity form one exact write; saved styles survive reload", async t => {
  const h = await fixture(t);
  await h.set("water可见",false);
  await h.set("water色值","#abc");
  assert.equal(h.row("water").color,null);
  assert.equal(h.control("保存到工程").disabled,true);
  await h.set("water色值","#AAbbCC");
  await h.set("water不透明度","0");
  await h.click("上移gvi");
  assert.equal(h.row("gvi").order,1);
  assert.equal(h.row("plots").order,8);
  assert.equal(h.row("buildings").order,2);
  assert.equal(h.control("上移boundary").disabled,true);
  assert.equal(h.control("下移water").disabled,true);
  assert.equal(h.writes.length,0);
  const submit = h.control("保存到工程").onClick;
  await act(() => {submit();submit();});
  assert.equal(h.writes.length,1);
  const body = h.writes[0];
  assert.deepEqual(Object.keys(body).sort(),["layers","project_id","revision"]);
  assert.equal(body.project_id,"north");
  assert.equal(body.revision,0);
  assert.equal(body.layers.length,11);
  body.layers.forEach((item,i) => {
    assert.equal(item.order,i);
    assert.deepEqual(Object.keys(item).sort(),["color","id","opacity","order","visible"]);
  });
  assert.deepEqual(body.layers[7],{id:"water",color:"#AAbbCC",opacity:0,visible:false,order:7});
  assert.equal(h.model.dirty,false);
  await act(submit);
  assert.equal(h.writes.length,1,"a stale same-project callback cannot resubmit an old revision");
  h.get = () => h.post(body);
  await h.click("重载");
  assert.equal(h.row("water").color,"#AAbbCC");
  await h.click("还原water样式");
  assert.equal(h.row("water").color,null);
  assert.equal(h.row("water").opacity,1);
  assert.equal(h.row("water").visible,false);
  await h.click("恢复默认");
  assert.deepEqual(h.model.layers.map(r => r.id),keys);
  assert.equal(h.row("water").visible,true);
  assert.equal(h.writes.length,1,"defaults are only a preview");
});

test("stale project GETs, stale callbacks and a delayed successful POST cannot cross projects", async t => {
  const first = delayed(), save = delayed();
  const h = await fixture(t,{get:key => key === "north" ? first.promise : snapshot(key,3)});
  assert.equal(h.model.phase,"loading");
  h.id="south"; await h.render();
  await act(() => first.release(snapshot("north",99)));
  assert.equal(h.model.revision,3);
  await h.set("water不透明度","47");
  const staleSave = h.model.save;
  h.post = () => save.promise;
  await h.click("保存到工程");
  assert.equal(h.model.phase,"saving");
  h.id="east"; await h.render();
  await act(() => save.release({...snapshot("south",4),layers:h.writes[0].layers}));
  await act(staleSave);
  assert.equal(h.writes.length,1);
  assert.equal(h.writes[0].project_id,"south");
  assert.equal(h.model.projectId,"east");
  assert.equal(h.model.revision,3);
  assert.equal(h.row("water").opacity,1);
});

test("a dirty draft survives workspace changes, source refresh and 409; only explicit reload discards it", async t => {
  const h = await fixture(t);
  await h.set("water选色","#ffee00");
  h.id="south"; await h.render();
  assert.equal(h.row("water").color,null);
  h.id="north"; h.preset={buildings:true}; await h.render();
  assert.equal(h.row("water").color,"#ffee00");
  assert.equal(h.row("buildings").visible,false);
  h.post = () => {throw new Error("409");};
  await h.click("保存到工程");
  assert.equal(h.model.phase,"error");
  assert.equal(h.model.canSave,false);
  h.get = key => snapshot(key,4);
  h.mvt++; await h.render();
  assert.equal(h.model.phase,"error");
  assert.equal(h.row("water").color,"#ffee00");
  assert.equal(h.writes.length,1);
  await h.click("放弃更改并重载");
  assert.equal(h.model.revision,4);
  assert.equal(h.model.dirty,false);
  assert.equal(h.row("water").color,null);
});

test("paused loads, broken stores, wrong project, duplicate layer, stale revision: never claim saved", async t => {
  const h = await fixture(t,{enabled:false});
  assert.equal(h.reads.length,0);
  h.enabled=true;
  h.get=() => {throw new Error("503");};
  await h.render();
  assert.equal(h.model.phase,"error");
  assert.equal(h.model.layers.length,0);
  h.get=() => snapshot("other");
  await h.click("重载");
  assert.equal(h.model.canSave,false);
  h.get=key => { const data=snapshot(key); data.layers[5].id="water"; return data; };
  await h.click("重载");
  assert.equal(h.model.phase,"error");
  h.get=key => snapshot(key);
  await h.click("重载");
  h.post=body => ({...body,sources:snapshot("north").sources});
  await h.click("保存到工程");
  assert.equal(h.model.phase,"error");
  assert.ok(h.model.dirty);
  assert.equal(h.writes.length,1);
});
