// node tests/desktop/white_model_layout.cjs — offscreen Chromium; no desktop instance, API or user profile.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {pathToFileURL} = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.resolve(os.tmpdir(), "ud-picker-layout-"));
  try {
    const electron = require(path.join(frontend, "../electron/node_modules/electron"));
    const env = {...process.env, UD_LAYOUT_SCRATCH:scratch, APPDATA:scratch, LOCALAPPDATA:scratch, USERPROFILE:scratch, HOME:scratch};
    delete env.ELECTRON_RUN_AS_NODE;
    const result = require("node:child_process").spawnSync(electron,
      ["--disable-background-networking", "--user-data-dir=" + scratch, __filename],
      {env, windowsHide:true, stdio:"inherit", timeout:60000});
    if (result.error) throw result.error;
    process.exitCode = result.status ?? 1;
  } finally {
    assert.equal(path.dirname(scratch),path.resolve(os.tmpdir()));
    assert.match(path.basename(scratch),/^ud-picker-layout-[A-Za-z0-9]+$/);
    fs.rmSync(scratch, {recursive:true,force:true,maxRetries:6,retryDelay:150});
  }
  return;
}

const {app, BrowserWindow, session} = require("electron");
const scratch = process.env.UD_LAYOUT_SCRATCH;
app.setPath("userData", scratch);
app.disableHardwareAcceleration();

// This function runs inside the Vite bundle, with real React controls and the app stylesheet.
function fixture() {
  const url = "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><rect width="800" height="600" fill="white"/></svg>');
  const root = createRoot(document.getElementById("root"));
  const opener = document.querySelector("#opener");
  opener.focus();
  const render = (open=true,show=true) => root.render(React.createElement(WhiteModelPickerModal,{
    open, onClose:()=>render(false), onApplyToGeneration:()=>render(false),
    activeBaseScopeLabel:"全部研究范围",controlMode:"white_model",viewPreset:"birdseye_sw",baseScopeMode:"all",
    planContext:{projectId:"qa",planImageUrl:url,totalBuildings:48,planBbox:[1,2,3,4],
      plots:["A","B"].map(plotId=>({plotId,name:"QA-"+plotId,polygonNorm:[],bldgCount:6}))},
    depthPreviewUrl:url,depthPreviewBldgCount:show?48:0,
    layers:{ready:true,visible:{boundary:true,roads:true,water:true,buildings:show},
      onChange:(key,on)=>render(true,on),canApply:show},
  }));
  render();
}

async function inspect() {
  const tick=()=>new Promise(resolve=>setTimeout(resolve,35));
  await tick();
  const dialog=document.querySelector('[role="dialog"]');
  if(!dialog) throw Error("fixture did not mount");
  const scroll=dialog.querySelector(".overflow-y-auto");
  const close=dialog.querySelector("header button");
  const apply=dialog.querySelector('[data-testid="apply-white-model-btn"]');
  const cancel=apply.previousElementSibling;
  const box=el=>el.getBoundingClientRect();
  const visible=el=>{
    const r=box(el);
    return r.width>0 && r.height>=26 && r.left>=0 && r.right<=innerWidth+1 &&
      [r.top+1,r.bottom-1].every(y=>el.contains(document.elementFromPoint(r.left+r.width/2,y)));
  };
  const controls=()=>[visible(cancel),visible(apply),Math.round(box(apply).top),Math.round(box(apply).bottom)];
  const initial=controls();
  if(apply.disabled) throw Error("valid scene unexpectedly disabled");
  const needed=box(apply).bottom-(scroll.contains(apply)?box(scroll):box(dialog)).bottom;
  const active=document.activeElement===close && scroll.scrollTop===0;
  const images=[...dialog.querySelectorAll("img")];
  const frames=images.map(img=>{
    img.scrollIntoView({block:"center"});
    const r=box(img);
    return [Math.round(r.width),Math.round(r.height),r.top>=box(scroll).top-1 && r.bottom<=box(scroll).bottom+1];
  });
  scroll.scrollTop=scroll.scrollHeight;
  await tick();
  const bottom=controls();
  const scrollSize=[scroll.clientHeight,scroll.scrollHeight];
  const end=scroll.querySelector('input[aria-label="俯仰角度"]');
  const reached=box(end).top>=box(scroll).top && box(end).bottom<=box(scroll).bottom && scroll.scrollWidth<=scroll.clientWidth+1;
  const separate=!scroll.contains(apply) && box(scroll).bottom<=box(cancel).top && window.scrollY===0;
  const tab=shiftKey=>window.dispatchEvent(new KeyboardEvent("keydown",{key:"Tab",shiftKey,cancelable:true}));
  close.focus();tab(true);
  const reverse=document.activeElement===apply;
  tab(false);
  const forward=document.activeElement===close;
  dialog.querySelector('[data-layer="buildings"]').click();
  await tick();
  close.focus();tab(true);
  const disabled=apply.disabled && document.activeElement===cancel;
  window.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",cancelable:true}));
  await tick();
  const restored=!document.querySelector('[role="dialog"]') && document.activeElement===document.querySelector("#opener");
  return {width:innerWidth,height:innerHeight,initial,bottom,clipped:Math.max(0,Math.round(needed)),
    scroll:scrollSize,frames,reached,separate,active,forward,reverse,disabled,restored};
}

