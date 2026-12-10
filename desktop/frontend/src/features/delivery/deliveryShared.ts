import { useEffect,useMemo,useState } from "react";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";
import { useTargetPlot } from "../studioFeature";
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

export function useDeliveryTargetPlot() {
  const lockedTargetPlot = useStudioStore((store) => store.lockedTargetPlot);
  const raw = useTargetPlot();
  const targetPlot: FusedPlot = useMemo(() => ({
    ...raw,
    plot_id: String(raw.plot_id || "").trim() || raw.name || "CC-CORE-01",
    name: String(raw.name || "").trim() || "人民大街历史风貌核心更新单元",
  }), [raw]);

  const targetPlotDisplayLabel = useMemo(() => {
    const pid = String(targetPlot.plot_id || "").trim();
    const pname = String(targetPlot.name || "").trim();
    if (pid && pid !== pname) {
      return `${pname} (${pid})`;
    }
    return pname || pid || "CC-CORE-01";
  }, [targetPlot.plot_id, targetPlot.name]);

  return { targetPlot, targetPlotDisplayLabel, lockedTargetPlot };
}

export function useGuidelineArtifact() {
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const [chapters, setChapters] = useState(() => activeProjectId === "changchun_default"
    ? GUIDELINE_CHAPTERS : GUIDELINE_CHAPTERS.map((chapter) => ({ ...chapter, content: "" })));
  const [fullManuscript, setFullManuscript] = useState("");
  const [guidelineDocxPath, setGuidelineDocxPath] = useState<string>(
    "output/deliverables/法定城市设计导则_九章节正式版.docx"
  );
  const [guidelineDownloadUrl, setGuidelineDownloadUrl] = useState<
    string | undefined
  >(undefined);
  const [guidelineSizeBytes, setGuidelineSizeBytes] = useState<
    number | undefined
  >(undefined);

  useEffect(() => {
    setChapters(activeProjectId === "changchun_default"
      ? GUIDELINE_CHAPTERS : GUIDELINE_CHAPTERS.map((chapter) => ({ ...chapter, content: "" })));
    setFullManuscript("");
    setGuidelineDocxPath("");
    setGuidelineDownloadUrl(undefined);
    setGuidelineSizeBytes(undefined);
  }, [activeProjectId]);

  return {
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
