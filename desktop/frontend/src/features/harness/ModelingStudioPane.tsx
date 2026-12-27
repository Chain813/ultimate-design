import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { Box, Camera, Check, Crosshair, Download, FileCode2, GitCompare, Lock, RefreshCw, Send, Sliders, Sun, Trash2, Upload } from "lucide-react";
import type { Project } from "./contract";
import { locateOverlay, type HarnessOverlay } from "./overlay";
import { button, card, hint, input, insetCard, Options, primary, row, section, statTile } from "./HarnessControls";
import {
  buildSceneIr,
  captureDccViewport,
  downloadBlenderAddon,
  downloadSketchupPluginRbz,
  editSceneIr,
  exportBlenderBundle,
  exportCadDxfBundle,
  exportSketchupBundle,
  getDccBridgesStatus,
  getSceneIr,
  importAuditCadDxf,
  listSceneIrs,
  raytraceScene3d,
  syncLiveDccBridge,
  triggerBlobDownload,
  type CadExportMode,
  type CadImportAuditResponse,
  type DccBridgesStatusResponse,
  type DccTarget,
  type DccViewportCaptureResponse,
  type ModelingStatus,
  type Raytrace3dResponse,
  type RoofType,
  type SceneIrListItem,
  type SceneIrResponse,
  type StandardSolarDay,
} from "./modelingClient";
import {
  buildBuildingSemanticEditOps,
  CAD_EXPORT_MODE_OPTIONS,
  extractModelingOverlay,
  extractSceneBuildings,
  formatBridgeStatusBadge,
  formatFileSizeKb,
  formatRaytrace3dSummary,
  formatSceneSummary,
  MATERIAL_OPTIONS,
  MODELING_SUBTABS,
  normalizeModelingSubTab,
  ROOF_TYPE_OPTIONS,
  STANDARD_DAY_OPTIONS,
  summarizeDxfAudit,
  type ModelingSubTab,
} from "./modelingLogic";
import type { HarnessWorkspaceState } from "./workspaceState";
import {
  CognitionApiError,
  computeDesignLockDiff,
  confirmDesignLocks,
  deleteDesignLock,
  listDesignLocks,
  rebalanceDesignLocks,
  type DesignLockDiffResponse,
  type DesignLocksRebalanceResponse,
  type HumanDesignLockRecord,
} from "./cognitionClient";
import {
  formatCognitionCount,
  formatCognitionNumber,
  formatDiffKindBadge,
  formatLockComplianceSummary,
  formatLockKindLabel,
  type CognitionTone,
} from "./cognitionLogic";
import { formatFetchErrorMessage, isIgnorableFetchError } from "./l4Logic";

const LOCK_TONE_CLASS: Record<CognitionTone, string> = {
  accent: "bg-[var(--accent-tint,rgba(0,113,227,0.10))] text-[var(--accent,#0071e3)]",
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  warn: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
  err: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  violet: "bg-[rgba(124,58,237,0.10)] text-[#6d28d9]",
  neutral: "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]",
};

const STATUS_BADGE: Record<ModelingStatus, string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
};

