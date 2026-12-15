// node --test tests/desktop/map_draw_preview.cjs
const {test}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const root=path.resolve(__dirname,"../../desktop/frontend");
const dep=id=>require(path.join(root,"node_modules",id));
const read=file=>fs.readFileSync(path.join(root,"src",file),"utf8");
const ts=dep("typescript"),React=dep("react"),{createRoot}=dep("react-dom/client");
const {WebMercatorViewport,AmbientLight,DirectionalLight,LightingEffect}=dep("@deck.gl/core");
const {Map:MapLibre}=dep("maplibre-gl");
const mapSrc=read("components/SpatialMap3D.tsx");
const compile=src=>ts.transpileModule(src,{fileName:"preview.tsx",compilerOptions:{
  target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX
}}).outputText;
const slice=(a,b)=>{const i=mapSrc.indexOf(a),j=mapSrc.indexOf(b,i);assert.ok(i>0&&j>i);return mapSrc.slice(i,j)};
function run(src,args,expr="undefined"){
  return Function(...Object.keys(args),compile(src)+"\nreturn "+expr)(...Object.values(args));
}
const preview={},stubs={react:React,"react/jsx-runtime":dep("react/jsx-runtime")};
run(read("components/DrawPreview.tsx"),{exports:preview,require:k=>{assert.ok(k in stubs);return stubs[k]}});
const {canClose,addVertex,DrawPreview}=preview;
test("Reject rounded duplicates, non-finite or out-of-range points and non-simple rings",()=>{
  const p=addVertex([],10,20);
  for(const point of [[10.0000001,20],[10,20],[181,20],[10,92],[NaN,8],[180,Infinity]])
    assert.equal(addVertex(p,...point),p);
  for (const invalid of [
    [[1,1],[2,2]], [[0,0],[1,1],[0,0]], [[0,0],[1,1],[2,2]],
    [[0,0],[4,4],[0,5],[5,0]], [[0,0],[4,0],[1,0],[0,1]],
  ]) assert.equal(canClose(invalid),false);
  const concave=[[0,0],[4,0],[4,4],[1,1],[0,4]];
  assert.ok(canClose(concave));
  assert.ok(canClose([...concave].reverse()));
});

test("Real clicks and projection API, SVG-only preview, camera movement, undo, unsubscribe",async t=>{
  const document=global.document={nodeType:9,documentElement:{nodeName:"HTML"},addEventListener(){}};
  global.window={document,HTMLIFrameElement:class {}};
  global.IS_REACT_ACT_ENVIRONMENT=true;
  const act=fn=>React.act(async()=>{await fn()});
  let params={width:1695,height:1013,latitude:31,longitude:105,zoom:14,pitch:52,bearing:-14,
    padding:{top:64,left:220,bottom:72,right:330}};
  let camera=new WebMercatorViewport(params);
  const callbacks={},projected=[];
  const map={project:MapLibre.prototype.project, unproject:MapLibre.prototype.unproject,
    transform:{
      locationToScreenPoint(p){projected.push(p.toArray());const [x,y]=camera.project(p.toArray());return {x,y}},
      screenPointToLocation(p){const [lng,lat]=camera.unproject([p.x,p.y]);return {lng,lat}}
    },
    on(k,fn){callbacks[k]=fn},off(k,fn){assert.equal(callbacks[k],fn);delete callbacks[k]}
  };
  let vertices=[],tree,mode="boundary";
  run(slice('map.on("click", (e:',"let rafResize"),{map,pausedRef:{current:false},drawingModeRef:{current:true},
    useStudioStore:{getState:()=>({mapDrawMode:"boundary"})},addVertex,setDrawCoords:fn=>{vertices=fn(vertices)}});
  const click=px=>callbacks.click({lngLat:map.unproject(px)});
  const renderRoot=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:document,addEventListener(){}});
  function Harness(){tree=DrawPreview({map,vertices,mode,closed:canClose(vertices)});return null}
  const render=()=>act(()=>renderRoot.render(React.createElement(Harness)));
  const shape=()=>tree.props.children[0];
  callbacks.click({originalEvent:{button:2},lngLat:map.unproject([690,449]),preventDefault:assert.fail});
  assert.equal(vertices.length,0);
  click([690,449]); await render();
  assert.equal(tree.props.children[1].length,1);
  click([860,478]); await render();
  assert.equal(shape().type,"polyline");
  assert.equal(shape().props.stroke,"#e11d48");
  assert.match(tree.props.className,/pointer-events-none/);
  const pixels=shape().props.points.split(" ").map(p=>p.split(",").map(Number));
  for(const [i,point] of [[0,[690,449]],[1,[860,478]]])
    assert.ok(Math.hypot(pixels[i][0]-point[0],pixels[i][1]-point[1]) < 0.1);
  const old=shape().props.points;
  for(const [event,change] of [["move",{zoom:15,bearing:20,pitch:35}],["resize",{width:1500}]]){
    params={...params,...change};camera=new WebMercatorViewport(params);
    await act(()=>callbacks[event]());
    assert.notEqual(shape().props.points,old);
    assert.deepEqual(projected.slice(-2),vertices);
    assert.equal(shape().props.points,vertices.map(p=>camera.project(p).slice(0,2).join(",")).join(" "));
  }
  click([840,600]); await render();
  assert.equal(shape().type,"polygon");
  for (const [kind,color] of [["plot","#0071e3"],["syntax-scope","#d97706"]]){
    mode=kind;await render();assert.equal(shape().props.stroke,color);
  }
  vertices=vertices.slice(0,-1);await render();
  assert.equal(shape().type,"polyline");
  await act(()=>renderRoot.unmount());
  assert.deepEqual(Object.keys(callbacks),["click"]);
});

