import { useLayoutEffect, useMemo, useSyncExternalStore } from "react";
import { GeoJsonLayer } from "@deck.gl/layers";
import { apiGet, apiPost, apiUpload } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";

const URL = "/api/v1/project-overlays";
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const kinds = new Set(["Point","LineString","Polygon","MultiPoint","MultiLineString","MultiPolygon"]);

export type OverlayRow = {
  id: string; name: string; feature_count: number; geometry_types: string[];
  bbox: [number, number, number, number];
  order: number; visible: boolean; color: string; opacity: number;
};
type Snapshot = { project_id: string; revision: number; layers: OverlayRow[] };
type FeaturePacket = { project_id: string; revision: number; id: string; geojson: GeoJsonFeatureCollection };
type Change = Partial<Pick<OverlayRow, "visible" | "color" | "opacity">>;
type View = {
  saved: Snapshot | null; layers: OverlayRow[]; shapes: Map<string, GeoJsonFeatureCollection>;
  phase: "loading" | "ready" | "saving" | "error"; error: string;
};

function style({ id, visible, order, color, opacity }: OverlayRow) {
  return { id, visible, order, color, opacity };
}

function valid(row: OverlayRow) {
  return typeof row.visible === "boolean" && typeof row.color === "string" && /^#[0-9a-f]{6}$/i.test(row.color)
    && Number.isFinite(row.opacity) && row.opacity >= 0 && row.opacity <= 1;
}

function checked(id: string, data: Snapshot) {
  if (data?.project_id !== id || !Number.isSafeInteger(data.revision) || data.revision < 0 ||
      !Array.isArray(data.layers) || data.layers.length > 16 ||
      new Set(data.layers.map(row => row.id)).size !== data.layers.length) throw Error();
  data.layers.forEach((row, i) => {
    const [w,s,e,n] = row.bbox;
    if (typeof row.id !== "string" || !uuid.test(row.id) || row.order !== i || !valid(row) ||
        !Number.isSafeInteger(row.feature_count) || row.feature_count < 1 || row.feature_count > 5000 ||
        typeof row.name !== "string" || !Array.isArray(row.geometry_types) ||
        !row.geometry_types.length || !row.geometry_types.every(k => kinds.has(k)) ||
        !Array.isArray(row.bbox) || row.bbox.length !== 4 || !row.bbox.every(Number.isFinite) ||
        w < -180 || e > 180 || s < -90 || n > 90 || w > e || s > n) throw Error();
  });
  return data;
}

const shown = (row: OverlayRow) => row.visible && row.opacity > 0;
const dirty = (view: View) => !!view.saved &&
  JSON.stringify(view.saved.layers.map(style)) !== JSON.stringify(view.layers.map(style));

// A session lives for one mounted project only. Its old promises and event handlers
// cannot be reused after a switch, including a rapid A → B → A.
class Overlays {
  private listeners = new Set<() => void>();
  private epoch = 0;
  private active = false;
  private view: View = { saved: null, phase: "loading", layers: [], shapes: new Map(), error: "" };

