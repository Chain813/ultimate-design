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
global.window = {document:doc,HTMLIFrameElement:class {},innerWidth:1440,addEventListener(){},removeEventListener(){}};
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => {await fn();});
function load(file,deps) {
  const src = fs.readFileSync(path.join(root,"src",file),"utf8");
  const {outputText} = ts.transpileModule(src,{fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,
  }});
  const imports = {react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":dep("lucide-react"),...deps};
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
function textOf(el) {
  if (Array.isArray(el)) return el.map(textOf).join("");
  if (el?.props) {
    if (typeof el.props.content === "string" && el.props.children === undefined) {
      return el.props.content;
    }
    return textOf(el.props.children);
  }
  return typeof el === "string" || typeof el === "number" ? String(el) : "";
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
const bodies = tree => all(tree).flatMap(el => {
  const out = [];
  if (typeof el.props.children === "string") out.push(el.props.children);
  if (typeof el.props.content === "string") out.push(el.props.content);
  return out;
});
async function fixture(t) {
  const state={activeStudio:"site",activeProjectId:"north",activeStageCode:"00",projects:[],fusedPlots:[],
    lockedTargetPlot:null,copilotOpen:false,setCopilotOpen:open=>{state.copilotOpen=open;},
    inspectorOpen:false,requestOpenHarness(){},setSettingsOpen(){},openUrbanDrawRecharge(){},
    urbanDrawSession:null,urbanDrawWallet:null,refreshUrbanDrawState:async()=>{}};
  const ctx={state,reads:0,textModelReads:0,posts:[],deletes:0,aborts:0,history:async()=>({active_project_id:state.activeProjectId,history:[]})};
  const useStudioStore=Object.assign(()=>state,{getState:()=>state});
  const layoutState={auxWidth:448,sidebarWidth:256,sidebarCollapsed:false};
  const useLayoutStore=(sel)=>typeof sel==="function"?sel(layoutState):layoutState;
  const textModelCatalog=load("utils/textModelCatalog.ts",{});
  const {CopilotPane}=load("components/shell/CopilotPane.tsx",{
    "../ui":{AppleButton:"button"},
    "../ui/MarkdownMessage":{MarkdownMessage:({content})=>React.createElement("div",null,content)},
    "../../store/useStudioStore":{useStudioStore,STAGE_MATRIX:[{code:"00",name:"导入"}]},
    "../../store/layoutStore":{useLayoutStore},
    "./ResizableSplitter":{ResizableSplitter:()=>null},
    "./HarnessLedgerSection":{openHarnessLedgerInSettings(){}},
    "../../features/harness/AgentSessionPane":{AgentSessionPane:()=>null},
    "../../utils/textModelCatalog":textModelCatalog,
    "../../services/apiClient":{
      apiGet:async path=>{assert.equal(path,"/api/v1/copilot/history");ctx.reads++;return ctx.history();},
      apiDelete:async()=>{ctx.deletes++;throw new Error("offline");},
      getUrbanDrawTextModels:async()=>{ctx.textModelReads++;return {source:"fallback",text_models:textModelCatalog.FALLBACK_TEXT_MODELS};},
      pullUrbanDrawChatSync:async()=>({status:"ok"}),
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
      const inputEl = all(ctx.tree).find(el=>el.type==="input");
      ctx.field = inputEl?.props;
      if (ctx.field?.ref) ctx.field.ref.current=ctx.input;
      ctx.form = all(ctx.tree).find(el=>el.type==="form")?.props;
    }
    return null;
  });
  ctx.render=async ()=>{
    await mounted(state.activeProjectId);
    if (state.copilotOpen && ctx.tree && !ctx.field) {
      const ragBtn = all(ctx.tree).find(el=>el.props?.["data-testid"]==="copilot-mode-rag");
      if (ragBtn?.props?.onClick) await act(()=>ragBtn.props.onClick());
    }
  };
  ctx.open=async value=>{
    state.copilotOpen=value;
    await ctx.render();
  };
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
  assert.match(String(h.tree.props.style?.width || h.tree.props.className),/calc\(100%\s*-\s*20px\)|calc\(100%-20px\)/);
  // Restore focus tracking after switching into RAG view
  h.input.focus({preventScroll:true});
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

test("model+thinking picker exposes exact official tiers, switches live without closing, and renders explicit tokens receipt",async t=>{
  const h=await fixture(t);
  await h.open(true);
  const byId = id => all(h.tree).find(el => el.props?.["data-testid"] === id);

  // Open model+thinking popover from minimal top bar
  await act(()=>byId("copilot-model-trigger").props.onClick({stopPropagation(){}}));
  assert.ok(byId("copilot-model-popover"));
  // Default gemini-helium has strictly 5 official tiers
  assert.equal(all(byId("copilot-thinking-seg")).filter(el=>el.props?.role==="radio").length, 5);

  // Switch to Gemini 4 Neon: stays open and updates to strictly 4 tiers (low/medium/high/xhigh)
  await act(()=>byId("copilot-model-opt-gemini-4-neon").props.onClick({stopPropagation(){}}));
  assert.ok(byId("copilot-model-popover"), "switching model keeps popover open for depth pick");
  const neonRadios = all(byId("copilot-thinking-seg")).filter(el=>el.props?.role==="radio");
  assert.deepEqual(neonRadios.map(el=>el.props["data-testid"]), [
    "copilot-think-low","copilot-think-medium","copilot-think-high","copilot-think-xhigh",
  ]);

  // Pick X-High, toggle temp chat, submit, and stream thought + usage tokens
  await act(()=>byId("copilot-think-xhigh").props.onClick({stopPropagation(){}}));
  await act(()=>byId("copilot-model-done").props.onClick());
  assert.equal(byId("copilot-model-popover"), undefined);
  assert.equal(h.textModelReads, 1, "switching models must not refetch /api/urban-draw/text-models");
  await act(()=>byId("copilot-temp-chat-btn").props.onClick());

  await h.type("核查退界");
  await act(h.submit);
  const call = h.posts[0];
  assert.equal(call.body.model, "gemini-4-neon");
  assert.equal(call.body.thinking_level, "xhigh");
  assert.equal(call.body.temp_chat, true);

  await act(()=>{
    call.event({type:"thought",text:"先核查控规条文"});
    call.event({type:"token",token:"符合标准。"});
    call.event({
      type:"done",
      content:"符合标准。",
      charged_yuan:"0.0123",
      usage:{input_tokens:238,cache_read_tokens:120,thought_tokens:63,output_tokens:19},
    });
    call.done();
  });

  const thoughtEl = byId("copilot-thought-block");
  assert.ok(thoughtEl);
  assert.match(textOf(thoughtEl), /先核查控规条文/);
  const receiptText = textOf(byId("copilot-turn-receipt"));
  assert.match(receiptText, /实扣 ¥0\.0123/);
  assert.match(receiptText, /输入 238 tokens/);
  assert.match(receiptText, /缓存 120 tokens/);
  assert.match(receiptText, /思考 63 tokens/);
  assert.match(receiptText, /输出 19 tokens/);
  assert.doesNotMatch(receiptText, /\btok\b/);
});
