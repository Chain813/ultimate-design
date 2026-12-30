"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const zlib = require("zlib");
const updateVerify = require("./updateVerify.cjs");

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
const DEFAULT_CHUNK_TIMEOUT_MS = 30000;
const SHA256_HEX_RE = /^[a-f0-9]{64}$/i;

function createAbortError(message = "下载已取消") {
  const err = new Error(message);
  err.name = "AbortError";
  return err;
}

function normalizeSha256Hex(raw) {
  const cleaned = String(raw || "").trim().toLowerCase();
  return SHA256_HEX_RE.test(cleaned) ? cleaned : "";
}

function normalizePositiveBytes(raw) {
  const num = Number(raw);
  return Number.isSafeInteger(num) && num > 0 ? num : 0;
}

function stripHotSuffix(raw) {
  const cleaned = String(raw || "").trim().replace(/^v/i, "");
  const core = cleaned.split(/[+-]/)[0] || "";
  return /^\d+\.\d+\.\d+$/.test(core) ? core : "";
}

function waitForWriteStreamDrain(ws, getError) {
  return new Promise((resolve, reject) => {
    const existing = getError();
    if (existing) {
      reject(existing);
      return;
    }
    if (ws.destroyed) {
      reject(new Error("写入流已意外关闭"));
      return;
    }
    const onDrain = () => {
      cleanup();
      resolve();
    };
    const onError = (err) => {
      cleanup();
      reject(err);
    };
    const onClose = () => {
      cleanup();
      const err = getError();
      if (err) reject(err);
      else resolve();
    };
    const cleanup = () => {
      ws.off("drain", onDrain);
      ws.off("error", onError);
      ws.off("close", onClose);
    };
    ws.once("drain", onDrain);
    ws.once("error", onError);
    ws.once("close", onClose);
  });
}

function closeWriteStream(ws, getError) {
  return new Promise((resolve, reject) => {
    const existing = getError();
    if (existing) {
      try {
        ws.destroy();
      } catch (_err) {
        // ignore
      }
      reject(existing);
      return;
    }
    if (ws.destroyed || ws.writableEnded) {
      resolve();
      return;
    }
    const onFinish = () => {
      cleanup();
      const err = getError();
      if (err) reject(err);
      else resolve();
    };
    const onError = (err) => {
      cleanup();
      reject(err);
    };
    const onClose = () => {
      cleanup();
      const err = getError();
      if (err) reject(err);
      else resolve();
    };
    const cleanup = () => {
      ws.off("finish", onFinish);
      ws.off("error", onError);
      ws.off("close", onClose);
    };
    ws.once("finish", onFinish);
    ws.once("error", onError);
    ws.once("close", onClose);
    ws.end();
  });
}

function normalizeHotUpdateFeedUrl(rawUrl, urlOpts = {}) {
  const cleaned = String(rawUrl || "").trim();
  if (!cleaned || LEGACY_HOT_UPDATE_FEED_URLS.has(cleaned)) {
    return DEFAULT_HOT_UPDATE_FEED_URL;
  }
  if (!updateVerify.isTrustedUpdateUrl(cleaned, urlOpts)) {
    return DEFAULT_HOT_UPDATE_FEED_URL;
  }
  return cleaned;
}

function resolveHotUpdateFeedCandidates(rawUrl, urlOpts = {}) {
  const cleaned = String(rawUrl || "").trim();
  if (!cleaned || LEGACY_HOT_UPDATE_FEED_URLS.has(cleaned) || cleaned === DEFAULT_HOT_UPDATE_FEED_URL) {
    return [DEFAULT_HOT_UPDATE_FEED_URL, FALLBACK_HOT_UPDATE_FEED_URL];
  }
  if (!updateVerify.isTrustedUpdateUrl(cleaned, urlOpts)) {
    return [];
  }
  return [cleaned];
}

function normalizeHttpUrlList(primaryUrl, extraUrls, urlOpts = {}) {
  return updateVerify.filterTrustedUrls(primaryUrl, extraUrls, urlOpts);
}

