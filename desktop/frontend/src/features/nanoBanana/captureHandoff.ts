export interface CapturedMediaRef {
  project_id: string;
  view_preset?: string;
  control_mode?: string;
  scope?: string;
  kind: "image";
  filename: string;
  path: string;
  url: string;
  width?: number;
  height?: number;
  has_alpha?: boolean;
  size_bytes?: number;
}

export interface PendingStudioCapture {
  projectId: string;
  strictGisAnchor: boolean;
  cameraLabel: string;
  item: CapturedMediaRef;
}

export interface PendingAtlasImage {
  projectId: string;
  path: string;
  imageUrl?: string;
  label: string;
}

export function takePendingCaptureForProject(
  cap: PendingStudioCapture | null,
  activeProjectId: string,
): PendingStudioCapture | null {
  const pid = activeProjectId.trim();
  if (!cap || !pid) return null;
  if (cap.projectId !== pid || cap.item.project_id !== pid) return null;
  if (!cap.item.path || !cap.item.path.trim()) return null;
  if (!cap.item.url || !cap.item.url.trim()) return null;
  return cap;
}

export function takePendingAtlasForProject(
  img: PendingAtlasImage | null,
  activeProjectId: string,
): PendingAtlasImage | null {
  const pid = activeProjectId.trim();
  if (!img || !pid) return null;
  if (img.projectId !== pid || !img.path || !img.path.trim()) return null;
  return img;
}
