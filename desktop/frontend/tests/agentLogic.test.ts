import assert from "node:assert/strict";
import test from "node:test";
import {
  AGENT_ENHANCER_KEYS,
  AGENT_MODE_OPTIONS,
  AGENT_MODEL_OPTIONS,
  AGENT_PERMISSION_OPTIONS,
  AGENT_PROVIDER_OPTIONS,
  DEFAULT_AGENT_MODE,
  DEFAULT_AGENT_MODEL,
  agentStatusMeta,
  appendUserGoalToState,
  countLoadedTools,
  createInitialAgentStreamState,
  defaultModelForProvider,
  formatAgentCostMeter,
  getAgentNoticeBanner,
  guardDecisionLabel,
  hydrateAgentStreamStateFromSession,
  mergeAgentOverlays,
  modelsForProvider,
  packDisplayName,
  pendingApprovalsList,
  reduceAgentStreamEvent,
  riskBadgeMeta,
  supportsVisionModel,
  takePendingAgentPrompt,
} from "../src/features/harness/agentLogic.ts";

test("L5-A provider & model options strictly exclude ollama_local and default to gemini-helium", () => {
  const providerIds = AGENT_PROVIDER_OPTIONS.map((p) => p.value);
  assert.deepEqual(providerIds, [
    "auto",
    "gemini_direct",
    "urbandraw_relay",
    "deepseek",
    "custom_openai",
  ]);
  for (const p of AGENT_PROVIDER_OPTIONS) {
    assert.doesNotMatch(p.value, /ollama/i);
    assert.doesNotMatch(p.label, /ollama/i);
    assert.doesNotMatch(p.description, /ollama/i);
  }
  assert.equal(DEFAULT_AGENT_MODEL, "gemini-helium");
  assert.equal(defaultModelForProvider("auto"), "gemini-helium");
  assert.equal(defaultModelForProvider("gemini_direct"), "gemini-helium");
  assert.equal(defaultModelForProvider("urbandraw_relay"), "gemini-helium");
  assert.equal(defaultModelForProvider("deepseek"), "deepseek-chat");
  assert.equal(defaultModelForProvider("custom_openai"), "");

  assert.equal(supportsVisionModel("gemini_direct", "gemini-helium"), true);
  assert.equal(supportsVisionModel("urbandraw_relay", "gemini-4-neon"), true);
  assert.equal(supportsVisionModel("urbandraw_relay", "deepseek-flash"), false);
  assert.equal(supportsVisionModel("deepseek", "deepseek-flash"), false);
  assert.equal(supportsVisionModel("deepseek", "deepseek-chat"), false);

  const geminiModels = modelsForProvider("gemini_direct").map((m) => m.value);
  assert.deepEqual(geminiModels, ["gemini-helium", "gemini-4-neon", "gemini-4-carbon"]);
  assert.ok(modelsForProvider("auto").some((m) => m.value === "deepseek-flash"));
  assert.ok(modelsForProvider("urbandraw_relay").some((m) => m.value === "deepseek-flash"));
  assert.ok(modelsForProvider("deepseek").some((m) => m.value === "deepseek-flash"));
  assert.ok(AGENT_MODEL_OPTIONS.some((m) => m.value === "deepseek-chat"));
  assert.equal(modelsForProvider("custom_openai").length, 0);

  assert.deepEqual(
    AGENT_MODE_OPTIONS.map((m) => m.value),
    ["general", "urban_renewal", "parcel_massing", "rural_village"],
  );
  assert.deepEqual(
    AGENT_PERMISSION_OPTIONS.map((p) => p.value),
    ["balanced", "read_only", "auto_sandbox"],
  );
  assert.deepEqual(AGENT_ENHANCER_KEYS, [
    "momepy",
    "ladybug_core",
    "pyswmm",
    "osmnx",
    "transbigdata",
  ]);
});

