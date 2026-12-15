import { Crop, KeyRound, Loader2, RefreshCw } from "lucide-react";
import {
  AppleButton,
  InspectorSection,
  SegmentedControl,
  StatusDot,
} from "../../components/ui";
import type { useVisualStudio } from "./useVisualStudio";

type Props = ReturnType<typeof useVisualStudio>;

export function AigcInspectorPanel({
  activeBaseScopeLabel,
  availableBasePlots,
  baseScopeMode,
  customBbox,
  depthPreviewBldgCount,
  depthPreviewVisibleCount,
  depthPreviewIntersectingCount,
  depthPreviewCentroidInsideCount,
  depthPreviewError,
  handleSelectAllScope,
  handleSelectPlotScope,
  selectedBasePlotId,
  setPlanPickerOpen,
  setViewPreset,
  viewPreset,
  aigcNegativePrompt,
  controlMode,
  controlNetWeight,
  denoisingStrength,
  depthPreviewLoading,
  depthPreviewUrl,
  estimatedUnitCostLabel,
  generationMode,
  handleGenerateDepthPreview,
  navigableGallery,
  promptRevision,
  providerStatus,
  renderSeed,
  sampleSteps,
  setAigcNegativePrompt,
  setControlMode,
  setControlNetWeight,
  setDenoisingStrength,
  setDepthPreviewUrl,
  setLightboxItem,
  setRenderSeed,
  setSampleSteps,
  setSettingsOpen,
  setStrictReference,
  setStylePreset,
  strictReference,
  stylePreset,
  stylePresets,
  targetPlot,
}: Props) {
  const isCloudLive =
    providerStatus.effectiveProvider === "gemini" ||
    providerStatus.effectiveProvider === "sd_webui";

  const scopeValue =
    baseScopeMode === "all" ? "__all__" : baseScopeMode === "bbox" && customBbox ? "__bbox__" : selectedBasePlotId;

  return (
    <div className="px-3.5 pb-4">
      {/* 1. API Connection Status */}
      <InspectorSection
        title="生图接口"
        action={
          <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[var(--label-secondary)]">
            <StatusDot tone={isCloudLive ? "ok" : "busy"} />
            <span>{isCloudLive ? "已连接" : "未连接"}</span>
          </span>
        }
      >
        <p className="text-[12px] leading-[1.55] text-[var(--label-secondary)]">
          {providerStatus.effectiveLabel}
        </p>

        {!isCloudLive && (
          <div className="apple-inset-group space-y-1 p-2.5 text-[11.5px] leading-[1.55] text-[var(--label-secondary)]">
            <div className="font-medium text-[var(--label-primary)]">首次接入步骤</div>
            <div>1. 点击下方打开「生图 API 设置」。</div>
            <div>2. 一键登录 UrbanDraw 云端账号，或配置个人 Gemini 密钥 / 本地 SD WebUI。</div>
          </div>
        )}

        <div className="flex min-w-0 items-center justify-between gap-2">
          <span className="min-w-0 truncate text-[11px] text-[var(--label-tertiary)] ud-tabular">
            {estimatedUnitCostLabel}
          </span>
          <AppleButton
            variant="tinted"
            size="sm"
            className="shrink-0"
            onClick={() => setSettingsOpen(true)}
          >
            <KeyRound className="h-3.5 w-3.5" />
            <span>{providerStatus.geminiConfigured ? "管理密钥" : "配置密钥"}</span>
          </AppleButton>
        </div>
      </InspectorSection>

      {/* 2. GIS Base White-Model Preview & Lock */}
      <InspectorSection
        title="地块白模底图"
        action={
          <AppleButton
            variant="plain"
            size="sm"
            onClick={() => void handleGenerateDepthPreview()}
            disabled={depthPreviewLoading}
          >
            {depthPreviewLoading ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <RefreshCw className="h-3 w-3" />
            )}
            <span>刷新</span>
          </AppleButton>
        }
      >
        <button
          type="button"
          aria-label="放大查看并选择白模范围"
          onClick={() => setPlanPickerOpen(true)}
          className={`group relative flex aspect-[4/3] w-full cursor-zoom-in items-center justify-center overflow-hidden rounded-[10px] border border-[var(--sep-hairline)] ${
            controlMode === "canny" ? "bg-[#141820]" : "bg-[#ECEFF4]"
          }`}
        >
          {depthPreviewUrl ? (
            <img
              src={depthPreviewUrl}
              alt="地块白模底图"
              onError={() => setDepthPreviewUrl("")}
              className="size-full object-contain"
            />
          ) : (
            <div className="px-4 text-center text-[11.5px] leading-[1.55] text-[var(--label-secondary)]">
              {depthPreviewLoading ? "正在生成建筑白模…" : depthPreviewError || `暂无「${activeBaseScopeLabel}」白模`}
            </div>
          )}
          {(depthPreviewVisibleCount ?? depthPreviewBldgCount) !== null && (
            <span className="absolute left-2 top-2 rounded-full bg-white/90 px-2 py-0.5 text-[10.5px] font-medium text-[var(--label-primary)] ud-tabular shadow-xs">
              {depthPreviewCentroidInsideCount !== null && depthPreviewIntersectingCount !== null
                ? `选区 ${depthPreviewCentroidInsideCount}/${depthPreviewIntersectingCount} · 视口可见 ${depthPreviewVisibleCount ?? depthPreviewBldgCount} 栋`
                : `视口可见 ${depthPreviewVisibleCount ?? depthPreviewBldgCount} 栋`}
            </span>
          )}
          <span className="absolute bottom-2 right-2 rounded-full bg-black/60 px-2 py-0.5 text-[10.5px] font-medium text-white opacity-0 transition-opacity group-hover:opacity-100">
            点击放大 / 选区
          </span>
        </button>

        <SegmentedControl
          fullWidth
          size="sm"
          ariaLabel="白模类型"
          value={controlMode}
          onChange={setControlMode}
          options={[
            { value: "white_model", label: "三维白模" },
            { value: "plan_white", label: "平面白模" },
            { value: "canny", label: "边界线稿" },
          ]}
        />

        {controlMode !== "plan_white" && (
          <SegmentedControl
            fullWidth
            size="sm"
            ariaLabel="鸟瞰方位"
            value={viewPreset}
            onChange={setViewPreset}
            options={[
              { value: "birdseye_sw", label: "西南" },
              { value: "birdseye_se", label: "东南" },
              { value: "birdseye_nw", label: "西北" },
              { value: "overview_south", label: "正南" },
            ]}
          />
        )}

        <div className="flex min-w-0 items-center gap-2">
          <select
            aria-label="白模范围"
            className="apple-field h-8 min-w-0 flex-1 py-0 text-[12px]"
            value={scopeValue}
            onChange={(e) => {
              const v = e.target.value;
              if (v === "__all__") handleSelectAllScope();
              else if (v === "__bbox__") setPlanPickerOpen(true);
              else {
                const p = availableBasePlots.find((x) => x.plotId === v);
                if (p) handleSelectPlotScope(p.plotId, p.name);
              }
            }}
          >
            <option value="__all__">全部研究范围</option>
            {availableBasePlots.map((p) => (
              <option key={p.plotId} value={p.plotId}>
                {p.name}（{p.bldgCount} 栋）
              </option>
            ))}
            {baseScopeMode === "bbox" && customBbox && <option value="__bbox__">自定义框选范围</option>}
          </select>
          <AppleButton variant="tinted" size="sm" className="shrink-0" onClick={() => setPlanPickerOpen(true)}>
            <Crop className="h-3.5 w-3.5" />
            <span>平面选区</span>
          </AppleButton>
        </div>

        {generationMode !== "text_only" && (
          <label className="flex cursor-pointer select-none items-center gap-2 text-[12px] text-[var(--label-primary)]">
            <input
              type="checkbox"
              checked={strictReference}
              onChange={(e) => setStrictReference(e.target.checked)}
              className="size-3.5 accent-[var(--accent)]"
            />
            <span>保持底图构图与透视关系</span>
          </label>
        )}
      </InspectorSection>

      {/* 3. Style Preset & Optional Local SD Parameters */}
      <InspectorSection title="润色与采样">
        {stylePresets.length > 0 ? (
          <label className="block space-y-1.5 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>润色参考风格</span>
            <select
              className="apple-field h-8 w-full py-0 text-[12px]"
              value={stylePreset}
              onChange={(event) => {
                promptRevision.current += 1;
                setStylePreset(event.target.value);
              }}
            >
              <option value="">跟随自定义描述</option>
              {stylePresets.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <p className="text-[12px] text-[var(--label-secondary)]">
            在输入框点击「润色」可自动补全建筑材质与光影描述。
          </p>
        )}

        {providerStatus.effectiveProvider === "sd_webui" && (
          <details className="pt-1 text-[11.5px] text-[var(--label-secondary)]">
            <summary className="cursor-pointer select-none font-medium text-[var(--label-primary)]">
              本地 SD 采样参数
            </summary>
            <div className="apple-inset-group mt-2 space-y-2.5 p-2.5 ud-tabular">
              <input
                type="text"
                value={aigcNegativePrompt}
                onChange={(e) => setAigcNegativePrompt(e.target.value)}
                placeholder="排除词，例如 blurry, watermark"
                className="apple-field w-full py-1 text-[11.5px]"
              />
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <span className="text-[10.5px]">
                    重绘幅度 {denoisingStrength.toFixed(2)}
                  </span>
                  <input
                    type="range"
                    min={0.25}
                    max={0.85}
                    step={0.01}
                    value={denoisingStrength}
                    onChange={(e) => setDenoisingStrength(Number(e.target.value))}
                    className="w-full accent-[var(--accent)]"
                  />
                </div>
                <div>
                  <span className="text-[10.5px]">
                    骨架权重 {controlNetWeight.toFixed(2)}
                  </span>
                  <input
                    type="range"
                    min={0.5}
                    max={1.8}
                    step={0.05}
                    value={controlNetWeight}
                    onChange={(e) => setControlNetWeight(Number(e.target.value))}
                    className="w-full accent-[var(--accent)]"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="number"
                  min={15}
                  max={60}
                  value={sampleSteps}
                  onChange={(e) => setSampleSteps(Number(e.target.value) || 28)}
                  placeholder="步数"
                  className="apple-field py-1 text-[11.5px]"
                />
                <input
                  type="number"
                  value={renderSeed}
                  onChange={(e) => setRenderSeed(Number(e.target.value) || 20260701)}
                  placeholder="随机种子"
                  className="apple-field py-1 font-mono text-[11.5px]"
                />
              </div>
            </div>
          </details>
        )}
      </InspectorSection>

      {/* 4. Compact Thumbnail Gallery Index */}
      {navigableGallery.length > 0 && (
        <InspectorSection
          title="历史成图"
          action={
            <span className="text-[11px] text-[var(--label-tertiary)] ud-tabular">
              {navigableGallery.length} 张
            </span>
          }
        >
          <div className="grid grid-cols-2 gap-2">
            {navigableGallery.slice(0, 8).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setLightboxItem(item)}
                className="group relative aspect-video overflow-hidden rounded-[8px] border border-[var(--separator)] bg-[var(--surface-secondary)]"
              >
                <img
                  src={item.imageUrl}
                  alt={item.title}
                  className="size-full object-cover transition-transform duration-200 group-hover:scale-105"
                />
              </button>
            ))}
          </div>
        </InspectorSection>
      )}
    </div>
  );
}
