import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";
import type { AnchorKind, WorkingAnchor } from "./sp1Client";

export type Coord = [number, number];
export type DrawGeometryMode = "point" | "line" | "polygon";

export const ANCHOR_KIND_LABELS: Record<AnchorKind, string> = {
  gate: "出入口",
  courtyard: "院落空间",
  corridor: "步行通道",
  survey_point: "现场测点",
  locked: "锁定禁改区",
  work_point: "工作点",
  work_line: "工作线",
  work_polygon: "工作面",
};

export function drawModeForAnchorKind(kind: AnchorKind): DrawGeometryMode {
  if (kind === "gate" || kind === "survey_point" || kind === "work_point") return "point";
  if (kind === "work_line") return "line";
  return "polygon";
}

export function isFiniteCoord(pt: unknown): pt is Coord {
  return (
    Array.isArray(pt) &&
    pt.length === 2 &&
    typeof pt[0] === "number" &&
    typeof pt[1] === "number" &&
    Number.isFinite(pt[0]) &&
    Number.isFinite(pt[1]) &&
    pt[0] >= -180 &&
    pt[0] <= 180 &&
    pt[1] >= -90 &&
    pt[1] <= 90
  );
}

function orient(a: Coord, b: Coord, c: Coord): number {
  return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}

function onSegment(a: Coord, b: Coord, p: Coord): boolean {
  return (
    Math.min(a[0], b[0]) - 1e-12 <= p[0] &&
    p[0] <= Math.max(a[0], b[0]) + 1e-12 &&
    Math.min(a[1], b[1]) - 1e-12 <= p[1] &&
    p[1] <= Math.max(a[1], b[1]) + 1e-12
  );
}

export function segmentsIntersect(a1: Coord, a2: Coord, b1: Coord, b2: Coord): boolean {
  const o1 = orient(a1, a2, b1);
  const o2 = orient(a1, a2, b2);
  const o3 = orient(b1, b2, a1);
  const o4 = orient(b1, b2, a2);
  if ((o1 > 0 && o2 < 0 || o1 < 0 && o2 > 0) && (o3 > 0 && o4 < 0 || o3 < 0 && o4 > 0)) {
    return true;
  }
  if (Math.abs(o1) < 1e-12 && onSegment(a1, a2, b1)) return true;
  if (Math.abs(o2) < 1e-12 && onSegment(a1, a2, b2)) return true;
  if (Math.abs(o3) < 1e-12 && onSegment(b1, b2, a1)) return true;
  if (Math.abs(o4) < 1e-12 && onSegment(b1, b2, a2)) return true;
  return false;
}

export function hasPolygonSelfIntersection(vertices: Coord[]): boolean {
  const n = vertices.length;
  if (n < 3) return true;
  for (let i = 0; i < n; i++) {
    const a1 = vertices[i];
    const a2 = vertices[(i + 1) % n];
    if (Math.hypot(a2[0] - a1[0], a2[1] - a1[1]) < 1e-10) return true;
    for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;
      const b1 = vertices[j];
      const b2 = vertices[(j + 1) % n];
      if (segmentsIntersect(a1, a2, b1, b2)) return true;
    }
  }
  return false;
}

export function buildAnchorGeometry(
  mode: DrawGeometryMode,
  vertices: Coord[],
): { type: "Point" | "LineString" | "Polygon"; coordinates: unknown } {
  if (!vertices.every(isFiniteCoord)) {
    throw new Error("存在无效经纬度坐标。");
  }
  if (mode === "point") {
    if (vertices.length < 1) throw new Error("请先在地图点击落点。");
    return { type: "Point", coordinates: [vertices[0][0], vertices[0][1]] };
  }
  if (mode === "line") {
    if (vertices.length < 2) throw new Error("折线至少需要 2 个顶点。");
    for (let i = 0; i < vertices.length - 1; i++) {
      const a1 = vertices[i];
      const a2 = vertices[i + 1];
      if (Math.hypot(a2[0] - a1[0], a2[1] - a1[1]) < 1e-10) {
        throw new Error("折线存在相邻重合顶点。");
      }
      for (let j = i + 2; j < vertices.length - 1; j++) {
        if (segmentsIntersect(a1, a2, vertices[j], vertices[j + 1])) {
          throw new Error("折线自相交，请调整顶点。");
        }
      }
    }
    return { type: "LineString", coordinates: vertices.map(([x, y]) => [x, y]) };
  }
  if (vertices.length < 3) throw new Error("多边形至少需要 3 个顶点。");
  if (hasPolygonSelfIntersection(vertices)) {
    throw new Error("多边形存在自相交或重合边，请撤销后调整顶点。");
  }
  const ring = vertices.map(([x, y]) => [x, y]);
  ring.push([vertices[0][0], vertices[0][1]]);
  return { type: "Polygon", coordinates: [ring] };
}

