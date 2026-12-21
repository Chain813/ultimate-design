import type { ReactNode } from "react";
import { useState } from "react";
import { Crosshair } from "lucide-react";
import {
  allowedOps, description, objectNames, opLabel, actId, actTarget, numberText, rowsFor, statuses,
  type Action, type Draft, type ObjectRef, type Op, type Receipt, type Run, type Status,
} from "./contract";
import { featureKey } from "./overlay";

export const button = "inline-flex min-h-8 items-center justify-center gap-1 rounded-[var(--radius-control,7px)] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] px-2.5 text-xs font-medium text-[var(--label-primary,#1d1d1f)] transition-colors duration-150 hover:bg-[var(--surface-tertiary,#e5e5ea)] focus-visible:outline-2 focus-visible:outline-[var(--accent,#0071e3)] disabled:opacity-45 disabled:cursor-not-allowed";
export const primary = "flex w-full min-h-9 items-center justify-center gap-1.5 rounded-[var(--radius-control,7px)] bg-[var(--accent,#0071e3)] px-3 text-xs font-semibold text-white transition-colors duration-150 hover:bg-[var(--accent-hover,#0077ed)] active:bg-[var(--accent-pressed,#0066cc)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent,#0071e3)] disabled:opacity-45 disabled:cursor-not-allowed";
export const input = "apple-field block min-h-8 w-full min-w-0 px-2.5 py-1.5 text-xs text-[var(--label-primary,#1d1d1f)]";
export const hint = "text-[11px] leading-relaxed text-[var(--label-secondary,#6e6e73)]";
export const card = "apple-surface-group p-2.5 space-y-2";
export const insetCard = "apple-inset-group p-2.5 space-y-2";
export const statTile = "apple-stat-tile";
export const section = "flex flex-col gap-2.5 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-3";
export const row = "flex flex-wrap items-center gap-1.5";

export function Options<T extends string>({label,value,items,change}:{
  label:string; value:T; items:[T,string,boolean?][]; change:(v:T)=>void;
}) {
  return <div role="group" aria-label={label} className="flex gap-0.5 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5">
    {items.map(([id,title,disabled]) => <button type="button" key={id} disabled={disabled} aria-pressed={value===id}
      className="flex-1 rounded-[7px] px-1.5 py-1.5 font-medium text-[var(--label-secondary,#6e6e73)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper,#ffffff)] aria-pressed:shadow-2xs aria-pressed:text-[var(--accent,#0071e3)] disabled:opacity-35"
      onClick={()=>change(id)}>{title}</button>)}
  </div>;
}
export const reasons:Record<string,string> = {
  INVALID_BRIEF:"请将目标写成简短文字，避免斜杠、路径、坐标或联系方式。返回任务书后重试。",
  PROVIDER_UNAVAILABLE:"模型未响应。请检查连接和本地服务，或改选本地计算。",
  RELAY_LOGIN_REQUIRED:"请重新登录模型服务，或改选本地计算。",
  RELAY_BALANCE_LOW:"模型服务余额不足。可先改选本地计算。",
  RELAY_UNAVAILABLE:"模型服务暂时不可用。请稍后重试，或改选本地计算。",
  PROVIDER_OUTPUT_INVALID:"未获得可校核的两套方案。请调整目标或改用本地计算。",
  WRONG_ACTION_TARGET:"对象类型不适用", EVIDENCE_OBJECT_MISMATCH:"证据不属于当前对象", LOCKED_OR_PROTECTED:"对象已锁定或受保护",
  INVALID_FEATURE_GEOMETRY:"几何无效", INVALID_GATE_PAIR:"入口不成对", OUTSIDE_CORRIDOR:"超出走廊", OUTSIDE_SCOPE:"超出研究范围",
  LOCKED_CONFLICT:"与锁定对象冲突", WALK_NETWORK_MISSING:"缺少步行路网", ACCESS_CLOSED:"当前时段未开放",
  ACCESS_UNVERIFIED:"通行权未核实", PROTECTION_UNVERIFIED:"保护状态未核实", ANCHOR_UNVERIFIED:"锚点未核实",
  DUPLICATE_ACTION:"重复动作", KEEP_REMOVE_CONFLICT:"保留和拆除讨论冲突", PATH_COURTYARD_CONFLICT:"通道和院落冲突，请取消其中一项",
  DEPENDENCY_MISSING:"缺少前置动作", PREVIEW_STALE:"原方案已过期", UNKNOWN_OR_DUPLICATE_ACTION:"动作已变动或重复",
  DISCUSSION_ONLY:"只供讨论", VERIFY_ON_SITE:"需现场确认", NO_MATCHED_SAMPLES:"没有匹配的样本", MISSING_R800:"缺 R800 指标",
  PRIORITY_CHECK:"优先踏勘", ACCESS_TIME_UNVERIFIED:"开放时段待核实", EVIDENCE_MISSING:"缺少有效证据",
};
export function StatusLine({status,reason}:{status:Status; reason?:string}) {
  const cls = status==="ok" ? "text-emerald-800" : status==="insufficient_data" ? "text-amber-800" : "text-rose-700";
  return <span className={cls}>{statuses[status] || "尚未核实"}{reason && !["ok","OK"].includes(reason) && <> · {reasons[reason] || reason}</>}</span>;
}

