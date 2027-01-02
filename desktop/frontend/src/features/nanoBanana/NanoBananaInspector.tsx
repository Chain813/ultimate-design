import { Box, Crop, Globe, Layers, Loader2, Sparkles, Video } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { parsePositiveYuan, resolveImageThinkingEstimate } from "./thinkingPricing";
import type {
  ImageStudioMode,
  NanoBananaCatalog,
  NanoBananaEngineTab,
  NanoBananaImageModel,
  SiteControlMode,
  VideoStudioMode,
} from "./types";

const IMAGE_MODE_ITEMS: { id: ImageStudioMode; label: string; cap?: string }[] = [
  { id: "generate", label: "标准生图" },
  { id: "inpaint", label: "蒙版重绘", cap: "inpaint" },
  { id: "transparent", label: "透明素材", cap: "transparent" },
  { id: "segment", label: "主体抠图", cap: "segment" },
  { id: "upscale", label: "无损超分", cap: "upscale" },
  { id: "svg_layering", label: "矢量 SVG", cap: "svg_layering" },
  { id: "layer_decompose", label: "拆层导出", cap: "layer_decompose" },
];

const VIDEO_MODE_ITEMS: { id: VideoStudioMode; label: string }[] = [
  { id: "text_to_video", label: "文生视频" },
  { id: "image_to_video", label: "图生视频" },
  { id: "first_last_frame", label: "首尾帧过渡" },
  { id: "reference_to_video", label: "多图参考" },
  { id: "edit", label: "修改视频" },
  { id: "extend", label: "续写视频" },
];

const COMMON_RATIOS = ["16:9", "4:3", "3:2", "1:1", "3:4", "9:16", "21:9", "4:1"];

interface NanoBananaInspectorProps {
  engineTab: NanoBananaEngineTab;
  catalog: NanoBananaCatalog | null;
  selectedModel: string;
  onSelectModel: (id: string) => void;
  imageMode: ImageStudioMode;
  onSelectImageMode: (mode: ImageStudioMode) => void;
  imageSize: string;
  onSelectImageSize: (size: string) => void;
  aspectRatio: string;
  onSelectAspectRatio: (ratio: string) => void;
  background: "auto" | "opaque" | "transparent";
  onSelectBackground: (bg: "auto" | "opaque" | "transparent") => void;
  thinkingLevel: "minimal" | "medium" | "high";
  onSelectThinkingLevel: (level: "minimal" | "medium" | "high") => void;
  enableSearchGrounding: boolean;
  onToggleSearchGrounding: (v: boolean) => void;
  layerCount: number;
  onChangeLayerCount: (n: number) => void;
  siteViewPreset: string;
  onChangeSiteViewPreset: (v: string) => void;
  siteControlMode: SiteControlMode;
  onChangeSiteControlMode: (v: SiteControlMode) => void;
  capturingSite: boolean;
  onCaptureSiteBase: () => void;
  onOpenWhiteModelPicker: () => void;
  strictGisAnchor: boolean;
  onToggleStrictGisAnchor: (v: boolean) => void;
  hasGisAttachment: boolean;
  activeBaseScopeLabel?: string;
  // Video props
  videoMode: VideoStudioMode;
  onSelectVideoMode: (mode: VideoStudioMode) => void;
  videoResolution: "360p" | "720p" | "1080p" | "4k";
  onSelectVideoResolution: (res: "360p" | "720p" | "1080p" | "4k") => void;
  videoAspectRatio: "16:9" | "9:16";
  onSelectVideoAspectRatio: (ar: "16:9" | "9:16") => void;
  videoDuration: number;
  onChangeVideoDuration: (sec: number) => void;
}

function parseRelayYuan(raw: unknown): number | null {
  return parsePositiveYuan(raw);
}

function hasVerifiedRelayPrice(model: NanoBananaImageModel): boolean {
  if (model.available !== true) return false;
  const sizes = model.relay_allowed_sizes ?? [];
  return sizes.some((sz) => parseRelayYuan(model.relay_estimated_yuan?.[sz]) !== null);
}

