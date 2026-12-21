import { useState } from "react";
import type { Project } from "./contract";
import { button, hint, primary, row, section } from "./HarnessControls";
import {
  checkCameraParity,
  checkVectorExportReceipt,
  commitStage11Sync,
  exportNarrativeDocx,
  exportThematicBoard,
  fetchStage11Diff,
  verifyNarrativeV5,
  type CameraCompareResponse,
  type NarrativeV5Response,
  type Stage11DiffResponse,
  type VectorExportReceipt,
} from "./s6Client";
import { buildAcceptedPhasingEdits, cameraModeBadge, canCommitStage11 } from "./s6Logic";

interface Props {
  project: Project;
}

const SAMPLE_BOARD_FC = {
  type: "FeatureCollection" as const,
  features: [
    {
      type: "Feature" as const,
      properties: { feature_ref: "plot_101", kind: "boundary" },
      geometry: { type: "Polygon" as const, coordinates: [[[104.082, 30.669], [104.0832, 30.669], [104.0832, 30.6699], [104.082, 30.6699], [104.082, 30.669]]] },
    },
    {
      type: "Feature" as const,
      properties: { feature_ref: "mass_a_1", op: "massing", height_m: 21.6 },
      geometry: { type: "Polygon" as const, coordinates: [[[104.0822, 30.6692], [104.0829, 30.6692], [104.0829, 30.6697], [104.0822, 30.6697], [104.0822, 30.6692]]] },
    },
  ],
};

