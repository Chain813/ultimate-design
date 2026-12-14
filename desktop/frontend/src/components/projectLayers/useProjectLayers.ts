import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { apiGet, apiPost } from "../../services/apiClient";
import type { LayerKey } from "../SpatialMap3D";

const URL = "/api/v1/project-layers";
const ids: readonly LayerKey[] = ["boundary", "plots", "buildings", "syntax", "landuse", "roads", "rails", "water", "gvi", "poi", "traffic"];
const overlays = new Set<LayerKey>(["boundary", "plots", "gvi", "poi", "traffic"]);
const hex = /^#[\da-f]{6}$/i;
export const isOverlay = (key: LayerKey) => overlays.has(key);
export type LayerStyle = { id: LayerKey; visible: boolean; order: number; color: string | null; opacity: number };
type Change = Partial<Pick<LayerStyle, "visible" | "color" | "opacity">>;
type LayerSource = { source_key: string; status: "loaded" | "empty" | "missing" | "unknown"; record_count: number | null };
type Snapshot = { project_id: string; revision: number; layers: LayerStyle[]; sources: Record<LayerKey, LayerSource> };
type Session = {
  snapshot?: Snapshot; draft?: LayerStyle[];
  phase: "loading" | "ready" | "saving" | "error";
  error?: string;
};
const initial: Session = { phase: "loading" };
const defaults = (): LayerStyle[] => ids.map((id, order) => ({
  id, order, visible: !["gvi", "poi", "traffic"].includes(id), color: null, opacity: 1,
}));

function valid(layer: LayerStyle) {
  return ids.includes(layer?.id) && typeof layer.visible === "boolean"
    && (layer.color === null || (typeof layer.color === "string" && hex.test(layer.color)))
    && Number.isFinite(layer.opacity) && layer.opacity >= 0 && layer.opacity <= 1;
}

function checked(projectId: string, data: Snapshot) {
  const layers = Array.isArray(data?.layers) ? [...data.layers].sort((a,b) => a.order - b.order) : [];
  if (!projectId || data?.project_id !== projectId || !Number.isSafeInteger(data.revision) || data.revision < 0
    || layers.length !== ids.length || !layers.every((row, i) => valid(row) && row.order === i)
    || new Set(layers.map((row) => row.id)).size !== ids.length
    || !ids.every((id) => data.sources?.[id])) {
    throw new Error("工程或图层配置不匹配。");
  }
  return { ...data, layers };
}

function equal(a: LayerStyle[], b: LayerStyle[]) {
  return a.length === b.length && a.every((row, i) => row.id === b[i].id && row.visible === b[i].visible
    && row.order === b[i].order && row.color === b[i].color && row.opacity === b[i].opacity);
}

