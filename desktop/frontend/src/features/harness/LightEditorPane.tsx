import { useEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibre, MapMouseEvent } from "maplibre-gl";
import { Lock, Magnet, Merge, PenTool, Redo2, Scissors, Trash2, Undo2 } from "lucide-react";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { HarnessOverlay } from "./overlay";
import { harnessLayerIds } from "./nativeOverlay";
import type { Project } from "./contract";
import {
  ANCHOR_KIND_LABELS,
  anchorsToOverlayCollection,
  buildAnchorGeometry,
  drawModeForAnchorKind,
  executeSafePolygonSplit,
  extractEditableVertices,
  moveVertexInGeometry,
  resolveVertexClickAction,
  snapPointLocally,
  type Coord,
} from "./lightEditMath";
import {
  createWorkingAnchor,
  deleteWorkingAnchor,
  listWorkingAnchors,
  redoWorkingAnchors,
  runHumanSpatialOp,
  snapWorkingGeometry,
  undoWorkingAnchors,
  updateWorkingAnchor,
  type AnchorKind,
  type AnchorStateEnvelope,
  type SnapLayer,
  type WorkingAnchor,
} from "./sp1Client";

interface Props {
  project: Project;
  map: MapLibre;
  active?: boolean;
  onOverlay: (value: HarnessOverlay | null) => void;
}

type ToolMode = "select" | "draw" | "vertex" | "split";

