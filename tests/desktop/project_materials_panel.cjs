// Real React callbacks in a headless test root. No network, actual project or file picker.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../desktop/frontend");
const dep = name => require(path.join(root, "node_modules", name));
const ts = dep("typescript");
const React = dep("react");
const {createRoot} = dep("react-dom/client");
const doc = {nodeType:9, addEventListener(){}, removeEventListener(){}, documentElement:{nodeName:"HTML"}};
global.document = doc;
global.window = {document:doc,HTMLIFrameElement:class {}};
global.IS_REACT_ACT_ENVIRONMENT = true;
const act = fn => React.act(async () => {await fn();});
function load(file,deps) {
  const src = fs.readFileSync(path.join(root,"src",file),"utf8");
  const {outputText} = ts.transpileModule(src,{fileName:file, compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,
  }});
  const imports = {react:React,"react/jsx-runtime":dep("react/jsx-runtime"),"lucide-react":{},...deps};
  const exports = {};
  new Function("require","exports",outputText)(id => {
    assert.ok(Object.hasOwn(imports,id),"Unexpected dependency: "+id);
    return imports[id];
  },exports);
  return exports;
}
function all(el) {
  if (Array.isArray(el)) return el.flatMap(all);
  return el?.props ? [el,...all(el.props.children)] : [];
}
function deferred() {
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {promise,resolve};
}
function mount(t, component) {
  const tree = createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:doc,addEventListener(){}});
  t.after(()=>act(()=>tree.unmount()));
  return (key) => act(()=>tree.render(React.createElement(component,{key})));
}

const url="/api/v1/project-materials";
const base={id:"a".repeat(32),name:"总图.pdf",kind:"pdf",size_bytes:4,sha256:"b".repeat(64),upload_status:"stored",
  parse_status:"parsed",ai_status:"disconnected",total_units:3,processed_units:3,text_units:2,character_count:4,
  image_units:0,failed_units:0,truncated:false};
const file=new File(["mock"],"总图.pdf");
function visible(tree) {
  if (Array.isArray(tree)) return tree.map(visible).join("");
  if (tree?.props) return tree.props.hidden ? "" : visible(tree.props.children);
  return typeof tree==="string" || typeof tree==="number" ? String(tree) : "";
}

async function panel(t, options={}) {
  const h={project:"north",reads:[],writes:[],searches:[],items:[],...options};
  const state=()=>({activeProjectId:h.project,inspectorOpen:h.inspectorOpen,setInspectorOpen:value=>{h.inspectorOpen=value}});
  const useStudioStore=Object.assign(select=>select(state()),{getState:state});
  const api={
    apiGet:async (path,query)=>{
      assert.ok(path===url || path===url+"/"+base.id || h.items.some(item=>path===url+"/"+item.id));
      h.reads.push([path,query]);
      return h.read ? h.read(path,query) : {project_id:query.project_id,items:h.items};
    },
    apiPost:async (path,body)=>{
      assert.equal(path,url+"/search");assert.deepEqual(Object.keys(body).sort(),["project_id","query"]);
      h.searches.push(body);
      return h.search();
    },
    apiUpload:async (path,form)=>{
      assert.equal(path,url+"/upload");
      assert.deepEqual([...form.keys()].sort(),["file","project_id"]);
      h.writes.push({file:form.get("file"),project:form.get("project_id")});
      return h.write ? h.write() : {project_id:h.project,duplicate:false,item:base};
    },
  };
  const {ProjectMaterialsPanel}=load("features/site/ProjectMaterialsPanel.tsx",{
    "../../store/useStudioStore":{useStudioStore},"../../services/apiClient":api,
  });
  const draw=mount(t,()=>{
    const host=ProjectMaterialsPanel({misplaced:h.misplaced,onTool:tool=>{h.tool=tool;},onDismiss:()=>{h.misplaced=false;}});
    assert.equal(host.key,h.project);
    h.tree=host.type(host.props);
    return null;
  });
  h.render=()=>draw(h.project);
  h.text=()=>visible(h.tree);
  h.control=name=>{
    const node=all(h.tree).find(el=>el.props["aria-label"]===name || el.props["data-testid"]===name);
    assert.ok(node,"Missing control: "+name);
    return node.props;
  };
  h.type=value=>act(()=>{h.control(phrase).onChange({currentTarget:{value}});});
  h.submit=()=>{h.control("检索项目资料").onSubmit({preventDefault(){}});};
  h.click=name=>act(()=>{h.control(name).onClick();});
  h.select=files=>act(()=>{h.control("material-file").onChange({currentTarget:{files,value:""}});});
  await h.render();
  return h;
}

