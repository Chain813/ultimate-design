import assert from "node:assert/strict";
import test from "node:test";
import { deliveryTabs, resolveDeliveryTab } from "./deliveryTabs.ts";
test("delivery routes open their expected publishing mode", () => {
  for (const [route, mode] of Object.entries({
    phasing: "phasing", timing: "phasing", "11": "phasing",
    guideline: "guideline", "12": "guideline",
    atlas: "atlas", delivery: "atlas", "13": "atlas",
    hearing: "hearing", skills: "hearing", "16": "hearing",
    systems: "phasing",
  })) assert.equal(resolveDeliveryTab(route), mode, route);
  assert.equal(resolveDeliveryTab(), "atlas");
  assert.deepEqual(deliveryTabs.map(t => t.id), ["atlas", "guideline", "phasing", "hearing"]);
});
