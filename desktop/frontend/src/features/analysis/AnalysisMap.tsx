import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { apiGet } from "../../services/apiClient";
import { useRelief } from "./useRelief";
import { TeachingElevation } from "./TeachingElevation";
import { useMapContext } from "./useMapContext";
import { useStudioStore } from "../../store/useStudioStore";
import {
  baseLabels, hasContent, projectContext, selectLayers, type BaseFlags,
  currentLens, editSize, isPoint, makeScene, metrics, nearest, openingMetric, sameOwner, sizeProblem,
  type Extent, type Metric, type Owner, type Size, type Snapshot
} from "./analysisScene";
import { drawMap, drawingArea, labelValue, mapLayout, memoryGiB, renderPng } from "./drawMap";

const endpoint = "/api/v1/diagnosis/analysis-map";
const field = "h-8 rounded-lg border border-slate-200 bg-white px-2 text-xs font-medium disabled:opacity-50";
type Props = {
  map: MapLibre; project: string; version: number; revision: number; hasBoundary: boolean;
  initialMetric: Metric; syntaxFallback?: Exclude<Metric, "gvi" | "svf">; close: () => void;
};

export function AnalysisMap({map, project, version, revision, hasBoundary, initialMetric, syntaxFallback = "int_r400", close}: Props) {
  const [data, setData] = useState<Snapshot>();
  const [metric, setMetric] = useState<Metric>(initialMetric);
  const [extent, setExtent] = useState<Extent>("view");
  const [lens, setLens] = useState(() => currentLens(map));
  const [size, setSize] = useState<Size>(() => ({
    width: 3840, height: Math.round(3840 * lens.height / lens.width)
  }));
  const [ratio,setRatio] = useState<number|null>(()=>lens.width/lens.height);
  const [legend, setLegend] = useState(true);
  const [file,selectFile] = useState<File>();
  const [theme,setTheme] = useState(true);
  const [shade,setShade] = useState(true);
  const terrainFile=shade ? file : undefined;
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState("");
  const [notice, setNotice] = useState("");
  const preview = useRef<HTMLCanvasElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    const original = document.activeElement as HTMLElement|null;
    closeButton.current?.focus();
    const sync = () => setLens(currentLens(map));
    map.on("moveend",sync);
    map.on("resize",sync);
    return () => {
      map.off("moveend",sync);
      map.off("resize",sync);
      original?.focus();
    };
  }, [map]);

  useEffect(() => {
    let active = true;
    apiGet<Snapshot>(endpoint, {project_id:project}).then(packet => {
      if (!active) return;
      if (packet.project_id !== project || packet.project_version !== version || !packet.diagnosis_stamp)
        throw Error("工程或数据已变化，请刷新地图后重试。");
      setData(packet);
      setMetric(openingMetric(initialMetric, syntaxFallback, packet));
    }).catch(e => { if(active) setError(e.message || "分析图加载失败。"); });
    return () => {active=false;};
  }, [project,version,initialMetric,syntaxFallback]);

  const sizeError = sizeProblem(size, memoryGiB());
  const composition = useMemo(() => {
    if (!data || sizeError) return {};
    const area=drawingArea(size,legend,!!terrainFile);
    try { return {scene:makeScene(data,metric,extent,lens,size,area.zoom)}; }
    catch(e) { return {problem:(e as Error).message}; }
  }, [data,metric,extent,lens,size,sizeError,legend,terrainFile]);
  const [show,setShow]=useState<BaseFlags>({buildings:true,roads:true,rails:true,water:true,boundary:true});
  const [details,setDetails]=useState(false);
  const core=composition.scene;
  const context=useMapContext(show,data,core?.queryBounds);
  const projected=useMemo(()=>core && projectContext(core,context.data),[core,context.data]);
  const scene=useMemo(()=>projected && selectLayers(projected,show,theme),[projected,show,theme]);
  const picker = useRef<HTMLInputElement>(null);
  const terrain = useRelief(terrainFile,data,scene?.bounds);
  const relief = terrain.layer;
  const ready = scene && hasContent(scene,relief) && !terrain.blocked && !context.blocked;
  const canFit = hasBoundary && !!data?.boundary.length;
  const rendered = useRef<typeof scene>(undefined);
  useLayoutEffect(() => {
    setInfo(""); setNotice("");
    if(data) setError("");
    const target = preview.current;
    if (!scene || !target) return;
    // Only the preview has a smaller backing store. Export starts again from the vectors.
    const scale = Math.min(1,1800/Math.max(size.width,size.height));
    target.width = Math.round(size.width*scale);
    target.height = Math.round(size.height*scale);
    try {
      drawMap(target,scene,legend,relief);
      rendered.current=scene;
    } catch(e) {setError((e as Error).message);}
    return () => {rendered.current=undefined;};
  }, [scene,legend,data,size,relief,terrain.blocked]);

  async function save() {
    if (!data || !scene || !ready || busy || rendered.current!==scene) return;
    const current = () => {
      const s = useStudioStore.getState();
      return rendered.current===scene && s.activeProjectId===project && s.mvtRevision===revision &&
        s.projectViewport?.project_id===project && s.projectViewport.project_version===version;
    };
    if (!current()) return;
    setBusy(true);setError("");setNotice("");
    try {
      const blob = await renderPng(scene,legend,relief);
      if (!current()) return;
      const check = await apiGet<Owner>(endpoint+"/check", {project_id:project, diagnosis_stamp:data.diagnosis_stamp});
      if (!current()) return;
      if (!sameOwner(data,check)) throw Error("工程已变化，请重新打开分析图。");
      const url=URL.createObjectURL(blob);
      const link=document.createElement("a");
      link.download=(theme?metrics[metric][0]:"项目底图")+"_"+(extent==="boundary"?"研究红线":"当前视野")+"_"+size.width+"x"+size.height+".png";
      link.href=url;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(()=>URL.revokeObjectURL(url),30000);
      setNotice("已发起 PNG 下载 · "+size.width+" × "+size.height+" px");
    } catch(e) {
      if(current()) setError((e as Error).message || "导出失败，请重试。");
    } finally {setBusy(false);}
  }

  function pick(event:React.PointerEvent<HTMLCanvasElement>) {
    if(!scene) return;
    const rect=event.currentTarget.getBoundingClientRect();
    const {x,zoom}=mapLayout(scene,legend,relief);
    const px=(event.clientX-rect.left)*size.width/rect.width;
    const py=(event.clientY-rect.top)*size.height/rect.height;
    const hit=nearest(scene,[(px-x)/zoom,py/zoom],10*size.width/rect.width/zoom);
    setInfo(hit ? (isPoint(metric)?"采样点 ":"路段 ") + hit.id + " · " + labelValue(scene,hit.value) : "");
  }

  const syntax = data?.syntax;
  const scope = syntax?.scope_mode==="boundary" ? "红线" : syntax?.scope_mode==="custom_polygon" ? "手绘范围" : "全路网";
  const issue = error || sizeError || terrain.issue || context.issue || composition.problem || (!data||context.blocked?"":!theme
    ? ready?"":"请至少选择一个在画面内有数据的图层。"
    : !isPoint(metric) && !data.segments.length
    ? "没有当前工程的有效句法结果，请在「空间句法」计算后再查看。"
    : isPoint(metric)&&!data.points.length ? "请导入带经纬度的街景指标表。GVI 为百分数，GVI_ratio 为 0–1 比例。"
    : !scene?.valid ? "此范围没有有效观测值，请调整取景或切换指标。" : "");

  const padding=map.getPadding();
  return (
    <section aria-label="专题分析图" onKeyDown={event=>{
      if (event.key==="Escape") { event.stopPropagation();close(); }
    }} className="absolute z-30 flex min-h-0 flex-col gap-2 overflow-auto bg-[#f6f8fb] p-3 text-xs text-[#293d52] ud-tabular"
      style={{left:padding.left,right:padding.right,top:padding.top,bottom:0}}>
      <header className="flex shrink-0 flex-wrap items-center gap-2">
        <button ref={closeButton} type="button" className={field} onClick={close}>返回地图</button>
        <strong className="text-sm">分析图</strong>
        <select aria-label="分析指标" className={field} disabled={busy || !theme}
          value={metric} onChange={e=>setMetric(e.target.value as Metric)}>
          {(Object.keys(metrics) as Metric[]).map(k=><option key={k} value={k}>{metrics[k][0]}</option>)}
        </select>
        <select aria-label="取景范围" disabled={busy} value={extent}
          onChange={e=>setExtent(e.target.value as Extent)} className={field}>
          <option value="view">当前视野</option>
          <option value="boundary" disabled={!hasBoundary || !data?.boundary.length}>研究红线 · 俯视</option>
        </select>
        <button type="button" aria-expanded={details} className={field} onClick={()=>setDetails(!details)}>导出图层</button>
        <input ref={picker} type="file" hidden accept=".tif,.tiff" aria-label="本地高程 GeoTIFF"
          disabled={busy || (!scene?.bounds && !canFit)}
          onChange={e=>{
            const selected=e.currentTarget.files?.[0];
            if(!selected)return;
            if(!scene?.bounds)setExtent("boundary");
            setShade(true);selectFile(selected);
            e.currentTarget.value="";
          }}/>
        <button type="button" className={field} disabled={busy || (!scene?.bounds && !canFit)}
          title="选择带坐标系的单波段高程 GeoTIFF，垂直单位为米。倾斜视角将改用红线俯视。"
          onClick={()=>picker.current?.click()}>
          {file?"更换高程":scene?.bounds?"高程晕渲":"俯视晕渲"}
        </button>
        <TeachingElevation />
        {file&&<button type="button" className={field} disabled={busy}
          onClick={()=>selectFile(undefined)}>移除晕渲</button>}
        <button type="button" className="ml-auto h-9 rounded-xl bg-[#0066cc] px-4 font-semibold text-white disabled:opacity-45"
          onClick={save} disabled={busy || !ready}>{busy?"正在绘图…":"导出 PNG"}</button>
      </header>

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {(["width","height"] as const).map((side,index)=>
          <label key={side} className="flex items-center gap-1">
            {index===0?"宽":"× 高"}
            <input aria-label={index===0?"宽度（像素）":"高度（像素）"} type="number" min={128} max={16384}
              className={field+" w-20"} value={size[side] || ""} disabled={busy}
              onChange={e=>setSize(editSize(size,side,Number(e.target.value),ratio))}/>
          </label>)}
        <span>px</span>
        <label className="flex items-center gap-1.5">
          <input aria-label="锁定宽高比" type="checkbox" checked={!!ratio} disabled={busy}
            onChange={e=>setRatio(e.target.checked ? size.width/size.height : null)}/>锁定宽高比
        </label>
        {([["原比例",3840,Math.round(3840*lens.height/lens.width)],["4K",3840,2160],["8K",7680,4320]] as const)
          .map(([name,width,height])=><button type="button" key={name} className={field} disabled={busy}
            onClick={()=>{setSize({width,height});if(ratio)setRatio(width/height);}}>{name}</button>)}
        <span className="text-slate-500">绘图内存约 {Math.ceil(size.width*size.height*16/1024**2)} MiB</span>
      </div>

      {details && <fieldset className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1" disabled={busy}>
        <label className="flex items-center gap-1">
          <input type="checkbox" aria-label="显示专题数据" checked={theme} onChange={e=>setTheme(e.target.checked)}/>
          专题数据
        </label>
        {(Object.keys(baseLabels) as (keyof BaseFlags)[]).map(key=>
          <label key={key} className="flex items-center gap-1">
            <input type="checkbox" checked={show[key]} aria-label={"显示"+baseLabels[key]}
              onChange={e=>setShow({...show,[key]:e.target.checked})}/>
            {baseLabels[key]} {projected?.[key].length||"无"}
          </label>)}
        <label className="flex items-center gap-1">
          <input type="checkbox" aria-label="显示晕渲" checked={!!terrainFile} disabled={!file} onChange={e=>setShade(e.target.checked)}/>
          晕渲{file?"":"（需高程）"}
        </label>
        <label className="flex items-center gap-1">
          <input type="checkbox" aria-label="显示图例" checked={legend} onChange={e=>setLegend(e.target.checked)}/>图例
        </label>
        {data?.roads.some(g=>g.planning_label) &&
          <span className="text-slate-500">底图略去标作「规划道路」的路段，该名称可能是占位值。</span>}
      </fieldset>}
      <div className="relative flex min-h-[180px] flex-1 items-center justify-center overflow-hidden rounded-xl border border-slate-200 bg-[#e0e7ee]">
        {scene && !terrain.blocked ? <canvas aria-label="分析图预览" ref={preview} onPointerMove={pick} onPointerDown={pick}
          onPointerLeave={()=>setInfo("")}
          className="max-h-full max-w-full cursor-crosshair shadow-sm" style={{aspectRatio:size.width+"/"+size.height}}/>
          : <span>{issue?"等待调整":terrain.blocked?"正在计算晕渲…":"正在读取本工程的测量数据…"}</span>}
        {info && <output className="absolute left-2 top-2 rounded-lg bg-white px-3 py-2 shadow-sm">{info}</output>}
      </div>
      {issue && <div role="alert" className="rounded-lg bg-amber-50 p-2 font-medium text-amber-900">{issue}</div>}
      {data && <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 leading-5">
        <strong>{theme?metrics[metric].join(" · "):"项目底图"}</strong>
        {theme && scene && <span>图内有效 {scene.valid} · 缺测 {scene.missing}{scene.unlocated?" · 无坐标 "+scene.unlocated:""}</span>}
        {theme && !isPoint(metric) && syntax?.total_segments ? <span>
          {scope} · 缓冲 {syntax.buffer_m??0} m{syntax.include_osm_context?" · 含 OSM":""}
          {syntax.include_footpaths?" · 含步道":""}
          {metric==="int_r400"||metric==="int_r800"?" · 路网距离为估算值":""}
        </span> : null}
        <span role="status">{file&&!shade?"晕渲已隐藏":terrain.label}</span>
        <span>{context.blocked&&!context.issue?"正在读取工程底图…":
          (Object.keys(baseLabels) as (keyof BaseFlags)[]).filter(k=>show[k]).map(k=>
            (scene?.[k].length?"":"无")+baseLabels[k]).join(" · ")||"底图已关闭"}</span>
        {scene?.hasUnverified && <span>含现状未核实路段</span>}
        <span>{extent==="view"?"按当前相机居中取景，改比例会裁切":"红线完整入图，不裁剪数据"} · {legend?theme?"按全部有效值相对分级":"含底图图例":relief?"无图例 · 保留高程来源":"纯图输出"}</span>
        <span role="status" className="text-blue-800">{notice}</span>
      </div>}
    </section>
  );
}
