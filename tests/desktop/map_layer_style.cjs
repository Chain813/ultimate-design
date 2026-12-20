// node --test tests/desktop/map_layer_style.cjs
const {test}=require("node:test"), assert=require("node:assert/strict");
const path=require("node:path"), fs=require("node:fs");
const root=path.resolve(__dirname,"../../desktop/frontend");
const dep=name=>require(path.join(root,"node_modules",name));
const ts=dep("typescript");
const read=file=>fs.readFileSync(path.join(root,"src",file),"utf8");
const map=read("components/SpatialMap3D.tsx");
function section(text,start,end) {
  const a=text.indexOf(start), b=text.indexOf(end,a+start.length);
  assert.ok(a>=0&&b>a,start+" … "+end);
  return text.slice(a,b);
}
function run(src,args={},expr="exports") {
  const {outputText}=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}});
  return Function("exports",...Object.keys(args),outputText+"\nreturn "+expr)({},...Object.values(args));
}
const style=run(read("components/projectLayers/mapLayerStyle.ts"));
const labels=run(section(map,"const LAYER_LABELS","const SYNTAX_METRICS"),{},"LAYER_LABELS");
const presets=run(
  section(read("store/studioRegistry.ts"),"export const STUDIO_MAP_PRESETS","export function isMapStudio").replace("export ","")+
  section(read("components/shell/MapStageHost.tsx"),"const DISABLED_LAYERS","function visibleWidth"),{},"MAP_PRESETS"
);
const rows=labels.map(({key:id},order)=>({id,order,visible:true,color:"#0588fe",opacity:0.25}));
const all=style.mapLayerPlan(rows,presets.site);
test("Stage presets apply only without a project snapshot; project styles survive switching",()=>{
  assert.equal(rows.length,11);
  for(const [name,preset] of Object.entries(presets)) {
    const defaults=style.mapLayerPlan([],preset);
    assert.deepEqual(defaults.visible,preset);
    assert.equal(Object.values(preset).filter(Boolean).length,name==="masterplan"?5:4);
    const plan=style.mapLayerPlan(rows,preset);
    assert.equal(Object.values(plan.visible).filter(Boolean).length,11);
    assert.deepEqual(plan.styles.boundary.rgb,[5,136,254]);
  }
  assert.ok(!style.mapLayerPlan([{...rows[0],visible:false}],presets.site).visible.boundary);
  assert.ok(!style.mapLayerPlan([{...rows[0],opacity:0}],presets.site).visible.boundary);
  assert.equal(style.mapLayerPlan([],presets.site).visible.gvi,true);
});

test("Real map MVT config: both building layers, resets, order and metric without source reload",()=>{
  const ref={current:{syntaxMetric:"int_r800",visibleLayers:all.visible,styles:all.styles,mvtRevision:3,showOsmContext:true}};
  const attach=run(section(map,"function buildDepthMapXColorExpression","export const SpatialMap3D")+
    section(map,"const attachLocalMvtLayers","// Initialize MapLibre"),{
      ...style,useCallback:f=>f,mvtSettingsRef:ref,getMvtTileUrl:id=>id
    },"attachLocalMvtLayers");
  const data={}, sources=new Set(), order=["background","deck-layer-group-last"];
  let moves=0;
  const base={
    getLayersOrder:()=>[...order],getStyle:()=>({layers:order.map(id=>({id}))}),
    getSource:id=>sources.has(id),addSource:id=>sources.add(id),getLayer:id=>data[id],
    addLayer:(layer,before)=>{data[layer.id]=structuredClone(layer);order.splice(before?order.indexOf(before):order.length,0,layer.id)},
    moveLayer:(id,before)=>{moves++;order.splice(order.indexOf(id),1);order.splice(before?order.indexOf(before):order.length,0,id)},
    setLayoutProperty:(id,key,val)=>data[id].layout[key]=val,
    setPaintProperty:(id,key,val)=>data[id].paint[key]=val
  };
  attach(base);
  const paint=key=>data["ud-layer-"+key].paint;
  assert.equal(sources.size,6);
  assert.equal(paint("buildings")["fill-extrusion-color"],"#0588fe");
  assert.equal(paint("buildings-osm")["fill-extrusion-opacity"],0.12);
  assert.equal(paint("buildings")["fill-extrusion-opacity"],0.22);
  assert.equal(paint("rails")["line-opacity"],0.25);
  assert.equal(paint("water")["fill-opacity"],0.18);
  assert.equal(paint("roads")["line-opacity"][0],"*");
  assert.equal(paint("syntax")["line-color"],"#0588fe");
  assert.deepEqual(order.slice(1,-1),["water","rails","roads","landuse","syntax","buildings-osm","buildings"].map(k=>"ud-layer-"+k));
  assert.equal(order.at(-1),"deck-layer-group-last");
  const geometry=structuredClone(paint("buildings")["fill-extrusion-height"]);
  const savedMoves=moves;
  const syncOnly={...base,addSource:assert.fail,addLayer:assert.fail,getSource:assert.fail};
  attach(syncOnly,true);
  assert.equal(moves,savedMoves);
  const reset=style.mapLayerPlan(rows.map(r=>({...r,order:10-r.order,opacity:1,color:null,visible:r.id!=="buildings"})),presets.site);
  Object.assign(ref.current,{syntaxMetric:"choice_norm",visibleLayers:reset.visible,styles:reset.styles});
  attach(syncOnly,true);
  assert.equal(order[1],"ud-layer-buildings-osm");
  assert.equal(order[2],"ud-layer-buildings");
  for(const id of order.slice(1,3)) assert.equal(data[id].layout.visibility,"none");
  assert.equal(paint("roads")["line-opacity"][0],"case");
  assert.equal(paint("landuse")["fill-color"][0],"coalesce");
  assert.equal(paint("buildings")["fill-extrusion-color"][0],"case");
  assert.equal(paint("buildings-osm")["fill-extrusion-color"],"#e2e8f0");
  assert.match(JSON.stringify(paint("syntax")["line-color"]),/choice_norm/);
  assert.deepEqual(paint("buildings")["fill-extrusion-height"],geometry);
});

