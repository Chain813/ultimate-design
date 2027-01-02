/**
 * Shared Official Per-Model Thinking Depth Catalog & Atomic Token Formatters
 * for UltimateDESIGN Embedded AI Assistant & Usage Surfaces.
 *
 * Mirrors `urban-draw/src/pricing.ts` (`getPublicTextModelCatalog`) 1:1 so
 * live `GET /api/urban-draw/text-models` responses and offline fallback stay
 * completely consistent with zero fabricated thinking tiers and honest token
 * accounting (`未报告 ≠ 0`).
 */

export type TextThinkingControl = "level" | "budget" | "effort";

export interface TextModelThinkingOption {
  value: string;
  label: string;
  desc: string;
  wire_key: "thinkingLevel" | "thinkingBudget" | "reasoning_effort";
  wire_value: string | number;
  include_thoughts: boolean;
  is_default: boolean;
}

export interface TextModelCatalogItem {
  id: string;
  short_label: string;
  label: string;
  provider: "gemini" | "deepseek" | string;
  tier?: string;
  release_tag?: string;
  recommended?: boolean;
  context_window?: string;
  note?: string;
  price_hint?: string;
  supports_vision?: boolean;
  supports_tools?: boolean;
  thinking_control: TextThinkingControl | null;
  default_thinking_level: string | null;
  thinking_levels: TextModelThinkingOption[];
  billed_rmb_per_1m?: {
    input?: number;
    input_cache_hit?: number;
    output?: number;
  };
}

export interface TokenUsageMetrics {
  input_tokens?: number | null;
  cache_read_tokens?: number | null;
  cache_write_tokens?: number | null;
  thought_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
}

export interface TokenMetricPart {
  key: "input" | "cache" | "thought" | "output" | "total";
  label: string;
  count: number;
  text: string;
}

export const TEXT_MODEL_ALIASES: Readonly<Record<string, string>> = {
  "gemini-4-hydrogen": "gemini-helium",
  "gemini-2.5-pro": "gemini-3.8-flash",
  "gemini-3.7-flash": "gemini-3.8-flash",
  "gemini-3.5-flash": "gemini-3.6-flash",
  "gemini-2.5-flash": "gemini-3.5-flash-lite",
  "gemini-3.1-flash-lite-preview": "gemini-3.1-flash-lite",
};

type GeminiLevelKey = "minimal" | "low" | "medium" | "high" | "xhigh";

const GEMINI_LEVEL_META: Record<GeminiLevelKey, { label: string; desc: string }> = {
  minimal: {
    label: "Minimal",
    desc: "极简思考，超低延迟，适合直答、提取与轻量任务",
  },
  low: {
    label: "Low",
    desc: "轻量思考，响应更快，适合日常问答与常规任务",
  },
  medium: {
    label: "Medium",
    desc: "均衡思考，兼顾响应速度与推理深度",
  },
  high: {
    label: "High",
    desc: "深度思考，适合复杂规划、代码工程与多步论证",
  },
  xhigh: {
    label: "X-High",
    desc: "极限深度思考，适合高难科研推导与复杂工程（消耗更多 tokens）",
  },
};

function buildGeminiThinkingLevels(
  levels: readonly GeminiLevelKey[],
  defaultLevel: GeminiLevelKey,
): TextModelThinkingOption[] {
  return levels.map((val) => ({
    value: val,
    label: GEMINI_LEVEL_META[val].label,
    desc: GEMINI_LEVEL_META[val].desc,
    wire_key: "thinkingLevel",
    wire_value: val,
    include_thoughts: true,
    is_default: val === defaultLevel,
  }));
}

