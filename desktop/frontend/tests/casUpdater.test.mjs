import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const casUpdater = require("../../electron/casUpdater.cjs");
const hotUpdater = require("../../electron/hotUpdater.cjs");

function makeSignedJsonRoute(payloadObj) {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("ed25519");
  const raw = Buffer.from(JSON.stringify(payloadObj), "utf-8");
  const sha256 = crypto.createHash("sha256").update(raw).digest("hex");
  const sig = crypto.sign(null, raw, privateKey).toString("base64");
  const sigBuf = Buffer.from(JSON.stringify({ alg: "Ed25519", keyId: "test-v1", sha256, sig }), "utf-8");
  return {
    publicKeys: { "test-v1": publicKey.export({ type: "spki", format: "pem" }) },
    raw,
    sigBuf,
  };
}

test("casUpdater reuses unchanged layers via hardlink or verified copy without downloading them", async (t) => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ud-cas-updater-"));
  try {
    const installRoot = path.join(tmp, "UltimateDESIGN");
    const slot740 = path.join(installRoot, "app-7.4.0");
    const rtDir = path.join(installRoot, "runtime-packs", "py313-desktop-win64-111111111111");
    fs.mkdirSync(path.join(slot740, "resources"), { recursive: true });
    fs.mkdirSync(path.join(rtDir, "python"), { recursive: true });
    fs.writeFileSync(path.join(installRoot, "UltimateDESIGN.exe"), "MZ-LAUNCHER");
    fs.writeFileSync(path.join(slot740, "UltimateDESIGN.exe"), "MZ-ELECTRON-BINARY-SHARED");
    fs.writeFileSync(path.join(slot740, "resources", "app.asar"), "OLD-APP-7.4.0");
    fs.writeFileSync(path.join(rtDir, "python", "python.exe"), "MZ-PY");
    fs.writeFileSync(path.join(rtDir, ".runtime-ready.json"), JSON.stringify({ runtimeId: "py313-desktop-win64-111111111111" }));
    fs.writeFileSync(
      path.join(installRoot, "current.json"),
      JSON.stringify({
        schemaVersion: 1,
        activeSlot: "app-7.4.0",
        activeVersion: "7.4.0",
        previousSlot: "",
        previousVersion: "",
        runtimeId: "py313-desktop-win64-111111111111",
        confirmed: true,
        bootAttempts: 0,
      })
    );
    const electronStat = fs.statSync(path.join(slot740, "UltimateDESIGN.exe"));
    fs.writeFileSync(
      path.join(slot740, "resources", "slot-manifest.json"),
      JSON.stringify({
        schemaVersion: 1,
        version: "7.4.0",
        layers: {
          electron: {
            layerHash: "eeee1111eeee1111",
            files: [{ path: "UltimateDESIGN.exe", sha256: "0".repeat(64), bytes: electronStat.size }],
          },
          app: {
            layerHash: "aaaa1111aaaa1111",
            files: [{ path: "resources/app.asar", sha256: "1".repeat(64), bytes: 13 }],
          },
        },
      })
    );

    const newAppLayerBytes = Buffer.from("FAKE-ZSTD-APP-7.5.0-PAYLOAD-DATA");
    const appTmp = path.join(tmp, "app-layer.tar.zst");
    fs.writeFileSync(appTmp, newAppLayerBytes);
    const appLayerSha = hotUpdater.computeFileSha256(appTmp);

    const channelPayload = {
      schemaVersion: 1,
      version: "7.5.0",
      releaseTag: "v7.5.0",
      notes: "v7.5.0 instant A/B test",
      runtime: {
        runtimeId: "py313-desktop-win64-111111111111",
        archiveName: "rt.tar.zst",
        url: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/runtime/rt.tar.zst",
        sha256: "a".repeat(64),
        bytes: 100,
      },
      layers: [
        {
          id: "electron",
          layerHash: "eeee1111eeee1111", // UNCHANGED -> MUST hardlink, 0 download!
          archiveName: "ud-layer-electron-eeee1111eeee1111.tar.zst",
          url: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/ud-layer-electron-eeee1111eeee1111.tar.zst",
          sha256: "b".repeat(64),
          bytes: 88_000_000,
        },
        {
          id: "app",
          layerHash: "aaaa2222aaaa2222", // CHANGED -> download only this!
          archiveName: "ud-layer-app-aaaa2222aaaa2222.tar.zst",
          url: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/ud-layer-app-aaaa2222aaaa2222.tar.zst",
          mirrors: ["https://github.com/Chain813/ultimate-design/releases/download/v7.5.0/ud-layer-app-aaaa2222aaaa2222.tar.zst"],
          sha256: appLayerSha,
          bytes: newAppLayerBytes.length,
        },
      ],
    };

    const signedChannel = makeSignedJsonRoute(channelPayload);
    const requestedUrls = [];
    const res = await casUpdater.checkAndPrestageSlotUpdate({
      installRoot,
      launcherExe: path.join(installRoot, "UltimateDESIGN.exe"),
      currentSlotDir: slot740,
      runningVersion: "7.4.0",
      publicKeys: signedChannel.publicKeys,
      fetchImpl: async (url) => {
        requestedUrls.push(url);
        if (url.endsWith("channel-stable.json")) {
          const b = signedChannel.raw;
          return {
            ok: true,
            status: 200,
            arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength),
          };
        }
        if (url.endsWith("channel-stable.json.sig")) {
          const b = signedChannel.sigBuf;
          return {
            ok: true,
            status: 200,
            arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength),
          };
        }
        assert.ok(url.includes("ud-layer-app-"), `must NOT download unchanged electron/runtime layer, got ${url}`);
        return {
          ok: true,
          status: 200,
          headers: new Map([["content-length", String(newAppLayerBytes.length)]]),
          arrayBuffer: async () =>
            newAppLayerBytes.buffer.slice(
              newAppLayerBytes.byteOffset,
              newAppLayerBytes.byteOffset + newAppLayerBytes.byteLength
            ),
        };
      },
      extractTarZstImpl: async (_launcher, _archive, destDir) => {
        fs.mkdirSync(path.join(destDir, "resources"), { recursive: true });
        fs.writeFileSync(path.join(destDir, "resources", "app.asar"), "NEW-APP-7.5.0");
      },
    });

    assert.equal(res.phase, "installer-ready");
    assert.equal(res.latestVersion, "7.5.0");
    assert.deepEqual(res.reusedLayers, ["electron"]);
    assert.deepEqual(res.downloadedLayers, ["app"]);
    assert.equal(requestedUrls.length, 3, "only channel-stable.json + .sig + changed app layer fetched");

    // Probe the same directory independently. A hardlink-capable filesystem
    // must exercise the zero-copy path. Sandboxed volumes may deny link().
    const probe = path.join(slot740, "link-probe");
    let linksAllowed = true;
    try {
      fs.linkSync(path.join(slot740, "UltimateDESIGN.exe"), probe);
    } catch (error) {
      if (!["EPERM", "EACCES", "ENOTSUP", "EOPNOTSUPP", "ENOSYS"].includes(error.code)) throw error;
      linksAllowed = false;
      t.diagnostic(`Hardlinks unavailable (${error.code}). Verifying copy fallback.`);
    }
    if (linksAllowed) fs.unlinkSync(probe);
    const newSlot = path.join(installRoot, "app-7.5.0");
    assert.equal(fs.readFileSync(path.join(newSlot, "resources", "app.asar"), "utf-8"), "NEW-APP-7.5.0");
    const oldIno = fs.statSync(path.join(slot740, "UltimateDESIGN.exe")).ino;
    const newIno = fs.statSync(path.join(newSlot, "UltimateDESIGN.exe")).ino;
    if (linksAllowed) {
      assert.equal(newIno, oldIno, "unchanged electron layer must be NTFS hardlinked (same inode)");
    } else {
      assert.notEqual(newIno, oldIno, "copy fallback must produce an independent file");
    }
    for (const slot of [slot740, newSlot]) {
      assert.equal(fs.readFileSync(path.join(slot, "UltimateDESIGN.exe"), "utf8"), "MZ-ELECTRON-BINARY-SHARED");
    }

    // Prepare pending switch & verify pending-switch.json
    const sw = casUpdater.preparePendingSlotSwitch(installRoot, path.join(installRoot, "UltimateDESIGN.exe"));
    assert.equal(sw.ok, true);
    assert.equal(sw.slotName, "app-7.5.0");
    const pending = JSON.parse(fs.readFileSync(path.join(installRoot, "pending-switch.json"), "utf-8"));
    assert.equal(pending.targetSlot, "app-7.5.0");
    assert.equal(pending.targetVersion, "7.5.0");

    // Simulate booted into app-7.5.0 -> confirmSlotBoot -> pruneObsoleteSlots removes app-7.4.0 while keeping app-7.5.0 intact!
    fs.writeFileSync(
      path.join(installRoot, "current.json"),
      JSON.stringify({
        schemaVersion: 1,
        activeSlot: "app-7.5.0",
        activeVersion: "7.5.0",
        previousSlot: "app-7.4.0",
        previousVersion: "7.4.0",
        runtimeId: "py313-desktop-win64-111111111111",
        confirmed: false,
        bootAttempts: 1,
      })
    );
    const conf = casUpdater.confirmSlotBoot(installRoot);
    assert.equal(conf.confirmed, true);
    const removed = casUpdater.pruneObsoleteSlots(installRoot);
    assert.deepEqual(removed, ["app-7.4.0"]);
    // Deleting old hardlink must NEVER harm the new slot's hardlinked binary!
    assert.equal(fs.readFileSync(path.join(newSlot, "UltimateDESIGN.exe"), "utf-8"), "MZ-ELECTRON-BINARY-SHARED");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
