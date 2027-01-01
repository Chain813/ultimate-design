import assert from "node:assert/strict";
import test from "node:test";
import {
  appendUserGoalToState,
  createInitialAgentStreamState,
  reduceAgentStreamEvent,
} from "../src/features/harness/agentLogic.ts";
import { formatTurnStepSummary, normalizeAgentTurns } from "../src/features/harness/turnTimeline.ts";

test("normalizeAgentTurns groups user prompt, tool calls, inline approvals, flat assistant output, and extracted artifacts", () => {
  let state = appendUserGoalToState(createInitialAgentStreamState(), "核查地块日照并生成HTML报告");

  state = reduceAgentStreamEvent(state, {
    type: "tool_call",
    data: {
      call_id: "c1",
      tool_name: "sunlight_fire_solver",
      risk_level: "read_only",
    },
  });
  state = reduceAgentStreamEvent(state, {
    type: "tool_result",
    data: {
      call_id: "c1",
      tool_name: "sunlight_fire_solver",
      status: "ok",
      duration_ms: 1500,
      receipt_id: "rcpt-1",
      summary: {
        title: "日照分析报告",
        html: "<h1>日照达标</h1><p>冬至日满窗日照 2.5h</p>",
      },
    },
  });
  state = reduceAgentStreamEvent(state, {
    type: "approval_required",
    data: {
      approval_id: "ap-1",
      call_id: "c2",
      tool_name: "save_massing_proposal",
      risk_level: "proposal_write",
      preview_summary: "写入提案库",
      estimated_cost_cny: 0.025,
    },
  });
  state = reduceAgentStreamEvent(state, {
    type: "assistant_delta",
    data: {
      delta: "日照核查通过，已生成报告并等待体块写入审批。",
    },
  });

  const turns = normalizeAgentTurns(state);
  assert.equal(turns.length, 1);
  const [turn] = turns;
  assert.equal(turn.userPrompt, "核查地块日照并生成HTML报告");
  assert.equal(turn.toolCount, 1);
  assert.equal(turn.durationMs, 1500);
  assert.equal(turn.status, "awaiting_approval");

  const types = turn.events.map((e) => e.type);
  assert.ok(types.includes("tool"));
  assert.ok(types.includes("artifact"));
  assert.ok(types.includes("approval"));
  assert.ok(types.includes("assistant"));

  const artifact = turn.events.find((e) => e.type === "artifact");
  assert.ok(artifact && artifact.type === "artifact");
  assert.equal(artifact.mimeType, "text/html");
  assert.equal(artifact.title, "日照分析报告");

  const summaryText = formatTurnStepSummary(turn);
  assert.match(summaryText, /已运行 1\.5s/);
  assert.match(summaryText, /调用 1 个求解器\/工具/);
});

test("thought and thought_delta events coalesce into collapsed turn thought entries", () => {
  let state = appendUserGoalToState(createInitialAgentStreamState(), "推演地块容积率");
  state = reduceAgentStreamEvent(state, {
    type: "thought_delta",
    data: { delta: "先核查日照约束，" },
  });
  state = reduceAgentStreamEvent(state, {
    type: "thought_delta",
    data: { delta: "再比选塔楼布局。", duration_ms: 800 },
  });
  state = reduceAgentStreamEvent(state, {
    type: "assistant_delta",
    data: { delta: "建议容积率控制在 2.4。" },
  });

  const turns = normalizeAgentTurns(state);
  assert.equal(turns.length, 1);
  const thought = turns[0].events.find((e) => e.type === "thought");
  assert.ok(thought && thought.type === "thought");
  assert.equal(thought.text, "先核查日照约束，再比选塔楼布局。");
  assert.equal(thought.durationMs, 800);
  assert.match(formatTurnStepSummary(turns[0]), /思考过程/);
});
