import { useEffect, useMemo, useState } from "react";
import { BookOpen, Building2, CheckCircle2, FileText, FolderOpen, Loader2, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { apiGet, apiPost, streamSSE } from "../../services/apiClient";
import { bcrToPercent,percentPointValue } from "../../utils/metrics";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";
import { formatBytesTabular,type useGuidelineArtifact } from "./deliveryShared";
import { useActiveStreams } from "../studioFeature";
import { DeliveryInspector } from "./DeliveryInspector";

import { applyGuidelineManuscript,GUIDELINE_CHAPTERS } from "./guidelineDocument";

export function GuidelineEditorView({ active, inspectorTarget, targetPlot, guidelineArtifact, handleOpenDeliverableDir }: {
  active: boolean;
  inspectorTarget?: HTMLElement | null;
  targetPlot: FusedPlot;
  guidelineArtifact: ReturnType<typeof useGuidelineArtifact>;
  handleOpenDeliverableDir: (path: string, downloadUrl?: string) => Promise<void>;
}) {
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const refreshJobs = useStudioStore((store) => store.refreshJobs);
  const { trackStream, releaseStream } = useActiveStreams();
  const {
    chapters, setChapters, fullManuscript, setFullManuscript,
    guidelineDocxPath, setGuidelineDocxPath, guidelineDownloadUrl,
    setGuidelineDownloadUrl, guidelineSizeBytes, setGuidelineSizeBytes,
  } = guidelineArtifact;

  const [activeChapterIdx, setActiveChapterIdx] = useState<number>(0);
  const [guidelineStreaming, setGuidelineStreaming] = useState(false);
  const [guidelineStepLabel, setGuidelineStepLabel] = useState<string>(
    "先生成片区通则，再补充当前地块的刚性管控指标。"
  );
  const [generatingWholeBook, setGeneratingWholeBook] = useState(false);
  const [exportingGuidelineDocx, setExportingGuidelineDocx] = useState(false);
  const [guidelineExportDone, setGuidelineExportDone] = useState(false);

  useEffect(() => {
    let current = true;
    apiGet<any>("/api/v1/delivery/stage12/state")
      .then((res) => {
        if (!current) return;
        if (Array.isArray(res?.chapters) && res.chapters.length > 0) {
          const draftChapters = res.chapters.map((c: any, idx: number) => {
              const fallback = GUIDELINE_CHAPTERS[idx];
              const cleanTitle = String(
                c.title || fallback?.title || "法定导则章节"
              ).replace(/^第[0-9一二三四五六七八九十]+章\s*/, "");
              return {
                id: String(c.id || fallback?.id || idx + 1),
                num: c.num || fallback?.num || `第${idx + 1}章`,
                title: cleanTitle,
                mandatoryTag:
                  c.mandatory_tag ||
                  fallback?.mandatoryTag ||
                  "法定管控条文",
                content: c.content || (activeProjectId === "changchun_default" ? fallback?.content : "") || "",
              };
            });
          setChapters(typeof res.design_guideline === "string"
            ? applyGuidelineManuscript(draftChapters, res.design_guideline)
            : draftChapters);
        }
        if (res?.docx_path) {
          setGuidelineDocxPath(res.docx_path);
        }
      })
      .catch(() => {});
    return () => { current = false; };
  }, [activeProjectId]);

  const handleStreamStage12Guideline = (wholeBook: boolean) => {
    if (guidelineStreaming) return;
    setGuidelineStreaming(true);
    setGeneratingWholeBook(wholeBook);
    setFullManuscript("");
    setGuidelineExportDone(false);
    setGuidelineStepLabel(
      "正在检索国家规范条文，并结合当前地块生成导则…"
    );

    const selectedChapter = chapters[activeChapterIdx] || chapters[0];
    let streamedText = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/delivery/stage12/generate/stream",
        {
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
          chapter_index: wholeBook ? undefined : activeChapterIdx,
          chapter_id: wholeBook ? "all" : selectedChapter?.id || String(activeChapterIdx + 1),
        },
        (ev, eventType) => {
          if (ev?.step_label) {
            setGuidelineStepLabel(String(ev.step_label));
          }
          if (Array.isArray(ev?.chapters) && ev.chapters.length > 0) {
            setChapters(
              ev.chapters.map((c: any, idx: number) => ({
                id: String(c.id || idx + 1),
                num: c.num || GUIDELINE_CHAPTERS[idx]?.num || `第${idx + 1}章`,
                title:
                  String(c.title || GUIDELINE_CHAPTERS[idx]?.title || "").replace(
                    /^第[0-9一二三四五六七八九十]+章\s*/,
                    ""
                  ),
                mandatoryTag:
                  c.mandatory_tag ||
                  GUIDELINE_CHAPTERS[idx]?.mandatoryTag ||
                  "法定管控条文",
                content: c.content || "",
              }))
            );
            return;
          }
          const evKind = String(ev?.type || ev?.event || eventType || "");
          if (evKind === "start") return;
          if (evKind === "done") {
            if (typeof ev?.content === "string" && ev.content.trim()) {
              streamedText = ev.content;
            }
          } else {
            const delta = typeof ev === "string" ? ev : ev?.delta ?? ev?.chunk ?? ev?.text ?? "";
            if (!delta) return;
            streamedText += String(delta);
          }

          const content = streamedText;
          if (wholeBook) {
            setFullManuscript(content);
            if (evKind === "done") {
              const updated = applyGuidelineManuscript(chapters, content);
              setChapters(updated);
              if (updated.every((chapter, index) => chapter !== chapters[index])) {
                setFullManuscript("");
              }
            }
          } else {
            setChapters((prev) =>
              prev.map((chapter) => chapter.id === selectedChapter?.id ? { ...chapter, content } : chapter)
            );
          }
        },
        () => {
          releaseStream(ctrl);
          setGuidelineStreaming(false);
          setGuidelineStepLabel(
            wholeBook ? "九章法定导则已生成" : `${selectedChapter?.num ?? "本章"}已生成`
          );
        },
        (err) => {
          releaseStream(ctrl);
          setGuidelineStreaming(false);
          setGuidelineStepLabel(
            `导则生成流中断：${err?.message || "连接异常"}`
          );
        }
      )
    );
  };

  const handleExportGuidelineDocx = async () => {
    setExportingGuidelineDocx(true);
    try {
      const res = await apiPost<any>("/api/v1/delivery/stage12/export-docx", {
        target_plot_id: targetPlot.plot_id,
        chapters,
        content: fullManuscript || undefined,
      });
      const outPath =
        res?.output_path || res?.docx_path || guidelineDocxPath;
      setGuidelineDocxPath(outPath);
      if (res?.download_url) {
        setGuidelineDownloadUrl(res.download_url);
      }
      if (res?.size_bytes) {
        setGuidelineSizeBytes(Number(res.size_bytes));
      }
      setGuidelineExportDone(true);
      await refreshJobs();
      setGuidelineStepLabel("导则 Word 文档 (.docx) 已生成。");
    } catch (err: any) {
      setGuidelineExportDone(false);
      setGuidelineStepLabel(
        `导出失败：${err?.message || String(err)}`
      );
    } finally {
      setExportingGuidelineDocx(false);
    }
  };
  const statutoryControlRows = useMemo(() => {
    const baseFar = Number(targetPlot.far || 1.92);
    const maxFar = Number(targetPlot.planned_far || 2.2);
    const baseBcrPct = bcrToPercent(targetPlot.bcr, 34);
    const rawGreen = Number(targetPlot.planned_green_ratio || 0.25);
    const targetGreenPct = rawGreen <= 1 ? rawGreen * 100 : rawGreen;
    const baseGviPct = percentPointValue(targetPlot.gvi_mean, 0);
    const curHeight = Number(
      targetPlot.existing_height_m || (targetPlot.avg_floor || 5.6) * 3.2
    );
    const limitHeight = Number(targetPlot.height_limit_m || 18);
    const setback = Number(targetPlot.setback_m || 6.0);

    return [
      {
        metric: "综合容积率 (FAR)",
        baseline: baseFar.toFixed(2),
        statutoryLimit: `≤ ${maxFar.toFixed(2)} (含公益移交奖励)`,
        level: "强制红线",
        levelKind: "err" as const,
        standard: "GB 50180-2018 第 4.0.2 条",
      },
      {
        metric: "建筑密度上限 (BCR)",
        baseline: `${baseBcrPct.toFixed(1)}%`,
        statutoryLimit: "≤ 38.0%",
        level: "强制红线",
        levelKind: "err" as const,
        standard: "街区控规法定图则通则",
      },
      {
        metric: "建筑檐口限高 (H)",
        baseline: `${curHeight.toFixed(1)} m`,
        statutoryLimit: `主街 ≤ ${limitHeight.toFixed(0)} m / 内部 ≤ 24 m`,
        level: "视廊控制",
        levelKind: "accent" as const,
        standard: "GB/T 50357-2018 历史视廊保护",
      },
      {
        metric: "绿地率与绿视率",
        baseline: `GVI ${baseGviPct.toFixed(1)}%`,
        statutoryLimit: `绿地率 ≥ ${targetGreenPct.toFixed(1)}% · GVI ≥ 28.0%`,
        level: "生态底线",
        levelKind: "ok" as const,
        standard: "300米见绿与海绵城市导则",
      },
      {
        metric: "首层贴线率与退界",
        baseline: "传统连续商业街墙",
        statutoryLimit: `贴线率 ≥ 75.0% · 主街退界 ≥ ${setback.toFixed(1)} m`,
        level: "形态引导",
        levelKind: "neutral" as const,
        standard: "寒地防风骑楼与步行断面导则",
      },
      {
        metric: "嵌入式公服移交",
        baseline: `${targetPlot.bldg_count || 42} 栋存量建筑`,
        statutoryLimit: "≥ 1,200 ㎡ (医养驿站 + 托育)",
        level: "配建要求",
        levelKind: "neutral" as const,
        standard: "完整居住社区建设标准",
      },
    ];
  }, [targetPlot]);

  const guidelineActions = (
    <div className="flex flex-wrap items-center gap-2">
      <AppleButton
        variant="prominent"
        size="sm"
        onClick={() => handleStreamStage12Guideline(false)}
        disabled={guidelineStreaming}
      >
        {guidelineStreaming && !generatingWholeBook ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Sparkles className="h-3.5 w-3.5" />
        )}
        <span>生成本章</span>
      </AppleButton>

      <AppleButton
        variant="tinted"
        size="sm"
        onClick={() => handleStreamStage12Guideline(true)}
        disabled={guidelineStreaming}
      >
        {guidelineStreaming && generatingWholeBook ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Sparkles className="h-3.5 w-3.5" />
        )}
        <span>生成全本</span>
      </AppleButton>

      <AppleButton
        variant="secondary"
        size="sm"
        onClick={handleExportGuidelineDocx}
        disabled={exportingGuidelineDocx || guidelineStreaming}
      >
        {exportingGuidelineDocx ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
        ) : (
          <FileText className="h-3.5 w-3.5 text-[var(--accent)]" />
        )}
        <span>导出 Word</span>
      </AppleButton>

      <AppleButton
        variant="secondary"
        size="sm"
        onClick={() =>
          handleOpenDeliverableDir(guidelineDocxPath, guidelineDownloadUrl)
        }
      >
        <FolderOpen className="h-3.5 w-3.5" />
        <span>打开目录</span>
      </AppleButton>
    </div>
  );

  const chapterList = (
    <div className="apple-inset-group divide-y divide-[var(--separator)] overflow-hidden">
      {chapters.map((ch, idx) => {
        const isSelected = idx === activeChapterIdx;
        return (
          <button
            key={ch.num}
            type="button"
            aria-pressed={isSelected}
            onClick={() => setActiveChapterIdx(idx)}
            className={`flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left transition-colors ${
              isSelected
                ? "bg-[var(--accent-tint)]"
                : "hover:bg-[var(--surface-tertiary)]"
            }`}
          >
            <div className="min-w-0">
              <div
                className={`truncate text-[12.5px] font-medium ${
                  isSelected ? "text-[var(--accent)]" : "text-[var(--label-primary)]"
                }`}
              >
                {ch.num} · {ch.title}
              </div>
              <div className="mt-0.5 text-[10.5px] text-[var(--label-tertiary)] ud-tabular">
                {(ch.content || "").length} 字
              </div>
            </div>
            <span className="apple-badge-neutral shrink-0">{ch.mandatoryTag}</span>
          </button>
        );
      })}
    </div>
  );
  if (!active) return null;

  return (
    <>
      <DeliveryInspector target={inspectorTarget} title="导则目录与导出">
        {guidelineActions}
        {chapterList}
      </DeliveryInspector>

      <section className="apple-surface-group space-y-4 p-4">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--separator)] pb-3">
          <div>
            <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
              法定城市设计导则（九章）
            </h2>
            <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
              {guidelineStepLabel}
            </p>
          </div>
          {!inspectorTarget && guidelineActions}
        </header>

        {(guidelineStreaming || exportingGuidelineDocx) && (
          <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
            <div className="ud-shimmer h-full w-2/3 rounded-full !bg-[var(--accent)]" />
          </div>
        )}

        {guidelineExportDone && (
          <div
            className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border px-3.5 py-2 text-[12px]"
            style={{
              background: "var(--status-ok-tint)",
              borderColor: "rgba(36, 138, 61, 0.22)",
              color: "var(--status-ok)",
            }}
          >
            <div className="flex min-w-0 items-center gap-2 font-medium">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span className="truncate">已导出：{guidelineDocxPath}</span>
              {guidelineSizeBytes && (
                <span className="apple-badge-neutral shrink-0 ud-tabular">
                  {formatBytesTabular(guidelineSizeBytes)}
                </span>
              )}
            </div>
            <AppleButton
              variant="secondary"
              size="sm"
              onClick={() =>
                handleOpenDeliverableDir(guidelineDocxPath, guidelineDownloadUrl)
              }
            >
              <FolderOpen className="h-3.5 w-3.5" />
              <span>打开目录</span>
            </AppleButton>
          </div>
        )}

        {fullManuscript && (
          <details
            open={guidelineStreaming}
            className="apple-inset-group p-3"
          >
            <summary className="cursor-pointer text-[12px] font-medium text-[var(--label-primary)]">
              全本导则原稿
            </summary>
            <textarea
              aria-label="全本导则原稿"
              className="apple-field mt-3 w-full leading-[1.65]"
              rows={12}
              value={fullManuscript}
              readOnly={guidelineStreaming}
              onChange={(event) => setFullManuscript(event.target.value)}
            />
          </details>
        )}

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Chapter List (shown on stage if inspector is unavailable, or compact sidebar) */}
          {!inspectorTarget && <div className="lg:col-span-4">{chapterList}</div>}

          {/* Statutory Clause Editor + Control Table */}
          <div
            className={`${
              inspectorTarget ? "lg:col-span-12" : "lg:col-span-8"
            } space-y-4`}
          >
            <div className="apple-inset-group space-y-2.5 p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <BookOpen className="h-4 w-4 text-[var(--accent)]" />
                  <span className="text-[14px] font-semibold text-[var(--label-primary)]">
                    {chapters[activeChapterIdx]?.num} ·{" "}
                    {chapters[activeChapterIdx]?.title}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-[var(--label-tertiary)] ud-tabular">
                    {(chapters[activeChapterIdx]?.content || "").length} 字
                  </span>
                  <span className="apple-badge-accent">
                    {chapters[activeChapterIdx]?.mandatoryTag}
                  </span>
                </div>
              </div>

              <textarea
                value={chapters[activeChapterIdx]?.content || ""}
                onChange={(e) => {
                  const val = e.target.value;
                  setChapters((prev) =>
                    prev.map((c, idx) =>
                      idx === activeChapterIdx ? { ...c, content: val } : c
                    )
                  );
                }}
                rows={10}
                className="apple-field w-full leading-[1.65]"
              />
            </div>

            {/* Statutory Plot Control Table */}
            <div className="overflow-hidden rounded-[12px] border border-[var(--separator-opaque)] bg-[var(--surface-primary)]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] bg-[var(--surface-secondary)] px-3.5 py-2.5">
                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <Building2 className="h-3.5 w-3.5 text-[var(--accent)]" />
                  <span>
                    地块刚性控制指标（
                    {targetPlot.plot_id || targetPlot.name || "CC-CORE-01"}）
                  </span>
                </span>
                <span className="text-[11px] text-[var(--label-secondary)] ud-tabular">
                  用地 {((targetPlot.area_m2 || 148500) / 10000).toFixed(2)} ha
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[12px] ud-tabular tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--separator)] text-[var(--label-secondary)]">
                      <th className="px-3 py-2 font-medium">管控指标</th>
                      <th className="px-3 py-2 font-medium">现状值</th>
                      <th className="px-3 py-2 font-medium">控制要求</th>
                      <th className="px-3 py-2 font-medium">效力</th>
                      <th className="px-3 py-2 font-medium">规范依据</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--separator)]">
                    {statutoryControlRows.map((r) => (
                      <tr
                        key={r.metric}
                        className="hover:bg-[var(--surface-secondary)]/50"
                      >
                        <td className="px-3 py-2 font-medium text-[var(--label-primary)]">
                          {r.metric}
                        </td>
                        <td className="px-3 py-2 font-mono text-[var(--label-secondary)]">
                          {r.baseline}
                        </td>
                        <td className="px-3 py-2 font-mono font-semibold text-[var(--accent)]">
                          {r.statutoryLimit}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          <span
                            className="inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-[10.5px] font-medium"
                            style={
                              r.levelKind === "err"
                                ? {
                                    background: "var(--status-err-tint)",
                                    color: "var(--status-err)",
                                  }
                                : r.levelKind === "ok"
                                  ? {
                                      background: "var(--status-ok-tint)",
                                      color: "var(--status-ok)",
                                    }
                                  : r.levelKind === "accent"
                                    ? {
                                        background: "var(--accent-tint)",
                                        color: "var(--accent)",
                                      }
                                    : {
                                        background: "var(--surface-secondary)",
                                        color: "var(--label-secondary)",
                                      }
                            }
                          >
                            {r.level}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-[var(--label-secondary)]">
                          {r.standard}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      </section>
    </>
  );
}
