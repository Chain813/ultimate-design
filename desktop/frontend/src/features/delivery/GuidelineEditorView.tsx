import { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Building2, CheckCircle2, FileText, FolderOpen, Loader2, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { apiGet, apiPost, streamSSE } from "../../services/apiClient";
import { bcrToPercent,percentPointValue } from "../../utils/metrics";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";
import { checkedArtifact, readArtifacts, type Artifact, formatBytesTabular, guidelineBody, useDeliveryOwner, type useGuidelineArtifact } from "./deliveryShared";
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
    setGuidelineRevision,
  } = guidelineArtifact;

  const [activeChapterIdx, setActiveChapterIdx] = useState<number>(0);
  const [guidelineStreaming, setGuidelineStreaming] = useState(false);
  const [guidelineStepLabel, setGuidelineStepLabel] = useState<string>(
    "先生成片区通则，再补充当前地块的刚性管控指标。"
  );
  const [generatingWholeBook, setGeneratingWholeBook] = useState(false);
  const [exportingGuidelineDocx, setExportingGuidelineDocx] = useState(false);

  const owner = useDeliveryOwner(activeProjectId, targetPlot.plot_id);
  // Only a direct export of this editor's current draft can enable its Open action.
  const [receipt, setReceipt] = useState<{ owner: typeof owner; file: Artifact } | null>(null);
  const file = receipt?.owner === owner ? receipt.file : null;
  const openTicket = useRef(0);
  const clearReceipt = () => {
    ++openTicket.current;
    setReceipt(null);
  };
  const openGuideline = async () => {
    if (!file || !owner.current()) return;
    const ticket = ++openTicket.current;
    const current = () => owner.current() && ticket === openTicket.current;
    try {
      const { items } = await readArtifacts(activeProjectId, owner.scope.target_plot_id ?? "");
      if (!current()) return;
      const match = items.find(item => item.kind === "guideline" && item.filename === file.filename &&
        item.sha256 === file.sha256 && item.size_bytes === file.size_bytes && item.created_at === file.created_at);
      if (match) {
        await handleOpenDeliverableDir(match.output_path, match.download_url);
        return;
      }
    } catch { /* No fallback to the old path when the current receipt cannot be checked. */ }
    if (!current()) return;
    clearReceipt();
    setGuidelineStepLabel("文件已变化或无法核验，请在交付清单中核对或重新导出。");
  };
  const { draftChoice, setDraftChoice, draftReady, setDraftReady, setDraftBusy } = guidelineArtifact;
  const hasFull = Boolean(fullManuscript.trim());
  const count = chapters.filter(ch => ch.content.trim()).length;
  const needsChoice = hasFull && count > 0;
  const invalidateExport = () => {
    clearReceipt();
    setGuidelineStepLabel("草稿已更改，当前版本尚未导出。");
    setDraftChoice(null);
  };

  useEffect(() => {
    let current = true;
    setActiveChapterIdx(0);
    setDraftReady(false);
    clearReceipt();
    setGuidelineStreaming(false);
    setExportingGuidelineDocx(false);
    setGuidelineStepLabel("正在读取当前工程导则…");
    apiGet<any>("/api/v1/delivery/stage12/state?project_id=" + encodeURIComponent(activeProjectId))
      .then((res) => {
        if (!current) return;
        if (res?.status !== "ok" || res.project_id !== activeProjectId || !Array.isArray(res.chapters))
          throw new Error("未能验证导则所属工程");
        const source = typeof res.design_guideline === "string" ? res.design_guideline : "";
        const saved = res.chapters.length ? res.chapters : GUIDELINE_CHAPTERS.map(row => ({ ...row, content: "" }));
        const rows = saved.map((c: any, index: number) => ({
          id: String(c.id ?? index + 1), num: c.num || "第" + (index + 1) + "章",
          title: String(c.title || "导则草稿").replace(/^第[0-9一二三四五六七八九十]+章\s*/, ""),
          mandatoryTag: "待复核", content: typeof c.content === "string" ? c.content : "",
        }));
        // Never discard the source preamble or unparsed text when deriving editable chapters.
        setFullManuscript(source);
        setChapters(source && !rows.some((row: any) => row.content.trim())
          ? applyGuidelineManuscript(rows, source) : rows);
        setDraftChoice(null);
        setGuidelineStepLabel("此处修改仅用于导出。全文和章节独立保留，不会自动合并。");
      })
      .catch(() => {
        if (current) setGuidelineStepLabel("未能读取本工程旧稿，可手动填写后导出；不会自动使用旧稿。");
      }).finally(() => { if (current) setDraftReady(true); });
    return () => { current = false; };
  }, [activeProjectId]);

  // Changing a locked plot invalidates in-flight UI updates, not committed project text.
  useEffect(() => {
    setDraftBusy(false);
    setGuidelineStreaming(false);
    setExportingGuidelineDocx(false);
    clearReceipt();
  }, [owner, setDraftBusy]);

  const handleStreamStage12Guideline = (wholeBook: boolean) => {
    if (!owner.current() || !draftReady || guidelineStreaming || exportingGuidelineDocx) return;
    setGuidelineStreaming(true);
    setDraftBusy(true);
    setGeneratingWholeBook(wholeBook);
    setGuidelineStepLabel("正在生成草稿，收到完整回执后再替换正文…");
    const selectedChapter = chapters[activeChapterIdx] || chapters[0];
    let complete = false;
    let failure = "";
    const finish = (problem?: string) => {
      releaseStream(ctrl);
      if (!owner.current()) return;
      setGuidelineStreaming(false);
      setDraftBusy(false);
      setGuidelineStepLabel(problem || failure || (complete ? "草稿已生成，请核对后再导出。" : "生成未完成，旧稿保留。"));
    };
    const ctrl = trackStream(streamSSE(
      "/api/v1/delivery/stage12/generate/stream",
      { ...owner.scope, target_plot_name: owner.scope.target_plot_id ? targetPlot.name : undefined,
        chapter_id: wholeBook ? "all" : selectedChapter.id },
      (ev, eventType) => {
        if (!owner.current() || failure || complete) return;
        const type = ev?.type || ev?.event || eventType;
        if (type === "error") failure = String(ev.message || "草稿生成失败。");
        if (type !== "done" || typeof ev.content !== "string" || !ev.content.trim()) return;
        complete = true;
        invalidateExport();
        if (wholeBook) {
          setFullManuscript(ev.content);
          // A complete manuscript is not permission to overwrite local chapter edits.
          if (!count) setChapters(applyGuidelineManuscript(chapters, ev.content));
        } else {
          setChapters(prev => prev.map(c => c.id === selectedChapter.id ? { ...c, content: ev.content } : c));
        }
      }, () => finish(), err => finish("草稿生成中断：" + err.message)
    ));
  };

  const handleExportGuidelineDocx = async () => {
    if (!owner.current() || exportingGuidelineDocx || guidelineStreaming) return;
    setExportingGuidelineDocx(true);
    clearReceipt();
    try {
      const content = guidelineBody(guidelineArtifact);
      const res = await apiPost<any>("/api/v1/delivery/stage12/export-docx", { ...owner.scope, content });
      owner.check();
      const file = checkedArtifact(res, activeProjectId, "guideline", owner.scope.target_plot_id ?? "");
      await refreshJobs().catch(() => undefined);
      owner.check();
      setReceipt({ owner, file });
      setGuidelineRevision(value => value + 1);
      setGuidelineStepLabel("此处修改仅用于导出。全文和章节独立保留，不会自动合并。");
    } catch (err: any) {
      if (owner.current()) setGuidelineStepLabel("导出失败：" + err.message);
    } finally {
      if (owner.current()) setExportingGuidelineDocx(false);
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
          disabled={!draftReady || exportingGuidelineDocx || guidelineStreaming}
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
          disabled={!draftReady || exportingGuidelineDocx || guidelineStreaming}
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
          disabled={!draftReady || exportingGuidelineDocx || guidelineStreaming || (needsChoice && !draftChoice) || (!hasFull && !count)}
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
        disabled={!file}
        onClick={openGuideline}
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
              城市设计导则草稿（待复核）
            </h2>
            <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
              {file ? "导则 Word 已导出并核验。" : guidelineStepLabel}
            </p>
          </div>
          {!inspectorTarget && guidelineActions}
        </header>
        <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--label-secondary)]">
          <span>本地导出不调用模型。生成草稿需联网，可能计费。</span>
          {needsChoice ? (
            <label>导出版本
              <select aria-label="导则导出版本" className="apple-field ml-2" value={draftChoice ?? ""}
                disabled={guidelineStreaming || exportingGuidelineDocx}
                onChange={event => {
                  invalidateExport();
                  setDraftChoice(event.target.value === "full" ? "full" : event.target.value === "chapters" ? "chapters" : null);
                }}>
                <option value="">请选择，两个版本不会合并</option>
                <option value="chapters">仅章节稿（{count}/{chapters.length} 章）</option>
                <option value="full">仅全文原稿（不含章节改动）</option>
              </select>
            </label>
          ) : <span>{hasFull ? "导出全文原稿" : "导出已填写章节：" + count + "/" + chapters.length}</span>}
        </div>

        {(guidelineStreaming || exportingGuidelineDocx) && (
          <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
            <div className="ud-shimmer h-full w-2/3 rounded-full !bg-[var(--accent)]" />
          </div>
        )}

        {file && (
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
              <span className="truncate">已导出：{file.filename}</span>
              {file.size_bytes && (
                <span className="apple-badge-neutral shrink-0 ud-tabular">
                  {formatBytesTabular(file.size_bytes)}
                </span>
              )}
            </div>
            <AppleButton
              variant="secondary"
              size="sm"
              onClick={openGuideline}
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
              readOnly={!draftReady || guidelineStreaming || exportingGuidelineDocx}
              onChange={(event) => { invalidateExport(); setFullManuscript(event.target.value); }}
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
                  readOnly={!draftReady || guidelineStreaming || exportingGuidelineDocx}
                value={chapters[activeChapterIdx]?.content || ""}
                onChange={(e) => {
                  const val = e.target.value;
                    invalidateExport();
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
                      指标示例（含模板假设，非审批依据，不写入 Word）
                  </span>
                </span>
                <span className="text-[11px] text-[var(--label-secondary)] ud-tabular">
                    {Number.isFinite(targetPlot.area_m2) ? "用地 " + (targetPlot.area_m2 / 10000).toFixed(2) + " ha" : "用地面积待核实"}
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