export function extractEditableVertices(geometry: { type: string; coordinates: unknown }): Coord[] {
  if (geometry.type === "Point" && isFiniteCoord(geometry.coordinates)) {
    return [[geometry.coordinates[0], geometry.coordinates[1]]];
  }
  if (geometry.type === "LineString" && Array.isArray(geometry.coordinates)) {
    return (geometry.coordinates as unknown[]).filter(isFiniteCoord).map(([x, y]) => [x, y]);
  }
  if (geometry.type === "Polygon" && Array.isArray(geometry.coordinates) && Array.isArray(geometry.coordinates[0])) {
    const ring = (geometry.coordinates[0] as unknown[]).filter(isFiniteCoord);
    const open = ring.length > 1 && ring[0][0] === ring[ring.length - 1][0] && ring[0][1] === ring[ring.length - 1][1]
      ? ring.slice(0, -1)
      : ring;
    return open.map(([x, y]) => [x, y]);
  }
  return [];
}

export function moveVertexInGeometry(
  geometry: { type: string; coordinates: unknown },
  vertexIndex: number,
  nextCoord: Coord,
): { type: "Point" | "LineString" | "Polygon"; coordinates: unknown } {
  if (!isFiniteCoord(nextCoord)) throw new Error("目标顶点坐标无效。");
  const verts = extractEditableVertices(geometry);
  if (vertexIndex < 0 || vertexIndex >= verts.length) {
    throw new Error("顶点编号超出范围。");
  }
  const updated: Coord[] = verts.map((v, i) => (i === vertexIndex ? [nextCoord[0], nextCoord[1]] : v));
  const mode: DrawGeometryMode =
    geometry.type === "Point" ? "point" : geometry.type === "LineString" ? "line" : "polygon";
  return buildAnchorGeometry(mode, updated);
}

/** Fast equirectangular distance in metres for interactive client-side snap previews. */
export function approxDistanceMeters(a: Coord, b: Coord): number {
  const meanLatRad = (((a[1] + b[1]) / 2) * Math.PI) / 180;
  const dx = (b[0] - a[0]) * 111320 * Math.cos(meanLatRad);
  const dy = (b[1] - a[1]) * 110540;
  return Math.hypot(dx, dy);
}

export function snapPointLocally(
  pt: Coord,
  anchors: WorkingAnchor[],
  toleranceM: number,
): { coord: Coord; snapped: boolean; targetAnchorId?: string; distanceM?: number } {
  if (!isFiniteCoord(pt) || toleranceM <= 0) return { coord: pt, snapped: false };
  let bestDist = toleranceM + 1;
  let bestCoord: Coord | null = null;
  let bestId: string | undefined;
  for (const anc of anchors) {
    for (const v of extractEditableVertices(anc.geometry)) {
      const d = approxDistanceMeters(pt, v);
      if (d <= toleranceM && d < bestDist) {
        bestDist = d;
        bestCoord = v;
        bestId = anc.anchor_id;
      }
    }
  }
  if (bestCoord) {
    return { coord: bestCoord, snapped: true, targetAnchorId: bestId, distanceM: Math.round(bestDist * 100) / 100 };
  }
  return { coord: pt, snapped: false };
}

