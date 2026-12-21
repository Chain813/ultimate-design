import type { GeoJsonFeatureCollection } from "../../types/api";
import { actId, actTarget, opLabel, skillTitles, type Receipt, type Run } from "./contract.ts";
import { overlayFeatures } from "./overlay.ts";
import type { S4ComparisonResponse } from "./s4Client.ts";
import type { QuantDiagnosisResult, RulesCheckResult } from "./sp2Client.ts";

export type WorkstationSection =
  | "orchestrator"
  | "solvers"
  | "modeling"
  | "r0"
  | "r1"
  | "draft"
  | "editor"
  | "toolbox"
  | "diag"
  | "rules"
  | "evidence"
  | "massing"
  | "delivery"
  | "ecosystem"
  | "tree";

export interface WorkstationTabGroup {
  id: string;
  label: string;
  tabs: Array<[WorkstationSection, string]>;
}

export const WORKSTATION_CORE_TABS: Array<[WorkstationSection, string]> = [
  ["orchestrator", "编排总控"],
  ["solvers", "专业求解"],
  ["modeling", "三维建模"],
];

export const WORKSTATION_TAB_GROUPS: WorkstationTabGroup[] = [
  {
    id: "prepare",
    label: "准备与诊断",
    tabs: [
      ["r0", "拆改留/街段"],
      ["r1", "生活圈"],
      ["draft", "进场草案"],
      ["editor", "轻编辑"],
      ["toolbox", "工具箱"],
      ["diag", "定量诊断"],
    ],
  },
  {
    id: "design",
    label: "推敲与交付",
    tabs: [
      ["rules", "规范校核"],
      ["evidence", "证据闭环"],
      ["massing", "体块推敲"],
      ["delivery", "成果交付"],
      ["ecosystem", "协商与教学"],
      ["tree", "方案树"],
    ],
  },
];

export const WORKSTATION_TITLES: Record<Exclude<WorkstationSection, "r0">, string> = {
  orchestrator: "规划智能体编排总控",
  solvers: "法定规划专业求解器",
  modeling: "三维建模与 CAD / SketchUp / Blender 联动",
  r1: "15 分钟生活圈",
  draft: "进场草案核验",
  editor: "站内轻编辑与锚点",
  toolbox: "人工空间工具箱",
  diag: "S2 定量现状诊断",
  rules: "规划规范与规则校核",
  evidence: "现场证据与补调研闭环",
  massing: "参数化体块推敲",
  delivery: "成果交付与合规",
  ecosystem: "多方协商与教学",
  tree: "方案版本树",
};

export function getWorkstationTitle(tab: WorkstationSection, runSkillId?: Run["skill_id"]): string {
  if (tab === "r0") {
    return runSkillId ? skillTitles[runSkillId] : "方案推演";
  }
  return WORKSTATION_TITLES[tab];
}

export interface WorkspaceR0Action {
  action_ref: string;
  target_stable_uid: string;
  op: string;
  summary: string;
  variant: "A" | "B" | "C";
  origin: string;
}

export interface HarnessWorkspaceState {
  latestDiag: QuantDiagnosisResult | null;
  latestMassing: S4ComparisonResponse | null;
  latestMassingVariant: "A" | "B";
  latestRules: RulesCheckResult | null;
  latestR0Metrics: Record<string, number | null> | null;
  latestR0Actions: WorkspaceR0Action[];
  latestR0Features: GeoJsonFeatureCollection | null;
  latestR1Metrics: Record<string, number | null> | null;
  latestR1Features: GeoJsonFeatureCollection | null;
}

export function emptyWorkspaceState(): HarnessWorkspaceState {
  return {
    latestDiag: null,
    latestMassing: null,
    latestMassingVariant: "A",
    latestRules: null,
    latestR0Metrics: null,
    latestR0Actions: [],
    latestR0Features: null,
    latestR1Metrics: null,
    latestR1Features: null,
  };
}

