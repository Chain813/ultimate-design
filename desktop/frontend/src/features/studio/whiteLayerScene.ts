import type { LayerStyle } from "../../components/projectLayers/useProjectLayers";

const roles = ["boundary", "buildings", "roads", "water"] as const;
export type WhiteRole = typeof roles[number];
export type WhiteMask = Record<WhiteRole, boolean>;
export type WhiteScene = {
  revision: number;
  include_osm_context: boolean;
  overrides: WhiteMask;
};
export type WhiteReceipt = WhiteScene & {
  supported: WhiteMask;
  available: WhiteMask;
  effective: WhiteMask;
  source: Record<WhiteRole, string | null>;
  data_revision: number;
  geometry_sha256: string;
  sha256: string;
  token?: string | null;
};

export function projectMask(layers: LayerStyle[]): WhiteMask {
  return Object.fromEntries(roles.map(id => [id, layers.find(row => row.id === id)?.visible === true])) as WhiteMask;
}

export function validRevision(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0;
}
const digest = (value: unknown) => typeof value === "string" && /^[0-9a-f]{64}$/i.test(value);

// An old sidecar ignores unknown request fields. Require a complete response before
// enabling any switches, and check the exact preview again just before generation.
export function verifiedScene(
  res: any, requested: WhiteScene, lineArt: boolean, width: number, height: number,
  expected?: WhiteReceipt, expectedOutline = false,
): WhiteReceipt {
  const scene: WhiteReceipt = res?.scene;
  if (!scene || scene.revision !== requested.revision ||
      scene.include_osm_context !== requested.include_osm_context ||
      !validRevision(scene.data_revision) || !digest(scene.sha256) || !digest(scene.geometry_sha256) ||
      (res.width ?? res.metadata?.width) !== width || (res.height ?? res.metadata?.height) !== height ||
      (res.draw_selection_outline ?? res.metadata?.draw_selection_outline) !== expectedOutline ||
      !Number.isSafeInteger(res.bldg_count) || res.bldg_count < 0 ||
      roles.some(id =>
        scene.overrides?.[id] !== requested.overrides[id] ||
        scene.supported?.[id] !== !(lineArt && id === "water") ||
        typeof scene.available?.[id] !== "boolean" ||
        (scene.source?.[id] !== null && typeof scene.source?.[id] !== "string") ||
        scene.effective?.[id] !== (requested.overrides[id] && scene.supported[id] && scene.available[id])
      ) ||
      (res.bldg_count > 0 && (!scene.effective.buildings || typeof scene.token !== "string" || !scene.token.trim())) ||
      (res.bldg_count === 0 && scene.token != null)) {
    throw new Error("底图图层或版本未确认，请重载工程图层后重试。");
  }
  if (expected && (scene.data_revision !== expected.data_revision || scene.sha256 !== expected.sha256 ||
      scene.geometry_sha256 !== expected.geometry_sha256 ||
      roles.some(id => scene.effective[id] !== expected.effective[id] || scene.available[id] !== expected.available[id]
        || scene.source[id] !== expected.source[id]) ||
      !scene.token || !res.bldg_count)) {
    throw new Error("底图已变化，请重新预览并确认。");
  }
  return scene;
}
