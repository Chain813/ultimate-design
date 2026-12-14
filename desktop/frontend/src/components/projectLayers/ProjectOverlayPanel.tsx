import { useLayoutEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, LocateFixed, Plus } from "lucide-react";
import type { useProjectOverlays } from "./useProjectOverlays";

type Props = {
  model: ReturnType<typeof useProjectOverlays>;
  onLocate: (bounds: [number, number, number, number]) => void;
};
const icon = "rounded p-1 hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-[#0064c8] disabled:opacity-30";
const action = "rounded-md px-2.5 py-1.5 font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0064c8] disabled:opacity-45";
const kinds: Record<string, string> = {
  Point: "点", MultiPoint: "多点", LineString: "线", MultiLineString: "多线", Polygon: "面", MultiPolygon: "多面",
};

export function ProjectOverlayPanel({ model, onLocate }: Props) {
  const { projectId, revision, layers, phase, dirty, editable } = model;
  const picker = useRef<HTMLInputElement | null>(null);
  const requested = useRef<{ project: string; revision: number } | null>(null);
  const pending = useRef<symbol | null>(null);
  const [warning, setWarning] = useState("");
  const [advanced, setAdvanced] = useState("");
  const busy = phase === "loading" || phase === "saving";
  const full = layers.length >= 16;
  const mayUpload = model.canUpload && revision !== null && !dirty && !busy && !full;

  useLayoutEffect(() => {
    setWarning("");
    return () => { requested.current = null; pending.current = null; };
  }, [projectId]);

  function choose() {
    const input = picker.current;
    if (!mayUpload || pending.current || revision === null || !input) return;
    setWarning("");
    requested.current = { project: projectId, revision };
    input.value = "";
    input.click();
  }

  async function selected(input: HTMLInputElement) {
    // Only a matching explicit choice can create a layer. Never pass a path or use the survey importer.
    const target = requested.current;
    requested.current = null;
    const file = input.files?.[0];
    if (!file || !target || pending.current) return;
    if (target.project !== projectId || target.revision !== revision || !mayUpload) {
      setWarning("工程或图层版本已变化，请重新选择。");
      return;
    }
    if (input.files?.length !== 1 || !/^[^.].*\.(geojson|json|zip)$/i.test(file.name)) {
      setWarning("每次请选择一个 GeoJSON 文件或单图层 Shapefile ZIP。");
      return;
    }
    if (!file.size || file.size > 4 * 1024 * 1024) {
      setWarning("文件为空或超过 4 MiB。");
      return;
    }
    const task = Symbol();
    pending.current = task;
    try {
      await model.upload(file);
    } catch {
      if (pending.current === task) setWarning("未确认写入，请重载核对后再操作。");
    } finally {
      if (pending.current === task) pending.current = null;
    }
  }

  return <section aria-label="独立文件叠加" className="space-y-2 text-[11px] text-[#1d1d1f]"
    onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); }}
    onDrop={(e) => {
      e.preventDefault(); e.stopPropagation();
      setWarning("请点「添加叠加文件」选择文件，此处不会导入业务图层。");
    }}>
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="min-w-0 flex-1 truncate font-semibold" title={projectId}>工程 · {projectId}</span>
      {revision !== null && <span className="tabular-nums text-[#515154]">{layers.length}/16 层 · 版本 {revision}</span>}
      <button type="button" onClick={choose} disabled={!mayUpload}
        className={action + " inline-flex items-center gap-1 bg-[#0064c8] text-white hover:bg-[#004e9c]"}>
        <Plus size={13} aria-hidden="true"/>添加叠加文件
      </button>
      <input ref={picker} type="file" hidden aria-label="选择叠加图层文件" accept=".geojson,.json,.zip"
        onChange={(e) => void selected(e.currentTarget)}/>
    </div>
    <p className="leading-4 text-[#515154]">仅作展示，添加即保存，不替换研究红线或参与分析。支持二维 GeoJSON（WGS84）或单图层 Shapefile ZIP。每个文件最多 4 MiB、5,000 个要素、10 万个点。</p>
    <details className="text-[#515154]">
      <summary className="cursor-pointer">Shapefile ZIP 要求</summary>
      ZIP 根目录仅放同名 SHP、SHX、DBF、PRJ；非 ASCII 属性另附 CPG（UTF-8 或 GBK / GB18030）。
      仅识别标准 WGS84（4326）和 Web Mercator（3857），后者转为经纬度。每条线或面不超过 256 个部分。
    </details>
    <p role="status" className="font-medium text-[#275887]">
      {phase === "loading" ? "读取中…" : phase === "saving" ? "写入中…" : phase === "error" ? "请重载后核对图层"
        : dirty ? "样式预览未保存，请先保存或重载再添加。" : full ? "已达 16 层上限。" : layers.length ? "已保存 · 上方图层优先显示" : "本工程尚无独立叠加图层。"}
    </p>
    {(warning || model.error) && <p role="alert" className="break-words text-[#983914]">{warning || model.error}</p>}
    {layers.length > 0 && <div className="divide-y divide-black/10 rounded-lg border border-black/10 bg-white/65">
      {layers.map((row, index) => <fieldset disabled={!editable} key={row.id} className="min-w-0 space-y-1 px-2 py-1.5">
        <div className="flex flex-wrap items-center gap-1">
          <label className="flex min-w-[4rem] flex-1 items-center gap-1.5 font-semibold">
            <input type="checkbox" checked={row.visible} aria-label={row.name + "可见"}
              onChange={(e) => model.patch(row.id, { visible: e.currentTarget.checked })}/>
            <span className="truncate" title={row.name}>{row.name}</span>
          </label>
          <button type="button" className={icon + " inline-flex items-center gap-1"} aria-expanded={advanced === row.id}
            aria-label={row.name + "样式"} title="颜色和不透明度"
            onClick={() => setAdvanced(advanced === row.id ? "" : row.id)}>
            <span className="size-2.5 rounded-full border border-black/15" style={{backgroundColor:row.color}}/>
            {advanced === row.id ? "收起" : "样式"}
          </button>
          <button type="button" className={icon} title="定位到此图层" aria-label={"定位" + row.name}
            onClick={() => onLocate(row.bbox)}><LocateFixed size={14}/></button>
          <button type="button" className={icon} disabled={index === 0} aria-label={"上移" + row.name}
            onClick={() => model.move(row.id, -1)}><ChevronUp size={14}/></button>
          <button type="button" className={icon} disabled={index === layers.length - 1} aria-label={"下移" + row.name}
            onClick={() => model.move(row.id, 1)}><ChevronDown size={14}/></button>
        </div>
        <p className="text-[#515154]">{row.feature_count.toLocaleString("zh-CN")} 个要素 · {row.geometry_types.map((kind) => kinds[kind] ?? kind).join("、")}</p>
        <div hidden={advanced !== row.id} className={advanced === row.id ? "flex flex-wrap items-center gap-1.5" : "hidden"}>
          <input type="color" aria-label={row.name + "颜色"} value={row.color} className="h-5 w-6 shrink-0 cursor-pointer"
            onChange={(e) => model.patch(row.id, { color: e.currentTarget.value })}/>
          <code>{row.color}</code>
          <input type="range" min={0} max={100} step={1} value={Math.round(row.opacity * 100)} className="min-w-12 flex-1"
            aria-label={row.name + "不透明度"} onChange={(e) => model.patch(row.id, { opacity: Number(e.currentTarget.value) / 100 })}/>
          <span className="w-8 text-right tabular-nums">{Math.round(row.opacity * 100)}%</span>
        </div>
      </fieldset>)}
    </div>}
    <div data-layer-actions className="sticky bottom-0 flex flex-wrap items-center justify-end gap-1.5 rounded-md bg-white/95 py-1">
      <button type="button" className={action + " border border-black/10 bg-white hover:bg-black/5"} disabled={busy}
        onClick={() => { setWarning(""); void model.reload(); }}>{dirty ? "放弃预览并重载" : "重载"}</button>
      <button type="button" className={action + " bg-[#0064c8] text-white hover:bg-[#004e9c]"} disabled={!model.canSave}
        onClick={() => { setWarning(""); void model.save(); }}>保存样式</button>
    </div>
  </section>;
}
