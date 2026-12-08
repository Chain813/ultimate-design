import { MetricRow } from "../../components/ui/MetricRow";
import type { FusedPlot } from "../../types/api";

export function MassingParamPanel({ plot }: { plot: FusedPlot | null | undefined }) {
  if (!plot) return <p className="p-3 text-sm text-[var(--label-secondary)]">从地图选择地块，或在地图工具栏绘制红线。</p>;
  return <div className="px-3 pb-1">
    <MetricRow label="地块" value={plot.name ?? plot.plot_id} />
    <MetricRow label="当前容积率" value={Number(plot.far ?? 0).toFixed(2)} />
  </div>;
}
