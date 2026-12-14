// node --test tests/desktop/dashboard_honesty.cjs
// Render the actual component with React; chart adapters only capture ECharts options.
const {test}=require("node:test"), assert=require("node:assert/strict");
const fs=require("node:fs"), path=require("node:path");
const frontend=path.resolve(__dirname,"../../desktop/frontend");
const dep=id=>require(path.join(frontend,"node_modules",id));
const React=dep("react"), ts=dep("typescript"), {createRoot}=dep("react-dom/client");
const doc={nodeType:9,addEventListener(){},documentElement:{nodeName:"HTML"}};
global.document=doc;
global.window=Object.assign(new EventTarget(),{document:doc,HTMLIFrameElement:class {},setInterval,clearInterval});
global.cancelAnimationFrame=()=>{};
global.IS_REACT_ACT_ENVIRONMENT=true;
const act=cb=>React.act(async()=>{await cb()});
function load(file,imports={}){
  const src=fs.readFileSync(path.join(frontend,"src",file),"utf8");
  const js=ts.transpileModule(src,{fileName:file,compilerOptions:{target:ts.ScriptTarget.ES2022,
    module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
  const out={};
  Function("require","exports",js)(id=>{assert.ok(id in imports,id);return imports[id]},out);
  return out;
}
function content(node){
  if(Array.isArray(node))return node.map(content).join("");
  if(node?.props){
    const ref=node.props.ref;
    if(ref&&typeof ref==="object"&&!ref.current)ref.current={};
    return content(node.props.children);
  }
  return typeof node==="number"||typeof node==="string"?String(node):"";
}
const row=(i,extras={})=>({plot_id:i,name:"QA"+i,area_m2:11000,far:.7305,bcr:.2435,
  gvi_mean:null,svf_mean:null,syntax_int_mean:1.25,nlp_sentiment_mean:.65,
  hist_bldg_count:0,poi_density:.91,missing_layers:["gvi"],mpi_score:null,...extras});
const packet=(project,rows,extra={})=>({status:"ok",active_project_id:project,site_name:"Site "+project,
  building_count:2,gvi_count:0,fused_plots:rows,...extra});
async function fixture(t){
  const state={activeProjectId:"a",projects:[],selectedPlotId:0,mvtRevision:1,fusedPlots:[],
    setSelectedPlotId:id=>{state.selectedPlotId=id}};
  const useStudioStore=Object.assign(()=>state,{getState:()=>state});
  const charts=[],requests=[];
  const {DatavPopoutView:View}=load("views/DatavPopoutView.tsx",{
    react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":{},
    "../store/useStudioStore":{useStudioStore},"../components/SpatialMap3D":{},
    "../utils/metrics":load("utils/metrics.ts"),
    "../services/apiClient":{apiGet:url=>new Promise(resolve=>requests.push({url,resolve}))},
    echarts:{graphic:{LinearGradient:class{}},init(){
      const chart={on(_,cb){this.click=cb},isDisposed(){return false},dispose(){this.dead=true},
        clear(){this.value=null},setOption(v){this.value=v}};
      charts.push(chart);return chart;
    }}
  });
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  const ctx={state,requests,frames:[],option:i=>charts.filter(c=>!c.dead)[i]?.value};
  function Probe(){ctx.text=content(View({embedded:true}));ctx.frames.push(ctx.text);return null}
  ctx.render=()=>act(()=>root.render(React.createElement(Probe)));
  ctx.send=(data,index=requests.length-1)=>act(()=>requests[index].resolve(data));
  t.after(()=>act(()=>root.unmount()));
  return ctx;
}
for(const useStore of [false,true]){
  test("Missing, observed zero and empty data are distinct, store="+useStore, async t=>{
    const c=await fixture(t),s=c.state;
    const setRows=async(rows,extra)=>{
      if(useStore){s.fusedPlots=rows;s.projectViewport={project_id:"a"};}
      s.mvtRevision++;
      await c.render();await c.send(packet("a",rows,extra));
    };
    await setRows([row(0),row(1)]);
    assert.match(c.text,/街景平均绿视率暂无/);
    assert.match(c.text,/天空平均开阔度暂无/);
    assert.match(c.text,/句法整合度暂无/);
    assert.doesNotMatch(c.text,/已就绪|实时闭环|运行中|0\.0%|84\.5|86\.0|1\.25/);
    assert.ok(!c.option(1));assert.ok(!c.option(2));assert.ok(!c.option(3));
    const measured=[row(0,{gvi_mean:0,svf_mean:0,missing_layers:[]}),
      row(1,{gvi_mean:30,svf_mean:40,missing_layers:[]})];
    await setRows(measured,{gvi_count:2});
    assert.match(c.text,/街景平均绿视率15\.0%/);
    assert.match(c.text,/天空平均开阔度20\.0%/);
    assert.match(c.text,/街景绿视率 GVI0\.0%/);
    assert.match(c.text,/天空开阔度 SVF0\.0%/);
    assert.match(c.text,/平均建筑密度24\.4%/);
    assert.deepEqual(c.option(3).series.map(s=>s.data),[[0,30],[0,40]]);
    await setRows([],{building_count:0});
    assert.doesNotMatch(c.text,/0\.0%|已就绪|地块01|实时闭环/);
    assert.ok([0,1,2,3].every(i=>!c.option(i)));
    assert.equal(c.requests.length,3);
    assert.ok(c.requests.every(r=>r.url==="/api/v1/diagnosis/datav/payload"));
  });
}
test("Legacy averages, first-ranked fallback, unowned store and HUD are not evidence",async t=>{
  const c=await fixture(t),s=c.state;
  s.fusedPlots=[row(0,{name:"WRONG",gvi_mean:99,svf_mean:88,missing_layers:[]})];
  s.enginesHud={active_project_id:"other",rag_rules_count:3210,total_roads:3001};
  s.lockedTargetPlot={project_id:"other",plot_id:0,name:"OLD-LOCK",mpi_score:91.1};
  await c.render();
  assert.doesNotMatch(c.text,/WRONG|OLD-LOCK|3210|3001/);
  s.projectViewport={project_id:"other"};await c.render();
  await c.send(packet("a",[row(0,{missing_layers:undefined,gvi_mean:15.5,svf_mean:36,mpi_score:78})],
    {gvi_count:2,kpis:{avg_gvi:15.5,avg_svf:36},mpi_ranking:[{name:"QA0",plot_id:0,mpi_score:77.7}]}));
  assert.doesNotMatch(c.text,/WRONG|OLD-LOCK|15\.5%|36\.0%|77\.7|78\.0|3210|3001/);
  assert.ok(!c.option(1));assert.ok(!c.option(2));assert.ok(!c.option(3));
});
test("Fresh ranked 0 and per-dimension samples survive; stale ranking and missing sample become gaps",async t=>{
  const c=await fixture(t);
  const names=["土地开发潜力","建筑更新迫切度","商业业态活力","绿视与微气候","交通可达性","公众舆情期望"];
  const rows=[0,1].map(i=>row(i,{gvi_samples:1,svf_samples:1,syntax_samples:1,traffic_samples:1,
    gvi_mean:i ? .8 : 0,svf_mean:21,syntax_int_mean:0,missing_layers:[]}));
  const scores=rows.map((r,i)=>({...r,project_id:"a",diagnosis_stamp:"100:2",mpi_score:i*65,
    radar:Object.fromEntries(names.map((key,j)=>[key,10*i+j]))}));
  rows.push(row(2,{missing_layers:[],missing_metrics:["svf"],gvi_mean:.4,svf_mean:55,gvi_samples:1,svf_samples:0}));
  scores.push({...rows[2],project_id:"a",diagnosis_stamp:"100:2",mpi_score:99.9});
  const extra={project_id:"a",project_version:2,diagnosis_stamp:"100:2",gvi_count:3,mpi_ranking:scores};
  await c.render();await c.send(packet("a",rows,extra));
  assert.match(c.text,/MPI 综合指数0\.0/);
  assert.match(c.text,/街景平均绿视率0\.4%/);
  assert.match(c.text,/天空平均开阔度21\.0%/);
  assert.match(c.text,/句法整合度0\.00/);
  assert.deepEqual(c.option(1).series[0].data.map(d=>d.value),[0,65]);
  assert.deepEqual(c.option(2).series[0].data.map(d=>d.value),[[0,1,2,3,4,5],[5,6,7,8,9,10]]);
  assert.ok(c.option(3).series[1].data.includes(null));
  c.state.mvtRevision++;await c.render();
  await c.send(packet("a",rows,{...extra,diagnosis_stamp:"101:2"}));
  assert.ok(!c.option(1));assert.ok(!c.option(2));
});
test("Late old data, footprints and charts never appear in a different project",async t=>{
  const c=await fixture(t);
  await c.render();
  c.state.activeProjectId="b";c.state.mvtRevision++;await c.render();
  await c.send(packet("b",[],{building_count:1234}));
  await c.send(packet("a",[row(0,{name:"oldXY"})],{building_count:9876}),0);
  assert.match(c.text,/1,234|1234/);
  assert.ok(c.frames.every(text=>!/oldXY|9,876|9876/.test(text)));
  c.frames.length=0;
  c.state.activeProjectId="c";c.state.mvtRevision++;await c.render();
  await c.send(packet("b",[],{building_count:1234}));
  assert.ok(c.frames.every(text=>!/1,234|1234|Site b/.test(text)));
  assert.ok([0,1,2,3].every(i=>!c.option(i)));
});
test("A stale same-project receipt cannot replace measured zeros, counts or real map classes",async t=>{
  const c=await fixture(t);
  const s=c.state;
  s.projectViewport={project_id:"a"};s.fusedPlots=[row(0,{gvi_mean:0,svf_mean:0,missing_layers:[]})];
  await c.render();
  s.mvtRevision++;await c.render();
  const raw=row(0,{gvi_mean:15,svf_mean:20,missing_layers:undefined});
  await c.send(packet("a",[raw],{gvi_count:2,landuse_chart:[{name:"office",value:3}],
    spatial_syntax:{total_segments:2,mean_int_rn:0}}));
  await c.send(packet("a",[row(1,{name:"stale"})],{building_count:6789}),0);
  assert.doesNotMatch(c.text,/stale|6789|6,789|15\.0%|20\.0%/);
  assert.match(c.text,/街景平均绿视率0\.0%/);
  assert.match(c.text,/路网全局整合度0\.000/);
  assert.deepEqual(c.option(0).series[0].data.map(x=>x.value),[3]);
  assert.deepEqual(c.option(3).series.map(x=>x.data),[[0],[0]]);
  s.mvtRevision++;await c.render();await c.send(packet("a",[]));
  assert.ok(!c.option(0));assert.ok(!c.option(3));assert.doesNotMatch(c.text,/正在查看：QA0/);
});
