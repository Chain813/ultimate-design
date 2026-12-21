import { useEffect, useMemo, useState } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { Crosshair } from "lucide-react";
import type { Project } from "./contract";
import { locateOverlay, type HarnessOverlay } from "./overlay";
import { button, card, hint, primary, row, section } from "./HarnessControls";
import { parseOptionalNumber } from "./sp2Logic";
import {
  evaluateS4Massing,
  listS4Parcels,
  proposeS4MassingAi,
  renderS4WhiteModelBlob,
  saveS4Study,
  type MassingLayoutType,
  type S4ComparisonResponse,
  type S4MassingParams,
  type S4ParcelItem,
  type S4PlanningConditions,
} from "./s4Client";
import {
  DEFAULT_PARCEL_CONDITIONS,
  DEFAULT_VARIANT_A,
  DEFAULT_VARIANT_B,
  describeSelectedMassingFeature,
  formatS4Metric,
  LAYOUT_LABELS,
  massingLocateFeatures,
  massingOverlayForView,
  metricLight,
  parcelConditionDefaults,
  type MassingViewportMode,
  type TrafficLight,
} from "./s4Logic";

const LIGHT_CLASS: Record<TrafficLight, string> = {
  ok: "bg-emerald-100 text-emerald-800",
  blocked: "bg-rose-100 text-rose-800",
  insufficient_data: "bg-amber-100 text-amber-900",
};

interface Props {
  project: Project;
  map: MapLibre;
  active?: boolean;
  onOverlay: (value: HarnessOverlay | null) => void;
  onTreeUpdated?: () => void;
  onComparisonChange?: (comparison: S4ComparisonResponse, activeVariant: "A" | "B") => void;
}

