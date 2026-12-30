"use strict";

const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");
const hotUpdater = require("./hotUpdater.cjs");
const updateVerify = require("./updateVerify.cjs");

const SHA256_HEX_RE = /^[a-f0-9]{64}$/i;
const DEFAULT_DOWNLOAD_TIMEOUT_MS = 20000;
const DEFAULT_CHUNK_TIMEOUT_MS = 30000;
const READY_MARKER_FILENAME = ".runtime-ready.json";

function normalizeSha256(raw) {
  const s = String(raw || "").trim().toLowerCase();
  return SHA256_HEX_RE.test(s) ? s : "";
}

function normalizeHttpUrlList(primaryUrl, mirrors, urlOpts = {}) {
  return updateVerify.filterTrustedUrls(primaryUrl, mirrors, urlOpts);
}

function sanitizeRuntimeId(raw) {
  return updateVerify.sanitizeStrictSegment(String(raw || "").trim(), "runtimeId");
}

function readRuntimeManifest(resourcesPath, urlOpts = {}) {
  if (!resourcesPath) return null;
  const manifestPath = path.join(resourcesPath, "runtime", "runtime-manifest.json");
  if (!fs.existsSync(manifestPath)) return null;
  try {
    const parsed = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));
    if (!parsed || typeof parsed !== "object") return null;
    const runtimeId = sanitizeRuntimeId(parsed.runtimeId);
    const archiveName = updateVerify.sanitizeStrictSegment(
      String(parsed.archiveName || `UltimateDESIGN-Runtime-${runtimeId}.tar.gz`).trim(),
      "archiveName"
    );
    const sha256 = normalizeSha256(parsed.sha256);
    const bytes = Number(parsed.bytes || 0);
    const urls = normalizeHttpUrlList(parsed.downloadUrl, parsed.mirrors, urlOpts);
    if (!runtimeId || !sha256 || !Number.isSafeInteger(bytes) || bytes <= 0 || urls.length === 0) {
      return null;
    }
    return {
      runtimeId,
      pythonVersion: String(parsed.pythonVersion || "3.13"),
      archiveName,
      downloadUrl: urls[0],
      mirrors: urls.slice(1),
      sha256,
      bytes,
    };
  } catch (_err) {
    return null;
  }
}

function isDirectoryWritable(dirPath) {
  try {
    fs.mkdirSync(dirPath, { recursive: true });
    const probe = path.join(dirPath, `.ud-write-probe-${process.pid}-${Date.now()}`);
    fs.writeFileSync(probe, "ok");
    fs.rmSync(probe, { force: true });
    return true;
  } catch (_err) {
    return false;
  }
}

/**
 * Prefer storing runtime packs directly on the user's chosen installation drive
 * (`<resourcesPath>/runtime-packs`), falling back to `<userDataDir>/runtime-packs`
 * only when the install directory is read-only (e.g. Program Files).
 */
function resolveRuntimeStorageRoot(resourcesPath, userDataDir) {
  const installRoot = String(process.env.UD_INSTALL_ROOT || "").trim();
  if (installRoot) {
    const shared = path.join(installRoot, "runtime-packs");
    if (isDirectoryWritable(shared)) {
      return shared;
    }
  }
  if (resourcesPath) {
    const preferred = path.join(resourcesPath, "runtime-packs");
    if (isDirectoryWritable(preferred)) {
      return preferred;
    }
  }
  const fallback = path.join(userDataDir, "runtime-packs");
  fs.mkdirSync(fallback, { recursive: true });
  return fallback;
}

