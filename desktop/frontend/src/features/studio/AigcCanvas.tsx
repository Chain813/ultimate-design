import { useEffect, useMemo, useRef } from "react";
import { createPortal } from "react-dom";
import {
  ArrowLeftRight,
  ArrowUp,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  FolderOpen,
  ImagePlus,
  KeyRound,
  Loader2,
  Map as MapIcon,
  RefreshCw,
  Sparkles,
  Upload,
  Wallet,
  Wand2,
  X,
  ZoomIn,
} from "lucide-react";
import { AppleButton, StatusDot } from "../../components/ui";
import { openInExplorer } from "../../services/apiClient";
import {
  ASPECT_RATIO_CHOICES,
  GEMINI_MODEL_CHOICES,
  type useVisualStudio,
} from "./useVisualStudio";

const STUDENT_STARTER_PROMPTS: ReadonlyArray<{
  tag: string;
  title: string;
  prompt: string;
}> = [
  {
    tag: "历史微更新",
    title: "红砖历史街区人视街景",
    prompt:
      "保留原有红砖山墙与灰瓦坡屋顶，首层植入通透木构玻璃书店与咖啡外摆，雨后黄昏暖光洒在石板路上，真实建筑摄影人视质感",
  },
  {
    tag: "滨水生态",
    title: "海绵绿轴与亲水木栈道",
    prompt:
      "沿城市河道打造下沉式雨水花园与原木亲水栈道，两岸栽植成排银杏与芦苇湿地，清晨柔和阳光，45度半鸟瞰建筑表现图",
  },
  {
    tag: "工业活化",
    title: "老厂房桁架文创广场",
    prompt:
      "保留大跨度红砖锯齿形老厂房与外露钢桁架，屋顶增设通透采光天窗，前广场改造为青年文创市集与树荫草坪，晴朗自然光",
  },
  {
    tag: "寒地全季",
    title: "冬季暖阳步行商业街",
    prompt:
      "北方冬日低角度暖阳下的慢行商业街，暖色花岗岩铺装搭配双层玻璃阳光连廊，常绿松柏点缀，首层温暖橱窗灯光",
  },
];

type Props = ReturnType<typeof useVisualStudio>;