export function Inspector({run,selected,pick,locate,read,evidence,children}:{
  run:Run; selected:string; pick:(ref:string)=>void; locate:(ref:string)=>void;
  read:(item:ObjectRef)=>void; evidence?:ReactNode; children?:ReactNode;
}) {
  const [filter,setFilter]=useState("");
  const item=run.feature_catalog.find(i=>i.feature_ref===selected);
  const filtered = run.feature_catalog.filter(i=>description(i).includes(filter) || i.feature_ref.includes(filter));
  const list=filtered.slice(0,150);
  if (item && !list.includes(item)) list.unshift(item);
  return <div className={card}>
    <div className="flex items-center justify-between gap-2">
      <b>当前选区 · {run.feature_catalog.length} 个对象</b>
      <button type="button" className={button} onClick={()=>locate("")}>定位范围</button>
    </div>
    {run.feature_catalog.length>12 && <input className={input} type="search" placeholder="查找对象名称或编号" aria-label="查找对象"
      value={filter} onChange={e=>setFilter(e.currentTarget.value)}/>}
    <select className={input} aria-label="当前对象" value={item?.feature_ref || ""} onChange={e=>pick(e.currentTarget.value)}>
      <option value="">在地图点选，或从列表选择</option>
      {list.map(f=><option key={f.feature_ref} value={f.feature_ref}>{description(f)}</option>)}
    </select>
    {filtered.length>150 && <p className={hint}>列出前 150 个结果。输入编号缩小范围。</p>}
    {item ? <>
      <div className={row}>
        <span>{objectNames[item.kind] ?? item.kind} · {item.verified ? "已核实" : "未核实"}{item.locked && " · 锁定"}</span>
        <button type="button" className={button} disabled={!item.geometry} onClick={()=>locate(selected)}><Crosshair size={14}/>定位</button>
        <button type="button" className={button} onClick={()=>read(item)}>查证据</button>
      </div>
      <p className={hint}>{item.feature_ref} · 来源：{item.evidence_refs?.join("、") || "暂缺"}</p>
      {evidence}
    </> : <p className={hint}>{selected ? selected+" · 仅为图上结果，现状对象未匹配。" : "灰色为现状；红线不可改。选中后以蓝色突出显示。"}</p>}
    {children}
  </div>;
}

export function AddAction({item,run,add}:{item:ObjectRef;run:Run;add:(i:number,a:Draft)=>void}) {
  const ops=allowedOps(item);
  const [op,setOp]=useState<Op>(ops[0]);
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const [width,setWidth]=useState("2.5");
  const gates=run.feature_catalog.filter(i=>i.kind==="gate");
  const connect=op==="connect";
  const invalid=connect && (!start || !end || start===end || !Number.isFinite(+width) || +width<=0 || +width>100);
  return <>
    <select className={input} aria-label="拟议动作" value={op} onChange={e=>setOp(e.currentTarget.value as Op)}>
      {ops.map(v=><option key={v} value={v}>{opLabel(v)}</option>)}
    </select>
    {op==="discuss_removal" && <p className={hint}>只做讨论标记，不移除建筑，不减面积。</p>}
    {connect && <>
      {gates.length<2 && <p role="status">缺少入口，暂不能建立连接。</p>}
      {["起点","终点"].map((title,i)=><select className={input} key={i} value={i?end:start} aria-label={title}
        onChange={e=>(i?setEnd:setStart)(e.currentTarget.value)}>
        <option value="">选择{title}</option>
        {gates.map(g=><option key={g.feature_ref} value={g.feature_ref}>{description(g)}</option>)}
      </select>)}
      <label className={row}>通道宽度（米）
        <input type="number" min={0.1} max={100} step={0.1} className={input+" flex-1"} value={width} onChange={e=>setWidth(e.currentTarget.value)}/>
      </label>
    </>}
    <div className={row}>
      {["A","B"].map((v,i)=><button type="button" key={v} className={button+" flex-1"} disabled={invalid}
        onClick={()=>add(i,{op,feature_ref:item.feature_ref,...(connect ? {start_ref:start,end_ref:end,width_m:+width} : {})})}>
          加入 {v} 案</button>)}
    </div>
  </>;
}

