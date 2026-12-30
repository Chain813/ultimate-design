"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const updateVerify = require("../updateVerify.cjs");
const hotUpdater = require("../hotUpdater.cjs");
const casUpdater = require("../casUpdater.cjs");
const runtimeManager = require("../runtimeManager.cjs");

function generateTestEd25519Keypair() {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("ed25519");
  return {
    publicPem: publicKey.export({ type: "spki", format: "pem" }),
    privateKey,
  };
}

function signBytes(rawBuf, privateKey, keyId = "test-key-v1") {
  const sha256 = crypto.createHash("sha256").update(rawBuf).digest("hex");
  const sig = crypto.sign(null, rawBuf, privateKey).toString("base64");
  return JSON.stringify({ alg: "Ed25519", keyId, sha256, sig });
}

function makeMockFetch(routeMap) {
  return async (url) => {
    const key = String(url);
    if (!Object.prototype.hasOwnProperty.call(routeMap, key)) {
      return {
        ok: false,
        status: 404,
        headers: { get: () => "" },
        arrayBuffer: async () => new ArrayBuffer(0),
        text: async () => "",
      };
    }
    const entry = routeMap[key];
    const buf = Buffer.isBuffer(entry) ? entry : Buffer.from(String(entry), "utf-8");
    return {
      ok: true,
      status: 200,
      headers: { get: (h) => (String(h).toLowerCase() === "content-length" ? String(buf.length) : "") },
      arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength),
      text: async () => buf.toString("utf-8"),
      json: async () => JSON.parse(buf.toString("utf-8")),
    };
  };
}

test("embedded ud-2026-v1 public key is a valid Ed25519 SPKI key matching expected raw hex", () => {
  const pem = updateVerify.TRUSTED_UPDATE_PUBLIC_KEYS["ud-2026-v1"];
  assert.ok(pem && pem.includes("BEGIN PUBLIC KEY"));
  const spkiDer = crypto.createPublicKey(pem).export({ type: "spki", format: "der" });
  const raw32 = spkiDer.subarray(spkiDer.length - 32);
  assert.equal(
    raw32.toString("hex"),
    "4fd87defba3a9889a0979b88edbbad36b3c8cc1737c34810f28abe79ac781156"
  );
});

test("isTrustedUpdateUrl enforces HTTPS-only and strict official host allowlist", () => {
  assert.equal(
    updateVerify.isTrustedUpdateUrl(
      "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json"
    ),
    true
  );
  assert.equal(
    updateVerify.isTrustedUpdateUrl(
      "https://github.com/Chain813/ultimate-design/releases/latest/download/channel-stable.json"
    ),
    true
  );
  assert.equal(
    updateVerify.isTrustedUpdateUrl(
      "https://objects.githubusercontent.com/github-production-release-asset/foo.zip"
    ),
    true
  );

  // Reject plaintext HTTP, untrusted hosts, credentials, and dangerous schemes
  assert.equal(
    updateVerify.isTrustedUpdateUrl(
      "http://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json"
    ),
    false
  );
  assert.equal(
    updateVerify.isTrustedUpdateUrl("https://evil.example.com/hot-update-manifest.json"),
    false
  );
  assert.equal(
    updateVerify.isTrustedUpdateUrl("https://user:pass@github.com/Chain813/ultimate-design/a.json"),
    false
  );
  assert.equal(updateVerify.isTrustedUpdateUrl("file:///C:/Windows/win.ini"), false);
  assert.equal(updateVerify.isTrustedUpdateUrl("javascript:alert(1)"), false);
  assert.equal(updateVerify.isTrustedUpdateUrl("http://127.0.0.1:8080/m.json"), false);
  assert.equal(
    updateVerify.isTrustedUpdateUrl("http://127.0.0.1:8080/m.json", { allowLocalhostHttp: true }),
    true
  );
});

