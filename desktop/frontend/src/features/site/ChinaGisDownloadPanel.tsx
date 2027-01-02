import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Download,
  ExternalLink,
  FolderOpen,
  HardDrive,
  Layers,
  MapPin,
  RefreshCw,
  Search,
  Sliders,
  Trash2,
  Upload,
} from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { TeachingElevation } from "../analysis/TeachingElevation";
import { BuildingExtractionTab } from "./BuildingExtractionTab";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  openInExplorer,
  pickLocalDirectory,
  pickLocalFile,
} from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { GisProvinceEntry, LocalGisDownloadItem } from "../../types/api";

const SUB_TABS = [
  { id: "osm", label: "34 省 OSM" },
  { id: "buildings", label: "3D 建筑/遥感" },
  { id: "admin", label: "行政区划" },
] as const;

const FUSABLE_LAYER_LABELS: Array<{ key: string; label: string }> = [
  { key: "buildings", label: "3D 建筑" },
  { key: "roads", label: "道路路网" },
  { key: "landuse", label: "用地斑块" },
  { key: "water", label: "水系湖泊" },
  { key: "rails", label: "轨道铁路" },
];

const REGION_PRESETS: Array<{ label: string; ids: string[] }> = [
  { label: "东北三省", ids: ["liaoning", "jilin", "heilongjiang"] },
  { label: "京津冀", ids: ["beijing", "tianjin", "hebei"] },
  { label: "长三角", ids: ["shanghai", "jiangsu", "zhejiang", "anhui"] },
  { label: "粤港澳", ids: ["guangdong", "hong-kong", "macau"] },
];