export function Metrics({receipt}:{receipt:Receipt}) {
  const rows=rowsFor(receipt);
  return <section className={section}>
    <div className={row}><b>{receipt.label || "校核结果"}</b>
      <StatusLine status={receipt.status} reason={receipt.reason_code}/></div>
    {rows.length>0 && <dl className="grid grid-cols-2 gap-1.5">
      {rows.map(r=><div key={r.key} className="rounded-xl bg-slate-500/[.06] px-2 py-1.5">
        <dt className={hint}>{r.title}</dt><dd className="font-semibold tabular-nums">{r.display}</dd>
      </div>)}
    </dl>}
    {rows.some(v=>v.key.startsWith("conditional")) && <p className={hint}>假设值以通道开放为前提，不能当作已实现的改善。</p>}
  </section>;
}

export function ActionList({actions,selected,pick,toggle,locked}:{
  actions:Action[]; selected:string[]; pick:(s:string)=>void; toggle?:(s:string)=>void; locked:boolean;
}) {
  return <ul className="flex flex-col gap-1.5">
    {actions.map((a,index)=>{
      const id=actId(a), target=actTarget(a);
      return <li key={id || index} className="flex items-start gap-2 rounded-xl border border-slate-300/70 p-2">
        {toggle && <input type="checkbox" aria-label={"选入 C 案 "+id} checked={selected.includes(id)}
          className="mt-1 size-4 shrink-0 accent-blue-600" disabled={locked || !id || a.status==="stale"}
          onChange={()=>toggle(id)}/>}
        <div className="min-w-0">
          <button type="button" className="text-left font-semibold hover:text-blue-700" disabled={!target} onClick={()=>pick(target)}>
            {id} · {opLabel(a.op ?? a.action?.op)} · {target}</button>
          <p><StatusLine status={a.status} reason={a.reason_code}/></p>
          <p className={hint}>来源：{a.origin || "未标注"} · {a.evidence_refs?.join("、") || "证据待补"}</p>
        </div>
      </li>;
    })}
  </ul>;
}

export function StreetList({receipt,pick}:{receipt:Receipt;pick:(s:string)=>void}) {
  const [filter,setFilter]=useState<"all"|"priority"|"missing">("all");
  const [size,setSize]=useState(30);
  const roads=(receipt.features?.features??[]).filter(f=>f.properties?.kind==="road");
  const visible=roads.filter(f=>filter==="all" || (filter==="priority" ? f.properties.priority === true :
    f.properties.status==="insufficient_data" || f.properties.gvi_pct==null || f.properties.r800==null));
  return <section className={section}>
    <p className={hint}>红色为建议踏勘，橙色为缺测。R800 表示网络整合度，不是真实人流。</p>
    <Options label="街段筛查" value={filter} items={[["all","全部"],["priority","优先踏勘"],["missing","缺测"]]} change={v=>{setFilter(v);setSize(30);}}/>
    {!visible.length && <p>未找到匹配街段。</p>}
    {visible.slice(0,size).map((f,i)=>{
      const p=f.properties;
      return <button type="button" key={i} className={card+" text-left hover:bg-blue-50"} onClick={()=>pick(featureKey(f))}>
        <b>{featureKey(f)}</b> · {p.priority===true ? "优先踏勘" : <StatusLine status={p.status} reason={p.reason_code}/>}
        <p>R800 {numberText(p.r800)} · 绿视率 {numberText(p.gvi_pct,"%")} · 样本 {numberText(p.sample_count)}</p>
        <p className={hint}>{Array.isArray(p.evidence_refs) && p.evidence_refs.join("、")}</p>
      </button>;
    })}
    {visible.length>size && <button type="button" className={button} onClick={()=>setSize(v=>v+30)}>查看更多街段</button>}
  </section>;
}