test("explicit file bytes only; distinct storage, parse and AI states with no duplicate card",async t=>{
  const h=await panel(t);
  assert.deepEqual(h.reads,[[url,{project_id:"north"}]]);
  assert.equal(h.writes.length,0);
  assert.match(h.text(),/项目资料/);
  for(const files of [[],[file,file],[new File(["x"],"a.txt")],[new File([],"空.docx")],
    [{name:"too-big.pptx",size:20*1024**2+1}]]) await h.select(files);
  assert.equal(h.writes.length,0);
  await h.select([file]);
  assert.equal(h.writes[0].project,"north");
  assert.equal(await h.writes[0].file.text(),"mock");
  for(const term of ["原件已保存","已解析","AI 未接入","总图.pdf"]) assert.ok(h.text().includes(term),term);
  assert.equal(h.reads.length,1,"upload must not request text without a preview click");
  h.write=()=>({project_id:"north",duplicate:true,item:base});
  await h.select([new File(["mock"],"同内容.pdf")]);
  assert.match(h.text(),/已有相同内容/);
  assert.equal(all(h.tree).filter(el=>el.type==="article").length,1);
});

test("local preview preserves source numbers, Chinese and project scope",async t=>{
  for(const [kind,label] of [["pdf","第 3 页"],["docx","第 3 段"],["pptx","第 3 张幻灯片"]]){
    const item={...base,kind,name:"资料."+kind};
    const h=await panel(t,{items:[item]});
    h.read=()=>({project_id:"north",item,blocks:[{number:1,text:"规划",heading:kind==="docx"},{number:3,text:"保留",heading:false}]});
    await h.click("预览 "+item.name);
    assert.deepEqual(h.reads.at(-1),[url+"/"+item.id,{project_id:"north"}]);
    assert.match(h.text(),/规划/);
    await h.click("下一段文字");
    assert.ok(h.text().includes(label),label);
    assert.match(h.text(),/保留/);
    assert.equal(h.writes.length,0);
  }
});

test("a drop does not leak into GIS; slow uploads and old lists never populate the next project",async t=>{
  const pending=deferred();
  const h=await panel(t,{write:()=>pending.promise});
  let stopped=0,prevented=0;
  const event={dataTransfer:{files:[file]},preventDefault(){prevented++},stopPropagation(){stopped++}};
  await act(()=>{
    const card=h.control("project-materials");
    card.onDragOver(event);card.onDrop(event);card.onDrop(event);
  });
  assert.equal(stopped,3);assert.equal(prevented,3);assert.equal(h.writes.length,1);
  assert.equal(h.control("material-file").disabled,true);
  h.project="south";
  await h.render();
  await act(()=>pending.resolve({project_id:"north",item:base,duplicate:false}));
  assert.doesNotMatch(h.text(),/总图.pdf|原件已保存/);
  const late=deferred();
  const other=await panel(t,{read:(path,q)=>q.project_id==="north"?late.promise:{project_id:"south",items:[]}});
  other.project="south";await other.render();
  await act(()=>late.resolve({project_id:"north",items:[base]}));
  assert.doesNotMatch(other.text(),/总图.pdf/);
});

test("no success for mismatched, malformed or missing receipts; explicit refresh for recovery",async t=>{
  const h=await panel(t);
  for(const write of [()=>({project_id:"south",item:base,duplicate:false}),
    ()=>({project_id:"north",item:{...base,ai_status:"enabled"},duplicate:false}),
    ()=>{throw new Error("本地库不可用")}]){
    h.write=write;
    await h.select([file]);
    assert.match(h.text(),/请刷新/);
    assert.doesNotMatch(h.text(),/原件已保存/);
    assert.equal(h.control("material-file").disabled,true);
    await h.click("刷新项目资料");
    assert.equal(h.control("material-file").disabled,false);
  }
  assert.equal(h.writes.length,3);
});

