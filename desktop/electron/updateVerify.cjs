"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const DEFAULT_KEY_ID = "ud-2026-v1";

const TRUSTED_UPDATE_PUBLIC_KEYS = Object.freeze({
  "ud-2026-v1": [
    "-----BEGIN PUBLIC KEY-----",
    "MCowBQYDK2VwAyEAT9h977o6mImgl5uI7butNrPIzBc3w0gQ8oq+eax4EVY=",
    "-----END PUBLIC KEY-----",
    "",
  ].join("\n"),
});

const TRUSTED_UPDATE_HOSTS = Object.freeze(
  new Set([
    "geodatachain.oss-cn-beijing.aliyuncs.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "raw.githubusercontent.com",
  ])
);

const SHA256_HEX_RE = /^[a-f0-9]{64}$/;
const VERSION_SEGMENT_RE = /^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9._-]+)?$/;
const RUNTIME_ID_SEGMENT_RE = /^[A-Za-z0-9._-]{3,80}$/;
const ARCHIVE_NAME_SEGMENT_RE = /^[A-Za-z0-9._-]{3,160}$/;
const LAYER_ID_SEGMENT_RE = /^[A-Za-z0-9._-]{1,64}$/;
const CONTROL_CHAR_RE = /[\x00-\x1f\x7f]/;

function isTrustedUpdateUrl(rawUrl, opts = {}) {
  if (typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed || CONTROL_CHAR_RE.test(trimmed)) return false;

  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch (_err) {
    return false;
  }

  if (parsed.username || parsed.password) {
    return false;
  }

  const host = String(parsed.hostname || "").toLowerCase();
  if (!host) return false;

  if (parsed.protocol === "https:") {
    if (TRUSTED_UPDATE_HOSTS.has(host)) {
      return true;
    }
    if (opts && opts.extraAllowedHosts) {
      const extra =
        opts.extraAllowedHosts instanceof Set
          ? opts.extraAllowedHosts
          : new Set(Array.from(opts.extraAllowedHosts, (h) => String(h || "").toLowerCase()));
      if (extra.has(host)) {
        return true;
      }
    }
    return false;
  }

  if (
    parsed.protocol === "http:" &&
    opts &&
    opts.allowLocalhostHttp === true &&
    (host === "127.0.0.1" || host === "localhost")
  ) {
    return true;
  }

  return false;
}

function filterTrustedUrls(primary, mirrors, opts = {}) {
  const out = [];
  const seen = new Set();
  const push = (val) => {
    if (typeof val !== "string") return;
    const s = val.trim();
    if (!s || seen.has(s)) return;
    if (!isTrustedUpdateUrl(s, opts)) return;
    seen.add(s);
    out.push(s);
  };
  push(primary);
  if (Array.isArray(mirrors)) {
    for (const item of mirrors) push(item);
  }
  return out;
}

function sanitizeStrictSegment(raw, kind) {
  if (typeof raw !== "string") {
    throw new Error(`无效的路径段 (${kind}): 必须为字符串`);
  }
  const s = raw.trim();
  if (
    !s ||
    s !== raw ||
    CONTROL_CHAR_RE.test(s) ||
    s.includes("/") ||
    s.includes("\\") ||
    s.includes("..") ||
    s.includes(":") ||
    s.includes("\0")
  ) {
    throw new Error(`拒绝包含非法字符或路径穿越的 ${kind}: ${String(raw).slice(0, 80)}`);
  }

  if (kind === "version") {
    if (s.length > 64 || !VERSION_SEGMENT_RE.test(s)) {
      throw new Error(`无效的版本号格式: ${s.slice(0, 80)}`);
    }
    return s;
  }
  if (kind === "runtimeId") {
    if (s.startsWith(".") || !RUNTIME_ID_SEGMENT_RE.test(s)) {
      throw new Error(`无效的 runtimeId 格式: ${s.slice(0, 80)}`);
    }
    return s;
  }
  if (kind === "archiveName") {
    if (s.startsWith(".") || !ARCHIVE_NAME_SEGMENT_RE.test(s)) {
      throw new Error(`无效的归档文件名格式: ${s.slice(0, 80)}`);
    }
    return s;
  }
  if (kind === "layerId") {
    if (s.startsWith(".") || !LAYER_ID_SEGMENT_RE.test(s)) {
      throw new Error(`无效的分层 ID 格式: ${s.slice(0, 80)}`);
    }
    return s;
  }

  throw new Error(`未知的路径段校验类型: ${kind}`);
}

