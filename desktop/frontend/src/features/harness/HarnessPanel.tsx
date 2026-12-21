import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { ChevronDown, ChevronUp, Redo2, Undo2, X } from "lucide-react";
import type { MapViewportPadding } from "../../components/SpatialMap3D";
import {
  buildingReviewTemplate, emptyHistory, evidenceRequest, getView, initialView, invalidate, manualProposal, modeTitles, opLabel, requireMatch,
  sameTask, saveRequest, skillTitles, transition,
  type Draft, type Edit, type ObjectRef, type Project, type Receipt, type Run, type Summary, type View,
} from "./contract";
import { locateOverlay, overlayFeatures, type HarnessOverlay } from "./overlay";
import { createRun, discover, download, getRun, post, savedRuns, type Discovery, type Evidence } from "./runClient";
import {
  ActionList, AddAction, Inspector, Metrics, Options, StatusLine, StreetList,
  button, hint, primary, reasons, row, section,
} from "./HarnessControls";
import { TaskBrief, type BriefRef } from "./TaskBrief";
import { NeighborhoodPanel } from "./NeighborhoodPanel";
import { DraftBuilderPane } from "./DraftBuilderPane";
import { LightEditorPane } from "./LightEditorPane";
import { SpatialToolboxPane } from "./SpatialToolboxPane";
import { ProposalTreePane } from "./ProposalTreePane";
import { DiagnosisPane } from "./DiagnosisPane";
import { RulesCheckPane } from "./RulesCheckPane";
import { EvidenceLoopPane, type MaterialJumpRequest } from "./EvidenceLoopPane";
import { MassingPane } from "./MassingPane";
import { DeliveryLoopPane } from "./DeliveryLoopPane";
import { EcosystemPane } from "./EcosystemPane";
import { registerProposalTreeNode } from "./sp1Client";

export type WorkstationSection = "r0" | "r1" | "draft" | "editor" | "toolbox" | "diag" | "rules" | "evidence" | "massing" | "delivery" | "ecosystem" | "tree";

const WORKSTATION_TABS: Array<[WorkstationSection, string]> = [
  ["r0", "拆改留/街段"],
  ["r1", "生活圈"],
  ["draft", "进场草案"],
  ["editor", "轻编辑"],
  ["toolbox", "工具箱"],
  ["diag", "定量诊断"],
  ["rules", "规范校核"],
  ["evidence", "证据闭环"],
  ["massing", "体块推敲"],
  ["delivery", "成果交付"],
  ["ecosystem", "协商与教学"],
  ["tree", "方案树"],
];

type Props={
  project:Project;
  briefScope?:string;
  briefDraft?:BriefRef;
  initialSection?:WorkstationSection;
  map:MapLibre;
  padding?:MapViewportPadding;
  onOverlay:(value:HarnessOverlay|null)=>void;
  close:()=>void;
};

function EvidenceCard({item}:{item:Evidence}) {
  const facts=item.facts ?? item.approved_facts ?? item.evidence;
  return <div className="rounded-xl bg-white/80 p-2 text-[11px]" role="status">
    <StatusLine status={item.status} reason={item.reason_code}/>
    <p>本地证据 · {item.evidence_refs?.join("、") || "缺少有效引用，需补查"}</p>
    {facts!=null && <details><summary className="cursor-pointer">核对原始字段</summary>
      <pre className="whitespace-pre-wrap break-all">{JSON.stringify(facts,null,2)}</pre></details>}
  </div>;
}

