import { apiGet, apiPost, buildApiUrl, ensureRuntimeInitialized, getSessionToken } from "../../services/apiClient";
import { base, type Receipt, type Run, type Summary } from "./contract";

export type Discovery={configured_model_available?:boolean; configured_model_kind?:string|null; configured_model_name?:string|null; requires_remote_consent?:boolean};
export type FileType="gpkg"|"geojson"|"png";
export type Evidence=Receipt & {facts?:unknown; approved_facts?:unknown; evidence?:unknown};
export const runUrl=(ref:string)=>base+"/runs/"+encodeURIComponent(ref);
export const discover=(signal:AbortSignal)=>apiGet<Discovery>(base+"/skills",undefined,{signal});
export const savedRuns=(signal:AbortSignal)=>apiGet<{items:Summary[]}>(base+"/runs/saved",undefined,{signal});
export const getRun=(ref:string,signal:AbortSignal)=>apiGet<Run>(runUrl(ref),undefined,{signal});
export const createRun=(body:object,signal:AbortSignal)=>apiPost<Run>(base+"/runs",body,{signal});
export function post(run:Run,path:"preview"|"composite"|"cancel"|"save"|"evidence",body:object,signal:AbortSignal) {
  return apiPost<Evidence>(runUrl(run.run_ref)+"/"+path,body,{signal});
}

export async function download(run:Run,artifact:string,format:FileType,signal:AbortSignal) {
  await ensureRuntimeInitialized();
  const url=buildApiUrl(runUrl(run.run_ref)+"/exports/"+format+"?artifact_ref="+encodeURIComponent(artifact));
  const response=await fetch(url,{signal,headers:{"X-UD-Token":getSessionToken()}});
  if (!response.ok) throw Error(response.status===409 ? "版本已失效，请重新打开任务。" : "导出失败，请重新打开已另存结果。");
  const blob=await response.blob();
  if (!blob.size || blob.type.includes("text/html")) throw Error("未获得有效的导出文件。");
  signal.throwIfAborted();
  const link=document.createElement("a");
  const ext=format==="gpkg" ? "gpkg.zip" : format;
  link.href=URL.createObjectURL(blob);
  link.download=(run.mode==="fixture" ? "教学示例_" : "")+(run.skill_id==="street_diagnosis" ? "街段筛查_" : "方案推演_")+run.run_ref.slice(-8)+"."+ext;
  document.body.appendChild(link);
  try { link.click(); }
  finally { link.remove(); window.setTimeout(()=>URL.revokeObjectURL(link.href),30000); }
}
