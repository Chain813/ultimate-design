// Real React updates with in-memory API responses. node --test tests/desktop/strategy_evidence.cjs
const assert=require("node:assert/strict"), {test}=require("node:test");
const fs=require("node:fs"), path=require("node:path");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep=id=>require(path.join(frontend,"node_modules",id));
const ts=dep("typescript"),React=dep("react"),{createRoot}=dep("react-dom/client");
global.document={nodeType:9,addEventListener(){},documentElement:{nodeName:"HTML"}};
global.window=Object.assign(new EventTarget(),{document,HTMLIFrameElement:class{}});
global.IS_REACT_ACT_ENVIRONMENT=true;
const act=fn=>React.act(async()=>{await fn();});
function load(file,deps={}){
  const source=fs.readFileSync(path.join(frontend,"src/features/strategy",file),"utf8");
  const js=ts.transpileModule(source,{fileName:file,compilerOptions:{
    target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
  const mod={},imports={"react":React,"react/jsx-runtime":dep("react/jsx-runtime"),...deps};
  new Function("require","exports",js)(key=>imports[key]||{},mod);
  return mod;
}
const a={project_id:"one",target_plot_id:"1",target_plot_name:"同名"};
const turn={role_key:"resident",round:1,speech:"已确认的模拟发言",rag_citations:[{source:"材料",clause:"摘要"}]};
const row={id:"r",problem:"本地输入",goal:"改善",strategy:"措施",indicator:"待定",stakeholder:"居民"};
const owned={status:"ok",evidence_status:"owned",...a,dialogues:[turn],design_basis:"A 的文本",
  matrix_rows:[row],design_brief:"A 的纲要",consensus_radar:[0,20,40,60,80]};
async function fixture(t,read=async()=>({status:"ok",evidence_status:"empty",...a})){
  const c={writes:[],streams:[],read},store={settingsOpen:false,activeProjectId:"one"};
  const useStudioStore=f=>f?f(store):store;
  useStudioStore.getState=()=>store;
  const hook=load("useStrategyStudio.ts",{
    "../../store/useStudioStore":{useStudioStore},
    "../studioFeature":{useTargetPlot:()=>store.lockedTargetPlot,useActiveStreams:()=>({
      trackStream:x=>x,releaseStream:()=>{}})},
    "../../services/apiClient":{
      apiGet:(url,scope)=>c.read(url,scope),
      apiPut:async(url,body)=>{c.writes.push(body);return c.save?c.save(body):{};},
      streamSSE:(url,body,event,done,error)=>{
        const ctrl=new AbortController();c.streams.push({url,body,event,done,error,ctrl});return ctrl;
      },
    },
  }).useStrategyStudio;
  const root=createRoot({nodeType:1,tagName:"DIV",nodeName:"DIV",ownerDocument:document,addEventListener(){}});
  function Probe(){ c.view=hook({tab:"negotiation"});return null; }
  c.select=async(projectId="one",id="1")=>{
    store.activeProjectId=projectId;
    store.lockedTargetPlot={name:"同名",plot_id:id};
    store.fusedPlots=id?[store.lockedTargetPlot]:[];
    await act(()=>root.render(React.createElement(Probe)));
  };
  c.start=async()=>{await act(()=>c.view.handleStartStage07Negotiation());return c.streams.at(-1);};
  t.after(()=>act(()=>root.unmount()));
  await c.select();
  return c;
}
function empty(s){
  assert.equal(s.stage06Sections.design_basis,"");assert.equal(s.designBrief,"");
  assert.deepEqual(s.debateTurns,[]);assert.deepEqual(s.strategyMatrix,[]);
  assert.deepEqual(s.consensusScores.final,[]);
}
function send(c,kind,extra={}){c.event({type:kind,...a,...extra},kind);}
test("no run, unowned, failed, and mismatched data are not proof; empty score is not 0%",async t=>{
  const c=await fixture(t);
  empty(c.view);
  const {NegotiationPanel}=load("NegotiationPanel.tsx");
  const text=x=>Array.isArray(x)?x.map(text).join(""):x?.props?text(x.props.children):String(x??"");
  assert.doesNotMatch(text(NegotiationPanel(c.view)),/综合共识\s*0%|同步至空间/);
  c.read=async()=>owned;await c.select("two");empty(c.view);
  c.read=async()=>({...owned,evidence_status:"unbound"});await c.select();empty(c.view);
  c.read=async()=>{throw Error("offline");};await c.select("two");empty(c.view);
  await c.select("two","");await act(()=>c.view.handleSaveStrategyMatrix());assert.equal(c.writes.length,0);
});
test("owned data survives, malformed radar and stale same-name parcels cannot transfer",async t=>{
  const c=await fixture(t,async()=>owned);
  assert.equal(c.view.designBrief,"A 的纲要");assert.deepEqual(c.view.consensusScores.final,[0,20,40,60,80]);
  await c.select("one","2");empty(c.view);
  c.read=async()=>({...owned,consensus_radar:[null,1,2,3,4]});await c.select();
  assert.deepEqual(c.view.consensusScores.final,[]);
  assert.equal(c.view.strategyMatrix[0].strategy,row.strategy);
});
test("late GET and stream cannot change the next project; local drafts are scope-only",async t=>{
  const pending=[];
  const c=await fixture(t,()=>new Promise(ok=>pending.push(ok)));
  await act(()=>{
    c.view.setStrategyMatrix([row]);c.view.setDesignBrief("手动纲要");
    c.view.setStage06Sections(p=>({...p,design_basis:"手改"}));
  });
  const old=await c.start();
  await c.select("two");empty(c.view);assert.ok(old.ctrl.signal.aborted);
  await act(()=>{pending.forEach(f=>f(owned));send(old,"agent_speech",turn);old.done();});
  empty(c.view);assert.equal(c.writes.length,0);
  c.read=async()=>owned;await c.select();
  assert.equal(c.view.designBrief,"手动纲要");assert.equal(c.view.stage06Sections.design_basis,"手改");
  assert.equal(c.view.strategyMatrix[0].problem,row.problem);
});
test("empty EOF, failed stream and missing scores never invent success, percentages or brief",async t=>{
  const c=await fixture(t);
  let s=await c.start();await act(s.done);
  assert.doesNotMatch(c.view.debateStreamLog,/已完成|已同步/);assert.deepEqual(c.view.consensusScores.final,[]);
  s=await c.start();await act(()=>{send(s,"agent_speech",turn);s.error(Error("断开"));});
  assert.match(c.view.debateStreamLog,/断开/);assert.deepEqual(c.view.debateTurns,[]);
  s=await c.start();await act(()=>{
    send(s,"round_start",{round:1});send(s,"agent_speech",turn);
    send(s,"round_consensus",{scores:{},overall_consensus:null});
    send(s,"final_summary",{matrix_rows:[row],dialogues:[turn],brief_status:"unavailable",consensus_radar:{}});
    s.done();
  });
  assert.equal(c.view.debateTurns[0].content,turn.speech);assert.equal(c.view.designBrief,"");
  assert.match(c.view.debateStreamLog,/纲要/);assert.doesNotMatch(c.view.debateStreamLog,/已同步|null%/);
  assert.deepEqual(c.view.consensusScores.final,[]);
});
test("Stage06 failure never overwrites user text, verified done supplies a real result",async t=>{
  const c=await fixture(t);
  await act(()=>c.view.setStage06Sections(p=>({...p,design_basis:"保留"})));
  await act(()=>c.view.handleGenerateStage06Section("design_basis"));
  const first=c.streams.at(-1);await act(()=>first.error(Error("失败")));
  assert.equal(c.view.stage06Sections.design_basis,"保留");
  await act(()=>c.view.handleGenerateStage06Section("design_concept"));
  const next=c.streams.at(-1);
  await act(()=>{send(next,"done",{section:"design_concept",content:"实际生成"});next.done();});
  assert.equal(c.view.stage06Sections.design_concept,"实际生成");
});
test("save requires scoped matching acknowledgement and never overwrites later edits",async t=>{
  const c=await fixture(t);
  await act(()=>{c.view.setStrategyMatrix([row]);c.view.setDesignBrief("手动编辑");});
  await act(()=>c.view.handleSaveStrategyMatrix());
  assert.equal(c.writes[0].project_id,"one");assert.equal(c.writes[0].design_brief,"手动编辑");
  assert.doesNotMatch(c.view.matrixFeedback,/已保存|已持久化/);
  let finish; c.save=b=>new Promise(ok=>{finish=()=>ok({status:"ok",saved:true,...b});});
  let promise;await act(()=>{promise=c.view.handleSaveStrategyMatrix();});
  await act(()=>c.view.setStrategyMatrix([{...row,problem:"更新后的输入"}]));
  await act(()=>{finish();return promise;});assert.equal(c.view.strategyMatrix[0].problem,"更新后的输入");
  await act(()=>{promise=c.view.handleSaveStrategyMatrix();});
  await c.select("two");await act(()=>{finish();return promise;});empty(c.view);
  assert.doesNotMatch(c.view.matrixFeedback||"",/已保存|已持久化/);
});
test("mismatched, malformed or interrupted final frames cannot claim completion",async t=>{
  const c=await fixture(t);
  for(const patch of [{target_plot_id:"2"}, {matrix_rows:[{}]}, {dialogues:[null]}]){
    const s=await c.start();
    await act(()=>{
      send(s,"final_summary",{dialogues:[turn],matrix_rows:[row],design_brief:"错误",brief_status:"generated",...patch});
      s.done();
    });
    assert.match(c.view.debateStreamLog,/未完成/);empty(c.view);
  }
  const s=await c.start();
  await act(()=>{
    send(s,"final_summary",{dialogues:[turn],matrix_rows:[row],design_brief:"中断",brief_status:"generated"});
    s.error(Error("连接中断"));
    s.done();
  });
  empty(c.view);assert.match(c.view.debateStreamLog,/连接中断/);
});
test("new blank rows are not evidence; matrix-only save must not re-submit a generated brief",async t=>{
  const c=await fixture(t,async()=>owned);
  await act(()=>c.view.setStrategyMatrix([{...row,problem:"",goal:"",strategy:"",indicator:"",stakeholder:""}]));
  await act(()=>c.view.handleSaveStrategyMatrix());assert.equal(c.writes.length,0);
  await act(()=>c.view.setStrategyMatrix([row]));
  c.save=b=>({status:"ok",saved:true,...b,target_plot_id:"2"});
  await act(()=>c.view.handleSaveStrategyMatrix());
  assert.equal("design_brief" in c.writes[0],false);assert.ok(c.view.matrixEdited);
  assert.match(c.view.matrixFeedback,/未确认/);
});