function validateSafeRelativePath(rawRelPath, baseDir = null) {
  if (typeof rawRelPath !== "string") {
    return null;
  }
  const trimmed = rawRelPath.trim();
  if (!trimmed || CONTROL_CHAR_RE.test(trimmed) || trimmed.includes("\0")) {
    return null;
  }
  const normalized = trimmed.replace(/\\/g, "/");
  if (normalized.startsWith("/") || /^[a-zA-Z]:/.test(normalized)) {
    return null;
  }
  const parts = normalized.split("/");
  if (parts.some((seg) => seg === "" || seg === "." || seg === "..")) {
    return null;
  }
  if (baseDir) {
    const resolvedBase = path.resolve(baseDir);
    const resolvedTarget = path.resolve(resolvedBase, normalized);
    if (!resolvedTarget.startsWith(resolvedBase + path.sep)) {
      return null;
    }
  }
  return normalized;
}

function resolveSafeDistFile(baseDir, pathname) {
  if (!baseDir || typeof pathname !== "string") return null;
  if (pathname.includes("\0") || CONTROL_CHAR_RE.test(pathname)) return null;
  const normalizedBase = path.resolve(baseDir);
  if (!fs.existsSync(normalizedBase)) return null;

  const stripped = pathname.replace(/^[/\\]+/, "");
  const candidate = path.resolve(normalizedBase, stripped);
  if (candidate !== normalizedBase && !candidate.startsWith(normalizedBase + path.sep)) {
    return null;
  }
  try {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return candidate;
    }
  } catch (_err) {
    // ignore stat error
  }
  return null;
}

function buildSignatureUrl(rawUrl) {
  const parsed = new URL(rawUrl);
  parsed.pathname = `${parsed.pathname}.sig`;
  return parsed.toString();
}

function verifyManifestSignature(rawManifestBuffer, sigJsonText, opts = {}) {
  const rawBuf = Buffer.isBuffer(rawManifestBuffer)
    ? rawManifestBuffer
    : Buffer.from(String(rawManifestBuffer ?? ""), "utf-8");

  let sigObj;
  try {
    const text = Buffer.isBuffer(sigJsonText)
      ? sigJsonText.toString("utf-8")
      : String(sigJsonText ?? "");
    sigObj = JSON.parse(text);
  } catch (_err) {
    throw new Error("清单签名文件 (.sig) JSON 格式无效");
  }

  if (!sigObj || typeof sigObj !== "object" || Array.isArray(sigObj)) {
    throw new Error("清单签名对象无效");
  }
  if (sigObj.alg !== "Ed25519") {
    throw new Error(`不支持的清单签名算法: ${String(sigObj.alg || "missing")}`);
  }

  const keyId = typeof sigObj.keyId === "string" ? sigObj.keyId.trim() : "";
  const publicKeys = opts.publicKeys || TRUSTED_UPDATE_PUBLIC_KEYS;
  if (!keyId || !Object.prototype.hasOwnProperty.call(publicKeys, keyId)) {
    throw new Error(`不受信任的清单签名密钥 ID: ${keyId || "missing"}`);
  }

  const expectedSha = typeof sigObj.sha256 === "string" ? sigObj.sha256.trim().toLowerCase() : "";
  if (!SHA256_HEX_RE.test(expectedSha)) {
    throw new Error("清单签名缺少合法的 64 位 SHA-256 摘要");
  }
  const actualSha = crypto.createHash("sha256").update(rawBuf).digest("hex").toLowerCase();
  if (actualSha !== expectedSha) {
    throw new Error(
      `清单 SHA-256 与签名摘要不匹配 (期望 ${expectedSha.slice(0, 12)}，实际 ${actualSha.slice(0, 12)})`
    );
  }

  const sigB64 = typeof sigObj.sig === "string" ? sigObj.sig.trim() : "";
  if (!sigB64 || !/^[A-Za-z0-9+/]+=*$/.test(sigB64)) {
    throw new Error("清单签名 Base64 格式无效");
  }
  const sigBuf = Buffer.from(sigB64, "base64");
  if (sigBuf.length !== 64) {
    throw new Error(`Ed25519 签名长度无效 (${sigBuf.length} 字节，期望 64 字节)`);
  }

  const rawPubKey = publicKeys[keyId];
  let pubKeyObj;
  try {
    pubKeyObj = typeof rawPubKey === "string" || Buffer.isBuffer(rawPubKey)
      ? crypto.createPublicKey(rawPubKey)
      : rawPubKey;
  } catch (err) {
    throw new Error(`加载签名公钥 (${keyId}) 失败: ${err instanceof Error ? err.message : String(err)}`);
  }

  const verified = crypto.verify(null, rawBuf, pubKeyObj, sigBuf);
  if (verified !== true) {
    throw new Error(`Ed25519 清单签名校验失败 (keyId=${keyId})`);
  }

  return { ok: true, keyId, sha256: actualSha };
}

