import { useEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import {
  Camera,
  CheckSquare,
  ExternalLink,
  FolderInput,
  FolderOpen,
  Images,
  RefreshCw,
  Square,
  Trash2,
  X,
} from "lucide-react";
import type { Project } from "./contract";
import { button, card, hint, input, insetCard, primary, row, section } from "./HarnessControls";
import {
  captureCanvasSnapshotApi,
  deleteFigureApi,
  exportFiguresToFolderApi,
  fetchFigureImageBlobUrl,
  listFiguresApi,
  openInExplorer,
  pickLocalDirectory,
  type ExportFolderResponse,
} from "./figureGalleryClient";
import {
  areAllFiguresSelected,
  canExportSelectedFigures,
  figureCategoryLabel,
  figureFolderStorageKey,
  formatBytesCompact,
  formatFigureMetricsPreview,
  pruneSelectionToExisting,
  selectAllFigures,
  toggleFigureSelection,
  type FigureRecord,
} from "./figureGalleryLogic";

interface Props {
  project: Project;
  map: MapLibre;
  active?: boolean;
}

async function captureMapCanvasPng(map: MapLibre): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      try {
        resolve(map.getCanvas().toDataURL("image/png"));
      } catch (err) {
        reject(err);
      }
    };
    const timer = window.setTimeout(finish, 450);
    try {
      map.once("render", () => {
        window.clearTimeout(timer);
        finish();
      });
      map.triggerRepaint();
    } catch {
      window.clearTimeout(timer);
      finish();
    }
  });
}

