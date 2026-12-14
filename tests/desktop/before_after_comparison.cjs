// node tests/desktop/before_after_comparison.cjs
// Exercise the real comparison hook and JSX callbacks with React's scheduler, no DOM UI,
// no Electron profile, network, sidecar, or image-generation service.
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
global.window = Object.assign(new EventTarget(), {
  document:doc, HTMLIFrameElement:class {}, requestAnimationFrame:fn => fn(), setInterval, clearInterval,
});
// Node treats a boolean capture argument differently when removing DOM-style listeners.
window.removeEventListener = (name, fn, capture) =>
  EventTarget.prototype.removeEventListener.call(window, name, fn, {capture:!!capture});
global.IS_REACT_ACT_ENVIRONMENT = true;

function load(file, deps) {
  const src = fs.readFileSync(path.join(frontend, "src/features/studio", file), "utf8");
  const {outputText} = ts.transpileModule(src, {fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, jsx:ts.JsxEmit.ReactJSX,
  }});
  const out = {};
  const imports = {...deps, react:React, "react/jsx-runtime":dep("react/jsx-runtime"),
    "react-dom":{createPortal:tree => tree}, "lucide-react":{}, "../../components/ui":{}};
  new Function("require", "exports", outputText)(id => {
    assert.ok(id in imports, "Unexpected dependency " + id);
    return imports[id];
  }, out);
  return out;
}

const find = (el, predicate) => {
  if (Array.isArray(el)) return el.map(child => find(child, predicate)).find(Boolean);
  if (!el?.props) return;
  return predicate(el) ? el.props : find(el.props.children, predicate);
};


const {BeforeAfterSwipe} = load("BeforeAfterSwipe.tsx");

async function fixture(t) {
  const ctx = {calls:[], target:{plot_id:"A", name:"Parcel A"}, before:"/a.png", after:"/b.png"};
  ctx.store = {activeProjectId:"one",projects:[{id:"one",name:"First project"},{id:"two",name:"Next project"}],
    lockedTargetPlot:ctx.target, fusedPlots:[ctx.target]};
  const useStudioStore = selector => selector ? selector(ctx.store) : ctx.store;
  useStudioStore.getState = () => ctx.store;
  const deps = {
    "../../components/projectLayers/useProjectLayers":{useProjectLayers:(_id,_rev,enabled)=>{
      assert.equal(enabled,false);
      return {phase:"loading",revision:null,layers:[]};
    }},
    "./whiteLayerScene":load("whiteLayerScene.ts"),
    "../../services/apiClient": {
      buildApiUrl:s=>s, appendCacheBust:s=>s,
      apiPost:async (url,b) => {
        ctx.calls.push(url);
        assert.ok(url.endsWith("/depth-preview"));
        return {...b, plot_name:b.target_plot_name, file_path:"mock.png",preview_url:"mock.png"};
      },
      apiGet:async url => {
        if (!url.includes("/stage10/profile")) return {};
        const payload = {target_plot:{...ctx.target},before_after:{
          plot_name:ctx.target.name,origin:"project",before_image_url:ctx.before, after_image_url:ctx.after,
          before_metrics:{gvi_pct:10},after_metrics:{gvi_pct:14},deltas:{gvi_delta:4},
        }};
        if(ctx.hold) await new Promise(done=>{ctx.release=done;});
        return payload;
      },
    },
    "../../store/useStudioStore":{useStudioStore}, "../studioFeature":{useTargetPlot:()=>ctx.target, useActiveStreams:()=>({})},
    "../../utils/metrics":{},
  };
  const {useVisualStudio} = load("useVisualStudio.ts",deps);
  const {AigcStudio} = load("AigcStudio.tsx", {...deps, "./useVisualStudio":{useVisualStudio},
    "../TargetPlotContext":{}, "./DetailInspectorPanel":{}, "./BeforeAfterSwipe":{BeforeAfterSwipe},
    "./AigcInspectorPanel":{}, "./AigcCanvas":{}, "./WhiteModelPickerModal":{}});
  const root = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  ctx.el = id => find(ctx.tree, el=>el.props["data-testid"]===id);
  ctx.img = url => find(ctx.tree, el=>el.type==="img" && el.props.src===url);
  const content = el => Array.isArray(el) ? el.map(content).join("") : el?.props ? content(el.props.children) : String(el??"");
  ctx.text = () => content(ctx.tree);
  ctx.host = {getBoundingClientRect:()=>({left:40,top:20,width:1000,height:500}),setPointerCapture(){},
    hasPointerCapture:()=>true, releasePointerCapture(){},focus(){}};
  global.ResizeObserver = class {observe(){} disconnect(){}};
  function Probe(p) {
    ctx.tree = BeforeAfterSwipe(p);
    const frame = ctx.el("compare-viewport");
    if (frame?.ref) frame.ref.current = ctx.host;
    return null;
  }
  function Harness() {
    const slots = AigcStudio({tab:"detail",inspectorTarget:{}}).props;
    const slot = slots.stage.props.children.find(child=>child?.type===BeforeAfterSwipe);
    ctx.state = slots.inspector.props;
    return React.createElement(Probe,{...slot.props,key:slot.key});
  }
  ctx.render = () => act(()=>root.render(React.createElement(Harness)));
  ctx.ready = async (w=2048,h=1152) => {
    await act(()=>ctx.img(ctx.before)?.onLoad?.({currentTarget:{naturalWidth:1024,naturalHeight:576}}));
    await act(()=>ctx.img(ctx.after)?.onLoad?.({currentTarget:{naturalWidth:w,naturalHeight:h}}));
  };
  ctx.click = id => act(()=>ctx.el(id).onClick());
  ctx.key = (id,key,shiftKey=false) => act(()=>ctx.el(id).onKeyDown({key,shiftKey,preventDefault(){},stopPropagation(){}}));
  t.after(async () => {await act(()=>root.unmount()); assert.ok(ctx.calls.every(u=>u.endsWith("/depth-preview")));});
  await ctx.render();
  return ctx;
}