export function LightEditorPane({ project, map, active = true, onOverlay }: Props) {
  const [env, setEnv] = useState<AnchorStateEnvelope | null>(null);
  const [tool, setTool] = useState<ToolMode>("select");
  const [drawKind, setDrawKind] = useState<AnchorKind>("gate");
  const [drawLabel, setDrawLabel] = useState("");
  const [draftVertices, setDraftVertices] = useState<Coord[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [selectedMulti, setSelectedMulti] = useState<string[]>([]);
  const [editingVertexIdx, setEditingVertexIdx] = useState<number | null>(null);
  const [removeOriginalOnSplit, setRemoveOriginalOnSplit] = useState(false);
  const [filterKind, setFilterKind] = useState<string>("all");
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [snapTolM, setSnapTolM] = useState(5);
  const [snapLayers, setSnapLayers] = useState<SnapLayer[]>(["boundary", "roads", "buildings", "anchors"]);
  const [attrLabel, setAttrLabel] = useState("");
  const [attrAccess, setAttrAccess] = useState("unknown");
  const [attrHours, setAttrHours] = useState("");
  const [attrSource, setAttrSource] = useState("");
  const [attrVerified, setAttrVerified] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Synchronously tracks when the native overlay click handler just picked a vertex handle
  // in the current click tick, preventing the secondary map click listener from moving the old vertex.
  const vertexPickedThisTickRef = useRef(false);

  const anchors = env?.items ?? [];
  const selected = useMemo(() => anchors.find((a) => a.anchor_id === selectedId) ?? null, [anchors, selectedId]);
  const selectedVertices = useMemo(() => (selected ? extractEditableVertices(selected.geometry) : []), [selected]);
  const drawMode = tool === "split" ? "line" : drawModeForAnchorKind(drawKind);

  async function refresh() {
    setError("");
    try {
      const data = await listWorkingAnchors(project.project);
      setEnv(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "无法读取工作锚点层。");
    }
  }

  useEffect(() => {
    void refresh();
  }, [project.project]);

  useEffect(() => {
    if (!selected) return;
    setAttrLabel(selected.label);
    setAttrAccess(String(selected.properties?.access ?? "unknown"));
    setAttrHours(String(selected.properties?.open_conditions ?? ""));
    setAttrSource(String(selected.properties?.evidence_source ?? ""));
    setAttrVerified(selected.properties?.verified === true);
    setEditingVertexIdx(null);
  }, [selected?.anchor_id, selected?.updated_at]);

  // Overlay sync
  const overlayData = useMemo(
    () =>
      anchorsToOverlayCollection(anchors, {
        draftVertices,
        drawMode,
        selectedAnchorId: selectedId,
        editingVertexIndex: editingVertexIdx,
      }),
    [anchors, draftVertices, drawMode, selectedId, editingVertexIdx],
  );

  useEffect(() => {
    if (!active) return;
    onOverlay({
      data: overlayData,
      selected: selectedId,
      pick: (ref) => {
        if (tool === "draw" || tool === "split") return;
        if (ref.startsWith("vtx_")) {
          const idx = Number(ref.slice(4));
          if (Number.isInteger(idx)) {
            vertexPickedThisTickRef.current = true;
            queueMicrotask(() => {
              vertexPickedThisTickRef.current = false;
            });
            setTool("vertex");
            setEditingVertexIdx(idx);
            setNotice(`已选中顶点 #${idx + 1}，请在地图点击新位置移动该顶点。`);
          }
          return;
        }
        if (anchors.some((a) => a.anchor_id === ref)) {
          vertexPickedThisTickRef.current = true;
          queueMicrotask(() => {
            vertexPickedThisTickRef.current = false;
          });
          setSelectedId(ref);
        }
      },
    });
    return () => onOverlay(null);
  }, [active, overlayData, selectedId, tool, anchors, onOverlay]);

  // Map click listener for draw / vertex move / split blade (only active when this tab is visible)
  useEffect(() => {
    if (!active || tool === "select") return;
    const onClick = (e: MapMouseEvent) => {
      if (e.originalEvent && e.originalEvent.button !== 0) return;
      const rawPt: Coord = [e.lngLat.lng, e.lngLat.lat];

      if (tool === "vertex" && selected) {
        const activeLayerIds = harnessLayerIds.filter((id) => !!map.getLayer(id));
        const hitRefs = activeLayerIds.length
          ? map
              .queryRenderedFeatures(e.point, { layers: activeLayerIds })
              .map((f) => String(f.properties?.ref ?? ""))
              .filter(Boolean)
          : [];
        const decision = resolveVertexClickAction({
          suppressedByPick: vertexPickedThisTickRef.current,
          hitFeatureRefs: hitRefs,
          editingVertexIndex: editingVertexIdx,
          clickCoord: rawPt,
          selectedVertices,
        });
        vertexPickedThisTickRef.current = false;
        if (decision.kind === "select_vertex") {
          setEditingVertexIdx(decision.index);
          setNotice(`已选中顶点 #${decision.index + 1}，请在地图点击新位置移动该顶点。`);
          return;
        }
        if (decision.kind === "move_vertex") {
          let movePt: Coord = rawPt;
          if (snapEnabled) {
            const localSnap = snapPointLocally(movePt, anchors, snapTolM);
            if (localSnap.snapped) movePt = localSnap.coord;
          }
          void commitVertexMove(selected, decision.index, movePt);
        }
        return;
      }

      let pt: Coord = rawPt;
      if (snapEnabled) {
        const localSnap = snapPointLocally(pt, anchors, snapTolM);
        if (localSnap.snapped) pt = localSnap.coord;
      }
      if (tool === "draw") {
        if (drawMode === "point") {
          setDraftVertices([pt]);
        } else {
          setDraftVertices((prev) => [...prev, pt]);
        }
        return;
      }
      if (tool === "split") {
        setDraftVertices((prev) => [...prev, pt]);
      }
    };
    map.on("click", onClick);
    return () => {
      map.off("click", onClick);
    };
  }, [active, map, tool, drawMode, snapEnabled, snapTolM, anchors, selected, selectedVertices, editingVertexIdx, env?.revision]);

  async function maybeServerSnap(geom: { type: string; coordinates: unknown }) {
    if (!snapEnabled || !snapLayers.length) return geom;
    const res = await snapWorkingGeometry({
      project_id: project.project,
      geometry: geom,
      snap_layers: snapLayers,
      tolerance_m: snapTolM,
    });
    if (res.status === "ok" && res.snapped_count > 0) {
      setNotice(`已吸附 ${res.snapped_count}/${res.total_vertices} 个顶点（容差 ${snapTolM}m）。`);
      return res.geometry;
    }
    return geom;
  }

  async function commitVertexMove(target: WorkingAnchor, vertexIndex: number, nextCoord: Coord) {
    setBusy("移动顶点中");
    setError("");
    try {
      let updatedGeom: { type: string; coordinates: unknown } = moveVertexInGeometry(target.geometry, vertexIndex, nextCoord);
      updatedGeom = await maybeServerSnap(updatedGeom);
      const next = await updateWorkingAnchor(target.anchor_id, {
        project_id: project.project,
        geometry: updatedGeom,
        expected_revision: env?.revision,
      });
      setEnv(next);
      setEditingVertexIdx(null);
      setNotice(`顶点 #${vertexIndex + 1} 已保存至工作锚点层（修订 r${next.revision}）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "顶点移动未通过拓扑校验。");
    } finally {
      setBusy("");
    }
  }

  async function commitDrawnAnchor() {
    setBusy("保存工作锚点");
    setError("");
    setNotice("");
    try {
      let geom: { type: string; coordinates: unknown } = buildAnchorGeometry(drawMode, draftVertices);
      geom = await maybeServerSnap(geom);
      const label = drawLabel.trim() || `${ANCHOR_KIND_LABELS[drawKind]}_${anchors.length + 1}`;
      const next = await createWorkingAnchor({
        project_id: project.project,
        kind: drawKind,
        label,
        geometry: geom,
        properties: { origin: "human", verified: false, access: "unknown" },
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
        expected_revision: env?.revision,
      });
      setEnv(next);
      setDraftVertices([]);
      setDrawLabel("");
      if (next.anchor_id) setSelectedId(next.anchor_id);
      setTool("select");
      setNotice(`已写入独立工作锚点层（修订 r${next.revision}），现状底图未改。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "无法保存绘制要素。");
    } finally {
      setBusy("");
    }
  }

  async function commitSplitPolygon() {
    if (!selected || (selected.geometry.type !== "Polygon" && selected.geometry.type !== "MultiPolygon")) return;
    setBusy("安全分割多边形");
    setError("");
    setNotice("");
    try {
      const blade = buildAnchorGeometry("line", draftVertices);
      const splitRes = await runHumanSpatialOp({
        project_id: project.project,
        op: "split_polygon",
        params: { polygon: selected.geometry, split_line: blade, crs: "EPSG:4326" },
        triggered_by: "human",
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
      });
      const parts = splitRes.features?.features ?? [];
      if (splitRes.status !== "ok" || parts.length < 2) {
        throw Error("分割线未将所选多边形分为至少两部分，请确保分割线穿过整个多边形。");
      }
      const outcome = await executeSafePolygonSplit({
        originalAnchorId: selected.anchor_id,
        initialRevision: env?.revision,
        parts,
        removeOriginal: removeOriginalOnSplit,
        createPart: (geometry, partIndex, expectedRevision) =>
          createWorkingAnchor({
            project_id: project.project,
            kind: selected.kind,
            label: `${selected.label}_分块${partIndex + 1}`,
            geometry,
            properties: { ...selected.properties, origin: "human", split_parent: selected.anchor_id },
            boundary_revision: project.boundaryRevision ?? undefined,
            project_version: project.version,
            expected_revision: expectedRevision,
          }),
        deleteAnchor: (anchorId, expectedRevision) =>
          deleteWorkingAnchor(anchorId, project.project, expectedRevision),
      });
      setEnv(outcome.envelope);
      setDraftVertices([]);
      if (outcome.originalRemoved) {
        setSelectedId(outcome.createdIds[0] ?? "");
      }
      setTool("select");
      const errArea =
        splitRes.after_area_m2 && splitRes.before_area_m2
          ? Math.abs(splitRes.after_area_m2 - splitRes.before_area_m2).toFixed(3)
          : "0";
      if (outcome.warning) {
        setNotice(outcome.warning);
      } else {
        setNotice(
          `已安全分割为 ${outcome.createdIds.length} 块（面积误差 ${errArea} ㎡；${
            outcome.originalRemoved ? "原多边形已安全替换" : "原多边形已保留供对照"
          }）。`,
        );
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "多边形分割失败。");
      void refresh();
    } finally {
      setBusy("");
    }
  }

  async function commitMergePolygons() {
    const targets = anchors.filter(
      (a) => selectedMulti.includes(a.anchor_id) && (a.geometry.type === "Polygon" || a.geometry.type === "MultiPolygon"),
    );
    if (targets.length < 2) {
      setError("请至少勾选 2 个面状工作锚点再合并。");
      return;
    }
    setBusy("合并多边形");
    setError("");
    setNotice("");
    try {
      const merged = await runHumanSpatialOp({
        project_id: project.project,
        op: "merge_polygons",
        params: { polygons: targets.map((t) => t.geometry), crs: "EPSG:4326" },
        triggered_by: "human",
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
      });
      if (merged.status !== "ok" || !merged.geometry) throw Error("合并计算失败。");
      const next = await createWorkingAnchor({
        project_id: project.project,
        kind: targets[0].kind,
        label: `合并_${targets.map((t) => t.label).join("+").slice(0, 40)}`,
        geometry: merged.geometry,
        properties: { origin: "human", op: "merge_polygons" },
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
        expected_revision: env?.revision,
      });
      setEnv(next);
      setSelectedMulti([]);
      if (next.anchor_id) setSelectedId(next.anchor_id);
      setNotice(`已生成合并面（${merged.merged_area_m2} ㎡），保留原要素供对照。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "多边形合并失败。");
    } finally {
      setBusy("");
    }
  }

  async function saveAttributes() {
    if (!selected) return;
    setBusy("保存属性");
    setError("");
    try {
      const next = await updateWorkingAnchor(selected.anchor_id, {
        project_id: project.project,
        label: attrLabel.trim() || selected.label,
        properties: {
          access: attrAccess,
          open_conditions: attrHours.trim() || null,
          evidence_source: attrSource.trim() || null,
          verified: attrVerified,
          origin: "human",
        },
        expected_revision: env?.revision,
      });
      setEnv(next);
      setNotice("属性表修改已落盘。");
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存属性失败。");
    } finally {
      setBusy("");
    }
  }

  async function handleUndoRedo(which: "undo" | "redo") {
    setBusy(which === "undo" ? "撤销中" : "重做中");
    setError("");
    try {
      const next =
        which === "undo"
          ? await undoWorkingAnchors(project.project, env?.revision)
          : await redoWorkingAnchors(project.project, env?.revision);
      setEnv(next);
      setNotice(`${which === "undo" ? "已撤销" : "已重做"}至工作层修订 r${next.revision}。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "撤销/重做失败。");
    } finally {
      setBusy("");
    }
  }

  const filtered = useMemo(
    () => (filterKind === "all" ? anchors : anchors.filter((a) => a.kind === filterKind)),
    [anchors, filterKind],
  );

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex items-center gap-1.5 rounded-xl bg-amber-50/90 px-2.5 py-1.5 text-[11px] text-amber-900">
        <Lock size={13} className="shrink-0" />
        <span>现状底图只读锁定 · 全部绘制与属性编辑仅落入独立工作锚点库（修订 r{env?.revision ?? 0}）。</span>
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

      <div className={card}>
        <div className={row}>
          <button
            type="button"
            className={button + (tool === "select" ? " !bg-blue-600 !text-white" : "")}
            onClick={() => {
              setTool("select");
              setDraftVertices([]);
              setEditingVertexIdx(null);
            }}
          >
            点选查看
          </button>
          <button
            type="button"
            className={button + (tool === "draw" ? " !bg-blue-600 !text-white" : "")}
            onClick={() => {
              setTool("draw");
              setDraftVertices([]);
              setEditingVertexIdx(null);
            }}
          >
            <PenTool size={12} /> 绘制锚点
          </button>
          <button
            type="button"
            className={button + (tool === "vertex" ? " !bg-blue-600 !text-white" : "")}
            disabled={!selected}
            onClick={() => {
              setTool("vertex");
              setDraftVertices([]);
            }}
          >
            顶点移动
          </button>
          <button
            type="button"
            className={button + (tool === "split" ? " !bg-blue-600 !text-white" : "")}
            disabled={!selected || (selected.geometry.type !== "Polygon" && selected.geometry.type !== "MultiPolygon")}
            onClick={() => {
              setTool("split");
              setDraftVertices([]);
              setNotice("请在地图上点击 2 个及以上顶点画出穿过所选多边形的分割线。");
            }}
          >
            <Scissors size={12} /> 分割面
          </button>
        </div>

        <div className={row}>
          <button type="button" className={button} disabled={!env?.can_undo || !!busy} onClick={() => void handleUndoRedo("undo")}>
            <Undo2 size={12} /> 撤销
          </button>
          <button type="button" className={button} disabled={!env?.can_redo || !!busy} onClick={() => void handleUndoRedo("redo")}>
            <Redo2 size={12} /> 重做
          </button>
          <button
            type="button"
            className={button}
            disabled={selectedMulti.length < 2 || !!busy}
            onClick={() => void commitMergePolygons()}
          >
            <Merge size={12} /> 合并所选面 ({selectedMulti.length})
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-slate-300/40 pt-2">
          <label className="flex items-center gap-1">
            <input type="checkbox" checked={snapEnabled} onChange={(e) => setSnapEnabled(e.currentTarget.checked)} />
            <Magnet size={12} /> 捕捉吸附
          </label>
          <select
            aria-label="吸附容差"
            className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[11px]"
            value={snapTolM}
            disabled={!snapEnabled}
            onChange={(e) => setSnapTolM(Number(e.currentTarget.value))}
          >
            <option value={2}>2 m</option>
            <option value={5}>5 m</option>
            <option value={10}>10 m</option>
          </select>
          {(["boundary", "roads", "buildings", "anchors"] as const).map((layer) => (
            <label key={layer} className="flex items-center gap-0.5 text-[11px]">
              <input
                type="checkbox"
                disabled={!snapEnabled}
                checked={snapLayers.includes(layer)}
                onChange={(e) => {
                  const checked = e.currentTarget.checked;
                  setSnapLayers((prev) => (checked ? [...prev, layer] : prev.filter((x) => x !== layer)));
                }}
              />
              {layer === "boundary" ? "红线" : layer === "roads" ? "路网" : layer === "buildings" ? "建筑" : "锚点"}
            </label>
          ))}
        </div>
      </div>

      {tool === "draw" && (
        <div className={card}>
          <div className="grid grid-cols-2 gap-2">
            <label className="block space-y-1">
              <span>要素类型</span>
              <select
                aria-label="绘制要素类型"
                className={input}
                value={drawKind}
                onChange={(e) => {
                  setDrawKind(e.currentTarget.value as AnchorKind);
                  setDraftVertices([]);
                }}
              >
                {(Object.keys(ANCHOR_KIND_LABELS) as AnchorKind[]).map((k) => (
                  <option key={k} value={k}>
                    {ANCHOR_KIND_LABELS[k]}（{drawModeForAnchorKind(k) === "point" ? "点" : drawModeForAnchorKind(k) === "line" ? "线" : "面"}）
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1">
              <span>名称标签</span>
              <input className={input} maxLength={60} placeholder="如：东侧入口" value={drawLabel} onChange={(e) => setDrawLabel(e.currentTarget.value)} />
            </label>
          </div>
          <p className={hint}>
            请在主地图左键落点（已落 {draftVertices.length} 点 · {drawMode === "point" ? "1 点完成" : drawMode === "line" ? "≥2 点完成" : "≥3 点闭合"}）。
          </p>
          <div className={row}>
            <button type="button" className={button} disabled={!draftVertices.length} onClick={() => setDraftVertices((v) => v.slice(0, -1))}>
              撤一点
            </button>
            <button type="button" className={button} disabled={!draftVertices.length} onClick={() => setDraftVertices([])}>
              清空
            </button>
            <button type="button" className={primary + " flex-1"} disabled={!draftVertices.length || !!busy} onClick={() => void commitDrawnAnchor()}>
              {busy || "完成并保存至工作层"}
            </button>
          </div>
        </div>
      )}

      {tool === "split" && selected && (
        <div className={card}>
          <p className="font-semibold">正在分割：{selected.label}</p>
          <p className={hint}>
            已点 {draftVertices.length} 个分割线顶点（至少 2 点并穿过该面）。将先校验并创建全部分块，失败自动回滚，避免原面丢失。
          </p>
          <label className="flex items-center gap-1.5 text-[11px]">
            <input
              type="checkbox"
              checked={removeOriginalOnSplit}
              onChange={(e) => setRemoveOriginalOnSplit(e.currentTarget.checked)}
            />
            确认全部分块成功写入后移除原多边形（默认保留原面供对照）
          </label>
          <div className={row}>
            <button type="button" className={button} onClick={() => { setTool("select"); setDraftVertices([]); }}>
              取消
            </button>
            <button type="button" className={primary + " flex-1"} disabled={draftVertices.length < 2 || !!busy} onClick={() => void commitSplitPolygon()}>
              执行安全分割
            </button>
          </div>
        </div>
      )}

      {tool === "vertex" && selected && (
        <div className={card}>
          <p className="font-semibold">顶点编辑 · {selected.label}</p>
          <p className={hint}>先选一个顶点（或在地图直接点击绿色顶点圆点切换目标顶点），再点击地图空白新位置移动并校核拓扑。</p>
          <div className="flex flex-wrap gap-1">
            {selectedVertices.map((c, idx) => (
              <button
                key={idx}
                type="button"
                className={button + (editingVertexIdx === idx ? " !bg-rose-600 !text-white" : "")}
                onClick={() => setEditingVertexIdx(idx)}
              >
                V{idx + 1} ({c[0].toFixed(4)}, {c[1].toFixed(4)})
              </button>
            ))}
          </div>
        </div>
      )}

      <section className={section}>
        <div className="flex items-center justify-between gap-2">
          <span className="font-semibold">工作锚点属性表（{filtered.length}）</span>
          <select
            aria-label="筛选锚点类型"
            className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[11px]"
            value={filterKind}
            onChange={(e) => setFilterKind(e.currentTarget.value)}
          >
            <option value="all">全部类型</option>
            {(Object.keys(ANCHOR_KIND_LABELS) as AnchorKind[]).map((k) => (
              <option key={k} value={k}>
                {ANCHOR_KIND_LABELS[k]}
              </option>
            ))}
          </select>
        </div>
        {filtered.length === 0 ? (
          <p className={hint}>暂无工作锚点，可点击上方「绘制锚点」在地图上落点。</p>
        ) : (
          <div className="max-h-36 space-y-1 overflow-y-auto">
            {filtered.map((a) => {
              const isPoly = a.geometry.type === "Polygon" || a.geometry.type === "MultiPolygon";
              return (
                <div
                  key={a.anchor_id}
                  className={`flex items-center gap-1.5 rounded-lg px-2 py-1 ${selectedId === a.anchor_id ? "bg-blue-50 ring-1 ring-blue-400" : "bg-white/80"}`}
                >
                  {isPoly && (
                    <input
                      type="checkbox"
                      aria-label={`多选合并 ${a.label}`}
                      checked={selectedMulti.includes(a.anchor_id)}
                      onChange={(e) => {
                        const checked = e.currentTarget.checked;
                        setSelectedMulti((prev) => (checked ? [...prev, a.anchor_id] : prev.filter((x) => x !== a.anchor_id)));
                      }}
                    />
                  )}
                  <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setSelectedId(a.anchor_id)}>
                    <span className="font-medium">{a.label}</span>{" "}
                    <span className={hint}>{ANCHOR_KIND_LABELS[a.kind]}</span>
                  </button>
                  <button
                    type="button"
                    className={button}
                    aria-label={`删除 ${a.label}`}
                    onClick={() => {
                      setBusy("删除中");
                      void deleteWorkingAnchor(a.anchor_id, project.project, env?.revision)
                        .then((next) => {
                          setEnv(next);
                          if (selectedId === a.anchor_id) setSelectedId("");
                        })
                        .catch((e) => setError(e instanceof Error ? e.message : "删除失败"))
                        .finally(() => setBusy(""));
                    }}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {selected && (
        <section className={card}>
          <p className="font-semibold">编辑属性 · {selected.anchor_id}</p>
          <label className="block space-y-1">
            <span>名称</span>
            <input className={input} value={attrLabel} onChange={(e) => setAttrLabel(e.currentTarget.value)} />
          </label>
          <div className="grid grid-cols-2 gap-2">
            <label className="block space-y-1">
              <span>通行状态</span>
              <select className={input} value={attrAccess} onChange={(e) => setAttrAccess(e.currentTarget.value)}>
                <option value="unknown">待核实</option>
                <option value="open">开放通行</option>
                <option value="closed">封闭/禁入</option>
              </select>
            </label>
            <label className="block space-y-1">
              <span>开放时段</span>
              <input className={input} placeholder="always 或 07:00-22:00" value={attrHours} onChange={(e) => setAttrHours(e.currentTarget.value)} />
            </label>
          </div>
          <label className="block space-y-1">
            <span>核实出处/备注</span>
            <input className={input} value={attrSource} onChange={(e) => setAttrSource(e.currentTarget.value)} />
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={attrVerified} onChange={(e) => setAttrVerified(e.currentTarget.checked)} />
            标记为已人工核实
          </label>
          <button type="button" className={primary} disabled={!!busy} onClick={() => void saveAttributes()}>
            保存属性更改
          </button>
        </section>
      )}
    </div>
  );
}
