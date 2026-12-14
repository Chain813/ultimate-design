import { useEffect, useState } from "react";
import { ProjectMaterialsPanel } from "./ProjectMaterialsPanel";
import { createPortal } from "react-dom";
import { DiagnosisStudio } from "../diagnosis/DiagnosisStudio";
import { SiteStudio } from "./SiteStudio";
import { BoundaryDownload } from "./BoundaryDownload";
import { useSurveyWorkspace } from "./useSurveyWorkspace";

export function SurveyWorkspace({ studio, tab, inspectorTarget }:
  { studio: "site" | "diagnosis"; tab: string; inspectorTarget: HTMLElement | null }) {
  const model = useSurveyWorkspace(studio === "site" ? "assets" : "diagnosis");
  const { setDiagInnerTab, handleFilesSelected, setDragActive } = model;
  const [misplaced, setMisplaced] = useState(false);
  const documents = studio === "site" && tab === "documents";
  useEffect(() => { setMisplaced(false); }, [documents]);

  useEffect(() => {
    if (tab === "syntax") setDiagInnerTab("ai-report");
    if (tab === "targeting") setDiagInnerTab("mpi");
  }, [tab, setDiagInnerTab]);

  useEffect(() => {
    if (studio !== "site") return;
    const isFileDrop = (event: DragEvent) =>
      !event.defaultPrevented && Boolean(event.dataTransfer?.types.includes("Files"));
    const drag = (event: DragEvent) => {
      if (isFileDrop(event)) event.preventDefault();
    };
    const drop = (event: DragEvent) => {
      if (!isFileDrop(event) || !event.dataTransfer?.files.length) return;
      event.preventDefault();
      setDragActive(false);
      if (documents && Array.from(event.dataTransfer.files).some(file => /\.(pdf|docx|pptx)$/i.test(file.name))) {
        setMisplaced(true);
        return;
      }
      void handleFilesSelected(event.dataTransfer.files);
    };
    document.addEventListener("dragover", drag);
    document.addEventListener("drop", drop);
    return () => {
      document.removeEventListener("dragover", drag);
      document.removeEventListener("drop", drop);
    };
  }, [studio, documents, handleFilesSelected, setDragActive]);

  if (!inspectorTarget) return null;
  return <>
    {documents && <ProjectMaterialsPanel onTool={model.setDocumentTool} misplaced={misplaced} onDismiss={() => setMisplaced(false)} />}
    {studio === "site" && tab === "intake" && model.mapDrawMode === "none" && (
      <div data-testid="boundary-drop-target"
        onDragOver={event => { event.preventDefault(); event.stopPropagation(); }}
        onDrop={event => {
          event.preventDefault();
          event.stopPropagation();
          setDragActive(false);
          void handleFilesSelected(event.dataTransfer.files, "boundary");
        }}
        className="apple-glass-regular pointer-events-auto absolute bottom-16 left-0 max-w-full space-y-1 rounded-xl p-2 shadow-sm">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" data-testid="canvas-import-boundary" disabled={model.ingesting}
            className="rounded-lg bg-[#0064c8] px-3 py-2 text-xs font-semibold text-white hover:bg-[#004e9c] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0064c8] disabled:opacity-50"
            onClick={() => void model.handlePickNativeLocalFile("boundary")}>导入研究红线</button>
          <BoundaryDownload ingesting={model.ingesting} />
          <span className="text-[11px] text-[var(--label-secondary)]">自动识别坐标系，校验后替换红线。无坐标系请从图层面板导入。</span>
        </div>
        {model.ingestStatusMsg && <p role="status" className="max-w-xs break-words text-xs">{model.ingestStatusMsg}</p>}
      </div>
    )}
    {createPortal(studio === "site" ? <SiteStudio tab={tab} model={model} /> : <DiagnosisStudio tab={tab} model={model} />, inspectorTarget)}
  </>;
}
