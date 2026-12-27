import assert from "node:assert/strict";
import test from "node:test";
import {
  canExportReportDocx,
  canTriggerPaidAiVideo,
  DELIVERY_SUBTABS,
  formatAiVideoCostSummary,
  formatDeckPreviewSummary,
  formatDocxComplianceBadge,
  isSafePngDataUrl,
  normalizeDeliverySubTab,
  REPORT_MODE_OPTIONS,
  resolveSafeDeckPreviewUrl,
  summarizeDossierReadiness,
} from "../src/features/harness/deliveryStudioLogic.ts";
import { WORKSTATION_CORE_TABS } from "../src/features/harness/workspaceState.ts";

test("delivery subtab normalization keeps WORKSTATION_CORE_TABS strictly at 3", () => {
  assert.equal(WORKSTATION_CORE_TABS.length, 3);
  assert.deepEqual(
    DELIVERY_SUBTABS.map(([id]) => id),
    ["s6", "reporting", "figures", "cartography"],
  );
  assert.equal(normalizeDeliverySubTab("s6"), "s6");
  assert.equal(normalizeDeliverySubTab("vector"), "s6");
  assert.equal(normalizeDeliverySubTab("reporting"), "reporting");
  assert.equal(normalizeDeliverySubTab("docx"), "reporting");
  assert.equal(normalizeDeliverySubTab("PPTX"), "reporting");
  assert.equal(normalizeDeliverySubTab("video"), "reporting");
  assert.equal(normalizeDeliverySubTab("figures"), "figures");
  assert.equal(normalizeDeliverySubTab("gallery"), "figures");
  assert.equal(normalizeDeliverySubTab("cartography"), "cartography");
  assert.equal(normalizeDeliverySubTab("control-sheet"), "cartography");
  assert.equal(normalizeDeliverySubTab("control_sheet"), "cartography");
  assert.equal(normalizeDeliverySubTab("street-section"), "cartography");
  assert.equal(normalizeDeliverySubTab("street_section"), "cartography");
  assert.equal(normalizeDeliverySubTab("elevation"), "cartography");
  assert.equal(normalizeDeliverySubTab("diagram"), "cartography");
  assert.equal(normalizeDeliverySubTab("unknown"), null);
});

test("summarizeDossierReadiness counts ready modules and measured metrics honestly", () => {
  const empty = summarizeDossierReadiness(null);
  assert.equal(empty.readyCount, 0);
  assert.equal(empty.totalCount, 7);
  assert.equal(empty.pct, 0);
  assert.equal(empty.metricCount, 0);

  const partial = summarizeDossierReadiness({
    dossier: {
      project_id: "demo",
      readiness: {
        workspace: true,
        diagnosis_s2: true,
        massing_s4: true,
        statutory_l4: false,
        scene_ir_l5b: true,
        negotiation_s5: false,
        stage11: false,
      },
      metric_receipt: {
        site_area_m2: 12000,
        far_a: 1.8,
        sunlight_min_hours: null,
        gvi_mean_pct: 22.5,
      },
    },
  });
  assert.equal(partial.readyCount, 4);
  assert.equal(partial.totalCount, 7);
  assert.equal(partial.pct, 57);
  assert.equal(partial.metricCount, 3);
  assert.equal(partial.pills.find((p) => p.key === "scene_ir_l5b")?.statusText, "已就绪");
  assert.equal(partial.pills.find((p) => p.key === "statutory_l4")?.statusText, "待补充");
});

test("report mode options and docx export consent gate", () => {
  assert.deepEqual(
    REPORT_MODE_OPTIONS.map((o) => o.id),
    ["deterministic", "ai_assisted"],
  );
  assert.equal(
    canExportReportDocx({ mode: "deterministic", allowRemoteSummary: false, publicDataConfirmed: false }),
    true,
  );
  assert.equal(
    canExportReportDocx({ mode: "ai_assisted", allowRemoteSummary: false, publicDataConfirmed: true }),
    false,
  );
  assert.equal(
    canExportReportDocx({ mode: "ai_assisted", allowRemoteSummary: true, publicDataConfirmed: true }),
    true,
  );
  assert.equal(
    canExportReportDocx({ mode: "deterministic", allowRemoteSummary: false, publicDataConfirmed: false, busy: true }),
    false,
  );
  assert.equal(formatDocxComplianceBadge(0, "GB 45438-2025"), "0 矛盾 · GB 45438-2025");
  assert.equal(formatDocxComplianceBadge(null), "0 矛盾 · GB 45438-2025");
});

test("deck preview enforces safe data:image/png;base64 URL and formats 8 slides", () => {
  const safePng = "data:image/png;base64,iVBORw0KGgo=";
  assert.equal(isSafePngDataUrl(safePng), true);
  assert.equal(isSafePngDataUrl("data:image/svg+xml;base64,PHN2Zz4="), false);
  assert.equal(isSafePngDataUrl("javascript:alert(1)"), false);
  assert.equal(isSafePngDataUrl("https://evil.example/a.png"), false);

  const unsafePreview = formatDeckPreviewSummary({
    slide_count: 8,
    preview_data_url: "javascript:alert(1)",
    slides_meta: [{ index: 1, title: "封面", layout: "cover" }],
  });
  assert.ok(unsafePreview);
  assert.equal(unsafePreview.hasSafeImage, false);
  assert.equal(unsafePreview.imageUrl, null);

  assert.equal(resolveSafeDeckPreviewUrl({ preview_png_b64: "iVBORw0KGgo=" }), safePng);

  const okPreview = formatDeckPreviewSummary({
    slide_count: 8,
    preview_data_url: safePng,
    slides_meta: [
      { slide_number: 1, title: "项目封面", layout: "cover" },
      { slide_number: 2, title: "核心 KPI", layout: "kpi_grid" },
    ],
    gb45438: { standard: "GB 45438-2025" },
  });
  assert.ok(okPreview);
  assert.equal(okPreview.hasSafeImage, true);
  assert.equal(okPreview.slideCount, 8);
  assert.equal(okPreview.slides.length, 2);
  assert.match(okPreview.caption, /GB 45438-2025/);
});

test("dual-track video cost formatting and confirm_paid_media safety guard", () => {
  assert.equal(formatAiVideoCostSummary(null), null);
  const cost = formatAiVideoCostSummary({
    model: "gemini-omni-1.2-flash",
    resolution: "720p",
    duration_sec: 5,
    total_tokens: 18000,
    estimated_cost_usd: 0.252,
    estimated_cost_cny: 1.827,
    fx_rate: 7.25,
  });
  assert.ok(cost);
  assert.equal(cost.specLabel, "720p · 5s");
  assert.equal(cost.cnyLabel, "¥1.8270");
  assert.match(cost.headline, /¥1\.8270/);

  const base = {
    confirmPaidMedia: true,
    allowRemoteSummary: true,
    publicDataConfirmed: true,
    prompt: "鸟瞰漫游镜头",
    hasEstimate: true,
    busy: false,
  };
  assert.equal(canTriggerPaidAiVideo(base), true);
  assert.equal(canTriggerPaidAiVideo({ ...base, confirmPaidMedia: false }), false);
  assert.equal(canTriggerPaidAiVideo({ ...base, allowRemoteSummary: false }), false);
  assert.equal(canTriggerPaidAiVideo({ ...base, publicDataConfirmed: false }), false);
  assert.equal(canTriggerPaidAiVideo({ ...base, hasEstimate: false }), false);
  assert.equal(canTriggerPaidAiVideo({ ...base, prompt: "   " }), false);
  assert.equal(canTriggerPaidAiVideo({ ...base, busy: true }), false);
});
