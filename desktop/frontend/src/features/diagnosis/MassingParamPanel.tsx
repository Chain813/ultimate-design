import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { MetricRow } from "../../components/ui/MetricRow";
import type { FusedPlot } from "../../types/api";

export function MassingParamPanel({ plot }: { plot: FusedPlot | null | undefined }) {
  if (!plot) {
    return (
      <div className="p-3">
        <ActionableBlockerCard
          severity="info"
          compact
          title="尚未选中规划地块"
          message="请在地图上单击地块调整体块参数，或先绘制研究红线 / 手绘规划地块。"
          actions={[
            { kind: "open_plot_drawer", label: "手绘规划地块", primary: true },
            { kind: "open_redline_drawer", label: "绘制红线" },
            { kind: "import_layer", label: "导入地块图层", params: { layer: "plots" } },
          ]}
        />
      </div>
    );
  }
  return <div className="px-3 pb-1">
    <MetricRow label="地块" value={plot.name ?? plot.plot_id} />
    <MetricRow label="当前容积率" value={Number(plot.far ?? 0).toFixed(2)} />
  </div>;
}
