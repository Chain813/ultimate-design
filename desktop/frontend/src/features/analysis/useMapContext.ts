import { useEffect, useState } from "react";
import { apiGet } from "../../services/apiClient";
import { baseLabels, sameOwner, type BaseFlags, type Bounds, type ContextData, type Owner } from "./analysisScene";

type RequestResult = { key:string; data?:ContextData; issue?:string };

export function useMapContext(show:BaseFlags, owner?:Owner, bounds?:Bounds) {
  const [result,setResult]=useState<RequestResult>();
  const frame=bounds && JSON.stringify(bounds.map(n=>Number(n.toFixed(11))));
  const key=JSON.stringify([owner?.project_id,owner?.diagnosis_stamp,frame]);
  const active=!!frame && (show.buildings || show.water || show.rails);
  const match=result?.key===key ? result : undefined;
  useEffect(()=>{
    if(!active||!owner||!frame||match)return;
    let current=true;
    const timer=setTimeout(()=>{
      apiGet<ContextData>("/api/v1/diagnosis/analysis-map/context", {
        project_id:owner.project_id, diagnosis_stamp:owner.diagnosis_stamp, bounds:frame
      }).then(data=>{
        if(!current)return;
        if(!sameOwner(data,owner)||JSON.stringify(data.bounds)!==frame)
          throw Error("工程或底图范围已变化，请重新打开分析图。");
        setResult({key,data});
      }).catch(e=>{
        if(current)setResult({key,issue:e.message||"工程底图加载失败，请重新打开分析图。"});
      });
    },90);
    return ()=>{current=false;clearTimeout(timer);};
  },[owner,key,frame,match,active]);
  const omitted=match?.data?.omitted.filter(layer=>show[layer]).map(layer=>baseLabels[layer]);
  const issue=active && (match?.issue || (omitted?.length ? omitted.join("、")+"数据过多，请缩小范围或在导出图层中关闭对应图层。":""));
  return {data:match?.data, issue, blocked:active && (!match?.data||!!issue)};
}
