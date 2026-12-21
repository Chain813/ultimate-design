import type { GeoJsonFeatureCollection } from "../../types/api";
import type { S4ComparisonResponse, S4SavedStudy } from "./s4Client.ts";
import { LAYOUT_LABELS, massingOverlayForView } from "./s4Logic.ts";
import type { CameraCompareResponse, CameraParams, Stage11DiffRow } from "./s6Client.ts";
import type { ProposalTreeNode } from "./sp1Client.ts";
import type { HarnessWorkspaceState } from "./workspaceState.ts";

export interface ThreeWayConfirmation {
  humanReviewed: boolean;
  preserveUnselectedManual: boolean;
  confirmWriteStage11: boolean;
}

export function canCommitStage11(selectedPlotIds: string[], confirm: ThreeWayConfirmation): boolean {
  return (
    selectedPlotIds.length > 0 &&
    confirm.humanReviewed === true &&
    confirm.preserveUnselectedManual === true &&
    confirm.confirmWriteStage11 === true
  );
}

export function buildAcceptedPhasingEdits(rows: Stage11DiffRow[], selectedPlotIds: string[]): Array<Record<string, unknown>> {
  const chosen = new Set(selectedPlotIds);
  const out: Array<Record<string, unknown>> = [];
  for (const r of rows) {
    if (!chosen.has(r.plot_id) || !r.harness_suggestion) continue;
    out.push({
      plot_id: r.plot_id,
      name: r.name,
      renewal_mode: r.harness_suggestion.renewal_mode,
      phase: r.harness_suggestion.phase,
      macro_role: r.harness_suggestion.macro_role,
    });
  }
  return out;
}

export function cameraModeBadge(res: CameraCompareResponse | null): { label: string; isForcedDowngrade: boolean } {
  if (!res) return { label: "待校验机位参数", isForcedDowngrade: false };
  if (res.aligned && res.mode === "overlay_slider") {
    return { label: "同机位一致 · 可滑块叠合对照（白模固定旁置）", isForcedDowngrade: false };
  }
  return {
    label: `视角不一致（${res.mismatched_fields.join(", ")}）· 已强制降级并排`,
    isForcedDowngrade: true,
  };
}

export interface LiveMapCameraReader {
  getCenter(): { lng: number; lat: number };
  getZoom(): number;
  getPitch(): number;
  getBearing(): number;
  getContainer(): { clientWidth?: number; clientHeight?: number } | null;
  transform?: { fov?: number };
}

/** Read live MapLibre viewport camera parameters directly as the white-model reference camera. */
export function readLiveMapCamera(map: LiveMapCameraReader): CameraParams {
  const center = map.getCenter();
  const container = map.getContainer();
  const rawW = Number(container?.clientWidth ?? 0);
  const rawH = Number(container?.clientHeight ?? 0);
  const width = Number.isFinite(rawW) && rawW > 0 ? Math.round(rawW) : 640;
  const height = Number.isFinite(rawH) && rawH > 0 ? Math.round(rawH) : 480;
  const rawFov = map.transform?.fov;
  const fov = typeof rawFov === "number" && Number.isFinite(rawFov) && rawFov > 0 ? Number(rawFov.toFixed(2)) : 36.87;
  return {
    center: [Number(center.lng.toFixed(6)), Number(center.lat.toFixed(6))],
    zoom: Number(map.getZoom().toFixed(3)),
    pitch: Number(map.getPitch().toFixed(2)),
    bearing: Number(map.getBearing().toFixed(2)),
    fov,
    width,
    height,
  };
}

