import type { GeoJsonFeature as Feature, GeoJsonFeatureCollection as Collection } from "../../types/api";

export const base = "/api/v1/harness-r0";
export type Status = "ok" | "blocked" | "insufficient_data" | "stale";
export type Skill = "renewal_variants" | "street_diagnosis";
export type Mode = "manual" | "fixture" | "configured_model";
export type View = "base" | "A" | "B" | "C" | "diagnostic";

export interface ObjectRef {
  feature_ref: string;
  kind: string;
  label?: string;
  geometry?: Feature["geometry"];
  evidence_refs?: string[];
  verified?: boolean;
  locked?: boolean;
}

export interface Action {
  id?: string;
  action_ref?: string;
  feature_ref?: string;
  op?: string;
  status: Status;
  reason_code?: string;
  evidence_refs?: string[];
  action?: { op?: string; feature_ref?: string; corridor_ref?: string; rationale?: string };
  origin?: string;
}

export type Survey = { feature_ref?: string; reason_code?: string; next_action?: string; evidence_refs?: string[] };
export interface Receipt {
  status: Status;
  reason_code?: string;
  run_ref?: string;
  snapshot_ref?: string;
  scope_ref?: string;
  artifact_ref?: string;
  action_set_sha256?: string;
  ruleset_rev?: string;
  metrics_rev?: string;
  variant?: string;
  label?: string;
  variants?: Receipt[];
  metrics?: Record<string, unknown>;
  features?: Collection;
  survey_items?: Survey[];
  action_receipts?: Action[];
  evidence_refs?: string[];
  saved?: boolean;
}
export type Summary = {run_ref: string; mode: Mode; skill_id: Skill; artifact_ref?: string};
export interface Run extends Summary {
  archive_only?: boolean;
  saved_artifact?: Receipt;
  compare_alternatives?: Receipt[];
  project_id?: string;
  project_version?: number;
  scope_ref: string;
  snapshot_ref: string;
  status: Status;
  reason_code?: string;
  boundary?: Feature["geometry"];
  feature_catalog: ObjectRef[];
  preview?: Receipt;
  composite?: Receipt;
  saved?: boolean;
}
export interface Project { project: string; version?: number; boundaryRevision?: string | null }

export const statuses: Record<Status,string> = {
  ok: "通过本地校核", blocked: "规则阻止", insufficient_data: "资料不足", stale: "版本已失效",
};
export const operations = {
  repair: "保留修缮", reuse: "功能活化", discuss_removal: "拆除讨论",
  open_existing_gate: "复用出入口", organize_courtyard: "整理院落",
  connect: "步行连接", needs_verification: "待核查",
};
export type Op = keyof typeof operations;
export const objectNames: Record<string,string> = {
  building:"建筑", plot:"地块", road:"街段", gate:"入口", courtyard:"院落", corridor:"通道", survey_point:"测点", gvi:"绿视率测点",
};
export const briefGoals: Record<Skill,string> = {
  renewal_variants: "固定红线、保留主体与道路，比较现状通路复用和入口院落改造。",
  street_diagnosis: "从 R800 整合度高、绿视率偏低的街段中，找出优先踏勘对象。",
};
export const modeTitles: Record<Mode,string> = {
  manual:"本地手工", fixture:"教学示例 · 合成数据", configured_model:"模型辅助",
};
export const skillTitles: Record<Skill,string> = {
  renewal_variants:"拆改留比选", street_diagnosis:"街段筛查",
};
export const opLabel = (op?: string) => operations[op as Op] ?? "核查对象";
export const description = (item: ObjectRef) => item.label || (objectNames[item.kind] ?? "对象") + " · " + item.feature_ref;
export const actId = (act: Action) => act.action_ref || act.id || "";
export const actTarget = (act: Action) => act.feature_ref || act.action?.feature_ref || act.action?.corridor_ref || "";
export function makeStart(project: Project, skill: Skill, mode: Mode, goal: string) {
  if (!project.project || !goal.trim()) throw Error("请先选择工程并填写目标。");
  if (mode !== "fixture" && !Number.isInteger(project.version)) throw Error("工程数据还未就绪。");
  return {
    project_id: project.project,
    ...(mode === "fixture" ? {} : {project_version:project.version, boundary_revision:project.boundaryRevision}),
    skill_id: skill, mode, confirm_brief:true, brief:{goal:goal.trim()},
  };
}

