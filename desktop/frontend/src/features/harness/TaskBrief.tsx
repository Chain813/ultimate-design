import { useState } from "react";
import {
  briefGoals, modeTitles, skillTitles, makeStart, siteAttachment,
  type Project, type Mode, type Skill, type Summary,
} from "./contract";
import { Options, button, card, hint, input, primary, section } from "./HarnessControls";

export function TaskBrief({project,available,remote,history,submit,reopen}:{
  project:Project; available:boolean; remote:boolean; history:Summary[];
  submit:(payload:()=>Promise<ReturnType<typeof makeStart>>)=>void;
  reopen:(id:string)=>void;
}) {
  const [mode,setMode]=useState<Mode>("manual");
  const [skill,setSkill]=useState<Skill>("renewal_variants");
  const [goals,setGoals]=useState(briefGoals);
  const [file,setFile]=useState<File>();
  const [verified,setVerified]=useState(false);
  const [consent,setConsent]=useState(false);
  const [intent,setIntent]=useState("improve_walkability");
  const relay=mode==="configured_model" && remote;
  const fixture=mode==="fixture";
  const manual=mode==="manual" && skill==="renewal_variants";
  const missing=!fixture && (!Number.isInteger(project.version) || !project.boundaryRevision);
  const start=async()=>{
    const body=makeStart(project,skill,mode,goals[skill]);
    if (relay) {
      if (!consent) throw Error("请先确认是否允许发送本次摘要。");
      return {...body,public_data_confirmed:true,allow_remote_summary:true,brief_intent:intent};
    }
    if (!file || !manual) return body;
    if (file.size>512*1024 || !verified) throw Error("仅接受 512 KiB 内、已人工核实的现场资料。");
    const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
    return {...body,site_data:siteAttachment(text)};
  };

  return <>
    <Options label="选择任务" value={skill} items={[["renewal_variants",skillTitles.renewal_variants],["street_diagnosis",skillTitles.street_diagnosis]]}
      change={v=>{setSkill(v);setMode("manual");setFile(undefined);setVerified(false);setConsent(false);}}/>
    <label className="space-y-1.5 block">数据与方法
      <select className={input} aria-label="数据与方法" value={mode} onChange={e=>{setMode(e.currentTarget.value as Mode);setFile(undefined);setVerified(false);setConsent(false);}}>
        <option value="manual">当前项目 · 本地计算</option>
        {skill==="renewal_variants" && <option value="configured_model" disabled={!available}>{available ? "当前项目 · 模型辅助" : "模型未启用，可手工推演"}</option>}
        <option value="fixture">{modeTitles.fixture}</option>
      </select>
    </label>
    {fixture && <p className="rounded-xl bg-amber-50 p-2 text-amber-900">合成数据独立演练，不是项目实景。仅用本地样例，不调用模型。</p>}
    {relay ? <div className={card}>
      <label>发送给 Gemini 的任务类型
        <select className={input} value={intent} onChange={e=>{setIntent(e.currentTarget.value);setConsent(false);}}>
          <option value="improve_walkability">优化步行通达性</option><option value="preserve_existing">优先保留现状</option>
          <option value="review_public_space">评估公共空间</option>
        </select>
      </label>
      <label className="flex gap-2 items-start"><input type="checkbox" checked={consent} onChange={e=>setConsent(e.currentTarget.checked)} className="size-4 shrink-0"/>
        我确认项目资料可公开，并允许本次预演发送匿名对象和指标摘要，不传目标原文、图纸、街景或坐标。可能产生用量费用。</label>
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
    {manual && <details className={section}>
      <summary className="cursor-pointer font-medium">已有现场调查？附加工作锚点（选填）</summary>
      <p className={hint}>选择 UTF-8 JSON（≤512 KiB），须含来源 source_ref、核实声明 human_verified、入口点及院落或走廊面 features、步行网络 walk_network 与起终点时段 walk_request。</p>
      <input type="file" className="block w-full py-2" aria-label="现场资料" accept=".json,application/json"
        onChange={e=>{setFile(e.currentTarget.files?.[0]);setVerified(false);setConsent(false);}}/>
      {file && <label className="flex items-start gap-2"><input type="checkbox" checked={verified} onChange={e=>setVerified(e.currentTarget.checked)}/>我已确认来源与现场调查相符</label>}
    </details>}
    {missing && <p role="status" className="text-amber-900">请先在「数据与底图」导入或绘制项目红线。也可以切换到独立教学示例。</p>}
    <button type="button" className={primary} disabled={missing || (relay && !consent) || !goals[skill].trim() || (manual && !!file && !verified) || !project.project}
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
