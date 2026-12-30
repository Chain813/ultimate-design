import assert from "node:assert/strict";
import test from "node:test";
import {
  takePendingAtlasForProject,
  takePendingCaptureForProject,
  type PendingAtlasImage,
  type PendingStudioCapture,
} from "../src/features/nanoBanana/captureHandoff.ts";

const sampleCapture: PendingStudioCapture = {
  projectId: "proj_alpha",
  strictGisAnchor: true,
  cameraLabel: "3D人视 · 俯仰76°",
  item: {
    project_id: "proj_alpha",
    view_preset: "map3d_b-14_p76",
    control_mode: "white_model",
    kind: "image",
    filename: "map3d_76p_1700000000000.png",
    path: "/tmp/output/nano_banana/uploads/map3d_76p_1700000000000.png",
    url: "/output/nano_banana/uploads/map3d_76p_1700000000000.png",
    width: 1280,
    height: 720,
  },
};

const sampleAtlas: PendingAtlasImage = {
  projectId: "proj_alpha",
  path: "/tmp/output/nano_banana/outputs/nb_123456.png",
  imageUrl: "/output/nano_banana/outputs/nb_123456.png",
  label: "人视效果图 #1",
};

test("takePendingCaptureForProject returns capture only when both project IDs match activeProjectId", () => {
  assert.deepEqual(takePendingCaptureForProject(sampleCapture, "proj_alpha"), sampleCapture);
  assert.equal(takePendingCaptureForProject(null, "proj_alpha"), null);
  assert.equal(takePendingCaptureForProject(sampleCapture, ""), null);
  assert.equal(takePendingCaptureForProject(sampleCapture, "   "), null);
  assert.equal(takePendingCaptureForProject(sampleCapture, "proj_beta"), null);
  assert.equal(
    takePendingCaptureForProject(
      {
        ...sampleCapture,
        item: { ...sampleCapture.item, project_id: "proj_beta" },
      },
      "proj_alpha",
    ),
    null,
  );
  assert.equal(
    takePendingCaptureForProject(
      {
        ...sampleCapture,
        item: { ...sampleCapture.item, path: "   " },
      },
      "proj_alpha",
    ),
    null,
  );
  assert.equal(
    takePendingCaptureForProject(
      {
        ...sampleCapture,
        item: { ...sampleCapture.item, url: "" },
      },
      "proj_alpha",
    ),
    null,
  );
  assert.equal(
    takePendingCaptureForProject(
      {
        ...sampleCapture,
        item: { ...sampleCapture.item, url: "   \t " },
      },
      "proj_alpha",
    ),
    null,
  );
});

test("takePendingAtlasForProject returns atlas handoff only for matching project with non-empty path", () => {
  assert.deepEqual(takePendingAtlasForProject(sampleAtlas, "proj_alpha"), sampleAtlas);
  assert.equal(takePendingAtlasForProject(null, "proj_alpha"), null);
  assert.equal(takePendingAtlasForProject(sampleAtlas, ""), null);
  assert.equal(takePendingAtlasForProject(sampleAtlas, "   "), null);
  assert.equal(takePendingAtlasForProject(sampleAtlas, "proj_beta"), null);
  assert.equal(
    takePendingAtlasForProject({ ...sampleAtlas, path: "" }, "proj_alpha"),
    null,
  );
  assert.equal(
    takePendingAtlasForProject({ ...sampleAtlas, path: "   \t " }, "proj_alpha"),
    null,
  );
});
