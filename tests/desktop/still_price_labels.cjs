// node --test tests/desktop/still_price_labels.cjs (from repository root)
// Real hooks and JSX only; no Electron, credentials, network, billing or persistent state.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path");
const frontend = path.resolve("desktop/frontend");
const source = path.resolve(__dirname, "../../desktop/frontend/src/features");
const dep = id => require(path.join(frontend,"node_modules",id));
const React = dep("react"), ts = dep("typescript"), {createRoot} = dep("react-dom/client");
const doc = {nodeType:9, documentElement:{nodeName:"HTML"}, addEventListener(){}, removeEventListener(){}};
global.document = doc;
global.window = Object.assign(new EventTarget(), {document:doc, HTMLIFrameElement:class {},
  requestAnimationFrame:fn=>fn(), setTimeout:()=>1, clearTimeout(){}, setInterval:()=>1, clearInterval(){}});
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = cb => React.act(async () => { await cb(); });
const text = n => Array.isArray(n) ? n.map(text).join("") : n?.props ? text(n.props.children) :
  typeof n === "number" || typeof n === "string" ? String(n) : "";
const all = n => Array.isArray(n) ? n.flatMap(all) : n?.props ? [n,...all(n.props.children)] : [];
const cache = new Map();
function load(file,deps={}) {
  if (!cache.has(file)) {
    const dir = file === "studio/whiteLayerScene.ts" ? path.join(frontend,"src/features") : source;
    const body = fs.readFileSync(path.join(dir,file),"utf8");
    const {outputText} = ts.transpileModule(body,{fileName:file,compilerOptions:{
      module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,
    }});
    cache.set(file,outputText);
  }
  const env = {...deps, react:React, "react/jsx-runtime":dep("react/jsx-runtime"), "lucide-react":dep("lucide-react"),
    "../../components/ui":{AppleButton:"button"}};
  const result = {};
  new Function("require","exports",cache.get(file))(id=>{
    assert.ok(Object.hasOwn(env,id),"Unexpected dependency "+id); return env[id];
  },result);
  return result;
}
async function mount(t,render) {
  const root = createRoot({nodeType:1,nodeName:"DIV",tagName:"DIV",ownerDocument:doc,addEventListener(){}});
  function Probe() {render();return null;}
  t.after(()=>act(()=>root.unmount()));
  await act(()=>root.render(React.createElement(Probe)));
}
const nb3 = "gemini-nano-banana-3", lite = "gemini-3.1-flash-lite-image";
const device = () => {
  const state = {activeProjectId:"example",lockedTargetPlot:null,settingsOpen:false,fusedPlots:[],
    mvtRevision:1,showOsmContext:false,urbanDrawLastPaidAt:0,refreshUrbanDrawState:async()=>{},refreshJobs:async()=>{}};
  const useStudioStore = selector => selector ? selector(state) : state;
  useStudioStore.getState = ()=>state;
  return {useStudioStore};
};
async function stage(t,provider="gemini") {
  const state={sent:[],mode:"succeeded",fields:{}};
  const target={plot_id:"P",name:"Synthetic"};
  const api={
    apiGet:async url=>url.endsWith("/stage15/config")?{scene_spec_version:1,
      image_provider_status:{effective_provider:provider,gemini_configured:provider==="gemini",
        effective_label:"Fixture",gemini_model:nb3},gallery:[]}: {},
    apiPost:async (url,body)=>{
      assert.ok(url.endsWith("/render"));state.sent.push(body);
      if(state.mode==="timeout") throw new Error("synthetic timeout");
      if(state.mode==="immediate") return {image_url:"/output/test-immediate.png",...state.fields};
      return {job_id:"test"+state.sent.length};
    },
    streamSSE:(url,_,onEvent)=>{
      const n=state.sent.length;
      const result={engine:provider,engine_label:"Fixture",project_id:"example",image_url:"/output/test-"+n+".png",
        output_path:"test-"+n+".png",...state.fields};
      queueMicrotask(()=>onEvent({status:state.mode,result,error:state.mode==="succeeded"?undefined:"synthetic timeout"}));
      return new AbortController();
    },
    appendCacheBust:v=>v,buildApiUrl:v=>v,
  };
  const {useVisualStudio}=load("studio/useVisualStudio.ts",{
    "../../services/apiClient":api,"../../store/useStudioStore":device(), "../../utils/metrics":{},
    "../studioFeature":{useTargetPlot:()=>target,useActiveStreams:()=>({trackStream:c=>c,releaseStream(){}})},
    "../../components/projectLayers/useProjectLayers":{useProjectLayers:()=>({phase:"loading",layers:[],revision:null})},
    "./whiteLayerScene":load("studio/whiteLayerScene.ts"),
  });
  await mount(t,()=>{state.ui=useVisualStudio(false);});
  state.submit=async fields=>{
    state.fields=fields;
    await act(()=>{state.ui.setGenerationMode("text_only");state.ui.setAigcPrompt("example");});
    await act(()=>state.ui.handleDispatchControlNetRender());
    return state.ui.aigcFeedback;
  };
  return state;
}
async function nano(t,turns=[],price={usd:0.0336,cny_ref:0.24}) {
  const d={sent:[],mode:"cancelled"};
  const make=(id,label,levels,pricing)=>({id,short_label:label,resolutions:levels,pricing,capabilities:["generate"],
    thinking_levels:["minimal"],default_thinking:"minimal",supports_search_grounding:false});
  const catalog={configured:true,image_models:[make(nb3,"Model A",["1K","4K"],{"1K":price}),
    make(lite,"Model B",["1K"],{"1K":{usd:0.1,cny_ref:0.7}})],site_views:[],aspect_ratios:["16:9"],usd_to_cny_ref:7.25};
  const api={
    apiGet:async url=>{
      if(url.endsWith("/catalog")) return catalog;
      if(url.endsWith("/sessions"))return {sessions:[{title:"Test",id:"canvas",turns}]};
      assert.ok(url.includes("/system/jobs/"));
      if(d.mode==="succeeded"){
        const turn={id:"latest",kind:"image",mode:"generate",model:lite,created_at:new Date(0).toISOString(),
          image_size:"1K",image_url:"/synthetic/preview.png",charged_yuan:"0.1234",
          cost_estimate:{usd:0.0336,cny_ref:0.24},balance_yuan:"77.7777"};
        turns=[turn]; return {job:{category:"nano_banana",status:"succeeded",result:{session_id:"canvas",turn}}};
      }
      return {job:{category:"nano_banana",status:d.mode,error:"synthetic failure"}};
    },
    apiPost:async (url,b)=>{
      assert.ok(url.endsWith("/generate-image")); d.sent.push(b);
      if(d.mode==="timeout") throw new Error("synthetic timeout");
      return {job_id:"test"};
    },
    buildApiUrl:v=>v,
  };
  const thinkingPricing = load("nanoBanana/thinkingPricing.ts");
  const inspector=load("nanoBanana/NanoBananaInspector.tsx",{"./thinkingPricing":thinkingPricing});
  const {NanoBananaStudio}=load("nanoBanana/NanoBananaStudio.tsx",{
    "../../services/apiClient":api,"../../store/useStudioStore":device(),"../studioFeature":{StudioFeatureSlots:"slots"},
    "./MaskInpaintModal":{},"./NanoBananaInspector":inspector,"./SvgPreviewModal":{},"./ImageLightbox":{},"./mediaActions":{},
    "./thinkingPricing":thinkingPricing,
  });
  await mount(t,()=>{
    const value=NanoBananaStudio({tab:"image",stageTarget:{},inspectorTarget:{}}).props;
    d.body=value.stage;
    d.ctrl=all(value.inspector).find(n=>n.type===inspector.NanoBananaInspector).props;
  });
  d.inspector=()=>text(inspector.NanoBananaInspector(d.ctrl));
  d.find=id=>all(d.body).find(n=>n.props["data-testid"]===id).props;
  d.cards=()=>all(d.body).filter(n=>n.type==="article").map(text);
  return d;
}
test("Stage 15: no fixed quote per model, input or resolution; no pretend free SD",async t=>{
  const c=await stage(t);
  for(const [model,size,mode] of [[nb3,"1K","gis_guided"],[nb3,"2K","photo_guided"],[lite,"1K","text_only"]]){
    await act(()=>{c.ui.setSelectedGeminiModel(model);c.ui.setImageSize(size);c.ui.setGenerationMode(mode);});
    assert.doesNotMatch(c.ui.estimatedUnitCostLabel,/¥|\/张/);
    assert.match(c.ui.estimatedUnitCostLabel,/暂无可靠总价/);
  }
  const sd=await stage(t,"sd_webui");
  assert.doesNotMatch(sd.ui.estimatedUnitCostLabel,/¥|免费/);
  const empty=await stage(t,"unconfigured");
  assert.match(empty.ui.estimatedUnitCostLabel,/尚未连接/);
  assert.equal(c.sent.length+sd.sent.length+empty.sent.length,0);
});
test("Stage 15: charged-only, reported zero, missing and invalid are distinct; no new requests",async t=>{
  const c=await stage(t);
  for(const [fields,label] of [
    [{charged_yuan:"0.3179"},/实扣 ¥0\.3179/],
    [{charged_yuan:"0.0000",balance_yuan:"77.7777"},/实扣 ¥0\.0000/],
    [{charged_yuan:0},/实扣 ¥0/],
    [{balance_yuan:"77.7777"},/未收到扣费回执/],
    [{charged_yuan:"bad",balance_yuan:"77.7777"},/未收到扣费回执/],
    [{charged_yuan:-2},/未收到扣费回执/],
    [{charged_yuan:true},/未收到扣费回执/],
    [{charged_yuan:"0.12345"},/未收到扣费回执/],
  ]) {
    const before=c.sent.length;
    const msg=await c.submit(fields);
    assert.equal(c.sent.length,before+1);
    assert.equal(c.ui.aigcFeedbackTone,"success");
    assert.match(msg,label);
    assert.doesNotMatch(msg,/77\.7777|bad|\/张/);
  }
  assert.equal(c.ui.renderGallery.length,8);
});
test("Stage 15: a failed or cancelled submission is not a free or successful render",async t=>{
  const c=await stage(t);
  for(const status of ["failed","cancelled"]){
    c.mode=status;
    const msg=await c.submit({});
    assert.equal(c.ui.aigcFeedbackTone,"error");
    assert.doesNotMatch(msg,/实扣|免费|未扣费|生成完成/);
    assert.match(msg,/核对账单/);
  }
  assert.equal(c.sent.length,2);
  assert.equal(c.ui.renderGallery.length,0);
});
test("Nano: only the catalog labels a supported base output price, never a checkout estimate",async t=>{
  const d=await nano(t);
  assert.match(d.inspector(),/基础出图参考价/);
  assert.match(d.inspector(),/不含输入/);
  assert.match(d.inspector(),/1K ¥0\.24/);
  assert.match(d.inspector(),/1K ¥0\.70/);
  assert.match(d.inspector(),/4K 暂无基价/);
  for(const size of ["1K","4K"]){
    await act(()=>d.ctrl.onSelectImageSize(size));
    assert.doesNotMatch(text(d.body),/约 \$|¥0\.24|¥0\.70/);
    assert.match(text(d.body),/暂无可靠总价/);
  }
  await act(()=>d.ctrl.onSelectModel(lite));
  assert.equal(d.ctrl.imageSize,"1K");
  assert.equal(d.sent.length,0);
});
test("Nano: an incomplete price row cannot become a precise-looking amount",async t=>{
  for(const price of [{usd:0.052},{usd:-1,cny_ref:0.24},{usd:0.2,cny_ref:NaN}]){
    const d=await nano(t,[],price);
    assert.match(d.inspector(),/1K 暂无基价/);
    assert.doesNotMatch(d.inspector(),/NaN|¥0\.24/);
  }
});
test("Nano: history uses only the explicit receipt, never the quote or previous balance",async t=>{
  const inputs=[{charged_yuan:"0.3179"},{charged_yuan:"0.0000"},{charged_yuan:0},{},
    {charged_yuan:"bad"},{status:"pending"},{status:"failed"},{status:"interrupted"}];
  const d=await nano(t,inputs.map((fields,i)=>({id:"t"+i,kind:"image",mode:"generate",model:nb3,image_size:"1K",
    image_url:i<5?"/synthetic/img.png":undefined,created_at:new Date(0).toISOString(),
    cost_estimate:{usd:0.0336,cny_ref:0.24},balance_yuan:"77.7777",...fields})));
  const cards=d.cards();
  assert.equal(cards.length,inputs.length);
  assert.match(cards[0],/实扣 ¥0\.3179/);
  assert.match(cards[1],/实扣 ¥0\.0000/);
  assert.match(cards[2],/实扣 ¥0/);
  for(const c of cards)assert.doesNotMatch(c,/¥0\.24|77\.7777|bad|免费|未扣费/);
  for(const c of cards.slice(3))assert.doesNotMatch(c,/实扣/);
  assert.match(cards[3],/未收到扣费回执/);
  assert.match(cards[5],/费用待确认/);
});
test("Nano: submitted image cancellation warns before a retry, without changing the request",async t=>{
  const d=await nano(t);
  await act(()=>d.ctrl.onSelectModel(lite));
  await act(()=>d.find("nb-prompt-input").onChange({target:{value:"synthetic"}}));
  await act(()=>d.find("nb-generate-btn").onClick());
  assert.equal(d.sent.length,1);
  const [b]=d.sent;
  assert.equal(b.model,lite);assert.equal(b.image_size,"1K");assert.equal(b.enable_search_grounding,false);
  assert.match(text(d.body),/已发出的请求可能计费/);
  assert.doesNotMatch(text(d.body),/免费|未扣费/);
});

