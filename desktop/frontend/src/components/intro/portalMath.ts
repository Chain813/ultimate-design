export interface PortalChapter {
  readonly id: string;
  readonly index: number;
  readonly code: string;
  readonly anchor: number;
  readonly eyebrow: string;
  readonly titleLines: readonly string[];
  readonly subtitle: string;
  readonly detailMetrics: readonly string[];
  readonly footerPrompt: string;
  readonly accentTone: "warm" | "transition" | "cool";
  readonly targetRoute?: "home" | "wb1" | "wb2" | "wb3";
  readonly ctaLabel?: string;
}

export interface PortalLayerTransform {
  opacity: number;
  scale: number;
  translateX: number;
  translateY: number;
  originX: number;
  originY: number;
  blurPx: number;
  clipCirclePct: number | null;
}

export interface PortalFrameState {
  progress: number;
  activeChapterIndex: number;
  chapterOpacities: [number, number, number, number, number];
  layers: [
    PortalLayerTransform,
    PortalLayerTransform,
    PortalLayerTransform,
    PortalLayerTransform,
    PortalLayerTransform,
  ];
  ribTunnelIntensity: number;
  portalFlashIntensity: number;
  coolBlend: number;
  eclipseOriginX: number;
  eclipseOriginY: number;
  footerPrompt: string;
}

export interface PortalComputeOptions {
  reducedMotion?: boolean;
}

export const PORTAL_CHAPTERS: readonly PortalChapter[] = [
  {
    id: "origin",
    index: 0,
    code: "01",
    anchor: 0.0,
    eyebrow: "ULTIMATE DESIGN · 城市设计决策工作站",
    titleLines: ["SOME CITIES", "DEFY", "STAGNATION."],
    subtitle: "跨越既有边界，重构未来城市空间秩序。",
    detailMetrics: ["17 阶段标准化链路", "16 城教学基地", "全离线原生引擎"],
    footerPrompt: "SCROLL TO EXPLORE · 滚动穿越沙漠巨环",
    accentTone: "warm",
  },
  {
    id: "diagnosis",
    index: 1,
    code: "02",
    anchor: 0.28,
    eyebrow: "WORKBENCH 01 · 全息空间诊断与数据沙盘",
    titleLines: ["HOLOGRAPHIC", "DIAGNOSIS."],
    subtitle:
      "DuckDB Spatial 11 万栋建筑毫秒融合，rustworkx 全路网空间句法与 AHP-MPI 评估靶向锁定更新地块。",
    detailMetrics: ["00–05 & 14 阶段", "3D 参数化控规体块", "sc-datav 副屏大屏"],
    footerPrompt: "APPROACHING THE RING · 正在迫近空间奇点",
    accentTone: "warm",
    targetRoute: "wb1",
    ctaLabel: "直达空间诊断工作台",
  },
  {
    id: "codesign",
    index: 2,
    code: "03",
    anchor: 0.52,
    eyebrow: "WORKBENCH 02 · 多主体博弈与空间 AIGC",
    titleLines: ["MULTI-AGENT", "CO-DESIGN."],
    subtitle:
      "政府、居民、开发商三主体三轮博弈推演，本地 RAG 法条刚性校验，叠加 GIS 骨架 ControlNet 空间生形。",
    detailMetrics: ["06–08 · 10 · 15 阶段", "三方协商策略矩阵", "Before / After 卷帘"],
    footerPrompt: "TRAVERSING THE RING · 正在掠过巨环内壁",
    accentTone: "transition",
    targetRoute: "wb2",
    ctaLabel: "直达博弈与 AIGC 工坊",
  },
  {
    id: "delivery",
    index: 3,
    code: "04",
    anchor: 0.76,
    eyebrow: "WORKBENCH 03 · 数字图则与工程交付枢纽",
    titleLines: ["STATUTORY", "DELIVERY."],
    subtitle:
      "贯穿留改拆实施时序与九章节法定城市设计导则，一键编译 A3 标准图册、AutoCAD 2.5D DXF 与全本 Word 报告。",
    detailMetrics: ["09 · 11–13 · 16 阶段", "AutoCAD 组码 39 建筑高度", "法定导则与图册交付"],
    footerPrompt: "BREACHING THE ECLIPSE · 穿越日食维度裂隙",
    accentTone: "transition",
    targetRoute: "wb3",
    ctaLabel: "直达图则交付枢纽",
  },
  {
    id: "future",
    index: 4,
    code: "05",
    anchor: 1.0,
    eyebrow: "BEYOND THE GATE · 长春 170.2 公顷示范工程已就绪",
    titleLines: ["THE FUTURE", "CITY AWAITS."],
    subtitle: "穿过巨环，步入可计算、可推演、可落地的未来人居图景。",
    detailMetrics: ["演示模式免 Key 启动", "三大工作台即时切换", "全链路成果导出"],
    footerPrompt: "BEYOND THE GATE · 已抵达未来之境",
    accentTone: "cool",
    targetRoute: "home",
    ctaLabel: "开启设计工作台",
  },
];