test("risk badges, guard labels, status meta, and cost meter format accurately", () => {
  assert.equal(riskBadgeMeta("read_only").label, "只读");
  assert.equal(riskBadgeMeta("read_only").tone, "ok");
  assert.equal(riskBadgeMeta("proposal_write").label, "方案写入");
  assert.equal(riskBadgeMeta("external_write").label, "外部写入");
  assert.equal(riskBadgeMeta("paid_media").label, "付费媒体");

  assert.equal(guardDecisionLabel("approve"), "允许执行");
  assert.equal(guardDecisionLabel("ask"), "需人工审批");
  assert.equal(guardDecisionLabel("deny"), "策略拦截");

  assert.equal(agentStatusMeta("waiting_approval").label, "待人工审批");
  assert.equal(agentStatusMeta("paused_doom_loop").label, "循环熔断暂停");
  assert.equal(agentStatusMeta("waiting_continue").label, "已软暂停");
  assert.equal(agentStatusMeta("completed").label, "已完成");

  const m0 = formatAgentCostMeter(0, 0);
  assert.equal(m0.display, "0 tokens · ¥0.0000");
  assert.equal(m0.overSoftBudget, false);

  const m1 = formatAgentCostMeter(12450.6, 0.08124, 0.05);
  assert.equal(m1.tokensText, "12,451");
  assert.equal(m1.costText, "¥0.0812");
  assert.equal(m1.display, "12,451 tokens · ¥0.0812");
  assert.equal(m1.overSoftBudget, true);

  const mMissing = formatAgentCostMeter(null, undefined);
  assert.equal(mMissing.display, "0 tokens · ¥0.0000");
});

test("SSE reducer handles full autonomous turn lifecycle including approval, overlay, compaction, and soft pause", () => {
  let state = createInitialAgentStreamState();
  state = appendUserGoalToState(state, "优化地块体块以满足日照与消防规范");
  state = reduceAgentStreamEvent(state, {
    type: "turn_start",
    data: { turn_index: 1, loaded_packs: ["pack_meta", "pack_editing_massing"] },
  });
  state = reduceAgentStreamEvent(state, {
    type: "assistant_delta",
    data: { delta: "先校核" },
  });
  state = reduceAgentStreamEvent(state, {
    type: "assistant_delta",
    data: { delta: "体块方案。" },
  });
  state = reduceAgentStreamEvent(state, {
    type: "tool_call",
    data: {
      call_id: "call_1",
      tool_name: "check_sunlight_and_fire",
      pack_id: "pack_statutory",
      risk_level: "read_only",
      arguments: { parcel_id: "P-01" },
    },
  });
  state = reduceAgentStreamEvent(state, {
    type: "approval_required",
    data: {
      approval_id: "appr_1",
      call_id: "call_2",
      tool_name: "save_s4_massing_study",
      risk_level: "proposal_write",
      preview_summary: "保存优化后的体块方案至独立提案库",
      estimated_cost_cny: 0,
    },
  });
  assert.equal(state.status, "waiting_approval");
  assert.equal(pendingApprovalsList(state).length, 1);

  state = reduceAgentStreamEvent(state, {
    type: "tool_result",
    data: {
      call_id: "call_2",
      tool_name: "save_s4_massing_study",
      status: "ok",
      guard_decision: "approve",
      receipt_id: "rcpt_save_01",
      duration_ms: 142,
      result_summary: { saved: true },
    },
  });
  assert.equal(pendingApprovalsList(state).length, 0);
  assert.equal(state.toolCalls.call_2.receipt_id, "rcpt_save_01");

  state = reduceAgentStreamEvent(state, {
    type: "overlay_update",
    data: {
      overlay_geojson: {
        type: "FeatureCollection",
        features: [
          {
            type: "Feature",
            geometry: { type: "Point", coordinates: [116.4, 39.9] },
            properties: { feature_ref: "P-01", status: "ok" },
          },
        ],
      },
    },
  });
  assert.equal(state.overlayGeoJson?.features.length, 1);

  state = reduceAgentStreamEvent(state, {
    type: "compaction",
    data: { retained_receipts: 4 },
  });
  assert.equal(state.compactionCount, 1);
  assert.equal(getAgentNoticeBanner(state)?.kind, "compaction");

  state = reduceAgentStreamEvent(state, {
    type: "soft_pause",
    data: { message: "已达软预算提醒", total_tokens: 8000, total_cost_cny: 0.05 },
  });
  assert.equal(state.status, "waiting_continue");
  assert.equal(getAgentNoticeBanner(state)?.kind, "soft_pause");

  state = reduceAgentStreamEvent(state, {
    type: "turn_complete",
    data: {
      status: "completed",
      turn_count: 3,
      total_tokens: 12000,
      total_cost_cny: 0.064,
    },
  });
  assert.equal(state.status, "completed");
  assert.equal(state.turnCount, 3);
  assert.equal(state.totalTokens, 12000);
  assert.equal(state.totalCostCny, 0.064);
  const assistantItem = state.timeline.find((i) => i.kind === "assistant_message");
  assert.ok(assistantItem && assistantItem.kind === "assistant_message");
  assert.equal(assistantItem.content, "先校核体块方案。");
  assert.equal(assistantItem.streaming, false);
});

