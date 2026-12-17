// Run with Node and project Electron. Only a new, offscreen Chromium profile and local fixtures.
const assert=require("node:assert/strict"), fs=require("node:fs"), os=require("node:os");
const path=require("node:path"), {pathToFileURL}=require("node:url");
const frontend=path.resolve(__dirname,"../../desktop/frontend");
if(!process.versions.electron){
 const scratch=fs.mkdtempSync(path.join(os.tmpdir(),"ud-analysis-png-"));
 const electron=process.env.UD_TEST_ELECTRON || require(path.join(frontend,"../electron/node_modules/electron"));
 const env={...process.env,UD_ANALYSIS_TEST:scratch,APPDATA:scratch,LOCALAPPDATA:scratch,USERPROFILE:scratch,HOME:scratch};
 delete env.ELECTRON_RUN_AS_NODE;
 const result=require("node:child_process").spawnSync(electron,["--disable-background-networking","--user-data-dir="+scratch,__filename],
     {env,windowsHide:true,stdio:"inherit",timeout:105000});
 if(result.error)throw result.error;
 process.exitCode=result.status??1;
 return;
}
const {app,BrowserWindow,session,nativeImage}=require("electron");
const scratch=process.env.UD_ANALYSIS_TEST;
app.setPath("userData",scratch);
app.commandLine.appendSwitch("use-angle","swiftshader");
function fixture(){
 Object.defineProperty(navigator,"onLine",{value:false});
 Object.defineProperty(navigator,"deviceMemory",{value:8});
 window.udDesktop={runtimeConfig:{apiBaseUrl:"https://project.invalid"},
   openExternalUrl:async url=>{window.qa.opened=url;return true;}};
 const line={type:"LineString",coordinates:[[104,30.005],[104.01,30.005]]};
 const boundary={type:"Polygon",coordinates:[[[104,30],[104.01,30],[104.01,30.01],[104,30.01],[104,30]]]};
 const packet={project_id:"qa",project_version:7,diagnosis_stamp:"10:7",
   boundary:[boundary],roads:[line],unlocated_points:0,unlocated_segments:0,
   points:[0,.5,1,25,100,null].map((gvi,i)=>({id:i,position:[104.002+i*.001,30.005],gvi,svf:null})),
   syntax:{scope_mode:"boundary",buffer_m:200,total_segments:1,weight_model:"legacy_metric_proxy"},
   segments:[{id:1,geometry:line,int_r400:1,int_r800:.7,int_rn:2,choice_norm:0,connectivity:2}]};
 const data=window.bundled?.snapshot??packet;
 window.qa={packet:data,checks:0,mode:"ok",switch:()=>useStudioStore.setState({activeProjectId:"other",mvtRevision:2})};
 window.fetch=async (input,opts)=>{
   const url=new URL(String(input),"https://project.invalid");
   const reply=body=>Response.json(body);
   if(url.pathname.endsWith("/analysis-map/context")){
     const bounds=JSON.parse(url.searchParams.get("bounds"));
     const context=window.bundled?.context;
     const match=context?.bounds.every((x,i)=>Math.abs(x-bounds[i])<1e-8);
     if(url.searchParams.get("project_id")!==data.project_id||url.searchParams.get("diagnosis_stamp")!==data.diagnosis_stamp)
       throw Error("unbound context");
     if(window.qa.mode==="late-context")return reply({...context,project_id:"other",bounds});
     if(match)window.qa.contexts=(window.qa.contexts??0)+1;
     return reply(match?context:{bounds,project_id:data.project_id,diagnosis_stamp:data.diagnosis_stamp,
        project_version:data.project_version,buildings:[],water:[],rails:[],omitted:[]});
   }
   if(url.pathname.endsWith("/analysis-map/relief")){
     const body=opts.body;
     if(body.get("project_id")!==data.project_id||body.get("diagnosis_stamp")!==data.diagnosis_stamp)
       throw Error("relief not bound to the project");
     if(!window.bundled?.dem) return Response.json({detail:"需要单波段高程"},{status:422});
     const dem=window.bundled.dem;
     if(!body.get("file") || JSON.parse(body.get("bounds")).some((n,i)=>Math.abs(n-dem.bounds[i])>1e-9))
       throw Error("wrong terrain footprint");
     window.qa.shades=(window.qa.shades??0)+1;
     return reply({...dem,...window.bundled.check});
   }
   if(url.pathname.endsWith("/analysis-map/check")){
     window.qa.checks++;
     if(url.searchParams.get("diagnosis_stamp")!==data.diagnosis_stamp)throw Error("stamp not supplied");
     if(window.qa.mode==="stale")return Response.json({detail:"工程数据已变化"},{status:409});
     if(window.qa.mode==="switch"){window.qa.switch();await new Promise(r=>setTimeout(r,80));}
     return reply(window.bundled?.check??{project_id:"qa",project_version:7,diagnosis_stamp:"10:7"});
   }
   if(url.pathname.endsWith("/analysis-map")){
     if(url.searchParams.get("project_id")!==data.project_id)throw Error("wrong project");
     return reply(data);
   }
   if(url.pathname.endsWith(".pbf"))return new Response(new Uint8Array());
   return reply({});
 };
 useStudioStore.setState({activeProjectId:data.project_id,mvtRevision:1,projectViewport:{project_id:data.project_id,project_version:data.project_version,
   fit_source:"boundary",fit_revision:"test",fit_bbox:window.bundled?.bounds??[104,30,104.01,30.01]},loading:false});
 const root=createRoot(document.getElementById("root"));
 root.render(React.createElement(SpatialMap3D,{stageHud:true,initialPitch:0,
   defaultLayers:{roads:false,buildings:false,boundary:false,syntax:false,plots:false,landuse:false,water:false,rails:false},
   viewportPadding:{left:108,right:120,top:48,bottom:62}}));
}
async function inspect(){
 const sleep=ms=>new Promise(r=>setTimeout(r,ms));
 const wait=async(fn,why)=>{for(let i=0;i<160;i++){if(fn())return fn();await sleep(40)}throw Error(why+" / "+document.body.innerText.slice(0,450))};
 const button=t=>Array.from(document.querySelectorAll("button")).find(el=>el.textContent.trim()===t);
 const control=t=>document.querySelector('[aria-label="'+t+'"]');
 const set=(label,value)=>{
   const el=control(label);if(!el)throw Error("missing "+label);
   Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),"value").set.call(el,String(value));
   el.dispatchEvent(new Event(el.tagName==="SELECT"?"change":"input",{bubbles:true}));
 };
 const exportButton=()=>button("导出 PNG");
 await wait(()=>document.querySelector(".maplibregl-canvas"),"MapLibre did not mount");
 await wait(()=>button("分析图")&&!button("分析图").disabled,"No analysis control");
 button("分析图").click();
 await wait(()=>exportButton()&&!exportButton().disabled,"No renderable analysis");
 const canvas=()=>document.querySelector('canvas[aria-label="分析图预览"]');
 const check=msg=>{if(!document.body.innerText.includes(msg))throw Error("missing "+msg+" / "+document.body.innerText)};
 const send=async()=>{await wait(()=>exportButton()&&!exportButton().disabled,"export not ready");const before=window.qa.checks;exportButton().click();await wait(()=>window.qa.checks===before+1,"no ownership check");await sleep(200)};
 check("绿视率");check("未加载高程");if(!window.bundled)check("缺测 1");
 const attachFile=()=>{
   const picker=control("本地高程 GeoTIFF");
   if(!picker || picker.disabled)throw Error("no terrain control");
   // The API fixture contains the actual derivative; do not ship or duplicate the source GeoTIFF.
   const dt=new DataTransfer();dt.items.add(new File(["replay"],"relief.tif",{type:"image/tiff"}));
   picker.files=dt.files;picker.dispatchEvent(new Event("change",{bubbles:true}));
 };
 if(!canvas()||!canvas().width)throw Error("No preview");
 const sample=Array.from(document.querySelectorAll("summary")).find(el=>el.textContent.includes("高程帮助与教学样例"));
 if(!sample||sample.parentElement.open||document.body.innerText.includes("长春教学高程")||window.qa.opened)throw Error("sample must be available but never automatic");
 sample.click();await sleep(80);
 const teaching=sample.parentElement;
 if(!teaching.innerText.includes("Copernicus GLO-30 地表高程 DSM（325×289，93,925 像元）") ||
    !teaching.innerText.includes("仅覆盖长春示范区") ||
    !teaching.innerText.includes("非原始卫星 RGB 影像或真实建筑高度") ||
    !teaching.innerText.includes("城市、大致研究范围和需要哪类高程数据") ||
    !teaching.innerText.includes("已有高程 GeoTIFF，可直接导入"))throw Error("missing local or on-demand guidance");
 const contact=[...teaching.querySelectorAll("p")].find(el=>el.innerText==="其他地区？按研究范围联系作者");
 if(!contact || contact.closest("a,button") || contact.parentElement.querySelector("a,button,form"))throw Error("unexpected contact channel");
 const link=sample.parentElement.querySelector("a");
 if(!link.textContent.includes("370 KiB")||!sample.parentElement.textContent.includes("45948080b75c129fcc5a082cd09fed92f491ca3c8c2d88646bcea751ce0c1b2f"))throw Error("unverified sample");
 link.click();await sleep(50);
 if(window.qa.opened!=="https://github.com/Chain813/ultimate-design-gis-data/releases/download/edu-dem-changchun-v1/UltimateDESIGN-Changchun-Teaching-Elevation-v1.zip")throw Error("wrong download");
 sample.click();await sleep(50);
 const visible=el=>{const b=el.getBoundingClientRect();return b.width>30&&b.height>20&&b.top>=0&&b.bottom<=innerHeight+1&&b.left>=0&&b.right<=innerWidth+1};
 if(!visible(canvas())||!visible(exportButton()))throw Error("clipped preview or export");
 if(control("锁定宽高比").checked)control("锁定宽高比").click();
 if(window.bundled) {
   set("取景范围","boundary");await sleep(100);
   button("4K").click();await sleep(150);
   if(window.bundled.dem) {
     attachFile();await sleep(55);
     if(!exportButton().disabled)throw Error("export allowed before terrain decode");
     await wait(()=>exportButton()&&!exportButton().disabled,"relief blocked");
     check("地表模型");check("187 × 65");check("100%");
     button("导出图层").click();await sleep(80);
     check("建筑 3080");check("水系 5");check("轨道 78");check("道路 199");
     const pixels=()=>canvas().getContext("2d").getImageData(0,0,canvas().width,canvas().height).data;
     const difference=(a,b)=>{
       let altered=0,significant=0,max=0,sum=0;
       for(let i=0;i<a.length;i++){
          const delta=Math.abs(a[i]-b[i]);
          if(delta>0)altered++;
          if(delta>4)significant++;
          sum+=delta;
          if(delta>max)max=delta;
       }
       return {altered,significant,max,mean:sum/a.length};
     };
     const a=pixels();control("显示建筑").click();await sleep(180);
     const b=pixels(),off=difference(a,b);
     control("显示建筑").click();await sleep(180);
     const c=pixels(),on=difference(a,c);
     const state={off,on,checked:control("显示建筑").checked,contexts:window.qa.contexts,shades:window.qa.shades};
     console.warn("footprint readback "+JSON.stringify(state));
     if(off.significant<5000 || on.max>0)throw Error("footprint change "+JSON.stringify(state));
     for(const layer of ["道路","水系","轨道","研究红线","专题数据"]){
       control("显示"+layer).click();await sleep(150);
       const change=difference(a,pixels());
       console.warn(layer+" pixels "+change.significant);
       if(change.significant<200)throw Error(layer+" toggle changed too few pixels");
       if(layer==="专题数据"){
         check("项目底图");
         if(document.body.innerText.includes("图内有效"))throw Error("hidden theme still counted");
         await send();
       }
       control("显示"+layer).click();await sleep(150);
       if(difference(a,pixels()).max)throw Error(layer+" did not restore");
     }
     button("导出图层").click();await sleep(80);
   }
   check("图内有效 447");await send();
   set("分析指标","int_r800");await sleep(200);
   // Independent Web Mercator/Shapely: 381 streets in the full-width terrain frame; 366 without it.
   check("局部整合度");check(window.bundled.dem?"图内有效 379":"图内有效 364");check("缺测 2");await send();
   if(window.bundled.dem){
     if(window.qa.shades!==1||window.qa.contexts!==1)throw Error("current frame was fetched more than once");
     check("含现状未核实路段");
     button("导出图层").click();await sleep(80);
     control("显示晕渲").click();await sleep(100);check("晕渲已隐藏");
     control("显示晕渲").click();await wait(()=>!exportButton().disabled,"terrain did not recover");check("地表模型");
     button("移除晕渲").click();await sleep(80);check("未加载高程");
   }
   if(!control("显示图例")){ button("导出图层").click();await sleep(50); }
   control("显示图例").click();
   await sleep(60);set("宽度（像素）",4097);await sleep(60);set("高度（像素）",2161);await sleep(150);
   check("纯图输出");await wait(()=>exportButton()&&!exportButton().disabled,"context pending");await send();
   return {checks:window.qa.checks};
 }
 await sleep(60);set("宽度（像素）",960);await sleep(60);set("高度（像素）",540);await sleep(120);
 await send();
 button("导出图层").click();await sleep(50);
 const toggle=async k=>{control("显示"+k).click();await sleep(55)};
 for(const k of ["专题数据","建筑","水系","轨道","研究红线","道路"])await toggle(k);
 if(!exportButton().disabled)throw Error("legend-only export");
 await toggle("道路");await send();
 await toggle("专题数据");await toggle("研究红线");
 window.qa.mode="late-context";set("取景范围","boundary");await toggle("建筑");
 await wait(()=>document.body.innerText.includes("工程或底图范围已变化"),"accepted foreign context");
 if(!exportButton().disabled)throw Error("exporting late context");
 window.qa.mode="ok";await toggle("建筑");button("导出图层").click();await sleep(50);
 set("取景范围","view");await sleep(60);set("取景范围","boundary");await sleep(50);set("分析指标","choice_norm");await sleep(100);
 check("穿行度");check("200");
 attachFile();await wait(()=>document.body.innerText.includes("单波段高程"),"invalid terrain not reported");
 if(!exportButton().disabled)throw Error("export silently ignored invalid terrain");
 button("移除晕渲").click();await sleep(100);
 set("宽度（像素）",7680);await sleep(50);set("高度（像素）",4320);await sleep(140);
 await send();
 set("宽度（像素）",60000);await sleep(80);
 if(!exportButton().disabled)throw Error("oversize allowed");
 set("宽度（像素）",960);await sleep(50);set("高度（像素）",540);await sleep(50);
 set("分析指标","svf");await sleep(90);
 if(!exportButton().disabled)throw Error("all-null export allowed");
 set("分析指标","gvi");await sleep(100);
 window.qa.mode="stale";await send();check("变化");
 window.qa.mode="switch";await send();
 await wait(()=>!exportButton(),"panel remained after project change");
 return {checks:window.qa.checks};
}
async function main(){
 const {build}=await import(pathToFileURL(path.join(frontend,"node_modules/vite/dist/node/index.js")));
 const {default:tailwind}=await import(pathToFileURL(path.join(frontend,"node_modules/@tailwindcss/vite/dist/index.mjs")));
 const solve=process.env.UD_SYNTAX_SAMPLE && require("./syntax_result_map.cjs");
 const entry=path.join(frontend,"analysis-render.tsx").replaceAll("\\","/");
 const code='import React from "react";import {createRoot} from "react-dom/client";'+
   'import {SpatialMap3D} from "./src/components/SpatialMap3D";import {useStudioStore} from "./src/store/useStudioStore";'+
   (solve?'import {useSurveyWorkspace} from "./src/features/site/useSurveyWorkspace";import {SyntaxPanel} from "./src/features/diagnosis/SyntaxPanel";import maplibregl from "maplibre-gl";':'')+
   'import "./src/index.css";('+(solve?solve.fixture:fixture).toString()+')()';
 const {output}=await build({root:frontend,configFile:false,envFile:false,publicDir:false,logLevel:"error",cacheDir:path.join(scratch,"vite"),
   plugins:[tailwind(),{name:"test-analysis",resolveId:id=>id===entry?entry:null,load:id=>id===entry?code:null}],
   build:{write:false,minify:false,rollupOptions:{input:entry,output:{inlineDynamicImports:true}}}});
 const ses=session.fromPartition("analysis-offline");
 const requests=[],downloads=[];
 const served={};
 // MapLibre workers cannot see a renderer fetch stub. Intercept HTTPS in this
 // ephemeral session; no host, including project.invalid, is ever contacted.
 if(solve){
   const {tiles}=JSON.parse(fs.readFileSync(process.env.UD_SYNTAX_SAMPLE,"utf8"));
   ses.protocol.handle("https",req=>{
      const url=new URL(req.url);
      const key=url.pathname.split("/diagnosis/")[1], bytes=tiles[key];
      if(url.hostname!=="project.invalid"||!key?.startsWith("tiles/")){
        requests.push(url.origin+url.pathname);return new Response(null,{status:400});
      }
      if(bytes){
        const name=key.split("/")[1];
        served[name]=(served[name]||0)+1;
      }
      return new Response(Buffer.from(bytes??"","base64"),{headers:{
        "Access-Control-Allow-Origin":"*", "Content-Type":"application/vnd.mapbox-vector-tile"}});
   });
 }
 ses.webRequest.onBeforeRequest((r,cb)=>{const local=/^(data:|blob:)/.test(r.url)||(solve&&r.url.startsWith("https://project.invalid/"));if(!local)requests.push(r.url.split("?")[0]);cb({cancel:!local})});
 ses.on("will-download",(_ev,item)=>{
   const file=path.join(scratch,"sample-"+downloads.length+".png");item.setSavePath(file);
   if(!downloads.length)void view.capturePage().then(image=>fs.writeFileSync(path.join(scratch,"toolbar.png"),image.toPNG()));
   downloads.push(new Promise((resolve,reject)=>item.once("done",(_,state)=>state==="completed"?resolve(file):reject(Error(state)))));
 });
 const example=process.env.UD_SYNTAX_SAMPLE||process.env.UD_ANALYSIS_SAMPLE;
 const win=new BrowserWindow({width:example?1120:1380,height:example?720:850,frame:false,show:false,useContentSize:true,
    webPreferences:{session:ses,offscreen:true,backgroundThrottling:false}});
 const view=win.webContents;
 view.on("console-message",(_,level,msg)=>{if(level>=2)console.log("renderer:",msg.slice(0,350))});
 await win.loadURL("data:text/html;charset=utf-8,"+encodeURIComponent('<!doctype html><meta charset="utf-8"><div id="root" style="height:100vh"></div>'));
 await view.insertCSS(output.find(o=>o.fileName.endsWith(".css")).source);
 if(example) {
   const bundle=JSON.parse(fs.readFileSync(example,"utf8"));
   if(solve)await view.executeJavaScript('window.udDesktop={runtimeConfig:{apiBaseUrl:"https://project.invalid"}};void 0');
   if(process.env.UD_RELIEF_SAMPLE)bundle.dem=JSON.parse(fs.readFileSync(process.env.UD_RELIEF_SAMPLE,"utf8"));
   await view.executeJavaScript("window.bundled="+JSON.stringify(bundle)+";void 0");
 }
 await view.executeJavaScript(output.find(o=>o.type==="chunk").code+"\n;void 0");
 console.log("analysis QA:",scratch);
 if(solve){
   await solve.inspect(view,scratch,served);
   assert.deepEqual(requests,[]);
   console.log("MAIN MAP OFFLINE PASS",scratch);
   win.destroy();
   return;
 }
 const result=await view.executeJavaScript("("+inspect.toString()+")()",true);
 const withDem=example&&!!process.env.UD_RELIEF_SAMPLE;
 assert.equal(result.checks,example?(withDem?4:3):5);
 assert.deepEqual(requests,[]);
 assert.equal(downloads.length,example?(withDem?4:3):3);
 const files=await Promise.all(downloads);
 const sizes=files.map(file=>{
    const image=nativeImage.createFromPath(file);
    assert.ok(!image.isEmpty());return image.getSize();
 });
 assert.deepEqual(sizes,example?[...Array(withDem?3:2).fill({width:3840,height:2160}),{width:4097,height:2161}]:
   [{width:960,height:540},{width:960,height:540},{width:7680,height:4320}]);
 if(!example){
   // Center of the 25% point and the zero-valued Choice segment, in BGRA.
   const pixel=(f,x,y)=>[...nativeImage.createFromPath(f).crop({x,y,width:1,height:1}).toBitmap()];
   assert.deepEqual(pixel(files[0],480,240),[110,149,75,255]);
   assert.notDeepEqual(pixel(files[1],480,240),pixel(files[0],480,240));
   assert.deepEqual(pixel(files[2],3840,1922),[139,157,67,255]);
 }
 console.log("OFFLINE PASS",JSON.stringify({result,sizes,files}));
 win.destroy();
}
app.on("window-all-closed",()=>{});
setTimeout(()=>app.exit(1),95000);
app.whenReady().then(main).then(()=>app.exit(0)).catch(e=>{console.error(e);app.exit(1)});
