import test from "node:test";
import assert from "node:assert/strict";
import {
  PORTAL_CHAPTERS,
  clampProgress,
  smoothstep,
  stepDampedProgress,
  evaluateAutoCruise,
  computePortalState,
} from "../src/components/intro/portalMath.ts";

test("clampProgress bounds arbitrary numbers into [0, 1]", () => {
  assert.equal(clampProgress(-0.5), 0);
  assert.equal(clampProgress(0), 0);
  assert.equal(clampProgress(0.42), 0.42);
  assert.equal(clampProgress(1.8), 1);
  assert.equal(clampProgress(Number.NaN), 0);
});

test("smoothstep produces 0 at/below edge0, 1 at/above edge1, and 0.5 at midpoint", () => {
  assert.equal(smoothstep(0.2, 0.8, 0.1), 0);
  assert.equal(smoothstep(0.2, 0.8, 0.2), 0);
  assert.ok(Math.abs(smoothstep(0.2, 0.8, 0.5) - 0.5) < 1e-6);
  assert.equal(smoothstep(0.2, 0.8, 0.8), 1);
  assert.equal(smoothstep(0.2, 0.8, 1.0), 1);
});

test("stepDampedProgress moves monotonically toward target and snaps cleanly when near", () => {
  let value = 0;
  for (let i = 0; i < 60; i++) {
    const next = stepDampedProgress(value, 1, 1 / 60, 8);
    assert.ok(next >= value && next <= 1);
    value = next;
  }
  assert.ok(value > 0.99);
  assert.equal(stepDampedProgress(0.9999, 1, 1 / 60, 8), 1);
});

test("PORTAL_CHAPTERS defines 5 ordered urban-platform narrative chapters from 0 to 1", () => {
  assert.equal(PORTAL_CHAPTERS.length, 5);
  assert.equal(PORTAL_CHAPTERS[0].anchor, 0);
  assert.equal(PORTAL_CHAPTERS[4].anchor, 1);
  for (let i = 1; i < PORTAL_CHAPTERS.length; i++) {
    assert.ok(PORTAL_CHAPTERS[i].anchor > PORTAL_CHAPTERS[i - 1].anchor);
  }
});

test("computePortalState maps all 5 layers cleanly across progress 0 -> 1", () => {
  const s0 = computePortalState(0);
  assert.equal(s0.activeChapterIndex, 0);
  assert.equal(s0.layers[0].opacity, 1);
  assert.equal(s0.layers[4].opacity, 0);
  assert.equal(s0.coolBlend, 0);
  assert.ok(s0.chapterOpacities[0] > 0.95);

  const s2 = computePortalState(0.28);
  assert.equal(s2.activeChapterIndex, 1);
  assert.ok(s2.layers[1].opacity > 0.9);
  assert.ok(s2.layers[0].scale > 1.3);

  const s3 = computePortalState(0.52);
  assert.equal(s3.activeChapterIndex, 2);
  assert.ok(s3.layers[2].opacity > 0.9);
  assert.ok(s3.ribTunnelIntensity > 0.5);

  const s4 = computePortalState(0.72);
  assert.equal(s4.activeChapterIndex, 3);
  assert.ok(s4.layers[3].opacity > 0.7);
  assert.ok(
    s4.layers[3].clipCirclePct !== null &&
      s4.layers[3].clipCirclePct > 20 &&
      s4.layers[3].clipCirclePct < 145
  );
  assert.ok(s4.portalFlashIntensity > 0.25);

  const s5 = computePortalState(1.0);
  assert.equal(s5.activeChapterIndex, 4);
  assert.equal(s5.layers[4].opacity, 1);
  assert.equal(s5.layers[0].opacity, 0);
  assert.equal(s5.coolBlend, 1);
  assert.ok(s5.chapterOpacities[4] > 0.95);
});

test("computePortalState respects reducedMotion by neutralizing zoom, translation, blur and iris clip", () => {
  const mid = computePortalState(0.72, { reducedMotion: true });
  for (const layer of mid.layers) {
    assert.equal(layer.scale, 1);
    assert.equal(layer.translateX, 0);
    assert.equal(layer.translateY, 0);
    assert.equal(layer.blurPx, 0);
    assert.equal(layer.clipCirclePct, null);
  }
  assert.equal(mid.ribTunnelIntensity, 0);
});

test("evaluateAutoCruise accelerates through the midpoint and settles cleanly at destination", () => {
  const start = evaluateAutoCruise(0, 5.0, 0, 1);
  assert.equal(start.value, 0);
  assert.equal(start.done, false);

  const quarter = evaluateAutoCruise(1.25, 5.0, 0, 1);
  const mid = evaluateAutoCruise(2.5, 5.0, 0, 1);
  const threeQuarter = evaluateAutoCruise(3.75, 5.0, 0, 1);
  // Ease-in-out S-curve: slower at edges, faster across midpoint
  assert.ok(quarter.value < 0.2);
  assert.ok(Math.abs(mid.value - 0.5) < 1e-6);
  assert.ok(threeQuarter.value > 0.8);

  const end = evaluateAutoCruise(5.0, 5.0, 0, 1);
  assert.equal(end.value, 1);
  assert.equal(end.done, true);

  // Reverse cruise 1 -> 0 works symmetrically
  const revMid = evaluateAutoCruise(2.5, 5.0, 1, 0);
  assert.ok(Math.abs(revMid.value - 0.5) < 1e-6);
});