export const FALLBACK_TEXT_MODELS: readonly TextModelCatalogItem[] = [
  {
    id: "gemini-helium",
    short_label: "Gemini Helium",
    label: "Gemini Helium · 最新 4 代主力",
    provider: "gemini",
    tier: "standard",
    release_tag: "最新 4 代",
    recommended: true,
    context_window: "1M",
    note: "最新日常主力 · 5 档可调思考、多模态读图与工具编排",
    price_hint: "¥13.05 / ¥65.25 每百万 tokens（含思考）",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "high",
    thinking_levels: buildGeminiThinkingLevels(
      ["minimal", "low", "medium", "high", "xhigh"],
      "high",
    ),
    billed_rmb_per_1m: { input: 13.05, input_cache_hit: 0.6525, output: 65.25 },
  },
  {
    id: "gemini-4-neon",
    short_label: "Gemini 4 Neon",
    label: "Gemini 4 Neon · 均衡深度推演",
    provider: "gemini",
    tier: "pro",
    release_tag: "4 代主力",
    recommended: true,
    context_window: "1M",
    note: "深度分析 · 总体设计策略、复杂规划论证与多轮 Agent 推演",
    price_hint: "¥26.10 / ¥130.50 每百万 tokens（含思考）",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "high",
    thinking_levels: buildGeminiThinkingLevels(
      ["low", "medium", "high", "xhigh"],
      "high",
    ),
    billed_rmb_per_1m: { input: 26.1, input_cache_hit: 1.305, output: 130.5 },
  },
  {
    id: "gemini-4-carbon",
    short_label: "Gemini 4 Carbon",
    label: "Gemini 4 Carbon · 顶级旗舰推演",
    provider: "gemini",
    tier: "flagship",
    release_tag: "4 代旗舰",
    recommended: false,
    context_window: "1M",
    note: "最强旗舰 · 复杂科研推导、控制性导则与高难论证",
    price_hint: "¥34.80 / ¥174.00 每百万 tokens（含思考）",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "medium",
    thinking_levels: buildGeminiThinkingLevels(["low", "medium", "high"], "medium"),
    billed_rmb_per_1m: { input: 34.8, input_cache_hit: 1.74, output: 174.0 },
  },
  {
    id: "deepseek-flash",
    short_label: "DeepSeek Flash",
    label: "DeepSeek Flash · 高性价比规划主力",
    provider: "deepseek",
    tier: "economy",
    release_tag: "高性价比",
    recommended: true,
    context_window: "1M",
    note: "极速响应 · 规划文本撰写、诊断分析与日常高频推演",
    price_hint: "¥2.40 / ¥9.60 每百万 tokens（缓存命中 ¥0.048）",
    supports_vision: false,
    supports_tools: true,
    thinking_control: "effort",
    default_thinking_level: "high",
    thinking_levels: [
      {
        value: "none",
        label: "关闭",
        desc: "关闭思考模式，直接快速输出答案",
        wire_key: "reasoning_effort",
        wire_value: "none",
        include_thoughts: false,
        is_default: false,
      },
      {
        value: "low",
        label: "Low",
        desc: "轻量思考，加快回复速度",
        wire_key: "reasoning_effort",
        wire_value: "low",
        include_thoughts: true,
        is_default: false,
      },
      {
        value: "high",
        label: "High",
        desc: "默认深度思考，适合规划推导与复杂分析",
        wire_key: "reasoning_effort",
        wire_value: "high",
        include_thoughts: true,
        is_default: true,
      },
      {
        value: "max",
        label: "Max",
        desc: "最大深度思考，适合高难分析与复杂推理（消耗更多 tokens）",
        wire_key: "reasoning_effort",
        wire_value: "max",
        include_thoughts: true,
        is_default: false,
      },
    ],
    billed_rmb_per_1m: { input: 2.4, input_cache_hit: 0.048, output: 9.6 },
  },
  {
    id: "gemini-3.8-flash",
    short_label: "Gemini 3.8 Flash",
    label: "Gemini 3.8 Flash · 3 代稳定 Flash",
    provider: "gemini",
    tier: "standard",
    release_tag: "稳定 GA",
    recommended: false,
    context_window: "1M",
    note: "最新 3 代 Flash · 长程工程与自主 Agent 任务",
    price_hint: "¥13.05 / ¥65.25 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "medium",
    thinking_levels: buildGeminiThinkingLevels(["low", "medium", "high"], "medium"),
    billed_rmb_per_1m: { input: 13.05, input_cache_hit: 1.305, output: 65.25 },
  },
  {
    id: "gemini-3.6-flash",
    short_label: "Gemini 3.6 Flash",
    label: "Gemini 3.6 Flash · 均衡稳定 Flash",
    provider: "gemini",
    tier: "standard",
    release_tag: "稳定 GA",
    recommended: false,
    context_window: "1M",
    note: "稳定 GA · 速度与多模态均衡的通用对话与 Agent 任务",
    price_hint: "¥13.05 / ¥65.25 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "medium",
    thinking_levels: buildGeminiThinkingLevels(
      ["minimal", "low", "medium", "high"],
      "medium",
    ),
    billed_rmb_per_1m: { input: 13.05, input_cache_hit: 1.305, output: 65.25 },
  },
  {
    id: "gemini-3.5-flash-lite",
    short_label: "Gemini 3.5 Flash-Lite",
    label: "Gemini 3.5 Flash-Lite · 省钱轻量主力",
    provider: "gemini",
    tier: "economy",
    release_tag: "轻量",
    recommended: false,
    context_window: "1M",
    note: "轻量 GA · 高频日常问答、翻译与多模态快速分析",
    price_hint: "¥2.61 / ¥21.75 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "minimal",
    thinking_levels: buildGeminiThinkingLevels(
      ["minimal", "low", "medium", "high"],
      "minimal",
    ),
    billed_rmb_per_1m: { input: 2.61, input_cache_hit: 0.261, output: 21.75 },
  },
  {
    id: "gemini-3.1-flash-lite",
    short_label: "Gemini 3.1 Flash-Lite",
    label: "Gemini 3.1 Flash-Lite · 极速轻量低价",
    provider: "gemini",
    tier: "economy",
    release_tag: "低价 GA",
    recommended: false,
    context_window: "1M",
    note: "超低延迟 GA · 批量摘要、分类、翻译与轻度问答",
    price_hint: "¥2.18 / ¥13.05 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "minimal",
    thinking_levels: buildGeminiThinkingLevels(
      ["minimal", "low", "medium", "high"],
      "minimal",
    ),
    billed_rmb_per_1m: { input: 2.175, input_cache_hit: 0.2175, output: 13.05 },
  },
  {
    id: "gemini-3.1-pro-preview",
    short_label: "Gemini 3.1 Pro",
    label: "Gemini 3.1 Pro Preview · 3 代强推理长上下文",
    provider: "gemini",
    tier: "pro",
    release_tag: "Preview",
    recommended: false,
    context_window: "1M",
    note: "3 代 Pro · 复杂长文档分析与多模态深度理解",
    price_hint: "¥17.40 / ¥104.40 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "high",
    thinking_levels: buildGeminiThinkingLevels(["low", "medium", "high"], "high"),
    billed_rmb_per_1m: { input: 17.4, input_cache_hit: 1.74, output: 104.4 },
  },
  {
    id: "gemini-3-flash-preview",
    short_label: "Gemini 3 Flash (Legacy)",
    label: "Gemini 3 Flash Preview · 经典低价 Flash",
    provider: "gemini",
    tier: "standard",
    release_tag: "经典预览",
    recommended: false,
    context_window: "1M",
    note: "经典 Flash 预览版 · 兼容老客户端配置",
    price_hint: "¥4.35 / ¥26.10 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "level",
    default_thinking_level: "high",
    thinking_levels: buildGeminiThinkingLevels(
      ["minimal", "low", "medium", "high"],
      "high",
    ),
    billed_rmb_per_1m: { input: 4.35, input_cache_hit: 0.435, output: 26.1 },
  },
  {
    id: "gemini-2.5-flash-lite",
    short_label: "Gemini 2.5 Flash-Lite",
    label: "Gemini 2.5 Flash-Lite · 旧版极致低价",
    provider: "gemini",
    tier: "economy",
    release_tag: "旧版兼容",
    recommended: false,
    context_window: "1M",
    note: "2.5 代旧版兼容 · 默认关闭思考，支持动态思考预算",
    price_hint: "¥0.87 / ¥3.48 每百万 tokens",
    supports_vision: true,
    supports_tools: true,
    thinking_control: "budget",
    default_thinking_level: "off",
    thinking_levels: [
      {
        value: "off",
        label: "关闭",
        desc: "官方默认关闭思考，极速低耗响应（thinkingBudget: 0）",
        wire_key: "thinkingBudget",
        wire_value: 0,
        include_thoughts: false,
        is_default: true,
      },
      {
        value: "dynamic",
        label: "动态",
        desc: "按任务复杂度自动分配思考预算（thinkingBudget: -1）",
        wire_key: "thinkingBudget",
        wire_value: -1,
        include_thoughts: true,
        is_default: false,
      },
    ],
    billed_rmb_per_1m: { input: 0.87, input_cache_hit: 0.087, output: 3.48 },
  },
];