export function AigcCanvas({
  aigcFeedback,
  aigcFeedbackTone,
  aigcPrompt,
  aspectRatio,
  copiedLightboxPrompt,
  currentLightboxIndex,
  activeBaseScopeLabel,
  activeControlModeLabel,
  setPlanPickerOpen,
  canGenerateWhite,
  depthPreviewLoading,
  depthPreviewUrl,
  dragDepthRef,
  estimatedUnitCostLabel,
  focusStage15Prompt,
  generationMode,
  handleApplyToBeforeAfter,
  handleCopyPromptText,
  handleDispatchControlNetRender,
  handleGenerateDepthPreview,
  handlePolishPrompt,
  handleRemoveRefAt,
  handleStage15Paste,
  handleStartRefine,
  handleUploadReferencePhoto,
  imageSize,
  insufficientBalanceAlert,
  isDragOverRef,
  lightboxDialogRef,
  lightboxItem,
  liveRenderStepMessage,
  maxExtraRefs,
  navigableGallery,
  navigateToStage,
  openUrbanDrawRecharge,
  photoInputRef,
  polishingPrompt,
  promptRevision,
  promptTextareaRef,
  providerStatus,
  refineSource,
  renderElapsedSec,
  renderGallery,
  renderingAigc,
  selectedGeminiModel,
  setAigcFeedback,
  setAigcFeedbackTone,
  setAigcPrompt,
  setAspectRatio,
  setGenerationMode,
  setImageSize,
  setInsufficientBalanceAlert,
  setIsDragOverRef,
  setLightboxItem,
  setRefineSource,
  setSelectedGeminiModel,
  setSettingsOpen,
  setStrictReference,
  setUploadedRefs,
  targetPlot,
  uploadReferenceFiles,
  uploadedRefs,
  uploadingRef,
  visibleUploadedRefs,
}: Props) {
  const threadEndRef = useRef<HTMLDivElement>(null);

  // Chronological order for natural web-chat conversation flow (newest at bottom)
  const chatTurns = useMemo(() => [...renderGallery].reverse(), [renderGallery]);

  useEffect(() => {
    threadEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [chatTurns.length, renderingAigc]);

  const isCloudLive =
    providerStatus.effectiveProvider === "gemini" ||
    providerStatus.effectiveProvider === "sd_webui";

  const missingWhite = !refineSource && generationMode === "gis_guided" && !canGenerateWhite;
  const canSend =
    Boolean(aigcPrompt.trim()) && !renderingAigc && !uploadingRef && !missingWhite;

  const handleModeSwitch = (nextMode: "gis_guided" | "photo_guided" | "text_only") => {
    setGenerationMode(nextMode);
    setStrictReference(nextMode === "gis_guided");
    if (nextMode === "gis_guided" && uploadedRefs.length > 3) {
      setUploadedRefs((prev) => prev.slice(0, 3));
      setAigcFeedbackTone("info");
      setAigcFeedback("「白模约束」模式已占 1 个底图槽位，附加参考图已保留前 3 张。");
    }
  };

  return (
    <div
      data-testid="aigc-chat-studio"
      onPaste={handleStage15Paste}
      onDragEnter={(e) => {
        e.preventDefault();
        e.stopPropagation();
        dragDepthRef.current += 1;
        setIsDragOverRef(true);
      }}
      onDragOver={(e) => {
        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
        if (!isDragOverRef) setIsDragOverRef(true);
      }}
      onDragLeave={(e) => {
        e.preventDefault();
        e.stopPropagation();
        dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
        if (dragDepthRef.current === 0) setIsDragOverRef(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        e.stopPropagation();
        dragDepthRef.current = 0;
        setIsDragOverRef(false);
        const droppedFiles = Array.from(e.dataTransfer?.files || []);
        if (droppedFiles.length > 0) {
          void uploadReferenceFiles(droppedFiles, "drop");
        }
      }}
      className="relative flex h-full flex-col overflow-hidden bg-[#F7F8FA]"
    >
      {/* Hidden multi-file reference uploader */}
      <input
        ref={photoInputRef}
        type="file"
        multiple
        accept="image/png,image/jpeg,image/webp"
        onChange={handleUploadReferencePhoto}
        className="hidden"
      />

      {/* Full-canvas Drag-and-Drop Overlay */}
      {isDragOverRef && (
        <div className="pointer-events-none absolute inset-3 z-30 flex flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-[var(--accent)] bg-white/94 p-6 text-center backdrop-blur-sm">
          <div className="grid size-12 place-items-center rounded-2xl bg-[var(--accent-tint)] text-[var(--accent)]">
            <Upload size={22} />
          </div>
          <div className="text-[14px] font-semibold text-[var(--label-primary)]">
            松开以添加参考图
          </div>
          <div className="text-[12px] text-[var(--label-secondary)]">
            支持 PNG、JPG、WebP，单次最多 {refineSource ? 3 : generationMode === "gis_guided" ? 3 : 4} 张。
          </div>
        </div>
      )}

      {/* Top Slim Studio Header Bar */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] bg-[var(--surface-primary)] px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <StatusDot tone={isCloudLive ? "ok" : "busy"} />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-[13.5px] font-semibold text-[var(--label-primary)]">
                AI 效果图工坊
              </h2>
              <span className="apple-badge-neutral hidden md:inline-block">
                {targetPlot.name}
              </span>
            </div>
            <div className="truncate text-[11px] text-[var(--label-secondary)]">
              {providerStatus.effectiveLabel}
            </div>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <AppleButton
            variant={providerStatus.geminiConfigured ? "secondary" : "tinted"}
            size="sm"
            data-testid="open-aigc-settings-btn"
            onClick={() => setSettingsOpen(true)}
          >
            <KeyRound size={13} />
            <span>
              {providerStatus.geminiConfigured ? "生图 API 设置" : "配置 API 密钥"}
            </span>
          </AppleButton>
          <AppleButton
            variant="secondary"
            size="sm"
            onClick={() => navigateToStage("10")}
          >
            <ArrowLeftRight size={13} className="text-[var(--accent)]" />
            <span>卷帘对比</span>
          </AppleButton>
        </div>
      </header>

      {/* Insufficient Balance (402) Action Banner — preserves prompt/refs/settings, manual retry ONLY */}
      {insufficientBalanceAlert && (
        <div className="shrink-0 px-4 pt-2.5">
          <div
            data-testid="aigc-insufficient-balance-banner"
            role="alert"
            className="mx-auto flex max-w-[840px] flex-wrap items-center justify-between gap-3 rounded-[12px] border px-3.5 py-2.5 text-[12px]"
            style={
              insufficientBalanceAlert.recharged
                ? {
                    background: "var(--status-ok-tint)",
                    borderColor: "rgba(36, 138, 61, 0.24)",
                    color: "var(--status-ok)",
                  }
                : {
                    background: "var(--status-warn-tint)",
                    borderColor: "rgba(178, 80, 0, 0.24)",
                    color: "var(--status-warn)",
                  }
            }
          >
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="font-semibold">
                {insufficientBalanceAlert.recharged
                  ? "余额已到账，您的提示词、参考图与参数均已保留"
                  : insufficientBalanceAlert.message}
              </div>
              <div className="text-[11.5px] opacity-90 ud-tabular">
                {insufficientBalanceAlert.recharged
                  ? "为避免重复扣费，系统不会自动重发任务，请手动点击重新生成。"
                  : [
                      insufficientBalanceAlert.requiredYuan
                        ? `本次预冻结需 ¥${insufficientBalanceAlert.requiredYuan}`
                        : null,
                      insufficientBalanceAlert.balanceYuan
                        ? `当前余额 ¥${insufficientBalanceAlert.balanceYuan}`
                        : null,
                      "提示词、参考图与参数已完整保留",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {insufficientBalanceAlert.recharged ? (
                <AppleButton
                  variant="prominent"
                  size="sm"
                  data-testid="aigc-manual-retry-after-recharge-btn"
                  disabled={renderingAigc || missingWhite}
                  onClick={() => {
                    setInsufficientBalanceAlert(null);
                    void handleDispatchControlNetRender();
                  }}
                >
                  <Sparkles size={13} />
                  <span>余额已到账，点击重新生成</span>
                </AppleButton>
              ) : (
                <AppleButton
                  variant="prominent"
                  size="sm"
                  data-testid="aigc-open-recharge-btn"
                  onClick={() => {
                    const suggested = insufficientBalanceAlert.requiredYuan
                      ? Number(insufficientBalanceAlert.requiredYuan)
                      : null;
                    openUrbanDrawRecharge(suggested);
                  }}
                >
                  <Wallet size={13} />
                  <span>去充值</span>
                </AppleButton>
              )}
              <button
                type="button"
                onClick={() => setInsufficientBalanceAlert(null)}
                className="text-[11px] opacity-80 hover:opacity-100"
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Optional Status Feedback Banner */}
      {aigcFeedback && (
        <div className="shrink-0 px-4 pt-2.5">
          <div
            data-testid="aigc-feedback-banner"
            role={aigcFeedbackTone === "error" ? "alert" : "status"}
            className="mx-auto flex max-w-[840px] items-center justify-between gap-3 rounded-[10px] border px-3.5 py-2 text-[12px] font-medium"
            style={
              aigcFeedbackTone === "error"
                ? {
                    background: "var(--status-err-tint)",
                    borderColor: "rgba(215, 0, 21, 0.22)",
                    color: "var(--status-err)",
                  }
                : aigcFeedbackTone === "success"
                  ? {
                      background: "var(--status-ok-tint)",
                      borderColor: "rgba(36, 138, 61, 0.22)",
                      color: "var(--status-ok)",
                    }
                  : {
                      background: "var(--accent-tint)",
                      borderColor: "rgba(0, 113, 227, 0.2)",
                      color: "var(--accent)",
                    }
            }
          >
            <span className="min-w-0 flex-1">{aigcFeedback}</span>
            <div className="flex shrink-0 items-center gap-2.5">
              {aigcFeedback.includes("卷帘") && aigcFeedbackTone !== "error" && (
                <button
                  type="button"
                  onClick={() => navigateToStage("10")}
                  className="font-semibold text-[var(--accent)] hover:underline"
                >
                  查看对比
                </button>
              )}
              <button
                type="button"
                onClick={() => setAigcFeedback(null)}
                className="text-[11px] opacity-80 hover:opacity-100"
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main Scrollable Web-Chat Thread */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
        <div className="mx-auto max-w-[840px] space-y-6">
          {/* Empty Welcome & Starter Prompts */}
          {chatTurns.length === 0 && !renderingAigc && (
            <div className="space-y-6 py-4">
              <div className="text-center">
                <div className="mx-auto grid size-12 place-items-center rounded-2xl bg-[#0071E3]/10 text-[#0071E3]">
                  <Sparkles size={22} />
                </div>
                <h3 className="mt-3 text-[20px] font-semibold tracking-[-0.02em] text-[var(--label-primary)]">
                  描述你想看到的城市场景
                </h3>
                <p className="mx-auto mt-1.5 max-w-[500px] text-[13px] leading-[1.6] text-[var(--label-secondary)]">
                  直接输入画面描述，或拖入 / <kbd className="rounded border border-[var(--separator-opaque)] bg-white px-1 py-0.5 font-mono text-[11px]">Ctrl+V</kbd> 粘贴白模与现状图。出图后点击「继续修改」即可多轮微调。
                </p>
              </div>

              {!providerStatus.geminiConfigured && providerStatus.effectiveProvider !== "sd_webui" && (
                <div className="apple-surface-group flex flex-wrap items-center justify-between gap-3 p-3.5">
                  <div className="min-w-[200px] flex-1 text-[12.5px] leading-[1.55] text-[var(--label-secondary)]">
                    尚未连接生图服务。一键登录{" "}
                    <span className="font-medium text-[var(--label-primary)]">
                      UrbanDraw (draw.239020.xyz)
                    </span>{" "}
                    或配置个人 Gemini 密钥 / 本地 SD WebUI 后，即可开始生成写实建筑效果图。
                  </div>
                  <AppleButton
                    variant="tinted"
                    size="sm"
                    onClick={() => setSettingsOpen(true)}
                  >
                    <KeyRound size={13} />
                    <span>前往设置</span>
                  </AppleButton>
                </div>
              )}

              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {STUDENT_STARTER_PROMPTS.map((starter) => (
                  <button
                    key={starter.title}
                    type="button"
                    onClick={() => {
                      promptRevision.current += 1;
                      setRefineSource(null);
                      setAigcPrompt(starter.prompt);
                      focusStage15Prompt();
                    }}
                    className="group rounded-2xl border border-black/[0.08] bg-white p-3.5 text-left transition-all hover:-translate-y-0.5 hover:border-[#0071E3]/40 hover:shadow-[0_6px_20px_rgba(15,23,42,0.06)]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-semibold text-[#1D1D1F] group-hover:text-[#0071E3]">
                        {starter.title}
                      </span>
                      <span className="rounded-full bg-[#F5F7FA] px-2 py-0.5 text-[10.5px] font-medium text-[#6E6E73]">
                        {starter.tag}
                      </span>
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-[12px] leading-[1.55] text-[#5C5C60]">
                      {starter.prompt}
                    </p>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Chat Conversation History */}
          {chatTurns.map((item) => (
            <div key={item.id} className="space-y-3">
              {/* User Prompt Bubble (Right-aligned) */}
              <div className="flex justify-end">
                <div className="max-w-[82%] rounded-[20px] rounded-br-md bg-[#0071E3] px-4 py-2.5 text-white shadow-[0_4px_14px_rgba(0,113,227,0.20)]">
                  <p className="whitespace-pre-wrap text-[13px] leading-[1.6]">
                    {item.prompt || item.title}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center justify-end gap-1.5 text-[10.5px] text-white/80">
                    <span>{item.controlMode}</span>
                    {item.aspectRatio && (
                      <>
                        <span>·</span>
                        <span className="ud-tabular">{item.aspectRatio}</span>
                      </>
                    )}
                    {item.imageSize && (
                      <>
                        <span>·</span>
                        <span className="ud-tabular">{item.imageSize}</span>
                      </>
                    )}
                  </div>
                </div>
              </div>

              {/* AI Image Result Bubble (Left-aligned) */}
              <div className="flex items-start gap-2.5">
                <div className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-white text-[#0071E3] shadow-2xs ring-1 ring-black/[0.08]">
                  <Sparkles size={15} />
                </div>
                <div className="min-w-0 max-w-[680px] flex-1 overflow-hidden rounded-[20px] rounded-tl-md border border-black/[0.08] bg-white shadow-[0_4px_18px_rgba(15,23,42,0.05)]">
                  {item.imageUrl ? (
                    <button
                      type="button"
                      onClick={() => setLightboxItem(item)}
                      aria-label={`放大查看效果图：${item.title}`}
                      className="group relative block w-full cursor-zoom-in overflow-hidden bg-[#EFF1F5]"
                    >
                      <img
                        src={item.imageUrl}
                        alt={item.title}
                        className="max-h-[420px] w-full object-contain transition-transform duration-300 group-hover:scale-[1.01]"
                      />
                      <span className="absolute right-3 top-3 inline-flex items-center gap-1 rounded-full bg-black/65 px-2.5 py-1 text-[11px] font-medium text-white opacity-0 backdrop-blur-xs transition-opacity group-hover:opacity-100">
                        <ZoomIn size={12} />
                        <span>点击大图查看</span>
                      </span>
                    </button>
                  ) : (
                    <div className="grid aspect-video place-items-center bg-[#F5F7FA] p-6 text-[12.5px] text-[#6E6E73]">
                      该条记录未包含可预览的图像文件
                    </div>
                  )}

                  {/* Image Action Footer */}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-black/[0.06] px-3.5 py-2.5">
                    <div className="flex items-center gap-2 text-[11.5px] text-[#6E6E73]">
                      <span className="rounded-full bg-[#F5F7FA] px-2 py-0.5 font-medium text-[#1D1D1F]">
                        {item.engineLabel || "空间生图引擎"}
                      </span>
                      <span className="ud-tabular">{item.createdAt}</span>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
                      {item.imageUrl && item.outputPath && (
                        <button
                          type="button"
                          onClick={() => handleStartRefine(item)}
                          className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-tint)] px-3 py-1 font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent)]/16"
                        >
                          <Sparkles size={12} />
                          <span>继续修改</span>
                        </button>
                      )}
                      {item.imageUrl && (
                        <button
                          type="button"
                          onClick={() => handleApplyToBeforeAfter(item)}
                          className="inline-flex items-center gap-1 rounded-full border border-[var(--separator-opaque)] bg-white px-2.5 py-1 font-medium text-[var(--label-primary)] transition-colors hover:bg-[var(--surface-secondary)]"
                        >
                          <ArrowLeftRight size={12} />
                          <span>设为对比</span>
                        </button>
                      )}
                      {item.prompt && (
                        <button
                          type="button"
                          onClick={() => {
                            setRefineSource(null);
                            setAigcPrompt(item.prompt);
                            focusStage15Prompt();
                          }}
                          className="inline-flex items-center gap-1 rounded-full border border-[var(--separator-opaque)] bg-white px-2.5 py-1 font-medium text-[var(--label-primary)] transition-colors hover:bg-[var(--surface-secondary)]"
                        >
                          <Copy size={12} />
                          <span>复用描述</span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => openInExplorer(item.outputPath || "output/aigc")}
                        title="在文件夹中打开原图"
                        className="inline-flex items-center gap-1 rounded-full border border-[var(--separator-opaque)] bg-white px-2.5 py-1 font-medium text-[var(--label-secondary)] transition-colors hover:bg-[var(--surface-secondary)]"
                      >
                        <FolderOpen size={12} />
                        <span>目录</span>
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          ))}

          {/* Live Rendering Bubble at Bottom of Thread */}
          {renderingAigc && (
            <div className="space-y-3">
              <div className="flex justify-end">
                <div className="max-w-[82%] rounded-[20px] rounded-br-md bg-[#0071E3]/90 px-4 py-2.5 text-white">
                  <p className="whitespace-pre-wrap text-[13px] leading-[1.6]">
                    {aigcPrompt.trim()}
                  </p>
                </div>
              </div>
              <div className="flex items-start gap-2.5">
                <div className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-[#0071E3]/10 text-[#0071E3]">
                  <Loader2 size={15} className="animate-spin" />
                </div>
                <div className="w-full max-w-[560px] overflow-hidden rounded-[18px] rounded-tl-md border border-[var(--separator)] bg-white p-4">
                  <div className="ud-shimmer flex aspect-video w-full flex-col items-center justify-center gap-2 rounded-[12px] bg-[var(--surface-secondary)] p-4 text-center">
                    <Sparkles size={20} className="text-[var(--accent)]" />
                    <div className="text-[13px] font-medium text-[var(--label-primary)]">
                      {liveRenderStepMessage}
                    </div>
                    <div className="flex items-center gap-2 text-[11.5px] text-[var(--label-secondary)] ud-tabular">
                      <span>{aspectRatio} · {imageSize}</span>
                      <span>·</span>
                      <span className="font-mono font-semibold text-[var(--accent)]">
                        {renderElapsedSec.toFixed(1)}s
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

          <div ref={threadEndRef} />
        </div>
      </div>

      {/* Sticky Bottom Web-Chat Composer Box */}
      <div className="shrink-0 border-t border-black/[0.06] bg-white/92 px-3 pb-3 pt-2.5 backdrop-blur-md sm:px-6">
        <div className="mx-auto max-w-[840px] rounded-[22px] border border-black/[0.12] bg-white p-2.5 shadow-[0_6px_26px_rgba(15,23,42,0.07)] transition-all focus-within:border-[#0071E3] focus-within:ring-3 focus-within:ring-[#0071E3]/10">
          {/* Active Attachments & Refine Strip */}
          {(refineSource || visibleUploadedRefs.length > 0 || generationMode === "gis_guided") && (
            <div className="mb-2 flex flex-wrap items-center gap-2 border-b border-black/[0.06] px-1 pb-2">
              {refineSource && (
                <div className="inline-flex items-center gap-2 rounded-xl border border-[#0071E3]/25 bg-[#0071E3]/[0.07] py-1 pl-1.5 pr-2">
                  <img
                    src={refineSource.imageUrl}
                    alt={refineSource.title}
                    className="size-7 rounded-lg object-cover"
                  />
                  <span className="text-[11.5px] font-semibold text-[#0071E3]">
                    基于此图继续改（只写想改动处）
                  </span>
                  <button
                    type="button"
                    aria-label="退出继续修改模式"
                    onClick={() => setRefineSource(null)}
                    className="grid size-5 place-items-center rounded-full text-[#515154] hover:bg-black/10"
                  >
                    <X size={12} />
                  </button>
                </div>
              )}

              {!refineSource && generationMode === "gis_guided" && (
                <div className="inline-flex items-center gap-1.5 rounded-xl border border-black/[0.08] bg-[#F5F7FA] px-2.5 py-1 text-[11.5px] font-medium text-[#1D1D1F]">
                  {depthPreviewUrl ? (
                    <img
                      src={depthPreviewUrl}
                      alt="地块白模"
                      className="size-5 rounded object-contain"
                    />
                  ) : (
                    <MapIcon size={13} className="text-[#0071E3]" />
                  )}
                  <button
                    type="button"
                    title="查看平面并重新选区"
                    onClick={() => setPlanPickerOpen(true)}
                    className="hover:text-[#0071E3]"
                  >
                    附带{activeControlModeLabel} ({activeBaseScopeLabel})
                  </button>
                  <button
                    type="button"
                    title="刷新白模底图"
                    disabled={depthPreviewLoading}
                    onClick={() => void handleGenerateDepthPreview()}
                    className="grid size-5 place-items-center rounded-full text-[#515154] hover:bg-black/[0.08]"
                  >
                    <RefreshCw size={11} className={depthPreviewLoading ? "animate-spin" : ""} />
                  </button>
                  <button
                    type="button"
                    title="不使用白模（切换为纯文字生图）"
                    onClick={() => handleModeSwitch("text_only")}
                    className="grid size-5 place-items-center rounded-full text-[#515154] hover:bg-black/[0.08]"
                  >
                    <X size={11} />
                  </button>
                </div>
              )}

              {visibleUploadedRefs.map((refItem, idx) => (
                <div
                  key={`${refItem.path}-${idx}`}
                  className="group relative inline-flex items-center gap-1.5 rounded-xl border border-black/[0.09] bg-[#F5F7FA] py-1 pl-1 pr-2"
                >
                  <img
                    src={refItem.url}
                    alt={refItem.name}
                    className="size-7 rounded-lg object-cover"
                  />
                  <span className="max-w-[96px] truncate text-[11px] font-medium text-[#1D1D1F]">
                    参考图 {idx + 1}
                  </span>
                  <button
                    type="button"
                    aria-label={`移除参考图 ${idx + 1}`}
                    onClick={() => handleRemoveRefAt(idx)}
                    className="grid size-4 place-items-center rounded-full bg-black/10 text-[#1D1D1F] hover:bg-black/20"
                  >
                    <X size={10} />
                  </button>
                </div>
              ))}
            </div>
          )}

          {/* Chat Textarea */}
          <textarea
            ref={promptTextareaRef}
            data-testid="aigc-custom-prompt"
            rows={2}
            value={aigcPrompt}
            onChange={(e) => {
              promptRevision.current += 1;
              setAigcPrompt(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (canSend) {
                  void handleDispatchControlNetRender();
                } else if (uploadingRef) {
                  setAigcFeedbackTone("info");
                  setAigcFeedback("参考图正在上传中，请稍候完成后再发送。");
                }
              }
            }}
            placeholder={
              refineSource
                ? "直接说想怎么改这张图… 例如：把前景路树换成金黄银杏，天空改为雨后黄昏暖光（Enter 发送，Shift+Enter 换行）"
                : "描述想生成的建筑或街区画面… 支持拖入或 Ctrl+V 粘贴参考图（Enter 发送，Shift+Enter 换行）"
            }
            className="max-h-[150px] min-h-[52px] w-full resize-none bg-transparent px-2 py-1 text-[13.5px] leading-[1.6] text-[#1D1D1F] placeholder:text-[#86868B] focus:outline-none"
          />

          {/* Compact Composer Controls Row */}
          <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 px-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                data-testid="aigc-attach-ref-btn"
                disabled={uploadingRef || (generationMode !== "text_only" && visibleUploadedRefs.length >= maxExtraRefs)}
                onClick={() => {
                  if (generationMode === "text_only") {
                    handleModeSwitch("photo_guided");
                  }
                  photoInputRef.current?.click();
                }}
                title="上传 1~4 张参考图（也可直接拖拽或 Ctrl+V 粘贴）"
                className="inline-flex h-7 items-center gap-1 rounded-full border border-black/[0.09] bg-[#F5F7FA] px-2.5 text-[11.5px] font-medium text-[#1D1D1F] transition-colors hover:bg-black/[0.07] disabled:opacity-50"
              >
                {uploadingRef ? (
                  <Loader2 size={13} className="animate-spin text-[#0071E3]" />
                ) : (
                  <ImagePlus size={13} className="text-[#0071E3]" />
                )}
                <span>传图</span>
              </button>

              <select
                aria-label="底图约束模式"
                data-testid="aigc-mode-select"
                value={generationMode}
                onChange={(e) =>
                  handleModeSwitch(e.target.value as "gis_guided" | "photo_guided" | "text_only")
                }
                className="h-7 rounded-full border border-black/[0.09] bg-[#F5F7FA] px-2.5 text-[11.5px] font-medium text-[#1D1D1F] hover:bg-black/[0.06]"
              >
                <option value="gis_guided">地块白模</option>
                <option value="photo_guided">参考图</option>
                <option value="text_only">纯文字</option>
              </select>

              <select
                aria-label="生图模型档位"
                value={selectedGeminiModel}
                onChange={(e) => setSelectedGeminiModel(e.target.value)}
                className="h-7 rounded-full border border-black/[0.09] bg-[#F5F7FA] px-2.5 text-[11.5px] font-medium text-[#1D1D1F] hover:bg-black/[0.06]"
              >
                {GEMINI_MODEL_CHOICES.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.title}
                  </option>
                ))}
              </select>

              <select
                aria-label="画幅比例"
                value={aspectRatio}
                onChange={(e) =>
                  setAspectRatio(e.target.value as "16:9" | "4:3" | "1:1" | "3:4" | "9:16")
                }
                className="h-7 rounded-full border border-black/[0.09] bg-[#F5F7FA] px-2 text-[11.5px] font-medium text-[#1D1D1F] ud-tabular hover:bg-black/[0.06]"
              >
                {ASPECT_RATIO_CHOICES.map((r) => (
                  <option key={r.key} value={r.key}>
                    {r.title} {r.sub}
                  </option>
                ))}
              </select>

              <button
                type="button"
                aria-label="切换清晰度"
                disabled={selectedGeminiModel === "gemini-3.1-flash-lite-image"}
                title={
                  selectedGeminiModel === "gemini-3.1-flash-lite-image"
                    ? "Nano Banana 2 Lite 仅支持 1K 分辨率"
                    : "点击在 1K 与 2K 展板超清之间切换"
                }
                onClick={() => {
                  if (selectedGeminiModel === "gemini-3.1-flash-lite-image") return;
                  setImageSize(imageSize === "1K" ? "2K" : "1K");
                }}
                className={`h-7 rounded-full border px-2.5 text-[11.5px] font-semibold ud-tabular transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                  imageSize === "2K" && selectedGeminiModel !== "gemini-3.1-flash-lite-image"
                    ? "border-[#0071E3]/40 bg-[#0071E3]/[0.09] text-[#0071E3]"
                    : "border-black/[0.09] bg-[#F5F7FA] text-[#515154] hover:bg-black/[0.06]"
                }`}
              >
                {selectedGeminiModel === "gemini-3.1-flash-lite-image" ? "1K" : imageSize}
              </button>

              {!refineSource && (
                <button
                  type="button"
                  onClick={handlePolishPrompt}
                  disabled={!aigcPrompt.trim() || polishingPrompt || renderingAigc}
                  title="用大模型将简短描述润色为专业建筑提示词"
                  className="inline-flex h-7 items-center gap-1 rounded-full border border-black/[0.09] bg-white px-2.5 text-[11.5px] font-medium text-[#0071E3] transition-colors hover:bg-[#0071E3]/[0.08] disabled:opacity-45"
                >
                  {polishingPrompt ? (
                    <Loader2 size={12} className="animate-spin" />
                  ) : (
                    <Wand2 size={12} />
                  )}
                  <span>润色</span>
                </button>
              )}
            </div>

            <div className="flex items-center gap-2">
              <span className="hidden text-[11px] text-[#86868B] ud-tabular lg:inline">
                {estimatedUnitCostLabel}
              </span>
              <button
                type="button"
                data-testid="aigc-generate-btn"
                data-primary-action="true"
                disabled={!canSend}
                onClick={() => void handleDispatchControlNetRender()}
                title={missingWhite ? "请先确认含可见建筑的白模底图" : refineSource ? "发送修改指令 (Enter)" : "发送并生成效果图 (Enter)"}
                className="inline-flex h-9 items-center gap-1.5 rounded-full bg-[#0071E3] px-4 text-[12.5px] font-semibold text-white shadow-[0_4px_14px_rgba(0,113,227,0.28)] transition-all hover:bg-[#0077ED] active:scale-[0.98] disabled:bg-black/[0.12] disabled:text-black/35 disabled:shadow-none"
              >
                {renderingAigc ? (
                  <>
                    <Loader2 size={14} className="animate-spin" />
                    <span className="ud-tabular">{renderElapsedSec.toFixed(1)}s</span>
                  </>
                ) : (
                  <>
                    <span>{refineSource ? "应用修改" : "生成"}</span>
                    <ArrowUp size={15} />
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Pro Lightbox Modal (.ud-modal-backdrop + .ud-modal-panel + Keyboard Esc / Left / Right) */}
      {lightboxItem?.imageUrl &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            data-ud-view-modal="true"
            aria-label={lightboxItem.title}
            onClick={() => setLightboxItem(null)}
            className="ud-modal-backdrop fixed inset-0 z-50 flex items-center justify-center bg-black/72 p-4 backdrop-blur-md sm:p-6"
          >
            <div
              ref={lightboxDialogRef}
              tabIndex={-1}
              onClick={(e) => e.stopPropagation()}
              className="ud-modal-panel w-full max-w-5xl overflow-hidden rounded-2xl border border-white/20 bg-white shadow-2xl outline-none"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-black/[0.075] bg-white px-4 py-3">
                <div className="flex min-w-0 items-center gap-2">
                  <div className="truncate text-[13.5px] font-bold text-[#1d1d1f]">
                    {lightboxItem.title}
                  </div>
                  {navigableGallery.length > 1 && currentLightboxIndex >= 0 && (
                    <span className="ud-tabular shrink-0 rounded-full border border-black/[0.06] bg-[#f5f6f8] px-2 py-0.5 text-[11px] font-semibold text-[#515154]">
                      {currentLightboxIndex + 1} / {navigableGallery.length}
                    </span>
                  )}
                  {lightboxItem.aspectRatio && (
                    <span className="ud-tabular hidden shrink-0 rounded-full bg-[#0071e3]/[0.08] px-2 py-0.5 text-[10.5px] font-bold text-[#0071e3] sm:inline-flex">
                      {lightboxItem.aspectRatio}
                      {lightboxItem.imageSize ? ` · ${lightboxItem.imageSize}` : ""}
                    </span>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  {lightboxItem.prompt && (
                    <button
                      type="button"
                      onClick={() => void handleCopyPromptText(lightboxItem.prompt)}
                      className={`ud-btn-press flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[12px] font-semibold transition-colors ${
                        copiedLightboxPrompt
                          ? "border-[#10b981]/30 bg-[#10b981]/14 text-[#047857]"
                          : "border-black/[0.07] bg-[#f5f6f8] text-[#1d1d1f] hover:bg-black/[0.07]"
                      }`}
                    >
                      {copiedLightboxPrompt ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                      <span>{copiedLightboxPrompt ? "已复制提示词" : "复制提示词"}</span>
                    </button>
                  )}
                  {lightboxItem.outputPath && (
                    <button
                      type="button"
                      onClick={() => {
                        const target = lightboxItem;
                        setLightboxItem(null);
                        handleStartRefine(target);
                      }}
                      className="ud-btn-press flex items-center gap-1.5 rounded-xl bg-[#0071e3] px-3 py-1.5 text-[12px] font-semibold text-white shadow-2xs transition-colors hover:bg-[#0077ed]"
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      <span>基于此图继续修改</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setLightboxItem(null)}
                    title="关闭 (Esc)"
                    className="ud-btn-press rounded-xl bg-[#f5f6f8] p-1.5 text-[#515154] transition-colors hover:bg-black/[0.08] hover:text-[#1d1d1f]"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>

              <div className="relative flex max-h-[72vh] min-h-[320px] select-none items-center justify-center bg-[#0f1115]">
                {navigableGallery.length > 1 && (
                  <button
                    type="button"
                    aria-label="上一张效果图"
                    onClick={() => {
                      const prevIdx =
                        (currentLightboxIndex - 1 + navigableGallery.length) %
                        navigableGallery.length;
                      setLightboxItem(navigableGallery[prevIdx]);
                    }}
                    className="ud-btn-press absolute left-3 z-10 flex h-10 w-10 items-center justify-center rounded-full border border-white/20 bg-white/15 text-white backdrop-blur-md transition-colors hover:bg-white/28"
                  >
                    <ChevronLeft className="h-5 w-5" />
                  </button>
                )}

                <img
                  src={lightboxItem.imageUrl}
                  alt={lightboxItem.title}
                  className="max-h-[72vh] max-w-full object-contain"
                />

                {navigableGallery.length > 1 && (
                  <button
                    type="button"
                    aria-label="下一张效果图"
                    onClick={() => {
                      const nextIdx = (currentLightboxIndex + 1) % navigableGallery.length;
                      setLightboxItem(navigableGallery[nextIdx]);
                    }}
                    className="ud-btn-press absolute right-3 z-10 flex h-10 w-10 items-center justify-center rounded-full border border-white/20 bg-white/15 text-white backdrop-blur-md transition-colors hover:bg-white/28"
                  >
                    <ChevronRight className="h-5 w-5" />
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-black/[0.075] bg-[#f7f8fa] px-4 py-2.5">
                <div className="min-w-[240px] flex-1 text-[12px] leading-relaxed text-[#515154]">
                  {lightboxItem.prompt || "自定义空间规划渲染成果"}
                </div>
                <div className="shrink-0 select-none text-[11px] text-[#86868b]">
                  {navigableGallery.length > 1 ? "← / → 切换效果图 · Esc 关闭" : "按 Esc 键关闭"}
                </div>
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
