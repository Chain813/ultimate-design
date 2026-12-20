import { useEffect, useState } from "react";
import { Camera, FileSearch, FileText, RefreshCw } from "lucide-react";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { Project } from "./contract";
import { listWorkingAnchors, type WorkingAnchor } from "./sp1Client";
import {
  jumpEvidenceMaterial,
  listEvidenceMaterials,
  listFieldEvidenceRecords,
  searchEvidenceMaterials,
  submitFieldEvidenceBackfill,
  type FieldSurveyRecord,
  type MaterialHit,
  type MaterialJumpResult,
} from "./sp2Client";
import { sha256File } from "./sp2Logic";

export interface MaterialJumpRequest {
  materialId: string;
  blockNumber?: number;
  start?: number;
  end?: number;
}

interface Props {
  project: Project;
  initialTargetRef?: string;
  initialMaterialJump?: MaterialJumpRequest | null;
  onTreeInvalidated: () => void;
}

export function EvidenceLoopPane({ project, initialTargetRef, initialMaterialJump, onTreeInvalidated }: Props) {
  const [materials, setMaterials] = useState<Array<{ id: string; name: string; kind: string; text_units: number }>>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [hits, setHits] = useState<MaterialHit[]>([]);
  const [jumped, setJumped] = useState<MaterialJumpResult | null>(null);

  const [anchors, setAnchors] = useState<WorkingAnchor[]>([]);
  const [records, setRecords] = useState<FieldSurveyRecord[]>([]);
  const [evRev, setEvRev] = useState(0);

  const [targetRef, setTargetRef] = useState(initialTargetRef || "");
  const [anchorId, setAnchorId] = useState("");
  const [verifStatus, setVerifStatus] = useState<"field_verified" | "document_supported" | "unverified" | "conflict">("field_verified");
  const [access, setAccess] = useState<"open" | "closed" | "unknown">("open");
  const [openHours, setOpenHours] = useState("always");
  const [protection, setProtection] = useState<"clear" | "protected" | "unknown">("clear");
  const [notes, setNotes] = useState("");
  const [photoMeta, setPhotoMeta] = useState<{ name: string; sha256: string; size: number } | null>(null);

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function refreshAll() {
    try {
      const [mRes, aRes, rRes] = await Promise.all([
        listEvidenceMaterials(project.project).catch(() => ({ items: [] })),
        listWorkingAnchors(project.project).catch(() => ({ items: [] })),
        listFieldEvidenceRecords(project.project).catch(() => ({ evidence_revision: 0, items: [] })),
      ]);
      setMaterials(mRes.items || []);
      setAnchors(aRes.items || []);
      setRecords(rRes.items || []);
      setEvRev(rRes.evidence_revision || 0);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载现场证据记录失败。");
    }
  }

  useEffect(() => {
    void refreshAll();
  }, [project.project]);

  useEffect(() => {
    if (initialTargetRef) setTargetRef(initialTargetRef);
  }, [initialTargetRef]);

  useEffect(() => {
    if (!initialMaterialJump) return;
    void handleJump(
      initialMaterialJump.materialId,
      initialMaterialJump.blockNumber,
      initialMaterialJump.start,
      initialMaterialJump.end,
    );
  }, [initialMaterialJump?.materialId, initialMaterialJump?.blockNumber, initialMaterialJump?.start, initialMaterialJump?.end]);

  async function handleSearch() {
    if (!searchQuery.trim()) return;
    setBusy("检索本地项目资料");
    setError("");
    try {
      const res = await searchEvidenceMaterials(project.project, searchQuery.trim());
      setHits(res.hits || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "检索本地项目资料失败。");
    } finally {
      setBusy("");
    }
  }

  async function handleJump(materialId: string, blockNumber?: number, start?: number, end?: number) {
    setBusy("读取原文段落");
    setError("");
    try {
      const res = await jumpEvidenceMaterial(project.project, materialId, {
        block_number: blockNumber,
        start,
        end,
      });
      setJumped(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "无法打开该项目资料段落。");
    } finally {
      setBusy("");
    }
  }

  async function handlePhotoSelected(file?: File) {
    if (!file) {
      setPhotoMeta(null);
      return;
    }
    try {
      const hash = await sha256File(file);
      setPhotoMeta({ name: file.name, sha256: hash, size: file.size });
    } catch {
      setError("计算现场照片 SHA-256 失败。");
    }
  }

  async function handleSubmitBackfill() {
    const cleanTarget = (targetRef.trim() || anchorId.trim());
    if (!cleanTarget || !notes.trim()) return;
    setBusy("提交现场回填并核验版本失效");
    setError("");
    setNotice("");
    try {
      const res = await submitFieldEvidenceBackfill({
        project_id: project.project,
        target_ref: cleanTarget,
        anchor_id: anchorId || undefined,
        verification_status: verifStatus,
        access,
        open_conditions: openHours.trim() || undefined,
        protection_status: protection,
        photo_name: photoMeta?.name,
        photo_sha256: photoMeta?.sha256,
        photo_size_bytes: photoMeta?.size,
        material_id: jumped?.material.id,
        material_block: jumped?.block?.number,
        material_start: jumped?.highlight?.start,
        material_end: jumped?.highlight?.end,
        notes: notes.trim(),
        boundary_revision: project.boundaryRevision ?? undefined,
        project_version: project.version,
      });
      setNotice(res.notice);
      setNotes("");
      setPhotoMeta(null);
      await refreshAll();
      if (res.invalidated_count > 0) {
        onTreeInvalidated();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "现场证据回填失败。");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="flex flex-col gap-2.5">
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

      {/* 1. project-materials.duckdb local search & paragraph offset jump */}
      <div className={card}>
        <div className="flex items-center justify-between gap-1">
          <span className="flex items-center gap-1 font-semibold">
            <FileSearch size={13} /> 本地项目资料原文直跳（{materials.length} 份）
          </span>
          <span className="text-[10px] text-slate-600">ai_status: disconnected</span>
        </div>
        <div className={row}>
          <input
            aria-label="检索项目资料关键词"
            className={input + " flex-1"}
            maxLength={64}
            placeholder="输入关键词检索 project-materials.duckdb"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.currentTarget.value)}
          />
          <button type="button" className={button} disabled={!searchQuery.trim() || !!busy} onClick={() => void handleSearch()}>
            检索
          </button>
        </div>
        {hits.length > 0 && (
          <div className="max-h-28 space-y-1 overflow-y-auto">
            {hits.map((h, i) => (
              <button
                key={`${h.material_id}_${h.number}_${h.start}_${i}`}
                type="button"
                className="block w-full rounded-lg bg-white/85 px-2 py-1 text-left hover:bg-blue-50"
                onClick={() => void handleJump(h.material_id, h.number, h.start, h.end)}
              >
                <span className="font-semibold">段落 #{h.number}</span>（偏移 {h.start}–{h.end}）：{h.text.slice(0, 70)}
              </button>
            ))}
          </div>
        )}
        {jumped && jumped.block && (
          <div className="rounded-lg border border-blue-200 bg-white p-2 space-y-1" role="region" aria-label="资料原文段落">
            <div className="flex items-center justify-between text-[11px]">
              <span className="flex items-center gap-1 font-semibold">
                <FileText size={12} /> {jumped.material.name} · 段落 #{jumped.block.number}
              </span>
              <span className={hint}>SHA {jumped.material.sha256.slice(0, 8)}</span>
            </div>
            <p className="text-[11px] leading-relaxed text-slate-800">
              {jumped.highlight ? (
                <>
                  {jumped.highlight.before}
                  <mark className="rounded bg-amber-200 px-0.5">{jumped.highlight.match}</mark>
                  {jumped.highlight.after}
                </>
              ) : (
                jumped.block.text
              )}
            </p>
          </div>
        )}
      </div>

      {/* 2. Field survey backfill form with automatic proposal tree invalidation */}
      <div className={card}>
        <div className="flex items-center justify-between gap-1 font-semibold">
          <span className="flex items-center gap-1">
            <Camera size={13} /> 外业补调研回填（证据修订 e{evRev}）
          </span>
        </div>
        <p className={hint}>
          挂载现场照片摘要（仅存文件名与 SHA-256，不上传原始路径）并更新核实状态；提交后将自动把旧方案标为「需重算（stale）」。
        </p>

        <div className="grid grid-cols-2 gap-1.5">
          <label className="block space-y-0.5">
            <span>对象代号 (target_ref)</span>
            <input
              aria-label="补调研对象代号"
              className={input}
              placeholder="如 road_xxx 或 anc_xxx"
              value={targetRef}
              onChange={(e) => setTargetRef(e.currentTarget.value)}
            />
          </label>
          <label className="block space-y-0.5">
            <span>同步更新工作锚点（选填）</span>
            <select
              aria-label="关联工作锚点"
              className={input}
              value={anchorId}
              onChange={(e) => {
                const v = e.currentTarget.value;
                setAnchorId(v);
                if (v && !targetRef.trim()) setTargetRef(v);
              }}
            >
              <option value="">不关联</option>
              {anchors.map((a) => (
                <option key={a.anchor_id} value={a.anchor_id}>
                  {a.label} ({a.kind})
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-0.5">
            <span>核实等级</span>
            <select
              aria-label="核实等级"
              className={input}
              value={verifStatus}
              onChange={(e) => setVerifStatus(e.currentTarget.value as typeof verifStatus)}
            >
              <option value="field_verified">现场核实 (field_verified)</option>
              <option value="document_supported">资料佐证 (document_supported)</option>
              <option value="unverified">仍待核查 (unverified)</option>
              <option value="conflict">来源冲突 (conflict)</option>
            </select>
          </label>
          <label className="block space-y-0.5">
            <span>通行状态</span>
            <select className={input} value={access} onChange={(e) => setAccess(e.currentTarget.value as typeof access)}>
              <option value="open">开放通行</option>
              <option value="closed">封闭/禁入</option>
              <option value="unknown">未知</option>
            </select>
          </label>
          <label className="block space-y-0.5">
            <span>开放时段</span>
            <input className={input} value={openHours} onChange={(e) => setOpenHours(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>保护状态</span>
            <select className={input} value={protection} onChange={(e) => setProtection(e.currentTarget.value as typeof protection)}>
              <option value="clear">核实非保护</option>
              <option value="protected">受保护锁定</option>
              <option value="unknown">未知</option>
            </select>
          </label>
        </div>

        <label className="block space-y-0.5">
          <span>挂载现场照片（本地计算 SHA-256，选填）</span>
          <input
            aria-label="挂载现场照片"
            type="file"
            accept="image/*"
            className={input}
            onChange={(e) => void handlePhotoSelected(e.currentTarget.files?.[0])}
          />
        </label>
        {photoMeta && (
          <p className="text-[11px] text-emerald-800">
            已摘要：{photoMeta.name}（{(photoMeta.size / 1024).toFixed(1)} KB · SHA {photoMeta.sha256.slice(0, 12)}）
          </p>
        )}

        <label className="block space-y-0.5">
          <span>现场核实说明（必填）</span>
          <textarea
            aria-label="现场核实说明"
            className={input}
            rows={2}
            maxLength={500}
            placeholder="记录现场踏勘时间、通道宽度、开放情况或保护牌号"
            value={notes}
            onChange={(e) => setNotes(e.currentTarget.value)}
          />
        </label>

        <button
          type="button"
          className={primary}
          disabled={(!targetRef.trim() && !anchorId) || !notes.trim() || !!busy}
          onClick={() => void handleSubmitBackfill()}
        >
          <RefreshCw size={12} className="mr-1" />
          {busy || "提交现场回填并标记旧方案失效"}
        </button>
      </div>

      {/* 3. Recorded backfill history */}
      {records.length > 0 && (
        <details className={section} open>
          <summary className="cursor-pointer font-semibold">已登记现场回填记录（{records.length}）</summary>
          <ul className="max-h-36 space-y-1 overflow-y-auto pt-1 text-[11px]">
            {records.map((r) => (
              <li key={r.record_id} className="rounded-lg bg-white/80 px-2 py-1">
                <b>{r.target_ref}</b> · {r.verification_status}
                {r.photo_name ? ` · 照片 ${r.photo_name}` : ""}
                <p className={hint}>{r.notes}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
