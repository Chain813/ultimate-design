"use strict";

const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");

const TRUSTED_WEB_ORIGIN = "https://draw.jiyan.ink";
const TRUSTED_API_ORIGIN = "https://draw.239020.xyz";
const TRUSTED_API_HOSTS = new Set(["draw.239020.xyz", "draw.jiyan.ink"]);
const TRUSTED_ALIPAY_HOST = "openapi.alipay.com";
const CLIENT_ID = "urban-platform-desktop";
const CALLBACK_PATH = "/api/auth/ud-callback";
const LOGIN_TIMEOUT_MS = 3 * 60 * 1000;
const TOKEN_EXCHANGE_TIMEOUT_MS = 15000;
const REVOKE_TIMEOUT_MS = 8000;
const SIDECAR_TIMEOUT_MS = 5000;
const STORE_FILENAME = "urbandraw-device.enc";
const REMOTE_REVOKE_WARNING = "本地已断开，远程撤销待网络恢复后可在网页端确认";

function toBase64UrlNoPad(buffer) {
  return Buffer.from(buffer)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function generatePkcePair() {
  const codeVerifier = toBase64UrlNoPad(crypto.randomBytes(32));
  const codeChallenge = toBase64UrlNoPad(
    crypto.createHash("sha256").update(codeVerifier, "ascii").digest()
  );
  const state = crypto.randomBytes(24).toString("hex");
  return { codeVerifier, codeChallenge, state };
}

function timingSafeEqualString(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const bufA = Buffer.from(a, "utf8");
  const bufB = Buffer.from(b, "utf8");
  if (bufA.length === 0 || bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

function validateTrustedAlipayCheckoutUrl(rawUrl) {
  if (typeof rawUrl !== "string") return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || !trimmed.startsWith("https://")) return null;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch (_err) {
    return null;
  }
  if (parsed.protocol !== "https:") return null;
  if (parsed.hostname.toLowerCase() !== TRUSTED_ALIPAY_HOST) return null;
  if (parsed.username || parsed.password) return null;
  if (parsed.port && parsed.port !== "443") return null;
  return parsed.toString();
}

function sanitizeTrustedApiOrigin(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) return TRUSTED_API_ORIGIN;
  try {
    const parsed = new URL(rawUrl.trim());
    if (
      parsed.protocol === "https:" &&
      TRUSTED_API_HOSTS.has(parsed.hostname.toLowerCase()) &&
      !parsed.username &&
      !parsed.password &&
      (!parsed.port || parsed.port === "443")
    ) {
      return `https://${parsed.hostname.toLowerCase()}`;
    }
  } catch (_err) {
    // Fall back to canonical trusted API origin
  }
  return TRUSTED_API_ORIGIN;
}

function sanitizeTrustedWebOrigin(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) return TRUSTED_WEB_ORIGIN;
  try {
    const parsed = new URL(rawUrl.trim());
    if (
      parsed.protocol === "https:" &&
      parsed.hostname.toLowerCase() === "draw.jiyan.ink" &&
      !parsed.username &&
      !parsed.password &&
      (!parsed.port || parsed.port === "443")
    ) {
      return TRUSTED_WEB_ORIGIN;
    }
  } catch (_err) {
    // Fall back to canonical trusted web origin
  }
  return TRUSTED_WEB_ORIGIN;
}