test("image-only, failed, partial and empty are distinct from a fully parsed file",async t=>{
  for(const [status,label] of [["needs_ocr","待 OCR"],["failed","解析失败"],["partial","部分解析"],["no_text","未提取到文字"]]){
    const item={...base,parse_status:status,text_units:status==="partial"?1:0,character_count:status==="partial"?2:0,
      image_units:status==="needs_ocr"?3:0,failed_units:status==="failed"?3:0,truncated:status==="partial"};
    const h=await panel(t,{items:[item]});
    assert.ok(h.text().includes(label),h.text());
    assert.match(h.text(),/AI 未接入/);
    assert.equal(Boolean(all(h.tree).find(n=>n.props["aria-label"]==="预览 总图.pdf")),status==="partial");
  }
});

test("the original inspector is accessible without reparsing or uploading files",async t=>{
  const h=await panel(t,{misplaced:true});
  assert.match(h.text(),/请把文件拖到/);
  await h.click("打开街景与照片");
  assert.equal(h.tool,"street");assert.equal(h.inspectorOpen,true);
  h.inspectorOpen=false;await h.render();
  await h.click("打开文本提取");
  assert.equal(h.tool,"text");
  assert.equal(h.inspectorOpen,true);
  assert.equal(h.reads.length,1);
  assert.equal(h.writes.length,0);
});


const phrase="本地检索关键词";
function bodyHit(text="水系", overrides={}) {
  return {material_id:base.id,sha256:base.sha256,number:3,start:0,end:[...text].length,text,...overrides};
}

function found(hits=[bodyHit()], extra={}) {
  return {project_id:"north",hits,more:false,...extra};
}

test("only explicit local search returns a source; a verified click opens its real page, not preview position",async t=>{
  const item={...base,character_count:6};
  const h=await panel(t,{items:[item],search:()=>found([bodyHit("😀水系图")])});
  assert.match(h.text(),/可本地检索/);
  assert.match(h.text(),/AI 未接入/);
  await h.type("  水系  ");
  assert.deepEqual(h.searches,[]);
  await act(()=>{h.submit();h.submit();});
  assert.deepEqual(h.searches,[{project_id:"north",query:"水系"}]);
  assert.equal(h.writes.length,0);
  assert.equal(h.reads.length,1);
  assert.match(h.text(),/第 3 页/);
  assert.match(h.text(),/😀水系图/);
  h.read=()=>({project_id:"north",item,blocks:[{number:1,text:"总则",heading:false},{number:3,text:"😀水系图",heading:false}]});
  await h.click("source-"+base.id+"-3-0");
  assert.equal(h.control("预览 "+base.name)["aria-expanded"],true);
  assert.equal(h.control("下一段文字").disabled,true);
  assert.equal(h.control("material-source").children,"😀水系图");
  assert.equal(h.reads.length,2);
  await h.type("未命中");
  h.search=()=>found([]);
  await act(h.submit);
  assert.match(h.text(),/没有匹配/);
  assert.doesNotMatch(h.text(),/😀水系图/);
  assert.equal(h.writes.length,0);
});

test("empty, overlong, OCR and stale targets do not issue searches; only a new project can show its own result",async t=>{
  const wait=deferred();
  const item={...base,parse_status:"partial",image_units:1};
  const h=await panel(t,{items:[item],search:()=>wait.promise});
  assert.match(h.text(),/仅已提取部分可检索/);
  for(const term of [""," ","字".repeat(65),"x\u0000y"]){
    await h.type(term);await act(h.submit);
  }
  assert.equal(h.searches.length,0);
  await h.type("水系");await act(h.submit);
  assert.equal(h.searches.length,1);
  h.project="south";h.items=[];await h.render();
  await act(()=>wait.resolve(found()));
  assert.doesNotMatch(h.text(),/水系|总图\.pdf/);
  assert.equal(h.control(phrase).value,"");
  const empty=await panel(t,{items:[{...base,parse_status:"needs_ocr",image_units:3,text_units:0,character_count:0}]});
  assert.match(empty.text(),/无可检索文字/);
  await empty.type("水");await act(empty.submit);
  assert.equal(empty.searches.length,0);
});