export function canonicalizeTextModelId(rawId: string | null | undefined): string {
  const clean = String(rawId ?? "").trim().replace(/^models\//i, "");
  if (!clean) return "";
  return TEXT_MODEL_ALIASES[clean] ?? clean;
}

function normalizeThinkingControl(raw: unknown): TextThinkingControl | null {
  const s = String(raw ?? "").trim().toLowerCase();
  if (s === "level" || s === "budget" || s === "effort") return s;
  return null;
}

function normalizeThinkingOptions(raw: unknown): TextModelThinkingOption[] {
  if (!Array.isArray(raw)) return [];
  const out: TextModelThinkingOption[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const obj = item as Record<string, unknown>;
    const value = String(obj.value ?? "").trim().toLowerCase();
    const label = String(obj.label ?? "").trim();
    if (!value || !label || seen.has(value)) continue;
    seen.add(value);
    const wireKeyRaw = String(obj.wire_key ?? "thinkingLevel").trim();
    const wire_key: TextModelThinkingOption["wire_key"] =
      wireKeyRaw === "thinkingBudget" || wireKeyRaw === "reasoning_effort"
        ? wireKeyRaw
        : "thinkingLevel";
    const wire_value =
      typeof obj.wire_value === "number" || typeof obj.wire_value === "string"
        ? obj.wire_value
        : value;
    out.push({
      value,
      label,
      desc: String(obj.desc ?? "").trim(),
      wire_key,
      wire_value,
      include_thoughts: obj.include_thoughts !== false,
      is_default: obj.is_default === true,
    });
  }
  return out;
}

export function buildModelPriceHint(item: Pick<TextModelCatalogItem, "price_hint" | "billed_rmb_per_1m">): string {
  if (item.price_hint && item.price_hint.trim()) return item.price_hint.trim();
  const rmb = item.billed_rmb_per_1m;
  if (rmb && typeof rmb.input === "number" && typeof rmb.output === "number") {
    const cachePart =
      typeof rmb.input_cache_hit === "number" && rmb.input_cache_hit > 0
        ? `（缓存 ¥${rmb.input_cache_hit < 0.1 ? rmb.input_cache_hit.toFixed(3) : rmb.input_cache_hit.toFixed(2)}）`
        : "";
    return `¥${rmb.input.toFixed(2)} / ¥${rmb.output.toFixed(2)} 每百万 tokens${cachePart}`;
  }
  return "";
}

function parseFiniteRate(raw: unknown): number | undefined {
  if (typeof raw === "number") {
    return Number.isFinite(raw) && raw >= 0 ? raw : undefined;
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed) return undefined;
    const n = Number(trimmed);
    return Number.isFinite(n) && n >= 0 ? n : undefined;
  }
  return undefined;
}

