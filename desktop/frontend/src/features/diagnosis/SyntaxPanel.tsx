import { CheckCircle2, Copy, KeyRound, PenTool, RefreshCw, Sparkles, Square, Trash2 } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { MarkdownMessage } from "../../components/ui/MarkdownMessage";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

const DIAG_REPORT_TABS = [
  { id: "ai-report", label: "空间诊断报告" },
  { id: "special-analysis", label: "文化 / 产业 / 人口" },
] as const;

const SYNTAX_SCOPE_OPTIONS = [
  { id: "full", label: "项目全路网" },
  { id: "boundary", label: "研究区红线" },
  { id: "custom_polygon", label: "地图手绘范围" },
] as const;

export function SyntaxPanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    setSettingsOpen,
    spatialSyntaxSummary,
    diagInnerTab,
    setDiagInnerTab,
    runningSyntax,
    syntaxToast,
    syntaxError,
    syntaxScopeMode,
    setSyntaxScopeMode,
    syntaxBufferM,
    setSyntaxBufferM,
    syntaxIncludeOsm,
    setSyntaxIncludeOsm,
    syntaxIncludeFootpaths,
    setSyntaxIncludeFootpaths,
    osmContextMeta,
    mapDrawMode,
    setMapDrawMode,
    syntaxScopePolygon,
    setSyntaxScopePolygon,
    aiReportText,
    aiReportStreaming,
    setAiReportStreaming,
    aiReportNeedsKeyHint,
    copiedReport,
    setCopiedReport,
    aiReportAbortRef,
    activeResourceType,
    resourceTexts,
    resourceStreaming,
    activePlot,
    handleRunSpatialSyntax,
    handleStreamAiReport,
    handleStreamResourceAnalysis,
  } = model;

  const activeTab = diagInnerTab === "special-analysis" ? "special-analysis" : "ai-report";

  return (
    <div className="px-3.5 pb-4">
      <InspectorSection title="全路网多半径空间句法">
        <div className="space-y-3">
          <p className="text-[12px] leading-relaxed text-[var(--label-secondary)]">
            支持按项目全路网、研究区红线或 3D 地图手绘范围解算 R400m / R800m / Rn 与穿行度（可选外扩缓冲消除边界效应）。
          </p>

          <SegmentedControl
            label="空间句法计算范围"
            options={SYNTAX_SCOPE_OPTIONS}
            value={syntaxScopeMode}
            onChange={(val) => {
              const next = val as "full" | "boundary" | "custom_polygon";
              setSyntaxScopeMode(next);
              if (next !== "custom_polygon" && mapDrawMode === "syntax-scope") {
                setMapDrawMode("none");
              }
            }}
          />

          {syntaxScopeMode === "custom_polygon" && (
            <div className="space-y-1.5 rounded-[10px] border border-amber-200 bg-amber-50/60 p-2.5 text-[11.5px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-amber-900">
                  {mapDrawMode === "syntax-scope"
                    ? "绘制中：请在左侧 3D 地图左键依次点击落点"
                    : syntaxScopePolygon
                    ? `已锁定手绘范围（${syntaxScopePolygon.properties?.vertex_count || "多"} 边形）`
                    : "尚未绘制自定义计算范围"}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <AppleButton
                  variant={mapDrawMode === "syntax-scope" ? "prominent" : "tinted"}
                  size="sm"
                  onClick={() =>
                    setMapDrawMode(mapDrawMode === "syntax-scope" ? "none" : "syntax-scope")
                  }
                >
                  <PenTool size={12} />
                  <span>
                    {mapDrawMode === "syntax-scope"
                      ? "退出绘制"
                      : syntaxScopePolygon
                      ? "重新手绘范围"
                      : "在地图上手绘范围"}
                  </span>
                </AppleButton>
                {syntaxScopePolygon && (
                  <AppleButton
                    variant="plain"
                    size="sm"
                    onClick={() => setSyntaxScopePolygon(null)}
                  >
                    <Trash2 size={11} />
                    <span>清除</span>
                  </AppleButton>
                )}
              </div>
            </div>
          )}

          {syntaxScopeMode !== "full" && (
            <label className="flex items-center justify-between gap-2 text-[11.5px] text-[var(--label-secondary)]">
              <span>防边界效应外扩计算缓冲（仅输出范围内结果）</span>
              <select
                value={syntaxBufferM}
                onChange={(e) => setSyntaxBufferM(Number(e.target.value) || 0)}
                className="apple-field h-7 px-2 text-[11.5px]"
              >
                <option value={0}>0 m（严格范围内）</option>
                <option value={400}>+400 m（步行圈缓冲）</option>
                <option value={800}>+800 m（街区圈缓冲）</option>
              </select>
            </label>
          )}

          <div className="space-y-1.5 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-2 text-[11.5px]">
            <label className="flex items-center gap-2 text-[var(--label-primary)]">
              <input
                type="checkbox"
                checked={Boolean(syntaxIncludeOsm && osmContextMeta?.mounted)}
                disabled={!osmContextMeta?.mounted}
                onChange={(e) => setSyntaxIncludeOsm(e.target.checked)}
              />
              <span className={!osmContextMeta?.mounted ? "text-[var(--label-tertiary)]" : ""}>
                融合红线外 OSM 语境路网
                {osmContextMeta?.mounted
                  ? `（${osmContextMeta.region || ""} · ${osmContextMeta.snapshot_date || osmContextMeta.data_year}）`
                  : "（需先在 01 基地建库挂载 3D 周边底图）"}
              </span>
            </label>
            <label className="flex items-center gap-2 text-[var(--label-secondary)]">
              <input
                type="checkbox"
                checked={syntaxIncludeFootpaths}
                onChange={(e) => setSyntaxIncludeFootpaths(e.target.checked)}
              />
              <span>包含细碎步行小径 / 台阶（O(N) 优化算法已默认开启）</span>
            </label>
          </div>

          <AppleButton
            variant="prominent"
            className="w-full"
            onClick={handleRunSpatialSyntax}
            loading={runningSyntax}
          >
            <RefreshCw size={13} className={runningSyntax ? "animate-spin" : ""} />
            <span>{runningSyntax ? "正在解算空间句法…" : "运行多半径空间句法计算"}</span>
          </AppleButton>

          {syntaxError && (
            <div
              role="alert"
              className="rounded-[10px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700"
            >
              {syntaxError}
            </div>
          )}

          {syntaxToast && (
            <div
              role="status"
              className="flex items-start gap-2 rounded-[10px] bg-[var(--status-ok-tint)] px-3 py-2 text-[12px] text-[var(--status-ok)]"
            >
              <CheckCircle2 size={14} className="mt-0.5 shrink-0" />
              <span>{syntaxToast}</span>
            </div>
          )}

          {/* Clean 2-column inspector stat tiles (never crushed into 5 narrow slivers) */}
          <dl className="grid grid-cols-2 gap-2 ud-tabular">
            <div className="apple-stat-tile col-span-2 flex items-baseline justify-between gap-2">
              <div>
                <dt className="text-[11px] text-[var(--label-secondary)]">解算路网轴线段</dt>
                <dd className="mt-0.5 text-[18px] font-semibold text-[var(--label-primary)]">
                  {spatialSyntaxSummary?.total_segments !== undefined && spatialSyntaxSummary?.total_segments !== null
                    ? Number(spatialSyntaxSummary.total_segments).toLocaleString()
                    : "--"}{" "}
                  <span className="text-[12px] font-normal text-[var(--label-secondary)]">段</span>
                </dd>
                {(spatialSyntaxSummary?.osm_segments || 0) > 0 && (
                  <div className="text-[10px] text-[var(--label-tertiary)]">
                    用户精测 {spatialSyntaxSummary?.user_segments ?? 0} + OSM({spatialSyntaxSummary?.osm_data_year || "2026"}) {spatialSyntaxSummary?.osm_segments ?? 0}
                    {spatialSyntaxSummary?.stitched_crossings ? ` · 桥接 ${spatialSyntaxSummary.stitched_crossings} 处` : ""}
                  </div>
                )}
              </div>
              <span className="apple-badge-neutral shrink-0">
                {spatialSyntaxSummary?.scope_mode === "boundary"
                  ? "研究区红线"
                  : spatialSyntaxSummary?.scope_mode === "custom_polygon"
                  ? "手绘范围"
                  : "全路网"}
              </span>
            </div>

            <div className="apple-stat-tile">
              <dt className="text-[11px] text-[var(--label-secondary)]">R400m 步行圈</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--accent)]">
                {spatialSyntaxSummary?.mean_int_r400 !== undefined && spatialSyntaxSummary?.mean_int_r400 !== null
                  ? Number(spatialSyntaxSummary.mean_int_r400).toFixed(3)
                  : "--"}
              </dd>
              <div className="text-[10.5px] text-[var(--label-tertiary)]">
                峰值{" "}
                {spatialSyntaxSummary?.max_int_r400 !== undefined && spatialSyntaxSummary?.max_int_r400 !== null
                  ? Number(spatialSyntaxSummary.max_int_r400).toFixed(3)
                  : "--"}
              </div>
            </div>

            <div className="apple-stat-tile">
              <dt className="text-[11px] text-[var(--label-secondary)]">R800m 街区圈</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {spatialSyntaxSummary?.mean_int_r800 !== undefined && spatialSyntaxSummary?.mean_int_r800 !== null
                  ? Number(spatialSyntaxSummary.mean_int_r800).toFixed(3)
                  : "--"}
              </dd>
              <div className="text-[10.5px] text-[var(--label-tertiary)]">
                峰值{" "}
                {spatialSyntaxSummary?.max_int_r800 !== undefined && spatialSyntaxSummary?.max_int_r800 !== null
                  ? Number(spatialSyntaxSummary.max_int_r800).toFixed(3)
                  : "--"}
              </div>
            </div>

            <div className="apple-stat-tile">
              <dt className="text-[11px] text-[var(--label-secondary)]">全局整合度 Rn</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {spatialSyntaxSummary?.mean_int_rn !== undefined && spatialSyntaxSummary?.mean_int_rn !== null
                  ? Number(spatialSyntaxSummary.mean_int_rn).toFixed(3)
                  : "--"}
              </dd>
              <div className="text-[10.5px] text-[var(--label-tertiary)]">
                峰值{" "}
                {spatialSyntaxSummary?.max_int_rn !== undefined && spatialSyntaxSummary?.max_int_rn !== null
                  ? Number(spatialSyntaxSummary.max_int_rn).toFixed(3)
                  : "--"}
              </div>
            </div>

            <div className="apple-stat-tile">
              <dt className="text-[11px] text-[var(--label-secondary)]">穿行度 Choice</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {(spatialSyntaxSummary?.mean_choice_norm ?? spatialSyntaxSummary?.mean_choice) !== undefined
                  ? Number(spatialSyntaxSummary?.mean_choice_norm ?? spatialSyntaxSummary?.mean_choice).toFixed(3)
                  : "--"}
              </dd>
              <div className="text-[10.5px] text-[var(--label-tertiary)]">
                峰值{" "}
                {(spatialSyntaxSummary?.max_choice_norm ?? spatialSyntaxSummary?.max_choice) !== undefined
                  ? Number(spatialSyntaxSummary?.max_choice_norm ?? spatialSyntaxSummary?.max_choice).toFixed(3)
                  : "--"}
              </div>
            </div>
          </dl>

          {Array.isArray(spatialSyntaxSummary?.top_roads) &&
            spatialSyntaxSummary.top_roads.length > 0 && (
              <div className="overflow-hidden rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] ud-tabular">
                <div className="border-b border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3 py-1.5 text-[11px] font-semibold text-[var(--label-secondary)]">
                  高整合度核心廊道
                </div>
                <ul className="divide-y divide-[var(--sep-hairline)]">
                  {spatialSyntaxSummary.top_roads.slice(0, 4).map((rd, idx) => (
                    <li
                      key={idx}
                      className="flex items-center justify-between gap-2 px-3 py-2 text-[12px]"
                    >
                      <span className="truncate font-medium text-[var(--label-primary)]">
                        {rd.name || rd.road_name || `廊道轴线 #${rd.id || idx + 1}`}
                      </span>
                      <span className="shrink-0 text-[11px] text-[var(--label-secondary)]">
                        R400 <strong className="font-semibold text-[var(--accent)]">{Number(rd.int_r400 ?? 0).toFixed(2)}</strong>
                        {" · "}Rn {Number(rd.int_rn ?? 0).toFixed(2)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
        </div>
      </InspectorSection>

      <InspectorSection title="AI 空间体检与专项诊断">
        <div className="space-y-3">
          <SegmentedControl
            label="空间诊断报告类型"
            options={DIAG_REPORT_TABS}
            value={activeTab}
            onChange={(next) => setDiagInnerTab(next)}
          />

          {activeTab === "ai-report" ? (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[12px] text-[var(--label-secondary)]">
                  锚定地块：{activePlot?.name || "核心片区"}
                </span>
                {aiReportStreaming ? (
                  <AppleButton
                    variant="destructive"
                    size="sm"
                    onClick={() => {
                      aiReportAbortRef.current?.abort();
                      setAiReportStreaming(false);
                    }}
                  >
                    <Square size={11} />
                    <span>停止</span>
                  </AppleButton>
                ) : (
                  <AppleButton variant="tinted" size="sm" onClick={handleStreamAiReport}>
                    <Sparkles size={12} />
                    <span>生成诊断报告</span>
                  </AppleButton>
                )}
              </div>

              <div className="min-h-[240px] max-h-[380px] overflow-y-auto rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3 text-[12px] leading-[1.68] text-[var(--label-primary)]">
                {aiReportStreaming && !aiReportText ? (
                  <div className="space-y-2.5">
                    <div className="text-[12px] font-medium text-[var(--accent)]">
                      正在融合空间指标与句法数据，生成体检报告…
                    </div>
                    <div className="ud-shimmer h-3.5 w-3/4 rounded bg-[var(--surface-secondary)]" />
                    <div className="ud-shimmer h-3.5 w-full rounded bg-[var(--surface-secondary)]" />
                    <div className="ud-shimmer h-3.5 w-5/6 rounded bg-[var(--surface-secondary)]" />
                  </div>
                ) : aiReportText ? (
                  <MarkdownMessage content={aiReportText} compact />
                ) : (
                  <p className="text-[var(--label-secondary)]">
                    点击「生成诊断报告」，系统将综合当前地块的容积率、建筑密度、绿视率与空间句法整合度，输出结构化空间体检结论。
                  </p>
                )}
              </div>

              {(aiReportText || aiReportNeedsKeyHint) && (
                <div className="flex items-center justify-between gap-2">
                  {aiReportNeedsKeyHint ? (
                    <AppleButton
                      variant="plain"
                      size="sm"
                      onClick={() => setSettingsOpen(true)}
                    >
                      <KeyRound size={12} className="text-[var(--accent)]" />
                      <span>配置模型密钥</span>
                    </AppleButton>
                  ) : (
                    <span />
                  )}
                  {aiReportText && (
                    <AppleButton
                      variant="bordered"
                      size="sm"
                      onClick={() => {
                        void navigator.clipboard?.writeText(aiReportText);
                        setCopiedReport(true);
                        window.setTimeout(() => setCopiedReport(false), 1800);
                      }}
                    >
                      <Copy size={12} />
                      <span>{copiedReport ? "已复制" : "复制全文"}</span>
                    </AppleButton>
                  )}
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-2.5">
              <div className="grid grid-cols-3 gap-1.5">
                {[
                  { key: "culture" as const, title: "历史文化", sub: "紫线肌理" },
                  { key: "industry" as const, title: "产业活力", sub: "商业业态" },
                  { key: "population" as const, title: "人口职住", sub: "公服缺口" },
                ].map((item) => {
                  const active = activeResourceType === item.key;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => handleStreamResourceAnalysis(item.key)}
                      className={`rounded-[10px] border px-2 py-2 text-left transition-colors ${
                        active
                          ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                          : "border-[var(--sep-hairline)] bg-[var(--surface-canvas)] text-[var(--label-primary)] hover:bg-[var(--surface-paper)]"
                      }`}
                    >
                      <div className="text-[12px] font-semibold">{item.title}</div>
                      <div className="mt-0.5 text-[10.5px] text-[var(--label-secondary)]">
                        {item.sub}
                      </div>
                    </button>
                  );
                })}
              </div>

              <div className="min-h-[240px] max-h-[380px] overflow-y-auto rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3 text-[12px] leading-[1.68] text-[var(--label-primary)]">
                {resourceStreaming && !resourceTexts[activeResourceType] ? (
                  <div className="space-y-2.5">
                    <div className="text-[12px] font-medium text-[var(--accent)]">
                      正在推演专项评估报告…
                    </div>
                    <div className="ud-shimmer h-3.5 w-2/3 rounded bg-[var(--surface-secondary)]" />
                    <div className="ud-shimmer h-3.5 w-full rounded bg-[var(--surface-secondary)]" />
                  </div>
                ) : resourceTexts[activeResourceType] ? (
                  <MarkdownMessage content={resourceTexts[activeResourceType]} compact />
                ) : (
                  <p className="text-[var(--label-secondary)]">
                    点击上方任一专项主题，即可触发对应维度的空间评估推演。
                  </p>
                )}
              </div>
            </div>
          )}
        </div>
      </InspectorSection>
    </div>
  );
}
