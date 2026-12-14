import type { Map } from "maplibre-gl";
import type { ProjectViewport } from "../types/api";

type Point = [number, number];
type Bounds = [number, number, number, number];

export function projectFrame(id: string, view: ProjectViewport | null) {
  if (!id || view?.project_id !== id) return null;
  const {fit_source: source, fit_revision: revision, fit_bbox: bounds} = view;
  if (source === "empty" && bounds == null) {
    const {nav_center: center, nav_zoom: zoom} = view;
    if (Array.isArray(center) && center.length === 2 && center.every(Number.isFinite) &&
        Math.abs(center[0]) <= 180 && Math.abs(center[1]) <= 85.052 &&
        typeof zoom === "number" && zoom >= 1 && zoom <= 12) {
      // Navigation is not geometry: it cannot enable study tools, shading, or an analysis.
      return {id, token: JSON.stringify(["nav", center, zoom]), bounds: null, nav: {center, zoom}};
    }
    return {id, token: "empty", bounds: null};
  }
  if (source !== "layers" && !(source === "boundary" && revision)) return null;
  if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite)) return null;
  const [w,s,e,n] = bounds;
  if (w < -180 || e > 180 || s < -90 || n > 90 || w > e || s > n) return null;
  return {id, token: JSON.stringify([source,revision,bounds]), bounds};
}
type Frame = NonNullable<ReturnType<typeof projectFrame>>;
const key = (frame:Frame) => "ud.camera.v1." + frame.id;

// Display preferences stay on this device and never become a GIS boundary.
export function remember(map: Map, frame: Frame) {
  if (!frame.bounds) return;
  try {
    localStorage.setItem(key(frame), JSON.stringify({
      token:frame.token, center:map.getCenter().wrap().toArray(),
      zoom:map.getZoom(), pitch:map.getPitch(), bearing:map.getBearing(),
    }));
  } catch { /* storage may be unavailable */ }
}

export function locate(map:Map, frame:Frame, resume:boolean, pitch:number) {
  map.stop();
  if (!frame.bounds) return map.jumpTo({
    center: frame.nav?.center ?? [0,0], zoom: frame.nav?.zoom ?? 1, pitch: 0, bearing: 0,
  });
  if (resume) {
    try {
      const {token,center,zoom,pitch,bearing} = JSON.parse(localStorage.getItem(key(frame)) || "{}");
      if (token === frame.token && Array.isArray(center) && center.length === 2 &&
          [...center,zoom,pitch,bearing].every(Number.isFinite) &&
          Math.abs(center[0]) <= 180 && Math.abs(center[1]) <= 85.052 && Math.abs(bearing) <= 180 &&
          zoom >= map.getMinZoom() && zoom <= map.getMaxZoom() && pitch >= 0 && pitch <= map.getMaxPitch()) {
        return map.jumpTo({center:center as Point, zoom,pitch,bearing});
      }
    } catch { /* invalid or unavailable storage: fit the actual geometry */ }
  }
  const [w,s,e,n] = frame.bounds;
  const bearing = pitch ? -14 : 0;
  if (w === e && s === n) return map.jumpTo({center:[w,s],zoom:16,pitch,bearing});
  // MapLibre already subtracts the sidebar and inspector set via map.setPadding.
  const {left=0,right=0,top=0,bottom=0} = map.getPadding();
  const {clientWidth,clientHeight} = map.getContainer();
  const margin = pitch ? 0.15 : 0.07;
  const x = Math.max(0,clientWidth-left-right)*margin, y = Math.max(0,clientHeight-top-bottom)*margin;
  return map.fitBounds([w,s,e,n] as Bounds, {
    padding:{left:x,right:x,top:y,bottom:y}, pitch,bearing,duration:0,maxZoom:17,
  });
}

export function boundaryUpload(id:string, points:Point[]) {
  const ring = points.slice();
  if (new Set(points.map(p=>p.join(","))).size < 3) throw Error("请至少选择三个不同的顶点。");
  if (ring[0].join(",") !== ring[ring.length-1].join(",")) ring.push(ring[0]);
  const form = new FormData();
  form.set("project_id",id);
  form.set("layer_type","boundary");
  form.set("file",new Blob([JSON.stringify({type:"Polygon", coordinates:[ring]})],
    {type:"application/geo+json"}),"study-boundary.geojson");
  return form;
}