export function anchorsToOverlayCollection(
  anchors: WorkingAnchor[],
  options: {
    draftVertices?: Coord[];
    drawMode?: DrawGeometryMode;
    selectedAnchorId?: string;
    editingVertexIndex?: number | null;
    extraFeatures?: GeoJsonFeature[];
  } = {},
): GeoJsonFeatureCollection {
  const features: GeoJsonFeature[] = [];
  for (const anc of anchors) {
    features.push({
      type: "Feature",
      id: anc.anchor_id,
      geometry: anc.geometry as GeoJsonFeature["geometry"],
      properties: {
        feature_ref: anc.anchor_id,
        kind: anc.kind,
        label: anc.label,
        op: anc.kind === "locked" ? "discuss_removal" : anc.kind === "courtyard" ? "organize_courtyard" : "open_existing_gate",
        status: anc.properties?.verified === true ? "ok" : "insufficient_data",
      },
    });
  }
  if (options.selectedAnchorId) {
    const sel = anchors.find((a) => a.anchor_id === options.selectedAnchorId);
    if (sel) {
      extractEditableVertices(sel.geometry).forEach((coord, idx) => {
        features.push({
          type: "Feature",
          geometry: { type: "Point", coordinates: coord },
          properties: {
            feature_ref: `vtx_${idx}`,
            kind: "vertex_handle",
            status: options.editingVertexIndex === idx ? "blocked" : "ok",
          },
        });
      });
    }
  }
  const verts = options.draftVertices ?? [];
  if (verts.length > 0) {
    verts.forEach((coord, idx) => {
      features.push({
        type: "Feature",
        geometry: { type: "Point", coordinates: coord },
        properties: { feature_ref: `draft_pt_${idx}`, kind: "draft_vertex", status: "ok" },
      });
    });
    if (options.drawMode === "line" && verts.length >= 2) {
      features.push({
        type: "Feature",
        geometry: { type: "LineString", coordinates: verts },
        properties: { feature_ref: "draft_preview", kind: "draft_line", status: "ok" },
      });
    } else if (options.drawMode === "polygon" && verts.length >= 3 && !hasPolygonSelfIntersection(verts)) {
      features.push({
        type: "Feature",
        geometry: { type: "Polygon", coordinates: [[...verts, verts[0]]] },
        properties: { feature_ref: "draft_preview", kind: "draft_polygon", status: "ok" },
      });
    }
  }
  if (options.extraFeatures?.length) {
    features.push(...options.extraFeatures);
  }
  return { type: "FeatureCollection", features };
}

export interface ClientDraftHistory<T> {
  past: T[];
  present: T;
  future: T[];
}

export function createDraftHistory<T>(initial: T): ClientDraftHistory<T> {
  return { past: [], present: initial, future: [] };
}

export function pushDraftHistory<T>(state: ClientDraftHistory<T>, next: T): ClientDraftHistory<T> {
  return { past: [...state.past.slice(-30), state.present], present: next, future: [] };
}

export function undoDraftHistory<T>(state: ClientDraftHistory<T>): ClientDraftHistory<T> {
  if (!state.past.length) return state;
  const previous = state.past[state.past.length - 1];
  return {
    past: state.past.slice(0, -1),
    present: previous,
    future: [state.present, ...state.future],
  };
}

export function redoDraftHistory<T>(state: ClientDraftHistory<T>): ClientDraftHistory<T> {
  if (!state.future.length) return state;
  const next = state.future[0];
  return {
    past: [...state.past, state.present],
    present: next,
    future: state.future.slice(1),
  };
}

export type VertexClickDecision =
  | { kind: "select_vertex"; index: number }
  | { kind: "move_vertex"; index: number }
  | { kind: "ignore" };

/**
 * Pure disambiguator between selecting a vertex handle vs moving the currently active vertex.
 * Prevents the dual map.on("click") race where clicking a different vertex handle also moved
 * the previously active vertex onto the clicked coordinate in the same event tick.
 */
