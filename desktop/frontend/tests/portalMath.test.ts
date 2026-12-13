import assert from "node:assert/strict";
import test from "node:test";
import {
  clampPageIndex,
  computeJourneyProgress,
  getAdjacentClips,
  INTRO_CLIP_COUNT,
  INTRO_PAGE_COUNT,
  isTrackpadInertiaTail,
  planPageTransition,
  resolveWheelAction,
  stepPageIndex,
} from "../src/components/intro/portalMath.ts";

test("intro exposes all 6 original 2K pages and 5 transition videos", () => {
  assert.equal(INTRO_PAGE_COUNT, 6);
  assert.equal(INTRO_CLIP_COUNT, 5);
  assert.equal(clampPageIndex(-3), 0);
  assert.equal(clampPageIndex(99), 5);
  assert.equal(clampPageIndex(2.4), 2);
});

test("wheel stepping advances one full page at a time across all 6 pages", () => {
  assert.equal(stepPageIndex(0, -1), 0);
  assert.equal(stepPageIndex(0, 1), 1);
  assert.equal(stepPageIndex(1, 1), 2);
  assert.equal(stepPageIndex(2, 1), 3);
  assert.equal(stepPageIndex(3, 1), 4);
  assert.equal(stepPageIndex(4, 1), 5);
  assert.equal(stepPageIndex(5, 1), 5);
  assert.equal(stepPageIndex(5, -1), 4);
  assert.equal(stepPageIndex(1, -1), 0);
});

test("adjacent page hops select the exact forward or reverse 1080p clip", () => {
  for (let i = 0; i < 5; i++) {
    const fwd = planPageTransition(i as 0 | 1 | 2 | 3 | 4, (i + 1) as 1 | 2 | 3 | 4 | 5);
    assert.equal(fwd.kind, "video");
    assert.equal(fwd.clipIndex, i + 1);
    assert.equal(fwd.direction, 1);

    const rev = planPageTransition((i + 1) as 1 | 2 | 3 | 4 | 5, i as 0 | 1 | 2 | 3 | 4);
    assert.equal(rev.kind, "video");
    assert.equal(rev.clipIndex, i + 1);
    assert.equal(rev.direction, -1);
  }
});

test("a moving camera spends at most a few frames blended with a still", () => {
  for (const from of [0, 1, 2, 3, 4, 5] as const) {
    for (const direction of [-1, 1] as const) {
      const plan = planPageTransition(from, stepPageIndex(from, direction));
      if (plan.kind !== "video") continue;
      assert.ok(plan.enterFadeMs <= 40);
      assert.ok(plan.exitFadeMs <= 80);
    }
  }
});

test("only a separate wheel gesture can request another step in flight", () => {
  assert.equal(resolveWheelAction(80, 0, 200, false), "step");
  assert.equal(resolveWheelAction(3, 0, 300, false), "ignore");
  assert.equal(resolveWheelAction(40, 80, 30, false), "ignore");
  assert.equal(resolveWheelAction(80, 80, 35, true), "ignore");
  assert.equal(resolveWheelAction(100, 80, 110, true), "ignore");
  assert.equal(resolveWheelAction(80, 80, 240, true), "queue");
});

test("multi-page jumps and reduced-motion mode use crisp photographic crossfade", () => {
  const jump = planPageTransition(0, 5);
  assert.equal(jump.kind, "crossfade");
  assert.equal(jump.clipIndex, null);
  assert.equal(jump.direction, 1);
  assert.ok(jump.exitFadeMs > 0);

  const reduced = planPageTransition(0, 1, true);
  assert.equal(reduced.kind, "crossfade");
  assert.equal(reduced.clipIndex, null);
  assert.equal(reduced.exitFadeMs, 0);

  const noop = planPageTransition(2, 2);
  assert.equal(noop.kind, "none");
});

test("journey progress spans 0..1 smoothly across all 6 pages", () => {
  assert.equal(computeJourneyProgress(0, 0, 0), 0);
  assert.equal(computeJourneyProgress(0, 1, 0.5), 0.1);
  assert.equal(computeJourneyProgress(2, 3, 1), 0.6);
  assert.equal(computeJourneyProgress(5, 5, 0), 1);
});

test("adjacent clip preloader targets exact neighbor clips at endpoints and interior", () => {
  assert.deepEqual(getAdjacentClips(0), { nextClip: 1, prevClip: null });
  assert.deepEqual(getAdjacentClips(2), { nextClip: 3, prevClip: 2 });
  assert.deepEqual(getAdjacentClips(5), { nextClip: null, prevClip: 5 });
});

test("trackpad inertia filter ignores decaying momentum tails while allowing fresh flicks", () => {
  assert.equal(isTrackpadInertiaTail(30, 48, 32), true);
  assert.equal(isTrackpadInertiaTail(60, 48, 32), false);
  assert.equal(isTrackpadInertiaTail(24, 48, 160), false);
});