/**
 * Normalize live `/api/urban-draw/text-models` items while preserving exact
 * fallback specs when live fields are absent or the backend is offline.
 */
export function normalizeTextModelCatalog(rawModels: unknown): TextModelCatalogItem[] {
  if (!Array.isArray(rawModels) || rawModels.length === 0) {
    return FALLBACK_TEXT_MODELS.map((m) => ({
      ...m,
      thinking_levels: m.thinking_levels.map((t) => ({ ...t })),
    }));
  }
  const fallbackById = new Map<string, TextModelCatalogItem>(
    FALLBACK_TEXT_MODELS.map((m) => [m.id, m]),
  );
  const out: TextModelCatalogItem[] = [];
  const seen = new Set<string>();
  for (const raw of rawModels) {
    if (!raw || typeof raw !== "object") continue;
    const obj = raw as Record<string, unknown>;
    const id = canonicalizeTextModelId(typeof obj.id === "string" ? obj.id : "");
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const fb = fallbackById.get(id);
    const liveLevels = normalizeThinkingOptions(obj.thinking_levels);
    const thinking_levels =
      liveLevels.length > 0
        ? liveLevels
        : fb
          ? fb.thinking_levels.map((t) => ({ ...t }))
          : [];
    const thinking_control =
      normalizeThinkingControl(obj.thinking_control) ?? fb?.thinking_control ?? null;
    const rawDef =
      typeof obj.default_thinking_level === "string" && obj.default_thinking_level.trim()
        ? obj.default_thinking_level.trim().toLowerCase()
        : null;
    const default_thinking_level =
      rawDef && thinking_levels.some((t) => t.value === rawDef)
        ? rawDef
        : thinking_levels.find((t) => t.is_default)?.value ??
          fb?.default_thinking_level ??
          thinking_levels[0]?.value ??
          null;
    const rmbRaw =
      obj.billed_rmb_per_1m && typeof obj.billed_rmb_per_1m === "object"
        ? (obj.billed_rmb_per_1m as Record<string, unknown>)
        : null;
    const billed_rmb_per_1m = rmbRaw
      ? {
          input: parseFiniteRate(rmbRaw.input) ?? fb?.billed_rmb_per_1m?.input,
          input_cache_hit:
            parseFiniteRate(rmbRaw.input_cache_hit) ?? fb?.billed_rmb_per_1m?.input_cache_hit,
          output: parseFiniteRate(rmbRaw.output) ?? fb?.billed_rmb_per_1m?.output,
        }
      : fb?.billed_rmb_per_1m;

    const item: TextModelCatalogItem = {
      id,
      short_label:
        String(obj.short_label ?? obj.shortLabel ?? fb?.short_label ?? id).trim() || id,
      label: String(obj.label ?? fb?.label ?? id).trim() || id,
      provider: String(obj.provider ?? fb?.provider ?? "gemini").trim().toLowerCase(),
      tier: typeof obj.tier === "string" ? obj.tier : fb?.tier,
      release_tag:
        typeof obj.release_tag === "string"
          ? obj.release_tag
          : typeof obj.releaseTag === "string"
            ? obj.releaseTag
            : fb?.release_tag,
      recommended:
        typeof obj.recommended === "boolean" ? obj.recommended : fb?.recommended,
      context_window:
        typeof obj.context_window === "string"
          ? obj.context_window
          : fb?.context_window,
      note: typeof obj.note === "string" ? obj.note : fb?.note,
      supports_vision:
        typeof obj.supports_vision === "boolean"
          ? obj.supports_vision
          : fb?.supports_vision,
      supports_tools:
        typeof obj.supports_tools === "boolean"
          ? obj.supports_tools
          : fb?.supports_tools,
      thinking_control,
      default_thinking_level,
      thinking_levels,
      billed_rmb_per_1m,
    };
    item.price_hint =
      typeof obj.price_hint === "string" && obj.price_hint.trim()
        ? obj.price_hint.trim()
        : buildModelPriceHint(item) || fb?.price_hint;
    out.push(item);
  }
  return out.length > 0
    ? out
    : FALLBACK_TEXT_MODELS.map((m) => ({
        ...m,
        thinking_levels: m.thinking_levels.map((t) => ({ ...t })),
      }));
}

