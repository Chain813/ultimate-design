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
  "setback_deficit", // Legacy receipt alias
  "offsite_sunlight_blocked", // Legacy receipt alias
  "setback_violation",
  "separation_violation",
  "abstand_violation",
  "slope_setback_violation",
]);
const L6B_CRIMSON_LAYERS = new Set<string>([
  "hazard_zone_intrusion",
  "protected_lock_collision",
]);
const L6C_CRIMSON_LAYERS = new Set<string>([
  "steep_road_violation",
  "high_retaining_wall",
  "nimby_buffer_conflict",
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
    L6B_CRIMSON_LAYERS.has(String(p.kind ?? "")) ||
    L6C_CRIMSON_LAYERS.has(String(p.layer ?? "")) ||
    L6C_CRIMSON_LAYERS.has(String(p.kind ?? ""))
  ) {
    return [215, 0, 21, fill ? 95 : 245];
  }
  // L6-C Vertical Grading, Underground Space, Spatial Hydrology & Wind Ventilation (FAI) layers
  if (p.layer === "cut_zone" || p.kind === "cut_zone") {
    return [234, 88, 12, fill ? 82 : 235];
  }
  if (p.layer === "fill_zone" || p.kind === "fill_zone") {
    return [2, 132, 199, fill ? 82 : 235];
  }
  if (p.layer === "basement_envelope" || p.kind === "basement_envelope") {
    return [15, 118, 110, fill ? 74 : 235];
  }
  if (p.layer === "over_slab_green_zone" || p.kind === "over_slab_green_zone") {
    return [13, 148, 136, fill ? 74 : 230];
  }
  if (p.layer === "natural_soil_zone" || p.kind === "natural_soil_zone") {
    return [21, 128, 61, fill ? 70 : 230];
  }
  if (p.layer === "tod_concourse" || p.kind === "tod_concourse") {
    return [124, 58, 237, fill ? 84 : 240];
  }
  if (p.layer === "inundation_hotspot" || p.kind === "inundation_hotspot") {
    const sev = typeof p.severity === "string" ? p.severity.trim().toLowerCase() : "";
    const st = typeof p.status === "string" ? p.status.trim().toLowerCase() : "";
    if (sev === "high" || sev === "blocked" || st === "blocked") {
      return [190, 18, 60, fill ? 102 : 245];
    }
    return [2, 132, 199, fill ? 84 : 235];
  }
  if (p.layer === "runoff_flow_path" || p.kind === "runoff_flow_path") {
    return [8, 145, 178, fill ? 70 : 235];
  }
  if (p.layer === "fai_wind_cell" || p.kind === "fai_wind_cell") {
    const tier = typeof p.tier === "string" ? p.tier.trim().toLowerCase() : "";
    const faiVal = typeof p.fai === "number" && Number.isFinite(p.fai) ? p.fai : null;
    if (tier === "wind_blocking" || (tier === "" && faiVal !== null && faiVal > 0.5)) {
      return [215, 0, 21, fill ? 96 : 240];
    }
    if (tier === "moderate" || (tier === "" && faiVal !== null && faiVal > 0.35)) {
      return [217, 119, 6, fill ? 80 : 230];
    }
    return [16, 185, 129, fill ? 64 : 220];
  }
  if (p.layer === "ventilation_corridor" || p.kind === "ventilation_corridor") {
    return [6, 182, 212, fill ? 72 : 245];
  }
  // L6-B District Capacity Transfer, Semantic Road/Parcel Subdivision & Rural Consolidation layers
  if (p.layer === "far_transfer_sending" || p.kind === "far_transfer_sending") {
    return [245, 158, 11, fill ? 78 : 235];
  }
  if (p.layer === "far_transfer_receiving" || p.kind === "far_transfer_receiving") {
    return [37, 99, 235, fill ? 78 : 235];
  }
  if (p.layer === "far_transfer_fixed" || p.kind === "far_transfer_fixed") {
    return [100, 116, 139, fill ? 60 : 215];
  }
  if (p.layer === "far_transfer_arc" || p.kind === "far_transfer_arc") {
    return [6, 182, 212, 240];
  }
  if (
    p.layer === "dead_end_connector" ||
    p.kind === "dead_end_connector" ||
    p.layer === "network_connector" || // Legacy receipt alias
    p.kind === "network_connector" // Legacy receipt alias
  ) {
    return [16, 185, 129, fill ? 80 : 240];
  }
  if (p.layer === "dead_end_connector_corridor" || p.kind === "dead_end_connector_corridor") {
    return [20, 184, 166, fill ? 54 : 225];
  }
  if (p.layer === "road_widening_strip" || p.kind === "road_widening_strip") {
    return [234, 88, 12, fill ? 88 : 235];
  }
  if (p.layer === "parcel_deducted_strip" || p.kind === "parcel_deducted_strip") {
    return [220, 38, 38, fill ? 82 : 235];
  }
  if (p.layer === "parcel_remaining" || p.kind === "parcel_remaining") {
    return [2, 132, 199, fill ? 58 : 220];
  }
  if (
    p.layer === "sight_chamfer_triangle" ||
    p.kind === "sight_chamfer_triangle" ||
    p.layer === "sight_chamfer" || // Legacy receipt alias
    p.kind === "sight_chamfer" // Legacy receipt alias
  ) {
    return [147, 51, 234, fill ? 88 : 235];
  }
  if (p.layer === "chamfered_parcel" || p.kind === "chamfered_parcel") {
    return [14, 165, 233, fill ? 54 : 220];
  }
  if (
    p.layer === "subdivided_parcel" ||
    p.kind === "subdivided_parcel" ||
    p.layer === "parcel_split_child" || // Legacy receipt alias
    p.kind === "parcel_split_child" // Legacy receipt alias
  ) {
    return [79, 70, 229, fill ? 68 : 230];
  }
  if (p.layer === "internal_branch_road" || p.kind === "internal_branch_road") {
    return [217, 119, 6, fill ? 74 : 230];
  }
  if (
    p.layer === "merged_parcel" ||
    p.kind === "merged_parcel" ||
    p.layer === "parcel_merged" || // Legacy receipt alias
    p.kind === "parcel_merged" // Legacy receipt alias
  ) {
    return [5, 150, 105, fill ? 68 : 230];
  }
  if (p.layer === "flood_inundation_zone") return [14, 116, 144, fill ? 58 : 220];
  if (p.layer === "geohazard_buffer_zone") return [194, 65, 12, fill ? 58 : 225];
  if (p.layer === "steep_slope_gt25_zone") return [180, 83, 9, fill ? 54 : 215];
  if (p.layer === "consolidated_farmland") return [22, 163, 74, fill ? 52 : 220];
  if (p.layer === "idle_homestead") return [202, 138, 4, fill ? 64 : 225];
  if (p.layer === "point_supply_allocation") return [37, 99, 235, fill ? 64 : 225];
  // L6-D Dynamic Urban Health Check layers (transit, E2SFCA, vitality tidal, morphology epochs)
  if (p.layer === "transit_isochrone" || p.kind === "transit_isochrone") {
    const rawThr = p.threshold_min;
    const thr =
      typeof rawThr === "number"
        ? rawThr
        : typeof rawThr === "string" && rawThr.trim() !== ""
        ? Number(rawThr)
        : Number.NaN;
    if (Number.isFinite(thr) && thr <= 15) return [2, 132, 199, fill ? 78 : 235];
    if (Number.isFinite(thr) && thr <= 30) return [14, 165, 233, fill ? 62 : 230];
    return [56, 189, 248, fill ? 46 : 220];
  }
  if (p.layer === "transit_stop" || p.kind === "transit_stop") {
    const mode = typeof p.mode === "string" ? p.mode.trim().toLowerCase() : "";
    if (mode === "rail") return [79, 70, 229, fill ? 185 : 245];
    if (mode === "brt") return [8, 145, 178, fill ? 175 : 240];
    return [100, 116, 139, fill ? 165 : 230];
  }
  if (p.layer === "e2sfca_deficit" || p.kind === "e2sfca_deficit") {
    return [234, 88, 12, fill ? 86 : 238];
  }
  if (p.layer === "facility_overloaded" || p.kind === "facility_overloaded") {
    return [220, 38, 38, fill ? 105 : 245];
  }
  if (p.layer === "facility_adequate" || p.kind === "facility_adequate") {
    return [22, 163, 74, fill ? 84 : 235];
  }
  if (p.layer === "vitality_tidal_zone" || p.kind === "vitality_tidal_zone") {
    const typology = typeof p.typology === "string" ? p.typology.trim().toLowerCase() : "";
    if (typology === "balanced_all_day") return [22, 163, 74, fill ? 74 : 232];
    if (typology === "daytime_cbd_hollow_night") return [220, 38, 38, fill ? 88 : 242];
    if (typology === "dormitory_tidal_outflow") return [217, 119, 6, fill ? 82 : 236];
    if (typology === "chronically_inactive") return [100, 116, 139, fill ? 68 : 220];
    return [124, 58, 237, fill ? 72 : 230];
  }
  if (p.layer === "epoch_persisted" || p.kind === "epoch_persisted") {
    return [5, 150, 105, fill ? 76 : 232];
  }
  if (p.layer === "epoch_modified" || p.kind === "epoch_modified") {
    return [217, 119, 6, fill ? 80 : 236];
  }
  if (p.layer === "epoch_demolished" || p.kind === "epoch_demolished") {
    return [220, 38, 38, fill ? 88 : 242];
  }
  if (p.layer === "epoch_newly_built" || p.kind === "epoch_newly_built") {
    return [37, 99, 235, fill ? 80 : 236];
  }
  // L6-E Cartography (Control Unit Sheet, Streetscape Elevation & Spatial Structure Diagrams) — renderer.py hue parity
  if (p.layer === "control_redline" || p.kind === "control_redline") {
    return [215, 0, 21, fill ? 0 : 245]; // #D70015
  }
  if (p.layer === "control_setback" || p.kind === "control_setback") {
    return [190, 24, 93, fill ? 70 : 235]; // #BE185D
  }
  if (p.layer === "control_no_access" || p.kind === "control_no_access") {
    return [220, 38, 38, fill ? 92 : 245]; // #DC2626
  }
  if (p.layer === "control_entry_arrow" || p.kind === "control_entry_arrow") {
    return [29, 78, 216, fill ? 88 : 245]; // #1D4ED8
  }
  if (p.layer === "streetscape_corridor_axis" || p.kind === "streetscape_corridor_axis") {
    return [15, 118, 110, fill ? 78 : 240]; // #0F766E
  }
  if (p.layer === "streetscape_facade_building" || p.kind === "streetscape_facade_building") {
    if (p.breaches_height_limit) {
      return [220, 38, 38, fill ? 92 : 245]; // #DC2626
    }
    if (typeof p.role === "string" && p.role.trim().toLowerCase() === "heritage_protected") {
      return [180, 83, 9, fill ? 84 : 235]; // #B45309
    }
    return [29, 78, 216, fill ? 76 : 235]; // #1D4ED8
  }
  if (p.layer === "diagram_axis" || p.kind === "diagram_axis") {
    return [234, 88, 12, fill ? 84 : 240]; // #EA580C
  }
  if (p.layer === "diagram_core" || p.kind === "diagram_core") {
    return [220, 38, 38, fill ? 86 : 240]; // #DC2626
  }
  if (p.layer === "diagram_cluster" || p.kind === "diagram_cluster") {
    return [124, 58, 237, fill ? 68 : 230]; // #7C3AED
  }
  if (p.layer === "diagram_corridor" || p.kind === "diagram_corridor") {
    return [2, 132, 199, fill ? 74 : 235]; // #0284C7
  }
  if (p.layer === "diagram_gateway" || p.kind === "diagram_gateway") {
    return [185, 28, 28, fill ? 92 : 245]; // #B91C1C
  }
  if (p.layer === "diagram_renewal_action" || p.kind === "diagram_renewal_action") {
    return [15, 118, 110, fill ? 78 : 235]; // #0F766E
  }
  // L6-F Pareto Frontier, Spatial Morphology Critic & Human Design Lock layers
  if (p.layer === "human_design_lock" || p.kind === "human_design_lock") {
    return [124, 58, 237, fill ? 88 : 245];
  }
  if (p.layer === "forbid_building_zone" || p.kind === "forbid_building_zone") {
    return [220, 38, 38, fill ? 92 : 245];
  }
  if (p.layer === "morphology_critic_flag" || p.kind === "morphology_critic_flag") {
    return [234, 88, 12, fill ? 92 : 245];
  }
  if (p.layer === "rebalanced_infill_building" || p.kind === "rebalanced_infill_building") {
    return [37, 99, 235, fill ? 82 : 240];
  }
  if (
    p.layer === "pareto_frontier_building" ||
    p.kind === "pareto_frontier_building" ||
    (!p.layer && p.kind === "massing_volume" && p.status !== "blocked" && p.status !== "insufficient_data")
  ) {
    return [0, 113, 227, fill ? 78 : 235];
  }
  if (p.layer === "human_diff_moved" || p.kind === "human_diff_moved") {
    return [79, 70, 229, fill ? 84 : 240];
  }
  if (p.layer === "human_diff_resized" || p.kind === "human_diff_resized") {
    return [217, 119, 6, fill ? 84 : 240];
  }
  if (p.layer === "human_diff_added" || p.kind === "human_diff_added") {
    return [22, 163, 74, fill ? 84 : 240];
  }
  if (p.layer === "human_diff_deleted" || p.kind === "human_diff_deleted") {
    return [225, 29, 72, fill ? 92 : 245];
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
