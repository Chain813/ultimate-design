import { useMemo, useState } from "react";
import {
  Calculator,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  FileText,
  Film,
  LayoutGrid,
  Presentation,
  ShieldAlert,
  Video,
} from "lucide-react";
import type { Project } from "./contract";
import { button, card, hint, input, insetCard, primary, row, section, statTile } from "./HarnessControls";
import {
  assembleDeliveryDossierApi,
  estimateAiVideoCostApi,
  exportFullReportDocx,
  exportLocalFlythroughMp4,
  exportPresentationPptx,
  fetchDeckPreview,
  generateAiCinematicVideoApi,
  triggerBlobDownload,
  type AiVideoCostEstimateResponse,
  type AiVideoGenerateResponse,
  type AiVideoResolution,
  type DeckPreviewResponse,
  type DeliveryDossierResponse,
  type DeliveryReportMode,
  type StandardSolarDay,
} from "./deliveryStudioClient";
import {
  canExportReportDocx,
  canTriggerPaidAiVideo,
  formatAiVideoCostSummary,
  formatDeckPreviewSummary,
  formatDocxComplianceBadge,
  REPORT_MODE_OPTIONS,
  summarizeDossierReadiness,
} from "./deliveryStudioLogic";
import { formatFileSizeKb } from "./modelingLogic";
import type { HarnessWorkspaceState } from "./workspaceState";

interface Props {
  project: Project;
  workspace: HarnessWorkspaceState;
}

const DEFAULT_AI_VIDEO_PROMPT =
  "城市设计方案低空缓缓环绕鸟瞰漫游，清晨柔光建筑白模与开放空间绿廊，写实建筑学汇报镜头，平稳推镜。";