test("A loaded project retains its Deck scene while points are added or undone",()=>{
  const deps=slice("const deckLayerInputs = [","const appliedDeckLayers");
  const effect=slice("// Build Deck.GL interleaved layers","const toggleLayer =");
  const frames=[];
  const ctx={live:null,liveStyle:null,showLive:false,projectOverlays:{layers:[],shapes:new Map(),projectId:"a",revision:0},styles:{},
    visibleLayers:{boundary:true},boundaryGeojson:{type:"FeatureCollection",features:[{type:"Feature",geometry:{type:"Polygon",
      coordinates:[[[1,2],[4,2],[4,4],[1,4],[1,2]],[[2,3],[3,3],[3,2.5],[2,2.5],[2,3]]]},properties:{}}]},fusedPlotsGeojson:null,massingGeojson:null,
    effectiveSelectedPlotId:null,lockedTargetPlot:null,binaryCache:{},solarState:{ambientIntensity:1,
      sunColor:[255,255,255],direction:[1,1,-1],directionalIntensity:0.3},showEnvelope:false,colorByLanduse:false,
    liveHeightMap:{},liveHeightSignature:"",drawingMode:true,mapDrawMode:"boundary",syntaxScopePolygon:null,
    plotByIdMap:{},buildBinaryPoints:assert.fail,setSelectedPlotId:assert.fail,paused:false,
    useEffect:effect=>effect(),deckOverlayRef:{current:{setProps:props=>frames.push(props)}},
    appliedDeckLayers:{current:null},overlayDeckLayers:()=>[],orderedDeckLayers:l=>l,AmbientLight,
    DirectionalLight,LightingEffect,...dep("@deck.gl/layers"),drawingBoundary:true,isSyntaxScopeDrawing:false};
  const original=structuredClone(ctx.boundaryGeojson);
  const a=[105,31], b=[105.1,31], c=[105.2,31.2];
  for(const drawCoords of [[],[a],[a,b],[a,b,c],[a,b],[]]) run(deps+effect,{...ctx,drawCoords});
  assert.equal(frames.length,1);
  assert.deepEqual(frames[0].layers[0].props.data,original);
  assert.deepEqual(ctx.boundaryGeojson,original);
  assert.deepEqual(frames[0].layers.map(l=>l.id),["ud-deck-boundary"]);
});

