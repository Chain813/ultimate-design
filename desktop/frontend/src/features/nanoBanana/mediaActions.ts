import { buildApiUrl } from "../../services/apiClient";

/**
 * Download a backend media file without navigating the app window.
 *
 * A plain `<a href download>` pointing to the cross-origin sidecar is ignored by
 * Chromium/Electron and navigates the whole window to the raw image (no way back).
 * Fetching the bytes and saving through a same-origin blob URL always keeps the UI intact.
 */
export async function downloadMedia(url: string, fallbackName = "UltimateDESIGN_export.png"): Promise<void> {
  if (!url) throw new Error("找不到原文件地址");
  const absolute = buildApiUrl(url);
  const resp = await fetch(absolute);
  if (!resp.ok) throw new Error(`下载失败（HTTP ${resp.status}）`);
  const blob = await resp.blob();
  if (!blob.size || /^(text\/html|application\/json)/i.test(blob.type)) {
    throw new Error("未收到有效的媒体文件");
  }
  const basename = new URL(absolute, window.location.href).pathname.split("/").pop();
  const name = basename ? decodeURIComponent(basename).replace(/[\\/:*?"<>|]/g, "_") : fallbackName;
  const objectUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = objectUrl;
    a.download = name;
    a.rel = "noopener";
    document.body.appendChild(a);
    try {
      a.click();
    } finally {
      a.remove();
    }
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 30_000);
  }
}
