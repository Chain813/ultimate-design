import {useEffect,useMemo,useState} from "react";
import type {Map as MapLibre,MapMouseEvent} from "maplibre-gl";
import {X,Crosshair} from "lucide-react";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { executeUiAction } from "../../utils/uiActionBus";
import type {GeoJsonFeatureCollection} from "../../types/api";
import {apiGet,apiPost,buildApiUrl,ensureRuntimeInitialized,getSessionToken} from "../../services/apiClient";
import {button,card,hint,input,primary,row,section} from "./HarnessControls";
import {featureKey,locateOverlay,type HarnessOverlay} from "./overlay";
import {decisionAllowed,entrancePreview,explainReason,metricDisplay,modeLabel,overlayCanSelect,pointEdit,shapeEdit} from "./neighborhoodView";
import {extractR1WorkspaceMetrics} from "./workspaceState";

const base="/api/v1/harness-r1";
const maxFile=24*1024*1024;
type Pair="A"|"B";
type Mode="configured_local"|"configured_remote"|"local_rules";
type UsageTotals={input_tokens?:number;output_tokens?:number;cache_read_tokens?:number;total_tokens?:number};
type Coverage={basis?:string;covered?:number|null;total?:number;unknown?:number;people?:number|null;ratio?:number|null};
type Metrics={coverage?:Coverage;capacity?:number|null;adequacy?:number|null;service_use_area_m2?:number;proposed_walk_m?:number;
  mode?:string;candidate_ref?:string};
type Item={run_id:string;revision:number;adopted_variant?:Pair|null;created_at?:string};
type Result=Item&{stale?:boolean;undo_revision?:number|null;variants:Record<Pair,{features:GeoJsonFeatureCollection;receipt?:{metrics?:Metrics}}>;
  comparability?:{baseline?:Metrics;alternatives?:Record<Pair,Metrics>;comparable?:boolean};
  trace?:{mode?:string;goal?:string;model?:string;events?:Trace[];usage_totals?:UsageTotals}};
type Trace={step:number;tool:string;variant?:Pair;status:string;reason_code?:string};
type Job={run_id:string;status:string;reason_code?:string;events?:Trace[];scenario?:Result};
type Inventory={status:string;reason_code?:string;gaps?:string[];counts?:Record<string,number>;eligible_candidates?:number};
type SurveyCheck={inventory:Inventory;project_context_counts:Record<string,number>};
type Props={project:{project:string;version?:number;boundaryRevision?:string};map:MapLibre;
  onOverlay:(value:HarnessOverlay|null)=>void;close:()=>void;
  embedded?:boolean;
  active?:boolean;
  compiledSurvey?:{name:string;data:object}|null;
  onResultChange?:(info:{metrics:Record<string,number|null>|null;features:GeoJsonFeatureCollection|null})=>void;
  onRegisterTree?:(node:{runRef:string;title:string;snapshotDigest:string;origin:"human"|"ai"|"ai_edited";metrics:Record<string,unknown>;payload:Record<string,unknown>})=>void};
const toolLabels:Record<string,string>={inventory:"盘点调查数据",evidence_page:"分批读取对象",stage_candidate:"写入方案图层",
  evaluate:"校验并重算",compare:"对比 A / B"};
const reasons:Record<string,string>={CONFIRMED_BOUNDARY_REQUIRED:"请先在数据与底图中保存研究边界。",
  outside_scope:"修改超出研究边界。",locked_conflict:"修改与锁定对象冲突。",outside_parcel:"修改超出获准用地。",
  outside_corridor:"步道未落在获准通道。",SPATIAL_CHECK_FAILED:"空间校核未通过，原方案不变。",
  STALE_PROJECT_BOUNDARY:"项目范围或数据已改变，旧草稿只读。", STALE_PERSISTED_INPUTS:"原始图层、调查资料或规则已改变，旧方案只读。",PROJECT_CHANGED:"项目已切换，请打开对应项目。",
  PROVIDER_UNAVAILABLE:"未能连接本机模型，请检查 Ollama 和已选模型。",
  ANOTHER_RUN_ACTIVE:"已有任务正在执行。",SURVEY_SOURCE_MISSING:"部分调研对象没有对应来源记录。",
  UNSUPPORTED_SURVEY_FIELDS:"调查文件格式不符，红线等内容应在项目中设置。",
  SURVEY_BYTES_LIMIT:"调查包超出 24 MiB，尚未读取。",NO_VERIFIED_WALK_NETWORK:"缺少已核验的可通行路网。",
  WALK_NETWORK_MISSING:"缺少已核验的可通行路网。",PAIR_NOT_COMPARABLE:"未得到两个可比较且可保存的方案。"};