test("SSE reducer handles doom loop pause and error events cleanly", () => {
  let state = createInitialAgentStreamState();
  state = reduceAgentStreamEvent(state, {
    type: "turn_complete",
    data: { status: "paused_doom_loop", reason: "连续 3 次重复调用无进展" },
  });
  assert.equal(state.status, "paused_doom_loop");
  assert.equal(getAgentNoticeBanner(state)?.kind, "doom_loop");
  assert.match(getAgentNoticeBanner(state)?.message ?? "", /连续 3 次/);

  state = reduceAgentStreamEvent(state, {
    type: "error",
    data: { message: "网络中断" },
  });
  assert.equal(state.status, "failed");
  assert.equal(state.lastError, "网络中断");
});

test("mergeAgentOverlays deduplicates by feature_ref and countLoadedTools counts active packs", () => {
  const first = mergeAgentOverlays(null, {
    type: "FeatureCollection",
    features: [
      { type: "Feature", geometry: { type: "Point", coordinates: [116.4, 39.9] }, properties: { feature_ref: "A", v: 1 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [116.41, 39.91] }, properties: { feature_ref: "B", v: 1 } },
    ],
  });
  const second = mergeAgentOverlays(first, {
    type: "FeatureCollection",
    features: [
      { type: "Feature", geometry: { type: "Point", coordinates: [116.4, 39.9] }, properties: { feature_ref: "A", v: 2 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [116.42, 39.92] }, properties: { feature_ref: "C", v: 1 } },
    ],
  });
  assert.equal(second?.features.length, 3);
  const featA = second?.features.find((f) => f.properties?.feature_ref === "A");
  assert.equal(featA?.properties?.v, 2);

  const counts = countLoadedTools(
    [
      { pack_id: "pack_meta", tool_count: 2 },
      { pack_id: "pack_perception", tool_count: 6 },
      { pack_id: "pack_statutory", tool_count: 7 },
    ],
    ["pack_meta", "pack_perception"],
    37,
  );
  assert.deepEqual(counts, { loadedCount: 8, totalCount: 37 });
  assert.equal(packDisplayName("pack_statutory"), "法定校核");
});

import {
  formatTurnStepSummary,
  normalizeAgentTurns,
} from "../src/features/harness/turnTimeline.ts";

