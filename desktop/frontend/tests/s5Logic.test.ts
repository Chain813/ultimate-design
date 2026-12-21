import assert from "node:assert/strict";
import test from "node:test";
import { demandStatusText, formatAttributionSummary, isMcpWriteDenied } from "../src/features/harness/s5Logic.ts";

test("demandStatusText maps negotiation statuses cleanly", () => {
  assert.equal(demandStatusText("addressed"), "已响应");
  assert.equal(demandStatusText("conflict"), "冲突");
  assert.equal(demandStatusText("unaddressed"), "未响应");
});

test("formatAttributionSummary never invents percentages when 0 actions exist", () => {
  assert.match(
    formatAttributionSummary({
      status: "ok", project_id: "p1", template_id: null,
      attribution: { total_actions: 0, human_count: 0, ai_edited_count: 0, ai_count: 0, human_pct: null, ai_edited_pct: null, ai_pct: null, status: "insufficient_data" },
      completed_skills: [], missing_template_skills: [], field_evidence_count: 0, policy_violations: [], policy_compliant: true, decision_audit_chain: [],
    }),
    /数据不足/,
  );
  assert.match(
    formatAttributionSummary({
      status: "ok", project_id: "p1", template_id: "t1",
      attribution: { total_actions: 4, human_count: 2, ai_edited_count: 1, ai_count: 1, human_pct: 50, ai_edited_pct: 25, ai_pct: 25, status: "ok" },
      completed_skills: ["negotiation"], missing_template_skills: [], field_evidence_count: 1, policy_violations: [], policy_compliant: true, decision_audit_chain: [],
    }),
    /人工 50% \/ AI编辑 25% \/ AI生成 25%/,
  );
});

test("isMcpWriteDenied confirms fail-closed -32601 refusal", () => {
  assert.equal(isMcpWriteDenied({ jsonrpc: "2.0", id: 1, error: { code: -32601, message: "PERMISSION_DENIED_READONLY_MCP" } }), true);
  assert.equal(isMcpWriteDenied({ jsonrpc: "2.0", id: 1, result: { ok: true } }), false);
});
