// Headless React callbacks and CSS viewport mocks, not a Windows display or a live map.
const {test}=require("node:test"), assert=require("node:assert/strict");
const path=require("node:path"), fs=require("node:fs");
const root=path.resolve(__dirname,"../../desktop/frontend");
const read=file=>fs.readFileSync(path.join(root,"src/components/projectLayers",file),"utf8");
const dep=name=>require(path.join(root,"node_modules",name));
const ts=dep("typescript"),React=dep("react"),{createRoot}=dep("react-dom/client");
const doc=global.document={nodeType:9,documentElement:{nodeName:"HTML"},addEventListener(){}};
global.window={document:doc,HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT=true;
const act=fn=>React.act(async()=>{await fn()});
const all=node=>Array.isArray(node)?node.flatMap(all):node?.props?[node,...all(node.props.children)]:[];
function load(name,context={}){
  const deps={react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":{},
    "./useProjectLayers":{isOverlay:id=>id==="plots"}};
  const {outputText}=ts.transpileModule(read(name+".tsx"),{fileName:name+".tsx",compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}});
  const out={};
  Function("exports","require",...Object.keys(context),outputText)(
    out,id=>{assert.ok(id in deps,"No map, store or camera dependencies: "+id);return deps[id]},...Object.values(context));
  return out[name];
}
function mount(t,render) {
  const app=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  t.after(()=>act(()=>app.unmount()));
  return key=>act(()=>app.render(React.createElement(render,{key})));
}
const storage=()=>{
  const values=new Map();
  return {values,getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k)};
};
async function panel(t,scale=1,localStorage=storage()){
  const h={focus:[],closed:0,pane:"stage",live:0,value:1,ratio:scale,localStorage};
  const host={clientWidth:Math.round(1600/scale),clientHeight:Math.round(900/scale),
    getBoundingClientRect:()=>({top:10,width:host.clientWidth*h.ratio,height:host.clientHeight*h.ratio})};
  class ResizeObserver {
    constructor(cb){h.measure=cb;h.live++}
    observe(el){assert.ok(el===host||el===opener.current)}
    disconnect(){h.live--}
  }
  const comp=load("FloatingLayerPanel",{localStorage,ResizeObserver});
  const focus=name=>opts=>{assert.equal(opts.preventScroll,true);h.focus.push(name)};
  const opener={current:{focus:focus("toggle"),getBoundingClientRect:()=>({bottom:58})}};
  const target={focus:focus("header"),setPointerCapture:id=>h.captured=id,
    hasPointerCapture:id=>h.captured===id,releasePointerCapture:id=>{assert.equal(id,h.captured);h.captured=null}};
  h.pad={left:224,right:352,top:64,bottom:72};
  h.render=mount(t,()=>{
    h.tree=comp({pane:h.pane,opener,padding:h.pad,onClose:()=>h.closed++,children:h.value});
    h.tree.props.ref.current=host;
    h.section=h.tree.props.children.props;
    h.move=all(h.tree).find(n=>n.props["aria-label"]?.startsWith("移动图层")).props;
    h.move.ref.current=target;
    h.resize=all(h.tree).find(n=>n.props["aria-label"]?.startsWith("调整图层")).props;
    h.rect=h.section.style;
    return null;
  });
  h.send=(which,method,event={})=>act(()=>h[which][method]({pointerId:1,isPrimary:true,button:0,
    clientX:0,clientY:0,currentTarget:target,preventDefault(){},stopPropagation(){},...event}));
  h.size=(w,height)=>act(()=>{host.clientWidth=w;host.clientHeight=height;h.measure()});
  h.click=label=>act(()=>all(h.tree).find(n=>n.props["aria-label"]===label).props.onClick());
  h.check=()=>{
    const {left,top,width,height}=h.rect;
    assert.ok(left>=8 && top>=8 && width>0 && height>0);
    assert.ok(left+width<=host.clientWidth-8 && top+height<=host.clientHeight-8);
    if(host.clientWidth>900) assert.ok(left>=244 && left+width<=host.clientWidth-372);
  };
  await h.render();
  return h;
}

