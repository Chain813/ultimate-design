import type { Map as MapLibre } from "maplibre-gl";
import type { GeoJsonFeature as Feature, GeoJsonFeatureCollection as Collection } from "../../types/api";
import type { Receipt, Run } from "./contract";

export interface HarnessOverlay {
  data: Collection;
  selected: string;
  pick: (feature:string) => void;
}

export function featureKey(feature: Feature) {
  return String(feature.properties?.feature_ref ?? feature.properties?.corridor_ref ?? "");
}

export function overlayFeatures(run?:Run, view?:Receipt): Collection {
  const features:Feature[]=[];
  if (run && run.status !== "stale" && view?.status !== "stale") {
    if (run.boundary?.coordinates)
      features.push({type:"Feature", geometry:run.boundary, properties:{kind:"boundary"}});
    for (const {feature_ref,kind,verified,geometry} of run.feature_catalog) {
      if (geometry?.coordinates)
        features.push({type:"Feature", geometry, properties:{feature_ref,kind,verified,baseline:true}});
    }
    // Feature geometry is an opaque server result. Never replace an object's original outline.
    for(const feature of view?.features?.features ?? []) {
      if(feature.geometry?.coordinates) features.push(feature);
    }
  }
  return {type:"FeatureCollection",features};
}

type Color = [number,number,number,number];
const L6A_CRIMSON_LAYERS = new Set<string>([
  "slant_plane_breach",
  "shadow_isochrone",
  "setback_deficit",
  "offsite_sunlight_blocked",
  "setback_violation",
  "separation_violation",
  "abstand_violation",
  "slope_setback_violation",
]);
const L6B_CRIMSON_LAYERS = new Set<string>([
  "hazard_zone_intrusion",
  "flood_intrusion",
  "geohazard_intrusion",
  "steep_slope_intrusion",
]);