test("Unregistered pairs start intact and show the actual project, target and metrics", async t=>{
  const c=await fixture(t);
  await c.ready();
  assert.match(c.text(),/First project/);
  assert.match(c.text(),/Parcel A/);
  assert.match(c.text(),/未配准/);
  assert.match(c.text(),/4\.0 个百分点/);
  for(const url of [c.before,c.after]) assert.match(c.img(url).className,/object-contain/);
  assert.equal(c.el("compare-divider"),undefined);
  assert.equal(c.el("compare-confirm").disabled,false);
});

test("Mismatched proportions or a failed decode keep both independent, no false alignment",async t=>{
  const c=await fixture(t);
  await c.ready(640,1024);
  assert.ok(c.el("compare-confirm")?.disabled);
  assert.equal(c.el("compare-divider"),undefined);
  assert.match(c.text(),/画幅不同/);
  await act(()=>c.img(c.after).onError());
  assert.ok(c.img(c.before));
  assert.match(c.text(),/加载失败/);
  assert.ok(find(c.tree,el=>el.type==="input" && el.props.type==="file"));
});

test("Synchronized pan/zoom, fixed screen-space slider, keyboard, full frame and 50:50",async t=>{
  const c=await fixture(t);
  await c.ready();
  await c.click("compare-confirm");
  const slider=()=>c.el("compare-divider");
  assert.equal(slider().role,"slider");
  assert.equal(slider().tabIndex,0);
  assert.equal(slider()["aria-valuenow"],50);
  assert.match(c.text(),/未配准/);
  await c.click("compare-plus");
  const ev = {button:0,pointerId:1,clientX:350,clientY:260,currentTarget:c.host,preventDefault(){},stopPropagation(){}};
  await act(()=>c.el("compare-viewport").onPointerDown(ev));
  await act(()=>c.el("compare-viewport").onPointerMove({...ev,clientX:412,clientY:301}));
  await act(()=>c.el("compare-viewport").onPointerUp(ev));
  const image=()=>c.img(c.before).style.transform;
  const original=image();
  assert.equal(original,c.img(c.after).style.transform);
  assert.ok(!original.includes("translate(0px, 0px)"));
  await act(()=>slider().onPointerDown(ev));
  await act(()=>slider().onPointerMove({...ev,clientX:790}));
  await act(()=>slider().onPointerUp({...ev,clientX:790}));
  assert.equal(slider()["aria-valuenow"],75);
  assert.equal(image(),original);
  await c.key("compare-divider","ArrowRight",true);
  assert.equal(slider()["aria-valuenow"],85);
  await c.key("compare-divider","Home");
  assert.equal(slider()["aria-valuenow"],0);
  await c.key("compare-divider","End");
  assert.equal(slider()["aria-valuenow"],100);
  await c.click("compare-half");
  assert.equal(slider()["aria-valuenow"],50);
  assert.equal(image(),original);
  await c.click("compare-fit");
  assert.equal(image(),"translate(0px, 0px) scale(1)");
});

