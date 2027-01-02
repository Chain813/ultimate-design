import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Building2,
  Compass,
  Download,
  Eye,
  FileCode2,
  Images,
  Plus,
  RefreshCw,
  Ruler,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { SpatialSourcePicker } from "../../components/ui/SpatialSourcePicker";
import type { Project } from "./contract";
import { button, card, hint, input, insetCard, primary, row, statTile } from "./HarnessControls";
import { triggerBlobDownload } from "./s6Client";
import { parseOptionalNumber } from "./sp2Logic";
import {
  compileControlUnitSheet,
  compileStreetscapeElevation,
  compileStreetSection,
  compileStructureDiagram,
  downloadCartographyArtifact,
  listCartographyArtifacts,
  type CartographyArtifactFormat,
  type CartographyArtifactsListResponse,
  type ControlUnitSheetRequest,
  type ControlUnitSheetResponse,
  type ElevationSide,
  type StreetRoadClass,
  type StreetscapeElevationRequest,
  type StreetscapeElevationResponse,
  type StreetSectionRequest,
  type StreetSectionResponse,
  type StructureDiagramKind,
  type StructureDiagramRequest,
  type StructureDiagramResponse,
  type UndergroundPipeInput,
} from "./cartographyClient";
import {
  artifactKindLabel,
  cartographyStatusMeta,
  classifyStreetCanyonRatio,
  computeStreetCanyonEnclosure,
  CONTROL_SHEET_SCALE_OPTIONS,
  DEFAULT_DIAGRAM_SPEC_JSON,
  DEFAULT_STREET_ZONES,
  DIAGRAM_KIND_OPTIONS,
  ELEVATION_SIDE_OPTIONS,
  formatCartographyMetric,
  formatCartographyWarning,
  formatContinuityRatioPct,
  formatRegulatoryIndicatorBadge,
  isRawCoordsForbiddenError,
  MISSING_DATA_LABEL,
  parseDiagramSpecJson,
  parseOptionalCartographyJson,
  parseOptionalObjectJson,
  STREET_ROAD_CLASS_OPTIONS,
  STREET_ZONE_KIND_OPTIONS,
  summarizeCartographyArtifacts,
  validateSectionWidthConservation,
  type SectionZoneDraft,
} from "./cartographyLogic";

const DEMO_SHEET_CONDITIONS = JSON.stringify({
  max_far: 2.2,
  max_height_m: 54,
  max_bcr: 0.35,
  min_green_ratio: 0.3,
  setback_redline_m: 8.0,
  source_note: "【教学示例】控规指标演示",
}, null, 2);

const DEMO_SHEET_GEOMETRY = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_unit_A1", name: "【教学示例】A-01 更新控规单元" },
      geometry: {
        type: "Polygon",
        coordinates: [[[125.3375, 43.8968], [125.3398, 43.8968], [125.3398, 43.8986], [125.3375, 43.8986], [125.3375, 43.8968]]],
      },
    },
  ],
});

const DEMO_SHEET_ROADS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_rd_1", name: "【教学示例】光复北路", road_class: "arterial" },
      geometry: { type: "LineString", coordinates: [[125.3368, 43.8966], [125.3408, 43.8966]] },
    },
    {
      type: "Feature",
      properties: { id: "demo_rd_2", name: "【教学示例】东三条街", road_class: "collector" },
      geometry: { type: "LineString", coordinates: [[125.3400, 43.8960], [125.3400, 43.8992]] },
    },
  ],
});

const DEMO_SECTION_PIPES = JSON.stringify([
  { kind: "water", depth_m: 1.4, offset_m: 2.0, diameter_m: 0.35, label: "【教学示例】给水管" },
  { kind: "electric", depth_m: 0.9, offset_m: 4.0, diameter_m: 0.25, label: "【教学示例】电力管沟" },
  { kind: "rainwater", depth_m: 2.2, offset_m: 9.0, diameter_m: 0.8, label: "【教学示例】雨水管" },
  { kind: "sewage", depth_m: 2.6, offset_m: 13.5, diameter_m: 0.5, label: "【教学示例】污水管" },
]);

const DEMO_ELEV_ROAD = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_elev_rd", name: "【教学示例】新民大街示范段" },
      geometry: { type: "LineString", coordinates: [[125.3372, 43.8975], [125.3408, 43.8975]] },
    },
  ],
});

const DEMO_ELEV_BUILDINGS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_b1", height_m: 18, floors: 5, name: "【教学示例】历史修缮商业楼" },
      geometry: { type: "Polygon", coordinates: [[[125.3375, 43.8977], [125.3383, 43.8977], [125.3383, 43.8981], [125.3375, 43.8981], [125.3375, 43.8977]]] },
    },
    {
      type: "Feature",
      properties: { id: "demo_b2", height_m: 32, floors: 9, name: "【教学示例】文创办公综合体" },
      geometry: { type: "Polygon", coordinates: [[[125.3386, 43.8977], [125.3396, 43.8977], [125.3396, 43.8982], [125.3386, 43.8982], [125.3386, 43.8977]]] },
    },
    {
      type: "Feature",
      properties: { id: "demo_b3", height_m: 24, floors: 7, name: "【教学示例】社区文化中心" },
      geometry: { type: "Polygon", coordinates: [[[125.3398, 43.8977], [125.3405, 43.8977], [125.3405, 43.8981], [125.3398, 43.8981], [125.3398, 43.8977]]] },
    },
  ],
});

const DEMO_DIAGRAM_SPEC = JSON.stringify({
  axes: [{ id: "axis_1", label: "【教学示例】历史文化展示轴", road_refs: ["road_1"], style: "primary" }],
  cores: [{ id: "core_1", label: "【教学示例】片区活力核心", ref: "plot_1", radius_m: 120 }],
  clusters: [{ id: "cluster_1", label: "【教学示例】文商旅更新组团", parcel_refs: ["plot_1"] }],
}, null, 2);

const DEMO_DIAGRAM_BASEMAP = JSON.stringify({
  parcels: JSON.parse(DEMO_SHEET_GEOMETRY),
  roads: JSON.parse(DEMO_SHEET_ROADS),
  buildings: JSON.parse(DEMO_ELEV_BUILDINGS),
});

export interface CartographyStudioPaneProps {
  project: Project;
  active?: boolean;
  onOpenFigures?: () => void;
}

const TONE_BADGE: Record<"ok" | "blocked" | "warn" | "insufficient_data" | "neutral", string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  warn: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
  neutral: "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]",
};

function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError";
}

