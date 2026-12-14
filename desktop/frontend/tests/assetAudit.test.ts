import assert from "node:assert/strict";
import test from "node:test";
import { readCatalog, readQuality, ingestReceipt } from "../src/features/site/assetAudit.ts";

test("catalog counts mounted categories, not supplemental GIS layers or fictitious bytes", () => {
  const c = readCatalog({ active_project_id: "a", categories: [
    { id: "buildings", title: "建筑", exists: true, size: "48 条" },
    { id: "poi", title: "兴趣点", exists: false, record_count: 0 },
  ], additional_layers: [{ id: "roads", title: "道路", exists: true, record_count: 6 }] }, "a");
  assert.equal(c.items.length, 2);
  assert.equal(c.items[0].name, "建筑");
  assert.equal(c.items[0].ready, true);
  assert.equal(c.items[0].amount, "48 条");
  assert.equal(c.items[1].amount, "0 条");
  assert.equal(c.extra[0].amount, "6 条");
  assert.equal(readCatalog([{id: "legacy", name: "old", status: "ready", size_kb: 0}], "a").items[0].amount, "0 KB");
  assert.throws(() => readCatalog({active_project_id: "other", categories: []}, "a"));
  assert.equal(readCatalog({categories: []}, "a").items.length, 0);
  assert.match(ingestReceipt({result: {feature_count: 0}}, "roads"), /0 项/);
  assert.match(ingestReceipt({result: {feature_count: 48}}, "buildings"), /48 项/);
});

test("transport success, malformed responses and missing fields never imply PASS", () => {
  const base = {id: "buildings", title: "建筑", status: "已上传", record_count: 48};
  const q = readQuality({status: "ok", items: [base], additional_layers: [
    {id:"roads", title: "道路", record_count: 6, valid_geom_ratio: 0, issues: ["错误"], check_status: "error"},
  ]}, "a");
  assert.equal(q.rows[0].count, 48);
  assert.equal(q.rows[0].ratio, undefined);
  assert.equal(q.rows[1].ratio, 0);
  assert.equal(q.tone, "err");
  assert.equal(readQuality({details: [base]}, "a").tone, "idle");
  assert.equal(readQuality({overall_status: "PASS", items: [{...base, status:"未上传", required:true}]}, "a").tone, "warn");
  for (const bad of [null, {status:"ok"}, {items: []}, {items:[{}]}, {status:"error", items:[base]}, {project_id:"b",items:[base]}])
    assert.throws(() => readQuality(bad, "a"));
  const legacy = readQuality({overall_status: "PASS", layers: [{ layer: "old", status:"pass", feature_count:1, valid_geom_ratio:1 }]}, "a");
  assert.equal(legacy.tone, "ok");
  for (const report of [{}, {feature_count:0}, {valid_geom_ratio:0}])
    assert.notEqual(readQuality({overall_status:"PASS", reports:[{layer:"old", status:"pass", ...report}]}, "a").tone, "ok");
});
