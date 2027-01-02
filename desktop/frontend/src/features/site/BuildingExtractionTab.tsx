import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Building2,
  CheckCircle2,
  Cpu,
  FolderOpen,
  Globe2,
  HardDrive,
  Image as ImageIcon,
  RefreshCw,
  Search,
  Sparkles,
  Sun,
  Upload,
} from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import {
  apiGet,
  apiPost,
  apiUpload,
  openInExplorer,
  pickLocalDirectory,
  pickLocalFile,
} from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type {
  BuildingExtractStatusPayload,
  BuildingExtractTargetMode,
  City62CatalogEntry,
  City62CatalogPayload,
  RsImageryInspectPayload,
} from "../../types/api";

const ENGINE_TABS = [
  { id: "gba", label: "GBA 2025 直取" },
  { id: "city62", label: "62 城本地库" },
  { id: "imagery", label: "遥感图提取" },
] as const;

const GBA_BUFFER_OPTIONS = [0, 500, 1000, 2000] as const;
const CITY62_BUFFER_OPTIONS = [0, 500, 800, 1500] as const;

export interface AfterBuildingImportInfo {
  projectVersion?: number;
  imported?: boolean;
  targetMode?: string;
}

interface BuildingExtractionTabProps {
  downloadRoot: string;
  onAfterImport: (opts?: AfterBuildingImportInfo) => Promise<void> | void;
}

