import { useEffect, useState } from "react";
import { Compass, Play, Save, ShieldCheck } from "lucide-react";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { HarnessOverlay } from "./overlay";
import type { Project } from "./contract";
import {
  listSpatialOpLogs,
  listWorkingAnchors,
  runHumanSpatialOp,
  type SpatialOpLogItem,
  type SpatialOpName,
  type SpatialOpResult,
  type WorkingAnchor,
} from "./sp1Client";

interface Props {
  project: Project;
  active?: boolean;
  onOverlay: (value: HarnessOverlay | null) => void;
}

const OP_LABELS: Array<[SpatialOpName, string]> = [
  ["measure", "米制量算（面积 / 长度）"],
  ["buffer", "米制缓冲（Buffer）"],
  ["clip", "按研究红线裁剪（Clip）"],
  ["overlay", "叠置分析（交 / 并 / 差）"],
  ["dissolve", "按属性融合（Dissolve）"],
  ["spatial_join_nearest", "最近邻空间连接"],
  ["aggregate_stats", "分区统计聚合"],
  ["screen_crs", "坐标合法性筛查"],
];

export function SpatialToolboxPane({ project, active = true, onOverlay }: Props) {
  const [anchors, setAnchors] = useState<WorkingAnchor[]>([]);
  const [logs, setLogs] = useState<SpatialOpLogItem[]>([]);
  const [op, setOp] = useState<SpatialOpName>("measure");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [useBoundary, setUseBoundary] = useState(true);
  const [crs, setCrs] = useState<"EPSG:4326" | "EPSG:4490">("EPSG:4326");
  const [distanceM, setDistanceM] = useState("25");
  const [overlayHow, setOverlayHow] = useState<"intersection" | "union" | "difference">("intersection");
  const [dissolveField, setDissolveField] = useState("kind");
  const [maxJoinDist, setMaxJoinDist] = useState("50");
  const [saveLabel, setSaveLabel] = useState("");
  const [result, setResult] = useState<SpatialOpResult | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function refresh() {
    try {
      const [aRes, lRes] = await Promise.all([
        listWorkingAnchors(project.project),
        listSpatialOpLogs(project.project, 15),
      ]);
      setAnchors(aRes.items);
      setLogs(lRes.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取工作层或日志失败。");
    }
  }

  useEffect(() => {
    void refresh();
  }, [project.project]);

  useEffect(() => {
    if (!active) return;
    if (result?.features?.features?.length) {
      onOverlay({ data: result.features, selected: "", pick: () => {} });
    } else {
      onOverlay(null);
    }
    return () => onOverlay(null);
  }, [active, result, onOverlay]);

  function pickedFeatures() {
    return anchors
      .filter((a) => selectedIds.includes(a.anchor_id))
      .map((a) => ({
        type: "Feature",
        geometry: a.geometry,
        properties: { feature_ref: a.anchor_id, kind: a.kind, label: a.label, ...a.properties },
      }));
  }

  async function executeOp(saveAsAnchor: boolean) {
    setBusy(saveAsAnchor ? "计算并写入工作层" : "空间计算中");
    setError("");
    try {
      const feats = pickedFeatures();
      const params: Record<string, unknown> = { crs };
      if (op === "measure") {
        if (feats.length) params.geometries = feats;
        else params.use_project_boundary = true;
      } else if (op === "buffer") {
        if (!feats.length) throw Error("请至少勾选 1 个工作锚点执行缓冲。");
        params.geometries = feats;
        params.distance_m = Number(distanceM);
      } else if (op === "clip") {
        if (!feats.length) throw Error("请至少勾选 1 个工作锚点再按红线裁剪。");
        params.geometries = feats;
        params.use_project_boundary = true;
      } else if (op === "overlay") {
        if (feats.length < 1) throw Error("请至少勾选 1 个工作锚点（或 2 个锚点互做叠置）。");
        params.how = overlayHow;
        if (feats.length >= 2 && !useBoundary) {
          params.left_geometries = [feats[0]];
          params.right_geometries = feats.slice(1);
        } else {
          params.left_geometries = feats;
          params.use_project_boundary = true;
        }
      } else if (op === "dissolve") {
        if (!feats.length) throw Error("请勾选至少 1 个工作锚点执行融合。");
        params.features = feats;
        params.by_field = dissolveField.trim() || null;
      } else if (op === "spatial_join_nearest") {
        if (feats.length < 2) throw Error("请勾选至少 2 个工作锚点（首项作为源，其余作为目标）。");
        params.sources = [feats[0]];
        params.targets = feats.slice(1);
        params.max_distance_m = Number(maxJoinDist);
      } else if (op === "aggregate_stats") {
        const zones = feats.filter((f) => f.geometry.type === "Polygon" || f.geometry.type === "MultiPolygon");
        const others = feats.filter((f) => !zones.includes(f));
        if (!zones.length) throw Error("请勾选至少 1 个面状工作锚点作为统计分区。");
        params.zones = zones;
        params.features = others.length ? others : feats;
      } else if (op === "screen_crs") {
        if (!feats.length) throw Error("请勾选至少 1 个工作锚点进行坐标合法性筛查。");
        params.features = feats;
      }

      const res = await runHumanSpatialOp({
        project_id: project.project,
        op,
        params,
        triggered_by: "human",
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
        save_as_anchor: saveAsAnchor,
        save_anchor_label: saveLabel.trim() || undefined,
      });
      setResult(res);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "空间算子执行失败。");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex items-center gap-1.5 rounded-xl bg-emerald-50/90 px-2.5 py-1.5 text-[11px] text-emerald-900">
        <ShieldCheck size={13} className="shrink-0" />
        <span>人工空间工具箱（spatial_ops）· 仅限人工触发，模型无直接调用权，绝不修改现状底图。</span>
      </div>

      {error && (
        <p role="alert" className="rounded-xl bg-rose-50 p-2 text-rose-800">
          {error}
        </p>
      )}

      <div className={card}>
        <label className="block space-y-1">
          <span>选择空间算子</span>
          <select aria-label="选择空间算子" className={input} value={op} onChange={(e) => { setOp(e.currentTarget.value as SpatialOpName); setResult(null); }}>
            {OP_LABELS.map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <div className="grid grid-cols-2 gap-2">
          <label className="block space-y-1">
            <span>源坐标系</span>
            <select aria-label="源坐标系" className={input} value={crs} onChange={(e) => setCrs(e.currentTarget.value as "EPSG:4326" | "EPSG:4490")}>
              <option value="EPSG:4326">WGS84 (EPSG:4326)</option>
              <option value="EPSG:4490">CGCS2000 (EPSG:4490)</option>
            </select>
          </label>
          {op === "buffer" && (
            <label className="block space-y-1">
              <span>缓冲半径 (m)</span>
              <input className={input} type="number" min={1} max={2000} value={distanceM} onChange={(e) => setDistanceM(e.currentTarget.value)} />
            </label>
          )}
          {op === "overlay" && (
            <label className="block space-y-1">
              <span>叠置方式</span>
              <select className={input} value={overlayHow} onChange={(e) => setOverlayHow(e.currentTarget.value as "intersection" | "union" | "difference")}>
                <option value="intersection">求交 (Intersection)</option>
                <option value="union">合并 (Union)</option>
                <option value="difference">差集 (Difference)</option>
              </select>
            </label>
          )}
          {op === "dissolve" && (
            <label className="block space-y-1">
              <span>融合分组字段</span>
              <input className={input} placeholder="留空则全局融合" value={dissolveField} onChange={(e) => setDissolveField(e.currentTarget.value)} />
            </label>
          )}
          {op === "spatial_join_nearest" && (
            <label className="block space-y-1">
              <span>最大匹配距离 (m)</span>
              <input className={input} type="number" min={1} max={2000} value={maxJoinDist} onChange={(e) => setMaxJoinDist(e.currentTarget.value)} />
            </label>
          )}
        </div>

        {(op === "measure" || op === "overlay") && (
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={useBoundary} onChange={(e) => setUseBoundary(e.currentTarget.checked)} />
            {op === "measure" ? "未勾选锚点时自动量算当前研究红线" : "以当前研究红线作为右侧叠置面"}
          </label>
        )}

        <div className="space-y-1">
          <div className="flex items-center justify-between">
            <span className="font-medium">参与计算的工作锚点（已选 {selectedIds.length}）</span>
            {anchors.length > 0 && (
              <button
                type="button"
                className={button}
                onClick={() => setSelectedIds(selectedIds.length === anchors.length ? [] : anchors.map((a) => a.anchor_id))}
              >
                {selectedIds.length === anchors.length ? "清空" : "全选"}
              </button>
            )}
          </div>
          {anchors.length === 0 ? (
            <p className={hint}>暂无工作锚点，可在「轻编辑」绘制后再计算（量算可直接测研究红线）。</p>
          ) : (
            <div className="max-h-28 space-y-1 overflow-y-auto">
              {anchors.map((a) => (
                <label key={a.anchor_id} className="flex items-center gap-1.5 rounded bg-white/80 px-2 py-1">
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(a.anchor_id)}
                    onChange={(e) => {
                      const checked = e.currentTarget.checked;
                      setSelectedIds((prev) => (checked ? [...prev, a.anchor_id] : prev.filter((x) => x !== a.anchor_id)));
                    }}
                  />
                  <span className="truncate">
                    {a.label}（{a.geometry.type}）
                  </span>
                </label>
              ))}
            </div>
          )}
        </div>

        <label className="block space-y-1">
          <span>保存结果名称（选填）</span>
          <input className={input} maxLength={80} placeholder="如：入口25m缓冲区" value={saveLabel} onChange={(e) => setSaveLabel(e.currentTarget.value)} />
        </label>

        <div className={row}>
          <button type="button" className={primary + " flex-1"} disabled={!!busy} onClick={() => void executeOp(false)}>
            <Play size={12} className="mr-1" /> {busy || "执行计算并预览"}
          </button>
          <button
            type="button"
            className={button}
            disabled={!!busy || !["buffer", "clip", "overlay", "dissolve"].includes(op)}
            onClick={() => void executeOp(true)}
          >
            <Save size={12} /> 存至工作层
          </button>
        </div>
      </div>

      {result && (
        <div className={card} role="status">
          <div className="flex items-center justify-between font-semibold">
            <span className="flex items-center gap-1">
              <Compass size={13} /> 确定性计算回执 · {result.status}
            </span>
            <span className={hint}>{result.analysis_crs || crs}</span>
          </div>
          {result.total_area_m2 !== undefined && <p>总面积：{result.total_area_m2.toLocaleString()} ㎡</p>}
          {result.total_length_m !== undefined && result.total_length_m > 0 && <p>总长度：{result.total_length_m.toLocaleString()} m</p>}
          {result.coverage && (
            <p>
              匹配覆盖：{result.coverage.matched}/{result.coverage.total}（排除 {result.coverage.excluded}）
            </p>
          )}
          {result.zones && result.zones.length > 0 && (
            <ul className="space-y-0.5 text-[11px]">
              {result.zones.map((z, i) => (
                <li key={i}>
                  {String(z.zone_ref)} · 要素 {String(z.feature_count)} · 面积 {String(z.zone_area_m2)} ㎡
                </li>
              ))}
            </ul>
          )}
          {result.issues && result.issues.length > 0 && <p className="text-rose-700">告警：{result.issues.join("、")}</p>}
          {result.saved_anchor_id && <p className="text-emerald-700">已保存至工作锚点：{result.saved_anchor_id}</p>}
          <p className={hint}>算子版本：{result.operator_rev ?? "sp1.0"} · 容差：{result.tolerance_m ?? 0.01} m</p>
        </div>
      )}

      {logs.length > 0 && (
        <details className={section}>
          <summary className="cursor-pointer font-semibold">最近工具箱记录（{logs.length}）</summary>
          <ul className="mt-1 space-y-1 text-[11px]">
            {logs.map((l) => (
              <li key={l.op_id} className="rounded bg-white/75 px-2 py-1">
                <b>{l.op_name}</b> · {l.status} · {l.analysis_crs || "-"}
                {l.saved_anchor_id ? ` · 存为 ${l.saved_anchor_id}` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
