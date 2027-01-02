/**
 * Thinking-level image cost & dynamic prehold helpers mirroring
 * `urban-draw/src/pricing.ts` (`calculateTokenBilling` & `computeDynamicPreholdMicro`).
 *
 * Official unit rates, FX (7.25), and profit margin (20%) are preserved strictly verbatim.
 * Prefers backend-provided `relay_estimated_yuan_by_thinking` /
 * `relay_prehold_micro_by_thinking` / `relay_prehold_micro_by_thinking_auto`
 * whenever present, falling back to the exact matching integer formula otherwise.
 */

import type { ImageStudioMode, NanoBananaImageModel } from "./types";

export type ImageThinkingLevel = "minimal" | "medium" | "high";
export type ImageBackgroundMode = "auto" | "opaque" | "transparent";

const MICRO_PER_YUAN = 10_000;
const USD_TO_CNY = 7.25;
const PROFIT_MARGIN = 0.2;
const POSITIVE_YUAN_RE = /^(0|[1-9]\d{0,11})(?:\.\d{1,4})?$/;

const THOUGHT_TOKENS_BY_LEVEL: Record<ImageThinkingLevel, number> = {
  minimal: 0,
  medium: 6_000,
  high: 10_500,
};

interface ModelBillingSpec {
  inputUsdPer1M: number;
  outputTextUsdPer1M: number;
  outputImageUsdPer1M: number;
  standardImageTokens: Record<string, number>;
  preholdMicro: Record<string, number>;
}

const FALLBACK_BILLING_SPECS: Readonly<Record<string, ModelBillingSpec>> = {
  "gemini-nano-banana-3": {
    inputUsdPer1M: 1.5,
    outputTextUsdPer1M: 7.5,
    outputImageUsdPer1M: 30.0,
    standardImageTokens: { "1K": 1120, "2K": 1680, "4K": 3780, "8K": 11340 },
    preholdMicro: { "1K": 4500, "2K": 6500, "4K": 14000, "8K": 36000 },
  },
  "gemini-3.1-flash-lite-image": {
    inputUsdPer1M: 0.25,
    outputTextUsdPer1M: 1.5,
    outputImageUsdPer1M: 30.0,
    standardImageTokens: { "1K": 1120 },
    preholdMicro: { "1K": 4000 },
  },
};

export function parsePositiveYuan(raw: unknown): number | null {
  if (typeof raw !== "string" || !POSITIVE_YUAN_RE.test(raw)) return null;
  const val = Number(raw);
  return Number.isFinite(val) && val > 0 ? val : null;
}

export function formatMicroYuan(micro: number, decimals = 2): string {
  const safe = Math.max(0, Math.round(micro));
  const yuan = safe / MICRO_PER_YUAN;
  return yuan.toFixed(decimals);
}

function isPositiveSafeInt(raw: unknown): raw is number {
  return typeof raw === "number" && Number.isSafeInteger(raw) && raw > 0;
}

export interface ImageThinkingEstimate {
  estimatedYuan: string;
  preholdMicro: number;
  preholdYuan: string;
  thoughtTokens: number;
  isLayerDecomposeProtection: boolean;
  source: "backend" | "formula";
}

function resolveEffectiveThinkingLevel(
  model: NanoBananaImageModel,
  thinkingLevel: ImageThinkingLevel,
): ImageThinkingLevel {
  const levels = model.thinking_levels ?? [];
  if (levels.includes(thinkingLevel)) return thinkingLevel;
  const def = model.default_thinking_level || model.default_thinking;
  if (def && levels.includes(def)) {
    return def as ImageThinkingLevel;
  }
  if (levels.length > 0) return levels[0] as ImageThinkingLevel;
  return "minimal";
}

/**
 * Compute exact reference estimate & dynamic prehold amount for the selected
 * image model, resolution, thinking level, background mode, and studio mode.
 * Returns `null` when the model lacks a verified relay base price for `imageSize`.
 */
