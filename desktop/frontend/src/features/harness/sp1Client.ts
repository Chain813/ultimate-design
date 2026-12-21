import { apiDelete, apiGet, apiPost, apiPut } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";

export const sp1Base = "/api/v1/harness-sp1";

export type AnchorKind =
  | "gate"
  | "courtyard"
  | "corridor"
  | "survey_point"
  | "locked"
  | "work_point"
  | "work_line"
  | "work_polygon";

export type SnapLayer = "boundary" | "roads" | "buildings" | "anchors";

export type SpatialOpName =
  | "measure"
  | "buffer"
  | "clip"
  | "overlay"
  | "dissolve"
  | "spatial_join_nearest"
  | "aggregate_stats"
  | "split_polygon"
  | "merge_polygons"
  | "check_offset"
  | "shortest_walk"
  | "screen_crs";

export interface WorkingAnchor {
  anchor_id: string;
  kind: AnchorKind;
  label: string;
  geometry: { type: string; coordinates: unknown };
  properties: Record<string, unknown>;
  boundary_revision?: string | null;
  project_version?: number | null;
  updated_at: string;
  created_at: string;
}

export interface AnchorStateEnvelope {
  project_id: string;
  revision: number;
  max_revision: number;
  can_undo: boolean;
  can_redo: boolean;
  items: WorkingAnchor[];
  anchor_id?: string;
  deleted_anchor_id?: string;
}

export interface SnapResult {
  status: string;
  reason_code: string;
  geometry: { type: string; coordinates: unknown };
  snapped_count: number;
  total_vertices: number;
  tolerance_m: number;
  analysis_crs?: string;
  details: Array<{ vertex_index: number; mode: string; layer: string; distance_m: number }>;
}

export interface DraftBuilding {
  feature_ref: string;
  source_bldg_id: string;
  kind: "building";
  label: string;
  area_m2: number;
  crosses_boundary: boolean;
  is_historical_hint: boolean;
  locked: boolean;
  verified: boolean;
  protection_status: string;
  review_status: string;
  source_layer: string;
  geometry: { type: string; coordinates: unknown };
}

export interface DraftAnchor {
  feature_ref: string;
  anchor_id?: string;
  kind: "gate" | "courtyard" | "corridor";
  label: string;
  verified: boolean;
  access: string;
  open_conditions?: unknown;
  review_status: string;
  source_layer: string;
  geometry: { type: string; coordinates: unknown };
}

export interface DraftEdge {
  edge_ref: string;
  from_ref: string;
  to_ref: string;
  length_m: number;
  label: string;
  access_status: string;
  open_conditions?: unknown;
  review_status: string;
  source_layer: string;
  geometry: { type: string; coordinates: unknown };
}

export interface DraftCandidate {
  ref: string;
  mode: "reuse" | "new";
  label: string;
  parcel_ref: string;
  proposed_walk_m: number;
  area_m2: number;
  allowed: boolean;
  verified: boolean;
  source_layer: string;
}

export interface DraftFacility {
  ref: string;
  node_ref: string;
  label: string;
  category: string;
  snap_distance_m: number;
  verified: boolean;
  source_layer: string;
}

export interface DraftOrigin {
  ref: string;
  node_ref: string;
  label: string;
  snap_distance_m: number;
  verified: boolean;
  source_layer: string;
}

export interface ProjectDraft {
  status: string;
  project_id: string;
  project_version: number;
  boundary_revision: string;
  boundary: { type: string; coordinates: unknown };
  analysis_crs: string;
  crs_screen: {
    status: string;
    reason_code: string;
    valid_count: number;
    invalid_count: number;
    issues: string[];
    notice: string;
  };
  layer_counts: Record<string, number>;
  working_anchor_count: number;
  gaps: string[];
  notice: string;
  r0_draft: {
    buildings: DraftBuilding[];
    anchors: DraftAnchor[];
    walk_network: {
      crs: string;
      nodes: Array<{ node_ref: string; level: number; geometry: { type: string; coordinates: unknown } }>;
      edges: DraftEdge[];
      barriers: unknown[];
    };
    suggested_walk_request: { start_ref: string; end_ref: string; time: string } | null;
  };
  r1_draft: {
    profile: { time: string; speed_mps: number; minutes: number; user_group: string };
    walk_network: { nodes: unknown[]; edges: DraftEdge[]; barriers: unknown[] };
    origins: DraftOrigin[];
    facilities: DraftFacility[];
    candidates: DraftCandidate[];
    locked: unknown[];
  };
}