async function fetchWithTimeout(
  fetchImpl,
  url,
  init = {},
  timeoutMs = DEFAULT_MANIFEST_TIMEOUT_MS,
  externalSignal = null
) {
  if (externalSignal?.aborted) {
    throw createAbortError();
  }
  if ((!(timeoutMs > 0) && !externalSignal) || typeof AbortController !== "function") {
    return fetchImpl(url, init);
  }
  const ctrl = new AbortController();
  const onExternalAbort = () => {
    ctrl.abort(externalSignal.reason || createAbortError());
  };
  if (externalSignal) {
    externalSignal.addEventListener("abort", onExternalAbort, { once: true });
  }
  let timer = null;
  if (timeoutMs > 0) {
    timer = setTimeout(() => {
      ctrl.abort(new Error(`请求超时 (${timeoutMs}ms)`));
    }, timeoutMs);
    if (typeof timer.unref === "function") {
      timer.unref();
    }
  }
  try {
    return await fetchImpl(url, { ...init, signal: ctrl.signal });
  } finally {
    if (timer) clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }
}

async function readChunkWithTimeout(reader, chunkTimeoutMs, externalSignal) {
  if (externalSignal?.aborted) {
    throw createAbortError();
  }
  if (!(chunkTimeoutMs > 0) && !externalSignal) {
    return reader.read();
  }
  return new Promise((resolve, reject) => {
    let settled = false;
    let timer = null;
    const cleanup = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onAbort);
      }
    };
    const onAbort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      Promise.resolve(reader.cancel?.()).catch(() => {});
      reject(createAbortError());
    };
    if (externalSignal) {
      externalSignal.addEventListener("abort", onAbort, { once: true });
    }
    if (chunkTimeoutMs > 0) {
      timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        cleanup();
        Promise.resolve(reader.cancel?.()).catch(() => {});
        reject(new Error(`下载数据流超时 (${chunkTimeoutMs}ms)`));
      }, chunkTimeoutMs);
      if (typeof timer.unref === "function") {
        timer.unref();
      }
    }
    reader.read().then(
      (res) => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(res);
      },
      (err) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(err);
      }
    );
  });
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

function getInstallersRoot(userDataDir) {
  return path.join(getHotBundlesRoot(userDataDir), "installers");
}

function getStagedInstallerPointerPath(userDataDir) {
  return path.join(getInstallersRoot(userDataDir), "staged-installer.json");
}

function isPathStrictlyInside(parentDir, candidatePath) {
  const root = path.resolve(parentDir);
  const resolved = path.resolve(candidatePath);
  const rel = path.relative(root, resolved);
  return Boolean(rel) && !rel.startsWith("..") && !path.isAbsolute(rel);
}