  constructor(private projectId: string) {}
  get = () => this.view;
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => { this.listeners.delete(fn); };
  };
  private publish(next: View) {
    this.view = next;
    this.listeners.forEach(fn => fn());
  }

  open() {
    this.active = true;
    void this.sync(this.view, "open");
    return () => { this.active = false; this.epoch++; };
  }

  async sync(view: View, op: "open" | "reload" | "save" | "upload" | "preview", file?: File, draft?: OverlayRow[]) {
    if (!this.active || this.view !== view) return;
    const writing = op === "save" || op === "upload";
    if (op !== "open" && view.phase !== "ready" && !(op === "reload" && view.phase === "error")) return;
    if (op === "upload" && (dirty(view) || view.layers.length >= 16)) return;
    if (op === "save" && !dirty(view)) return;
    if (op === "upload" && (!(file instanceof File) || !/\.(geojson|json|zip)$/i.test(file.name)
        || file.size <= 0 || file.size > 4 * 1024 * 1024)) {
      this.publish({...view,error:"请选择不超过 4 MiB 的非空 GeoJSON 或 Shapefile ZIP。"});
      return;
    }

    const project_id = this.projectId;
    const revision = view.saved?.revision ?? 0;
    const ticket = ++this.epoch;
    let loaded = false;
    try {
      if (op !== "preview") this.publish({...view,phase:writing ? "saving" : "loading",error:""});
      let packet: Snapshot;
      if (op === "upload" && file) {
        const form = new FormData();
        form.set("project_id",project_id);
        form.set("revision",String(revision));
        form.set("file",file);
        packet = await apiUpload<Snapshot>(URL+"/upload",form);
      } else if (op === "save") {
        packet = await apiPost<Snapshot>(URL+"/styles",{project_id,revision,layers:view.layers.map(style)});
      } else if (op === "preview" && view.saved) {
        packet = view.saved;
      } else {
        packet = await apiGet<Snapshot>(URL,{project_id});
      }
      if (ticket !== this.epoch) return;
      const saved = checked(project_id,packet);
      if (writing && saved.revision !== revision + 1) throw Error();
      if (op === "save" && JSON.stringify(saved.layers.map(style)) !== JSON.stringify(view.layers.map(style))) throw Error();
      if (op === "upload" && (saved.layers.length !== view.layers.length + 1 ||
          view.layers.some((row,i) => saved.layers[i+1].id !== row.id))) throw Error();
      if (op === "open" && dirty(view) && saved.revision !== revision) throw Error();
      loaded = true;
      const layers = draft ?? (op === "open" && dirty(view) ? view.layers : saved.layers);
      const shapes = op === "preview" ? new Map(view.shapes) : new Map<string, GeoJsonFeatureCollection>();
      // Do not read hidden data. Never give Deck a URL or an unscoped cached feature collection.
      for (const row of layers) {
        if (!shown(row) || shapes.has(row.id)) continue;
        if (op === "preview") this.publish({...view,phase:"loading",error:""});
        const detail = await apiGet<FeaturePacket>(URL+"/"+row.id,{project_id,revision:saved.revision});
        if (ticket !== this.epoch) return;
        if (detail?.project_id !== project_id || detail.revision !== saved.revision || detail.id !== row.id ||
            detail.geojson?.type !== "FeatureCollection" || !Array.isArray(detail.geojson.features) ||
            detail.geojson.features.length !== row.feature_count || !detail.geojson.features.every(f =>
              f?.type === "Feature" && row.geometry_types.includes(f.geometry?.type)
              && Array.isArray(f.geometry?.coordinates))) throw Error();
        shapes.set(row.id,detail.geojson);
      }
      this.publish({saved,layers,shapes,phase:"ready",error:""});
    } catch (cause) {
      if (ticket !== this.epoch) return;
      if (op === "upload" && !loaded && cause instanceof Error && cause.message.startsWith("Shapefile：")) {
        this.publish({...view,error:cause.message});
        return;
      }
      const error = writing
        ? loaded ? "已保存，但载入图形失败，请重载核对。" : "保存未确认，请先重载核对工程、版本和文件格式。"
        : "图层或工程版本不匹配，未显示叠加数据。请重载核对。";
      this.publish({...view,shapes:new Map(),phase:"error",error});
    }
  }
}

export function useProjectOverlays(projectId: string, enabled: boolean) {
  const store = useMemo(() => new Overlays(projectId), [projectId]);
  const view = useSyncExternalStore(store.subscribe,store.get,store.get);
  useLayoutEffect(() => { if (enabled && projectId) return store.open(); },[store,enabled,projectId]);
  const { saved, layers, phase, error, shapes } = view;
  const editable = enabled && phase === "ready" && !!saved;
  const changed = dirty(view);
  function patch(id: string, updates: Change) {
    if (!editable) return;
    const next = layers.map(row => {
      const value = { ...row, ...updates };
      return row.id === id && valid(value) ? value : row;
    });
    void store.sync(view,"preview",undefined,next);
  }
  function move(id: string, step: -1 | 1) {
    const i = layers.findIndex(row => row.id === id), j = i + step;
    if (!editable || i < 0 || !layers[j]) return;
    const next = layers.slice();
    next[i] = {...layers[j], order:i};
    next[j] = {...layers[i], order:j};
    void store.sync(view,"preview",undefined,next);
  }
  return {
    projectId, revision:saved?.revision ?? null, layers, phase, error, editable, dirty:changed,
    canSave:editable && changed, canUpload:editable && !changed && layers.length < 16,
    patch,move,save:()=>store.sync(view,"save"),reload:()=>store.sync(view,"reload"),
    upload:(file: File)=>store.sync(view,"upload",file),
    shapes,
  };
}

export function overlayDeckLayers(model: ReturnType<typeof useProjectOverlays>) {
  return [...model.layers].reverse().flatMap(row => {
    const data = model.shapes.get(row.id);
    if (!shown(row) || !data || model.revision === null) return [];
    const n = parseInt(row.color.slice(1),16);
    const rgb: [number,number,number] = [n >> 16,(n >> 8) & 255,n & 255];
    return [new GeoJsonLayer({
      id:"ud-file-"+model.projectId+":"+model.revision+":"+row.id,
      data:data as any, pickable:false, filled:true, stroked:true, pointType:"circle",
      getFillColor:[...rgb,105], getLineColor:[...rgb,235], opacity:row.opacity,
      lineWidthMinPixels:2, pointRadiusMinPixels:4,
    })];
  });
}