export function parseDownloadFilename(disposition: string | null | undefined, fallback: string): string {
  const raw = String(disposition || "");
  const utf8Match = raw.match(/filename\*\s*=\s*UTF-8''([^;\r\n]+)/i);
  let candidate = "";
  if (utf8Match?.[1]) {
    try {
      candidate = decodeURIComponent(utf8Match[1].trim());
    } catch {
      candidate = utf8Match[1].trim();
    }
  } else {
    const basicMatch = raw.match(/filename\s*=\s*"?([^";\r\n]+)"?/i);
    if (basicMatch?.[1]) candidate = basicMatch[1].trim();
  }
  const safe = candidate.replace(/[\\/:*?"<>|]+/g, "_").replace(/^\.+/, "").trim();
  return safe || fallback;
}

export interface DeliveryThematicPanel {
  title: string;
  features: GeoJsonFeatureCollection;
}

export interface ResolvedDeliverySource {
  sourceLabel: string;
  origin: "human" | "ai" | "ai_edited";
  hasGeometry: boolean;
  hasMetrics: boolean;
  thematicPanels: DeliveryThematicPanel[];
  vectorFeatures: GeoJsonFeatureCollection | null;
  metricReceipt: Record<string, number | null>;
  units: Record<string, string>;
  defaultTemplate: string;
  metricKeys: string[];
}

function finiteOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function hasFeatures(fc: GeoJsonFeatureCollection | null | undefined): fc is GeoJsonFeatureCollection {
  return !!fc && fc.type === "FeatureCollection" && Array.isArray(fc.features) && fc.features.length > 0;
}

function resolveMassingOrigin(comp: S4ComparisonResponse, fallback?: "human" | "ai" | "ai_edited"): "human" | "ai" | "ai_edited" {
  if (comp.ai_meta) return "ai_edited";
  if (fallback) return fallback;
  return comp.variant_a?.origin || comp.variant_b?.origin || "human";
}

function buildDefaultTemplate(receipt: Record<string, number | null>, hasMassing: boolean, hasDiag: boolean): string {
  if (hasMassing) {
    return "本片区方案 A 容积率 {{far_a}}，最大建筑高度 {{max_height_a_m}}，绿地率 {{green_ratio_a_pct}}，拆除占比 {{demolition_a_pct}}；方案 B 容积率 {{far_b}}，最大建筑高度 {{max_height_b_m}}。";
  }
  if (hasDiag) {
    return "本次定量现状诊断纳入街段 {{road_count}}，优先踏勘街段 {{priority_road_count}}，均值绿视率 {{mean_gvi_pct}}，地块均值 MPI {{mean_mpi_score}}。";
  }
  const keys = Object.keys(receipt).slice(0, 4);
  if (!keys.length) return "";
  return `本项目方案核算指标：${keys.map((k) => `${k} 为 {{${k}}}`).join("，")}。`;
}

/**
 * Resolve real project geometry, thematic board panels, and verifiable metric receipt
 * strictly from live workspace state, saved S4 studies, or saved proposal tree nodes.
 * Never fabricates fallback coordinates or fake numeric metrics.
 */
export function resolveDeliverySource(
  workspace: HarnessWorkspaceState,
  savedStudies: S4SavedStudy[] = [],
  treeNodes: ProposalTreeNode[] = [],
): ResolvedDeliverySource {
  const metricReceipt: Record<string, number | null> = {};
  const units: Record<string, string> = {};
  const labels: string[] = [];

  let origin: "human" | "ai" | "ai_edited" = "human";
  let thematicPanels: DeliveryThematicPanel[] = [];
  let vectorFeatures: GeoJsonFeatureCollection | null = null;
  let hasMassing = false;
  let hasDiag = false;

  const latestSavedStudy = savedStudies.find((s) => s?.comparison?.variant_a && s?.comparison?.variant_b);
  const activeMassing = workspace.latestMassing ?? latestSavedStudy?.comparison ?? null;
  const activeVariant: "A" | "B" = workspace.latestMassing
    ? workspace.latestMassingVariant
    : latestSavedStudy?.comparison?.selected_variant === "B"
    ? "B"
    : "A";

  if (activeMassing) {
    hasMassing = true;
    origin = resolveMassingOrigin(activeMassing, latestSavedStudy?.origin);
    labels.push(
      workspace.latestMassing
        ? `S4 体块推敲（${activeMassing.parcel_name} · 方案 ${activeVariant}）`
        : `已保存体块研究（${latestSavedStudy!.parcel_name} · 方案 ${activeVariant}）`,
    );

    const baseFc = massingOverlayForView(activeMassing, "base");
    const aFc = massingOverlayForView(activeMassing, "A");
    const bFc = massingOverlayForView(activeMassing, "B");
    const panels: DeliveryThematicPanel[] = [];
    if (hasFeatures(baseFc)) panels.push({ title: `现状地块 · ${activeMassing.parcel_name}`, features: baseFc });
    if (hasFeatures(aFc)) {
      const aLayout = LAYOUT_LABELS[activeMassing.variant_a.params.layout_type] ?? activeMassing.variant_a.params.layout_type;
      panels.push({ title: `方案 A · ${aLayout}`, features: aFc });
    }
    if (hasFeatures(bFc)) {
      const bLayout = LAYOUT_LABELS[activeMassing.variant_b.params.layout_type] ?? activeMassing.variant_b.params.layout_type;
      panels.push({ title: `方案 B · ${bLayout}`, features: bFc });
    }
    if (panels.length > 0) {
      thematicPanels = panels;
      const chosenFc = activeVariant === "B" ? bFc : aFc;
      vectorFeatures = hasFeatures(chosenFc) ? chosenFc : panels[panels.length - 1].features;
    }

    const ma = activeMassing.variant_a.metrics;
    const mb = activeMassing.variant_b.metrics;
    metricReceipt.far_a = finiteOrNull(ma.far);
    metricReceipt.far_b = finiteOrNull(mb.far);
    metricReceipt.max_height_a_m = finiteOrNull(ma.max_height_m);
    metricReceipt.max_height_b_m = finiteOrNull(mb.max_height_m);
    metricReceipt.building_density_a_pct = finiteOrNull(ma.building_density_pct);
    metricReceipt.building_density_b_pct = finiteOrNull(mb.building_density_pct);
    metricReceipt.green_ratio_a_pct = finiteOrNull(ma.green_ratio_pct);
    metricReceipt.green_ratio_b_pct = finiteOrNull(mb.green_ratio_pct);
    metricReceipt.min_setback_a_m = finiteOrNull(ma.actual_min_setback_m);
    metricReceipt.min_setback_b_m = finiteOrNull(mb.actual_min_setback_m);
    metricReceipt.demolition_a_pct = finiteOrNull(ma.demolition_ratio_pct);
    metricReceipt.demolition_b_pct = finiteOrNull(mb.demolition_ratio_pct);
    metricReceipt.total_gfa_a_m2 = finiteOrNull(ma.total_gfa_m2);
    metricReceipt.total_gfa_b_m2 = finiteOrNull(mb.total_gfa_m2);

    Object.assign(units, {
      max_height_a_m: "m",
      max_height_b_m: "m",
      building_density_a_pct: "%",
      building_density_b_pct: "%",
      green_ratio_a_pct: "%",
      green_ratio_b_pct: "%",
      min_setback_a_m: "m",
      min_setback_b_m: "m",
      demolition_a_pct: "%",
      demolition_b_pct: "%",
      total_gfa_a_m2: "㎡",
      total_gfa_b_m2: "㎡",
    });
  }

  if (workspace.latestDiag) {
    hasDiag = true;
    const dm = workspace.latestDiag.metrics;
    labels.push("S2 定量诊断");
    if (!hasFeatures(vectorFeatures) && hasFeatures(workspace.latestDiag.features)) {
      vectorFeatures = workspace.latestDiag.features;
      thematicPanels = [{ title: "S2 定量现状诊断", features: workspace.latestDiag.features }];
    }
    metricReceipt.road_count = finiteOrNull(dm.road_count);
    metricReceipt.measured_road_count = finiteOrNull(dm.measured_road_count);
    metricReceipt.priority_road_count = finiteOrNull(dm.priority_road_count);
    metricReceipt.mean_gvi_pct = finiteOrNull(dm.mean_gvi_pct);
    metricReceipt.mean_mpi_score = finiteOrNull(dm.mean_mpi_score);
    Object.assign(units, {
      road_count: "段",
      measured_road_count: "段",
      priority_road_count: "段",
      mean_gvi_pct: "%",
    });
  }

  if (workspace.latestR0Metrics) {
    labels.push("R0 拆改留推演");
    if (!hasFeatures(vectorFeatures) && hasFeatures(workspace.latestR0Features)) {
      vectorFeatures = workspace.latestR0Features;
      thematicPanels = [{ title: "R0 拆改留方案", features: workspace.latestR0Features }];
    }
    for (const [k, v] of Object.entries(workspace.latestR0Metrics)) {
      if (!(k in metricReceipt)) {
        metricReceipt[k] = finiteOrNull(v);
      }
    }
    if ("walk_distance_m" in metricReceipt) units.walk_distance_m = "m";
    if ("public_space_m2" in metricReceipt) units.public_space_m2 = "㎡";
  }

  if (workspace.latestR1Metrics) {
    labels.push("R1 15分钟生活圈");
    if (!hasFeatures(vectorFeatures) && hasFeatures(workspace.latestR1Features)) {
      vectorFeatures = workspace.latestR1Features;
      thematicPanels = [{ title: "R1 15 分钟生活圈", features: workspace.latestR1Features }];
    }
    for (const [k, v] of Object.entries(workspace.latestR1Metrics)) {
      if (!(k in metricReceipt)) {
        metricReceipt[k] = finiteOrNull(v);
      }
    }
    if ("walk15_coverage_pct" in metricReceipt) units.walk15_coverage_pct = "%";
    if ("service_use_area_m2" in metricReceipt) units.service_use_area_m2 = "㎡";
  }

  if (Object.keys(metricReceipt).length === 0) {
    const freshTree = treeNodes.find((n) => !n.stale && n.metrics && Object.keys(n.metrics).length > 0)
      ?? treeNodes.find((n) => n.metrics && Object.keys(n.metrics).length > 0);
    if (freshTree) {
      origin = freshTree.origin || "human";
      labels.push(`方案树节点 · ${freshTree.title}`);
      for (const [k, v] of Object.entries(freshTree.metrics)) {
        if (v === null || (typeof v === "number" && Number.isFinite(v))) {
          metricReceipt[k] = v;
        }
      }
    }
  }

  const metricKeys = Object.keys(metricReceipt);
  return {
    sourceLabel: labels.join(" + "),
    origin,
    hasGeometry: hasFeatures(vectorFeatures) && thematicPanels.length > 0,
    hasMetrics: metricKeys.length > 0,
    thematicPanels,
    vectorFeatures: hasFeatures(vectorFeatures) ? vectorFeatures : null,
    metricReceipt,
    units,
    defaultTemplate: buildDefaultTemplate(metricReceipt, hasMassing, hasDiag),
    metricKeys,
  };
}