export function color(feature: Feature, selected: string, fill=false):Color {
  const p=feature.properties ?? {};
  if (p.kind === "boundary") return [203,44,61,fill ? 0 : 235];
  const alpha = fill && !feature.geometry.type.includes("Point") ? 76 : 245;
  if (selected && featureKey(feature)===selected) return [0,93,236,alpha];
  if (p.baseline) return [67,86,105, fill ? 35 : 155];
  if (p.kind === "vertex_handle") return p.status === "blocked" ? [215,0,21,alpha] : [36,138,61,alpha];
  if (p.kind === "shadow" || p.layer === "shadow" || p.layer === "sunlight_shadow") return [51,65,85, fill ? 92 : 165];
  if (
    p.kind === "fire_conflict" ||
    p.layer === "fire_conflict" ||
    p.kind === "redline_overlap" ||
    p.layer === "permanent_farmland_encroachment" ||
    p.layer === "ecological_redline_encroachment" ||
    p.layer === "outside_urban_dev_boundary" ||
    p.layer === "landuse_incompatibility" ||
    p.layer === "view_corridor_intrusion" ||
    p.layer === "outside_village_boundary"
  ) return [215,0,21, fill ? 105 : 245];
  if (
    p.kind === "view_corridor" ||
    p.layer === "view_corridor" ||
    p.layer === "view_corridor_sightline" ||
    p.layer === "view_corridor_zone"
  ) return [0,113,227, fill ? 42 : 225];
  if (
    p.kind === "village_boundary" ||
    p.layer === "village_boundary" ||
    p.layer === "village_construction_boundary"
  ) return [36,138,61, fill ? 30 : 225];
  // L5-B Unified 3D Scene IR, raytrace physics, and CAD DXF audit layers
  if (p.layer === "cad_open_polyline_warn") return [215,0,21, fill ? 100 : 245];
  if (p.layer === "cad_import_parcel") return [36,138,61, fill ? 46 : 230];
  if (p.layer === "scene_ir_setback") return [202,112,0, fill ? 38 : 215];
  if (p.layer === "scene_ir_podium") return [92,116,145, fill ? 72 : 215];
  if (p.layer === "scene_ir_tower") return [45,95,195, fill ? 86 : 235];
  if (p.layer === "raytrace_sunlight_3d") return [217,119,6, fill ? 92 : 240];
  if (p.layer === "raytrace_svf_point") return [14,116,144, fill ? 90 : 240];
  // L6-A Global Statutory & Offsite Sunlight / Fire Rescue Pad layers
  if (p.layer === "fire_rescue_pad" || p.kind === "fire_rescue_pad") {
    if (p.status === "blocked") return [215, 0, 21, fill ? 95 : 245];
    if (p.status === "insufficient_data") return [202, 112, 0, fill ? 72 : 225];
    return [36, 138, 61, fill ? 72 : 235];
  }
  if (
    L6A_CRIMSON_LAYERS.has(String(p.layer ?? "")) ||
    L6A_CRIMSON_LAYERS.has(String(p.kind ?? "")) ||
    L6B_CRIMSON_LAYERS.has(String(p.layer ?? "")) ||
    L6B_CRIMSON_LAYERS.has(String(p.kind ?? ""))
  ) {
    return [215, 0, 21, fill ? 95 : 245];
  }
  // L6-B District Capacity Transfer & Semantic Road/Parcel Subdivision layers
  if (p.layer === "far_transfer_sending" || p.kind === "far_transfer_sending") {
    return [245, 158, 11, fill ? 78 : 235];
  }
  if (p.layer === "far_transfer_receiving" || p.kind === "far_transfer_receiving") {
    return [37, 99, 235, fill ? 78 : 235];
  }
  if (p.layer === "far_transfer_arc" || p.kind === "far_transfer_arc") {
    return [6, 182, 212, 240];
  }
  if (p.layer === "network_connector" || p.kind === "network_connector") {
    return [16, 185, 129, fill ? 80 : 240];
  }
  if (p.layer === "road_widening_strip" || p.kind === "road_widening_strip") {
    return [234, 88, 12, fill ? 88 : 235];
  }
  if (p.layer === "sight_chamfer" || p.kind === "sight_chamfer") {
    return [147, 51, 234, fill ? 88 : 235];
  }
  if (p.layer === "parcel_split_child" || p.kind === "parcel_split_child") {
    return [79, 70, 229, fill ? 68 : 230];
  }
  if (p.layer === "parcel_merged" || p.kind === "parcel_merged") {
    return [5, 150, 105, fill ? 68 : 230];
  }
  if (p.status === "blocked" || p.op === "discuss_removal") return [191,44,88,alpha];
  if (p.status === "insufficient_data" || p.op === "needs_verification") return [202,112,0,alpha];
  if (p.op === "repair" || p.op === "reuse") return [4,134,93,alpha];
  if (p.kind === "road") return p.priority ? [209,66,52,alpha] : [82,116,153,alpha];
  return [90,74,201,alpha];
}

export function geometryBox(features: Feature[]) {
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  function include(pair: unknown) {
    if (!Array.isArray(pair)) return;
    const [x,y]=pair;
    if (Array.isArray(x)) { pair.forEach(include);return; }
    if (!Number.isFinite(x) || !Number.isFinite(y) || Math.abs(x)>180 || Math.abs(y)>90) return;
    minX=Math.min(minX,x); minY=Math.min(minY,y); maxX=Math.max(maxX,x); maxY=Math.max(maxY,y);
  }
  features.forEach(f=>include(f.geometry?.coordinates));
  return Number.isFinite(minX) ? [minX,minY,maxX,maxY] as [number,number,number,number] : undefined;
}

// Only an explicit locate action can change the camera. A/B/C changes swap the overlay alone.
export function locateOverlay(map:MapLibre, features:Feature[], ref:string, panelWidth:number) {
  const box=geometryBox(ref ? features.filter(f=>featureKey(f)===ref) : features);
  if (!box) return false;
  const padding=map.getPadding();
  const free=map.getContainer().clientWidth-(padding.left||0)-(padding.right||0);
  const extra=Math.min(panelWidth,Math.max(0,free-128));
  map.fitBounds(box, {maxZoom:18, duration:280, bearing:map.getBearing(), pitch:map.getPitch(),
    padding:{top:20,right:20,bottom:20,left:20+extra}});
  return true;
}
