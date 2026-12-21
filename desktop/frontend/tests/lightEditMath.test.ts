import assert from "node:assert/strict";
import test from "node:test";
import {
  anchorsToOverlayCollection,
  buildAnchorGeometry,
  createDraftHistory,
  drawModeForAnchorKind,
  executeSafePolygonSplit,
  extractEditableVertices,
  hasPolygonSelfIntersection,
  moveVertexInGeometry,
  pushDraftHistory,
  redoDraftHistory,
  resolveVertexClickAction,
  snapPointLocally,
  undoDraftHistory,
} from "../src/features/harness/lightEditMath.ts";
import { color } from "../src/features/harness/overlay.ts";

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

test("vertex handles render genuine green (and red when actively selected) matching editor hint", () => {
  const anchors = [{
    anchor_id: "anc_poly",
    kind: "courtyard" as const,
    label: "中心院落",
    geometry: buildAnchorGeometry("polygon", [
      [104.08, 30.67],
      [104.082, 30.67],
      [104.082, 30.672],
      [104.08, 30.672],
    ]),
    properties: { verified: true },
    updated_at: "2026-12-20T00:00:00Z",
    created_at: "2026-12-20T00:00:00Z",
  }];
  const fc = anchorsToOverlayCollection(anchors, { selectedAnchorId: "anc_poly", editingVertexIndex: 1 });
  const vtx0 = fc.features.find((f) => f.properties.feature_ref === "vtx_0")!;
  const vtx1 = fc.features.find((f) => f.properties.feature_ref === "vtx_1")!;
  const green = color(vtx0, "");
  assert.ok(green[1] > green[0] && green[1] > green[2], `Expected green vertex handle, got rgba(${green.join(",")})`);
  const activeRed = color(vtx1, "");
  assert.ok(activeRed[0] > activeRed[1] && activeRed[0] > activeRed[2], `Expected red active vertex, got rgba(${activeRed.join(",")})`);
});

test("resolveVertexClickAction prevents moving the old vertex when clicking a different vertex handle", () => {
  const verts: [number, number][] = [
    [104.08, 30.67],
    [104.082, 30.67],
    [104.082, 30.672],
  ];
  // Case 1: MapLibre hit query finds vtx_2 while editing vtx_0 -> switch selection, do NOT move vtx_0
  assert.deepEqual(
    resolveVertexClickAction({
      suppressedByPick: true,
      hitFeatureRefs: ["vtx_2"],
      editingVertexIndex: 0,
      clickCoord: [104.082, 30.672],
      selectedVertices: verts,
    }),
    { kind: "select_vertex", index: 2 },
  );
  // Case 2: Native overlay pick already fired on this tick -> suppress move
  assert.deepEqual(
    resolveVertexClickAction({
      suppressedByPick: true,
      hitFeatureRefs: [],
      editingVertexIndex: 0,
      clickCoord: [104.085, 30.675],
      selectedVertices: verts,
    }),
    { kind: "ignore" },
  );
  // Case 3: Genuine click on blank map area while editing vtx_0 -> move vtx_0
  assert.deepEqual(
    resolveVertexClickAction({
      suppressedByPick: false,
      hitFeatureRefs: [],
      editingVertexIndex: 0,
      clickCoord: [104.085, 30.675],
      selectedVertices: verts,
    }),
    { kind: "move_vertex", index: 0 },
  );
});

test("executeSafePolygonSplit creates all parts before deleting original and rolls back on partial failure", async () => {
  const partA = { geometry: buildAnchorGeometry("polygon", [[104.08, 30.67], [104.081, 30.67], [104.081, 30.672], [104.08, 30.672]]) };
  const partB = { geometry: buildAnchorGeometry("polygon", [[104.081, 30.67], [104.082, 30.67], [104.082, 30.672], [104.081, 30.672]]) };

  // Success with removeOriginal: create part 1 -> create part 2 -> delete original
  const order: string[] = [];
  let rev = 10;
  const okRes = await executeSafePolygonSplit({
    originalAnchorId: "orig_1",
    initialRevision: rev,
    parts: [partA, partB],
    removeOriginal: true,
    createPart: async (_geom, idx) => {
      order.push(`create_${idx}`);
      rev += 1;
      return { revision: rev, anchor_id: `part_${idx}` };
    },
    deleteAnchor: async (id) => {
      order.push(`delete_${id}`);
      rev += 1;
      return { revision: rev };
    },
  });
  assert.deepEqual(order, ["create_0", "create_1", "delete_orig_1"]);
  assert.equal(okRes.originalRemoved, true);
  assert.deepEqual(okRes.createdIds, ["part_0", "part_1"]);

  // Partial failure on part 2 -> rolls back part 1 and NEVER deletes original
  const failOps: string[] = [];
  await assert.rejects(
    executeSafePolygonSplit({
      originalAnchorId: "orig_1",
      initialRevision: 10,
      parts: [partA, partB],
      removeOriginal: true,
      createPart: async (_geom, idx) => {
        if (idx === 1) throw new Error("TOPOLOGY_FAIL");
        failOps.push("create_0");
        return { revision: 11, anchor_id: "part_0" };
      },
      deleteAnchor: async (id) => {
        failOps.push(`delete_${id}`);
        return { revision: 12 };
      },
    }),
    /已自动回滚 1\/1/,
  );
  assert.deepEqual(failOps, ["create_0", "delete_part_0"]);
});