test("Real Deck constructors: color/alpha, feedback, controls, per-stack order and restore",()=>{
  const plot={properties:{plot_id:"plain",height_m:30,base_height_m:10,height_limit_m:40,tier:"tower"}};
  const layer={features:[plot]};
  const points=[{position:[10,25],value:0.72}];
  const snapshot=JSON.stringify([layer,points]);
  const code=section(map,"const layers: any[]","// GPU Real-Time Solar");
  const render=plan=>run(code,{
    ...dep("@deck.gl/layers"),...dep("@deck.gl/aggregation-layers"),...style,
    visibleLayers:plan.visible,styles:plan.styles,
    boundaryGeojson:layer,fusedPlotsGeojson:layer,massingGeojson:layer,liveHeightMap:{},
    drawingMode:false,drawCoords:[[0,0],[1,2]],isSyntaxScopeDrawing:false,drawingBoundary:true,
    effectiveSelectedPlotId:"selected",lockedTargetPlot:{plot_id:"locked"},colorByLanduse:false,
    liveHeightSignature:"",showEnvelope:false,syntaxScopePolygon:{},buildBinaryPoints:p=>p,
    binaryCache:{poi:points,gvi:points,traffic:points}
  },"orderedDeckLayers(layers,styles)");
  const drawn=render(all);
  const props=(id,list=drawn)=>list.find(l=>l.id==="ud-deck-"+id).props;
  assert.deepEqual(drawn.map(l=>l.id.slice(8)),[
    "traffic-nodes","poi-heatmap","gvi-columns","fused-plots","parametric-towers","boundary",
    "syntax-scope"
  ]);
  for(const l of drawn.slice(0,6)) assert.equal(l.props.opacity,0.25);
  const fill=props("fused-plots").getFillColor;
  assert.deepEqual(props("boundary").getLineColor,[5,136,254,225]);
  assert.deepEqual(fill(plot),[5,136,254,84]);
  assert.deepEqual(fill({properties:{plot_id:"selected"}}),[0,113,227,175]);
  assert.deepEqual(fill({properties:{plot_id:"locked"}}),[16,185,129,185]);
  assert.deepEqual(fill({properties:{effective_height_m:60,height_limit_m:24}}),[225,29,72,180]);
  assert.deepEqual(props("parametric-towers").getFillColor(plot),[5,136,254,190]);
  assert.deepEqual(props("gvi-columns").getFillColor(plot),[5,136,254,210]);
  assert.deepEqual(props("traffic-nodes").getFillColor(points[0]),[5,136,254,205]);
  assert.deepEqual(props("poi-heatmap").colorRange.at(-1),[5,136,254,255]);
  assert.ok(!drawn.some(l=>l.id.startsWith("ud-deck-draw-")));
  const reset=render(style.mapLayerPlan([],presets.diagnosis));
  assert.deepEqual(props("boundary",reset).getLineColor,[225,29,72,225]);
  assert.equal(reset.some(l=>l.id.includes("traffic")),false);
  assert.equal(props("fused-plots",reset).opacity,1);
  assert.equal(JSON.stringify([layer,points]),snapshot);
});

test("Late optional layer completions do not repaint the new project or revision",async()=>{
  const jobs=[],published=[];
  let dispose,stored;
  const readLayer=run(section(map,"function useOptionalLayer","function buildDepthMapXColorExpression"),{
    useState:()=>[stored,v=>{stored=v;published.push(v)}],
    useEffect:effect=>{dispose=effect()},
    fetchBinaryLayer:()=>new Promise(resolve=>jobs.push(resolve))
  },"useOptionalLayer");
  const packet={header:{layer:"poi",count:1}};
  readLayer("poi","a:1",true); dispose();
  readLayer("poi","b:1",true);
  jobs[1](packet);
  jobs[0]({header:{layer:"poi",count:10}});
  await Promise.resolve();
  assert.deepEqual(published,[{key:"b:1",payload:packet}]);
  assert.equal(readLayer("poi","b:1",true).data,packet);
  assert.equal(readLayer("poi","b:2",true).data,undefined);
  dispose();
  assert.equal(readLayer("poi","a:1",false).data,undefined);
  assert.equal(jobs.length,3);
});

