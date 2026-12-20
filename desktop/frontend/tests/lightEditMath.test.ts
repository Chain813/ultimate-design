import assert from "node:assert/strict";
import test from "node:test";
import {
  anchorsToOverlayCollection,
  buildAnchorGeometry,
  createDraftHistory,
  drawModeForAnchorKind,
  extractEditableVertices,
  hasPolygonSelfIntersection,
  moveVertexInGeometry,
  pushDraftHistory,
  redoDraftHistory,
  snapPointLocally,
  undoDraftHistory,
} from "../src/features/harness/lightEditMath.ts";

test("drawModeForAnchorKind maps point, line and polygon anchor types cleanly", () => {
  assert.equal(drawModeForAnchorKind("gate"), "point");
  assert.equal(drawModeForAnchorKind("survey_point"), "point");
  assert.equal(drawModeForAnchorKind("work_line"), "line");
  assert.equal(drawModeForAnchorKind("courtyard"), "polygon");
  assert.equal(drawModeForAnchorKind("locked"), "polygon");
});

test("buildAnchorGeometry validates vertices, closes polygon rings, and rejects self-intersections", () => {
  const pt = buildAnchorGeometry("point", [[104.081, 30.671]]);
  assert.deepEqual(pt, { type: "Point", coordinates: [104.081, 30.671] });

  const line = buildAnchorGeometry("line", [
    [104.081, 30.67],
    [104.083, 30.67],
  ]);
  assert.equal(line.type, "LineString");
  assert.throws(() => buildAnchorGeometry("line", [[104.081, 30.67]]), /2/);

  const poly = buildAnchorGeometry("polygon", [
    [104.08, 30.67],
    [104.082, 30.67],
    [104.082, 30.672],
    [104.08, 30.672],
  ]);
  assert.equal(poly.type, "Polygon");
  const ring = (poly.coordinates as number[][][])[0];
  assert.equal(ring.length, 5);
  assert.deepEqual(ring[0], ring[4]);

  // Bowtie polygon must fail self-intersection guard
  const bowtie: [number, number][] = [
    [104.08, 30.67],
    [104.082, 30.672],
    [104.082, 30.67],
    [104.08, 30.672],
  ];
  assert.equal(hasPolygonSelfIntersection(bowtie), true);
  assert.throws(() => buildAnchorGeometry("polygon", bowtie), /自相交/);
});

test("moveVertexInGeometry updates exact vertex while preserving closed polygon ring and rejecting invalid moves", () => {
  const poly = buildAnchorGeometry("polygon", [
    [104.08, 30.67],
    [104.082, 30.67],
    [104.082, 30.672],
    [104.08, 30.672],
  ]);
  assert.equal(extractEditableVertices(poly).length, 4);
  const moved = moveVertexInGeometry(poly, 0, [104.079, 30.669]);
  const ring = (moved.coordinates as number[][][])[0];
  assert.deepEqual(ring[0], [104.079, 30.669]);
  assert.deepEqual(ring[4], [104.079, 30.669]);

  // Out-of-bounds latitude rejected
  assert.throws(() => moveVertexInGeometry(poly, 0, [104.08, 95]), /无效/);
});

test("snapPointLocally snaps within tolerance and leaves distant clicks untouched", () => {
  const anchors = [
    {
      anchor_id: "anc_1",
      kind: "gate" as const,
      label: "东入口",
      geometry: { type: "Point", coordinates: [104.082, 30.67] },
      properties: { verified: true },
      updated_at: "2026-12-20T00:00:00Z",
      created_at: "2026-12-20T00:00:00Z",
    },
  ];
  const near = snapPointLocally([104.08201, 30.67001], anchors, 5);
  assert.equal(near.snapped, true);
  assert.equal(near.targetAnchorId, "anc_1");
  assert.deepEqual(near.coord, [104.082, 30.67]);

  const far = snapPointLocally([104.09, 30.67], anchors, 5);
  assert.equal(far.snapped, false);
  assert.deepEqual(far.coord, [104.09, 30.67]);

  const fc = anchorsToOverlayCollection(anchors, {
    draftVertices: [[104.081, 30.67], [104.082, 30.67]],
    drawMode: "line",
    selectedAnchorId: "anc_1",
  });
  assert.ok(fc.features.some((f) => f.properties.feature_ref === "anc_1"));
  assert.ok(fc.features.some((f) => f.properties.feature_ref === "draft_preview"));
  assert.ok(fc.features.some((f) => f.properties.feature_ref === "vtx_0"));
});

test("client draft undo/redo history transitions cleanly without mutating previous states", () => {
  let h = createDraftHistory<number[]>([1]);
  h = pushDraftHistory(h, [1, 2]);
  h = pushDraftHistory(h, [1, 2, 3]);
  assert.deepEqual(h.present, [1, 2, 3]);
  h = undoDraftHistory(h);
  assert.deepEqual(h.present, [1, 2]);
  h = redoDraftHistory(h);
  assert.deepEqual(h.present, [1, 2, 3]);
});
