import { useLayoutEffect, useRef, useState } from "react";
import { apiGet, apiPost, buildApiUrl, ensureRuntimeInitialized, getSessionToken } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";

const ROOT = "/api/v1/assets";
const LAYERS = { buildings: "建筑轮廓", roads: "道路" };
const keys = Object.keys(LAYERS) as Layer[];
type Layer = keyof typeof LAYERS;
type Scope = { project_id: string; revision: string; project_version: number };
type Plan = Scope & { token: string; layers: Layer[]; bbox: string[]; endpoint: string };
type FileInfo = { bytes: number; sha256: string };
type Result = Scope & { counts: Record<Layer, number>; files: Partial<Record<Layer, FileInfo>>; skipped: number };
type Submission = Scope & { status: string; job_id: string };
type ReferenceJob = { job_id: string; category: string; status: string; error_status?: number; result?: Result | null };
type Ready = { id: string; result: Result };
const failed = "未能确认参考文件，请查看任务状态。没有导入工程。";
const btn = "rounded-lg border border-[var(--sep-hairline)] px-2 py-1.5 text-[12px] font-medium disabled:opacity-50";

function matches(got: Scope, scope: Scope) {
  return got?.project_id === scope.project_id && got.revision === scope.revision &&
    got.project_version === scope.project_version;
}

function verify(id: string, result: Result, plan: Plan): Ready {
  if (!matches(result, plan) || !result.files || !result.counts ||
      !Number.isSafeInteger(result.skipped) || result.skipped < 0 ||
      Object.keys(result.counts).length !== plan.layers.length ||
      !Object.keys(result.files).length ||
      Object.keys(result.files).some(key => !plan.layers.includes(key as Layer))) throw Error(failed);
  for (const layer of plan.layers) {
    const file = result.files[layer], count = result.counts[layer];
    if (!Number.isSafeInteger(count) || count < 0 || count > 5000 ||
        (count === 0 ? file !== undefined :
          !file || !Number.isSafeInteger(file.bytes) || file.bytes <= 0 || file.bytes > 4*1024*1024 ||
            !/^[a-f0-9]{64}$/.test(file.sha256))) throw Error(failed);
  }
  return {id, result};
}