function StatusPill({ tone, label }: { tone: ModelingStatus; label: string }) {
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${STATUS_BADGE[tone]}`}>
      {label}
    </span>
  );
}

function isSafeImageDataUrl(url: string | null | undefined): url is string {
  return typeof url === "string" && /^data:image\/(png|jpeg|webp);base64,/i.test(url);
}

interface Props {
  project: Project;
  map: MapLibre;
  workspace: HarnessWorkspaceState;
  active?: boolean;
  initialSubTab?: string;
  launchNonce?: number;
  onOverlay: (value: HarnessOverlay | null) => void;
}

export function ModelingStudioPane({
  project,
  map,
  workspace,
  active = true,
  initialSubTab,
  launchNonce,
  onOverlay,
}: Props) {
  const [subTab, setSubTab] = useState<ModelingSubTab>(() => normalizeModelingSubTab(initialSubTab) ?? "scene");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pickedRef, setPickedRef] = useState("");

  // Scene IR & 3D Raytrace state
  const [variant, setVariant] = useState<"A" | "B">(() => workspace.latestMassingVariant ?? "A");
  const [includeExisting, setIncludeExisting] = useState(true);
  const [sceneList, setSceneList] = useState<SceneIrListItem[]>([]);
  const [scene, setScene] = useState<SceneIrResponse | null>(null);
  const [raytrace, setRaytrace] = useState<Raytrace3dResponse | null>(null);
  const [raytraceDay, setRaytraceDay] = useState<StandardSolarDay>("dahan");

  // Semantic edit form state
  const [editBuildingId, setEditBuildingId] = useState("");
  const [editPodiumFloors, setEditPodiumFloors] = useState("");
  const [editTowerFloors, setEditTowerFloors] = useState("");
  const [editRoofType, setEditRoofType] = useState<RoofType | "">("");
  const [editMaterialId, setEditMaterialId] = useState("");
  const [editSetbackM, setEditSetbackM] = useState("");

  // CAD DXF state
  const [cadFilename, setCadFilename] = useState("upload.dxf");
  const [cadText, setCadText] = useState("");
  const [cadBase64, setCadBase64] = useState<string | null>(null);
  const [cadAudit, setCadAudit] = useState<CadImportAuditResponse | null>(null);
  const [cadExportMode, setCadExportMode] = useState<CadExportMode>("both");
  const [cadTitleblock, setCadTitleblock] = useState(true);
  const [cadHatch, setCadHatch] = useState(true);
  const [cadDims, setCadDims] = useState(true);

  // SketchUp & Blender state
  const [suDay, setSuDay] = useState<StandardSolarDay>("dahan");
  const [blenderDay, setBlenderDay] = useState<StandardSolarDay>("dahan");
  const [bridgeStatus, setBridgeStatus] = useState<DccBridgesStatusResponse | null>(null);
  const [suToken, setSuToken] = useState("");
  const [blenderToken, setBlenderToken] = useState("");
  const [suCapture, setSuCapture] = useState<DccViewportCaptureResponse | null>(null);
  const [blenderCapture, setBlenderCapture] = useState<DccViewportCaptureResponse | null>(null);

  // L6-F Human-Edit Diff & Human-Only Design Locks state
  const [baselineBuildings, setBaselineBuildings] = useState<unknown[] | null>(null);
  const [editedOverrideJson, setEditedOverrideJson] = useState("");
  const [diffResult, setDiffResult] = useState<DesignLockDiffResponse | null>(null);
  const [selectedProposedLockIds, setSelectedProposedLockIds] = useState<string[]>([]);
  const [activeLocks, setActiveLocks] = useState<HumanDesignLockRecord[]>([]);
  const [rebalanceResult, setRebalanceResult] = useState<DesignLocksRebalanceResponse | null>(null);
  const [lockOverlayFc, setLockOverlayFc] = useState<HarnessOverlay["data"] | null>(null);

  useEffect(() => {
    const next = normalizeModelingSubTab(initialSubTab);
    if (next) setSubTab(next);
  }, [initialSubTab, launchNonce]);

  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;

  const loadSceneList = useCallback(
    async (signal?: AbortSignal) => {
      const reqProjectId = project.project;
      try {
        const res = await listSceneIrs(reqProjectId, 20, signal);
        if (!signal?.aborted && activeProjectRef.current === reqProjectId) {
          setSceneList(Array.isArray(res?.items) ? res.items : []);
        }
      } catch (e) {
        if (activeProjectRef.current !== reqProjectId) return;
        if (isIgnorableFetchError(e, signal)) {
          if (!signal?.aborted && !(e instanceof DOMException && e.name === "AbortError")) {
            setSceneList([]);
          }
          return;
        }
        setError(formatFetchErrorMessage(e, "读取场景模型列表失败"));
      }
    },
    [project.project],
  );

  // Reset L6-F project-scoped design-lock state when active project changes
  useEffect(() => {
    setBaselineBuildings(null);
    setEditedOverrideJson("");
    setDiffResult(null);
    setSelectedProposedLockIds([]);
    setActiveLocks([]);
    setRebalanceResult(null);
    setLockOverlayFc(null);
  }, [project.project]);

  const loadDesignLocks = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = await listDesignLocks(project.project, true, 100, signal);
        if (!signal?.aborted) {
          setActiveLocks(Array.isArray(res?.items) ? res.items : []);
        }
      } catch (e) {
        if (signal?.aborted) return;
        if (e instanceof DOMException && e.name === "AbortError") return;
        if (e instanceof CognitionApiError && e.status === 404) {
          setActiveLocks([]);
          return;
        }
        setError(e instanceof Error ? `读取人工设计意图锁失败：${e.message}` : "读取人工设计意图锁失败");
      }
    },
    [project.project],
  );

  // Only fetch saved scene list once the modeling pane is actually active (never on default r0).
  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void loadSceneList(ctrl.signal);
    return () => ctrl.abort();
  }, [active, loadSceneList]);

  // Read-only fetch of confirmed human design locks when active in scene or cad subtabs.
  useEffect(() => {
    if (!active || (subTab !== "scene" && subTab !== "cad")) return;
    const ctrl = new AbortController();
    void loadDesignLocks(ctrl.signal);
    return () => ctrl.abort();
  }, [active, subTab, loadDesignLocks]);

  const buildings = useMemo(() => extractSceneBuildings(scene?.scene_ir), [scene?.scene_ir]);
  const sceneSummary = useMemo(() => formatSceneSummary(scene), [scene]);
  const raytraceSummary = useMemo(() => formatRaytrace3dSummary(raytrace), [raytrace]);
  const cadSummary = useMemo(() => summarizeDxfAudit(cadAudit), [cadAudit]);

  const suBadge = useMemo(
    () => formatBridgeStatusBadge(bridgeStatus?.bridges?.sketchup, 19831, bridgeStatus?.host),
    [bridgeStatus],
  );
  const blenderBadge = useMemo(
    () => formatBridgeStatusBadge(bridgeStatus?.bridges?.blender, 19832, bridgeStatus?.host),
    [bridgeStatus],
  );

  // Keep selected edit building synchronized with loaded Scene IR
  useEffect(() => {
    if (!buildings.length) return;
    const exists = buildings.some((b) => b.building_id === editBuildingId);
    if (!exists) {
      const first = buildings.find((b) => b.role === "proposed") ?? buildings[0];
      setEditBuildingId(first.building_id);
      setEditPodiumFloors(first.podium_floors != null ? String(first.podium_floors) : "");
      setEditTowerFloors(first.tower_floors != null ? String(first.tower_floors) : "");
      setEditRoofType((first.roof_type as RoofType) || "");
      setEditMaterialId(first.material_id || "");
    }
  }, [buildings, editBuildingId]);

  const activeOverlayFc = useMemo(() => {
    if ((subTab === "scene" || subTab === "cad") && lockOverlayFc) {
      return lockOverlayFc;
    }
    if (subTab === "cad") return extractModelingOverlay(cadAudit?.preview_geojson);
    if (subTab === "scene") {
      return extractModelingOverlay(raytrace?.overlay_geojson) ?? extractModelingOverlay(scene?.overlay_geojson);
    }
    return extractModelingOverlay(scene?.overlay_geojson);
  }, [subTab, lockOverlayFc, cadAudit, raytrace, scene]);

  useEffect(() => {
    if (!active) return;
    if (!activeOverlayFc) {
      onOverlay(null);
      return;
    }
    onOverlay({
      data: activeOverlayFc,
      selected: pickedRef,
      pick: (ref) => setPickedRef(ref),
    });
  }, [active, activeOverlayFc, pickedRef, onOverlay]);

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : `${label}未完成，请重试。`);
    } finally {
      setBusy("");
    }
  };

  const handleBuildScene = () =>
    runAction("正在构建 CityJSON 场景模型 IR", async () => {
      const res = await buildSceneIr({
        project_id: project.project,
        variant,
        include_existing_buildings: includeExisting,
        crs_mode: "cgcs2000_3deg",
        persist: true,
      });
      setScene(res);
      setBaselineBuildings(Array.isArray(res.scene_ir?.buildings) ? res.scene_ir.buildings : null);
      setLockOverlayFc(null);
      setRaytrace(null);
      setPickedRef("");
      const ov = extractModelingOverlay(res.overlay_geojson);
      if (ov) onOverlay({ data: ov, selected: "", pick: setPickedRef });
      setNotice(`已生成场景模型 ${res.scene_id}（Rev.${res.scene_revision}）。`);
      void loadSceneList();
    });

  const handleSelectScene = (sceneId: string) => {
    if (!sceneId) return;
    void runAction("正在加载场景模型", async () => {
      const res = await getSceneIr(sceneId, project.project);
      setScene(res);
      setBaselineBuildings(Array.isArray(res.scene_ir?.buildings) ? res.scene_ir.buildings : null);
      setLockOverlayFc(null);
      setRaytrace(null);
      setNotice(`已切换至场景模型 ${res.scene_id}。`);
    });
  };

  const handlePickBuilding = (id: string) => {
    setEditBuildingId(id);
    const b = buildings.find((item) => item.building_id === id);
    if (!b) return;
    setEditPodiumFloors(b.podium_floors != null ? String(b.podium_floors) : "");
    setEditTowerFloors(b.tower_floors != null ? String(b.tower_floors) : "");
    setEditRoofType((b.roof_type as RoofType) || "");
    setEditMaterialId(b.material_id || "");
  };

  const handleApplySemanticEdit = () => {
    if (!scene) {
      setError("请先构建或加载场景模型 IR。");
      return;
    }
    const targetBuilding = buildings.find((b) => b.building_id === editBuildingId);
    const { operations, error: validationErr } = buildBuildingSemanticEditOps({
      buildingId: editBuildingId,
      podiumFloors: editPodiumFloors,
      towerFloors: editTowerFloors,
      roofType: editRoofType,
      materialId: editMaterialId,
      parcelId: targetBuilding?.parcel_id ?? undefined,
      setbackM: editSetbackM,
    });
    if (validationErr) {
      setError(validationErr);
      return;
    }
    void runAction("正在应用语义修改并重算指标", async () => {
      const res = await editSceneIr(scene.scene_id, {
        project_id: project.project,
        operations,
        persist: true,
      });
      setScene(res);
      setRaytrace(null);
      setNotice(`语义修改已生效（Rev.${res.scene_revision}），已重算容积率与建筑面积。`);
    });
  };

  const handleRunRaytrace = () => {
    if (!scene) {
      setError("请先构建场景模型 IR，再运行真 3D 光追。");
      return;
    }
    void runAction("正在执行 trimesh 真 3D 日照与视廊光追", async () => {
      const res = await raytraceScene3d(scene.scene_id, {
        project_id: project.project,
        standard_day: raytraceDay,
        step_minutes: 15,
        svf_grid_step_m: 20,
      });
      setRaytrace(res);
      const ov = extractModelingOverlay(res.overlay_geojson);
      if (ov) {
        onOverlay({ data: ov, selected: "", pick: setPickedRef });
      }
      setNotice(`真 3D 光追完成（${raytraceDay === "dahan" ? "大寒日" : "冬至日"}），已叠加三维分析图层。`);
    });
  };

  const handleCadFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setCadFilename(file.name);
    setError("");
    if (file.name.toLowerCase().endsWith(".dwg")) {
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let binary = "";
      for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
      setCadBase64(btoa(binary));
      setCadText("");
      setNotice(`已载入 ${file.name}，点击「校核导入 DXF」查看格式提示。`);
    } else {
      const text = await file.text();
      setCadText(text);
      setCadBase64(null);
      setNotice(`已载入 ${file.name}（${formatFileSizeKb(file.size)}）。`);
    }
  };

  const handleCadAudit = () => {
    if (!cadText.trim() && !cadBase64) {
      setError("请先选择 DXF 文件或粘贴 DXF 文本内容。");
      return;
    }
    void runAction("正在校核 CAD 图纸", async () => {
      const res = await importAuditCadDxf({
        project_id: project.project,
        filename: cadFilename || "upload.dxf",
        dxf_text: cadBase64 ? null : cadText,
        dxf_base64: cadBase64,
      });
      setCadAudit(res);
      setLockOverlayFc(null);
      const ov = extractModelingOverlay(res.preview_geojson);
      if (ov) onOverlay({ data: ov, selected: "", pick: setPickedRef });
      setNotice(res.reason_code === "UNSUPPORTED_BINARY_DWG" ? "已识别为二进制 DWG，请按提示转为 DXF。" : `图纸校核完成：${res.filename}`);
    });
  };

  const handleCadExport = () =>
    runAction("正在导出国标 CAD 图纸包 (.zip)", async () => {
      const res = await exportCadDxfBundle({
        project_id: project.project,
        scene_id: scene?.scene_id ?? null,
        mode: cadExportMode,
        include_titleblock: cadTitleblock,
        include_hatch: cadHatch,
        include_dims: cadDims,
      });
      triggerBlobDownload(res.blob, res.filename);
      setNotice(`已下载 ${res.filename}（${formatFileSizeKb(res.sizeBytes)} · ${res.gb45438}）。`);
    });

  const handleSketchupExport = () =>
    runAction("正在编译 SketchUp 建模包 (.dae+.rb)", async () => {
      const res = await exportSketchupBundle({
        project_id: project.project,
        scene_id: scene?.scene_id ?? null,
        standard_day: suDay,
      });
      triggerBlobDownload(res.blob, res.filename);
      setNotice(`已下载 ${res.filename}（${formatFileSizeKb(res.sizeBytes)}）。`);
    });

  const handleSketchupRbz = () =>
    runAction("正在打包 SketchUp 实时桥接插件 (.rbz)", async () => {
      const res = await downloadSketchupPluginRbz(project.project);
      triggerBlobDownload(res.blob, res.filename);
      setNotice(`已下载插件 ${res.filename}（${formatFileSizeKb(res.sizeBytes)}）。`);
    });

  const handleBlenderExport = () =>
    runAction("正在编译 Blender 建模包 (.glb+bpy)", async () => {
      const res = await exportBlenderBundle({
        project_id: project.project,
        scene_id: scene?.scene_id ?? null,
        standard_day: blenderDay,
      });
      triggerBlobDownload(res.blob, res.filename);
      setNotice(`已下载 ${res.filename}（${formatFileSizeKb(res.sizeBytes)}）。`);
    });

  const handleBlenderAddon = () =>
    runAction("正在下载 Blender 实时插件 (.py)", async () => {
      const res = await downloadBlenderAddon(project.project);
      triggerBlobDownload(res.blob, res.filename);
      setNotice(`已下载插件 ${res.filename}（${formatFileSizeKb(res.sizeBytes)}）。`);
    });

  const handleProbeBridges = () =>
    runAction("正在探测本机 DCC 实时桥接", async () => {
      const res = await getDccBridgesStatus(project.project, "127.0.0.1");
      setBridgeStatus(res);
      setNotice("已完成本机回环桥接状态探测（127.0.0.1）。");
    });

  const handleSyncBridge = (target: DccTarget, token: string, day: StandardSolarDay) =>
    runAction(`正在实时同步至 ${target === "sketchup" ? "SketchUp" : "Blender"}`, async () => {
      const res = await syncLiveDccBridge(target, {
        project_id: project.project,
        scene_id: scene?.scene_id ?? null,
        host: "127.0.0.1",
        bridge_token: token.trim() || null,
        standard_day: day,
        camera_preset: "Birdseye_SW",
      });
      setNotice(res.connected ? `已同步至 ${target}（${res.scene_id || "当前场景"}）。` : `桥接离线：${res.reason_code || "请先启动桌面插件"}`);
    });

  const handleCaptureBridge = (target: DccTarget, token: string) =>
    runAction(`正在抓取 ${target === "sketchup" ? "SketchUp" : "Blender"} 视口预览`, async () => {
      const res = await captureDccViewport(target, {
        project_id: project.project,
        scene_id: scene?.scene_id ?? null,
        host: "127.0.0.1",
        bridge_token: token.trim() || null,
        camera_preset: "Birdseye_SW",
        width: 960,
        height: 640,
        fallback_white_model: true,
      });
      if (target === "sketchup") setSuCapture(res);
      else setBlenderCapture(res);
      setNotice(`视口预览已就绪（${res.mode || res.status}）。`);
    });

  const handleComputeDiff = () => {
    let parsedOverride: unknown = undefined;
    const trimmed = editedOverrideJson.trim();
    if (trimmed) {
      try {
        parsedOverride = JSON.parse(trimmed);
      } catch (e) {
        setError(`改图 JSON 覆盖解析失败：${e instanceof Error ? e.message : "请检查格式"}`);
        return;
      }
    }
    void runAction("正在计算改图几何 Diff 并提取候选设计锁", async () => {
      const currentSceneBuildings = Array.isArray(scene?.scene_ir?.buildings)
        ? scene?.scene_ir?.buildings
        : undefined;
      const res = await computeDesignLockDiff({
        project_id: project.project,
        baseline_buildings: baselineBuildings ?? currentSceneBuildings,
        edited_buildings:
          parsedOverride !== undefined
            ? parsedOverride
            : subTab === "scene" && baselineBuildings && currentSceneBuildings
            ? currentSceneBuildings
            : undefined,
        imported_dxf_audit:
          subTab === "cad" && cadAudit
            ? (cadAudit as unknown as Record<string, unknown>)
            : null,
        move_threshold_m: 0.5,
        height_threshold_m: 0.3,
      });
      setDiffResult(res);
      const proposedIds = (res.proposed_locks ?? []).map((l) => l.lock_id);
      setSelectedProposedLockIds(proposedIds);
      const ov = extractModelingOverlay(res.overlay_geojson);
      if (ov) {
        setLockOverlayFc(ov);
        onOverlay({ data: ov, selected: "", pick: setPickedRef });
      }
      const changeCount = Array.isArray(res.changes) ? res.changes.length : null;
      const proposedCount = Array.isArray(res.proposed_locks) ? res.proposed_locks.length : null;
      setNotice(
        `Diff 计算完成：检出 ${formatCognitionCount(changeCount)} 处变更，提取 ${formatCognitionCount(proposedCount)} 项候选设计意图锁。`,
      );
    });
  };

  const toggleProposedLock = (lockId: string) => {
    setSelectedProposedLockIds((cur) =>
      cur.includes(lockId) ? cur.filter((id) => id !== lockId) : [...cur, lockId],
    );
  };

  const handleConfirmLocks = () => {
    const chosen = (diffResult?.proposed_locks ?? []).filter((l) =>
      selectedProposedLockIds.includes(l.lock_id),
    );
    if (chosen.length === 0) {
      setError("请至少勾选 1 项候选设计意图锁后再确认。");
      return;
    }
    void runAction("正在写入人工确认设计意图锁", async () => {
      const res = await confirmDesignLocks({
        project_id: project.project,
        locks: chosen,
        source_diff_id: diffResult?.diff_id ?? null,
        confirmed_by: "human_ui",
      });
      if (Array.isArray(res.active_locks)) {
        setActiveLocks(res.active_locks);
      } else {
        await loadDesignLocks();
      }
      setNotice(`已由人工确认 ${formatCognitionCount(res.confirmed_count)} 项设计意图锁，AI 后续重算将严格冻结这些要素。`);
    });
  };

  const handleDeleteLock = (lockId: string) =>
    runAction("正在解除人工设计意图锁", async () => {
      await deleteDesignLock(lockId, project.project);
      setActiveLocks((cur) => cur.filter((l) => l.lock_id !== lockId));
      setNotice(`已解除设计意图锁 ${lockId}。`);
    });

  const handleRebalanceLocks = () =>
    runAction("正在冻结人工设计锁并自动配平其余地块", async () => {
      const res = await rebalanceDesignLocks({
        project_id: project.project,
        active_locks: activeLocks.length > 0 ? activeLocks : undefined,
        floor_height_m: 3.2,
        setback_m: 5.0,
      });
      setRebalanceResult(res);
      const ov = extractModelingOverlay(res.overlay_geojson);
      if (ov) {
        setLockOverlayFc(ov);
        onOverlay({ data: ov, selected: "", pick: setPickedRef });
      }
      const lockedCnt = Array.isArray(res.locked_buildings) ? res.locked_buildings.length : null;
      const infillCnt = Array.isArray(res.infill_buildings) ? res.infill_buildings.length : null;
      setNotice(
        `锁后自动配平完成：冻结 ${formatCognitionCount(lockedCnt)} 栋锁定建筑，在其余可建区配平 ${formatCognitionCount(infillCnt)} 栋体块（FAR ${formatCognitionNumber(res.metrics?.achieved_far, "", 2)}）。`,
      );
    });

  const handleLocateOverlay = () => {
    if (!activeOverlayFc || !locateOverlay(map, activeOverlayFc.features, "", 420)) {
      setError("当前结果暂无可定位的空间几何。");
    }
  };

  return (
    <div data-testid="modeling-studio-pane" className="flex flex-col gap-2.5">
      <div
        role="tablist"
        aria-label="三维建模与软件联动"
        className="grid grid-cols-2 gap-1 rounded-[10px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-1"
      >
        {MODELING_SUBTABS.map(([id, label]) => {
          const selected = subTab === id;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={selected}
              data-testid={`modeling-tab-${id}`}
              className={`rounded-[7px] px-2 py-1.5 text-[11px] font-medium transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-[var(--accent,#0071e3)] ${
                selected
                  ? "bg-[var(--surface-paper,#ffffff)] font-semibold text-[var(--accent,#0071e3)] shadow-2xs"
                  : "text-[var(--label-secondary,#6e6e73)] hover:text-[var(--label-primary,#1d1d1f)]"
              }`}
              onClick={() => setSubTab(id)}
            >
              {label}
            </button>
          );
        })}
      </div>

      {busy && (
        <p className="rounded-lg bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2.5 py-1.5 text-[11px] text-[var(--accent,#0071e3)]" role="status">
          {busy}…
        </p>
      )}
      {notice && !error && (
        <p className="rounded-lg bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] text-[var(--status-ok,#248a3d)]" role="status">
          {notice}
        </p>
      )}
      {error && (
        <div className="rounded-lg bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]" role="alert">
          {error}
        </div>
      )}

      {/* ── Subtab 1: Scene IR & True 3D Raytrace ── */}
      {subTab === "scene" && (
        <div role="tabpanel" aria-label="场景模型与真3D物理" className="flex flex-col gap-2.5">
          <section className={card}>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold">
                <Box size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
                <span>CityJSON 统一场景模型 IR</span>
              </div>
              {sceneSummary && <span className="apple-badge-accent">{sceneSummary.revisionLabel}</span>}
            </div>
            <p className={hint}>基于现状只读库与 S4 体块方案确定性编译 CGCS2000 局部米制三维场景，不修改原始台账。</p>

            <Options<"A" | "B">
              label="体块方案版本"
              value={variant}
              items={[["A", "方案 A"], ["B", "方案 B"]]}
              change={setVariant}
            />
            <label className="flex items-center gap-2 text-[11.5px]">
              <input
                type="checkbox"
                className="size-3.5 accent-[var(--accent,#0071e3)]"
                checked={includeExisting}
                onChange={(e) => setIncludeExisting(e.currentTarget.checked)}
              />
              包含现状保留建筑作为周边遮挡体
            </label>
            <button
              type="button"
              data-testid="modeling-build-scene"
              className={primary}
              onClick={() => void handleBuildScene()}
            >
              <Box size={14} aria-hidden="true" />
              构建场景模型 IR
            </button>

            {sceneList.length > 0 && (
              <div className="space-y-1">
                <label className={hint} htmlFor="ud-scene-select">切换已保存场景快照</label>
                <select
                  id="ud-scene-select"
                  data-testid="modeling-scene-select"
                  aria-label="已保存场景快照"
                  className={input}
                  value={scene?.scene_id || ""}
                  onChange={(e) => handleSelectScene(e.currentTarget.value)}
                >
                  <option value="">选择场景模型…</option>
                  {sceneList.map((item) => (
                    <option key={item.scene_id} value={item.scene_id}>
                      {item.scene_id} · {item.variant ? `方案 ${item.variant}` : "默认"} · Rev.{item.scene_revision ?? 1}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {sceneSummary && (
              <div data-testid="modeling-scene-summary" className="space-y-2 pt-1">
                <div className={insetCard}>
                  <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-[var(--label-secondary,#6e6e73)]">
                    <span className="apple-badge-neutral">{sceneSummary.cityjsonVersion}</span>
                    <span className="apple-badge-neutral">{sceneSummary.crsLabel}</span>
                    <span>局部原点 {sceneSummary.originLabel}</span>
                  </div>
                </div>
                <dl className="grid grid-cols-2 gap-1.5">
                  {sceneSummary.tiles.map((t) => (
                    <div key={t.key} className={statTile}>
                      <dt className={hint}>{t.label}</dt>
                      <dd className="text-xs font-semibold tabular-nums">{t.value}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
          </section>

          <section className={card}>
            <div className="font-semibold">建筑语义编辑</div>
            <p className={hint}>仅通过语义参数修改裙房/塔楼层数、屋顶与退界，由引擎重新计算三维顶点与指标。</p>
            <select
              aria-label="选择建筑"
              data-testid="modeling-edit-building"
              className={input}
              value={editBuildingId}
              onChange={(e) => handlePickBuilding(e.currentTarget.value)}
            >
              <option value="">{buildings.length ? "选择建筑对象" : "请先构建场景模型 IR"}</option>
              {buildings.map((b) => (
                <option key={b.building_id} value={b.building_id}>
                  {b.name || b.building_id}（{b.role === "existing" ? "现状" : "拟建"}）
                </option>
              ))}
            </select>
            <div className="grid grid-cols-2 gap-1.5">
              <label className="space-y-1">
                <span className={hint}>裙房层数</span>
                <input
                  type="number"
                  min={0}
                  max={20}
                  aria-label="裙房层数"
                  data-testid="modeling-edit-podium"
                  className={input}
                  value={editPodiumFloors}
                  onChange={(e) => setEditPodiumFloors(e.currentTarget.value)}
                  placeholder="例如 2"
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>塔楼层数</span>
                <input
                  type="number"
                  min={0}
                  max={120}
                  aria-label="塔楼层数"
                  data-testid="modeling-edit-tower"
                  className={input}
                  value={editTowerFloors}
                  onChange={(e) => setEditTowerFloors(e.currentTarget.value)}
                  placeholder="例如 8"
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>屋顶形式</span>
                <select
                  aria-label="屋顶形式"
                  data-testid="modeling-edit-roof"
                  className={input}
                  value={editRoofType}
                  onChange={(e) => setEditRoofType(e.currentTarget.value as RoofType | "")}
                >
                  <option value="">保持不变</option>
                  {ROOF_TYPE_OPTIONS.map(([val, lbl]) => (
                    <option key={val} value={val}>{lbl}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className={hint}>立面材质</span>
                <select
                  aria-label="建筑材质"
                  data-testid="modeling-edit-material"
                  className={input}
                  value={editMaterialId}
                  onChange={(e) => setEditMaterialId(e.currentTarget.value)}
                >
                  <option value="">保持不变</option>
                  {MATERIAL_OPTIONS.map(([val, lbl]) => (
                    <option key={val} value={val}>{lbl}</option>
                  ))}
                </select>
              </label>
            </div>
            <label className="space-y-1">
              <span className={hint}>地块退界距离 (m，可选)</span>
              <input
                type="number"
                min={0}
                max={100}
                step={0.5}
                aria-label="退界距离"
                data-testid="modeling-edit-setback"
                className={input}
                value={editSetbackM}
                onChange={(e) => setEditSetbackM(e.currentTarget.value)}
                placeholder="例如 6.0"
              />
            </label>
            <button
              type="button"
              data-testid="modeling-apply-edit"
              className={button + " w-full"}
              disabled={!scene}
              onClick={handleApplySemanticEdit}
            >
              应用语义修改
            </button>
          </section>

          <section className={card}>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold">
                <Sun size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
                <span>真 3D 日照 / SVF / 视廊光追</span>
              </div>
              {raytraceSummary && <StatusPill tone={raytraceSummary.overallTone} label={raytraceSummary.overallLabel} />}
            </div>
            <Options<StandardSolarDay>
              label="标准日"
              value={raytraceDay}
              items={[["dahan", "大寒日"], ["dongzhi", "冬至日"]]}
              change={setRaytraceDay}
            />
            <div className={row}>
              <button
                type="button"
                data-testid="modeling-run-raytrace"
                className={primary + " flex-1"}
                disabled={!scene}
                onClick={handleRunRaytrace}
              >
                运行真 3D 日照与视廊光追
              </button>
              {activeOverlayFc && (
                <button type="button" className={button} onClick={handleLocateOverlay} aria-label="定位叠加图层">
                  <Crosshair size={14} aria-hidden="true" />
                  定位
                </button>
              )}
            </div>

            {raytraceSummary && (
              <div data-testid="modeling-raytrace-result" className="space-y-1.5 pt-1">
                <dl className="grid grid-cols-2 gap-1.5">
                  <div className={statTile}>
                    <dt className={hint}>最低 3D 日照时数</dt>
                    <dd className="text-xs font-semibold tabular-nums">{raytraceSummary.sunlightMinText}</dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>平均 3D 日照时数</dt>
                    <dd className="text-xs font-semibold tabular-nums">{raytraceSummary.sunlightAvgText}</dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>天空开敞度 SVF 均值</dt>
                    <dd className="text-xs font-semibold tabular-nums">{raytraceSummary.svfMeanText}</dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>日照达标统计</dt>
                    <dd className="text-xs font-semibold tabular-nums">{raytraceSummary.sunlightCountsText}</dd>
                  </div>
                </dl>
                <div className={insetCard + " flex items-center justify-between gap-2"}>
                  <span className="text-[11px]">三维视廊检测：{raytraceSummary.corridorText}</span>
                  <StatusPill tone={raytraceSummary.corridorTone} label={raytraceSummary.svfRangeText} />
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {/* ── Subtab 2: CAD Bidirectional DXF ── */}
      {subTab === "cad" && (
        <div role="tabpanel" aria-label="CAD 双向读写 (DXF)" className="flex flex-col gap-2.5">
          <section className={card}>
            <div className="flex items-center gap-1.5 font-semibold">
              <Upload size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              <span>导入并校核 CAD 图纸 (DXF)</span>
            </div>
            <p className={hint}>自动识别图层、图元统计、$INSUNITS 单位、多段线闭合性与地块面积；二进制 DWG 将提示转换。</p>
            <input
              type="file"
              accept=".dxf,.dwg"
              aria-label="上传 CAD 图纸文件"
              data-testid="modeling-cad-file"
              className="block w-full text-[11px] file:mr-2 file:rounded-[7px] file:border file:border-[var(--sep-hairline,rgba(0,0,0,0.08))] file:bg-[var(--surface-secondary,#efeff4)] file:px-2.5 file:py-1 file:text-[11px] file:font-medium"
              onChange={(e) => void handleCadFileChange(e)}
            />
            <textarea
              aria-label="粘贴 DXF 文本"
              data-testid="modeling-cad-text"
              rows={4}
              className={input + " font-mono text-[10.5px]"}
              placeholder="也可直接粘贴 ASCII DXF 文本内容进行快速校核…"
              value={cadText}
              onChange={(e) => {
                setCadText(e.currentTarget.value);
                setCadBase64(null);
              }}
            />
            <button
              type="button"
              data-testid="modeling-cad-audit"
              className={primary}
              onClick={handleCadAudit}
            >
              校核导入 DXF
            </button>

            {cadSummary && (
              <div data-testid="modeling-cad-audit-result" className={insetCard + " space-y-2"}>
                <div className="flex items-center justify-between gap-2">
                  <b className="truncate text-[11.5px]">{cadAudit?.filename}</b>
                  <StatusPill tone={cadSummary.tone} label={cadSummary.badgeText} />
                </div>
                <dl className="grid grid-cols-2 gap-1.5 text-[11px]">
                  <div><span className={hint}>单位：</span>{cadSummary.insunitsText}</div>
                  <div><span className={hint}>图层数：</span>{cadSummary.layerCount}</div>
                  <div><span className={hint}>闭合多段线：</span>{cadSummary.closedCountText}</div>
                  <div><span className={hint}>未闭合：</span>{cadSummary.openCountText}</div>
                  <div className="col-span-2"><span className={hint}>图元统计：</span>{cadSummary.entityBreakdownText}</div>
                  <div className="col-span-2"><span className={hint}>地块面积：</span>{cadSummary.areaText}</div>
                </dl>
                {cadSummary.warnings.length > 0 && (
                  <ul className="list-disc space-y-0.5 pl-4 text-[10.5px] text-[var(--status-warn,#b25000)]">
                    {cadSummary.warnings.map((w, i) => <li key={i}>{w}</li>)}
                  </ul>
                )}
                {cadSummary.guidance && (
                  <p className="text-[10.5px] text-[var(--label-secondary,#6e6e73)]">{cadSummary.guidance}</p>
                )}
              </div>
            )}
          </section>

          <section className={card}>
            <div className="flex items-center gap-1.5 font-semibold">
              <Download size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              <span>导出国标 CAD 图纸包 (.zip)</span>
            </div>
            <select
              aria-label="CAD 导出模式"
              data-testid="modeling-cad-mode"
              className={input}
              value={cadExportMode}
              onChange={(e) => setCadExportMode(e.currentTarget.value as CadExportMode)}
            >
              {CAD_EXPORT_MODE_OPTIONS.map(([val, lbl]) => (
                <option key={val} value={val}>{lbl}</option>
              ))}
            </select>
            <div className="flex flex-wrap gap-3 text-[11px]">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="size-3.5 accent-[var(--accent,#0071e3)]" checked={cadTitleblock} onChange={(e) => setCadTitleblock(e.currentTarget.checked)} />
                含图框指标表
              </label>
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="size-3.5 accent-[var(--accent,#0071e3)]" checked={cadHatch} onChange={(e) => setCadHatch(e.currentTarget.checked)} />
                含 Hatch 填充
              </label>
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="size-3.5 accent-[var(--accent,#0071e3)]" checked={cadDims} onChange={(e) => setCadDims(e.currentTarget.checked)} />
                含标注尺寸
              </label>
            </div>
            <button
              type="button"
              data-testid="modeling-cad-export"
              className={primary}
              onClick={() => void handleCadExport()}
            >
              <Download size={14} aria-hidden="true" />
              导出国标 CAD 图纸包 (.zip)
            </button>
          </section>
        </div>
      )}

      {/* ── Subtab 3: SketchUp Deep Integration ── */}
      {subTab === "sketchup" && (
        <div role="tabpanel" aria-label="SketchUp 深度联动" className="flex flex-col gap-2.5">
          <section className={card}>
            <div className="font-semibold">SketchUp 离线建模包与实时插件</div>
            <p className={hint}>内置分层 Collada 1.4.1（.dae）、分组 OBJ/MTL 与原生 Ruby 建模脚本（.rb），零插件即可直接导入建模。</p>
            <select
              aria-label="SketchUp 标准日阴影"
              data-testid="modeling-su-day"
              className={input}
              value={suDay}
              onChange={(e) => setSuDay(e.currentTarget.value as StandardSolarDay)}
            >
              {STANDARD_DAY_OPTIONS.map(([val, lbl]) => (
                <option key={val} value={val}>{lbl}</option>
              ))}
            </select>
            <button
              type="button"
              data-testid="modeling-su-export"
              className={primary}
              onClick={() => void handleSketchupExport()}
            >
              <Download size={14} aria-hidden="true" />
              导出 SketchUp 建模包 (.dae+.rb)
            </button>
            <button
              type="button"
              data-testid="modeling-su-rbz"
              className={button + " w-full"}
              onClick={() => void handleSketchupRbz()}
            >
              <FileCode2 size={14} aria-hidden="true" />
              下载 SketchUp 实时桥接插件 (.rbz)
            </button>
          </section>

          <section data-testid="modeling-su-bridge-card" className={card}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold">本机实时桥接 ({suBadge.endpointText})</span>
              <StatusPill tone={suBadge.tone} label={suBadge.label} />
            </div>
            <p className={hint}>{suBadge.detailText}</p>
            <input
              type="password"
              aria-label="SketchUp 桥接令牌"
              data-testid="modeling-su-token"
              className={input}
              placeholder="可选：输入 X-UD-Bridge-Token"
              value={suToken}
              onChange={(e) => setSuToken(e.currentTarget.value)}
            />
            <div className={row}>
              <button type="button" data-testid="modeling-su-probe" className={button + " flex-1"} onClick={() => void handleProbeBridges()}>
                <RefreshCw size={13} aria-hidden="true" />
                探测桥接
              </button>
              <button type="button" data-testid="modeling-su-sync" className={button + " flex-1"} onClick={() => void handleSyncBridge("sketchup", suToken, suDay)}>
                <Send size={13} aria-hidden="true" />
                实时同步至 SketchUp
              </button>
            </div>
            <button type="button" data-testid="modeling-su-capture" className={button + " w-full"} onClick={() => void handleCaptureBridge("sketchup", suToken)}>
              <Camera size={13} aria-hidden="true" />
              抓取视口预览
            </button>
            {isSafeImageDataUrl(suCapture?.vision_data_url) && (
              <img
                src={suCapture.vision_data_url}
                alt="SketchUp 视口预览"
                className="w-full rounded-lg border border-[var(--sep-hairline,rgba(0,0,0,0.08))] object-cover"
              />
            )}
          </section>
        </div>
      )}

      {/* ── Subtab 4: Blender Modeling & Bridge ── */}
      {subTab === "blender" && (
        <div role="tabpanel" aria-label="Blender 建模与桥接" className="flex flex-col gap-2.5">
          <section className={card}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold">Blender 建模包与脚本插件</span>
              <span data-testid="modeling-blender-headless-badge" className="apple-badge-neutral">
                {blenderBadge.headlessText ? (bridgeStatus?.bridges?.blender?.headless_blender?.installed ? "本机已就绪" : "离线包模式") : "未检测"}
              </span>
            </div>
            <p className={hint}>{blenderBadge.headlessText || "导出含 glTF 2.0（.glb）与参数化 bpy 构建脚本（.py）的完整建模包。"}</p>
            <select
              aria-label="Blender 标准日太阳光"
              data-testid="modeling-blender-day"
              className={input}
              value={blenderDay}
              onChange={(e) => setBlenderDay(e.currentTarget.value as StandardSolarDay)}
            >
              {STANDARD_DAY_OPTIONS.map(([val, lbl]) => (
                <option key={val} value={val}>{lbl}</option>
              ))}
            </select>
            <button
              type="button"
              data-testid="modeling-blender-export"
              className={primary}
              onClick={() => void handleBlenderExport()}
            >
              <Download size={14} aria-hidden="true" />
              导出 Blender 建模包 (.glb+bpy)
            </button>
            <button
              type="button"
              data-testid="modeling-blender-addon"
              className={button + " w-full"}
              onClick={() => void handleBlenderAddon()}
            >
              <FileCode2 size={14} aria-hidden="true" />
              下载 Blender 实时插件 (.py)
            </button>
          </section>

          <section data-testid="modeling-blender-bridge-card" className={card}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold">本机实时桥接 ({blenderBadge.endpointText})</span>
              <StatusPill tone={blenderBadge.tone} label={blenderBadge.label} />
            </div>
            <p className={hint}>{blenderBadge.detailText}</p>
            <input
              type="password"
              aria-label="Blender 桥接令牌"
              data-testid="modeling-blender-token"
              className={input}
              placeholder="可选：输入 X-UD-Bridge-Token"
              value={blenderToken}
              onChange={(e) => setBlenderToken(e.currentTarget.value)}
            />
            <div className={row}>
              <button type="button" data-testid="modeling-blender-probe" className={button + " flex-1"} onClick={() => void handleProbeBridges()}>
                <RefreshCw size={13} aria-hidden="true" />
                探测桥接
              </button>
              <button type="button" data-testid="modeling-blender-sync" className={button + " flex-1"} onClick={() => void handleSyncBridge("blender", blenderToken, blenderDay)}>
                <Send size={13} aria-hidden="true" />
                实时同步至 Blender
              </button>
            </div>
            <button type="button" data-testid="modeling-blender-capture" className={button + " w-full"} onClick={() => void handleCaptureBridge("blender", blenderToken)}>
              <Camera size={13} aria-hidden="true" />
              抓取视口预览
            </button>
            {isSafeImageDataUrl(blenderCapture?.vision_data_url) && (
              <img
                src={blenderCapture.vision_data_url}
                alt="Blender 视口预览"
                className="w-full rounded-lg border border-[var(--sep-hairline,rgba(0,0,0,0.08))] object-cover"
              />
            )}
          </section>
        </div>
      )}

      {(subTab === "scene" || subTab === "cad") && (
        <section className={card} data-testid="modeling-design-locks-panel">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 font-semibold">
              <GitCompare size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              <span>CAD/SU 改回 Diff → 人工设计意图锁</span>
            </div>
            <span className="apple-badge-neutral inline-flex items-center gap-1 tabular-nums">
              <Lock size={11} aria-hidden="true" />
              生效 {activeLocks.length} 项
            </span>
          </div>
          <p className={hint}>
            比对 AI 基准方案与人工在 CAD / SketchUp / 语义面板改回的建筑体块，仅允许人工点击确认或解除设计意图锁。
          </p>

          <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <summary className="cursor-pointer text-[11px] font-medium">
              可选：粘贴改图后建筑 JSON / GeoJSON 覆盖（留空则自动读取当前场景/DXF）
            </summary>
            <textarea
              rows={3}
              aria-label="改图后建筑 JSON 覆盖"
              className={input + " mt-1.5 font-mono text-[10.5px]"}
              placeholder='[{"building_id":"B1","height_m":24,"geometry":{"type":"Polygon","coordinates":[...]}}]'
              value={editedOverrideJson}
              onChange={(e) => setEditedOverrideJson(e.currentTarget.value)}
            />
          </details>

          <div className={row}>
            <button
              type="button"
              data-testid="modeling-compute-diff"
              className={button + " flex-1"}
              disabled={!!busy}
              onClick={handleComputeDiff}
            >
              <GitCompare size={13} aria-hidden="true" />
              计算改图 Diff 并提取候选锁
            </button>
            <button
              type="button"
              aria-label="刷新已确认设计意图锁"
              className={button}
              disabled={!!busy}
              onClick={() => void loadDesignLocks()}
            >
              <RefreshCw size={12} aria-hidden="true" />
            </button>
          </div>

          {diffResult && (
            <div className={insetCard + " space-y-2"} data-testid="modeling-diff-summary">
              <div className="flex flex-wrap items-center justify-between gap-1">
                <span className="text-[11px] font-semibold">
                  几何 Diff 检出（{formatCognitionCount(Array.isArray(diffResult.changes) ? diffResult.changes.length : null)} 处变更）
                </span>
                {diffResult.analysis_crs && (
                  <span className="apple-badge-neutral">{diffResult.analysis_crs}</span>
                )}
              </div>

              {diffResult.changes?.length > 0 ? (
                <div className="flex flex-wrap gap-1">
                  {diffResult.changes.map((ch, idx) => {
                    const badge = formatDiffKindBadge(ch.diff_kind);
                    return (
                      <span
                        key={`${ch.target_ref}-${ch.diff_kind}-${idx}`}
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${LOCK_TONE_CLASS[badge.tone]}`}
                      >
                        {badge.label} · {ch.target_ref}
                      </span>
                    );
                  })}
                </div>
              ) : (
                <p className={hint}>当前基准与改图之间未检测到超阈值几何变化。</p>
              )}

              {diffResult.proposed_locks?.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold">
                    候选设计意图锁（勾选后由人工确认生效）
                  </div>
                  <ul className="space-y-1">
                    {diffResult.proposed_locks.map((lk) => {
                      const checked = selectedProposedLockIds.includes(lk.lock_id);
                      const diffBadge = lk.diff_kind ? formatDiffKindBadge(lk.diff_kind) : null;
                      return (
                        <li
                          key={lk.lock_id}
                          className="flex items-start gap-2 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-1.5"
                        >
                          <input
                            type="checkbox"
                            aria-label={`选择候选锁 ${lk.lock_id}`}
                            className="mt-0.5 size-3.5 shrink-0 accent-[var(--accent,#0071e3)]"
                            checked={checked}
                            onChange={() => toggleProposedLock(lk.lock_id)}
                          />
                          <div className="min-w-0 flex-1 text-[11px]">
                            <div className="flex flex-wrap items-center gap-1">
                              <span className="font-semibold">{formatLockKindLabel(lk.lock_kind)}</span>
                              <span className="font-mono text-[10px] text-[var(--label-secondary,#6e6e73)]">
                                {lk.target_ref}
                              </span>
                              {diffBadge && (
                                <span
                                  className={`inline-flex rounded-full px-1.5 py-0.5 text-[9.5px] font-semibold ${LOCK_TONE_CLASS[diffBadge.tone]}`}
                                >
                                  {diffBadge.label}
                                </span>
                              )}
                            </div>
                            {lk.note && <p className={hint}>{lk.note}</p>}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                  <button
                    type="button"
                    data-testid="modeling-confirm-locks"
                    className={primary}
                    disabled={!!busy || selectedProposedLockIds.length === 0}
                    onClick={handleConfirmLocks}
                  >
                    <Check size={13} aria-hidden="true" />
                    确认人工设计意图锁（{selectedProposedLockIds.length}）
                  </button>
                </div>
              )}
            </div>
          )}

          {/* Confirmed Human Design Locks List */}
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold">已确认生效的人工设计意图锁</div>
            {activeLocks.length === 0 ? (
              <p className={hint} data-testid="modeling-active-locks-list">
                当前工程尚无已确认的人工设计意图锁。计算 Diff 并确认后，AI 将严格冻结对应建筑与开敞禁建区。
              </p>
            ) : (
              <ul className="space-y-1" data-testid="modeling-active-locks-list">
                {activeLocks.map((lk) => (
                  <li
                    key={lk.lock_id}
                    className="flex items-center justify-between gap-2 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1 text-[11px]">
                        <span className="font-semibold text-[#6d28d9]">
                          {formatLockKindLabel(lk.lock_kind)}
                        </span>
                        <span className="font-mono text-[10px]">{lk.target_ref}</span>
                      </div>
                      {lk.note && <p className="truncate text-[10.5px] text-[var(--label-secondary,#6e6e73)]">{lk.note}</p>}
                    </div>
                    <button
                      type="button"
                      data-testid={`modeling-delete-lock-${lk.lock_id}`}
                      aria-label={`解除设计意图锁 ${lk.lock_id}`}
                      className={button + " !min-h-7 !px-2 text-[var(--status-err,#d70015)]"}
                      disabled={!!busy}
                      onClick={() => void handleDeleteLock(lk.lock_id)}
                    >
                      <Trash2 size={12} aria-hidden="true" />
                      解除
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <button
            type="button"
            data-testid="modeling-rebalance-locks"
            className={primary}
            disabled={!!busy}
            onClick={() => void handleRebalanceLocks()}
          >
            <Sliders size={13} aria-hidden="true" />
            锁定设计意图并自动配平其余地块
          </button>

          {rebalanceResult && (() => {
            const lockedCount = Array.isArray(rebalanceResult.locked_buildings)
              ? rebalanceResult.locked_buildings.length
              : null;
            const infillCount = Array.isArray(rebalanceResult.infill_buildings)
              ? rebalanceResult.infill_buildings.length
              : null;
            const compliance = formatLockComplianceSummary(rebalanceResult.lock_compliance_audit);
            return (
              <div className={insetCard + " space-y-1.5"} data-testid="modeling-rebalance-result">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="text-[11px] font-semibold">锁后其余地块配平结果</span>
                  <span
                    data-testid="modeling-rebalance-compliance-badge"
                    className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10px] font-semibold ${LOCK_TONE_CLASS[compliance.tone]}`}
                  >
                    {compliance.badgeLabel}
                  </span>
                </div>
                <dl className="grid grid-cols-3 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <dt className={hint}>冻结 / 配平</dt>
                    <dd className="text-xs font-semibold">
                      {formatCognitionCount(lockedCount)} / {formatCognitionCount(infillCount)} 栋
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>配平后 FAR</dt>
                    <dd className="text-xs font-semibold text-[var(--accent,#0071e3)]">
                      {formatCognitionNumber(rebalanceResult.metrics?.achieved_far, "", 2)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>总计容 GFA</dt>
                    <dd className="text-xs font-semibold">
                      {formatCognitionNumber(rebalanceResult.metrics?.total_gfa_m2, " ㎡", 0)}
                    </dd>
                  </div>
                </dl>
                <p className={hint + " tabular-nums"} data-testid="modeling-rebalance-compliance-detail">
                  锁合规审计：{compliance.detailText}
                </p>
                {rebalanceResult.warnings && rebalanceResult.warnings.length > 0 && (
                  <ul className="list-disc space-y-0.5 pl-4 text-[10.5px] text-[var(--status-warn,#b25000)]">
                    {rebalanceResult.warnings.map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })()}
        </section>
      )}

      <div className={section}>
        <p className={hint}>提示：所有三维导出现场仅写入本机导出包或经回环确认同步，绝不改动原始现状库 workspace.duckdb。</p>
      </div>
    </div>
  );
}