async function main(){
  const {build}=await import(pathToFileURL(path.join(frontend,"node_modules/vite/dist/node/index.js")));
  const {default:tailwind}=await import(pathToFileURL(path.join(frontend,"node_modules/@tailwindcss/vite/dist/index.mjs")));
  const entry=path.join(frontend,"picker-layout.tsx").replaceAll("\\","/");
  const code='import React from "react"; import {createRoot} from "react-dom/client";'+
    'import {WhiteModelPickerModal} from "./src/features/studio/WhiteModelPickerModal"; import "./src/index.css";'+
    '('+fixture.toString()+')()';
  const {output}=await build({root:frontend,configFile:false,envFile:false,publicDir:false,logLevel:"error",
    cacheDir:path.join(scratch,"vite"),plugins:[tailwind(),{name:"picker-layout",
      resolveId:id=>id===entry?entry:null,load:id=>id===entry?code:null}],
    build:{write:false,minify:false,rollupOptions:{input:entry,output:{inlineDynamicImports:true}}}});
  const ses=session.fromPartition("picker-layout");
  ses.webRequest.onBeforeRequest((req,cb)=>cb({cancel:!req.url.startsWith("data:")}));
  const outcomes=[];
  for (const [width,height,zoom] of [[1694,1014,1],[1694,960,1],[1280,720,1],[1024,600,1],[1366,768,1.5],[1694,1014,2],[1280,720,2]]){
    const win=new BrowserWindow({show:false,width,height,useContentSize:true,frame:false,
      webPreferences:{session:ses,offscreen:true,backgroundThrottling:false}});
    const view=win.webContents;
    await win.loadURL('data:text/html;charset=utf-8,'+encodeURIComponent('<!doctype html><meta charset="utf-8"><button id="opener">Open</button><div id="root"></div>'));
    view.setZoomFactor(zoom);
    const css=output.find(o=>o.fileName.endsWith(".css"));
    if (css) await view.insertCSS(css.source);
    await view.executeJavaScript(output.find(o=>o.type==="chunk").code+"\n;void 0");
    const actual=await view.executeJavaScript("("+inspect.toString()+")()");
    assert.ok(Math.abs(actual.width-width/zoom)<2 && Math.abs(actual.height-height/zoom)<2,"viewport or zoom mismatch");
    outcomes.push(actual);
    console.log(width,height,zoom,JSON.stringify(actual));
    assert.equal(win.isVisible(),false);
    win.destroy();
  }
  for(const result of outcomes){
    assert.ok(result.clipped===0 && result.initial[0] && result.initial[1],"actions must be fully visible at open");
    assert.deepEqual(result.initial,result.bottom,"scroll must not move the actions");
    assert.ok(result.separate && result.reached && result.scroll[0]>=210,"body scroll must reach its last controls");
    assert.ok(result.frames.length===2 && result.frames.every(([w,h,fits])=>w>=280 && h>=205 && fits && Math.abs(w/h-4/3)<0.02),"complete usable canvases");
    assert.ok(result.active && result.forward && result.reverse && result.disabled && result.restored,"keyboard loop, disabled apply and focus return");
  }
}
app.on("window-all-closed",()=>{});
setTimeout(()=>app.exit(1),45000);
app.whenReady().then(main).then(()=>app.exit(0)).catch(e=>{console.error(e);app.exit(1);});