test("Only valid confirmed boundaries upload; plot and syntax stay separate",async()=>{
  const camera={};
  run(read("utils/projectCamera.ts"),{exports:camera});
  const calls=[],posts=[],plot=[],scope=[],errors=[];
  const store={activeProjectId:"a",bumpMvtRevision:n=>calls.push(n),refreshFusedPlots:force=>calls.push(force),
    refreshSystemHud:()=>calls.push("hud")};
  const valid=[[104,30],[104,31],[105,31]], closed=[...valid,valid[0]];
  function actions(drawCoords=valid,confirm=true){
    return run(slice("const saveBoundary =","const formatSolarTime")+slice("const handleFinishDrawPlot =","const solarCoeff"),{
      activeProjectId:"a",useStudioStore:{getState:()=>store},drawCoords,ringReady:canClose(drawCoords),
      drawingBoundary:true,drawingBusy:false,window:{confirm:()=>confirm},boundaryUpload:camera.boundaryUpload,
      setDrawingBusy:()=>{},setMapDrawMode:()=>{},setBoundaryError:e=>errors.push(e),
      apiUpload:async (path,form)=>{posts.push([path,form]);return {project_id:"a",status:"ok",layer_type:"boundary",project_version:2}},
      setDrawCoords:()=>{},setSyntaxScopePolygon:s=>scope.push(s),newPlotName:"local",newPlotLanduse:"MIX",
      newPlotHeight:24,createCustomPlot:p=>plot.push(p),setMassingToast:()=>{}
    },"({saveBoundary,handleConfirmSyntaxScope,handleFinishDrawPlot})");
  }
  const invalid=actions([[0,0],[1,1],[0,1],[1,0]]);
  await invalid.saveBoundary();invalid.handleConfirmSyntaxScope();await invalid.handleFinishDrawPlot();
  await actions(valid,false).saveBoundary();
  store.activeProjectId="b";await actions().saveBoundary();store.activeProjectId="a";
  assert.deepEqual([calls,posts,scope,plot,errors],[[],[],[],[],[]]);
  await actions().saveBoundary();
  assert.equal(posts.length,1);assert.equal(posts[0][0],"/api/v1/assets/ingest/upload");
  const form=posts[0][1];
  assert.equal(form.get("project_id"),"a"); assert.equal(form.get("layer_type"),"boundary");
  assert.deepEqual(JSON.parse(await form.get("file").text()),{type:"Polygon",coordinates:[closed]});
  assert.deepEqual(calls,[2,true,"hud"]);
  actions().handleConfirmSyntaxScope();await actions().handleFinishDrawPlot();
  assert.equal(posts.length,1);assert.deepEqual(errors,[]);
  assert.deepEqual(scope[0].geometry,{type:"Polygon",coordinates:[closed]});
  assert.deepEqual(plot[0].coordinates,valid);
});