function inspectInstalledPack(packDir, manifest) {
  if (!packDir || !fs.existsSync(packDir)) return null;
  const pyExe = path.join(packDir, "python", "python.exe");
  const markerPath = path.join(packDir, READY_MARKER_FILENAME);
  if (!fs.existsSync(pyExe) || !fs.existsSync(markerPath)) return null;
  try {
    const marker = JSON.parse(fs.readFileSync(markerPath, "utf-8"));
    if (
      marker.runtimeId !== manifest.runtimeId ||
      normalizeSha256(marker.sha256) !== manifest.sha256
    ) {
      return null;
    }
    const duckdbExtDir = path.join(packDir, "duckdb_extensions");
    return {
      mode: "runtime-pack",
      runtimeId: manifest.runtimeId,
      runtimeDir: packDir,
      pythonExe: pyExe,
      duckdbExtDir: fs.existsSync(duckdbExtDir) ? duckdbExtDir : "",
    };
  } catch (_err) {
    return null;
  }
}

function findReadyRuntime(resourcesPath, userDataDir, manifest = null) {
  // 1. Backwards-compatible bundled offline mega-bundle runtime
  if (resourcesPath) {
    const bundledPy = path.join(resourcesPath, "runtime", "python", "python.exe");
    if (fs.existsSync(bundledPy)) {
      const bundledDuckdb = path.join(resourcesPath, "runtime", "duckdb_extensions");
      return {
        mode: "bundled",
        runtimeId: "bundled",
        runtimeDir: path.join(resourcesPath, "runtime"),
        pythonExe: bundledPy,
        duckdbExtDir: fs.existsSync(bundledDuckdb) ? bundledDuckdb : "",
      };
    }
  }

  const resolvedManifest = manifest || readRuntimeManifest(resourcesPath);
  if (!resolvedManifest) {
    return null;
  }

  // 2. Installed runtime pack: shared A/B installRoot first, then resourcesPath, then userData fallback
  const roots = [];
  const installRoot = String(process.env.UD_INSTALL_ROOT || "").trim();
  if (installRoot) roots.push(path.join(installRoot, "runtime-packs"));
  if (resourcesPath) roots.push(path.join(resourcesPath, "runtime-packs"));
  if (userDataDir) roots.push(path.join(userDataDir, "runtime-packs"));
  for (const root of roots) {
    const found = inspectInstalledPack(path.join(root, resolvedManifest.runtimeId), resolvedManifest);
    if (found) {
      return found;
    }
  }
  return null;
}

function pruneObsoleteRuntimePacks(storageRoot, keepRuntimeId) {
  if (!storageRoot || !fs.existsSync(storageRoot)) return;
  for (const entry of fs.readdirSync(storageRoot, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    if (entry.name === keepRuntimeId || entry.name === "_downloads") continue;
    try {
      fs.rmSync(path.join(storageRoot, entry.name), { recursive: true, force: true });
    } catch (_err) {
      // ignore locked folder
    }
  }
}

function getSystemTarExecutable() {
  if (process.platform === "win32") {
    const winTar = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "tar.exe");
    if (fs.existsSync(winTar)) return winTar;
  }
  return "tar";
}

function runTarWithStdinFile(cmd, args, archivePath, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, {
      cwd: options.cwd || undefined,
      windowsHide: true,
      stdio: ["pipe", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    let settled = false;
    const finishErr = (err) => {
      if (settled) return;
      settled = true;
      reject(err);
    };
    child.stdout.on("data", (d) => {
      stdout += d.toString("utf-8");
    });
    child.stderr.on("data", (d) => {
      stderr += d.toString("utf-8");
    });
    child.stdin.on("error", () => {
      // Ignore EPIPE when tar exits early on corrupt archive; close event reports real status
    });
    child.on("error", finishErr);
    child.on("close", (code) => {
      if (settled) return;
      settled = true;
      if (code === 0) resolve({ stdout, stderr });
      else reject(new Error(`${path.basename(cmd)} 退出码 ${code}: ${stderr.trim().slice(0, 300)}`));
    });
    const rs = fs.createReadStream(archivePath);
    rs.on("error", (err) => {
      try {
        child.kill();
      } catch (_e) {
        // ignore
      }
      finishErr(err);
    });
    rs.pipe(child.stdin);
  });
}