test("Map drawer consumes one active project model and suppresses a misleading syntax legend",()=>{
  const calls=[],state=[];
  let cursor=0;
  const react={
    useEffect(){},useLayoutEffect(){},useMemo:f=>f(),useCallback:f=>f,useRef:x=>({current:x}),
    useState(value){
      const index=cursor++;
      if(!(index in state))state[index]=typeof value==="function"?value():value;
      return [state[index],v=>{state[index]=typeof v==="function"?v(state[index]):v}];
    }
  };
  const model={layers:rows};
  const panel=()=>null;
  const deps={
    "./DrawPreview":{canClose:()=>false,addVertex:assert.fail,DrawPreview:()=>null},
    "../features/analysis/analysisScene":run(read("features/analysis/analysisScene.ts")),
    "../features/analysis/AnalysisMap":{},
    "../features/harness/HarnessPanel":{}, "../features/harness/NeighborhoodPanel":{}, "../features/harness/nativeOverlay":{},
    "./projectLayers/FloatingLayerPanel":{FloatingLayerPanel:"test-float"},
    react,"react/jsx-runtime":dep("react/jsx-runtime"),"react-dom":{},"lucide-react":{},
    "maplibre-gl":{},"@deck.gl/mapbox":{},"@deck.gl/core":{},"@deck.gl/layers":{},"@deck.gl/aggregation-layers":{},
    "../utils/projectCamera":{projectFrame:()=>null},"../services/apiClient":{},"../utils/metrics":{},
    "../store/useStudioStore":{useStudioStore:()=>({activeProjectId:"demo",mvtRevision:9,fusedPlots:[],
      projectViewport:{project_id:"demo",project_version:3},
      spatialSyntaxSummary:{project_id:"demo",project_version:3,diagnosis_stamp:"1:3",total_segments:9}})},
    "./projectLayers/ProjectLayerPanel":{ProjectLayerPanel:panel},"./projectLayers/mapLayerStyle":style,
    "./projectLayers/ProjectOverlayPanel":{ProjectOverlayPanel:"test-overlay"},
    "./projectLayers/useProjectOverlays":{useProjectOverlays:id=>({projectId:id,layers:[],shapes:new Map()})},
    "./projectLayers/useProjectLayers":{useProjectLayers:(...args)=>{calls.push(args);return model}}
  };
  const {outputText}=ts.transpileModule(map,{fileName:"SpatialMap3D.tsx",compilerOptions:{
    target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX
  }});
  const out={};
  Function("exports","require",outputText.replaceAll("import.meta.env", "({})"))(out,k=>{assert.ok(k in deps,k);return deps[k]});
  const find=(node,match)=>!node?null:Array.isArray(node)?node.map(n=>find(n,match)).find(Boolean)
    :match(node)?node:find(node.props?.children,match);
  const render=(paused=false)=>{
    cursor=0;
    return out.SpatialMap3D({stageHud:true,paused,defaultLayers:presets.site,activeLayerPreset:presets.diagnosis});
  };
  const toggle=find(render(),n=>n.type==="button"&&Array.isArray(n.props.children)&&n.props.children.some(c=>typeof c==="string"&&c.trim()==="图层"));
  assert.equal(toggle.props["aria-expanded"],false);
  toggle.props.onClick();
  const tree=render();
  assert.deepEqual(calls[0],["demo",9,true,presets.diagnosis]);
  const floating=find(tree,n=>n.type==="test-float");
  assert.equal(floating.props.pane,"stage");
  assert.equal(find(floating,n=>n.type===panel).props.model,model);
  assert.equal(find(tree,n=>n.type===panel).props.model,model);
  assert.ok(!find(tree,n=>typeof n==="string"&&n.includes("空间句法色阶")));
  model.layers=rows.map(r=>({...r,color:null}));
  assert.ok(find(render(),n=>typeof n==="string"&&n.includes("空间句法色阶")));
  const overlay=find(tree,n=>n.type==="button"&&n.props.children==="文件叠加");
  overlay.props.onClick();
  const open=render();
  assert.equal(find(open,n=>n.type==="test-overlay").props.model.projectId,"demo");
  assert.ok(!find(open,n=>n.type===panel));
  let events=0;
  find(open,n=>n.props?.onDrop).props.onDrop({preventDefault(){events++},stopPropagation(){events++}});
  assert.equal(events,2);
  assert.ok(!find(render(true),n=>n.type==="test-float"));
  assert.deepEqual(calls.at(-1),["demo",9,false,presets.diagnosis]);
  assert.equal(calls.length,5);
});
