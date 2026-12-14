import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Database, FolderPlus, Loader2, Trash2 } from "lucide-react";
import { ProjectCreateForm } from "./ProjectCreateForm";
import { useStudioStore } from "../../store/useStudioStore";

export function ProjectSwitcherMenu() {
  const {
    activeProjectId,
    projects,
    switchProject,
    deleteProject,
  } = useStudioStore();

  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);

  const trigger = useRef<HTMLButtonElement>(null);
  const activeProject = projects.find((item) => (item.id || item.project_id) === activeProjectId);
  const currentName = activeProject?.name || activeProjectId || "选择项目库";

  // Close on click-outside or Escape
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        trigger.current?.focus({ preventScroll: true });
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [open]);

  // Allow CommandPalette or other buttons to open the new-library wizard directly
  useEffect(() => {
    const onOpenWizard = () => {
      setOpen(true);
      setCreating(true);
      setError("");
    };
    window.addEventListener("ud:open-new-project", onOpenWizard);
    return () => window.removeEventListener("ud:open-new-project", onOpenWizard);
  }, []);

  const handleDelete = async (pid: string, label: string) => {
    if (pid === "changchun_default" || deletingId) return;
    if (!window.confirm(`确定删除项目「${label}」吗？全局规划规范库将保留。`)) {
      return;
    }
    setDeletingId(pid);
    setError("");
    try {
      await deleteProject(pid);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div ref={rootRef} className="relative flex min-w-0 items-center gap-1"
      onBlur={event => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node)) setOpen(false);
      }}>
      <button
        type="button"
        ref={trigger}
        data-testid="project-switcher-btn"
        aria-label={"切换或新建项目库：" + currentName}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={currentName + " · 切换或新建项目库"}
        onClick={() => {
          setOpen((v) => !v);
          setError("");
        }}
        className="inline-flex h-8 min-w-0 max-w-[min(34vw,300px)] items-center gap-1.5 rounded-lg px-2 text-xs font-semibold text-[#1D1D1F] transition-colors hover:bg-black/[0.06] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
      >
        <Database size={14} className="shrink-0 text-[#0071E3]" />
        <span className="truncate">{currentName}</span>
        <ChevronDown
          size={13}
          className={`shrink-0 text-[#6E6E73] transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="多工程工作库管理"
          data-testid="project-switcher-popover"
          className="fixed left-3 top-[60px] z-50 max-h-[calc(100vh-84px)] w-[min(392px,calc(100vw-24px))] overflow-y-auto rounded-2xl border border-black/[0.08] bg-white/96 p-3.5 text-[#1D1D1F] shadow-[0_20px_50px_rgba(15,23,42,0.18)] backdrop-blur-xl"
        >
          <div className="flex items-center justify-between gap-2 border-b border-black/[0.07] pb-2.5">
            <div className="min-w-0">
              <div className="text-[13px] font-semibold text-[#1D1D1F]">
                项目工作库
              </div>
              <div className="text-[11px] text-[#6E6E73]">
                各项目数据独立保存，可新建空白库导入任意城市底图。
              </div>
            </div>
            <button
              type="button"
              data-testid="new-project-toggle-btn"
              aria-expanded={creating}
              aria-label={creating ? "收起新建项目库" : "新建库"}
              onClick={() => {
                setCreating((v) => !v);
                setError("");
              }}
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[#0071E3] px-3 py-1.5 text-[11.5px] font-medium text-white transition-colors hover:bg-[#0077ED]"
            >
              <FolderPlus size={13} />
              <span>{creating ? "收起" : "新建库"}</span>
            </button>
          </div>

          {creating && (
            <ProjectCreateForm key={activeProjectId} onCreated={() => {
              setCreating(false);
              setOpen(false);
            }} />
          )}

          {error && (
            <div
              role="alert"
              className="mt-2.5 rounded-lg border border-rose-500/25 bg-rose-500/[0.08] px-2.5 py-1.5 text-[11.5px] text-rose-700"
            >
              {error}
            </div>
          )}

          <div className="mt-2.5 max-h-[240px] space-y-1 overflow-y-auto">
            {projects.map((proj) => {
              const pid = proj.id || proj.project_id || "changchun_default";
              const isCurrent = pid === activeProjectId;
              const isDefault = pid === "changchun_default" || Boolean(proj.is_default);
              return (
                <div
                  key={pid}
                  className={`flex items-center justify-between gap-2 rounded-xl px-2.5 py-2 transition-colors ${
                    isCurrent
                      ? "bg-[#0071E3]/[0.09] text-[#0071E3]"
                      : "text-[#1D1D1F] hover:bg-black/[0.04]"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      trigger.current?.focus({ preventScroll: true });
                      void switchProject(pid);
                      setOpen(false);
                    }}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="truncate text-[12.5px] font-medium">{proj.name}</div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-[#6E6E73]">
                      {proj.city && <span>{proj.city}</span>}
                      {proj.city && <span>·</span>}
                      <span className="ud-intro-mono truncate">{pid}</span>
                    </div>
                  </button>
                  <div className="flex shrink-0 items-center gap-1">
                    {isCurrent && <Check size={15} className="text-[#0071E3]" />}
                    {!isDefault && (
                      <button
                        type="button"
                        aria-label={`删除工程库 ${proj.name}`}
                        title="删除此工程库"
                        disabled={deletingId === pid}
                        onClick={() => void handleDelete(pid, proj.name)}
                        className="grid size-7 place-items-center rounded-lg text-[#86868B] transition-colors hover:bg-rose-500/10 hover:text-rose-600"
                      >
                        {deletingId === pid ? (
                          <Loader2 size={13} className="animate-spin" />
                        ) : (
                          <Trash2 size={13} />
                        )}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