test("Replacing one image or switching owner clears manual confirmation and rejects stale responses",async t=>{
  const c=await fixture(t);
  await c.ready();
  await c.click("compare-confirm");
  await c.click("compare-plus");
  c.after="/new.png"; c.store.settingsOpen=true;
  await c.render();
  assert.ok(c.img(c.after));
  assert.equal(c.el("compare-divider"),undefined);
  await c.ready();
  await c.click("compare-confirm");
  c.hold=true; c.target={plot_id:"B",name:"Parcel B"}; c.store.lockedTargetPlot=c.target;
  await c.render();
  assert.ok(!c.img(c.before));
  assert.equal(c.el("compare-divider"),undefined);
  c.hold=false; c.store.activeProjectId="two"; c.before="/different.png"; c.after="";
  await c.render();
  await act(()=>c.release());
  assert.ok(c.img("/different.png"));
  assert.ok(!c.img("/new.png"));
  assert.match(c.text(),/Next project/);
  assert.match(c.text(),/待提供方案图/);
});

test("Temporary local replacement revokes its URL, hides unrelated deltas and resets every lens",async t=>{
  const c=await fixture(t);
  await c.ready();
  await c.click("compare-confirm");
  await c.click("compare-plus");
  const input=()=>find(c.tree,el=>el.type==="input" && el.props["aria-label"]?.includes("现状图"));
  let n=0;
  const released=[];
  t.mock.method(URL,"createObjectURL",()=>"blob:local"+(++n));
  t.mock.method(URL,"revokeObjectURL",url=>released.push(url));
  const replace=async()=>act(()=>input().onChange({currentTarget:{files:[{}],value:""}}));
  await replace();
  assert.ok(c.img("blob:local1"));
  assert.equal(c.el("compare-divider"),undefined);
  assert.equal(c.img(c.after).style.transform,"translate(0px, 0px) scale(1)");
  assert.doesNotMatch(c.text(),/4\.0 个百分点/);
  await replace();
  assert.deepEqual(released,["blob:local1"]);
  await c.click("compare-restore");
  assert.deepEqual(released,["blob:local1","blob:local2"]);
  assert.ok(c.img(c.before));
  assert.match(c.text(),/4\.0 个百分点/);
});

test("Duplicate names and missing plot IDs never show ambiguous parcel photos",async t=>{
  const c=await fixture(t);
  c.store.fusedPlots=[c.target,{plot_id:"A2",name:"Parcel A"}];
  await c.render();
  assert.ok(!c.img(c.before) && !c.img(c.after));
  assert.match(c.text(),/同名地块/);
  c.target={plot_id:"",name:"No target"};
  c.store.fusedPlots=[]; c.store.lockedTargetPlot=null;
  await c.render();
  assert.ok(!c.img(c.before) && !c.img(c.after));
  assert.match(c.text(),/待选择地块/);
});

test("Canceled pointers are inert; split never changes either picture's pan",async t=>{
  const c=await fixture(t);
  await c.ready();
  await c.click("compare-confirm");
  await c.click("compare-plus");
  const slider=()=>c.el("compare-divider");
  const pane=()=>c.el("compare-viewport");
  const e={button:0,pointerId:1,clientX:540,clientY:270,currentTarget:c.host,stopPropagation(){}};
  await act(()=>slider().onPointerDown(e));
  await act(()=>slider().onPointerCancel(e));
  await act(()=>slider().onPointerMove({...e,clientX:124}));
  assert.equal(slider()["aria-valuenow"],50);
  await act(()=>pane().onPointerDown(e));
  await act(()=>pane().onLostPointerCapture(e));
  await act(()=>pane().onPointerMove({...e,clientX:3000}));
  assert.equal(c.img(c.before).style.transform,"translate(0px, 0px) scale(1.5)");
  await c.key("compare-viewport","ArrowLeft");
  assert.equal(c.img(c.before).style.transform,c.img(c.after).style.transform);
  assert.notEqual(c.img(c.before).style.transform,"translate(0px, 0px) scale(1.5)");
  await c.key("compare-viewport","0");
  assert.equal(c.img(c.before).style.transform,"translate(0px, 0px) scale(1)");
});