const BSD_TAR_LINE_RE =
  /^([-dlhbcps][rwxstST-]{9}\S*)\s+\d+\s+\S+\s+\S+\s+\d+\s+[A-Z][a-z]{2}\s+\d{1,2}\s+(?:\d{2}:\d{2}|\d{4})\s+(.+)$/;
const GNU_TAR_LINE_RE =
  /^([-dlhbcps][rwxstST-]{9}\S*)\s+\S+\s+\d+\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?\s+(.+)$/;

function validateTarVerboseListing(stdoutText) {
  for (const rawLine of String(stdoutText || "").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    const firstChar = line[0];
    if (firstChar === "l" || line.includes(" -> ")) {
      throw new Error(`拒绝包含符号链接的运行时归档条目: ${line.slice(0, 120)}`);
    }
    if (firstChar === "h" || line.includes(" link to ")) {
      throw new Error(`拒绝包含硬链接的运行时归档条目: ${line.slice(0, 120)}`);
    }
    if (firstChar !== "-" && firstChar !== "d") {
      throw new Error(`拒绝不受支持的运行时归档条目类型: ${line.slice(0, 120)}`);
    }
    const match = BSD_TAR_LINE_RE.exec(line) || GNU_TAR_LINE_RE.exec(line);
    if (!match || !match[2]) {
      throw new Error(`无法安全解析运行时归档清单行: ${line.slice(0, 120)}`);
    }
    const entry = match[2].trim().replace(/\\/g, "/");
    if (
      !entry ||
      entry.includes("\0") ||
      entry.startsWith("/") ||
      /^[a-zA-Z]:/.test(entry) ||
      entry.split("/").some((seg) => seg === "..")
    ) {
      throw new Error(`拒绝不安全的运行时归档路径: ${entry}`);
    }
  }
}

async function verifyAndExtractTarGz(archivePath, targetDir) {
  // Support Zstandard-compressed `.tar.zst` archives via bundled pure-Rust `ud-launcher.exe`
  if (String(archivePath || "").toLowerCase().endsWith(".tar.zst")) {
    const launcherCand = [
      String(process.env.UD_LAUNCHER_EXE || "").trim(),
      path.join(process.resourcesPath || "", "launcher", "UltimateDESIGN.exe"),
    ].find((p) => p && fs.existsSync(p));
    if (launcherCand) {
      fs.mkdirSync(targetDir, { recursive: true });
      await new Promise((resolve, reject) => {
        const child = spawn(launcherCand, ["--extract-tar-zst", archivePath, targetDir], {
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
          else reject(new Error(`zstd 运行时解压失败 (exit ${code}): ${stderr.trim().slice(0, 300)}`));
        });
      });
      return;
    }
  }
  const tarExe = getSystemTarExecutable();
  // Stream via stdin + Win32 UTF-16 cwd so Unicode/Chinese install paths never break Windows bsdtar argv encoding.
  // Use verbose listing (`-tvzf -`) to reject symlinks, hardlinks, special files, and path traversal before extraction.
  const listRes = await runTarWithStdinFile(tarExe, ["-tvzf", "-"], archivePath);
  validateTarVerboseListing(listRes.stdout);
  fs.mkdirSync(targetDir, { recursive: true });
  await runTarWithStdinFile(tarExe, ["-xzf", "-"], archivePath, { cwd: targetDir });
}

function createAbortError(message = "运行时下载已取消") {
  const err = new Error(message);
  err.name = "AbortError";
  return err;
}

function parseContentRangeTotal(contentRangeHeader, expectedStart) {
  const m = /^bytes\s+(\d+)-(\d+)\/(\d+|\*)$/i.exec(String(contentRangeHeader || "").trim());
  if (!m) return null;
  const start = Number(m[1]);
  const end = Number(m[2]);
  const total = m[3] === "*" ? 0 : Number(m[3]);
  if (!Number.isSafeInteger(start) || start !== expectedStart || end < start) return null;
  return { start, end, total: Number.isSafeInteger(total) ? total : 0 };
}

