import { useLayoutEffect, useState } from "react";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { executeUiAction } from "../../utils/uiActionBus";
import {
  briefGoals, modeTitles, skillTitles, makeStart, siteAttachment,
  type Project, type Mode, type Skill, type Summary,
} from "./contract";
import { Options, button, card, hint, input, primary, section } from "./HarnessControls";

// Keep only the unfinished input in this map session. Never retain an authorization or model request.
export type BriefDraft={scope:string; skill:Skill; goals:Record<Skill,string>; file?:File; mode:Mode};
export type BriefRef={current:BriefDraft|null};

export function TaskBrief({project,available,remote,modelName,history,submit,reopen,draft,scope,clearError,compiledSiteData,onClearCompiledSiteData}:{
  draft?:BriefRef; scope?:string; clearError:()=>void;
  project:Project; available:boolean; remote:boolean; modelName?:string; history:Summary[];
  submit:(payload:()=>Promise<ReturnType<typeof makeStart>>)=>void;
  reopen:(id:string)=>void;
  compiledSiteData?:{label:string; data:object}|null;
  onClearCompiledSiteData?:()=>void;
}) {
  const [restored]=useState(()=>draft?.current?.scope===scope ? draft?.current ?? null : null);
  const [mode,setMode]=useState<Mode>(restored?.mode==="fixture" ? "fixture" : "manual");
  const [skill,setSkill]=useState<Skill>(restored?.skill ?? "renewal_variants");
  const [goals,setGoals]=useState(restored?.goals ?? briefGoals);
  const [file,setFile]=useState<File | undefined>(restored?.file);
  useLayoutEffect(()=>{if(draft && scope) draft.current={scope,skill,goals,file,mode};},[draft,scope,skill,goals,file,mode]);
  const [verified,setVerified]=useState(false);
  const [consent,setConsent]=useState(false);
  const [intent,setIntent]=useState("improve_walkability");
  const relay=mode==="configured_model" && remote;
  const fixture=mode==="fixture";
  const attachable=!fixture && skill==="renewal_variants";
  const missing=!fixture && (!Number.isInteger(project.version) || !project.boundaryRevision);
  const start=async()=>{
    if (relay && !consent) throw Error("请先确认是否允许发送本次摘要。");
    const body={
      ...makeStart(project,skill,mode,goals[skill]),
      ...(relay ? {public_data_confirmed:true,allow_remote_summary:true,brief_intent:intent} : {}),
    };
    if (!attachable) return body;
    if (file) {
      if (file.size>512*1024 || !verified) throw Error("仅接受 512 KiB 内、已人工核实的现场资料。");
      const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
      return {...body,site_data:siteAttachment(text)};
    }
    if (compiledSiteData) {
      return {...body,site_data:compiledSiteData.data};
    }
    return body;
  };

  return <>
    <Options label="选择任务" value={skill} items={[["renewal_variants",skillTitles.renewal_variants],["street_diagnosis",skillTitles.street_diagnosis]]}
      change={v=>{if(v===skill)return;clearError();setSkill(v);setMode("manual");setFile(undefined);setVerified(false);setConsent(false);}}/>
    <label className="space-y-1.5 block">数据与方法
      <select className={input} aria-label="数据与方法" value={mode} onChange={e=>{clearError();setMode(e.currentTarget.value as Mode);if(e.currentTarget.value==="fixture")setFile(undefined);setVerified(false);setConsent(false);}}>
        <option value="manual">当前项目 · 本地计算</option>
        {skill==="renewal_variants" && <option value="configured_model" disabled={!available}>{available ? "当前项目 · 模型辅助" : "模型未启用，可手工推演"}</option>}
        <option value="fixture">{modeTitles.fixture}</option>
      </select>
    </label>
    {restored && <p className={hint} role="status">工程数据已更新，已保留本次目标。请重新核对资料及计算方式。</p>}
    {fixture && <p className="rounded-xl bg-amber-50 p-2 text-amber-900">合成数据独立演练，不是项目实景。仅用本地样例，不调用模型。</p>}
    {relay ? <div className={card}>
      <label>发送给 {modelName || "云端模型"} 的任务类型
        <select className={input} value={intent} onChange={e=>{setIntent(e.currentTarget.value);setConsent(false);}}>
          <option value="improve_walkability">优化步行通达性</option><option value="preserve_existing">优先保留现状</option>
          <option value="review_public_space">评估公共空间</option>
        </select>
      </label>
      <label className="flex gap-2 items-start"><input type="checkbox" checked={consent} onChange={e=>setConsent(e.currentTarget.checked)} className="size-4 shrink-0"/>
        我确认项目及现场调查资料可公开，允许本次预演发送匿名对象和核验摘要，不传目标原文、文件、街景或坐标。可能产生用量费用。</label>
    </div> : mode==="configured_model" && <p className={hint}>使用已配置的本地模型。目标与允许的对象摘要将在点击预演后发送。</p>}
    <label className="block space-y-1.5">本次目标
      <textarea className={input+" resize-y"} rows={3} maxLength={300} value={goals[skill]} onChange={e=>setGoals({...goals,[skill]:e.currentTarget.value})}/>
    </label>
    <dl className={card}>
      <div><dt className={hint}>不可改动</dt><dd>{fixture?"示例红线":"项目红线"}、现状道路与建筑轮廓</dd></div>
      {skill==="renewal_variants" ? <>
        <div><dt className={hint}>待核查</dt><dd>保护名录、入口开放时段、全程通行权</dd></div>
        <div><dt className={hint}>比较指标</dt><dd>步行距离、公共空间面积、基底变化。其他目标由人评议。</dd></div>
      </> : <>
        <div><dt className={hint}>待核查</dt><dd>街段与绿视率采样点匹配、样本覆盖</dd></div>
        <div><dt className={hint}>筛查指标</dt><dd>R800 整合度、绿视率和样本数，不推断实际人流。</dd></div>
      </>}
    </dl>
    {attachable && <div className={section + " space-y-2"}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-slate-900">现场调查核验资料（选填）</span>
        <button
          type="button"
          className={primary}
          onClick={() => executeUiAction({ kind: "navigate", label: "从底图勾选核验生成（免写 JSON）", params: { harnessSection: "draft" } })}
        >
          从底图勾选核验生成（免写 JSON）
        </button>
      </div>
      {compiledSiteData && !file && <p className="rounded-lg bg-emerald-50 p-1.5 text-[11px] text-emerald-900">
        已载入进场草案：{compiledSiteData.label} {onClearCompiledSiteData && <button type="button" className={button}
          onClick={onClearCompiledSiteData}>清除</button>}
      </p>}
      <details open={file ? true : undefined}>
        <summary className="cursor-pointer text-[11.5px] text-slate-600">高级：导入原始 JSON 核验文件（≤512 KiB）</summary>
        <p className={hint + " mt-1"}>选择 UTF-8 JSON（≤512 KiB），须含来源、核实声明和对象集。只核验建筑时，也可不附资料，直接进入任务选择建筑并下载模板。</p>
        <input type="file" key={file ? "selected" : "empty"} className={file ? "hidden" : "block w-full py-2"} hidden={!!file} aria-label="现场资料" accept=".json,application/json"
          onChange={e=>{clearError();setFile(e.currentTarget.files?.[0]);setVerified(false);setConsent(false);}}/>
        {file && <p className={hint}>已选：{file.name} <button type="button" className={button}
          onClick={()=>{clearError();setFile(undefined);setVerified(false);setConsent(false);}}>移除现场资料</button></p>}
        {file && <label className="flex items-start gap-2"><input type="checkbox" checked={verified} onChange={e=>{setVerified(e.currentTarget.checked);setConsent(false);}}/>我已确认来源与现场调查相符</label>}
      </details>
    </div>}
    {missing && (
      <ActionableBlockerCard
        severity="warning"
        compact
        title="需先保存本项目研究红线"
        message="请先在地图上绘制或导入项目研究红线，再启动当前项目的方案推演；也可直接体验独立教学示例。"
        actions={[
          { kind: "open_redline_drawer", label: "绘制红线", primary: true },
          { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
          {
            kind: "load_demo_case",
            label: "切换到教学示例",
            onClick: () => {
              clearError();
              setMode("fixture");
              setFile(undefined);
              setVerified(false);
              setConsent(false);
            },
          },
        ]}
      />
    )}
    <button type="button" className={primary} disabled={missing || (relay && !consent) || !goals[skill].trim() || (attachable && !!file && !verified) || !project.project}
      onClick={()=>submit(start)}>确认任务书，查看对象</button>
    {history.length>0 && <details className={section}>
      <summary className="cursor-pointer font-semibold">已另存 · {history.length} 份</summary>
      <ul className="mt-2 flex flex-col gap-1.5">{history.map(item=><li key={item.run_ref}>
        <button type="button" className={button+" w-full justify-start text-left"} onClick={()=>reopen(item.run_ref)}>
          {skillTitles[item.skill_id]} · {modeTitles[item.mode]} · {item.run_ref.slice(-6)}</button>
      </li>)}</ul>
    </details>}
  </>;
}