function buildAuthorizationUrl({ redirectUri, codeChallenge, state, deviceName }) {
  const url = new URL(`${TRUSTED_WEB_ORIGIN}/`);
  url.searchParams.set("desktop_auth", "1");
  url.searchParams.set("client_id", CLIENT_ID);
  url.searchParams.set("redirect_uri", redirectUri);
  url.searchParams.set("code_challenge", codeChallenge);
  url.searchParams.set("code_challenge_method", "S256");
  url.searchParams.set("state", state);
  url.searchParams.set(
    "device_name",
    String(deviceName || os.hostname() || "UrbanPlatform Desktop").slice(0, 80)
  );
  if (url.origin !== TRUSTED_WEB_ORIGIN) {
    throw new Error("Untrusted UrbanDraw authorization origin");
  }
  return url.toString();
}

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function buildCallbackHtml({ ok, title, subtitle }) {
  const accent = ok ? "#248A3D" : "#B25000";
  const badgeBg = ok ? "rgba(36, 138, 61, 0.12)" : "rgba(178, 80, 0, 0.12)";
  const badgeText = ok ? "授权已完成" : "授权未完成";
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>UrbanDraw 桌面端授权</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    padding: 24px; background: #f5f5f7; color: #1d1d1f;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }
  .card {
    width: 100%; max-width: 420px; background: #ffffff;
    border: 1px solid rgba(0, 0, 0, 0.08); border-radius: 18px;
    padding: 28px 26px; text-align: center;
    box-shadow: 0 18px 44px rgba(15, 23, 42, 0.08);
  }
  .badge {
    display: inline-block; padding: 4px 12px; border-radius: 999px;
    font-size: 12px; font-weight: 600; color: ${accent}; background: ${badgeBg};
    margin-bottom: 14px;
  }
  h1 { margin: 0 0 10px 0; font-size: 19px; font-weight: 600; color: #1d1d1f; }
  p { margin: 0; font-size: 13.5px; line-height: 1.65; color: #515154; }
</style>
</head>
<body>
  <main class="card">
    <div class="badge">${escapeHtml(badgeText)}</div>
    <h1>${escapeHtml(title)}</h1>
    <p>${escapeHtml(subtitle)}</p>
  </main>
</body>
</html>`;
}

function sendCallbackHtml(res, statusCode, html) {
  const body = Buffer.from(html, "utf8");
  res.writeHead(statusCode, {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Length": String(body.length),
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    Connection: "close",
  });
  res.end(body);
}

function toSafeAccountMeta(session) {
  if (!session || typeof session !== "object" || !session.device_token) {
    return {
      connected: false,
      device_id: "",
      device_name: "",
      email_masked: "",
      username: "",
      expires_at: "",
      api_base_url: TRUSTED_API_ORIGIN,
      web_base_url: TRUSTED_WEB_ORIGIN,
      persisted: false,
    };
  }
  return {
    connected: true,
    device_id: String(session.device_id || ""),
    device_name: String(session.device_name || ""),
    email_masked: String(session.email_masked || ""),
    username: String(session.username || ""),
    expires_at: String(session.expires_at || ""),
    api_base_url: sanitizeTrustedApiOrigin(session.api_base_url),
    web_base_url: sanitizeTrustedWebOrigin(session.web_base_url),
    persisted: Boolean(session._persisted),
  };
}

function normalizeTokenExchangePayload(raw, fallbackDeviceName) {
  if (!raw || typeof raw !== "object") {
    throw new Error("授权响应格式无效");
  }
  const userObj = raw.user && typeof raw.user === "object" ? raw.user : {};
  const deviceObj = raw.device && typeof raw.device === "object" ? raw.device : {};
  const deviceToken = String(raw.device_token || raw.access_token || "").trim();
  if (!deviceToken) {
    throw new Error("授权响应缺少有效设备令牌");
  }
  return {
    device_token: deviceToken,
    device_id: String(raw.device_id || deviceObj.device_id || deviceObj.id || "").trim(),
    device_name: String(
      raw.device_name || deviceObj.device_name || deviceObj.name || fallbackDeviceName || os.hostname() || ""
    ).trim(),
    expires_at: String(raw.expires_at || deviceObj.expires_at || "").trim(),
    email_masked: String(raw.email_masked || userObj.email_masked || "").trim(),
    username: String(raw.username || userObj.username || "").trim(),
    api_base_url: sanitizeTrustedApiOrigin(raw.api_base_url),
    web_base_url: sanitizeTrustedWebOrigin(raw.web_base_url),
  };
}

function loopbackJsonRequest({ port, method, reqPath, headers = {}, body = null, timeoutMs = SIDECAR_TIMEOUT_MS }) {
  return new Promise((resolve, reject) => {
    const payload = body !== null && body !== undefined ? Buffer.from(JSON.stringify(body), "utf8") : null;
    const reqHeaders = {
      Accept: "application/json",
      ...headers,
    };
    if (payload) {
      reqHeaders["Content-Type"] = "application/json";
      reqHeaders["Content-Length"] = String(payload.length);
    }
    const req = http.request(
      {
        host: "127.0.0.1",
        port,
        method,
        path: reqPath,
        headers: reqHeaders,
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          const rawText = Buffer.concat(chunks).toString("utf8");
          let parsed = null;
          try {
            parsed = rawText ? JSON.parse(rawText) : null;
          } catch (_err) {
            parsed = null;
          }
          resolve({ statusCode: res.statusCode || 0, data: parsed, text: rawText });
        });
      }
    );
    req.on("timeout", () => {
      req.destroy(new Error("Loopback sidecar request timed out"));
    });
    req.on("error", reject);
    if (payload) {
      req.write(payload);
    }
    req.end();
  });
}

async function fetchJsonNoRedirect(fetchImpl, url, { method = "POST", headers = {}, body = undefined, timeoutMs = 15000 }) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetchImpl(url, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      redirect: "error",
      signal: controller.signal,
    });
    const text = await res.text().catch(() => "");
    let json = null;
    try {
      json = text ? JSON.parse(text) : null;
    } catch (_err) {
      json = null;
    }
    return { ok: res.ok, status: res.status, json, text };
  } finally {
    clearTimeout(timer);
  }
}

function createUrbanDrawAuthManager({
  app,
  shell,
  safeStorage,
  fetchImpl,
  getSidecarPort,
  getSessionToken,
  onFocusMainWindow,
  loginTimeoutMs = LOGIN_TIMEOUT_MS,
}) {
  const effectiveFetch =
    typeof fetchImpl === "function" ? fetchImpl : (...args) => globalThis.fetch(...args);

  let memorySession = null;
  let activeLogin = null;

  function getStoreFilePath() {
    const userDataDir = app.getPath("userData");
    return path.join(userDataDir, STORE_FILENAME);
  }

  function isEncryptionAvailable() {
    try {
      return Boolean(
        safeStorage &&
          typeof safeStorage.isEncryptionAvailable === "function" &&
          safeStorage.isEncryptionAvailable()
      );
    } catch (_err) {
      return false;
    }
  }

  function removeEncryptedFileQuietly() {
    try {
      const storePath = getStoreFilePath();
      if (fs.existsSync(storePath)) {
        fs.rmSync(storePath, { force: true });
      }
    } catch (_err) {
      // Ignore cleanup errors
    }
  }

  function saveSession(session) {
    const cleanRecord = {
      device_token: String(session.device_token || "").trim(),
      device_id: String(session.device_id || ""),
      device_name: String(session.device_name || ""),
      expires_at: String(session.expires_at || ""),
      email_masked: String(session.email_masked || ""),
      username: String(session.username || ""),
      api_base_url: sanitizeTrustedApiOrigin(session.api_base_url),
      web_base_url: sanitizeTrustedWebOrigin(session.web_base_url),
    };
    if (!cleanRecord.device_token) {
      memorySession = null;
      removeEncryptedFileQuietly();
      return null;
    }

    let persisted = false;
    if (isEncryptionAvailable()) {
      try {
        const storePath = getStoreFilePath();
        fs.mkdirSync(path.dirname(storePath), { recursive: true });
        const encrypted = safeStorage.encryptString(JSON.stringify(cleanRecord));
        const tmpPath = `${storePath}.${crypto.randomBytes(6).toString("hex")}.tmp`;
        fs.writeFileSync(tmpPath, encrypted, { mode: 0o600 });
        fs.renameSync(tmpPath, storePath);
        persisted = true;
      } catch (_err) {
        persisted = false;
        removeEncryptedFileQuietly();
      }
    } else {
      // Never persist plaintext credentials to disk when OS encryption is unavailable
      removeEncryptedFileQuietly();
    }

    memorySession = { ...cleanRecord, _persisted: persisted };
    return memorySession;
  }

  function loadSession() {
    if (memorySession && memorySession.device_token) {
      return memorySession;
    }
    if (!isEncryptionAvailable()) {
      return null;
    }
    try {
      const storePath = getStoreFilePath();
      if (!fs.existsSync(storePath)) {
        return null;
      }
      const rawBuf = fs.readFileSync(storePath);
      if (!rawBuf || rawBuf.length === 0) {
        return null;
      }
      const decrypted = safeStorage.decryptString(rawBuf);
      const parsed = JSON.parse(decrypted);
      if (!parsed || typeof parsed !== "object" || !String(parsed.device_token || "").trim()) {
        removeEncryptedFileQuietly();
        return null;
      }
      memorySession = {
        device_token: String(parsed.device_token).trim(),
        device_id: String(parsed.device_id || ""),
        device_name: String(parsed.device_name || ""),
        expires_at: String(parsed.expires_at || ""),
        email_masked: String(parsed.email_masked || ""),
        username: String(parsed.username || ""),
        api_base_url: sanitizeTrustedApiOrigin(parsed.api_base_url),
        web_base_url: sanitizeTrustedWebOrigin(parsed.web_base_url),
        _persisted: true,
      };
      return memorySession;
    } catch (_err) {
      // Corrupt or non-decryptable blob; keep memory clear
      return null;
    }
  }

  function clearSession() {
    memorySession = null;
    removeEncryptedFileQuietly();
  }

  async function syncSessionToSidecar(session) {
    const port = typeof getSidecarPort === "function" ? Number(getSidecarPort() || 0) : 0;
    const token = typeof getSessionToken === "function" ? String(getSessionToken() || "") : "";
    if (!port || port <= 0) {
      return { ok: false, reason: "sidecar_not_ready" };
    }
    const headers = {};
    if (token) {
      headers["X-UD-Session-Token"] = token;
      headers["X-UD-Token"] = token;
    }
    if (session && session.device_token) {
      const resp = await loopbackJsonRequest({
        port,
        method: "POST",
        reqPath: "/api/urban-draw/session",
        headers,
        body: {
          device_token: session.device_token,
          device_id: session.device_id || "",
          device_name: session.device_name || "",
          email_masked: session.email_masked || "",
          username: session.username || "",
          expires_at: session.expires_at || "",
          api_base_url: sanitizeTrustedApiOrigin(session.api_base_url),
          web_base_url: sanitizeTrustedWebOrigin(session.web_base_url),
        },
      });
      return { ok: resp.statusCode >= 200 && resp.statusCode < 300, statusCode: resp.statusCode };
    }
    const resp = await loopbackJsonRequest({
      port,
      method: "DELETE",
      reqPath: "/api/urban-draw/session",
      headers,
    });
    return { ok: resp.statusCode >= 200 && resp.statusCode < 300, statusCode: resp.statusCode };
  }

  async function syncPersistedSessionToSidecar() {
    const session = loadSession();
    if (!session || !session.device_token) {
      return toSafeAccountMeta(null);
    }
    try {
      await syncSessionToSidecar(session);
    } catch (_err) {
      // Best-effort sync; UI can still prompt or retry
    }
    return toSafeAccountMeta(session);
  }

  function closeActiveLogin(resultPayload) {
    const current = activeLogin;
    if (!current) return false;
    activeLogin = null;
    if (current.timer) {
      clearTimeout(current.timer);
      current.timer = null;
    }
    if (current.sockets) {
      for (const sock of current.sockets) {
        try {
          sock.destroy();
        } catch (_err) {
          // ignore
        }
      }
      current.sockets.clear();
    }
    if (current.server) {
      try {
        if (typeof current.server.closeAllConnections === "function") {
          current.server.closeAllConnections();
        }
      } catch (_err) {
        // ignore
      }
      try {
        current.server.close();
      } catch (_err) {
        // ignore
      }
    }
    if (typeof current.resolve === "function") {
      current.resolve(resultPayload);
    }
    return true;
  }

  function cancelLogin() {
    const closed = closeActiveLogin({
      ok: false,
      canceled: true,
      error: "已取消 UrbanDraw 浏览器授权",
    });
    return { ok: true, canceled: closed };
  }

  async function startLogin() {
    // Ensure any previous ephemeral callback server is closed cleanly first
    if (activeLogin) {
      cancelLogin();
    }

    const { codeVerifier, codeChallenge, state } = generatePkcePair();
    const deviceName = String(os.hostname() || "UrbanPlatform Desktop").slice(0, 80);

    return new Promise((resolve) => {
      let settled = false;
      let callbackHandled = false;
      let boundRedirectUri = "";
      const sockets = new Set();

      const finish = (payload) => {
        if (settled) return;
        settled = true;
        closeActiveLogin(payload);
      };

      const server = http.createServer((req, res) => {
        if (req.method !== "GET") {
          res.writeHead(405, {
            "Content-Type": "text/plain; charset=utf-8",
            "Cache-Control": "no-store",
            Connection: "close",
          });
          res.end("Method Not Allowed");
          return;
        }

        let parsedUrl;
        try {
          parsedUrl = new URL(req.url || "/", "http://127.0.0.1");
        } catch (_err) {
          res.writeHead(400, { "Content-Type": "text/plain; charset=utf-8", Connection: "close" });
          res.end("Bad Request");
          return;
        }

        if (parsedUrl.pathname !== CALLBACK_PATH) {
          res.writeHead(404, {
            "Content-Type": "text/plain; charset=utf-8",
            "Cache-Control": "no-store",
            Connection: "close",
          });
          res.end("Not Found");
          return;
        }

        if (callbackHandled || settled) {
          sendCallbackHtml(
            res,
            200,
            buildCallbackHtml({
              ok: true,
              title: "授权已接收",
              subtitle: "您可以安全关闭此标签页并返回 UltimateDESIGN。",
            })
          );
          return;
        }
        callbackHandled = true;

        const cbState = parsedUrl.searchParams.get("state") || "";
        const cbCode = (parsedUrl.searchParams.get("code") || "").trim();
        const cbError = (parsedUrl.searchParams.get("error") || "").trim();

        if (!timingSafeEqualString(cbState, state)) {
          sendCallbackHtml(
            res,
            400,
            buildCallbackHtml({
              ok: false,
              title: "授权状态校验失败",
              subtitle: "检测到无效或已过期的授权回调，请返回 UltimateDESIGN 重新发起登录。",
            })
          );
          finish({ ok: false, error: "授权状态校验失败，请重新发起登录" });
          return;
        }

        if (cbError) {
          const denied = cbError === "access_denied";
          sendCallbackHtml(
            res,
            200,
            buildCallbackHtml({
              ok: false,
              title: denied ? "已取消 UrbanDraw 授权" : "UrbanDraw 授权失败",
              subtitle: denied
                ? "您已取消桌面端登录授权，可以安全关闭此页面。"
                : "网页端未能完成授权，请返回 UltimateDESIGN 后重试。",
            })
          );
          finish({
            ok: false,
            canceled: denied,
            error: denied ? "已取消浏览器授权" : "网页端未完成授权，请重试",
          });
          return;
        }

        if (!cbCode) {
          sendCallbackHtml(
            res,
            400,
            buildCallbackHtml({
              ok: false,
              title: "未收到有效授权码",
              subtitle: "回调参数不完整，请返回 UltimateDESIGN 重新发起一键登录。",
            })
          );
          finish({ ok: false, error: "未收到有效授权码，请重试" });
          return;
        }

        sendCallbackHtml(
          res,
          200,
          buildCallbackHtml({
            ok: true,
            title: "UrbanDraw 桌面端授权成功",
            subtitle: "正在同步登录状态至 UltimateDESIGN 桌面工作站，您可以安全关闭此标签页。",
          })
        );

        const addr = server.address();
        const port = typeof addr === "object" && addr ? addr.port : 0;
        const redirectUri = boundRedirectUri || `http://127.0.0.1:${port}${CALLBACK_PATH}`;

        // Immediately close ephemeral server once callback is captured
        if (activeLogin && activeLogin.server === server) {
          if (activeLogin.timer) {
            clearTimeout(activeLogin.timer);
            activeLogin.timer = null;
          }
          try {
            server.close();
          } catch (_err) {
            // ignore
          }
        }

        void (async () => {
          try {
            const tokenRes = await fetchJsonNoRedirect(
              effectiveFetch,
              `${TRUSTED_WEB_ORIGIN}/api/device/token`,
              {
                method: "POST",
                headers: {
                  "Content-Type": "application/json",
                  Accept: "application/json",
                },
                body: {
                  client_id: CLIENT_ID,
                  code: cbCode,
                  redirect_uri: redirectUri,
                  code_verifier: codeVerifier,
                },
                timeoutMs: TOKEN_EXCHANGE_TIMEOUT_MS,
              }
            );

            if (!tokenRes.ok || !tokenRes.json) {
              const serverMsg =
                (tokenRes.json && (tokenRes.json.message || tokenRes.json.detail || tokenRes.json.error)) ||
                `令牌交换失败（HTTP ${tokenRes.status || 0}）`;
              finish({ ok: false, error: String(serverMsg) });
              return;
            }

            const normalized = normalizeTokenExchangePayload(tokenRes.json, deviceName);
            const saved = saveSession(normalized);
            try {
              await syncSessionToSidecar(saved);
            } catch (_syncErr) {
              // Sidecar may still be restarting; main process keeps encrypted session
            }
            if (typeof onFocusMainWindow === "function") {
              try {
                onFocusMainWindow();
              } catch (_focusErr) {
                // ignore
              }
            }
            finish({ ok: true, account: toSafeAccountMeta(saved) });
          } catch (_exchangeErr) {
            finish({
              ok: false,
              error: "无法连接 UrbanDraw 完成令牌交换，请检查网络后重试",
            });
          }
        })();
      });

      server.on("connection", (socket) => {
        sockets.add(socket);
        socket.on("close", () => sockets.delete(socket));
      });

      server.on("error", (err) => {
        finish({ ok: false, error: `本地授权回调服务启动失败：${err.message || String(err)}` });
      });

      const timer = setTimeout(() => {
        finish({
          ok: false,
          timeout: true,
          error: "浏览器授权超时（3 分钟），请重新发起登录",
        });
      }, loginTimeoutMs);
      if (typeof timer.unref === "function") {
        timer.unref();
      }

      activeLogin = { server, timer, sockets, resolve };

      server.listen(0, "127.0.0.1", async () => {
        if (settled) return;
        const addr = server.address();
        const port = typeof addr === "object" && addr ? addr.port : 0;
        if (!port) {
          finish({ ok: false, error: "未能分配本地回环授权端口" });
          return;
        }
        const redirectUri = `http://127.0.0.1:${port}${CALLBACK_PATH}`;
        boundRedirectUri = redirectUri;
        try {
          const authUrl = buildAuthorizationUrl({
            redirectUri,
            codeChallenge,
            state,
            deviceName,
          });
          await shell.openExternal(authUrl);
        } catch (openErr) {
          finish({
            ok: false,
            error: `无法打开系统浏览器进行授权：${openErr.message || String(openErr)}`,
          });
        }
      });
    });
  }

  function getAccount() {
    const session = loadSession();
    return toSafeAccountMeta(session);
  }

  async function disconnect() {
    const existing = loadSession();
    const token = existing && existing.device_token ? String(existing.device_token).trim() : "";

    let remoteRevoked = !token;
    let warning = "";

    if (token) {
      try {
        const res = await fetchJsonNoRedirect(
          effectiveFetch,
          `${TRUSTED_WEB_ORIGIN}/api/device/revoke`,
          {
            method: "POST",
            headers: {
              Authorization: `Bearer ${token}`,
              "Content-Type": "application/json",
              Accept: "application/json",
            },
            body: {},
            timeoutMs: REVOKE_TIMEOUT_MS,
          }
        );
        if (res.ok || res.status === 401 || res.status === 404) {
          remoteRevoked = true;
        } else {
          remoteRevoked = false;
          warning = REMOTE_REVOKE_WARNING;
        }
      } catch (_err) {
        remoteRevoked = false;
        warning = REMOTE_REVOKE_WARNING;
      }
    }

    clearSession();
    try {
      await syncSessionToSidecar(null);
    } catch (_err) {
      // Sidecar may already be stopped
    }

    return warning
      ? { ok: true, remoteRevoked, warning }
      : { ok: true, remoteRevoked };
  }

  async function openTrustedAlipayCheckout(targetUrl) {
    const validUrl = validateTrustedAlipayCheckoutUrl(targetUrl);
    if (!validUrl) {
      return {
        ok: false,
        error: "已拦截不受信任的支付地址，仅允许打开支付宝官方收银台 (https://openapi.alipay.com/)",
      };
    }
    try {
      await shell.openExternal(validUrl);
      return { ok: true };
    } catch (err) {
      return {
        ok: false,
        error: `无法打开外部浏览器前往支付宝收银台：${err.message || String(err)}`,
      };
    }
  }

  function cleanup() {
    cancelLogin();
  }

  return {
    startLogin,
    cancelLogin,
    getAccount,
    disconnect,
    openTrustedAlipayCheckout,
    syncPersistedSessionToSidecar,
    cleanup,
  };
}

module.exports = {
  TRUSTED_WEB_ORIGIN,
  TRUSTED_API_ORIGIN,
  TRUSTED_ALIPAY_HOST,
  CLIENT_ID,
  CALLBACK_PATH,
  LOGIN_TIMEOUT_MS,
  STORE_FILENAME,
  REMOTE_REVOKE_WARNING,
  generatePkcePair,
  validateTrustedAlipayCheckoutUrl,
  buildAuthorizationUrl,
  toSafeAccountMeta,
  createUrbanDrawAuthManager,
};
