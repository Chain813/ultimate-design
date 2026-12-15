// Loaded by analysis_map_layout.cjs when UD_SYNTAX_SAMPLE points at the local
// test_analysis_map.py response bundle. The solver, summary, fused plot and MVT
// payloads are real. Negative cases change only receipt / ordering / project.
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
function fixture(){
  Object.defineProperty(navigator,"onLine",{value:false});
  const {layers,solved,receipt,tiles}=window.bundled;
  const id=layers.active_project_id;
  const qa=window.qa={mode:"ok",runs:0,tiles:0,types:{},writes:0};
  // Read the real camera at each checkpoint without changing it.
  const getContainer=maplibregl.Map.prototype.getContainer;
  maplibregl.Map.prototype.getContainer=function(){
    qa.camera=()=>[...this.getCenter().toArray(),this.getZoom(),this.getPitch(),this.getBearing()];
    return getContainer.call(this);
  };
  const names=["boundary","plots","buildings","syntax","landuse","roads","rails","water","gvi","poi","traffic"];
  const styles={project_id:id,revision:5,
    layers:names.map((name,order)=>({id:name,order,color:name==="syntax"?"#999999":null,
       visible:["boundary","buildings","roads","water","rails"].includes(name),opacity:1})),
    sources:Object.fromEntries(names.map(name=>[name,{source_key:name,status:"loaded",record_count:null}]))};
  window.fetch=async (input,opts)=>{
    const url=new URL(input.url||String(input),"https://project.invalid");
    const p=url.pathname,reply=data=>Response.json(data);
    if(p.endsWith("/project-layers")){
      if(opts?.method==="POST")qa.writes++;
      return reply(styles);
    }
    if(p.endsWith(".pbf")){
      const t=p.split("/diagnosis/")[1],bytes=tiles[t];
      if(bytes){
        qa.tiles++;qa.types[t.split("/")[1]]=true;
      }
      return new Response(bytes?Uint8Array.from(atob(bytes),s=>s.charCodeAt(0)):new Uint8Array());
    }
    if(p.endsWith("/spatial-syntax/run")){
      if(JSON.parse(opts.body).project_id!==id)throw Error("unbound solver");
      qa.runs++;
      if(qa.mode==="error")return Response.json({detail:"计算失败"},{status:422});
      if(qa.mode==="empty")return reply({...solved,geojson:{type:"FeatureCollection",features:[]},summary:{...solved.summary,total_segments:0}});
      if(qa.mode==="late"){
        useStudioStore.setState({activeProjectId:"other",mvtRevision:20,projectViewport:null});
        await new Promise(r=>setTimeout(r,60));
      }
      return reply(solved);
    }
    if(p.endsWith("/spatial-syntax/summary"))
      return reply(qa.mode==="stale"?{...receipt,summary:{...receipt.summary,diagnosis_stamp:"wrong"}}:receipt);
    if(p.endsWith("/fused-plots"))return reply(layers);
    return reply({});
  };
  useStudioStore.setState({activeProjectId:id,activeStudio:"diagnosis",activeInspectorTab:"syntax",
    mvtRevision:1,projectViewport:{...layers.viewport,project_version:1},loading:false});
  const root=createRoot(document.getElementById("root"));
  const el=React.createElement;
  function App(){
    const model=useSurveyWorkspace("diagnosis");
    return el(React.Fragment,null,
      el(SpatialMap3D,{stageHud:true,initialPitch:0,viewportPadding:{left:0,right:325,top:20,bottom:70}}),
      el("aside",{style:{position:"absolute",right:0,top:0,bottom:0,width:325,background:"white",overflow:"auto"}},
        el(SyntaxPanel,{model})));
  }
  root.render(el(App));
}
async function inspect(view,scratch,served){
  const js=code=>view.executeJavaScript(code,true);
  const wait=async(expr)=>{
    for(let i=0;i<140;i++){
      if(await js(expr))return;
      await new Promise(r=>setTimeout(r,100));
    }
    throw Error(expr+" "+await js("document.body.innerText.slice(0,650)"));
  };
  await js(`window.button=t=>Array.from(document.querySelectorAll("button")).find(e=>e.textContent.trim()===t);
   window.metric=()=>document.querySelector('[aria-label="句法着色指标"]');void 0`);
  const click=async name=>{
    await wait(`window.button("${name}") && !window.button("${name}").disabled`);
    await js(`window.button("${name}").click()`);
  };
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const capture=async(label,shown)=>{
    await sleep(900);
    const image=await view.capturePage();
    fs.writeFileSync(path.join(scratch,label+".png"),image.toPNG());
    const {width:w,height:h}=image.getSize();
    const [W,H]=await js("[innerWidth,innerHeight]");
    const data=image.toBitmap(),counts={};
    for(const color of ["436fa4","438aa7","439d8b","d69943","bb4940"])counts[parseInt(color,16)]=0;
    // Evaluate the central map only, excluding the legend, inspector and toolbars.
    for(let y=Math.ceil(h*55/H);y<h*(H-160)/H;y++)for(let x=0;x<w*(W-340)/W;x++){
      const i=(x+w*y)*4;
      const rgb=data[i]+256*data[i+1]+65536*data[i+2];
      if(rgb in counts)counts[rgb]++;
    }
    console.log(label,await js("window.qa.camera()"),counts);
    if(shown)assert.ok(Object.values(counts).every(v=>v>100),label+": missing actual road colors");
    else assert.ok(Object.values(counts).every(v=>v===0),label+": stale road colors");
  };
  const run=async mode=>{
    await js("window.qa.mode="+JSON.stringify(mode));
    await click("运行多半径空间句法计算");
    await wait('!!window.button("运行多半径空间句法计算")');
  };
  await wait("!!window.qa.camera && window.qa.camera()[2]>9 && !!window.button('分析图') && !window.button('分析图').disabled");
  await sleep(800);
  const original=await js("window.qa.camera()");
  console.log("loaded tiles",served,await js("[window.qa.tiles,window.qa.types]"));
  await capture("before",false);
  await run("ok");
  await wait('window.metric()?.value==="int_r400"');
  await capture("plan",true);
  assert.deepEqual(await js("window.qa.camera()"),original);
  await click("2D 平面");
  await wait("window.qa.camera()[3]>=53");
  await capture("oblique",true);
  const oblique=await js("window.qa.camera()");
  await click("隐藏本次句法");await capture("hidden",false);
  await click("显示本次句法");
  await js('window.metric().value="int_r800";window.metric().dispatchEvent(new Event("change",{bubbles:true}))');
  await run("ok");
  await wait('window.metric()?.value==="int_r800"');
  await capture("retained",true);
  assert.deepEqual(await js("window.qa.camera()"),oblique);
  for(const mode of ["error","empty","stale","late"]){
    await run(mode);
    await wait("!window.metric()");
    await capture(mode,false);
  }
  const info=await js("({runs:window.qa.runs,tiles:window.qa.tiles,types:window.qa.types,writes:window.qa.writes})");
  console.log("solver map checks",info);
  assert.equal(info.runs,6);assert.equal(info.writes,0);
  console.log("served",served);assert.ok((served.roads||info.types.roads)&&(served.buildings||info.types.buildings));
}
module.exports={fixture,inspect};