export function MassingPane({ project, map, active = true, onOverlay, onTreeUpdated, onComparisonChange }: Props) {
  const [parcels, setParcels] = useState<S4ParcelItem[]>([]);
  const [protectedCount, setProtectedCount] = useState(0);
  const [parcelRef, setParcelRef] = useState("");
  const [viewMode, setViewMode] = useState<MassingViewportMode>("A");
  const [selectedRef, setSelectedRef] = useState("");

  // Regulatory planning conditions inputs
  const [maxFar, setMaxFar] = useState(DEFAULT_PARCEL_CONDITIONS.maxFar);
  const [maxDensity, setMaxDensity] = useState(DEFAULT_PARCEL_CONDITIONS.maxDensity);
  const [minGreen, setMinGreen] = useState("30");
  const [maxHeight, setMaxHeight] = useState(DEFAULT_PARCEL_CONDITIONS.maxHeight);
  const [minSetback, setMinSetback] = useState(DEFAULT_PARCEL_CONDITIONS.minSetback);
  const [siteTotalGfa, setSiteTotalGfa] = useState("");
  const [parcelExistingGfa, setParcelExistingGfa] = useState("");
  const [assumeDemo, setAssumeDemo] = useState(false);

  // Variant A & B parameters (zero coordinates)
  const [varA, setVarA] = useState<S4MassingParams>(DEFAULT_VARIANT_A);
  const [varB, setVarB] = useState<S4MassingParams>(DEFAULT_VARIANT_B);
  const [designGoal, setDesignGoal] = useState("对比围合院落与裙房塔楼两种更新体量形态");
  const [allowRemote, setAllowRemote] = useState(false);
  const [publicConfirmed, setPublicConfirmed] = useState(false);

  const [comparison, setComparison] = useState<S4ComparisonResponse | null>(null);
  const [whiteModelUrl, setWhiteModelUrl] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const applyParcelDefaults = (parcel: S4ParcelItem | undefined) => {
    const next = parcelConditionDefaults(parcel);
    setMaxFar(next.maxFar);
    setMaxDensity(next.maxDensity);
    setMaxHeight(next.maxHeight);
    setMinSetback(next.minSetback);
  };

  useEffect(() => {
    const ctrl = new AbortController();
    listS4Parcels(project.project, ctrl.signal)
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setParcels(res.parcels);
        setProtectedCount(res.protected_lock_count);
        if (res.parcels.length > 0) {
          const first = res.parcels[0];
          setParcelRef(first.parcel_ref);
          applyParcelDefaults(first);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "无法读取项目地块列表");
      });
    return () => ctrl.abort();
  }, [project.project]);

  useEffect(() => {
    return () => {
      if (whiteModelUrl) URL.revokeObjectURL(whiteModelUrl);
    };
  }, [whiteModelUrl]);

  // Zero-drift 3D overlay switcher: swapping base | A | B updates MapLibre GeoJSON source only!
  useEffect(() => {
    if (!active) return;
    const fc = massingOverlayForView(comparison, viewMode);
    if (!fc) {
      onOverlay(null);
      return;
    }
    onOverlay({ data: fc, selected: selectedRef, pick: (ref) => setSelectedRef(ref) });
    return () => onOverlay(null);
  }, [active, comparison, viewMode, selectedRef, onOverlay]);

  const selectedParcel = useMemo(
    () => parcels.find((p) => p.parcel_ref === parcelRef),
    [parcels, parcelRef],
  );

  const selectedDetail = useMemo(
    () => describeSelectedMassingFeature(comparison, viewMode, selectedRef),
    [comparison, viewMode, selectedRef],
  );

  const handleParcelChange = (nextRef: string) => {
    setParcelRef(nextRef);
    setSelectedRef("");
    const matched = parcels.find((p) => p.parcel_ref === nextRef);
    applyParcelDefaults(matched);
  };

  const handleLocateParcel = () => {
    const feats = massingLocateFeatures(comparison, viewMode, selectedParcel);
    if (!feats.length || !locateOverlay(map, feats, selectedRef, 428)) {
      setError("当前地块暂无可定位的边界几何。");
      return;
    }
    setError("");
  };

  const buildConditions = (): S4PlanningConditions => ({
    max_far: parseOptionalNumber(maxFar),
    max_density_pct: parseOptionalNumber(maxDensity),
    min_green_ratio_pct: parseOptionalNumber(minGreen),
    max_height_m: parseOptionalNumber(maxHeight),
    min_setback_m: parseOptionalNumber(minSetback),
    site_total_existing_gfa_m2: parseOptionalNumber(siteTotalGfa),
    existing_parcel_gfa_m2: parseOptionalNumber(parcelExistingGfa),
    assumed_demolish_parcel_existing: assumeDemo,
  });

  const handleEvaluate = async (autoRepair: boolean) => {
    if (!parcelRef) return;
    setBusy(autoRepair ? "本地回修并重算体块（≤2轮）" : "生成 3D 体块并校核指标");
    setError("");
    setNotice("");
    try {
      const res = await evaluateS4Massing({
        project_id: project.project,
        parcel_ref: parcelRef,
        conditions: buildConditions(),
        variant_a: varA,
        variant_b: varB,
        auto_repair: autoRepair,
        max_repair_rounds: 2,
      });
      setComparison(res);
      setVarA(res.variant_a.params);
      setVarB(res.variant_b.params);
      setSelectedRef("");
      setViewMode("A");
      onComparisonChange?.(res, "A");
      if (autoRepair) {
        setNotice(`已完成局部回修：A 案 ${res.variant_a.status}（${res.variant_a.repair_rounds_used} 轮），B 案 ${res.variant_b.status}（${res.variant_b.repair_rounds_used} 轮）。`);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "体块推演失败");
    } finally {
      setBusy("");
    }
  };

  const handleAiPropose = async () => {
    if (!parcelRef) return;
    setBusy("DeepSeek 生成无坐标参数方案");
    setError("");
    setNotice("");
    try {
      const res = await proposeS4MassingAi({
        project_id: project.project,
        parcel_ref: parcelRef,
        conditions: buildConditions(),
        design_goal: designGoal,
        auto_repair: true,
        max_repair_rounds: 2,
        allow_remote_summary: allowRemote,
        public_data_confirmed: publicConfirmed,
      });
      setComparison(res);
      setVarA(res.variant_a.params);
      setVarB(res.variant_b.params);
      setSelectedRef("");
      setViewMode("A");
      onComparisonChange?.(res, "A");
      setNotice("DeepSeek 参数已生成并通过本地几何与控规校验（零坐标验证通过）。");
    } catch (e) {
      setError(e instanceof Error ? e.message : "DeepSeek 体块建议失败");
    } finally {
      setBusy("");
    }
  };

  const handleWhiteModel = async () => {
    if (!comparison) return;
    const activeVariant = viewMode === "B" ? comparison.variant_b : comparison.variant_a;
    setBusy("渲染 2.5D 建筑白模预览");
    setError("");
    try {
      const blob = await renderS4WhiteModelBlob({
        project_id: project.project,
        parcel_ref: comparison.parcel_ref,
        massing_fc: activeVariant.features,
        mode: "white_model",
        view_preset: "birdseye_sw",
        width: 720,
        height: 480,
      });
      if (whiteModelUrl) URL.revokeObjectURL(whiteModelUrl);
      setWhiteModelUrl(URL.createObjectURL(blob));
      setNotice(`已生成方案 ${activeVariant.variant_id} 建筑白模预览（仅内存叠合，未写现状库）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "白模预览生成失败");
    } finally {
      setBusy("");
    }
  };

  const handleSave = async (chosen: "A" | "B") => {
    if (!comparison) return;
    setBusy(`另存方案 ${chosen} 至方案树`);
    setError("");
    try {
      const saved = await saveS4Study({
        project_id: project.project,
        parcel_ref: comparison.parcel_ref,
        parcel_name: comparison.parcel_name,
        origin: comparison.ai_meta ? "ai_edited" : "human",
        selected_variant: chosen,
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
        conditions: comparison.conditions,
        comparison,
        register_tree: true,
      });
      onComparisonChange?.(comparison, chosen);
      setNotice(`已保存体块研究 ${saved.study_id} 并登记至方案树（未改现状底图）。`);
      onTreeUpdated?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存体块方案失败");
    } finally {
      setBusy("");
    }
  };

  const updateParam = (which: "A" | "B", patch: Partial<S4MassingParams>) => {
    if (which === "A") setVarA((prev) => ({ ...prev, ...patch }));
    else setVarB((prev) => ({ ...prev, ...patch }));
  };

  return (
    <div className="flex flex-col gap-2.5 text-[11px]">
      <div className={section}>
        <div className="flex items-center justify-between">
          <span className="font-semibold text-slate-900">S4 参数化体块与控规指标推敲</span>
          <span className="text-[10px] text-slate-500">保护锁区 {protectedCount} 处</span>
        </div>
        <p className={hint}>模型仅输出布局类型与参数（零坐标）；3D 体块由本地引擎在退线与保护锁区内生成，现状库只读。</p>

        <div className="mt-1.5 flex items-end gap-1.5">
          <label className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="text-[10px] text-slate-600">推敲地块</span>
            <select
              aria-label="选择体块推敲地块"
              className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px]"
              value={parcelRef}
              onChange={(e) => handleParcelChange(e.currentTarget.value)}
            >
              {parcels.length === 0 && <option value="">当前工程暂无可用地块</option>}
              {parcels.map((p) => (
                <option key={p.parcel_ref} value={p.parcel_ref}>
                  {p.name} ({Math.round(p.area_m2)} m²)
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className={button}
            disabled={!parcelRef && !comparison}
            onClick={handleLocateParcel}
          >
            <Crosshair size={12} /> 定位地块
          </button>
        </div>

        <div className="mt-2 grid grid-cols-3 gap-1.5">
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] text-slate-500">容积率上限</span>
            <input className="rounded border border-slate-300 px-1.5 py-0.5" value={maxFar} onChange={(e) => { const v = e.currentTarget.value; setMaxFar(v); }} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] text-slate-500">建筑密度上限(%)</span>
            <input className="rounded border border-slate-300 px-1.5 py-0.5" value={maxDensity} onChange={(e) => { const v = e.currentTarget.value; setMaxDensity(v); }} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] text-slate-500">绿地率下限(%)</span>
            <input className="rounded border border-slate-300 px-1.5 py-0.5" value={minGreen} onChange={(e) => { const v = e.currentTarget.value; setMinGreen(v); }} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] text-slate-500">建筑限高(m)</span>
            <input className="rounded border border-slate-300 px-1.5 py-0.5" value={maxHeight} onChange={(e) => { const v = e.currentTarget.value; setMaxHeight(v); }} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] text-slate-500">最小退线(m)</span>
            <input className="rounded border border-slate-300 px-1.5 py-0.5" value={minSetback} onChange={(e) => { const v = e.currentTarget.value; setMinSetback(v); }} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] text-slate-500">片区总建面(选填)</span>
            <input className="rounded border border-slate-300 px-1.5 py-0.5" placeholder="缺则标不足" value={siteTotalGfa} onChange={(e) => { const v = e.currentTarget.value; setSiteTotalGfa(v); }} />
          </label>
        </div>

        <div className="mt-1.5 flex items-center gap-2">
          <label className="flex items-center gap-1 text-[10px] text-slate-600">
            <input type="checkbox" checked={assumeDemo} onChange={(e) => { const c = e.currentTarget.checked; setAssumeDemo(c); }} />
            计入拆除假设
          </label>
          {assumeDemo && (
            <input
              className="flex-1 rounded border border-slate-300 px-1.5 py-0.5 text-[10px]"
              placeholder="地块现状建面 m²"
              value={parcelExistingGfa}
              onChange={(e) => { const v = e.currentTarget.value; setParcelExistingGfa(v); }}
            />
          )}
        </div>
      </div>

      {/* Variant A / B parameter editors */}
      <div className={section}>
        <div className="grid grid-cols-2 gap-2">
          {([["A", varA], ["B", varB]] as const).map(([label, v]) => (
            <div key={label} className="rounded-lg border border-slate-200 bg-white/80 p-2">
              <div className="font-semibold text-slate-800">方案 {label} 参数</div>
              <select
                aria-label={`方案 ${label} 布局类型`}
                className="mt-1 w-full rounded border border-slate-300 px-1 py-0.5 text-[10px]"
                value={v.layout_type}
                onChange={(e) => {
                  const val = e.currentTarget.value as MassingLayoutType;
                  updateParam(label, { layout_type: val });
                }}
              >
                {(Object.keys(LAYOUT_LABELS) as MassingLayoutType[]).map((k) => (
                  <option key={k} value={k}>{LAYOUT_LABELS[k]}</option>
                ))}
              </select>
              <div className="mt-1 grid grid-cols-2 gap-1 text-[10px]">
                <label>退线m
                  <input type="number" className="w-full rounded border border-slate-300 px-1" value={v.setback_m}
                    onChange={(e) => { const n = Number(e.currentTarget.value); if (Number.isFinite(n)) updateParam(label, { setback_m: n }); }} />
                </label>
                <label>高区层数
                  <input type="number" className="w-full rounded border border-slate-300 px-1" value={v.stepped_high_floors}
                    onChange={(e) => { const n = Number(e.currentTarget.value); if (Number.isFinite(n)) updateParam(label, { stepped_high_floors: Math.max(1, Math.round(n)) }); }} />
                </label>
                <label>主体层数
                  <input type="number" className="w-full rounded border border-slate-300 px-1" value={v.main_floors}
                    onChange={(e) => { const n = Number(e.currentTarget.value); if (Number.isFinite(n)) updateParam(label, { main_floors: Math.max(1, Math.round(n)) }); }} />
                </label>
                <label>覆盖率%
                  <input type="number" className="w-full rounded border border-slate-300 px-1" value={v.coverage_target_pct}
                    onChange={(e) => { const n = Number(e.currentTarget.value); if (Number.isFinite(n)) updateParam(label, { coverage_target_pct: n }); }} />
                </label>
                <label>朝向角°
                  <input
                    type="number"
                    aria-label={`方案 ${label} 朝向角`}
                    min={-180}
                    max={180}
                    step={5}
                    className="w-full rounded border border-slate-300 px-1"
                    value={v.orientation_deg}
                    onChange={(e) => {
                      const n = Number(e.currentTarget.value);
                      if (Number.isFinite(n)) updateParam(label, { orientation_deg: Math.max(-180, Math.min(180, n)) });
                    }}
                  />
                </label>
                <label>裙房层数
                  <input
                    type="number"
                    aria-label={`方案 ${label} 裙房层数`}
                    min={0}
                    max={6}
                    step={1}
                    className="w-full rounded border border-slate-300 px-1"
                    value={v.podium_floors}
                    onChange={(e) => {
                      const n = Number(e.currentTarget.value);
                      if (Number.isFinite(n)) updateParam(label, { podium_floors: Math.max(0, Math.min(6, Math.round(n))) });
                    }}
                  />
                </label>
              </div>
            </div>
          ))}
        </div>

        <div className={`${row} mt-2`}>
          <button type="button" className={primary} disabled={!parcelRef || !!busy} onClick={() => void handleEvaluate(false)}>
            生成 3D 体块并校核
          </button>
          <button type="button" className={button} disabled={!parcelRef || !!busy} onClick={() => void handleEvaluate(true)}>
            本地回修（≤2轮）
          </button>
        </div>

        <details className="mt-2 rounded-lg bg-slate-50 p-2">
          <summary className="cursor-pointer font-medium text-slate-700">DeepSeek 参数建议（可选 · 仅发脱敏面积与上限）</summary>
          <input
            className="mt-1.5 w-full rounded border border-slate-300 px-2 py-1 text-[11px]"
            value={designGoal}
            onChange={(e) => { const v = e.currentTarget.value; setDesignGoal(v); }}
          />
          <label className="mt-1 flex items-center gap-1.5 text-[10px]">
            <input type="checkbox" checked={allowRemote} onChange={(e) => { const c = e.currentTarget.checked; setAllowRemote(c); }} />
            同意发送脱敏地块规模与控规上限给 DeepSeek（零坐标）
          </label>
          <label className="mt-0.5 flex items-center gap-1.5 text-[10px]">
            <input type="checkbox" checked={publicConfirmed} onChange={(e) => { const c = e.currentTarget.checked; setPublicConfirmed(c); }} />
            确认不含涉密资料
          </label>
          <button type="button" className={`${button} mt-1.5`} disabled={!parcelRef || !allowRemote || !publicConfirmed || !!busy} onClick={() => void handleAiPropose()}>
            AI 生成 A/B 参数并校核
          </button>
        </details>
      </div>

      {busy && <p className="text-blue-700" role="status">{busy}…</p>}
      {error && <p className="rounded-lg bg-rose-50 p-2 text-rose-800" role="alert">{error}</p>}
      {notice && <p className="rounded-lg bg-emerald-50 p-2 text-emerald-800" role="status">{notice}</p>}

      {comparison && (
        <div className={section}>
          <div className="flex items-center justify-between gap-1">
            <span className="font-semibold text-slate-900">同视角 3D 切换（零漂移）</span>
            <div className="flex gap-1" role="group" aria-label="3D 体块同视角切换">
              {(["base", "A", "B"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={viewMode === m}
                  className={`rounded px-2 py-0.5 text-[10px] font-medium ${viewMode === m ? "bg-blue-600 text-white" : "bg-slate-200 text-slate-700"}`}
                  onClick={() => {
                    setViewMode(m);
                    setSelectedRef("");
                    if (m === "A" || m === "B") onComparisonChange?.(comparison, m);
                  }}
                >
                  {m === "base" ? "现状" : `体块方案 ${m}`}
                </button>
              ))}
            </div>
          </div>

          {selectedDetail && (
            <div className={card} role="region" aria-label="选中体块详情">
              <div className="flex items-center justify-between gap-1">
                <span className="font-semibold text-slate-900">
                  已选对象：{selectedDetail.title}
                  {selectedDetail.variantId ? ` · 方案 ${selectedDetail.variantId}` : ""}
                </span>
                <button type="button" className={button + " !min-h-6 !px-1.5 text-[10px]"} onClick={() => setSelectedRef("")}>
                  清除选中
                </button>
              </div>
              <p className={hint}>编号：{selectedDetail.featureRef}</p>
              <div className="grid grid-cols-2 gap-1 text-[10px] text-slate-700">
                <span>顶高：{formatS4Metric(selectedDetail.heightM, " m", 1)}</span>
                <span>基底高程：{formatS4Metric(selectedDetail.baseHeightM, " m", 1)}</span>
                <span>层数：{formatS4Metric(selectedDetail.floors, " 层", 0)}</span>
                <span>退线：{formatS4Metric(selectedDetail.setbackM, " m", 1)}</span>
                <span>基底面积：{formatS4Metric(selectedDetail.footprintM2, " ㎡", 1)}</span>
                <span>建筑面积：{formatS4Metric(selectedDetail.gfaM2, " ㎡", 1)}</span>
              </div>
            </div>
          )}

          <table className="mt-2 w-full border-collapse text-[10px]">
            <thead>
              <tr className="border-b border-slate-200 text-left text-slate-500">
                <th className="py-1">指标</th>
                <th className="py-1">方案 A</th>
                <th className="py-1">方案 B</th>
              </tr>
            </thead>
            <tbody>
              {([
                ["容积率 FAR", "far", "", 2],
                ["建筑密度", "building_density_pct", "%", 1],
                ["绿地率", "green_ratio_pct", "%", 1],
                ["最大高度", "max_height_m", "m", 1],
                ["最小退线", "actual_min_setback_m", "m", 1],
                ["拆除占比", "demolition_ratio_pct", "%", 1],
              ] as const).map(([label, key, unit, d]) => {
                const vaVal = comparison.variant_a.metrics[key];
                const vbVal = comparison.variant_b.metrics[key];
                const la = metricLight(comparison.variant_a, key, vaVal);
                const lb = metricLight(comparison.variant_b, key, vbVal);
                return (
                  <tr key={key} className="border-b border-slate-100">
                    <td className="py-1 text-slate-700">{label}</td>
                    <td className="py-1">
                      <span className={`rounded px-1.5 py-0.5 ${LIGHT_CLASS[la]}`}>{formatS4Metric(vaVal, unit, d)}</span>
                    </td>
                    <td className="py-1">
                      <span className={`rounded px-1.5 py-0.5 ${LIGHT_CLASS[lb]}`}>{formatS4Metric(vbVal, unit, d)}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          {(comparison.variant_a.violations.length > 0 || comparison.variant_b.violations.length > 0) && (
            <div className="mt-2 rounded-lg bg-rose-50 p-2 text-rose-900">
              <div className="font-semibold">控规阻断提示</div>
              {[...comparison.variant_a.violations.map((v) => `A: ${v.message}`), ...comparison.variant_b.violations.map((v) => `B: ${v.message}`)].map((msg, i) => (
                <div key={i}>· {msg}</div>
              ))}
            </div>
          )}

          <div className={`${row} mt-2 flex-wrap`}>
            <button type="button" className={button} disabled={!!busy} onClick={() => void handleWhiteModel()}>
              联动 2.5D 白模预览
            </button>
            <button type="button" className={button} disabled={!!busy} onClick={() => void handleSave("A")}>
              保存 A 案入树
            </button>
            <button type="button" className={button} disabled={!!busy} onClick={() => void handleSave("B")}>
              保存 B 案入树
            </button>
          </div>

          {whiteModelUrl && (
            <div className="mt-2 overflow-hidden rounded-lg border border-slate-200 bg-white p-1.5">
              <div className="mb-1 text-[10px] font-medium text-slate-600">2.5D 建筑白模预览（方案 {viewMode === "B" ? "B" : "A"}）</div>
              <img src={whiteModelUrl} alt="S4 白模预览" className="w-full rounded" />
            </div>
          )}

          <p className={`${hint} mt-1.5`}>{comparison.disclaimer}</p>
        </div>
      )}
    </div>
  );
}