function parseStrictNumber(raw: string): number | null {
  const s = raw.trim();
  if (!s) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

function parseFloorHeight(raw: string): number {
  const n = parseStrictNumber(raw);
  if (n === null) return 3.2;
  return Math.max(2.4, Math.min(5.0, n));
}

function expandBboxSpanDeg(
  bbox: [number, number, number, number] | null | undefined,
  bufferM: number
): { spanLon: number; spanLat: number; exceedsLimit: boolean } {
  if (!bbox) return { spanLon: 0, spanLat: 0, exceedsLimit: false };
  const [minLon, minLat, maxLon, maxLat] = bbox;
  const midLat = Math.max(-85, Math.min(85, 0.5 * (minLat + maxLat)));
  const dlat = bufferM / 111132.95;
  const dlon = bufferM / (111319.49 * Math.max(0.05, Math.cos((midLat * Math.PI) / 180)));
  const spanLon = maxLon - minLon + 2 * dlon;
  const spanLat = maxLat - minLat + 2 * dlat;
  return { spanLon, spanLat, exceedsLimit: spanLon > 0.25 || spanLat > 0.25 };
}

export function BuildingExtractionTab({
  downloadRoot,
  onAfterImport,
}: BuildingExtractionTabProps) {
  const activeProjectId = useStudioStore((s) => s.activeProjectId);

  const [engineTab, setEngineTab] = useState<"gba" | "city62" | "imagery">("gba");
  const [statusInfo, setStatusInfo] = useState<BuildingExtractStatusPayload | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(false);

  // Shared job polling state (tracks owning project + kind to prevent cross-project bleed)
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [jobProgress, setJobProgress] = useState(0);
  const [jobMessage, setJobMessage] = useState("");
  const [lastResult, setLastResult] = useState<Record<string, any> | null>(null);
  const [statusMsg, setStatusMsg] = useState("");
  const [infoMsg, setInfoMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const jobMetaRef = useRef<{ projectId: string; kind: "gba" | "city62" | "imagery" }>({
    projectId: activeProjectId,
    kind: "gba",
  });
  const activeProjectRef = useRef(activeProjectId);
  activeProjectRef.current = activeProjectId;
  const onAfterImportRef = useRef(onAfterImport);
  onAfterImportRef.current = onAfterImport;
  const statusReqSeqRef = useRef(0);
  const city62ReqSeqRef = useRef(0);

  // A1: GlobalBuildingAtlas 2025 state
  const [gbaBufferM, setGbaBufferM] = useState<number>(500);
  const [gbaFloorHeightStr, setGbaFloorHeightStr] = useState("3.2");
  const [gbaTargetMode, setGbaTargetMode] = useState<BuildingExtractTargetMode>("osm_context_enrich");
  const [gbaCenterWindowKm, setGbaCenterWindowKm] = useState<boolean>(false);

  // A2: Local 62-City archive state
  const [city62Dir, setCity62Dir] = useState("");
  const [city62Cities, setCity62Cities] = useState<City62CatalogEntry[]>([]);
  const [city62SourceExists, setCity62SourceExists] = useState(false);
  const [city62RarTool, setCity62RarTool] = useState<string | null>(null);
  const [city62Notice, setCity62Notice] = useState("");
  const [city62Query, setCity62Query] = useState("");
  const [selectedCities, setSelectedCities] = useState<string[]>([]);
  const [city62ClipToProject, setCity62ClipToProject] = useState(true);
  const [city62BufferM, setCity62BufferM] = useState<number>(800);
  const [city62FloorHeightStr, setCity62FloorHeightStr] = useState("3.2");
  const [city62ForceReconvert, setCity62ForceReconvert] = useState(false);
  const [city62TargetMode, setCity62TargetMode] = useState<BuildingExtractTargetMode>("osm_context_enrich");
  const [loadingCity62, setLoadingCity62] = useState(false);

  // C: Single-image RS / Drone orthophoto extraction state
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [imageryPath, setImageryPath] = useState("");
  const [imageryInfo, setImageryInfo] = useState<RsImageryInspectPayload | null>(null);
  const [inspectingImg, setInspectingImg] = useState(false);
  const [bboxMinLon, setBboxMinLon] = useState("");
  const [bboxMinLat, setBboxMinLat] = useState("");
  const [bboxMaxLon, setBboxMaxLon] = useState("");
  const [bboxMaxLat, setBboxMaxLat] = useState("");
  const [rsMethod, setRsMethod] = useState<"auto" | "mbi" | "segformer">("auto");
  const [captureDatetime, setCaptureDatetime] = useState("2025-06-15T10:30");
  const [useManualSun, setUseManualSun] = useState(false);
  const [sunAltDeg, setSunAltDeg] = useState("45");
  const [sunAzDeg, setSunAzDeg] = useState("155");
  const [rsFloorHeightStr, setRsFloorHeightStr] = useState("3.2");
  const [fuseGbaPrior, setFuseGbaPrior] = useState(true);
  const [rsTargetMode, setRsTargetMode] = useState<BuildingExtractTargetMode>("project_buildings");

  const loadStatus = useCallback(async (resetBbox = false) => {
    const seq = ++statusReqSeqRef.current;
    setLoadingStatus(true);
    try {
      const res = await apiGet<BuildingExtractStatusPayload>("/api/v1/building-extract/status");
      if (seq !== statusReqSeqRef.current || !res) return;
      setStatusInfo(res);
      setCity62Dir((prev) => prev || res.default_city62_dir || "");
      if (resetBbox) {
        if (res.project_bbox) {
          setBboxMinLon(String(res.project_bbox[0]));
          setBboxMinLat(String(res.project_bbox[1]));
          setBboxMaxLon(String(res.project_bbox[2]));
          setBboxMaxLat(String(res.project_bbox[3]));
        } else {
          setBboxMinLon("");
          setBboxMinLat("");
          setBboxMaxLon("");
          setBboxMaxLat("");
        }
      }
    } catch (err: any) {
      if (seq === statusReqSeqRef.current) {
        setErrorMsg(err?.message || "读取 3D 建筑提取模块状态失败。");
      }
    } finally {
      if (seq === statusReqSeqRef.current) {
        setLoadingStatus(false);
      }
    }
  }, []);

  const loadCity62Catalog = useCallback(
    async (overrideDir?: string, resetSelection = false) => {
      const seq = ++city62ReqSeqRef.current;
      setLoadingCity62(true);
      try {
        const effectiveDir = overrideDir !== undefined ? overrideDir : city62Dir;
        const res = await apiGet<City62CatalogPayload>("/api/v1/building-extract/city62/catalog", {
          source_dir: effectiveDir || undefined,
          download_root: downloadRoot || undefined,
        });
        if (seq !== city62ReqSeqRef.current || !res) return;
        setCity62Dir(String(res.source_dir || ""));
        setCity62SourceExists(Boolean(res.source_exists));
        setCity62RarTool(res.rar_extractor || null);
        setCity62Notice(String(res.license_notice || ""));
        const list: City62CatalogEntry[] = Array.isArray(res.cities) ? res.cities : [];
        setCity62Cities(list);
        setSelectedCities((prev) => {
          const validSet = new Set(list.map((c) => c.city));
          const rec = list.find((c) => c.recommended);
          if (resetSelection) {
            return rec ? [rec.city] : [];
          }
          const kept = prev.filter((c) => validSet.has(c));
          if (kept.length > 0) return kept;
          return rec ? [rec.city] : [];
        });
      } catch (err: any) {
        if (seq === city62ReqSeqRef.current) {
          setErrorMsg(err?.message || "扫描本地 62 城建筑库失败。");
        }
      } finally {
        if (seq === city62ReqSeqRef.current) {
          setLoadingCity62(false);
        }
      }
    },
    [city62Dir, downloadRoot]
  );

  // Full project-scoped reset on activeProjectId change (prevents cross-project stale bbox/city/imagery)
  useEffect(() => {
    setImageryPath("");
    setImageryInfo(null);
    setStatusMsg("");
    setInfoMsg("");
    setErrorMsg("");
    setLastResult(null);
    setGbaCenterWindowKm(false);
    void loadStatus(true);
    void loadCity62Catalog(undefined, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeProjectId]);

  // Reload 62-city cache metadata whenever user changes downloadRoot in parent panel
  useEffect(() => {
    if (downloadRoot) {
      void loadCity62Catalog(undefined, false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [downloadRoot]);

  const loadStatusRef = useRef(loadStatus);
  loadStatusRef.current = loadStatus;
  const loadCity62Ref = useRef(loadCity62Catalog);
  loadCity62Ref.current = loadCity62Catalog;

  // Poll background job — ONLY depends on activeJobId (refs avoid timer teardown on store updates)
  useEffect(() => {
    if (!activeJobId) return;
    let alive = true;
    let inFlight = false;
    let consecutiveErrors = 0;

    const timer = window.setInterval(async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const res = await apiGet<any>(`/api/v1/system/jobs/${encodeURIComponent(activeJobId)}`);
        if (!alive || !res) return;
        consecutiveErrors = 0;
        const job = res.job || res;
        setJobProgress(Number(job.progress || 0));
        setJobMessage(String(job.message || ""));

        if (job.status === "succeeded") {
          setActiveJobId(null);
          const meta = jobMetaRef.current;
          const sameProject = meta.projectId === activeProjectRef.current;
          const resultObj = job.result || {};
          if (sameProject) {
            setStatusMsg(String(job.message || "提取完成"));
            setInfoMsg("");
            setErrorMsg("");
            setLastResult(resultObj);
            const imported = resultObj.imported !== false && resultObj.target_mode !== undefined
              ? Boolean(resultObj.imported)
              : false;
            const ver = resultObj.project_version;
            await onAfterImportRef.current({
              projectVersion: ver !== undefined ? Number(ver) : undefined,
              imported,
              targetMode: resultObj.target_mode,
            });
            if (imported) {
              await loadStatusRef.current(false);
            }
          }
          if (meta.kind === "city62") {
            await loadCity62Ref.current(undefined, false);
          }
        } else if (job.status === "cancelled") {
          setActiveJobId(null);
          setInfoMsg(String(job.message || "任务已取消"));
          setErrorMsg("");
          if (jobMetaRef.current.kind === "city62") {
            await loadCity62Ref.current(undefined, false);
          }
        } else if (job.status === "failed") {
          setActiveJobId(null);
          setInfoMsg("");
          setErrorMsg(String(job.error || job.message || "后台提取任务失败"));
          if (jobMetaRef.current.kind === "city62") {
            await loadCity62Ref.current(undefined, false);
          }
        }
      } catch (err: any) {
        if (!alive) return;
        consecutiveErrors += 1;
        const msg = String(err?.message || "");
        if (msg.includes("404") || msg.includes("401") || consecutiveErrors >= 5) {
          setActiveJobId(null);
          setErrorMsg("后台任务状态查询中断（后端可能已重启），请确认后重试。");
        }
      } finally {
        inFlight = false;
      }
    }, 850);

    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [activeJobId]);

  const handleCancelJob = async () => {
    if (!activeJobId) return;
    try {
      const res = await apiPost<any>(`/api/v1/system/jobs/${encodeURIComponent(activeJobId)}/cancel`);
      if (res && res.cancelled === false) {
        setJobMessage("任务已进入最终写入阶段，正在完成提交…");
      } else {
        setJobMessage("正在中止任务…");
      }
    } catch {
      // Ignore cancel race
    }
  };

  // Engine A1: GBA 2025 span preflight & center 5km window helper
  const gbaSpanInfo = useMemo(
    () => expandBboxSpanDeg(statusInfo?.project_bbox, gbaBufferM),
    [statusInfo?.project_bbox, gbaBufferM]
  );

  const handleRunGbaExtract = async () => {
    setErrorMsg("");
    setStatusMsg("");
    setInfoMsg("");
    setLastResult(null);

    let customBbox: [number, number, number, number] | undefined;
    let effectiveBufferM = gbaBufferM;
    if (gbaSpanInfo.exceedsLimit) {
      if (!gbaCenterWindowKm || !statusInfo?.project_bbox) {
        setErrorMsg("当前项目红线跨度超过 0.25°（约 25 km），请勾选下方「按项目中心 5 km 窗口提取」或缩小缓冲半径。");
        return;
      }
      const [x0, y0, x1, y1] = statusInfo.project_bbox;
      const cx = 0.5 * (x0 + x1);
      const cy = 0.5 * (y0 + y1);
      const dlat = 2500.0 / 111132.95;
      const dlon = 2500.0 / (111319.49 * Math.max(0.05, Math.cos((cy * Math.PI) / 180)));
      customBbox = [cx - dlon, cy - dlat, cx + dlon, cy + dlat];
      effectiveBufferM = 0;
    }

    try {
      const res = await apiPost<any>("/api/v1/building-extract/gba/extract", {
        bbox: customBbox,
        buffer_m: effectiveBufferM,
        floor_height_m: parseFloorHeight(gbaFloorHeightStr),
        target_mode: gbaTargetMode,
        download_root: downloadRoot || undefined,
      });
      if (res?.job_id) {
        jobMetaRef.current = { projectId: activeProjectId, kind: "gba" };
        setActiveJobId(res.job_id);
        setJobProgress(4);
        setJobMessage("正在连接 GlobalBuildingAtlas (2025, ESSD) 拉取建筑与高度…");
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "启动 GlobalBuildingAtlas 2025 提取任务失败。");
    }
  };

  // Engine A2: 62-City
  const filteredCity62 = useMemo(() => {
    const q = city62Query.trim().toLowerCase();
    if (!q) return city62Cities;
    return city62Cities.filter(
      (c) =>
        c.city.toLowerCase().includes(q) ||
        c.source_name.toLowerCase().includes(q)
    );
  }, [city62Cities, city62Query]);

  const toggleCitySelection = (city: string) => {
    setSelectedCities((prev) =>
      prev.includes(city) ? prev.filter((c) => c !== city) : [...prev, city]
    );
  };

  const handlePickCity62Dir = async () => {
    if (typeof window !== "undefined" && window.udDesktop?.pickDirectory) {
      const chosen = await pickLocalDirectory("选择本地 62 城建筑白模文件夹");
      if (chosen) {
        setCity62Dir(chosen);
        await loadCity62Catalog(chosen, false);
      }
    } else {
      setInfoMsg("浏览器开发模式下，请直接在下方输入框粘贴本地文件夹绝对路径后点击「扫描」。");
    }
  };

  const handleImportCity62 = async () => {
    if (selectedCities.length === 0) return;
    if (city62ClipToProject && !statusInfo?.project_bbox) {
      setErrorMsg("当前项目尚未导入红线或底图，无法按项目范围裁切；请先导入红线，或取消勾选「按当前项目红线自动裁切」。");
      return;
    }
    setErrorMsg("");
    setStatusMsg("");
    setInfoMsg("");
    setLastResult(null);
    try {
      const res = await apiPost<any>("/api/v1/building-extract/city62/import", {
        cities: selectedCities,
        source_dir: city62Dir || undefined,
        download_root: downloadRoot || undefined,
        clip_to_project: city62ClipToProject,
        buffer_m: city62BufferM,
        floor_height_m: parseFloorHeight(city62FloorHeightStr),
        target_mode: city62TargetMode,
      });
      if (res?.job_id) {
        jobMetaRef.current = { projectId: activeProjectId, kind: "city62" };
        setActiveJobId(res.job_id);
        setJobProgress(4);
        setJobMessage(`正在按需加载并裁切 ${selectedCities.join("、")} 建筑模型…`);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "启动 62 城建筑导入任务失败。");
    }
  };

  const handlePreconvertCity62 = async () => {
    if (selectedCities.length === 0) return;
    setErrorMsg("");
    setStatusMsg("");
    setInfoMsg("");
    setLastResult(null);
    try {
      const res = await apiPost<any>("/api/v1/building-extract/city62/convert", {
        cities: selectedCities,
        source_dir: city62Dir || undefined,
        download_root: downloadRoot || undefined,
        floor_height_m: parseFloorHeight(city62FloorHeightStr),
        force: city62ForceReconvert,
      });
      if (res?.job_id) {
        jobMetaRef.current = { projectId: activeProjectId, kind: "city62" };
        setActiveJobId(res.job_id);
        setJobProgress(4);
        setJobMessage(`正在将 ${selectedCities.length} 个城市转换为高速 GeoParquet 缓存…`);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "启动 62 城预转换缓存任务失败。");
    }
  };

  // Engine C: RS Imagery Inspect & Extract
  const applyInspectInfo = (info: RsImageryInspectPayload) => {
    setImageryInfo(info);
    if (info.bbox && info.bbox.length === 4) {
      setBboxMinLon(String(info.bbox[0]));
      setBboxMinLat(String(info.bbox[1]));
      setBboxMaxLon(String(info.bbox[2]));
      setBboxMaxLat(String(info.bbox[3]));
    } else if (!info.georeferenced) {
      // Never retain stale coordinates from a previous image or project
      setBboxMinLon("");
      setBboxMinLat("");
      setBboxMaxLon("");
      setBboxMaxLat("");
    }
  };

  const handleInspectPath = async (pathStr: string) => {
    if (!pathStr) return;
    setInspectingImg(true);
    setErrorMsg("");
    setInfoMsg("");
    try {
      const info = await apiPost<RsImageryInspectPayload>("/api/v1/building-extract/imagery/inspect", {
        image_path: pathStr,
      });
      if (info) {
        setImageryPath(pathStr);
        applyInspectInfo(info);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "解析遥感影像地理信息失败。");
    } finally {
      setInspectingImg(false);
    }
  };

  const handlePickImagery = async () => {
    // Electron desktop mode: strictly use native file picker (cancel must NOT open a second browser dialog!)
    if (typeof window !== "undefined" && window.udDesktop?.pickFile) {
      const picked = await pickLocalFile({
        title: "选择遥感卫星图或无人机正射影像 (GeoTIFF / PNG / JPG)",
        filters: [{ name: "遥感与航拍影像", extensions: ["tif", "tiff", "png", "jpg", "jpeg", "bmp", "webp"] }],
      });
      if (picked && picked.length > 0) {
        await handleInspectPath(picked[0]);
      }
      return;
    }
    // Pure browser dev-mode fallback
    fileInputRef.current?.click();
  };

  const handleBrowserUploadImagery = async (file: File | null) => {
    if (!file) return;
    setInspectingImg(true);
    setErrorMsg("");
    setInfoMsg("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const uploadPath = downloadRoot
        ? `/api/v1/building-extract/imagery/upload?download_root=${encodeURIComponent(downloadRoot)}`
        : "/api/v1/building-extract/imagery/upload";
      const res = await apiUpload<any>(uploadPath, fd);
      if (res?.saved_path && res?.inspect) {
        setImageryPath(String(res.saved_path));
        applyInspectInfo(res.inspect);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "上传遥感影像失败。");
    } finally {
      setInspectingImg(false);
    }
  };

  const parsedManualBbox = useMemo(() => {
    const rawList = [bboxMinLon, bboxMinLat, bboxMaxLon, bboxMaxLat];
    const anyFilled = rawList.some((v) => v.trim() !== "");
    if (!anyFilled) return { state: "empty" as const, bbox: undefined };
    const nums = rawList.map(parseStrictNumber);
    if (nums.some((n) => n === null)) {
      return { state: "invalid" as const, error: "四至经纬度必须全部填写有效数值（不可留空或含非数字）。" };
    }
    const [x0, y0, x1, y1] = nums as [number, number, number, number];
    if (x0 < -180 || x1 > 180 || y0 < -90 || y1 > 90) {
      return { state: "invalid" as const, error: "经纬度超出 WGS-84 范围（经度 -180~180，纬度 -90~90）。" };
    }
    if (x0 >= x1 || y0 >= y1) {
      return { state: "invalid" as const, error: "四至范围无效：西经须小于东经，南纬须小于北纬。" };
    }
    return { state: "valid" as const, bbox: [x0, y0, x1, y1] as [number, number, number, number] };
  }, [bboxMinLon, bboxMinLat, bboxMaxLon, bboxMaxLat]);

  const handleRunImageryExtract = async () => {
    if (!imageryPath) {
      setErrorMsg("请先选择一张 GeoTIFF 卫星图或航拍正射影像。");
      return;
    }

    let submitBbox: [number, number, number, number] | undefined;
    if (!imageryInfo?.georeferenced) {
      if (parsedManualBbox.state === "invalid") {
        setErrorMsg(parsedManualBbox.error);
        return;
      }
      if (parsedManualBbox.state === "empty") {
        setErrorMsg("该影像未含 GeoTIFF 坐标头，请先填写四至经纬度 (WGS-84) 或为项目导入红线。");
        return;
      }
      submitBbox = parsedManualBbox.bbox;
    }

    let sunAltVal: number | null = null;
    let sunAzVal: number | null = null;
    if (useManualSun) {
      sunAltVal = parseStrictNumber(sunAltDeg);
      sunAzVal = parseStrictNumber(sunAzDeg);
      if (sunAltVal === null || sunAzVal === null || sunAltVal < 8 || sunAltVal > 82 || sunAzVal < 0 || sunAzVal > 360) {
        setErrorMsg("手动太阳角参数无效：高度角需在 8°–82° 之间，方位角需在 0°–360° 之间。");
        return;
      }
    }

    setErrorMsg("");
    setStatusMsg("");
    setInfoMsg("");
    setLastResult(null);
    try {
      const res = await apiPost<any>("/api/v1/building-extract/imagery/extract", {
        image_path: imageryPath,
        bbox: submitBbox,
        method: rsMethod,
        capture_datetime: captureDatetime.length === 16 ? `${captureDatetime}:00` : captureDatetime,
        sun_altitude_deg: sunAltVal,
        sun_azimuth_deg: sunAzVal,
        floor_height_m: parseFloorHeight(rsFloorHeightStr),
        fuse_gba_prior: fuseGbaPrior,
        use_rust: true,
        target_mode: rsTargetMode,
        download_root: downloadRoot || undefined,
      });
      if (res?.job_id) {
        jobMetaRef.current = { projectId: activeProjectId, kind: "imagery" };
        setActiveJobId(res.job_id);
        setJobProgress(4);
        setJobMessage("正在启动遥感影像建筑提取与阴影层高反演…");
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "启动遥感建筑提取任务失败。");
    }
  };

  const rustActive = Boolean(statusInfo?.rust_kernel?.rust_available);
  const partialFailedCities: Array<{ city: string; error: string }> = Array.isArray(lastResult?.failed)
    ? lastResult.failed
    : [];
  const imageryReadyToRun = Boolean(
    imageryPath && (imageryInfo?.georeferenced || parsedManualBbox.state === "valid")
  );

  return (
    <div className="space-y-2.5">
      {/* Hardware & Engine Banner */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-1.5 text-[10.5px]">
        <div className="flex items-center gap-1.5">
          <Cpu size={12} className={rustActive ? "text-emerald-600" : "text-amber-600"} />
          <span className={rustActive ? "font-medium text-emerald-700" : "text-amber-700"}>
            {rustActive
              ? `Rust 原生加速内核 v${((statusInfo?.rust_kernel?.version || 100) / 100).toFixed(1)} 已就绪`
              : "Python 兼容内核运行中"}
          </span>
          {statusInfo?.torch_device && (
            <span className="rounded bg-black/5 px-1.5 py-0.5 text-[9.5px] uppercase text-[var(--label-secondary)]">
              Torch {statusInfo.torch_device}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => {
            void loadStatus(false);
            void loadCity62Catalog(undefined, false);
          }}
          disabled={loadingStatus}
          className="inline-flex items-center gap-1 text-[10.5px] text-[var(--label-secondary)] hover:text-[var(--label-primary)]"
        >
          <RefreshCw size={10} className={loadingStatus ? "animate-spin" : ""} />
          <span>检测</span>
        </button>
      </div>

      <SegmentedControl
        label="建筑提取引擎"
        options={ENGINE_TABS}
        value={engineTab}
        onChange={(v) => setEngineTab(v as "gba" | "city62" | "imagery")}
      />

      {/* Shared Active Job Progress */}
      {activeJobId && (
        <div className="space-y-1.5 rounded-[10px] border border-[var(--accent)]/30 bg-[var(--accent-tint)] px-3 py-2 text-[11.5px]">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate font-medium text-[var(--label-primary)]">
              {jobMessage || "后台提取中…"}
            </span>
            <span className="shrink-0 font-semibold text-[var(--accent)] ud-tabular">
              {jobProgress}%
            </span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/10">
            <div
              className="h-full rounded-full bg-[var(--accent)] transition-all"
              style={{ width: `${Math.max(4, Math.min(100, jobProgress))}%` }}
            />
          </div>
          <div className="flex justify-end">
            <button
              type="button"
              onClick={handleCancelJob}
              className="text-[11px] font-medium text-[var(--status-err)] hover:underline"
            >
              取消任务
            </button>
          </div>
        </div>
      )}

      {statusMsg && (
        <div className="space-y-1.5 rounded-[10px] bg-[var(--status-ok-tint)] px-2.5 py-2 text-[11.5px] text-[var(--status-ok)]">
          <div className="flex items-start gap-2">
            <CheckCircle2 size={13} className="mt-0.5 shrink-0" />
            <span className="min-w-0 break-words">{statusMsg}</span>
          </div>
          {lastResult?.summary && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-emerald-200/70 pt-1.5 text-[10.5px] text-emerald-800">
              <span>
                共 {Number(lastResult.summary.building_count || 0).toLocaleString()} 栋
                {lastResult.summary.mean_height_m != null
                  ? ` · 源/反演均高 ${lastResult.summary.mean_height_m} m`
                  : " · 无有效源高"}
                {lastResult.summary.mean_floor != null
                  ? `（${Number(lastResult.summary.derived_floor_count || 0) > 0 && Number(lastResult.summary.valid_floor_count || 0) === 0 ? "推算" : ""}均值 ${lastResult.summary.mean_floor} 层）`
                  : ""}
                {Number(lastResult.summary.estimated_height_count || 0) > 0
                  ? ` · 默认估计/缺值 ${Number(lastResult.summary.estimated_height_count).toLocaleString()} 栋（不计入实测统计）`
                  : ""}
                {lastResult.summary.acceleration === "rust_cdylib" ? " · Rust 加速" : ""}
              </span>
              {lastResult.output_path && (
                <button
                  type="button"
                  onClick={() => void openInExplorer(String(lastResult.output_path))}
                  className="font-medium underline hover:opacity-80"
                >
                  打开导出目录
                </button>
              )}
            </div>
          )}
          {partialFailedCities.length > 0 && (
            <div className="space-y-0.5 border-t border-amber-300/70 pt-1.5 text-[10.5px] text-amber-800">
              <div className="font-medium">部分城市转换失败（{partialFailedCities.length}）：</div>
              {partialFailedCities.slice(0, 5).map((f) => (
                <div key={f.city} className="truncate">
                  · {f.city}：{f.error}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {infoMsg && (
        <div className="rounded-[10px] border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11.5px] text-amber-800 break-words">
          {infoMsg}
        </div>
      )}

      {errorMsg && (
        <div className="rounded-[10px] border border-red-200 bg-red-50 px-2.5 py-2 text-[11.5px] text-red-700 break-words">
          {errorMsg}
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════════════════
          Engine A1: GlobalBuildingAtlas (Zhu et al., 2025, ESSD)
         ═══════════════════════════════════════════════════════════════════ */}
      {engineTab === "gba" && (
        <div className="space-y-2.5">
          <div className="rounded-[10px] border border-sky-200 bg-sky-50/70 p-2.5 text-[11px] leading-relaxed text-sky-900">
            <div className="flex items-center gap-1.5 font-semibold">
              <Globe2 size={13} />
              <span>GlobalBuildingAtlas (Zhu et al., 2025, ESSD · CC BY-NC 4.0)</span>
            </div>
            <p className="mt-1 text-[10.5px] text-sky-800/90">
              慕尼黑工业大学 2025 顶刊开源 LoD1 3D 建筑库：覆盖全国 34 省至所有县城与乡镇，含独立建筑基底与 3 m 像元间距 LoD1 高度（原论文全球 RMSE 5.5 m、亚洲 5.9 m；缺高要素标记默认估计且不混入实测统计）。
              程序通过云端 HTTP Range 精准切片直取，每次仅需 2–6 MB 流量、无需 GPU。
            </p>
            {statusInfo?.project_bbox ? (
              <div className="mt-1.5 rounded bg-white/80 px-2 py-1 font-mono text-[10px] text-sky-800">
                当前项目范围：{statusInfo.project_bbox.map((v) => v.toFixed(4)).join(", ")}
              </div>
            ) : (
              <div className="mt-2">
                <ActionableBlockerCard
                  severity="warning"
                  compact
                  title="尚未划定研究红线"
                  message="当前项目尚未导入或绘制研究红线，请先画红线或导入文件后再一键提取 3D 建筑。"
                  actions={[
                    { kind: "open_redline_drawer", label: "绘制红线", primary: true },
                    { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
                  ]}
                />
              </div>
            )}
          </div>

          <div className="space-y-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-2.5">
            <div className="flex items-center justify-between gap-2 text-[11px]">
              <span className="font-medium text-[var(--label-secondary)]">红线外扩缓冲</span>
              <div className="flex gap-1">
                {GBA_BUFFER_OPTIONS.map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setGbaBufferM(m)}
                    className={`rounded-md px-2 py-0.5 text-[10.5px] ud-tabular transition ${
                      gbaBufferM === m
                        ? "bg-[var(--accent)] font-medium text-white"
                        : "bg-black/5 text-[var(--label-secondary)] hover:bg-black/10"
                    }`}
                  >
                    {m === 0 ? "仅红线" : `+${m}m`}
                  </button>
                ))}
              </div>
            </div>

            {gbaSpanInfo.exceedsLimit && (
              <div className="space-y-1.5 rounded-[8px] border border-amber-200 bg-amber-50 px-2.5 py-2 text-[10.5px] text-amber-800">
                <div className="flex items-start gap-1.5">
                  <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                  <span>
                    当前范围跨度约 {Math.max(gbaSpanInfo.spanLon, gbaSpanInfo.spanLat).toFixed(2)}°（超出单次在线提取 0.25° / 约 25 km 上限）。
                  </span>
                </div>
                <label className="flex items-center gap-1.5 font-medium">
                  <input
                    type="checkbox"
                    checked={gbaCenterWindowKm}
                    onChange={(e) => setGbaCenterWindowKm(e.target.checked)}
                  />
                  <span>自动改为提取项目中心 5 km × 5 km 核心窗口</span>
                </label>
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1 text-[11px]">
                <span className="text-[var(--label-secondary)]">标准层高换算 (m/层)</span>
                <input
                  type="number"
                  step="0.1"
                  min={2.4}
                  max={5.0}
                  value={gbaFloorHeightStr}
                  onChange={(e) => setGbaFloorHeightStr(e.target.value)}
                  className="apple-field h-8 w-full px-2 text-[12px] ud-tabular"
                />
              </label>
              <label className="space-y-1 text-[11px]">
                <span className="text-[var(--label-secondary)]">提取后用途</span>
                <select
                  aria-label="GBA 提取后用途"
                  value={gbaTargetMode}
                  onChange={(e) => setGbaTargetMode(e.target.value as BuildingExtractTargetMode)}
                  className="apple-field h-8 w-full px-2 text-[11.5px]"
                >
                  <option value="osm_context_enrich">升级 3D 周边真实高度（推荐）</option>
                  <option value="project_buildings">导入为当前项目建筑层</option>
                  <option value="export_only">仅导出 GeoJSON 文件</option>
                </select>
              </label>
            </div>

            <AppleButton
              variant="prominent"
              className="w-full"
              disabled={
                Boolean(activeJobId) ||
                !statusInfo?.project_bbox ||
                (gbaSpanInfo.exceedsLimit && !gbaCenterWindowKm)
              }
              onClick={() => void handleRunGbaExtract()}
            >
              <Sparkles size={13} />
              <span>一键提取当前场地 2025 真实 3D 建筑与层高</span>
            </AppleButton>
          </div>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════════════════
          Engine A2: Local 62-City Real-Floor Archive
         ═══════════════════════════════════════════════════════════════════ */}
      {engineTab === "city62" && (
        <div className="space-y-2.5">
          <div className="space-y-1.5 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-2 text-[11px]">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1 font-medium text-[var(--label-primary)]">
                <HardDrive size={12} className="shrink-0 text-[var(--accent)]" />
                <span>本地 62 城模型目录</span>
              </div>
              <div className="flex items-center gap-1">
                <AppleButton
                  variant="plain"
                  size="sm"
                  onClick={() => void loadCity62Catalog(city62Dir, false)}
                  disabled={loadingCity62}
                >
                  <span>扫描</span>
                </AppleButton>
                <AppleButton variant="plain" size="sm" onClick={() => void handlePickCity62Dir()}>
                  <FolderOpen size={11} />
                  <span>选目录</span>
                </AppleButton>
              </div>
            </div>

            <input
              type="text"
              value={city62Dir}
              onChange={(e) => setCity62Dir(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void loadCity62Catalog(city62Dir, false);
              }}
              placeholder="例如：E:\资料\全国62个城市模型，需要转换"
              className="apple-field h-7 w-full px-2 font-mono text-[10.5px]"
            />

            <div className={`text-[10px] ${city62SourceExists ? "text-[var(--label-tertiary)]" : "text-amber-700 font-medium"}`}>
              {city62SourceExists
                ? `已自动去重识别 ${city62Cities.length} 个城市 · RAR 解压引擎：${city62RarTool || "未检测到 7z（仅支持 zip/shp）"}`
                : "目录不存在或尚未定位：请点击「选目录」或输入本地文件夹路径后点击「扫描」（无需手动解压 .rar）"}
            </div>
          </div>

          {city62Notice && (
            <div className="rounded-[9px] bg-amber-50/90 px-2.5 py-1.5 text-[10.5px] leading-relaxed text-amber-800">
              {city62Notice}
            </div>
          )}

          {/* Search & City Checklist */}
          <div className="relative">
            <Search
              size={12}
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--label-tertiary)]"
            />
            <input
              type="text"
              value={city62Query}
              onChange={(e) => setCity62Query(e.target.value)}
              placeholder="搜索城市（如 长春 / 澳门 / 南京 / 天津）…"
              className="apple-field h-8 w-full pl-7 pr-2.5 text-[12px]"
            />
          </div>

          <div className="max-h-52 space-y-1 overflow-y-auto rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-1.5">
            {loadingCity62 ? (
              <div className="py-6 text-center text-[11px] text-[var(--label-tertiary)]">
                正在扫描本地城市模型库…
              </div>
            ) : filteredCity62.length === 0 ? (
              <div className="py-6 text-center text-[11px] text-[var(--label-tertiary)]">
                未找到匹配城市，请确认上方本地目录路径正确。
              </div>
            ) : (
              filteredCity62.map((c) => {
                const checked = selectedCities.includes(c.city);
                return (
                  <label
                    key={c.city}
                    className={`flex cursor-pointer items-center justify-between gap-2 rounded-[8px] px-2 py-1.5 text-[11.5px] transition ${
                      checked
                        ? "bg-[var(--accent-tint)] text-[var(--label-primary)]"
                        : "hover:bg-black/[0.03]"
                    }`}
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleCitySelection(c.city)}
                      />
                      <span className="truncate font-medium">{c.city}</span>
                      {c.recommended && (
                        <span className="shrink-0 rounded bg-emerald-100 px-1.5 py-0.5 text-[9.5px] font-semibold text-emerald-700">
                          当前项目匹配
                        </span>
                      )}
                      {c.cached && (
                        <span className="shrink-0 rounded bg-sky-100 px-1.5 py-0.5 text-[9.5px] text-sky-700 ud-tabular">
                          已缓存{c.feature_count ? ` ${(c.feature_count / 10000).toFixed(1)}万栋` : ""}
                        </span>
                      )}
                    </div>
                    <span className="shrink-0 text-[10px] text-[var(--label-tertiary)] ud-tabular">
                      {c.source_format.toUpperCase()} · {c.approx_mb} MB
                    </span>
                  </label>
                );
              })
            )}
          </div>

          <div className="space-y-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-2.5">
            <label className="flex items-center justify-between gap-2 text-[11px] text-[var(--label-secondary)]">
              <span className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={city62ClipToProject}
                  onChange={(e) => setCity62ClipToProject(e.target.checked)}
                />
                <span>按当前项目红线自动裁切（强烈推荐，避免全城几十万栋卡顿）</span>
              </span>
            </label>

            {city62ClipToProject && (
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="text-[var(--label-secondary)]">裁切外扩</span>
                <div className="flex gap-1">
                  {CITY62_BUFFER_OPTIONS.map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setCity62BufferM(m)}
                      className={`rounded-md px-2 py-0.5 text-[10.5px] ud-tabular ${
                        city62BufferM === m
                          ? "bg-[var(--accent)] font-medium text-white"
                          : "bg-black/5 text-[var(--label-secondary)]"
                      }`}
                    >
                      {m === 0 ? "仅红线" : `+${m}m`}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1 text-[11px]">
                <span className="text-[var(--label-secondary)]">层高换算 (m/层)</span>
                <input
                  type="number"
                  step="0.1"
                  min={2.4}
                  max={5.0}
                  value={city62FloorHeightStr}
                  onChange={(e) => setCity62FloorHeightStr(e.target.value)}
                  className="apple-field h-8 w-full px-2 text-[11.5px] ud-tabular"
                />
              </label>
              <label className="space-y-1 text-[11px]">
                <span className="text-[var(--label-secondary)]">导入目标</span>
                <select
                  aria-label="62城导入目标"
                  value={city62TargetMode}
                  onChange={(e) => setCity62TargetMode(e.target.value as BuildingExtractTargetMode)}
                  className="apple-field h-8 w-full px-2 text-[11.5px]"
                >
                  <option value="osm_context_enrich">升级 3D 周边真实楼层</option>
                  <option value="project_buildings">导入为项目建筑层</option>
                  <option value="export_only">仅裁切导出 GeoJSON</option>
                </select>
              </label>
            </div>

            <label className="flex items-center gap-1.5 text-[10.5px] text-[var(--label-tertiary)]">
              <input
                type="checkbox"
                checked={city62ForceReconvert}
                onChange={(e) => setCity62ForceReconvert(e.target.checked)}
              />
              <span>预转换时强制覆盖已有缓存（修改层高换算后勾选）</span>
            </label>

            <div className="grid grid-cols-2 gap-1.5">
              <AppleButton
                variant="prominent"
                disabled={Boolean(activeJobId) || selectedCities.length === 0}
                onClick={() => void handleImportCity62()}
              >
                <Building2 size={12} />
                <span>提取并导入 ({selectedCities.length})</span>
              </AppleButton>
              <AppleButton
                variant="secondary"
                disabled={Boolean(activeJobId) || selectedCities.length === 0}
                onClick={() => void handlePreconvertCity62()}
              >
                <span>预转换高速缓存</span>
              </AppleButton>
            </div>
          </div>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════════════════
          Engine C: Single-Image Remote-Sensing / Drone AI + Shadow Height
         ═══════════════════════════════════════════════════════════════════ */}
      {engineTab === "imagery" && (
        <div className="space-y-2.5">
          <input
            ref={fileInputRef}
            type="file"
            accept=".tif,.tiff,.png,.jpg,.jpeg,.bmp,.webp"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0] || null;
              e.target.value = "";
              void handleBrowserUploadImagery(f);
            }}
          />

          <div className="space-y-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--label-primary)]">
                <ImageIcon size={13} className="text-[var(--accent)]" />
                <span>上传卫星图 / 无人机正射影像</span>
              </div>
              <AppleButton
                variant="secondary"
                size="sm"
                loading={inspectingImg}
                onClick={() => void handlePickImagery()}
              >
                <Upload size={11} />
                <span>选择影像</span>
              </AppleButton>
            </div>

            {imageryInfo ? (
              <div className="rounded-[8px] border border-sky-200 bg-sky-50/70 px-2.5 py-2 text-[10.5px] text-sky-900">
                <div className="flex items-center justify-between gap-2 font-medium">
                  <span className="truncate">{imageryInfo.file_name}</span>
                  <span className="shrink-0 rounded bg-white px-1.5 py-0.5 text-[9.5px] font-mono">
                    {imageryInfo.width}×{imageryInfo.height} · {imageryInfo.crs}
                  </span>
                </div>
                <div className="mt-1 text-sky-800/90">
                  {imageryInfo.georeferenced
                    ? `已锁定 GeoTIFF 内嵌精确坐标 · 分辨率约 ${imageryInfo.gsd_m_per_px ?? "-"} m/px`
                    : imageryInfo.used_project_fallback_bbox
                      ? `普通图片未含坐标头，已自动沿用当前项目范围（约 ${imageryInfo.gsd_m_per_px ?? "-"} m/px，可下方微调）`
                      : "未含地理坐标信息，请在下方填写影像四至经纬度 (WGS-84) 后再提取"}
                </div>
              </div>
            ) : (
              <div className="rounded-[8px] border border-dashed border-[var(--sep-hairline)] py-3 text-center text-[11px] text-[var(--label-tertiary)]">
                支持 GeoTIFF (.tif/.tiff 自动解析投影) 或普通 PNG/JPG 卫星截图
              </div>
            )}

            {/* WGS-84 BBox (read-only when locked by GeoTIFF header; editable for PNG/JPG) */}
            <div className="grid grid-cols-2 gap-1.5 text-[10.5px]">
              <input
                type="text"
                readOnly={Boolean(imageryInfo?.georeferenced)}
                value={bboxMinLon}
                onChange={(e) => setBboxMinLon(e.target.value)}
                placeholder="西经 minLon"
                className={`apple-field h-7 px-2 font-mono text-[11px] ${imageryInfo?.georeferenced ? "opacity-75" : ""}`}
              />
              <input
                type="text"
                readOnly={Boolean(imageryInfo?.georeferenced)}
                value={bboxMaxLon}
                onChange={(e) => setBboxMaxLon(e.target.value)}
                placeholder="东经 maxLon"
                className={`apple-field h-7 px-2 font-mono text-[11px] ${imageryInfo?.georeferenced ? "opacity-75" : ""}`}
              />
              <input
                type="text"
                readOnly={Boolean(imageryInfo?.georeferenced)}
                value={bboxMinLat}
                onChange={(e) => setBboxMinLat(e.target.value)}
                placeholder="南纬 minLat"
                className={`apple-field h-7 px-2 font-mono text-[11px] ${imageryInfo?.georeferenced ? "opacity-75" : ""}`}
              />
              <input
                type="text"
                readOnly={Boolean(imageryInfo?.georeferenced)}
                value={bboxMaxLat}
                onChange={(e) => setBboxMaxLat(e.target.value)}
                placeholder="北纬 maxLat"
                className={`apple-field h-7 px-2 font-mono text-[11px] ${imageryInfo?.georeferenced ? "opacity-75" : ""}`}
              />
            </div>

            {imageryPath && !imageryInfo?.georeferenced && parsedManualBbox.state === "invalid" && (
              <div className="text-[10.5px] text-red-600">{parsedManualBbox.error}</div>
            )}

            {/* Algorithm & Shadow Photogrammetry Settings */}
            <div className="grid grid-cols-2 gap-1.5 text-[11px]">
              <label className="space-y-1">
                <span className="text-[var(--label-secondary)]">基底分割算法</span>
                <select
                  aria-label="基底分割算法"
                  value={rsMethod}
                  onChange={(e) => setRsMethod(e.target.value as "auto" | "mbi" | "segformer")}
                  className="apple-field h-8 w-full px-2 text-[11px]"
                >
                  <option value="auto">自动：SegFormer-B0 → MBI</option>
                  <option value="mbi">离线极速 MBI (Rust 并行)</option>
                  <option value="segformer">仅 SegFormer-B0 AI</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[var(--label-secondary)]">层高换算 (m/层)</span>
                <input
                  type="number"
                  step="0.1"
                  min={2.4}
                  max={5.0}
                  value={rsFloorHeightStr}
                  onChange={(e) => setRsFloorHeightStr(e.target.value)}
                  className="apple-field h-8 w-full px-2 text-[11.5px] ud-tabular"
                />
              </label>
            </div>

            <div className="space-y-1.5 rounded-[8px] bg-black/[0.025] p-2 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1 font-medium text-[var(--label-secondary)]">
                  <Sun size={11} />
                  <span>阴影层高反演（H = L · tan α）</span>
                </span>
                <label className="flex items-center gap-1 text-[10.5px] text-[var(--label-secondary)]">
                  <input
                    type="checkbox"
                    checked={useManualSun}
                    onChange={(e) => setUseManualSun(e.target.checked)}
                  />
                  <span>手动太阳角</span>
                </label>
              </div>

              {!useManualSun ? (
                <input
                  type="datetime-local"
                  value={captureDatetime}
                  onChange={(e) => setCaptureDatetime(e.target.value)}
                  className="apple-field h-7 w-full px-2 text-[11px]"
                />
              ) : (
                <div className="grid grid-cols-2 gap-1.5">
                  <input
                    type="number"
                    step="0.5"
                    min={8}
                    max={82}
                    value={sunAltDeg}
                    onChange={(e) => setSunAltDeg(e.target.value)}
                    placeholder="太阳高度角 ° (8-82)"
                    className="apple-field h-7 px-2 text-[11px]"
                  />
                  <input
                    type="number"
                    step="1"
                    min={0}
                    max={360}
                    value={sunAzDeg}
                    onChange={(e) => setSunAzDeg(e.target.value)}
                    placeholder="太阳方位角 ° (0-360)"
                    className="apple-field h-7 px-2 text-[11px]"
                  />
                </div>
              )}

              <label className="flex items-center gap-1.5 text-[10.5px] text-[var(--label-secondary)]">
                <input
                  type="checkbox"
                  checked={fuseGbaPrior}
                  onChange={(e) => setFuseGbaPrior(e.target.checked)}
                />
                <span>叠加 GlobalBuildingAtlas 2025 先验校准被遮挡/无阴影建筑</span>
              </label>
            </div>

            <label className="block space-y-1 text-[11px]">
              <span className="text-[var(--label-secondary)]">提取结果去向</span>
              <select
                aria-label="遥感提取结果去向"
                value={rsTargetMode}
                onChange={(e) => setRsTargetMode(e.target.value as BuildingExtractTargetMode)}
                className="apple-field h-8 w-full px-2 text-[11.5px]"
              >
                <option value="project_buildings">导入为当前项目建筑层（直接驱动 3D 与容积率）</option>
                <option value="osm_context_enrich">作为 3D 周边语境建筑挂载</option>
                <option value="export_only">仅导出 GeoJSON 矢量文件</option>
              </select>
            </label>

            <AppleButton
              variant="prominent"
              className="w-full"
              disabled={Boolean(activeJobId) || !imageryReadyToRun}
              onClick={() => void handleRunImageryExtract()}
            >
              <Sparkles size={13} />
              <span>提取建筑基底与阴影层高{rustActive ? "（Rust 加速）" : ""}</span>
            </AppleButton>
          </div>
        </div>
      )}
    </div>
  );
}
