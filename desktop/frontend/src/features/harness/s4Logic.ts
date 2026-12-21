import type { GeoJsonFeatureCollection } from "../../types/api";
import type { MassingLayoutType, S4ComparisonResponse, S4MassingParams, S4VariantResult } from "./s4Client.ts";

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