function toNumericRecord(raw: Record<string, unknown> | undefined): Record<string, number | null> | null {
  if (!raw || typeof raw !== "object") return null;
  const out: Record<string, number | null> = {};
  for (const [k, v] of Object.entries(raw)) {
    if (v === null) out[k] = null;
    else if (typeof v === "number" && Number.isFinite(v)) out[k] = v;
  }
  return Object.keys(out).length > 0 ? out : null;
}

function extractReceiptActions(receipt: Receipt | undefined, variant: "A" | "B" | "C"): WorkspaceR0Action[] {
  const list = receipt?.action_receipts ?? [];
  const out: WorkspaceR0Action[] = [];
  for (let i = 0; i < list.length; i++) {
    const a = list[i];
    const target = actTarget(a);
    const op = String(a.op ?? a.action?.op ?? "").trim();
    if (!target || !op) continue;
    out.push({
      action_ref: actId(a) || `${variant.toLowerCase()}_r0_${i + 1}`,
      target_stable_uid: target,
      op,
      summary: a.action?.rationale || `${opLabel(op)} (${target})`,
      variant,
      origin: a.origin || "human",
    });
  }
  return out;
}

export function extractR0WorkspaceSlice(run: Run | undefined): Pick<
  HarnessWorkspaceState,
  "latestR0Metrics" | "latestR0Actions" | "latestR0Features"
> {
  if (!run || run.status === "stale") {
    return { latestR0Metrics: null, latestR0Actions: [], latestR0Features: null };
  }
  const activeReceipt = run.composite ?? run.preview?.variants?.[0] ?? run.preview;
  const latestR0Metrics = toNumericRecord(activeReceipt?.metrics);
  const actions: WorkspaceR0Action[] = [];
  const variants = run.preview?.variants ?? [];
  const va = variants.find((v) => v.variant === "A");
  const vb = variants.find((v) => v.variant === "B");
  if (va) actions.push(...extractReceiptActions(va, "A"));
  if (vb) actions.push(...extractReceiptActions(vb, "B"));
  if (actions.length === 0 && run.composite) {
    actions.push(...extractReceiptActions(run.composite, "C"));
  }
  const fc = activeReceipt ? overlayFeatures(run, activeReceipt) : null;
  const latestR0Features = fc && fc.features.length > 0 ? fc : null;
  return { latestR0Metrics, latestR0Actions: actions, latestR0Features };
}

export function extractR1WorkspaceMetrics(raw: {
  coverage?: { covered?: number | null; total?: number; ratio?: number | null; people?: number | null };
  service_use_area_m2?: number;
  proposed_walk_m?: number;
} | undefined): Record<string, number | null> | null {
  if (!raw) return null;
  const out: Record<string, number | null> = {};
  const cov = raw.coverage;
  if (cov) {
    if (typeof cov.ratio === "number" && Number.isFinite(cov.ratio)) {
      out.walk15_coverage_pct = Number((cov.ratio * 100).toFixed(2));
    } else if (
      typeof cov.covered === "number" &&
      Number.isFinite(cov.covered) &&
      typeof cov.total === "number" &&
      Number.isFinite(cov.total) &&
      cov.total > 0
    ) {
      out.walk15_coverage_pct = Number(((cov.covered / cov.total) * 100).toFixed(2));
    } else {
      out.walk15_coverage_pct = null;
    }
    if (typeof cov.people === "number" && Number.isFinite(cov.people)) {
      out.walk15_reachable_people = cov.people;
    }
  }
  if (typeof raw.service_use_area_m2 === "number" && Number.isFinite(raw.service_use_area_m2)) {
    out.service_use_area_m2 = raw.service_use_area_m2;
  }
  if (typeof raw.proposed_walk_m === "number" && Number.isFinite(raw.proposed_walk_m)) {
    out.proposed_walk_m = raw.proposed_walk_m;
  }
  return Object.keys(out).length > 0 ? out : null;
}