export function resolveVertexClickAction(params: {
  suppressedByPick: boolean;
  hitFeatureRefs: string[];
  editingVertexIndex: number | null;
  clickCoord: Coord;
  selectedVertices: Coord[];
  vertexHitRadiusM?: number;
}): VertexClickDecision {
  for (const ref of params.hitFeatureRefs) {
    if (ref.startsWith("vtx_")) {
      const idx = Number(ref.slice(4));
      if (Number.isInteger(idx) && idx >= 0 && idx < params.selectedVertices.length) {
        return { kind: "select_vertex", index: idx };
      }
    }
  }
  if (params.suppressedByPick) {
    return { kind: "ignore" };
  }
  if (params.editingVertexIndex === null) {
    return { kind: "ignore" };
  }
  const radius = params.vertexHitRadiusM ?? 1.5;
  if (radius > 0 && isFiniteCoord(params.clickCoord)) {
    for (let idx = 0; idx < params.selectedVertices.length; idx++) {
      if (idx === params.editingVertexIndex) continue;
      if (approxDistanceMeters(params.clickCoord, params.selectedVertices[idx]) <= radius) {
        return { kind: "select_vertex", index: idx };
      }
    }
  }
  return { kind: "move_vertex", index: params.editingVertexIndex };
}

export interface SafeSplitEnvelope {
  revision: number;
  anchor_id?: string;
}

export interface SafeSplitResult<TEnv extends SafeSplitEnvelope> {
  envelope: TEnv;
  createdIds: string[];
  originalRemoved: boolean;
  warning?: string;
}

/**
 * Safer create-first polygon split: validates all parts before mutating, creates every split part
 * before removing the original polygon, and rolls back created parts if any creation step fails.
 */
export async function executeSafePolygonSplit<TEnv extends SafeSplitEnvelope>(params: {
  originalAnchorId: string;
  initialRevision?: number;
  parts: Array<{ geometry: { type: string; coordinates: unknown } }>;
  removeOriginal: boolean;
  createPart: (geometry: { type: string; coordinates: unknown }, partIndex: number, expectedRevision?: number) => Promise<TEnv>;
  deleteAnchor: (anchorId: string, expectedRevision?: number) => Promise<TEnv>;
}): Promise<SafeSplitResult<TEnv>> {
  if (!Array.isArray(params.parts) || params.parts.length < 2) {
    throw new Error("分割结果不足 2 块，已取消操作，原多边形保持完整。");
  }
  for (const part of params.parts) {
    if (
      !part?.geometry ||
      (part.geometry.type !== "Polygon" && part.geometry.type !== "MultiPolygon") ||
      !part.geometry.coordinates
    ) {
      throw new Error("分割结果包含无效多边形几何，已取消操作，原多边形保持完整。");
    }
  }

  let latestEnv: TEnv | null = null;
  let currentRevision = params.initialRevision;
  const createdIds: string[] = [];

  try {
    for (let i = 0; i < params.parts.length; i++) {
      const next = await params.createPart(params.parts[i].geometry, i, currentRevision);
      latestEnv = next;
      currentRevision = next.revision;
      if (next.anchor_id) createdIds.push(next.anchor_id);
    }
  } catch (err) {
    let rolledBack = 0;
    for (let i = createdIds.length - 1; i >= 0; i--) {
      try {
        const rb = await params.deleteAnchor(createdIds[i], currentRevision);
        currentRevision = rb.revision;
        rolledBack += 1;
      } catch {
        // Best-effort rollback for remaining partial split parts.
      }
    }
    const detail = err instanceof Error ? err.message : "写入分块失败";
    throw new Error(
      `多边形分割中止（${detail}），已自动回滚 ${rolledBack}/${createdIds.length} 个临时分块，原多边形未删除。`,
    );
  }

  if (!latestEnv) {
    throw new Error("未生成有效分块。");
  }

  if (!params.removeOriginal) {
    return { envelope: latestEnv, createdIds, originalRemoved: false };
  }

  try {
    const afterDelete = await params.deleteAnchor(params.originalAnchorId, currentRevision);
    return { envelope: afterDelete, createdIds, originalRemoved: true };
  } catch (err) {
    const detail = err instanceof Error ? err.message : "移除原多边形失败";
    return {
      envelope: latestEnv,
      createdIds,
      originalRemoved: false,
      warning: `已安全创建 ${createdIds.length} 个新分块，但移除原多边形失败（${detail}），请人工核对后决定是否删除原面。`,
    };
  }
}