export function getModelThinkingSpec(
  modelId: string | null | undefined,
  catalog: readonly TextModelCatalogItem[] = FALLBACK_TEXT_MODELS,
): TextModelCatalogItem | null {
  const canonical = canonicalizeTextModelId(modelId);
  if (!canonical) return null;
  const fromCatalog = catalog.find((m) => canonicalizeTextModelId(m.id) === canonical);
  if (fromCatalog) return fromCatalog;
  return FALLBACK_TEXT_MODELS.find((m) => m.id === canonical) ?? null;
}

/**
 * Reconcile selected thinking level when switching models:
 * - Returns `null` when model has no official thinking tiers (zero fabricated tiers).
 * - Keeps `current` if strictly listed in the new model's official `thinking_levels`.
 * - Otherwise clamps to `spec.default_thinking_level` (or first official tier).
 */
export function reconcileThinkingLevel(
  spec: TextModelCatalogItem | null | undefined,
  current: string | null | undefined,
): string | null {
  if (!spec || !Array.isArray(spec.thinking_levels) || spec.thinking_levels.length === 0) {
    return null;
  }
  const clean = String(current ?? "").trim().toLowerCase();
  if (clean) {
    const matched = spec.thinking_levels.find((t) => t.value.toLowerCase() === clean);
    if (matched) return matched.value;
  }
  if (spec.default_thinking_level) {
    const defMatch = spec.thinking_levels.find(
      (t) => t.value.toLowerCase() === spec.default_thinking_level!.toLowerCase(),
    );
    if (defMatch) return defMatch.value;
  }
  const flagged = spec.thinking_levels.find((t) => t.is_default);
  return flagged ? flagged.value : spec.thinking_levels[0].value;
}