export function clampProgress(value: number): number {
  if (!Number.isFinite(value)) return 0;
  if (value <= 0) return 0;
  if (value >= 1) return 1;
  return value;
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

export function smoothstep(edge0: number, edge1: number, x: number): number {
  if (edge0 === edge1) return x < edge0 ? 0 : 1;
  const t = clampProgress((x - edge0) / (edge1 - edge0));
  return t * t * (3 - 2 * t);
}

export function bandEnvelope(
  x: number,
  fadeInStart: number,
  fadeInEnd: number,
  fadeOutStart: number,
  fadeOutEnd: number
): number {
  const rise = fadeInEnd > fadeInStart ? smoothstep(fadeInStart, fadeInEnd, x) : 1;
  const fall = fadeOutEnd > fadeOutStart ? 1 - smoothstep(fadeOutStart, fadeOutEnd, x) : 1;
  return Math.max(0, Math.min(1, rise * fall));
}

export function stepDampedProgress(
  current: number,
  target: number,
  dtSec: number,
  smoothing = 7.5
): number {
  const c = clampProgress(current);
  const t = clampProgress(target);
  if (Math.abs(t - c) < 0.0004) return t;
  const clampedDt = Math.max(0, Math.min(0.1, Number.isFinite(dtSec) ? dtSec : 0.016));
  const factor = 1 - Math.exp(-Math.max(0.1, smoothing) * clampedDt);
  const next = c + (t - c) * factor;
  return Math.abs(t - next) < 0.0004 ? t : clampProgress(next);
}

/**
 * Evaluates a cinematic cubic ease-in-out S-curve for 1-click portal fly-through:
 * launches gently out of Act 1, accelerates decisively through the ring interior,
 * and glides to a soft landing in the destination city.
 */
export function evaluateAutoCruise(
  elapsedSec: number,
  durationSec: number,
  from: number,
  to: number
): { value: number; done: boolean } {
  const safeDur = Math.max(0.05, Number.isFinite(durationSec) ? durationSec : 5.0);
  const t = clampProgress((Number.isFinite(elapsedSec) ? elapsedSec : 0) / safeDur);
  if (t >= 1) {
    return { value: clampProgress(to), done: true };
  }
  const eased = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  return {
    value: clampProgress(lerp(clampProgress(from), clampProgress(to), eased)),
    done: false,
  };
}

export function computePortalState(
  rawProgress: number,
  options: PortalComputeOptions = {}
): PortalFrameState {
  const p = clampProgress(rawProgress);
  const reduced = Boolean(options.reducedMotion);

  // Layer 0 (layer-01.webp): Desert ruins + giant ring, eclipse at (67.3%, 39.2%)
  const l0Progress = smoothstep(0.0, 0.34, p);
  const l0Opacity = 1 - smoothstep(0.14, 0.31, p);
  const layer0: PortalLayerTransform = {
    opacity: l0Opacity,
    scale: reduced ? 1 : lerp(1.0, 1.94, Math.pow(l0Progress, 1.25)),
    translateX: reduced ? 0 : lerp(0, -7.8, l0Progress),
    translateY: reduced ? 0 : lerp(0, 4.6, l0Progress),
    originX: 67.3,
    originY: 39.2,
    blurPx: reduced ? 0 : smoothstep(0.16, 0.31, p) * 2.4,
    clipCirclePct: null,
  };

  // Layer 1 (layer-02.webp): Looming ring + sandstorm waves, eclipse at (51.2%, 49.5%)
  const l1Enter = smoothstep(0.11, 0.25, p);
  const l1Exit = 1 - smoothstep(0.39, 0.54, p);
  const l1Opacity = Math.max(0, Math.min(1, l1Enter * l1Exit));
  const l1Zoom = smoothstep(0.24, 0.55, p);
  const layer1: PortalLayerTransform = {
    opacity: l1Opacity,
    scale: reduced
      ? 1
      : lerp(0.9, 1.0, smoothstep(0.11, 0.27, p)) * lerp(1.0, 1.84, Math.pow(l1Zoom, 1.2)),
    translateX: reduced ? 0 : lerp(0, 6.2, l1Zoom),
    translateY: reduced ? 0 : lerp(0, -1.2, l1Zoom),
    originX: 51.2,
    originY: 49.5,
    blurPx: reduced ? 0 : smoothstep(0.41, 0.54, p) * 2.0,
    clipCirclePct: null,
  };

  // Layer 2 (layer-03.webp): Extreme close-up curved inner metal wall + eclipse at (69.4%, 47.6%)
  const l2Enter = smoothstep(0.36, 0.5, p);
  const l2Exit = 1 - smoothstep(0.68, 0.81, p);
  const l2Opacity = Math.max(0, Math.min(1, l2Enter * l2Exit));
  const l2Drift = smoothstep(0.46, 0.78, p);
  const layer2: PortalLayerTransform = {
    opacity: l2Opacity,
    scale: reduced
      ? 1
      : lerp(0.94, 1.0, smoothstep(0.36, 0.52, p)) * lerp(1.0, 1.18, l2Drift),
    translateX: reduced ? 0 : lerp(0, -1.4, l2Drift),
    translateY: reduced ? 0 : lerp(0, 0.4, l2Drift),
    originX: 69.4,
    originY: 47.6,
    blurPx: 0,
    clipCirclePct: null,
  };

  // Layer 3 (layer-04.webp): Dimensional breach through eclipse aperture into misty waterfalls
  const l3IrisProgress = smoothstep(0.57, 0.78, p);
  const l3Enter = smoothstep(0.56, 0.68, p);
  const l3Exit = 1 - smoothstep(0.84, 0.96, p);
  const l3Opacity = Math.max(0, Math.min(1, l3Enter * l3Exit));
  const l3Rush = smoothstep(0.74, 0.96, p);
  const layer3: PortalLayerTransform = {
    opacity: l3Opacity,
    scale: reduced ? 1 : lerp(1.0, 2.18, Math.pow(l3Rush, 1.35)),
    translateX: reduced ? 0 : lerp(0, -6.5, l3Rush),
    translateY: reduced ? 0 : lerp(0, 1.8, l3Rush),
    originX: 67.0,
    originY: 48.0,
    blurPx: reduced ? 0 : smoothstep(0.84, 0.96, p) * 2.6,
    clipCirclePct: reduced
      ? null
      : p < 0.78
        ? lerp(0, 145, Math.pow(l3IrisProgress, 1.1))
        : null,
  };

  // Layer 4 (layer-05.webp): Cool steel-blue twin waterfall cliffs & future eco-urban metropolis
  const l4Enter = smoothstep(0.8, 0.95, p);
  const layer4: PortalLayerTransform = {
    opacity: l4Enter,
    scale: reduced ? 1 : lerp(1.15, 1.0, smoothstep(0.8, 1.0, p)),
    translateX: 0,
    translateY: 0,
    originX: 56.0,
    originY: 50.0,
    blurPx: reduced ? 0 : (1 - smoothstep(0.8, 0.94, p)) * 2.2,
    clipCirclePct: null,
  };

  // Chapter typography envelopes (mutually crisp with smooth transitions)
  const chapterOpacities: [number, number, number, number, number] = [
    1 - smoothstep(0.06, 0.17, p),
    bandEnvelope(p, 0.17, 0.25, 0.34, 0.42),
    bandEnvelope(p, 0.42, 0.49, 0.59, 0.66),
    bandEnvelope(p, 0.65, 0.72, 0.81, 0.87),
    smoothstep(0.87, 0.95, p),
  ];

  // Active chapter index based on nearest focal interval
  let activeChapterIndex = 0;
  if (p >= 0.86) {
    activeChapterIndex = 4;
  } else if (p >= 0.64) {
    activeChapterIndex = 3;
  } else if (p >= 0.41) {
    activeChapterIndex = 2;
  } else if (p >= 0.16) {
    activeChapterIndex = 1;
  }

  // Secondary cinematic atmosphere channels
  const ribTunnelIntensity = reduced
    ? 0
    : bandEnvelope(p, 0.34, 0.5, 0.66, 0.82);

  const portalFlashIntensity = reduced
    ? bandEnvelope(p, 0.62, 0.72, 0.76, 0.85) * 0.35
    : bandEnvelope(p, 0.58, 0.72, 0.76, 0.88);

  const coolBlend = smoothstep(0.62, 0.9, p);

  // Eclipse focal tracking for real-time corona flares & dust vortex
  let eclipseOriginX = 0.673;
  let eclipseOriginY = 0.392;
  if (p <= 0.28) {
    const t = smoothstep(0.0, 0.28, p);
    eclipseOriginX = lerp(0.673, 0.512, t);
    eclipseOriginY = lerp(0.392, 0.495, t);
  } else if (p <= 0.54) {
    const t = smoothstep(0.28, 0.54, p);
    eclipseOriginX = lerp(0.512, 0.694, t);
    eclipseOriginY = lerp(0.495, 0.476, t);
  } else {
    const t = smoothstep(0.54, 0.84, p);
    eclipseOriginX = lerp(0.694, 0.56, t);
    eclipseOriginY = lerp(0.476, 0.49, t);
  }

  return {
    progress: p,
    activeChapterIndex,
    chapterOpacities,
    layers: [layer0, layer1, layer2, layer3, layer4],
    ribTunnelIntensity,
    portalFlashIntensity,
    coolBlend,
    eclipseOriginX,
    eclipseOriginY,
    footerPrompt: PORTAL_CHAPTERS[activeChapterIndex].footerPrompt,
  };
}
