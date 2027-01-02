import assert from "node:assert/strict";
import test from "node:test";
import { resolveImageThinkingEstimate } from "../src/features/nanoBanana/thinkingPricing.ts";
import type { NanoBananaImageModel } from "../src/features/nanoBanana/types.ts";

function makeNb3(overrides: Partial<NanoBananaImageModel> = {}): NanoBananaImageModel {
  return {
    id: "gemini-nano-banana-3",
    label: "Nano Banana 3",
    short_label: "Nano Banana 3",
    tier: "flagship",
    resolutions: ["1K", "2K", "4K", "8K"],
    max_refs: 14,
    thinking_levels: ["minimal", "medium", "high"],
    default_thinking: "medium",
    capabilities: ["generate", "transparent", "layer_decompose", "upscale", "svg_layering"],
    pricing_usd: { "1K": 0.0336, "2K": 0.0504, "4K": 0.113, "8K": 0.3402 },
    pricing: {},
    tokens: { "1K": 1120, "2K": 1680, "4K": 3780, "8K": 11340 },
    supports_search_grounding: true,
    available: true,
    relay_allowed_sizes: ["1K", "2K", "4K", "8K"],
    relay_estimated_yuan: { "1K": "0.31", "2K": "0.45", "4K": "1.00", "8K": "2.97" },
    relay_prehold_micro: { "1K": 4500, "2K": 6500, "4K": 14000, "8K": 36000 },
    ...overrides,
  };
}

test("resolveImageThinkingEstimate prefers backend per-thinking maps when present", () => {
  const model = makeNb3({
    relay_estimated_yuan_by_thinking: {
      "1K": { minimal: "0.31", medium: "0.70", high: "0.99" },
    },
    relay_prehold_micro_by_thinking: {
      "1K": { minimal: 4500, medium: 8500, high: 11500 },
    },
    relay_prehold_micro_by_thinking_auto: {
      "1K": { minimal: 4500, medium: 8500, high: 28000 },
    },
  });

  const highOpaque = resolveImageThinkingEstimate({
    model,
    imageSize: "1K",
    thinkingLevel: "high",
    background: "opaque",
    imageMode: "generate",
  });
  assert.ok(highOpaque);
  assert.equal(highOpaque.source, "backend");
  assert.equal(highOpaque.estimatedYuan, "0.99");
  assert.equal(highOpaque.preholdMicro, 11500);
  assert.equal(highOpaque.preholdYuan, "1.15");
  assert.equal(highOpaque.isLayerDecomposeProtection, false);

  const highAuto = resolveImageThinkingEstimate({
    model,
    imageSize: "1K",
    thinkingLevel: "high",
    background: "auto",
    imageMode: "generate",
  });
  assert.ok(highAuto);
  assert.equal(highAuto.source, "backend");
  assert.equal(highAuto.preholdMicro, 28000);
  assert.equal(highAuto.preholdYuan, "2.80");
  assert.equal(highAuto.isLayerDecomposeProtection, true);
});

test("resolveImageThinkingEstimate fallback matches urban-draw computeDynamicPreholdMicro formula", () => {
  const nb3 = makeNb3();
  const minEst = resolveImageThinkingEstimate({
    model: nb3,
    imageSize: "1K",
    thinkingLevel: "minimal",
    background: "opaque",
    imageMode: "generate",
  });
  const medEst = resolveImageThinkingEstimate({
    model: nb3,
    imageSize: "1K",
    thinkingLevel: "medium",
    background: "opaque",
    imageMode: "generate",
  });
  const highOpaque = resolveImageThinkingEstimate({
    model: nb3,
    imageSize: "1K",
    thinkingLevel: "high",
    background: "opaque",
    imageMode: "generate",
  });
  const highAuto = resolveImageThinkingEstimate({
    model: nb3,
    imageSize: "1K",
    thinkingLevel: "high",
    background: "auto",
    imageMode: "generate",
  });
  assert.ok(minEst && medEst && highOpaque && highAuto);
  assert.equal(minEst.source, "formula");
  assert.equal(minEst.estimatedYuan, "0.30");
  assert.equal(minEst.preholdMicro, 4500);
  assert.equal(medEst.estimatedYuan, "0.69");
  assert.equal(medEst.preholdMicro, 8500);
  assert.equal(highOpaque.estimatedYuan, "0.99");
  assert.equal(highOpaque.preholdMicro, 11500);
  assert.equal(highAuto.preholdMicro, 28000);
  assert.equal(highAuto.isLayerDecomposeProtection, true);
  assert.ok(minEst.preholdMicro < medEst.preholdMicro);
  assert.ok(medEst.preholdMicro < highOpaque.preholdMicro);
  assert.ok(highOpaque.preholdMicro < highAuto.preholdMicro);

  // svg_layering never triggers 6x layer decompose protection
  const svgHighAuto = resolveImageThinkingEstimate({
    model: nb3,
    imageSize: "1K",
    thinkingLevel: "high",
    background: "auto",
    imageMode: "svg_layering",
  });
  assert.ok(svgHighAuto);
  assert.equal(svgHighAuto.isLayerDecomposeProtection, false);
  assert.equal(svgHighAuto.preholdMicro, 11500);
});

test("resolveImageThinkingEstimate handles 3.1-flash-lite-image and unavailable models safely", () => {
  const lite: NanoBananaImageModel = {
    id: "gemini-3.1-flash-lite-image",
    label: "Nano Banana 2 Lite",
    short_label: "Nano Banana 2 Lite",
    tier: "lite",
    resolutions: ["1K"],
    max_refs: 14,
    thinking_levels: ["minimal", "high"],
    default_thinking: "minimal",
    capabilities: ["generate"],
    pricing_usd: { "1K": 0.0336 },
    pricing: {},
    tokens: { "1K": 1120 },
    supports_search_grounding: false,
    available: true,
    relay_allowed_sizes: ["1K"],
    relay_estimated_yuan: { "1K": "0.30" },
    relay_prehold_micro: { "1K": 4000 },
  };
  const liteMed = resolveImageThinkingEstimate({
    model: lite,
    imageSize: "1K",
    thinkingLevel: "medium",
    background: "auto",
    imageMode: "generate",
  });
  assert.ok(liteMed);
  // Clamps unsupported "medium" back to default "minimal"
  assert.equal(liteMed.thoughtTokens, 0);
  assert.equal(liteMed.preholdMicro, 4000);
  assert.equal(liteMed.isLayerDecomposeProtection, false);

  const liteHigh = resolveImageThinkingEstimate({
    model: lite,
    imageSize: "1K",
    thinkingLevel: "high",
    background: "auto",
    imageMode: "generate",
  });
  assert.ok(liteHigh);
  assert.equal(liteHigh.thoughtTokens, 10500);
  assert.equal(liteHigh.estimatedYuan, "0.43");
  assert.ok(liteHigh.preholdMicro > liteMed.preholdMicro);

  // Unavailable model returns null
  assert.equal(
    resolveImageThinkingEstimate({
      model: { ...lite, available: false },
      imageSize: "1K",
      thinkingLevel: "minimal",
      background: "auto",
      imageMode: "generate",
    }),
    null,
  );
});