export function requireMatch(project: Project, run: Run) {
  const archive = run.archive_only && run.saved && run.saved_artifact && run.project_id === project.project;
  if (run.status === "stale" || (run.project_id && run.project_id !== project.project)
      || (run.archive_only && !archive)
      || (!archive && run.mode !== "fixture" && run.project_version != null && run.project_version !== project.version)) {
    throw Error("数据已变动。请在当前工程重新创建任务。");
  }
  if (!run.run_ref || !run.scope_ref || !run.snapshot_ref || !Array.isArray(run.feature_catalog))
    throw Error("任务尚未建立，请核查当前项目的红线和数据。");
  // Disk archives keep a receipt object, not its identifier. The backend intentionally omits
  // the live catalog and preview, but records full comparison branches for a read-only replay.
  if (run.archive_only && run.saved && run.saved_artifact) {
    const receipt=run.saved_artifact;
    if (!receipt.artifact_ref || !sameTask(run,receipt)) throw Error("无法核对归档回执。");
    return run.skill_id==="street_diagnosis"
      ? {...run,preview:receipt,composite:undefined}
      : {...run,composite:receipt,preview:run.preview ?? (run.compare_alternatives?.length ?
        {status:"ok" as const,variants:run.compare_alternatives} : undefined)};
  }
  return run;
}
export function initialView(run:Run):View {
  if (run.skill_id==="street_diagnosis") return run.preview ? "diagnostic" : "base";
  return run.composite ? "C" : run.preview ? "A" : "base";
}
export function sameTask(run: Run, receipt: Receipt) {
  return (!receipt.snapshot_ref || receipt.snapshot_ref === run.snapshot_ref)
    && (!receipt.run_ref || receipt.run_ref === run.run_ref)
    && (!receipt.scope_ref || receipt.scope_ref === run.scope_ref);
}

export function saveRequest(run: Run, receipt: Receipt | undefined, selected: string[]) {
  if (!receipt || receipt.status !== "ok" || run.status === "stale" || !sameTask(run,receipt)
      || !receipt.action_set_sha256 || !receipt.artifact_ref || receipt.saved || run.saved || run.archive_only
      || (run.skill_id==="renewal_variants" && (!selected.length || receipt !== run.composite || receipt.artifact_ref===run.preview?.artifact_ref))) return;
  return {artifact_ref:receipt.artifact_ref, action_set_sha256:receipt.action_set_sha256, human_confirmed:true};
}
export function evidenceRequest(run: Run, object: ObjectRef) {
  const diagnostic = run.skill_id === "street_diagnosis";
  const types: Record<string,string> = {
    gate:"gate_access", courtyard:"courtyard_access", corridor:"corridor_permission",
    building:"protection_status", road:diagnostic ? "syntax_coverage" : "walk_access", gvi:"gvi_coverage",
  };
  if (!types[object.kind]) return;
  return {
    schema_version:"planning.request.v1", intent:"request_evidence", scope_ref:run.scope_ref,
    feature_refs:[object.feature_ref], evidence_kind:types[object.kind],
    purpose: diagnostic ? "street_screen" : object.kind === "building" ? "renewal_review" : "walk_variant",
  };
}

export type Draft = {op:Op; feature_ref:string; start_ref?:string; end_ref?:string; width_m?:number};
export function allowedOps(item: ObjectRef): Op[] {
  if (item.locked) return ["needs_verification"];
  switch (item.kind) {
    case "building": return ["repair","reuse","discuss_removal","needs_verification"];
    case "gate": return ["open_existing_gate","needs_verification"];
    case "courtyard": return ["organize_courtyard","needs_verification"];
    case "corridor": return ["connect","needs_verification"];
    default: return ["needs_verification"];
  }
}
export function manualProposal(run: Run, drafts: Draft[][]) {
  const catalog = new Map(run.feature_catalog.map(f=>[f.feature_ref,f]));
  if (drafts.length !== 2 || drafts.some(v=>!v.length)) throw Error("A、B 各需要至少一项动作。");
  if (drafts.some(v=>v.length>32)) throw Error("每个方案最多 32 项动作。");
  const variants = drafts.map((actions,index) => ({
    label: index === 0 ? "保留优先" : "改造强化",
    actions: actions.map(({op,feature_ref,start_ref,end_ref,width_m})=>{
      const item = catalog.get(feature_ref);
      if (!item || !allowedOps(item).includes(op)) throw Error("动作对象已失效，请重新选择。");
      if (op === "connect") {
        if (catalog.get(start_ref ?? "")?.kind !== "gate" || catalog.get(end_ref ?? "")?.kind !== "gate"
            || start_ref === end_ref || !width_m || !Number.isFinite(width_m) || width_m <= 0 || width_m>100)
          throw Error("连接需要两个不同的入口和有效宽度。");
        return {op,corridor_ref:feature_ref,start_ref,end_ref,width_m};
      }
      return {op,feature_ref,evidence_refs:item.evidence_refs ?? []};
    }),
  }));
  return {scope_ref:run.scope_ref,mode:"full_proposal",variants};
}

export function getView(run: Run, view: View) {
  if (view === "base") return undefined;
  if (view === "diagnostic") return run.preview;
  if (view === "C") return run.composite;
  return run.preview?.variants?.find(v=>v.variant===view);
}

