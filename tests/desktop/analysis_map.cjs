"use strict";
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs'), path=require('node:path');
const root=path.resolve(__dirname,'../../desktop/frontend');
const ts=require(path.join(root,'node_modules/typescript'));
const source=file=>fs.readFileSync(path.join(root,'src',file),'utf8');
function compile(src,args={},end='exports'){
  const {outputText}=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}});
  return Function('exports',...Object.keys(args),outputText+'\nreturn '+end)({},...Object.values(args));
}
const feature=path.join(root,'src/features/analysis/analysisScene.ts');
const a=fs.existsSync(feature)?compile(fs.readFileSync(feature,'utf8')):{};
const line={type:"LineString",coordinates:[[-1,5],[11,5]]};
const border={type:'Polygon',coordinates:[[[0,0],[10,0],[10,10],[0,10],[0,0]]]};
const camera={width:200,height:100,project:([x,y])=>[x*20,100-y*10]};
const data={project_id:'p',project_version:3,diagnosis_stamp:'8:3',boundary:[border],roads:[line],
  syntax:{scope_mode:'boundary',buffer_m:100,total_segments:1},
  segments:[{id:8,geometry:line,int_r400:1,int_r800:.6,int_rn:0,choice_norm:0,connectivity:0}],
  points:[0,.5,1,12,25,100,null,-1,101].map((gvi,i)=>({id:i,gvi,position:[i+1,5],svf:null})),
  unlocated_points:0,unlocated_segments:0};
const frame=(metric,extent="view",width=1000,height=500)=>a.makeScene(data,metric,extent,camera,{width,height});

