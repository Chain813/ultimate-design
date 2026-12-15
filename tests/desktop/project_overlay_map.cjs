// node --test tests/desktop/project_overlay_map.cjs
// --receipts also accepts synthetic, isolated TestClient responses on stdin for a contract replay.
const assert=require("node:assert/strict"),{test}=require("node:test");
const path=require("node:path"),fs=require("node:fs");
const root=path.resolve(__dirname,"../../desktop/frontend");
const dep=k=>require(path.join(root,"node_modules",k));
const read=file=>fs.readFileSync(path.join(root,"src",file),"utf8");
const ts=dep("typescript"),React=dep("react"),{createRoot}=dep("react-dom/client"),deck=dep("@deck.gl/layers");
const doc=global.document={nodeType:9,addEventListener(){},documentElement:{nodeName:"HTML"}};
global.window={document:doc,HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT=true;
const act=fn=>React.act(async()=>{await fn()});
const sourceText=read("components/SpatialMap3D.tsx");
const hook=read("components/projectLayers/useProjectOverlays.ts");
const transpile=code=>ts.transpileModule(code,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
const url="/api/v1/project-overlays";
const shape={type:"FeatureCollection",features:[{type:"Feature",properties:{score:0},geometry:{type:"Point",coordinates:[120,30]}}]};
const row={id:"11e7b5c3-3fbd-4ff5-9168-83dc79c8df09",order:0,visible:true,color:"#2563eb",opacity:1,
  name:"map.geojson",bbox:[120,30,120,30],feature_count:1,geometry_types:["Point"]};
const list=(project_id="a",layers=[],revision=0)=>({project_id,revision,layers});
const file=()=>new File([JSON.stringify(shape)],"map.geojson",{type:"application/geo+json"});
function delay(){let resolve;return{promise:new Promise(r=>{resolve=r}),resolve}}
const calls=sourceText.slice(sourceText.indexOf("overlay.setProps({"),sourceText.indexOf("appliedDeckLayers.current = { overlay"));
function paint(h){
  let output;
  const args={result:[],overlay:{setProps:x=>{output=x.layers}},lightingEffect:{},styles:{},orderedDeckLayers:xs=>xs,
    layers:[{id:"drawing-tool"}],projectOverlays:h.model,overlayDeckLayers:h.lib.overlayDeckLayers};
  Function(...Object.keys(args),transpile(calls))(...Object.values(args));
  assert.equal(output.at(-1).id,"drawing-tool");
  return output.slice(0,-1);
}
async function mount(t,api){
  const h={id:"a",enabled:true,lib:{}};
  const deps={react:React,"@deck.gl/layers":deck,"../../services/apiClient":api};
  Function("exports","require",transpile(hook))(h.lib,k=>{assert.ok(k in deps);return deps[k]});
  function App(){h.model=h.lib.useProjectOverlays(h.id,h.enabled);return null}
  const r=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  h.render=()=>act(()=>r.render(React.createElement(App)));
  t.after(()=>act(()=>r.unmount()));
  await h.render();
  return h;
}

test("Selected GeoJSON -> scoped read -> Deck -> style preview/save -> hide",async t=>{
  const recorded=process.argv.includes("--receipts")?JSON.parse(fs.readFileSync(0,"utf8")):null;
  const first=recorded?.first??list("a",[row],1), id=first.layers[0].id;
  const styled={...first.layers[0],color:"#AA1122",opacity:0.25};
  const writes=[],reads=[];
  const h=await mount(t,{
    apiGet:async(p,q)=>{
      assert.equal(q.project_id,"a");
      if(p===url)return recorded?.initial??list();
      assert.equal(p,url+"/"+id);reads.push(q.revision);
      return recorded?.geo[q.revision]??{...q,id,geojson:shape};
    },
    apiUpload:async(p,form)=>{
      assert.equal(p,url+"/upload");
      assert.deepEqual([...form.keys()],["project_id","revision","file"]);
      assert.equal(form.get("project_id"),"a");
      assert.equal(form.get("revision"),"0");
      writes.push(form.get("file").name);
      assert.deepEqual(JSON.parse(await form.get("file").text()),shape);
      return first;
    },
    apiPost:async(p,body)=>{
      assert.equal(p,url+"/styles");
      assert.deepEqual(body,list("a",[{id,visible:true,order:0,color:"#AA1122",opacity:0.25}],1));
      writes.push("saved");
      return recorded?.second??list("a",[styled],2);
    }
  });
  assert.ok(h.model.canUpload);
  const upload=h.model.upload;
  await act(()=>Promise.all([upload(file()),upload(file())]));
  assert.deepEqual(writes,["map.geojson"]);
  assert.equal(h.model.revision,1);
  assert.deepEqual(paint(h)[0].props.data,shape);
  await act(()=>h.model.patch(id,{color:"#AA1122",opacity:0.25}));
  assert.ok(h.model.dirty && !h.model.canUpload);
  const layer=paint(h)[0];
  assert.ok(layer instanceof deck.GeoJsonLayer);
  assert.deepEqual(layer.props.getLineColor,[170,17,34,235]);
  assert.equal(layer.props.opacity,0.25);
  assert.equal(layer.props.pickable,false);
  const save=h.model.save;
  await act(()=>Promise.all([save(),save()]));
  assert.deepEqual(writes,["map.geojson","saved"]);
  assert.equal(h.model.revision,2);
  assert.equal(paint(h)[0].id,"ud-file-a:2:"+id);
  assert.deepEqual(reads,[1,2]);
  await act(()=>h.model.patch(id,{visible:false}));
  assert.equal(paint(h).length,0);
  assert.deepEqual(reads,[1,2]);
});

test("A -> B -> A rejects late payloads, stale callbacks and geometry cross-talk",async t=>{
  const wait=delay();let count=0,writes=0;
  const h=await mount(t,{
    apiGet:async(p,q)=>{
      if(p===url)return count++===0?list("a",[row],1):list(q.project_id);
      return wait.promise;
    },apiUpload:async()=>{writes++}
  });
  h.id="b";await h.render();
  const old=h.model.upload;
  h.id="a";await h.render();
  await act(()=>wait.resolve({project_id:"a",revision:1,id:row.id,geojson:shape}));
  await act(()=>old(file()));
  assert.equal(h.model.revision,0);
  assert.equal(paint(h).length,0);
  assert.equal(writes,0);
});

test("Hidden features load only when shown; invalid identity and URL data fail closed",async t=>{
  let data={project_id:"a",revision:2,id:row.id,geojson:shape},count=0;
  const h=await mount(t,{apiGet:async p=>{
    if(p===url)return list("a",[{...row,visible:false}],2);
    count++;return data;
  }});
  assert.equal(count,0);
  for(const mismatch of [{revision:3},{id:"different"},{project_id:"b"},{geojson:"https://invalid/"}]){
    data={project_id:"a",revision:2,id:row.id,geojson:shape,...mismatch};
    await act(()=>h.model.patch(row.id,{visible:true}));
    assert.equal(h.model.phase,"error");
    assert.equal(paint(h).length,0);
    await act(h.model.reload);
  }
  assert.equal(count,4);
});

test("Order is top-first, pending updates cannot bleed across a switch",async t=>{
  const second={...row,order:1,id:"11111111-1111-4111-8111-111111111111"};
  const pending=delay();
  const h=await mount(t,{
    apiGet:async(p,q)=>p===url?(q.project_id==="a"?list("a",[row,second],2):list("b")):
      {...q,id:p.split("/").at(-1),geojson:shape},
    apiPost:()=>pending.promise,
  });
  assert.equal(paint(h).at(-1).id,"ud-file-a:2:"+row.id);
  await act(()=>h.model.move(row.id,1));
  assert.equal(paint(h).at(-1).id,"ud-file-a:2:"+second.id);
  let result;
  await act(()=>{result=h.model.save()});
  h.id="b";await h.render();
  await act(()=>{pending.resolve(list("a",[{...second,order:0},{...row,order:1}],3));return result});
  assert.equal(h.model.projectId,"b");
  assert.equal(h.model.revision,0);
  assert.deepEqual(paint(h),[]);
});

test("Explicit ZIP upload forwards just the selected bytes and paints only normalized results",async t=>{
  const zip=new File(["PK-test"],"basemap.zip");
  let failed=true;
  const h=await mount(t,{
    apiGet:async(p,q)=>p===url?list():{...q,id:row.id,geojson:shape},
    apiUpload:async(p,body)=>{
      assert.equal(p,url+"/upload");
      assert.deepEqual([...body.keys()],["project_id","revision","file"]);
      assert.equal(body.get("file"),zip);
      if(failed) throw Error("Shapefile：无法识别 PRJ。");
      return list("a",[{...row,name:zip.name}],1);
    },
  });
  await act(()=>h.model.upload(zip));
  assert.match(h.model.error,/PRJ/);
  assert.equal(h.model.revision,0);
  assert.ok(h.model.canUpload);
  failed=false;
  await act(()=>h.model.upload(zip));
  assert.equal(h.model.revision,1);
  assert.deepEqual(paint(h)[0].props.data,shape);
});
