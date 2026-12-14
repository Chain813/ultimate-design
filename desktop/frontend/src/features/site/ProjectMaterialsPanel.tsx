import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiUpload } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";

const URL = "/api/v1/project-materials";
const LIMIT = 20 * 1024 ** 2;
const LABELS = {
  parsed: "已解析", partial: "部分解析", needs_ocr: "待 OCR", no_text: "未提取到文字", failed: "解析失败",
} as const;
const UNITS = { pdf: "页", docx: "段", pptx: "张幻灯片" } as const;

type Material = {
  id: string; name: string; kind: keyof typeof UNITS; sha256: string; size_bytes: number;
  upload_status: "stored"; ai_status: "disconnected"; parse_status: keyof typeof LABELS;
  total_units: number; processed_units: number; text_units: number; image_units: number;
  failed_units: number; character_count: number; truncated: boolean;
};
type Block = { number: number; text: string; heading: boolean };
type Preview = { project_id: string; item: Material; blocks: Block[] };
type Phase = "loading" | "ready" | "uploading" | "previewing" | "error";

function valid(item: Material) {
  return item && /^[0-9a-f]{32}$/.test(item.id) && /^[0-9a-f]{64}$/.test(item.sha256)
    && typeof item.name === "string" && Object.hasOwn(UNITS, item.kind)
    && item.name.toLowerCase().endsWith("." + item.kind) && Number.isSafeInteger(item.size_bytes)
    && item.size_bytes > 0 && item.size_bytes <= LIMIT && item.upload_status === "stored"
    && item.ai_status === "disconnected" && Object.hasOwn(LABELS, item.parse_status)
    && typeof item.truncated === "boolean" && [item.total_units, item.processed_units, item.character_count,
      item.text_units, item.image_units, item.failed_units].every(n => Number.isSafeInteger(n) && n >= 0)
    && item.processed_units <= item.total_units && item.text_units + item.image_units + item.failed_units <= item.processed_units
    && item.character_count <= 200_000 && item.text_units <= 2_000
    && (item.text_units > 0) === (item.parse_status === "parsed" || item.parse_status === "partial");
}

type DropNotice = { misplaced?: boolean; onDismiss?: () => void };

export function ProjectMaterialsPanel(props: DropNotice = {}) {
  const projectId = useStudioStore(state => state.activeProjectId);
  return <Materials key={projectId} projectId={projectId} {...props} />;
}

