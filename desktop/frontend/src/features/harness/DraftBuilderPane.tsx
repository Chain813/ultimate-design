import { useEffect, useState } from "react";
import { CheckCircle2, FileCheck2, RefreshCw, ShieldAlert } from "lucide-react";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import type { GeoJsonFeature } from "../../types/api";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { HarnessOverlay } from "./overlay";
import type { Project } from "./contract";
import {
  compileR0Draft,
  compileR1Draft,
  extractProjectDraft,
  type ProjectDraft,
} from "./sp1Client";

interface Props {
  project: Project;
  active?: boolean;
  onOverlay: (value: HarnessOverlay | null) => void;
  onApplyR0SiteData: (label: string, siteData: object) => void;
  onApplyR1Survey: (name: string, survey: object) => void;
}

const GAP_LABELS: Record<string, string> = {
  NO_BUILDINGS_IN_BOUNDARY: "红线内暂无建筑图层",
  NO_ROADS_IN_BOUNDARY: "红线内暂无道路图层",
  NO_CANDIDATE_SITES: "红线内暂无可用候选地块或工作锚点（可先去「轻编辑」绘制院落/空地）",
  MISSING_REUSE_CANDIDATE: "缺少存量利用（reuse）候选对象",
  MISSING_NEW_CANDIDATE: "缺少新增服务点（new）候选对象",
};

