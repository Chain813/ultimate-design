import { MapPin, Target } from "lucide-react";
import { useStudioStore } from "../store/useStudioStore";
import { useTargetPlot } from "./studioFeature";
import { bcrToPercent, percentPointValue } from "../utils/metrics";
import { AppleButton } from "../components/ui/AppleButton";

export function TargetPlotContext() {
  const targetPlot = useTargetPlot();
  const fusedPlots = useStudioStore((state) => state.fusedPlots);
  const navigateToStage = useStudioStore((state) => state.navigateToStage);
  const lockTargetPlot = useStudioStore((state) => state.lockTargetPlot);

  const metrics = [
    { label: "现状 FAR", value: (targetPlot.far ?? 1.92).toFixed(2), accent: false },
    { label: "密度 BCR", value: `${bcrToPercent(targetPlot.bcr, 0).toFixed(1)}%`, accent: false },
    { label: "绿视率", value: `${percentPointValue(targetPlot.gvi_mean, 0).toFixed(1)}%`, accent: false },
    { label: "路网整合", value: (targetPlot.syntax_int_mean ?? 1.48).toFixed(2), accent: false },
    { label: "MPI 指数", value: (targetPlot.mpi_score ?? 86.5).toFixed(1), accent: true },
  ];

  return (
    <section
      aria-label="当前靶向地块上下文"
      className="apple-surface-group flex flex-wrap items-center justify-between gap-3 px-4 py-3"
    >
      <div className="flex min-w-0 items-center gap-3">
        <div className="grid size-8 shrink-0 place-items-center rounded-[10px] bg-[var(--accent-tint)] text-[var(--accent)]">
          <Target size={16} strokeWidth={1.8} />
        </div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-[14.5px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
              {targetPlot.name}
            </h2>
            <span className="apple-badge-neutral ud-tabular font-mono text-[10.5px]">
              {targetPlot.plot_id || "CC-CORE-01"}
            </span>
          </div>
          <p className="mt-0.5 truncate text-[12px] text-[var(--label-secondary)]">
            {targetPlot.dominant_landuse || "历史风貌与商住混合更新单元"}
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2.5">
        <dl className="apple-inset-group flex flex-wrap items-center divide-x divide-[var(--sep-hairline)] px-1 py-1.5 ud-tabular">
          {metrics.map((m) => (
            <div key={m.label} className="px-2.5">
              <dt className="text-[10.5px] text-[var(--label-secondary)]">{m.label}</dt>
              <dd
                className={`text-[13px] font-semibold ${
                  m.accent ? "text-[var(--accent)]" : "text-[var(--label-primary)]"
                }`}
              >
                {m.value}
              </dd>
            </div>
          ))}
        </dl>

        {fusedPlots.length > 1 && (
          <select
            aria-label="切换靶向更新地块"
            value={targetPlot.plot_id}
            onChange={(e) => lockTargetPlot(e.target.value)}
            className="apple-field h-8 max-w-[200px] truncate px-2.5 text-[12px] font-medium ud-tabular"
            title="切换当前锚定的靶向更新地块"
          >
            {fusedPlots.map((p) => (
              <option key={p.plot_id} value={p.plot_id}>
                {p.name} (FAR {Number(p.far || 0).toFixed(2)})
              </option>
            ))}
          </select>
        )}

        <AppleButton
          variant="bordered"
          size="sm"
          onClick={() => navigateToStage("05")}
        >
          <MapPin size={13} className="text-[var(--accent)]" />
          <span>返回 3D 诊断</span>
        </AppleButton>
      </div>
    </section>
  );
}
