import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Download, FileArchive, FileCheck2, FileCode2, FileText, FolderOpen, GraduationCap, Layers, Loader2, MapPin, Printer, RefreshCw, RotateCcw, Settings, UserCheck, X, ZoomIn, ZoomOut } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { apiGet, apiPost, buildApiUrl, pickLocalFile, streamSSE } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot,SystemSettingsPayload } from "../../types/api";
import { checkedArtifact, deliveryLabels, dxfLabels, formatBytesTabular, guidelineBody, readArtifacts,
  useDeliveryOwner, type Artifact, type ArtifactKind, type useGuidelineArtifact } from "./deliveryShared";
import { useActiveStreams } from "../studioFeature";
import { DeliveryInspector } from "./DeliveryInspector";

interface DrawingCatalogItem {
  code: string;
  name: string;
  category: string;
  scale: string;
  imageUrl?: string;
  a3Url?: string;
  outputPath?: string;
  sizeBytes?: number;
}

interface DxfLayerSummary {
  layer: string;
  label: string;
  colorName: string;
  colorHex: string;
  entityCount: number;
}

interface StudentTitleBlockInfo {
  studentName: string;
  studentId: string;
  studentSchool: string;
  studentMajor: string;
  courseName: string;
}

interface DeliverableCompletionNotice {
  title: string;
  detail: string;
  targetPath?: string;
  downloadUrl?: string;
  sizeBytes?: number;
  timestamp: string;
  tone?: "success" | "info" | "warning" | "error";
}

const DEFAULT_DRAWINGS: DrawingCatalogItem[] = [
  { code: "dr_004", name: "现状区位图", category: "项目认知", scale: "1 : 2,000" },
  { code: "dr_005", name: "研究范围图", category: "项目认知", scale: "1 : 2,000" },
  { code: "dr_051", name: "道路交通系统规划图（专项）", category: "整体概念设计", scale: "1 : 1,500" },
];

function receiptCode(file: Artifact) {
  return file.filename.match(/^(?:A3_)?(DR[-_]\d+)_/i)?.[1]?.replace("-", "_").toLowerCase();
}

function attachDrawing(row: DrawingCatalogItem, file: Artifact): DrawingCatalogItem {
  const url = buildApiUrl(file.download_url, true);
  return { ...row, imageUrl: file.kind === "drawing" ? url : undefined,
    a3Url: file.kind === "a3" ? url : undefined, outputPath: file.output_path, sizeBytes: file.size_bytes };
}

function layerSummary(file: Artifact): DxfLayerSummary[] {
  const colors: Record<number, string> = { 1: "#ef4444", 8: "#64748b", 2: "#eab308", 5: "#0071e3", 3: "#10b981" };
  return Object.entries(dxfLabels).map(([layer, label]) => {
    const aci = file.layer_aci![layer];
    return { layer, label, colorName: "ACI " + aci, colorHex: colors[aci] || "#64748b",
      entityCount: file.entity_counts![layer] };
  });
}