test("ui_action and interactive_card SSE events reduce cleanly and normalize into turns", () => {
  let state = appendUserGoalToState(createInitialAgentStreamState(), "帮我从零开始长春片区规划");
  state = reduceAgentStreamEvent(state, {
    type: "ui_action",
    data: {
      action_id: "act-draw-1",
      kind: "open_redline_drawer",
      label: "在地图上绘制红线",
      primary: true,
      params: { zoom: 15 },
    },
  });
  // Duplicate action_id should be ignored
  state = reduceAgentStreamEvent(state, {
    type: "ui_action",
    data: {
      action_id: "act-draw-1",
      kind: "open_redline_drawer",
      label: "在地图上绘制红线",
    },
  });
  // Invalid kind should be ignored
  state = reduceAgentStreamEvent(state, {
    type: "ui_action",
    data: { kind: "arbitrary_exec", label: "无效动作" },
  });
  state = reduceAgentStreamEvent(state, {
    type: "interactive_card",
    data: {
      card_id: "card-m1",
      card_type: "prerequisite_blocker",
      severity: "warning",
      title: "尚未划定研究红线",
      summary: "请先在地图上绘制红线或导入 DXF/SHP 边界文件。",
      missing_milestone: "M1_REDLINE_VERIFIED",
      actions: [
        { kind: "open_redline_drawer", label: "在地图上画红线", primary: true },
        { kind: "import_layer", label: "导入边界文件", params: { layer: "boundary" } },
      ],
    },
  });
  // Duplicate card_id should be ignored
  state = reduceAgentStreamEvent(state, {
    type: "interactive_card",
    data: {
      card_id: "card-m1",
      title: "尚未划定研究红线",
      summary: "重复卡片",
      actions: [],
    },
  });

  const turns = normalizeAgentTurns(state);
  assert.equal(turns.length, 1);
  const uiActions = turns[0].events.filter((e) => e.type === "ui_action");
  const cards = turns[0].events.filter((e) => e.type === "interactive_card");
  assert.equal(uiActions.length, 1);
  assert.equal(cards.length, 1);
  if (uiActions[0].type === "ui_action") {
    assert.equal(uiActions[0].action.kind, "open_redline_drawer");
    assert.equal(uiActions[0].action.primary, true);
  }
  if (cards[0].type === "interactive_card") {
    assert.equal(cards[0].card.title, "尚未划定研究红线");
    assert.equal(cards[0].card.actions.length, 2);
  }
  assert.equal(riskBadgeMeta("workspace_write").label, "工程写入");
  assert.equal(packDisplayName("pack_workspace_bootstrap"), "工程建库");
  assert.ok(formatTurnStepSummary(turns[0]).length > 0);
});

test("DEFAULT_AGENT_MODE is general and takePendingAgentPrompt queues prompts until pane is active and idle", () => {
  assert.equal(DEFAULT_AGENT_MODE, "general");

  const queued = { text: "  请根据红线拉取周边 OSM 底图  ", nonce: 42 };
  // Held while pane is inactive (e.g. click came from Inspector/Overview before mount/tab switch)
  assert.equal(
    takePendingAgentPrompt(queued, { active: false, streaming: false, busy: false, lastConsumedNonce: null }),
    null,
  );
  // Held while streaming or busy
  assert.equal(
    takePendingAgentPrompt(queued, { active: true, streaming: true, busy: false, lastConsumedNonce: null }),
    null,
  );
  assert.equal(
    takePendingAgentPrompt(queued, { active: true, streaming: false, busy: true, lastConsumedNonce: null }),
    null,
  );
  // Drained once active and idle
  const consumed = takePendingAgentPrompt(queued, {
    active: true,
    streaming: false,
    busy: false,
    lastConsumedNonce: null,
  });
  assert.deepEqual(consumed, { text: "请根据红线拉取周边 OSM 底图", nonce: 42 });
  // Never double-submitted for the same nonce
  assert.equal(
    takePendingAgentPrompt(queued, { active: true, streaming: false, busy: false, lastConsumedNonce: 42 }),
    null,
  );
});

test("hydrateAgentStreamStateFromSession restores messages, tool calls, approvals, and overlays", () => {
  const hydrated = hydrateAgentStreamStateFromSession({
    status: "waiting_approval",
    turn_count: 2,
    total_tokens: 1500,
    total_cost_cny: 0.012,
    loaded_packs: ["pack_meta", "pack_editing_massing"],
    messages: [{ msg_id: "m1", role: "user", content: "核查地块" }],
    tool_calls: [
      {
        call_id: "c1",
        tool_name: "save_s4_massing_study",
        risk_level: "proposal_write",
        status: "waiting_approval",
        guard_decision: "ask",
      },
    ],
    pending_approvals: [
      {
        approval_id: "a1",
        call_id: "c1",
        tool_name: "save_s4_massing_study",
        risk_level: "proposal_write",
        status: "pending",
        preview_summary: "保存提案",
      },
    ],
  });
  assert.equal(hydrated.status, "waiting_approval");
  assert.equal(hydrated.totalTokens, 1500);
  assert.equal(pendingApprovalsList(hydrated).length, 1);
  assert.equal(hydrated.toolCalls.c1.tool_name, "save_s4_massing_study");
});
