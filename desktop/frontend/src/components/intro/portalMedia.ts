export type PortalMediaMode = "video" | "layers" | "procedural";

export interface PortalMediaManifest {
  mode: PortalMediaMode;
  videoUrl: string | null;
  layers: [
    string | null,
    string | null,
    string | null,
    string | null,
    string | null,
  ];
  loadedLayerCount: number;
}

const EXT_PRIORITY: readonly string[] = ["webp", "png", "jpg", "jpeg", "jfif"];
const VIDEO_PRIORITY: readonly string[] = ["mp4", "webm"];

// Eagerly bundle any drop-in local intro media so Electron offline file:// builds work seamlessly.
const INTRO_ASSETS = import.meta.glob<string>(
  "../../assets/intro/*.{mp4,webm,webp,png,jpg,jpeg,jfif}",
  { eager: true, import: "default" }
);

function pickByBasename(
  entries: Array<[string, string]>,
  baseName: string,
  extPriority: readonly string[]
): string | null {
  const lowerBase = baseName.toLowerCase();
  let bestUrl: string | null = null;
  let bestRank = Number.POSITIVE_INFINITY;

  for (const [path, url] of entries) {
    const file = path.split("/").pop()?.toLowerCase() ?? "";
    const dotIdx = file.lastIndexOf(".");
    if (dotIdx <= 0) continue;
    const name = file.slice(0, dotIdx);
    const ext = file.slice(dotIdx + 1);
    if (name !== lowerBase) continue;
    const rank = extPriority.indexOf(ext);
    if (rank !== -1 && rank < bestRank) {
      bestRank = rank;
      bestUrl = url;
    }
  }
  return bestUrl;
}

export function resolvePortalMedia(): PortalMediaManifest {
  const entries = Object.entries(INTRO_ASSETS);
  const videoUrl = pickByBasename(entries, "portal-transition", VIDEO_PRIORITY);

  const layers: [
    string | null,
    string | null,
    string | null,
    string | null,
    string | null,
  ] = [
    pickByBasename(entries, "layer-01", EXT_PRIORITY),
    pickByBasename(entries, "layer-02", EXT_PRIORITY),
    pickByBasename(entries, "layer-03", EXT_PRIORITY),
    pickByBasename(entries, "layer-04", EXT_PRIORITY),
    pickByBasename(entries, "layer-05", EXT_PRIORITY),
  ];

  const loadedLayerCount = layers.filter(Boolean).length;

  const mode: PortalMediaMode = videoUrl
    ? "video"
    : loadedLayerCount > 0
      ? "layers"
      : "procedural";

  return {
    mode,
    videoUrl,
    layers,
    loadedLayerCount,
  };
}