export function ChinaGisDownloadPanel() {
  const activeProjectId = useStudioStore((s) => s.activeProjectId);
  const osmContextMeta = useStudioStore((s) => s.osmContextMeta);
  const setOsmContextMeta = useStudioStore((s) => s.setOsmContextMeta);
  const setShowOsmContext = useStudioStore((s) => s.setShowOsmContext);
  const refreshOsmContextStatus = useStudioStore((s) => s.refreshOsmContextStatus);
  const bumpMvtRevision = useStudioStore((s) => s.bumpMvtRevision);
  const refreshFusedPlots = useStudioStore((s) => s.refreshFusedPlots);
  const refreshSystemHud = useStudioStore((s) => s.refreshSystemHud);

  const handleAfterBuildingImport = useCallback(
    async (opts?: { projectVersion?: number; imported?: boolean; targetMode?: string }) => {
      if (opts && opts.imported === false) {
        return;
      }
      if (opts?.targetMode === "osm_context_enrich") {
        setShowOsmContext(true);
      }
      if (opts?.projectVersion !== undefined) {
        bumpMvtRevision(opts.projectVersion);
      } else {
        bumpMvtRevision();
      }
      await Promise.all([
        refreshOsmContextStatus(),
        refreshFusedPlots(true),
        refreshSystemHud(),
      ]);
    },
    [bumpMvtRevision, refreshFusedPlots, refreshOsmContextStatus, refreshSystemHud, setShowOsmContext]
  );

  const [subTab, setSubTab] = useState<"osm" | "buildings" | "admin">("osm");
  const [loading, setLoading] = useState(false);
  const [downloadRoot, setDownloadRoot] = useState("");
  const [freeSpaceGb, setFreeSpaceGb] = useState<number | null>(null);
  const [provinces, setProvinces] = useState<GisProvinceEntry[]>([]);
  const [osmYear, setOsmYear] = useState("2026-12");
  const [downloads, setDownloads] = useState<LocalGisDownloadItem[]>([]);
  const [officialLinks, setOfficialLinks] = useState<Array<{ label: string; url: string }>>([]);
  const [adminPresets, setAdminPresets] = useState<Array<{ adcode: string; name: string; level: string }>>([]);
  const [adminNotice, setAdminNotice] = useState("");

  // OSM download state
  const [query, setQuery] = useState("");
  const [osmSource, setOsmSource] = useState<"auto" | "geofabrik" | "github" | "custom">("auto");
  const [customUrl, setCustomUrl] = useState("");
  const [selectedProvinceIds, setSelectedProvinceIds] = useState<string[]>([]);
  const [skipExistingBatch, setSkipExistingBatch] = useState(true);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [jobProgress, setJobProgress] = useState(0);
  const [jobMessage, setJobMessage] = useState("");
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  // 3D Context mount & transition-band state
  const [mountBufferM, setMountBufferM] = useState<number>(2000);
  const [mounting, setMounting] = useState(false);
  const [showTransitionTools, setShowTransitionTools] = useState(false);
  const [maskExpandM, setMaskExpandM] = useState<number>(0);
  const [shiftDxM, setShiftDxM] = useState<number>(0);
  const [shiftDyM, setShiftDyM] = useState<number>(0);
  const [layerStates, setLayerStates] = useState<Record<string, string>>({});

  // Admin boundary state (DataV 2021)
  const [selectedAdcode, setSelectedAdcode] = useState("100000");
  const [customAdcode, setCustomAdcode] = useState("");
  const [adminCrs, setAdminCrs] = useState<"wgs84" | "gcj02">("wgs84");
  const [adminFormat, setAdminFormat] = useState<"both" | "geojson" | "shp">("both");
  const [importAsBoundary, setImportAsBoundary] = useState(false);
  const [downloadingAdmin, setDownloadingAdmin] = useState(false);

  const loadCatalog = useCallback(async (overrideRoot?: string) => {
    setLoading(true);
    try {
      const rootParam = overrideRoot !== undefined ? overrideRoot : downloadRoot;
      const res = await apiGet<any>("/api/v1/gis-catalog/catalog", {
        download_root: rootParam || undefined,
      });
      if (res) {
        setDownloadRoot(String(res.download_root || ""));
        setFreeSpaceGb(typeof res.free_space_gb === "number" ? res.free_space_gb : null);
        setProvinces(Array.isArray(res.osm?.provinces) ? res.osm.provinces : []);
        setOsmYear(String(res.osm?.mirror_snapshot_month || "2026-12"));
        setDownloads(Array.isArray(res.downloads) ? res.downloads : []);
        setOfficialLinks(Array.isArray(res.admin_boundary?.official_links) ? res.admin_boundary.official_links : []);
        setAdminPresets(Array.isArray(res.admin_boundary?.presets) ? res.admin_boundary.presets : []);
        setAdminNotice(String(res.admin_boundary?.usage_notice || ""));
        if (res.project_context) {
          setOsmContextMeta(res.project_context.mounted ? res.project_context : null);
          if (res.project_context.mounted) {
            setMaskExpandM(Number(res.project_context.mask_expand_m || 0));
            setShiftDxM(Number(res.project_context.dx_m || 0));
            setShiftDyM(Number(res.project_context.dy_m || 0));
            setLayerStates(res.project_context.layer_states || {});
          }
        }
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "加载全国地理底图目录失败。");
    } finally {
      setLoading(false);
    }
  }, [downloadRoot, setOsmContextMeta]);

  useEffect(() => {
    void loadCatalog();
  }, [activeProjectId]);

  // Poll active background download/mount job with in-flight guard & partial-batch refresh on cancel/failure
  useEffect(() => {
    if (!activeJobId) return;
    let alive = true;
    let inFlight = false;
    const timer = window.setInterval(async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const res = await apiGet<any>(`/api/v1/system/jobs/${encodeURIComponent(activeJobId)}`);
        if (!alive || !res) return;
        const job = res.job || res;
        setJobProgress(Number(job.progress || 0));
        setJobMessage(String(job.message || ""));
        if (job.status === "succeeded") {
          setActiveJobId(null);
          setMounting(false);
          setStatusMsg(String(job.message || "任务完成"));
          setErrorMsg("");
          const ver = job.result?.project_version;
          if (ver !== undefined) {
            bumpMvtRevision(Number(ver));
          } else {
            bumpMvtRevision();
          }
          await Promise.all([loadCatalog(), refreshOsmContextStatus(), refreshFusedPlots()]);
        } else if (job.status === "failed" || job.status === "cancelled") {
          setActiveJobId(null);
          setMounting(false);
          setErrorMsg(String(job.error || job.message || "后台任务未完成"));
          // Refresh catalog so provinces finished prior to cancellation/failure appear immediately
          await loadCatalog();
        }
      } catch {
        // Retry next tick
      } finally {
        inFlight = false;
      }
    }, 900);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [activeJobId, bumpMvtRevision, loadCatalog, refreshOsmContextStatus, refreshFusedPlots]);

  const filteredProvinces = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return provinces;
    return provinces.filter(
      (p) =>
        p.name_zh.toLowerCase().includes(q) ||
        p.id.toLowerCase().includes(q) ||
        p.pinyin.toLowerCase().includes(q) ||
        p.adcode.includes(q)
    );
  }, [provinces, query]);

  const downloadedOsmItems = useMemo(
    () => downloads.filter((d) => d.kind === "osm_province" && d.extract_dir),
    [downloads]
  );

  const downloadedProvinceIdSet = useMemo(
    () => new Set(downloadedOsmItems.map((d) => String(d.province_id || "").toLowerCase())),
    [downloadedOsmItems]
  );

  const selectedProvinceSet = useMemo(() => new Set(selectedProvinceIds), [selectedProvinceIds]);

  const selectedStats = useMemo(() => {
    let totalMb = 0;
    let pendingMb = 0;
    let pendingCount = 0;
    for (const p of provinces) {
      if (!selectedProvinceSet.has(p.id)) continue;
      totalMb += Number(p.approx_mb || 0);
      if (!skipExistingBatch || !downloadedProvinceIdSet.has(p.id)) {
        pendingMb += Number(p.approx_mb || 0);
        pendingCount += 1;
      }
    }
    return {
      count: selectedProvinceIds.length,
      totalMb,
      pendingCount,
      pendingMb,
      neededGb: (pendingMb * 3.2) / 1024,
    };
  }, [provinces, selectedProvinceIds.length, selectedProvinceSet, skipExistingBatch, downloadedProvinceIdSet]);

  const toggleProvinceSelection = (pid: string) => {
    setSelectedProvinceIds((prev) =>
      prev.includes(pid) ? prev.filter((id) => id !== pid) : [...prev, pid]
    );
  };

  const selectAllNational = () => {
    setSelectedProvinceIds(provinces.map((p) => p.id));
  };

  const handleBatchDownload = async (scopeAll = false) => {
    const ids = scopeAll ? provinces.map((p) => p.id) : selectedProvinceIds;
    if (ids.length === 0) return;
    if (osmSource === "custom" && ids.length > 1) {
      setErrorMsg("自定义镜像 URL 仅支持单省下载；多省或全国批量下载请先切换为自动 / Geofabrik / GitHub 镜像源。");
      return;
    }
    if (osmSource === "custom" && !customUrl.trim().startsWith("http")) {
      setErrorMsg("请先填写有效的 http(s) 自定义镜像 URL。");
      return;
    }
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await apiPost<any>("/api/v1/gis-catalog/download/osm-batch", {
        province_ids: scopeAll ? undefined : ids,
        scope: scopeAll || ids.length >= 34 ? "all" : undefined,
        source: osmSource,
        custom_url: osmSource === "custom" ? customUrl.trim() : undefined,
        skip_existing: skipExistingBatch,
        download_root: downloadRoot || undefined,
      });
      if (res?.job_id) {
        setActiveJobId(String(res.job_id));
        setJobProgress(1);
        setJobMessage(
          ids.length >= 34
            ? "已启动全国 34 省批量下载（支持断点续传与中途取消）…"
            : `已启动 ${ids.length} 省批量下载任务…`
        );
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "启动批量下载失败");
    }
  };

  const handleChooseDownloadDir = async () => {
    const picked = await pickLocalDirectory("选择全国底图下载保存目录（建议选 D:/E: 大容量磁盘）");
    if (picked) {
      setDownloadRoot(picked);
      await loadCatalog(picked);
    }
  };

  const handleDownloadProvince = async (prov: GisProvinceEntry) => {
    if (osmSource === "custom" && !customUrl.trim().startsWith("http")) {
      setErrorMsg("请先填写有效的 http(s) 自定义镜像 URL。");
      return;
    }
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await apiPost<any>("/api/v1/gis-catalog/download/osm", {
        province_id: prov.id,
        source: osmSource,
        custom_url: osmSource === "custom" ? customUrl.trim() : undefined,
        download_root: downloadRoot || undefined,
      });
      if (res?.job_id) {
        setActiveJobId(String(res.job_id));
        setJobProgress(2);
        setJobMessage(`已启动 ${prov.name_zh} 下载任务…`);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "启动下载失败");
    }
  };

  const handleImportLocalZip = async () => {
    setErrorMsg("");
    const paths = await pickLocalFile({
      title: "选择本地 Geofabrik 省级 .shp.zip 压缩包",
      filters: [{ name: "OSM Shapefile ZIP", extensions: ["zip"] }],
    });
    if (!paths || paths.length === 0) return;
    try {
      const res = await apiPost<any>("/api/v1/gis-catalog/import-local-osm", {
        zip_path: paths[0],
        download_root: downloadRoot || undefined,
      });
      if (res?.job_id) {
        setActiveJobId(String(res.job_id));
        setJobProgress(10);
        setJobMessage("正在校验并解压本地 OSM 压缩包…");
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "导入本地压缩包失败");
    }
  };

  const handleCancelJob = async () => {
    if (!activeJobId) return;
    try {
      await apiPost(`/api/v1/system/jobs/${encodeURIComponent(activeJobId)}/cancel`, {});
    } catch {
      // ignore
    }
  };

  const handleMountContext = async (item: LocalGisDownloadItem) => {
    if (!item.extract_dir) return;
    setErrorMsg("");
    setStatusMsg("");
    setMounting(true);
    try {
      const res = await apiPost<any>("/api/v1/gis-catalog/context/mount", {
        osm_dir: item.extract_dir,
        buffer_m: mountBufferM,
        mask_expand_m: maskExpandM,
        dx_m: shiftDxM,
        dy_m: shiftDyM,
        layer_states: layerStates,
      });
      if (res?.job_id) {
        setActiveJobId(String(res.job_id));
        setJobProgress(15);
        setJobMessage(`正在裁切并物化 ${item.region} (${item.snapshot_date || item.data_year || "日期未知"}) 3D 周边底图…`);
      }
    } catch (err: any) {
      setMounting(false);
      setErrorMsg(err?.message || "挂载 3D 周边底图失败");
    }
  };

  const handleApplyTransitionSettings = async () => {
    setErrorMsg("");
    setMounting(true);
    try {
      const res = await apiPatch<any>("/api/v1/gis-catalog/context/settings", {
        mask_expand_m: maskExpandM,
        dx_m: shiftDxM,
        dy_m: shiftDyM,
        layer_states: layerStates,
      });
      if (res?.context) {
        setOsmContextMeta(res.context);
      }
      bumpMvtRevision(Number(res?.project_version || 0) || undefined);
      setStatusMsg("已刷新空间掩膜与过渡带融合参数，3D 地图已同步更新。");
    } catch (err: any) {
      setErrorMsg(err?.message || "更新过渡带设置失败");
    } finally {
      setMounting(false);
    }
  };

  const handleClearContext = async () => {
    setErrorMsg("");
    try {
      const res = await apiDelete<any>("/api/v1/gis-catalog/context");
      setOsmContextMeta(null);
      setMaskExpandM(0);
      setShiftDxM(0);
      setShiftDyM(0);
      setLayerStates({});
      setShowTransitionTools(false);
      bumpMvtRevision(Number(res?.project_version || 0) || undefined);
      setStatusMsg("已卸载当前项目的 OSM 周边语境底图（用户精测图层不受影响）。");
    } catch (err: any) {
      setErrorMsg(err?.message || "卸载失败");
    }
  };

  const handleDownloadAdmin = async () => {
    setErrorMsg("");
    setStatusMsg("");
    setDownloadingAdmin(true);
    const code = customAdcode.trim() || selectedAdcode;
    try {
      const res = await apiPost<any>("/api/v1/gis-catalog/download/boundary", {
        project_id: activeProjectId, adcode: code,
        include_children: true,
        crs_mode: adminCrs,
        export_format: adminFormat,
        set_as_project_boundary: importAsBoundary && adminCrs === "wgs84",
        download_root: downloadRoot || undefined,
      });
      if (activeProjectId !== useStudioStore.getState().activeProjectId) return;
      if (res?.imported_as_boundary && res.project_id === activeProjectId) {
        bumpMvtRevision(Number(res.project_version));
        await Promise.all([refreshFusedPlots(true), refreshSystemHud()]);
      }
      setStatusMsg(
        `已下载 ${res?.metadata?.region || code} 行政区划（2021 年版 · ${adminCrs.toUpperCase()}）${
          res?.imported_as_boundary ? "，并已设为当前项目红线" : ""
        }。`
      );
      await loadCatalog();
    } catch (err: any) {
      setErrorMsg(err?.message || "拉取行政区划失败");
    } finally {
      setDownloadingAdmin(false);
    }
  };

  return (
    <InspectorSection
      title="全国地理底图下载中心"
      action={
        <AppleButton
          variant="plain"
          size="sm"
          onClick={() => void loadCatalog()}
          disabled={loading}
          title="刷新本地台账与磁盘状态"
        >
          <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
          <span>刷新</span>
        </AppleButton>
      }
    >
      <div className="space-y-3">
        <TeachingElevation />
        {/* Storage location + free disk indicator */}
        <div className="flex items-center justify-between gap-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-1.5 text-[11px]">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1 text-[var(--label-secondary)]">
              <HardDrive size={11} className="shrink-0" />
              <span className="truncate" title={downloadRoot}>
                {downloadRoot || "默认用户数据目录"}
              </span>
            </div>
            {freeSpaceGb !== null && (
              <div className="text-[10px] text-[var(--label-tertiary)] ud-tabular">
                磁盘剩余 {freeSpaceGb.toFixed(1)} GB · © OpenStreetMap contributors (ODbL 1.0)
              </div>
            )}
          </div>
          <AppleButton variant="plain" size="sm" onClick={handleChooseDownloadDir}>
            <FolderOpen size={11} />
            <span>改目录</span>
          </AppleButton>
        </div>

        <SegmentedControl
          label="底图类型"
          options={SUB_TABS}
          value={subTab}
          onChange={(v) => setSubTab(v as "osm" | "buildings" | "admin")}
        />

        {/* Active background job progress */}
        {activeJobId && (
          <div className="space-y-1.5 rounded-[10px] border border-[var(--accent)]/30 bg-[var(--accent-tint)] px-3 py-2 text-[11.5px]">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-medium text-[var(--label-primary)]">{jobMessage || "后台处理中…"}</span>
              <span className="shrink-0 font-semibold text-[var(--accent)] ud-tabular">{jobProgress}%</span>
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
          <div className="flex items-start gap-2 rounded-[10px] bg-[var(--status-ok-tint)] px-2.5 py-2 text-[11.5px] text-[var(--status-ok)]">
            <CheckCircle2 size={13} className="mt-0.5 shrink-0" />
            <span className="min-w-0 break-words">{statusMsg}</span>
          </div>
        )}
        {errorMsg && (
          <div className="rounded-[10px] border border-red-200 bg-red-50 px-2.5 py-2 text-[11.5px] text-red-700 break-words">
            {errorMsg}
          </div>
        )}

        {/* Keep BuildingExtractionTab mounted across sub-tab switches so running jobs & map refreshes are never lost */}
        <div className={subTab === "buildings" ? "block" : "hidden"}>
          <BuildingExtractionTab
            downloadRoot={downloadRoot}
            onAfterImport={handleAfterBuildingImport}
          />
        </div>

        {subTab === "buildings" ? null : subTab === "osm" ? (
          <div className="space-y-2.5">
            {/* Active 3D Context Mount Card */}
            {osmContextMeta?.mounted && (
              <div className="space-y-2 rounded-[10px] border border-sky-200 bg-sky-50/70 p-2.5 text-[11.5px]">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-semibold text-sky-900">
                    <Layers size={13} className="text-sky-600" />
                    <span>
                      3D 周边底图：{osmContextMeta.region} ({osmContextMeta.snapshot_date || osmContextMeta.data_year})
                    </span>
                  </div>
                  <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-800 ud-tabular">
                    外扩 {Math.round(Number(osmContextMeta.buffer_m || 2000))}m
                  </span>
                </div>
                <p className="text-[10.5px] text-sky-800/80 leading-relaxed">
                  红线内严格优先用户精测数据（不污染基地容积率/密度指标），红线外由 OSM 补全周边城市肌理。
                </p>
                <div className="flex flex-wrap items-center gap-1.5">
                  <AppleButton
                    variant="plain"
                    size="sm"
                    onClick={() => setShowTransitionTools((v) => !v)}
                  >
                    <Sliders size={11} />
                    <span>{showTransitionTools ? "收起过渡带参数" : "过渡带与覆盖微调"}</span>
                  </AppleButton>
                  <AppleButton variant="plain" size="sm" onClick={handleClearContext}>
                    <Trash2 size={11} />
                    <span>卸载周边底图</span>
                  </AppleButton>
                </div>

                {showTransitionTools && (
                  <div className="space-y-2 border-t border-sky-200/70 pt-2 text-[11px]">
                    <div className="grid grid-cols-3 gap-1.5">
                      <label className="space-y-0.5">
                        <span className="text-[10px] text-[var(--label-secondary)]">掩膜外扩(m)</span>
                        <input
                          type="number"
                          min={0}
                          max={15}
                          step={1}
                          value={maskExpandM}
                          onChange={(e) => setMaskExpandM(Number(e.target.value) || 0)}
                          className="apple-field h-7 w-full px-2 text-[11px]"
                        />
                      </label>
                      <label className="space-y-0.5">
                        <span className="text-[10px] text-[var(--label-secondary)]">OSM 东移dx(m)</span>
                        <input
                          type="number"
                          min={-50}
                          max={50}
                          step={1}
                          value={shiftDxM}
                          onChange={(e) => setShiftDxM(Number(e.target.value) || 0)}
                          className="apple-field h-7 w-full px-2 text-[11px]"
                        />
                      </label>
                      <label className="space-y-0.5">
                        <span className="text-[10px] text-[var(--label-secondary)]">OSM 北移dy(m)</span>
                        <input
                          type="number"
                          min={-50}
                          max={50}
                          step={1}
                          value={shiftDyM}
                          onChange={(e) => setShiftDyM(Number(e.target.value) || 0)}
                          className="apple-field h-7 w-full px-2 text-[11px]"
                        />
                      </label>
                    </div>
                    <div className="space-y-1">
                      <span className="text-[10px] font-medium text-[var(--label-secondary)]">
                        红线内各图层覆盖语义（防空地被 OSM 误填）
                      </span>
                      <div className="grid grid-cols-2 gap-1">
                        {FUSABLE_LAYER_LABELS.map((item) => (
                          <div key={item.key} className="flex items-center justify-between gap-1 rounded bg-white/80 px-1.5 py-1">
                            <span className="text-[10.5px]">{item.label}</span>
                            <select
                              value={layerStates[item.key] || "auto"}
                              onChange={(e) =>
                                setLayerStates((prev) => ({ ...prev, [item.key]: e.target.value }))
                              }
                              className="rounded border border-black/10 bg-white px-1 py-0.5 text-[10px]"
                            >
                              <option value="auto">自动</option>
                              <option value="complete">用户完整</option>
                              <option value="confirmed_empty">确认无要素</option>
                              <option value="missing">OSM 补全</option>
                            </select>
                          </div>
                        ))}
                      </div>
                    </div>
                    <AppleButton
                      variant="tinted"
                      size="sm"
                      className="w-full"
                      loading={mounting}
                      onClick={handleApplyTransitionSettings}
                    >
                      应用融合参数并刷新 3D 地图
                    </AppleButton>
                  </div>
                )}
              </div>
            )}

            {/* Downloaded local provincial packs ready to open or mount */}
            {downloadedOsmItems.length > 0 && (
              <div className="space-y-1.5 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold text-[var(--label-secondary)]">
                    本机已下载省包 ({downloadedOsmItems.length})
                  </span>
                  <select
                    aria-label="3D 周边裁切缓冲半径"
                    value={mountBufferM}
                    onChange={(e) => setMountBufferM(Number(e.target.value) || 2000)}
                    className="rounded border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-1.5 py-0.5 text-[10.5px]"
                  >
                    <option value={1000}>3D 周边 1 km</option>
                    <option value={2000}>3D 周边 2 km</option>
                    <option value={5000}>3D 周边 5 km</option>
                  </select>
                </div>
                <ul className="divide-y divide-[var(--sep-hairline)] max-h-36 overflow-y-auto">
                  {downloadedOsmItems.map((item) => (
                    <li key={item.dataset_id} className="flex items-center justify-between gap-1.5 py-1.5 text-[11px]">
                      <div className="min-w-0">
                        <div className="truncate font-medium text-[var(--label-primary)]">
                          {item.region}
                          <span className="ml-1 rounded bg-emerald-50 px-1 py-0.5 text-[9.5px] font-semibold text-emerald-700 ud-tabular">
                            {item.snapshot_date || item.data_year || "日期未知"}
                          </span>
                        </div>
                        <div className="text-[10px] text-[var(--label-tertiary)]">
                          {item.crs} · {item.audit?.layer_count ?? 18} 图层 · {item.source}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <AppleButton
                          variant="plain"
                          size="sm"
                          onClick={() => item.extract_dir && void openInExplorer(item.extract_dir)}
                          title="在资源管理器中打开（供 ArcGIS / QGIS 使用）"
                        >
                          <FolderOpen size={11} />
                        </AppleButton>
                        <AppleButton
                          variant="tinted"
                          size="sm"
                          disabled={Boolean(activeJobId) || mounting}
                          onClick={() => void handleMountContext(item)}
                        >
                          挂载 3D
                        </AppleButton>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* Download source selector + offline local import */}
            <div className="grid grid-cols-1 gap-1.5">
              <div className="flex items-center gap-1.5">
                <select
                  aria-label="OSM 下载源"
                  value={osmSource}
                  onChange={(e) => setOsmSource(e.target.value as any)}
                  className="apple-field h-8 flex-1 px-2 text-[11.5px]"
                >
                  <option value="auto">自动：Geofabrik 实时最新 → GitHub {osmYear} 镜像</option>
                  <option value="geofabrik">Geofabrik 官方源（每日实时最新）</option>
                  <option value="github">GitHub 独立数据仓（{osmYear} 归档快照）</option>
                  <option value="custom">自定义镜像 URL</option>
                </select>
                <AppleButton
                  variant="plain"
                  size="sm"
                  onClick={handleImportLocalZip}
                  disabled={Boolean(activeJobId)}
                  title="导入机房/网盘已下载的 .shp.zip"
                >
                  <Upload size={12} />
                  <span>导入ZIP</span>
                </AppleButton>
              </div>
              {osmSource === "custom" && (
                <input
                  type="url"
                  value={customUrl}
                  onChange={(e) => setCustomUrl(e.target.value)}
                  placeholder="https://.../jilin-2026-12-free.shp.zip"
                  className="apple-field h-8 w-full px-2.5 text-[11.5px]"
                />
              )}
            </div>

            {/* Province filter, multi-select presets & 34-province list */}
            <div className="relative">
              <Search size={12} className="pointer-events-none absolute left-2.5 top-2.5 text-[var(--label-tertiary)]" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="检索全国 34 省（中文/拼音/代码，含港澳台）"
                className="apple-field h-8 w-full pl-7 pr-2.5 text-[12px]"
              />
            </div>

            {/* Quick single / multi / national selection toolbar */}
            <div className="flex flex-wrap items-center gap-1 text-[10.5px]">
              <button
                type="button"
                disabled={Boolean(activeJobId) || provinces.length === 0}
                onClick={selectAllNational}
                className="rounded-md border border-[var(--accent)]/35 bg-[var(--accent-tint)] px-2 py-0.5 font-medium text-[var(--accent)] hover:opacity-90 disabled:opacity-50"
              >
                全选全国 ({provinces.length || 34}省)
              </button>
              {REGION_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  disabled={Boolean(activeJobId)}
                  onClick={() => setSelectedProvinceIds(preset.ids)}
                  className="rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-1.5 py-0.5 text-[var(--label-secondary)] hover:bg-[var(--surface-paper)] disabled:opacity-50"
                >
                  {preset.label}
                </button>
              ))}
              {selectedProvinceIds.length > 0 && (
                <button
                  type="button"
                  disabled={Boolean(activeJobId)}
                  onClick={() => setSelectedProvinceIds([])}
                  className="ml-auto text-[10.5px] text-[var(--label-tertiary)] hover:text-[var(--label-primary)] hover:underline"
                >
                  清空({selectedProvinceIds.length})
                </button>
              )}
            </div>

            {selectedStats.count > 0 && (
              <div className="space-y-1.5 rounded-[10px] border border-[var(--accent)]/25 bg-[var(--accent-tint)]/60 p-2 text-[11px]">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="font-medium text-[var(--label-primary)] ud-tabular">
                    已选 {selectedStats.count} 省 · 压缩包约{" "}
                    {selectedStats.totalMb >= 1024
                      ? `${(selectedStats.totalMb / 1024).toFixed(2)} GB`
                      : `${selectedStats.totalMb.toFixed(0)} MB`}
                  </span>
                  <label className="flex items-center gap-1 text-[10.5px] text-[var(--label-secondary)]">
                    <input
                      type="checkbox"
                      checked={skipExistingBatch}
                      onChange={(e) => setSkipExistingBatch(e.target.checked)}
                    />
                    <span>跳过已下载</span>
                  </label>
                </div>
                {freeSpaceGb !== null && selectedStats.neededGb > freeSpaceGb && (
                  <div className="text-[10.5px] text-amber-700">
                    提示：本次待下载含解压约需 {selectedStats.neededGb.toFixed(1)} GB，当前磁盘仅剩 {freeSpaceGb.toFixed(1)} GB，建议先点上方“改目录”切到大容量盘。
                  </div>
                )}
                <AppleButton
                  variant="prominent"
                  size="sm"
                  className="w-full"
                  disabled={
                    Boolean(activeJobId) ||
                    (osmSource === "custom" && selectedStats.count > 1) ||
                    (skipExistingBatch && selectedStats.pendingCount === 0)
                  }
                  onClick={() => void handleBatchDownload(selectedStats.count >= 34)}
                >
                  <Download size={12} />
                  <span>
                    {skipExistingBatch && selectedStats.pendingCount === 0
                      ? `已选 ${selectedStats.count} 省均已在本机就绪`
                      : selectedStats.count >= 34
                      ? `一键下载全国 ${selectedStats.count} 省（待下 ${selectedStats.pendingCount} 省）`
                      : `批量下载已选 ${selectedStats.count} 省（待下 ${selectedStats.pendingCount} 省）`}
                  </span>
                </AppleButton>
              </div>
            )}

            <div className="max-h-56 overflow-y-auto rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] divide-y divide-[var(--sep-hairline)]">
              {filteredProvinces.map((prov) => {
                const isSelected = selectedProvinceSet.has(prov.id);
                const isDownloaded = downloadedProvinceIdSet.has(prov.id);
                return (
                  <div
                    key={prov.id}
                    className={`flex items-center justify-between gap-2 px-2.5 py-1.5 text-[11.5px] hover:bg-[var(--surface-canvas)] ${
                      isSelected ? "bg-[var(--accent-tint)]/35" : ""
                    }`}
                  >
                    <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={isSelected}
                        disabled={Boolean(activeJobId)}
                        onChange={() => toggleProvinceSelection(prov.id)}
                        className="shrink-0"
                      />
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 truncate font-medium text-[var(--label-primary)]">
                          <span>{prov.name_zh}</span>
                          <span className="rounded bg-slate-100 px-1 py-0.5 text-[9.5px] font-semibold text-slate-600 ud-tabular">
                            {prov.mirror_snapshot_month}
                          </span>
                          {isDownloaded && (
                            <span className="rounded bg-emerald-50 px-1 py-0.5 text-[9.5px] font-semibold text-emerald-700">
                              已下载
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] text-[var(--label-tertiary)] ud-tabular">
                          约 {prov.approx_mb.toFixed(1)} MB · WGS-84 · ADCODE {prov.adcode}
                        </div>
                      </div>
                    </label>
                    <AppleButton
                      variant="plain"
                      size="sm"
                      disabled={Boolean(activeJobId)}
                      onClick={() => void handleDownloadProvince(prov)}
                      title="仅下载此单个省份"
                    >
                      <Download size={12} />
                      <span>单省下载</span>
                    </AppleButton>
                  </div>
                );
              })}
              {filteredProvinces.length === 0 && (
                <div className="px-3 py-4 text-center text-[11.5px] text-[var(--label-tertiary)]">
                  未匹配到对应省份
                </div>
              )}
            </div>

            {/* ODbL 1.0 attribution & China surveying/mapping compliance boundary */}
            <div className="rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-2 text-[10.5px] leading-relaxed text-[var(--label-secondary)]">
              <div className="font-medium text-[var(--label-primary)]">
                数据许可与制图合规提示
              </div>
              <p className="mt-0.5 text-[var(--label-tertiary)]">
                分省 OSM（WGS-84）由 © OpenStreetMap contributors 按 ODbL 1.0 独立授权（不受主程序 CC BY-NC 限制），默认优先 Geofabrik 官方源，GitHub 归档仅作教学低频回退。仅用于课程分析与局部肌理建模；公开发表、论文出图或展板若涉及国界、省界、港澳台及南海诸岛，请改用审定标准底图：
              </p>
              <div className="mt-1 flex flex-wrap gap-2.5">
                <a
                  href="https://bzdt.ch.mnr.gov.cn/"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-0.5 font-medium text-[var(--accent)] hover:underline"
                >
                  <span>自然资源部标准地图</span>
                  <ExternalLink size={10} />
                </a>
                <a
                  href="https://cloudcenter.tianditu.gov.cn/administrativeDivision"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-0.5 font-medium text-[var(--accent)] hover:underline"
                >
                  <span>天地图行政区划</span>
                  <ExternalLink size={10} />
                </a>
                <a
                  href="https://opendatacommons.org/licenses/odbl/1-0/"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-0.5 font-medium text-[var(--label-secondary)] hover:underline"
                >
                  <span>ODbL 1.0</span>
                  <ExternalLink size={10} />
                </a>
              </div>
            </div>
          </div>
        ) : (
          /* Admin Boundary (DataV 2021 + official Tianditu/MNR links) */
          <div className="space-y-2.5">
            <div className="rounded-[10px] border border-amber-200 bg-amber-50/70 p-2.5 text-[11px] leading-relaxed text-amber-900">
              <div className="font-semibold">2021 年版（DataV · GS(2020)4619 · 软件直拉不公开再分发）</div>
              <p className="mt-0.5 text-amber-800/90">
                {adminNotice || "仅供课程与毕业设计教学研究，公开发表须前往天地图或自然资源部标准地图服务重新送审。"}
              </p>
              {officialLinks.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-2">
                  {officialLinks.map((lk) => (
                    <a
                      key={lk.url}
                      href={lk.url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 font-medium text-[var(--accent)] hover:underline"
                    >
                      <span>{lk.label}</span>
                      <ExternalLink size={10} />
                    </a>
                  ))}
                </div>
              )}
            </div>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-[var(--label-secondary)]">选择全国或省级（含下属市级）</span>
              <select
                value={selectedAdcode}
                onChange={(e) => setSelectedAdcode(e.target.value)}
                className="apple-field h-8 w-full px-2 text-[12px]"
              >
                {adminPresets.map((pr) => (
                  <option key={pr.adcode} value={pr.adcode}>
                    {pr.name} ({pr.adcode})
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-[var(--label-secondary)]">
                或填写任意 6 位市/县 ADCODE（选填，覆盖上方下拉）
              </span>
              <input
                type="text"
                value={customAdcode}
                onChange={(e) => setCustomAdcode(e.target.value)}
                placeholder="例如：220100（长春市含各区县）"
                className="apple-field h-8 w-full px-2.5 text-[12px]"
              />
            </label>

            <div className="grid grid-cols-2 gap-1.5">
              <select
                aria-label="行政区划坐标系"
                value={adminCrs}
                onChange={(e) => setAdminCrs(e.target.value as "wgs84" | "gcj02")}
                className="apple-field h-8 px-2 text-[11.5px]"
              >
                <option value="wgs84">WGS-84（安全纠偏，叠 OSM）</option>
                <option value="gcj02">GCJ-02（原版高德系）</option>
              </select>
              <select
                aria-label="导出格式"
                value={adminFormat}
                onChange={(e) => setAdminFormat(e.target.value as any)}
                className="apple-field h-8 px-2 text-[11.5px]"
              >
                <option value="both">GeoJSON + SHP 双格式</option>
                <option value="geojson">仅 GeoJSON</option>
                <option value="shp">仅 Shapefile (.shp)</option>
              </select>
            </div>

            <label className="flex items-center gap-2 text-[11.5px] text-[var(--label-secondary)]">
              <input
                type="checkbox"
                checked={importAsBoundary}
                disabled={adminCrs !== "wgs84"}
                onChange={(e) => setImportAsBoundary(e.target.checked)}
              />
              <span>下载后同时导入为当前项目研究红线（仅 WGS-84）</span>
            </label>

            <AppleButton
              variant="prominent"
              className="w-full"
              loading={downloadingAdmin}
              onClick={() => void handleDownloadAdmin()}
            >
              <MapPin size={13} />
              <span>拉取 2021 版行政区划（GeoJSON / SHP）</span>
            </AppleButton>
          </div>
        )}
      </div>
    </InspectorSection>
  );
}
