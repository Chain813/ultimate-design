import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";
import type { MassingLayoutType, S4ComparisonResponse, S4MassingParams, S4ParcelItem, S4VariantResult } from "./s4Client.ts";

export type MassingViewportMode = "base" | "A" | "B";
export type TrafficLight = "ok" | "blocked" | "insufficient_data";

export const LAYOUT_LABELS: Record<MassingLayoutType, string> = {
  courtyard: "围合院落",
  row_bars: "行列板楼",
  point_towers: "点式塔群",
  podium_tower: "裙房+塔楼",
};

export const DEFAULT_VARIANT_A: S4MassingParams = {
  layout_type: "courtyard",
  orientation_deg: 0,
  setback_m: 6,
  podium_floors: 0,
  main_floors: 4,
  stepped_high_floors: 5,
  floor_height_m: 3.6,
  coverage_target_pct: 30,
  green_open_ratio_pct: 35,
  program_mix: { residential_pct: 55, commercial_pct: 25, public_service_pct: 20 },
  rationale: "围合院落式布局，保持街道连续界面并围合共享绿院。",
};

export const DEFAULT_VARIANT_B: S4MassingParams = {
  layout_type: "podium_tower",
  orientation_deg: 15,
  setback_m: 6,
  podium_floors: 2,
  main_floors: 4,
  stepped_high_floors: 6,
  floor_height_m: 3.6,
  coverage_target_pct: 32,
  green_open_ratio_pct: 32,
  program_mix: { residential_pct: 40, commercial_pct: 40, public_service_pct: 20 },
  rationale: "退台裙房加塔楼，激活沿街商业并保留高层通廊。",
};

export function formatS4Metric(value: number | null | undefined, unit = "", digits = 2): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "数据不足";
  const rounded = Number(value.toFixed(digits));
  return `${rounded}${unit}`;
}

export function metricLight(
  variant: S4VariantResult,
  metricName: string,
  value: number | null | undefined,
): TrafficLight {
  if (typeof value !== "number" || !Number.isFinite(value)) return "insufficient_data";
  const violated = variant.violations.some((v) => v.metric === metricName);
  return violated ? "blocked" : "ok";
}

export function massingOverlayForView(
  comparison: S4ComparisonResponse | null,
  view: MassingViewportMode,
): GeoJsonFeatureCollection | null {
  if (!comparison) return null;
  if (view === "base") {
    return {
      type: "FeatureCollection",
      features: [{
        type: "Feature",
        properties: { kind: "boundary", feature_ref: comparison.parcel_ref, baseline: true },
        geometry: comparison.parcel_geometry as unknown as GeoJsonFeatureCollection["features"][number]["geometry"],
      }],
    };
  }
  const variant = view === "A" ? comparison.variant_a : comparison.variant_b;
  return {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        properties: { kind: "boundary", feature_ref: comparison.parcel_ref, baseline: true },
        geometry: comparison.parcel_geometry as unknown as GeoJsonFeatureCollection["features"][number]["geometry"],
      },
      ...(variant.features?.features ?? []),
    ],
  };
}

export interface ParcelConditionStrings {
  maxFar: string;
  maxDensity: string;
  maxHeight: string;
  minSetback: string;
}

export const DEFAULT_PARCEL_CONDITIONS: ParcelConditionStrings = {
  maxFar: "2.0",
  maxDensity: "35",
  maxHeight: "24",
  minSetback: "6",
};

export function parcelConditionDefaults(
  parcel: S4ParcelItem | undefined,
  fallback: ParcelConditionStrings = DEFAULT_PARCEL_CONDITIONS,
): ParcelConditionStrings {
  const d = parcel?.defaults;
  return {
    maxFar: d?.max_far != null && Number.isFinite(d.max_far) ? String(d.max_far) : fallback.maxFar,
    maxDensity: d?.max_density_pct != null && Number.isFinite(d.max_density_pct) ? String(d.max_density_pct) : fallback.maxDensity,
    maxHeight: d?.max_height_m != null && Number.isFinite(d.max_height_m) ? String(d.max_height_m) : fallback.maxHeight,
    minSetback: d?.min_setback_m != null && Number.isFinite(d.min_setback_m) ? String(d.min_setback_m) : fallback.minSetback,
  };
}

const TIER_LABELS: Record<string, string> = {
  podium: "裙房体块",
  tower: "塔楼体块",
  main: "主体建筑",
  high: "高区退台",
  courtyard: "围合院落",
  bar: "板式体块",
};

export interface SelectedMassingVolumeDetail {
  featureRef: string;
  title: string;
  kind: string;
  variantId?: string;
  heightM: number | null;
  baseHeightM: number | null;
  floors: number | null;
  footprintM2: number | null;
  gfaM2: number | null;
  setbackM: number | null;
  status?: string;
}

function asFiniteNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export function describeSelectedMassingFeature(
  comparison: S4ComparisonResponse | null,
  view: MassingViewportMode,
  selectedRef: string,
): SelectedMassingVolumeDetail | null {
  if (!comparison || !selectedRef) return null;
  const fc = massingOverlayForView(comparison, view);
  if (!fc) return null;
  const hit = fc.features.find((f) => String(f.properties?.feature_ref ?? "") === selectedRef);
  if (!hit) return null;
  const p = hit.properties ?? {};
  const kind = String(p.kind ?? "massing_volume");
  const tier = typeof p.tier === "string" ? p.tier : "";
  const title =
    kind === "boundary"
      ? `推敲地块 · ${comparison.parcel_name}`
      : kind === "envelope"
      ? "可建退线包络"
      : TIER_LABELS[tier] ?? (tier ? `体块单元（${tier}）` : "3D 体块单元");
  return {
    featureRef: selectedRef,
    title,
    kind,
    variantId: typeof p.variant_id === "string" ? p.variant_id : undefined,
    heightM: asFiniteNumber(p.height_m),
    baseHeightM: asFiniteNumber(p.base_height_m),
    floors: asFiniteNumber(p.floors),
    footprintM2: asFiniteNumber(p.footprint_m2),
    gfaM2: asFiniteNumber(p.gfa_m2),
    setbackM: asFiniteNumber(p.setback_m),
    status: typeof p.status === "string" ? p.status : undefined,
  };
}

export function massingLocateFeatures(
  comparison: S4ComparisonResponse | null,
  view: MassingViewportMode,
  selectedParcel: S4ParcelItem | undefined,
): GeoJsonFeature[] {
  const fc = massingOverlayForView(comparison, view);
  if (fc && fc.features.length > 0) return fc.features;
  if (selectedParcel?.geometry && typeof selectedParcel.geometry === "object" && "coordinates" in selectedParcel.geometry) {
    return [
      {
        type: "Feature",
        properties: { feature_ref: selectedParcel.parcel_ref, kind: "boundary" },
        geometry: selectedParcel.geometry as unknown as GeoJsonFeature["geometry"],
      },
    ];
  }
  return [];
}
