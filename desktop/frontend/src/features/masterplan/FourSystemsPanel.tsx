import { useEffect, useId, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { MarkdownMessage } from "../../components/ui/MarkdownMessage";
import { apiGet, streamSSE } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { applySseTextEvent, StudioFeatureSlots } from "../studioFeature";

const SYSTEMS = [
  { key: "traffic_slow", section: "traffic_system", title: "综合交通与慢行系统" },
  { key: "public_open_space", section: "public_space", title: "公共开敞空间系统" },
  { key: "morphology_skyline", section: "building_form", title: "建筑形态与天际线控制" },
  { key: "heritage_color", section: "landscape_style", title: "历史风貌与色彩材质" },
  { key: "industry_commercial", section: "industry_planning", title: "产业业态与商业运营" },
] as const;

type System = typeof SYSTEMS[number];
type Content = Partial<Record<System["section"], string>>;
type Snapshot = { scope: string; values: Content; verified: boolean; error?: string };
type Stream = { scope: string; section: System["section"]; text: string; error?: string };

function identity(project: string, plot?: { plot_id?: string | number; name?: string } | null) {
  return JSON.stringify([project, String(plot?.plot_id ?? "").trim(), String(plot?.name ?? "").trim()]);
}

function stillCurrent(scope: string) {
  const state = useStudioStore.getState();
  return identity(state.activeProjectId, state.lockedTargetPlot) === scope;
}

export function FourSystemsPanel({ stageTarget, inspectorTarget }: {
  tab?: string;
  stageTarget?: HTMLElement | null;
  inspectorTarget?: HTMLElement | null;
}) {
  const project = useStudioStore(state => state.activeProjectId);
  const plot = useStudioStore(state => state.lockedTargetPlot);
  const inspectorOpen = useStudioStore(state => state.inspectorOpen);
  const drawer = Boolean(inspectorTarget && inspectorOpen);
  const scope = identity(project, plot);
  const plotId = String(plot?.plot_id ?? "").trim();
  const plotName = String(plot?.name ?? "").trim();
  const panelId = useId();
  const [expanded, setExpanded] = useState<System["section"] | null>("traffic_system");
  // User edits stay in this mounted workspace, separately from server text and in-flight partials.
  const [drafts, setDrafts] = useState<Record<string, Content>>({});
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [stream, setStream] = useState<Stream | null>(null);
  const [reload, setReload] = useState(0);
  const pending = useRef<{ controller?: AbortController } | null>(null);
  const saved = snapshot?.scope === scope ? snapshot : null;
  const live = stream?.scope === scope ? stream : null;
  const busy = Boolean(live && !live.error);

  useEffect(() => {
    let mounted = true;
    setStream(null);
    setSnapshot(null);
    if (project) apiGet<any>("/api/v1/delivery/stage09/state", { project_id: project }).then(res => {
      if (!mounted || !stillCurrent(scope)) return;
      const samePlot = res?.target_plot && identity(project, res.target_plot) === scope;
      if (!res || typeof res !== "object" || Array.isArray(res) || (res.status && res.status !== "ok")
        || (res.project_id != null && res.project_id !== project) || (plotId && res.target_plot && !samePlot)) {
        throw new Error("scope");
      }
      const values: Content = {};
      for (const { section, key, title } of SYSTEMS) {
        const value = [res[section], res.systems?.[key], res.systems?.[section], res.systems?.[title]]
          .find(candidate => typeof candidate === "string" && candidate.trim());
        if (value !== undefined) values[section] = value;
      }
      setSnapshot({ scope, values, verified: Boolean(res.project_id === project && plotId && plotName && samePlot) });
    }).catch(() => {
      if (mounted && stillCurrent(scope)) setSnapshot({
        scope, values: {}, verified: false, error: "未能核对当前工程与地块，请重新读取专项正文。",
      });
    });
    return () => {
      mounted = false;
      const previous = pending.current;
      pending.current = null;
      previous?.controller?.abort();
    };
  }, [scope, project, plotId, plotName, reload]);

  function generate({ key, section }: System) {
    if (!saved?.verified || !stillCurrent(scope) || pending.current || busy || expanded !== section) return;
    const job: { controller?: AbortController } = {};
    pending.current = job;
    setStream({ scope, section, text: "" });
    const current = () => pending.current === job && stillCurrent(scope);
    const fail = (message: string) => {
      if (!current()) return;
      pending.current = null;
      setStream({ scope, section, text: "", error: message });
    };
    let text = "";
    try {
      job.controller = streamSSE("/api/v1/delivery/stage09/generate/stream", {
        project_id: project, target_plot_id: plotId, target_plot_name: plotName, system_key: key, section,
      }, (event, eventType) => {
        if (!current()) return;
        if (event?.section !== section || event.project_id !== project
          || String(event.target_plot_id ?? "") !== plotId || event.target_plot_name !== plotName) {
          fail("生成回执与当前工程、地块或专项不符，未应用。");
          job.controller?.abort();
          return;
        }
        if (eventType === "done" || event.type === "done") {
          if (typeof event.content !== "string" || !event.content.trim()) return fail("未收到完整正文。");
          pending.current = null;
          setSnapshot(prev => prev?.scope === scope
            ? { ...prev, values: { ...prev.values, [section]: event.content } } : prev);
          setStream(null);
          return;
        }
        const next = applySseTextEvent(text, event, eventType);
        if (next.changed) {
          text = next.next;
          setStream({ scope, section, text });
        }
      }, () => fail("未收到完成回执，请核对工程正文。"), error => fail("生成中断：" + error.message));
    } catch {
      fail("未能启动专项生成。");
    }
  }

  const controls = (
    <div className={drawer ? "px-3.5 pb-4" : "mb-3"}>
      <InspectorSection title="专项系统目录">
        <div className={drawer ? "space-y-1.5" : "grid gap-2 sm:grid-cols-2 lg:grid-cols-5"}>
          {SYSTEMS.map(({ section, title }) => {
            const active = section === expanded;
            const status = live?.section === section ? (live.error ? "生成未完成" : "正在生成…")
              : drafts[scope]?.[section] !== undefined ? "本页草稿" : saved?.values[section] ? "工程正文"
              : !project ? "未选工程" : !saved ? "读取中…" : saved.error ? "读取失败" : "暂无正文";
            const Icon = active ? ChevronDown : ChevronRight;
            return <button key={section} type="button" aria-label={(active ? "收起" : "展开") + title}
              aria-controls={panelId + section} aria-expanded={active}
              onClick={() => setExpanded(prev => prev === section ? null : section)}
              className="w-full rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3 py-2.5 text-left hover:bg-[var(--surface-paper)] focus-visible:outline-2 focus-visible:outline-[var(--accent)] aria-expanded:border-[var(--accent)] aria-expanded:bg-[var(--accent-tint)]">
              <span className="flex items-center justify-between gap-2 text-[12.5px] font-semibold">
                {title}<Icon size={15} aria-hidden="true" />
              </span>
              <span className="mt-1 block text-[11px] text-[var(--label-secondary)]">{status}</span>
            </button>;
          })}
        </div>
      </InspectorSection>
    </div>
  );

  return <StudioFeatureSlots stageTarget={stageTarget} inspectorTarget={inspectorTarget}
    inspector={drawer ? controls : null}
    stage={<div className="mx-auto w-full max-w-[840px] p-4">
      {!drawer && controls}
      {SYSTEMS.map(system => {
        const { section, title } = system;
        const draft = drafts[scope]?.[section];
        const original = saved?.values[section] ?? "";
        const progress = live?.section === section ? live : null;
        const streaming = Boolean(progress && !progress.error);
        return <div key={section} id={panelId + section} hidden={expanded !== section}>
          {expanded === section && <section aria-label={title} className="apple-surface-group space-y-3 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold">{title}</h2>
              <AppleButton variant="prominent" size="sm" loading={streaming} disabled={busy || !saved?.verified}
                aria-label={"生成" + title} onClick={() => generate(system)}>
                <Sparkles size={13} />{streaming ? "正在生成…" : "生成专项方案"}
              </AppleButton>
            </div>
            {saved?.error && <p role="alert" className="text-xs text-[var(--status-err)]">{saved.error}</p>}
            <div className="text-xs leading-relaxed text-[var(--label-secondary)]">
              {!project ? "请先打开工程。" : !saved ? "正在读取工程专项…" : saved.verified
                ? "生成目标：" + plotName + "。生成将更新工程专项正文，可能消耗模型额度。"
                : "请在地块评分中锁定目标并核对工程后再生成。"}
              {project && saved && !saved.verified && <button type="button" className="ml-2 text-[var(--accent)] underline"
                onClick={() => setReload(value => value + 1)}>重新读取</button>}
            </div>
            {progress?.error && <p role="alert" className="text-xs text-[var(--status-err)]">{progress.error}</p>}
            <p className="text-xs text-[var(--label-secondary)]">
              {draft !== undefined ? "本页草稿" : original ? "工程专项正文（非地块独立存档）" : "专项草稿"}
              {" · 手动编辑仅在本页保留，离开后不保存。"}
            </p>
            <textarea aria-label={title} value={draft ?? original} rows={8} disabled={!project}
              placeholder="尚无正文，可直接起草。" className="apple-field w-full p-3.5 text-[13px] leading-[1.72]"
              onChange={event => {
                const value = event.target.value;
                if (stillCurrent(scope)) setDrafts(prev => ({
                  ...prev, [scope]: { ...prev[scope], [section]: value },
                }));
              }} />
            {streaming && (
              <div role="status" className="rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3">
                <MarkdownMessage content={progress?.text || "等待模型返回…"} />
              </div>
            )}
            {draft !== undefined && original && <details className="text-sm">
              <summary className="cursor-pointer text-[var(--accent)]">查看工程专项正文（草稿未覆盖）</summary>
              <div className="mt-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3">
                <MarkdownMessage content={original} />
              </div>
            </details>}
          </section>}
        </div>;
      })}
    </div>} />;
}
