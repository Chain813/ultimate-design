// React callbacks only: no app, user config, account, updater or network.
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
const transpiled = new Map();
function load(name,deps={},win={},dom={}) {
  const source=fs.readFileSync(path.join(root,"src",name),"utf8");
  const {outputText}=transpiled.get(name)??ts.transpileModule(source,{fileName:name,compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,
  }});
  transpiled.set(name,{outputText});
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
const deferred=()=>{
  let resolve,reject;
  const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});
  return {promise,resolve,reject};
};
const initial={status:"ok",model:"sample-model",llm_provider:"ollama",base_url:"http://localhost:11434",
  image_provider:"sd_webui",sd_url:"http://localhost:7860",gemini_image_model:"image-fixture",
  gemini_base_url:"https://mock.invalid",student_name:"示例",api_key_masked:"MASKED_FIXTURE"};
async function mount(t,read=async()=>initial){
  const h={writes:[],posts:[],put:async()=>initial,post:async()=>({ok:false})};
  const win={requestAnimationFrame:()=>1,cancelAnimationFrame(){},udDesktop:{},location:{hash:""}};
  const dom={activeElement:null,contains:()=>false};
  const api={apiGet:async url=>{assert.equal(url,"/api/v1/system/settings");return read();},
    apiPut:async(url,data)=>{assert.equal(url,"/api/v1/system/settings");h.writes.push(data);return h.put();},
    apiPost:async url=>{h.posts.push(url);return h.post();}};
  const mod=load("store/useStudioStore.ts",{zustand:dep("zustand"),"./studioRegistry":load("store/studioRegistry.ts"),
    "./layoutStore":{useLayoutStore:{getState:()=>({setAuxOpen(){},setActiveAuxTab(){},openAuxTab(){}})}},
    "../services/apiClient":api},win,dom);
  const state=mod.useStudioStore;
  state.setState({refreshSystemHud:async()=>{},refreshUrbanDrawState:async()=>{},settingsOpen:true,
    urbanDrawSession:null,urbanDrawWallet:null,introVisible:false,tourActive:false});
  h.state=state.getState;
  const deps={"../../store/useStudioStore":mod,"../../services/apiClient":api,
    "../../utils/metrics":{extractUrlOrigin:url=>{try{return new URL(url).origin;}catch{return "";}},trapFocusOnKeyDown(){}},
    "../../utils/textModelCatalog":load("utils/textModelCatalog.ts"),
    "../../store/updateState":{useUpdateState:()=>({}),updateMonitor:{refresh:async()=>({})}},
    "./UrbanDrawLedger":{UrbanDrawLedger:"ledger"},"./HarnessLedgerSection":{HarnessLedgerSection:()=>null},
    "../ui":{AppleButton:"button"}};
  const helper="components/shell/settingsDraft.ts";
  if(fs.existsSync(path.join(root,"src",helper)))deps["./settingsDraft"]=load(helper);
  const {SettingsSheet}=load("components/shell/SettingsSheet.tsx",deps,win,dom);
  const app=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  t.after(()=>act(()=>app.unmount()));
  function Host(){h.tree=SettingsSheet();return null;}
  await act(()=>app.render(React.createElement(Host)));
  h.find=id=>all(h.tree).find(({props:p})=>[p["data-testid"],p["aria-label"],p.id,p.placeholder].includes(id))?.props;
  h.click=id=>act(()=>{const p=h.find(id);assert.ok(p,id);p.onClick({stopPropagation(){}});});
  h.edit=(id,value)=>act(()=>h.find(id).onChange({target:{value}}));
  h.confirm=()=>all(h.tree).find(n=>n.props.role==="alertdialog");
  h.save=()=>act(()=>{all(h.tree).find(n=>n.type==="form").props.onSubmit({preventDefault(){}});});
  h.close=()=>act(()=>h.state().setSettingsOpen(false));
  h.open=()=>act(()=>h.state().setSettingsOpen(true));
  h.dirty=async()=>{await h.click("settings-change-text");await h.edit("settings-llm-model","edited");};
  return h;
}
test("concise index, disclosure, video shared endpoint only, focused account/version anchors",async t=>{
  const h=await mount(t);
  for(const key of ["text","image","video"])assert.equal(h.find("settings-change-"+key)?.["aria-expanded"],false);
  assert.match(text(h.find("settings-models").children),/Ollama.*sample-model.*Stable Diffusion.*Omni 1.2 Flash.*未验证/);
  assert.doesNotMatch(text(h.tree),/MASKED_FIXTURE/);
  for(const id of ["ud-account-section","ud-version-section"]){
    const p=h.find(id),d={open:false},anchor={querySelector:()=>d};
    assert.equal(p.tabIndex,-1);p.onFocus({currentTarget:anchor,target:anchor});assert.equal(d.open,true);
  }
  await h.click("settings-change-video");
  assert.equal(h.find("settings-video-connection").hidden,false);
  assert.equal(h.find("settings-image-provider"),undefined);
  assert.ok(h.find("settings-gemini-base-url"));
  await h.click("settings-change-image");
  assert.equal(h.find("settings-image-provider").value,"sd_webui");
  await h.close();assert.equal(h.tree,null);
  assert.equal(h.posts.length+h.writes.length,0);
});
test("unchanged, normalized edit then restore and manual save close directly",async t=>{
  const h=await mount(t);await h.close();assert.equal(h.tree,null);
  await h.open();await h.dirty();await h.edit("settings-llm-model"," sample-model ");
  await h.close();assert.equal(h.tree,null);assert.equal(h.writes.length,0);
  await h.open();await h.dirty();h.put=async()=>({...initial,model:"normalized"});
  await h.save();assert.equal(h.find("settings-llm-model").value,"normalized");
  assert.equal(h.find("settings-save-btn").disabled,true);await h.save();
  await h.close();assert.equal(h.tree,null);assert.equal(h.writes.length,1);
});
test("X, Esc, backdrop and footer guard the same draft; only explicit discard clears it",async t=>{
  const h=await mount(t);await h.dirty();await h.click("关闭设置");assert.ok(h.confirm());
  await h.close();assert.ok(!h.confirm());
  await act(()=>h.tree.props.onClick());await h.click("关闭确认，继续编辑");
  await h.close();await act(()=>h.confirm().props.onKeyDown({key:"Escape",preventDefault(){},stopPropagation(){}}));
  assert.ok(!h.confirm());
  const footerClose=all(h.tree).find(n=>n.type==="button"&&text(n)==="关闭");
  await act(()=>footerClose.props.onClick());assert.ok(h.confirm());
  await h.click("settings-continue");assert.equal(h.find("settings-llm-model").value,"edited");
  await h.close();await h.click("settings-discard");assert.equal(h.tree,null);
  await h.open();assert.equal(h.find("settings-llm-model").value,"sample-model");assert.equal(h.writes.length,0);
});
test("F1 and tutorial queue navigation; Continue stays, discard navigates once",async t=>{
  const h=await mount(t);await h.dirty();
  await act(()=>h.state().setGuideOpen(true));assert.ok(h.confirm());assert.equal(h.state().guideOpen,false);
  await h.click("settings-continue");assert.equal(h.state().guideOpen,false);
  await act(()=>h.state().startTour(2));await h.click("settings-continue");assert.equal(h.state().tourActive,false);
  await act(()=>h.state().startTour(2));await h.click("settings-discard");
  assert.equal(h.state().tourActive,true);assert.equal(h.state().tourStepIndex,2);assert.equal(h.tree,null);
  assert.equal(h.writes.length,0);
});
test("save and close waits for a single confirmed write, even on repeated clicks",async t=>{
  const h=await mount(t),gate=deferred();h.put=()=>gate.promise;
  await h.dirty();await act(()=>h.state().setGuideOpen(true));
  const submit=h.find("settings-save-close").onClick;
  await act(()=>{submit();submit();});await h.close();
  assert.equal(h.writes.length,1);assert.equal(h.writes[0].model,"edited");assert.equal(h.state().guideOpen,false);
  await act(()=>gate.resolve({...initial,model:"edited"}));assert.equal(h.tree,null);assert.equal(h.state().guideOpen,true);
});
test("pending ordinary save honors close only on success, never resubmits",async t=>{
  const h=await mount(t),gate=deferred();h.put=()=>gate.promise;
  await h.dirty();await h.save();await h.close();assert.ok(h.tree);assert.equal(h.writes.length,1);
  await act(()=>gate.resolve(initial));assert.equal(h.tree,null);assert.equal(h.writes.length,1);
});
test("error body and rejected promise preserve draft, never echo payload or dismiss",async t=>{
  const h=await mount(t);await h.dirty();await h.edit("姓名","PRIVATE_FIXTURE");
  for(const fail of [async()=>({status:"error"}),async()=>{throw Error("PRIVATE_FIXTURE");}]){
    h.put=fail;await h.close();assert.doesNotMatch(text(h.confirm()),/PRIVATE_FIXTURE|edited|MASKED_FIXTURE/);
    await h.click("settings-save-close");assert.ok(!h.confirm());assert.ok(h.state().settingsOpen);
    assert.equal(h.find("姓名").value,"PRIVATE_FIXTURE");assert.equal(h.find("settings-llm-model").value,"edited");
    assert.match(text(h.tree),/保存失败/);assert.doesNotMatch(text(h.tree),/PRIVATE_FIXTURE/);
  }
  assert.equal(h.writes.length,2);
});
test("write-only field is dirty only for nonblank input; status and dialog contain no values",async t=>{
  const h=await mount(t);await h.click("settings-change-video");await h.edit("settings-gemini-key","  ");
  await h.close();assert.equal(h.tree,null);
  await h.open();await h.click("settings-change-video");await h.edit("settings-gemini-key","NOT_A_KEY");
  await h.close();assert.ok(h.confirm());assert.doesNotMatch(text(h.confirm()),/NOT_A_KEY|密钥|MASKED_FIXTURE/);
  await h.click("settings-discard");assert.equal(h.writes.length,0);
});
test("read failure cannot save defaults, late read from previous open cannot replace new draft",async t=>{
  const gate=deferred();let reads=0;
  const h=await mount(t,async()=>++reads===1?gate.promise:reads===2?{status:"error"}:initial);
  await h.close();await h.open();assert.equal(h.find("settings-save-btn").disabled,true);
  await h.save();assert.equal(h.writes.length,0);await h.close();await h.open();await h.dirty();
  await act(()=>gate.resolve({...initial,model:"old"}));assert.equal(h.find("settings-llm-model").value,"edited");
});
test("model tests are explicit; HTTP success is insufficient and late success cannot revalidate edited inputs",async t=>{
  const h=await mount(t);await h.dirty();
  await h.click("settings-test-text");assert.match(text(h.find("settings-models").children),/测试失败/);
  const gate=deferred();h.post=()=>gate.promise;await h.click("settings-test-text");
  await h.edit("settings-llm-model","updated");await act(()=>gate.resolve({ok:true,status:"ok"}));
  assert.doesNotMatch(text(h.find("settings-models").children),/测试通过/);
  assert.equal(h.posts.length,2);assert.equal(h.writes.length,0);
});
