import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const runtimeManager = require("../../electron/runtimeManager.cjs");
const hotUpdater = require("../../electron/hotUpdater.cjs");

test("runtimeManager downloads with Range 206 resume, verifies SHA-256, extracts onto install drive, and prunes old packs", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-runtime-mgr-"));
  try {
    const resourcesPath = path.join(tmp, "install-E", "resources");
    const userDataDir = path.join(tmp, "userData-C");
    fs.mkdirSync(path.join(resourcesPath, "runtime"), { recursive: true });
    fs.mkdirSync(userDataDir, { recursive: true });

    // Create deterministic fake archive bytes + hash
    const fakeArchive = Buffer.concat([Buffer.from([0x1f, 0x8b, 0x08, 0x00]), Buffer.alloc(4096, 0x55)]);
    const truthFile = path.join(tmp, "truth.tar.gz");
    fs.writeFileSync(truthFile, fakeArchive);
    const goodSha = hotUpdater.computeFileSha256(truthFile);

    const manifestPayload = {
      schemaVersion: 1,
      runtimeId: "py313-win64-abcdef012345",
      pythonVersion: "3.13",
      archiveName: "UltimateDESIGN-Runtime-py313-win64-abcdef012345.tar.gz",
      downloadUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/runtime/UltimateDESIGN-Runtime-py313-win64-abcdef012345.tar.gz",
      mirrors: ["https://github.com/Chain813/ultimate-design/releases/download/runtime-py313-win64-abcdef012345/UltimateDESIGN-Runtime-py313-win64-abcdef012345.tar.gz"],
      sha256: goodSha,
      bytes: fakeArchive.length,
    };
    fs.writeFileSync(
      path.join(resourcesPath, "runtime", "runtime-manifest.json"),
      JSON.stringify(manifestPayload, null, 2)
    );

    const manifest = runtimeManager.readRuntimeManifest(resourcesPath);
    assert.ok(manifest);
    assert.equal(manifest.runtimeId, "py313-win64-abcdef012345");
    assert.equal(runtimeManager.findReadyRuntime(resourcesPath, userDataDir, manifest), null);

    // Seed an older obsolete runtime pack + half-downloaded .part file on install drive
    const packsRoot = path.join(resourcesPath, "runtime-packs");
    fs.mkdirSync(path.join(packsRoot, "py313-win64-000000000000", "python"), { recursive: true });
    fs.mkdirSync(path.join(packsRoot, "_downloads"), { recursive: true });
    const partPath = path.join(packsRoot, "_downloads", `${manifest.archiveName}.part`);
    fs.writeFileSync(partPath, fakeArchive.subarray(0, 1024));

    const urlsTried = [];
    const ready = await runtimeManager.ensureRuntimePack({
      manifest,
      resourcesPath,
      userDataDir,
      fetchImpl: async (url, init) => {
        urlsTried.push({ url, range: init?.headers?.Range || "" });
        if (urlsTried.length === 1) {
          throw new Error("OSS transient timeout");
        }
        assert.equal(init?.headers?.Range, "bytes=1024-");
        const tail = fakeArchive.subarray(1024);
        return {
          ok: true,
          status: 206,
          headers: new Map([
            ["content-length", String(tail.length)],
            ["content-range", `bytes 1024-${fakeArchive.length - 1}/${fakeArchive.length}`],
          ]),
          arrayBuffer: async () => tail.buffer.slice(tail.byteOffset, tail.byteOffset + tail.byteLength),
        };
      },
      extractArchiveImpl: async (_archive, destDir) => {
        fs.mkdirSync(path.join(destDir, "python"), { recursive: true });
        fs.mkdirSync(path.join(destDir, "duckdb_extensions"), { recursive: true });
        fs.writeFileSync(path.join(destDir, "python", "python.exe"), "MZ");
      },
    });

    assert.equal(urlsTried.length, 2);
    assert.equal(ready.mode, "runtime-pack");
    assert.ok(ready.runtimeDir.startsWith(packsRoot), "must store runtime pack on install drive, not C: userData");
    assert.ok(fs.existsSync(ready.pythonExe));
    assert.equal(fs.existsSync(path.join(packsRoot, "py313-win64-000000000000")), false, "must prune obsolete pack");

    // Second launch finds ready runtime offline with 0 network calls
    const offlineReady = await runtimeManager.ensureRuntimePack({
      manifest,
      resourcesPath,
      userDataDir,
      fetchImpl: async () => {
        throw new Error("must not call network once runtime pack is installed");
      },
    });
    assert.equal(offlineReady.pythonExe, ready.pythonExe);

    // Local archive import rejects corrupt SHA-256 fail-closed
    const badArchive = path.join(tmp, "corrupt.tar.gz");
    fs.writeFileSync(badArchive, Buffer.alloc(fakeArchive.length, 0x00));
    await assert.rejects(
      () =>
        runtimeManager.importLocalRuntimeArchive({
          archivePath: badArchive,
          manifest,
          resourcesPath,
          userDataDir,
        }),
      /SHA-256 校验失败/
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("verifyAndExtractTarGz extracts real tar.gz into Unicode install path cleanly", async () => {
  const { execFileSync } = require("node:child_process");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-tar-real-"));
  try {
    const src = path.join(tmp, "src");
    fs.mkdirSync(path.join(src, "python"), { recursive: true });
    fs.mkdirSync(path.join(src, "duckdb_extensions"), { recursive: true });
    fs.writeFileSync(path.join(src, "python", "python.exe"), "MZ-TEST");
    fs.writeFileSync(path.join(src, "duckdb_extensions", "spatial.duckdb_extension"), "EXT-OK");

    const archive = path.join(tmp, "中文包名", "pack.tar.gz");
    fs.mkdirSync(path.dirname(archive), { recursive: true });
    const tarExe =
      process.platform === "win32" && fs.existsSync("C:\\Windows\\System32\\tar.exe")
        ? "C:\\Windows\\System32\\tar.exe"
        : "tar";
    const tarBytes = execFileSync(tarExe, ["-czf", "-", "python", "duckdb_extensions"], { cwd: src });
    fs.writeFileSync(archive, tarBytes);

    const dest = path.join(tmp, "中文安装目录", "runtime-packs", "py313-win64-test");
    await runtimeManager.verifyAndExtractTarGz(archive, dest);
    assert.equal(fs.readFileSync(path.join(dest, "python", "python.exe"), "utf-8"), "MZ-TEST");
    assert.equal(
      fs.readFileSync(path.join(dest, "duckdb_extensions", "spatial.duckdb_extension"), "utf-8"),
      "EXT-OK"
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
