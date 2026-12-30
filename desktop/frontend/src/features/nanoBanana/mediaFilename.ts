const DEFAULT_DOWNLOAD_FILENAME = "UltimateDESIGN_export.png";

function sanitizeDownloadFilename(raw: string): string {
  // Strip ASCII control characters first so CR/LF/NUL cannot split or spoof names.
  let cleaned = raw.replace(/[\u0000-\u001f\u007f]+/g, "");
  // Normalize slashes and keep only the final path segment to prevent traversal.
  cleaned = cleaned.replace(/\\/g, "/");
  const lastSegment = cleaned.split("/").pop() ?? "";
  // Replace remaining filesystem-illegal characters while preserving safe extensions.
  cleaned = lastSegment
    .replace(/[\\/:*?"<>|]/g, "_")
    .replace(/\.{2,}/g, ".")
    .replace(/^[\s.]+|[\s.]+$/g, "");
  if (!cleaned || cleaned === "." || cleaned === "..") {
    return "";
  }
  return cleaned;
}

function safeDecodeURIComponent(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function parseContentDispositionFilename(contentDisposition: string | null): string {
  if (!contentDisposition) return "";

  // Prefer RFC 5987 filename*= (e.g. filename*=UTF-8''%E6%96%87%E4%BB%B6.zip).
  const rfc5987Match = /(?:^|;)\s*filename\*\s*=\s*(?:[A-Za-z0-9!#$&+\-^_`{}~]+)?'[^']*'([^;]+)/i.exec(
    contentDisposition,
  );
  if (rfc5987Match?.[1]) {
    const rawValue = rfc5987Match[1].trim().replace(/^"(.*)"$/, "$1");
    const decoded = sanitizeDownloadFilename(safeDecodeURIComponent(rawValue));
    if (decoded) return decoded;
  }

  // Quoted filename="...". Do not fall through to unquoted parsing if present.
  const quotedMatch = /(?:^|;)\s*filename\s*=\s*"((?:\\.|[^"\\])*)"/i.exec(contentDisposition);
  if (quotedMatch) {
    const unescaped = quotedMatch[1].replace(/\\(.)/g, "$1");
    return sanitizeDownloadFilename(unescaped);
  }

  // Unquoted filename=...
  const unquotedMatch = /(?:^|;)\s*filename\s*=\s*([^";]+)/i.exec(contentDisposition);
  if (unquotedMatch?.[1]) {
    return sanitizeDownloadFilename(unquotedMatch[1].trim());
  }

  return "";
}

/**
 * Resolve a safe download filename with precedence:
 * 1. Content-Disposition (RFC 5987 filename* > quoted filename > unquoted filename)
 * 2. Caller-provided fallbackName (explicit, non-empty)
 * 3. URL pathname basename
 * 4. Default export name
 */
export function resolveDownloadFilename(
  contentDisposition: string | null,
  fallbackName: string | undefined,
  url: string,
): string {
  const fromHeader = parseContentDispositionFilename(contentDisposition);
  if (fromHeader) return fromHeader;

  if (typeof fallbackName === "string" && fallbackName.trim()) {
    const fromFallback = sanitizeDownloadFilename(fallbackName);
    if (fromFallback) return fromFallback;
  }

  if (url) {
    try {
      const parsed = new URL(url, "http://127.0.0.1");
      const rawBasename = parsed.pathname.split("/").pop() ?? "";
      if (rawBasename) {
        const fromUrl = sanitizeDownloadFilename(safeDecodeURIComponent(rawBasename));
        if (fromUrl) return fromUrl;
      }
    } catch {
      // Fall through to default name below.
    }
  }

  return DEFAULT_DOWNLOAD_FILENAME;
}
