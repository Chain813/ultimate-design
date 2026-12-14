// React callbacks only: no app, account, updater, real popout or network.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const fs=require("node:fs");
const root=path.resolve(__dirname,"../../desktop/frontend");
const dep=name=>require(path.join(root,"node_modules",name));
const ts=dep("typescript");
const React=dep("react");
const {createRoot}=dep("react-dom/client");
const doc={nodeType:9,addEventListener(){},removeEventListener(){},documentElement:{nodeName:"HTML"}};
global.document=doc;
global.window={document:doc,HTMLIFrameElement:class{}};
global.IS_REACT_ACT_ENVIRONMENT=true;
const act=fn=>React.act(async()=>{await fn();});
function load(name,deps={},win={},dom={}) {
  const source=fs.readFileSync(path.join(root,"src",name),"utf8");
  const {outputText}=ts.transpileModule(source,{fileName:name,compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,
  }});
  const imports={react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":dep("lucide-react"),...deps};
  const exports={};
  new Function("require","exports","window","document",outputText)(id=>{
    assert.ok(Object.hasOwn(imports,id),"unexpected dependency "+id);return imports[id];
  },exports,win,dom);
  return exports;
}
const all=n=>Array.isArray(n)?n.flatMap(all):n?.props?[n,...all(n.props.children)]:[];
function text(n) {
  if(Array.isArray(n))return n.map(text).join("");
  if(n?.props)return text(n.props.children);
  return typeof n==="string"||typeof n==="number"?String(n):"";
}
async function setup(t,part="bar"){
  const calls=[],events=new Map(),frames=new Map();
  let id=0;
  const win={
    addEventListener:(type,fn)=>events.set(type,fn),
    removeEventListener:(type,fn)=>{if(events.get(type)===fn)events.delete(type);},
    requestAnimationFrame:fn=>{frames.set(++id,fn);return id;},cancelAnimationFrame:key=>frames.delete(key),
    udDesktop:{relaunchApp(){assert.fail("must use existing restart guard");},openExternalUrl:url=>calls.push(["installer",url])},
    confirm:()=>{assert.fail("must not request deletion");},
  };
  const dom={getElementById:target=>({isConnected:true,focus:()=>calls.push(["focus",target]),
    scrollIntoView:()=>calls.push(["reveal",target])})};
  const state={activeProjectId:"alpha",activeStudio:"site",activeInspectorTab:"documents",sidebarCollapsed:false,
    projects:[{id:"alpha",name:"甲项目"},{id:"beta",name:"乙项目"}],settingsOpen:false,guideOpen:false,
    introVisible:false,inspectorOpen:true,copilotOpen:false,fusedPlots:[],urbanDrawSession:{connected:true},
    urbanDrawWallet:{email_masked:"DO_NOT_SHARE",balance_yuan:"123.45",relay_active:true,available:true,connected:true},
    refreshUrbanDrawState:async()=>{},openUrbanDrawRecharge:()=>assert.fail("no recharge"),
    setGuideOpen:v=>{state.guideOpen=v;},openIntro:()=>calls.push(["intro"]),
    setSettingsOpen:v=>{state.settingsOpen=v;},setSidebarCollapsed:v=>{state.sidebarCollapsed=v;},
    setCopilotOpen:v=>{state.copilotOpen=v;},setInspectorOpen:v=>{state.inspectorOpen=v;},
    switchProject:pid=>calls.push(["switch",pid]),
  };
  const update={running:"7.2.1-hot.4",title:"运行中",detail:"合成版本",notice:null};
  const deps={"../../store/studioRegistry":load("store/studioRegistry.ts"),
    "../../store/useStudioStore":{useStudioStore:Object.assign(()=>state,{getState:()=>state})},
    "../../store/updateState":{useUpdateState:()=>update,requestUpdateRestart:()=>calls.push(["guarded restart"])},
    "../../services/apiClient":{openDatavPopout:pid=>calls.push(["presentation",pid])},
    "../ui/AppleButton":{AppleButton:"button"},"./ProjectSwitcherMenu":{ProjectSwitcherMenu:"project"},
    "./ProjectCreateForm":{ProjectCreateForm:"form"}};
  const shell=file=>load("components/shell/"+file+".tsx",deps,win,dom);
  const bar=shell("UnifiedToolbar");
  const component={bar:bar.UnifiedToolbar,project:shell("ProjectSwitcherMenu").ProjectSwitcherMenu,
    side:shell("FloatingSidebar").FloatingSidebar,context:bar.ContextTools}[part];
  const h={calls,events,win,state,update};
  const app=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  t.after(()=>act(()=>app.unmount()));
  const before={focus:()=>calls.push(["return"])};
  function Host(){h.tree=component({toolsRef:null,sidebarRef:null,onCommand:()=>calls.push(["command"])});return null;}
  h.render=()=>act(()=>app.render(React.createElement(Host)));
  h.find=name=>all(h.tree).find(n=>n.props["aria-label"]===name||n.props["data-testid"]===name)?.props;
  h.click=name=>act(()=>{const node=h.find(name);assert.ok(node,name);node.onClick({currentTarget:before});});
  h.fire=(name,e={})=>act(()=>events.get(name)?.(e));
  h.frame=()=>act(()=>{const ready=Array.from(frames.values());frames.clear();ready.forEach(fn=>fn());});
  await h.render();
  return h;
}
test("top header is context, account, help and running version only; no monetary values or duplicate controls",async t=>{
  const h=await setup(t);
  assert.deepEqual(all(h.tree).filter(n=>n.type==="button").map(n=>n.props["aria-label"]),["个人账户","帮助","版本概况"]);
  assert.match(text(h.tree),/项目资料/);
  assert.doesNotMatch(text(h.tree),/项目资料与街景/);
  assert.match(text(h.tree),/7\.2\.1-hot\.4/);
  assert.doesNotMatch(all(h.tree).flatMap(n=>Object.values(n.props).filter(value=>typeof value==='string')).join(' ')+' '+text(h.tree),/DO_NOT_SHARE|123\.45|toolbar-aigc-btn|toolbar-copilot|模型与生图设置/);
  await h.click("个人账户");assert.equal(h.state.settingsOpen,true);await h.render();
  await h.frame();await h.frame();
  assert.deepEqual(h.calls.slice(-2),[["focus","ud-account-section"],["reveal","ud-account-section"]]);
});
test("help routes to the real active project popout, guide and replay, with Escape consumed before global shortcuts",async t=>{
  const h=await setup(t);
  h.state.copilotOpen=true;
  await h.click("帮助");
  let stopped=0;
  await h.fire("keydown",{key:"Escape",preventDefault(){stopped++;},stopPropagation(){stopped++;}});
  assert.equal(stopped,2);assert.equal(h.find("帮助")["aria-expanded"],false);
  assert.equal(h.state.copilotOpen,true);assert.deepEqual(h.calls.pop(),["return"]);
  await h.click("帮助");await h.click("演示大屏");
  assert.deepEqual(h.calls.at(-1),["presentation","alpha"]);
  await h.click("帮助");await h.click("replay-intro-btn");
  assert.deepEqual(h.calls.at(-1),["intro"]);
  await h.click("帮助");await h.click("open-guide-btn");assert.equal(h.state.guideOpen,true);
  h.state.guideOpen=false;await h.render();await h.click("帮助");
  h.state.activeProjectId="beta";await h.render();
  assert.equal(h.find("演示大屏"),undefined);
});
test("staged, installer and download states preserve actions, never call a restart or account action on open",async t=>{
  const h=await setup(t);
  h.update.notice={phase:"downloading",latestVersion:"8.0.0",percent:43};
  await h.click("版本概况");assert.match(text(h.tree),/43%/);assert.equal(h.calls.length,0);
  h.update.notice.phase="ready";await h.render();await h.click("toolbar-update-ready-btn");
  assert.deepEqual(h.calls.at(-1),["guarded restart"]);
  h.update.notice={phase:"installer-required",installerUrl:"https://example.invalid/setup",latestVersion:"8.0.0"};
  await h.click("版本概况");await h.click("toolbar-installer-update-btn");
  assert.deepEqual(h.calls.at(-1),["installer","https://example.invalid/setup"]);
  await h.click("版本概况");await h.click("版本与更新");await h.render();await h.frame();await h.frame();
  assert.deepEqual(h.calls.at(-1),["reveal","ud-version-section"]);
});
test("the real project picker owns one new-library action; command shortcut, closing and switch still work",async t=>{
  const h=await setup(t,"project");
  assert.equal(h.find("toolbar-new-project-btn"),undefined);
  assert.equal(h.find("new-project-toggle-btn"),undefined);
  await h.click("project-switcher-btn");await h.click("new-project-toggle-btn");
  assert.equal(all(h.tree).find(n=>n.type==="form").key,"alpha");
  await h.fire("keydown",{key:"Escape",preventDefault(){},stopPropagation(){}});
  assert.equal(h.find("project-switcher-popover"),undefined);
  await h.fire("ud:open-new-project");assert.equal(all(h.tree).find(n=>n.type==="form").key,"alpha");
  await act(()=>all(h.tree).find(n=>n.type==="button"&&text(n).includes("乙项目")).props.onClick());
  assert.deepEqual(h.calls.at(-1),["switch","beta"]);
  h.state.activeProjectId="not-loaded";await h.render();
  assert.doesNotMatch(text(h.tree),/甲项目/);
});
test("commands remain available in either sidebar width; AI and inspector are independently operable when folded",async t=>{
  const side=await setup(t,"side"),context=await setup(t,"context");
  for(const compact of [false,true]){
    side.state.sidebarCollapsed=compact;await side.render();
    await side.click("命令面板");assert.deepEqual(side.calls.pop(),["command"]);
    await side.click(compact?"展开侧栏":"折叠侧栏");assert.equal(side.state.sidebarCollapsed,!compact);
    context.state.inspectorOpen=!compact;context.state.copilotOpen=false;await context.render();
    await context.click("toolbar-copilot");assert.equal(context.state.copilotOpen,true);
    assert.equal(context.state.inspectorOpen,!compact);
    await context.click(compact?"展开检查器":"收起检查器");assert.equal(context.state.inspectorOpen,compact);
    assert.equal(context.state.copilotOpen,true);
  }
});
