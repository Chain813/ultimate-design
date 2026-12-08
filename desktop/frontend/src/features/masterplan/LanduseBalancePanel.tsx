import { AlertTriangle, Save, ShieldCheck, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import type { useMasterplanStudio } from "./useMasterplanStudio";

type Props = Pick<
  ReturnType<typeof useMasterplanStudio>,
  | "commercialPct"
  | "greenPct"
  | "handleStreamStage08Structure"
  | "handleSyncLanduseSandbox"
  | "heritageMixPct"
  | "landuseChartRef"
  | "normalizedLanduse"
  | "publicServicePct"
  | "residentialPct"
  | "sandboxFar"
  | "sandboxFeedback"
  | "sandboxSyncing"
  | "setCommercialPct"
  | "setGreenPct"
  | "setHeritageMixPct"
  | "setPublicServicePct"
  | "setResidentialPct"
  | "setSandboxFar"
  | "structureStreaming"
>;

export function LanduseBalancePanel({
  commercialPct,
  greenPct,
  handleStreamStage08Structure,
  handleSyncLanduseSandbox,
  heritageMixPct,
  landuseChartRef,
  normalizedLanduse,
  publicServicePct,
  residentialPct,
  sandboxFar,
  sandboxFeedback,
  sandboxSyncing,
  setCommercialPct,
  setGreenPct,
  setHeritageMixPct,
  setPublicServicePct,
  setResidentialPct,
  setSandboxFar,
  structureStreaming,
}: Props) {
  // Cartographic land-use legend colors match the ECharts donut & map layers
  const landuseRows = [
    {
      code: "B",
      label: "商业服务业",
      pct: normalizedLanduse.comm,
      raw: commercialPct,
      min: 5,
      max: 60,
      onChange: setCommercialPct,
      swatch: "#f59e0b",
      gfa: `${normalizedLanduse.commGfa.toLocaleString()} ㎡`,
      note: `约 ${normalizedLanduse.estimatedJobs.toLocaleString()} 个岗位`,
    },
    {
      code: "R",
      label: "居住与社区",
      pct: normalizedLanduse.resi,
      raw: residentialPct,
      min: 10,
      max: 65,
      onChange: setResidentialPct,
      swatch: "#0071e3",
      gfa: `${normalizedLanduse.resiGfa.toLocaleString()} ㎡`,
      note: `容纳约 ${normalizedLanduse.estimatedResidents.toLocaleString()} 人`,
    },
    {
      code: "G",
      label: "绿地与开敞",
      pct: normalizedLanduse.grn,
      raw: greenPct,
      min: 10,
      max: 50,
      onChange: setGreenPct,
      swatch: "#248a3d",
      gfa: `${normalizedLanduse.greenAreaM2.toLocaleString()} ㎡`,
      note: "开敞生态不计容",
    },
    {
      code: "A",
      label: "公共服务",
      pct: normalizedLanduse.pub,
      raw: publicServicePct,
      min: 5,
      max: 35,
      onChange: setPublicServicePct,
      swatch: "#5856d6",
      gfa: `${normalizedLanduse.pubGfa.toLocaleString()} ㎡`,
      note: "含养老与文化公服",
    },
    {
      code: "M",
      label: "文保与留白",
      pct: normalizedLanduse.her,
      raw: heritageMixPct,
      min: 2,
      max: 30,
      onChange: setHeritageMixPct,
      swatch: "#af52de",
      gfa: `${normalizedLanduse.herGfa.toLocaleString()} ㎡`,
      note: "历史院落弹性留白",
    },
  ];

  const eqColor =
    normalizedLanduse.equilibriumTone === "emerald"
      ? "bg-[var(--status-ok-tint)] text-[var(--status-ok)]"
      : normalizedLanduse.equilibriumTone === "amber"
        ? "bg-[var(--status-warn-tint)] text-[var(--status-warn)]"
        : "bg-[var(--status-err-tint)] text-[var(--status-err)]";

  return (
    <div className="px-3.5 pb-4">
      <InspectorSection title="总图平衡与空间结构">
        <div className="space-y-2.5">
          <div className="grid grid-cols-2 gap-2">
            <AppleButton
              variant="prominent"
              className="w-full"
              loading={sandboxSyncing}
              onClick={handleSyncLanduseSandbox}
            >
              <Save size={13} />
              <span>同步用地平衡</span>
            </AppleButton>
            <AppleButton
              variant="tinted"
              className="w-full"
              loading={structureStreaming}
              onClick={handleStreamStage08Structure}
            >
              <Sparkles size={13} />
              <span>生成空间结构</span>
            </AppleButton>
          </div>

          {sandboxFeedback && (
            <div
              role="status"
              className="rounded-[10px] bg-[var(--status-ok-tint)] px-3 py-2 text-[12px] font-medium text-[var(--status-ok)]"
            >
              {sandboxFeedback}
            </div>
          )}

          <div
            className={`flex items-center gap-1.5 rounded-[10px] px-3 py-2 text-[12px] font-medium ${eqColor}`}
          >
            {normalizedLanduse.equilibriumTone === "emerald" ? (
              <ShieldCheck size={14} className="shrink-0" />
            ) : (
              <AlertTriangle size={14} className="shrink-0" />
            )}
            <span className="truncate">{normalizedLanduse.equilibriumText}</span>
          </div>

          <dl className="grid grid-cols-2 gap-2 ud-tabular">
            <div className="apple-stat-tile">
              <dt className="text-[10.5px] text-[var(--label-secondary)]">计容总建面</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {(normalizedLanduse.totalGfaM2 / 10000).toFixed(2)} 万㎡
              </dd>
              <div className="text-[10.5px] text-[var(--label-tertiary)]">
                {normalizedLanduse.gfaDeltaWan >= 0 ? "+" : ""}
                {normalizedLanduse.gfaDeltaWan.toFixed(2)} 万㎡
              </div>
            </div>
            <div className="apple-stat-tile">
              <dt className="text-[10.5px] text-[var(--label-secondary)]">绿地率</dt>
              <dd
                className={`mt-0.5 text-[15px] font-semibold ${
                  normalizedLanduse.greenCompliant
                    ? "text-[var(--label-primary)]"
                    : "text-[var(--status-err)]"
                }`}
              >
                {normalizedLanduse.grn}%
              </dd>
              <div className="text-[10.5px] text-[var(--label-tertiary)]">
                {normalizedLanduse.greenCompliant ? "满足 ≥20% 标准" : "低于 20% 预警"}
              </div>
            </div>
          </dl>
        </div>
      </InspectorSection>

      <InspectorSection title="用地比例与目标容积率">
        <div className="space-y-3 ud-tabular">
          {/* Proportional stacked bar */}
          <div className="flex h-2 w-full gap-0.5 overflow-hidden rounded-full bg-[var(--surface-secondary)] p-0.5">
            {landuseRows.map((row) => (
              <div
                key={row.code}
                title={`${row.label} ${row.pct}%`}
                className="h-full rounded-full transition-[width] duration-200"
                style={{ width: `${row.pct}%`, backgroundColor: row.swatch }}
              />
            ))}
          </div>

          <div className="space-y-2.5">
            {landuseRows.map((row) => (
              <div key={row.code} className="space-y-1">
                <div className="flex items-center justify-between text-[12px]">
                  <span className="flex items-center gap-1.5 font-medium text-[var(--label-primary)]">
                    <span
                      className="size-2 shrink-0 rounded-full"
                      style={{ backgroundColor: row.swatch }}
                    />
                    <span>{row.label}</span>
                  </span>
                  <span className="font-semibold text-[var(--label-primary)]">
                    {row.pct.toFixed(1)}%
                  </span>
                </div>
                <input
                  type="range"
                  aria-label={row.label}
                  min={row.min}
                  max={row.max}
                  value={row.raw}
                  onChange={(e) => row.onChange(Number(e.target.value))}
                  className="h-1.5 w-full cursor-pointer accent-[var(--accent)]"
                />
              </div>
            ))}
          </div>

          <div className="space-y-1 border-t border-[var(--sep-hairline)] pt-2.5">
            <div className="flex items-baseline justify-between text-[12px]">
              <span className="font-semibold text-[var(--label-primary)]">目标综合容积率</span>
              <span className="font-semibold text-[var(--accent)]">
                {sandboxFar.toFixed(2)}{" "}
                <span className="text-[11px] font-normal text-[var(--label-tertiary)]">
                  (现状 {normalizedLanduse.baselineFar.toFixed(2)})
                </span>
              </span>
            </div>
            <input
              type="range"
              aria-label="目标综合容积率"
              min={1.0}
              max={3.5}
              step={0.05}
              value={sandboxFar}
              onChange={(e) => setSandboxFar(Number(e.target.value))}
              className="h-1.5 w-full cursor-pointer accent-[var(--accent)]"
            />
          </div>

          <div className="apple-inset-group p-2">
            <div ref={landuseChartRef} className="h-[200px] w-full" />
          </div>
        </div>
      </InspectorSection>

      <InspectorSection
        title="容量核算明细"
        action={
          <span className="ud-tabular text-[11px] text-[var(--label-secondary)]">
            用地 {(normalizedLanduse.siteAreaM2 / 10000).toFixed(2)} ha
          </span>
        }
      >
        <ul className="divide-y divide-[var(--sep-hairline)] rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] ud-tabular">
          {landuseRows.map((row) => (
            <li
              key={row.code}
              className="flex items-start justify-between gap-2 px-3 py-2 text-[12px]"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 font-medium text-[var(--label-primary)]">
                  <span
                    className="size-2 shrink-0 rounded-full"
                    style={{ backgroundColor: row.swatch }}
                  />
                  <span>
                    {row.label} ({row.code})
                  </span>
                </div>
                <div className="mt-0.5 pl-3.5 text-[11px] text-[var(--label-secondary)]">
                  {row.note}
                </div>
              </div>
              <div className="shrink-0 text-right">
                <div className="font-semibold text-[var(--label-primary)]">{row.gfa}</div>
                <div className="text-[10.5px] text-[var(--label-tertiary)]">
                  占 {row.pct}%
                </div>
              </div>
            </li>
          ))}
        </ul>
      </InspectorSection>
    </div>
  );
}