test("Stage 15: immediate response and submit timeout don't invent a quote or resubmit",async t=>{
  const c=await stage(t);
  c.mode="immediate";
  assert.match(await c.submit({charged_yuan:"0.0912"}),/实扣 ¥0\.0912/);
  assert.match(await c.submit({}),/未收到扣费回执/);
  assert.equal(c.ui.renderGallery.length,2);
  c.mode="timeout";
  const failed=await c.submit({});
  assert.match(failed,/synthetic timeout/);
  assert.match(failed,/核对账单/);
  assert.doesNotMatch(failed,/免费|未扣费|实扣/);
  assert.equal(c.ui.aigcFeedbackTone,"error");
  assert.equal(c.ui.renderGallery.length,2);
  assert.equal(c.sent.length,3);
});
test("Nano: completed job refreshes the actual receipt, not the quoted price or a stale balance",async t=>{
  const d=await nano(t);
  d.mode="succeeded";
  await act(()=>d.ctrl.onSelectModel(lite));
  await act(()=>d.find("nb-prompt-input").onChange({target:{value:"synthetic"}}));
  await act(()=>d.find("nb-generate-btn").onClick());
  assert.equal(d.sent.length,1);
  assert.equal(d.cards().length,1);
  assert.match(d.cards()[0],/实扣 ¥0\.1234/);
  assert.doesNotMatch(d.cards()[0],/¥0\.24|77\.7777/);
});
test("Nano: failed job and unconfirmed POST keep the cause, never rebill or assume free",async t=>{
  for(const mode of ["failed","timeout"]){
    const d=await nano(t);
    d.mode=mode;
    await act(()=>d.find("nb-prompt-input").onChange({target:{value:"synthetic"}}));
    await act(()=>d.find("nb-generate-btn").onClick());
    assert.equal(d.sent.length,1);
    assert.match(text(d.body),/synthetic (failure|timeout)/);
    assert.match(text(d.body),/核对账单/);
    assert.doesNotMatch(text(d.body),/未扣费|免费|实扣/);
  }
});