// Run the real boundary effect and callbacks. The draft is a geographic ring,
// not a collection of screen pixels or a previously saved project feature.
function draft(options={}) {
  const h={vertices:[[104,30],[104.01,30],[104,30.01]], listeners:{}, pausedRef:{current:false},
    pose:{pitch:46,bearing:20,zoom:15,center:[104,30]},changes:0, jumps:[]};
  const doc={body:{},querySelector:()=>h.modal,
    addEventListener(key,fn){assert.equal(key,"keydown");h.listeners[key]=fn},
    removeEventListener(key,fn){assert.equal(fn,h.listeners[key]);delete h.listeners[key]}};
  const canvas={ownerDocument:doc}; // no contextmenu/pointer handlers are permitted
  const map={getCanvas:()=>canvas,getPitch:()=>h.pose.pitch,getBearing:()=>h.pose.bearing,
    jumpTo:pose=>{h.pose={...h.pose,...pose};h.jumps.push(pose)}};
  const store=h.store={activeProjectId:"a",mapDrawMode:"boundary"};
  h.key=(props={})=>{
    const e={key:"z",ctrlKey:true,target:canvas,preventDefault(){this.prevented=true},
      stopPropagation(){this.stopped=true},...props};
    h.listeners.keydown?.(e);
    return e;
  };
  const args={useLayoutEffect:fn=>{h.unbind=fn()},useCallback:fn=>fn,useRef:v=>({current:v}),
    activeProjectId:"a",mapDrawMode:"boundary",drawingBoundary:true,paused:false,pausedRef:h.pausedRef,
    drawingModeRef:{current:true},drawingBusy:false,layerDrawerOpen:false,solarPopoverOpen:false,
    mapRef:{current:map},mapLoaded:true,useStudioStore:{getState:()=>store},
    setIs3DPitch:value=>{h.threeD=value},setBoundaryError:()=>{},
    setDrawCoords:fn=>{h.vertices=fn(h.vertices);h.changes++},...preview,...options};
  h.actions=run(slice("// Boundary draft controls","// Hover tooltip state"),args,"({setBoundaryView,undoBoundary})");
  return h;
}
test("2D north-up and back to 3D preserve anchors, area, center and zoom; neither saves",()=>{
  const h=draft(), before=structuredClone(h.vertices), pose=structuredClone(h.pose);
  const area=ring=>Math.abs(ring.reduce((sum,[x,y],i)=>{
    const [u,v]=ring[(i+1)%ring.length]; return sum+x*v-u*y;
  },0))/2;
  assert.ok(canClose(before)&&area(before)>0);
  h.actions.setBoundaryView(false);
  assert.deepEqual(h.pose,{...pose,pitch:0,bearing:0});
  assert.equal(h.threeD,false);
  h.actions.setBoundaryView(false);
  h.actions.setBoundaryView(true);
  assert.deepEqual(h.pose,pose);
  assert.equal(h.threeD,true);
  assert.deepEqual(h.vertices,before);
  assert.equal(area(h.vertices),area(before));
  assert.equal(h.changes,0);
  h.store.activeProjectId="b";
  h.actions.setBoundaryView(false);
  assert.equal(h.jumps.length,3);
  h.unbind();
  assert.match(mapSrc,/setBoundaryView\(false\)/);
  assert.match(mapSrc,/setBoundaryView\(true\)/);
  assert.match(mapSrc,/drawingBoundary \? undoBoundary/);
});
test("Ctrl+Z or visible Undo only: not typing, busy, hidden, modal, another mode or another project",()=>{
  const h=draft();
  for(const props of [{target:{tagName:"INPUT"}},{target:{tagName:"SELECT"}},{target:{isContentEditable:true}},
    {ctrlKey:false,key:"Backspace"},{ctrlKey:false,key:"Enter"},{ctrlKey:false,key:"Escape"},
    {altKey:true},{shiftKey:true},{isComposing:true},{defaultPrevented:true}]) {
    assert.ok(!h.key(props).prevented);
  }
  h.modal=true;assert.ok(!h.key().prevented);h.modal=false;
  h.store.mapDrawMode="plot";assert.ok(!h.key().prevented);
  h.store.mapDrawMode="syntax-scope";assert.ok(!h.key().prevented);
  h.store.mapDrawMode="boundary";
  h.store.activeProjectId="b";h.actions.undoBoundary();assert.ok(!h.key().prevented);
  h.store.activeProjectId="a";
  h.pausedRef.current=true;assert.ok(!h.key().prevented);h.pausedRef.current=false;
  assert.equal(h.changes,0);
  assert.ok(h.key().prevented);
  assert.ok(h.key({repeat:true}).stopped);
  assert.deepEqual(h.vertices,[[104,30],[104.01,30]]);
  h.actions.undoBoundary();
  assert.deepEqual(h.vertices,[[104,30]]);
  assert.ok(h.key({key:"Z",target:{closest:()=>true}}).prevented);
  const empty=h.vertices;
  h.key(); assert.equal(h.vertices,empty); assert.deepEqual(h.vertices,[]);
  h.unbind();
  assert.deepEqual(h.listeners,{});
  for(const opts of [{drawingBoundary:false},{drawingBusy:true},{paused:true},{mapLoaded:false},
    {layerDrawerOpen:true},{solarPopoverOpen:true}]) {
    const off=draft(opts);
    assert.ok(!off.key().prevented);
    assert.equal(off.changes,0);
  }
});
