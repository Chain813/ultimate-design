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

// Crop before shrinking. Rounding the 2752 × 1536 stills to 161 × 90 first
// shifts their center relative to the 16:9 videos by half a thumbnail pixel.
function frames(path, still = false) {
  return execFileSync("ffmpeg", [
    "-v", "error", "-i", fileURLToPath(new URL(path, assets)),
    "-vf", "crop='min(iw,ih*16/9)':'min(ih,iw*9/16)':exact=1,scale=160:90:flags=area,format=gray",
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

test("intro clips meet their stills and the final pullbacks change smoothly in both directions", {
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
      // On these two continuous pullbacks, a sudden zoom produced a spike
      // in frame-to-frame luma differences, even when both endpoints matched.
      if (index >= 3) {
        const changes = [];
        for (let offset = pixels; offset < video.length; offset += pixels) {
          changes.push(meanError(video.subarray(offset - pixels, offset), video.subarray(offset, offset + pixels)));
        }
        const mean = changes.reduce((sum, value) => sum + value, 0) / changes.length;
        const peak = Math.max(...changes);
        if (peak > 2 * mean) mismatches.push(`${path} peak frame change was ${(peak / mean).toFixed(2)}x average`);
      }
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