export interface SpatialOpResult {
  op?: string;
  op_id?: string;
  status: string;
  reason_code: string;
  operator_rev?: string;
  analysis_crs?: string | null;
  tolerance_m?: number;
  saved_anchor_id?: string | null;
  total_area_m2?: number;
  total_length_m?: number;
  before_area_m2?: number;
  after_area_m2?: number;
  merged_area_m2?: number;
  part_count?: number;
  group_count?: number;
  zone_count?: number;
  coverage?: { total: number; matched: number; excluded: number };
  zones?: Array<Record<string, unknown>>;
  items?: Array<Record<string, unknown>>;
  matched?: Array<Record<string, unknown>>;
  issues?: string[];
  median_shift_m?: number;
  notice?: string;
  features?: GeoJsonFeatureCollection;
  geometry?: { type: string; coordinates: unknown };
}

export interface SpatialOpLogItem {
  op_id: string;
  op_name: string;
  params: Record<string, unknown>;
  analysis_crs?: string | null;
  operator_rev: string;
  status: string;
  reason_code: string;
  summary: Record<string, unknown>;
  saved_anchor_id?: string | null;
  created_at: string;
}

export interface ProposalTreeNode {
  node_id: string;
  parent_node_id?: string | null;
  skill_id: string;
  run_ref: string;
  title: string;
  branch_label: string;
  snapshot_digest: string;
  boundary_revision?: string | null;
  project_version?: number | null;
  origin: "human" | "ai" | "ai_edited";
  status: string;
  metrics: Record<string, unknown>;
  payload: Record<string, unknown>;
  created_at: string;
  stale: boolean;
}

export interface TreeCompareResult {
  status: string;
  comparable: boolean;
  skill_id: string;
  snapshot_digest: string;
  boundary_revision?: string | null;
  left: Pick<ProposalTreeNode, "node_id" | "title" | "branch_label" | "origin" | "status" | "created_at" | "metrics">;
  right: Pick<ProposalTreeNode, "node_id" | "title" | "branch_label" | "origin" | "status" | "created_at" | "metrics">;
  metric_diffs: Array<{ metric: string; left: number | null; right: number | null; delta: number | null }>;
  action_summary: { left_count: number; right_count: number; shared_exact_count: number };
}

export const extractProjectDraft = (body: {
  project_id: string;
  project_version: number;
  boundary_revision: string;
}) => apiPost<ProjectDraft>(sp1Base + "/draft/extract", body);

export const compileR0Draft = (body: {
  project_id: string;
  project_version: number;
  boundary_revision: string;
  review: Record<string, unknown>;
}) =>
  apiPost<{ status: string; validated_against_live_scope: boolean; validation_note: string; site_data: object }>(
    sp1Base + "/draft/compile-r0",
    body,
  );

export const compileR1Draft = (body: {
  project_id: string;
  project_version: number;
  boundary_revision: string;
  review: Record<string, unknown>;
}) =>
  apiPost<{ status: string; inventory: Record<string, unknown>; survey: object }>(
    sp1Base + "/draft/compile-r1",
    body,
  );

export const listWorkingAnchors = (projectId: string, signal?: AbortSignal) =>
  apiGet<AnchorStateEnvelope>(sp1Base + "/anchors", { project_id: projectId }, { signal });

export const createWorkingAnchor = (body: {
  project_id: string;
  kind: AnchorKind;
  label: string;
  geometry: { type: string; coordinates: unknown };
  properties?: Record<string, unknown>;
  boundary_revision?: string | null;
  project_version?: number;
  expected_revision?: number;
}) => apiPost<AnchorStateEnvelope>(sp1Base + "/anchors", body);