for(const scale of [1,1.25,1.5])test("pointer capture, resize and clamp at simulated "+scale*100+"% CSS scale",async t=>{
  const h=await panel(t,scale);
  const original=h.rect;
  assert.equal(original.width,308);assert.equal(original.height,374);
  assert.deepEqual(h.focus,["header"]);
  await h.send("move","onPointerDown",{button:2});assert.ok(!h.captured);
  await h.send("move","onPointerDown");assert.equal(h.captured,1);
  await h.send("move","onPointerMove",{pointerId:2,clientX:120});assert.deepEqual(h.rect,original);
  await h.send("move","onPointerMove",{clientX:30*scale,clientY:20*scale});
  assert.equal(h.rect.left,original.left+30);assert.equal(h.rect.top,original.top+20);
  assert.equal(h.localStorage.values.size,0);h.check();
  const moved=h.rect;
  h.value=2;await h.render();assert.deepEqual(h.rect,moved);assert.equal(h.live,1);
  await h.send("move","onPointerUp");assert.equal(h.captured,null);
  assert.equal(h.localStorage.values.size,1);
  await h.send("resize","onPointerDown");await h.send("resize","onPointerMove",{clientX:5000,clientY:5000});
  assert.ok(h.rect.width>308 && h.rect.width<=540);assert.equal(h.rect.left,moved.left);h.check();
  await h.send("resize","onPointerCancel");assert.deepEqual(h.rect,moved);
  await h.send("resize","onPointerDown");await h.send("resize","onPointerMove",{clientX:20*scale});
  await h.send("resize","onPointerUp");const wider=h.rect;
  assert.equal(wider.width,328);
  await h.size(288,278);h.check();await h.size(1600,900);assert.deepEqual(h.rect,wider);
  await h.render("reopen");assert.deepEqual(h.rect,wider);assert.equal(h.live,1);
  await h.click("恢复面板位置和大小");assert.deepEqual(h.rect,original);assert.equal(h.localStorage.values.size,0);
  await h.size(910,512);h.check();assert.ok(h.rect.height<220,"leaves room for the map");
});

test("keyboard, focus, intercepted events, lost capture, and blocked or corrupt local preferences",async t=>{
  const store=storage();store.getItem=()=>"{";
  store.setItem=store.removeItem=()=>{throw Error("blocked")};
  const h=await panel(t,1,store);
  const start=h.rect;
  await h.send("move","onKeyDown",{key:"ArrowRight",shiftKey:true});assert.equal(h.rect.left,start.left+40);
  await h.send("resize","onKeyDown",{key:"ArrowDown"});assert.equal(h.rect.height,start.height+10);
  const saved=h.rect;
  for(const key of ["onPointerDown","onPointerMove","onPointerUp","onMouseDown","onMouseMove","onMouseUp",
    "onTouchStart","onTouchMove","onTouchEnd","onClick","onDoubleClick","onWheel","onDragOver","onDrop"]){
    let stopped=false,blocked=false;
    await h.send("section",key,{stopPropagation(){stopped=true},preventDefault(){blocked=true}});
    assert.ok(stopped);assert.equal(blocked,key==="onDragOver"||key==="onDrop");
  }
  for(const cancel of ["lost","escape"]){
    await h.send("move","onPointerDown");
    await h.send("move","onPointerMove",{clientX:-6000,clientY:6000});h.check();
    if(cancel==="lost")await h.send("move","onLostPointerCapture");
    else await h.send("section","onKeyDown",{key:"Escape"});
    assert.deepEqual(h.rect,saved);assert.equal(h.closed,0);
  }
  await h.send("section","onKeyDown",{key:"Escape"});
  assert.equal(h.closed,1);assert.equal(h.focus.at(-1),"toggle");
  await h.click("恢复面板位置和大小");assert.deepEqual(h.rect,start);
  h.pane="compact";h.pad=undefined;await h.render("compact");assert.equal(h.rect.width,286);
  await h.click("收起图层面板");assert.equal(h.closed,2);
});

for(const name of ["ProjectLayerPanel","ProjectOverlayPanel"])test(name+" keeps visible controls and expands one style editor without patching",async t=>{
  const comp=load(name),ids=["water","roads"];
  const model={projectId:"x",phase:"ready",revision:1,dirty:false,editable:true,patch:assert.fail,save:assert.fail,move:assert.fail,
    layers:ids.map(id=>({id,name:id,color:"#445566",opacity:0,visible:false,geometry_types:["Point"],feature_count:1}))};
  let tree;
  const render=mount(t,()=>{tree=all(comp({model,labels:ids.map(key=>({key,label:key}))}));return null});
  const control=label=>tree.find(n=>n.props["aria-label"]===label).props;
  const editors=()=>tree.filter(n=>n.type==="div" && n.props.hidden===false);
  await render();assert.equal(editors().length,0);assert.equal(control("water可见").checked,false);
  for(const id of ids){
    await act(()=>control(id+"样式").onClick());assert.equal(control(id+"样式")["aria-expanded"],true);
    assert.equal(editors().length,1);assert.equal(control(id+"不透明度").value,0);
    await render();assert.equal(control(id+"样式")["aria-expanded"],true);
  }
  assert.equal(control("water样式")["aria-expanded"],false);
});