export function DraftBuilderPane({ project, active = true, onOverlay, onApplyR0SiteData, onApplyR1Survey }: Props) {
  const [draft, setDraft] = useState<ProjectDraft | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [sourceRef, setSourceRef] = useState("现场踏勘与底图核实");
  const [sourceDate, setSourceDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [humanVerified, setHumanVerified] = useState(false);

  // Per-item review maps
  const [bldgReview, setBldgReview] = useState<Record<string, { checked: boolean; status: "clear" | "protected" }>>({});
  const [anchorChecked, setAnchorChecked] = useState<Record<string, boolean>>({});
  const [edgeChecked, setEdgeChecked] = useState<Record<string, boolean>>({});
  const [facChecked, setFacChecked] = useState<Record<string, boolean>>({});
  const [origChecked, setOrigChecked] = useState<Record<string, boolean>>({});
  const [candReview, setCandReview] = useState<Record<string, { allowed: boolean; mode: "reuse" | "new" }>>({});

  const ready = Number.isInteger(project.version) && !!project.boundaryRevision;

  useEffect(() => {
    if (!active) return;
    if (!draft) {
      onOverlay(null);
      return;
    }
    const feats: GeoJsonFeature[] = [];
    if (draft.boundary?.coordinates) {
      feats.push({ type: "Feature", geometry: draft.boundary as GeoJsonFeature["geometry"], properties: { kind: "boundary" } });
    }
    for (const b of draft.r0_draft.buildings) {
      feats.push({
        type: "Feature",
        geometry: b.geometry as GeoJsonFeature["geometry"],
        properties: {
          feature_ref: b.feature_ref,
          kind: "building",
          op: bldgReview[b.feature_ref]?.checked ? "repair" : "needs_verification",
          status: bldgReview[b.feature_ref]?.checked ? "ok" : "insufficient_data",
        },
      });
    }
    for (const a of draft.r0_draft.anchors) {
      feats.push({
        type: "Feature",
        geometry: a.geometry as GeoJsonFeature["geometry"],
        properties: {
          feature_ref: a.feature_ref,
          kind: a.kind,
          op: anchorChecked[a.feature_ref] ? "open_existing_gate" : "needs_verification",
          status: anchorChecked[a.feature_ref] ? "ok" : "insufficient_data",
        },
      });
    }
    for (const e of draft.r0_draft.walk_network.edges) {
      feats.push({
        type: "Feature",
        geometry: e.geometry as GeoJsonFeature["geometry"],
        properties: {
          feature_ref: e.edge_ref,
          kind: "road",
          priority: !!edgeChecked[e.edge_ref],
          status: edgeChecked[e.edge_ref] ? "ok" : "insufficient_data",
        },
      });
    }
    onOverlay({ data: { type: "FeatureCollection", features: feats }, selected: "", pick: () => {} });
    return () => onOverlay(null);
  }, [active, draft, bldgReview, anchorChecked, edgeChecked, onOverlay]);

  async function handleExtract() {
    if (!ready) return;
    setBusy("抽取当前底图草案");
    setError("");
    setNotice("");
    setHumanVerified(false);
    try {
      const res = await extractProjectDraft({
        project_id: project.project,
        project_version: project.version!,
        boundary_revision: project.boundaryRevision!,
      });
      setDraft(res);
      const bm: Record<string, { checked: boolean; status: "clear" | "protected" }> = {};
      for (const b of res.r0_draft.buildings) {
        bm[b.feature_ref] = { checked: false, status: b.is_historical_hint ? "protected" : "clear" };
      }
      setBldgReview(bm);
      setAnchorChecked(Object.fromEntries(res.r0_draft.anchors.map((a) => [a.feature_ref, false])));
      setEdgeChecked(Object.fromEntries(res.r0_draft.walk_network.edges.map((e) => [e.edge_ref, false])));
      setFacChecked(Object.fromEntries(res.r1_draft.facilities.map((f) => [f.ref, false])));
      setOrigChecked(Object.fromEntries(res.r1_draft.origins.map((o) => [o.ref, false])));
      setCandReview(Object.fromEntries(res.r1_draft.candidates.map((c) => [c.ref, { allowed: false, mode: c.mode }])));
      setNotice("已从只读现状底图和工作锚点抽取草案；全部对象默认待核实，请勾选已确认项。");
    } catch (e) {
      setError(e instanceof Error ? e.message : "草案抽取失败。");
    } finally {
      setBusy("");
    }
  }

  async function handleCompileR0() {
    if (!draft || !ready) return;
    setBusy("编译 R0 现场资料");
    setError("");
    setNotice("");
    try {
      const buildings = Object.entries(bldgReview)
        .filter(([, v]) => v.checked)
        .map(([ref, v]) => ({
          feature_ref: ref,
          verified: true,
          protection_status: v.status,
          evidence_source: sourceRef.trim(),
        }));
      const anchors = Object.entries(anchorChecked)
        .filter(([, ok]) => ok)
        .map(([ref]) => ({
          feature_ref: ref,
          include: true,
          verified: true,
          access: "open",
          open_conditions: "always",
        }));
      const edges = Object.entries(edgeChecked)
        .filter(([, ok]) => ok)
        .map(([ref]) => ({
          edge_ref: ref,
          access_status: "verified",
          open_conditions: "always",
        }));
      const res = await compileR0Draft({
        project_id: project.project,
        project_version: project.version!,
        boundary_revision: project.boundaryRevision!,
        review: {
          human_verified: humanVerified,
          source_ref: sourceRef.trim(),
          buildings,
          anchors,
          edges,
          include_walk_network: anchors.length > 0 || edges.length > 0,
        },
      });
      setNotice(res.validation_note);
      onApplyR0SiteData(`已核验草案 · ${sourceRef.trim()}`, res.site_data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "R0 编译未通过。");
    } finally {
      setBusy("");
    }
  }

  async function handleCompileR1() {
    if (!draft || !ready) return;
    setBusy("编译 15 分钟生活圈资料");
    setError("");
    setNotice("");
    try {
      const edges = Object.entries(edgeChecked)
        .filter(([, ok]) => ok)
        .map(([ref]) => ({ edge_ref: ref, access_status: "verified", open_conditions: "always" }));
      const facilities = Object.entries(facChecked)
        .filter(([, ok]) => ok)
        .map(([ref]) => ({ ref, verified: true, open_conditions: "always" }));
      const origins = Object.entries(origChecked)
        .filter(([, ok]) => ok)
        .map(([ref]) => ({ ref, verified: true }));
      const candidates = Object.entries(candReview)
        .filter(([, v]) => v.allowed)
        .map(([ref, v]) => ({ ref, mode: v.mode, allowed: true }));
      const res = await compileR1Draft({
        project_id: project.project,
        project_version: project.version!,
        boundary_revision: project.boundaryRevision!,
        review: {
          human_verified: humanVerified,
          source_label: sourceRef.trim(),
          source_date: sourceDate,
          edges,
          facilities,
          origins,
          candidates,
        },
      });
      const eligible = Number((res.inventory as { eligible_candidates?: number }).eligible_candidates ?? 0);
      setNotice(`已编译生活圈调查包（合格候选 ${eligible} 处），正在带入 15 分钟生活圈页签。`);
      onApplyR1Survey(`已核验草案_${sourceDate}.json`, res.survey);
    } catch (e) {
      setError(e instanceof Error ? e.message : "R1 编译未通过。");
    } finally {
      setBusy("");
    }
  }

  const verifiedBldgCount = Object.values(bldgReview).filter((x) => x.checked).length;
  const verifiedEdgeCount = Object.values(edgeChecked).filter(Boolean).length;
  const verifiedAnchorCount = Object.values(anchorChecked).filter(Boolean).length;
  const verifiedCandCount = Object.values(candReview).filter((x) => x.allowed).length;

  return (
    <div className="flex flex-col gap-2.5">
      <div className={card}>
        <div className="flex items-center justify-between gap-2">
          <span className="font-semibold text-slate-900">真项目一键进场</span>
          <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[10px] text-slate-700">现状只读抽取</span>
        </div>
        <p className={hint}>
          从当前已保存的研究红线、项目底图（建筑/道路/地块/POI）及站内工作锚点自动生成待核实草案，告别手写调查 JSON。未勾选对象绝不会自动升级为已核实证据。
        </p>
        {!ready && (
          <ActionableBlockerCard
            severity="warning"
            compact
            title="需先保存研究红线"
            message="请先在地图上绘制或导入并保存本项目研究红线，即可一键从只读现状底图抽取待核实草案。"
            actions={[
              { kind: "open_redline_drawer", label: "绘制红线", primary: true },
              { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
            ]}
          />
        )}
        <button type="button" className={primary} disabled={!ready || !!busy} onClick={() => void handleExtract()}>
          <RefreshCw size={13} className="mr-1" />
          {busy || (draft ? "重新抽取当前底图草案" : "从当前底图抽取待核实草案")}
        </button>
      </div>

      {error && (
        <p role="alert" className="rounded-xl bg-rose-50 p-2 text-rose-800">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="rounded-xl bg-blue-50 p-2 text-blue-900">
          {notice}
        </p>
      )}

      {draft && (
        <>
          <div className={card}>
            <div className="flex items-center gap-1.5 font-semibold">
              {draft.crs_screen.status === "ok" ? (
                <CheckCircle2 size={14} className="text-emerald-600" />
              ) : (
                <ShieldAlert size={14} className="text-rose-600" />
              )}
              <span>坐标与底图筛查 · {draft.analysis_crs}</span>
            </div>
            <p className={hint}>
              建筑 {draft.r0_draft.buildings.length} · 路段 {draft.r0_draft.walk_network.edges.length} · 锚点{" "}
              {draft.r0_draft.anchors.length} · 生活圈候选 {draft.r1_draft.candidates.length} · 设施{" "}
              {draft.r1_draft.facilities.length}
            </p>
            {draft.crs_screen.issues.length > 0 && (
              <p className="text-rose-700">坐标异常：{draft.crs_screen.issues.join("、")}（{draft.crs_screen.notice}）</p>
            )}
            {draft.gaps.length > 0 && (
              <ul className="list-disc pl-4 text-[11px] text-amber-800">
                {draft.gaps.map((g) => (
                  <li key={g}>{GAP_LABELS[g] ?? g}</li>
                ))}
              </ul>
            )}
          </div>

          <div className={card}>
            <label className="block space-y-1">
              <span>核实来源说明（必填）</span>
              <input className={input} maxLength={120} value={sourceRef} onChange={(e) => setSourceRef(e.currentTarget.value)} />
            </label>
            <label className="block space-y-1">
              <span>调查日期</span>
              <input className={input} type="date" value={sourceDate} onChange={(e) => setSourceDate(e.currentTarget.value)} />
            </label>
          </div>

          {draft.r0_draft.buildings.length > 0 && (
            <details className={section} open>
              <summary className="cursor-pointer font-semibold">
                1. 建筑保护与现状核验（已确认 {verifiedBldgCount}/{draft.r0_draft.buildings.length}）
              </summary>
              <div className="max-h-36 space-y-1 overflow-y-auto pt-1">
                {draft.r0_draft.buildings.map((b) => {
                  const st = bldgReview[b.feature_ref] ?? { checked: false, status: "clear" as const };
                  return (
                    <div key={b.feature_ref} className="flex items-center justify-between gap-1 rounded-lg bg-white/80 px-2 py-1">
                      <label className="flex items-center gap-1.5 min-w-0 flex-1">
                        <input
                          type="checkbox"
                          disabled={b.locked}
                          checked={st.checked}
                          onChange={(e) => {
                            const checked = e.currentTarget.checked;
                            setBldgReview((prev) => ({
                              ...prev,
                              [b.feature_ref]: { ...st, checked },
                            }));
                          }}
                        />
                        <span className="truncate">
                          {b.label}（{b.area_m2} ㎡{b.crosses_boundary ? " · 跨红线锁定" : ""}）
                        </span>
                      </label>
                      {!b.locked && (
                        <select
                          aria-label={`保护状态 ${b.label}`}
                          className="rounded border border-slate-300 bg-white px-1 py-0.5 text-[11px]"
                          value={st.status}
                          onChange={(e) => {
                            const status = e.currentTarget.value as "clear" | "protected";
                            setBldgReview((prev) => ({
                              ...prev,
                              [b.feature_ref]: { ...st, status },
                            }));
                          }}
                        >
                          <option value="clear">核实非保护</option>
                          <option value="protected">受保护锁定</option>
                        </select>
                      )}
                    </div>
                  );
                })}
              </div>
            </details>
          )}

          {draft.r0_draft.walk_network.edges.length > 0 && (
            <details className={section}>
              <summary className="cursor-pointer font-semibold">
                2. 步行路网通行核验（已确认 {verifiedEdgeCount}/{draft.r0_draft.walk_network.edges.length}）
              </summary>
              <div className={row}>
                <button
                  type="button"
                  className={button}
                  onClick={() =>
                    setEdgeChecked(Object.fromEntries(draft.r0_draft.walk_network.edges.map((e) => [e.edge_ref, true])))
                  }
                >
                  全部标为已核验可通行
                </button>
                <button
                  type="button"
                  className={button}
                  onClick={() =>
                    setEdgeChecked(Object.fromEntries(draft.r0_draft.walk_network.edges.map((e) => [e.edge_ref, false])))
                  }
                >
                  清空勾选
                </button>
              </div>
              <div className="max-h-32 space-y-1 overflow-y-auto pt-1">
                {draft.r0_draft.walk_network.edges.map((e) => (
                  <label key={e.edge_ref} className="flex items-center gap-1.5 rounded-lg bg-white/80 px-2 py-1">
                    <input
                      type="checkbox"
                      checked={!!edgeChecked[e.edge_ref]}
                      onChange={(ev) => {
                        const checked = ev.currentTarget.checked;
                        setEdgeChecked((prev) => ({ ...prev, [e.edge_ref]: checked }));
                      }}
                    />
                    <span className="truncate">
                      {e.label}（{e.length_m} m）
                    </span>
                  </label>
                ))}
              </div>
            </details>
          )}

          {draft.r0_draft.anchors.length > 0 && (
            <details className={section}>
              <summary className="cursor-pointer font-semibold">
                3. 出入口与院落锚点（已确认 {verifiedAnchorCount}/{draft.r0_draft.anchors.length}）
              </summary>
              <div className="max-h-28 space-y-1 overflow-y-auto pt-1">
                {draft.r0_draft.anchors.map((a) => (
                  <label key={a.feature_ref} className="flex items-center gap-1.5 rounded-lg bg-white/80 px-2 py-1">
                    <input
                      type="checkbox"
                      checked={!!anchorChecked[a.feature_ref]}
                      onChange={(ev) => {
                        const checked = ev.currentTarget.checked;
                        setAnchorChecked((prev) => ({ ...prev, [a.feature_ref]: checked }));
                      }}
                    />
                    <span className="truncate">
                      {a.label}（{a.kind} · {a.source_layer}）
                    </span>
                  </label>
                ))}
              </div>
            </details>
          )}

          {draft.r1_draft.candidates.length > 0 && (
            <details className={section}>
              <summary className="cursor-pointer font-semibold">
                4. 生活圈候选地与设施（候选已确认 {verifiedCandCount}/{draft.r1_draft.candidates.length}）
              </summary>
              <div className={row}>
                <button
                  type="button"
                  className={button}
                  onClick={() => {
                    setCandReview(Object.fromEntries(draft.r1_draft.candidates.map((c) => [c.ref, { allowed: true, mode: c.mode }])));
                    setFacChecked(Object.fromEntries(draft.r1_draft.facilities.map((f) => [f.ref, true])));
                    setOrigChecked(Object.fromEntries(draft.r1_draft.origins.map((o) => [o.ref, true])));
                  }}
                >
                  全部确认候选/设施/样点
                </button>
              </div>
              <div className="max-h-32 space-y-1 overflow-y-auto pt-1">
                {draft.r1_draft.candidates.map((c) => {
                  const st = candReview[c.ref] ?? { allowed: false, mode: c.mode };
                  return (
                    <div key={c.ref} className="flex items-center justify-between gap-1 rounded-lg bg-white/80 px-2 py-1">
                      <label className="flex items-center gap-1.5 min-w-0 flex-1">
                        <input
                          type="checkbox"
                          checked={st.allowed}
                          onChange={(e) => {
                            const allowed = e.currentTarget.checked;
                            setCandReview((prev) => ({ ...prev, [c.ref]: { ...st, allowed } }));
                          }}
                        />
                        <span className="truncate">
                          {c.label}（{c.area_m2} ㎡ · 接入 {c.proposed_walk_m}m）
                        </span>
                      </label>
                      <select
                        aria-label={`候选模式 ${c.label}`}
                        className="rounded border border-slate-300 bg-white px-1 py-0.5 text-[11px]"
                        value={st.mode}
                        onChange={(e) => {
                          const mode = e.currentTarget.value as "reuse" | "new";
                          setCandReview((prev) => ({ ...prev, [c.ref]: { ...st, mode } }));
                        }}
                      >
                        <option value="reuse">存量利用</option>
                        <option value="new">新增服务点</option>
                      </select>
                    </div>
                  );
                })}
              </div>
            </details>
          )}

          <div className={section}>
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5 size-4 shrink-0 accent-blue-600"
                checked={humanVerified}
                onChange={(e) => setHumanVerified(e.currentTarget.checked)}
              />
              <span>我已人工核验所勾选对象的权属、保护、开放状态及来源，确认仅将核实项带入推演。</span>
            </label>
            <div className={row}>
              <button
                type="button"
                className={primary + " flex-1"}
                disabled={!humanVerified || !sourceRef.trim() || !!busy}
                onClick={() => void handleCompileR0()}
              >
                <FileCheck2 size={13} className="mr-1" />
                编译并带入拆改留 (R0)
              </button>
              <button
                type="button"
                className={button + " flex-1"}
                disabled={!humanVerified || !sourceRef.trim() || !!busy}
                onClick={() => void handleCompileR1()}
              >
                编译并带入生活圈 (R1)
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
