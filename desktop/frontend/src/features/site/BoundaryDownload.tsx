import { useLayoutEffect, useRef, useState } from "react";
import { buildApiUrl, ensureRuntimeInitialized, getSessionToken } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";

const formats = {
  geojson: { title: "下载 GeoJSON", ext: "geojson", mime: "application/geo+json" },
  shp: { title: "下载 Shapefile ZIP", ext: "zip", mime: "application/zip" },
};
type Format = keyof typeof formats;

export function BoundaryDownload({ ingesting }: { ingesting: boolean }) {
  const project = useStudioStore(s => s.activeProjectId);
  const view = useStudioStore(s => s.projectViewport);
  const revision = view?.project_id === project && view.fit_source === "boundary" ? view.fit_revision : null;
  const ready = !!revision && /^[a-f0-9]{32}$/.test(revision) && /^[A-Za-z0-9_-]{1,128}$/.test(project);
  const pending = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState<Format | null>(null);
  const [error, setError] = useState("");

  useLayoutEffect(() => {
    setBusy(null);
    setError("");
    return () => { pending.current?.abort(); pending.current = null; };
  }, [project, revision, ingesting]);

  async function download(format: Format) {
    if (!ready || !revision || ingesting || pending.current) return;
    const current = () => {
      const { activeProjectId, projectViewport: latest, mapDrawMode } = useStudioStore.getState();
      return activeProjectId === project && latest?.project_id === project && latest.fit_source === "boundary"
        && latest.fit_revision === revision && mapDrawMode === "none";
    };
    if (!current()) return;
    const request = new AbortController();
    pending.current = request;
    setBusy(format);
    setError("");
    try {
      await ensureRuntimeInitialized();
      if (!current() || request.signal.aborted) return;
      const token = getSessionToken();
      const query = new URLSearchParams({ project_id: project, revision, format });
      const result = await fetch(buildApiUrl("/api/v1/assets/boundary/export?" + query), {
        headers: token ? { "X-UD-Token": token } : {}, cache: "no-store", redirect: "error", signal: request.signal,
      });
      if (!result.ok) {
        const body = await result.json().catch(() => null);
        throw Error(typeof body?.detail === "string" ? body.detail : "下载失败，请刷新工程后重试。");
      }
      const name = "study_boundary_" + project + "_" + revision + "." + formats[format].ext;
      if (result.headers.get("Content-Disposition") !== 'attachment; filename="' + name + '"'
          || result.headers.get("Content-Type")?.split(";")[0] !== formats[format].mime)
        throw Error("未收到当前工程的研究红线，请刷新后重试。");
      const file = await result.blob();
      if (!current() || request.signal.aborted) return;
      if (!file.size) throw Error("红线文件为空，未下载。");
      // Electron ignores download on cross-origin links. Only our own Blob URL is clickable.
      const url = URL.createObjectURL(file);
      const anchor = document.createElement("a");
      try {
        anchor.href = url;
        anchor.download = name;
        anchor.rel = "noopener";
        document.body.appendChild(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
      }
    } catch (err) {
      if (!request.signal.aborted && current()) setError(err instanceof Error ? err.message : "红线下载失败。");
    } finally {
      if (pending.current === request) { pending.current = null; setBusy(null); }
    }
  }

  if (!ready) {
    return (
      <ActionableBlockerCard
        severity="info"
        compact
        message="保存研究红线后即可导出 WGS84 GeoJSON 或 Shapefile ZIP。"
        actions={[
          { kind: "open_redline_drawer", label: "绘制红线", primary: true },
          { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
        ]}
      />
    );
  }

  return <>
    {(Object.keys(formats) as Format[]).map(kind => (
      <button key={kind} type="button" disabled={!ready || ingesting || !!busy}
        title="仅导出当前工程已保存的研究红线（WGS84）"
        onClick={() => void download(kind)}
        className="rounded-lg border border-black/10 bg-white px-3 py-2 text-xs font-semibold text-[#0058b0] hover:bg-blue-50 disabled:opacity-50">
        {busy === kind ? "准备文件…" : formats[kind].title}
      </button>
    ))}
    {error && <p role="alert" className="max-w-xs break-words text-xs text-red-700">{error}</p>}
  </>;
}
