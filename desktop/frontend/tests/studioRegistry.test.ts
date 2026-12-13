import assert from "node:assert/strict";
import test from "node:test";
import { computeStudioCompletion, legacyRouteToStudio, resolveStudioHash, STAGE_STUDIOS, STUDIOS, studioToHash } from "../src/store/studioRegistry.ts";

test("registers six studios in production order", () => {
  assert.deepEqual(STUDIOS.map(({ id }) => id), ["site", "diagnosis", "strategy", "masterplan", "studio", "delivery"]);
});

test("routes every stage, including stage 09 and the separate dashboard", () => {
  const expected = ["site","site","site","site","diagnosis","diagnosis","strategy","strategy","masterplan",
    "masterplan","studio","delivery","delivery","delivery","datav-popout","studio","delivery"];
  assert.deepEqual(Array.from({ length: 17 }, (_, index) => STAGE_STUDIOS[String(index).padStart(2, '0')].studio), expected);
  assert.deepEqual(STAGE_STUDIOS["09"], { studio: "masterplan", tab: "systems" });
});

test("normalizes old links and preserves named controls", () => {
  assert.deepEqual(legacyRouteToStudio("wb1", "assets"), { studio: "site", tab: "intake" });
  assert.deepEqual(legacyRouteToStudio("wb3", "systems"), { studio: "masterplan", tab: "systems" });
  assert.deepEqual(legacyRouteToStudio("home"), { studio: "overview" });
  assert.deepEqual(resolveStudioHash("#/wb2/aigc?openSettings=1"), { studio: "studio", tab: "aigc" });
  assert.deepEqual(resolveStudioHash("#/masterplan/systems"), { studio: "masterplan", tab: "systems" });
  assert.deepEqual(resolveStudioHash("#/nano-banana"), { studio: "nano-banana", tab: "image" });
  assert.deepEqual(resolveStudioHash("#/nano-banana/video"), { studio: "nano-banana", tab: "video" });
});

test("serializes studio destinations to canonical hash URLs", () => {
  assert.equal(studioToHash("overview"), "#/overview");
  assert.equal(studioToHash("nano-banana"), "#/nano-banana");
  assert.equal(studioToHash("nano-banana", "image"), "#/nano-banana");
  assert.equal(studioToHash("nano-banana", "video"), "#/nano-banana/video");
  assert.equal(studioToHash("studio", "detail"), "#/studio/detail");
  assert.equal(studioToHash("studio"), "#/studio/aigc");
  assert.equal(studioToHash("datav-popout"), null);
  assert.deepEqual(resolveStudioHash(studioToHash("nano-banana", "video")!), { studio: "nano-banana", tab: "video" });
  assert.deepEqual(resolveStudioHash(studioToHash("studio", "detail")!), { studio: "studio", tab: "detail" });
});

test("reads the persisted stage bus for progress and status", () => {
  const progress = computeStudioCompletion("site", { "00": { completed: true }, "01": { progress: 0.5 } });
  assert.deepEqual(progress, { progress: 0.375, status: "active" });
  assert.deepEqual(computeStudioCompletion("masterplan", { "08": { completed: true }, "09": { completed: true } }),
    { progress: 1, status: "ok" });
});