export function getThinkingOption(
  spec: TextModelCatalogItem | null | undefined,
  level: string | null | undefined,
): TextModelThinkingOption | null {
  if (!spec || !spec.thinking_levels.length) return null;
  const resolved = reconcileThinkingLevel(spec, level);
  if (!resolved) return null;
  return spec.thinking_levels.find((t) => t.value === resolved) ?? null;
}

export function formatModelShortName(
  modelId: string | null | undefined,
  catalog: readonly TextModelCatalogItem[] = FALLBACK_TEXT_MODELS,
): string {
  const canonical = canonicalizeTextModelId(modelId);
  if (!canonical) return "默认模型";
  const found = getModelThinkingSpec(canonical, catalog);
  if (found) return found.short_label;
  if (canonical === "deepseek-chat") return "DeepSeek Chat";
  if (canonical === "deepseek-reasoner") return "DeepSeek Reasoner";
  return canonical;
}

// ============================================================================
// Honest Atomic Token Metrics Formatters (Zero Fabricated Zeros, Explicit `tokens`)
// ============================================================================

function toNonNegIntOrNull(val: unknown): number | null {
  if (val === null || val === undefined || typeof val === "boolean") return null;
  if (typeof val === "string" && !val.trim()) return null;
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0) return null;
  return Math.round(n);
}

/**
 * Normalize provider usage from either Gemini (`promptTokenCount`...) or
 * OpenAI/UrbanDraw (`input_tokens`/`prompt_tokens`...) shapes.
 * Returns `null` if no numeric token counter was actually reported.
 */