test("canonical 3D prism values preserve zero and sub-percent samples; no invented scores",()=>{
 const map=source("components/SpatialMap3D.tsx");
 const src=map.slice(map.indexOf('if (visibleLayers.gvi && binaryCache.gvi)'),map.indexOf('// 4. Zero-Copy Binary POI'));
 const layers=[];
 compile(src,{layers,visibleLayers:{gvi:true},binaryCache:{gvi:true},styles:{},
   GeoJsonLayer:class{constructor(p){this.props=p}},buildBinaryPoints:()=>[0,.5,1,25,100,NaN,-1,101].map(value=>({position:[100,30],value}))});
 const props=layers[0].props;
 assert.deepEqual(props.data.features.map(f=>f.properties.gviNorm),[0,.005,.01,.25,1]);
 assert.equal(props.getElevation(props.data.features[0]),0);
 assert.deepEqual(props.getFillColor(props.data.features[1]),[245,158,11,210]);
});
test('measurements and meaningful zeros',()=>{
 assert.equal(typeof a.valueFor,'function');
 for(const x of [0,.5,1,100])assert.equal(a.valueFor("gvi",x),x);
 for(const x of [null,"",false,-1,101,NaN,Infinity])assert.equal(a.valueFor("gvi",x),null);
 assert.equal(a.valueFor("int_rn",0),null);
 assert.equal(a.valueFor("choice_norm",0),0);
 assert.equal(a.valueFor("connectivity",0),0);
 assert.equal(a.valueFor("choice_norm",1.1),null);
});
test('point legend, counts and hit-testing are based on observed values and current lens',()=>{
 assert.equal(typeof a.makeScene,'function');
 const s=frame('gvi');assert.equal(s.valid,6);assert.equal(s.missing,3);
 assert.equal(s.marks[0].paths[0][0][0],100);
 assert.equal(s.marks[0].paths[0][0][1],250);
 assert.equal(a.nearest(s,[200,250],6).value,.5);assert.equal(a.nearest(s,[700,250],6).value,null);
 assert.equal(a.nearest(s,[0,0],1),null);
 assert.equal(s.legend.reduce((n,b)=>n+b.count,0),6);
 for(const mark of s.marks.filter(m=>m.value!=null))assert.equal(mark.color,s.legend.find(b=>mark.value<=b.max).color);
 const square=frame("gvi","view",500,500);
 assert.equal(square.marks.length,5);assert.equal(square.marks[0].paths[0][0][0],50);
 assert.deepEqual(square.legend.map(x=>x.max),s.legend.map(x=>x.max));
 const north=frame('gvi','boundary',1000,500);
 assert.ok(north.boundary[0].every(([x,y])=>x>0&&x<1000&&y>0&&y<500));
 assert.equal(north.valid,6);
 assert.equal(frame('svf').valid,0);
});
test('crossing lines survive clipping, even if both ends are outside the viewport',()=>{
 assert.equal(typeof a.makeScene,'function');
 const s=frame("choice_norm");assert.equal(s.valid,1);assert.equal(s.legend.length,1);
 assert.equal(a.nearest(s,[500,250],5).value,0);
 assert.equal(frame("int_rn").missing,1);
 assert.equal(frame("int_r400").marks[0].value,1);assert.equal(frame("int_r800").marks[0].value,.6);
 const far={...data,segments:[{...data.segments[0],geometry:{type:'MultiLineString',coordinates:[[[-1,1],[1,-5]],[[12,8],[12,6]]]}}]};
 assert.equal(a.makeScene(far,'choice_norm','view',camera,{width:1000,height:500}).marks.length,0);
});
test('resource budget, non-rounded pixel dimensions, locks and ownership',()=>{
 assert.equal(typeof a.sizeProblem,'function');
 assert.equal(a.sizeProblem({width:3840,height:2160},4),"");
 assert.equal(a.sizeProblem({width:7680,height:4320},8),"");
 assert.ok(a.sizeProblem({width:7680,height:4320},1));
 for(const width of [0,-1,1,1.5,Infinity,NaN,99999])assert.ok(a.sizeProblem({width,height:1000},8));
 assert.deepEqual(a.editSize({width:1600,height:900},'width',960,16/9),{width:960,height:540});
 assert.deepEqual(a.editSize({width:1600,height:900},'height',1080,null),{width:1600,height:1080});
 assert.ok(a.sameOwner(data,{...data}));for(const key of ["project_id","project_version","diagnosis_stamp"])assert.ok(!a.sameOwner(data,{...data,[key]:"other"}));
});
test('late syntax response cannot publish after switching the project or revision',async()=>{
 const workspace=source("features/site/useSurveyWorkspace.tsx");
 for(const mode of ["project","revision","wrong-receipt"]){
  const live={activeProjectId:'p',mvtRevision:4},published=[];
  let finish;
  const fn=compile(workspace.slice(workspace.indexOf("const handleRunSpatialSyntax"),workspace.indexOf("// An effect owns one debounced")),{
    useCallback:f=>f,activeProjectId:'p',mvtRevision:4,syntaxScopeMode:'full',syntaxBufferM:0,
    syntaxScopePolygon:null,syntaxIncludeOsm:false,syntaxIncludeFootpaths:true,osmContextMeta:null,
    setRunningSyntax:()=>{},setSyntaxToast:s=>s&&published.push(s),setSyntaxError:()=>{},
    useStudioStore:{getState:()=>live,setState:s=>{Object.assign(live,s);if(s.syntaxRun?.result)published.push(s)}},
    apiPost:()=>new Promise(r=>{finish=r}),bumpMvtRevision:()=>published.push('revision'),refreshFusedPlots:async()=>{}
  },'handleRunSpatialSyntax');
  const job=fn(); if(mode==="project")live.activeProjectId="b"; if(mode==="revision")live.mvtRevision++;
  finish({summary:{project_id:mode==="wrong-receipt"?"b":"p",project_version:2,total_segments:4},project_version:2});
  await job;assert.deepEqual(published,[],mode);
 }
});
test('empty syntax refreshes live project version before reporting no streets',async()=>{
 const workspace=source("features/site/useSurveyWorkspace.tsx");
 const previous={project_id:"portland",project_version:3,fit_revision:"abc"};
 const live={activeProjectId:"portland",mvtRevision:4,projectViewport:previous};
 const summary={project_id:"portland",project_version:4,total_segments:0,diagnosis_stamp:"0:4"};
 let error="",fresh=false;
 const fn=compile(workspace.slice(workspace.indexOf("const handleRunSpatialSyntax"),workspace.indexOf("// An effect owns one debounced")),{
  useCallback:f=>f,activeProjectId:"portland",mvtRevision:4,syntaxScopeMode:"full",syntaxBufferM:0,
  syntaxScopePolygon:null,syntaxIncludeOsm:false,syntaxIncludeFootpaths:true,osmContextMeta:null,
  setRunningSyntax:()=>{},setSyntaxToast:()=>{},setSyntaxError:v=>{error=v;},
  useStudioStore:{getState:()=>live,setState:s=>Object.assign(live,s)},
  apiPost:async()=>({status:"ok",summary,project_version:4,geojson:{type:"FeatureCollection",features:[]}}),
  bumpMvtRevision:()=>{live.mvtRevision++;live.syntaxRun=undefined;},
  refreshFusedPlots:async(force)=>{fresh=force;live.projectViewport={...previous,project_version:4};}
 },"handleRunSpatialSyntax");
 await fn();
 assert.equal(fresh,true);
 assert.equal(live.projectViewport.project_version,4);
 assert.equal(live.projectViewport.fit_revision,"abc");
 assert.ok(error);
 assert.equal(live.spatialSyntaxSummary,null);
 assert.equal(live.syntaxRun?.result,undefined);
});
test('boundary extent frames the redline and keeps the surrounding streets and observations',()=>{
 const outside={type:"LineString",coordinates:[[-2,2],[-2,8]]};
 const neighborhood={...data,roads:[outside],segments:[{...data.segments[0],geometry:outside}],
   points:[{id:1,position:[-2,5],gvi:0,svf:null},{id:2,position:[-100,5],gvi:90,svf:null}]};
 const scene=a.makeScene(neighborhood,"gvi","boundary",camera,{width:1000,height:500});
 const left=scene.boundary[0][0][0];
 assert.equal(scene.valid,1);
 assert.equal(scene.marks[0].value,0);
 assert.ok(scene.marks[0].paths[0][0][0]>0 && scene.marks[0].paths[0][0][0]<left);
 assert.equal(scene.roads.length,1);
 assert.ok(scene.roads[0].every(([x])=>x>0&&x<left));
 const linework=a.makeScene(neighborhood,"int_r800","boundary",camera,{width:1000,height:500});
 assert.equal(linework.valid,1);assert.equal(linework.marks[0].value,.6);
});
test("the same redraw distinguishes study outlines from hot roads and labels relative classes",()=>{
 const renderer=compile(source("features/analysis/drawMap.ts"),{require:()=>a});
 const strokes=[],texts=[];
 const ctx=new Proxy({
   stroke(){if(this.dash?.length)strokes.push([this.strokeStyle,this.lineWidth]);},
   setLineDash(value){this.dash=value;},
   fillText(label){texts.push(label);}
 },{get:(target,name)=>target[name]??(()=>{})});
 const canvas={width:1000,height:500,getContext:()=>ctx};
 renderer.drawMap(canvas,frame("int_r800","boundary"),true);
 assert.ok(texts.includes("研究红线"));assert.ok(texts.some(label=>label.includes("全样本分位")));
 assert.equal(strokes[0][0],"#ffffff");
 assert.ok(strokes[0][1]>strokes[1][1]);assert.equal(strokes[1][0],"#79154f");
 texts.length=0;renderer.drawMap(canvas,frame("gvi","boundary"),true);
 assert.ok(texts.some(label=>label.includes("不代表达标")));
 texts.length=0;renderer.drawMap(canvas,frame("gvi","boundary"),false);
 assert.deepEqual(texts,[]);
});
test("plan frame has a truthful north-up scale; tilted or rotated views do not",()=>{
 const study=frame("gvi","boundary",1000,500);
 assert.ok(study.bounds && study.bounds[0]<0 && study.bounds[1]<0 && study.bounds[2]>10 && study.bounds[3]>10);
 const site={...data,boundary:[{type:"Polygon",coordinates:[[[125.332143,43.891999],[125.351067,43.891999],
 [125.351067,43.908269],[125.332143,43.908269],[125.332143,43.891999]]]}]};
 const scene=a.makeScene(site,"gvi","boundary",camera,{width:3840,height:2160});
 const known=[125.31930377547667,43.89109498074895,125.36390622452333,43.90917275852568];
 scene.bounds.forEach((x,i)=>assert.ok(Math.abs(x-known[i])<1e-10));
 for (const [pitch,bearing] of [[0,0],[45,0],[0,12]]) {
   const lens=a.currentLens({getContainer:()=>({clientWidth:200,clientHeight:100}),getPadding:()=>({}),
     getPitch:()=>pitch,getBearing:()=>bearing,project:([x,y])=>({x:x*20,y:100-y*10}),
     unproject:([x,y])=>({lng:x/20,lat:(100-y)/10})});
   const s=a.makeScene(data,"gvi","view",lens,{width:500,height:500});
   if(!pitch&&!bearing)assert.deepEqual(s.bounds,[2.5,0,7.5,10]);else assert.equal(s.bounds,undefined);
 }
});
test("elevation uses an aligned source before roads, with mandatory credits even without the legend",()=>{
 const renderer=compile(source("features/analysis/drawMap.ts"),{require:()=>a});
 const scene=frame("int_r800","boundary",1000,500);
 const ops=[];
 const ctx=new Proxy({stroke(){ops.push("street")},drawImage(){ops.push("raster")},fillText(label){ops.push(label)}},
 {get:(target,name)=>target[name]??(()=>{})});
 const canvas={width:1000,height:500,getContext:()=>ctx};
 const layer={image:{width:120,height:100},grid:[120,100],bounds:scene.bounds,coverage:1,resolution_m:[22.3,30.9],source:"glo30"};
 renderer.drawMap(canvas,scene,true,layer);
 assert.equal(ops[0],"raster");assert.ok(ops.includes("street"));
 assert.ok(ops.some(t=>t.includes("地表模型")));
 assert.ok(ops.some(t=>t.includes("Copernicus WorldDEM-30")));
 ops.length=0;renderer.drawMap(canvas,scene,false,layer);
 assert.ok(ops.some(t=>t.includes("Copernicus WorldDEM-30")));
 assert.throws(()=>renderer.drawMap(canvas,scene,true,{...layer,bounds:[0,0,1,1]}),/范围/);
});
test("the study map expands across the sheet without clipping the original redline",()=>{
 const renderer=compile(source("features/analysis/drawMap.ts"),{require:()=>a});
 const size={width:3840,height:2160};
 const first=frame("gvi","boundary",size.width,size.height);
 const ratio=renderer.drawingArea(size,true,true).zoom;
 const extended=a.makeScene(data,"gvi","boundary",camera,size,ratio);
 assert.ok(extended.bounds[0]<first.bounds[0] && extended.bounds[2]>first.bounds[2]);
 assert.ok(Math.abs(extended.bounds[3]-first.bounds[3])<1e-9);
 const {zoom,x}=renderer.mapLayout(extended,true,{source:"local"});
 assert.ok(Math.abs(x)<1e-9 && Math.abs(zoom*extended.fieldWidth-size.width)<1e-9);
});
test("light basemap uses whole footprints, hides unknown names without editing solver input",()=>{
 const known={...line,level:1},fallback={...line,level:3,planning_label:true};
 const example={...data,roads:[known,fallback],segments:[{...data.segments[0],planning_label:true}]};
 const base=a.makeScene(example,"int_r800","view",camera,{width:1000,height:500});
 assert.equal(base.roads.length,1);assert.equal(base.roadTiers[0].length,1);
 assert.equal(base.valid,1);assert.equal(base.hasUnverified,true);
 const detail={buildings:[{type:"Polygon",coordinates:[border.coordinates[0],[[1,1],[2,1],[2,2],[1,1]]]}],
   water:[border],rails:[line]};
 const all={roads:true,boundary:true,buildings:true,water:true,rails:true};
 const shown=a.selectLayers(a.projectContext(base,detail),all,true);
 assert.equal(shown.buildings[0].length,2);assert.deepEqual(shown.rails[0][0],[-100,250]);
 assert.equal(shown.water.length,1);assert.deepEqual(shown.marks,base.marks);
 const off=a.selectLayers(a.projectContext(base,detail),{...all,buildings:false,boundary:false,roads:false},true);
 assert.equal(off.buildings.length,0);assert.equal(off.roads.length,0);assert.equal(off.boundary.length,0);
 assert.equal(shown.boundary.length,1);assert.deepEqual(off.marks,shown.marks);
 const renderer=compile(source("features/analysis/drawMap.ts"),{require:()=>a});
 const labels=[],fills=[];
 const ctx=new Proxy({fill(rule){fills.push(rule)},fillText(label){labels.push(label)}},
  {get:(target,name)=>target[name]??(()=>{})});
 renderer.drawMap({width:1000,height:500,getContext:()=>ctx},shown,true);
 assert.ok(fills.includes("evenodd"));assert.ok(labels.some(s=>s.includes("含现状未核实路段")));
});
test("base-only export has no measured colors, hit targets or misleading legend; decoration cannot fill an empty page",()=>{
 const base=frame("gvi","view",1000,500);
 const off={roads:false,boundary:false,buildings:false,water:false,rails:false};
 const plain=a.selectLayers(base,{...off,roads:true},false);
 assert.ok(a.hasContent(plain));assert.equal(plain.marks.length,0);
 assert.equal(plain.legend.length,0);assert.equal(plain.valid,0);assert.equal(plain.missing,0);
 assert.equal(a.nearest(plain,[100,250],20),null);
 assert.equal(a.hasContent(a.selectLayers(base,off,false)),false);
 assert.equal(a.hasContent(a.selectLayers(base,off,false),{coverage:0}),false);
 assert.equal(a.hasContent(a.selectLayers(base,off,false),{coverage:1}),true);
 assert.equal(a.hasContent(a.selectLayers(base,off,true)),true);
 assert.equal(a.hasContent(a.selectLayers(frame("svf","view",1000,500),{...off,roads:true},true)),false);
 const renderer=compile(source("features/analysis/drawMap.ts"),{require:()=>a});
 const labels=[];
 const ctx=new Proxy({fillText(label){labels.push(label)}},{get:(target,name)=>target[name]??(()=>{})});
 renderer.drawMap({width:1000,height:500,getContext:()=>ctx},plain,true);
 assert.ok(labels.includes("项目底图"));assert.ok(labels.includes("道路"));
 assert.ok(!labels.some(s=>/分位|灰度|GVI|缺测|绿视率|有效|研究红线/.test(s)));
 assert.equal(base.marks.length,9);assert.equal(base.legend.length,5);
});
test("only actually visible context can enable export, including filled surroundings but not a courtyard or enclosing outline",()=>{
 const box=(s,e)=>[[s,s],[e,s],[e,e],[s,e],[s,s]];
 const border={type:"Polygon",coordinates:[box(-1,11)]};
 const surrounding={type:"Polygon",coordinates:[box(-3,13)]};
 const courtyard={type:"Polygon",coordinates:[box(-3,13),box(-2,12)]};
 const elsewhere={type:"Polygon",coordinates:[box(17,27)]};
 const base=a.makeScene({...data,boundary:[border],roads:[]},"gvi","view",camera,{width:1000,height:500});
 const flags={roads:true,boundary:true,buildings:true,water:true,rails:true};
 const context={buildings:[courtyard,elsewhere],rails:[{type:"LineString",coordinates:[[20,20],[30,30]]}],water:[]};
 const empty=a.selectLayers(a.projectContext(base,context),flags,false);
 assert.equal(empty.boundary.length,0);assert.equal(empty.buildings.length,0);assert.equal(empty.rails.length,0);
 assert.equal(a.hasContent(empty),false);
 const filled=a.selectLayers(a.projectContext(base,{...context,water:[surrounding]}),flags,false);
 assert.equal(filled.water.length,1);assert.equal(a.hasContent(filled),true);
});
test("current lens accounts for all map padding and uses the real project function",()=>{
 const lens=a.currentLens({getContainer:()=>({clientWidth:1600,clientHeight:900}),
  getPadding:()=>({left:320,right:180,top:60,bottom:40}),project:([x,y])=>({x:x*2+320,y:y*3+60})});
 assert.equal(lens.width,1100);assert.equal(lens.height,800);assert.deepEqual(lens.project([5,7]),[10,21]);
});

test("opening a map preserves the chosen syntax radius even when street imagery is absent",()=>{
 const roadsOnly={segments:data.segments,points:[]};
 const pointsOnly={segments:[],points:data.points};
 const empty={segments:[],points:[]};
 for (const metric of ["int_r400","int_r800","int_rn","choice_norm","connectivity"]) {
   assert.equal(a.openingMetric(metric,"int_r400",roadsOnly),metric);
   assert.equal(a.openingMetric(metric,"int_r800",data),metric);
   assert.equal(a.openingMetric(metric,"int_r800",empty),metric);
   assert.equal(a.openingMetric(metric,"int_r400",pointsOnly),"gvi");
   for(const pt of ["gvi","svf"]) assert.equal(a.openingMetric(pt,metric,roadsOnly),metric);
 }
 assert.equal(a.openingMetric("svf","int_r400",data),"svf");
 assert.equal(a.openingMetric("gvi","int_r400",empty),"gvi");
});