async function fetchWithTimeoutLocal(fetchImpl, url, init, timeoutMs, externalSignal) {
  if (externalSignal?.aborted) {
    const err = new Error("请求已取消");
    err.name = "AbortError";
    throw err;
  }
  if ((!(timeoutMs > 0) && !externalSignal) || typeof AbortController !== "function") {
    return fetchImpl(url, init);
  }
  const ctrl = new AbortController();
  const onAbort = () => {
    const err = new Error("请求已取消");
    err.name = "AbortError";
    ctrl.abort(externalSignal.reason || err);
  };
  if (externalSignal) {
    externalSignal.addEventListener("abort", onAbort, { once: true });
  }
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

async function readResponseBuffer(res) {
  if (typeof res.arrayBuffer === "function") {
    return Buffer.from(await res.arrayBuffer());
  }
  if (typeof res.text === "function") {
    return Buffer.from(await res.text(), "utf-8");
  }
  throw new Error("HTTP 响应不支持读取原始字节流");
}

async function fetchSignedJson(
  url,
  {
    fetchImpl = globalThis.fetch,
    timeoutMs = 10000,
    signal = null,
    publicKeys = TRUSTED_UPDATE_PUBLIC_KEYS,
    requireSignature = true,
    allowLocalhostHttp = false,
    extraAllowedHosts = null,
  } = {}
) {
  if (typeof fetchImpl !== "function") {
    throw new Error("当前运行时缺少 HTTP fetch 能力");
  }
  const urlOpts = { allowLocalhostHttp, extraAllowedHosts };
  if (!isTrustedUpdateUrl(url, urlOpts)) {
    throw new Error(`拒绝不受信任的更新清单地址: ${String(url || "")}`);
  }

  const res = await fetchWithTimeoutLocal(
    fetchImpl,
    url,
    { headers: { Accept: "application/json", "Cache-Control": "no-cache" } },
    timeoutMs,
    signal
  );
  if (!res || !res.ok) {
    throw new Error(`获取更新清单失败 (HTTP ${res ? res.status : "unknown"})`);
  }

  const rawBuffer = await readResponseBuffer(res);
  let verifiedKeyId = "";

  if (requireSignature) {
    const sigUrl = buildSignatureUrl(url);
    if (!isTrustedUpdateUrl(sigUrl, urlOpts)) {
      throw new Error(`拒绝不受信任的签名地址: ${sigUrl}`);
    }
    const sigRes = await fetchWithTimeoutLocal(
      fetchImpl,
      sigUrl,
      { headers: { Accept: "application/json", "Cache-Control": "no-cache" } },
      timeoutMs,
      signal
    );
    if (!sigRes || !sigRes.ok) {
      throw new Error(
        `获取更新清单 Ed25519 签名失败 (HTTP ${sigRes ? sigRes.status : "unknown"}): ${sigUrl}`
      );
    }
    const sigText = (await readResponseBuffer(sigRes)).toString("utf-8");
    const ver = verifyManifestSignature(rawBuffer, sigText, { publicKeys });
    verifiedKeyId = ver.keyId;
  }

  let json;
  try {
    json = JSON.parse(rawBuffer.toString("utf-8"));
  } catch (_err) {
    throw new Error("更新清单 JSON 解析失败");
  }
  if (!json || typeof json !== "object" || Array.isArray(json)) {
    throw new Error("更新清单内容格式无效");
  }

  return { rawBuffer, json, keyId: verifiedKeyId, url };
}

module.exports = {
  DEFAULT_KEY_ID,
  TRUSTED_UPDATE_PUBLIC_KEYS,
  TRUSTED_UPDATE_HOSTS,
  isTrustedUpdateUrl,
  filterTrustedUrls,
  sanitizeStrictSegment,
  validateSafeRelativePath,
  resolveSafeDistFile,
  buildSignatureUrl,
  verifyManifestSignature,
  fetchSignedJson,
};
