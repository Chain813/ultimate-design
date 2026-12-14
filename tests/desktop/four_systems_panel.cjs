// Real React callbacks in a headless test root. No backend or model calls.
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

const titles=["综合交通与慢行系统","公共开敞空间系统","建筑形态与天际线控制","历史风貌与色彩材质","产业业态与商业运营"];
const endpoint="/api/v1/delivery/stage09";
function visible(node) {
  if (Array.isArray(node)) return node.flatMap(visible);
  return node?.props && !node.props.hidden ? [node,...visible(node.props.children)] : [];
}
function text(node) {
  if (Array.isArray(node)) return node.map(text).join("");
  if (node?.props) return node.props.hidden ? "" : text(node.props.children);
  return typeof node==="string" || typeof node==="number" ? String(node) : "";
}
async function fixture(t,options={}) {
  const plot={plot_id:0,name:"甲地块"};
  const state={activeProjectId:"one",lockedTargetPlot:plot,inspectorOpen:true,fusedPlots:[plot]};
  const h={state,inspector:false,gets:[],streams:[],reply:()=>({status:"ok",project_id:state.activeProjectId,target_plot:state.lockedTargetPlot}),...options};
  const useStudioStore=Object.assign(select=>select(state),{getState:()=>state});
  const api={
    apiGet:async (path,params)=>{
      assert.equal(path,endpoint+"/state"); h.gets.push(params); return h.reply();
    },
    streamSSE:(path,payload,next,done,error)=>{
      assert.equal(path,endpoint+"/generate/stream");
      const controller=new AbortController();
      h.streams.push({payload,next:e=>next({...payload,...e}),done,error,controller});
      return controller;
    },
  };
  const shared=load("features/studioFeature.tsx",{"../store/useStudioStore":{useStudioStore},"react-dom":{createPortal:n=>n}});
  const {FourSystemsPanel}=load("features/masterplan/FourSystemsPanel.tsx",{
    "../../store/useStudioStore":{useStudioStore},"../studioFeature":shared,"../../services/apiClient":api,
    "../../components/ui/AppleButton":{AppleButton:"button"},"../../components/ui/InspectorSection":{InspectorSection:"section"},
  });
  h.render=mount(t,()=>{
    const {props}=FourSystemsPanel({stageTarget:{},inspectorTarget:h.inspector?{}:null});
    h.stage=props.stage;
    h.directory=props.inspector;
    h.tree=[props.stage,props.inspector];
    return null;
  });
  h.button=label=>{
    const button=visible(h.tree).find(node=>node.type==="button" && node.props["aria-label"]===label);
    assert.ok(button,"Missing button: "+label);
    return button.props;
  };
  h.click=label=>act(()=>{h.button(label).onClick();});
  h.editor=()=>visible(h.tree).find(node=>node.type==="textarea")?.props;
  h.type=value=>act(()=>h.editor().onChange({target:{value}}));
  await h.render();
  return h;
}

for(const inspector of [false,true]) test("all five keyboard disclosures fold and restore without requests: "+(inspector?"drawer":"inline"),async t=>{
  const h=await fixture(t,{inspector});
  assert.equal(h.editor().value,"","no synthetic narrative on a blank project");
  assert.doesNotMatch(text(h.tree),/6\.8 km|18 m|\+135%/);
  for(const [i,title] of titles.entries()){
    if(i) await h.click("展开"+title);
    const control=h.button("收起"+title);
    assert.equal(control.type,"button");
    assert.equal(control["aria-expanded"],true);
    assert.ok(visible(h.stage).some(el=>el.props.id===control["aria-controls"]));
    await h.type("临时 "+title);
    await h.click("收起"+title);
    assert.equal(h.editor(),undefined);
    assert.equal(h.button("展开"+title)["aria-expanded"],false);
    await h.click("展开"+title);
    assert.equal(h.editor().value,"临时 "+title);
  }
  h.state.inspectorOpen=false;
  await h.render();
  assert.ok(visible(h.stage).some(el=>el.props["aria-expanded"]));
  await h.click("展开"+titles[0]);
  assert.equal(h.editor().value,"临时 "+titles[0]);
  assert.equal(h.gets.length,1);
  assert.equal(h.streams.length,0);
});

test("short saved text, explicit empty edits and target-scoped drafts survive only within their scope",async t=>{
  const h=await fixture(t,{reply:()=>({traffic_system:"短文"})});
  assert.equal(h.editor().value,"短文");
  await h.type("工程一稿");
  const original=h.state.lockedTargetPlot;
  h.state.lockedTargetPlot={plot_id:5,name:original.name};
  h.reply=()=>({systems:{traffic_slow:"同名另一块"}});
  await h.render();
  assert.equal(h.editor().value,"同名另一块");
  await h.type("");
  h.state.activeProjectId="two";
  h.reply=()=>({traffic_system:"B_short"});
  await h.render();
  assert.equal(h.editor().value,"B_short");
  h.state.activeProjectId="three";
  h.reply=()=>({});
  await h.render();
  assert.equal(h.editor().value,"");
  h.state.activeProjectId="one";
  h.reply=()=>({traffic_system:"已存原文"});
  await h.render();
  assert.equal(h.editor().value,"","deliberate empty edit remains local");
  h.state.lockedTargetPlot=original;
  await h.render();
  assert.equal(h.editor().value,"工程一稿");
  assert.equal(h.streams.length,0);
});