export function ReportingStudioPane({ project, workspace }: Props) {
  const [variant, setVariant] = useState<"A" | "B">(() => workspace.latestMassingVariant ?? "A");
  const [reportTitle, setReportTitle] = useState(() => `${project.project} · 城市设计方案汇报`);
  const [author, setAuthor] = useState("");
  const [institution, setInstitution] = useState("");

  // ① Dossier state
  const [dossierRes, setDossierRes] = useState<DeliveryDossierResponse | null>(null);

  // ② 27-section report (.docx) state
  const [reportMode, setReportMode] = useState<DeliveryReportMode>("deterministic");
  const [reportAllowRemote, setReportAllowRemote] = useState(false);
  const [reportPublicConfirmed, setReportPublicConfirmed] = useState(false);
  const [docxBadge, setDocxBadge] = useState("");
  const [docxStatus, setDocxStatus] = useState("");

  // ③ 8-slide deck (.pptx) & preview state
  const [pptxStatus, setPptxStatus] = useState("");
  const [deckPreview, setDeckPreview] = useState<DeckPreviewResponse | null>(null);

  // ④ Dual-track video state
  const [localDurationSec, setLocalDurationSec] = useState("6");
  const [localSolarDay, setLocalSolarDay] = useState<StandardSolarDay>("dahan");
  const [localVideoStatus, setLocalVideoStatus] = useState("");

  const [aiResolution, setAiResolution] = useState<AiVideoResolution>("720p");
  const [aiDurationSec, setAiDurationSec] = useState("5");
  const [aiPrompt, setAiPrompt] = useState(DEFAULT_AI_VIDEO_PROMPT);
  const [aiEstimate, setAiEstimate] = useState<AiVideoCostEstimateResponse | null>(null);
  const [confirmPaidMedia, setConfirmPaidMedia] = useState(false);
  const [aiAllowRemote, setAiAllowRemote] = useState(false);
  const [aiPublicConfirmed, setAiPublicConfirmed] = useState(false);
  const [aiVideoResult, setAiVideoResult] = useState<AiVideoGenerateResponse | null>(null);

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const readiness = useMemo(() => summarizeDossierReadiness(dossierRes), [dossierRes]);
  const previewSummary = useMemo(() => formatDeckPreviewSummary(deckPreview), [deckPreview]);
  const costSummary = useMemo(() => formatAiVideoCostSummary(aiEstimate), [aiEstimate]);

  const canExportDocxNow = canExportReportDocx({
    mode: reportMode,
    allowRemoteSummary: reportAllowRemote,
    publicDataConfirmed: reportPublicConfirmed,
    busy: !!busy,
  });

  const canRunPaidAiVideo = canTriggerPaidAiVideo({
    confirmPaidMedia,
    allowRemoteSummary: aiAllowRemote,
    publicDataConfirmed: aiPublicConfirmed,
    prompt: aiPrompt,
    hasEstimate: !!aiEstimate,
    busy: !!busy,
  });

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : `${label}失败，请重试。`);
    } finally {
      setBusy("");
    }
  };

  const commonMeta = () => ({
    project_id: project.project,
    variant,
    title: reportTitle.trim() || undefined,
    author: author.trim() || undefined,
    institution: institution.trim() || undefined,
  });

  const handleBuildDossier = () =>
    runAction("组装项目统一交付底账", async () => {
      const res = await assembleDeliveryDossierApi({
        ...commonMeta(),
        generate_figures: true,
      });
      setDossierRes(res);
      const summary = summarizeDossierReadiness(res);
      setNotice(`交付底账已组装：${summary.summaryText}。`);
    });

  const handleExportDocx = () =>
    runAction("生成 27 节零矛盾完整文本 (.docx)", async () => {
      const res = await exportFullReportDocx({
        ...commonMeta(),
        mode: reportMode,
        origin: reportMode === "ai_assisted" ? "ai_edited" : "human",
        allow_remote_summary: reportMode === "ai_assisted" ? reportAllowRemote : false,
        public_data_confirmed: reportMode === "ai_assisted" ? reportPublicConfirmed : false,
      });
      triggerBlobDownload(res.blob, res.filename);
      const badge = formatDocxComplianceBadge(res.contradictionCount, res.gb45438);
      setDocxBadge(badge);
      setDocxStatus(`已下载 ${res.filename}（${formatFileSizeKb(res.sizeBytes)} · ${badge}）`);
    });

  const handleExportPptx = () =>
    runAction("生成 8 页设计院汇报 PPT (.pptx)", async () => {
      const res = await exportPresentationPptx({
        ...commonMeta(),
        origin: "human",
        include_notes: true,
      });
      triggerBlobDownload(res.blob, res.filename);
      setPptxStatus(`已下载 ${res.filename}（${formatFileSizeKb(res.sizeBytes)} · ${res.gb45438}）`);
    });

  const handlePreviewPptx = () =>
    runAction("渲染 4×2 版式缩略图预览", async () => {
      const res = await fetchDeckPreview(commonMeta());
      setDeckPreview(res);
      setNotice(`已生成 ${res.slide_count ?? 8} 页汇报版式缩略图预览。`);
    });

  const handleExportLocalMp4 = () =>
    runAction("合成零成本方案漫游视频 (.mp4)", async () => {
      const parsedDur = Number(localDurationSec);
      const durationSec = Number.isFinite(parsedDur) ? Math.min(20, Math.max(3, Math.round(parsedDur))) : 6;
      const res = await exportLocalFlythroughMp4({
        ...commonMeta(),
        duration_sec: durationSec,
        fps: 8,
        width: 960,
        height: 540,
        standard_day: localSolarDay,
        origin: "human",
      });
      triggerBlobDownload(res.blob, res.filename);
      const fallbackNote = res.fallbackUsed ? "（本机未检测到 ffmpeg，已降级为 GIF 动图）" : "";
      setLocalVideoStatus(
        `已下载 ${res.filename}（${formatFileSizeKb(res.sizeBytes)} · ${res.gb45438}）${fallbackNote}`,
      );
    });

  const handleEstimateAiVideo = () =>
    runAction("测算 AI 漫游视频费用", async () => {
      const parsedDur = Number(aiDurationSec);
      const durationSec = Number.isFinite(parsedDur) ? Math.min(15, Math.max(3, Math.round(parsedDur))) : 5;
      const res = await estimateAiVideoCostApi({
        project_id: project.project,
        resolution: aiResolution,
        duration_sec: durationSec,
      });
      setAiEstimate(res);
      setConfirmPaidMedia(false);
      setAiVideoResult(null);
      const summary = formatAiVideoCostSummary(res);
      if (summary) setNotice(summary.headline);
    });

  const handleGenerateAiVideo = () =>
    runAction("发起 AI 漫游视频生成", async () => {
      if (!canRunPaidAiVideo) return;
      const parsedDur = Number(aiDurationSec);
      const durationSec = Number.isFinite(parsedDur) ? Math.min(15, Math.max(3, Math.round(parsedDur))) : 5;
      const res = await generateAiCinematicVideoApi({
        project_id: project.project,
        prompt: aiPrompt.trim(),
        variant,
        resolution: aiResolution,
        duration_sec: durationSec,
        aspect_ratio: "16:9",
        confirm_paid_media: confirmPaidMedia,
        allow_remote_summary: aiAllowRemote,
        public_data_confirmed: aiPublicConfirmed,
      });
      setAiVideoResult(res);
      if (res.status === "ok") {
        setNotice(`AI 漫游视频任务已完成：${res.filename || res.video_path || "已写入交付目录"}`);
      } else {
        setError(res.message || res.detail || `任务未执行（${res.reason_code || res.status}）`);
      }
    });

  return (
    <div data-testid="reporting-studio-pane" className="flex flex-col gap-2.5 text-[11px]">
      {busy && (
        <p className="text-[var(--accent,#0071e3)]" role="status">
          {busy}…
        </p>
      )}
      {error && (
        <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] p-2 text-[var(--status-err,#d70015)]" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] p-2 text-[var(--status-ok,#248a3d)]" role="status">
          {notice}
        </p>
      )}

      {/* ① 统一交付底账 */}
      <div className={card}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-primary,#1d1d1f)]">
            <ClipboardCheck size={13} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            1. 统一交付底账（单一可信数据源）
          </span>
          <select
            aria-label="汇报基准方案"
            className="rounded-[var(--radius-control,7px)] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] px-2 py-0.5 text-[11px]"
            value={variant}
            onChange={(e) => setVariant(e.currentTarget.value as "A" | "B")}
          >
            <option value="A">方案 A</option>
            <option value="B">方案 B</option>
          </select>
        </div>
        <p className={hint}>
          从现状只读底座、S2 诊断、S4 体块、L4 规范与 L5-B 三维场景统一提取真实回执；缺测项严格留空显示为「数据不足（未实测）」。
        </p>
        <div className={row}>
          <button
            type="button"
            data-testid="l5c-build-dossier"
            className={primary}
            disabled={!!busy}
            onClick={() => void handleBuildDossier()}
          >
            <ClipboardCheck size={13} aria-hidden="true" />
            组装项目交付底账
          </button>
        </div>
        <div data-testid="l5c-dossier-readiness" className="flex flex-wrap gap-1.5 pt-1">
          {readiness.pills.map((pill) => (
            <span
              key={pill.key}
              data-testid={`l5c-readiness-${pill.key}`}
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                pill.ready
                  ? "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]"
                  : "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]"
              }`}
            >
              {pill.label} · {pill.statusText}
            </span>
          ))}
        </div>
        {dossierRes && (
          <p className="text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)]" role="status">
            {readiness.summaryText}
          </p>
        )}
      </div>

      {/* ② 27 节完整文本 (.docx) */}
      <div className={section}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-primary,#1d1d1f)]">
            <FileText size={13} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            2. 27 节完整城市设计文本 (.docx)
          </span>
          {docxBadge && (
            <span
              data-testid="l5c-docx-badge"
              className="inline-flex items-center gap-1 rounded-full bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-0.5 text-[10px] font-semibold text-[var(--status-ok,#248a3d)]"
            >
              <CheckCircle2 size={11} aria-hidden="true" />
              {docxBadge}
            </span>
          )}
        </div>
        <div className="grid grid-cols-1 gap-1.5">
          <label className="flex flex-col gap-0.5">
            <span className={hint}>报告标题</span>
            <input
              aria-label="报告标题"
              data-testid="l5c-report-title"
              className={input}
              value={reportTitle}
              onChange={(e) => setReportTitle(e.currentTarget.value)}
            />
          </label>
          <div className="grid grid-cols-2 gap-1.5">
            <label className="flex flex-col gap-0.5">
              <span className={hint}>编制人</span>
              <input
                aria-label="编制人"
                data-testid="l5c-report-author"
                className={input}
                placeholder="例如：课程设计小组"
                value={author}
                onChange={(e) => setAuthor(e.currentTarget.value)}
              />
            </label>
            <label className="flex flex-col gap-0.5">
              <span className={hint}>编制单位</span>
              <input
                aria-label="编制单位"
                data-testid="l5c-report-institution"
                className={input}
                placeholder="例如：建筑与城市规划学院"
                value={institution}
                onChange={(e) => setInstitution(e.currentTarget.value)}
              />
            </label>
          </div>
          <label className="flex flex-col gap-0.5">
            <span className={hint}>撰写模式</span>
            <select
              aria-label="报告撰写模式"
              data-testid="l5c-report-mode"
              className={input}
              value={reportMode}
              onChange={(e) => setReportMode(e.currentTarget.value as DeliveryReportMode)}
            >
              {REPORT_MODE_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          {reportMode === "ai_assisted" && (
            <div className={insetCard}>
              <label className="flex items-start gap-1.5 text-[10.5px]">
                <input
                  type="checkbox"
                  data-testid="l5c-report-allow-remote"
                  className="mt-0.5 accent-[var(--accent,#0071e3)]"
                  checked={reportAllowRemote}
                  onChange={(e) => setReportAllowRemote(e.currentTarget.checked)}
                />
                <span>授权将脱敏后的指标摘要发送至云端模型进行文字润色</span>
              </label>
              <label className="flex items-start gap-1.5 text-[10.5px]">
                <input
                  type="checkbox"
                  data-testid="l5c-report-public-confirmed"
                  className="mt-0.5 accent-[var(--accent,#0071e3)]"
                  checked={reportPublicConfirmed}
                  onChange={(e) => setReportPublicConfirmed(e.currentTarget.checked)}
                />
                <span>已确认不包含涉密底图或未公开的个人隐私数据</span>
              </label>
            </div>
          )}
        </div>
        <button
          type="button"
          data-testid="l5c-export-docx"
          className={primary}
          disabled={!canExportDocxNow}
          onClick={() => void handleExportDocx()}
        >
          <FileText size={13} aria-hidden="true" />
          导出 27 节零矛盾完整文本 (.docx)
        </button>
        {docxStatus && (
          <p className="text-[10.5px] text-[var(--status-ok,#248a3d)]" role="status">
            {docxStatus}
          </p>
        )}
      </div>

      {/* ③ 可选扩展：概要汇报提纲 (.pptx)，默认收起 */}
      <details data-testid="l5c-pptx-optional-section" className={section + " group"}>
        <summary
          data-testid="l5c-pptx-optional-toggle"
          className="flex cursor-pointer list-none items-center justify-between gap-2 select-none [&::-webkit-details-marker]:hidden"
        >
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-secondary,#6e6e73)] group-open:text-[var(--label-primary,#1d1d1f)]">
            <ChevronRight
              size={13}
              aria-hidden="true"
              className="text-[var(--label-tertiary,#86868b)] transition-transform duration-150 group-open:rotate-90"
            />
            <Presentation
              size={13}
              aria-hidden="true"
              className="text-[var(--label-secondary,#6e6e73)] group-open:text-[var(--accent,#0071e3)]"
            />
            3. 可选扩展：方案概要提纲 (.pptx)
          </span>
          <span className="rounded-full bg-[var(--surface-secondary,#efeff4)] px-2 py-0.5 text-[10px] font-medium text-[var(--label-secondary,#6e6e73)]">
            按需展开
          </span>
        </summary>
        <div className="mt-2 flex flex-col gap-2">
        <p className={hint}>
          仅用于快速导出 8 页精简概要提纲（非百页正式答辩演示稿）；当前默认聚焦完整设计文本 (.docx)，需要时再展开使用。
        </p>
        <div className={row}>
          <button
            type="button"
            data-testid="l5c-export-pptx"
            className={primary + " flex-1"}
            disabled={!!busy}
            onClick={() => void handleExportPptx()}
          >
            <Presentation size={13} aria-hidden="true" />
            生成概要提纲 (.pptx)
          </button>
          <button
            type="button"
            data-testid="l5c-preview-pptx"
            className={button}
            disabled={!!busy}
            onClick={() => void handlePreviewPptx()}
          >
            <LayoutGrid size={13} aria-hidden="true" />
            预览 4×2 提纲缩略图
          </button>
        </div>
        {pptxStatus && (
          <p className="text-[10.5px] text-[var(--status-ok,#248a3d)]" role="status">
            {pptxStatus}
          </p>
        )}
        {previewSummary && (
          <div className={card}>
            <p className="text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)]">{previewSummary.caption}</p>
            {previewSummary.hasSafeImage && previewSummary.imageUrl ? (
              <img
                data-testid="l5c-pptx-preview-img"
                src={previewSummary.imageUrl}
                alt="8 页概要提纲 4×2 版式缩略图"
                className="w-full rounded-[var(--radius-control,7px)] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] object-contain"
              />
            ) : (
              <p className={hint}>当前响应未包含可安全渲染的 PNG 缩略图数据。</p>
            )}
            {previewSummary.slides.length > 0 && (
              <div className="grid grid-cols-2 gap-1">
                {previewSummary.slides.slice(0, 8).map((sl) => (
                  <div key={sl.index} className={statTile}>
                    <div className="truncate text-[10px] font-semibold text-[var(--label-primary,#1d1d1f)]">
                      {sl.index}. {sl.title}
                    </div>
                    <div className="truncate text-[9.5px] text-[var(--label-secondary,#6e6e73)]">{sl.layoutLabel}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        </div>
      </details>

      {/* ④ 可选扩展：双轨汇报视频 (.mp4)，默认收起 */}
      <details data-testid="l5c-video-optional-section" className={section + " group"}>
        <summary
          data-testid="l5c-video-optional-toggle"
          className="flex cursor-pointer list-none items-center justify-between gap-2 select-none [&::-webkit-details-marker]:hidden"
        >
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-secondary,#6e6e73)] group-open:text-[var(--label-primary,#1d1d1f)]">
            <ChevronRight
              size={13}
              aria-hidden="true"
              className="text-[var(--label-tertiary,#86868b)] transition-transform duration-150 group-open:rotate-90"
            />
            <Video
              size={13}
              aria-hidden="true"
              className="text-[var(--label-secondary,#6e6e73)] group-open:text-[var(--accent,#0071e3)]"
            />
            4. 可选扩展：双轨汇报视频 (.mp4)
          </span>
          <span className="rounded-full bg-[var(--surface-secondary,#efeff4)] px-2 py-0.5 text-[10px] font-medium text-[var(--label-secondary,#6e6e73)]">
            按需展开
          </span>
        </summary>
        <div className="mt-2 flex flex-col gap-2">
          <p className={hint}>
            当前默认聚焦完整设计文本 (.docx)；如需合成漫游汇报视频，展开后可按需使用。
          </p>

        {/* Track 1: Zero-cost deterministic flythrough */}
        <div className={card}>
          <div className="flex items-center justify-between gap-1">
            <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">轨道一：本地零成本方案漫游 (¥0)</span>
            <span className="rounded-full bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-0.5 text-[10px] font-semibold text-[var(--status-ok,#248a3d)]">
              免费 · 离线
            </span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <label className="flex flex-col gap-0.5">
              <span className={hint}>时长（秒）</span>
              <input
                type="number"
                min={3}
                max={20}
                aria-label="本地漫游视频时长（秒）"
                className={input}
                value={localDurationSec}
                onChange={(e) => setLocalDurationSec(e.currentTarget.value)}
              />
            </label>
            <label className="flex flex-col gap-0.5">
              <span className={hint}>日照扫描基准日</span>
              <select
                aria-label="日照扫描基准日"
                className={input}
                value={localSolarDay}
                onChange={(e) => setLocalSolarDay(e.currentTarget.value as StandardSolarDay)}
              >
                <option value="dahan">大寒日 (GB 50180)</option>
                <option value="dongzhi">冬至日</option>
              </select>
            </label>
          </div>
          <button
            type="button"
            data-testid="l5c-export-local-mp4"
            className={primary}
            disabled={!!busy}
            onClick={() => void handleExportLocalMp4()}
          >
            <Film size={13} aria-hidden="true" />
            合成零成本方案漫游视频 (.mp4)
          </button>
          {localVideoStatus && (
            <p className="text-[10.5px] text-[var(--status-ok,#248a3d)]" role="status">
              {localVideoStatus}
            </p>
          )}
        </div>

        {/* Track 2: Paid-media approval-gated AI video */}
        <div className={card}>
          <div className="flex items-center justify-between gap-1">
            <span className="inline-flex items-center gap-1 font-semibold text-[var(--label-primary,#1d1d1f)]">
              <ShieldAlert size={12} aria-hidden="true" className="text-[var(--status-warn,#b25000)]" />
              轨道二：AI 概念漫游视频（需费用确认）
            </span>
            <span className="rounded-full bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-0.5 text-[10px] font-semibold text-[var(--status-warn,#b25000)]">
              按量计费
            </span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <label className="flex flex-col gap-0.5">
              <span className={hint}>分辨率</span>
              <select
                aria-label="AI 视频分辨率"
                data-testid="l5c-ai-video-resolution"
                className={input}
                value={aiResolution}
                onChange={(e) => {
                  setAiResolution(e.currentTarget.value as AiVideoResolution);
                  setAiEstimate(null);
                  setConfirmPaidMedia(false);
                }}
              >
                <option value="360p">360p</option>
                <option value="720p">720p</option>
                <option value="1080p">1080p</option>
                <option value="4k">4k</option>
              </select>
            </label>
            <label className="flex flex-col gap-0.5">
              <span className={hint}>时长（秒）</span>
              <input
                type="number"
                min={3}
                max={15}
                aria-label="AI 视频时长（秒）"
                data-testid="l5c-ai-video-duration"
                className={input}
                value={aiDurationSec}
                onChange={(e) => {
                  setAiDurationSec(e.currentTarget.value);
                  setAiEstimate(null);
                  setConfirmPaidMedia(false);
                }}
              />
            </label>
          </div>
          <label className="flex flex-col gap-0.5">
            <span className={hint}>镜头提示词</span>
            <textarea
              aria-label="AI 漫游镜头提示词"
              data-testid="l5c-ai-video-prompt"
              className={input}
              rows={2}
              value={aiPrompt}
              onChange={(e) => setAiPrompt(e.currentTarget.value)}
            />
          </label>
          <button
            type="button"
            data-testid="l5c-estimate-ai-video"
            className={button + " w-full"}
            disabled={!!busy}
            onClick={() => void handleEstimateAiVideo()}
          >
            <Calculator size={13} aria-hidden="true" />
            测算 AI 漫游视频费用
          </button>
          {costSummary && (
            <div data-testid="l5c-ai-video-quote" className={insetCard}>
              <div className="font-semibold text-[var(--label-primary,#1d1d1f)]">{costSummary.headline}</div>
              <p className={hint}>
                模型：{costSummary.modelLabel} · 汇率：{costSummary.fxLabel} · 仅作事前透明估算，确认后才会扣费。
              </p>
            </div>
          )}
          <div className={insetCard}>
            <label className="flex items-start gap-1.5 text-[10.5px]">
              <input
                type="checkbox"
                data-testid="l5c-confirm-paid-video"
                className="mt-0.5 accent-[var(--accent,#0071e3)]"
                checked={confirmPaidMedia}
                onChange={(e) => setConfirmPaidMedia(e.currentTarget.checked)}
              />
              <span>我已知悉上述人民币费用报价，确认发起付费 AI 漫游视频生成（confirm_paid_media）</span>
            </label>
            <label className="flex items-start gap-1.5 text-[10.5px]">
              <input
                type="checkbox"
                data-testid="l5c-ai-video-allow-remote"
                className="mt-0.5 accent-[var(--accent,#0071e3)]"
                checked={aiAllowRemote}
                onChange={(e) => setAiAllowRemote(e.currentTarget.checked)}
              />
              <span>授权将脱敏后的提示词与关键帧发送至云端视频服务</span>
            </label>
            <label className="flex items-start gap-1.5 text-[10.5px]">
              <input
                type="checkbox"
                data-testid="l5c-ai-video-public-confirmed"
                className="mt-0.5 accent-[var(--accent,#0071e3)]"
                checked={aiPublicConfirmed}
                onChange={(e) => setAiPublicConfirmed(e.currentTarget.checked)}
              />
              <span>已确认不包含涉密或未公开数据</span>
            </label>
          </div>
          <button
            type="button"
            data-testid="l5c-generate-ai-video"
            className={primary}
            disabled={!canRunPaidAiVideo}
            onClick={() => void handleGenerateAiVideo()}
          >
            <Video size={13} aria-hidden="true" />
            发起 AI 漫游视频生成
          </button>
          {aiVideoResult && (
            <p className={hint} role="status">
              状态：{aiVideoResult.status}
              {aiVideoResult.reason_code ? ` · ${aiVideoResult.reason_code}` : ""}
              {aiVideoResult.filename ? ` · ${aiVideoResult.filename}` : ""}
            </p>
          )}
        </div>
        </div>
      </details>
    </div>
  );
}
