"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const zlib = require("zlib");

const DEFAULT_HOT_UPDATE_FEED_URL =
  "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json";
const FALLBACK_HOT_UPDATE_FEED_URL =
  "https://github.com/Chain813/ultimate-design/releases/latest/download/hot-update-manifest.json";
const LEGACY_HOT_UPDATE_FEED_URLS = new Set([
  "https://github.com/Chain813/urban-planning-system/releases/latest/download/hot-update-manifest.json",
  FALLBACK_HOT_UPDATE_FEED_URL,
]);
const MAX_BOOT_FAILURES_BEFORE_ROLLBACK = 2;
const DEFAULT_MANIFEST_TIMEOUT_MS = 8000;
const DEFAULT_DOWNLOAD_TIMEOUT_MS = 20000;

function normalizeHotUpdateFeedUrl(rawUrl) {
  const cleaned = String(rawUrl || "").trim();
  if (!cleaned || LEGACY_HOT_UPDATE_FEED_URLS.has(cleaned)) {
    return DEFAULT_HOT_UPDATE_FEED_URL;
  }
  return cleaned;
}

function resolveHotUpdateFeedCandidates(rawUrl) {
  const primary = normalizeHotUpdateFeedUrl(rawUrl);
  if (primary === DEFAULT_HOT_UPDATE_FEED_URL) {
    return [DEFAULT_HOT_UPDATE_FEED_URL, FALLBACK_HOT_UPDATE_FEED_URL];
  }
  return [primary];
}

