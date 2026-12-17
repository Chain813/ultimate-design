// Offline Electron regression with the real map and Harness controls. No server or model.
const assert=require("node:assert/strict"),fs=require("node:fs"),os=require("node:os");
const path=require("node:path"),{pathToFileURL}=require("node:url");
const frontend=path.resolve(__dirname,"../../desktop/frontend");
if(!process.versions.electron) {
  const scratch=fs.mkdtempSync(path.join(os.tmpdir(),"ud-brief-"));
  const electron=process.env.UD_TEST_ELECTRON||require(path.join(frontend,"../electron/node_modules/electron"));
  const env={...process.env,UD_BRIEF_TEST:scratch,APPDATA:scratch,LOCALAPPDATA:scratch,HOME:scratch,USERPROFILE:scratch};
  delete env.ELECTRON_RUN_AS_NODE;
  const result=require("node:child_process").spawnSync(electron,
    ["--disable-background-networking","--user-data-dir="+scratch,__filename],{env,windowsHide:true,stdio:"inherit",timeout:105000});
  if(result.error)throw result.error;
  process.exitCode=result.status??1;
  return;
}
const {app,BrowserWindow,session}=require("electron");
const scratch=process.env.UD_BRIEF_TEST;
app.setPath("userData",scratch);
app.commandLine.appendSwitch("use-angle","swiftshader");
function fixture() {
  Object.defineProperty(navigator,"onLine",{value:false});
  window.qa={sent:[],store:useStudioStore};
  window.fetch=async(input,opts)=>{
    const p=new URL(String(input),"https://project.invalid").pathname;
    if(p.endsWith("/skills"))return Response.json({configured_model_available:true,requires_remote_consent:true});
    if(p.endsWith("/runs/saved"))return Response.json({items:[]});
    if(p.endsWith("/runs")){
      const body=JSON.parse(opts.body);
      window.qa.sent.push(body);
      if(window.qa.delay)await new Promise(resolve=>setTimeout(resolve,600));
      return Response.json({detail:body.skill_id==="renewal_variants"?"缺少现状建筑":"缺少现状路网"},{status:422});
    }
    return p.endsWith(".pbf")?new Response(new Uint8Array()):Response.json({});
  };
  useStudioStore.setState({activeProjectId:"qa",mvtRevision:1,loading:false,
    projectViewport:{project_id:"qa",project_version:7,fit_source:"boundary",fit_revision:"test",fit_bbox:[104,30,104.01,30.01]}});
  createRoot(document.getElementById("root")).render(React.createElement(SpatialMap3D,{stageHud:true,initialPitch:0,
    defaultLayers:{roads:false,buildings:false,boundary:false,syntax:false,plots:false,landuse:false,water:false,rails:false},
    viewportPadding:{left:108,right:120,top:48,bottom:62}}));
}