function readStagedInstallerRecord(userDataDir) {
  const p = getStagedInstallerPointerPath(userDataDir);
  if (!fs.existsSync(p)) return null;
  try {
    const parsed = JSON.parse(fs.readFileSync(p, "utf-8"));
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch (_err) {
    return null;
  }
}

function writeStagedInstallerRecord(userDataDir, record) {
  const root = getInstallersRoot(userDataDir);
  fs.mkdirSync(root, { recursive: true });
  const target = getStagedInstallerPointerPath(userDataDir);
  const tmp = `${target}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(record, null, 2), "utf-8");
  fs.renameSync(tmp, target);
}

function pruneInstallerFiles(userDataDir, keepFilePaths = []) {
  const root = getInstallersRoot(userDataDir);
  if (!fs.existsSync(root)) return;
  const keepSet = new Set(
    keepFilePaths.filter(Boolean).map((p) => path.resolve(p).toLowerCase())
  );
  keepSet.add(path.resolve(getStagedInstallerPointerPath(userDataDir)).toLowerCase());
  for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const full = path.resolve(root, entry.name);
    if (keepSet.has(full.toLowerCase())) continue;
    try {
      fs.rmSync(full, { force: true });
    } catch (_err) {
      // ignore locked temp file
    }
  }
}

function hasValidPeHeader(filePath) {
  let fd = -1;
  try {
    fd = fs.openSync(filePath, "r");
    const hdr = Buffer.allocUnsafe(2);
    const readBytes = fs.readSync(fd, hdr, 0, 2, 0);
    return readBytes === 2 && hdr[0] === 0x4d && hdr[1] === 0x5a; // "MZ"
  } catch (_err) {
    return false;
  } finally {
    if (fd !== -1) {
      try {
        fs.closeSync(fd);
      } catch (_closeErr) {
        // ignore
      }
    }
  }
}

function cleanupSupersededStagedInstaller(userDataDir, bundledShellVersion) {
  const record = readStagedInstallerRecord(userDataDir);
  if (!record) return false;
  const ver = String(record.version || "").trim();
  if (!ver || compareVersions(ver, bundledShellVersion) <= 0) {
    try {
      fs.rmSync(getStagedInstallerPointerPath(userDataDir), { force: true });
    } catch (_err) {
      // ignore
    }
    pruneInstallerFiles(userDataDir, []);
    return true;
  }
  return false;
}

function resolveStagedInstaller(userDataDir, bundledShellVersion) {
  if (!userDataDir || !bundledShellVersion) return null;
  if (cleanupSupersededStagedInstaller(userDataDir, bundledShellVersion)) {
    return null;
  }
  const record = readStagedInstallerRecord(userDataDir);
  if (!record) return null;

  const ver = String(record.version || "").trim();
  const sha256 = normalizeSha256Hex(record.sha256);
  const bytes = normalizePositiveBytes(record.bytes);
  const installerPath = String(record.installerPath || "").trim();
  if (!ver || !sha256 || !bytes || !installerPath) return null;
  if (compareVersions(ver, bundledShellVersion) <= 0) return null;
  if (!isPathStrictlyInside(getInstallersRoot(userDataDir), installerPath)) return null;

  try {
    const stat = fs.statSync(installerPath);
    if (!stat.isFile() || stat.size !== bytes) {
      return null;
    }
  } catch (_err) {
    return null;
  }

  return {
    version: ver,
    installerPath: path.resolve(installerPath),
    sha256,
    bytes,
    notes: String(record.notes || ""),
    stagedAt: String(record.stagedAt || ""),
  };
}

function verifyStagedInstallerBeforeLaunch(userDataDir, bundledShellVersion) {
  const staged = resolveStagedInstaller(userDataDir, bundledShellVersion);
  if (!staged) {
    throw new Error("未找到已就绪的完整更新安装程序，请先下载更新包");
  }
  if (!hasValidPeHeader(staged.installerPath)) {
    throw new Error("更新安装程序文件头无效，已拒绝执行");
  }
  const actualSha = computeFileSha256(staged.installerPath);
  if (actualSha !== staged.sha256) {
    try {
      fs.rmSync(staged.installerPath, { force: true });
      fs.rmSync(getStagedInstallerPointerPath(userDataDir), { force: true });
    } catch (_err) {
      // ignore
    }
    throw new Error(
      `更新安装程序 SHA-256 复验失败 (期望 ${staged.sha256.slice(0, 12)}，实际 ${actualSha.slice(0, 12)})，已清除损坏文件`
    );
  }
  return {
    ...staged,
    silentArgs: ["--updated", "--force-run", "/S"],
  };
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
  const stagedInstaller = resolveStagedInstaller(userDataDir, bundledShellVersion);
  return {
    shellVersion: bundledShellVersion,
    effectiveVersion: active ? active.bundleVersion : bundledShellVersion,
    hotUpdateActive: Boolean(active),
    verified: Boolean(active?.verified),
    installedAt: active?.installedAt || "",
    notes: active?.notes || "",
    lastDisabledReason: !active ? record?.disabledReason || "" : "",
    feedUrl: normalizeHotUpdateFeedUrl(feedUrl),
    stagedInstaller: stagedInstaller
      ? {
          version: stagedInstaller.version,
          sha256: stagedInstaller.sha256,
          bytes: stagedInstaller.bytes,
          notes: stagedInstaller.notes,
          stagedAt: stagedInstaller.stagedAt,
        }
      : null,
  };
}

async function checkForHotUpdate({
  feedUrl = DEFAULT_HOT_UPDATE_FEED_URL,
  bundledShellVersion,
  userDataDir,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_MANIFEST_TIMEOUT_MS,
  publicKeys = updateVerify.TRUSTED_UPDATE_PUBLIC_KEYS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }
  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  const rawFeed = String(feedUrl || "").trim();
  if (
    rawFeed &&
    !LEGACY_HOT_UPDATE_FEED_URLS.has(rawFeed) &&
    rawFeed !== DEFAULT_HOT_UPDATE_FEED_URL &&
    !updateVerify.isTrustedUpdateUrl(rawFeed, urlOpts)
  ) {
    throw new Error(`拒绝不受信任的更新源地址: ${rawFeed}`);
  }
  const targetUrl = normalizeHotUpdateFeedUrl(rawFeed, urlOpts);
  const feedCandidates = resolveHotUpdateFeedCandidates(rawFeed || DEFAULT_HOT_UPDATE_FEED_URL, urlOpts);
  if (feedCandidates.length === 0) {
    throw new Error("没有可用的受信任 HTTPS 更新源");
  }

  let manifest = null;
  let resolvedFeedUrl = "";
  let signatureKeyId = "";
  let lastErr = null;
  for (const candidateUrl of feedCandidates) {
    try {
      const signed = await updateVerify.fetchSignedJson(candidateUrl, {
        fetchImpl,
        timeoutMs,
        publicKeys,
        requireSignature: true,
        allowLocalhostHttp,
        extraAllowedHosts,
      });
      const parsed = signed.json;
      if (!parsed || typeof parsed !== "object") {
        throw new Error("热更新清单格式无效");
      }
      const ver = String(parsed.bundleVersion || parsed.version || "").trim();
      if (!ver) {
        throw new Error("热更新清单缺少版本号");
      }
      manifest = parsed;
      resolvedFeedUrl = candidateUrl;
      signatureKeyId = signed.keyId;
      break;
    } catch (err) {
      lastErr = err instanceof Error ? err : new Error(String(err));
    }
  }
  if (!manifest) {
    throw lastErr || new Error("检查更新失败：所有更新源均不可达或签名验证失败");
  }

  const latestVersion = String(manifest.bundleVersion || manifest.version || "").trim();
  const installerVersion = stripHotSuffix(manifest.version || latestVersion) || latestVersion;
  const snapshot = getHotUpdateStatusSnapshot(userDataDir, bundledShellVersion, targetUrl);
  const currentVersion = snapshot.effectiveVersion;

  const rawInstallerUrl = String(manifest.installerUrl || "").trim();
  if (rawInstallerUrl && !updateVerify.isTrustedUpdateUrl(rawInstallerUrl, urlOpts)) {
    throw new Error(`更新清单包含不受信任的安装包地址: ${rawInstallerUrl}`);
  }
  const rawHotBundleUrl = String(manifest.hotBundleUrl || "").trim();
  if (rawHotBundleUrl && !updateVerify.isTrustedUpdateUrl(rawHotBundleUrl, urlOpts)) {
    throw new Error(`更新清单包含不受信任的热更新包地址: ${rawHotBundleUrl}`);
  }

  const installerCandidates = normalizeHttpUrlList(
    manifest.installerUrl,
    manifest.installerMirrors,
    urlOpts
  );
  const installerUrl = installerCandidates[0] || "";
  const installerMirrors = installerCandidates.slice(1);
  const installerSha256 = normalizeSha256Hex(manifest.installerSha256);
  const installerBytes = normalizePositiveBytes(manifest.installerBytes);
  const hotBundleCandidates = normalizeHttpUrlList(
    manifest.hotBundleUrl,
    manifest.hotBundleMirrors,
    urlOpts
  );
  const hotBundleUrl = hotBundleCandidates[0] || "";
  const hotBundleMirrors = hotBundleCandidates.slice(1);
  const hotBundleSha256 = normalizeSha256Hex(manifest.hotBundleSha256);

  if (compareVersions(latestVersion, currentVersion) <= 0) {
    return {
      status: "up-to-date",
      currentVersion,
      shellVersion: bundledShellVersion,
      latestVersion,
      installerVersion,
      notes: String(manifest.notes || ""),
      publishedAt: String(manifest.publishedAt || ""),
      installerUrl,
      installerMirrors,
      installerSha256,
      installerBytes,
      resolvedFeedUrl,
      signatureKeyId,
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
      installerVersion,
      minShellVersion,
      notes: String(manifest.notes || ""),
      publishedAt: String(manifest.publishedAt || ""),
      installerUrl,
      installerMirrors,
      installerSha256,
      installerBytes,
      stagedInstaller: snapshot.stagedInstaller,
      resolvedFeedUrl,
      signatureKeyId,
      manifest,
    };
  }

  if (!hotBundleUrl) {
    return {
      status: "installer-required",
      currentVersion,
      shellVersion: bundledShellVersion,
      latestVersion,
      installerVersion,
      minShellVersion,
      notes: String(manifest.notes || ""),
      publishedAt: String(manifest.publishedAt || ""),
      installerUrl,
      installerMirrors,
      installerSha256,
      installerBytes,
      stagedInstaller: snapshot.stagedInstaller,
      resolvedFeedUrl,
      signatureKeyId,
      manifest,
    };
  }

  if (!hotBundleSha256) {
    throw new Error("热更新清单缺少合法的 64 位 hotBundleSha256 校验值");
  }

  return {
    status: "hot-update-available",
    currentVersion,
    shellVersion: bundledShellVersion,
    latestVersion,
    installerVersion,
    minShellVersion,
    hotBundleUrl,
    hotBundleMirrors,
    hotBundleSha256,
    hotBundleBytes: Number(manifest.hotBundleBytes || 0),
    notes: String(manifest.notes || ""),
    publishedAt: String(manifest.publishedAt || ""),
    installerUrl,
    installerMirrors,
    installerSha256,
    installerBytes,
    resolvedFeedUrl,
    signatureKeyId,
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
  const normExpected = normalizeSha256Hex(expectedSha256);
  if (source !== "local-zip") {
    if (!normExpected) {
      throw new Error("热更新包缺少有效的 64 位 SHA-256 校验值，已拒绝安装");
    }
    if (actualSha !== normExpected) {
      throw new Error(
        `热更新包 SHA-256 校验失败 (期望 ${normExpected.slice(0, 12)}，实际 ${actualSha.slice(0, 12)})`
      );
    }
  } else if (String(expectedSha256 || "").trim()) {
    if (!normExpected || actualSha !== normExpected) {
      throw new Error(
        `热更新包 SHA-256 校验失败 (期望 ${(normExpected || String(expectedSha256)).slice(0, 12)}，实际 ${actualSha.slice(0, 12)})`
      );
    }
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
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }
  const normSha = normalizeSha256Hex(expectedSha256);
  if (!normSha) {
    throw new Error("缺少有效的 64 位 hotBundleSha256 校验值，已拒绝下载热更新包");
  }
  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  const downloadCandidates = normalizeHttpUrlList(hotBundleUrl, hotBundleMirrors, urlOpts);
  if (downloadCandidates.length === 0) {
    throw new Error("缺少受信任的 HTTPS 热更新包下载地址");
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
      let wsError = null;
      ws.on("error", (err) => {
        wsError = err;
      });
      let receivedBytes = 0;

      try {
        if (res.body && typeof res.body.getReader === "function") {
          const reader = res.body.getReader();
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (wsError) throw wsError;
            const chunk = Buffer.from(value);
            receivedBytes += chunk.length;
            if (!ws.write(chunk)) {
              await waitForWriteStreamDrain(ws, () => wsError);
            }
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
          if (!ws.write(arr)) {
            await waitForWriteStreamDrain(ws, () => wsError);
          }
          if (typeof onProgress === "function") {
            onProgress({ receivedBytes, totalBytes: arr.length, percent: 100 });
          }
        }
      } finally {
        await closeWriteStream(ws, () => wsError).catch(() => {});
      }
      if (wsError) throw wsError;

      const record = stageExtractedHotBundle({
        zipPath,
        expectedSha256: normSha,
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

function parseContentRangeTotal(contentRangeHeader, expectedStart) {
  const m = /^bytes\s+(\d+)-(\d+)\/(\d+|\*)$/i.exec(String(contentRangeHeader || "").trim());
  if (!m) return null;
  const start = Number(m[1]);
  const end = Number(m[2]);
  const total = m[3] === "*" ? 0 : Number(m[3]);
  if (!Number.isSafeInteger(start) || start !== expectedStart || end < start) {
    return null;
  }
  return { start, end, total: Number.isSafeInteger(total) ? total : 0 };
}

/**
 * Download a full Windows NSIS installer directly inside the desktop client with:
 * - Aliyun OSS primary + GitHub mirror fallback
 * - HTTP Range resumable download (preserves `.exe.part` on transient drops/cancel)
 * - Fail-closed SHA-256 + Windows PE ("MZ") header verification
 * - Atomic staging under `<userData>/hot-bundles/installers/`
 */
async function downloadAndStageFullInstaller({
  installerUrl,
  installerMirrors = [],
  expectedSha256 = "",
  expectedBytes = 0,
  installerVersion = "",
  latestVersion = "",
  notes = "",
  userDataDir,
  bundledShellVersion,
  fetchImpl = globalThis.fetch,
  onProgress = null,
  signal = null,
  timeoutMs = DEFAULT_DOWNLOAD_TIMEOUT_MS,
  chunkTimeoutMs = DEFAULT_CHUNK_TIMEOUT_MS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }
  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  const downloadCandidates = normalizeHttpUrlList(installerUrl, installerMirrors, urlOpts);
  if (downloadCandidates.length === 0) {
    throw new Error("缺少受信任的 HTTPS 完整安装包下载地址");
  }
  const normSha = normalizeSha256Hex(expectedSha256);
  if (!normSha) {
    throw new Error("更新清单缺少有效的 installerSha256 校验值，已拒绝客户端内自动执行");
  }
  // NSIS installer always installs the base shell semver (e.g. 7.5.0), never a +hot/-hot suffix.
  const targetVersion =
    stripHotSuffix(installerVersion || latestVersion) || String(installerVersion || latestVersion || "").trim();
  if (!targetVersion || compareVersions(targetVersion, bundledShellVersion) <= 0) {
    throw new Error(
      `完整安装包版本 (${targetVersion || "未知"}) 不高于当前内置壳版本 (${bundledShellVersion})`
    );
  }
  const normExpectedBytes = normalizePositiveBytes(expectedBytes);

  const installersDir = getInstallersRoot(userDataDir);
  fs.mkdirSync(installersDir, { recursive: true });
  const safeName = sanitizeBundleFolderName(targetVersion);
  const finalExePath = path.join(installersDir, `UltimateDESIGN-Setup-${safeName}-x64.exe`);
  const partPath = `${finalExePath}.part`;

  // Fast path: already downloaded & verified on disk
  if (fs.existsSync(finalExePath)) {
    try {
      const st = fs.statSync(finalExePath);
      if (
        st.isFile() &&
        hasValidPeHeader(finalExePath) &&
        computeFileSha256(finalExePath) === normSha &&
        (!normExpectedBytes || st.size === normExpectedBytes)
      ) {
        const record = {
          version: targetVersion,
          installerPath: finalExePath,
          sha256: normSha,
          bytes: st.size,
          notes: String(notes || "").trim(),
          stagedAt: new Date().toISOString(),
        };
        writeStagedInstallerRecord(userDataDir, record);
        pruneInstallerFiles(userDataDir, [finalExePath]);
        if (typeof onProgress === "function") {
          onProgress({ receivedBytes: st.size, totalBytes: st.size, percent: 100 });
        }
        return record;
      }
      fs.rmSync(finalExePath, { force: true });
    } catch (_err) {
      try {
        fs.rmSync(finalExePath, { force: true });
      } catch (_rmErr) {
        // ignore
      }
    }
  }

  let lastErr = null;
  for (const candidateUrl of downloadCandidates) {
    if (signal?.aborted) {
      throw createAbortError();
    }
    let attemptFreshRetry = false;
    for (let pass = 0; pass < 2; pass += 1) {
      if (signal?.aborted) {
        throw createAbortError();
      }
      let existingBytes = 0;
      if (!attemptFreshRetry && fs.existsSync(partPath)) {
        try {
          const st = fs.statSync(partPath);
          if (st.isFile() && st.size > 0 && (!normExpectedBytes || st.size <= normExpectedBytes)) {
            existingBytes = st.size;
          } else {
            fs.rmSync(partPath, { force: true });
          }
        } catch (_err) {
          existingBytes = 0;
        }
      }

      // If `.part` already equals expectedBytes, either promote if valid or discard immediately
      if (existingBytes > 0 && normExpectedBytes > 0 && existingBytes === normExpectedBytes) {
        if (hasValidPeHeader(partPath) && computeFileSha256(partPath) === normSha) {
          fs.renameSync(partPath, finalExePath);
          const record = {
            version: targetVersion,
            installerPath: finalExePath,
            sha256: normSha,
            bytes: existingBytes,
            notes: String(notes || "").trim(),
            stagedAt: new Date().toISOString(),
          };
          writeStagedInstallerRecord(userDataDir, record);
          pruneInstallerFiles(userDataDir, [finalExePath]);
          if (typeof onProgress === "function") {
            onProgress({ receivedBytes: existingBytes, totalBytes: existingBytes, percent: 100 });
          }
          return record;
        }
        try {
          fs.rmSync(partPath, { force: true });
        } catch (_rmErr) {
          // ignore
        }
        existingBytes = 0;
      }

      try {
        const reqHeaders = { "Cache-Control": "no-cache" };
        if (existingBytes > 0) {
          reqHeaders.Range = `bytes=${existingBytes}-`;
        }
        const res = await fetchWithTimeout(
          fetchImpl,
          candidateUrl,
          { headers: reqHeaders },
          timeoutMs,
          signal
        );

        if (res && res.status === 416 && existingBytes > 0) {
          // Server rejected Range offset; delete stale partial file and retry cleanly from 0
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_err) {
            // ignore
          }
          attemptFreshRetry = true;
          continue;
        }

        if (!res || !res.ok) {
          throw new Error(`下载完整安装包失败 (HTTP ${res ? res.status : "unknown"})`);
        }

        let appendMode = false;
        let receivedBytes = 0;
        const respContentLength = Number(res.headers?.get?.("content-length") || 0);
        let totalBytes = normExpectedBytes || respContentLength;

        if (res.status === 206 && existingBytes > 0) {
          const parsedRange = parseContentRangeTotal(
            res.headers?.get?.("content-range"),
            existingBytes
          );
          if (!parsedRange) {
            try {
              fs.rmSync(partPath, { force: true });
            } catch (_err) {
              // ignore
            }
            attemptFreshRetry = true;
            continue;
          }
          appendMode = true;
          receivedBytes = existingBytes;
          totalBytes =
            parsedRange.total ||
            normExpectedBytes ||
            (respContentLength > 0 ? existingBytes + respContentLength : 0);
        } else {
          appendMode = false;
          receivedBytes = 0;
          totalBytes = respContentLength || normExpectedBytes;
        }

        if (typeof onProgress === "function") {
          onProgress({
            receivedBytes,
            totalBytes,
            percent:
              totalBytes > 0 ? Math.min(99, Math.round((receivedBytes * 100) / totalBytes)) : 0,
          });
        }

        const ws = fs.createWriteStream(partPath, { flags: appendMode ? "a" : "w" });
        let wsError = null;
        ws.on("error", (err) => {
          wsError = err;
        });
        let lastProgressEmit = 0;
        const emitProgress = (force = false) => {
          if (typeof onProgress !== "function") return;
          const now = Date.now();
          if (!force && now - lastProgressEmit < 120) return;
          lastProgressEmit = now;
          onProgress({
            receivedBytes,
            totalBytes,
            percent:
              totalBytes > 0 ? Math.min(99, Math.round((receivedBytes * 100) / totalBytes)) : 0,
          });
        };

        try {
          if (res.body && typeof res.body.getReader === "function") {
            const reader = res.body.getReader();
            while (true) {
              const { done, value } = await readChunkWithTimeout(reader, chunkTimeoutMs, signal);
              if (done) break;
              if (wsError) throw wsError;
              const chunk = Buffer.from(value);
              receivedBytes += chunk.length;
              if (!ws.write(chunk)) {
                await waitForWriteStreamDrain(ws, () => wsError);
              }
              emitProgress(false);
            }
          } else {
            if (signal?.aborted) throw createAbortError();
            if (wsError) throw wsError;
            const arr = Buffer.from(await res.arrayBuffer());
            receivedBytes += arr.length;
            if (!ws.write(arr)) {
              await waitForWriteStreamDrain(ws, () => wsError);
            }
            emitProgress(true);
          }
        } finally {
          await closeWriteStream(ws, () => wsError).catch(() => {});
        }
        if (wsError) {
          throw wsError;
        }

        if (signal?.aborted) {
          throw createAbortError();
        }

        const finalSize = fs.statSync(partPath).size;
        if (normExpectedBytes > 0 && finalSize !== normExpectedBytes) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_err) {
            // ignore
          }
          const sizeErr = new Error(`安装包字节长度不匹配 (期望 ${normExpectedBytes}，实际 ${finalSize})`);
          if (pass === 0 && existingBytes > 0) {
            lastErr = sizeErr;
            attemptFreshRetry = true;
            continue;
          }
          throw sizeErr;
        }
        if (!hasValidPeHeader(partPath)) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_err) {
            // ignore
          }
          const peErr = new Error("下载的文件不是有效的 Windows 安装程序 (缺少 MZ 文件头)");
          if (pass === 0 && existingBytes > 0) {
            lastErr = peErr;
            attemptFreshRetry = true;
            continue;
          }
          throw peErr;
        }
        const actualSha = computeFileSha256(partPath);
        if (actualSha !== normSha) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_err) {
            // ignore
          }
          const shaErr = new Error(
            `安装包 SHA-256 校验失败 (期望 ${normSha.slice(0, 12)}，实际 ${actualSha.slice(0, 12)})`
          );
          if (pass === 0 && existingBytes > 0) {
            lastErr = shaErr;
            attemptFreshRetry = true;
            continue;
          }
          throw shaErr;
        }

        if (fs.existsSync(finalExePath)) {
          fs.rmSync(finalExePath, { force: true });
        }
        fs.renameSync(partPath, finalExePath);

        const record = {
          version: targetVersion,
          installerPath: finalExePath,
          sha256: actualSha,
          bytes: finalSize,
          notes: String(notes || "").trim(),
          stagedAt: new Date().toISOString(),
        };
        writeStagedInstallerRecord(userDataDir, record);
        pruneInstallerFiles(userDataDir, [finalExePath]);
        if (typeof onProgress === "function") {
          onProgress({ receivedBytes: finalSize, totalBytes: finalSize, percent: 100 });
        }
        return record;
      } catch (err) {
        if (err?.name === "AbortError" || signal?.aborted) {
          // Keep `.part` on disk so subsequent retry resumes cleanly via HTTP Range
          throw createAbortError();
        }
        lastErr = err instanceof Error ? err : new Error(String(err));
        break;
      }
    }
  }

  throw lastErr || new Error("下载完整安装包失败：所有镜像源均不可用");
}

async function autoCheckAndDownloadHotUpdate({
  feedUrl = DEFAULT_HOT_UPDATE_FEED_URL,
  bundledShellVersion,
  userDataDir,
  fetchImpl = globalThis.fetch,
  onStateChange = null,
  publicKeys = updateVerify.TRUSTED_UPDATE_PUBLIC_KEYS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  const snapshot = getHotUpdateStatusSnapshot(userDataDir, bundledShellVersion, feedUrl);
  const emit = (patch) => {
    const next = {
      currentVersion: snapshot.effectiveVersion,
      shellVersion: bundledShellVersion,
      latestVersion: "",
      percent: 0,
      receivedBytes: 0,
      totalBytes: 0,
      notes: "",
      installerUrl: "",
      installerMirrors: [],
      installerSha256: "",
      installerBytes: 0,
      hotBundleBytes: 0,
      error: "",
      ...patch,
    };
    if (typeof onStateChange === "function") {
      onStateChange(next);
    }
    return next;
  };

  // If a verified full installer is already staged on disk waiting for restart, report ready immediately
  if (snapshot.stagedInstaller && compareVersions(snapshot.stagedInstaller.version, snapshot.effectiveVersion) > 0) {
    return emit({
      phase: "installer-ready",
      latestVersion: snapshot.stagedInstaller.version,
      notes: snapshot.stagedInstaller.notes || "",
      installerSha256: snapshot.stagedInstaller.sha256,
      installerBytes: snapshot.stagedInstaller.bytes,
      receivedBytes: snapshot.stagedInstaller.bytes,
      totalBytes: snapshot.stagedInstaller.bytes,
      percent: 100,
    });
  }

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
      publicKeys,
      allowLocalhostHttp,
      extraAllowedHosts,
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
    const targetInstVer = checkRes.installerVersion || checkRes.latestVersion;
    const alreadyStaged =
      snapshot.stagedInstaller &&
      compareVersions(snapshot.stagedInstaller.version, targetInstVer) >= 0 &&
      (!checkRes.installerSha256 || snapshot.stagedInstaller.sha256 === checkRes.installerSha256);
    if (alreadyStaged) {
      return emit({
        phase: "installer-ready",
        latestVersion: snapshot.stagedInstaller.version,
        notes: checkRes.notes || snapshot.stagedInstaller.notes || "",
        installerUrl: checkRes.installerUrl || "",
        installerMirrors: checkRes.installerMirrors || [],
        installerSha256: snapshot.stagedInstaller.sha256,
        installerBytes: snapshot.stagedInstaller.bytes,
        receivedBytes: snapshot.stagedInstaller.bytes,
        totalBytes: snapshot.stagedInstaller.bytes,
        percent: 100,
      });
    }
    return emit({
      phase: "installer-required",
      latestVersion: targetInstVer,
      notes: checkRes.notes || "",
      installerUrl: checkRes.installerUrl || "",
      installerMirrors: checkRes.installerMirrors || [],
      installerSha256: checkRes.installerSha256 || "",
      installerBytes: Number(checkRes.installerBytes || 0),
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
      allowLocalhostHttp,
      extraAllowedHosts,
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
  normalizeHttpUrlList,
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
  resolveStagedInstaller,
  cleanupSupersededStagedInstaller,
  verifyStagedInstallerBeforeLaunch,
  downloadAndStageFullInstaller,
  autoCheckAndDownloadHotUpdate,
};
