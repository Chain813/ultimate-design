import type { GeoJSONSource, LayerSpecification, Map as MapLibre, MapMouseEvent } from "maplibre-gl";
import { color, featureKey, type HarnessOverlay } from "./overlay.ts";

const sourceId = "ud-harness-overlay";
const prefix = sourceId + "-";
export const harnessLayerIds = [prefix+"polygons", prefix+"outlines", prefix+"points"] as const;
const layers: LayerSpecification[] = [
  {
    id: harnessLayerIds[0], source: sourceId, type: "fill",
    filter: ["all", ["==", ["geometry-type"], "Polygon"], ["!=", ["get", "ref"], ""]],
    layout: {"fill-sort-key":["get","order"]},
    paint: {"fill-color":["to-color",["get","fill"]], "fill-antialias":false},
  },
  {
    id: harnessLayerIds[1], source: sourceId, type: "line",
    filter: ["in", ["geometry-type"], ["literal", ["Polygon","LineString"]]],
    layout: {"line-cap":"round", "line-join":"round", "line-sort-key":["get","order"]},
    paint: {"line-color":["to-color",["get","stroke"]], "line-width":["get","width"]},
  },
  {
    id: harnessLayerIds[2], source: sourceId, type: "circle",
    filter: ["==",["geometry-type"],"Point"],
    layout: {"circle-sort-key":["get","order"]},
    paint: {"circle-color":["to-color",["get","stroke"]], "circle-stroke-color":"#ffffff",
      "circle-stroke-width":1, "circle-radius":["+",4,["get","order"]],
      "circle-pitch-alignment":"viewport","circle-pitch-scale":"viewport"},
  },
];

function rgba([r,g,b,a]:readonly number[]) {
  return "rgba("+r+","+g+","+b+","+(a/255).toFixed(3)+")";
}

export function nativeHarnessData({data,selected}:HarnessOverlay): GeoJSON.FeatureCollection {
  return {type:"FeatureCollection", features:data.features.flatMap(f=>{
    // Invalid/empty source results are not editable and cannot poison other project layers.
    const geometry=f.geometry;
    if (!geometry?.coordinates || !["Point","MultiPoint","LineString","MultiLineString","Polygon","MultiPolygon"].includes(geometry.type)) return [];
    const ref=featureKey(f);
    const picked=!!selected && selected===ref;
    const baseline=f.properties?.baseline===true;
    return [{type:"Feature",geometry:geometry as GeoJSON.Geometry,properties:{
      ref,
      stroke:rgba(color(f,selected)),
      fill:rgba(color(f,selected,true)),
      order:picked ? 3 : baseline ? 0 : 2,
      width:picked ? 5 : baseline ? 1.5 : 3,
    }}];
  })};
}

// Add only a transient style source to the existing map. Updating A/B/C changes data,
// not the camera, basemap, project writes, Deck shaders or shared GPU context.
export function attachNativeHarnessOverlay(map:MapLibre) {
  let current:HarnessOverlay|null=null;
  let applied:HarnessOverlay|null=null;
  let syncing=false;
  const sync=()=>{
    if (syncing || !current) return;
    const source=map.getSource<GeoJSONSource>(sourceId);
    if (source && applied===current && harnessLayerIds.every(id=>!!map.getLayer(id))) return;
    if (!map.isStyleLoaded()) return;
    syncing=true;
    try {
      if (!source) {
        map.addSource(sourceId,{type:"geojson",data:nativeHarnessData(current),maxzoom:18});
      } else if(applied!==current) {
        source.setData(nativeHarnessData(current));
      }
      for (const layer of layers) {
        if (!map.getLayer(layer.id)) map.addLayer(layer);
      }
      applied=current;
    } finally {
      syncing=false;
    }
  };
  const click=({point}:MapMouseEvent)=>{
    if (!current) return;
    const layerIds=harnessLayerIds.filter(id=>!!map.getLayer(id));
    if (!layerIds.length) return;
    const hit=map.queryRenderedFeatures(point,{layers:layerIds}).find(f=>!!f.properties.ref);
    if (hit) current.pick(hit.properties.ref);
  };
  map.on("styledata",sync);
  map.on("idle",sync);
  map.on("click",click);
  return {
    setOverlay(value:HarnessOverlay|null) {
      current=value;
      if (!value) {
        // A brief reset can occur before a same-task overlay update. Clear stale pick and symbols.
        if (applied) map.getSource<GeoJSONSource>(sourceId)?.setData({type:"FeatureCollection",features:[]});
        applied=null;
      } else sync();
    },
    dispose() {
      current=null;
      map.off("styledata",sync);
      map.off("idle",sync);
      map.off("click",click);
      for(const id of [...harnessLayerIds].reverse()) if(map.getLayer(id)) map.removeLayer(id);
      if(map.getSource(sourceId)) map.removeSource(sourceId);
    },
  };
}
