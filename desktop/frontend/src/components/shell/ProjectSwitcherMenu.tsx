import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, ChevronDown, Database, FolderPlus, Loader2, Trash2 } from "lucide-react";
import { apiGet } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";

export interface StudioCityPreset {
  id: string;
  name: string;
  city: string;
  bbox?: [number, number, number, number];
  clone_default?: boolean;
}

export function ProjectSwitcherMenu() {
  const {
    activeProjectId,
    projects,
    switchProject,
    createProject,
    deleteProject,
    navigateToStudio,
  } = useStudioStore();

  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [presets, setPresets] = useState<StudioCityPreset[]>([]);
  const [presetId, setPresetId] = useState<string>("custom_blank");
  const [name, setName] = useState("");
  const [city, setCity] = useState("");
  const [cloneDefault, setCloneDefault] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);

  const activeProject =
    projects.find((item) => item.id === activeProjectId) ?? projects[0];

  // Fetch 16-city presets when menu opens
  useEffect(() => {
    if (!open || presets.length > 0) return;
    void apiGet<{ presets?: StudioCityPreset[] }>("/api/v1/assets/studio-presets")
      .then((res) => {
        if (Array.isArray(res?.presets) && res.presets.length > 0) {
          setPresets(res.presets);
        }
      })
      .catch(() => {});
  }, [open, presets.length]);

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
        setOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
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

  const handlePresetChange = (nextId: string) => {
    setPresetId(nextId);
    const chosen = presets.find((p) => p.id === nextId);
    if (chosen) {
      setName(chosen.name);
      setCity(chosen.city);
      setCloneDefault(Boolean(chosen.clone_default));
    } else {
      setCloneDefault(false);
    }
  };

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    if (submitting) return;
    const chosen = presets.find((p) => p.id === presetId);
    const finalName = name.trim() || chosen?.name || "";
    const finalCity = city.trim() || chosen?.city || "";
    if (!finalName) {
      setError("请输入项目名称，或先选择一个城市预设。");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      await createProject({
        name: finalName,
        city: finalCity || "自定义城市",
        preset_id: chosen ? chosen.id : undefined,
        bbox: chosen?.bbox,
        clone_default: cloneDefault,
      });
      setName("");
      setCity("");
      setPresetId("custom_blank");
      setCloneDefault(false);
      setCreating(false);
      setOpen(false);
      if (!cloneDefault) {
        navigateToStudio("site", "intake");
      }
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "无法创建项目库，请确认本地服务已启动。",
      );
    } finally {
      setSubmitting(false);
    }
  };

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
    <div ref={rootRef} className="relative flex min-w-0 items-center gap-1">
      <button
        type="button"
        data-testid="project-switcher-btn"
        aria-haspopup="dialog"
        aria-expanded={open}
        title="切换或新建项目库"
        onClick={() => {
          setOpen((v) => !v);
          setError("");
        }}
        className="inline-flex h-8 max-w-[min(34vw,300px)] items-center gap-1.5 rounded-lg px-2 text-xs font-semibold text-[#1D1D1F] transition-colors hover:bg-black/[0.06] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
      >
        <Database size={14} className="shrink-0 text-[#0071E3]" />
        <span className="truncate">{activeProject?.name ?? "默认项目库"}</span>
        <ChevronDown
          size={13}
          className={`shrink-0 text-[#6E6E73] transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      <button
        type="button"
        data-testid="toolbar-new-project-btn"
        title="新建独立工程库"
        onClick={() => {
          setOpen(true);
          setCreating(true);
          setError("");
        }}
        className="inline-flex h-7 shrink-0 items-center gap-1 rounded-full bg-[#0071E3]/[0.09] px-2.5 text-[11.5px] font-medium text-[#0071E3] transition-colors hover:bg-[#0071E3]/[0.16] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
      >
        <FolderPlus size={13} />
        <span className="hidden md:inline">新建库</span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="多工程工作库管理"
          data-testid="project-switcher-popover"
          className="fixed left-3 top-[60px] z-50 w-[min(392px,calc(100vw-24px))] rounded-2xl border border-black/[0.08] bg-white/96 p-3.5 text-[#1D1D1F] shadow-[0_20px_50px_rgba(15,23,42,0.18)] backdrop-blur-xl"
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
              onClick={() => {
                setCreating((v) => !v);
                setError("");
              }}
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[#0071E3] px-3 py-1.5 text-[11.5px] font-medium text-white transition-colors hover:bg-[#0077ED]"
            >
              <FolderPlus size={13} />
              <span>{creating ? "收起" : "新建项目"}</span>
            </button>
          </div>

          {creating && (
            <form
              onSubmit={handleCreate}
              data-testid="new-project-form"
              className="mt-3 space-y-2.5 rounded-xl border border-black/[0.07] bg-[#F5F7FA] p-3"
            >
              <div className="text-[11.5px] font-semibold text-[var(--label-primary)]">
                新建独立项目
              </div>

              <div>
                <label className="mb-1 block text-[11px] font-medium text-[#515154]">
                  城市预设或空白项目
                </label>
                <select
                  data-testid="new-project-preset"
                  value={presetId}
                  onChange={(event) => handlePresetChange(event.target.value)}
                  className="h-8 w-full rounded-lg border border-black/[0.12] bg-white px-2.5 text-[12px] text-[#1D1D1F]"
                >
                  <option value="custom_blank">自定义空白基地</option>
                  {presets.map((preset) => (
                    <option key={preset.id} value={preset.id}>
                      {preset.city} · {preset.name}
                    </option>
                  ))}
                </select>
              </div>

              <input
                type="text"
                data-testid="new-project-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="项目名称，例如：南京老门东更新设计"
                className="h-8 w-full rounded-lg border border-black/[0.12] bg-white px-2.5 text-[12px] text-[#1D1D1F]"
                required
              />

              <div className="flex items-center gap-2">
                <input
                  type="text"
                  data-testid="new-project-city"
                  value={city}
                  onChange={(event) => setCity(event.target.value)}
                  placeholder="所在城市，例如：南京市"
                  className="h-8 flex-1 rounded-lg border border-black/[0.12] bg-white px-2.5 text-[12px] text-[#1D1D1F]"
                />
                <button
                  type="submit"
                  data-testid="new-project-submit"
                  disabled={submitting}
                  className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-[#0071E3] px-3.5 text-[12px] font-medium text-white transition-colors hover:bg-[#0077ED] disabled:opacity-55"
                >
                  {submitting && <Loader2 size={13} className="animate-spin" />}
                  <span>创建并切换</span>
                </button>
              </div>

              <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-[#515154] select-none">
                <input
                  type="checkbox"
                  checked={cloneDefault}
                  onChange={(event) => setCloneDefault(event.target.checked)}
                  className="accent-[#0071E3]"
                />
                <span>复制示范项目底图（新建其他城市请取消勾选）</span>
              </label>
            </form>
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