export function HarnessPanel({project,map,padding,onOverlay,close,briefScope,briefDraft,initialSection="r0"}:Props) {
  const panel=useRef<HTMLElement>(null);
  const scroll=useRef<HTMLDivElement>(null);
  const [sectionTab,setSectionTab]=useState<WorkstationSection>(initialSection);
  const [compiledSiteData,setCompiledSiteData]=useState<{label:string;data:object}|null>(null);
  const [compiledSurvey,setCompiledSurvey]=useState<{name:string;data:object}|null>(null);
  const [treeRefresh,setTreeRefresh]=useState(0);
  const [backfillTargetRef,setBackfillTargetRef]=useState("");
  const [materialJump,setMaterialJump]=useState<MaterialJumpRequest|null>(null);
  const [fold,setFold]=useState(false);
  const [skills,setSkills]=useState<Discovery>();
  const [saved,setSaved]=useState<Summary[]>([]);
  const [run,setRun]=useState<Run>();
  const [view,setView]=useState<View>("base");
  const [picked,setPicked]=useState("");
  const [evidence,setEvidence]=useState<{ref:string;item:Evidence}>();
  const [edits,setEdits]=useState(emptyHistory);
  const [confirmed,setConfirmed]=useState(false);
  const [confirmLeave,setConfirmLeave]=useState(false);
  const [error,setError]=useState("");
  const [briefError,setBriefError]=useState("");
  const [busy,setBusy]=useState("");
  const flight=useRef<AbortController|null>(null);
  const {drafts,selected}=edits.present;
  const diagnosis=run?.skill_id==="street_diagnosis";
  const manual=run?.mode==="manual" && !diagnosis;
  const fixture=run?.mode==="fixture";
  const locked=!!(run?.saved || run?.archive_only);
  const stale=run?.status==="stale";
  const current=run && getView(run,view);
  const result=diagnosis ? run?.preview : run?.composite;
  const save=run && saveRequest(run,result,selected);
  const source=run?.feature_catalog.find(f=>f.feature_ref===picked);
  const data=useMemo(()=>overlayFeatures(run,current),[run,current]);

  // This component is keyed by project, version, boundary and map workspace.
  useLayoutEffect(()=>()=>{flight.current?.abort();flight.current=null;},[]);
  useEffect(()=>{
    setSectionTab(initialSection);
  },[initialSection]);
  useEffect(()=>{
    if (run || sectionTab!=="r0") return;
    const ctrl=new AbortController();
    discover(ctrl.signal).then(r=>{if(!ctrl.signal.aborted) setSkills(r);})
      .catch(()=>{if(!ctrl.signal.aborted) setError("推演服务未就绪。请核对程序版本后重新打开。");});
    savedRuns(ctrl.signal).then(r=>{if(!ctrl.signal.aborted) setSaved(r.items || []);})
      .catch(()=>{if(!ctrl.signal.aborted) setError("暂时无法读取已另存任务。");});
    return ()=>ctrl.abort();
  },[run,sectionTab]);
  const pick=useCallback((ref:string)=>{
    setFold(false);setPicked(ref);setEvidence(undefined);
    if (ref) scroll.current?.scrollTo({top:0});
  },[]);
  useLayoutEffect(()=>{
    if (sectionTab!=="r0") return;
    onOverlay(run && !stale ? {data,selected:picked,pick} : null);
    return ()=>onOverlay(null);
  },[onOverlay,run,stale,data,picked,pick,sectionTab]);
  useLayoutEffect(()=>{
    if (!fixture) return;
    const before={center:map.getCenter(),zoom:map.getZoom(),pitch:map.getPitch(),bearing:map.getBearing()};
    return ()=>{if(map.getContainer()?.isConnected) map.stop().jumpTo(before);};
  },[map,fixture]);

  const locate=(ref:string)=>{
    if (!locateOverlay(map,data.features,ref,panel.current?.offsetWidth || 0)) setError("此对象没有可定位的几何。");
  };
  function execute<T>(label:string,request:(signal:AbortSignal)=>Promise<T>,apply:(value:T)=>void,report:(message:string)=>void=setError) {
    if (flight.current) return;
    const ctrl=flight.current=new AbortController();
    setError("");setBriefError("");setBusy(label);setConfirmLeave(false);
    Promise.resolve().then(()=>request(ctrl.signal)).then(value=>{
      if (!ctrl.signal.aborted) apply(value);
    }).catch(e=>{
      if (ctrl.signal.aborted) return;
      setConfirmed(false);
      const text=e instanceof Error ? e.message : "操作未完成，请重试。";
      if (/stale|过期|失效|版本已|已变动|已变更|发生变化|已切换|已更新/i.test(text) && run) setRun({...run,status:"stale",composite:undefined});
      report(text.slice(0,220));
    }).finally(()=>{if (ctrl===flight.current) {flight.current=null;setBusy("");}});
  }
  const open=(next:Run)=>{
    next=requireMatch(project,next);
    if (briefDraft) briefDraft.current=null;
    setRun(next);setPicked("");setEvidence(undefined);setEdits(emptyHistory);setConfirmed(false);
    setView(initialView(next));
    scroll.current?.scrollTo({top:0});
  };
  const end=()=>{
    if (!run || locked || stale) {setError("");setRun(undefined);setConfirmLeave(false);return;}
    execute("撤回中",signal=>post(run,"cancel",{},signal),()=>setRun(undefined));
  };
  function applyResult(receipt:Receipt,composite:boolean) {
    if (!run || !sameTask(run,receipt) || receipt.status==="stale") throw Error("回执已失效，请重新创建任务。");
    setRun(composite ? {...run,composite:receipt} : {...run,preview:receipt,composite:undefined});
    setView(composite ? "C" : diagnosis ? "diagnostic" : "A"); setConfirmed(false);
    if (!composite) setEdits({previous:[],present:{drafts,selected:[]},next:[]});
    scroll.current?.scrollTo({top:0});
  }
  function change(next:Edit|"undo"|"redo") {
    if (!run || locked || stale) return;
    const history=transition(edits,next);
    const updated=invalidate(run,edits.present,history.present);
    setEdits(history);setConfirmed(false);setError("");setRun(updated);
    if (!updated.preview) setView("base");
    else if (view==="C") setView("A");
  }
  const draft=(i:number,actions:Draft[])=>change({selected:[],drafts:drafts.map((v,n)=>n===i ? actions : v)});
  const toggle=(ref:string)=>change({drafts,selected:selected.includes(ref) ? selected.filter(id=>id!==ref) : [...selected,ref]});
  const read=(obj:ObjectRef)=>{
    if (!run) return;
    const req=evidenceRequest(run,obj);
    if (!req) {setError("该类型没有单独的查证项。");return;}
    execute("查证中",signal=>post(run,"evidence",req,signal),item=>{
      if (!sameTask(run,item) || item.status==="stale") throw Error("证据已过期。");
      setEvidence({ref:obj.feature_ref,item});
    });
  };

  function downloadReview(item:ObjectRef) {
    try {
      const text=JSON.stringify(buildingReviewTemplate(item));
      const file=new Blob([text],{type:"application/json"});
      if (file.size>512*1024) throw Error("该轮廓超出 512 KiB，无法生成可导入的模板。");
      const link=document.createElement("a");
      link.href=URL.createObjectURL(file);
      link.download="建筑核验_"+item.feature_ref+".json";
      document.body.appendChild(link);
      try { link.click(); } finally { link.remove(); window.setTimeout(()=>URL.revokeObjectURL(link.href),30000); }
    } catch (e) {
      setError(e instanceof Error ? e.message : "模板下载未完成。");
    }
  }
  const title =
    sectionTab === "r1" ? "15 分钟生活圈" :
    sectionTab === "draft" ? "进场草案核验" :
    sectionTab === "editor" ? "站内轻编辑与锚点" :
    sectionTab === "toolbox" ? "人工空间工具箱" :
    sectionTab === "diag" ? "S2 定量现状诊断" :
    sectionTab === "rules" ? "规划规范与规则校核" :
    sectionTab === "evidence" ? "现场证据与补调研闭环" :
    sectionTab === "tree" ? "方案版本树" :
    (run ? skillTitles[run.skill_id] : "方案推演");
  const panelWidth = fold ? 210 : sectionTab === "r0" ? 336 : 428;
  const left=(padding?.left??0)+10, top=(padding?.top??50)+10;
  const right=(padding?.right??0)+10, bottom=(padding?.bottom??64)+10;
  const waiting=!!busy;
  const savedRef=run?.saved_artifact?.artifact_ref || result?.artifact_ref;
  const survey=current?.survey_items ?? [];
  const actions=current?.action_receipts ?? [];
  const registerR0ToTree = () => {
    if (!run || !savedRef) return;
    execute("登记至方案树", async () => {
      await registerProposalTreeNode({
        project_id: project.project,
        skill_id: run.skill_id,
        run_ref: run.run_ref,
        title: `${skillTitles[run.skill_id]} · ${run.run_ref.slice(-6)}`,
        snapshot_digest: run.snapshot_ref,
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: run.project_version ?? project.version,
        origin: run.mode === "configured_model" ? "ai" : "human",
        status: "saved",
        metrics: (result?.metrics ?? {}) as Record<string, unknown>,
        payload: { artifact_ref: savedRef, actions: result?.action_receipts ?? [] },
      });
    }, () => {
      setTreeRefresh((n) => n + 1);
      setSectionTab("tree");
    });
  };
  return <aside ref={panel} id="ud-harness" aria-label="方案推演" aria-busy={waiting}
    className="pointer-events-auto absolute z-30 flex select-text flex-col overflow-hidden rounded-2xl border border-white/80 bg-white/95 text-xs leading-relaxed text-slate-900 shadow-xl backdrop-blur-xl [overflow-wrap:anywhere]"
    style={{left,top,width:panelWidth,maxWidth:"calc(100% - "+(left+right)+"px)",maxHeight:"calc(100% - "+(top+bottom)+"px)"}}
    onKeyDown={e=>{if(e.key==="Escape"){e.stopPropagation();setFold(true);}}}>
    <header className="flex shrink-0 items-center gap-1 px-3 py-2">
      <div className="min-w-0 flex-1"><h2 className="text-sm font-semibold truncate">{title}</h2>
        <p className={fixture?"text-[11px] font-semibold text-amber-800":hint}>{sectionTab==="r0" && run ? modeTitles[run.mode] : "城市设计工作站 · 现状只读"}</p></div>
      <button type="button" className={button} aria-label={fold?"展开推演":"收起推演"} aria-expanded={!fold}
        onClick={()=>setFold(!fold)}>{fold?<ChevronDown size={14}/>:<ChevronUp size={14}/>}</button>
      <button type="button" className={button} aria-label="关闭推演" onClick={close}><X size={14}/></button>
    </header>
    <div style={{display:fold?"none":"contents"}}>
      <nav aria-label="工作站模块" className="flex shrink-0 flex-wrap gap-1 border-b border-slate-300/40 px-3 pb-2">
        {WORKSTATION_TABS.map(([tabId, tabLabel]) => (
          <button
            key={tabId}
            type="button"
            aria-pressed={sectionTab === tabId}
            disabled={waiting}
            className={`rounded-lg px-2 py-0.5 text-[11px] font-medium transition-colors ${
              sectionTab === tabId ? "bg-blue-600 text-white" : "bg-slate-500/10 text-slate-700 hover:bg-slate-500/20"
            }`}
            onClick={() => { setError(""); setSectionTab(tabId); scroll.current?.scrollTo({top:0}); }}
          >
            {tabLabel}
          </button>
        ))}
      </nav>
      {sectionTab==="r0" && run && !stale && <div className="px-3 pb-2 pt-2">
        <Options<View> label="同视角对照" value={view} change={v=>{setView(v);setConfirmed(false);scroll.current?.scrollTo({top:0});}}
          items={diagnosis ? [["base","现状"],["diagnostic","问题街段",!run.preview]] :
            [["base","现状"],["A","A",!run.preview],["B","B",!run.preview?.variants?.some(v=>v.variant==="B")],["C","C",!run.composite]]}/>
      </div>}
      {busy && <p className="px-3 pb-2 text-blue-700" role="status">{busy}…</p>}
      {(error || briefError) && <div className="mx-3 mb-2 flex gap-2 rounded-xl bg-rose-50 p-2 text-rose-800" role="alert">
        <span className="flex-1">{error || briefError}</span><button type="button" aria-label="忽略提示" onClick={()=>{setError("");setBriefError("");}}><X size={14}/></button>
      </div>}
      <div ref={scroll} className="min-h-0 min-w-0 overflow-y-auto overscroll-contain">
      <fieldset disabled={waiting} className="flex min-w-0 flex-col gap-3 px-3 py-2.5">
        {sectionTab==="r1" ? (
          <NeighborhoodPanel
            embedded
            project={{project:project.project,version:project.version,boundaryRevision:project.boundaryRevision ?? undefined}}
            map={map}
            onOverlay={onOverlay}
            close={close}
            compiledSurvey={compiledSurvey}
            onRegisterTree={(n)=>{
              void registerProposalTreeNode({
                project_id: project.project,
                skill_id: "neighborhood_15min",
                run_ref: n.runRef,
                title: n.title,
                snapshot_digest: n.snapshotDigest,
                boundary_revision: project.boundaryRevision ?? undefined,
                project_version: project.version,
                origin: n.origin,
                metrics: n.metrics,
                payload: n.payload,
              }).then(()=>setTreeRefresh((k)=>k+1)).catch((e)=>setError(e instanceof Error ? e.message : "登记方案树失败"));
            }}
          />
        ) : sectionTab==="draft" ? (
          <DraftBuilderPane
            project={project}
            onOverlay={onOverlay}
            onApplyR0SiteData={(label, data)=>{
              setCompiledSiteData({label,data});
              setSectionTab("r0");
            }}
            onApplyR1Survey={(name, data)=>{
              setCompiledSurvey({name,data});
              setSectionTab("r1");
            }}
          />
        ) : sectionTab==="editor" ? (
          <LightEditorPane project={project} map={map} onOverlay={onOverlay} />
        ) : sectionTab==="toolbox" ? (
          <SpatialToolboxPane project={project} onOverlay={onOverlay} />
        ) : sectionTab==="diag" ? (
          <DiagnosisPane
            project={project}
            onOverlay={onOverlay}
            onJumpToBackfill={(item)=>{
              setBackfillTargetRef(item.feature_ref);
              setSectionTab("evidence");
            }}
          />
        ) : sectionTab==="rules" ? (
          <RulesCheckPane
            project={project}
            onJumpToMaterial={(req)=>{
              setMaterialJump(req);
              setSectionTab("evidence");
            }}
          />
        ) : sectionTab==="evidence" ? (
          <EvidenceLoopPane
            project={project}
            initialTargetRef={backfillTargetRef}
            initialMaterialJump={materialJump}
            onTreeInvalidated={()=>setTreeRefresh((k)=>k+1)}
          />
        ) : sectionTab==="massing" ? (
          <MassingPane
            project={project}
            onOverlay={onOverlay}
            onTreeUpdated={()=>setTreeRefresh((k)=>k+1)}
          />
        ) : sectionTab==="delivery" ? (
          <DeliveryLoopPane project={project} />
        ) : sectionTab==="ecosystem" ? (
          <EcosystemPane project={project} onTreeUpdated={()=>setTreeRefresh((k)=>k+1)} />
        ) : sectionTab==="tree" ? (
          <ProposalTreePane project={project} refreshSignal={treeRefresh} />
        ) : !run ? <TaskBrief project={project} draft={briefDraft} scope={briefScope} clearError={()=>setBriefError("")}
          available={!!skills?.configured_model_available} remote={skills?.requires_remote_consent!==false}
          modelName={skills?.configured_model_name ?? undefined} history={saved}
          compiledSiteData={compiledSiteData} onClearCompiledSiteData={()=>setCompiledSiteData(null)}
          submit={build=>execute("创建任务中",async signal=>{const body=await build();signal.throwIfAborted();return createRun(body,signal);},open,setBriefError)}
          reopen={id=>execute("打开任务中",signal=>getRun(id,signal),next=>{if(next.run_ref!==id || !next.saved) throw Error("无法验证已另存任务。");open(next);})}/> :
          stale ? <p role="alert">任务已过期，请返回重新确认范围与目标。</p> : <>
          {fixture && <p className="rounded-xl bg-amber-50 p-2 text-amber-900">教学数据不代表当前工程。点击「定位范围」查看示例，退出后恢复视角。</p>}
          <p className={hint}>红线内仅可选择已登记对象。全部修改只作预演，不写入现状或正式台账。</p>
          {run.archive_only && !run.feature_catalog.length ? <p className={hint}>只读归档 · 叠加的是保存时的结果，不代表当前底图或最新数据。</p> : <Inspector run={run} selected={picked} pick={pick} locate={locate} read={read}
            evidence={evidence && evidence.ref===picked ? <EvidenceCard item={evidence.item}/> : undefined}>
            {source && manual && !locked && <AddAction key={picked} item={source} run={run}
              add={(i,a)=>draft(i,[...drafts[i],a])}/>}
            {source?.kind==="building" && !source.locked && source.geometry && !fixture && !locked &&
              <details className={hint}>
                <summary className="cursor-pointer">核验这栋建筑</summary>
                <p>保留模板中的编号和轮廓。按保护名录填写 protection_status（clear：核实不受保护，protected：受保护），在 source_ref 和 evidence_source 填调查来源与具体出处。</p>
                <p>现场和房屋状况均已核实后，才能将 human_verified、verified、condition_verified 改为 true。返回任务书附加此文件。仅作概念比选，不代表安全鉴定或拆除许可。</p>
                <button type="button" className={button} onClick={()=>downloadReview(source)}>下载本栋核验模板</button>
              </details>}
          </Inspector>}
          {manual && !locked && <details open={!run.preview} className={section}>
            <summary className="cursor-pointer font-semibold">手工动作 · A {drafts[0].length} / B {drafts[1].length}</summary>
            <p className={hint}>选择对象和动作，分别加入 A（保留优先）、B（改造强化），各至少一项。</p>
            {drafts.map((list,i)=>list.map((a,k)=><div className={row} key={i+":"+k}>
              <button type="button" className="flex-1 text-left" onClick={()=>pick(a.feature_ref)}>{i?"B":"A"}{k+1} · {opLabel(a.op)} · {a.feature_ref}</button>
              <button type="button" className={button} onClick={()=>draft(i,list.filter((_,j)=>k!==j))}>移除</button>
            </div>))}
          </details>}
          {!locked && !diagnosis && <div className={row}>
            <button type="button" className={button} disabled={!edits.previous.length} onClick={()=>change("undo")}><Undo2 size={14}/>撤销</button>
            <button type="button" className={button} disabled={!edits.next.length} onClick={()=>change("redo")}><Redo2 size={14}/>重做</button>
            {selected.length>0 && <button type="button" className={button} onClick={()=>change({drafts,selected:[]})}>清空勾选</button>}
          </div>}
          {!run.preview && !locked && <button type="button" className={primary} disabled={manual && drafts.some(v=>!v.length)}
            onClick={()=>execute("正在预演",signal=>post(run,"preview",manual ? {proposal:manualProposal(run,drafts)} : {},signal),r=>applyResult(r,false))}>
            {diagnosis?"生成待踏勘图层":run.mode==="configured_model"?"授权模型预演 A / B":"本地预演 A / B"}</button>}
          {view!=="base" && current && <>
            <Metrics receipt={current}/>
            {diagnosis ? <StreetList receipt={current} pick={pick}/> : <>
              <p className={hint}>绿：修缮或活化 · 紫：通行及院落 · 橙：待核查 · 红：冲突或讨论。蓝色为当前选择。</p>
              {actions.length>0 && <>
                {!locked && view!=="C" && <p>勾选希望纳入 C 案的动作，可切换 A / B 混选。</p>}
                <ActionList actions={actions} selected={selected} pick={pick} toggle={view==="C" ? undefined : toggle} locked={locked}/>
              </>}
            </>}
            {survey.length>0 && <details className={section}>
              <summary className="cursor-pointer font-semibold">待补调研 · {survey.length} 项</summary>
              {survey.map((s,i)=><button type="button" key={i} className="block py-1 text-left hover:text-blue-700" onClick={()=>pick(s.feature_ref || "")}>
                {s.feature_ref} · {s.reason_code && (reasons[s.reason_code] || s.reason_code)} · {s.next_action}</button>)}
            </details>}
          </>}
          {run.preview && !current && view!=="base" && <StatusLine status={run.preview.status} reason={run.preview.reason_code}/>}
          {!locked && !diagnosis && run.preview?.variants?.length && view!=="C" ? <div className={section}>
            <button type="button" className={primary} disabled={!selected.length || !run.preview.artifact_ref}
              onClick={()=>execute("合并并整体校核中",signal=>post(run,"composite",{artifact_ref:run.preview!.artifact_ref,selected_action_refs:selected},signal),r=>applyResult(r,true))}>
              生成 C 案并重算 · {selected.length} 项</button>
            {selected.length>0 && <p className={hint}>已选：{selected.join("、")}。重新组合后不沿用 A / B 总指标。</p>}
          </div> : null}
          {result && result===current && !locked && <div className={section}>
            <p className={hint}>回执：{result.artifact_ref || "未生成"} · 动作摘要：{result.action_set_sha256?.slice(0,12) || "无"}</p>
            {save ? <>
              <label className="flex gap-2 items-start"><input type="checkbox" className="size-4 shrink-0 accent-blue-600" checked={confirmed} onChange={e=>setConfirmed(e.currentTarget.checked)}/>
                {diagnosis?"已核对街段和样本，仅保存只读筛查结果":"我已核对 C 案动作和本次校核回执"}</label>
              <button type="button" className={primary} disabled={!confirmed} onClick={()=>execute("另存中",signal=>post(run,"save",save,signal),r=>{
                if (r.status!=="ok" || !r.saved || !sameTask(run,r) || (r.artifact_ref && r.artifact_ref!==save.artifact_ref))
                  throw Error(r.reason_code || "未确认保存成功，请核对回执。");
                setRun({...run,saved:true,saved_artifact:r});setConfirmed(false);
              })}>{fixture?"确认教学演练并解锁导出":diagnosis?"另存筛查结果":"确认并另存 C 案"}</button>
            </> : <p role="status">暂不能另存。请核对校核提示、补充证据或调整动作。</p>}
          </div>}
          {locked && savedRef && <div className={section}>
            <p className="font-semibold text-emerald-800">{fixture ? "仅本次教学演练可导出，退出后不归档" : diagnosis?"已另存 · 街段只读结果":"已另存 · 独立提案，未改现状"}</p>
            <div className={row}>{(["gpkg","png","geojson"] as const).map(format=><button type="button" key={format} className={button}
              onClick={()=>execute("导出中",signal=>download(run,savedRef,format,signal),()=>{})}>
              {format==="gpkg"?"GPKG + 清单":format==="png"?"PNG":"GeoJSON"}</button>)}
              {!fixture && <button type="button" className={button} onClick={registerR0ToTree}>登记至方案树</button>}
            </div>
          </div>}
          <details className={section}>
            <summary className="cursor-pointer font-semibold">查看版本与回执</summary>
            <div className={hint}><p>工程：{fixture ? "独立示例" : run.project_version ?? project.version} · 范围：{run.scope_ref}</p>
              <p>快照：{run.snapshot_ref}</p><p>运行：{run.run_ref}</p>
              <p>规则：{result?.ruleset_rev || run.preview?.ruleset_rev || "未提供"} · 算法：{result?.metrics_rev || run.preview?.metrics_rev || "未提供"}</p>
              <p>动作摘要：{result?.action_set_sha256 || "无"}</p></div>
          </details>
        </>}
      </fieldset>
      </div>
      {sectionTab==="r0" && run && <footer className="shrink-0 border-t border-slate-400/25 p-2">
        {confirmLeave ? <div className={row}>丢弃临时预演？<button type="button" className={button} onClick={()=>setConfirmLeave(false)}>返回</button>
          <button type="button" className={button+" text-rose-700"} onClick={end}>确认撤回</button></div> :
          <button type="button" className={button+" w-full"} disabled={waiting}
            onClick={()=>locked || stale ? end() : setConfirmLeave(true)}>{locked || stale ? "返回任务列表" : "撤回本次预演"}</button>}
      </footer>}
    </div>
  </aside>;
}