function formatPriceLine(model: NanoBananaImageModel, isRelay: boolean): string {
  if (isRelay) {
    if (model.available !== true) return "费用核实中，暂不可用";
    const sizes = model.relay_allowed_sizes ?? [];
    const parts: string[] = [];
    for (const res of sizes) {
      const raw = model.relay_estimated_yuan?.[res];
      if (parseRelayYuan(raw) !== null) {
        parts.push(`${res} 约 ¥${raw}`);
      }
    }
    return parts.length > 0 ? parts.join(" · ") : "费用核实中，暂不可用";
  }
  return model.resolutions
    .map((res) => {
      const p = model.pricing?.[res];
      if (!p || !Number.isFinite(p.usd) || p.usd <= 0 ||
          !Number.isFinite(p.cny_ref) || p.cny_ref < 0.0001) return res + " 暂无基价";
      return res + " ¥" + p.cny_ref.toFixed(p.cny_ref < 0.01 ? 4 : 2);
    })
    .join(" · ");
}

export function NanoBananaInspector(props: NanoBananaInspectorProps) {
  const {
    engineTab,
    catalog,
    selectedModel,
    onSelectModel,
    imageMode,
    onSelectImageMode,
    imageSize,
    onSelectImageSize,
    aspectRatio,
    onSelectAspectRatio,
    background,
    onSelectBackground,
    thinkingLevel,
    onSelectThinkingLevel,
    enableSearchGrounding,
    onToggleSearchGrounding,
    layerCount,
    onChangeLayerCount,
    siteViewPreset,
    onChangeSiteViewPreset,
    siteControlMode,
    onChangeSiteControlMode,
    capturingSite,
    onCaptureSiteBase,
    onOpenWhiteModelPicker,
    strictGisAnchor,
    onToggleStrictGisAnchor,
    hasGisAttachment,
    activeBaseScopeLabel,
    videoMode,
    onSelectVideoMode,
    videoResolution,
    onSelectVideoResolution,
    videoAspectRatio,
    onSelectVideoAspectRatio,
    videoDuration,
    onChangeVideoDuration,
  } = props;

  if (!catalog) {
    return (
      <div className="p-3 text-xs text-[var(--label-secondary)]">正在加载模型目录…</div>
    );
  }

  const activeModel =
    catalog.image_models.find((m) => m.id === selectedModel) ?? catalog.image_models[0];
  const activeCaps = new Set(activeModel?.capabilities ?? ["generate"]);
  const isRelay = Boolean(catalog.is_relay);
  const fx = catalog.usd_to_cny_ref || 7.25;

  if (engineTab === "video") {
    const maxDur =
      videoMode === "first_last_frame" || videoMode === "extend" ? 10 : 15;
    const clampedDur = Math.min(videoDuration, maxDur);
    const usdPerSec = catalog.video_model.pricing_usd_per_sec[videoResolution] ?? 0.0232;
    const estUsd = usdPerSec * clampedDur;
    const estCny = estUsd * fx;
    const relayVideo5s = isRelay
      ? parseRelayYuan(catalog.video_model.relay_estimated_yuan?.[videoResolution])
      : null;
    const relayVideoEstRmb = relayVideo5s !== null ? (relayVideo5s / 5) * clampedDur : null;

    return (
      <div className="space-y-4 px-3 pb-4 text-xs">
        <section className="rounded-xl border border-[var(--sep-hairline)] bg-black/[0.02] p-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-primary)]">
              <Video size={14} className="text-[var(--accent)]" />
              Omni 1.2 Flash
            </span>
            {!isRelay && (
              <span className="rounded-full bg-[#FF9500]/15 px-2 py-0.5 text-[10.5px] font-medium text-[#b25000]">
                Paid Tier
              </span>
            )}
          </div>
          <div className="mt-1 text-[11px] text-[var(--label-secondary)]">
            24fps + 原生音效 · 支持多轮改视频与续写
          </div>
        </section>

        <section>
          <div className="mb-1.5 font-medium text-[var(--label-secondary)]">生成模式</div>
          <div className="grid grid-cols-2 gap-1.5">
            {VIDEO_MODE_ITEMS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectVideoMode(item.id)}
                className={`rounded-lg border px-2.5 py-1.5 text-left font-medium transition-colors ${
                  videoMode === item.id
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        </section>

        <section>
          <div className="mb-1.5 flex items-center justify-between">
            <span className="font-medium text-[var(--label-secondary)]">分辨率与单价</span>
            <span className="text-[11px] text-[var(--label-tertiary)]">建议先 360p 试镜</span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            {catalog.video_model.resolutions.map((res) => {
              const selected = videoResolution === res;
              if (isRelay) {
                const total5s = parseRelayYuan(catalog.video_model.relay_estimated_yuan?.[res]);
                const perSecRmb = total5s !== null ? total5s / 5 : null;
                return (
                  <button
                    key={res}
                    type="button"
                    onClick={() => onSelectVideoResolution(res)}
                    className={`rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                      selected
                        ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                        : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                    }`}
                  >
                    <div className="flex items-center justify-between font-semibold">
                      <span className="uppercase">{res}</span>
                      <span className="text-[10.5px] font-normal ud-tabular">
                        {perSecRmb !== null ? `¥${perSecRmb.toFixed(2)}/s` : "以账单实扣为准"}
                      </span>
                    </div>
                  </button>
                );
              }
              const rate = catalog.video_model.pricing_usd_per_sec[res] ?? 0;
              const rateCny = rate * fx;
              return (
                <button
                  key={res}
                  type="button"
                  onClick={() => onSelectVideoResolution(res)}
                  className={`rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                    selected
                      ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                      : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                  }`}
                >
                  <div className="flex items-center justify-between font-semibold">
                    <span className="uppercase">{res}</span>
                    <span className="text-[10.5px] font-normal ud-tabular">¥{rateCny.toFixed(2)}/s</span>
                  </div>
                  <div className="text-[10.5px] text-[var(--label-tertiary)] ud-tabular">
                    ${rate.toFixed(3)}/s
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        <section>
          <div className="mb-1.5 flex items-center justify-between">
            <span className="font-medium text-[var(--label-secondary)]">时长</span>
            <span className="font-semibold text-[var(--accent)] ud-tabular">
              {clampedDur}s（上限 {maxDur}s）
            </span>
          </div>
          <input
            type="range"
            min={3}
            max={maxDur}
            step={1}
            value={clampedDur}
            onChange={(e) => onChangeVideoDuration(Number(e.target.value))}
            className="w-full accent-[var(--accent)]"
          />
          <div className="mt-1 flex justify-between text-[10.5px] text-[var(--label-tertiary)] ud-tabular">
            <span>3s</span>
            <span>5s</span>
            <span>{maxDur}s</span>
          </div>
        </section>

        <section>
          <div className="mb-1.5 font-medium text-[var(--label-secondary)]">画幅</div>
          <div className="grid grid-cols-2 gap-1.5">
            {catalog.video_model.aspect_ratios.map((ar) => (
              <button
                key={ar}
                type="button"
                onClick={() => onSelectVideoAspectRatio(ar)}
                className={`rounded-lg border px-2.5 py-1.5 text-center font-medium ${
                  videoAspectRatio === ar
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                }`}
              >
                {ar === "16:9" ? "16:9 横屏" : "9:16 竖屏"}
              </button>
            ))}
          </div>
        </section>

        <section className="rounded-xl border border-[var(--sep-hairline)] bg-black/[0.02] p-2.5 ud-tabular">
          <div className="flex items-center justify-between text-[11px] text-[var(--label-secondary)]">
            <span>{isRelay ? "本次参考（人民币结算）" : "本次预估（官方参考）"}</span>
            <span className="font-semibold text-[var(--label-primary)]">
              {isRelay
                ? relayVideoEstRmb !== null
                  ? `约 ¥${relayVideoEstRmb.toFixed(2)}`
                  : "以账单实扣为准"
                : `$${estUsd.toFixed(2)} · ¥${estCny.toFixed(2)}`}
            </span>
          </div>
          {(videoResolution === "1080p" || videoResolution === "4k" || clampedDur > 10) && (
            <div className="mt-1 text-[10.5px] text-[var(--label-tertiary)]">
              高清/长片段自动走 URI 异步下载
            </div>
          )}
        </section>
      </div>
    );
  }

  const allowedImageSizes = isRelay
    ? activeModel?.available === true
      ? (activeModel.relay_allowed_sizes ?? []).filter(
          (sz) => parseRelayYuan(activeModel.relay_estimated_yuan?.[sz]) !== null,
        )
      : []
    : activeModel?.resolutions ?? [];
  const activeRelayEstRaw =
    isRelay && activeModel?.available === true && allowedImageSizes.includes(imageSize)
      ? activeModel.relay_estimated_yuan?.[imageSize]
      : undefined;
  const activeRelayEst = parseRelayYuan(activeRelayEstRaw) !== null ? activeRelayEstRaw : undefined;
  const activeThinkingEstimate = isRelay
    ? resolveImageThinkingEstimate({
        model: activeModel,
        imageSize,
        thinkingLevel,
        background,
        imageMode,
      })
    : null;

  // Image mode inspector
  return (
    <div className="space-y-4 px-3 pb-4 text-xs">
      <section>
        <div className="mb-1 font-medium text-[var(--label-secondary)]">
          {isRelay ? "模型与人民币参考价" : "模型与基础出图参考价"}
        </div>
        <p className="mb-1.5 text-[11px] leading-relaxed text-[var(--label-secondary)]">
          {isRelay
            ? "按实际 Token 用量人民币结算，参考价不是扣费上限，实扣以账单为准。"
            : "仅指图像输出，不含输入、思考、联网或服务费，不是总价或扣费上限。"}
        </p>
        <div className="space-y-1.5">
          {catalog.image_models.map((m) => {
            const active = m.id === selectedModel;
            const unavailable = isRelay && !hasVerifiedRelayPrice(m);
            return (
              <button
                key={m.id}
                type="button"
                data-testid={`nb-model-${m.id}`}
                disabled={unavailable}
                onClick={() => onSelectModel(m.id)}
                className={`w-full rounded-xl border px-2.5 py-2 text-left transition-colors ${
                  unavailable
                    ? "cursor-not-allowed border-transparent bg-black/[0.03] text-[var(--label-tertiary)] opacity-60"
                    : active
                      ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                      : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className={`font-semibold ${active && !unavailable ? "text-[var(--accent)]" : ""}`}>
                    {m.short_label}
                  </span>
                  {unavailable ? (
                    <span className="rounded-full bg-black/[0.07] px-1.5 py-0.5 text-[10px] font-medium text-[var(--label-secondary)]">
                      暂不可用
                    </span>
                  ) : m.tier === "flagship" ? (
                    <span className="inline-flex items-center gap-0.5 rounded-full bg-[var(--accent)]/15 px-1.5 py-0.5 text-[10px] font-medium text-[var(--accent)]">
                      <Sparkles size={10} /> 旗舰
                    </span>
                  ) : null}
                </div>
                <div className="mt-0.5 text-[10.5px] text-[var(--label-secondary)] ud-tabular">
                  {formatPriceLine(m, isRelay)}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      <section>
        <div className="mb-1.5 font-medium text-[var(--label-secondary)]">画室模式</div>
        <div className="grid grid-cols-2 gap-1.5">
          {IMAGE_MODE_ITEMS.map((item) => {
            const supported = !item.cap || activeCaps.has(item.cap);
            const active = imageMode === item.id;
            return (
              <button
                key={item.id}
                type="button"
                disabled={!supported}
                title={supported ? item.label : "仅 Nano Banana 3 支持"}
                onClick={() => onSelectImageMode(item.id)}
                className={`rounded-lg border px-2.5 py-1.5 text-left font-medium transition-colors ${
                  active
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : supported
                      ? "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                      : "cursor-not-allowed border-transparent bg-black/[0.03] text-[var(--label-tertiary)] opacity-55"
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>
      </section>

      <section>
        <div className="mb-1.5 flex items-center justify-between">
          <span className="font-medium text-[var(--label-secondary)]">分辨率</span>
          <span
            data-testid="nb-resolution-price-label"
            className="text-[11px] font-medium text-[var(--label-primary)] ud-tabular"
          >
            {isRelay
              ? activeThinkingEstimate
                ? `参考约 ¥${activeThinkingEstimate.estimatedYuan} · 预冻 ¥${activeThinkingEstimate.preholdYuan}`
                : activeRelayEst
                  ? `参考约 ¥${activeRelayEst}`
                  : "费用待核实"
              : "暂无可靠总价"}
          </span>
        </div>
        <div className="grid grid-cols-4 gap-1.5">
          {(["1K", "2K", "4K", "8K"] as const).map((sz) => {
            const supported =
              Boolean(activeModel?.resolutions.includes(sz)) &&
              allowedImageSizes.includes(sz) &&
              !(imageMode === "upscale" && sz === "1K") &&
              !(imageMode === "svg_layering" && (sz === "4K" || sz === "8K")) &&
              !(imageMode === "layer_decompose" && isRelay && sz === "8K");
            const active = imageSize === sz;
            return (
              <button
                key={sz}
                type="button"
                disabled={!supported}
                onClick={() => onSelectImageSize(sz)}
                className={`rounded-lg border py-1.5 text-center font-semibold ud-tabular ${
                  active
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : supported
                      ? "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                      : "cursor-not-allowed border-transparent bg-black/[0.03] text-[var(--label-tertiary)] opacity-45"
                }`}
              >
                {sz}
              </button>
            );
          })}
        </div>
      </section>

      {imageMode !== "upscale" && (
        <section>
          <div className="mb-1.5 font-medium text-[var(--label-secondary)]">画幅比例</div>
          <div className="grid grid-cols-4 gap-1.5">
            {(catalog.aspect_ratios?.length ? catalog.aspect_ratios : COMMON_RATIOS).map((ar) => (
              <button
                key={ar}
                type="button"
                onClick={() => onSelectAspectRatio(ar)}
                className={`rounded-lg border py-1 text-center font-medium ud-tabular ${
                  aspectRatio === ar
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                }`}
              >
                {ar}
              </button>
            ))}
          </div>
        </section>
      )}

      {imageMode === "generate" && activeCaps.has("transparent") && (
        <section>
          <div className="mb-1.5 font-medium text-[var(--label-secondary)]">背景通道</div>
          <div className="grid grid-cols-3 gap-1.5">
            {(
              [
                ["auto", "自动"],
                ["opaque", "不透明"],
                ["transparent", "透明 PNG"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                data-testid={`nb-bg-${val}`}
                onClick={() => onSelectBackground(val)}
                className={`rounded-lg border py-1 text-center font-medium ${
                  background === val
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </section>
      )}

      {imageMode === "layer_decompose" && (
        <section>
          <div className="mb-1.5 flex items-center justify-between">
            <span className="inline-flex items-center gap-1 font-medium text-[var(--label-secondary)]">
              <Layers size={12} /> 拆分层数
            </span>
            <span className="font-semibold text-[var(--accent)] ud-tabular">{layerCount} 层</span>
          </div>
          <input
            type="range"
            min={3}
            max={6}
            step={1}
            value={layerCount}
            onChange={(e) => onChangeLayerCount(Number(e.target.value))}
            className="w-full accent-[var(--accent)]"
          />
          <div className="mt-0.5 text-[10.5px] text-[var(--label-tertiary)]">
            图层数量会影响输出用量
          </div>
        </section>
      )}

      {activeModel && activeModel.thinking_levels.length > 0 && imageMode !== "upscale" && (
        <section>
          <div className="mb-1.5 font-medium text-[var(--label-secondary)]">思考强度</div>
          <div
            className="grid gap-1.5"
            style={{
              gridTemplateColumns: `repeat(${activeModel.thinking_levels.length}, minmax(0, 1fr))`,
            }}
          >
            {activeModel.thinking_levels.map((lvl) => (
              <button
                key={lvl}
                type="button"
                data-testid={`nb-think-${lvl}`}
                aria-pressed={thinkingLevel === lvl}
                onClick={() => onSelectThinkingLevel(lvl as "minimal" | "medium" | "high")}
                className={`rounded-lg border py-1 text-center font-medium ${
                  thinkingLevel === lvl
                    ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                    : "border-[var(--sep-hairline)] hover:bg-black/[0.03]"
                }`}
              >
                {lvl === "minimal" ? "极速" : lvl === "medium" ? "均衡" : "深度"}
              </button>
            ))}
          </div>
          {isRelay && activeThinkingEstimate && (
            <div
              data-testid="nb-thinking-estimate-card"
              className="mt-2 space-y-1 rounded-xl border border-[var(--sep-hairline)] bg-black/[0.02] p-2.5 text-[11px] ud-tabular"
            >
              <div className="flex items-center justify-between gap-2 text-[var(--label-secondary)]">
                <span>本次参考估价</span>
                <span className="font-semibold text-[var(--label-primary)]">
                  约 ¥{activeThinkingEstimate.estimatedYuan}
                </span>
              </div>
              <div className="flex items-center justify-between gap-2 text-[var(--label-secondary)]">
                <span>预冻参考金额</span>
                <span className="font-semibold text-[var(--accent)]">
                  ¥{activeThinkingEstimate.preholdYuan}（多退少补）
                </span>
              </div>
              {activeThinkingEstimate.isLayerDecomposeProtection && (
                <div
                  data-testid="nb-layer-protection-note"
                  className="rounded-lg border border-[#b25000]/20 bg-[#FF9500]/10 px-2 py-1 text-[10.5px] leading-snug text-[#983914]"
                >
                  高思考 + 自动背景：启用 6× 多层拆解预冻保护（若仅输出单图，多余预冻自动原路退回）。
                </div>
              )}
              {!activeThinkingEstimate.isLayerDecomposeProtection &&
                activeThinkingEstimate.thoughtTokens > 0 && (
                  <div className="text-[10.5px] text-[var(--label-tertiary)]">
                    含约 {activeThinkingEstimate.thoughtTokens.toLocaleString("zh-CN")} tokens 思考参考预算，按实扣结算。
                  </div>
                )}
            </div>
          )}
        </section>
      )}

      {activeModel?.supports_search_grounding &&
        imageMode !== "svg_layering" &&
        imageMode !== "upscale" && (
          <label className="flex cursor-pointer items-center justify-between rounded-xl border border-[var(--sep-hairline)] px-2.5 py-2">
            <span className="inline-flex items-center gap-1.5 font-medium">
              <Globe size={13} className="text-[var(--accent)]" />
              Google 搜索接地
            </span>
            <input
              type="checkbox"
              checked={enableSearchGrounding}
              onChange={(e) => onToggleSearchGrounding(e.target.checked)}
              className="accent-[var(--accent)]"
            />
          </label>
        )}

      <section className="rounded-xl border border-[var(--sep-hairline)] bg-black/[0.02] p-2.5">
        <div className="mb-2 flex items-center justify-between gap-1.5">
          <span className="inline-flex items-center gap-1.5 font-medium text-[var(--label-primary)]">
            <Box size={13} className="text-[var(--accent)]" />
            引入当前项目 GIS 白模
          </span>
          {activeBaseScopeLabel && (
            <span
              title={activeBaseScopeLabel}
              className="max-w-[110px] truncate rounded-full bg-black/[0.05] px-1.5 py-0.5 text-[10px] text-[var(--label-secondary)]"
            >
              {activeBaseScopeLabel}
            </span>
          )}
        </div>
        <AppleButton
          variant="tinted"
          size="sm"
          data-testid="nb-open-white-model-picker-btn"
          className="mb-2 w-full justify-center"
          disabled={capturingSite}
          onClick={onOpenWhiteModelPicker}
        >
          <Crop size={13} />
          <span>打开平面选区 / 3D 白模…</span>
        </AppleButton>
        <div className="grid grid-cols-2 gap-1.5">
          <select
            value={siteViewPreset}
            onChange={(e) => onChangeSiteViewPreset(e.target.value)}
            className="apple-field h-7 text-[11px]"
          >
            {catalog.site_views.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </select>
          <select
            value={siteControlMode}
            onChange={(e) => onChangeSiteControlMode(e.target.value as SiteControlMode)}
            className="apple-field h-7 text-[11px]"
          >
            <option value="white_model">三维白模</option>
            <option value="plan_white">平面白模</option>
            <option value="canny">线稿轮廓</option>
          </select>
        </div>
        <AppleButton
          variant="secondary"
          size="sm"
          className="mt-2 w-full justify-center"
          disabled={capturingSite}
          onClick={onCaptureSiteBase}
        >
          {capturingSite ? <Loader2 size={13} className="animate-spin" /> : <Box size={13} />}
          <span>{capturingSite ? "渲染中…" : "截取为参考图"}</span>
        </AppleButton>
        {imageMode === "generate" && (
          <label className="mt-2 flex cursor-pointer select-none items-start gap-2 rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2 py-1.5 text-[11px] leading-snug text-[var(--label-primary)]">
            <input
              type="checkbox"
              data-testid="nb-strict-gis-anchor-checkbox"
              checked={strictGisAnchor}
              onChange={(e) => onToggleStrictGisAnchor(e.target.checked)}
              className="mt-0.5 size-3.5 shrink-0 accent-[var(--accent)]"
            />
            <span className="min-w-0">
              <span className="block font-medium">保持白模建筑体量与透视（GIS 锚定）</span>
              {hasGisAttachment && (
                <span className="mt-0.5 block text-[10px] text-[var(--label-secondary)]">
                  已载入 GIS 白模底图，生成时将锁定建筑轮廓与视角
                </span>
              )}
            </span>
          </label>
        )}
      </section>
    </div>
  );
}