export function useProjectLayers(projectId: string, mvtRevision: number, enabled: boolean,
  preset?: Partial<Record<LayerKey, boolean>>) {
  // The map stays mounted across workspaces. Scope pending previews AND responses to the project.
  const [sessions, setSessions] = useState(() => new Map<string, Session>());
  const requests = useRef(new Map<string, symbol>());
  const writing = useRef(new Set<string>());
  const active = useRef("");
  useLayoutEffect(() => {
    active.current = enabled ? projectId : "";
    return () => { active.current = ""; };
  }, [enabled, projectId]);
  const change = useCallback((fn: (old: Session) => Session) => {
    setSessions((all) => new Map(all).set(projectId, fn(all.get(projectId) ?? initial)));
  }, [projectId]);
  const session = sessions.get(projectId) ?? initial;
  const currentSession = useRef(session);
  useLayoutEffect(() => { currentSession.current = session; }, [session]);
  const { snapshot, draft, phase, error } = session;
  const revision = snapshot?.revision ?? null;
  // Until the first deliberate save, a studio preset is a preview, not a project preference.
  const mask = ids.map((id) => preset?.[id] === undefined ? "-" : preset[id] ? "1" : "0").join("");
  const base = useMemo(() => {
    if (!snapshot) return [];
    if (snapshot.revision !== 0) return snapshot.layers;
    return snapshot.layers.map((row) => {
      const value = mask[ids.indexOf(row.id)];
      return value === "-" ? row : { ...row, visible: value === "1" };
    });
  }, [snapshot, mask]);
  const layers = draft ?? base;

  const load = useCallback(async (discard: boolean) => {
    if (!projectId || active.current !== projectId || writing.current.has(projectId)) return;
    const token = Symbol();
    requests.current.set(projectId, token);
    change((prev) => ({ ...prev, phase: "loading", error: undefined }));
    try {
      const fresh = checked(projectId, await apiGet<Snapshot>(URL, { project_id: projectId }));
      if (requests.current.get(projectId) !== token) return;
      change((prev) => {
        if (!discard && prev.draft && prev.snapshot?.revision !== fresh.revision) {
          return { ...prev, phase: "error", error: "工程图层已在别处更改，已保留本地预览。请重载后再编辑。" };
        }
        return { snapshot: fresh, draft: discard ? undefined : prev.draft, phase: "ready" };
      });
    } catch {
      if (requests.current.get(projectId) === token)
        change((prev) => ({ ...prev, phase: "error", error: "图层配置读取失败。请核对当前工程并重载。" }));
    }
  }, [projectId, change]);

  useEffect(() => { if (enabled) void load(false); }, [enabled, load, mvtRevision]);

  const editable = enabled && phase === "ready" && !!snapshot;
  function edit(fn: (items: LayerStyle[]) => LayerStyle[]) {
    if (!editable || active.current !== projectId || writing.current.has(projectId)) return;
    change((prev) => {
      if (prev.phase !== "ready" || prev.snapshot !== snapshot) return prev;
      const next = fn(prev.draft ?? base);
      return { ...prev, draft: equal(next, base) ? undefined : next };
    });
  }
  function patch(id: LayerKey, style: Change) {
    edit((rows) => rows.map((row) => {
      const updated = { ...row, ...style };
      return row.id === id && valid(updated) ? updated : row;
    }));
  }
  function move(id: LayerKey, step: -1 | 1) {
    edit((rows) => {
      const index = rows.findIndex((row) => row.id === id);
      if (index === -1) return rows;
      let other = index + step;
      while (rows[other] && isOverlay(rows[other].id) !== isOverlay(id)) other += step;
      if (!rows[other]) return rows;
      const result = rows.slice();
      result[index] = { ...rows[other], order: index };
      result[other] = { ...rows[index], order: other };
      return result;
    });
  }

  const canSave = editable && (!!draft || revision === 0);
  async function save() {
    if (!canSave || !snapshot || currentSession.current !== session
      || active.current !== projectId || writing.current.has(projectId)) return;
    writing.current.add(projectId);
    requests.current.delete(projectId);
    change((prev) => ({ ...prev, phase: "saving" }));
    // Never send read-only provenance or any other response metadata back to the API.
    const payload = { project_id: projectId, revision: snapshot.revision,
      layers: layers.map(({id, order, visible, color, opacity}) => ({id, order, visible, color, opacity})) };
    try {
      const saved = checked(projectId, await apiPost<Snapshot>(URL, payload));
      if (saved.revision <= snapshot.revision || !equal(saved.layers, payload.layers)) throw new Error("保存未确认");
      change(() => ({ snapshot: saved, phase: "ready" }));
    } catch {
      // A 409, damaged store, or lost response must never trigger a blind second POST.
      change((prev) => ({ ...prev, draft: layers, phase: "error",
        error: "保存未确认，可能有版本冲突。已保留本地预览，请核对工程并重载。" }));
    } finally {
      writing.current.delete(projectId);
    }
  }

  return {
    projectId, revision, layers, sources: snapshot?.sources, phase, error, dirty: !!draft, editable, canSave,
    patch, move, reset: () => edit(defaults), save, reload: () => load(true),
  };
}