test("verifyManifestSignature accepts valid Ed25519 signature and rejects tampering, wrong keyId, or bad sig", () => {
  const { publicPem, privateKey } = generateTestEd25519Keypair();
  const publicKeys = { "test-key-v1": publicPem };
  const raw = Buffer.from('{"version":"7.4.1","notes":"ok"}\n', "utf-8");
  const sigJson = signBytes(raw, privateKey, "test-key-v1");

  const res = updateVerify.verifyManifestSignature(raw, sigJson, { publicKeys });
  assert.equal(res.ok, true);
  assert.equal(res.keyId, "test-key-v1");

  // Tampered manifest bytes -> rejected
  assert.throws(
    () =>
      updateVerify.verifyManifestSignature(
        Buffer.from('{"version":"7.4.1","notes":"pwned"}\n', "utf-8"),
        sigJson,
        { publicKeys }
      ),
    /SHA-256|签名/
  );

  // Wrong keyId -> rejected
  const wrongKeySig = signBytes(raw, privateKey, "unknown-key");
  assert.throws(
    () => updateVerify.verifyManifestSignature(raw, wrongKeySig, { publicKeys }),
    /密钥 ID/
  );

  // Valid sha256 but forged signature bytes -> rejected
  const parsedSig = JSON.parse(sigJson);
  parsedSig.sig = Buffer.alloc(64, 0x42).toString("base64");
  assert.throws(
    () => updateVerify.verifyManifestSignature(raw, JSON.stringify(parsedSig), { publicKeys }),
    /Ed25519|签名/
  );
});

