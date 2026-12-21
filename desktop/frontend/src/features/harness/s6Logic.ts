import type { CameraCompareResponse, Stage11DiffRow } from "./s6Client.ts";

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