function StatusPill({
  status,
  tone,
  label,
}: {
  status?: string | null;
  tone?: "ok" | "blocked" | "warn" | "insufficient_data" | "neutral";
  label?: string;
}) {
  const meta = tone ? { tone, label: label ?? MISSING_DATA_LABEL } : cartographyStatusMeta(status);
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${TONE_BADGE[meta.tone]}`}
    >
      {label ?? meta.label}
    </span>
  );
}

interface ActivePreviewState {
  artifactId: string;
  title: string;
  fmt: "svg" | "png";
  availableFormats: string[];
  blobUrl: string;
  gb45438Standard: string | null;
}

function cloneDefaultZones(): SectionZoneDraft[] {
  return DEFAULT_STREET_ZONES.map((z) => ({ ...z }));
}

function pickPreviewFormat(formats: string[] | undefined): "svg" | "png" | null {
  if (!Array.isArray(formats) || formats.length === 0) return null;
  const lower = formats.map((f) => f.toLowerCase());
  if (lower.includes("svg")) return "svg";
  if (lower.includes("png")) return "png";
  return null;
}

export function CartographyStudioPane({
  project,
  active = true,
  onOpenFigures,
}: CartographyStudioPaneProps) {
  const projectId = project.project;

  // Global archive & preview state
  const [artifactsRes, setArtifactsRes] = useState<CartographyArtifactsListResponse | null>(null);
  const [artifactsLoading, setArtifactsLoading] = useState(false);
  const [preview, setPreview] = useState<ActivePreviewState | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  // Card 1: Control Unit Sheet
  const [sheetParcelRef, setSheetParcelRef] = useState("");
  const [sheetUnitCode, setSheetUnitCode] = useState("");
  const [sheetParcelName, setSheetParcelName] = useState("");
  const [sheetLandUseCode, setSheetLandUseCode] = useState("");
  const [sheetLandUseName, setSheetLandUseName] = useState("");
  const [sheetScaleStr, setSheetScaleStr] = useState("");
  const [sheetConditionsJson, setSheetConditionsJson] = useState("");
  const [sheetGeometryJson, setSheetGeometryJson] = useState("");
  const [sheetRoadsJson, setSheetRoadsJson] = useState("");
  const [sheetResult, setSheetResult] = useState<ControlUnitSheetResponse | null>(null);

  // Card 2: Parametric Street Section (U-Section)
  const [sectionStreetName, setSectionStreetName] = useState("规划支路一");
  const [sectionRoadClass, setSectionRoadClass] = useState<StreetRoadClass>("branch");
  const [sectionRedlineStr, setSectionRedlineStr] = useState("18");
  const [sectionLeftSetbackStr, setSectionLeftSetbackStr] = useState("3");
  const [sectionRightSetbackStr, setSectionRightSetbackStr] = useState("3");
  const [sectionLeftHeightStr, setSectionLeftHeightStr] = useState("");
  const [sectionRightHeightStr, setSectionRightHeightStr] = useState("");
  const [sectionCommercial, setSectionCommercial] = useState(false);
  const [sectionZones, setSectionZones] = useState<SectionZoneDraft[]>(cloneDefaultZones);
  const [sectionPipesJson, setSectionPipesJson] = useState("");
  const [sectionResult, setSectionResult] = useState<StreetSectionResponse | null>(null);

  // Card 3: Continuous Streetscape Elevation & Skyline
  const [elevStreetName, setElevStreetName] = useState("沿街主干道");
  const [elevRoadRef, setElevRoadRef] = useState("");
  const [elevSide, setElevSide] = useState<ElevationSide>("north");
  const [elevDepthStr, setElevDepthStr] = useState("45");
  const [elevLockedHeightStr, setElevLockedHeightStr] = useState("");
  const [elevRoadGeomJson, setElevRoadGeomJson] = useState("");
  const [elevBuildingsJson, setElevBuildingsJson] = useState("");
  const [elevResult, setElevResult] = useState<StreetscapeElevationResponse | null>(null);

  // Card 4: Zero-Drift Vector Spatial Structure Diagram
  const [diagramKind, setDiagramKind] = useState<StructureDiagramKind>("spatial_structure");
  const [diagramTitle, setDiagramTitle] = useState("片区空间结构意向图");
  const [diagramScaleStr, setDiagramScaleStr] = useState("");
  const [diagramStrictRefs, setDiagramStrictRefs] = useState(true);
  const [diagramSpecJson, setDiagramSpecJson] = useState(DEFAULT_DIAGRAM_SPEC_JSON);
  const [diagramBasemapJson, setDiagramBasemapJson] = useState("");
  const [diagramError, setDiagramError] = useState("");
  const [diagramResult, setDiagramResult] = useState<StructureDiagramResponse | null>(null);

  // Concurrency, abort, and blob URL cleanup refs
  const activeProjectRef = useRef(projectId);
  activeProjectRef.current = projectId;
  const prevProjectRef = useRef(projectId);
  const fetchedProjectRef = useRef("");
  const archiveCtrlRef = useRef<AbortController | null>(null);
  const actionCtrlRef = useRef<AbortController | null>(null);
  const previewCtrlRef = useRef<AbortController | null>(null);
  const previewUrlRef = useRef<string | null>(null);
  const zoneSeqRef = useRef(10);

  const revokeActivePreviewUrl = useCallback(() => {
    if (previewUrlRef.current) {
      URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
    }
  }, []);

  const clearPreview = useCallback(() => {
    previewCtrlRef.current?.abort();
    previewCtrlRef.current = null;
    revokeActivePreviewUrl();
    setPreview(null);
    setPreviewLoading(false);
  }, [revokeActivePreviewUrl]);

  const beginAction = (label: string): { ctrl: AbortController; reqProjectId: string } | null => {
    if (actionCtrlRef.current || !activeProjectRef.current) return null;
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy(label);
    setError("");
    setNotice("");
    return { ctrl, reqProjectId: activeProjectRef.current };
  };

  const finishAction = (ctrl: AbortController) => {
    if (actionCtrlRef.current === ctrl) {
      actionCtrlRef.current = null;
      setBusy("");
    }
  };

  // Cleanup all controllers & blob URLs on unmount
  useEffect(() => {
    return () => {
      archiveCtrlRef.current?.abort();
      archiveCtrlRef.current = null;
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
      previewCtrlRef.current?.abort();
      previewCtrlRef.current = null;
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
        previewUrlRef.current = null;
      }
    };
  }, []);

  // Reset transient state on project switch
  useEffect(() => {
    activeProjectRef.current = projectId;
    if (prevProjectRef.current === projectId) return;
    prevProjectRef.current = projectId;
    fetchedProjectRef.current = "";
    archiveCtrlRef.current?.abort();
    archiveCtrlRef.current = null;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;
    clearPreview();

    setArtifactsRes(null);
    setArtifactsLoading(false);
    setBusy("");
    setError("");
    setNotice("");

    // Reset Card 1–4 inputs & results cleanly on project switch
    setSheetParcelRef("");
    setSheetUnitCode("");
    setSheetParcelName("");
    setSheetLandUseCode("");
    setSheetLandUseName("");
    setSheetScaleStr("");
    setSheetConditionsJson("");
    setSheetGeometryJson("");
    setSheetRoadsJson("");
    setSheetResult(null);

    setSectionStreetName("规划支路一");
    setSectionRoadClass("branch");
    setSectionRedlineStr("18");
    setSectionLeftSetbackStr("3");
    setSectionRightSetbackStr("3");
    setSectionLeftHeightStr("");
    setSectionRightHeightStr("");
    setSectionCommercial(false);
    setSectionZones(cloneDefaultZones());
    setSectionPipesJson("");
    setSectionResult(null);

    setElevStreetName("沿街主干道");
    setElevRoadRef("");
    setElevSide("north");
    setElevDepthStr("45");
    setElevLockedHeightStr("");
    setElevRoadGeomJson("");
    setElevBuildingsJson("");
    setElevResult(null);

    setDiagramKind("spatial_structure");
    setDiagramTitle("片区空间结构意向图");
    setDiagramScaleStr("");
    setDiagramStrictRefs(true);
    setDiagramSpecJson(DEFAULT_DIAGRAM_SPEC_JSON);
    setDiagramBasemapJson("");
    setDiagramResult(null);
    setDiagramError("");
  }, [projectId, clearPreview]);

  // Read-only artifacts list loader
  const loadArtifacts = useCallback(async (targetProjectId: string) => {
    if (!targetProjectId) return;
    archiveCtrlRef.current?.abort();
    const ctrl = new AbortController();
    archiveCtrlRef.current = ctrl;
    setArtifactsLoading(true);
    try {
      const data = await listCartographyArtifacts(targetProjectId, 30, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== targetProjectId) return;
      setArtifactsRes(data);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== targetProjectId) {
        return;
      }
      setError(e instanceof Error ? e.message : "读取已编图则与断面台账失败。");
    } finally {
      if (archiveCtrlRef.current === ctrl) {
        archiveCtrlRef.current = null;
        setArtifactsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!active || !projectId) return;
    if (fetchedProjectRef.current === projectId) return;
    fetchedProjectRef.current = projectId;
    void loadArtifacts(projectId);
  }, [active, projectId, loadArtifacts]);

  // Safe blob-based preview loader (ZERO dangerouslySetInnerHTML; always revokes previous blob URL)
  const loadArtifactPreview = useCallback(
    async (
      targetProjectId: string,
      artifactId: string,
      title: string,
      preferredFmt: "svg" | "png" = "svg",
      availableFormats: string[] = ["svg", "png"],
    ) => {
      if (!targetProjectId || !artifactId) return;
      previewCtrlRef.current?.abort();
      const ctrl = new AbortController();
      previewCtrlRef.current = ctrl;
      setPreviewLoading(true);
      try {
        const res = await downloadCartographyArtifact(
          targetProjectId,
          artifactId,
          preferredFmt,
          ctrl.signal,
        );
        if (ctrl.signal.aborted || activeProjectRef.current !== targetProjectId) return;
        const previewBlob =
          preferredFmt === "svg" && !res.blob.type.toLowerCase().includes("svg")
            ? new Blob([res.blob], { type: "image/svg+xml;charset=utf-8" })
            : res.blob;
        const nextUrl = URL.createObjectURL(previewBlob);
        revokeActivePreviewUrl();
        previewUrlRef.current = nextUrl;
        setPreview({
          artifactId,
          title,
          fmt: preferredFmt,
          availableFormats,
          blobUrl: nextUrl,
          gb45438Standard: res.gb45438Standard,
        });
      } catch (e) {
        if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== targetProjectId) {
          return;
        }
        setError(e instanceof Error ? e.message : "载入图纸实时预览失败。");
      } finally {
        if (previewCtrlRef.current === ctrl) {
          previewCtrlRef.current = null;
          setPreviewLoading(false);
        }
      }
    },
    [revokeActivePreviewUrl],
  );

  // Binary download handler (SVG / PNG / DXF)
  const handleDownloadArtifact = async (
    artifactId: string,
    fmt: CartographyArtifactFormat,
  ) => {
    const flight = beginAction(`正在导出 ${fmt.toUpperCase()} 文件`);
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await downloadCartographyArtifact(reqProjectId, artifactId, fmt, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      triggerBlobDownload(res.blob, res.filename);
      const kb = Math.max(1, Math.round(res.blob.size / 1024));
      const stdText = res.gb45438Standard ? ` · ${res.gb45438Standard}` : "";
      setNotice(`已下载 ${res.filename}（${kb} KB${stdText}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) {
        return;
      }
      setError(e instanceof Error ? e.message : `导出 ${fmt.toUpperCase()} 失败。`);
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 1: Compile Control Unit Sheet
  const handleCompileControlSheet = async () => {
    const condParsed = parseOptionalObjectJson(sheetConditionsJson, "规划条件 JSON");
    const geomParsed = parseOptionalObjectJson(sheetGeometryJson, "地块几何 JSON");
    const roadsParsed = parseOptionalCartographyJson(sheetRoadsJson, "周边道路 JSON");
    if (condParsed.error || geomParsed.error || roadsParsed.error) {
      setError(condParsed.error || geomParsed.error || roadsParsed.error || "");
      return;
    }

    const flight = beginAction("正在编制分地块控规法定图则卡");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: ControlUnitSheetRequest = {
        project_id: reqProjectId,
        ...(sheetParcelRef.trim() ? { parcel_ref: sheetParcelRef.trim() } : {}),
        ...(sheetUnitCode.trim() ? { unit_code: sheetUnitCode.trim() } : {}),
        ...(sheetParcelName.trim() ? { parcel_name: sheetParcelName.trim() } : {}),
        ...(sheetLandUseCode.trim() ? { land_use_code: sheetLandUseCode.trim() } : {}),
        ...(sheetLandUseName.trim() ? { land_use_name: sheetLandUseName.trim() } : {}),
        ...(sheetScaleStr ? { scale_denominator: Number(sheetScaleStr) } : {}),
        ...(condParsed.value ? { conditions: condParsed.value } : {}),
        ...(geomParsed.value ? { parcel_geometry: geomParsed.value } : {}),
        ...(roadsParsed.value !== undefined ? { abutting_roads: roadsParsed.value } : {}),
        origin: "human",
        persist: true,
      };
      const res = await compileControlUnitSheet(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setSheetResult(res);
      setNotice(
        `分地块控规法定图则卡编制完成（${cartographyStatusMeta(res.status).label} · 1:${res.scale_denominator}）。`,
      );
      void loadArtifacts(reqProjectId);
      const pvFmt = pickPreviewFormat(res.available_formats);
      if (res.status === "ok" && res.artifact_id && pvFmt) {
        void loadArtifactPreview(
          reqProjectId,
          res.artifact_id,
          res.parcel_name || res.unit_code || res.parcel_ref || "分地块控规法定图则卡",
          pvFmt,
          res.available_formats,
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) {
        return;
      }
      setError(e instanceof Error ? e.message : "编制分地块控规法定图则卡失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 2: Interactive zone editor helpers
  const liveWidthCheck = useMemo(
    () =>
      validateSectionWidthConservation(
        sectionRedlineStr,
        sectionZones,
        sectionLeftSetbackStr,
        sectionRightSetbackStr,
      ),
    [sectionRedlineStr, sectionZones, sectionLeftSetbackStr, sectionRightSetbackStr],
  );

  const liveCanyonPreview = useMemo(() => {
    const leftH = parseOptionalNumber(sectionLeftHeightStr);
    const rightH = parseOptionalNumber(sectionRightHeightStr);
    return computeStreetCanyonEnclosure(
      liveWidthCheck.totalCorridorWidthM,
      leftH ?? null,
      rightH ?? null,
    );
  }, [liveWidthCheck.totalCorridorWidthM, sectionLeftHeightStr, sectionRightHeightStr]);

  const handleAddZone = () => {
    zoneSeqRef.current += 1;
    setSectionZones((prev) => [
      ...prev,
      {
        id: `z_${zoneSeqRef.current}`,
        kind: "sidewalk",
        width_m: 2.0,
        label: "新增功能带",
        outside_redline: false,
      },
    ]);
  };

  const handleUpdateZone = (idx: number, patch: Partial<SectionZoneDraft>) => {
    setSectionZones((prev) =>
      prev.map((z, i) => (i === idx ? { ...z, ...patch } : z)),
    );
  };

  const handleRemoveZone = (idx: number) => {
    setSectionZones((prev) => prev.filter((_, i) => i !== idx));
  };

  // Card 2: Compile Street Section
  const handleCompileStreetSection = async () => {
    if (!sectionStreetName.trim()) {
      setError("请填写街道名称。");
      return;
    }
    if (!liveWidthCheck.validInput || !liveWidthCheck.conserved || liveWidthCheck.redlineWidthM === null) {
      setError(`断面宽度未守恒或分区排布无效：${liveWidthCheck.badgeText}`);
      return;
    }
    const pipesParsed = parseOptionalCartographyJson(sectionPipesJson, "地下管线 JSON");
    if (pipesParsed.error) {
      setError(pipesParsed.error);
      return;
    }
    if (pipesParsed.value !== undefined && !Array.isArray(pipesParsed.value)) {
      setError("地下管线 JSON 必须为数组（含 kind / depth_m / offset_m）。");
      return;
    }

    const flight = beginAction("正在编制参数化街道横断面 (U-Section)");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const leftSb = parseOptionalNumber(sectionLeftSetbackStr);
      const rightSb = parseOptionalNumber(sectionRightSetbackStr);
      const leftH = parseOptionalNumber(sectionLeftHeightStr);
      const rightH = parseOptionalNumber(sectionRightHeightStr);
      const payload: StreetSectionRequest = {
        project_id: reqProjectId,
        street_name: sectionStreetName.trim(),
        road_class: sectionRoadClass,
        redline_width_m: liveWidthCheck.redlineWidthM,
        zones: sectionZones.map((z) => ({
          kind: z.kind,
          width_m: Number(z.width_m),
          ...(z.label?.trim() ? { label: z.label.trim() } : {}),
          outside_redline: Boolean(z.outside_redline),
        })),
        ...(leftSb !== undefined ? { left_setback_m: leftSb } : {}),
        ...(rightSb !== undefined ? { right_setback_m: rightSb } : {}),
        left_building_h_m: leftH !== undefined ? leftH : null,
        right_building_h_m: rightH !== undefined ? rightH : null,
        is_commercial_frontage: sectionCommercial,
        ...(Array.isArray(pipesParsed.value)
          ? { underground_pipes: pipesParsed.value as UndergroundPipeInput[] }
          : {}),
        origin: "human",
        persist: true,
      };
      const res = await compileStreetSection(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setSectionResult(res);
      setNotice(
        `街道横断面编制完成（${res.street_name} · 红线 ${res.redline_width_m} m · ${res.cjj37_compliant ? "CJJ 37 达标" : "含规范提示"}）。`,
      );
      void loadArtifacts(reqProjectId);
      const pvFmt = pickPreviewFormat(res.available_formats);
      if (res.status === "ok" && res.artifact_id && pvFmt) {
        void loadArtifactPreview(
          reqProjectId,
          res.artifact_id,
          `${res.street_name} · 横断面`,
          pvFmt,
          res.available_formats,
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) {
        return;
      }
      setError(e instanceof Error ? e.message : "编制街道横断面失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 3: Compile Streetscape Elevation & Skyline
  const handleCompileElevation = async () => {
    if (!elevStreetName.trim()) {
      setError("请填写街景立面对应的街道名称。");
      return;
    }
    const roadGeomParsed = parseOptionalObjectJson(elevRoadGeomJson, "道路中心线 JSON");
    const bldgsParsed = parseOptionalCartographyJson(elevBuildingsJson, "沿街建筑 JSON");
    if (roadGeomParsed.error || bldgsParsed.error) {
      setError(roadGeomParsed.error || bldgsParsed.error || "");
      return;
    }

    const flight = beginAction("正在编制连续街景立面与天际线剖面");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const depthVal = parseOptionalNumber(elevDepthStr);
      const maxHVal = parseOptionalNumber(elevLockedHeightStr);
      const payload: StreetscapeElevationRequest = {
        project_id: reqProjectId,
        street_name: elevStreetName.trim(),
        ...(elevRoadRef.trim() ? { road_ref: elevRoadRef.trim() } : {}),
        side: elevSide,
        ...(depthVal !== undefined ? { corridor_depth_m: depthVal } : {}),
        ...(maxHVal !== undefined ? { locked_max_height_m: maxHVal } : {}),
        ...(roadGeomParsed.value ? { road_geometry: roadGeomParsed.value } : {}),
        ...(bldgsParsed.value !== undefined ? { buildings: bldgsParsed.value } : {}),
        origin: "human",
        persist: true,
      };
      const res = await compileStreetscapeElevation(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setElevResult(res);
      setNotice(
        `街景立面与天际线剖面编制完成（${cartographyStatusMeta(res.status).label} · 投影建筑 ${res.projected_building_count} 栋）。`,
      );
      void loadArtifacts(reqProjectId);
      const pvFmt = pickPreviewFormat(res.available_formats);
      if (res.status === "ok" && res.artifact_id && pvFmt) {
        void loadArtifactPreview(
          reqProjectId,
          res.artifact_id,
          `${res.street_name} · 街景立面`,
          pvFmt,
          res.available_formats,
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) {
        return;
      }
      setError(e instanceof Error ? e.message : "编制连续街景立面与天际线失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 4: Compile Zero-Drift Structure Diagram
  const handleCompileStructureDiagram = async () => {
    setDiagramError("");
    if (!diagramTitle.trim()) {
      setDiagramError("请填写空间结构意向图标题。");
      return;
    }
    const specParsed = parseDiagramSpecJson(diagramSpecJson);
    if (specParsed.error || !specParsed.spec) {
      setDiagramError(specParsed.error || "RAW_COORDINATES_FORBIDDEN：语义结构图 spec 无效。");
      return;
    }
    const basemapParsed = parseOptionalObjectJson(diagramBasemapJson, "底图 GeoJSON 对象");
    if (basemapParsed.error) {
      setDiagramError(basemapParsed.error);
      return;
    }

    const flight = beginAction("正在编制零漂移矢量空间结构意向图");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: StructureDiagramRequest = {
        project_id: reqProjectId,
        diagram_kind: diagramKind,
        title: diagramTitle.trim(),
        spec: specParsed.spec,
        ...(basemapParsed.value ? { basemap: basemapParsed.value } : {}),
        strict_refs: diagramStrictRefs,
        ...(diagramScaleStr ? { scale_denominator: Number(diagramScaleStr) } : {}),
        origin: "human",
        persist: true,
      };
      const res = await compileStructureDiagram(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setDiagramResult(res);
      setNotice(
        `零漂移矢量空间结构意向图编制完成（${cartographyStatusMeta(res.status).label}${res.scale_label ? ` · ${res.scale_label}` : ""}）。`,
      );
      void loadArtifacts(reqProjectId);
      const pvFmt = pickPreviewFormat(res.available_formats);
      if (res.status === "ok" && res.artifact_id && pvFmt) {
        void loadArtifactPreview(
          reqProjectId,
          res.artifact_id,
          res.title || "空间结构意向图",
          pvFmt,
          res.available_formats,
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) {
        return;
      }
      if (isRawCoordsForbiddenError(e)) {
        const msg = e instanceof Error ? e.message : String(e);
        setDiagramError(
          `RAW_COORDINATES_FORBIDDEN：服务端 C2 零漂移校验已硬拒绝本次请求。仅允许使用底图真实实体语义引用（parcel_ref / road_ref / building_id / anchor_id），严禁注入原生经纬度或几何坐标。（${msg}）`,
        );
      } else {
        setDiagramError(e instanceof Error ? e.message : "编制零漂移矢量空间结构意向图失败。");
      }
    } finally {
      finishAction(ctrl);
    }
  };

  const artifactsSummary = useMemo(
    () => summarizeCartographyArtifacts(artifactsRes),
    [artifactsRes],
  );

  const sectionCanyonResult = useMemo(
    () => (sectionResult ? classifyStreetCanyonRatio(sectionResult.d_to_h_ratio) : null),
    [sectionResult],
  );

  const disclaimerText =
    artifactsRes?.disclaimer ||
    sheetResult?.disclaimer ||
    sectionResult?.disclaimer ||
    elevResult?.disclaimer ||
    diagramResult?.disclaimer ||
    "";

  const renderFormatButtons = (
    artifactId: string,
    title: string,
    formats: string[],
  ) => {
    const cleanFormats = Array.isArray(formats)
      ? formats.map((f) => f.toLowerCase()).filter((f): f is CartographyArtifactFormat =>
          f === "svg" || f === "png" || f === "dxf",
        )
      : [];
    if (cleanFormats.length === 0) return null;
    const pvFmt = pickPreviewFormat(cleanFormats);
    return (
      <div className={row}>
        {pvFmt && (
          <button
            type="button"
            className={button + " !min-h-7 !px-2 text-[10.5px]"}
            disabled={previewLoading || !!busy}
            onClick={() => void loadArtifactPreview(projectId, artifactId, title, pvFmt, cleanFormats)}
          >
            <Eye size={12} aria-hidden="true" />
            预览
          </button>
        )}
        {cleanFormats.map((fmt) => (
          <button
            key={fmt}
            type="button"
            className={button + " !min-h-7 !px-2 text-[10.5px]"}
            disabled={!!busy}
            onClick={() => void handleDownloadArtifact(artifactId, fmt)}
          >
            <Download size={11} aria-hidden="true" />
            {fmt.toUpperCase()}
          </button>
        ))}
      </div>
    );
  };

  return (
    <div className="flex flex-col gap-2.5 text-[11px]" data-testid="cartography-studio-pane">
      {busy && (
        <p className="text-[var(--accent,#0071e3)]" role="status">
          {busy}…
        </p>
      )}
      {error && (
        <div
          role="alert"
          className="flex items-start gap-1.5 rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] p-2 text-[var(--status-err,#d70015)]"
        >
          <AlertTriangle size={13} aria-hidden="true" className="mt-0.5 shrink-0" />
          <span className="min-w-0 break-words">{error}</span>
        </div>
      )}
      {notice && (
        <p
          role="status"
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] p-2 text-[var(--status-ok,#248a3d)]"
        >
          {notice}
        </p>
      )}

      {/* Top Shelf: 已编图则与断面台账 */}
      <section className={card} data-testid="cartography-artifacts-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <FileCode2 size={14} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">已编图则与断面台账</b>
          </div>
          <span className="shrink-0 text-[10.5px] font-semibold tabular-nums text-[var(--label-secondary,#6e6e73)]">
            共 {artifactsSummary.totalCount} 份
          </span>
        </div>

        <p className={hint}>{artifactsSummary.kindBreakdownText}</p>

        <div className={row}>
          <button
            type="button"
            data-testid="cartography-refresh-btn"
            className={button + " flex-1"}
            disabled={!projectId || artifactsLoading || !!busy}
            onClick={() => void loadArtifacts(projectId)}
          >
            <RefreshCw size={12} aria-hidden="true" className={artifactsLoading ? "animate-spin" : ""} />
            {artifactsLoading ? "刷新中…" : "刷新台账"}
          </button>
          {onOpenFigures && (
            <button
              type="button"
              data-testid="cartography-open-figures-btn"
              className={button + " flex-1"}
              onClick={onOpenFigures}
            >
              <Images size={12} aria-hidden="true" />
              进入过程图库
            </button>
          )}
        </div>

        {/* Safe Blob-URL Live SVG/PNG Preview Canvas (ZERO dangerouslySetInnerHTML) */}
        {(preview || previewLoading) && (
          <div className={insetCard + " space-y-1.5"}>
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-semibold text-[var(--label-primary,#1d1d1f)]">
                {preview ? `实时成图预览 · ${preview.title}` : "正在加载成图预览…"}
              </span>
              <div className="flex items-center gap-1">
                {preview &&
                  (["svg", "png"] as const)
                    .filter((f) => preview.availableFormats.includes(f))
                    .map((f) => (
                      <button
                        key={f}
                        type="button"
                        className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                          preview.fmt === f
                            ? "bg-[var(--accent,#0071e3)] text-white"
                            : "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]"
                        }`}
                        disabled={previewLoading}
                        onClick={() =>
                          void loadArtifactPreview(
                            projectId,
                            preview.artifactId,
                            preview.title,
                            f,
                            preview.availableFormats,
                          )
                        }
                      >
                        {f.toUpperCase()}
                      </button>
                    ))}
                <button
                  type="button"
                  aria-label="关闭图纸预览"
                  className="rounded p-0.5 text-[var(--label-secondary,#6e6e73)] hover:bg-black/[0.06]"
                  onClick={clearPreview}
                >
                  <X size={13} aria-hidden="true" />
                </button>
              </div>
            </div>

            {preview && (
              <>
                <div className="overflow-hidden rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-1">
                  <img
                    data-testid="cartography-preview-img"
                    src={preview.blobUrl}
                    alt={preview.title}
                    className="max-h-72 w-full object-contain"
                  />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-[var(--label-secondary,#6e6e73)]">
                  <span>
                    格式：{preview.fmt.toUpperCase()}
                    {preview.gb45438Standard ? ` · ${preview.gb45438Standard}` : ""}
                  </span>
                  {renderFormatButtons(preview.artifactId, preview.title, preview.availableFormats)}
                </div>
              </>
            )}
          </div>
        )}

        {artifactsSummary.items.length === 0 ? (
          <div className={insetCard}>
            <p className={hint}>
              当前工程尚无已编控规图则卡、横断面、立面或空间结构图。完成下方任意编制后将自动入账并同步过程图库。
            </p>
          </div>
        ) : (
          <ul className="flex max-h-52 flex-col gap-1.5 overflow-auto pr-0.5">
            {artifactsSummary.items.map((item) => (
              <li
                key={item.artifact_id}
                className="flex flex-col gap-1 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2"
              >
                <div className="flex items-center justify-between gap-1.5">
                  <div className="min-w-0">
                    <div className="truncate font-semibold text-[var(--label-primary,#1d1d1f)]">
                      {item.title}
                    </div>
                    <div className="truncate text-[10px] text-[var(--label-secondary,#6e6e73)]">
                      {artifactKindLabel(item.artifact_kind)}
                      {item.subtitle ? ` · ${item.subtitle}` : ""}
                    </div>
                  </div>
                  <StatusPill status={item.status} />
                </div>
                {renderFormatButtons(item.artifact_id, item.title, item.available_formats)}
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Card 1: 分地块控规法定图则卡 */}
      <section className={card} data-testid="cartography-card-sheet">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <FileCode2 size={14} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">1. 分地块控规法定图则卡</b>
          </div>
          {sheetResult && <StatusPill status={sheetResult.status} />}
        </div>
        <p className={hint}>
          单米制平面 1:1 比例出图（红线/退线/禁开口段/推荐出入口/虚位公服）；自动读取已锁定的法定规划条件，未核定字段严格标示「未核定（待补录）」。
        </p>

        <div className="grid grid-cols-2 gap-1.5">
          <label className="space-y-0.5">
            <span className={hint}>地块编号 / 要素引用</span>
            <input
              type="text"
              aria-label="地块要素引用"
              className={input}
              placeholder="留空自动读取主地块"
              value={sheetParcelRef}
              onChange={(e) => setSheetParcelRef(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>控规单元号</span>
            <input
              type="text"
              aria-label="控规单元号"
              className={input}
              placeholder="如 A-01"
              value={sheetUnitCode}
              onChange={(e) => setSheetUnitCode(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>地块名称</span>
            <input
              type="text"
              aria-label="地块名称"
              className={input}
              placeholder="如 东站核心居住地块"
              value={sheetParcelName}
              onChange={(e) => setSheetParcelName(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>用地性质代码</span>
            <input
              type="text"
              aria-label="用地性质代码"
              className={input}
              placeholder="如 0701 / R2"
              value={sheetLandUseCode}
              onChange={(e) => setSheetLandUseCode(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>用地性质名称</span>
            <input
              type="text"
              aria-label="用地性质名称"
              className={input}
              placeholder="如 城镇住宅用地"
              value={sheetLandUseName}
              onChange={(e) => setSheetLandUseName(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>法定图则比例尺</span>
            <select
              aria-label="法定图则比例尺"
              className={input}
              value={sheetScaleStr}
              onChange={(e) => setSheetScaleStr(e.currentTarget.value)}
            >
              {CONTROL_SHEET_SCALE_OPTIONS.map((opt) => (
                <option key={opt.value || "auto"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        <details className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2">
          <summary className="cursor-pointer text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)]">
            可选：自定义规划条件 / 地块几何 / 周边道路图层
          </summary>
          <div className="mt-2 space-y-2">
            <SpatialSourcePicker
              label="控规指标覆盖（已被人工锁定的台账字段仍强制优先）"
              textareaAriaLabel="控规条件 JSON"
              allowProjectImport={false}
              allowFileUpload={false}
              value={sheetConditionsJson}
              onChange={setSheetConditionsJson}
              demoSample={{ label: "标准商住控规指标示例", value: DEMO_SHEET_CONDITIONS }}
              advancedLabel="高级：手动查看/编辑控规条件 JSON"
            />
            <SpatialSourcePicker
              label="地块几何（留空自动读取当前工程地块）"
              textareaAriaLabel="地块几何 JSON"
              geometryHint="polygon"
              value={sheetGeometryJson}
              onChange={setSheetGeometryJson}
              demoSample={{ label: "A-01 控规单元示例", value: DEMO_SHEET_GEOMETRY }}
            />
            <SpatialSourcePicker
              label="周边道路（用于计算交叉口禁开口段）"
              textareaAriaLabel="周边道路 JSON"
              geometryHint="line"
              value={sheetRoadsJson}
              onChange={setSheetRoadsJson}
              demoSample={{ label: "周边两干路交叉口示例", value: DEMO_SHEET_ROADS }}
            />
          </div>
        </details>

        <button
          type="button"
          data-testid="cartography-sheet-compile-btn"
          className={primary}
          disabled={!projectId || !!busy}
          onClick={() => void handleCompileControlSheet()}
        >
          <FileCode2 size={13} aria-hidden="true" />
          编制法定图则卡 (SVG / PNG / DXF)
        </button>

        {sheetResult && (
          <div className={insetCard + " space-y-2"}>
            <div className="flex flex-wrap items-center justify-between gap-1 text-[10.5px]">
              <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">
                {sheetResult.unit_code || sheetResult.parcel_ref} · 1:{sheetResult.scale_denominator} · {sheetResult.analysis_crs}
              </span>
              {sheetResult.locked_conditions_meta?.locked_active && (
                <span className="inline-flex items-center gap-1 rounded-full bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-0.5 text-[10px] font-semibold text-[var(--status-ok,#248a3d)]">
                  <ShieldCheck size={11} aria-hidden="true" />
                  已绑定锁定规划条件
                  {sheetResult.locked_conditions_meta.locked_revision != null
                    ? ` (Rev.${sheetResult.locked_conditions_meta.locked_revision})`
                    : ""}
                </span>
              )}
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">用地面积</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(sheetResult.metrics?.site_area_m2, " ㎡", 1)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">建筑可建包络</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(sheetResult.metrics?.setback_envelope_area_m2, " ㎡", 1)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">禁开口段</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(sheetResult.metrics?.no_access_segment_count, " 段", 0)}
                </div>
              </div>
            </div>

            {/* Two-tier Mandatory vs Guidance indicator table */}
            {(
              [
                ["强制性控制指标（法定底线）", sheetResult.mandatory_indicators],
                ["引导性控制指标（弹性引导）", sheetResult.guidance_indicators],
              ] as const
            ).map(([groupTitle, rows]) =>
              rows && rows.length > 0 ? (
                <div key={groupTitle} className="space-y-1">
                  <div className="text-[10.5px] font-semibold text-[var(--label-secondary,#6e6e73)]">
                    {groupTitle}
                  </div>
                  <div className="divide-y divide-[var(--sep-hairline,rgba(0,0,0,0.08))] rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)]">
                    {rows.map((ind) => {
                      const badge = formatRegulatoryIndicatorBadge(ind);
                      return (
                        <div
                          key={ind.key}
                          className="flex items-center justify-between gap-2 px-2 py-1 text-[10.5px]"
                        >
                          <span className="truncate text-[var(--label-primary,#1d1d1f)]">
                            {badge.label}
                          </span>
                          <div className="flex shrink-0 items-center gap-1.5">
                            <span
                              className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold tabular-nums ${TONE_BADGE[badge.tone]}`}
                            >
                              {badge.display}
                            </span>
                            <span className="text-[9.5px] text-[var(--label-tertiary,#86868b)]">
                              {badge.sourceLabel}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null,
            )}

            {sheetResult.warnings.length > 0 && (
              <ul className="space-y-0.5 text-[10px] text-[var(--status-warn,#b25000)]">
                {sheetResult.warnings.map((w, i) => (
                  <li key={i}>• {w}</li>
                ))}
              </ul>
            )}

            {sheetResult.artifact_id &&
              renderFormatButtons(
                sheetResult.artifact_id,
                sheetResult.parcel_name || sheetResult.unit_code || "法定图则卡",
                sheetResult.available_formats,
              )}
          </div>
        )}
      </section>

      {/* Card 2: 参数化街道横断面 (U-Section) */}
      <section className={card} data-testid="cartography-card-section">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Ruler size={14} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">2. 参数化街道横断面 (U-Section)</b>
          </div>
          {sectionResult && <StatusPill status={sectionResult.status} />}
        </div>
        <p className={hint}>
          严格执行 CJJ 37 红线宽度守恒（误差 ≤ 0.01 m）与步行/车行净宽核查；自动计算街道高宽比 D/H 并输出分层 SVG / PNG / DXF。
        </p>

        <div className="grid grid-cols-2 gap-1.5">
          <label className="space-y-0.5">
            <span className={hint}>街道名称</span>
            <input
              type="text"
              aria-label="横断面街道名称"
              className={input}
              value={sectionStreetName}
              onChange={(e) => setSectionStreetName(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>道路等级 (CJJ 37)</span>
            <select
              aria-label="道路等级"
              className={input}
              value={sectionRoadClass}
              onChange={(e) => setSectionRoadClass(e.currentTarget.value as StreetRoadClass)}
            >
              {STREET_ROAD_CLASS_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-0.5">
            <span className={hint}>道路红线宽度 (m)</span>
            <input
              type="number"
              step="0.5"
              min="1"
              aria-label="道路红线宽度"
              className={input}
              value={sectionRedlineStr}
              onChange={(e) => setSectionRedlineStr(e.currentTarget.value)}
            />
          </label>
          <label className="flex items-center gap-1.5 self-end pb-1.5 text-[10.5px]">
            <input
              type="checkbox"
              className="accent-[var(--accent,#0071e3)]"
              checked={sectionCommercial}
              onChange={(e) => setSectionCommercial(e.currentTarget.checked)}
            />
            <span>商业沿街界面 (人行道 ≥ 3m)</span>
          </label>
          <label className="space-y-0.5">
            <span className={hint}>左侧建筑退线 (m)</span>
            <input
              type="number"
              step="0.5"
              min="0"
              aria-label="左侧建筑退线"
              className={input}
              value={sectionLeftSetbackStr}
              onChange={(e) => setSectionLeftSetbackStr(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>右侧建筑退线 (m)</span>
            <input
              type="number"
              step="0.5"
              min="0"
              aria-label="右侧建筑退线"
              className={input}
              value={sectionRightSetbackStr}
              onChange={(e) => setSectionRightSetbackStr(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>左侧建筑高度 (m，可选)</span>
            <input
              type="number"
              step="1"
              min="0"
              aria-label="左侧建筑高度"
              className={input}
              placeholder="留空不臆造高度"
              value={sectionLeftHeightStr}
              onChange={(e) => setSectionLeftHeightStr(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>右侧建筑高度 (m，可选)</span>
            <input
              type="number"
              step="1"
              min="0"
              aria-label="右侧建筑高度"
              className={input}
              placeholder="留空不臆造高度"
              value={sectionRightHeightStr}
              onChange={(e) => setSectionRightHeightStr(e.currentTarget.value)}
            />
          </label>
        </div>

        {/* Interactive Zone Rows Editor */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">
              断面功能带编排（自左向右 · 共 {sectionZones.length} 带）
            </span>
            <button
              type="button"
              className={button + " !min-h-7 !px-2 text-[10.5px]"}
              onClick={handleAddZone}
            >
              <Plus size={12} aria-hidden="true" />
              添加功能带
            </button>
          </div>

          <div className="flex flex-col gap-1">
            {sectionZones.map((zone, idx) => (
              <div
                key={zone.id ?? idx}
                className="grid grid-cols-[minmax(0,1.2fr)_64px_minmax(0,1fr)_auto_auto] items-center gap-1 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-1"
              >
                <select
                  aria-label={`第 ${idx + 1} 带类型`}
                  className={input + " !min-h-7 !px-1.5 text-[10.5px]"}
                  value={zone.kind}
                  onChange={(e) => {
                    const nextKind = e.currentTarget.value;
                    const spec = STREET_ZONE_KIND_OPTIONS.find((o) => o.value === nextKind);
                    handleUpdateZone(idx, {
                      kind: nextKind,
                      outside_redline: Boolean(spec?.defaultOutsideRedline),
                    });
                  }}
                >
                  {STREET_ZONE_KIND_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  aria-label={`第 ${idx + 1} 带宽度`}
                  className={input + " !min-h-7 !px-1.5 text-[10.5px] tabular-nums"}
                  value={zone.width_m}
                  onChange={(e) => handleUpdateZone(idx, { width_m: e.currentTarget.value })}
                />
                <input
                  type="text"
                  aria-label={`第 ${idx + 1} 带标注`}
                  className={input + " !min-h-7 !px-1.5 text-[10.5px]"}
                  placeholder="标签"
                  value={zone.label ?? ""}
                  onChange={(e) => handleUpdateZone(idx, { label: e.currentTarget.value })}
                />
                <label
                  className="inline-flex cursor-pointer items-center gap-0.5 text-[9.5px] text-[var(--label-secondary,#6e6e73)]"
                  title="勾选表示红线外退线前区（不计入红线宽度守恒）"
                >
                  <input
                    type="checkbox"
                    className="accent-[var(--accent,#0071e3)]"
                    checked={Boolean(zone.outside_redline)}
                    onChange={(e) =>
                      handleUpdateZone(idx, { outside_redline: e.currentTarget.checked })
                    }
                  />
                  <span>线外</span>
                </label>
                <button
                  type="button"
                  aria-label={`移除第 ${idx + 1} 带`}
                  className="rounded p-1 text-[var(--label-tertiary,#86868b)] hover:bg-black/[0.06] hover:text-[var(--status-err,#d70015)]"
                  disabled={sectionZones.length <= 1}
                  onClick={() => handleRemoveZone(idx)}
                >
                  <Trash2 size={12} aria-hidden="true" />
                </button>
              </div>
            ))}
          </div>

          {/* LIVE Client-Side Width Conservation Badge */}
          <div
            data-testid="cartography-section-width-badge"
            className={`flex flex-wrap items-center justify-between gap-1 rounded-[7px] px-2 py-1.5 text-[10.5px] font-semibold tabular-nums ${TONE_BADGE[liveWidthCheck.tone]}`}
          >
            <span>{liveWidthCheck.badgeText}</span>
            <span className="font-normal">
              总廊道宽 {formatCartographyMetric(liveWidthCheck.totalCorridorWidthM, " m", 2)}
            </span>
          </div>

          {/* Live D/H Preview (honest when heights omitted) */}
          <div className="flex items-center justify-between gap-2 rounded-[7px] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1 text-[10px] text-[var(--label-secondary,#6e6e73)]">
            <span>实时街谷高宽比 D/H 预判</span>
            <span className={`rounded-full px-1.5 py-0.5 font-semibold ${TONE_BADGE[liveCanyonPreview.tone]}`}>
              {liveCanyonPreview.ratio !== null ? liveCanyonPreview.display : liveCanyonPreview.label}
            </span>
          </div>
        </div>

        <SpatialSourcePicker
          label="地下综合管线配置（净距冲突自动校核）"
          textareaAriaLabel="地下管线 JSON"
          allowProjectImport={false}
          allowFileUpload={false}
          value={sectionPipesJson}
          onChange={setSectionPipesJson}
          demoSample={{ label: "标准四管（给水/电力/雨水/污水）示例", value: DEMO_SECTION_PIPES }}
          advancedLabel="高级：手动查看/编辑管线数组 JSON"
        />

        <button
          type="button"
          data-testid="cartography-section-compile-btn"
          className={primary}
          disabled={!projectId || !liveWidthCheck.conserved || !sectionStreetName.trim() || !!busy}
          onClick={() => void handleCompileStreetSection()}
        >
          <Ruler size={13} aria-hidden="true" />
          编制街道横断面 (SVG / PNG / DXF)
        </button>

        {sectionResult && (
          <div className={insetCard + " space-y-2"}>
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">
                {sectionResult.street_name} · 红线 {sectionResult.redline_width_m} m
              </span>
              <div className="flex items-center gap-1">
                <StatusPill
                  tone={sectionResult.cjj37_compliant ? "ok" : "warn"}
                  label={sectionResult.cjj37_compliant ? "CJJ 37 达标" : "含规范告警"}
                />
                {sectionCanyonResult && (
                  <StatusPill
                    tone={sectionCanyonResult.tone}
                    label={
                      sectionCanyonResult.ratio !== null
                        ? `D/H ${sectionCanyonResult.ratio.toFixed(2)} · ${sectionResult.enclosure_label || sectionCanyonResult.label}`
                        : sectionResult.enclosure_label || sectionCanyonResult.label
                    }
                  />
                )}
              </div>
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">红线分区合计</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(sectionResult.redline_zone_sum_m, " m", 2)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">建筑间距 D</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(sectionResult.total_corridor_width_m, " m", 2)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">高宽比 D/H</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(sectionResult.d_to_h_ratio, "", 2)}
                </div>
              </div>
            </div>

            {sectionResult.warnings.length > 0 && (
              <ul className="space-y-0.5 text-[10px] text-[var(--status-warn,#b25000)]">
                {sectionResult.warnings.map((w, i) => (
                  <li key={i}>• {formatCartographyWarning(w)}</li>
                ))}
              </ul>
            )}

            {sectionResult.artifact_id &&
              renderFormatButtons(
                sectionResult.artifact_id,
                `${sectionResult.street_name} · 横断面`,
                sectionResult.available_formats,
              )}
          </div>
        )}
      </section>

      {/* Card 3: 连续街景立面与天际线剖面 */}
      <section className={card} data-testid="cartography-card-elevation">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Building2 size={14} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">3. 连续街景立面与天际线剖面</b>
          </div>
          {elevResult && <StatusPill status={elevResult.status} />}
        </div>
        <p className={hint}>
          沿道路中心线正交投影单侧连续沿街建筑立面、计算贴线连续率并叠加法定控高红线，自动识别超限栋号。
        </p>

        <div className="grid grid-cols-2 gap-1.5">
          <label className="space-y-0.5">
            <span className={hint}>街道名称</span>
            <input
              type="text"
              aria-label="立面街道名称"
              className={input}
              value={elevStreetName}
              onChange={(e) => setElevStreetName(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>道路要素引用 (可选)</span>
            <input
              type="text"
              aria-label="道路要素引用"
              className={input}
              placeholder="留空自动读取主干道"
              value={elevRoadRef}
              onChange={(e) => setElevRoadRef(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>投影立面方位</span>
            <select
              aria-label="投影立面方位"
              className={input}
              value={elevSide}
              onChange={(e) => setElevSide(e.currentTarget.value as ElevationSide)}
            >
              {ELEVATION_SIDE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-0.5">
            <span className={hint}>投影景深 (m)</span>
            <input
              type="number"
              step="5"
              min="5"
              aria-label="投影景深"
              className={input}
              value={elevDepthStr}
              onChange={(e) => setElevDepthStr(e.currentTarget.value)}
            />
          </label>
          <label className="col-span-2 space-y-0.5">
            <span className={hint}>法定控高红线 (m，可选；若存在锁定台账则自动以锁定值为准)</span>
            <input
              type="number"
              step="1"
              min="1"
              aria-label="法定控高红线"
              className={input}
              placeholder="留空自动读取规划条件台账"
              value={elevLockedHeightStr}
              onChange={(e) => setElevLockedHeightStr(e.currentTarget.value)}
            />
          </label>
        </div>

        <details className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2">
          <summary className="cursor-pointer text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)]">
            可选：自定义道路中心线 / 沿街建筑图层
          </summary>
          <div className="mt-2 space-y-2">
            <SpatialSourcePicker
              label="道路中心线（留空自动读取工程道路）"
              textareaAriaLabel="道路中心线 JSON"
              geometryHint="line"
              value={elevRoadGeomJson}
              onChange={setElevRoadGeomJson}
              demoSample={{ label: "示范道路中心线", value: DEMO_ELEV_ROAD }}
            />
            <SpatialSourcePicker
              label="沿街建筑（含 height_m / floors 属性）"
              textareaAriaLabel="沿街建筑 JSON"
              geometryHint="polygon"
              value={elevBuildingsJson}
              onChange={setElevBuildingsJson}
              demoSample={{ label: "3 栋沿街天际线示例建筑", value: DEMO_ELEV_BUILDINGS }}
            />
          </div>
        </details>

        <button
          type="button"
          data-testid="cartography-elevation-compile-btn"
          className={primary}
          disabled={!projectId || !elevStreetName.trim() || !!busy}
          onClick={() => void handleCompileElevation()}
        >
          <Building2 size={13} aria-hidden="true" />
          编制街景立面与天际线 (SVG / PNG)
        </button>

        {elevResult && (
          <div className={insetCard + " space-y-2"}>
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">
                {elevResult.street_name} · 投影建筑 {elevResult.projected_building_count} 栋
              </span>
              {elevResult.height_limit_breach_ids.length > 0 ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-0.5 text-[10px] font-semibold text-[var(--status-err,#d70015)]">
                  <AlertTriangle size={11} aria-hidden="true" />
                  超限 {elevResult.height_limit_breach_ids.length} 栋
                </span>
              ) : elevResult.locked_max_height_m !== null ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-0.5 text-[10px] font-semibold text-[var(--status-ok,#248a3d)]">
                  <ShieldCheck size={11} aria-hidden="true" />
                  控高合规 · 0 栋超限
                </span>
              ) : null}
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">贴线连续率</div>
                <div className="font-semibold tabular-nums">
                  {formatContinuityRatioPct(elevResult.street_wall_continuity_ratio)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">最大立面高度</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(elevResult.max_facade_height_m, " m", 1)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">平均立面高度</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(elevResult.mean_facade_height_m, " m", 1)}
                </div>
              </div>
              <div className={statTile + " !p-1.5"}>
                <div className="text-[10px] text-[var(--label-secondary,#6e6e73)]">法定控高红线</div>
                <div className="font-semibold tabular-nums">
                  {formatCartographyMetric(elevResult.locked_max_height_m, " m", 1)}
                </div>
              </div>
            </div>

            {elevResult.height_limit_breach_ids.length > 0 && (
              <div className="rounded-[6px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] p-1.5 text-[10px] text-[var(--status-err,#d70015)]">
                超限建筑编号：{elevResult.height_limit_breach_ids.join("、")}
              </div>
            )}

            {elevResult.warnings.length > 0 && (
              <ul className="space-y-0.5 text-[10px] text-[var(--status-warn,#b25000)]">
                {elevResult.warnings.map((w, i) => (
                  <li key={i}>• {formatCartographyWarning(w)}</li>
                ))}
              </ul>
            )}

            {elevResult.artifact_id &&
              renderFormatButtons(
                elevResult.artifact_id,
                `${elevResult.street_name} · 街景立面`,
                elevResult.available_formats,
              )}
          </div>
        )}
      </section>

      {/* Card 4: 零漂移矢量空间结构意向图 */}
      <section className={card} data-testid="cartography-card-diagram">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Compass size={14} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">4. 零漂移矢量空间结构意向图</b>
          </div>
          {diagramResult && <StatusPill status={diagramResult.status} />}
        </div>

        {/* Explicit C2 Zero-Drift Guardrail Banner */}
        <div className="flex items-start gap-1.5 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--accent-tint,rgba(0,113,227,0.06))] p-2 text-[10.5px] text-[var(--label-primary,#1d1d1f)]">
          <ShieldCheck size={13} aria-hidden="true" className="mt-0.5 shrink-0 text-[var(--accent,#0071e3)]" />
          <span>
            <strong>C2 零漂移红线：</strong>仅支持实体语义引用（parcel_ref / road_ref / building_id / anchor_id），严禁注入原生经纬度或几何坐标。
          </span>
        </div>

        <div className="grid grid-cols-2 gap-1.5">
          <label className="col-span-2 space-y-0.5">
            <span className={hint}>意向图类型</span>
            <select
              aria-label="空间结构意向图类型"
              className={input}
              value={diagramKind}
              onChange={(e) => setDiagramKind(e.currentTarget.value as StructureDiagramKind)}
            >
              {DIAGRAM_KIND_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-0.5">
            <span className={hint}>图幅标题</span>
            <input
              type="text"
              aria-label="空间结构图标题"
              className={input}
              value={diagramTitle}
              onChange={(e) => setDiagramTitle(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-0.5">
            <span className={hint}>输出比例尺</span>
            <select
              aria-label="空间结构图比例尺"
              className={input}
              value={diagramScaleStr}
              onChange={(e) => setDiagramScaleStr(e.currentTarget.value)}
            >
              {CONTROL_SHEET_SCALE_OPTIONS.map((opt) => (
                <option key={opt.value || "auto"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        <label className="inline-flex cursor-pointer items-center gap-1.5 text-[10.5px]">
          <input
            type="checkbox"
            className="accent-[var(--accent,#0071e3)]"
            checked={diagramStrictRefs}
            onChange={(e) => setDiagramStrictRefs(e.currentTarget.checked)}
          />
          <span>严格语义引用模式（存在未解析实体 ID 时不降级出图）</span>
        </label>

        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <span className={hint}>语义结构定义（仅允许实体 ID 引用，严禁原始经纬度）</span>
            <button
              type="button"
              onClick={() => {
                setDiagramSpecJson(DEMO_DIAGRAM_SPEC);
                if (diagramError) setDiagramError("");
              }}
              className="inline-flex items-center gap-1 rounded-[7px] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-0.5 text-[10.5px] font-medium text-[var(--accent,#0071e3)] hover:bg-[rgba(0,113,227,0.16)]"
            >
              <Sparkles size={11} aria-hidden="true" />
              填入教学示例结构
            </button>
          </div>
          <SpatialSourcePicker
            label="空间结构语义引用（一轴一核一组团）"
            textareaAriaLabel="空间结构语义定义 JSON"
            textareaTestId="cartography-diagram-spec-input"
            allowProjectImport={false}
            allowFileUpload={false}
            value={diagramSpecJson}
            onChange={(next) => {
              setDiagramSpecJson(next);
              if (diagramError) setDiagramError("");
            }}
            demoSample={{ label: "一轴一核一组团语义示例", value: DEMO_DIAGRAM_SPEC }}
            advancedLabel="高级：手动查看/编辑语义 spec JSON"
          />
          <SpatialSourcePicker
            label="自定义真实底图（留空自动读取当前工程底图）"
            textareaAriaLabel="自定义底图 JSON"
            geometryHint="any"
            value={diagramBasemapJson}
            onChange={setDiagramBasemapJson}
            demoSample={{ label: "示范片区底图数据包", value: DEMO_DIAGRAM_BASEMAP }}
            advancedLabel="高级：手动查看/编辑自定义底图 JSON"
          />
        </div>

        {diagramError && (
          <div
            data-testid="cartography-diagram-error"
            role="alert"
            className="flex items-start gap-1.5 rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] p-2 text-[10.5px] text-[var(--status-err,#d70015)]"
          >
            <AlertTriangle size={13} aria-hidden="true" className="mt-0.5 shrink-0" />
            <span className="min-w-0 break-words">{diagramError}</span>
          </div>
        )}

        <button
          type="button"
          data-testid="cartography-diagram-compile-btn"
          className={primary}
          disabled={!projectId || !diagramTitle.trim() || !!busy}
          onClick={() => void handleCompileStructureDiagram()}
        >
          <Compass size={13} aria-hidden="true" />
          编制零漂移空间结构意向图 (SVG / PNG)
        </button>

        {diagramResult && (
          <div className={insetCard + " space-y-2"}>
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">
                {diagramResult.title}
                {diagramResult.scale_label ? ` · ${diagramResult.scale_label}` : ""}
              </span>
              {diagramResult.zero_drift_verification && (
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                    diagramResult.zero_drift_verification.all_elements_grounded &&
                    diagramResult.zero_drift_verification.raw_coords_rejected
                      ? TONE_BADGE.ok
                      : TONE_BADGE.warn
                  }`}
                >
                  <ShieldCheck size={11} aria-hidden="true" />
                  零漂移校验 · 漂移{" "}
                  {typeof diagramResult.zero_drift_verification.max_anchor_drift_m === "number" &&
                  Number.isFinite(diagramResult.zero_drift_verification.max_anchor_drift_m)
                    ? `${diagramResult.zero_drift_verification.max_anchor_drift_m.toFixed(2)} m`
                    : MISSING_DATA_LABEL}{" "}
                  · 已锚定 {diagramResult.zero_drift_verification.resolved_ref_count} 项
                </span>
              )}
            </div>

            {diagramResult.analysis_crs && (
              <p className={hint}>分析坐标系：{diagramResult.analysis_crs}</p>
            )}

            {diagramResult.unresolved_refs.length > 0 && (
              <div className="rounded-[6px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] p-1.5 text-[10px] text-[var(--status-warn,#b25000)]">
                未解析实体引用：{diagramResult.unresolved_refs.join("、")}
              </div>
            )}

            {diagramResult.missing_inputs.length > 0 && (
              <div className="rounded-[6px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] p-1.5 text-[10px] text-[var(--status-warn,#b25000)]">
                缺失底图要素：{diagramResult.missing_inputs.join("、")}
              </div>
            )}

            {diagramResult.artifact_id &&
              renderFormatButtons(
                diagramResult.artifact_id,
                diagramResult.title,
                diagramResult.available_formats,
              )}
          </div>
        )}
      </section>

      {disclaimerText && (
        <p className="px-1 text-[10px] leading-relaxed text-[var(--label-tertiary,#86868b)]">
          {disclaimerText}
        </p>
      )}
    </div>
  );
}
