import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const hotUpdater = require("../../electron/hotUpdater.cjs");

function createTestEd25519Keypair() {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("ed25519");
  return {
    publicKeys: { "test-v1": publicKey.export({ type: "spki", format: "pem" }) },
    privateKey,
  };
}

function makeSignedManifestBuffers(payload, privateKey) {
  const raw = Buffer.from(JSON.stringify(payload), "utf-8");
  const sha256 = crypto.createHash("sha256").update(raw).digest("hex");
  const sig = crypto.sign(null, raw, privateKey).toString("base64");
  const sigBuf = Buffer.from(
    JSON.stringify({ alg: "Ed25519", keyId: "test-v1", sha256, sig }),
    "utf-8"
  );
  return { raw, sigBuf };
}

function bufResp(buf) {
  return {
    ok: true,
    status: 200,
    headers: new Map([["content-length", String(buf.length)]]),
    arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength),
    text: async () => buf.toString("utf-8"),
    json: async () => JSON.parse(buf.toString("utf-8")),
  };
}

function crc32Raw(buf) {
  let c = 0xffffffff;
  for (const byte of buf) {
    c ^= byte;
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

/**
 * Minimal standard ZIP writer for isolated unit tests (Deflate + Store).
 */
function writeTestZip(zipPath, filesMap) {
  const localParts = [];
  const cdParts = [];
  let offset = 0;

  for (const [name, content] of Object.entries(filesMap)) {
    const nameBuf = Buffer.from(name, "utf-8");
    const rawBuf = Buffer.isBuffer(content) ? content : Buffer.from(content, "utf-8");
    const deflated = zlib.deflateRawSync(rawBuf);
    const useDeflate = deflated.length < rawBuf.length;
    const body = useDeflate ? deflated : rawBuf;
    const method = useDeflate ? 8 : 0;
    const crc = crc32Raw(rawBuf);

    const local = Buffer.alloc(30 + nameBuf.length);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6);
    local.writeUInt16LE(method, 8);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(body.length, 18);
    local.writeUInt32LE(rawBuf.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    nameBuf.copy(local, 30);

    const cd = Buffer.alloc(46 + nameBuf.length);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    cd.writeUInt16LE(20, 6);
    cd.writeUInt16LE(0x0800, 8);
    cd.writeUInt16LE(method, 10);
    cd.writeUInt32LE(crc, 16);
    cd.writeUInt32LE(body.length, 20);
    cd.writeUInt32LE(rawBuf.length, 24);
    cd.writeUInt16LE(nameBuf.length, 28);
    cd.writeUInt32LE(offset, 42);
    nameBuf.copy(cd, 46);

    localParts.push(local, body);
    cdParts.push(cd);
    offset += local.length + body.length;
  }

  const cdBuf = Buffer.concat(cdParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(cdParts.length, 8);
  eocd.writeUInt16LE(cdParts.length, 10);
  eocd.writeUInt32LE(cdBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);

  fs.writeFileSync(zipPath, Buffer.concat([...localParts, cdBuf, eocd]));
}

test("DEFAULT_HOT_UPDATE_FEED_URL targets China OSS mirror, migrates legacy GitHub URLs, and keeps GitHub fallback", () => {
  assert.equal(
    hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
    "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json"
  );
  assert.equal(
    hotUpdater.FALLBACK_HOT_UPDATE_FEED_URL,
    "https://github.com/Chain813/ultimate-design/releases/latest/download/hot-update-manifest.json"
  );
  assert.equal(
    hotUpdater.normalizeHotUpdateFeedUrl(
      "https://github.com/Chain813/urban-planning-system/releases/latest/download/hot-update-manifest.json"
    ),
    hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL
  );
  assert.equal(
    hotUpdater.normalizeHotUpdateFeedUrl(
      "https://github.com/Chain813/ultimate-design/releases/latest/download/hot-update-manifest.json"
    ),
    hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL
  );
  assert.deepEqual(
    hotUpdater.resolveHotUpdateFeedCandidates(hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL),
    [hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL, hotUpdater.FALLBACK_HOT_UPDATE_FEED_URL]
  );
  assert.equal(
    hotUpdater.normalizeHotUpdateFeedUrl("https://mirror.example.edu.cn/hot-update-manifest.json"),
    hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL
  );
  assert.deepEqual(
    hotUpdater.resolveHotUpdateFeedCandidates("https://mirror.example.edu.cn/hot-update-manifest.json"),
    []
  );
});

test("compareVersions handles semver and +hot ordinals", () => {
  assert.equal(hotUpdater.compareVersions("7.2.0+hot.1", "7.2.0"), 1);
  assert.equal(hotUpdater.compareVersions("7.2.1", "7.2.0+hot.9"), 1);
  assert.equal(hotUpdater.compareVersions("7.2.0+hot.2", "7.2.0+hot.1"), 1);
  assert.equal(hotUpdater.compareVersions("7.2.0", "7.2.0"), 0);
  assert.equal(hotUpdater.compareVersions("7.1.9", "7.2.0"), -1);
});

test("extractZipSafely blocks directory traversal / zip-slip", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-hot-slip-"));
  try {
    const badZip = path.join(tmp, "evil.zip");
    writeTestZip(badZip, {
      "../escape.txt": "pwned",
    });
    assert.throws(
      () => hotUpdater.extractZipSafely(badZip, path.join(tmp, "out")),
      /越界路径/
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("hot bundle lifecycle: stage, confirm boot, crash-loop rollback, and shell upgrade retirement", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-hot-life-"));
  try {
    const userData = path.join(tmp, "userData");
    const zipPath = path.join(tmp, "bundle.zip");
    writeTestZip(zipPath, {
      "hot-bundle-meta.json": JSON.stringify({
        schemaVersion: 1,
        bundleVersion: "7.2.0+hot.1",
        minShellVersion: "7.0.0",
        notes: "UI polish hotfix",
      }),
      "frontend-dist/index.html": "<!doctype html><html><body>hot</body></html>",
      "workspace-patch/src/__init__.py": "# hot patch\n",
    });

    const sha = hotUpdater.computeFileSha256(zipPath);
    const staged = hotUpdater.stageExtractedHotBundle({
      zipPath,
      expectedSha256: sha,
      userDataDir: userData,
      bundledShellVersion: "7.2.0",
    });
    assert.equal(staged.bundleVersion, "7.2.0+hot.1");
    assert.equal(staged.verified, false);

    // Boot 1 & 2 succeed to resolve while unconfirmed
    assert.ok(hotUpdater.resolveActiveHotBundle(userData, "7.2.0"));
    assert.ok(hotUpdater.resolveActiveHotBundle(userData, "7.2.0"));
    // Boot 3 without confirm triggers crash-loop auto-rollback!
    assert.equal(hotUpdater.resolveActiveHotBundle(userData, "7.2.0"), null);

    // Re-stage and confirm healthy boot -> persists across arbitrary restarts
    hotUpdater.stageExtractedHotBundle({
      zipPath,
      expectedSha256: sha,
      userDataDir: userData,
      bundledShellVersion: "7.2.0",
    });
    const active = hotUpdater.resolveActiveHotBundle(userData, "7.2.0");
    assert.ok(active);
    assert.equal(hotUpdater.confirmHotBundleBoot(userData), true);
    assert.ok(hotUpdater.resolveActiveHotBundle(userData, "7.2.0"));
    assert.equal(
      hotUpdater.getEffectiveAppVersion("7.2.0", active),
      "7.2.0+hot.1"
    );

    // Installing a newer full installer (7.2.1) automatically retires older 7.2.0+hot.1
    assert.equal(hotUpdater.resolveActiveHotBundle(userData, "7.2.1"), null);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("checkForHotUpdate detects hot-update-available, up-to-date, and installer-required", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-hot-check-"));
  try {
    const userData = path.join(tmp, "userData");
    const { publicKeys, privateKey } = createTestEd25519Keypair();
    const trustedFeed = "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json";
    const mockFetch = (payload) => {
      const { raw, sigBuf } = makeSignedManifestBuffers(payload, privateKey);
      return async (url) => (String(url).endsWith(".sig") ? bufResp(sigBuf) : bufResp(raw));
    };

    const resAvail = await hotUpdater.checkForHotUpdate({
      feedUrl: trustedFeed,
      bundledShellVersion: "7.2.0",
      userDataDir: userData,
      publicKeys,
      fetchImpl: mockFetch({
        bundleVersion: "7.2.0+hot.2",
        minShellVersion: "7.0.0",
        hotBundleUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.2.0/bundle.zip",
        hotBundleSha256: "a".repeat(64),
        hotBundleBytes: 5120000,
      }),
    });
    assert.equal(resAvail.status, "hot-update-available");

    const resReq = await hotUpdater.checkForHotUpdate({
      feedUrl: trustedFeed,
      bundledShellVersion: "7.2.0",
      userDataDir: userData,
      publicKeys,
      fetchImpl: mockFetch({
        bundleVersion: "8.0.0",
        minShellVersion: "8.0.0",
        installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v8.0.0/setup.exe",
      }),
    });
    assert.equal(resReq.status, "installer-required");

    const resUp = await hotUpdater.checkForHotUpdate({
      feedUrl: trustedFeed,
      bundledShellVersion: "7.2.0",
      userDataDir: userData,
      publicKeys,
      fetchImpl: mockFetch({
        bundleVersion: "7.2.0",
        minShellVersion: "7.0.0",
      }),
    });
    assert.equal(resUp.status, "up-to-date");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("autoCheckAndDownloadHotUpdate checks, pulls update, skips offline errors, and avoids duplicate staging", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-hot-auto-"));
  try {
    const userData = path.join(tmp, "userData");
    const { publicKeys, privateKey } = createTestEd25519Keypair();
    const trustedFeed = "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json";
    const zipPath = path.join(tmp, "bundle.zip");
    writeTestZip(zipPath, {
      "hot-bundle-meta.json": JSON.stringify({
        schemaVersion: 1,
        bundleVersion: "7.2.1-hot.1",
        minShellVersion: "7.0.0",
        notes: "Auto background update",
      }),
      "frontend-dist/index.html": "<!doctype html><html><body>auto-updated</body></html>",
    });
    const zipBytes = fs.readFileSync(zipPath);
    const sha = hotUpdater.computeFileSha256(zipPath);

    // Offline network error must fail silently with phase="idle"
    const offlineState = await hotUpdater.autoCheckAndDownloadHotUpdate({
      feedUrl: trustedFeed,
      bundledShellVersion: "7.2.1",
      userDataDir: userData,
      publicKeys,
      fetchImpl: async () => {
        throw new Error("ENOTFOUND offline");
      },
    });
    assert.equal(offlineState.phase, "idle");

    // Online check finds 7.2.1-hot.1 and downloads + stages cleanly
    const signed = makeSignedManifestBuffers(
      {
        bundleVersion: "7.2.1-hot.1",
        minShellVersion: "7.0.0",
        hotBundleUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.2.1/bundle.zip",
        hotBundleSha256: sha,
        hotBundleBytes: zipBytes.length,
        notes: "Auto background update",
      },
      privateKey
    );
    const phases = [];
    const fetchImpl = async (url) => {
      if (url.endsWith("manifest.json")) {
        return bufResp(signed.raw);
      }
      if (url.endsWith("manifest.json.sig")) {
        return bufResp(signed.sigBuf);
      }
      return bufResp(zipBytes);
    };

    const readyState = await hotUpdater.autoCheckAndDownloadHotUpdate({
      feedUrl: trustedFeed,
      bundledShellVersion: "7.2.1",
      userDataDir: userData,
      publicKeys,
      fetchImpl,
      onStateChange: (s) => phases.push(s.phase),
    });
    assert.equal(readyState.phase, "ready");
    assert.equal(readyState.latestVersion, "7.2.1-hot.1");
    assert.ok(phases.includes("checking"));
    assert.ok(phases.includes("downloading"));
    assert.equal(phases.at(-1), "ready");

    // Calling again before restart short-circuits directly to ready without re-downloading
    let fetchCalls = 0;
    const cachedReady = await hotUpdater.autoCheckAndDownloadHotUpdate({
      feedUrl: trustedFeed,
      bundledShellVersion: "7.2.1",
      userDataDir: userData,
      publicKeys,
      fetchImpl: async () => {
        fetchCalls += 1;
        throw new Error("should not fetch again");
      },
    });
    assert.equal(cachedReady.phase, "ready");
    assert.equal(fetchCalls, 0);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("checkForHotUpdate and downloadAndInstallHotBundle automatically fall back across mirrors on failure or hash mismatch", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-hot-mirror-"));
  try {
    const userData = path.join(tmp, "userData");
    const { publicKeys, privateKey } = createTestEd25519Keypair();
    const zipPath = path.join(tmp, "bundle.zip");
    writeTestZip(zipPath, {
      "hot-bundle-meta.json": JSON.stringify({
        schemaVersion: 1,
        bundleVersion: "7.4.0-hot.3",
        minShellVersion: "7.4.0",
        notes: "Mirror fallback test",
      }),
      "frontend-dist/index.html": "<!doctype html><html><body>mirror-ok</body></html>",
    });
    const goodBytes = fs.readFileSync(zipPath);
    const goodSha = hotUpdater.computeFileSha256(zipPath);

    // 1. Default feed: OSS fails -> automatically falls back to GitHub manifest
    const signedFallback = makeSignedManifestBuffers(
      {
        bundleVersion: "7.4.0-hot.3",
        minShellVersion: "7.4.0",
        hotBundleUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/hot.zip",
        hotBundleMirrors: ["https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/hot.zip"],
        hotBundleSha256: goodSha,
        hotBundleBytes: goodBytes.length,
        installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/setup.exe",
        installerMirrors: ["https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/setup.exe"],
      },
      privateKey
    );
    const triedFeeds = [];
    const checkRes = await hotUpdater.checkForHotUpdate({
      feedUrl: hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
      bundledShellVersion: "7.4.0",
      userDataDir: userData,
      publicKeys,
      fetchImpl: async (url) => {
        if (!url.endsWith(".sig")) triedFeeds.push(url);
        if (url === hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL) {
          throw new Error("OSS transient timeout");
        }
        if (url.endsWith(".sig")) {
          return bufResp(signedFallback.sigBuf);
        }
        return bufResp(signedFallback.raw);
      },
    });
    assert.deepEqual(triedFeeds, [
      hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
      hotUpdater.FALLBACK_HOT_UPDATE_FEED_URL,
    ]);
    assert.equal(checkRes.status, "hot-update-available");
    assert.equal(checkRes.resolvedFeedUrl, hotUpdater.FALLBACK_HOT_UPDATE_FEED_URL);
    assert.deepEqual(checkRes.hotBundleMirrors, [
      "https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/hot.zip",
    ]);
    assert.deepEqual(checkRes.installerMirrors, [
      "https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/setup.exe",
    ]);

    // 2. Primary ZIP returns corrupt bytes (SHA mismatch) -> automatically falls back to mirror 2
    const triedDownloads = [];
    const record = await hotUpdater.downloadAndInstallHotBundle({
      hotBundleUrl: checkRes.hotBundleUrl,
      hotBundleMirrors: checkRes.hotBundleMirrors,
      expectedSha256: goodSha,
      latestVersion: checkRes.latestVersion,
      notes: "Mirror fallback test",
      userDataDir: userData,
      bundledShellVersion: "7.4.0",
      fetchImpl: async (url) => {
        triedDownloads.push(url);
        const payload = triedDownloads.length === 1 ? Buffer.from("corrupt-data") : goodBytes;
        return {
          ok: true,
          status: 200,
          headers: new Map([["content-length", String(payload.length)]]),
          arrayBuffer: async () => payload.buffer.slice(payload.byteOffset, payload.byteOffset + payload.byteLength),
        };
      },
    });
    assert.deepEqual(triedDownloads, [
      "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/hot.zip",
      "https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/hot.zip",
    ]);
    assert.equal(record.bundleVersion, "7.4.0-hot.3");
    assert.equal(record.sha256, goodSha);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("downloadAndStageFullInstaller enforces SHA-256 + MZ header, resumes via HTTP Range 206, detects tamper, and cleans up after upgrade", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-full-inst-"));
  try {
    const userData = path.join(tmp, "userData");
    const fakeExe = Buffer.concat([Buffer.from("MZ\x90\x00"), Buffer.alloc(4096, 0x41)]);
    const exePathTmp = path.join(tmp, "truth.exe");
    fs.writeFileSync(exePathTmp, fakeExe);
    const goodSha = hotUpdater.computeFileSha256(exePathTmp);

    // 1. Fail-closed when installerSha256 is missing
    await assert.rejects(
      () =>
        hotUpdater.downloadAndStageFullInstaller({
          installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe",
          expectedSha256: "",
          latestVersion: "7.5.0",
          userDataDir: userData,
          bundledShellVersion: "7.4.0",
          fetchImpl: async () => {
            throw new Error("should not fetch without SHA-256");
          },
        }),
      /installerSha256/
    );

    // 2. Pre-seed half-downloaded `.part` file -> verify HTTP Range 206 resume & mirror fallback
    const splitAt = 1024;
    const partDir = path.join(userData, "hot-bundles", "installers");
    fs.mkdirSync(partDir, { recursive: true });
    const partPath = path.join(partDir, "UltimateDESIGN-Setup-7.5.0-x64.exe.part");
    fs.writeFileSync(partPath, fakeExe.subarray(0, splitAt));

    const rangeHeadersSeen = [];
    const urlsTried = [];
    const staged = await hotUpdater.downloadAndStageFullInstaller({
      installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe",
      installerMirrors: ["https://github.com/Chain813/ultimate-design/releases/download/v7.5.0/setup.exe"],
      expectedSha256: goodSha,
      expectedBytes: fakeExe.length,
      latestVersion: "7.5.0",
      notes: "Major 7.5.0 upgrade",
      userDataDir: userData,
      bundledShellVersion: "7.4.0",
      fetchImpl: async (url, init) => {
        urlsTried.push(url);
        const rangeHdr = init?.headers?.Range || "";
        rangeHeadersSeen.push(rangeHdr);
        if (urlsTried.length === 1) {
          throw new Error("OSS transient disconnect");
        }
        assert.equal(rangeHdr, `bytes=${splitAt}-`);
        const tail = fakeExe.subarray(splitAt);
        return {
          ok: true,
          status: 206,
          headers: new Map([
            ["content-length", String(tail.length)],
            ["content-range", `bytes ${splitAt}-${fakeExe.length - 1}/${fakeExe.length}`],
          ]),
          arrayBuffer: async () => tail.buffer.slice(tail.byteOffset, tail.byteOffset + tail.byteLength),
        };
      },
    });

    assert.equal(urlsTried.length, 2);
    assert.equal(staged.version, "7.5.0");
    assert.equal(staged.sha256, goodSha);
    assert.equal(staged.bytes, fakeExe.length);
    assert.ok(fs.existsSync(staged.installerPath));
    assert.equal(fs.existsSync(partPath), false);

    // 3. Already staged -> short-circuits with 0 network calls
    const cached = await hotUpdater.downloadAndStageFullInstaller({
      installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe",
      expectedSha256: goodSha,
      expectedBytes: fakeExe.length,
      latestVersion: "7.5.0",
      userDataDir: userData,
      bundledShellVersion: "7.4.0",
      fetchImpl: async () => {
        throw new Error("must not fetch when already staged & verified");
      },
    });
    assert.equal(cached.sha256, goodSha);

    // 4. verifyStagedInstallerBeforeLaunch returns silent NSIS args and blocks tampering
    const verified = hotUpdater.verifyStagedInstallerBeforeLaunch(userData, "7.4.0");
    assert.deepEqual(verified.silentArgs, ["--updated", "--force-run", "/S"]);
    assert.equal(verified.version, "7.5.0");

    // Simulate on-disk tampering -> must fail closed and delete corrupt file
    const tampered = Buffer.from(fakeExe);
    tampered[tampered.length - 1] ^= 0xff;
    fs.writeFileSync(staged.installerPath, tampered);
    assert.throws(
      () => hotUpdater.verifyStagedInstallerBeforeLaunch(userData, "7.4.0"),
      /SHA-256 复验失败/
    );
    assert.equal(fs.existsSync(staged.installerPath), false);

    // 5. Re-stage and confirm boot on upgraded shell 7.5.0 automatically cleans up the 7.5.0 installer cache
    fs.writeFileSync(staged.installerPath, fakeExe);
    await hotUpdater.downloadAndStageFullInstaller({
      installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe",
      expectedSha256: goodSha,
      expectedBytes: fakeExe.length,
      latestVersion: "7.5.0",
      userDataDir: userData,
      bundledShellVersion: "7.4.0",
      fetchImpl: async () => {
        throw new Error("should fast-path");
      },
    });
    assert.ok(hotUpdater.resolveStagedInstaller(userData, "7.4.0"));
    assert.equal(hotUpdater.cleanupSupersededStagedInstaller(userData, "7.5.0"), true);
    assert.equal(hotUpdater.resolveStagedInstaller(userData, "7.5.0"), null);
    assert.equal(fs.existsSync(staged.installerPath), false);

    // 6. Manifest with bundleVersion="7.5.0-hot.1" must stage base shell "7.5.0" (prevents post-upgrade infinite loop)
    //    AND corrupt partial resume on mirror 1 retries cleanly from byte 0 on mirror 1 before falling back
    const stalePart = path.join(partDir, "UltimateDESIGN-Setup-7.5.0-x64.exe.part");
    fs.writeFileSync(stalePart, Buffer.concat([Buffer.from("MZ"), Buffer.alloc(510, 0x99)]));
    const mirror1Calls = [];
    const stagedNormalized = await hotUpdater.downloadAndStageFullInstaller({
      installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe",
      installerMirrors: ["https://github.com/Chain813/ultimate-design/releases/download/v7.5.0/setup.exe"],
      expectedSha256: goodSha,
      expectedBytes: fakeExe.length,
      latestVersion: "7.5.0-hot.1",
      userDataDir: userData,
      bundledShellVersion: "7.4.0",
      fetchImpl: async (url, init) => {
        mirror1Calls.push({ url, range: init?.headers?.Range || "" });
        if (init?.headers?.Range) {
          const tail = fakeExe.subarray(512);
          return {
            ok: true,
            status: 206,
            headers: new Map([
              ["content-length", String(tail.length)],
              ["content-range", `bytes 512-${fakeExe.length - 1}/${fakeExe.length}`],
            ]),
            arrayBuffer: async () => tail.buffer.slice(tail.byteOffset, tail.byteOffset + tail.byteLength),
          };
        }
        return {
          ok: true,
          status: 200,
          headers: new Map([["content-length", String(fakeExe.length)]]),
          arrayBuffer: async () => fakeExe.buffer.slice(fakeExe.byteOffset, fakeExe.byteOffset + fakeExe.byteLength),
        };
      },
    });
    assert.equal(stagedNormalized.version, "7.5.0");
    assert.equal(mirror1Calls.length, 2);
    assert.equal(mirror1Calls[0].url, "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe");
    assert.equal(mirror1Calls[0].range, "bytes=512-");
    assert.equal(mirror1Calls[1].url, "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe");
    assert.equal(mirror1Calls[1].range, "");
    assert.equal(hotUpdater.cleanupSupersededStagedInstaller(userData, "7.5.0"), true);
    assert.equal(hotUpdater.resolveStagedInstaller(userData, "7.5.0"), null);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("pure 3-part SemVer hot-updates compare cleanly above legacy -hot.N and base shells", () => {
  assert.ok(hotUpdater.compareVersions("7.4.2", "7.4.1-hot.2") > 0);
  assert.ok(hotUpdater.compareVersions("7.4.2", "7.4.0-hot.10") > 0);
  assert.ok(hotUpdater.compareVersions("7.4.2", "7.4.1") > 0);
  assert.ok(hotUpdater.compareVersions("7.4.2", "7.4.0") > 0);
  assert.equal(hotUpdater.compareVersions("7.4.2", "7.4.2"), 0);
  assert.equal(hotUpdater.shellSatisfiesMin("7.4.0", "7.4.0"), true);
  assert.equal(hotUpdater.shellSatisfiesMin("7.4.1", "7.4.0"), true);
});