test("timeout, wrong scope, hash, text or unit and overflow are never interpreted as zero matches",async t=>{
  const h=await panel(t,{items:[base]});
  for(const result of [
    ()=>{throw new Error("本地检索超时");},
    ()=>found([bodyHit()],{project_id:"south"}),
    ()=>found([bodyHit("水系",{sha256:"f".repeat(64)})]),
    ()=>found([bodyHit("水系",{number:99})]),
    ()=>found([bodyHit("水系",{start:1})]),
    ()=>found([bodyHit("错字")]),()=>found([bodyHit(),bodyHit()]),
    ()=>found(Array(21).fill(bodyHit())),
  ]){
    h.search=result;
    await h.type("水系");await act(h.submit);
    assert.match(h.text(),/刷新/);
    if(h.searches.length===1)assert.match(h.text(),/超时/);
    assert.doesNotMatch(h.text(),/没有匹配|错字|第 3 页/);
    await h.click("刷新项目资料");
  }
  assert.equal(h.searches.length,8);
  assert.equal(h.writes.length,0);
});

test("a search citation cannot be rebound to unrelated preview text even with the same file hash",async t=>{
  const h=await panel(t,{items:[base],search:()=>found()});
  await h.type("水系");await act(h.submit);
  h.read=()=>({project_id:"north",item:base,blocks:[{number:1,text:"前言",heading:false},{number:3,text:"不同",heading:false}]});
  await h.click("source-"+base.id+"-3-0");
  assert.match(h.text(),/无法核对|不匹配/);
  assert.doesNotMatch(h.text(),/不同/);
  assert.equal(h.writes.length,0);
});

test("identical display names resolve by immutable ID, digest and Unicode offset",async t=>{
  const text="😀"+"街".repeat(191)+"水系";
  const item={...base,id:"c".repeat(32),sha256:"d".repeat(64),text_units:1,character_count:194};
  const hit=bodyHit("水系",{material_id:item.id,sha256:item.sha256,start:192,end:194});
  const h=await panel(t,{items:[base,item],search:()=>found([hit])});
  await h.type("水系");await act(h.submit);
  const key="source-"+item.id+"-3-192";
  assert.match(visible(h.control(key).children),/dddddddddddd/);
  h.read=()=>({project_id:"north",item,blocks:[{number:3,text,heading:false}]});
  await h.click(key);
  assert.deepEqual(h.reads.at(-1),[url+"/"+item.id,{project_id:"north"}]);
  assert.equal(h.control("material-source").children,"水系");
});

test("a changed keyword clears old highlighting without another request; same-name previews are distinguishable",async t=>{
  const second={...base,id:"c".repeat(32),sha256:"d".repeat(64)};
  const h=await panel(t,{items:[base,second],search:()=>found()});
  assert.equal(h.control("预览 "+base.name+" · "+base.sha256.slice(0,12))["aria-expanded"],false);
  assert.equal(h.control("预览 "+second.name+" · "+second.sha256.slice(0,12))["aria-expanded"],false);
  await h.type("水系");await act(h.submit);
  h.read=()=>({project_id:"north",item:base,blocks:[{number:1,text:"前言",heading:false},{number:3,text:"水系",heading:false}]});
  await h.click("source-"+base.id+"-3-0");
  assert.equal(h.control("material-source").children,"水系");
  await h.type("新词");
  assert.ok(!all(h.tree).some(el=>el.props["data-testid"]==="material-source"));
  assert.equal(h.searches.length,1);
  assert.equal(h.writes.length,0);
});

test("image with extracted folio is partial, not a failed document or an OCR claim",async t=>{
  const item={...base,parse_status:"partial",text_units:1,processed_units:1,total_units:1,character_count:1};
  const h=await panel(t,{items:[item]});
  assert.match(h.text(),/有大图页只提取到页码/);
  assert.match(h.text(),/部分解析/);
  assert.equal(h.control(phrase).disabled,false);
});
