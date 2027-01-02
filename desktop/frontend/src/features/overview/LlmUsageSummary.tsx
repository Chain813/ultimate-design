import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { apiGet } from "../../services/apiClient";

const integer = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const digits = (v: number) => v.toLocaleString("zh-CN");
const labels = new Map([
  ["urbandraw", "UrbanDraw"], ["deepseek", "DeepSeek"], ["gemini", "Gemini"],
  ["ollama", "Ollama"], ["openai", "OpenAI"], ["compatible", "兼容接口"],
]);
const model =
  /^(?:deepseek-(?:chat|reasoner|flash|v4-(?:pro|flash))|gemini-(?:helium|4-(?:hydrogen|neon|carbon)|3\.8-flash|3\.6-flash|3\.5-flash-lite|3\.1-(?:flash-lite|pro-preview)|3-flash-preview|2\.5-flash-lite))$/;

function percent(rate: number) {
  if (rate > 0 && rate < 0.0001) return "<0.01%";
  if (rate < 1 && rate > 0.9999) return ">99.99%";
  return rate.toLocaleString("zh-CN", { style: "percent", maximumFractionDigits: 2 });
}

function modelStats(row: Record<string, unknown>) {
  const { calls, completed_calls: completed, paired_calls: pairs, samples,
    paired_input_tokens: input, paired_read_tokens: read, cache_hit_rate: rate } = row;
  if (!integer(calls) || !calls || !integer(completed) || completed > calls ||
      !integer(pairs) || pairs > completed || !object(samples)) return null;
  const reported = (key: string) => {
    const value = row[key], n = samples[key];
    if (!integer(value) || !integer(n) || n < 1 || n > completed) return "未报告";
    return digits(value) + " tokens（" + n + " 次）";
  };
  // Count only complete text groups with a verified common denominator; never turn missing data into 0%.
  let hitRate = pairs && pairs < completed ? "样本不全" : "未报告";
  if (pairs > 0 && pairs === completed && integer(input) && input > 0 && integer(read) && read <= input &&
      row.input_tokens === input && row.cache_read_tokens === read && samples.input_tokens === pairs &&
      samples.cache_read_tokens === pairs && typeof rate === "number" && rate === read / input) {
    hitRate = percent(rate);
  }
  if (pairs > 0 && input === 0 && read === 0) hitRate = "输入为 0，无法计算";
  const { ttft_samples: n, avg_ttft_ms: ms } = row;
  return {
    provider: typeof row.provider === "string" ? labels.get(row.provider) ?? "其他接口" : "其他接口",
    model: typeof row.model === "string" && model.test(row.model) ? row.model : "其他模型",
    calls, completed, pairs, hitRate,
    input: reported("input_tokens"), read: reported("cache_read_tokens"), write: reported("cache_write_tokens"),
    first: integer(n) && n > 0 && n <= completed && typeof ms === "number" && Number.isFinite(ms) && ms >= 0
      ? digits(ms) + " ms（" + n + " 次）" : null,
  };
}

// Keep only display fields; the local metrics response can also include individual records.
function summarize(payload: unknown) {
  if (!object(payload) || payload.status !== "ok" || !object(payload.usage_summary)) return null;
  const { scope, window_limit, calls, per_model } = payload.usage_summary;
  if (scope !== "current_project_process" || window_limit !== 100 || !integer(calls) || calls > window_limit ||
      !Array.isArray(per_model) || per_model.length > calls || payload.total_calls !== calls) return null;
  const groups = [];
  let seen = 0, completed = 0;
  for (const item of per_model) {
    if (!object(item) || !integer(item.calls) || !item.calls) return null;
    seen += item.calls;
    if (item.modality === "multimodal") continue;
    if (item.modality !== "text") return null;
    const group = modelStats(item);
    if (!group) return null;
    groups.push(group);
    completed += group.completed;
  }
  if (seen !== calls) return null;
  const estimate = completed && payload.token_basis === "estimated" && payload.estimated_calls === completed &&
    integer(payload.total_tokens) ? digits(payload.total_tokens) : null;
  return { groups, completed, estimate };
}

export function LlmUsageSummary({ projectId }: { projectId: string }) {
  const [revision, refresh] = useState(0);
  const [result, setResult] = useState<{
    projectId: string; revision: number; value: ReturnType<typeof summarize>;
  }>();
  useEffect(() => {
    if (!projectId) return;
    let current = true;
    void apiGet<unknown>("/api/v1/system/llm-metrics")
      .then(summarize).catch(() => null)
      .then(value => { if (current) setResult({ projectId, revision, value }); });
    return () => { current = false; };
  }, [projectId, revision]);
  const value = result?.projectId === projectId && result.revision === revision ? result.value : undefined;
  const loading = !!projectId && value === undefined;
  return (
    <InspectorSection title="文本模型用量" collapsible defaultOpen={false} action={
      <AppleButton size="sm" variant="plain" disabled={loading || !projectId}
        onClick={() => refresh(n => n + 1)} aria-label="刷新文本模型用量">
        <RefreshCw size={12} />刷新
      </AppleButton>
    }>
      <div className="space-y-3 text-[12.5px] leading-5 text-[var(--label-secondary)]">
        <p>仅本工程的文本请求，取自本次运行最近 100 次调用。未报告 ≠ 0。实际扣费请看钱包流水。</p>
        {!value || !value.groups.length ? (
          <p role="status">{!projectId ? "正在切换工程…" : loading ? "正在读取用量…"
            : !value ? "暂时无法核验用量，请刷新。" : "本工程暂无文本调用记录。"}</p>
        ) : value.groups.map((g, i) => (
          <div key={i} className="ud-tabular space-y-1 border-t border-[var(--sep-hairline)] pt-2">
            <div className="flex flex-wrap justify-between gap-x-3">
              <strong className="font-medium text-[var(--label-primary)]">{g.model} · {g.provider}</strong>
              <span>完成 {g.completed} / {g.calls} 次</span>
            </div>
            {g.completed > 0 && (
              <>
                <div className="flex flex-wrap justify-between gap-x-3">
                  <span>有缓存用量的请求 {g.pairs} / {g.completed}（同时报告输入和读取）</span>
                  <span>缓存命中率 {g.hitRate}</span>
                </div>
                <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  <span className="whitespace-nowrap">实报用量：输入 {g.input}</span>
                  <span aria-hidden="true">·</span>
                  <span className="whitespace-nowrap">缓存读取 {g.read}</span>
                  <span aria-hidden="true">·</span>
                  <span className="whitespace-nowrap">缓存写入 {g.write}</span>
                </p>
                {g.first && <p>平均首字延迟 {g.first}</p>}
              </>
            )}
          </div>
        ))}
        {value?.estimate && <p>本地估算：{value.completed} 次已完成请求的输入和输出合计约 {value.estimate} tokens。</p>}
      </div>
    </InspectorSection>
  );
}