export function AtlasExportView({ active, openTask, inspectorTarget: drawer, targetPlot, lockedTargetPlot, guidelineArtifact, handleOpenDeliverableDir }: {
  active: boolean;
  openTask?: (tab: "guideline" | "phasing" | "hearing") => void;
  inspectorTarget?: HTMLElement | null;
  targetPlot: FusedPlot;
  lockedTargetPlot: FusedPlot | null;
  targetPlotDisplayLabel: string;
  guidelineArtifact: ReturnType<typeof useGuidelineArtifact>;
  handleOpenDeliverableDir: (path: string, downloadUrl?: string) => Promise<void>;
}) {
  const jobs = useStudioStore((store) => store.jobs);
  const refreshJobs = useStudioStore((store) => store.refreshJobs);
  const settingsOpen = useStudioStore((store) => store.settingsOpen);
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const inspectorTarget = useStudioStore(store => store.inspectorOpen) ? drawer : null;
  const boundary = useStudioStore(store => store.boundaryGeojson);
  const viewport = useStudioStore(store => store.projectViewport);
  const loading = useStudioStore(store => store.loading);
  const pendingAtlasImage = useStudioStore((store) => store.pendingAtlasImage);
  const consumePendingAtlasImage = useStudioStore((store) => store.consumePendingAtlasImage);
  const demo = activeProjectId === "changchun_default";
  const [a3SourcePath, setA3SourcePath] = useState("");
  const a3SourcePathRef = useRef(a3SourcePath);
  a3SourcePathRef.current = a3SourcePath;
  const navigateToStage = useStudioStore((store) => store.navigateToStage);
  const { trackStream, releaseStream } = useActiveStreams();
  const { guidelineRevision } = guidelineArtifact;

  const [studentTitleBlock, setStudentTitleBlock] =
    useState<StudentTitleBlockInfo>({
      studentName: "",
      studentId: "",
      studentSchool: "",
      studentMajor: "城乡规划",
      courseName: "城市更新与城市设计课程作业",
    });

  useEffect(() => {
    let current = true;
    apiGet<SystemSettingsPayload>("/api/v1/system/settings")
      .then((res) => {
        if (current && res && typeof res === "object") {
          setStudentTitleBlock({
            studentName: String(res.student_name || "").trim(),
            studentId: String(res.student_id || "").trim(),
            studentSchool: String(res.student_school || "").trim(),
            studentMajor: String(res.student_major || "城乡规划").trim(),
            courseName: String(
              res.course_name || "城市更新与城市设计课程作业"
            ).trim(),
          });
        }
      })
      .catch(() => {});
    return () => { current = false; };
  }, [activeProjectId, settingsOpen]);

  const isTitleBlockPersonalized = useMemo(() => {
    return Boolean(
      studentTitleBlock.studentName || studentTitleBlock.studentSchool
    );
  }, [studentTitleBlock.studentName, studentTitleBlock.studentSchool]);

  const handleOpenTitleBlockSettings = useCallback(() => {
    useStudioStore.getState().setSettingsOpen(true);
  }, []);
  const [drawings, setDrawings] =
    useState<DrawingCatalogItem[]>(DEFAULT_DRAWINGS);
  const [selectedDrawingCode, setSelectedDrawingCode] =
    useState<string>("dr_005");
  const selectedDrawingCodeRef = useRef(selectedDrawingCode);
  selectedDrawingCodeRef.current = selectedDrawingCode;
  const [renderingSingleDrawing, setRenderingSingleDrawing] = useState(false);
  const [composingA3, setComposingA3] = useState(false);
  const [a3ZoomPct, setA3ZoomPct] = useState<number>(100);
  const [a3Pan, setA3Pan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const isPanningA3Ref = useRef(false);
  const panStartRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const a3CanvasRef = useRef<HTMLDivElement | null>(null);

  const [completionNotice, setCompletionNotice] =
    useState<DeliverableCompletionNotice | null>(null);
  const [exportingDxf, setExportingDxf] = useState(false);
  const [dxfOutputPath, setDxfOutputPath] = useState("");
  const [dxfSizeBytes, setDxfSizeBytes] = useState(0);
  const [dxfLayers, setDxfLayers] = useState<DxfLayerSummary[]>([]);

  const [reportMode, setReportMode] = useState<"lightweight" | "full_161">("lightweight");
  const [compilingReport, setCompilingReport] = useState(false);
  const [compilingPackage, setCompilingPackage] = useState(false);
  const [packageStepProgress, setPackageStepProgress] = useState<{
    pct: number;
    label: string;
  } | null>(null);
  const [activeReportJobId, setActiveReportJobId] = useState<string | null>(
    null
  );
  const [reportDocxPath, setReportDocxPath] = useState("");
  const [reportSizeBytes, setReportSizeBytes] = useState(0);
  const initialLog = activeProjectId === "changchun_default"
    ? "示范工程：单独编译说明书会请求在线模型，可能产生费用。批量导出不含该项。"
    : "本地汇编已保存的工程文本。精简模式标出缺项，完整模式需五类阶段文本。";
  const [reportLogs, setReportLogs] = useState<string[]>([initialLog]);
  const [historyHint, setHistoryHint] = useState("");
  const owner = useDeliveryOwner(activeProjectId, targetPlot.plot_id);
  const runRef = useRef<symbol | null>(null);
  const revision = useRef(0);
  const selection = useRef(0);
  const [recent, setRecent] = useState<Artifact[]>([]);
  const showFile = useCallback((file: Artifact) => {
    setRecent(prev => [file, ...prev.filter(item => item.kind !== file.kind)]
      .sort((a,b) => b.created_at - a.created_at));
    if (file.kind === "dxf") {
      setDxfOutputPath(file.output_path);
      setDxfSizeBytes(file.size_bytes);
      setDxfLayers(layerSummary(file));
    } else if (file.kind === "report") {
      setReportDocxPath(file.output_path);
      setReportSizeBytes(file.size_bytes);
    }
  }, []);

  useEffect(() => {
    runRef.current = null;
    ++selection.current;
    setRecent([]);
    setDrawings(DEFAULT_DRAWINGS);
    setSelectedDrawingCode("dr_005");
    selectedDrawingCodeRef.current = "dr_005";
    a3SourcePathRef.current = "";
    setA3SourcePath("");
    setDxfOutputPath("");
    setDxfSizeBytes(0);
    setDxfLayers([]);
    setReportDocxPath("");
    setReportSizeBytes(0);
    setReportLogs([initialLog]);
    setActiveReportJobId(null);
    setRenderingSingleDrawing(false);
    setComposingA3(false);
    setCompilingPackage(false);
    setCompilingReport(false);
    setExportingDxf(false);
    setPackageStepProgress(null);
    setCompletionNotice(null);
  }, [owner, initialLog]);

  useEffect(() => {
    if (!active || !pendingAtlasImage || pendingAtlasImage.projectId !== activeProjectId) {
      return;
    }
    const picked = consumePendingAtlasImage();
    if (!picked) return;
    const targetCode = selectedDrawingCodeRef.current;
    ++selection.current;
    a3SourcePathRef.current = picked.path;
    setA3SourcePath(picked.path);
    setDrawings((prev) =>
      prev.map((d) =>
        d.code === targetCode
          ? { ...d, a3Url: undefined, imageUrl: undefined, outputPath: undefined, sizeBytes: undefined }
          : d
      )
    );
    setCompletionNotice({
      tone: "success",
      title: "已载入画室效果图",
      detail: `已选底图「${picked.label}」，可直接点击「拼装 A3 图框」。`,
      timestamp: new Date().toLocaleTimeString(),
    });
  }, [active, pendingAtlasImage, activeProjectId, consumePendingAtlasImage]);

  // Refresh verified history on a direct Word export without resetting the A3 form.
  useEffect(() => {
    let current = true;
    const at = ++revision.current;
    setHistoryHint("正在核对本工程交付记录…");
    const owned = () => current && owner.current() && revision.current === at;
    void Promise.allSettled([
      apiGet<any>("/api/v1/delivery/stage13/drawings?project_id=" + encodeURIComponent(activeProjectId)),
      readArtifacts(activeProjectId, owner.scope.target_plot_id ?? ""),
    ]).then(([catalog, history]) => {
      if (!owned()) return;
      const rows = new Map(DEFAULT_DRAWINGS.map(row => [row.code, row]));
      if (catalog.status === "fulfilled" && catalog.value?.project_id === activeProjectId &&
          Array.isArray(catalog.value?.catalog)) {
        for (const row of catalog.value.catalog) {
          if (!/^dr_\d+$/.test(row?.code) || !row.title) continue;
          rows.set(row.code, { code: row.code, name: row.title, category: row.chapter || "工程图纸",
            scale: rows.get(row.code)?.scale ?? "示意图" });
        }
      }
      setRecent([]);
      if (history.status === "fulfilled") {
        const {items, invalid} = history.value;
        const visible = items.filter(item => item.target_plot_id === (owner.scope.target_plot_id ?? null));
        for (const file of visible) {
          showFile(file);
          if (file.kind !== "drawing" && file.kind !== "a3") continue;
          const key = receiptCode(file);
          const row = key && rows.get(key);
          if (row && !row.outputPath && !(a3SourcePathRef.current && row.code === selectedDrawingCodeRef.current)) {
            rows.set(row.code, attachDrawing(row, file));
          }
        }
        setHistoryHint(invalid ? "有文件已丢失或变更，已忽略。"
          : visible.length ? "显示最近核验的本工程文件；源数据修改后请重新导出。" : "当前范围暂无已核验文件。");
      } else setHistoryHint("未能读取本工程交付记录，请返回概览刷新。");
      setDrawings([...rows.values()]);
    });
    return () => { current = false; };
  }, [activeProjectId, owner, guidelineRevision, showFile]);

  const awaitBackgroundJob = useCallback(
    async (
      jobId: string,
      onProgress?: (msg: string) => void
    ): Promise<{ ok: boolean; result: Record<string, any>; error?: string }> => {
      return new Promise((resolve) => {
        let settled = false;
        let ctrl: AbortController | null = null;
        const done = (payload: { ok: boolean; result: Record<string, any>; error?: string }) => {
          if (settled) return;
          settled = true;
          if (ctrl) releaseStream(ctrl);
          resolve(payload);
        };
        ctrl = trackStream(
          streamSSE(
            `/api/v1/system/jobs/${encodeURIComponent(jobId)}/stream`,
            null,
            (ev) => {
            if ((ev?.job_id && ev.job_id !== jobId) || !owner.current()) return;
              if (ev?.message && onProgress) {
                onProgress(String(ev.message));
              }
              if (ev?.status === "succeeded") {
                done({ ok: true, result: ev?.result || {} });
              } else if (ev?.status === "failed" || ev?.status === "cancelled") {
                done({
                  ok: false,
                  result: ev?.result || {},
                  error: String(ev?.error || ev?.message || "后台编译作业失败"),
                });
              }
            },
            async () => {
              if (settled) return;
              try {
                const polled = await apiGet<any>(
                  `/api/v1/system/jobs/${encodeURIComponent(jobId)}`
                );
                const jobObj = polled?.job || polled;
              if (jobObj?.job_id && jobObj.job_id !== jobId) throw new Error("报告任务不匹配");
                if (jobObj?.status === "succeeded") {
                  done({ ok: true, result: jobObj?.result || {} });
                } else {
                  done({
                    ok: false,
                    result: jobObj?.result || {},
                    error: String(
                      jobObj?.error || jobObj?.message || "后台编译作业未确认完成"
                    ),
                  });
                }
              } catch (err: any) {
                done({
                  ok: false,
                  result: {},
                  error: err?.message || "无法确认后台编译作业状态",
                });
              }
            },
            (err) => {
              done({
                ok: false,
                result: {},
                error: err?.message || "作业进度流连接中断",
              });
            }
          )
        );
        ctrl.signal.addEventListener("abort", () => done({ ok: false, result: {}, error: "任务跟踪已中止" }), { once: true });
      });
    },
    [trackStream, releaseStream, owner]
  );
  const currentDrawing = useMemo(() => {
    return (
      drawings.find((d) => d.code === selectedDrawingCode) || drawings[0]
    );
  }, [drawings, selectedDrawingCode]);

  const ready = owner.current() && !loading;
  const baseMap = ["dr_004", "dr_005"].includes(currentDrawing.code);
  const noBoundary = !demo && viewport?.project_id === activeProjectId &&
    boundary?.type === "FeatureCollection" && boundary.features?.length === 0;
  const renderable = demo || (baseMap && !noBoundary && !a3SourcePath);
  const canCompose = !!a3SourcePath || (demo ? currentDrawing.code === "dr_005" : baseMap && !noBoundary);
  const source = a3SourcePath ? "已选底图：" + a3SourcePath.split(/[\\/]/).pop()
    : demo ? canCompose ? "示范工程研究范围图" : "请先渲染所选示范单图"
    : !baseMap ? "需选择本机成图，红线不能代替专题内容"
    : noBoundary ? "请先导入红线，或选择已有底图" : "使用已核实的工程红线。教学预设请先在 AI 助手中确认，或手绘、导入红线。";
  const scaleLabel = !a3SourcePath ? "示意图" : currentDrawing.scale;
  let draft: string | undefined;
  let issue = "";
  try { draft = guidelineBody(guidelineArtifact, false); }
  catch (err: any) { issue = err.message; }
  const draftLabel = issue || (!draft ? "暂无导则，批量导出需要草稿" :
    guidelineArtifact.draftChoice === "full" || !guidelineArtifact.chapters.some(c => c.content.trim())
      ? "全文原稿" : "已填写章节");

  // Re-check the file itself. The ledger is not proof that the latest edits were exported.
  const locate = async (path?: string) => {
    const file = recent.find(item => item.output_path === path);
    if (!file || !owner.current() || runRef.current) return;
    const at = revision.current;
    const valid = () => owner.current() && at === revision.current;
    try {
      const {items} = await readArtifacts(activeProjectId, owner.scope.target_plot_id ?? "");
      if (!valid()) return;
      const match = items.find(item => item.target_plot_id === (owner.scope.target_plot_id ?? null)
        && item.kind === file.kind && item.filename === file.filename && item.sha256 === file.sha256
        && item.size_bytes === file.size_bytes);
      if (match) {
        await handleOpenDeliverableDir(match.output_path, match.download_url);
        return;
      }
    } catch { /* No stale open when history could not be verified. */ }
    if (!valid()) return;
    setRecent(prev => prev.filter(item => item.output_path !== path));
    setCompletionNotice(null);
    setHistoryHint("未能核实文件，请到项目概览重新核对。");
    if (file.kind === "dxf") { setDxfOutputPath(""); setDxfSizeBytes(0); setDxfLayers([]); }
    if (file.kind === "report") { setReportDocxPath(""); setReportSizeBytes(0); setReportLogs([initialLog]); }
    if (file.kind === "drawing" || file.kind === "a3") {
      setA3SourcePath(prev => prev === path ? "" : prev);
      setDrawings(prev => prev.map(row => row.outputPath === path
        ? { ...row, imageUrl: undefined, a3Url: undefined, outputPath: undefined, sizeBytes: undefined } : row));
    }
  };

  // Only an explicitly submitted job can control this project's delivery UI.
  const activeReportJob = jobs.find(j => (j.id || j.job_id) === activeReportJobId &&
    (j.status === "running" || j.status === "queued"));

  const submit = async (action: ArtifactKind | "batch") => {
    if (runRef.current || !owner.current() || !ready ||
        (action === "drawing" && !renderable) || ((action === "a3" || action === "batch") && !canCompose)) return;
    ++selection.current;
    if (action === "report" && demo && !window.confirm(
      "示范工程编译会调用在线模型，可能产生费用，且不包含本页未保存的导则修改。继续吗？"
    )) return;
    const run = Symbol();
    runRef.current = run;
    ++revision.current;
    const current = () => owner.current() && runRef.current === run;
    const verify = () => { if (!current()) throw new Error("导出范围已变化。"); };
    const steps: ArtifactKind[] = action !== "batch" ? [action]
      : demo ? ["a3", "dxf", "guideline"] : ["a3", "dxf", "guideline", "report"];
    const completed: Artifact[] = [];
    const setBusy = action === "batch" ? setCompilingPackage : action === "drawing" ? setRenderingSingleDrawing
      : action === "dxf" ? setExportingDxf : action === "a3" ? setComposingA3 : setCompilingReport;
    setBusy(true);
    setCompletionNotice(null);
    setHistoryHint("");
    try {
      // Snapshot once. The batch and single commands use exactly the same A3 form.
      const scope = owner.scope;
      const draft = action === "batch" ? guidelineBody(guidelineArtifact)
        : action === "report" && !demo ? guidelineBody(guidelineArtifact, false) : undefined;
      const drawing = { ...scope, drawing_type: currentDrawing.code, code: currentDrawing.code, title: currentDrawing.name };
      const a3 = { ...drawing, image_path: a3SourcePath || undefined, chapter: currentDrawing.category,
        summary: demo ? "示范工程图纸，仅供教学演示，请复核图件来源、指标与比例。" : undefined,
        scale_text: scaleLabel.replace(/\s+/g, ""), author: studentTitleBlock.studentName || undefined,
        author_id: studentTitleBlock.studentId || undefined, organization: studentTitleBlock.studentSchool || undefined };
      const report = { ...scope, mode: reportMode === "full_161" ? "full" : "light",
        guideline_draft: draft, author_name: a3.author, author_id: a3.author_id, organization: a3.organization };
      const requests = {
        drawing: ["stage13/render-drawing", drawing], a3: ["stage13/compose-a3", a3],
        dxf: ["stage13/export-dxf", scope], guideline: ["stage12/export-docx", { ...scope, content: draft }],
        report: ["stage13/compile-report", report],
      } as const;
      for (const kind of steps) {
        verify();
        if (action === "batch") setPackageStepProgress({ pct: Math.round(completed.length / steps.length * 100),
          label: "正在导出 " + deliveryLabels[kind] + "（" + (completed.length + 1) + "/" + steps.length + "）" });
        const [path, body] = requests[kind];
        let response = await apiPost<any>("/api/v1/delivery/" + path, body);
        verify();
        if (kind === "report") {
          const id = response?.job_id;
          if (response?.status !== "ok" || response.project_id !== activeProjectId ||
              typeof id !== "string" || !id.trim()) throw new Error("未收到当前工程的编译任务编号。");
          setActiveReportJobId(id);
          const outcome = await awaitBackgroundJob(id, msg => {
            if (current()) setReportLogs(prev => [...prev.slice(-6), msg]);
          });
          verify();
          if (!outcome.ok) throw new Error(outcome.error || "报告任务未确认完成，先核对文件再决定是否重试。");
          response = outcome.result;
        }
        const file = checkedArtifact(response, activeProjectId, kind, scope.target_plot_id ?? "");
        if ((kind === "a3" || kind === "drawing") && receiptCode(file) !== drawing.code)
          throw new Error("回执图号与所选图纸不符。");
        if (demo && kind === "drawing") setA3SourcePath(file.output_path);
        completed.push(file);
        showFile(file);
        if (kind === "a3" || kind === "drawing") {
          setDrawings(prev => prev.map(row => row.code === drawing.code ? attachDrawing(row, file) : row));
        }
        if (kind === "report") setReportLogs(prev => [...prev.slice(-6), "说明书已核验：" + file.filename]);
      }
      await refreshJobs().catch(() => undefined);
      verify();
      const last = completed[completed.length - 1];
      setCompletionNotice({
        title: action === "batch" ? "已分别导出 " + completed.length + " 个文件（非压缩包）"
          : deliveryLabels[last.kind] + " 文件已核验",
        detail: completed.map(file => file.filename).join(" · "), timestamp: new Date().toLocaleTimeString(),
        targetPath: last.output_path, downloadUrl: action === "batch" ? undefined : last.download_url,
        sizeBytes: completed.reduce((sum, f) => sum + f.size_bytes, 0), tone: "success",
      });
    } catch (error: any) {
      if (!current()) return;
      const message = error?.message || "文件未能核验";
      setReportLogs(prev => [...prev.slice(-6), message]);
      setCompletionNotice({
        title: completed.length ? "批量导出未完成，已保存 " + completed.length + " 个文件" : "导出未完成",
        detail: [...completed.map(f => f.filename), message].join(" · "),
        timestamp: new Date().toLocaleTimeString(), tone: completed.length ? "warning" : "error",
        targetPath: completed.at(-1)?.output_path,
      });
    } finally {
      if (current()) {
        runRef.current = null;
        setBusy(false);
        setActiveReportJobId(null);
        setPackageStepProgress(null);
      }
    }
  };
  const handleRenderSingleDrawing = () => submit("drawing");
  const handleComposeA3Sheet = () => submit("a3");
  const handleExportDxf = () => submit("dxf");
  const handleCompileWordReport = () => submit("report");
  const handleCompileFullPackage = () => submit("batch");
  useEffect(() => {
    const canvas = a3CanvasRef.current;
    if (!active || !canvas) return;
    const zoom = (event: WheelEvent) => {
      event.preventDefault();
      const delta = event.deltaY < 0 ? 15 : -15;
      setA3ZoomPct((value) => Math.max(50, Math.min(250, value + delta)));
    };
    canvas.addEventListener("wheel", zoom, { passive: false });
    return () => canvas.removeEventListener("wheel", zoom);
  }, [active]);

  const handlePrintA3Pdf = useCallback(() => {
    const imageSource = currentDrawing.a3Url;
    if (!imageSource || !owner.current()) return;
    const printWindow = window.open("", "_blank", "width=1280,height=900");
    if (!printWindow) {
      setCompletionNotice({ title: "未打开打印预览", detail: "请从已导出的 A3 图片打印。",
        timestamp: new Date().toLocaleTimeString(), tone: "warning" });
      return;
    }

    const printDocument = printWindow.document;
    printDocument.title = `${currentDrawing.code.toUpperCase()} · ${currentDrawing.name} (A3 PDF)`;
    const stylesheet = printDocument.createElement("style");
    stylesheet.textContent = `
      @page { size: A3 landscape; margin: 0; }
      html, body { margin: 0; padding: 0; background: #fff; display: flex; align-items: center; justify-content: center; height: 100%; }
      img { width: 100%; height: 100%; object-fit: contain; }
    `;
    printDocument.head.append(stylesheet);

    const image = printDocument.createElement("img");
    image.alt = currentDrawing.name;
    image.addEventListener("load", () => { if (owner.current()) printWindow.print(); }, { once: true });
    image.src = imageSource;
    printDocument.body.append(image);
  }, [currentDrawing, owner]);

  const isAnyDeliverableBusy =
    renderingSingleDrawing ||
    composingA3 ||
    exportingDxf ||
    compilingReport ||
    compilingPackage ||
    Boolean(activeReportJob);

  const reportProgressPct = packageStepProgress?.pct ??
    (typeof activeReportJob?.progress === "number" && Number.isFinite(activeReportJob.progress)
      ? Math.max(0, Math.min(100, activeReportJob.progress)) : null);
  const packageActions = (
    <div className="flex flex-wrap items-center gap-2">
      <AppleButton
        variant="secondary"
        size="sm"
          disabled={!completionNotice?.targetPath && !reportDocxPath && !dxfOutputPath && !currentDrawing.outputPath}
          onClick={() => locate(completionNotice?.targetPath || reportDocxPath || dxfOutputPath || currentDrawing.outputPath || "")}
      >
        <FolderOpen className="h-3.5 w-3.5" />
        <span>打开目录</span>
      </AppleButton>

      <AppleButton
        variant="secondary"
        size="sm"
        onClick={handleCompileFullPackage}
        disabled={isAnyDeliverableBusy || !ready || !canCompose || !draft}
      >
        {compilingPackage ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <FileArchive className="h-3.5 w-3.5" />
        )}
          <span>批量导出 {activeProjectId === "changchun_default" ? "3" : "4"} 个文件</span>
      </AppleButton>
    </div>
  );

  const drawingActions = (
    <div className="flex flex-wrap items-center gap-2">
      <AppleButton
        variant="secondary"
        size="sm"
        onClick={handleRenderSingleDrawing}
          disabled={isAnyDeliverableBusy || !ready || !renderable}
      >
        {renderingSingleDrawing ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
        ) : (
          <RefreshCw className="h-3.5 w-3.5" />
        )}
        <span>渲染单图 ({currentDrawing.code})</span>
      </AppleButton>

      <AppleButton
        variant="prominent"
        size="sm"
        onClick={handleComposeA3Sheet}
          disabled={isAnyDeliverableBusy || !ready || !canCompose}
      >
        {composingA3 ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Layers className="h-3.5 w-3.5" />
        )}
        <span>拼装 A3 图框</span>
      </AppleButton>

      {activeProjectId !== "changchun_default" && (
          <AppleButton variant="secondary" size="sm" disabled={isAnyDeliverableBusy} onClick={async () => {
            const ticket = ++selection.current;
            const [file] = await pickLocalFile({ filters: [{ name: "图纸", extensions: ["png", "jpg", "jpeg"] }] });
            if (file && ticket === selection.current && owner.current() && !runRef.current) {
              setCompletionNotice(null);
              setA3SourcePath(file);
              setDrawings(prev => prev.map(d => d.code === currentDrawing.code ? { ...d, a3Url: undefined, imageUrl: undefined, outputPath: undefined, sizeBytes: undefined } : d));
            }
          }}>
          <FolderOpen className="h-3.5 w-3.5" />
            <span>{a3SourcePath ? "已选：" + a3SourcePath.split(/[\\/]/).pop() : "选择工程底图"}</span>
        </AppleButton>
      )}

      <AppleButton variant="secondary" size="sm" onClick={handlePrintA3Pdf} disabled={!currentDrawing.a3Url || isAnyDeliverableBusy}>
        <Printer className="h-3.5 w-3.5" />
        <span>打印 / 另存 PDF</span>
      </AppleButton>

      <AppleButton
        variant="secondary"
        size="sm"
          disabled={!currentDrawing.outputPath}
          onClick={() => locate(currentDrawing.outputPath || "")}
      >
        <FolderOpen className="h-3.5 w-3.5" />
        <span>打开目录</span>
      </AppleButton>
    </div>
  );

  const dxfAction = (
    <AppleButton
      variant="tinted"
      size="sm"
      onClick={handleExportDxf}
          disabled={isAnyDeliverableBusy || !ready}
    >
      {exportingDxf ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <FileCode2 className="h-3.5 w-3.5" />
      )}
      <span>导出 DXF</span>
    </AppleButton>
  );

  const reportAction = (
    <AppleButton
      variant="tinted"
      size="sm"
      onClick={handleCompileWordReport}
          disabled={isAnyDeliverableBusy || !ready || (!demo && !!issue)}
    >
      {compilingReport ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <FileText className="h-3.5 w-3.5" />
      )}
        <span>{activeProjectId === "changchun_default" ? "联网编译说明书" : "编译说明书"}</span>
    </AppleButton>
  );
  if (!active) return null;

  return (
    <>
      <DeliveryInspector target={inspectorTarget} title="成果导出">
        {drawingActions}
        <div className="h-px bg-[var(--separator)]" />
        <div className="flex flex-wrap gap-2">{dxfAction}{reportAction}</div>
        <div className="h-px bg-[var(--separator)]" />
        {packageActions}
      </DeliveryInspector>

      <div className="grid grid-cols-1 items-center gap-3 lg:grid-cols-12">
        {/* Readiness 1: Target Plot Anchor */}
        <div className="apple-surface-group flex items-center justify-between gap-2 px-3.5 py-2.5 lg:col-span-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-[var(--surface-secondary)] text-[var(--accent)]">
              <MapPin className="h-3.5 w-3.5" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--label-secondary)]">
                  回执范围
                </span>
                <span className="truncate text-[12.5px] font-semibold text-[var(--label-primary)]">
                  {targetPlot.name}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-[var(--label-tertiary)] ud-tabular">
                {targetPlot.plot_id && (
                  <>
                    <span className="font-mono text-[var(--label-secondary)]">
                      {targetPlot.plot_id}
                    </span>
                    <span>·</span>
                  </>
                )}
                {lockedTargetPlot ? <><span>
                  {Number.isFinite(targetPlot.area_m2) ? (targetPlot.area_m2 / 10000).toFixed(2) + " ha" : "面积待核实"}
                </span>
                <span>·</span>
                <span>FAR {Number.isFinite(targetPlot.far) ? targetPlot.far.toFixed(2) : "待核实"}</span>
                </> : <span>当前工程：{activeProjectId}</span>}
              </div>
            </div>
          </div>

          {lockedTargetPlot ? (
            <span
              className="inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium"
              style={{
                background: "var(--status-ok-tint)",
                color: "var(--status-ok)",
              }}
            >
              <CheckCircle2 className="h-3 w-3" />
              <span>已锁定</span>
            </span>
          ) : (
            <AppleButton
              variant="secondary"
              size="sm"
              onClick={() => navigateToStage("05")}
            >
              <span>指定地块</span>
            </AppleButton>
          )}
        </div>

        {/* Readiness 2: Title-Block Personalization */}
        <div className="apple-surface-group flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 lg:col-span-7">
          <div className="flex min-w-0 items-center gap-2.5">
            <span
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px]"
              style={
                isTitleBlockPersonalized
                  ? {
                      background: "var(--status-ok-tint)",
                      color: "var(--status-ok)",
                    }
                  : {
                      background: "var(--status-warn-tint)",
                      color: "var(--status-warn)",
                    }
              }
            >
              {isTitleBlockPersonalized ? (
                <UserCheck className="h-3.5 w-3.5" />
              ) : (
                <GraduationCap className="h-3.5 w-3.5" />
              )}
            </span>
            <div className="min-w-0">
              {isTitleBlockPersonalized ? (
                <>
                  <div className="truncate text-[12.5px] font-semibold text-[var(--label-primary)]">
                    图签署名：{studentTitleBlock.studentName || "未填写姓名"}
                    {studentTitleBlock.studentId
                      ? ` (${studentTitleBlock.studentId})`
                      : ""}
                    {studentTitleBlock.studentSchool
                      ? ` · ${studentTitleBlock.studentSchool}`
                      : ""}
                  </div>
                  <div className="truncate text-[11px] text-[var(--label-secondary)]">
                    生成前请核对署名，缺项使用默认图签。
                  </div>
                </>
              ) : (
                <>
                  <div className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                    图签尚未署名（当前默认「规划设计组」）
                  </div>
                  <div className="truncate text-[11px] text-[var(--label-secondary)]">
                    可在设置中补充姓名、学号与院校。
                  </div>
                </>
              )}
            </div>
          </div>

          <AppleButton
            variant={isTitleBlockPersonalized ? "secondary" : "tinted"}
            size="sm"
            onClick={handleOpenTitleBlockSettings}
          >
            <Settings className="h-3.5 w-3.5" />
            <span>{isTitleBlockPersonalized ? "编辑图签" : "填写图签"}</span>
          </AppleButton>
        </div>
      </div>

      <div className="space-y-4">
        {/* Deliverable Summary Bar */}
        <section className="apple-surface-group space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="text-[15px] font-semibold">出图与交付</h2>
              <span className="text-xs text-[var(--label-secondary)]">本地导出 · 不自动调用模型</span>
            </div>
            {!inspectorTarget && drawingActions}
          </div>
          <div aria-label="交付检查清单" className="grid gap-3 text-xs leading-5 lg:grid-cols-2">
            <div className="apple-inset-group p-3">
              <strong>汇报作业 · 单张 A3</strong>
              <p>{currentDrawing.code.toUpperCase()} · {currentDrawing.name} · {source}</p>
              <p>预览 PNG · 2240 × 1584，约 135 ppi，非 300 ppi 印刷稿。打印前复核比例。</p>
            </div>
            <div className="apple-inset-group p-3">
              <button type="button" className="font-semibold text-[var(--accent)]"
                onClick={() => document.getElementById("delivery-technical")?.focus()}>工程交付 · DXF + DOCX ↓</button>
              <p>DXF：{dxfLayers.length ? "已回读图层，请复核坐标" : "导出时核对矢量图层"}</p>
              <p>导则：{draftLabel}。{demo ? "单独编译说明书可能计费。" : "说明书在汇编时核对阶段文本。"}</p>
            </div>
          </div>
          {!ready && (
            <ActionableBlockerCard
              severity="warning"
              compact
              title="工程或目标地块待核验"
              message="导出完整交付成果前，请先确认当前工程已保存研究红线并锁定目标地块。"
              actions={[
                { kind: "select_target_plot", label: "前往锁地", primary: true },
                { kind: "open_redline_drawer", label: "绘制红线" },
              ]}
            />
          )}
          {noBoundary && (
            <ActionableBlockerCard
              severity="warning"
              compact
              title="尚未导入或绘制研究红线"
              message="区位图与研究范围图需使用当前工程的研究红线生成，请先画红线或导入红线文件。"
              actions={[
                { kind: "open_redline_drawer", label: "绘制红线", primary: true },
                { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
              ]}
            />
          )}
          {openTask && <div className="flex flex-wrap gap-3 text-xs text-[var(--accent)]">
            <button type="button" onClick={() => openTask?.("guideline")}>导则 · 可编辑草稿与依据</button>
            <span className="text-[var(--label-secondary)]">可选工具</span>
            <button type="button" onClick={() => openTask?.("phasing")}>分期计划</button>
            <button type="button" onClick={() => openTask?.("hearing")}>模拟听证</button>
          </div>}
          <p role="status" className="text-xs text-[var(--label-secondary)]">
            {historyHint} 批量分别保存 A3、DXF、导则{demo ? "，不含联网报告" : "和说明书"}，不生成压缩包。
          </p>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {!inspectorTarget && packageActions}
            {recent.length > 0 && <span>最近回执 · 复核并定位</span>}
            {recent.slice(0,3).map(file => (
              <button key={file.kind} type="button" className="apple-badge-neutral max-w-full truncate"
                disabled={isAnyDeliverableBusy || !ready} onClick={() => locate(file.output_path)}>
                {deliveryLabels[file.kind]} · {file.filename} · {formatBytesTabular(file.size_bytes)}
              </button>
            ))}
          </div>

          {/* Progress Bar During Compilation */}
          {(compilingPackage ||
            renderingSingleDrawing ||
            composingA3 ||
            exportingDxf ||
            compilingReport ||
            activeReportJob) && (
            <div className="apple-inset-group space-y-2 p-3">
              <div className="flex items-center justify-between gap-2 text-[12px]">
                <div className="flex items-center gap-2 font-medium text-[var(--accent)]">
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                  <span>
                    {packageStepProgress?.label ||
                      (composingA3
                        ? `正在拼装 ${currentDrawing.code.toUpperCase()} A3 工程图框…`
                        : renderingSingleDrawing
                          ? `正在渲染 ${currentDrawing.code.toUpperCase()} 高清图纸…`
                          : exportingDxf
                            ? "正在导出 AutoCAD (AC1021 UTF-8) 1:1 米制 DXF…"
                            : activeReportJob?.message ||
                              "正在编译规划说明书 (.docx)…")}
                  </span>
                </div>
                <span className="font-mono font-semibold text-[var(--accent)] ud-tabular">
                  {reportProgressPct === null ? "处理中" : `${reportProgressPct}%`}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                <div
                  className="ud-shimmer h-full rounded-full !bg-[var(--accent)] transition-all duration-300"
                  style={{
                    width: reportProgressPct === null ? "100%" : `${reportProgressPct}%`,
                  }}
                />
              </div>
            </div>
          )}

          {/* Completion / Error Feedback */}
          {completionNotice && (
            <div
              data-testid="wb3-completion-notice"
              role={completionNotice.tone === "error" ? "alert" : "status"}
              className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border px-3.5 py-2.5"
              style={
                completionNotice.tone === "error"
                  ? {
                      background: "var(--status-err-tint)",
                      borderColor: "rgba(215, 0, 21, 0.22)",
                      color: "var(--status-err)",
                    }
                  : completionNotice.tone === "warning"
                    ? {
                        background: "var(--status-warn-tint)",
                        borderColor: "rgba(178, 80, 0, 0.22)",
                        color: "var(--status-warn)",
                      }
                    : completionNotice.tone === "info"
                      ? {
                          background: "var(--accent-tint)",
                          borderColor: "rgba(0, 113, 227, 0.2)",
                          color: "var(--accent)",
                        }
                      : {
                          background: "var(--status-ok-tint)",
                          borderColor: "rgba(36, 138, 61, 0.22)",
                          color: "var(--status-ok)",
                        }
              }
            >
              <div className="flex min-w-0 items-center gap-2.5">
                {completionNotice.tone === "error" ||
                completionNotice.tone === "warning" ? (
                  <AlertCircle className="h-4 w-4 shrink-0" />
                ) : completionNotice.tone === "info" ? (
                  <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
                ) : (
                  <FileCheck2 className="h-4 w-4 shrink-0" />
                )}
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[12.5px] font-semibold">
                      {completionNotice.title}
                    </span>
                    {completionNotice.sizeBytes && (
                      <span className="apple-badge-neutral ud-tabular">
                        {formatBytesTabular(completionNotice.sizeBytes)}
                      </span>
                    )}
                    <span className="text-[10.5px] opacity-75 ud-tabular">
                      {completionNotice.timestamp}
                    </span>
                  </div>
                  <div className="break-words text-[11.5px] opacity-90">
                    {completionNotice.detail}
                  </div>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                {completionNotice.downloadUrl &&
                  completionNotice.tone !== "error" && (
                    <a
                      href={buildApiUrl(completionNotice.downloadUrl, true)}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-[var(--separator-opaque)] bg-white px-2.5 text-[11.5px] font-medium text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                    >
                      <Download className="h-3.5 w-3.5" />
                      <span>预览下载</span>
                    </a>
                  )}
                {completionNotice.targetPath &&
                  completionNotice.tone !== "error" && (
                    <AppleButton
                      variant="secondary"
                      size="sm"
                      onClick={() => locate(completionNotice.targetPath)}
                    >
                      <FolderOpen className="h-3.5 w-3.5" />
                      <span>打开目录</span>
                    </AppleButton>
                  )}
                <button
                  type="button"
                  onClick={() => setCompletionNotice(null)}
                  className="rounded-lg p-1 opacity-70 hover:bg-black/5 hover:opacity-100"
                  title="关闭提示"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}
        </section>

        {/* PANEL A: Drawing Renderer & Zoomable A3 Sheet Viewer */}
        <section className="apple-surface-group space-y-3.5 p-4">
          <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--separator)] pb-3">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                A3 工程图册与单图渲染
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
                  图签比例仅为标注文字，不代表已校准。更换底图后请重新拼装。
              </p>
            </div>
          </header>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Left 4 cols: Drawing Module Selector */}
            <div className="apple-inset-group max-h-[420px] divide-y divide-[var(--separator)] overflow-y-auto lg:col-span-4">
              {drawings.map((item) => {
                const isSelected = item.code === selectedDrawingCode;
                const hasRendered = Boolean(item.a3Url || item.imageUrl);
                return (
                  <button
                    key={item.code}
                    type="button"
                      disabled={isAnyDeliverableBusy}
                    onClick={() => {
                      setSelectedDrawingCode(item.code);
                      if (item.code !== selectedDrawingCode) {
                        ++selection.current;
                        setA3SourcePath("");
                        setCompletionNotice(null);
                      }
                      setA3Pan({ x: 0, y: 0 });
                    }}
                    className={`w-full p-3 text-left transition-colors ${
                      isSelected
                        ? "bg-[var(--accent-tint)]"
                        : "hover:bg-[var(--surface-tertiary)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[11px] font-semibold text-[var(--accent)]">
                          {item.code.toUpperCase()}
                        </span>
                        {hasRendered && (
                          <span
                            className="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                            style={{
                              background: "var(--status-ok-tint)",
                              color: "var(--status-ok)",
                            }}
                          >
                            历史文件
                          </span>
                        )}
                      </div>
                      <span className="text-[10.5px] text-[var(--label-tertiary)] ud-tabular">
                        {item.code === selectedDrawingCode ? scaleLabel : "图签待核对"} ·{" "}
                        {formatBytesTabular(item.sizeBytes)}
                      </span>
                    </div>
                    <div className="mt-1 text-[12.5px] font-medium text-[var(--label-primary)]">
                      {item.name}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--label-secondary)]">
                      {item.category}
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Right 8 cols: Interactive Zoomable A3 Sheet Viewer */}
            <div className="flex flex-col overflow-hidden rounded-[12px] border border-[var(--separator-opaque)] bg-[var(--surface-secondary)] lg:col-span-8">
              {/* Viewer Toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] bg-[var(--surface-primary)] px-3.5 py-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="truncate text-[12.5px] font-semibold text-[var(--label-primary)]">
                    {currentDrawing.code.toUpperCase()} · {currentDrawing.name}
                  </span>
                  <span className="apple-badge-neutral shrink-0 font-mono ud-tabular">
                  图签标注 · {scaleLabel}
                  </span>
                </div>

                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setA3ZoomPct((z) => Math.max(50, z - 25))}
                    className="rounded-[7px] bg-[var(--surface-secondary)] p-1.5 text-[var(--label-primary)] hover:bg-[var(--surface-tertiary)]"
                    title="缩小图纸"
                  >
                    <ZoomOut className="h-3.5 w-3.5" />
                  </button>
                  <span className="min-w-[50px] text-center font-mono text-[11.5px] font-semibold text-[var(--label-primary)] ud-tabular">
                    {a3ZoomPct}%
                  </span>
                  <button
                    type="button"
                    onClick={() => setA3ZoomPct((z) => Math.min(250, z + 25))}
                    className="rounded-[7px] bg-[var(--surface-secondary)] p-1.5 text-[var(--label-primary)] hover:bg-[var(--surface-tertiary)]"
                    title="放大图纸"
                  >
                    <ZoomIn className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setA3ZoomPct(100);
                      setA3Pan({ x: 0, y: 0 });
                    }}
                    className="inline-flex items-center gap-1 rounded-[7px] bg-[var(--surface-secondary)] px-2 py-1 text-[11px] font-medium text-[var(--label-secondary)] hover:bg-[var(--surface-tertiary)] hover:text-[var(--label-primary)]"
                  >
                    <RotateCcw className="h-3 w-3" />
                    <span>复位</span>
                  </button>
                </div>
              </div>

              {/* Zoomable & Pannable Canvas */}
              <div
                ref={a3CanvasRef}
                onMouseDown={(e) => {
                  isPanningA3Ref.current = true;
                  panStartRef.current = {
                    x: e.clientX - a3Pan.x,
                    y: e.clientY - a3Pan.y,
                  };
                }}
                onMouseMove={(e) => {
                  if (!isPanningA3Ref.current) return;
                  setA3Pan({
                    x: e.clientX - panStartRef.current.x,
                    y: e.clientY - panStartRef.current.y,
                  });
                }}
                onMouseUp={() => {
                  isPanningA3Ref.current = false;
                }}
                onMouseLeave={() => {
                  isPanningA3Ref.current = false;
                }}
                className="relative flex h-[375px] cursor-grab select-none items-center justify-center overflow-hidden p-4 active:cursor-grabbing"
              >
                {(renderingSingleDrawing || composingA3) && (
                  <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/60 backdrop-blur-xs">
                    <div className="apple-surface-group flex items-center gap-2 px-4 py-2.5 text-[12px] font-medium text-[var(--accent)] shadow-sm">
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>
                        {composingA3
                          ? "正在拼装 A3 工程图框…"
                          : "正在渲染矢量图纸…"}
                      </span>
                    </div>
                  </div>
                )}

                  <div
                    style={{
                      transform: `translate(${a3Pan.x}px, ${a3Pan.y}px) scale(${
                        a3ZoomPct / 100
                      })`,
                      transformOrigin: "center center",
                    }}
                    className="aspect-[297/210] w-full max-w-[480px] shrink-0 bg-white rounded-lg shadow-[0_14px_34px_rgba(15,23,42,0.12)] border-[1.5px] border-[#1d1d1f] p-2.5 flex flex-col justify-between transition-transform duration-75"
                  >
                    {currentDrawing.a3Url || currentDrawing.imageUrl ? (
                      <img
                        src={currentDrawing.a3Url || currentDrawing.imageUrl}
                        alt={currentDrawing.name}
                        className="w-full h-full object-contain"
                      />
                    ) : (
                    <div className="flex h-full items-center justify-center px-8 text-center text-sm text-slate-500">
                      {a3SourcePath ? "已选择底图，请拼装后查看实际预览。" : "暂无已核验图纸。可用当前工程红线生成区位或范围示意图，其他图种请先选择底图。"}
                    </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </section>

        {/* PANEL B & PANEL C Side-by-Side */}
        <div id="delivery-technical" tabIndex={-1} aria-label="工程文件与核对" className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* PANEL B (6 cols): AutoCAD 2000 Metric DXF Export */}
          <section className="apple-surface-group flex flex-col justify-between space-y-3.5 p-4 lg:col-span-6">
            <div className="space-y-3">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
                <div>
                  <h3 className="text-[14.5px] font-semibold text-[var(--label-primary)]">
                    CAD 工程矢量导出 (DXF)
                  </h3>
                  <p className="mt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                    统计文件里的图元（含文字和内环），不是建筑栋数。正式导出按工程全量输出（默认 AC1021 UTF-8 米制 1:1），不再静默截断；坐标及中文请在 CAD 中复核。
                  </p>
                </div>
                {!inspectorTarget && dxfAction}
              </header>

              {exportingDxf && (
                <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                  <div className="ud-shimmer h-full w-3/4 rounded-full !bg-[var(--accent)]" />
                </div>
              )}

              {/* 5-Layer Statutory CAD Table */}
              <div className="overflow-hidden rounded-[10px] border border-[var(--separator-opaque)] bg-[var(--surface-primary)]">
                <table className="w-full border-collapse text-left text-[11.5px] ud-tabular tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--separator)] bg-[var(--surface-secondary)] text-[var(--label-secondary)]">
                      <th className="px-2.5 py-2 font-medium">标准图层</th>
                      <th className="px-2.5 py-2 font-medium">空间要素</th>
                      <th className="px-2.5 py-2 font-medium">CAD 色号</th>
                      <th className="px-2.5 py-2 text-right font-medium">图元数</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--separator)]">
                    {!dxfLayers.length && <tr><td colSpan={4} className="p-3 text-center">暂无已核验的 DXF 文件。</td></tr>}
                    {dxfLayers.map((ly) => (
                      <tr
                        key={ly.layer}
                        className="transition-colors hover:bg-[var(--surface-secondary)]/60"
                      >
                        <td className="px-2.5 py-2 font-mono font-semibold text-[var(--accent)]">
                          {ly.layer}
                        </td>
                        <td className="px-2.5 py-2 text-[var(--label-primary)]">
                          {ly.label}
                        </td>
                        <td className="px-2.5 py-2 text-[var(--label-secondary)]">
                          <span className="inline-flex items-center gap-1.5">
                            <span
                              className="h-2 w-2 shrink-0 rounded-full"
                              style={{ backgroundColor: ly.colorHex }}
                            />
                            <span>{ly.colorName}</span>
                          </span>
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono font-semibold text-[var(--label-primary)]">
                          {ly.entityCount.toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="apple-inset-group flex flex-wrap items-center justify-between gap-2 p-3 text-[11.5px]">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-[var(--label-secondary)]">输出位置</span>
                  <span className="apple-badge-neutral ud-tabular">
                    {formatBytesTabular(dxfSizeBytes)}
                  </span>
                </div>
                <div className="mt-0.5 truncate font-mono font-medium text-[var(--label-primary)]">
                    {dxfOutputPath.split(/[\\/]/).pop() || "尚未生成"}
                </div>
              </div>
              <AppleButton
                variant="secondary"
                size="sm"
                  disabled={!dxfOutputPath}
                onClick={() =>
                  locate(dxfOutputPath)
                }
              >
                <FolderOpen className="h-3.5 w-3.5" />
                <span>打开目录</span>
              </AppleButton>
            </div>
          </section>

          {/* PANEL C (6 cols): Word Planning Report Compilation */}
          <section className="apple-surface-group flex flex-col justify-between space-y-3.5 p-4 lg:col-span-6">
            <div className="space-y-3">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
                <div>
                  <h3 className="text-[14.5px] font-semibold text-[var(--label-primary)]">
                    规划说明书编译 (Word)
                  </h3>
                  <p className="mt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                    {initialLog}
                  </p>
                </div>
                {!inspectorTarget && reportAction}
              </header>

              {/* Mode Selector */}
              <div className="grid grid-cols-2 gap-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setReportMode("lightweight");
                  }}
                  className={`rounded-[10px] border p-3 text-left transition-colors ${
                    reportMode === "lightweight"
                      ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                      : "border-[var(--separator)] bg-[var(--surface-secondary)] hover:bg-[var(--surface-tertiary)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                      精简核心报告
                    </span>
                    <span className="font-mono text-[10.5px] font-semibold text-[var(--accent)] ud-tabular">
                      允许缺项
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] leading-[1.45] text-[var(--label-secondary)]">
                      汇编已有阶段成果，列明缺项。
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setReportMode("full_161");
                  }}
                  className={`rounded-[10px] border p-3 text-left transition-colors ${
                    reportMode === "full_161"
                      ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                      : "border-[var(--separator)] bg-[var(--surface-secondary)] hover:bg-[var(--surface-tertiary)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                      完整阶段汇编
                    </span>
                    <span className="font-mono text-[10.5px] font-semibold text-[var(--accent)] ud-tabular">
                      严格检查
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] leading-[1.45] text-[var(--label-secondary)]">
                      非示范项目需有诊断、构思、协商、空间结构和导则。
                  </div>
                </button>
              </div>

              {/* Build Feed */}
              <div className="apple-inset-group h-[126px] space-y-1.5 overflow-y-auto p-3 font-mono text-[11px]">
                {(compilingReport || activeReportJob) && (
                  <div className="mb-1.5 h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                    <div
                      className="ud-shimmer h-full rounded-full !bg-[var(--accent)] transition-all duration-300"
                      style={{ width: `${reportProgressPct}%` }}
                    />
                  </div>
                )}
                {reportLogs.map((ln, idx) => (
                  <div
                    key={idx}
                    className="flex items-start gap-1.5 leading-[1.55] text-[var(--label-primary)]"
                  >
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent)]" />
                    <span>{ln}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="apple-inset-group flex flex-wrap items-center justify-between gap-2 p-3 text-[11.5px]">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-[var(--label-secondary)]">输出位置</span>
                  <span className="apple-badge-neutral ud-tabular">
                    {formatBytesTabular(reportSizeBytes)}
                  </span>
                </div>
                <div className="mt-0.5 truncate font-mono font-medium text-[var(--label-primary)]">
                    {reportDocxPath.split(/[\\/]/).pop() || "尚未生成"}
                </div>
              </div>
              <AppleButton
                variant="secondary"
                size="sm"
                  disabled={!reportDocxPath}
                onClick={() =>
                  locate(reportDocxPath)
                }
              >
                <FolderOpen className="h-3.5 w-3.5" />
                <span>打开目录</span>
              </AppleButton>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