export function normalizeTokenUsage(raw: unknown): TokenUsageMetrics | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const u = raw as Record<string, unknown>;
  const promptDetails =
    u.prompt_tokens_details && typeof u.prompt_tokens_details === "object"
      ? (u.prompt_tokens_details as Record<string, unknown>)
      : null;
  const compDetails =
    u.completion_tokens_details && typeof u.completion_tokens_details === "object"
      ? (u.completion_tokens_details as Record<string, unknown>)
      : null;

  const input_tokens =
    toNonNegIntOrNull(u.input_tokens) ??
    toNonNegIntOrNull(u.prompt_tokens) ??
    toNonNegIntOrNull(u.total_input_tokens) ??
    toNonNegIntOrNull(u.promptTokenCount);
  const cache_read_tokens =
    toNonNegIntOrNull(u.cache_read_tokens) ??
    toNonNegIntOrNull(u.cached_tokens) ??
    toNonNegIntOrNull(u.prompt_cache_hit_tokens) ??
    toNonNegIntOrNull(promptDetails?.cached_tokens) ??
    toNonNegIntOrNull(u.cachedContentTokenCount);
  const cache_write_tokens =
    toNonNegIntOrNull(u.cache_write_tokens) ??
    toNonNegIntOrNull(u.cache_creation_input_tokens) ??
    toNonNegIntOrNull(promptDetails?.cache_write_tokens);
  const thought_tokens =
    toNonNegIntOrNull(u.thought_tokens) ??
    toNonNegIntOrNull(u.reasoning_tokens) ??
    toNonNegIntOrNull(u.total_thought_tokens) ??
    toNonNegIntOrNull(compDetails?.reasoning_tokens) ??
    toNonNegIntOrNull(u.thoughtsTokenCount);
  const output_tokens =
    toNonNegIntOrNull(u.output_tokens) ??
    toNonNegIntOrNull(u.completion_tokens) ??
    toNonNegIntOrNull(u.total_output_tokens) ??
    toNonNegIntOrNull(u.candidatesTokenCount);
  const total_tokens =
    toNonNegIntOrNull(u.total_tokens) ?? toNonNegIntOrNull(u.totalTokenCount);

  if (
    input_tokens === null &&
    cache_read_tokens === null &&
    cache_write_tokens === null &&
    thought_tokens === null &&
    output_tokens === null &&
    total_tokens === null
  ) {
    return null;
  }
  return {
    input_tokens,
    cache_read_tokens,
    cache_write_tokens,
    thought_tokens,
    output_tokens,
    total_tokens,
  };
}

export function formatTokenMetric(label: string, count: number): string {
  const safe = Math.max(0, Math.round(count));
  return `${label} ${safe.toLocaleString("zh-CN")} tokens`;
}

export function formatTokenCountWithUnit(
  value: number | null | undefined,
  missingLabel = "未统计",
): string {
  const n = toNonNegIntOrNull(value);
  if (n === null) return missingLabel;
  return `${n.toLocaleString("zh-CN")} tokens`;
}

/**
 * Produce ordered atomic token metric chips (every single metric carries explicit `tokens`).
 * Omits `缓存` and `思考` when 0 or unreported; NEVER fabricates `0` when usage is omitted.
 */
export function formatTokenBreakdownParts(rawUsage: unknown): TokenMetricPart[] {
  const usage = normalizeTokenUsage(rawUsage);
  if (!usage) return [];

  const parts: TokenMetricPart[] = [];
  if (typeof usage.input_tokens === "number") {
    parts.push({
      key: "input",
      label: "输入",
      count: usage.input_tokens,
      text: formatTokenMetric("输入", usage.input_tokens),
    });
  }
  if (typeof usage.cache_read_tokens === "number" && usage.cache_read_tokens > 0) {
    parts.push({
      key: "cache",
      label: "缓存",
      count: usage.cache_read_tokens,
      text: formatTokenMetric("缓存", usage.cache_read_tokens),
    });
  }
  if (typeof usage.thought_tokens === "number" && usage.thought_tokens > 0) {
    parts.push({
      key: "thought",
      label: "思考",
      count: usage.thought_tokens,
      text: formatTokenMetric("思考", usage.thought_tokens),
    });
  }
  if (typeof usage.output_tokens === "number") {
    parts.push({
      key: "output",
      label: "输出",
      count: usage.output_tokens,
      text: formatTokenMetric("输出", usage.output_tokens),
    });
  }
  if (parts.length === 0 && typeof usage.total_tokens === "number") {
    parts.push({
      key: "total",
      label: "合计",
      count: usage.total_tokens,
      text: formatTokenMetric("合计", usage.total_tokens),
    });
  }
  return parts;
}

export function formatTokenBreakdownText(rawUsage: unknown): string {
  return formatTokenBreakdownParts(rawUsage)
    .map((p) => p.text)
    .join(" · ");
}

export function normalizeLegacyTokUnit(text: string): string {
  return String(text ?? "").replace(/(\d[\d,]*)\s*tok\b/gi, "$1 tokens");
}
