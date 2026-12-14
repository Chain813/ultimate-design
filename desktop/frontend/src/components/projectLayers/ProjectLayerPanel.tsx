import { useState } from "react";
import { ChevronDown, ChevronUp, RotateCcw } from "lucide-react";
import type { LayerKey } from "../SpatialMap3D";
import { isOverlay, type useProjectLayers } from "./useProjectLayers";

type Model = ReturnType<typeof useProjectLayers>;
type Props = { model: Model; labels: readonly { key: LayerKey; label: string; color: string }[] };
const button = "rounded-md border border-black/10 bg-white px-2 py-1 font-medium hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-[#0071e3] disabled:opacity-40";
const icon = "rounded p-1 hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-[#0071e3] disabled:opacity-25";

function sourceText(source: NonNullable<Model["sources"]>[LayerKey] | undefined) {
  if (source?.status === "empty") return "空表";
  if (source?.status === "missing") return "无主表";
  if (source?.status === "loaded")
    return source.record_count !== null && Number.isSafeInteger(source.record_count) && source.record_count > 0
      ? source.record_count.toLocaleString("zh-CN") + " 条" : "已载入";
  return "未知";
}

export function ProjectLayerPanel({ model, labels }: Props) {
  const { projectId, revision, layers, sources, phase, editable, dirty, patch } = model;
  // Partial hex input is a form value, not a paint instruction. Never persist an incomplete color.
  const [partial, setPartial] = useState<Record<string, string>>({});
  const [advanced, setAdvanced] = useState("");
  const prefix = projectId + ":" + revision + ":";
  const invalid = Object.keys(partial).some((key) => key.startsWith(prefix));
  const busy = phase === "loading" || phase === "saving";
  const status = phase === "loading" ? "读取中" : phase === "saving" ? "保存中"
    : phase === "error" ? "待重载" : dirty || invalid ? "预览未保存" : revision === 0 ? "工作室预设" : "已保存";

  function clear(id?: LayerKey) {
    setPartial((old) => Object.fromEntries(Object.entries(old).filter(([key]) =>
      id ? key !== prefix + id : !key.startsWith(prefix))));
  }
  function colorInput(id: LayerKey, value: string) {
    if (value && !/^#[0-9a-f]{6}$/i.test(value)) {
      setPartial((old) => ({ ...old, [prefix + id]: value }));
      return;
    }
    clear(id);
    patch(id, { color: value || null });
  }

  return <section aria-label="工程图层" className="space-y-1.5 text-[11px] text-[#1d1d1f]">
    <div className="flex items-center gap-2">
      <span className="min-w-0 flex-1 truncate font-medium" title={projectId}>工程 · {projectId}</span>
      {revision !== null && <span className="text-[#515154]">版本 {revision}</span>}
      <span role="status" className="font-semibold text-[#275887]">{status}</span>
    </div>
    {model.error && <p role="alert" className="text-[#983914]">{model.error}</p>}
    {invalid && <p role="alert" className="text-[#983914]">请输入 #RRGGBB，或清空颜色以跟随主题。</p>}
    {layers.length > 0 && <>
      <div className="rounded-lg border border-black/10 bg-white/65">
        {[true, false].map((overlay) => {
          const group = layers.filter((row) => isOverlay(row.id) === overlay);
          return <fieldset key={String(overlay)} disabled={!editable} className="min-w-0">
            <legend className="w-full bg-black/[0.045] px-2 py-1 font-semibold">
              {overlay ? "交互叠加层" : "地图底层"} · 上方优先
            </legend>
            {group.map((row, index) => {
              const { id } = row;
              const info = labels.find((item) => item.key === id);
              const name = info?.label ?? id;
              const pending = partial[prefix + id];
              const key = projectId + ":" + id;
              const open = advanced === key;
              return <div key={id} className="space-y-0.5 border-t border-black/[0.07] px-2 py-1">
                <div className="flex flex-wrap items-center gap-1">
                  <label className="flex min-w-[4rem] flex-1 items-center gap-1.5 font-semibold">
                    <input type="checkbox" aria-label={name + "可见"} checked={row.visible}
                      onChange={(e) => patch(id, { visible: e.currentTarget.checked })}/>
                    <span className="truncate">{name}</span>
                  </label>
                  <span className="text-[#515154]" title={sources?.[id]?.source_key}>{sourceText(sources?.[id])}</span>
                  <button type="button" className={icon + " inline-flex items-center gap-1"} aria-expanded={open}
                    aria-label={name + "样式"} title="颜色和不透明度"
                    onClick={() => setAdvanced(open ? "" : key)}>
                    <span className="size-2.5 rounded-full border border-black/15" style={{backgroundColor:row.color ?? info?.color}}/>
                    {pending !== undefined ? "修正色值" : open ? "收起" : "样式"}
                  </button>
                  <button type="button" className={icon} disabled={index === 0} aria-label={"上移" + name}
                    onClick={() => model.move(id, -1)}><ChevronUp size={14}/></button>
                  <button type="button" className={icon} disabled={index === group.length - 1} aria-label={"下移" + name}
                    onClick={() => model.move(id, 1)}><ChevronDown size={14}/></button>
                </div>
                <div hidden={!open} className={open ? "flex flex-wrap items-center gap-1.5" : "hidden"}>
                  <input type="color" className="h-5 w-6 shrink-0 cursor-pointer" aria-label={name + "选色"}
                    title={row.color ?? "当前跟随主题；点击自定义颜色"} value={row.color ?? info?.color}
                    onChange={(e) => colorInput(id, e.currentTarget.value)}/>
                  <input type="text" className="w-[4.5rem] rounded border border-black/15 bg-white px-1 py-0.5 font-mono"
                    aria-label={name + "色值"} placeholder="跟随主题" aria-invalid={pending !== undefined}
                    value={pending ?? row.color ?? ""} maxLength={7} spellCheck={false}
                    onChange={(e) => colorInput(id, e.currentTarget.value)}/>
                  <input type="range" className="min-w-12 flex-1" min={0} max={100} step={1}
                    aria-label={name + "不透明度"} value={Math.round(row.opacity * 100)}
                    onChange={(e) => patch(id, { opacity: Number(e.currentTarget.value) / 100 })}/>
                  <span className="w-8 text-right tabular-nums">{Math.round(row.opacity * 100)}%</span>
                  <button type="button" className={icon} title="还原主题色和不透明度" aria-label={"还原" + name + "样式"}
                    onClick={() => { clear(id); patch(id, { color: null, opacity: 1 }); }}><RotateCcw size={13}/></button>
                </div>
              </div>;
            })}
          </fieldset>;
        })}
      </div>
      <p className="leading-4 text-[#515154]">仅地图显示，同组内排序。交互叠加层在地图底层上方，保留选中与限高提示。条数仅统计工程主表。</p>
    </>}
    <div data-layer-actions className="sticky bottom-0 flex flex-wrap items-center justify-end gap-1 rounded-md bg-white/95 py-1">
      <button type="button" className={button} disabled={!editable}
        title="预览默认顺序、显隐、主题色与不透明度；保存后生效" onClick={() => { clear(); model.reset(); }}>恢复默认</button>
      <button type="button" className={button} disabled={busy}
        onClick={() => { clear(); void model.reload(); }}>{dirty || invalid ? "放弃更改并重载" : "重载"}</button>
      <button type="button" className="rounded-md bg-[#0064c8] px-2.5 py-1 font-medium text-white hover:bg-[#004e9c] disabled:opacity-45"
        disabled={!model.canSave || invalid} onClick={() => void model.save()}>保存到工程</button>
    </div>
  </section>;
}
