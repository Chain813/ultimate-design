import { BookOpen, Info, ChevronDown, ChevronUp, Scale, Users } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { StatusDot } from "../../components/ui/MetricRow";
import type { useStrategyStudio } from "./useStrategyStudio";

type Props = Pick<
  ReturnType<typeof useStrategyStudio>,
  | "allCitationsExpanded"
  | "consensusScores"
  | "debateStreamLog"
  | "debateTurns"
  | "briefEdited"
  | "designBrief"
  | "expandedCitations"
  | "negotiating"
  | "radarChartRef"
  | "setDesignBrief"
  | "setExpandedCitations"
> & { onInspectCitation?: (turnId: string) => void };

export function NegotiationPanel({
  allCitationsExpanded,
  consensusScores,
  debateStreamLog,
  debateTurns,
  briefEdited,
  designBrief,
  expandedCitations,
  negotiating,
  onInspectCitation,
  radarChartRef,
  setDesignBrief,
  setExpandedCitations,
}: Props) {
  const avgScore = consensusScores.final.length
    ? Math.round(consensusScores.final.reduce((a, b) => a + b, 0) / consensusScores.final.length)
    : null;

  return (
    <div className="space-y-4">
      {debateStreamLog && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3.5 py-2 text-[12px] text-[var(--label-primary)]"
        >
          {negotiating ? (
            <StatusDot status="active" />
          ) : (
            <Info size={14} className="shrink-0 text-[var(--label-secondary)]" />
          )}
          <span className="truncate">{debateStreamLog}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Left: Debate Transcript */}
        <div className="space-y-3 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Users size={15} className="text-[var(--accent)]" />
              <h3 className="text-[14px] font-semibold text-[var(--label-primary)]">
                模拟发言与检索参考
              </h3>
              <span className="apple-badge-neutral ud-tabular">
                {debateTurns.length} 条发言
              </span>
            </div>
            <AppleButton
              variant="plain"
              size="sm"
              onClick={() => {
                if (allCitationsExpanded) {
                  setExpandedCitations({});
                } else {
                  const next: Record<string, boolean> = {};
                  debateTurns.forEach((t) => {
                    if (t.citations && t.citations.length > 0) next[t.id] = true;
                  });
                  setExpandedCitations(next);
                }
              }}
            >
              {allCitationsExpanded ? "收起全部参考" : "展开全部参考"}
            </AppleButton>
          </div>

          <div className="max-h-[640px] space-y-2.5 overflow-y-auto pr-1">
            {debateTurns.map((turn, turnIdx) => {
              const isLatestStreamingTurn = negotiating && turnIdx === debateTurns.length - 1;
              const isCitationOpen = Boolean(expandedCitations[turn.id]);
              const roleMeta =
                turn.role === "gov"
                  ? { dot: "active" as const, tag: "规划与风貌管理方" }
                  : turn.role === "resident"
                    ? { dot: "ok" as const, tag: "社区居民代表" }
                    : { dot: "warn" as const, tag: "市场实施主体" };

              return (
                <article
                  key={turn.id}
                  className="apple-surface-group space-y-2.5 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusDot status={roleMeta.dot} />
                      <span className="text-[13px] font-semibold text-[var(--label-primary)]">
                        {turn.speakerTitle}
                      </span>
                      <span className="apple-badge-neutral ud-tabular">
                        第 {turn.round} 轮 · {turn.roleLabel}
                      </span>
                      {isLatestStreamingTurn && (
                        <span className="apple-badge-accent">发言中</span>
                      )}
                    </div>
                    <span className="text-[11px] text-[var(--label-tertiary)]">
                      {roleMeta.tag}
                    </span>
                  </div>

                  <p className="whitespace-pre-wrap text-[13px] leading-[1.68] text-[var(--label-primary)]">
                    {turn.content.split(/(\*\*[^*]+\*\*)/g).map((part, idx) =>
                      part.startsWith("**") && part.endsWith("**") ? (
                        <strong key={idx} className="font-semibold text-[var(--label-primary)]">
                          {part.slice(2, -2)}
                        </strong>
                      ) : (
                        part
                      )
                    )}
                  </p>

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--sep-hairline)] pt-2.5">
                    <div className="flex min-w-0 items-center gap-1.5 text-[11.5px] text-[var(--label-secondary)]">
                      <Scale size={13} className="shrink-0 text-[var(--accent)]" />
                      <span className="shrink-0 font-medium text-[var(--label-primary)]">
                        核心诉求：
                      </span>
                      <span className="truncate">{turn.keyDemand}</span>
                    </div>

                    {turn.citations && turn.citations.length > 0 && (
                      <AppleButton
                        variant="bordered"
                        size="sm"
                        onClick={() => {
                          onInspectCitation?.(turn.id);
                          setExpandedCitations((prev) => ({
                            ...prev,
                            [turn.id]: !prev[turn.id],
                          }));
                        }}
                      >
                        <BookOpen size={12} className="text-[var(--accent)]" />
                        <span className="ud-tabular">检索参考 ({turn.citations.length})</span>
                        {isCitationOpen ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                      </AppleButton>
                    )}
                  </div>

                  {turn.citations && turn.citations.length > 0 && isCitationOpen && (
                    <div className="space-y-1.5 pt-1">
                      {turn.citations.map((cit, idx) => (
                        <div
                          key={`${turn.id}-cit-${idx}`}
                          className="apple-inset-group flex items-start gap-2 px-3 py-2 text-[11.5px]"
                        >
                          <BookOpen size={13} className="mt-0.5 shrink-0 text-[var(--accent)]" />
                          <div className="min-w-0">
                            <div className="font-semibold text-[var(--label-primary)]">
                              {cit.source}
                              {cit.clause ? ` · ${cit.clause}` : ""}
                            </div>
                            {cit.snippet && (
                              <p className="mt-0.5 leading-relaxed text-[var(--label-secondary)]">
                                “{cit.snippet}”
                              </p>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        </div>

        {/* Right: Consensus Radar & Design Brief */}
        <div className="space-y-4 lg:col-span-5">
          <section className="apple-surface-group space-y-2 p-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-[13.5px] font-semibold text-[var(--label-primary)]">
                五维共识演进雷达
              </h3>
              <span className="apple-badge-accent ud-tabular">{avgScore === null ? "暂无评分" : "综合评分 " + avgScore + "%"}</span>
            </div>
            {avgScore !== null && <div ref={radarChartRef} className="h-[240px] w-full" />}
          </section>

          <section className="apple-surface-group space-y-2.5 p-4">
            <div className="flex items-baseline justify-between gap-2">
              <h3 className="text-[13.5px] font-semibold text-[var(--label-primary)]">
                设计共识纲要
              </h3>
              <span className="text-[11px] text-[var(--label-secondary)]">
                {briefEdited ? "未保存的手动修改" : "可在策略矩阵中保存修改"}
              </span>
            </div>
            <textarea
              aria-label="设计共识纲要"
              value={designBrief}
              onChange={(e) => setDesignBrief(e.target.value)}
              rows={5}
              className="apple-field w-full p-2.5 text-[12.5px] leading-[1.65]"
            />
          </section>
        </div>
      </div>
    </div>
  );
}
