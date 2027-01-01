export const ARTIFACT_IFRAME_SANDBOX = "allow-scripts allow-forms";

export const ARTIFACT_CSP =
  "default-src 'none'; base-uri 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:;";

export type AllowedArtifactMessage =
  | { type: "ud:artifact:ready" }
  | { type: "ud:artifact:height"; height: number }
  | { type: "ud:artifact:copy"; text: string };

/**
 * Validates artifact URLs against an explicit protocol allowlist so untrusted payloads
 * cannot inject javascript:, vbscript:, file:, or HTML/SVG data: URLs.
 */
export function sanitizeArtifactUrl(
  rawUrl: string | undefined | null,
  kind: "link" | "image" | "pdf",
): string | null {
  if (typeof rawUrl !== "string") return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;

  // Allow strictly same-origin absolute-path URLs (reject protocol-relative //host).
  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
    return trimmed;
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }

  const protocol = parsed.protocol.toLowerCase();
  if (kind === "link") {
    return protocol === "https:" || protocol === "http:" ? trimmed : null;
  }
  if (kind === "pdf") {
    return protocol === "https:" || protocol === "http:" || protocol === "blob:" ? trimmed : null;
  }
  // Image: allow http(s), blob, or safe raster data:image/* (reject SVG/HTML data URIs).
  if (protocol === "https:" || protocol === "http:" || protocol === "blob:") {
    return trimmed;
  }
  if (protocol === "data:" && /^data:image\/(?:png|jpe?g|webp|gif);base64,/i.test(trimmed)) {
    return trimmed;
  }
  return null;
}

/**
 * Validates incoming postMessage events from a sandboxed ArtifactViewer iframe.
 * Rejects any message whose source does not match the iframe's contentWindow or whose schema is not whitelisted.
 */
export function validateArtifactPostMessage(
  sourceMatches: boolean,
  payload: unknown,
): AllowedArtifactMessage | null {
  if (!sourceMatches || !payload || typeof payload !== "object") return null;
  const raw = payload as Record<string, unknown>;
  if (raw.type === "ud:artifact:ready") {
    return { type: "ud:artifact:ready" };
  }
  if (
    raw.type === "ud:artifact:height" &&
    typeof raw.height === "number" &&
    Number.isFinite(raw.height) &&
    raw.height >= 0 &&
    raw.height <= 20000
  ) {
    return { type: "ud:artifact:height", height: Math.round(raw.height) };
  }
  if (
    raw.type === "ud:artifact:copy" &&
    typeof raw.text === "string" &&
    raw.text.length <= 200000
  ) {
    return { type: "ud:artifact:copy", text: raw.text };
  }
  return null;
}

/**
 * Wraps untrusted HTML artifact content with a strict CSP meta tag so it cannot exfiltrate data
 * or load arbitrary remote scripts inside the sandboxed iframe.
 */
export function buildSandboxedHtmlDoc(rawHtml: string): string {
  const cspMeta = `<meta http-equiv="Content-Security-Policy" content="${ARTIFACT_CSP}">`;
  const cleaned = rawHtml
    .trim()
    .replace(/<meta[^>]*http-equiv\s*=\s*["']?content-security-policy["']?[^>]*>/gi, "")
    .replace(/<base\b[^>]*>/gi, "");
  if (/<head[\s>]/i.test(cleaned)) {
    return cleaned.replace(/<head([^>]*)>/i, `<head$1>${cspMeta}`);
  }
  if (/<html[\s>]/i.test(cleaned)) {
    return cleaned.replace(/<html([^>]*)>/i, `<html$1><head>${cspMeta}</head>`);
  }
  return `<!doctype html><html><head><meta charset="utf-8">${cspMeta}<style>body{margin:16px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#1d1d1f;background:#fff;line-height:1.55;}</style></head><body>${cleaned}</body></html>`;
}
