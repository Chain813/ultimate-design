import assert from "node:assert/strict";
import test from "node:test";
import {
  FALLBACK_TEXT_MODELS,
  canonicalizeTextModelId,
  formatModelShortName,
  formatTokenBreakdownParts,
  formatTokenBreakdownText,
  formatTokenCountWithUnit,
  formatTokenMetric,
  getModelThinkingSpec,
  normalizeLegacyTokUnit,
  normalizeTextModelCatalog,
  normalizeTokenUsage,
  reconcileThinkingLevel,
} from "../src/utils/textModelCatalog.ts";

test("bundled official catalog exposes exact per-model thinking tiers with zero fabrication", () => {
  assert.equal(FALLBACK_TEXT_MODELS.length, 11);

  const helium = getModelThinkingSpec("gemini-helium");
  assert.ok(helium);
  assert.equal(helium.thinking_control, "level");
  assert.equal(helium.default_thinking_level, "high");
  assert.deepEqual(
    helium.thinking_levels.map((t) => t.value),
    ["minimal", "low", "medium", "high", "xhigh"],
  );

  // Legacy alias resolves cleanly to gemini-helium
  assert.equal(canonicalizeTextModelId("gemini-4-hydrogen"), "gemini-helium");
  assert.equal(getModelThinkingSpec("gemini-4-hydrogen")?.id, "gemini-helium");

  // Neon: strictly 4 tiers (no minimal)
  const neon = getModelThinkingSpec("gemini-4-neon");
  assert.ok(neon);
  assert.equal(neon.default_thinking_level, "high");
  assert.deepEqual(
    neon.thinking_levels.map((t) => t.value),
    ["low", "medium", "high", "xhigh"],
  );

  // Carbon, 3.8 Flash, 3.1 Pro: strictly 3 tiers
  for (const [id, def] of [
    ["gemini-4-carbon", "medium"],
    ["gemini-3.8-flash", "medium"],
    ["gemini-3.1-pro-preview", "high"],
  ] as const) {
    const spec = getModelThinkingSpec(id);
    assert.ok(spec, id);
    assert.equal(spec.default_thinking_level, def);
    assert.deepEqual(
      spec.thinking_levels.map((t) => t.value),
      ["low", "medium", "high"],
    );
  }

  // 3.6 Flash, 3.5 Flash-Lite, 3.1 Flash-Lite, 3 Flash: strictly 4 tiers (no xhigh)
  for (const [id, def] of [
    ["gemini-3.6-flash", "medium"],
    ["gemini-3.5-flash-lite", "minimal"],
    ["gemini-3.1-flash-lite", "minimal"],
    ["gemini-3-flash-preview", "high"],
  ] as const) {
    const spec = getModelThinkingSpec(id);
    assert.ok(spec, id);
    assert.equal(spec.default_thinking_level, def);
    assert.deepEqual(
      spec.thinking_levels.map((t) => t.value),
      ["minimal", "low", "medium", "high"],
    );
  }

  // 2.5 Flash-Lite: strictly 2 authentic native budget modes
  const lite25 = getModelThinkingSpec("gemini-2.5-flash-lite");
  assert.ok(lite25);
  assert.equal(lite25.thinking_control, "budget");
  assert.equal(lite25.default_thinking_level, "off");
  assert.deepEqual(
    lite25.thinking_levels.map((t) => [t.value, t.label, t.wire_key, t.wire_value]),
    [
      ["off", "关闭", "thinkingBudget", 0],
      ["dynamic", "动态", "thinkingBudget", -1],
    ],
  );

  // DeepSeek Flash: 4 effort modes
  const ds = getModelThinkingSpec("deepseek-flash");
  assert.ok(ds);
  assert.equal(ds.thinking_control, "effort");
  assert.equal(ds.default_thinking_level, "high");
  assert.deepEqual(
    ds.thinking_levels.map((t) => t.value),
    ["none", "low", "high", "max"],
  );
});

