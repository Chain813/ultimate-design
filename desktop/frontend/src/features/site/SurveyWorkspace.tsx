import { useEffect } from "react";
import { createPortal } from "react-dom";
import { DiagnosisStudio } from "../diagnosis/DiagnosisStudio";
import { SiteStudio } from "./SiteStudio";
import { useSurveyWorkspace } from "./useSurveyWorkspace";

export function SurveyWorkspace({ studio, tab, inspectorTarget }:
  { studio: "site" | "diagnosis"; tab: string; inspectorTarget: HTMLElement | null }) {
  const model = useSurveyWorkspace(studio === "site" ? "assets" : "diagnosis");
  const { setDiagInnerTab, handleFilesSelected, setDragActive } = model;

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
      void handleFilesSelected(event.dataTransfer.files);
    };
    document.addEventListener("dragover", drag);
    document.addEventListener("drop", drop);
    return () => {
      document.removeEventListener("dragover", drag);
      document.removeEventListener("drop", drop);
    };
  }, [studio, handleFilesSelected, setDragActive]);

  if (!inspectorTarget) return null;
  return createPortal(studio === "site" ? <SiteStudio tab={tab} model={model} /> : <DiagnosisStudio tab={tab} model={model} />, inspectorTarget);
}
