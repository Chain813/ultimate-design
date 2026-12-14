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

class Focusable {
  isConnected = true;
  closest() {return null;}
  focus(options) {doc.activeElement=this;this.options=options;}
}
global.HTMLElement=Focusable;
const bodies = tree => all(tree).map(el=>el.props.children).filter(value=>typeof value==="string");
async function fixture(t) {
  const state={activeStudio:"site",activeProjectId:"north",activeStageCode:"00",projects:[],fusedPlots:[],
    lockedTargetPlot:null,copilotOpen:false,setCopilotOpen:open=>{state.copilotOpen=open;}};
  const ctx={state,reads:0,posts:[],deletes:0,aborts:0,history:async()=>({active_project_id:state.activeProjectId,history:[]})};
  const useStudioStore=Object.assign(()=>state,{getState:()=>state});
  const {CopilotPane}=load("components/shell/CopilotPane.tsx",{
    "../ui":{AppleButton:"button"},
    "../../store/useStudioStore":{useStudioStore,STAGE_MATRIX:[{code:"00",name:"导入"}]},
    "../../services/apiClient":{
      apiGet:async path=>{assert.equal(path,"/api/v1/copilot/history");ctx.reads++;return ctx.history();},
      apiDelete:async()=>{ctx.deletes++;throw new Error("offline");},
      streamSSE:(path,body,event,done,error)=>{
        assert.equal(path,"/api/v1/copilot/chat/stream");
        ctx.posts.push({body,event,done,error});
        return {abort:()=>ctx.aborts++};
      },
    },
  });
  ctx.canvas=new Focusable();
  ctx.input=new Focusable();
  doc.activeElement=ctx.canvas;
  const mounted=mount(t,()=>{
    ctx.tree=CopilotPane();
    if(ctx.tree) {
      ctx.tree.props.ref.current={contains:el=>el===ctx.input};
      ctx.field=all(ctx.tree).find(el=>el.type==="input").props;
      ctx.field.ref.current=ctx.input;
      ctx.form=all(ctx.tree).find(el=>el.type==="form").props;
    }
    return null;
  });
  ctx.render=()=>mounted(state.activeProjectId);
  ctx.open=value=>{state.copilotOpen=value;return ctx.render();};
  ctx.type=text=>act(()=>ctx.field.onChange({target:{value:text}}));
  ctx.submit=()=>ctx.form.onSubmit({preventDefault(){}});
  await ctx.render();
  return ctx;
}

test("a project-scoped non-modal assistant opens on demand; focus, draft and request survive folding",async t=>{
  const h=await fixture(t);
  assert.equal(h.tree,null);
  assert.equal(h.reads,0);
  await h.open(true);
  assert.equal(h.tree.props.role,"dialog");
  assert.match(h.tree.props.className,/calc\(100%-20px\)/);
  assert.equal(doc.activeElement,h.input);
  assert.equal(h.reads,1);
  const example=all(h.tree).find(el=>el.type==="button" && el.props.children?.includes?.("…"));
  await act(()=>example.props.onClick());
  assert.ok(h.field.value);
  assert.equal(h.posts.length,0);
  await h.type("my draft");
  h.tree.props.onKeyDown({ctrlKey:true,key:"/",preventDefault(){},stopPropagation(){}});
  await h.render();
  assert.equal(h.tree,null);
  assert.equal(doc.activeElement,h.canvas);
  assert.deepEqual(h.canvas.options,{preventScroll:true});
  await h.open(true);
  assert.equal(h.field.value,"my draft");
  assert.equal(h.reads,1);
  await act(()=>{h.submit();h.submit();});
  assert.equal(h.posts.length,1);
  const call=h.posts[0];
  assert.equal(call.body.project_id,"north");
  assert.equal(call.body.target_plot_id,null);
  assert.equal(call.body.active_stage,"00");
  await h.open(false);
  assert.equal(h.aborts,0);
  await act(()=>{call.event({type:"token",token:"reply"});call.event({type:"done",content:"reply"});call.done();});
  await h.open(true);
  assert.ok(bodies(h.tree).includes("reply"));
  assert.ok(!bodies(h.tree).includes("replyreply"));
  const other=new Focusable(); other.focus();
  await h.open(false);
  assert.equal(doc.activeElement,other);
});

test("current conversation wins over late history, failed clears and a failed stream",async t=>{
  const h=await fixture(t), wait=deferred();
  h.history=()=>wait.promise;
  await h.open(true);
  await h.type("new");
  await act(h.submit);
  await act(()=>wait.resolve({active_project_id:"north",history:[{content:"stale"}]}));
  await act(()=>h.posts[0].error(new Error("offline")));
  const content=bodies(h.tree);
  assert.ok(content.includes("new"));
  assert.ok(!content.includes("stale"));
  assert.ok(content.some(text=>text.includes("offline")));
  const clear=all(h.tree).find(el=>el.props.title==="清空对话");
  await act(clear.props.onClick);
  assert.equal(h.deletes,1);
  assert.ok(bodies(h.tree).includes("new"));
  assert.ok(bodies(h.tree).some(text=>text.includes("清空失败")));
});

test("a project switch cancels north and rejects a mismatched history response for south",async t=>{
  const h=await fixture(t);
  await h.open(true); await h.type("north only"); await act(h.submit);
  const stale=h.posts[0];
  h.history=async()=>({active_project_id:"north",history:[{content:"wrong owner"}]});
  h.state.activeProjectId="south"; await h.render();
  assert.equal(h.aborts,1);
  await act(()=>stale.event({token:"wrong token"}));
  const text=bodies(h.tree).join("|");
  assert.doesNotMatch(text,/north only|wrong owner|wrong token/);
  assert.match(text,/未能读取/);
  assert.equal(h.field.value,"");
  assert.equal(h.posts.length,1);
  assert.equal(h.deletes,0);
});