test("reconcileThinkingLevel clamps safely on model switch and returns null for unknown/no-tier models", () => {
  const helium = getModelThinkingSpec("gemini-helium")!;
  const neon = getModelThinkingSpec("gemini-4-neon")!;
  const carbon = getModelThinkingSpec("gemini-4-carbon")!;
  const lite25 = getModelThinkingSpec("gemini-2.5-flash-lite")!;

  assert.equal(reconcileThinkingLevel(helium, "xhigh"), "xhigh");
  assert.equal(reconcileThinkingLevel(neon, "xhigh"), "xhigh");
  assert.equal(reconcileThinkingLevel(neon, "minimal"), "high"); // minimal forbidden on Neon -> default high
  assert.equal(reconcileThinkingLevel(carbon, "xhigh"), "medium"); // xhigh forbidden on Carbon -> default medium
  assert.equal(reconcileThinkingLevel(carbon, "low"), "low");
  assert.equal(reconcileThinkingLevel(lite25, "high"), "off"); // invalid level -> default off
  assert.equal(reconcileThinkingLevel(lite25, "dynamic"), "dynamic");

  // Unknown or custom model without official tiers returns null (zero fabricated tiers)
  assert.equal(getModelThinkingSpec("custom-local-llama"), null);
  assert.equal(reconcileThinkingLevel(null, "high"), null);
  assert.equal(formatModelShortName("gemini-4-neon"), "Gemini 4 Neon");
  assert.equal(formatModelShortName("custom-local-llama"), "custom-local-llama");

  // Live catalog normalization parses string billed_rmb_per_1m values from urban-draw/src/pricing.ts
  const merged = normalizeTextModelCatalog([
    {
      id: "gemini-4-neon",
      short_label: "Gemini 4 Neon",
      label: "Gemini 4 Neon",
      provider: "gemini",
      thinking_control: "level",
      default_thinking_level: "high",
      thinking_levels: neon.thinking_levels,
      billed_rmb_per_1m: { input: "28.50", input_cache_hit: "1.425", output: "142.50" },
    },
    {
      id: "gemini-5-preview-live",
      short_label: "Gemini 5 Live",
      label: "Gemini 5 Live",
      provider: "gemini",
      thinking_control: "level",
      default_thinking_level: "medium",
      thinking_levels: [
        {
          value: "low",
          label: "Low",
          desc: "快速",
          wire_key: "thinkingLevel",
          wire_value: "low",
          include_thoughts: true,
          is_default: false,
        },
        {
          value: "medium",
          label: "Medium",
          desc: "均衡",
          wire_key: "thinkingLevel",
          wire_value: "medium",
          include_thoughts: true,
          is_default: true,
        },
      ],
      billed_rmb_per_1m: { input: "19.80", input_cache_hit: "0.095", output: "99.00" },
    },
  ]);
  assert.equal(merged.length, 2);
  assert.equal(merged[0].id, "gemini-4-neon");
  assert.equal(merged[0].thinking_levels.length, 4);
  assert.deepEqual(merged[0].billed_rmb_per_1m, {
    input: 28.5,
    input_cache_hit: 1.425,
    output: 142.5,
  });
  assert.equal(merged[0].price_hint, "¥28.50 / ¥142.50 每百万 tokens（缓存 ¥1.43）");
  assert.equal(merged[1].id, "gemini-5-preview-live");
  assert.deepEqual(merged[1].billed_rmb_per_1m, {
    input: 19.8,
    input_cache_hit: 0.095,
    output: 99,
  });
  assert.equal(merged[1].price_hint, "¥19.80 / ¥99.00 每百万 tokens（缓存 ¥0.095）");
});

test("token metric formatters attach explicit tokens unit everywhere and never fabricate zero usage", () => {
  assert.equal(formatTokenMetric("输入", 238), "输入 238 tokens");
  assert.equal(formatTokenCountWithUnit(12345), "12,345 tokens");
  assert.equal(formatTokenCountWithUnit(null), "未统计");
  assert.equal(formatTokenCountWithUnit(undefined), "未统计");

  // Omitted usage -> empty parts (never fabricates 0 tokens)
  assert.equal(normalizeTokenUsage(null), null);
  assert.equal(normalizeTokenUsage({}), null);
  assert.deepEqual(formatTokenBreakdownParts(null), []);
  assert.equal(formatTokenBreakdownText({}), "");

  // OpenAI / UrbanDraw shape with cache + thought
  const parts = formatTokenBreakdownParts({
    input_tokens: 1200,
    cache_read_tokens: 450,
    thought_tokens: 320,
    output_tokens: 890,
  });
  assert.deepEqual(
    parts.map((p) => p.text),
    [
      "输入 1,200 tokens",
      "缓存 450 tokens",
      "思考 320 tokens",
      "输出 890 tokens",
    ],
  );
  assert.equal(
    formatTokenBreakdownText({
      promptTokenCount: 238,
      cachedContentTokenCount: 0,
      thoughtsTokenCount: 63,
      candidatesTokenCount: 19,
    }),
    "输入 238 tokens · 思考 63 tokens · 输出 19 tokens",
  );

  // Zero cache & zero thought are cleanly omitted
  assert.equal(
    formatTokenBreakdownText({
      prompt_tokens: 100,
      completion_tokens: 40,
      cached_tokens: 0,
      reasoning_tokens: 0,
    }),
    "输入 100 tokens · 输出 40 tokens",
  );

  // Legacy abbreviated `tok` normalizer
  assert.equal(
    normalizeLegacyTokUnit("估价 ¥0.31 · 输入 412 tok · 图像 1,120 tok"),
    "估价 ¥0.31 · 输入 412 tokens · 图像 1,120 tokens",
  );
});
