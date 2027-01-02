/**
 * Pure editor helpers for ArtifactViewer (source classification, find/replace,
 * safe SVG sandbox framing, and download filenames).
 */

export interface ArtifactKindInfo {
  isHtml: boolean;
  isSvg: boolean;
  isMarkdown: boolean;
  isImage: boolean;
  isPdf: boolean;
  isEditable: boolean;
}

export function detectArtifactKind(mimeType: string, title = ""): ArtifactKindInfo {
  const mime = String(mimeType || "").toLowerCase();
  const lowerTitle = String(title || "").toLowerCase();
  const isSvg = mime.includes("svg") || lowerTitle.endsWith(".svg");
  const isHtml = !isSvg && (mime.includes("html") || lowerTitle.endsWith(".html") || lowerTitle.endsWith(".htm"));
  const isMarkdown =
    !isHtml &&
    !isSvg &&
    (mime.includes("markdown") || mime.endsWith("/md") || lowerTitle.endsWith(".md") || lowerTitle.endsWith(".markdown"));
  const isImage = !isSvg && mime.startsWith("image/");
  const isPdf = mime.includes("pdf") || lowerTitle.endsWith(".pdf");
  const isEditable = isHtml || isSvg || isMarkdown;
  return { isHtml, isSvg, isMarkdown, isImage, isPdf, isEditable };
}

export function wrapSvgForSandbox(rawSvg: string): string {
  const body = String(rawSvg || "").trim();
  return [
    '<div style="display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:16px;box-sizing:border-box;background:#f5f5f7;">',
    '<div style="max-width:100%;max-height:100%;background:#ffffff;border:1px solid rgba(0,0,0,0.08);border-radius:10px;padding:16px;box-sizing:border-box;overflow:auto;">',
    body,
    "</div></div>",
  ].join("");
}

export function countOccurrences(text: string, query: string): number {
  if (!text || !query) return 0;
  let count = 0;
  let pos = 0;
  while (pos <= text.length - query.length) {
    const idx = text.indexOf(query, pos);
    if (idx === -1) break;
    count += 1;
    pos = idx + query.length;
  }
  return count;
}

export function replaceNextOccurrence(
  text: string,
  query: string,
  replacement: string,
  startIndex = 0,
): { nextText: string; replaced: boolean; nextIndex: number } {
  if (!query) return { nextText: text, replaced: false, nextIndex: 0 };
  const safeStart = Math.max(0, Math.min(startIndex, text.length));
  let idx = text.indexOf(query, safeStart);
  if (idx === -1 && safeStart > 0) {
    idx = text.indexOf(query, 0);
  }
  if (idx === -1) return { nextText: text, replaced: false, nextIndex: 0 };
  const nextText = text.slice(0, idx) + replacement + text.slice(idx + query.length);
  return { nextText, replaced: true, nextIndex: idx + replacement.length };
}

export function replaceAllOccurrences(
  text: string,
  query: string,
  replacement: string,
): { nextText: string; count: number } {
  if (!query) return { nextText: text, count: 0 };
  const count = countOccurrences(text, query);
  if (count === 0) return { nextText: text, count: 0 };
  return { nextText: text.split(query).join(replacement), count };
}

export function resolveDownloadFilename(title: string, mimeType: string): string {
  const kind = detectArtifactKind(mimeType, title);
  const ext = kind.isHtml ? ".html" : kind.isSvg ? ".svg" : kind.isMarkdown ? ".md" : ".txt";
  const cleaned = String(title || "artifact")
    .trim()
    .replace(/[<>:"/\\|?*\u0000-\u001f]+/g, "_")
    .replace(/\s+/g, " ")
    .slice(0, 80);
  const base = cleaned || "artifact";
  return base.toLowerCase().endsWith(ext) ? base : `${base}${ext}`;
}