export function resolveImageThinkingEstimate(params: {
  model: NanoBananaImageModel | null | undefined;
  imageSize: string;
  thinkingLevel: ImageThinkingLevel;
  background: ImageBackgroundMode;
  imageMode: ImageStudioMode;
}): ImageThinkingEstimate | null {
  const { model, imageSize, thinkingLevel, background, imageMode } = params;
  if (!model || model.available !== true) return null;

  const allowedSizes = model.relay_allowed_sizes ?? [];
  if (!allowedSizes.includes(imageSize)) return null;

  const baseEstRaw = model.relay_estimated_yuan?.[imageSize];
  if (parsePositiveYuan(baseEstRaw) === null) return null;

  const effectiveLevel = resolveEffectiveThinkingLevel(model, thinkingLevel);
  const thoughtTokens = THOUGHT_TOKENS_BY_LEVEL[effectiveLevel] ?? 0;

  const isLayerDecomposeProtection =
    model.id === "gemini-nano-banana-3" &&
    imageMode !== "svg_layering" &&
    imageMode !== "upscale" &&
    background === "auto" &&
    effectiveLevel === "high";

  const useAutoMap =
    background === "auto" && imageMode !== "svg_layering" && imageMode !== "upscale";

  const backendEstRaw = model.relay_estimated_yuan_by_thinking?.[imageSize]?.[effectiveLevel];
  const backendEstValid = parsePositiveYuan(backendEstRaw) !== null ? backendEstRaw : null;

  const backendHoldAuto =
    model.relay_prehold_micro_by_thinking_auto?.[imageSize]?.[effectiveLevel];
  const backendHoldStd =
    model.relay_prehold_micro_by_thinking?.[imageSize]?.[effectiveLevel];
  const backendHold = useAutoMap
    ? isPositiveSafeInt(backendHoldAuto)
      ? backendHoldAuto
      : null
    : isPositiveSafeInt(backendHoldStd)
      ? backendHoldStd
      : null;

  if (backendEstValid && backendHold !== null) {
    return {
      estimatedYuan: backendEstValid,
      preholdMicro: backendHold,
      preholdYuan: formatMicroYuan(backendHold, 2),
      thoughtTokens,
      isLayerDecomposeProtection,
      source: "backend",
    };
  }

  const spec = FALLBACK_BILLING_SPECS[model.id];
  if (!spec) {
    const fallbackHold = model.relay_prehold_micro?.[imageSize];
    if (!isPositiveSafeInt(fallbackHold)) return null;
    return {
      estimatedYuan: backendEstValid ?? String(baseEstRaw),
      preholdMicro: fallbackHold,
      preholdYuan: formatMicroYuan(fallbackHold, 2),
      thoughtTokens,
      isLayerDecomposeProtection,
      source: "backend",
    };
  }

  const stdImgTokens = spec.standardImageTokens[imageSize] ?? model.tokens?.[imageSize] ?? 1120;

  // Estimate formula matching urban-draw getPublicModelCatalog / calculateTokenBilling
  const officialUsd =
    (600 * spec.inputUsdPer1M +
      (40 + thoughtTokens) * spec.outputTextUsdPer1M +
      stdImgTokens * spec.outputImageUsdPer1M) /
    1_000_000;
  const estMicro = Math.max(
    1,
    Math.ceil(officialUsd * USD_TO_CNY * MICRO_PER_YUAN * (1 + PROFIT_MARGIN)),
  );
  const estimatedYuan = backendEstValid ?? formatMicroYuan(estMicro, 2);

  // Prehold formula matching urban-draw computeDynamicPreholdMicro
  let basePrehold =
    isPositiveSafeInt(model.relay_prehold_micro?.[imageSize])
      ? model.relay_prehold_micro![imageSize]
      : spec.preholdMicro[imageSize] ?? 4500;

  if (isLayerDecomposeProtection) {
    const sixLayerUsd = (6 * stdImgTokens * spec.outputImageUsdPer1M) / 1_000_000;
    const sixLayerMicro = sixLayerUsd * USD_TO_CNY * MICRO_PER_YUAN * (1 + PROFIT_MARGIN) * 1.15;
    basePrehold = Math.max(basePrehold, Math.ceil(sixLayerMicro / 1000) * 1000);
  }

  let extraMicro = 0;
  if (effectiveLevel === "high") {
    const thinkUsd = (10_500 * spec.outputTextUsdPer1M) / 1_000_000;
    extraMicro += Math.ceil(thinkUsd * USD_TO_CNY * MICRO_PER_YUAN * (1 + PROFIT_MARGIN));
  } else if (effectiveLevel === "medium") {
    const thinkUsd = (6_000 * spec.outputTextUsdPer1M) / 1_000_000;
    extraMicro += Math.ceil(thinkUsd * USD_TO_CNY * MICRO_PER_YUAN * (1 + PROFIT_MARGIN));
  }

  const computedHold =
    extraMicro > 0 ? Math.ceil((basePrehold + extraMicro) / 500) * 500 : basePrehold;
  const finalHold = backendHold ?? computedHold;

  return {
    estimatedYuan,
    preholdMicro: finalHold,
    preholdYuan: formatMicroYuan(finalHold, 2),
    thoughtTokens,
    isLayerDecomposeProtection,
    source: "formula",
  };
}