async function fetchWithTimeout(fetchImpl, url, init, timeoutMs, externalSignal) {
  if (externalSignal?.aborted) throw createAbortError();
  if (!(timeoutMs > 0) && !externalSignal) return fetchImpl(url, init);
  const ctrl = new AbortController();
  const onAbort = () => ctrl.abort(externalSignal.reason || createAbortError());
  if (externalSignal) externalSignal.addEventListener("abort", onAbort, { once: true });
  let timer = null;
  if (timeoutMs > 0) {
    timer = setTimeout(() => ctrl.abort(new Error(`请求超时 (${timeoutMs}ms)`)), timeoutMs);
    if (typeof timer.unref === "function") timer.unref();
  }
  try {
    return await fetchImpl(url, { ...init, signal: ctrl.signal });
  } finally {
    if (timer) clearTimeout(timer);
    if (externalSignal) externalSignal.removeEventListener("abort", onAbort);
  }
}

async function readChunkWithTimeout(reader, chunkTimeoutMs, externalSignal) {
  if (externalSignal?.aborted) throw createAbortError();
  return new Promise((resolve, reject) => {
    let settled = false;
    let timer = null;
    const cleanup = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      if (externalSignal) externalSignal.removeEventListener("abort", onAbort);
    };
    const onAbort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      Promise.resolve(reader.cancel?.()).catch(() => {});
      reject(createAbortError());
    };
    if (externalSignal) externalSignal.addEventListener("abort", onAbort, { once: true });
    if (chunkTimeoutMs > 0) {
      timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        cleanup();
        Promise.resolve(reader.cancel?.()).catch(() => {});
        reject(new Error(`运行时下载流超时 (${chunkTimeoutMs}ms)`));
      }, chunkTimeoutMs);
      if (typeof timer.unref === "function") timer.unref();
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

function waitForDrain(ws, getError) {
  return new Promise((resolve, reject) => {
    const err = getError();
    if (err) return reject(err);
    if (ws.destroyed) return reject(new Error("写入流已关闭"));
    const done = () => {
      cleanup();
      resolve();
    };
    const fail = (e) => {
      cleanup();
      reject(e);
    };
    const cleanup = () => {
      ws.off("drain", done);
      ws.off("error", fail);
      ws.off("close", done);
    };
    ws.once("drain", done);
    ws.once("error", fail);
    ws.once("close", done);
  });
}

function closeStream(ws, getError) {
  return new Promise((resolve, reject) => {
    const err = getError();
    if (err) {
      try {
        ws.destroy();
      } catch (_e) {
        // ignore
      }
      return reject(err);
    }
    if (ws.destroyed || ws.writableEnded) return resolve();
    const done = () => {
      cleanup();
      const finalErr = getError();
      if (finalErr) reject(finalErr);
      else resolve();
    };
    const fail = (e) => {
      cleanup();
      reject(e);
    };
    const cleanup = () => {
      ws.off("finish", done);
      ws.off("error", fail);
      ws.off("close", done);
    };
    ws.once("finish", done);
    ws.once("error", fail);
    ws.once("close", done);
    ws.end();
  });
}