export function DeliveryLoopPane({ project }: Props) {
  const [diff, setDiff] = useState<Stage11DiffResponse | null>(null);
  const [selectedPlots, setSelectedPlots] = useState<string[]>([]);
  const [humanReviewed, setHumanReviewed] = useState(false);
  const [preserveManual, setPreserveManual] = useState(true);
  const [confirmWrite, setConfirmWrite] = useState(false);
  const [jumpUrl, setJumpUrl] = useState("");

  const [boardFmt, setBoardFmt] = useState<"png" | "svg" | "pdf">("png");
  const [boardStatus, setBoardStatus] = useState("");

  const [renderPitch, setRenderPitch] = useState("45");
  const [cameraRes, setCameraRes] = useState<CameraCompareResponse | null>(null);

  const [tplText, setTplText] = useState("本片区方案 A 容积率 {{far_a}}，最大建筑高度 {{max_height_a_m}}，拆除占比 {{demolition_a_pct}}。");
  const [v5Res, setV5Res] = useState<NarrativeV5Response | null>(null);

  const [vecFmt, setVecFmt] = useState<"gpkg" | "geojson" | "shp" | "dxf">("gpkg");
  const [crsMode, setCrsMode] = useState<"cgcs2000_3deg" | "cgcs2000_6deg" | "cgcs2000_geo">("cgcs2000_3deg");
  const [vecReceipt, setVecReceipt] = useState<VectorExportReceipt | null>(null);

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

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
    setBusy(`导出 ${boardFmt.toUpperCase()} 多图专题对比板`);
    setError("");
    try {
      const res = await exportThematicBoard({
        project_id: project.project,
        title: "城市设计同视角专题对比板",
        panels: [
          { title: "现状底图", features: SAMPLE_BOARD_FC },
          { title: "方案 A", features: SAMPLE_BOARD_FC },
        ],
        format: boardFmt,
        width_px: 1200,
        height_px: 640,
        origin: "ai",
      });
      setBoardStatus(`已生成 ${res.filename}（${Math.round(res.blob.size / 1024)} KB · ${res.gb45438} 显式+隐式标识已嵌入）`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "专题图导出失败");
    } finally {
      setBusy("");
    }
  };

  const handleCheckCamera = async () => {
    setBusy("校验同机位相机参数");
    setError("");
    try {
      const p = Number(renderPitch);
      const res = await checkCameraParity(
        { center: [104.0826, 30.6695], zoom: 16.5, pitch: 45, bearing: -20, fov: 45, width: 640, height: 480 },
        { center: [104.0826, 30.6695], zoom: 16.5, pitch: Number.isFinite(p) ? p : 45, bearing: -20, fov: 45, width: 640, height: 480 },
      );
      setCameraRes(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "相机校验失败");
    } finally {
      setBusy("");
    }
  };

  const handleVerifyV5 = async () => {
    setBusy("运行校核器 5 占位符回填");
    setError("");
    try {
      const res = await verifyNarrativeV5({
        project_id: project.project,
        title: "城市设计方案比选说明书（草稿）",
        template_text: tplText,
        metric_receipt: { far_a: 1.72, max_height_a_m: 21.6, demolition_a_pct: null },
        units: { max_height_a_m: "m", demolition_a_pct: "%" },
        origin: "ai",
      });
      setV5Res(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "校核器 5 执行失败");
    } finally {
      setBusy("");
    }
  };

  const handleExportDocx = async () => {
    setBusy("导出 GB 45438-2025 说明书 DOCX");
    setError("");
    try {
      const res = await exportNarrativeDocx({
        project_id: project.project,
        title: "城市设计方案比选说明书（草稿）",
        template_text: tplText,
        metric_receipt: { far_a: 1.72, max_height_a_m: 21.6, demolition_a_pct: null },
        units: { max_height_a_m: "m", demolition_a_pct: "%" },
        origin: "ai",
      });
      setNotice(`已导出 ${res.filename}（${Math.round(res.blob.size / 1024)} KB · 含 ${res.gb45438} 显式横幅与隐式元数据）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "DOCX 导出失败");
    } finally {
      setBusy("");
    }
  };

  const handleVectorCheck = async () => {
    setBusy(`执行 CGCS2000 ${vecFmt.toUpperCase()} 导出与 GDAL 往返校验`);
    setError("");
    try {
      const rec = await checkVectorExportReceipt({
        project_id: project.project,
        features: SAMPLE_BOARD_FC,
        format: vecFmt,
        crs_mode: crsMode,
        origin: "human",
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
      {busy && <p className="text-blue-700" role="status">{busy}…</p>}
      {error && <p className="rounded-lg bg-rose-50 p-2 text-rose-800" role="alert">{error}</p>}
      {notice && <p className="rounded-lg bg-emerald-50 p-2 text-emerald-800" role="status">{notice}</p>}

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
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleExportBoard()}>
            导出对比板（含比例尺/指北针/GB 45438）
          </button>
        </div>
        {boardStatus && <p className="mt-1 text-[10px] text-emerald-800">{boardStatus}</p>}
      </div>

      {/* 3. Same-Camera White-Model + AI Render Comparator */}
      <div className={section}>
        <div className="font-semibold text-slate-900">3. 同机位白模 + AI 效果图视角校验</div>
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
        <textarea
          aria-label="校核器5占位符模板"
          className="mt-1 w-full rounded border border-slate-300 p-1.5 text-[10px]"
          rows={2}
          value={tplText}
          onChange={(e) => { const v = e.currentTarget.value; setTplText(v); }}
        />
        <div className={`${row} mt-1`}>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleVerifyV5()}>
            校核器 5 核验回填
          </button>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleExportDocx()}>
            导出合规 DOCX
          </button>
        </div>
        {v5Res && (
          <div className="mt-1 rounded bg-slate-50 p-1.5 text-[10px] text-slate-800">
            <div className="font-medium text-blue-800">{v5Res.gb45438.standard} · 矛盾数 {v5Res.audit.contradiction_count}</div>
            <p className="mt-0.5 whitespace-pre-wrap">{v5Res.rendered_body}</p>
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
            <option value="dxf">DXF</option>
          </select>
          <select aria-label="CGCS2000投影" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={crsMode}
            onChange={(e) => { const v = e.currentTarget.value as "cgcs2000_3deg" | "cgcs2000_6deg" | "cgcs2000_geo"; setCrsMode(v); }}>
            <option value="cgcs2000_3deg">CGCS2000 3°分带</option>
            <option value="cgcs2000_6deg">CGCS2000 6°分带</option>
            <option value="cgcs2000_geo">CGCS2000 EPSG:4490</option>
          </select>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleVectorCheck()}>
            校验导出
          </button>
        </div>
        {vecReceipt && (
          <div className="mt-1 rounded bg-emerald-50 p-1.5 text-[10px] text-emerald-900">
            往返通过 · {vecReceipt.target_crs} · {vecReceipt.roundtrip.driver} · 要素 {vecReceipt.roundtrip.actual_count}/{vecReceipt.roundtrip.expected_count}
          </div>
        )}
      </div>
    </div>
  );
}
