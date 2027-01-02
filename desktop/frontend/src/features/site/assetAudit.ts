// Normalize the current API and the older layers/reports contract at one boundary.
type Row = Record<string, unknown>;
type Tone = "idle" | "warn" | "err" | "ok";
export type AuditSummary = { text: string; tone: Tone };
const text = (value: unknown) => typeof value === "string" ? value.trim() : "";
const count = (value: unknown) =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;

function object(value: unknown): Row {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw Error("数据格式异常");
  return value as Row;
}

function response(raw: unknown, projectId: string) {
  const r = object(raw);
  const id = r.active_project_id ?? r.project_id;
  if (id != null && id !== projectId) throw Error("工程已切换，请刷新。");
  if (r.status != null && !["ok", "success"].includes(text(r.status).toLowerCase())) {
    throw Error("服务未完成检查，请重试。");
  }
  return r;
}

function rows(input: unknown) {
  if (!Array.isArray(input)) throw Error("未返回有效清单");
  return input.map(value => {
    const row = object(value);
    const id = text(row.id) || text(row.layer);
    const name = text(row.title) || text(row.name) || text(row.label) || id;
    if (!name) throw Error("清单项目缺少名称");
    return { row, name, id: id || name, n: count(row.record_count ?? row.feature_count) };
  });
}

function catalogItems(input: unknown) {
  return rows(input).map(({row, id, name, n}) => {
    const ready = typeof row.exists === "boolean" ? row.exists : row.status === "ready";
    const kb = count(row.size_kb);
    const amount = n != null ? n.toLocaleString() + " 条" : text(row.size) || (kb == null ? "" : kb.toLocaleString() + " KB");
    return {id, name, ready, amount, description: text(row.description),
      label: text(row.status_label) || (ready ? "已挂载" : row.required ? "必备缺失" : "未挂载")};
  });
}

export function readCatalog(raw: unknown, projectId: string) {
  const r = Array.isArray(raw) ? { categories: raw, additional_layers: [] } : response(raw, projectId);
  return { items: catalogItems(r.categories), extra: catalogItems(r.additional_layers ?? []) };
}

export function readQuality(raw: unknown, projectId: string) {
  const r = response(raw, projectId);
  const primary = rows(r.items ?? r.details ?? r.layers ?? r.reports);
  if (!primary.length) throw Error("未返回质检项目");
  const result = [...primary, ...rows(r.additional_layers ?? [])].map(({row, id, name, n}) => {
    const status = text(row.check_status || row.status).toLowerCase();
    const issues = Array.isArray(row.issues) ? row.issues.filter(Boolean).join("；") : "";
    const v = row.valid_geom_ratio;
    const ratio = typeof v === "number" && v >= 0 && v <= 1 ? v : undefined;
    let tone: Tone = "idle";
    let label = "未评定";
    if (issues || Number(row.issue_count) > 0 || ["error","fail","failed"].includes(status) || (ratio != null && ratio < 1)) {
      tone = "err"; label = "有问题";
    } else if (["missing","未上传"].includes(status)) {
      tone = row.required ? "warn" : "idle"; label = row.required ? "必备缺失" : "未挂载";
    } else if (["warn","warning"].includes(status)) {
      tone = "warn"; label = "需复核";
    } else if (status === "pass" && n != null && n > 0 && ratio === 1) {
      tone = "ok"; label = "通过";
    }
    return {id, name, count:n, ratio, tone, label, crs:text(row.crs),
      message: [
        issues || text(row.message) || text(row.details),
        n ? text(row.source_label) : "",
        n && row.quality_scope === "geometry" ? "仅检查几何与坐标，精度和时效需另核" : "",
      ].filter(Boolean).join(" · ")};
  });
  const overall = text(r.overall_status).toUpperCase();
  const failed = result.filter(x => x.tone === "err").length;
  const passed = result.filter(x => x.tone === "ok").length;
  const warnings = result.filter(x => x.tone === "warn").length;
  let tone: Tone = "idle";
  if (failed || Number(r.issues) > 0 || ["FAIL","ERROR"].includes(overall)) tone = "err";
  else if (warnings || ["WARN","INCOMPLETE"].includes(overall)) tone = "warn";
  else if (overall === "PASS" && passed > 0 && result.every(x => x.tone === "ok" || x.label === "未挂载")) tone = "ok";
  const headline = {ok:"通过", err:"存在问题", warn:"资料不全或需复核", idle:"未完成全面核验"}[tone];
  const summary = headline + " · 已通过 " + passed + " 项，异常 " + failed + " 项";
  return { rows: result, text: summary, tone };
}

export function ingestReceipt(raw: unknown, layer: string) {
  const r = object(raw);
  const n = count((r.result as Row | undefined)?.feature_count ?? r.feature_count);
  if (n == null) return text(r.message) || "已导入「" + layer + "」，接口未返回要素数。";
  return "已导入「" + layer + "」：" + n.toLocaleString() + " 项要素。";
}
