"use strict";

const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");
const hotUpdater = require("./hotUpdater.cjs");
const updateVerify = require("./updateVerify.cjs");

const DEFAULT_CAS_CHANNEL_URL =
  "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/channel-stable.json";
const FALLBACK_CAS_CHANNEL_URL =
  "https://github.com/Chain813/ultimate-design/releases/latest/download/channel-stable.json";
const CURRENT_STATE_FILE = "current.json";
const PENDING_SWITCH_FILE = "pending-switch.json";
const STAGED_SLOT_FILE = "staged-slot.json";
const SHA256_HEX_RE = /^[a-f0-9]{64}$/i;
const DEFAULT_FETCH_TIMEOUT_MS = 12000;
const DEFAULT_DOWNLOAD_TIMEOUT_MS = 25000;
const DEFAULT_CHUNK_TIMEOUT_MS = 30000;

function normalizeSha256(raw) {
  const s = String(raw || "").trim().toLowerCase();
  return SHA256_HEX_RE.test(s) ? s : "";
}

function normalizeUrlList(primary, mirrors, urlOpts = {}) {
  return updateVerify.filterTrustedUrls(primary, mirrors, urlOpts);
}

function writeJsonAtomic(filePath, obj) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.${process.pid}.${Date.now()}.tmp`;
  fs.writeFileSync(tmp, `${JSON.stringify(obj, null, 2)}\n`, "utf-8");
  try {
    fs.renameSync(tmp, filePath);
  } catch (err) {
    try {
      if (fs.existsSync(filePath)) fs.rmSync(filePath, { force: true });
      fs.renameSync(tmp, filePath);
    } catch (_err2) {
      try {
        fs.rmSync(tmp, { force: true });
      } catch (_rmErr) {
        // ignore
      }
      throw err;
    }
  }
}

function readJsonSafe(filePath) {
  try {
    if (!filePath || !fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, "utf-8"));
  } catch (_err) {
    return null;
  }
}

/**
 * Detect whether the current Electron process is running inside an A/B slot managed by `ud-launcher.exe`.
 */
function getSlotContext(env = process.env, execPath = process.execPath) {
  let installRoot = String(env.UD_INSTALL_ROOT || "").trim();
  let launcherExe = String(env.UD_LAUNCHER_EXE || "").trim();
  const slotDir = path.dirname(execPath || "");
  const slotName = path.basename(slotDir);

  if (!installRoot && slotName.startsWith("app-")) {
    const candidateRoot = path.dirname(slotDir);
    if (fs.existsSync(path.join(candidateRoot, CURRENT_STATE_FILE))) {
      installRoot = candidateRoot;
    }
  }
  if (!installRoot || !fs.existsSync(path.join(installRoot, CURRENT_STATE_FILE))) {
    return { managed: false };
  }
  if (!launcherExe) {
    const cand = path.join(installRoot, "UltimateDESIGN.exe");
    if (fs.existsSync(cand)) launcherExe = cand;
  }
  const current = readJsonSafe(path.join(installRoot, CURRENT_STATE_FILE)) || {};
  return {
    managed: true,
    installRoot,
    launcherExe,
    activeSlot: slotName.startsWith("app-") ? slotName : String(current.activeSlot || ""),
    runningVersion: String(env.UD_SLOT_VERSION || current.activeVersion || "").trim(),
    currentSlotDir: slotName.startsWith("app-")
      ? slotDir
      : path.join(installRoot, String(current.activeSlot || "")),
  };
}

function isSlotManagedInstall(env = process.env, execPath = process.execPath) {
  return getSlotContext(env, execPath).managed === true;
}

function readSlotManifest(slotDir) {
  if (!slotDir) return null;
  return readJsonSafe(path.join(slotDir, "resources", "slot-manifest.json"));
}

function readStagedSlotRecord(installRoot) {
  if (!installRoot) return null;
  const rec = readJsonSafe(path.join(installRoot, STAGED_SLOT_FILE));
  if (!rec || typeof rec !== "object") return null;
  const slotName = String(rec.slotName || "").trim();
  const version = String(rec.version || "").trim();
  const sha256 = normalizeSha256(rec.sha256);
  const bytes = Number(rec.bytes || 0);
  if (!slotName.startsWith("app-") || !version || !sha256 || !(bytes > 0)) return null;
  const slotExe = path.join(installRoot, slotName, "UltimateDESIGN.exe");
  if (!fs.existsSync(slotExe)) return null;
  return {
    slotName,
    version,
    runtimeId: String(rec.runtimeId || ""),
    sha256,
    bytes,
    notes: String(rec.notes || ""),
    stagedAt: String(rec.stagedAt || ""),
  };
}

/**
 * Create a zero-copy NTFS hardlink when on the same NTFS volume, falling back seamlessly
 * to `copyFileSync` on filesystems that disallow hardlinks (e.g., exFAT / FAT32).
 */
function linkOrCopyFile(srcPath, dstPath) {
  fs.mkdirSync(path.dirname(dstPath), { recursive: true });
  if (fs.existsSync(dstPath)) {
    fs.rmSync(dstPath, { force: true });
  }
  try {
    fs.linkSync(srcPath, dstPath);
    return "hardlink";
  } catch (_err) {
    fs.copyFileSync(srcPath, dstPath);
    return "copy";
  }
}

function extractTarZstWithLauncher(launcherExe, archivePath, destDir) {
  return new Promise((resolve, reject) => {
    if (!launcherExe || !fs.existsSync(launcherExe)) {
      return reject(new Error(`缺少引导器解压程序: ${launcherExe}`));
    }
    fs.mkdirSync(destDir, { recursive: true });
    const child = spawn(launcherExe, ["--extract-tar-zst", archivePath, destDir], {
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stderr = "";
    child.stderr.on("data", (d) => {
      stderr += d.toString("utf-8");
    });
    child.on("error", reject);
    child.on("close", (code) => {
      if (code === 0) resolve();
      else reject(new Error(`zstd 层解压失败 (exit ${code}): ${stderr.trim().slice(0, 300)}`));
    });
  });
}

function createAbortError(msg = "更新下载已取消") {
  const err = new Error(msg);
  err.name = "AbortError";
  return err;
}

function parseContentRangeStart(header) {
  const m = /^bytes\s+(\d+)-(\d+)\/(\d+|\*)$/i.exec(String(header || "").trim());
  if (!m) return -1;
  return Number(m[1]);
}

async function fetchWithTimeout(fetchImpl, url, init, timeoutMs, signal) {
  if (signal?.aborted) throw createAbortError();
  const ctrl = new AbortController();
  const onAbort = () => ctrl.abort(signal.reason || createAbortError());
  if (signal) signal.addEventListener("abort", onAbort, { once: true });
  let timer = null;
  if (timeoutMs > 0) {
    timer = setTimeout(() => ctrl.abort(new Error(`请求超时 (${timeoutMs}ms)`)), timeoutMs);
    if (typeof timer.unref === "function") timer.unref();
  }
  try {
    return await fetchImpl(url, { ...init, signal: ctrl.signal });
  } finally {
    if (timer) clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", onAbort);
  }
}

function validateChannelManifestShape(data, urlOpts = {}) {
  if (!data || typeof data !== "object" || !Array.isArray(data.layers) || data.layers.length === 0) {
    throw new Error("channel-stable.json 缺少有效分层信息");
  }
  const version = updateVerify.sanitizeStrictSegment(String(data.version || ""), "version");

  if (data.runtime != null) {
    if (typeof data.runtime !== "object" || Array.isArray(data.runtime)) {
      throw new Error("channel-stable.json runtime 字段格式无效");
    }
    const runtimeId = updateVerify.sanitizeStrictSegment(
      String(data.runtime.runtimeId || ""),
      "runtimeId"
    );
    const runtimeArchiveName = updateVerify.sanitizeStrictSegment(
      String(data.runtime.archiveName || ""),
      "archiveName"
    );
    const runtimeSha = normalizeSha256(data.runtime.sha256);
    if (!runtimeSha) {
      throw new Error("channel-stable.json 缺少合法的 runtime.sha256");
    }
    const runtimeUrls = normalizeUrlList(
      data.runtime.url || data.runtime.downloadUrl,
      data.runtime.mirrors,
      urlOpts
    );
    if (runtimeUrls.length === 0) {
      throw new Error("channel-stable.json 缺少受信任的 HTTPS runtime 下载地址");
    }
    data.runtime.runtimeId = runtimeId;
    data.runtime.archiveName = runtimeArchiveName;
    data.runtime.sha256 = runtimeSha;
  }

  for (const layer of data.layers) {
    if (!layer || typeof layer !== "object") {
      throw new Error("channel-stable.json 包含无效的分层对象");
    }
    layer.id = updateVerify.sanitizeStrictSegment(String(layer.id || ""), "layerId");
    layer.archiveName = updateVerify.sanitizeStrictSegment(
      String(layer.archiveName || ""),
      "archiveName"
    );
    const layerSha = normalizeSha256(layer.sha256);
    if (!layerSha) {
      throw new Error(`channel-stable.json 分层 ${layer.id} 缺少合法的 SHA-256`);
    }
    layer.sha256 = layerSha;
    const layerUrls = normalizeUrlList(layer.url, layer.mirrors, urlOpts);
    if (layerUrls.length === 0) {
      throw new Error(`channel-stable.json 分层 ${layer.id} 缺少受信任的 HTTPS 下载地址`);
    }
  }

  data.version = version;
  return data;
}

async function fetchChannelManifest({
  channelUrl = DEFAULT_CAS_CHANNEL_URL,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_FETCH_TIMEOUT_MS,
  signal = null,
  publicKeys = updateVerify.TRUSTED_UPDATE_PUBLIC_KEYS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  const urls =
    channelUrl === DEFAULT_CAS_CHANNEL_URL
      ? [DEFAULT_CAS_CHANNEL_URL, FALLBACK_CAS_CHANNEL_URL]
      : [channelUrl];
  let lastErr = null;
  for (const url of urls) {
    try {
      const signed = await updateVerify.fetchSignedJson(url, {
        fetchImpl,
        timeoutMs,
        signal,
        publicKeys,
        requireSignature: true,
        allowLocalhostHttp,
        extraAllowedHosts,
      });
      return validateChannelManifestShape(signed.json, urlOpts);
    } catch (err) {
      if (err?.name === "AbortError" || signal?.aborted) throw createAbortError();
      lastErr = err;
    }
  }
  throw lastErr || new Error("无法获取更新频道清单");
}

async function downloadVerifiedArchive({
  urls,
  destPath,
  expectedSha256,
  expectedBytes,
  fetchImpl,
  signal,
  onDeltaBytes,
  timeoutMs = DEFAULT_DOWNLOAD_TIMEOUT_MS,
  chunkTimeoutMs = DEFAULT_CHUNK_TIMEOUT_MS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  const trustedUrls = updateVerify.filterTrustedUrls(null, urls, {
    allowLocalhostHttp,
    extraAllowedHosts,
  });
  if (trustedUrls.length === 0) {
    throw new Error("缺少受信任的 HTTPS 分层包下载地址");
  }
  fs.mkdirSync(path.dirname(destPath), { recursive: true });
  const expSha = normalizeSha256(expectedSha256);
  if (!expSha || !(expectedBytes > 0)) {
    throw new Error("缺少合法的 SHA-256 或字节数校验信息");
  }

  if (fs.existsSync(destPath)) {
    try {
      if (
        fs.statSync(destPath).size === expectedBytes &&
        hotUpdater.computeFileSha256(destPath) === expSha
      ) {
        onDeltaBytes?.(expectedBytes);
        return destPath;
      }
    } catch (_err) {
      // re-download
    }
    try {
      fs.rmSync(destPath, { force: true });
    } catch (_e) {
      // ignore
    }
  }

  const partPath = `${destPath}.part`;
  let lastErr = null;
  for (const url of trustedUrls) {
    let forceFresh = false;
    for (let pass = 0; pass < 2; pass += 1) {
      if (signal?.aborted) throw createAbortError();
      let existingBytes = 0;
      if (!forceFresh && fs.existsSync(partPath)) {
        try {
          const sz = fs.statSync(partPath).size;
          if (sz > 0 && sz <= expectedBytes) existingBytes = sz;
          else fs.rmSync(partPath, { force: true });
        } catch (_e) {
          existingBytes = 0;
        }
      }
      if (existingBytes === expectedBytes) {
        if (hotUpdater.computeFileSha256(partPath) === expSha) {
          fs.renameSync(partPath, destPath);
          onDeltaBytes?.(expectedBytes);
          return destPath;
        }
        try {
          fs.rmSync(partPath, { force: true });
        } catch (_e) {
          // ignore
        }
        existingBytes = 0;
      }

      try {
        const headers = { "Cache-Control": "no-cache" };
        if (existingBytes > 0) headers.Range = `bytes=${existingBytes}-`;
        const res = await fetchWithTimeout(fetchImpl, url, { headers }, timeoutMs, signal);
        if (res && res.status === 416 && existingBytes > 0) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_e) {
            // ignore
          }
          forceFresh = true;
          continue;
        }
        if (!res || !res.ok) {
          throw new Error(`下载分层失败 (HTTP ${res ? res.status : "unknown"})`);
        }

        let append = false;
        if (res.status === 206 && existingBytes > 0) {
          const crStart = parseContentRangeStart(res.headers?.get?.("content-range"));
          if (crStart !== existingBytes) {
            try {
              fs.rmSync(partPath, { force: true });
            } catch (_e) {
              // ignore
            }
            forceFresh = true;
            continue;
          }
          append = true;
          onDeltaBytes?.(existingBytes);
        }

        const ws = fs.createWriteStream(partPath, { flags: append ? "a" : "w" });
        let wsErr = null;
        ws.on("error", (e) => {
          wsErr = e;
        });
        try {
          if (res.body && typeof res.body.getReader === "function") {
            const reader = res.body.getReader();
            while (true) {
              if (signal?.aborted) throw createAbortError();
              let timer = null;
              const chunkRes = await Promise.race([
                reader.read(),
                new Promise((_, rej) => {
                  timer = setTimeout(() => rej(new Error("下载流超时")), chunkTimeoutMs);
                  if (typeof timer.unref === "function") timer.unref();
                }),
              ]).finally(() => {
                if (timer) clearTimeout(timer);
              });
              if (chunkRes.done) break;
              if (wsErr) throw wsErr;
              const buf = Buffer.from(chunkRes.value);
              if (!ws.write(buf)) {
                await new Promise((resDrain, rejDrain) => {
                  ws.once("drain", resDrain);
                  ws.once("error", rejDrain);
                });
              }
              onDeltaBytes?.(buf.length);
            }
          } else {
            const buf = Buffer.from(await res.arrayBuffer());
            if (wsErr) throw wsErr;
            ws.write(buf);
            onDeltaBytes?.(buf.length);
          }
        } finally {
          await new Promise((resEnd) => {
            if (ws.destroyed || ws.writableEnded) return resEnd();
            ws.once("finish", resEnd);
            ws.once("close", resEnd);
            ws.end();
          });
        }
        if (wsErr) throw wsErr;

        const actualSize = fs.statSync(partPath).size;
        const actualSha = hotUpdater.computeFileSha256(partPath);
        if (actualSize !== expectedBytes || actualSha !== expSha) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_e) {
            // ignore
          }
          const err = new Error(
            `分层包校验失败 (size=${actualSize}/${expectedBytes}, sha=${actualSha.slice(0, 12)})`
          );
          if (pass === 0 && existingBytes > 0) {
            lastErr = err;
            forceFresh = true;
            continue;
          }
          throw err;
        }
        fs.renameSync(partPath, destPath);
        return destPath;
      } catch (err) {
        if (err?.name === "AbortError" || signal?.aborted) throw createAbortError();
        lastErr = err instanceof Error ? err : new Error(String(err));
        break;
      }
    }
  }
  throw lastErr || new Error("下载分层包失败：所有镜像源均不可用");
}

function canReuseLayerFromSlot(currentSlotDir, currentSlotManifest, remoteLayer) {
  if (!currentSlotDir || !currentSlotManifest?.layers) return null;
  const localLayer = currentSlotManifest.layers[remoteLayer.id];
  if (!localLayer || localLayer.layerHash !== remoteLayer.layerHash) return null;
  if (!Array.isArray(localLayer.files) || localLayer.files.length === 0) return null;
  for (const item of localLayer.files) {
    const safeRel = updateVerify.validateSafeRelativePath(item?.path, currentSlotDir);
    if (!safeRel) return null;
    const src = path.resolve(currentSlotDir, safeRel);
    try {
      const st = fs.statSync(src);
      if (!st.isFile() || st.size !== Number(item.bytes)) return null;
    } catch (_err) {
      return null;
    }
  }
  return localLayer.files;
}

/**
 * Antigravity-style background A/B pre-stager:
 * - Hardlinks unchanged layers (0 bytes downloaded, 0 duplicate disk usage) into `app-<newVersion>/`.
 * - Downloads, SHA-256 verifies, and extracts ONLY changed layers (typically ~5 MB `layer-app`)
 *   + new runtime pack if `runtimeId` changed.
 * - Signals ready ONLY after `app-<newVersion>/UltimateDESIGN.exe` is 100% verified on disk.
 */
async function checkAndPrestageSlotUpdate({
  installRoot,
  launcherExe,
  currentSlotDir,
  runningVersion,
  channelUrl = DEFAULT_CAS_CHANNEL_URL,
  fetchImpl = globalThis.fetch,
  extractTarZstImpl = extractTarZstWithLauncher,
  onStateChange = null,
  signal = null,
  publicKeys = updateVerify.TRUSTED_UPDATE_PUBLIC_KEYS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  const channel = await fetchChannelManifest({
    channelUrl,
    fetchImpl,
    signal,
    publicKeys,
    allowLocalhostHttp,
    extraAllowedHosts,
  });
  const targetVersion = updateVerify.sanitizeStrictSegment(
    String(channel.version || "").trim(),
    "version"
  );
  if (!targetVersion || hotUpdater.compareVersions(targetVersion, runningVersion) <= 0) {
    return {
      phase: "up-to-date",
      currentVersion: runningVersion,
      latestVersion: targetVersion || runningVersion,
    };
  }

  // Already pre-staged on disk? Return ready immediately with 0 network I/O!
  const existingStaged = readStagedSlotRecord(installRoot);
  if (existingStaged && existingStaged.version === targetVersion) {
    const readyState = {
      phase: "installer-ready",
      currentVersion: runningVersion,
      latestVersion: targetVersion,
      percent: 100,
      receivedBytes: existingStaged.bytes,
      totalBytes: existingStaged.bytes,
      installerSha256: existingStaged.sha256,
      installerBytes: existingStaged.bytes,
      notes: existingStaged.notes || channel.notes || "",
    };
    onStateChange?.(readyState);
    return { ...readyState, alreadyStaged: true, slotName: existingStaged.slotName };
  }

  const currentManifest = readSlotManifest(currentSlotDir);
  const reusable = [];
  const toDownload = [];
  for (const layer of channel.layers) {
    const files = canReuseLayerFromSlot(currentSlotDir, currentManifest, layer);
    if (files) {
      reusable.push({ layer, files });
    } else {
      toDownload.push(layer);
    }
  }

  const rtInfo = channel.runtime || null;
  const safeRuntimeId =
    rtInfo && rtInfo.runtimeId
      ? updateVerify.sanitizeStrictSegment(String(rtInfo.runtimeId), "runtimeId")
      : "";
  const rtDir = safeRuntimeId
    ? path.join(installRoot, "runtime-packs", safeRuntimeId)
    : "";
  const needsRuntime = Boolean(
    rtInfo &&
      safeRuntimeId &&
      (!fs.existsSync(path.join(rtDir, "python", "python.exe")) ||
        !fs.existsSync(path.join(rtDir, ".runtime-ready.json")))
  );

  const totalDownloadBytes =
    toDownload.reduce((sum, l) => sum + Number(l.bytes || 0), 0) +
    (needsRuntime ? Number(rtInfo.bytes || 0) : 0);
  let receivedBytes = 0;

  const emitProgress = (pctOverride = null) => {
    const pct =
      pctOverride !== null
        ? pctOverride
        : totalDownloadBytes > 0
          ? Math.min(88, Math.round((receivedBytes * 88) / totalDownloadBytes))
          : 50;
    onStateChange?.({
      phase: "installer-downloading",
      currentVersion: runningVersion,
      latestVersion: targetVersion,
      percent: pct,
      receivedBytes,
      totalBytes: totalDownloadBytes,
      notes: channel.notes || "",
    });
  };
  emitProgress(2);

  const dlDir = path.join(installRoot, "_downloads", `slot-${targetVersion}`);
  fs.mkdirSync(dlDir, { recursive: true });

  const downloadedLayerPaths = [];
  for (const layer of toDownload) {
    const safeArchiveName = updateVerify.sanitizeStrictSegment(
      String(layer.archiveName || ""),
      "archiveName"
    );
    const dest = path.join(dlDir, safeArchiveName);
    await downloadVerifiedArchive({
      urls: normalizeUrlList(layer.url, layer.mirrors, urlOpts),
      destPath: dest,
      expectedSha256: layer.sha256,
      expectedBytes: Number(layer.bytes),
      fetchImpl,
      signal,
      allowLocalhostHttp,
      extraAllowedHosts,
      onDeltaBytes: (delta) => {
        receivedBytes += delta;
        emitProgress(null);
      },
    });
    downloadedLayerPaths.push({ layer, archivePath: dest });
  }

  let downloadedRuntimeArchive = "";
  if (needsRuntime && rtInfo) {
    const safeRtArchive = updateVerify.sanitizeStrictSegment(
      String(rtInfo.archiveName || ""),
      "archiveName"
    );
    const dest = path.join(dlDir, safeRtArchive);
    await downloadVerifiedArchive({
      urls: normalizeUrlList(rtInfo.url || rtInfo.downloadUrl, rtInfo.mirrors, urlOpts),
      destPath: dest,
      expectedSha256: rtInfo.sha256,
      expectedBytes: Number(rtInfo.bytes),
      fetchImpl,
      signal,
      allowLocalhostHttp,
      extraAllowedHosts,
      onDeltaBytes: (delta) => {
        receivedBytes += delta;
        emitProgress(null);
      },
    });
    downloadedRuntimeArchive = dest;
  }

  emitProgress(92);

  const slotName = `app-${targetVersion}`;
  const stagingSlot = path.join(installRoot, `.staging-${slotName}-${Date.now()}`);
  const finalSlot = path.join(installRoot, slotName);
  let hardlinkedCount = 0;
  let copiedCount = 0;

  try {
    fs.mkdirSync(stagingSlot, { recursive: true });

    // 1. Zero-copy NTFS hardlink unchanged layers straight from the running slot
    for (const { files } of reusable) {
      for (const item of files) {
        const safeRel = updateVerify.validateSafeRelativePath(item?.path, currentSlotDir);
        const safeDstRel = updateVerify.validateSafeRelativePath(item?.path, stagingSlot);
        if (!safeRel || !safeDstRel) {
          throw new Error(`拒绝不安全的分层复用路径: ${String(item?.path || "")}`);
        }
        const mode = linkOrCopyFile(
          path.resolve(currentSlotDir, safeRel),
          path.resolve(stagingSlot, safeDstRel)
        );
        if (mode === "hardlink") hardlinkedCount += 1;
        else copiedCount += 1;
      }
    }

    // 2. Extract ONLY changed layers into staging slot
    for (const { archivePath } of downloadedLayerPaths) {
      await extractTarZstImpl(launcherExe, archivePath, stagingSlot);
    }

    if (!fs.existsSync(path.join(stagingSlot, "UltimateDESIGN.exe"))) {
      throw new Error(`新版本槽位缺少 UltimateDESIGN.exe (${slotName})`);
    }

    // 3. Stage new shared runtime pack if runtimeId changed
    if (needsRuntime && downloadedRuntimeArchive && rtInfo && safeRuntimeId) {
      const rtRoot = path.join(installRoot, "runtime-packs");
      const rtStaging = path.join(rtRoot, `.staging-${safeRuntimeId}-${Date.now()}`);
      try {
        await extractTarZstImpl(launcherExe, downloadedRuntimeArchive, rtStaging);
        writeJsonAtomic(path.join(rtStaging, ".runtime-ready.json"), {
          runtimeId: safeRuntimeId,
          sha256: normalizeSha256(rtInfo.sha256),
          bytes: Number(rtInfo.bytes),
          installedAt: new Date().toISOString(),
        });
        if (fs.existsSync(rtDir)) fs.rmSync(rtDir, { recursive: true, force: true });
        fs.renameSync(rtStaging, rtDir);
      } catch (err) {
        try {
          if (fs.existsSync(rtStaging)) fs.rmSync(rtStaging, { recursive: true, force: true });
        } catch (_e) {
          // ignore
        }
        throw err;
      }
    }

    // 4. Atomically commit staging slot to `<installRoot>/app-<targetVersion>`
    if (fs.existsSync(finalSlot)) {
      fs.rmSync(finalSlot, { recursive: true, force: true });
    }
    fs.renameSync(stagingSlot, finalSlot);

    const appLayer = channel.layers.find((l) => l.id === "app") || channel.layers[0];
    const stagedRecord = {
      slotName,
      version: targetVersion,
      runtimeId: String(rtInfo?.runtimeId || ""),
      sha256: normalizeSha256(appLayer.sha256),
      bytes: Math.max(1, totalDownloadBytes || Number(appLayer.bytes || 1)),
      notes: String(channel.notes || ""),
      stagedAt: new Date().toISOString(),
      reusedLayers: reusable.map((r) => r.layer.id),
      downloadedLayers: toDownload.map((l) => l.id),
    };
    writeJsonAtomic(path.join(installRoot, STAGED_SLOT_FILE), stagedRecord);

    try {
      fs.rmSync(dlDir, { recursive: true, force: true });
    } catch (_e) {
      // ignore
    }

    const readyState = {
      phase: "installer-ready",
      currentVersion: runningVersion,
      latestVersion: targetVersion,
      percent: 100,
      receivedBytes: stagedRecord.bytes,
      totalBytes: stagedRecord.bytes,
      installerSha256: stagedRecord.sha256,
      installerBytes: stagedRecord.bytes,
      notes: stagedRecord.notes,
      reusedLayers: stagedRecord.reusedLayers,
      downloadedLayers: stagedRecord.downloadedLayers,
      hardlinkedCount,
      copiedCount,
      slotName,
    };
    onStateChange?.(readyState);
    return readyState;
  } catch (err) {
    try {
      if (fs.existsSync(stagingSlot)) fs.rmSync(stagingSlot, { recursive: true, force: true });
    } catch (_e) {
      // ignore
    }
    throw err;
  }
}

function preparePendingSlotSwitch(installRoot, launcherExe) {
  const staged = readStagedSlotRecord(installRoot);
  if (!staged) {
    throw new Error("未找到已验证就绪的新版本槽位");
  }
  const slotExe = path.join(installRoot, staged.slotName, "UltimateDESIGN.exe");
  if (!fs.existsSync(slotExe)) {
    throw new Error(`目标版本槽位文件缺失: ${slotExe}`);
  }
  if (!launcherExe || !fs.existsSync(launcherExe)) {
    throw new Error(`引导器缺失: ${launcherExe}`);
  }
  writeJsonAtomic(path.join(installRoot, PENDING_SWITCH_FILE), {
    targetSlot: staged.slotName,
    targetVersion: staged.version,
    runtimeId: staged.runtimeId,
    requestedAt: new Date().toISOString(),
  });
  return {
    ok: true,
    launcherExe,
    slotName: staged.slotName,
    version: staged.version,
  };
}

function confirmSlotBoot(installRoot) {
  const curPath = path.join(installRoot, CURRENT_STATE_FILE);
  const current = readJsonSafe(curPath);
  if (!current || !current.activeSlot) return { confirmed: false };
  if (!current.confirmed || Number(current.bootAttempts || 0) !== 0) {
    current.confirmed = true;
    current.bootAttempts = 0;
    writeJsonAtomic(curPath, current);
  }
  const stagedPath = path.join(installRoot, STAGED_SLOT_FILE);
  const staged = readJsonSafe(stagedPath);
  if (
    staged &&
    staged.version &&
    current.activeVersion &&
    hotUpdater.compareVersions(staged.version, current.activeVersion) <= 0
  ) {
    try {
      fs.rmSync(stagedPath, { force: true });
    } catch (_e) {
      // ignore
    }
  }
  return {
    confirmed: true,
    activeSlot: current.activeSlot,
    activeVersion: current.activeVersion,
  };
}

function pruneObsoleteSlots(installRoot) {
  const current = readJsonSafe(path.join(installRoot, CURRENT_STATE_FILE));
  if (!current || !current.confirmed || !current.activeSlot) return [];
  const staged = readStagedSlotRecord(installRoot);
  const keep = new Set([current.activeSlot]);
  if (staged?.slotName) keep.add(staged.slotName);
  const removed = [];
  for (const entry of fs.readdirSync(installRoot, { withFileTypes: true })) {
    if (!entry.isDirectory() || !entry.name.startsWith("app-")) continue;
    if (keep.has(entry.name)) continue;
    try {
      fs.rmSync(path.join(installRoot, entry.name), { recursive: true, force: true });
      removed.push(entry.name);
    } catch (_err) {
      // ignore locked folder
    }
  }
  return removed;
}

module.exports = {
  DEFAULT_CAS_CHANNEL_URL,
  FALLBACK_CAS_CHANNEL_URL,
  CURRENT_STATE_FILE,
  PENDING_SWITCH_FILE,
  STAGED_SLOT_FILE,
  normalizeUrlList,
  canReuseLayerFromSlot,
  getSlotContext,
  isSlotManagedInstall,
  readSlotManifest,
  readStagedSlotRecord,
  linkOrCopyFile,
  extractTarZstWithLauncher,
  fetchChannelManifest,
  checkAndPrestageSlotUpdate,
  preparePendingSlotSwitch,
  confirmSlotBoot,
  pruneObsoleteSlots,
};
