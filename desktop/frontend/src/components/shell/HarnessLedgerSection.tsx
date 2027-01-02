import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getCoreLedger, type CoreLedgerResponse } from "../../features/harness/coreClient";
import { useStudioStore } from "../../store/useStudioStore";

export const HARNESS_LEDGER_SECTION_ID = "ud-harness-ledger-section";

/** Opens SettingsSheet and scrolls/focuses the flat Harness ledger section. */
export function openHarnessLedgerInSettings(): void {
  useStudioStore.getState().setSettingsOpen(true);
  if (typeof window === "undefined") return;
  let attempts = 0;
  const focusTarget = () => {
    const el = document.getElementById(HARNESS_LEDGER_SECTION_ID);
    if (el) {
      el.focus({ preventScroll: true });
      el.scrollIntoView({ block: "start" });
      return;
    }
    if (attempts < 10) {
      attempts += 1;
      window.requestAnimationFrame(focusTarget);
    }
  };
  window.requestAnimationFrame(focusTarget);
}

function formatCost(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "¥0.0000";
  return `¥${value.toFixed(4)}`;
}

function formatInt(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "0";
  return Math.round(value).toLocaleString("zh-CN");
}

function formatMs(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${Math.round(value)} ms`;
}

export function HarnessLedgerSection({ projectId }: { projectId: string }) {
  const [ledger, setLedger] = useState<CoreLedgerResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError("");
    try {
      const data = await getCoreLedger(projectId, 20);
      setLedger(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "未能读取工作站调用台账。");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const bySkillEntries = Object.entries(ledger?.by_skill ?? {});
  const byProviderEntries = Object.entries(ledger?.by_provider ?? {});
  const recentCalls = ledger?.recent_calls ?? [];

  return (
    <section
      id="ud-harness-ledger-section"
      tabIndex={-1}
      data-testid="settings-harness-ledger"
      aria-label="规划工作站模型调用台账"
      className="mt-4 border-t border-[var(--sep-hairline)] pt-4"
    >
      <div className="mb-3 flex items-center justify-between gap-2">
        <div>
          <h3 className="text-[13px] font-semibold text-[var(--label-primary)]">
            规划工作站调用台账
          </h3>
          <p className="text-[11px] text-[var(--label-secondary)]">
            汇总当前工程的 Agent / 求解器模型调用次数、Token 消耗与估算费用
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2 text-xs text-[var(--label-primary)] hover:bg-[var(--surface-secondary)] disabled:opacity-50"
        >
          <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
          <span>{loading ? "刷新中" : "刷新"}</span>
        </button>
      </div>

      {error && (
        <p role="alert" className="mb-2 rounded-md bg-[var(--status-err-tint)] px-2.5 py-1.5 text-xs text-[var(--status-err)]">
          {error}
        </p>
      )}

      {/* Flat 4-metric KPI strip (no nested boxes, strict tabular-nums) */}
      <div className="grid grid-cols-2 gap-x-4 gap-y-2 border-y border-[var(--sep-hairline)] py-2.5 sm:grid-cols-4">
        <div>
          <div className="text-[11px] text-[var(--label-secondary)]">累计调用</div>
          <div className="text-sm font-semibold text-[var(--label-primary)] tabular-nums">
            {formatInt(ledger?.total_calls)}
          </div>
        </div>
        <div>
          <div className="text-[11px] text-[var(--label-secondary)]">总用量</div>
          <div className="text-sm font-semibold text-[var(--label-primary)] tabular-nums">
            {formatInt(ledger?.total_tokens)} tokens
          </div>
          {(ledger?.total_input_tokens != null || ledger?.total_output_tokens != null) && (
            <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[10.5px] text-[var(--label-tertiary)] tabular-nums">
              <span className="whitespace-nowrap">输入 {formatInt(ledger?.total_input_tokens)} tokens</span>
              <span aria-hidden="true">·</span>
              <span className="whitespace-nowrap">输出 {formatInt(ledger?.total_output_tokens)} tokens</span>
            </div>
          )}
        </div>
        <div>
          <div className="text-[11px] text-[var(--label-secondary)]">估算费用</div>
          <div className="text-sm font-semibold text-[var(--accent)] tabular-nums">
            {formatCost(ledger?.total_estimated_cost_cny)}
          </div>
        </div>
        <div>
          <div className="text-[11px] text-[var(--label-secondary)]">平均耗时</div>
          <div className="text-sm font-semibold text-[var(--label-primary)] tabular-nums">
            {formatMs(ledger?.avg_latency_ms)}
          </div>
        </div>
      </div>

      {/* By-provider & By-skill flat breakdowns */}
      {(byProviderEntries.length > 0 || bySkillEntries.length > 0) && (
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          {byProviderEntries.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium text-[var(--label-secondary)]">按通道统计</div>
              <table className="w-full text-left text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b border-[var(--sep-hairline)] text-[var(--label-tertiary)]">
                    <th className="py-1 font-medium">通道</th>
                    <th className="py-1 text-right font-medium">次数</th>
                    <th className="py-1 text-right font-medium">费用</th>
                  </tr>
                </thead>
                <tbody>
                  {byProviderEntries.map(([name, row]) => (
                    <tr key={name} className="border-b border-[var(--sep-hairline)]/60">
                      <td className="py-1 text-[var(--label-primary)]">{name}</td>
                      <td className="py-1 text-right text-[var(--label-secondary)]">{formatInt(row.calls)}</td>
                      <td className="py-1 text-right text-[var(--label-primary)]">{formatCost(row.estimated_cost_cny)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {bySkillEntries.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium text-[var(--label-secondary)]">按技能统计</div>
              <table className="w-full text-left text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b border-[var(--sep-hairline)] text-[var(--label-tertiary)]">
                    <th className="py-1 font-medium">技能</th>
                    <th className="py-1 text-right font-medium">次数</th>
                    <th className="py-1 text-right font-medium">Token</th>
                  </tr>
                </thead>
                <tbody>
                  {bySkillEntries.map(([name, row]) => (
                    <tr key={name} className="border-b border-[var(--sep-hairline)]/60">
                      <td className="py-1 text-[var(--label-primary)]">{name}</td>
                      <td className="py-1 text-right text-[var(--label-secondary)]">{formatInt(row.calls)}</td>
                      <td className="py-1 text-right whitespace-nowrap text-[var(--label-primary)]">{formatInt(row.total_tokens)} tokens</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Recent calls flat table */}
      {recentCalls.length > 0 ? (
        <div className="mt-3">
          <div className="mb-1 text-[11px] font-medium text-[var(--label-secondary)]">最近调用明细</div>
          <div className="max-h-44 overflow-y-auto">
            <table className="w-full text-left text-[11px] tabular-nums">
              <thead>
                <tr className="border-b border-[var(--sep-hairline)] text-[var(--label-tertiary)]">
                  <th className="py-1 font-medium">技能 / 模型</th>
                  <th className="py-1 text-right font-medium">Token</th>
                  <th className="py-1 text-right font-medium">耗时</th>
                  <th className="py-1 text-right font-medium">费用</th>
                </tr>
              </thead>
              <tbody>
                {recentCalls.slice(0, 12).map((call) => (
                  <tr key={call.call_id} className="border-b border-[var(--sep-hairline)]/60">
                    <td className="py-1 pr-2">
                      <span className="font-medium text-[var(--label-primary)]">{call.skill_id}</span>
                      <span className="ml-1.5 text-[10px] text-[var(--label-tertiary)]">{call.model}</span>
                    </td>
                    <td className="py-1 text-right whitespace-nowrap text-[var(--label-secondary)]">{formatInt(call.total_tokens)} tokens</td>
                    <td className="py-1 text-right text-[var(--label-secondary)]">{formatMs(call.latency_ms)}</td>
                    <td className="py-1 text-right text-[var(--label-primary)]">{formatCost(call.estimated_cost_cny)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        !loading && (
          <p className="mt-2.5 text-xs text-[var(--label-secondary)]">
            当前工程暂无规划工作站模型调用记录。
          </p>
        )
      )}
    </section>
  );
}