export const numberText = (value: unknown,unit="") =>
  typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("zh-CN",{maximumFractionDigits:2}) + unit : "未核实";

export const metricNames: [string,string,string][] = [
  ["baseline_distance_m","现状步行"," m"], ["walk_distance_m","可核实步行"," m"],
  ["walk_delta_m","步行距离变化"," m"], ["conditional_distance_m","假设可通行时"," m"],
  ["conditional_delta_m","条件距离变化"," m"], ["public_space_m2","意向公共空间"," m²"],
  ["footprint_delta_m2","基底变化（应为 0）"," m²"], ["survey_count","待核查"," 项"],
  ["road_count","纳入街段"," 段"], ["measured_road_count","可评估街段"," 段"],
  ["sample_count","全部样点"," 个"], ["matched_count","有效匹配"," 个"],
  ["unknown_count","缺测"," 段"], ["issue_count","建议踏勘"," 段"],
];
export function rowsFor(receipt?: Receipt) {
  const values=receipt?.metrics ?? {};
  return metricNames.filter(([key])=>Object.hasOwn(values,key)).map(([key,title,unit])=>({
    key,title,display:numberText(values[key],unit),
  }));
}

export type Edit = {drafts:Draft[][]; selected:string[]};
export const blank:Edit={drafts:[[],[]],selected:[]};
export type History={previous:Edit[];present:Edit;next:Edit[]};
export const emptyHistory:History={previous:[],present:blank,next:[]};
export function transition(history:History,change:Edit|"undo"|"redo"):History {
  const {previous,present,next}=history;
  if (change==="undo") return !previous.length ? history : {
    previous:previous.slice(0,-1),present:previous[previous.length-1],next:[present,...next],
  };
  if (change==="redo") return !next.length ? history : {
    previous:[...previous,present],present:next[0],next:next.slice(1),
  };
  return {previous:[...previous.slice(-29),present],present:change,next:[]};
}

// A change invalidates the combined receipt, even if Undo later restores the same checkboxes.
// A change to the manual A/B source also invalidates both branch calculations.
export function invalidate(run:Run,previous:Edit,next:Edit):Run {
  return {...run,composite:undefined,preview:previous.drafts===next.drafts ? run.preview : undefined};
}

export function buildingReviewTemplate(item:ObjectRef) {
  if (item.kind!=="building" || item.locked || !item.geometry ||
      !["Polygon","MultiPolygon"].includes(item.geometry.type))
    throw Error("请选择一栋红线内可核验的建筑。");
  // An empty review must never confer field verification.
  return {
    source_ref:"", human_verified:false,
    features:{type:"FeatureCollection",features:[{
      type:"Feature", geometry:item.geometry,
      properties:{kind:"building",feature_ref:item.feature_ref,verified:false,
        protection_status:"unknown",condition_verified:false,evidence_source:""},
    }]},
  };
}

export function siteAttachment(text:string) {
  if (new TextEncoder().encode(text).byteLength>512*1024) throw Error("现场资料最多 512 KiB。");
  let data;
  try { data=JSON.parse(text); } catch {throw Error("请导入 UTF-8 编码的 JSON。");}
  if (!data || data.human_verified!==true || typeof data.source_ref!=="string" || !data.source_ref.trim()
      || data.source_ref.length>160 || data.features?.type!=="FeatureCollection" || !Array.isArray(data.features.features)
      || Object.keys(data).some(k=>!["source_ref","human_verified","features","walk_network","walk_request"].includes(k)))
    throw Error("请检查来源、现场核实声明与 GeoJSON 对象集。");
  const hasWalk="walk_network" in data || "walk_request" in data;
  if (hasWalk && (!Array.isArray(data.walk_network?.nodes) || !Array.isArray(data.walk_network?.edges)
      || !data.walk_request?.start_ref || !data.walk_request?.end_ref || !data.walk_request?.time))
    throw Error("通行调查须同时提供步行网络、起终点和时段。");
  if (!hasWalk && !data.features.features.length) throw Error("请提供已核验的建筑，或补充步行网络。");
  for (const feature of data.features.features) {
    const p=feature?.properties;
    if (p?.kind!=="building") {
      if (!hasWalk) throw Error("仅建筑核验可省略步行网络。");
      continue;
    }
    if (!p.feature_ref || p.verified!==true || p.condition_verified!==true ||
        !["clear","protected"].includes(p.protection_status) || typeof p.evidence_source!=="string" ||
        !p.evidence_source.trim() || p.evidence_source.length>160 ||
        !["Polygon","MultiPolygon"].includes(feature.geometry?.type))
      throw Error("请保留原建筑编号与轮廓，补全核验声明、保护状态和资料出处。");
  }
  return data;
}
