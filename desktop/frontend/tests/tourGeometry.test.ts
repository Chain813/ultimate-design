import assert from "node:assert/strict";
import test from "node:test";
import {
  computeTourPopoverPosition,
  expandSpotlightRect,
} from "../src/components/guide/tourGeometry.ts";

test("spotlight rect expands symmetrically while clamping inside the viewport", () => {
  const expanded = expandSpotlightRect(
    { left: 2, top: 2, width: 220, height: 896 },
    { width: 1000, height: 900 },
    8,
  );
  assert.equal(expanded.left, 4);
  assert.equal(expanded.top, 4);
  assert.equal(expanded.left + expanded.width <= 996, true);
  assert.equal(expanded.top + expanded.height <= 896, true);
});

test("popover chooses preferred side when space is available on wide screens", () => {
  const placement = computeTourPopoverPosition(
    { left: 10, top: 68, width: 224, height: 800 },
    { width: 1440, height: 900 },
    "right",
    360,
    240,
  );
  assert.equal(placement.side, "right");
  assert.equal(placement.left, 250);
  assert.equal(placement.top >= 16 && placement.top + 240 <= 884, true);
});

test("popover falls back cleanly and stays inside square 1000x920 viewports", () => {
  const placement = computeTourPopoverPosition(
    { left: 620, top: 68, width: 360, height: 820 },
    { width: 1000, height: 920 },
    "right",
    360,
    240,
  );
  assert.equal(placement.side, "left");
  assert.equal(placement.left >= 16, true);
  assert.equal(placement.left + 360 <= 620, true);
});

test("popover tucks neatly inside viewport when target fills most of the canvas", () => {
  const placement = computeTourPopoverPosition(
    { left: 244, top: 68, width: 700, height: 820 },
    { width: 1000, height: 920 },
    "left",
    360,
    240,
  );
  assert.equal(placement.left >= 16 && placement.left + 360 <= 984, true);
  assert.equal(placement.top >= 16 && placement.top + 240 <= 904, true);
});