export function OsmReferencePanel({ ingesting }: { ingesting: boolean }) {
  const project = useStudioStore(s => s.activeProjectId);
  const view = useStudioStore(s => s.projectViewport);
  const localVersion = useStudioStore(s => s.mvtRevision);
  const drawing = useStudioStore(s => s.mapDrawMode !== "none");
  const revision = view?.project_id === project && view.fit_source === "boundary" && !drawing && !ingesting
    ? view.fit_revision : null;
  const enabled = !!revision && /^[a-f0-9]{32}$/.test(revision);
  const [layers,setLayers] = useState<Layer[]>(["buildings","roads"]);
  const [busy,setBusy] = useState(false);
  const [notice,setNotice] = useState("");
  const [plan,setPlan] = useState<Plan | null>(null);
  const [ready,setReady] = useState<Ready | null>(null);
  const task = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    setBusy(false); setNotice(""); setPlan(null); setReady(null);
    return () => { task.current?.abort(); task.current = null; };
  }, [project, revision, localVersion, layers]);

  function current() {
    const s = useStudioStore.getState();
    return enabled && s.activeProjectId === project && s.projectViewport?.project_id === project &&
      s.projectViewport.fit_source === "boundary" && s.projectViewport.fit_revision === revision &&
      s.mapDrawMode === "none" && s.mvtRevision === localVersion;
  }

  async function run(work: (valid: () => boolean, signal: AbortSignal) => Promise<void>) {
    if (task.current || !current()) return;
    const request = new AbortController();
    task.current = request;
    const valid = () => task.current === request && !request.signal.aborted && current();
    setBusy(true); setNotice("");
    try {
      await work(valid, request.signal);
    } catch (err) {
      if (valid()) setNotice(err instanceof Error ? err.message : failed);
    } finally {
      if (task.current === request) { task.current = null; setBusy(false); }
    }
  }

  const check = () => run(async valid => {
    setPlan(null); setReady(null);
    const data = await apiPost<Plan>(ROOT + "/osm/preflight", {project_id:project, revision, layers});
    if (!valid()) return;
    if (data?.project_id !== project || data.revision !== revision ||
        !Number.isSafeInteger(data.project_version) || data.project_version < 1 ||
        data.endpoint !== "https://overpass-api.de/api/interpreter" || !/^[a-f0-9]{32}$/.test(data.token) ||
        JSON.stringify(data.layers) !== JSON.stringify(layers) || !Array.isArray(data.bbox) ||
        data.bbox.length !== 4 || !data.bbox.every(x => typeof x === "string" && /^-?\d{1,3}\.\d{6}$/.test(x)))
      throw Error("未核对到当前工程的范围。");
    const [west,south,east,north] = data.bbox.map(Number);
    if (west < -180 || east > 180 || south < -90 || north > 90 || west >= east || south >= north ||
        Math.max(east-west, north-south) > 0.0500000001) throw Error("核对范围超过上限，请使用本地数据。");
    setPlan(data);
  });

  const query = () => run(async valid => {
    if (!plan) return;
    setPlan(null); setNotice("正在提交已确认的范围…");
    const {project_id,revision,project_version,token,bbox,layers} = plan;
    const submitted = await apiPost<Submission>(ROOT + "/ingest/osm", {
      project_id,revision,project_version,token,bbox,layers,allow_bbox_transfer:true,
    });
    if (!valid()) return;
    const id = submitted?.job_id;
    if (submitted?.status !== "submitted" || !matches(submitted,plan) ||
        typeof id !== "string" || !/^[a-f0-9]{12}$/.test(id)) throw Error(failed);
    for (let n = 0; n < 75 && valid(); n++) {
      const packet: { job?: ReferenceJob } = await apiGet("/api/v1/system/jobs/" + id);
      if (!valid()) return;
      const job: ReferenceJob | undefined = packet?.job;
      if (!job || job.job_id !== id || job.category !== "osm_reference") throw Error(failed);
      if (job.status === "succeeded") {
        if (!job.result) throw Error(failed);
        setReady(verify(id,job.result,plan));
        setNotice("参考文件已就绪，未入库。请在 10 分钟内下载，重启后失效。");
        return;
      }
      if (job.status === "cancelled") throw Error("已取消，未入库。");
      if (job.status === "failed") throw Error(job.error_status === 409
        ? "工程或红线已变更，请重新核对。" : job.error_status === 422 || job.error_status === 413
          ? "范围内没有可用要素或超过单层限制，未生成文件。" : "OSM 请求失败或结果不完整，未入库。");
      if (!["queued","running"].includes(job.status)) throw Error(failed);
      setNotice(job.status === "queued" ? "已排队，尚未完成。" : "正在查询并按红线裁剪，尚未完成。");
      await new Promise(resolve => window.setTimeout(resolve, 900));
    }
    if (valid()) throw Error(failed);
  });

  const save = (layer: Layer) => run(async (valid, signal) => {
    if (!ready) return;
    const file = ready.result.files[layer];
    if (!file) return;
    await ensureRuntimeInitialized();
    if (!valid()) return;
    const token = getSessionToken();
    const params = new URLSearchParams({project_id:project, revision:ready.result.revision,
      project_version:String(ready.result.project_version)});
    const name = "osm_" + layer + "_" + ready.id + ".geojson";
    const response = await fetch(buildApiUrl(ROOT + "/osm/reference/" + ready.id + "/" + layer + "?" + params), {
      headers:token ? {"X-UD-Token":token} : {}, cache:"no-store", redirect:"error", signal,
    });
    if (!valid()) return;
    if (!response.ok || response.headers.get("Content-Disposition") !== 'attachment; filename="' + name + '"' ||
        response.headers.get("Content-Type")?.split(";")[0] !== "application/geo+json")
      throw Error("参考文件已过期、工程已变更或无法读取，请重新核对。");
    const bytes = await response.arrayBuffer();
    if (!valid()) return;
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),
      n => n.toString(16).padStart(2,"0")).join("");
    if (!valid()) return;
    if (bytes.byteLength !== file.bytes || digest !== file.sha256) throw Error("参考文件校验失败，未下载。");
    const url = URL.createObjectURL(new Blob([bytes], {type:"application/geo+json"}));
    const link = document.createElement("a");
    try {
      link.href = url; link.download = name; link.rel = "noopener";
      document.body.appendChild(link); link.click();
      setNotice("已发起下载。可在「独立叠加图层」中手动添加 GeoJSON。");
    } finally {
      link.remove(); window.setTimeout(() => URL.revokeObjectURL(url),30000);
    }
  });

  return <InspectorSection title="OpenStreetMap 在线参考">
    <div className="space-y-2.5 text-[12px] leading-relaxed">
      <p>仅查询简单路径，按已保存红线裁剪。外接框宽高各限 0.05°，结果可能不全，仅供参考，不修改工程。</p>
      <div className="flex flex-wrap gap-3">{keys.map(layer => <label key={layer} className="flex items-center gap-1">
        <input type="checkbox" checked={layers.includes(layer)} disabled={busy}
          onChange={() => setLayers(old => old.includes(layer) ? old.filter(k=>k!==layer) : [...old,layer])} />
        {LAYERS[layer]}
      </label>)}</div>
      {!enabled ? (
        <ActionableBlockerCard
          severity="warning"
          compact
          title="需先保存研究红线"
          message="OSM 在线参考查询需按已保存的研究红线外接框裁剪，请先在地图上绘制或导入红线。"
          actions={[
            { kind: "open_redline_drawer", label: "绘制红线", primary: true },
            { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
          ]}
        />
      ) : plan ? <>
        <p className="break-words">将向 overpass-api.de 发送所选类型与以下 WGS84 外接框，可能暴露研究位置。
          不发送红线形状或工程名称。</p>
        <p>西 {plan.bbox[0]}，南 {plan.bbox[1]}<br/>东 {plan.bbox[2]}，北 {plan.bbox[3]}</p>
        <button type="button" className={btn} disabled={busy} onClick={query}>同意发送外接框并查询</button>
        <button type="button" className={btn} disabled={busy} onClick={() => setPlan(null)}>取消</button>
      </> : <button type="button" className={btn} disabled={busy || !layers.length}
        onClick={check}>本地核对外发范围</button>}
      {notice && <p role="status" className="break-words">{notice}</p>}
      {ready && <div className="space-y-1">
        {layers.map(key => <div key={key} className="flex flex-wrap items-center justify-between gap-1">
          <span>{LAYERS[key]} {ready.result.counts[key]} 项</span>
          {ready.result.files[key] && <button type="button" disabled={busy} className={btn}
            aria-label={"下载" + LAYERS[key] + " GeoJSON"} onClick={() => save(key)}>下载 GeoJSON</button>}
        </div>)}
        <p>© OpenStreetMap contributors。已排除 {ready.result.skipped} 个无效几何。</p>
      </div>}
    </div>
  </InspectorSection>;
}
