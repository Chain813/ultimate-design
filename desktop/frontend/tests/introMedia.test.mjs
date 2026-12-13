import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { resolveIntroAssets } from "../src/components/intro/portalMedia.ts";

const assets = new URL("../public/", import.meta.url);
const manifest = JSON.parse(readFileSync(new URL("intro/intro-manifest.json", assets), "utf8"));
const ffmpegAvailable = spawnSync("ffmpeg", ["-version"]).status === 0;
const pixels = 160 * 90;

test("the desktop intro uses the current versions of the replaced stills and clips", () => {
  const media = resolveIntroAssets(new URL("app://ultimatedesign/"));
  for (const url of [
    media.getPlateUrl(1), media.getPlateUrl(4),
    ...media.forwardVideoUrls, ...media.reverseVideoUrls,
  ]) {
    const { pathname, searchParams } = new URL(url);
    const bytes = readFileSync(new URL(pathname.slice(1), assets));
    const hash = createHash("sha256").update(bytes).digest("hex").slice(0, 12);
    assert.equal(searchParams.get("v"), hash, pathname);
  }
});

// Compare composition at the same centered cover crop as the intro, ignoring fine texture.
function frames(path, still = false) {
  return execFileSync("ffmpeg", [
    "-v", "error", "-i", fileURLToPath(new URL(path, assets)),
    "-vf", "scale=160:90:force_original_aspect_ratio=increase:flags=area,crop=160:90,format=gray",
    ...(still ? ["-frames:v", "1"] : []), "-f", "rawvideo", "-",
  ], { maxBuffer: 8 * 1024 * 1024 });
}

function meanError(frame, plate) {
  assert.equal(frame.length, pixels);
  assert.equal(plate.length, pixels);
  let error = 0;
  for (let i = 0; i < pixels; i++) error += Math.abs(frame[i] - plate[i]);
  return error / pixels;
}

test("each intro clip starts and ends on its adjoining stills in both directions", {
  skip: !ffmpegAvailable && "Install FFmpeg for the optional media check",
}, () => {
  const plates = manifest.plates.map(path => frames(path, true));
  const framesPerClip = Math.round(manifest.clipDurationSec * manifest.fps);
  assert.equal(plates.length, manifest.plateCount);
  assert.equal(manifest.forwardVideos.length, manifest.clipCount);
  assert.equal(manifest.reverseVideos.length, manifest.clipCount);
  const mismatches = [];
  for (const [index, forward] of manifest.forwardVideos.entries()) {
    const reverse = manifest.reverseVideos[index];
    for (const [path, from, to] of [[forward, index, index + 1], [reverse, index + 1, index]]) {
      const video = frames(path);
      assert.equal(video.length, framesPerClip * pixels, path);
      for (const [plate, frame] of [[from, video.subarray(0, pixels)], [to, video.subarray(-pixels)]]) {
        const error = meanError(frame, plates[plate]);
        // Clips 3–5 match the stills on their boundary frames, including in reverse.
        const tolerance = index >= 2 ? 4 : 16;
        if (error > tolerance) mismatches.push(`${path} vs plate ${plate + 1}: ${error.toFixed(1)} / 255`);
      }
    }
  }
  assert.deepEqual(mismatches, []);
});