test("hotUpdater enforces signed manifests, trusted HTTPS URLs, and mandatory SHA-256", async () => {
  const { publicPem, privateKey } = generateTestEd25519Keypair();
  const publicKeys = { "test-key-v1": publicPem };
  const feedUrl = "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json";
  const goodSha = "a".repeat(64);
  const manifestObj = {
    version: "7.4.0",
    bundleVersion: "7.4.0-hot.99",
    minShellVersion: "7.4.0",
    hotBundleUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.99.zip",
    hotBundleMirrors: ["http://evil.attacker.com/pwn.zip"],
    hotBundleSha256: goodSha,
    installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe",
    installerSha256: goodSha,
    installerBytes: 500000,
    notes: "signed test",
  };
  const rawManifest = Buffer.from(JSON.stringify(manifestObj), "utf-8");
  const rawSig = signBytes(rawManifest, privateKey, "test-key-v1");

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "ud-hot-test-"));
  try {
    // 1. Valid signed manifest passes and filters out untrusted http mirror
    const checkOk = await hotUpdater.checkForHotUpdate({
      feedUrl,
      userDataDir: tmpDir,
      currentVersion: "7.4.0-hot.9",
      bundledShellVersion: "7.4.0",
      fetchImpl: makeMockFetch({ [feedUrl]: rawManifest, [`${feedUrl}.sig`]: rawSig }),
      publicKeys,
    });
    assert.equal(checkOk.status, "hot-update-available");
    assert.equal(checkOk.signatureKeyId, "test-key-v1");
    assert.equal(checkOk.latestVersion, "7.4.0-hot.99");
    assert.deepEqual(checkOk.hotBundleMirrors, []);

    // 2. Missing .sig fails closed
    await assert.rejects(
      () =>
        hotUpdater.checkForHotUpdate({
          feedUrl,
          userDataDir: tmpDir,
          currentVersion: "7.4.0-hot.9",
          bundledShellVersion: "7.4.0",
          fetchImpl: makeMockFetch({ [feedUrl]: rawManifest }),
          publicKeys,
        }),
      /签名|404|失败/
    );

    // 3. Empty expectedSha256 MUST fail closed in both installer and hot bundle downloads
    await assert.rejects(
      () =>
        hotUpdater.downloadAndStageFullInstaller({
          installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe",
          expectedSha256: "",
          userDataDir: tmpDir,
          fetchImpl: makeMockFetch({}),
        }),
      /sha256|SHA-256/i
    );
    await assert.rejects(
      () =>
        hotUpdater.downloadAndInstallHotBundle({
          hotBundleUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.99.zip",
          expectedSha256: "",
          latestVersion: "7.4.0-hot.99",
          userDataDir: tmpDir,
          bundledShellVersion: "7.4.0",
          fetchImpl: makeMockFetch({}),
        }),
      /sha256|SHA-256/i
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("casUpdater rejects unsigned manifests and path traversal in version/runtimeId/archiveName", async () => {
  const { publicPem, privateKey } = generateTestEd25519Keypair();
  const publicKeys = { "test-key-v1": publicPem };
  // Use a non-default trusted HTTPS URL so single-URL fetch surfaces the exact validation error directly
  const channelUrl = "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/channel-v7.5.0.json";
  const goodSha = "b".repeat(64);

  const makeChannel = (overrides = {}) => ({
    schemaVersion: 1,
    version: "7.5.0",
    releaseTag: "v7.5.0",
    runtime: {
      runtimeId: "py313-desktop-win64-1234567890ab",
      archiveName: "UltimateDESIGN-Runtime-py313.tar.zst",
      url: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/runtime/rt.tar.zst",
      sha256: goodSha,
      bytes: 1000,
    },
    layers: [
      {
        id: "app",
        layerHash: "abcdef1234567890",
        archiveName: "ud-layer-app-abcdef1234567890.tar.zst",
        url: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/ud-layer-app-abcdef1234567890.tar.zst",
        sha256: goodSha,
        bytes: 1000,
      },
    ],
    ...overrides,
  });

  // Malicious traversal version even if validly signed -> rejected
  const evilVer = Buffer.from(JSON.stringify(makeChannel({ version: "9.0.0/../../pwn" })), "utf-8");
  await assert.rejects(
    () =>
      casUpdater.fetchChannelManifest({
        channelUrl,
        fetchImpl: makeMockFetch({
          [channelUrl]: evilVer,
          [`${channelUrl}.sig`]: signBytes(evilVer, privateKey, "test-key-v1"),
        }),
        publicKeys,
      }),
    /路径穿越|非法|版本/
  );

  // Malicious traversal archiveName -> rejected
  const badLayerChannel = makeChannel();
  badLayerChannel.layers[0].archiveName = "..\\evil.tar.zst";
  const evilArch = Buffer.from(JSON.stringify(badLayerChannel), "utf-8");
  await assert.rejects(
    () =>
      casUpdater.fetchChannelManifest({
        channelUrl,
        fetchImpl: makeMockFetch({
          [channelUrl]: evilArch,
          [`${channelUrl}.sig`]: signBytes(evilArch, privateKey, "test-key-v1"),
        }),
        publicKeys,
      }),
    /路径穿越|非法|归档/
  );

  // Untrusted HTTP layer URL -> rejected
  const httpLayerChannel = makeChannel();
  httpLayerChannel.layers[0].url = "http://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/a.tar.zst";
  const evilUrlBuf = Buffer.from(JSON.stringify(httpLayerChannel), "utf-8");
  await assert.rejects(
    () =>
      casUpdater.fetchChannelManifest({
        channelUrl,
        fetchImpl: makeMockFetch({
          [channelUrl]: evilUrlBuf,
          [`${channelUrl}.sig`]: signBytes(evilUrlBuf, privateKey, "test-key-v1"),
        }),
        publicKeys,
      }),
    /HTTPS|下载/
  );
});

test("runtimeManager rejects symlink, hardlink, and traversal entries in tar verbose listing", () => {
  // Valid listing passes
  runtimeManager.validateTarVerboseListing(
    [
      "drwxr-xr-x  0 root   root        0 Dec 30 10:00 python/",
      "-rw-r--r--  0 root   root     1234 Dec 30 10:00 python/python.exe",
    ].join("\n")
  );

  // Symlink rejected
  assert.throws(
    () =>
      runtimeManager.validateTarVerboseListing(
        "lrwxrwxrwx  0 root   root        0 Dec 30 10:00 python/pwn -> /etc/passwd"
      ),
    /符号链接/
  );

  // Hardlink rejected
  assert.throws(
    () =>
      runtimeManager.validateTarVerboseListing(
        "hrw-r--r--  0 root   root        0 Dec 30 10:00 python/pwn link to ../evil.dll"
      ),
    /硬链接/
  );

  // Traversal rejected
  assert.throws(
    () =>
      runtimeManager.validateTarVerboseListing(
        "-rw-r--r--  0 root   root      100 Dec 30 10:00 ../../evil.exe"
      ),
    /不安全/
  );
});

test("resolveSafeDistFile blocks sibling-prefix traversal and parent escape", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ud-dist-test-"));
  try {
    const distDir = path.join(root, "dist");
    const siblingDir = path.join(root, "dist-secret");
    fs.mkdirSync(distDir, { recursive: true });
    fs.mkdirSync(siblingDir, { recursive: true });
    fs.writeFileSync(path.join(distDir, "index.html"), "<h1>ok</h1>");
    fs.writeFileSync(path.join(siblingDir, "secret.txt"), "top-secret");

    assert.ok(updateVerify.resolveSafeDistFile(distDir, "/index.html"));
    assert.equal(updateVerify.resolveSafeDistFile(distDir, "/../dist-secret/secret.txt"), null);
    assert.equal(updateVerify.resolveSafeDistFile(distDir, "/../../Windows/win.ini"), null);
    assert.equal(updateVerify.resolveSafeDistFile(distDir, "/index.html\0.png"), null);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