export function FigureGalleryPane({ project, map, active = true }: Props) {
  const [items, setItems] = useState<FigureRecord[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [thumbUrls, setThumbUrls] = useState<Record<string, string>>({});
  const thumbUrlsRef = useRef<Record<string, string>>({});

  const [snapshotTitle, setSnapshotTitle] = useState("三维地图当前视角快照");
  const [targetDir, setTargetDir] = useState<string>(() => {
    try {
      return window.localStorage.getItem(figureFolderStorageKey(project.project)) || "";
    } catch {
      return "";
    }
  });
  const [includePng, setIncludePng] = useState(true);
  const [includeSvg, setIncludeSvg] = useState(false);
  const [includeManifest, setIncludeManifest] = useState(true);

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [exportResult, setExportResult] = useState<ExportFolderResponse | null>(null);
  const [previewItem, setPreviewItem] = useState<FigureRecord | null>(null);

  const canPickNativeDir =
    typeof window !== "undefined" && typeof window.udDesktop?.pickDirectory === "function";
  const canOpenNativeExplorer =
    typeof window !== "undefined" && typeof window.udDesktop?.openInExplorer === "function";

  const persistTargetDir = (dir: string) => {
    setTargetDir(dir);
    try {
      if (dir.trim()) {
        window.localStorage.setItem(figureFolderStorageKey(project.project), dir.trim());
      }
    } catch {
      // ignore storage errors
    }
  };

  const loadFigures = async (signal?: AbortSignal) => {
    setBusy("读取过程图库");
    setError("");
    try {
      const res = await listFiguresApi(project.project, signal);
      if (signal?.aborted) return;
      const nextItems = res.items || [];
      setItems(nextItems);
      setSelectedIds((prev) => {
        const pruned = pruneSelectionToExisting(nextItems, prev);
        return pruned.length > 0 ? pruned : prev.length === 0 && nextItems.length > 0 ? selectAllFigures(nextItems) : pruned;
      });
      if (!targetDir.trim() && res.default_export_dir) {
        persistTargetDir(res.default_export_dir);
      }
    } catch (e) {
      if (!signal?.aborted) {
        setError(e instanceof Error ? e.message : "读取过程图库失败");
      }
    } finally {
      if (!signal?.aborted) setBusy("");
    }
  };

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void loadFigures(ctrl.signal);
    return () => ctrl.abort();
  }, [project.project, active]);

  // Fetch authenticated thumbnail blob URLs cleanly and revoke stale blobs
  useEffect(() => {
    const ctrl = new AbortController();
    const validIds = new Set(items.map((it) => it.figure_id));
    const current = { ...thumbUrlsRef.current };
    let changed = false;

    for (const [fid, url] of Object.entries(current)) {
      if (!validIds.has(fid)) {
        URL.revokeObjectURL(url);
        delete current[fid];
        changed = true;
      }
    }
    if (changed) {
      thumbUrlsRef.current = current;
      setThumbUrls({ ...current });
    }

    const missing = items.filter((it) => !current[it.figure_id]);
    if (missing.length === 0) return () => ctrl.abort();

    void (async () => {
      for (const item of missing) {
        if (ctrl.signal.aborted) break;
        try {
          const blobUrl = await fetchFigureImageBlobUrl(item.png_url, ctrl.signal);
          if (ctrl.signal.aborted) {
            URL.revokeObjectURL(blobUrl);
            break;
          }
          thumbUrlsRef.current = { ...thumbUrlsRef.current, [item.figure_id]: blobUrl };
          setThumbUrls({ ...thumbUrlsRef.current });
        } catch {
          // ignore individual thumbnail fetch errors
        }
      }
    })();

    return () => ctrl.abort();
  }, [items]);

  useEffect(() => {
    return () => {
      for (const url of Object.values(thumbUrlsRef.current)) {
        URL.revokeObjectURL(url);
      }
      thumbUrlsRef.current = {};
    };
  }, []);

  const allSelected = useMemo(() => areAllFiguresSelected(items, selectedIds), [items, selectedIds]);
  const exportReady = canExportSelectedFigures({
    selectedIds,
    targetDir,
    includePng,
    includeSvg,
    busy: Boolean(busy),
  });

  const handleToggleSelectAll = () => {
    if (allSelected) {
      setSelectedIds([]);
    } else {
      setSelectedIds(selectAllFigures(items));
    }
  };

  const handleCaptureCanvas = async () => {
    setBusy("截取三维地图画布");
    setError("");
    setNotice("");
    try {
      const dataUrl = await captureMapCanvasPng(map);
      const center = typeof map.getCenter === "function" ? map.getCenter() : null;
      const res = await captureCanvasSnapshotApi({
        project_id: project.project,
        image_data_url: dataUrl,
        title: snapshotTitle.trim() || "三维地图当前视角快照",
        subtitle: center
          ? `经纬度 ${center.lng.toFixed(4)}, ${center.lat.toFixed(4)}`
          : "三维画布实机截图",
        camera: {
          zoom: typeof map.getZoom === "function" ? Number(map.getZoom().toFixed(2)) : undefined,
          pitch: typeof map.getPitch === "function" ? Number(map.getPitch().toFixed(1)) : undefined,
          bearing: typeof map.getBearing === "function" ? Number(map.getBearing().toFixed(1)) : undefined,
        },
      });
      const added = res.figure;
      setItems((prev) => [added, ...prev]);
      setSelectedIds((prev) => (prev.includes(added.figure_id) ? prev : [added.figure_id, ...prev]));
      setNotice(`已将当前三维图面存入图库（#${added.seq_no} ${added.title}）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "抓取三维地图快照失败");
    } finally {
      setBusy("");
    }
  };

  const handlePickDirectory = async () => {
    setError("");
    try {
      const picked = await pickLocalDirectory("选择汇报配图导出文件夹");
      if (picked) {
        persistTargetDir(picked);
        setNotice(`已选择导出目录：${picked}`);
      } else if (!canPickNativeDir) {
        setNotice("浏览器模式下请直接粘贴或输入本地文件夹绝对路径（桌面客户端支持系统弹窗选择）。");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "打开文件夹选择器失败");
    }
  };

  const handleExportSelected = async () => {
    const formats: Array<"png" | "svg"> = [];
    if (includePng) formats.push("png");
    if (includeSvg) formats.push("svg");
    if (formats.length === 0 || selectedIds.length === 0 || !targetDir.trim()) return;

    setBusy("正在导出选中图片到目标文件夹");
    setError("");
    setNotice("");
    setExportResult(null);
    try {
      const res = await exportFiguresToFolderApi({
        project_id: project.project,
        figure_ids: selectedIds,
        target_dir: targetDir.trim(),
        formats,
        include_manifest: includeManifest,
      });
      setExportResult(res);
      setNotice(
        `已成功导出 ${res.exported_figure_count} 张过程图（共 ${res.exported_file_count} 个文件）到 ${res.target_dir}`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "导出到文件夹失败，请检查路径权限");
    } finally {
      setBusy("");
    }
  };

  const handleDeleteFigure = async (figureId: string) => {
    setBusy("删除过程图");
    setError("");
    try {
      await deleteFigureApi(project.project, figureId);
      setItems((prev) => prev.filter((it) => it.figure_id !== figureId));
      setSelectedIds((prev) => prev.filter((id) => id !== figureId));
      if (previewItem?.figure_id === figureId) setPreviewItem(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除图片失败");
    } finally {
      setBusy("");
    }
  };

  return (
    <div data-testid="figure-gallery-pane" className="flex flex-col gap-2.5 text-[11px]">
      {busy && (
        <p className="text-[var(--accent,#0071e3)]" role="status">
          {busy}…
        </p>
      )}
      {error && (
        <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] p-2 text-[var(--status-err,#d70015)]" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] p-2 text-[var(--status-ok,#248a3d)]" role="status">
          {notice}
        </p>
      )}

      {/* ① 一键截取当前三维图面存入图库 */}
      <div className={card}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-primary,#1d1d1f)]">
            <Camera size={13} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            截取三维画布图面存入图库
          </span>
        </div>
        <p className={hint}>
          每次运行日照、消防、三区三线、体块、三维场景或定量诊断工具后会自动出图入库；也可随时把当前三维地图叠加视角存成高清图，用于拖进汇报 PPT。
        </p>
        <div className={row}>
          <input
            type="text"
            aria-label="三维快照图名"
            data-testid="fg-snapshot-title"
            className={input + " flex-1"}
            value={snapshotTitle}
            onChange={(e) => setSnapshotTitle(e.currentTarget.value)}
            placeholder="例如：长春片区现状三维鸟瞰"
          />
          <button
            type="button"
            data-testid="fg-capture-map"
            className={button}
            disabled={!!busy}
            onClick={() => void handleCaptureCanvas()}
          >
            <Camera size={13} aria-hidden="true" />
            存入图库
          </button>
        </div>
      </div>

      {/* ② 过程图库勾选网格（支持单选 + 一键全选） */}
      <div className={section}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-primary,#1d1d1f)]">
            <Images size={13} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            过程分析图库（已选 {selectedIds.length} / {items.length}）
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              data-testid="fg-select-all"
              className={button}
              disabled={items.length === 0 || !!busy}
              onClick={handleToggleSelectAll}
            >
              {allSelected ? <CheckSquare size={12} aria-hidden="true" /> : <Square size={12} aria-hidden="true" />}
              {allSelected ? "取消全选" : "一键全选"}
            </button>
            <button
              type="button"
              data-testid="fg-refresh"
              className={button}
              disabled={!!busy}
              onClick={() => void loadFigures()}
              title="刷新过程图库"
            >
              <RefreshCw size={12} aria-hidden="true" />
            </button>
          </div>
        </div>

        {items.length === 0 ? (
          <div className={insetCard} data-testid="fg-empty">
            <p className="font-medium text-[var(--label-primary,#1d1d1f)]">当前工程图库为空</p>
            <p className={hint}>
              运行任意分析/求解/建模工具（或点击上方「存入图库」）后，300 DPI 专题图与矢量图会自动出现在这里供你勾选导出。
            </p>
          </div>
        ) : (
          <div data-testid="fg-grid" className="grid grid-cols-2 gap-2">
            {items.map((item) => {
              const checked = selectedIds.includes(item.figure_id);
              const thumb = thumbUrls[item.figure_id];
              const metricPreview = formatFigureMetricsPreview(item.metrics);
              return (
                <div
                  key={item.figure_id}
                  data-testid={`fg-card-${item.figure_id}`}
                  className={`flex flex-col gap-1.5 rounded-[var(--radius-card,10px)] border p-2 transition-colors ${
                    checked
                      ? "border-[var(--accent,#0071e3)] bg-[var(--accent-tint,rgba(0,113,227,0.04))]"
                      : "border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)]"
                  }`}
                >
                  <div className="flex items-start justify-between gap-1">
                    <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5">
                      <input
                        type="checkbox"
                        data-testid={`fg-check-${item.figure_id}`}
                        className="size-3.5 shrink-0 accent-[var(--accent,#0071e3)]"
                        checked={checked}
                        onChange={() => setSelectedIds((prev) => toggleFigureSelection(prev, item.figure_id))}
                      />
                      <span className="truncate font-semibold text-[var(--label-primary,#1d1d1f)]">
                        #{String(item.seq_no).padStart(2, "0")} {item.title}
                      </span>
                    </label>
                    <button
                      type="button"
                      data-testid={`fg-delete-${item.figure_id}`}
                      aria-label={`删除 ${item.title}`}
                      className="shrink-0 rounded p-0.5 text-[var(--label-tertiary,#86868b)] hover:bg-black/[0.06] hover:text-[var(--status-err,#d70015)]"
                      onClick={() => void handleDeleteFigure(item.figure_id)}
                    >
                      <Trash2 size={12} aria-hidden="true" />
                    </button>
                  </div>

                  <button
                    type="button"
                    className="group relative aspect-[16/10] w-full overflow-hidden rounded-[6px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)]"
                    onClick={() => setPreviewItem(item)}
                    title="点击放大预览"
                  >
                    {thumb ? (
                      <img
                        src={thumb}
                        alt={item.title}
                        className="h-full w-full object-contain transition-transform duration-150 group-hover:scale-[1.02]"
                      />
                    ) : (
                      <div className="grid h-full w-full place-items-center text-[10px] text-[var(--label-tertiary,#86868b)]">
                        加载缩略图…
                      </div>
                    )}
                  </button>

                  <div className="flex flex-wrap items-center justify-between gap-1 text-[9.5px] text-[var(--label-secondary,#6e6e73)]">
                    <span>{figureCategoryLabel(item.category)}</span>
                    <span>
                      PNG {formatBytesCompact(item.png_bytes)}
                      {item.has_svg ? " · SVG" : ""}
                    </span>
                  </div>
                  {metricPreview && (
                    <p className="truncate text-[9.5px] text-[var(--label-tertiary,#86868b)]" title={metricPreview}>
                      {metricPreview}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* ③ 自定义本地文件夹直接导出 */}
      <div className={card} data-testid="fg-export-card">
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--label-primary,#1d1d1f)]">
            <FolderInput size={13} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            导出选中图片到本地文件夹
          </span>
        </div>

        <label className="flex flex-col gap-1">
          <span className={hint}>自定义目标文件夹路径（同名文件自动加序号，绝不覆盖已有素材）</span>
          <div className={row}>
            <input
              type="text"
              aria-label="自定义导出文件夹路径"
              data-testid="fg-target-dir"
              className={input + " flex-1 font-mono text-[10.5px]"}
              value={targetDir}
              onChange={(e) => persistTargetDir(e.currentTarget.value)}
              placeholder="例如 D:\项目汇报\02_分析配图"
            />
            <button
              type="button"
              data-testid="fg-pick-dir"
              className={button}
              disabled={!!busy}
              onClick={() => void handlePickDirectory()}
            >
              <FolderOpen size={13} aria-hidden="true" />
              选择文件夹
            </button>
          </div>
        </label>

        <div className="flex flex-wrap items-center gap-3 pt-0.5 text-[10.5px]">
          <label className="inline-flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              data-testid="fg-fmt-png"
              className="accent-[var(--accent,#0071e3)]"
              checked={includePng}
              onChange={(e) => setIncludePng(e.currentTarget.checked)}
            />
            <span>高清 PNG (300 DPI)</span>
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              data-testid="fg-fmt-svg"
              className="accent-[var(--accent,#0071e3)]"
              checked={includeSvg}
              onChange={(e) => setIncludeSvg(e.currentTarget.checked)}
            />
            <span>矢量 SVG（可进 AI 改色）</span>
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              data-testid="fg-include-manifest"
              className="accent-[var(--accent,#0071e3)]"
              checked={includeManifest}
              onChange={(e) => setIncludeManifest(e.currentTarget.checked)}
            />
            <span>附带指标清单 (.json)</span>
          </label>
        </div>

        <button
          type="button"
          data-testid="fg-export-btn"
          className={primary}
          disabled={!exportReady}
          onClick={() => void handleExportSelected()}
        >
          <FolderInput size={13} aria-hidden="true" />
          导出选中图片到文件夹（{selectedIds.length} 张）
        </button>

        {exportResult && (
          <div data-testid="fg-export-result" className={insetCard + " flex flex-col gap-1.5"}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-[var(--status-ok,#248a3d)]">
                已写入 {exportResult.exported_file_count} 个文件（{exportResult.exported_figure_count} 张图）
              </span>
              {canOpenNativeExplorer && (
                <button
                  type="button"
                  data-testid="fg-open-folder"
                  className={button}
                  onClick={() => void openInExplorer(exportResult.target_dir)}
                >
                  <ExternalLink size={12} aria-hidden="true" />
                  打开文件夹
                </button>
              )}
            </div>
            <p className="break-all font-mono text-[10px] text-[var(--label-secondary,#6e6e73)]">
              {exportResult.target_dir}
            </p>
          </div>
        )}
      </div>

      {/* Lightbox preview modal */}
      {previewItem && thumbUrls[previewItem.figure_id] && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`预览 ${previewItem.title}`}
          data-testid="fg-lightbox"
          onClick={() => setPreviewItem(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[88vh] max-w-[90vw] flex-col gap-2 rounded-2xl bg-white p-3 shadow-2xl"
          >
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="truncate text-xs font-semibold text-[#1D1D1F]">
                  #{String(previewItem.seq_no).padStart(2, "0")} {previewItem.title}
                </div>
                <div className="truncate text-[10.5px] text-[#6E6E73]">
                  {previewItem.width_px}×{previewItem.height_px} · {figureCategoryLabel(previewItem.category)}
                  {previewItem.crs ? ` · ${previewItem.crs}` : ""}
                </div>
              </div>
              <button
                type="button"
                aria-label="关闭大图预览"
                className={button}
                onClick={() => setPreviewItem(null)}
              >
                <X size={14} aria-hidden="true" />
              </button>
            </div>
            <img
              src={thumbUrls[previewItem.figure_id]}
              alt={previewItem.title}
              className="max-h-[75vh] max-w-full rounded-lg border border-black/[0.08] object-contain"
            />
          </div>
        </div>
      )}
    </div>
  );
}