function normalizeHttpUrlList(primaryUrl, extraUrls) {
  const out = [];
  const seen = new Set();
  const push = (val) => {
    const s = String(val || "").trim();
    if (!s || !/^https?:\/\//i.test(s) || seen.has(s)) return;
    seen.add(s);
    out.push(s);
  };
  push(primaryUrl);
  if (Array.isArray(extraUrls)) {
    for (const item of extraUrls) push(item);
  }
  return out;
}

async function fetchWithTimeout(fetchImpl, url, init = {}, timeoutMs = DEFAULT_MANIFEST_TIMEOUT_MS) {
  if (!(timeoutMs > 0) || typeof AbortController !== "function") {
    return fetchImpl(url, init);
  }
  const ctrl = new AbortController();
  const timer = setTimeout(() => {
    ctrl.abort(new Error(`请求超时 (${timeoutMs}ms)`));
  }, timeoutMs);
  if (typeof timer.unref === "function") {
    timer.unref();
  }
  try {
    return await fetchImpl(url, { ...init, signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
  }
}

const CRC32_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let c = i;
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[i] = c >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let c = 0xffffffff;
  for (let i = 0; i < buffer.length; i += 1) {
    c = CRC32_TABLE[(c ^ buffer[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

/**
 * Parse a version string such as "7.2.0", "v7.2.1", "7.2.0+hot.3", or "7.2.0-hot.2"
 * into comparable numeric segments.
 */
function parseVersion(raw) {
  const cleaned = String(raw || "0.0.0").trim().replace(/^v/i, "");
  const hotMatch = /(?:[+-]hot\.?)(\d+)/i.exec(cleaned);
  const corePart = cleaned.split(/[+-]/)[0] || "0.0.0";
  const parts = corePart.split(".").map((n) => {
    const parsed = parseInt(n, 10);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0;
  });
  return {
    major: parts[0] || 0,
    minor: parts[1] || 0,
    patch: parts[2] || 0,
    hot: hotMatch ? parseInt(hotMatch[1], 10) || 0 : 0,
  };
}

/**
 * Return 1 if a > b, -1 if a < b, 0 if equal.
 */
function compareVersions(a, b) {
  const va = parseVersion(a);
  const vb = parseVersion(b);
  for (const key of ["major", "minor", "patch", "hot"]) {
    if (va[key] > vb[key]) return 1;
    if (va[key] < vb[key]) return -1;
  }
  return 0;
}

function shellSatisfiesMin(shellVersion, minShellVersion) {
  if (!minShellVersion) return true;
  return compareVersions(shellVersion, minShellVersion) >= 0;
}

function sanitizeBundleFolderName(version) {
  return String(version || "bundle")
    .trim()
    .replace(/[^a-zA-Z0-9._-]+/g, "_")
    .slice(0, 64);
}

function getHotBundlesRoot(userDataDir) {
  return path.join(userDataDir, "hot-bundles");
}

function getActivePointerPath(userDataDir) {
  return path.join(getHotBundlesRoot(userDataDir), "active.json");
}

function readActiveRecord(userDataDir) {
  const p = getActivePointerPath(userDataDir);
  if (!fs.existsSync(p)) return null;
  try {
    const parsed = JSON.parse(fs.readFileSync(p, "utf-8"));
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch (_err) {
    return null;
  }
}

function writeActiveRecord(userDataDir, record) {
  const root = getHotBundlesRoot(userDataDir);
  fs.mkdirSync(root, { recursive: true });
  const target = getActivePointerPath(userDataDir);
  const tmp = `${target}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(record, null, 2), "utf-8");
  fs.renameSync(tmp, target);
}

function computeFileSha256(filePath) {
  const hash = crypto.createHash("sha256");
  const fd = fs.openSync(filePath, "r");
  try {
    const buf = Buffer.allocUnsafe(1024 * 1024);
    let readBytes = 0;
    while ((readBytes = fs.readSync(fd, buf, 0, buf.length, null)) > 0) {
      hash.update(readBytes === buf.length ? buf : buf.subarray(0, readBytes));
    }
  } finally {
    fs.closeSync(fd);
  }
  return hash.digest("hex").toLowerCase();
}

/**
 * Safe dependency-free ZIP extractor supporting Store (0) and Deflate (8),
 * enforcing zip-slip path containment and per-entry CRC-32 validation.
 */
function extractZipSafely(zipPath, targetDir) {
  const buf = fs.readFileSync(zipPath);
  if (buf.length < 22) {
    throw new Error("热更新包文件过小或已损坏");
  }

  // Locate End of Central Directory (0x06054b50) near EOF
  const minOffset = Math.max(0, buf.length - 65557);
  let eocdOffset = -1;
  for (let pos = buf.length - 22; pos >= minOffset; pos -= 1) {
    if (buf.readUInt32LE(pos) === 0x06054b50) {
      const commentLen = buf.readUInt16LE(pos + 20);
      if (pos + 22 + commentLen === buf.length) {
        eocdOffset = pos;
        break;
      }
    }
  }
  if (eocdOffset === -1) {
    throw new Error("无效的 ZIP 热更新归档格式 (未找到 EOCD)");
  }

  const totalEntries = buf.readUInt16LE(eocdOffset + 10);
  const cdOffset = buf.readUInt32LE(eocdOffset + 16);
  const resolvedRoot = path.resolve(targetDir);
  fs.mkdirSync(resolvedRoot, { recursive: true });

  let cursor = cdOffset;
  let extractedFiles = 0;
  for (let i = 0; i < totalEntries; i += 1) {
    if (cursor + 46 > buf.length || buf.readUInt32LE(cursor) !== 0x02014b50) {
      throw new Error("ZIP 中央目录头损坏");
    }
    const flags = buf.readUInt16LE(cursor + 8);
    const method = buf.readUInt16LE(cursor + 10);
    const expectedCrc = buf.readUInt32LE(cursor + 16);
    const compressedSize = buf.readUInt32LE(cursor + 20);
    const uncompressedSize = buf.readUInt32LE(cursor + 24);
    const nameLen = buf.readUInt16LE(cursor + 28);
    const extraLen = buf.readUInt16LE(cursor + 30);
    const commentLen = buf.readUInt16LE(cursor + 32);
    const localHeaderOffset = buf.readUInt32LE(cursor + 42);

    const rawName = buf.subarray(cursor + 46, cursor + 46 + nameLen);
    const entryName = rawName.toString((flags & 0x0800) !== 0 ? "utf-8" : "latin1");
    cursor += 46 + nameLen + extraLen + commentLen;

    if (!entryName || entryName.endsWith("/") || entryName.endsWith("\\")) {
      continue;
    }

    const normalized = entryName.replace(/\\/g, "/");
    if (normalized.startsWith("/") || /^[a-zA-Z]:/.test(normalized)) {
      throw new Error(`拒绝不安全的绝对路径归档条目: ${entryName}`);
    }
    const outPath = path.resolve(resolvedRoot, normalized);
    const rel = path.relative(resolvedRoot, outPath);
    if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
      throw new Error(`拒绝越界路径归档条目: ${entryName}`);
    }

    if (localHeaderOffset + 30 > buf.length || buf.readUInt32LE(localHeaderOffset) !== 0x04034b50) {
      throw new Error(`ZIP 本地文件头损坏: ${entryName}`);
    }
    const localNameLen = buf.readUInt16LE(localHeaderOffset + 26);
    const localExtraLen = buf.readUInt16LE(localHeaderOffset + 28);
    const dataStart = localHeaderOffset + 30 + localNameLen + localExtraLen;
    const dataEnd = dataStart + compressedSize;
    if (dataEnd > buf.length) {
      throw new Error(`ZIP 数据区越界: ${entryName}`);
    }

    const compressedSlice = buf.subarray(dataStart, dataEnd);
    let outBuf;
    if (method === 0) {
      outBuf = compressedSlice;
    } else if (method === 8) {
      outBuf = zlib.inflateRawSync(compressedSlice);
    } else {
      throw new Error(`不支持的 ZIP 压缩方式 (${method}): ${entryName}`);
    }

    if (outBuf.length !== uncompressedSize) {
      throw new Error(`解压长度不匹配: ${entryName}`);
    }
    if (crc32(outBuf) !== expectedCrc) {
      throw new Error(`文件 CRC 校验失败: ${entryName}`);
    }

    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, outBuf);
    extractedFiles += 1;
  }

  return { extractedFiles };
}

function pruneOldHotBundles(userDataDir, keepBundleDir) {
  const versionsRoot = path.join(getHotBundlesRoot(userDataDir), "versions");
  if (!fs.existsSync(versionsRoot)) return;
  const entries = fs
    .readdirSync(versionsRoot, { withFileTypes: true })
    .filter((d) => d.isDirectory())
    .map((d) => {
      const full = path.join(versionsRoot, d.name);
      let mtime = 0;
      try {
        mtime = fs.statSync(full).mtimeMs;
      } catch (_err) {
        mtime = 0;
      }
      return { full, mtime };
    })
    .sort((a, b) => b.mtime - a.mtime);

  let keptExtras = 0;
  for (const item of entries) {
    if (keepBundleDir && path.resolve(item.full) === path.resolve(keepBundleDir)) {
      continue;
    }
    keptExtras += 1;
    if (keptExtras <= 1) continue;
    try {
      fs.rmSync(item.full, { recursive: true, force: true });
    } catch (_err) {
      // ignore cleanup failure if files locked
    }
  }
}

/**
 * Inspect active hot-bundle state on Electron startup with automatic
 * shell-upgrade retirement and crash-loop auto-rollback.
 */
function resolveActiveHotBundle(userDataDir, bundledShellVersion) {
  const record = readActiveRecord(userDataDir);
  if (!record || record.enabled === false) {
    return null;
  }

  if (!record.bundleDir || !fs.existsSync(record.bundleDir)) {
    writeActiveRecord(userDataDir, {
      ...record,
      enabled: false,
      disabledReason: "missing-bundle-dir",
    });
    return null;
  }

  // Retire hot bundle automatically if the user later installed a newer full NSIS shell
  if (
    record.bundleVersion &&
    compareVersions(record.bundleVersion, bundledShellVersion) <= 0
  ) {
    writeActiveRecord(userDataDir, {
      ...record,
      enabled: false,
      disabledReason: "superseded-by-bundled-shell",
    });
    return null;
  }

  if (!shellSatisfiesMin(bundledShellVersion, record.minShellVersion)) {
    writeActiveRecord(userDataDir, {
      ...record,
      enabled: false,
      disabledReason: "shell-too-old",
    });
    return null;
  }

  const frontendDir = path.join(record.bundleDir, "frontend-dist");
  const workspaceDir = path.join(record.bundleDir, "workspace-patch");
  const hasFrontend = fs.existsSync(path.join(frontendDir, "index.html"));
  const hasWorkspace =
    fs.existsSync(path.join(workspaceDir, "desktop", "backend", "main.py")) ||
    fs.existsSync(path.join(workspaceDir, "src"));
  if (!hasFrontend && !hasWorkspace) {
    writeActiveRecord(userDataDir, {
      ...record,
      enabled: false,
      disabledReason: "empty-bundle-payload",
    });
    return null;
  }

  // Crash-loop guard before verification confirmation
  if (record.pendingVerification && !record.verified) {
    const nextAttempts = Number(record.bootAttempts || 0) + 1;
    if (nextAttempts > MAX_BOOT_FAILURES_BEFORE_ROLLBACK) {
      const rolledBack = {
        ...record,
        enabled: false,
        pendingVerification: false,
        bootAttempts: nextAttempts,
        disabledReason: "auto-rollback-after-boot-failure",
      };
      writeActiveRecord(userDataDir, rolledBack);
      return null;
    }
    writeActiveRecord(userDataDir, {
      ...record,
      bootAttempts: nextAttempts,
    });
  }

  return {
    bundleVersion: record.bundleVersion,
    minShellVersion: record.minShellVersion || bundledShellVersion,
    bundleDir: record.bundleDir,
    frontendDir: hasFrontend ? frontendDir : null,
    workspaceDir: hasWorkspace ? workspaceDir : null,
    verified: Boolean(record.verified),
    notes: record.notes || "",
    installedAt: record.installedAt || "",
  };
}

function confirmHotBundleBoot(userDataDir) {
  const record = readActiveRecord(userDataDir);
  if (!record || record.enabled === false) return false;
  if (record.verified && !record.pendingVerification) return true;
  writeActiveRecord(userDataDir, {
    ...record,
    verified: true,
    pendingVerification: false,
    bootAttempts: 0,
    verifiedAt: new Date().toISOString(),
  });
  return true;
}

function rollbackHotBundle(userDataDir, reason = "manual-user-rollback") {
  const record = readActiveRecord(userDataDir);
  if (!record) return { rolledBack: false };
  writeActiveRecord(userDataDir, {
    ...record,
    enabled: false,
    pendingVerification: false,
    disabledReason: reason,
    disabledAt: new Date().toISOString(),
  });
  return { rolledBack: true, previousVersion: record.bundleVersion || "" };
}

function getEffectiveAppVersion(bundledShellVersion, activeHotBundle) {
  if (
    activeHotBundle &&
    activeHotBundle.bundleVersion &&
    compareVersions(activeHotBundle.bundleVersion, bundledShellVersion) > 0
  ) {
    return activeHotBundle.bundleVersion;
  }
  return bundledShellVersion;
}

function getHotUpdateStatusSnapshot(userDataDir, bundledShellVersion, feedUrl) {
  const record = readActiveRecord(userDataDir);
  const active =
    record &&
    record.enabled !== false &&
    record.bundleDir &&
    fs.existsSync(record.bundleDir) &&
    compareVersions(record.bundleVersion, bundledShellVersion) > 0
      ? record
      : null;
  return {
    shellVersion: bundledShellVersion,
    effectiveVersion: active ? active.bundleVersion : bundledShellVersion,
    hotUpdateActive: Boolean(active),
    verified: Boolean(active?.verified),
    installedAt: active?.installedAt || "",
    notes: active?.notes || "",
    lastDisabledReason: !active ? record?.disabledReason || "" : "",
    feedUrl: normalizeHotUpdateFeedUrl(feedUrl),
  };
}

async function checkForHotUpdate({
  feedUrl = DEFAULT_HOT_UPDATE_FEED_URL,
  bundledShellVersion,
  userDataDir,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_MANIFEST_TIMEOUT_MS,
}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }
  const targetUrl = normalizeHotUpdateFeedUrl(feedUrl);
  const feedCandidates = resolveHotUpdateFeedCandidates(targetUrl);

  let manifest = null;
  let resolvedFeedUrl = "";
  let lastErr = null;
  for (const candidateUrl of feedCandidates) {
    try {
      const res = await fetchWithTimeout(
        fetchImpl,
        candidateUrl,
        { headers: { Accept: "application/json", "Cache-Control": "no-cache" } },
        timeoutMs
      );
      if (!res || !res.ok) {
        throw new Error(`检查更新失败 (HTTP ${res ? res.status : "unknown"})`);
      }
      const parsed = await res.json();
      if (!parsed || typeof parsed !== "object") {
        throw new Error("热更新清单格式无效");
      }
      const ver = String(parsed.bundleVersion || parsed.version || "").trim();
      if (!ver) {
        throw new Error("热更新清单缺少版本号");
      }
      manifest = parsed;
      resolvedFeedUrl = candidateUrl;
      break;
    } catch (err) {
      lastErr = err instanceof Error ? err : new Error(String(err));
    }
  }
  if (!manifest) {
    throw lastErr || new Error("检查更新失败：所有更新源均不可达");
  }

  const latestVersion = String(manifest.bundleVersion || manifest.version || "").trim();
  const snapshot = getHotUpdateStatusSnapshot(userDataDir, bundledShellVersion, targetUrl);
  const currentVersion = snapshot.effectiveVersion;

  const installerCandidates = normalizeHttpUrlList(manifest.installerUrl, manifest.installerMirrors);
  const installerUrl = installerCandidates[0] || "";
  const installerMirrors = installerCandidates.slice(1);
  const hotBundleCandidates = normalizeHttpUrlList(manifest.hotBundleUrl, manifest.hotBundleMirrors);
  const hotBundleUrl = hotBundleCandidates[0] || "";
  const hotBundleMirrors = hotBundleCandidates.slice(1);

  if (compareVersions(latestVersion, currentVersion) <= 0) {
    return {
      status: "up-to-date",
      currentVersion,
      shellVersion: bundledShellVersion,
      latestVersion,
      notes: String(manifest.notes || ""),
      publishedAt: String(manifest.publishedAt || ""),
      installerUrl,
      installerMirrors,
      resolvedFeedUrl,
      manifest,
    };
  }

  const minShellVersion = String(manifest.minShellVersion || bundledShellVersion).trim();
  if (!shellSatisfiesMin(bundledShellVersion, minShellVersion)) {
    return {
      status: "installer-required",
      currentVersion,
      shellVersion: bundledShellVersion,
      latestVersion,
      minShellVersion,
      notes: String(manifest.notes || ""),
      publishedAt: String(manifest.publishedAt || ""),
      installerUrl,
      installerMirrors,
      resolvedFeedUrl,
      manifest,
    };
  }

  if (!hotBundleUrl) {
    return {
      status: "installer-required",
      currentVersion,
      shellVersion: bundledShellVersion,
      latestVersion,
      minShellVersion,
      notes: String(manifest.notes || ""),
      publishedAt: String(manifest.publishedAt || ""),
      installerUrl,
      installerMirrors,
      resolvedFeedUrl,
      manifest,
    };
  }

  return {
    status: "hot-update-available",
    currentVersion,
    shellVersion: bundledShellVersion,
    latestVersion,
    minShellVersion,
    hotBundleUrl,
    hotBundleMirrors,
    hotBundleSha256: String(manifest.hotBundleSha256 || "").toLowerCase(),
    hotBundleBytes: Number(manifest.hotBundleBytes || 0),
    notes: String(manifest.notes || ""),
    publishedAt: String(manifest.publishedAt || ""),
    installerUrl,
    installerMirrors,
    resolvedFeedUrl,
    manifest,
  };
}

function stageExtractedHotBundle({
  zipPath,
  expectedSha256 = "",
  bundleVersionOverride = "",
  notesOverride = "",
  source = "remote",
  userDataDir,
  bundledShellVersion,
}) {
  if (!fs.existsSync(zipPath)) {
    throw new Error(`未找到热更新归档文件: ${zipPath}`);
  }
  const actualSha = computeFileSha256(zipPath);
  const normExpected = String(expectedSha256 || "").trim().toLowerCase();
  if (normExpected && actualSha !== normExpected) {
    throw new Error(`热更新包 SHA-256 校验失败 (期望 ${normExpected.slice(0, 12)}，实际 ${actualSha.slice(0, 12)})`);
  }

  const stageTmpDir = path.join(
    getHotBundlesRoot(userDataDir),
    "staging",
    `stage-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`
  );
  try {
    extractZipSafely(zipPath, stageTmpDir);

    const metaPath = path.join(stageTmpDir, "hot-bundle-meta.json");
    let meta = {};
    if (fs.existsSync(metaPath)) {
      meta = JSON.parse(fs.readFileSync(metaPath, "utf-8"));
    }

    const bundleVersion = String(
      bundleVersionOverride || meta.bundleVersion || meta.version || ""
    ).trim();
    if (!bundleVersion) {
      throw new Error("热更新包缺少版本标识 (hot-bundle-meta.json)");
    }
    if (compareVersions(bundleVersion, bundledShellVersion) <= 0) {
      throw new Error(
        `热更新包版本 (${bundleVersion}) 不高于当前内置壳版本 (${bundledShellVersion})`
      );
    }
    const minShell = String(meta.minShellVersion || bundledShellVersion).trim();
    if (!shellSatisfiesMin(bundledShellVersion, minShell)) {
      throw new Error(
        `此热更新包要求内核版本 >= ${minShell}，当前内置壳为 ${bundledShellVersion}，请改用完整安装包`
      );
    }

    const hasFrontend = fs.existsSync(path.join(stageTmpDir, "frontend-dist", "index.html"));
    const hasWorkspace =
      fs.existsSync(path.join(stageTmpDir, "workspace-patch", "desktop", "backend", "main.py")) ||
      fs.existsSync(path.join(stageTmpDir, "workspace-patch", "src"));
    if (!hasFrontend && !hasWorkspace) {
      throw new Error("热更新包不含有效的前端 (frontend-dist) 或后端 (workspace-patch) 资源");
    }

    const folderName = sanitizeBundleFolderName(bundleVersion);
    const finalBundleDir = path.join(getHotBundlesRoot(userDataDir), "versions", folderName);
    if (fs.existsSync(finalBundleDir)) {
      fs.rmSync(finalBundleDir, { recursive: true, force: true });
    }
    fs.mkdirSync(path.dirname(finalBundleDir), { recursive: true });
    fs.renameSync(stageTmpDir, finalBundleDir);

    const record = {
      enabled: true,
      bundleVersion,
      minShellVersion: minShell,
      sha256: actualSha,
      bundleDir: finalBundleDir,
      hasFrontend,
      hasWorkspace,
      notes: String(notesOverride || meta.notes || "").trim(),
      source,
      installedAt: new Date().toISOString(),
      pendingVerification: true,
      verified: false,
      bootAttempts: 0,
    };
    writeActiveRecord(userDataDir, record);
    pruneOldHotBundles(userDataDir, finalBundleDir);
    return record;
  } catch (err) {
    try {
      if (fs.existsSync(stageTmpDir)) {
        fs.rmSync(stageTmpDir, { recursive: true, force: true });
      }
    } catch (_cleanupErr) {
      // ignore
    }
    throw err;
  }
}

async function downloadAndInstallHotBundle({
  hotBundleUrl,
  hotBundleMirrors = [],
  expectedSha256 = "",
  latestVersion = "",
  notes = "",
  userDataDir,
  bundledShellVersion,
  fetchImpl = globalThis.fetch,
  onProgress = null,
  timeoutMs = DEFAULT_DOWNLOAD_TIMEOUT_MS,
}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }
  const downloadCandidates = normalizeHttpUrlList(hotBundleUrl, hotBundleMirrors);
  if (downloadCandidates.length === 0) {
    throw new Error("缺少有效的热更新包下载地址");
  }

  const downloadsDir = path.join(getHotBundlesRoot(userDataDir), "downloads");
  fs.mkdirSync(downloadsDir, { recursive: true });
  const zipPath = path.join(
    downloadsDir,
    `${sanitizeBundleFolderName(latestVersion || "update")}.zip`
  );

  let lastErr = null;
  for (const candidateUrl of downloadCandidates) {
    try {
      if (typeof onProgress === "function") {
        onProgress({ receivedBytes: 0, totalBytes: 0, percent: 0 });
      }
      const res = await fetchWithTimeout(
        fetchImpl,
        candidateUrl,
        { headers: { "Cache-Control": "no-cache" } },
        timeoutMs
      );
      if (!res || !res.ok) {
        throw new Error(`下载热更新包失败 (HTTP ${res ? res.status : "unknown"})`);
      }

      const totalBytes = Number(res.headers?.get?.("content-length") || 0);
      const ws = fs.createWriteStream(zipPath);
      let receivedBytes = 0;

      try {
        if (res.body && typeof res.body.getReader === "function") {
          const reader = res.body.getReader();
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            const chunk = Buffer.from(value);
            receivedBytes += chunk.length;
            ws.write(chunk);
            if (typeof onProgress === "function") {
              onProgress({
                receivedBytes,
                totalBytes,
                percent: totalBytes > 0 ? Math.min(99, Math.round((receivedBytes * 100) / totalBytes)) : 0,
              });
            }
          }
        } else {
          const arr = Buffer.from(await res.arrayBuffer());
          receivedBytes = arr.length;
          ws.write(arr);
          if (typeof onProgress === "function") {
            onProgress({ receivedBytes, totalBytes: arr.length, percent: 100 });
          }
        }
      } finally {
        await new Promise((resolve) => ws.end(resolve));
      }

      const record = stageExtractedHotBundle({
        zipPath,
        expectedSha256,
        bundleVersionOverride: latestVersion,
        notesOverride: notes,
        source: "remote",
        userDataDir,
        bundledShellVersion,
      });

      try {
        fs.rmSync(zipPath, { force: true });
      } catch (_err) {
        // non-fatal
      }

      return record;
    } catch (err) {
      lastErr = err instanceof Error ? err : new Error(String(err));
      try {
        fs.rmSync(zipPath, { force: true });
      } catch (_cleanupErr) {
        // ignore
      }
    }
  }

  throw lastErr || new Error("下载热更新包失败：所有镜像源均不可用");
}

async function autoCheckAndDownloadHotUpdate({
  feedUrl = DEFAULT_HOT_UPDATE_FEED_URL,
  bundledShellVersion,
  userDataDir,
  fetchImpl = globalThis.fetch,
  onStateChange = null,
}) {
  const snapshot = getHotUpdateStatusSnapshot(userDataDir, bundledShellVersion, feedUrl);
  const emit = (patch) => {
    const next = {
      currentVersion: snapshot.effectiveVersion,
      shellVersion: bundledShellVersion,
      latestVersion: "",
      percent: 0,
      notes: "",
      installerUrl: "",
      installerMirrors: [],
      hotBundleBytes: 0,
      error: "",
      ...patch,
    };
    if (typeof onStateChange === "function") {
      onStateChange(next);
    }
    return next;
  };

  // If a newly staged bundle is already waiting for restart, do not download again
  const activeRecord = readActiveRecord(userDataDir);
  if (
    activeRecord &&
    activeRecord.enabled !== false &&
    activeRecord.pendingVerification &&
    !activeRecord.verified &&
    compareVersions(activeRecord.bundleVersion, bundledShellVersion) > 0
  ) {
    return emit({
      phase: "ready",
      latestVersion: activeRecord.bundleVersion,
      notes: activeRecord.notes || "",
      percent: 100,
    });
  }

  emit({ phase: "checking" });
  let checkRes;
  try {
    checkRes = await checkForHotUpdate({
      feedUrl,
      bundledShellVersion,
      userDataDir,
      fetchImpl,
    });
  } catch (err) {
    // Auto-update checks on startup fail silently in offline/air-gapped studios
    return emit({
      phase: "idle",
      error: err instanceof Error ? err.message : String(err),
    });
  }

  if (checkRes.status === "up-to-date") {
    return emit({
      phase: "up-to-date",
      latestVersion: checkRes.latestVersion,
      notes: checkRes.notes || "",
      installerUrl: checkRes.installerUrl || "",
      installerMirrors: checkRes.installerMirrors || [],
    });
  }

  if (checkRes.status === "installer-required") {
    return emit({
      phase: "installer-required",
      latestVersion: checkRes.latestVersion,
      notes: checkRes.notes || "",
      installerUrl: checkRes.installerUrl || "",
      installerMirrors: checkRes.installerMirrors || [],
    });
  }

  emit({
    phase: "downloading",
    latestVersion: checkRes.latestVersion,
    notes: checkRes.notes || "",
    hotBundleBytes: Number(checkRes.hotBundleBytes || 0),
    installerUrl: checkRes.installerUrl || "",
    installerMirrors: checkRes.installerMirrors || [],
    percent: 0,
  });

  try {
    await downloadAndInstallHotBundle({
      hotBundleUrl: checkRes.hotBundleUrl,
      hotBundleMirrors: checkRes.hotBundleMirrors || [],
      expectedSha256: checkRes.hotBundleSha256 || "",
      latestVersion: checkRes.latestVersion,
      notes: checkRes.notes || "",
      userDataDir,
      bundledShellVersion,
      fetchImpl,
      onProgress: (p) => {
        emit({
          phase: "downloading",
          latestVersion: checkRes.latestVersion,
          notes: checkRes.notes || "",
          hotBundleBytes: Number(checkRes.hotBundleBytes || p.totalBytes || 0),
          installerUrl: checkRes.installerUrl || "",
          installerMirrors: checkRes.installerMirrors || [],
          percent: Number(p.percent || 0),
        });
      },
    });
    return emit({
      phase: "ready",
      latestVersion: checkRes.latestVersion,
      notes: checkRes.notes || "",
      hotBundleBytes: Number(checkRes.hotBundleBytes || 0),
      installerUrl: checkRes.installerUrl || "",
      installerMirrors: checkRes.installerMirrors || [],
      percent: 100,
    });
  } catch (err) {
    return emit({
      phase: "idle",
      latestVersion: checkRes.latestVersion,
      error: err instanceof Error ? err.message : String(err),
    });
  }
}

module.exports = {
  DEFAULT_HOT_UPDATE_FEED_URL,
  FALLBACK_HOT_UPDATE_FEED_URL,
  MAX_BOOT_FAILURES_BEFORE_ROLLBACK,
  normalizeHotUpdateFeedUrl,
  resolveHotUpdateFeedCandidates,
  parseVersion,
  compareVersions,
  shellSatisfiesMin,
  computeFileSha256,
  extractZipSafely,
  resolveActiveHotBundle,
  confirmHotBundleBoot,
  rollbackHotBundle,
  getEffectiveAppVersion,
  getHotUpdateStatusSnapshot,
  checkForHotUpdate,
  stageExtractedHotBundle,
  downloadAndInstallHotBundle,
  autoCheckAndDownloadHotUpdate,
};
