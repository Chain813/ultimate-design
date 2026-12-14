import type { LayerSpecification, Map as MapLibre } from "maplibre-gl";
import type { LayerKey } from "../SpatialMap3D";
import type { LayerStyle } from "./useProjectLayers";

type RGB = [number, number, number];
type Styles = Partial<Record<LayerKey, LayerStyle & { rgb?: RGB }>>;
type Visibility = Record<LayerKey, boolean>;

// Unconfigured projects use the studio preset. A snapshot is already validated
// and resolved against the active studio by useProjectLayers.
export function mapLayerPlan(rows: readonly LayerStyle[], fallback: Visibility) {
  const styles: Styles = {};
  const visible = { ...fallback };
  for (const row of rows) {
    const n = row.color ? parseInt(row.color.slice(1), 16) : 0;
    const rgb: RGB | undefined = row.color ? [n >> 16, (n >> 8) & 255, n & 255] : undefined;
    styles[row.id] = { ...row, rgb };
    // Invisible extrusions must not intercept clicks or occlude visible features.
    visible[row.id] = row.visible && row.opacity > 0;
  }
  return { styles, visible };
}

export function firstDeckGroup(map: MapLibre) {
  return map.getLayersOrder().find(id => id.startsWith("deck-layer-group-") || id.startsWith("ud-deck-"));
}

type VectorLayer = { layerSpec: LayerSpecification; visibilityKey: LayerKey };

export function applyMvtStyles(
  map: MapLibre, configs: VectorLayer[], styles: Styles, visible: Visibility,
) {
  const stack = configs.filter(c => map.getLayer(c.layerSpec.id));
  // Rebuild paint from the original specification, not the last slider value.
  // This also restores the latest syntax metric and the OSM/height color ramps.
  for (const { layerSpec: spec, visibilityKey: key } of stack) {
    const paint = ("paint" in spec ? spec.paint : undefined) as Record<string, unknown> | undefined;
    if (!paint) continue;
    const color = spec.type + "-color";
    const opacity = spec.type + "-opacity";
    const base = paint[opacity] ?? 1;
    const alpha = styles[key]?.opacity ?? 1;
    map.setLayoutProperty(spec.id, "visibility", visible[key] ? "visible" : "none");
    map.setPaintProperty(spec.id, color, styles[key]?.color ?? paint[color]);
    map.setPaintProperty(spec.id, opacity, alpha === 1 ? base :
      typeof base === "number" ? base * alpha : ["*", base, alpha]);
  }
  // Stable ties preserve the original building/context pair. Lower indices
  // are on top in the panel, while MapLibre paints bottom to top.
  const order = (layer: VectorLayer) => styles[layer.visibilityKey]?.order ?? 0;
  const ids = stack.sort((a,b) => order(b) - order(a)).map(c => c.layerSpec.id);
  const actual = map.getLayersOrder().filter(id => ids.includes(id));
  if (ids.some((id,i) => actual[i] !== id)) {
    const anchor = firstDeckGroup(map);
    for (const id of ids) map.moveLayer(id, anchor);
  }
}

const deckKeys: Partial<Record<string, LayerKey>> = {
  "ud-deck-boundary": "boundary",
  "ud-deck-fused-plots": "plots",
  "ud-deck-parametric-towers": "plots",
  "ud-deck-height-envelope": "plots",
  "ud-deck-gvi-columns": "gvi",
  "ud-deck-poi-heatmap": "poi",
  "ud-deck-traffic-nodes": "traffic",
};

export function orderedDeckLayers<T extends { id: string }>(layers: T[], styles: Styles) {
  // Drawing tools and analysis selections stay above all data layers.
  const order = (layer: T) => {
    const key = deckKeys[layer.id];
    return key ? styles[key]?.order ?? 0 : -1;
  };
  return [...layers].sort((a,b) => order(b) - order(a));
}

export function heatRamp(rgb: RGB): [number,number,number,number][] {
  return [20, 65, 110, 155, 200, 255].map(alpha => [...rgb, alpha]);
}