async function installVerifiedRuntimeArchive({
  archivePath,
  manifest,
  storageRoot,
  onProgress = null,
  extractArchiveImpl = verifyAndExtractTarGz,
  deleteSourceAfter = false,
}) {
  if (!fs.existsSync(archivePath)) {
    throw new Error(`未找到运行时归档文件: ${archivePath}`);
  }
  const actualBytes = fs.statSync(archivePath).size;
  if (manifest.bytes > 0 && actualBytes !== manifest.bytes) {
    throw new Error(`运行时包长度不匹配 (期望 ${manifest.bytes}，实际 ${actualBytes})`);
  }
  if (typeof onProgress === "function") {
    onProgress({
      phase: "verifying",
      receivedBytes: actualBytes,
      totalBytes: manifest.bytes || actualBytes,
      percent: 92,
      message: "正在校验运行时 SHA-256 指纹…",
    });
  }
  const actualSha = hotUpdater.computeFileSha256(archivePath);
  if (actualSha !== manifest.sha256) {
    throw new Error(
      `运行时包 SHA-256 校验失败 (期望 ${manifest.sha256.slice(0, 12)}，实际 ${actualSha.slice(0, 12)})`
    );
  }

  const stagingDir = path.join(
    storageRoot,
    `.staging-${manifest.runtimeId}-${Date.now()}`
  );
  const finalDir = path.join(storageRoot, manifest.runtimeId);

  try {
    if (typeof onProgress === "function") {
      onProgress({
        phase: "extracting",
        receivedBytes: actualBytes,
        totalBytes: manifest.bytes || actualBytes,
        percent: 96,
        message: "正在展开空间算力与 Python 运行时到安装盘…",
      });
    }
    await extractArchiveImpl(archivePath, stagingDir);

    const stagedPy = path.join(stagingDir, "python", "python.exe");
    if (!fs.existsSync(stagedPy)) {
      throw new Error("运行时包缺少 python/python.exe");
    }

    fs.writeFileSync(
      path.join(stagingDir, READY_MARKER_FILENAME),
      JSON.stringify(
        {
          runtimeId: manifest.runtimeId,
          sha256: actualSha,
          bytes: actualBytes,
          installedAt: new Date().toISOString(),
        },
        null,
        2
      ),
      "utf-8"
    );

    if (fs.existsSync(finalDir)) {
      fs.rmSync(finalDir, { recursive: true, force: true });
    }
    fs.renameSync(stagingDir, finalDir);
    pruneObsoleteRuntimePacks(storageRoot, manifest.runtimeId);

    if (deleteSourceAfter) {
      try {
        fs.rmSync(archivePath, { force: true });
      } catch (_err) {
        // ignore
      }
    }

    if (typeof onProgress === "function") {
      onProgress({
        phase: "ready",
        receivedBytes: actualBytes,
        totalBytes: manifest.bytes || actualBytes,
        percent: 100,
        message: "空间算力运行时就绪，正在启动工作站…",
      });
    }

    const duckdbExtDir = path.join(finalDir, "duckdb_extensions");
    return {
      mode: "runtime-pack",
      runtimeId: manifest.runtimeId,
      runtimeDir: finalDir,
      pythonExe: path.join(finalDir, "python", "python.exe"),
      duckdbExtDir: fs.existsSync(duckdbExtDir) ? duckdbExtDir : "",
    };
  } catch (err) {
    try {
      if (fs.existsSync(stagingDir)) {
        fs.rmSync(stagingDir, { recursive: true, force: true });
      }
    } catch (_cleanupErr) {
      // ignore
    }
    throw err;
  }
}