export const updateWorkingAnchor = (
  anchorId: string,
  body: {
    project_id: string;
    label?: string;
    geometry?: { type: string; coordinates: unknown };
    properties?: Record<string, unknown>;
    expected_revision?: number;
  },
) => apiPut<AnchorStateEnvelope>(sp1Base + "/anchors/" + encodeURIComponent(anchorId), body);

export const deleteWorkingAnchor = (anchorId: string, projectId: string, expectedRevision?: number) => {
  const qs = new URLSearchParams({ project_id: projectId });
  if (expectedRevision !== undefined) qs.set("expected_revision", String(expectedRevision));
  return apiDelete<AnchorStateEnvelope>(sp1Base + "/anchors/" + encodeURIComponent(anchorId) + "?" + qs.toString());
};

export const undoWorkingAnchors = (projectId: string, expectedRevision?: number) =>
  apiPost<AnchorStateEnvelope>(sp1Base + "/anchors/undo", {
    project_id: projectId,
    ...(expectedRevision !== undefined ? { expected_revision: expectedRevision } : {}),
  });

export const redoWorkingAnchors = (projectId: string, expectedRevision?: number) =>
  apiPost<AnchorStateEnvelope>(sp1Base + "/anchors/redo", {
    project_id: projectId,
    ...(expectedRevision !== undefined ? { expected_revision: expectedRevision } : {}),
  });

export const snapWorkingGeometry = (body: {
  project_id: string;
  geometry: { type: string; coordinates: unknown };
  snap_layers: SnapLayer[];
  tolerance_m: number;
}) => apiPost<SnapResult>(sp1Base + "/anchors/snap", body);

export const runHumanSpatialOp = (body: {
  project_id: string;
  op: SpatialOpName;
  params: Record<string, unknown>;
  triggered_by: "human";
  boundary_revision?: string | null;
  project_version?: number;
  save_as_anchor?: boolean;
  save_anchor_kind?: AnchorKind;
  save_anchor_label?: string;
}) => apiPost<SpatialOpResult>(sp1Base + "/spatial-ops/run", body);

export const listSpatialOpLogs = (projectId: string, limit = 20) =>
  apiGet<{ items: SpatialOpLogItem[] }>(sp1Base + "/spatial-ops/logs", { project_id: projectId, limit });

export const listProposalTree = (projectId: string, signal?: AbortSignal) =>
  apiGet<{ project_id: string; project_version?: number; boundary_revision?: string | null; items: ProposalTreeNode[] }>(
    sp1Base + "/tree",
    { project_id: projectId },
    { signal },
  );

export const registerProposalTreeNode = (body: {
  project_id: string;
  skill_id: string;
  run_ref: string;
  title: string;
  snapshot_digest: string;
  boundary_revision?: string | null;
  project_version?: number;
  parent_node_id?: string | null;
  branch_label?: string;
  origin?: "human" | "ai" | "ai_edited";
  status?: string;
  metrics?: Record<string, unknown>;
  payload?: Record<string, unknown>;
}) => apiPost<ProposalTreeNode>(sp1Base + "/tree/register", body);

export const forkProposalTreeNode = (
  nodeId: string,
  body: {
    project_id: string;
    title: string;
    branch_label?: string;
    notes?: string;
    payload_patch?: Record<string, unknown>;
    metrics_override?: Record<string, unknown>;
  },
) => apiPost<ProposalTreeNode>(sp1Base + "/tree/" + encodeURIComponent(nodeId) + "/fork", body);

export const compareProposalTreeNodes = (body: {
  project_id: string;
  left_node_id: string;
  right_node_id: string;
}) => apiPost<TreeCompareResult>(sp1Base + "/tree/compare", body);

export const rollbackProposalTreeNode = (nodeId: string, body: { project_id: string; title?: string }) =>
  apiPost<ProposalTreeNode>(sp1Base + "/tree/" + encodeURIComponent(nodeId) + "/rollback", body);
