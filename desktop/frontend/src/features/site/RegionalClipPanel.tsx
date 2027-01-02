import { useLayoutEffect, useRef, useState } from "react";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { buildApiUrl, ensureRuntimeInitialized, getSessionToken } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";

const roles = { buildings: "建筑面", roads: "道路线", rails: "铁路线", water: "水面", landuse: "用地面" };
const zones = { core: "红线内", halo: "外围环" };
const heights = { measured: "标注实测", field: "来源字段", osm: "OSM 标注", estimated: "推估", remote: "遥感", unknown: "未知" };
const limit = 4 * 1024 * 1024;
const btn = "rounded-lg border border-[var(--sep-hairline)] px-2 py-1.5 font-medium disabled:opacity-50";
const field = "apple-field w-full h-8 px-2 text-[12px]";
const proof = /^[a-f0-9]{64}$/;
const mismatch = "回执与当前工程、文件或选项不符。请重新预览。";
type Role = keyof typeof roles;
type Zone = keyof typeof zones;
type Scope = {
  project_id: string; revision: string; role: Role; source: string; license: string;
  source_date: string; buffer_m: number; format: string;
};
type Preview = Scope & {
  project_version: number; source_sha256: string; boundary_sha256: string; preview_token: string;
  source_bytes: number; source_epsg: number; output_epsg: number; source_count: number;
  credit: string; coverage: string; counts: Record<Zone,number>; matched: number; split: number;
  attributes: string[]; heights: Record<string, number>;
  diagram: { boundary: string; ring: string; core: string[]; halo: string[] };
};
type Output = {filename: string; sha256: string; bytes: number};
const zoneKeys = Object.keys(zones) as Zone[];

async function digest(bytes: ArrayBuffer) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
    n => n.toString(16).padStart(2, "0")).join("");
}

function verify(p: Preview, request: Scope, hash: string, bytes: number) {
  const number = (n: number) => Number.isSafeInteger(n) && n >= 0 && n <= 5000;
  const drawing = (s: string) => typeof s === "string" && s.length <= 150000 && /^[MZ0-9,. -]*$/.test(s);
  const d = p?.diagram;
  if (!p || Object.entries(request).some(([k,v])=>p[k as keyof Scope] !== v) ||
      !proof.test(p.boundary_sha256) || !proof.test(p.preview_token) || p.source_sha256 !== hash ||
      p.source_bytes !== bytes || !Number.isSafeInteger(p.project_version) || p.project_version < 1 ||
      p.coverage !== "unknown" || p.credit !== (request.source === "osm" ? "© OpenStreetMap contributors" : "user-declared") ||
      p.output_epsg !== 4326 || ![4326,3857].includes(p.source_epsg) ||
      (request.format === "geojson" && p.source_epsg !== 4326) ||
      !number(p.source_count) || !p.source_count || !number(p.matched) || p.matched > p.source_count ||
      !number(p.split) || p.split > p.matched || !p.counts || !p.heights || !d ||
      !drawing(d.boundary) || !drawing(d.ring) || JSON.stringify(p.attributes) !== JSON.stringify(request.role === "buildings"
        ? ["src_row","src_id","name","fclass","height_m","floors","h_kind"] : ["src_row","src_id","name","fclass"]) ||
      zoneKeys.some(k => !number(p.counts[k]) || p.counts[k] > p.matched || !Array.isArray(d[k]) ||
        d[k].length > Math.min(80,p.counts[k]) || !d[k].every(drawing)) ||
      p.counts.core + p.counts.halo !== p.matched + p.split || (!p.buffer_m && p.counts.halo) ||
      !Object.entries(p.heights).every(([key,n])=>Object.hasOwn(heights,key) && number(n)) ||
      Object.values(p.heights).reduce((a,b)=>a+b,0) !== (p.role === "buildings" ? p.matched : 0)) throw Error(mismatch);
  return p;
}

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob), link = document.createElement("a");
  try {
    link.href = url; link.download = name; link.rel = "noopener";
    document.body.appendChild(link); link.click();
  } finally {
    link.remove(); window.setTimeout(()=>URL.revokeObjectURL(url), 30000);
  }
}

