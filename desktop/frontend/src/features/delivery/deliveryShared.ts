import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { apiGet } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";

import { GUIDELINE_CHAPTERS } from "./guidelineDocument";

export function formatBytesTabular(bytes?: number): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) {
    return "—";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function getParentDirectoryPath(filePath: string): string {
  const normalized = (filePath || "").trim();
  if (!normalized) return "output/deliverables";
  const lastSlash = Math.max(normalized.lastIndexOf("/"), normalized.lastIndexOf("\\"));
  if (lastSlash > 0 && /\.[a-z0-9]{2,5}$/i.test(normalized.slice(lastSlash + 1))) {
    return normalized;
  }
  return normalized;
}

function deliveryLock(project: string, lock: FusedPlot | null, plots: FusedPlot[]) {
  const id = String(lock?.plot_id ?? "").trim();
  if (!project || !id || lock?.project_id !== project || !lock.name?.trim()) return null;
  const matches = plots.filter(p => String(p.plot_id) === id);
  return matches.length === 1 && matches[0].name === lock.name &&
    (matches[0].project_id == null || matches[0].project_id === project) ? lock : null;
}

export function useDeliveryTargetPlot() {
  const lock = useStudioStore(store => store.lockedTargetPlot);
  const project = useStudioStore(store => store.activeProjectId);
  const plots = useStudioStore(store => store.fusedPlots);
  const lockedTargetPlot = useMemo(() => deliveryLock(project, lock, plots), [project, lock, plots]);
  // No target means project scope, never the first row in an unsorted list.
  const targetPlot = useMemo<FusedPlot>(() => lockedTargetPlot
    ? { ...lockedTargetPlot, plot_id: String(lockedTargetPlot.plot_id).trim() }
    : { plot_id: "", name: lock ? "请重新指定设计地块" : "全项目 · 未指定设计地块",
        area_m2: NaN, bldg_count: NaN, bcr: NaN, far: NaN, avg_floor: NaN, poi_density: NaN,
        gvi_mean: NaN, svf_mean: NaN, syntax_int_mean: NaN },
    [lockedTargetPlot, lock]);

  const targetPlotDisplayLabel = useMemo(() => {
    const pid = String(targetPlot.plot_id || "").trim();
    const pname = String(targetPlot.name || "").trim();
    if (pid && pid !== pname) {
      return `${pname} (${pid})`;
    }
    return pname || pid || "待选择地块";
  }, [targetPlot.plot_id, targetPlot.name]);

  return { targetPlot, targetPlotDisplayLabel, lockedTargetPlot };
}

export function useGuidelineArtifact() {
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const empty = () => GUIDELINE_CHAPTERS.map(chapter => ({ ...chapter, content: "" }));
  const [chapters, setChapters] = useState(empty);
  const [fullManuscript, setFullManuscript] = useState("");
  const [draftChoice, setDraftChoice] = useState<"full" | "chapters" | null>(null);
  const [draftReady, setDraftReady] = useState(false);
  const [draftBusy, setDraftBusy] = useState(false);
  const [guidelineDocxPath, setGuidelineDocxPath] = useState("");
  const [guidelineDownloadUrl, setGuidelineDownloadUrl] = useState<
    string | undefined
  >(undefined);
  const [guidelineSizeBytes, setGuidelineSizeBytes] = useState<
    number | undefined
  >(undefined);

  useEffect(() => {
    setChapters(empty());
    setDraftReady(false);
    setDraftBusy(false);
    setDraftChoice(null);
    setFullManuscript("");
    setGuidelineDocxPath("");
    setGuidelineDownloadUrl(undefined);
    setGuidelineSizeBytes(undefined);
  }, [activeProjectId]);

  return {
    draftChoice, setDraftChoice, draftReady, setDraftReady, draftBusy, setDraftBusy,
    chapters,
    setChapters,
    fullManuscript,
    setFullManuscript,
    guidelineDocxPath,
    setGuidelineDocxPath,
    guidelineDownloadUrl,
    setGuidelineDownloadUrl,
    guidelineSizeBytes,
    setGuidelineSizeBytes,
  };
}

export const deliveryLabels = {
  drawing: "单图", a3: "A3 预览", dxf: "DXF", guideline: "导则 Word", report: "说明书 Word",
};
export type ArtifactKind = keyof typeof deliveryLabels;
export type Artifact = {
  status: "ok"; project_id: string; target_plot_id: string | null; kind: ArtifactKind;
  filename: string; output_path: string; download_url: string; size_bytes: number;
  sha256: string; created_at: number; width?: number; height?: number;
  entity_counts?: Record<string, number>; layer_aci?: Record<string, number>;
};

export const dxfLabels: Record<string, string> = {
  "01_BOUNDARY": "规划研究范围",
  "02_EXISTING_BLDG": "现状建筑",
  "03_PROPOSED_BLDG": "设计体块或地块轮廓",
  "04_ROAD_CENTER": "道路中心线",
  "05_GREEN_SPACE": "绿地分类要素",
};

export function checkedArtifact(data: any, project: string, kind: ArtifactKind, plot?: string): Artifact {
  const name = String(data?.filename ?? "");
  const folder = project === "changchun_default" && kind !== "report" ? "" : project + "/";
  const suffix = kind === "dxf" ? ".dxf" : kind === "a3" || kind === "drawing" ? ".png" : ".docx";
  const relative = "deliverables/" + folder + name;
  const path = String(data?.output_path ?? "").replace(/\\/g, "/");
  const invalid = () => new Error("未收到当前工程有效的文件回执，请先核对交付记录。");
  if (!Object.prototype.hasOwnProperty.call(deliveryLabels, kind) ||
      data?.status !== "ok" || data.project_id !== project || data.kind !== kind ||
      (plot !== undefined && data.target_plot_id !== (plot || null)) ||
      !name.toLowerCase().endsWith(suffix) || /[\\/:]|^\./.test(name) ||
      !path.endsWith("/" + relative) || path.split("/").some(part => part === "..") ||
      !/^(?:[A-Za-z]:\/|\/(?!\/))/.test(path) ||
      data.download_url !== "/output/deliverables/" + folder + encodeURIComponent(name).replace(
        /[!'()*]/g, c => "%" + c.charCodeAt(0).toString(16).toUpperCase()) ||
      !Number.isSafeInteger(data.size_bytes) || data.size_bytes < 1 ||
      !/^[a-f0-9]{64}$/.test(data.sha256) || !Number.isFinite(data.created_at) || data.created_at <= 0) {
    throw invalid();
  }
  if (suffix === ".png" && ![data.width, data.height].every(n => Number.isSafeInteger(n) && n > 0)) throw invalid();
  if (kind === "dxf") {
    const keys = Object.keys(dxfLabels);
    if (!keys.every(k => Number.isSafeInteger(data.entity_counts?.[k]) && data.entity_counts[k] >= 0 &&
        Number.isSafeInteger(data.layer_aci?.[k]) && data.layer_aci[k] >= 1 && data.layer_aci[k] <= 255)
        || !keys.some(k => data.entity_counts[k] > 0)) throw invalid();
  }
  return data as Artifact;
}

export async function readArtifacts(project: string): Promise<{items: Artifact[]; invalid: number}> {
  const response = await apiGet<any>("/api/v1/delivery/stage13/artifacts?project_id=" + encodeURIComponent(project));
  if (!project || response?.status !== "ok" || response.project_id !== project ||
      !Array.isArray(response.artifacts) || !Number.isSafeInteger(response.invalid_count) || response.invalid_count < 0)
    throw new Error("暂时无法核对交付记录。");
  const items = response.artifacts.map((item: Artifact) => checkedArtifact(item, project, item.kind));
  return { items, invalid: response.invalid_count };
}

// The object, not just its key, expires on A → B → A and on unmount.
export function useDeliveryOwner(project: string, plotId?: string | number | null) {
  const plot = String(plotId ?? "").trim();
  const name = useStudioStore(store => store.lockedTargetPlot?.name);
  const owner = useMemo(() => {
    const token = {
      active: true,
      scope: { project_id: project, target_plot_id: plot || undefined },
      current() {
        const state = useStudioStore.getState();
        if (!token.active || !project || state.activeProjectId !== project) return false;
        if (!state.lockedTargetPlot) return !plot;
        const live = deliveryLock(project, state.lockedTargetPlot, state.fusedPlots);
        return !!live && String(live.plot_id).trim() === plot && live.name === name;
      },
      check() {
        if (!token.current()) throw new Error("已切换工程或目标地块，停止后续导出。");
      },
    };
    return token;
  }, [project, plot, name]);
  useLayoutEffect(() => {
    owner.active = true;
    return () => { owner.active = false; };
  }, [owner]);
  return owner;
}

export function guidelineBody(draft: ReturnType<typeof useGuidelineArtifact>, required = true): string | undefined {
  const full = draft.fullManuscript.trim();
  const sections = draft.chapters.filter(c => c.content.trim());
  if (!draft.draftReady || draft.draftBusy)
    throw new Error("导则数据加载或生成中，暂不能导出。");
  if (full && sections.length && !draft.draftChoice)
    throw new Error("全文与章节是不同稿件，请先到「导则草稿」选择导出版本。");
  if (full && (!sections.length || draft.draftChoice === "full")) return full;
  if (sections.length) return sections.map(c => {
    const body = c.content.trim();
    return body.startsWith("#") ? body : "## " + c.num + " " + c.title + "\n\n" + body;
  }).join("\n\n");
  if (required) throw new Error("没有可导出的导则内容，请先填写。");
}
