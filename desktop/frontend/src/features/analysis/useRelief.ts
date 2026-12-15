import {useEffect, useState} from "react";
import {apiUpload} from "../../services/apiClient";
import {sameOwner, type Owner, type Relief, type Bounds} from "./analysisScene";

type Response = Owner & Omit<Relief,"image"> & {png:string};
type LayerResult = {file:File; key:string; layer?:Relief; error?:string};

async function load(file:File, frame:string, owner:Owner):Promise<Relief> {
  if(file.size>64*1024**2)throw Error("高程限 64 MiB，请先裁至研究区及周边。");
  const form=new FormData();
  form.append("file",file);
  form.append("bounds",frame);
  form.append("project_id",owner.project_id);
  form.append("diagnosis_stamp",owner.diagnosis_stamp);
  const {png,...packet}=await apiUpload<Response>("/api/v1/diagnosis/analysis-map/relief",form);
  if(!sameOwner(packet,owner))throw Error("高程与当前工程不匹配，请重新打开分析图。");
  const image=new Image();
  image.src="data:image/png;base64,"+png;
  await image.decode();
  if(image.naturalWidth!==packet.grid[0]||image.naturalHeight!==packet.grid[1])
    throw Error("晕渲影像未能正确解码，请重新选择。");
  return {...packet,image};
}

/** Keep only the chosen file and one matching render in memory. Metric changes reuse it. */
export function useRelief(file?:File, data?:Owner, bounds?:Bounds) {
  const [result,setResult]=useState<LayerResult>();
  const frame=bounds && JSON.stringify(bounds.map(n=>Number(n.toFixed(11))));
  const key=JSON.stringify([data?.project_id,data?.diagnosis_stamp,frame]);
  const match=file && result?.file===file && result.key===key ? result : null;
  useEffect(()=>{
    if(!file){setResult(undefined);return;}
    if(!data||!frame||match)return;
    let active=true;
    // Allow dimension edits to settle before reprojecting a different crop.
    const timer=setTimeout(()=>{
      load(file,frame,data).then(layer=>{
        if(active)setResult({file,key,layer});
      }).catch(error=>{
        if(active)setResult({file,key,error:error.message||"无法载入高程。"});
      });
    },220);
    return ()=>{active=false;clearTimeout(timer);};
  },[file,data,frame,key,match]);
  const layer=match?.layer;
  const blocked=!!file&&!layer;
  const issue=match?.error || (file&&!frame?"高程晕渲需要北向俯视，请改用研究红线或移除晕渲。":"");
  const label=layer
    ? (layer.source==="glo30"?"GLO-30 地表模型（含地物）":"本地高程")+" · 原像元约 "+
      layer.resolution_m.map(n=>Number(n.toPrecision(3))).join(" × ")+" m · 晕渲 "+
      layer.grid.join(" × ")+" · 覆盖 "+Math.floor(layer.coverage*100)+"%"+
      (layer.coverage<1?"（缺测处透明）":"")
    : !file?"未加载高程":issue?"高程不可用":"正在计算晕渲…";
  return {layer,blocked,issue,label};
}