function Materials({ projectId, misplaced, onDismiss }: { projectId: string } & DropNotice) {
  const inspectorOpen = useStudioStore(state => state.inspectorOpen);
  const [items, setItems] = useState<Material[]>([]);
  const [phase, setPhase] = useState<Phase>("loading");
  const [notice, setNotice] = useState("");
  const [collapsed, setCollapsed] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [position, setPosition] = useState(0);
  const pending = useRef<symbol | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  // Do not auto-retry a POST: even a lost receipt may represent a durable local save.
  const request = useCallback(async (action: "loading" | "uploading" | "previewing", work: () => Promise<() => void>) => {
    if (!projectId || pending.current || projectId !== useStudioStore.getState().activeProjectId) return;
    const token = Symbol();
    pending.current = token;
    const current = () => pending.current === token && projectId === useStudioStore.getState().activeProjectId;
    setPhase(action);
    setPreview(null);
    setNotice("");
    try {
      const apply = await work();
      if (current()) {
        apply();
        setPhase("ready");
      }
    } catch (error) {
      if (current()) {
        setPhase("error");
        const reason = error instanceof Error ? error.message.slice(0, 140) : "资料服务不可用。";
        setNotice(reason + " 请刷新列表核对后再操作。");
      }
    } finally {
      if (pending.current === token) pending.current = null;
    }
  }, [projectId]);

  const reload = useCallback(() => request("loading", async () => {
    const data = await apiGet<{ project_id: string; items: Material[] }>(URL, { project_id: projectId });
    if (data?.project_id !== projectId || !Array.isArray(data.items) || data.items.length > 32
      || !data.items.every(valid) || new Set(data.items.map(item => item.id)).size !== data.items.length)
      throw new Error("资料列表与当前工程不匹配。");
    return () => setItems(data.items);
  }), [projectId, request]);

  useEffect(() => {
    void reload();
    return () => { pending.current = null; };
  }, [reload]);

  function select(files: File[]) {
    if (phase !== "ready" || !files.length || pending.current) return;
    onDismiss?.();
    const file = files[0];
    if (files.length !== 1 || !/\.(pdf|docx|pptx)$/i.test(file.name) || !file.size || file.size > LIMIT) {
      setNotice("请选择一个非空的 PDF、DOCX 或 PPTX 文件，大小不超过 20 MiB。");
      return;
    }
    void request("uploading", async () => {
      const form = new FormData();
      form.append("project_id", projectId);
      form.append("file", file);
      const data = await apiUpload<{ project_id: string; duplicate: boolean; item: Material }>(URL + "/upload", form);
      if (data?.project_id !== projectId || typeof data.duplicate !== "boolean" || !valid(data.item)
          || data.item.size_bytes !== file.size || !file.name.toLowerCase().endsWith("." + data.item.kind)
          || (!data.duplicate && data.item.name !== file.name))
        throw new Error("未收到当前资料的有效保存回执。");
      return () => {
        setItems(rows => [data.item, ...rows.filter(row => row.id !== data.item.id)]);
        setNotice(data.duplicate ? "此工程已有相同内容，沿用原件和原文件名。" : "原件已保存在当前工程。");
      };
    });
  }

  function open(item: Material) {
    if (preview?.item.id === item.id) return setPreview(null);
    void request("previewing", async () => {
      const data = await apiGet<Preview>(URL + "/" + item.id, { project_id: projectId });
      if (data?.project_id !== projectId || !valid(data.item) || data.item.id !== item.id
          || data.item.sha256 !== item.sha256 || !Array.isArray(data.blocks) || data.blocks.length !== item.text_units
          || !data.blocks.every((b, i) => typeof b.text === "string" && b.text.length && typeof b.heading === "boolean"
            && Number.isSafeInteger(b.number) && b.number > (data.blocks[i - 1]?.number ?? 0) && b.number <= item.processed_units))
        throw new Error("本地文本与当前资料不匹配。");
      return () => { setPosition(0); setPreview(data); };
    });
  }

  const busy = !projectId || phase !== "ready";
  const block = preview?.blocks[position];
  const button = "rounded-lg px-2 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)] focus-visible:outline-2 disabled:opacity-50";
  return <section data-testid="project-materials" aria-label="项目资料"
    className="pointer-events-auto absolute left-0 top-0 max-h-[calc(100%-4.5rem)] w-full max-w-lg overflow-y-auto rounded-2xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-4 text-xs text-[var(--label-primary)] shadow-lg"
    onDragOver={event => { event.preventDefault(); event.stopPropagation(); }}
    onDrop={event => {
      event.preventDefault();
      event.stopPropagation();
      setCollapsed(false);
      select(Array.from(event.dataTransfer.files));
    }}>
    <header className="flex flex-wrap items-center gap-2">
      <h2 className="mr-auto text-base font-semibold">项目资料</h2>
      {!inspectorOpen && <button type="button" className={button} aria-label="打开快速萃取与街景"
        onClick={() => useStudioStore.getState().setInspectorOpen(true)}>萃取与街景</button>}
      <button type="button" className={button} disabled={!projectId || (busy && phase !== "error")}
        aria-label="刷新项目资料" onClick={() => void reload()}>刷新</button>
      <button type="button" className={button} aria-expanded={!collapsed}
        onClick={() => setCollapsed(value => !value)}>{collapsed ? "展开" : "收起"}</button>
    </header>
    {misplaced && <div role="alert" className="mt-2 rounded-lg bg-[var(--accent-tint)] p-2">
      未导入。请把文件拖到“项目资料”卡片内，或点击“选择本地文件”。
      <button type="button" className={button} onClick={onDismiss}>知道了</button>
    </div>}
    <div hidden={collapsed} className="mt-2 space-y-3">
      <div className="space-y-1.5 rounded-xl border border-dashed border-[var(--separator)] p-3">
        <div className="flex flex-wrap items-center gap-2">
          <input hidden type="file" data-testid="material-file" ref={picker} accept=".pdf,.docx,.pptx" disabled={busy}
            onChange={event => {
              const files = Array.from(event.currentTarget.files ?? []);
              event.currentTarget.value = "";
              select(files);
            }} />
          <button type="button" disabled={busy} onClick={() => picker.current?.click()}
            className="rounded-lg bg-[#0064c8] px-3 py-2 font-semibold text-white hover:bg-[#004e9c] focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50">选择本地文件</button>
          <span>或拖入单个 PDF、DOCX、PPTX · ≤ 20 MiB</span>
        </div>
        <p className="leading-relaxed">仅在本机当前工程保存、解析。AI 未接入，不上传云端。</p>
        <details className="text-[var(--label-secondary)]">
          <summary className="cursor-pointer">保存与文字提取范围</summary>
          <p className="mt-1 leading-relaxed">每个工程最多 32 份、原件共 128 MiB。按内容去重，不覆盖原件。仅提取前 200 页 PDF、前 200 张幻灯片或前 2,000 个 Word 正文段落，每份最多 20 万字。不识别图片文字，不读取备注。右侧快速萃取与本资料列表分开。</p>
        </details>
      </div>
      <p role={phase === "error" ? "alert" : "status"} className="break-words leading-relaxed empty:hidden">
        {!projectId ? "请先选择工程。" : phase === "loading" ? "正在读取项目资料…" : phase === "uploading" ? "正在提交原件并在本机解析，等待保存回执…"
          : phase === "previewing" ? "正在读取本地文字…" : notice}
      </p>
      {!items.length && phase === "ready" && <p className="text-[var(--label-secondary)]">当前工程还没有保存资料。</p>}
      {items.map(item => <article key={item.id} className="space-y-1.5 border-t border-[var(--sep-hairline)] pt-3">
        <div className="flex items-center gap-2">
          <h3 className="min-w-0 flex-1 break-all text-sm font-semibold">{item.name}</h3>
          {item.text_units > 0 && <button type="button" className={button} disabled={busy} aria-label={"预览 " + item.name}
            aria-expanded={preview?.item.id === item.id} onClick={() => open(item)}>{preview?.item.id === item.id ? "关闭预览" : "查看文字"}</button>}
        </div>
        <div className="flex flex-wrap gap-2 font-medium">
          <span>原件已保存</span><span>解析：{LABELS[item.parse_status]}</span><span>AI 未接入</span>
        </div>
        <p className="leading-relaxed text-[var(--label-secondary)]">
          已检查 {item.processed_units}/{item.total_units} {UNITS[item.kind]} · {item.character_count.toLocaleString()} 字
          {item.image_units > 0 && " · " + item.image_units + " 处仅有图片，待 OCR"}
          {item.failed_units > 0 && " · " + item.failed_units + " 处提取失败"}
          {item.truncated && " · 已达提取上限"}
        </p>
        <p className="text-[11px] text-[var(--label-secondary)]" title={"SHA-256: " + item.sha256}>
          {Math.ceil(item.size_bytes / 1024).toLocaleString()} KiB · SHA-256 {item.sha256.slice(0, 12)}
        </p>
        {preview?.item.id === item.id && block && <div className="rounded-xl bg-[var(--surface-canvas)] p-2">
          <div className="flex flex-wrap items-center gap-1">
            <strong className="mr-auto">第 {block.number} {UNITS[item.kind]}{block.heading && " · 标题"}</strong>
            <button type="button" className={button} aria-label="上一段文字" disabled={!position}
              onClick={() => setPosition(position - 1)}>上一条</button>
            <button type="button" className={button} aria-label="下一段文字" disabled={position >= preview.blocks.length - 1}
              onClick={() => setPosition(position + 1)}>下一条</button>
          </div>
          <p key={block.number} className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words p-1 text-[13px] leading-relaxed">{block.text}</p>
        </div>}
      </article>)}
    </div>
  </section>;
}