test("late reads never overwrite edited text or the next project; mismatch, failure and no lock disable generation",async t=>{
  const first=deferred();
  const h=await fixture(t,{reply:()=>first.promise});
  await h.type("刚写完的手稿");
  await act(()=>first.resolve({traffic_system:"迟到的工程读数"}));
  assert.equal(h.editor().value,"刚写完的手稿");
  const wait=deferred();
  h.state.activeProjectId="two";h.reply=()=>wait.promise;await h.render();
  h.state.activeProjectId="three";h.reply=()=>({traffic_system:"三"});await h.render();
  await act(()=>wait.resolve({traffic_system:"二"}));
  assert.equal(h.editor().value,"三");
  for(const [id,reply] of [["wrong-project",()=>({project_id:"two",traffic_system:"外部错稿"})],
    ["wrong-target",()=>({target_plot:{plot_id:1,name:"甲地块"},traffic_system:"外部错稿"})],
    ["offline",()=>{throw new Error("offline")}]]) {
    h.state.activeProjectId=id;h.reply=reply;await h.render();
    assert.equal(h.editor().value,"");
    assert.equal(h.button("生成"+titles[0]).disabled,true);
    await h.click("生成"+titles[0]);
  }
  h.state.lockedTargetPlot=null;
  h.reply=()=>({target_plot:h.state.fusedPlots[0]});await h.render();
  assert.equal(h.button("生成"+titles[0]).disabled,true);
  await h.click("生成"+titles[0]);
  assert.equal(h.streams.length,0);
});

test("one explicit stream, ID zero, collapse during generation and complete reply do not discard a manual draft",async t=>{
  const h=await fixture(t,{inspector:true});
  await h.type("保留手稿");
  const generate=h.button("生成"+titles[0]);
  assert.equal(generate.disabled,false);
  await act(()=>{generate.onClick();generate.onClick();});
  assert.equal(h.streams.length,1);
  const stream=h.streams[0];
  assert.equal(stream.payload.project_id,"one");
  assert.equal(stream.payload.target_plot_id,"0");
  assert.equal(stream.payload.section,"traffic_system");
  await act(()=>stream.next({type:"chunk",section:"traffic_system",delta:"部分"}));
  await h.click("收起"+titles[0]);
  assert.equal(h.editor(),undefined);
  assert.equal(stream.controller.signal.aborted,false);
  await act(()=>{stream.next({type:"done",section:"traffic_system",content:"生成全文"});stream.done();});
  await h.click("展开"+titles[0]);
  assert.equal(h.editor().value,"保留手稿");
  assert.match(text(h.tree),/生成全文/);
  assert.equal(h.gets.length,1);
  assert.equal(h.streams.length,1);
});

test("failure, missing done, wrong section and stale project or target streams never replace saved text",async t=>{
  const h=await fixture(t);
  h.reply=()=>({project_id:h.state.activeProjectId,target_plot:h.state.lockedTargetPlot,traffic_system:"工程原文"});
  h.state.activeProjectId="start";await h.render();
  for(const mode of ["error","interrupted","wrong-section","switch-target","switch-project"]){
    await h.click("生成"+titles[0]);
    const stream=h.streams.at(-1);
    await act(()=>stream.next({type:"chunk",section:"traffic_system",delta:"半截"}));
    if(mode.startsWith("switch")) {
      if(mode==="switch-target") h.state.lockedTargetPlot={plot_id:"9",name:"新地块"};
      else h.state.activeProjectId="new";
      await h.render();
      assert.ok(stream.controller.signal.aborted);
      await act(()=>{stream.next({type:"done",section:"traffic_system",content:"错稿"});stream.done();});
    } else {
      await act(()=>{
        if(mode==="error") stream.error(new Error("发生错误"));
        if(mode==="wrong-section") stream.next({type:"done",section:"public_space",content:"错稿"});
        stream.done();
      });
      assert.ok(visible(h.tree).some(el=>el.props.role==="alert"));
    }
    assert.equal(h.editor().value,"工程原文");
  }
  assert.equal(h.streams.length,5);
  await h.click("展开"+titles[4]);
  await h.click("生成"+titles[4]);
  const final=h.streams.at(-1);
  assert.equal(final.payload.section,"industry_planning");
  await act(()=>{final.next({type:"done",section:"industry_planning",content:"真实确认全文"});final.done();});
  assert.equal(h.editor().value,"真实确认全文");
});

test("legacy state is read-only for generation, and unconfirmed identities never replace the current output",async t=>{
  const h=await fixture(t,{reply:()=>({target_plot:{plot_id:"0",name:"甲地块"},traffic_system:"旧稿"})});
  assert.equal(h.editor().value,"旧稿");
  assert.equal(h.button("生成"+titles[0]).disabled,true);
  h.state.activeProjectId="two";
  h.reply=()=>({project_id:"two",target_plot:h.state.lockedTargetPlot,traffic_system:"原稿"});
  await h.render();
  const stale=h.button("生成"+titles[0]);
  h.state.activeProjectId="other";
  await act(()=>stale.onClick());
  assert.equal(h.streams.length,0);
  h.state.activeProjectId="two";
  for(const bad of [{project_id:"wrong"},{target_plot_name:"错地块"},{target_plot_id:"6"},{project_id:undefined}]) {
    await h.click("生成"+titles[0]);
    const req=h.streams.at(-1);
    await act(()=>req.next({type:"done",content:"错正文",...bad}));
    assert.equal(req.controller.signal.aborted,true);
    assert.equal(h.editor().value,"原稿");
  }
});
