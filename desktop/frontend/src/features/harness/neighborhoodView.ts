export function metricDisplay(value:number|null|undefined,unit=""){
  return value==null||!Number.isFinite(value) ? "未知" : Number(value.toFixed(2)).toLocaleString("zh-CN")+unit;
}
export function modeLabel(mode:string|undefined){
  return mode==="configured_local" ? "本机模型"
    : mode==="configured_remote" ? "DeepSeek 云端模型"
    : mode==="local_rules" ? "本地规则（不是 AI）"
    : mode==="scripted" ? "脚本回放（不是实际模型）" : "执行来源未记录";
}
export function decisionAllowed(result:{stale?:boolean,adopted_variant?:string|null,comparability?:{comparable?:boolean}}|undefined, confirmed:boolean){
  return !!(result && confirmed && !result.stale && !result.adopted_variant && result.comparability?.comparable);
}
export function pointEdit(feature_ref:string,xy:[number,number]){
  if(xy.length!==2 || !xy.every(Number.isFinite) || Math.abs(xy[0])>180 || Math.abs(xy[1])>90)
    throw new Error("地图坐标无效。");
  return {feature_ref,geometry:{type:"Point",coordinates:xy}};
}export function shapeEdit(feature_ref:string,kind:string,text:string){
  if(text.length>240000)throw new Error("几何超出本次编辑上限。");
  let g:{type:string,coordinates:unknown};
  try{g=JSON.parse(text);}catch{throw new Error("几何 JSON 无法读取。");}
  if(!g||g.type!==kind||!["LineString","Polygon","MultiPolygon"].includes(kind))
    throw new Error("修改前后的几何类型必须相同。");
  const point=(xy:unknown)=>Array.isArray(xy)&&xy.length===2&&xy.every(Number.isFinite)
    &&Math.abs(xy[0])<=180&&Math.abs(xy[1])<=90;
  const line=(xy:unknown)=>Array.isArray(xy)&&xy.length>=2&&xy.every(point);
  const polygon=(rings:unknown)=>Array.isArray(rings)&&rings.length>0&&rings.every(ring=>line(ring)
    &&ring.length>=4&&ring[0][0]===ring.at(-1)[0]&&ring[0][1]===ring.at(-1)[1]);
  if(kind==="LineString"&&!line(g.coordinates))throw new Error("步道至少需要两个有效坐标。");
  if(kind==="Polygon"&&!polygon(g.coordinates))throw new Error("多边形各环必须闭合。");
  if(kind==="MultiPolygon"&&(!Array.isArray(g.coordinates)||!g.coordinates.length||!g.coordinates.every(polygon)))
    throw new Error("多面几何各环必须闭合。");
  return {feature_ref,geometry:{type:g.type,coordinates:g.coordinates}};
}const reasons:Record<string,string>={
  NO_VERIFIED_NETWORK:"缺少已核验的可通行路网；普通道路图层不能代替现场资料。",
  NO_VERIFIED_EXISTING_FACILITIES:"没有已核验的现状设施，现状覆盖未知。",
  NO_ELIGIBLE_PAIR:"没有同时通过校验的存量利用和新增候选地。",
  NO_VERIFIED_ROUTE:"缺少能够核实的通行路线。",
  NETWORK_INCOMPLETE:"部分路段未核验，未纳入可通行路网。",
  FACILITY_INVENTORY_INCOMPLETE:"部分设施缺少核验资料。",
  CAPACITY_UNKNOWN:"设施容量未知，不判定供需是否达标。",
  NODE_SAMPLE_ONLY:"缺少实测需求点，只计算可达路网节点。",
  MISSING_ORIGINS:"缺少需求点或可作为样点的有效路网节点。",
  ORIGINS_UNLINKED:"部分需求点未接入可通行路网。",
  UNREACHABLE_ORIGINS:"部分样点的通行情况未知。",
  POPULATION_UNKNOWN:"人口资料不齐，不推算可达人数。",
  LOCAL_MODEL_NOT_CONFIGURED:"请先在「模型与生图设置」配置本机 Ollama 模型。",
  LOCAL_PROVIDER_UNAVAILABLE:"本机 Ollama 服务未响应；未转用远端模型。",
  LOCAL_MODEL_MISSING:"在本机 Ollama 未找到所选模型。",
  REMOTE_MODEL_NOT_CONFIGURED:"请先登录 UrbanDraw（deepseek-flash）或在设置/.env 配置 DEEPSEEK_API_KEY。",
  RELAY_LOGIN_REQUIRED:"UrbanDraw 账号未登录或会话已过期，请先重新登录。",
  RELAY_BALANCE_LOW:"UrbanDraw 账户余额不足，本次未生成方案。",
  RELAY_UNAVAILABLE:"UrbanDraw 中转服务暂不可用，本次未生成方案。",
  REMOTE_MODEL_CONFIRMATION_REQUIRED:"请先勾选确认允许发送脱敏摘要至 DeepSeek API。",
  OUTBOUND_CONSENT_REQUIRED:"需由用户显式授权后才可调用远端模型。",
  DEEPSEEK_AUTH_ERROR:"DeepSeek API 密钥无效或无权限，请检查配置。",
  DEEPSEEK_BALANCE_LOW:"DeepSeek 账户余额不足，本次未生成方案。",
  DEEPSEEK_RATE_LIMITED:"DeepSeek 请求受限，请稍后重试。",
  DEEPSEEK_UNAVAILABLE:"DeepSeek 服务暂不可用，本次未生成方案。",
  REMOTE_PROVIDER_ERROR:"远端模型未返回符合协议的工具 JSON，本次未生成方案。",
  REMOTE_PROFILE_CHANGED:"远端模型配置在运行中发生变化，已中止本次任务。",
  PROVIDER_UNAVAILABLE:"模型未返回结果，本次未生成方案；请核对模型服务。",
  OUTSIDE_SCOPE:"修改超出研究边界。",
  OUTSIDE_CORRIDOR:"步道不在获准通道内。",
  OUTSIDE_PARCEL:"修改超出可用地块。",
  LOCKED_CONFLICT:"修改与锁定对象冲突。",
  CANCELLED:"执行已停止，未采用方案。",
};
export function explainReason(code:string|undefined){
  if(!code||code.toUpperCase()==="OK")return "";
  return reasons[code.toUpperCase()] ?? ("当前操作没有完成。错误代码："+code);
}
type PlanCollection=import("../../types/api").GeoJsonFeatureCollection;
export const overlayCanSelect=(moving:boolean,pending:boolean)=>!moving&&!pending;
export function entrancePreview(data:PlanCollection,ref:string,xy:[number,number]):PlanCollection {
  const identity=(p:PlanCollection["features"][number])=>String(p.properties.feature_ref??p.id??"");
  const target=data.features.find(f=>identity(f)===ref&&f.properties.kind==="entrance"&&f.geometry.type==="Point");
  if(!target)return data;
  const next=pointEdit(ref,xy).geometry;
  const candidate=target.properties.candidate_ref;
  return {...data,features:data.features.map(f=>{
    if(f===target)return {...f,geometry:next};
    if(candidate&&f.properties.candidate_ref===candidate&&f.properties.kind==="walk_link"&&f.geometry.type==="LineString"){
      const coordinates=f.geometry.coordinates;
      if(Array.isArray(coordinates)&&coordinates.length>=2){
        return {...f,geometry:{type:"LineString",coordinates:[...coordinates.slice(0,-1),xy]}};
      }
    }
    return f;
  })};
}