export function RegionalClipPanel({ingesting}: {ingesting: boolean}) {
  const project = useStudioStore(s => s.activeProjectId);
  const view = useStudioStore(s => s.projectViewport);
  const localVersion = useStudioStore(s => s.mvtRevision);
  const drawing = useStudioStore(s => s.mapDrawMode !== "none");
  const rev = view?.project_id === project && view.fit_source === "boundary" && !drawing && !ingesting
    ? view.fit_revision : null;
  const enabled = !!rev && /^[a-f0-9]{32}$/.test(rev);
  const [role,setRole] = useState<Role | "">("");
  const [source,setSource] = useState("local");
  const [license,setLicense] = useState("unknown");
  const [date,setDate] = useState("");
  const [meters,setMeters] = useState("0");
  const [file,setFile] = useState<File | null>(null);
  const [preview,setPreview] = useState<Preview | null>(null);
  const [outputs,setOutputs] = useState<Partial<Record<Zone,Output>>>({});
  const [notice,setNotice] = useState("");
  const [busy,setBusy] = useState(false);
  const task = useRef<AbortController | null>(null);

  function invalidate() {
    task.current?.abort(); task.current = null;
    setBusy(false); setPreview(null); setOutputs({}); setNotice("");
  }
  function reset() {
    invalidate(); setFile(null); setSource("local"); setLicense("unknown");
    setRole(""); setDate(""); setMeters("0");
  }
  useLayoutEffect(() => {
    reset();
    return () => { task.current?.abort(); task.current = null; };
  }, [project,rev,localVersion]);
  const validMeters = /^(0|[1-9]\d{0,3})$/.test(meters) && Number(meters) <= 1000;
  function current() {
    const s = useStudioStore.getState();
    return enabled && s.activeProjectId === project && s.mvtRevision === localVersion &&
      s.projectViewport?.project_id === project && s.projectViewport.fit_source === "boundary" &&
      s.projectViewport.fit_revision === rev && s.mapDrawMode === "none";
  }
  function pick(item?: File) {
    if (!item || !current()) return;
    invalidate(); setFile(null);
    if (file) { setSource("local"); setLicense("unknown"); setDate(""); }
    if (!/\.(geojson|json|zip)$/i.test(item.name) || !item.size || item.size > limit) {
      setNotice("请选择非空的单层 GeoJSON 或 SHP.zip，最多 4 MiB。"); return;
    }
    setFile(item);
  }
  async function run(step: Zone | "preview") {
    if (task.current || !current() || !role || !file || !validMeters || !rev) return;
    if (step !== "preview" && (!preview || !preview.counts[step])) return;
    const controller = new AbortController();
    task.current = controller;
    const valid = () => task.current === controller && !controller.signal.aborted && current();
    setBusy(true);
    if (step === "preview") { setPreview(null); setOutputs({}); }
    setNotice(step === "preview" ? "正在本机核对来源并裁剪…" : "正在写入临时 SHP 并回读校验…");
    try {
      const raw = await file.arrayBuffer(), hash = await digest(raw);
      if (!valid()) return;
      if (raw.byteLength !== file.size || (step !== "preview" && hash !== preview?.source_sha256))
        throw Error(mismatch);
      const request: Scope = {project_id:project,revision:rev,role,source,license,source_date:date,
        buffer_m:Number(meters),format:/\.zip$/i.test(file.name) ? "shp" : "geojson"};
      const params = new URLSearchParams({...request,buffer_m:meters});
      await ensureRuntimeInitialized();
      if (!valid()) return;
      const headers: Record<string,string> = {"Content-Type":"application/octet-stream"};
      const token = getSessionToken();
      if (token) headers["X-UD-Token"] = token;
      if (step !== "preview" && preview) headers["X-UD-Clip-Preview"] = preview.preview_token;
      const response = await fetch(buildApiUrl("/api/v1/regional-clip/" + step + "?" + params), {
        method:"POST",headers,body:raw,signal:controller.signal,cache:"no-store",redirect:"error",
      });
      if (!valid()) return;
      if (!response.ok) {
        if (response.status === 409) throw Error(mismatch);
        const detail = await response.json().catch(()=>null);
        throw Error(typeof detail?.detail === "string" ? detail.detail : "本机裁剪失败，请检查文件并重试。");
      }
      const type = response.headers.get("Content-Type")?.split(";")[0];
      if (step === "preview") {
        if (type !== "application/json") throw Error(mismatch);
        const reply = verify(await response.json(),request,hash,file.size);
        if (valid()) { setPreview(reply); setNotice(reply.matched ? "" : "无相交内容。请检查坐标系、文件范围或外围距离。"); }
        return;
      }
      if (type !== "application/zip") throw Error(mismatch);
      const bytes = await response.arrayBuffer();
      if (!valid()) return;
      const signature = new Uint8Array(bytes);
      const sha = await digest(bytes);
      if (!valid()) return;
      const filename = "clip_" + role + "_" + step + "_" + sha + ".zip";
      if (bytes.byteLength > limit || bytes.byteLength < 22 || signature[0] !== 80 || signature[1] !== 75 ||
          signature[2] !== 3 || signature[3] !== 4 ||
          response.headers.get("Content-Disposition") !== 'attachment; filename="' + filename + '"') throw Error(mismatch);
      download(new Blob([bytes],{type}),filename);
      setOutputs(old=>({...old,[step]:{filename,sha256:sha,bytes:bytes.byteLength}}));
      setNotice(zones[step] + "已回读校验，并发起下载。请在保存框确认。");
    } catch (err) {
      if (valid()) {
        if (err instanceof Error && err.message === mismatch) { setPreview(null); setOutputs({}); }
        setNotice(err instanceof Error ? err.message : "裁剪失败，请重试。");
      }
    } finally {
      if (task.current === controller) { task.current = null; setBusy(false); }
    }
  }
  function receipt() {
    if (!current() || !preview || !Object.keys(outputs).length) return;
    const {preview_token, diagram, ...metadata} = preview;
    const info = {...metadata,outputs,crs:"EPSG:4326",notes:"来源、日期及许可由用户填写；覆盖未知。仅记录已发起下载的文件，非落盘证明。"};
    download(new Blob([JSON.stringify(info,null,2)],{type:"application/json"}),
      "clip_" + preview.role + "_" + preview.source_sha256.slice(0,12) + "_receipt.json");
  }

  return <InspectorSection title="本机按红线裁剪">
    <div className="space-y-2 text-[12px] leading-relaxed"
      onDragOver={e=>{e.preventDefault();e.stopPropagation();}}
      onDrop={e=>{e.preventDefault();e.stopPropagation();setNotice("请用下方文件选择器选一个单层文件。");}}>
      <p>核心按已保存红线精裁，外围另存，均排除孔洞。不联网、不挂载、不改工程。</p>
      <p>一次一层，GeoJSON 按 WGS84；SHP.zip 需同名 SHP、SHX、DBF、PRJ（4326 或 3857），中文附 CPG。整省包不适用。</p>
      <p>上限 4 MiB、5000 要素、10 万点，红线宽高各 ≤ 0.05°。</p>
      {!enabled && (
        <ActionableBlockerCard
          severity="warning"
          compact
          title="需先保存研究红线"
          message="本机按红线裁剪需要先导入或手绘保存研究红线（并退出绘制模式）。"
          actions={[
            { kind: "open_redline_drawer", label: "绘制红线", primary: true },
            { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
          ]}
        />
      )}
      <fieldset disabled={!enabled || busy} className="min-w-0 space-y-2">
        <label className="block">用途
          <select className={field} value={role} onChange={e=>{invalidate();setRole(e.target.value as Role);}}>
            <option value="">选择图层类型</option>
            {Object.entries(roles).map(([k,v])=><option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <input type="file" aria-label="本机裁剪源文件" className="block w-full" accept=".geojson,.json,.zip"
          onChange={e=>{const item=e.currentTarget.files?.[0];e.currentTarget.value="";pick(item);}}/>
        {file && <p className="break-all">{file.name} · {file.size} B</p>}
        <label className="block">来源声明
          <select className={field} value={source}
            onChange={e=>{invalidate();setSource(e.target.value);setLicense(e.target.value==="osm"?"ODbL-1.0":"unknown");}}>
            <option value="local">用户提供的本机图层</option><option value="osm">OpenStreetMap · ODbL 1.0</option>
          </select>
        </label>
        {source !== "osm" && <label className="block">许可声明
          <select className={field} value={license} onChange={e=>{invalidate();setLicense(e.target.value);}}>
            <option value="unknown">未知，分享前核验</option><option value="internal">仅内部</option>
            <option>CC-BY-4.0</option><option>CC-BY-NC-4.0</option><option>ODbL-1.0</option>
          </select>
        </label>}
        <label className="block">来源日期（不明留空）
          <input className={field} type="date" value={date} onChange={e=>{invalidate();setDate(e.target.value);}}/>
        </label>
        <label className="block">外围环宽度（0–1000 米，整数）
          <input className={field} type="number" min={0} max={1000} step={1} value={meters}
            onChange={e=>{invalidate();setMeters(e.target.value);}}/>
        </label>
        <button type="button" className={btn} disabled={!enabled || !validMeters || !file || !role || busy}
          onClick={()=>run("preview")}>本机裁剪预览</button>
      </fieldset>
      {(file || role) && <button type="button" className={btn} onClick={reset}>清空选择</button>}
      {notice && <p role="status" className="break-words">{notice}</p>}
      {preview && <ClipResult data={preview} busy={busy} save={zone=>run(zone)}/>}
      {Object.keys(outputs).length > 0 && <button className={btn} type="button" disabled={busy}
        onClick={receipt}>下载来源与校验回执</button>}
    </div>
  </InspectorSection>;
}

function ClipResult({data, busy, save}: {data: Preview; busy: boolean; save: (zone: Zone) => Promise<void>}) {
  const d = data.diagram;
  return <div className="space-y-2 rounded-md border border-[var(--sep-hairline)] p-2">
    <p className="break-all font-medium">{roles[data.role]} · 工程版本 {data.project_version} · 红线 {data.revision.slice(0,8)}</p>
    {d.boundary ? <>
      <svg viewBox="0 0 320 184" role="img" aria-label="裁剪预览：红线、蓝色核心、橙色外围" className="w-full rounded bg-slate-100">
        <path d={d.ring} fillRule="evenodd" fill="#fef3c7" stroke="#b45309" strokeDasharray="3 3"/>
        <path d={d.boundary} fillRule="evenodd" fill="white" stroke="#be123c" strokeWidth={1.5}/>
        {zoneKeys.map(k => d[k].map((p,i)=><path key={k+i} d={p} fill="none"
          stroke={k === "core" ? "#1665d8" : "#c2410c"} strokeWidth={1.2}/>))}
      </svg>
      <p>抽样示意：蓝色核心 {d.core.length} 条，橙色外围 {d.halo.length} 条。导出不简化。</p>
    </> : <p>红线过于复杂，无法显示示意图。</p>}
    <p>输入 {data.source_count} 条，命中 {data.matched} 条，其中跨区 {data.split} 条。覆盖完整性未知，空白不代表没有要素。</p>
    <p>EPSG:{data.source_epsg} → 4326 · {data.source_date || "日期未知"} · {data.license === "unknown" ? "许可未知" : data.license}</p>
    <p>{data.source === "osm" ? "© OpenStreetMap contributors" : "用户提供"}，来源与许可按填写记录，未核验。</p>
    {data.role === "buildings" && <>
      <p>命中建筑高度来源：{Object.entries(data.heights).map(([key,n]) => heights[key as keyof typeof heights] + " " + n).join("、") || "无"}</p>
      <p>高度 height_m 与层数 floors 分列，不用层数推算高度；标注实测不等于核验。</p>
    </>}
    <p className="break-words">除来源与分区标记，仅输出 {data.attributes.join("、")}。其余原始列不导出。</p>
    {zoneKeys.map(k => k === "halo" && !data.buffer_m ? null :
      <button key={k} type="button" className={btn + " block w-full"} disabled={busy || !data.counts[k]}
        onClick={()=>save(k)}>{zones[k]} {data.counts[k]} 条 · 下载 SHP.zip</button>)}
  </div>;
}
