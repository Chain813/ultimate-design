import { useEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { MarkdownMessage } from "../../components/ui/MarkdownMessage";
import type { Project } from "./contract";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import { listS4Studies, type S4SavedStudy } from "./s4Client";
import {
  checkCameraParity,
  checkVectorExportReceipt,
  commitStage11Sync,
  exportNarrativeDocx,
  exportThematicBoard,
  exportVectorFile,
  fetchStage11Diff,
  triggerBlobDownload,
  verifyNarrativeV5,
  type CameraCompareResponse,
  type NarrativeV5Response,
  type Stage11DiffResponse,
  type VectorExportReceipt,
} from "./s6Client";
import {
  buildAcceptedPhasingEdits,
  cameraModeBadge,
  canCommitStage11,
  readLiveMapCamera,
  resolveDeliverySource,
} from "./s6Logic";
import { listProposalTree, type ProposalTreeNode } from "./sp1Client";
import { ReportingStudioPane } from "./ReportingStudioPane";
import { FigureGalleryPane } from "./FigureGalleryPane";
import { CartographyStudioPane } from "./CartographyStudioPane";
import { DELIVERY_SUBTABS, normalizeDeliverySubTab, type DeliverySubTab } from "./deliveryStudioLogic";
import { formatFetchErrorMessage, isIgnorableFetchError } from "./l4Logic";
import type { HarnessWorkspaceState, WorkstationSection } from "./workspaceState";

interface Props {
  project: Project;
  map: MapLibre;
  workspace: HarnessWorkspaceState;
  active?: boolean;
  initialSubTab?: string;
  launchNonce?: number;
  onJumpSection?: (tab: WorkstationSection) => void;
}

export function DeliveryLoopPane({
  project,
  map,
  workspace,
  active = true,
  initialSubTab,
  launchNonce,
  onJumpSection,
}: Props) {
  const [subTab, setSubTab] = useState<DeliverySubTab>(() => normalizeDeliverySubTab(initialSubTab) ?? "s6");
  const [visitedReporting, setVisitedReporting] = useState<boolean>(() => normalizeDeliverySubTab(initialSubTab) === "reporting");
  const [visitedFigures, setVisitedFigures] = useState<boolean>(() => normalizeDeliverySubTab(initialSubTab) === "figures");
  const [visitedCartography, setVisitedCartography] = useState<boolean>(() => normalizeDeliverySubTab(initialSubTab) === "cartography");
  const [savedStudies, setSavedStudies] = useState<S4SavedStudy[]>([]);
  const [treeNodes, setTreeNodes] = useState<ProposalTreeNode[]>([]);
  const [loadingContext, setLoadingContext] = useState(false);

  const [diff, setDiff] = useState<Stage11DiffResponse | null>(null);
  const [selectedPlots, setSelectedPlots] = useState<string[]>([]);
  const [humanReviewed, setHumanReviewed] = useState(false);
  const [preserveManual, setPreserveManual] = useState(true);
  const [confirmWrite, setConfirmWrite] = useState(false);
  const [jumpUrl, setJumpUrl] = useState("");

  const [boardFmt, setBoardFmt] = useState<"png" | "svg" | "pdf">("png");
  const [boardStatus, setBoardStatus] = useState("");

  const [renderPitch, setRenderPitch] = useState(() => String(Number(map.getPitch().toFixed(1))));
  const [cameraRes, setCameraRes] = useState<CameraCompareResponse | null>(null);
  const [lastWhiteCam, setLastWhiteCam] = useState(() => readLiveMapCamera(map));

  const [tplText, setTplText] = useState("");
  const tplEditedRef = useRef(false);
  const [v5Res, setV5Res] = useState<NarrativeV5Response | null>(null);

  const [vecFmt, setVecFmt] = useState<"gpkg" | "geojson" | "shp" | "dxf">("gpkg");
  const [crsMode, setCrsMode] = useState<"cgcs2000_3deg" | "cgcs2000_6deg" | "cgcs2000_geo">("cgcs2000_3deg");
  const [vecReceipt, setVecReceipt] = useState<VectorExportReceipt | null>(null);
  const [vecDownloadNote, setVecDownloadNote] = useState("");

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;

  const loadSavedContext = async (signal?: AbortSignal) => {
    const reqProjectId = project.project;
    setLoadingContext(true);
    try {
      const [studiesOutcome, treeOutcome] = await Promise.allSettled([
        listS4Studies(reqProjectId, 20, signal),
        listProposalTree(reqProjectId, signal),
      ]);
      if (signal?.aborted || activeProjectRef.current !== reqProjectId) return;
      const loadErrors: string[] = [];
      if (studiesOutcome.status === "fulfilled") {
        setSavedStudies(studiesOutcome.value.items || []);
      } else if (isIgnorableFetchError(studiesOutcome.reason, signal)) {
        if (!(studiesOutcome.reason instanceof DOMException && studiesOutcome.reason.name === "AbortError")) {
          setSavedStudies([]);
        }
      } else {
        loadErrors.push(formatFetchErrorMessage(studiesOutcome.reason, "读取体块研究记录失败"));
      }
      if (treeOutcome.status === "fulfilled") {
        setTreeNodes(treeOutcome.value.items || []);
      } else if (isIgnorableFetchError(treeOutcome.reason, signal)) {
        if (!(treeOutcome.reason instanceof DOMException && treeOutcome.reason.name === "AbortError")) {
          setTreeNodes([]);
        }
      } else {
        loadErrors.push(formatFetchErrorMessage(treeOutcome.reason, "读取方案谱系记录失败"));
      }
      if (loadErrors.length > 0) {
        setError(loadErrors.join("；"));
      }
    } finally {
      if (!signal?.aborted && activeProjectRef.current === reqProjectId) setLoadingContext(false);
    }
  };

  useEffect(() => {
    const next = normalizeDeliverySubTab(initialSubTab);
    if (next) {
      setSubTab(next);
      if (next === "reporting") setVisitedReporting(true);
      if (next === "figures") setVisitedFigures(true);
      if (next === "cartography") setVisitedCartography(true);
    }
  }, [initialSubTab, launchNonce]);

  const switchSubTab = (next: DeliverySubTab) => {
    setSubTab(next);
    if (next === "reporting") setVisitedReporting(true);
    if (next === "figures") setVisitedFigures(true);
    if (next === "cartography") setVisitedCartography(true);
  };

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void loadSavedContext(ctrl.signal);
    return () => ctrl.abort();
  }, [project.project, active, workspace.latestMassing, workspace.latestDiag, workspace.latestR0Metrics, workspace.latestR1Metrics]);

  const deliverySource = useMemo(
    () => resolveDeliverySource(workspace, savedStudies, treeNodes),
    [workspace, savedStudies, treeNodes],
  );

  useEffect(() => {
    if (!tplEditedRef.current && deliverySource.defaultTemplate) {
      setTplText(deliverySource.defaultTemplate);
    }
  }, [deliverySource.defaultTemplate]);

  const handleLoadStage11 = async () => {
    setBusy("读取 Stage 11 分期台账对比");
    setError("");
    try {
      const res = await fetchStage11Diff(project.project);
      setDiff(res);
      setSelectedPlots([]);
      setConfirmWrite(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取 Stage 11 分期台账失败");
    } finally {
      setBusy("");
    }
  };

  const handleCommitStage11 = async () => {
    if (!diff) return;
    setBusy("乐观锁写入 Stage 11 台账");
    setError("");
    setNotice("");
    try {
      const edits = buildAcceptedPhasingEdits(diff.rows, selectedPlots);
      const res = await commitStage11Sync({
        project_id: project.project,
        revision: diff.revision,
        target_plot_id: diff.target_plot_id,
        accepted_edits: edits,
        human_reviewed: humanReviewed,
        preserve_unselected_manual: preserveManual,
        confirm_write_stage11: confirmWrite,
      });
      setJumpUrl(res.stage11_jump_url);
      setNotice(res.notice);
      const next = await fetchStage11Diff(project.project);
      setDiff(next);
      setSelectedPlots([]);
      setConfirmWrite(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Stage 11 写入失败（可能台账已变更）");
    } finally {
      setBusy("");
    }
  };

  const handleExportBoard = async () => {
    if (!deliverySource.hasGeometry) {
      setError("当前工程尚未生成可导出的方案几何，请先运行体块推敲、定量诊断或拆改留推演。");
      return;
    }
    setBusy(`导出 ${boardFmt.toUpperCase()} 多图专题对比板`);
    setError("");
    try {
      const res = await exportThematicBoard({
        project_id: project.project,
        title: `${project.project} · 城市设计同视角专题对比板`,
        panels: deliverySource.thematicPanels,
        format: boardFmt,
        width_px: 1200,
        height_px: 640,
        origin: deliverySource.origin,
      });
      triggerBlobDownload(res.blob, res.filename);
      const kb = Math.max(1, Math.round(res.blob.size / 1024));
      setBoardStatus(`已下载 ${res.filename}（${kb} KB · ${res.gb45438} 显式+隐式标识已嵌入）`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "专题图导出失败");
    } finally {
      setBusy("");
    }
  };

  const handleSyncPitchFromMap = () => {
    const live = readLiveMapCamera(map);
    setLastWhiteCam(live);
    setRenderPitch(String(live.pitch));
  };

  const handleCheckCamera = async () => {
    setBusy("校验同机位相机参数");
    setError("");
    try {
      const whiteCam = readLiveMapCamera(map);
      setLastWhiteCam(whiteCam);
      const p = Number(renderPitch);
      const renderCam = {
        ...whiteCam,
        pitch: Number.isFinite(p) ? p : whiteCam.pitch,
      };
      const res = await checkCameraParity(whiteCam, renderCam, project.project);
      setCameraRes(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "相机校验失败");
    } finally {
      setBusy("");
    }
  };

  const handleVerifyV5 = async () => {
    if (!deliverySource.hasMetrics) {
      setError("当前工程尚无已核算的指标回执，请先运行体块推敲、定量诊断或拆改留推演。");
      return;
    }
    setBusy("运行校核器 5 占位符回填");
    setError("");
    try {
      const effectiveTpl = tplText.trim() || deliverySource.defaultTemplate;
      const res = await verifyNarrativeV5({
        project_id: project.project,
        title: "城市设计方案比选说明书（草稿）",
        template_text: effectiveTpl,
        metric_receipt: deliverySource.metricReceipt,
        units: deliverySource.units,
        origin: deliverySource.origin,
      });
      setV5Res(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "校核器 5 执行失败");
    } finally {
      setBusy("");
    }
  };

  const handleExportDocx = async () => {
    if (!deliverySource.hasMetrics) {
      setError("当前工程尚无已核算的指标回执，无法导出合规说明书 DOCX。");
      return;
    }
    setBusy("导出 GB 45438-2025 说明书 DOCX");
    setError("");
    try {
      const effectiveTpl = tplText.trim() || deliverySource.defaultTemplate;
      const res = await exportNarrativeDocx({
        project_id: project.project,
        title: "城市设计方案比选说明书（草稿）",
        template_text: effectiveTpl,
        metric_receipt: deliverySource.metricReceipt,
        units: deliverySource.units,
        origin: deliverySource.origin,
      });
      triggerBlobDownload(res.blob, res.filename);
      const kb = Math.max(1, Math.round(res.blob.size / 1024));
      setNotice(`已下载 ${res.filename}（${kb} KB · 含 ${res.gb45438} 显式横幅与隐式元数据）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "DOCX 导出失败");
    } finally {
      setBusy("");
    }
  };

  const handleExportVector = async () => {
    if (!deliverySource.hasGeometry || !deliverySource.vectorFeatures) {
      setError("当前工程尚无可导出的方案矢量，请先运行体块推敲、定量诊断或拆改留推演。");
      return;
    }
    setBusy(`导出 CGCS2000 ${vecFmt.toUpperCase()} 矢量文件`);
    setError("");
    setVecDownloadNote("");
    try {
      const res = await exportVectorFile({
        project_id: project.project,
        features: deliverySource.vectorFeatures,
        format: vecFmt,
        crs_mode: crsMode,
        origin: deliverySource.origin,
      });
      triggerBlobDownload(res.blob, res.filename);
      const kb = Math.max(1, Math.round(res.bytes / 1024));
      setVecDownloadNote(
        `已下载 ${res.filename}（${kb} KB · ${res.targetCrs} · 往返校验${res.roundtripPassed ? "通过" : "待查"} · ${res.gb45438}）`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "矢量文件导出失败");
    } finally {
      setBusy("");
    }
  };

  const handleVectorReceiptOnly = async () => {
    if (!deliverySource.hasGeometry || !deliverySource.vectorFeatures) {
      setError("当前工程尚无可校验的方案矢量，请先生成方案几何。");
      return;
    }
    setBusy(`校验 CGCS2000 ${vecFmt.toUpperCase()} 往返完整性`);
    setError("");
    try {
      const rec = await checkVectorExportReceipt({
        project_id: project.project,
        features: deliverySource.vectorFeatures,
        format: vecFmt,
        crs_mode: crsMode,
        origin: deliverySource.origin,
      });
      setVecReceipt(rec);
    } catch (e) {
      setError(e instanceof Error ? e.message : "矢量导出校验失败");
    } finally {
      setBusy("");
    }
  };

  const camBadge = cameraModeBadge(cameraRes);
  const readyCommit = canCommitStage11(selectedPlots, {
    humanReviewed,
    preserveUnselectedManual: preserveManual,
    confirmWriteStage11: confirmWrite,
  });

  return (
    <div className="flex flex-col gap-2.5 text-[11px]">
      <div
        role="group"
        aria-label="交付工作台视图切换"
        className="grid grid-cols-2 gap-0.5 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5"
      >
        {DELIVERY_SUBTABS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            data-testid={`delivery-tab-${id}`}
            aria-pressed={subTab === id}
            className="rounded-[7px] px-1.5 py-1.5 text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper,#ffffff)] aria-pressed:text-[var(--accent,#0071e3)] aria-pressed:shadow-2xs"
            onClick={() => switchSubTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {visitedReporting && (
        <div className={subTab === "reporting" ? "contents" : "hidden"} aria-hidden={subTab !== "reporting"}>
          <ReportingStudioPane project={project} workspace={workspace} />
        </div>
      )}

      {visitedFigures && (
        <div className={subTab === "figures" ? "contents" : "hidden"} aria-hidden={subTab !== "figures"}>
          <FigureGalleryPane project={project} map={map} active={active && subTab === "figures"} />
        </div>
      )}

      {visitedCartography && (
        <div className={subTab === "cartography" ? "contents" : "hidden"} aria-hidden={subTab !== "cartography"}>
          <CartographyStudioPane
            project={project}
            active={active && subTab === "cartography"}
            onOpenFigures={() => switchSubTab("figures")}
          />
        </div>
      )}

      <div className={subTab === "s6" ? "contents" : "hidden"} aria-hidden={subTab !== "s6"}>
      {busy && <p className="text-blue-700" role="status">{busy}…</p>}
      {error && <p className="rounded-lg bg-rose-50 p-2 text-rose-800" role="alert">{error}</p>}
      {notice && <p className="rounded-lg bg-emerald-50 p-2 text-emerald-800" role="status">{notice}</p>}

      {/* Active cross-stage source summary or honest empty state */}
      <div className={card}>
        <div className="flex items-center justify-between gap-1">
          <span className="font-semibold text-slate-900">当前交付数据源（真实工程联动）</span>
          <button
            type="button"
            className={button}
            disabled={loadingContext || !!busy}
            onClick={() => void loadSavedContext()}
          >
            {loadingContext ? "刷新中…" : "刷新工程成果"}
          </button>
        </div>
        {deliverySource.hasGeometry || deliverySource.hasMetrics ? (
          <div className="space-y-0.5 text-[10px] text-slate-700">
            <p>已绑定成果：{deliverySource.sourceLabel}</p>
            <p className={hint}>
              专题图面板 {deliverySource.thematicPanels.length} 幅 · 矢量要素{" "}
              {deliverySource.vectorFeatures?.features.length ?? 0} 个 · 可核验指标{" "}
              {deliverySource.metricKeys.length} 项
            </p>
          </div>
        ) : (
          <div className="space-y-1.5 rounded-lg border border-amber-200 bg-amber-50/90 p-2 text-[10px] text-amber-900" role="status">
            <p className="font-medium">当前工程尚未生成可交付的方案几何或指标回执（绝不以示例坐标或假指标替代）。</p>
            <p>请先完成「体块推敲」、「定量诊断」或「拆改留/街段」推演，再回到本页执行制图、说明书与 CGCS2000 导出。</p>
            {onJumpSection && (
              <div className={row}>
                <button type="button" className={button} onClick={() => onJumpSection("massing")}>前往体块推敲</button>
                <button type="button" className={button} onClick={() => onJumpSection("diag")}>前往定量诊断</button>
                <button type="button" className={button} onClick={() => onJumpSection("r0")}>前往拆改留推演</button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 1. Stage 11 Phasing Ledger Reconciliation */}
      <div className={section}>
        <div className="flex items-center justify-between">
          <span className="font-semibold text-slate-900">1. Stage 11 分期台账汇总抽屉</span>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleLoadStage11()}>
            读取台账对比
          </button>
        </div>
        <p className={hint}>默认保留人工现值；仅对勾选地块执行 revision 乐观锁三方确认写入。</p>
        {diff && (
          <div className="mt-1.5 flex flex-col gap-1.5">
            {diff.rows.map((r) => {
              const checked = selectedPlots.includes(r.plot_id);
              return (
                <div key={r.plot_id} className="rounded border border-slate-200 bg-white/80 p-1.5">
                  <label className="flex items-center gap-1.5 font-medium">
                    <input
                      type="checkbox"
                      disabled={!r.has_suggestion}
                      checked={checked}
                      onChange={(e) => {
                        const c = e.currentTarget.checked;
                        setSelectedPlots((prev) => (c ? [...prev, r.plot_id] : prev.filter((id) => id !== r.plot_id)));
                      }}
                    />
                    <span>{r.name}</span>
                    <span className="ml-auto text-[10px] text-slate-500">{r.has_suggestion ? "有采纳建议" : "保留人工原值"}</span>
                  </label>
                  <div className="mt-0.5 text-[10px] text-slate-600">
                    现值：{r.ledger_current.renewal_mode || "未填"} / {r.ledger_current.phase || "未填"}
                    {r.harness_suggestion && <> → 建议：{r.harness_suggestion.renewal_mode} / {r.harness_suggestion.phase}</>}
                  </div>
                </div>
              );
            })}
            <label className="flex items-center gap-1.5 text-[10px]">
              <input type="checkbox" checked={humanReviewed} onChange={(e) => { const c = e.currentTarget.checked; setHumanReviewed(c); }} />
              三方确认①：已逐地块人工核对台账现值与建议差异
            </label>
            <label className="flex items-center gap-1.5 text-[10px]">
              <input type="checkbox" checked={preserveManual} onChange={(e) => { const c = e.currentTarget.checked; setPreserveManual(c); }} />
              三方确认②：保留未勾选地块的全部人工原值
            </label>
            <label className="flex items-center gap-1.5 text-[10px]">
              <input type="checkbox" checked={confirmWrite} onChange={(e) => { const c = e.currentTarget.checked; setConfirmWrite(c); }} />
              三方确认③：确认带乐观锁写入 Stage 11 台账
            </label>
            <div className={row}>
              <button type="button" className={primary} disabled={!readyCommit || !!busy} onClick={() => void handleCommitStage11()}>
                确认同步至 Stage 11
              </button>
              {jumpUrl && <a href={jumpUrl} className="text-[10px] text-blue-700 underline">跳转 Stage 11 高亮地块</a>}
            </div>
          </div>
        )}
      </div>

      {/* 2. Thematic Comparison Board (PNG / SVG / PDF) */}
      <div className={section}>
        <div className="font-semibold text-slate-900">2. 专题制图与多图同视角对比板</div>
        <div className={`${row} mt-1`}>
          <select aria-label="专题图格式" className="rounded border border-slate-300 bg-white px-2 py-0.5" value={boardFmt}
            onChange={(e) => { const v = e.currentTarget.value as "png" | "svg" | "pdf"; setBoardFmt(v); }}>
            <option value="png">高清 PNG</option>
            <option value="svg">矢量 SVG</option>
            <option value="pdf">矢量 PDF</option>
          </select>
          <button
            type="button"
            className={button}
            disabled={!!busy || !deliverySource.hasGeometry}
            onClick={() => void handleExportBoard()}
          >
            导出对比板（含比例尺/指北针/GB 45438）
          </button>
        </div>
        {!deliverySource.hasGeometry && (
          <p className={hint}>尚无真实方案几何，完成推演后即可直接下载 PNG/SVG/PDF 对比板。</p>
        )}
        {boardStatus && <p className="mt-1 text-[10px] text-emerald-800">{boardStatus}</p>}
      </div>

      {/* 3. Same-Camera White-Model + AI Render Comparator */}
      <div className={section}>
        <div className="flex items-center justify-between gap-1">
          <span className="font-semibold text-slate-900">3. 同机位白模 + AI 效果图视角校验</span>
          <button type="button" className={button} disabled={!!busy} onClick={handleSyncPitchFromMap}>
            同步当前地图视角
          </button>
        </div>
        <p className={hint}>
          实时主地图参考机位：中心 [{lastWhiteCam.center[0]}, {lastWhiteCam.center[1]}] · Z{lastWhiteCam.zoom} · 俯仰{" "}
          {lastWhiteCam.pitch}° · 方位 {lastWhiteCam.bearing}°（{lastWhiteCam.width}×{lastWhiteCam.height}）
        </p>
        <div className={`${row} mt-1`}>
          <label className="flex items-center gap-1 text-[10px]">
            效果图俯仰角°
            <input aria-label="效果图俯仰角" className="w-16 rounded border border-slate-300 px-1.5 py-0.5" value={renderPitch}
              onChange={(e) => { const v = e.currentTarget.value; setRenderPitch(v); }} />
          </label>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleCheckCamera()}>
            校验机位一致性
          </button>
        </div>
        {cameraRes && (
          <div className={`mt-1 rounded p-1.5 text-[10px] ${camBadge.isForcedDowngrade ? "bg-amber-50 text-amber-900" : "bg-emerald-50 text-emerald-800"}`}>
            {camBadge.label}
          </div>
        )}
      </div>

      {/* 4. Verifier 5 Traceable Narrative + DOCX */}
      <div className={section}>
        <div className="font-semibold text-slate-900">4. 说明书草稿（校核器 5 零矛盾回填 + DOCX）</div>
        {deliverySource.hasMetrics ? (
          <p className={hint}>可用占位符：{deliverySource.metricKeys.slice(0, 8).map((k) => `{{${k}}}`).join(" ")}</p>
        ) : (
          <p className={hint}>尚无指标回执，请先运行体块推敲、定量诊断或拆改留推演。</p>
        )}
        <textarea
          aria-label="校核器5占位符模板"
          className={input + " mt-1 text-[10px]"}
          rows={2}
          placeholder="使用 {{指标键名}} 占位符，由校核器 5 从当前工程真实回执严格回填。"
          value={tplText}
          onChange={(e) => {
            tplEditedRef.current = true;
            setTplText(e.currentTarget.value);
          }}
        />
        <div className={`${row} mt-1`}>
          <button type="button" className={button} disabled={!!busy || !deliverySource.hasMetrics} onClick={() => void handleVerifyV5()}>
            校核器 5 核验回填
          </button>
          <button type="button" className={button} disabled={!!busy || !deliverySource.hasMetrics} onClick={() => void handleExportDocx()}>
            导出合规 DOCX
          </button>
        </div>
        {v5Res && (
          <div className="mt-1 rounded bg-slate-50 p-1.5 text-[10px] text-slate-800">
            <div className="font-medium text-blue-800">{v5Res.gb45438.standard} · 矛盾数 {v5Res.audit.contradiction_count}</div>
            <div className="mt-1">
              <MarkdownMessage content={v5Res.rendered_body} compact />
            </div>
          </div>
        )}
      </div>

      {/* 5. CGCS2000 Transactional Vector Export + GDAL Roundtrip */}
      <div className={section}>
        <div className="font-semibold text-slate-900">5. CGCS2000 矢量导出与 GDAL/OGR 往返校验</div>
        <div className={`${row} mt-1`}>
          <select aria-label="矢量格式" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={vecFmt}
            onChange={(e) => { const v = e.currentTarget.value as "gpkg" | "geojson" | "shp" | "dxf"; setVecFmt(v); }}>
            <option value="gpkg">GPKG</option>
            <option value="geojson">GeoJSON</option>
            <option value="shp">SHP (ZIP)</option>
            <option value="dxf">DXF (ZIP)</option>
          </select>
          <select aria-label="CGCS2000投影" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={crsMode}
            onChange={(e) => { const v = e.currentTarget.value as "cgcs2000_3deg" | "cgcs2000_6deg" | "cgcs2000_geo"; setCrsMode(v); }}>
            <option value="cgcs2000_3deg">CGCS2000 3°分带</option>
            <option value="cgcs2000_6deg">CGCS2000 6°分带</option>
            <option value="cgcs2000_geo">CGCS2000 EPSG:4490</option>
          </select>
          <button type="button" className={primary + " !w-auto px-2.5"} disabled={!!busy || !deliverySource.hasGeometry} onClick={() => void handleExportVector()}>
            导出矢量文件
          </button>
          <button type="button" className={button} disabled={!!busy || !deliverySource.hasGeometry} onClick={() => void handleVectorReceiptOnly()}>
            仅校验回执
          </button>
        </div>
        {vecDownloadNote && (
          <div className="mt-1 rounded bg-emerald-50 p-1.5 text-[10px] text-emerald-900" role="status">
            {vecDownloadNote}
          </div>
        )}
        {vecReceipt && (
          <div className="mt-1 rounded bg-slate-50 p-1.5 text-[10px] text-slate-800">
            往返通过 · {vecReceipt.target_crs} · {vecReceipt.roundtrip.driver} · 要素 {vecReceipt.roundtrip.actual_count}/{vecReceipt.roundtrip.expected_count}
          </div>
        )}
      </div>
      </div>
    </div>
  );
}
