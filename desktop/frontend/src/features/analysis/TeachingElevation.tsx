import { useEffect, useRef, useState, type MouseEvent } from "react";
import { streamSSE } from "../../services/apiClient";

// Only verified assets belong here. This is a regional sample, not national coverage.
export const teachingDem = {
  label: "长春教学高程",
  product: "Copernicus GLO-30 地表高程 DSM（325×289，93,925 像元）",
  bytes: 378897,
  sha256: "45948080b75c129fcc5a082cd09fed92f491ca3c8c2d88646bcea751ce0c1b2f",
  url: "https://github.com/Chain813/ultimate-design-gis-data/releases/download/edu-dem-changchun-v1/UltimateDESIGN-Changchun-Teaching-Elevation-v1.zip",
} as const;

const licence = "https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf";
const retry = "下载未完成，未保存。请重试，或使用下方链接手动下载。";

async function saveSample(encoded: string, signal: AbortSignal) {
  const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
  if (bytes.length !== teachingDem.bytes) throw Error();
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const hex = [...new Uint8Array(digest)].map(n => n.toString(16).padStart(2, "0")).join("");
  if (hex !== teachingDem.sha256) throw Error();
  if (signal.aborted) return;
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([bytes], {type: "application/zip"}));
  link.download = teachingDem.url.split("/").pop()!;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
}

export function TeachingElevation() {
  const active = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [failedUrl, setFailedUrl] = useState("");
  useEffect(() => () => { active.current?.abort(); active.current = null; }, []);

  function openExternal(event: MouseEvent<HTMLAnchorElement>) {
    if (!window.udDesktop?.openExternalUrl) return;
    event.preventDefault();
    const url = event.currentTarget.href;
    void window.udDesktop.openExternalUrl(url)
      .then(ok => setFailedUrl(ok ? "" : url)).catch(() => setFailedUrl(url));
  }

  function download() {
    if (active.current) return;
    setBusy(true);
    setStatus("正在连接 GitHub…");
    setError("");
    setFailedUrl("");
    let verifying = false;
    function finish(message: string, failure = "") {
      if (active.current !== request) return;
      active.current = null;
      setStatus(message);
      setError(failure);
      setBusy(false);
    }
    const request = streamSSE("/api/v1/gis-catalog/download/teaching-elevation", {}, event => {
      if (active.current !== request || verifying) return;
      const source = event.source === "relay" ? "成都中转" : "GitHub 直连";
      if (event.type === "progress") {
        setStatus(source + " · 已接收 " + Math.floor(event.received * 100 / teachingDem.bytes) + "%");
      } else if (event.type === "verified") {
        verifying = true;
        setStatus("正在核对文件…");
        void saveSample(event.zip, request.signal)
          .then(() => finish(source + " · 校验通过，已请求保存 ZIP。"))
          .catch(() => finish("", "无法确认文件完整性，未保存。请重试。"));
      }
    }, () => {
      if (!verifying) finish("", retry);
    }, err => finish("", err.message.startsWith("文件校验未通过") ? err.message : retry));
    active.current = request;
  }

  return (
    <details className="min-w-0 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs text-slate-700">
      <summary className="cursor-pointer font-medium text-[#0066cc]">高程帮助与教学样例</summary>
      <div className="mt-1 max-w-xs space-y-1 leading-5">
        <p>本项目请使用覆盖研究范围的高程 GeoTIFF。下方教学样例不会自动应用到当前项目。</p>
        <p className="font-medium">{teachingDem.label}样例</p>
        <p>{teachingDem.product} · 仅覆盖长春示范区，用于地形/山体阴影教学（非原始卫星 RGB 影像或真实建筑高度）。解压后在分析图中选择「高程晕渲」，打开 .tif 文件。</p>
        <button type="button" onClick={download} disabled={busy}
          className="rounded-lg bg-[#0066cc] px-3 py-1.5 font-semibold text-white disabled:opacity-60">
          {busy ? "正在下载…" : "下载并校验长春样例 ZIP"}
        </button>
        {status && <p role="status">{status}</p>}
        {error && <p role="alert" className="text-red-700">{error}</p>}
        <a href={teachingDem.url} rel="noreferrer" target="_blank" onClick={openExternal}
          className="block font-semibold text-[#0066cc] underline">
          用浏览器手动下载（{Math.round(teachingDem.bytes/1024)} KiB）
        </a>
        <div className="border-t border-slate-100 pt-1">
          <p className="font-medium">其他地区？按研究范围联系作者</p>
          <p>请说明城市、大致研究范围和需要哪类高程数据。已有高程 GeoTIFF，可直接导入。</p>
        </div>
        <details>
          <summary className="cursor-pointer">来源、许可与再分发须知</summary>
          <p>转发或公开使用时，请按<a className="text-[#0066cc] underline" href={licence}
            target="_blank" rel="noreferrer" onClick={openExternal}>原始许可</a>第 6 条保留署名和免责声明，不得暗示官方背书，并确保后续转发者遵守相同要求。</p>
          <p lang="en">produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.</p>
          <p lang="en">The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30.</p>
        </details>
        {failedUrl && <p role="alert">未能打开浏览器，请复制此链接：<span className="select-text break-all">{failedUrl}</span></p>}
        <p className="select-text break-all font-mono text-[10px] leading-4 text-slate-500">SHA-256: {teachingDem.sha256}</p>
      </div>
    </details>
  );
}
