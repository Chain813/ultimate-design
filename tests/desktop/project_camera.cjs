// node --test tests/desktop/project_camera.cjs
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path");
const root = path.resolve(__dirname,"../../desktop/frontend");
const dep = name => require(path.join(root, "node_modules", name));
const ts = dep("typescript");
function load(file, deps={}) {
  const code = fs.readFileSync(path.join(root,"src",file+".ts"),"utf8");
  const js = ts.transpileModule(code,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}});
  const out = {};
  new Function("exports","require",js.outputText)(out,key=>{assert.ok(key in deps);return deps[key]});
  return out;
}
const vp = {project_id:"a", fit_source:"boundary", fit_revision:"rev1", fit_bbox:[-1,-2,1,2]};
test("Project refresh never auto-selects a plot or accepts a stale viewport",async()=>{
  let release;
  const pending = new Promise(r=>{release=r});
  let result = pending;
  const apiGet = async url => url.endsWith("fused-plots") ? result : {};
  const {useStudioStore:s} = load("store/useStudioStore",{
    zustand:dep("zustand"),"./studioRegistry":{},"../services/apiClient":{apiGet}
  });
  s.setState({activeProjectId:"a"});
  const initial=s.getState().refreshFusedPlots();
  const packet={active_project_id:"a",viewport:vp,plots:[{plot_id:"first"}]};
  result=packet;
  const fresh=s.getState().refreshFusedPlots(true);
  release({...packet,viewport:{...vp,fit_revision:"old"}});
  await Promise.all([initial,fresh]);
  assert.equal(s.getState().selectedPlotId,null);
  assert.equal(s.getState().lockedTargetPlot,null);
  assert.equal(s.getState().projectViewport.fit_revision,"rev1");
  const plot = {plot_id:"kept", name:"Existing lock"};
  const locked = {...plot, project_id:"a"};
  for(const invalid of [
    {...packet,plots:[plot],target_plot:plot},
    {...packet,plots:[plot],target_plot:{...locked,project_id:"b"}},
    {...packet,target_plot:locked},
    {...packet,plots:[plot],locked_plot_id:"kept"},
  ]){
    result=invalid;
    await s.getState().refreshFusedPlots();
    assert.equal(s.getState().lockedTargetPlot,null);
    assert.equal(s.getState().selectedPlotId,null);
  }
  result={...packet,plots:[...packet.plots,plot],target_plot:locked};
  await s.getState().refreshFusedPlots();
  assert.deepEqual(s.getState().lockedTargetPlot,locked);
  assert.equal(s.getState().selectedPlotId,null);
  for(const bad of [{project_id:"b"},{},null]) {
    result={...packet,viewport:bad};
    await s.getState().refreshFusedPlots();
    assert.deepEqual(s.getState().projectViewport,vp);
  }
});

test("Reopen only the current boundary, or locate the real layers",async()=>{
  const {projectFrame,locate,remember,boundaryUpload} = load("utils/projectCamera");
  const saved=new Map();
  global.localStorage={getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)};
  const map={stop(){},fitBounds:b=>b,jumpTo:c=>c,getPitch:()=>0,getZoom:()=>12,
    getCenter:()=>({wrap:()=>({toArray:()=>[0,1]})}),getBearing:()=>0,getMinZoom:()=>0,getMaxZoom:()=>22,
    getMaxPitch:()=>60,getPadding:()=>({top:64,bottom:72,left:180,right:320}),
    getContainer:()=>({clientWidth:1300,clientHeight:720})};
  const frame=projectFrame("a",vp);
  assert.equal(projectFrame("b",vp),null);
  assert.equal(projectFrame("a",{...vp,fit_bbox:[1,1,0,0]}),null);
  remember(map,frame);
  assert.equal(locate(map,frame,true,52).pitch,0);
  assert.deepEqual(locate(map,frame,false,52),vp.fit_bbox);
  for(const alt of [{id:"b"},{token:"new"}]) assert.deepEqual(locate(map,{...frame,...alt},true,52),vp.fit_bbox);
  assert.equal(locate(map,{...frame,bounds:null},true,52).zoom,1);
  assert.deepEqual(locate(map,{...frame,bounds:[4,0,4,0]},false,52).center,[4,0]);
  const pts=[[0,0],[1,0],[1,1]], form=boundaryUpload("a",pts);
  assert.equal(form.get("layer_type"),"boundary");
  assert.deepEqual(JSON.parse(await form.get("file").text()).coordinates,[[...pts,pts[0]]]);
  assert.throws(()=>boundaryUpload("a",[pts[0],pts[0],pts[2]]));
});