const dataLabels:Record<string,string>={nodes:"路网节点",edges:"路线",verified_edges:"核验路线",facilities:"设施",
  verified_facilities:"核验设施",origins_outside:"界外样点",demand_points:"纳入样点",origins:"需求样点",candidates:"候选地",buildings:"建筑",plots:"地块",roads:"道路",poi:"地点",landuse:"用地"};
const reference=(project:Props["project"])=>({project_id:project.project,project_version:project.version,
  boundary_revision:project.boundaryRevision});
const scenarioUrl=(id:string)=>base+"/scenarios/"+encodeURIComponent(id);
const activeStatuses=["queued","running"];
const nameFor=(why:string|undefined)=>why ? reasons[why]||explainReason(why) : "";
const fmt=(m:Metrics|undefined)=>{
  if(!m?.coverage || m.coverage.covered==null) return "未知";
  const {basis,covered,total,unknown}=m.coverage;
  return covered+"/"+(total ?? "?")+(basis==="network_nodes"?" 个路网节点":" 个需求样点")+(unknown ? " · "+unknown+" 未知" : "");
};
function template(){
  return {source_manifest:[],profile:{time:"09:00",speed_mps:1,minutes:15,user_group:"pedestrian"},
    walk_network:{nodes:[],edges:[],barriers:[]},origins:[],facilities:[],candidates:[],locked:[]};
}
async function localSave(blob:Blob,file:string){
  const url=URL.createObjectURL(blob), link=document.createElement("a");
  link.href=url;link.download=file;document.body.appendChild(link);
  try{link.click();}finally{link.remove();window.setTimeout(()=>URL.revokeObjectURL(url),30000);}
}
export function NeighborhoodPanel({project,map,onOverlay,close,embedded=false,active=true,compiledSurvey,onResultChange,onRegisterTree}:Props) {
  const [check,setCheck]=useState<SurveyCheck>();
  const [survey,setSurvey]=useState<{name:string;data:object}|undefined>(compiledSurvey ?? undefined);
  const [surveyConfirmed,setSurveyConfirmed]=useState(false);
  const [goal,setGoal]=useState("优先补齐生活服务盲区，尽量少占用新增建设用地。");
  const [mode,setMode]=useState<Mode>("local_rules");
  const [local,setLocal]=useState<{ready:boolean;model?:string;reason_code?:string}>();
  const [remote,setRemote]=useState<{ready:boolean;provider?:string;model?:string;reason_code?:string}>();
  const [remoteConsent,setRemoteConsent]=useState(false);
  const [job,setJob]=useState<Job>();
  const [result,setResult]=useState<Result>();
  const [saved,setSaved]=useState<Item[]>([]);
  const [variant,setVariant]=useState<Pair>("A");
  const [picked,setPicked]=useState("");
  const [moving,setMoving]=useState(false);
  const [advanced,setAdvanced]=useState<string>();
  const [pos,setPos]=useState<[number,number]>();
  const [adoptChecked,setAdoptChecked]=useState(false);
  const [busy,setBusy]=useState("");
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const ready=Number.isInteger(project.version) && !!project.boundaryRevision;
  const running=!!job && activeStatuses.includes(job.status);
  const query={project_id:project.project};
  const current=result?.variants?.[variant]?.features;
  const feature=current?.features.find(f=>featureKey(f)===picked);
  useEffect(()=>{
    if(!compiledSurvey) return;
    setSurvey(compiledSurvey);setSurveyConfirmed(false);setCheck(undefined);
    setNotice("已载入来自「进场草案」的已核验生活圈调查包，请勾选确认后开始推演。");
  },[compiledSurvey]);
  useEffect(()=>{setAdvanced(undefined);},[picked,variant,result?.revision]);
  const comparison=result?.comparability;
  const canEdit=!!result && !result.stale && !result.adopted_variant && !busy && !running;
  const pendingEdit=!!pos||advanced!==undefined;
  const preview=useMemo(()=>current&&pos ? entrancePreview(current,picked,pos) : current,[current,picked,pos]);
  const fail=(e:unknown)=>setError(nameFor(e instanceof Error?e.message:String(e)));
  const refresh=()=>apiGet<{items:Item[]}>(base+"/scenarios",query).then(r=>setSaved(r.items));
  useEffect(()=>{
    const ctrl=new AbortController(),opts={signal:ctrl.signal};
    apiGet<{local_model:typeof local;remote_model?:typeof remote}>(base+"/capabilities",undefined,opts).then(x=>{
      setLocal(x.local_model);
      if(x.remote_model && typeof x.remote_model==="object") setRemote(x.remote_model);
    }).catch(()=>{});
    apiGet<{items:Item[]}>(base+"/scenarios",{project_id:project.project},opts).then(v=>setSaved(v.items)).catch(()=>{});
    apiGet<{items:Job[]}>(base+"/runs",{project_id:project.project},opts).then(v=>{
      setJob(v.items.find(x=>activeStatuses.includes(x.status)));
    }).catch(()=>{});
    return ()=>ctrl.abort();
  },[project.project]);
  useEffect(()=>{
    if(!job || !running) return;
    const ctrl=new AbortController(),opts={signal:ctrl.signal};
    const poll=()=>{
      apiGet<Job>(base+"/runs/"+job.run_id,{project_id:project.project},opts).then(data=>{
        setJob(data);
        if(data.scenario){
          setResult(data.scenario);setVariant("A");setPicked("");setPos(undefined);setAdoptChecked(false);
          void refresh().catch(()=>{});
        }
      }).catch(e=>{if(!ctrl.signal.aborted){fail(e);}});
    };
    const timer=window.setInterval(poll,700);
    poll();
    return ()=>{window.clearInterval(timer);ctrl.abort();};
  },[job?.run_id,running,project.project]);
  useEffect(()=>{
    if(!active) return;
    onOverlay(preview && !result?.stale ? {data:preview,selected:picked,
      pick:ref=>{if(overlayCanSelect(moving,pendingEdit)&&!busy)setPicked(ref);}}:null);
    return ()=>onOverlay(null);
  },[active,preview,picked,result?.stale,onOverlay,moving,pendingEdit,busy]);
  useEffect(()=>{
    if(!result || result.stale || !onResultChange) return;
    const activeMetrics=comparison?.alternatives?.[variant]??result.variants?.[variant]?.receipt?.metrics;
    onResultChange({
      metrics:extractR1WorkspaceMetrics(activeMetrics),
      features:current ?? null,
    });
  },[result,variant,comparison,current,onResultChange]);
  useEffect(()=>{
    if(!active || !moving) return;
    const capture=(e:MapMouseEvent)=>{
      setPos([e.lngLat.lng,e.lngLat.lat]);setMoving(false);
    };
    map.on("click",capture);
    return ()=>{map.off("click",capture);};
  },[active,moving,map]);

  async function fileChanged(file?:File){
    setCheck(undefined);setSurvey(undefined);setSurveyConfirmed(false);setError("");
    if(!file)return;
    if(file.size>maxFile){setError(reasons.SURVEY_BYTES_LIMIT);return;}
    try{
      const parsed:unknown=JSON.parse(await file.text());
      if(!parsed || typeof parsed!=="object" || Array.isArray(parsed))throw Error("请选择调查 JSON 对象文件。");
      setSurvey({name:file.name,data:parsed});
    }catch(e){fail(e);}
  }
  const surveyBody=()=>({...reference(project), ...(survey?{survey:survey.data,survey_confirmed:surveyConfirmed}:{})});
  async function investigate(){
    setBusy("调查");setError("");setNotice("");
    try{setCheck(await apiPost<SurveyCheck>(base+"/survey",surveyBody()));}catch(e){fail(e);}finally{setBusy("");}
  }
  async function begin(){
    if(moving||pendingEdit)return;
    setBusy("运行");setError("");setNotice("");setCheck(undefined);setResult(undefined);setPicked("");setPos(undefined);
    try {
      setJob(await apiPost<Job>(base+"/runs",{
        ...surveyBody(),mode,goal:goal.trim(),
        local_model_confirmed:mode==="configured_local",
        remote_model_confirmed:mode==="configured_remote"&&remoteConsent,
        public_data_confirmed:mode==="configured_remote"&&remoteConsent,
      }));
    }catch(e){fail(e);}finally{setBusy("");}
  }
  async function load(id:string){
    if(moving||pendingEdit)return;
    setBusy("读取");setError("");setNotice("");
    try{
      setResult(await apiGet<Result>(scenarioUrl(id),query));setPicked("");setPos(undefined);setMoving(false);
      setVariant("A");setAdoptChecked(false);
    }catch(e){fail(e);}finally{setBusy("");}
  }
  async function mutate(which:"edit"|"undo"|"adopt"){
    if(!result||(which!=="edit"&&(pendingEdit||moving)))return;
    setBusy(which);setError("");setNotice("");
    try{
      const editBody=which==="edit"&&picked&&(pos||feature&&advanced!==undefined) ?
        {variant,edits:[pos?pointEdit(picked,pos):shapeEdit(picked,feature!.geometry.type,advanced!)]} : undefined;
      const payload={...query,expected_revision:result.revision,request_id:crypto.randomUUID(),...
        (editBody ??
         (which==="adopt" ? {variant,human_confirmed:adoptChecked} : {}))};
      setResult(await apiPost<Result>(scenarioUrl(result.run_id)+"/"+which,payload));
      setPos(undefined);setMoving(false);setAdoptChecked(false);await refresh();
      setNotice(which==="adopt"?"已记下你的采用决定。原始图层未修改。":"已按新几何重算并保存新修订。");
    }catch(e){fail(e);}finally{setBusy("");}
  }
  async function download(format:"geojson"|"gpkg"){
    if(!result||pendingEdit||moving)return;
    setBusy("导出");setError("");
    try{
      await ensureRuntimeInitialized();
      const url=buildApiUrl(scenarioUrl(result.run_id)+"/export/"+format)
        +"?"+new URLSearchParams({...query,revision:String(result.revision)});
      const res=await fetch(url,{headers:{"X-UD-Token":getSessionToken()}});
      if(!res.ok)throw Error("无法导出当前修订（"+res.status+"）。");
      await localSave(await res.blob(),"15分钟生活圈_修订"+result.revision+"."+format);
    }catch(e){fail(e);}finally{setBusy("");}
  }
  const mayRun=ready && !busy && !running && !moving && !pendingEdit && !!survey && surveyConfirmed && !!goal.trim()
    && (mode!=="configured_local" || !!local?.ready)
    && (mode!=="configured_remote" || (!!remote?.ready && remoteConsent));
  const bodyContent=<>
    {!embedded&&<header className="flex items-start justify-between gap-2">
      <div><h2 className="text-sm font-semibold">15 分钟生活圈推演</h2>
        <p className={hint}>保留现状，比较存量利用与新增服务点。结果是规划情景，不等于现状通行承诺。</p></div>
      <button type="button" className={button} aria-label={moving||pendingEdit?"放弃修改并关闭":"关闭生活圈推演"} title={moving||pendingEdit?"放弃未保存的修改并关闭":undefined} onClick={close}><X size={14}/></button>
    </header>}
    {!ready && (
      <ActionableBlockerCard
        severity="warning"
        compact
        title="需先保存研究红线"
        message="请先在地图上绘制或导入并保存本项目研究红线，再启动 15 分钟生活圈推演。"
        actions={[
          { kind: "open_redline_drawer", label: "绘制红线", primary: true },
          { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
        ]}
      />
    )}
    {error&&<p role="alert" className="rounded-lg bg-red-100 p-2 text-red-900">{error}</p>}
    {notice&&<p role="status" className="rounded-lg bg-blue-100 p-2 text-blue-900">{notice}</p>}
    <section className={card}>
      <label className="block">规划目标<textarea className={input} maxLength={600} value={goal}
        onChange={e=>setGoal(e.currentTarget.value)} disabled={running}/></label>
      <div className="space-y-1.5 rounded-lg border border-black/10 bg-white/80 p-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11.5px] font-medium text-slate-900">生活圈核验调查包</span>
          <button
            type="button"
            className={primary}
            disabled={running}
            onClick={() => executeUiAction({ kind: "navigate", label: "从底图勾选核验生成（免写 JSON）", params: { harnessSection: "draft" } })}
          >
            从底图勾选核验生成（免写 JSON）
          </button>
        </div>
        <p className={hint}>推荐从项目底图直接勾选核验路段、设施与候选地，系统自动编译标准生活圈调查包。</p>
        <details>
          <summary className="cursor-pointer text-[11px] text-slate-600">高级：手动导入本地调查 JSON 文件</summary>
          <div className="mt-1.5 space-y-1.5">
            <label className="block">选择本地调查 JSON 文件
              <input aria-label="选择本地调查 JSON 文件" type="file" accept=".json,application/json"
                disabled={running} className={input} onChange={e=>void fileChanged(e.currentTarget.files?.[0])}/>
            </label>
            <button type="button" className={button} onClick={()=>void localSave(new Blob([JSON.stringify(template(),null,2)],
              {type:"application/json"}),"生活圈调查模板.json")}>下载空 JSON 模板</button>
          </div>
        </details>
      </div>
      {survey&&<label className={row}><input type="checkbox" checked={surveyConfirmed}
        disabled={running} onChange={e=>{setSurveyConfirmed(e.currentTarget.checked);setCheck(undefined);}}/>
        我确认可在本机使用这份资料：{survey.name}</label>}
      <p className={hint}>需要标明来源和日期、可通行路网及可用候选地。项目普通道路和 POI 只供盘点，不当作实地核验。</p>
      <div className={row}>
        <button type="button" className={button} disabled={!ready||!!busy||running||(!!survey&&!surveyConfirmed)}
          onClick={()=>void investigate()}>盘点数据</button>
      </div>
      {check&&<div role="status" className={card}>
        <p>核验资料：{Object.entries(check.inventory.counts??{}).map(([k,v])=>(dataLabels[k]??k)+" "+v).join(" · ")||"无"}</p>
        <p>项目已导入（未核验）：{Object.entries(check.project_context_counts).map(([k,v])=>(dataLabels[k]??k)+" "+v).join(" · ")||"无"}</p>
        <ul>{[...new Set([check.inventory.reason_code,...(check.inventory.gaps??[])])].filter(x=>x&&x.toUpperCase()!=="OK").map(x=><li key={x}>{nameFor(x)}</li>)}</ul>
      </div>}
      <label className="block">执行方式<select aria-label="执行方式" className={input} value={mode}
        onChange={e=>{setMode(e.currentTarget.value as Mode);setRemoteConsent(false);}} disabled={running}>
        <option value="local_rules">本地规则（不是 AI）</option>
        <option value="configured_remote" disabled={!remote?.ready}>DeepSeek API{remote?.model?" · "+remote.model:"（未配置密钥）"}</option>
        <option value="configured_local" disabled={!local?.ready}>本机模型{local?.model?" · "+local.model:"（未就绪）"}</option>
      </select></label>
      {mode==="configured_remote"&&<label className={row}><input type="checkbox" checked={remoteConsent}
        disabled={running} onChange={e=>setRemoteConsent(e.currentTarget.checked)}/>
        我确认仅发送脱敏对象代号与统计摘要至 DeepSeek API（不传坐标、几何与路径；单次限额 ≤12 轮）</label>}
      {mode==="configured_local"&&local&&!local.ready&&<p className={hint}>本机模型未就绪；不会自动转用远端。{nameFor(local.reason_code)}</p>}
      {mode==="configured_remote"&&remote&&!remote.ready&&<p className={hint}>{nameFor(remote.reason_code)}</p>}
      <button type="button" className={primary} disabled={!mayRun} onClick={()=>void begin()}>开始规划推演</button>
    </section>
    {job&&<section className={section} aria-label="执行轨迹">
      <div className={row}><b>执行轨迹</b><span role="status">{running?"执行中":job.status==="ok"?"已校验并保存":(nameFor(job.reason_code)||"未完成")}</span>
        {running&&<button type="button" className={button} onClick={()=>void apiPost(base+"/runs/"+job.run_id+"/cancel?"+new URLSearchParams(query)).then(()=>setNotice("已请求停止。")).catch(fail)}>停止</button>}
      </div>
      {job.events?.slice(-12).map((ev,i)=><div key={i}>{toolLabels[ev.tool]??ev.tool} {ev.variant} · {ev.status}
        {ev.reason_code&&ev.reason_code.toUpperCase()!=="OK"?" · "+nameFor(ev.reason_code):""}</div>)}
    </section>}
    <section className={section}><b>本项目方案档案</b>
      {saved.length===0&&<p className={hint}>暂无已保存的方案。</p>}
      {saved.map(item=><button type="button" key={item.run_id} className={button} disabled={!!busy||moving||pendingEdit}
        onClick={()=>void load(item.run_id)}>打开 {item.run_id.slice(-8)} · 修订 {item.revision}{item.adopted_variant?" · 已选 "+item.adopted_variant:""}</button>)}
    </section>
    {result&&<section className={section}>
      <h3 className="font-semibold">方案对比 · 修订 {result.revision}</h3>
      <p className={hint}>{modeLabel(result.trace?.mode)}{result.trace?.model?" · "+result.trace.model:""}；现状数据未改。{result.trace?.usage_totals?.total_tokens!=null ? " 本次用量 "+Number(result.trace.usage_totals.total_tokens).toLocaleString("zh-CN")+" tokens（缓存命中 "+Number(result.trace.usage_totals.cache_read_tokens ?? 0).toLocaleString("zh-CN")+" tokens）。" : ""}</p>
      {result.stale&&<p role="status">输入已更新，这份历史版本只读，不使用它的新旧指标直接比较。</p>}
      {!!result.trace?.events?.length&&<details className={card}><summary>查看已保存的执行轨迹</summary>
        <ol>{result.trace.events.map((ev,i)=><li key={i}>{toolLabels[ev.tool]??ev.tool} {ev.variant} ·
          {ev.status==="ok"?"通过":nameFor(ev.reason_code)||"未通过"}</li>)}</ol>
      </details>}
      <div className="grid grid-cols-3 gap-1">
        <div className={card}><b>现状</b><p>{fmt(comparison?.baseline)}</p></div>
        {(["A","B"] as const).map(v=>{
          const m=comparison?.alternatives?.[v]??result.variants?.[v]?.receipt?.metrics;
          return <div className={card} key={v}>
            <button type="button" className={button} aria-pressed={variant===v} disabled={pendingEdit||moving} onClick={()=>{
              setVariant(v);setPicked("");setMoving(false);setPos(undefined);setAdoptChecked(false);
            }}>看 {v} 案</button>
            <p>{m?.mode==="reuse"?"存量利用":m?.mode==="new"?"新增服务点":"规划情景"}</p>
            <p>{fmt(m)}</p>
            <p>可达人口 {metricDisplay(m?.coverage?.people," 人")}</p>
            <p>用地 {metricDisplay(m?.service_use_area_m2," ㎡")}</p>
            <p>容量 {metricDisplay(m?.capacity)}</p>
          </div>;
        })}
      </div>
      <p className={hint}>当前是候选方案试算，不是最优解。可达人口不是实际服务人数；缺容量时不判定是否达标。</p>
      {current?.features.map(f=><button type="button" key={featureKey(f)} aria-pressed={picked===featureKey(f)} disabled={pendingEdit||moving}
        className={button} onClick={()=>{setPicked(featureKey(f));setMoving(false);setPos(undefined);}}>
        {f.properties.kind==="entrance"?"服务入口":f.properties.kind==="walk_link"?"步道":f.properties.kind==="service_use"?"服务用地":"空间对象"}
        <span className={hint}>{featureKey(f).slice(-8)}</span>
      </button>)}
      {feature&&<button type="button" className={button} disabled={!!result.stale} onClick={()=>locateOverlay(map,current?.features??[],picked,440)}>
        <Crosshair size={14}/> 定位对象</button>}
      {feature?.properties.kind==="entrance"&&canEdit&&<div className={card}>
        <button type="button" className={button} onClick={()=>{setPos(undefined);setAdoptChecked(false);setMoving(true);}}>在地图上移动入口</button>
        {moving&&<p role="status">在候选地内点击新位置，关联步道会重新接入并校核。</p>}
        {pos&&<p>{pos[0].toFixed(6)}, {pos[1].toFixed(6)}</p>}
        {(moving||pos)&&<button type="button" className={button} onClick={()=>{setMoving(false);setPos(undefined);}}>取消移动</button>}
        <button type="button" className={button} disabled={!pos||!!busy} onClick={()=>void mutate("edit")}>重算并保存修改</button>
      </div>}
      {feature&&feature.properties.kind!=="entrance"&&canEdit&&["LineString","Polygon","MultiPolygon"].includes(feature.geometry.type)&&<details className={card}>
        <summary className="cursor-pointer">编辑选中对象的几何（高级）</summary>
        <p className={hint}>输入 WGS84 GeoJSON 几何。提交后检查边界、拓扑和关联，并重新计算；不通过不会覆盖旧案。</p>
        <textarea className={input} aria-label="编辑选中对象的几何" value={advanced??JSON.stringify(feature.geometry)}
          onChange={e=>{setAdoptChecked(false);setAdvanced(e.currentTarget.value);}} rows={4}/>
        <div className={row}>
          <button type="button" className={button} onClick={()=>setAdvanced(undefined)}>取消几何编辑</button>
          <button type="button" className={button} disabled={advanced===undefined||!!busy}
            onClick={()=>void mutate("edit")}>校验并保存几何</button>
        </div>
      </details>}
      <div className={row}>
        <button type="button" className={button} disabled={!canEdit||!result.undo_revision||pendingEdit||moving} onClick={()=>void mutate("undo")}>撤销上次方案修改</button>
        <button type="button" className={button} disabled={!!busy||pendingEdit||moving} onClick={()=>void download("gpkg")}>导出 GeoPackage</button>
        <button type="button" className={button} disabled={!!busy||pendingEdit||moving} onClick={()=>void download("geojson")}>导出 GeoJSON</button>
        {onRegisterTree&&<button type="button" className={button} disabled={!!busy||pendingEdit||moving} onClick={()=>{
          const m=comparison?.alternatives?.[variant]??result.variants?.[variant]?.receipt?.metrics;
          onRegisterTree({
            runRef:result.run_id,
            title:`15分钟生活圈_${variant}案_r${result.revision}`,
            snapshotDigest:`r1_${project.boundaryRevision ?? "nobound"}_${project.version ?? 0}`,
            origin:result.trace?.mode==="configured_remote"||result.trace?.mode==="configured_local" ? (result.revision>1 ? "ai_edited" : "ai") : "human",
            metrics:(m ?? {}) as Record<string,unknown>,
            payload:{variant,revision:result.revision,adopted_variant:result.adopted_variant ?? null},
          });
          setNotice("已登记当前生活圈版本至方案树。");
        }}>登记至方案树</button>}
      </div>
      {!result.stale&&!result.adopted_variant&&comparison?.comparable&&<div className={card}>
        <label className={row}><input type="checkbox" checked={adoptChecked} disabled={pendingEdit||moving} onChange={e=>setAdoptChecked(e.currentTarget.checked)}/>
          我选择采用 {variant} 案（只记录决定，不改源图层）</label>
        <button type="button" className={primary} disabled={!!busy||pendingEdit||moving||!decisionAllowed(result,adoptChecked)} onClick={()=>void mutate("adopt")}>确认采用 {variant} 案</button>
      </div>}
      {result.adopted_variant&&<p role="status">已记录采用 {result.adopted_variant} 案。</p>}
    </section>}
  </>;
  if(embedded) return <div className="space-y-3">{bodyContent}</div>;
  return <aside id="ud-harness" aria-label="15 分钟生活圈推演"
    className="ud-glass-panel pointer-events-auto absolute right-2 top-16 bottom-14 z-40 w-[min(440px,calc(100%-16px))] overflow-y-auto rounded-2xl p-3 text-xs text-slate-900 space-y-3">
    {bodyContent}
  </aside>;
}