async function ensureRuntimePack({
  manifest,
  resourcesPath,
  userDataDir,
  fetchImpl = globalThis.fetch,
  onProgress = null,
  signal = null,
  extractArchiveImpl = verifyAndExtractTarGz,
  timeoutMs = DEFAULT_DOWNLOAD_TIMEOUT_MS,
  chunkTimeoutMs = DEFAULT_CHUNK_TIMEOUT_MS,
  allowLocalhostHttp = false,
  extraAllowedHosts = null,
}) {
  const existing = findReadyRuntime(resourcesPath, userDataDir, manifest);
  if (existing) {
    return existing;
  }
  const resolvedManifest = manifest || readRuntimeManifest(resourcesPath);
  if (!resolvedManifest) {
    throw new Error("缺少内置 runtime-manifest.json，无法下载空间算力运行时");
  }
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }

  const storageRoot = resolveRuntimeStorageRoot(resourcesPath, userDataDir);
  const downloadsDir = path.join(storageRoot, "_downloads");
  fs.mkdirSync(downloadsDir, { recursive: true });
  const archivePath = path.join(downloadsDir, resolvedManifest.archiveName);
  const partPath = `${archivePath}.part`;

  if (fs.existsSync(archivePath)) {
    try {
      return await installVerifiedRuntimeArchive({
        archivePath,
        manifest: resolvedManifest,
        storageRoot,
        onProgress,
        extractArchiveImpl,
        deleteSourceAfter: true,
      });
    } catch (_err) {
      try {
        fs.rmSync(archivePath, { force: true });
      } catch (_rmErr) {
        // ignore
      }
    }
  }

  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  const candidates = normalizeHttpUrlList(
    resolvedManifest.downloadUrl,
    resolvedManifest.mirrors,
    urlOpts
  );
  if (candidates.length === 0) {
    throw new Error("缺少受信任的 HTTPS 运行时下载地址");
  }
  let lastErr = null;
  for (const candidateUrl of candidates) {
    if (signal?.aborted) throw createAbortError();
    let attemptFreshRetry = false;
    for (let pass = 0; pass < 2; pass += 1) {
      if (signal?.aborted) throw createAbortError();
      let existingBytes = 0;
      if (!attemptFreshRetry && fs.existsSync(partPath)) {
        try {
          const st = fs.statSync(partPath);
          if (st.isFile() && st.size > 0 && st.size <= resolvedManifest.bytes) {
            existingBytes = st.size;
          } else {
            fs.rmSync(partPath, { force: true });
          }
        } catch (_err) {
          existingBytes = 0;
        }
      }

      if (existingBytes > 0 && existingBytes === resolvedManifest.bytes) {
        try {
          fs.renameSync(partPath, archivePath);
          return await installVerifiedRuntimeArchive({
            archivePath,
            manifest: resolvedManifest,
            storageRoot,
            onProgress,
            extractArchiveImpl,
            deleteSourceAfter: true,
          });
        } catch (_err) {
          try {
            fs.rmSync(archivePath, { force: true });
            fs.rmSync(partPath, { force: true });
          } catch (_rmErr) {
            // ignore
          }
          existingBytes = 0;
        }
      }

      try {
        const headers = { "Cache-Control": "no-cache" };
        if (existingBytes > 0) headers.Range = `bytes=${existingBytes}-`;
        const res = await fetchWithTimeout(fetchImpl, candidateUrl, { headers }, timeoutMs, signal);

        if (res && res.status === 416 && existingBytes > 0) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_e) {
            // ignore
          }
          attemptFreshRetry = true;
          continue;
        }
        if (!res || !res.ok) {
          throw new Error(`下载运行时失败 (HTTP ${res ? res.status : "unknown"})`);
        }

        let appendMode = false;
        let receivedBytes = 0;
        const respLen = Number(res.headers?.get?.("content-length") || 0);
        let totalBytes = resolvedManifest.bytes || respLen;

        if (res.status === 206 && existingBytes > 0) {
          const parsedRange = parseContentRangeTotal(res.headers?.get?.("content-range"), existingBytes);
          if (!parsedRange) {
            try {
              fs.rmSync(partPath, { force: true });
            } catch (_e) {
              // ignore
            }
            attemptFreshRetry = true;
            continue;
          }
          appendMode = true;
          receivedBytes = existingBytes;
          totalBytes = parsedRange.total || resolvedManifest.bytes || existingBytes + respLen;
        }

        const ws = fs.createWriteStream(partPath, { flags: appendMode ? "a" : "w" });
        let wsError = null;
        ws.on("error", (err) => {
          wsError = err;
        });
        const t0 = Date.now();
        const startBytes = receivedBytes;
        let lastEmit = 0;
        const emit = (force = false) => {
          if (typeof onProgress !== "function") return;
          const now = Date.now();
          if (!force && now - lastEmit < 150) return;
          lastEmit = now;
          const elapsedSec = Math.max(0.1, (now - t0) / 1000);
          const speedBytesPerSec = Math.max(0, (receivedBytes - startBytes) / elapsedSec);
          const dlPct = totalBytes > 0 ? Math.min(90, Math.round((receivedBytes * 90) / totalBytes)) : 0;
          onProgress({
            phase: "downloading",
            receivedBytes,
            totalBytes,
            percent: dlPct,
            speedBytesPerSec,
            message: `正在首次下载空间算力运行时 (${resolvedManifest.runtimeId})…`,
          });
        };
        emit(true);

        try {
          if (res.body && typeof res.body.getReader === "function") {
            const reader = res.body.getReader();
            while (true) {
              const { done, value } = await readChunkWithTimeout(reader, chunkTimeoutMs, signal);
              if (done) break;
              if (wsError) throw wsError;
              const chunk = Buffer.from(value);
              receivedBytes += chunk.length;
              if (!ws.write(chunk)) await waitForDrain(ws, () => wsError);
              emit(false);
            }
          } else {
            if (signal?.aborted) throw createAbortError();
            if (wsError) throw wsError;
            const arr = Buffer.from(await res.arrayBuffer());
            receivedBytes += arr.length;
            if (!ws.write(arr)) await waitForDrain(ws, () => wsError);
            emit(true);
          }
        } finally {
          await closeStream(ws, () => wsError).catch(() => {});
        }
        if (wsError) throw wsError;
        if (signal?.aborted) throw createAbortError();

        const finalSize = fs.statSync(partPath).size;
        if (resolvedManifest.bytes > 0 && finalSize !== resolvedManifest.bytes) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_e) {
            // ignore
          }
          const err = new Error(`运行时包长度不匹配 (期望 ${resolvedManifest.bytes}，实际 ${finalSize})`);
          if (pass === 0 && existingBytes > 0) {
            lastErr = err;
            attemptFreshRetry = true;
            continue;
          }
          throw err;
        }
        const sha = hotUpdater.computeFileSha256(partPath);
        if (sha !== resolvedManifest.sha256) {
          try {
            fs.rmSync(partPath, { force: true });
          } catch (_e) {
            // ignore
          }
          const err = new Error(
            `运行时包 SHA-256 校验失败 (期望 ${resolvedManifest.sha256.slice(0, 12)}，实际 ${sha.slice(0, 12)})`
          );
          if (pass === 0 && existingBytes > 0) {
            lastErr = err;
            attemptFreshRetry = true;
            continue;
          }
          throw err;
        }

        if (fs.existsSync(archivePath)) fs.rmSync(archivePath, { force: true });
        fs.renameSync(partPath, archivePath);
        return await installVerifiedRuntimeArchive({
          archivePath,
          manifest: resolvedManifest,
          storageRoot,
          onProgress,
          extractArchiveImpl,
          deleteSourceAfter: true,
        });
      } catch (err) {
        if (err?.name === "AbortError" || signal?.aborted) {
          throw createAbortError();
        }
        lastErr = err instanceof Error ? err : new Error(String(err));
        break;
      }
    }
  }

  throw lastErr || new Error("下载空间算力运行时失败：所有镜像源均不可用");
}

async function importLocalRuntimeArchive({
  archivePath,
  manifest,
  resourcesPath,
  userDataDir,
  onProgress = null,
  extractArchiveImpl = verifyAndExtractTarGz,
}) {
  const resolvedManifest = manifest || readRuntimeManifest(resourcesPath);
  if (!resolvedManifest) {
    throw new Error("缺少内置 runtime-manifest.json");
  }
  const storageRoot = resolveRuntimeStorageRoot(resourcesPath, userDataDir);
  return installVerifiedRuntimeArchive({
    archivePath,
    manifest: resolvedManifest,
    storageRoot,
    onProgress,
    extractArchiveImpl,
    deleteSourceAfter: false,
  });
}

module.exports = {
  READY_MARKER_FILENAME,
  normalizeHttpUrlList,
  validateTarVerboseListing,
  readRuntimeManifest,
  resolveRuntimeStorageRoot,
  findReadyRuntime,
  pruneObsoleteRuntimePacks,
  verifyAndExtractTarGz,
  ensureRuntimePack,
  importLocalRuntimeArchive,
};