async function inspect() {
  const delay=ms=>new Promise(r=>setTimeout(r,ms)),checks={},store=window.qa.store;
  const wait=async(fn,why)=>{for(let i=0;i<150;i++){if(fn())return fn();await delay(40);}throw Error(why+" "+document.body.innerText.slice(0,250));};
  const btn=t=>[...document.querySelectorAll("button")].find(el=>el.textContent.trim()===t);
  const panel=()=>document.querySelector("#ud-harness"),goal=()=>panel()?.querySelector("textarea");
  const label=t=>panel()?.querySelector('[aria-label="'+t+'"]');
  const error=()=>panel()?.querySelector('[role="alert"]')?.innerText||"";
  const open=async()=>{if(!panel()){await wait(()=>btn("方案推演")&&!btn("方案推演").disabled,"map not ready");btn("方案推演").click();}
    await wait(()=>goal(),"missing brief");await delay(80);};
  const change=async(el,val)=>{Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),"value").set.call(el,val);
    el.dispatchEvent(new Event(el.tagName==="SELECT"?"change":"input",{bubbles:true}));await delay(80);};
  const revise=async()=>{store.getState().bumpMvtRevision(8);await delay(90);
    store.setState(s=>({projectViewport:{...s.projectViewport,project_version:8}}));await delay(110);};
  const goalA="保留市场院落",goalB="调查街道连续性";
  await open();
  await change(goal(),goalA);
  btn("确认任务书，查看对象").click();await wait(()=>error().includes("缺少现状建筑"),"no S1 reason");
  btn("街段筛查").click();await delay(60);
  checks.clearStale=!error();
  await change(goal(),goalB);
  await revise();
  checks.keptOpen=!!goal();
  await open();
  checks.kindAndText=goal().value===goalB && btn("街段筛查").getAttribute("aria-pressed")==="true";
  if(!checks.kindAndText){btn("街段筛查").click();await delay(70);}
  checks.noAutomaticRequest=window.qa.sent.length===1;
  btn("确认任务书，查看对象").click();await wait(()=>error().includes("缺少现状路网"),"no S2 reason");
  const sent=window.qa.sent.at(-1);
  checks.freshRequest=sent.project_version===8&&sent.boundary_revision==="test"&&sent.brief.goal===goalB;
  btn("拆改留比选").click();await delay(80);
  checks.independentGoals=goal().value===goalA&&!error();
  await change(label("数据与方法"),"configured_model");
  const pick=label("现场资料"),dt=new DataTransfer();
  dt.items.add(new File(["{}"],"survey.json",{type:"application/json"}));
  pick.files=dt.files;pick.dispatchEvent(new Event("change",{bubbles:true}));await delay(90);
  for(const el of [panel().querySelector("details input[type=checkbox]"),panel().querySelector("input[type=checkbox]")]){
    if(el&&!el.checked)el.click();await delay(70);
  }
  checks.previouslyConsented=!!panel().querySelector("details input:checked")&&panel().querySelectorAll("input:checked").length===2;
  await revise();await open();
  checks.attachmentReview=panel().textContent.includes("survey.json")&&!panel().querySelector("input:checked")&&
    btn("确认任务书，查看对象").disabled&&label("数据与方法").value==="manual"&&window.qa.sent.length===2;
  store.setState(s=>({projectViewport:{...s.projectViewport,fit_revision:"other-boundary"}}));await delay(100);
  checks.boundaryClosed=!goal();await open();
  checks.noCrossBoundary=goal().value!==goalA&&!panel().textContent.includes("survey.json");
  await change(goal(),goalA);
  store.setState(s=>({activeProjectId:"other",projectViewport:{...s.projectViewport,project_id:"other"}}));await delay(120);
  checks.projectClosed=!goal();await open();
  checks.noCrossProject=goal().value!==goalA;
  await change(goal(),goalB);label("关闭推演").click();await delay(80);await open();
  checks.explicitCloseClears=goal().value!==goalB;
  // A stale server response must not reappear in the automatically restored form.
  await change(goal(),goalA);
  window.qa.delay=true;
  btn("确认任务书，查看对象").click();
  await wait(()=>window.qa.sent.length===3,"delayed request missing");
  await revise();await delay(720);
  checks.lateFailureIgnored=!!goal()&&goal().value===goalA&&!error()&&window.qa.sent.length===3;
  await change(label("数据与方法"),"fixture");await revise();await open();
  checks.fixtureDoesNotBecomeReal=label("数据与方法").value==="fixture"&&window.qa.sent.length===3;
  store.setState(s=>({projectViewport:{...s.projectViewport,fit_source:"empty",fit_revision:null}}));
  await delay(120);
  checks.sourceRetired=!goal();await open();
  checks.emptyScopeDisabled=btn("确认任务书，查看对象").disabled&&goal().value!==goalA;
  return checks;
}

async function main() {
  const {build}=await import(pathToFileURL(path.join(frontend,"node_modules/vite/dist/node/index.js")));
  const entry=path.join(frontend,"harness-brief.tsx").replaceAll("\\","/");
  const code='import React from "react";import {createRoot} from "react-dom/client";'+
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";import {useStudioStore} from "./src/store/useStudioStore";'+
    '('+fixture.toString()+')()';
  const {output}=await build({root:frontend,configFile:false,envFile:false,publicDir:false,logLevel:"error",cacheDir:path.join(scratch,"vite"),
    plugins:[{name:"test-brief",resolveId:id=>id===entry?entry:null,load:id=>id===entry?code:null}],
    build:{write:false,minify:false,rollupOptions:{input:entry,output:{inlineDynamicImports:true}}}});
  const ses=session.fromPartition("brief-offline"),requests=[];
  const local=path.join(scratch,"start.html");
  fs.writeFileSync(local,'<!doctype html><meta charset="utf-8"><div id="root" style="width:1280px;height:760px"></div>');
  ses.webRequest.onBeforeRequest((r,cb)=>{const ok=r.url===pathToFileURL(local).href||/^(data:|blob:)/.test(r.url);
    if(!ok)requests.push(r.url.split("?")[0]);cb({cancel:!ok});});
  const win=new BrowserWindow({width:1280,height:760,show:false,webPreferences:{session:ses,offscreen:true,backgroundThrottling:false}});
  const view=win.webContents;
  await win.loadFile(local);
  await view.executeJavaScript(output.find(o=>o.type==="chunk").code+"\n;void 0");
  const result=await view.executeJavaScript("("+inspect.toString()+")()",true);
  console.log("brief:",JSON.stringify(result));
  assert.deepEqual(requests,[]);
  assert.deepEqual(Object.keys(result).filter(k=>!result[k]),[]);
  win.destroy();
}
app.on("window-all-closed",()=>{});
setTimeout(()=>app.exit(1),95000);
app.whenReady().then(main).then(()=>app.exit(0)).catch(e=>{console.error(e);app.exit(1)});
