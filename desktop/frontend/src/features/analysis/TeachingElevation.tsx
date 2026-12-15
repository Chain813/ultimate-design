import { useState } from "react";

// Only verified assets belong here. This is a regional sample, not national coverage.
export const teachingDem = {
  label: "长春教学高程",
  product: "Copernicus GLO-30 地表模型",
  bytes: 378897,
  sha256: "45948080b75c129fcc5a082cd09fed92f491ca3c8c2d88646bcea751ce0c1b2f",
  url: "https://github.com/Chain813/ultimate-design-gis-data/releases/download/edu-dem-changchun-v1/UltimateDESIGN-Changchun-Teaching-Elevation-v1.zip",
} as const;

export function TeachingElevation() {
  const [failed, setFailed] = useState(false);
  const hint = teachingDem.product+" · 只覆盖长春示范区。解压后，在分析图中选择高程晕渲并打开 .tif 文件。";
  return (
    <details className="min-w-0 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs text-slate-700">
      <summary className="cursor-pointer font-medium text-[#0066cc]">{teachingDem.label}样例</summary>
      <div className="mt-1 max-w-xs space-y-1 leading-5">
        <p>{hint}</p>
        <a href={teachingDem.url} rel="noreferrer" target="_blank"
          className="block font-semibold text-[#0066cc] underline"
          onClick={event=>{
            if(!window.udDesktop?.openExternalUrl)return;
            event.preventDefault();
            void window.udDesktop.openExternalUrl(teachingDem.url)
              .then(ok=>setFailed(!ok)).catch(()=>setFailed(true));
          }}>
          下载长春样例 ZIP（{Math.round(teachingDem.bytes/1024)} KiB）
        </a>
        {failed && <p role="alert">未能打开浏览器，请复制此链接：<span className="select-text break-all">{teachingDem.url}</span></p>}
        <p className="select-text break-all font-mono text-[10px] leading-4 text-slate-500">SHA-256: {teachingDem.sha256}</p>
      </div>
    </details>
  );
}
