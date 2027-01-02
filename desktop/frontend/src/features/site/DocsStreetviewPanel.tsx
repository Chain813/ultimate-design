import { Camera, FileText, FolderOpen, KeyRound, Settings, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { MarkdownMessage } from "../../components/ui/MarkdownMessage";
import { apiPost } from "../../services/apiClient";
import {
  StreetviewDirectionCard,
  formatFriendlyStreetviewError,
  type SurveyWorkspaceModel,
} from "../site/useSurveyWorkspace";

function measured(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100
    ? value.toFixed(1) + "%" : "未测";
}

export function DocsStreetviewPanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    setSettingsOpen,
    documentTool,
    setDocumentTool,
    markitdownError,
    loadingCatalog,
    markitdownInputText,
    setMarkitdownInputText,
    markitdownResult,
    runningMarkitdown,
    streetviewPoints,
    selectedSvPointId,
    setSelectedSvPointId,
    baiduAkInput,
    setBaiduAkInput,
    svHasBaiduAk,
    svDirPath,
    svFetchLon,
    setSvFetchLon,
    svFetchLat,
    setSvFetchLat,
    svFetching,
    setSvFetching,
    svFeedback,
    setSvFeedback,
    svErrorNeedsKey,
    setSvErrorNeedsKey,
    loadAssetsCatalogAndStreetview,
    handleRunMarkitdown,
    effectiveSvPoints,
    activeSvPoint,
    streetviewDirections,
    handleMountLocalStreetviewFolder,
  } = model;

  return (
    <div className="px-3.5 pb-4">
      <div role="group" aria-label="资料工具" className="mb-3 flex flex-wrap gap-2">
        {(["text", "street"] as const).map(tool => (
          <AppleButton key={tool} type="button" aria-pressed={documentTool === tool}
            variant={documentTool === tool ? "tinted" : "plain"} onClick={() => setDocumentTool(tool)}>
            {tool === "text" ? "提取文本" : "街景与照片"}
          </AppleButton>
        ))}
      </div>
      {documentTool === "text" ? <InspectorSection
        title="提取原文与关键词"
        action={
          <AppleButton
            variant="plain"
            size="sm"
            disabled={runningMarkitdown}
            onClick={() => handleRunMarkitdown(true)}
          >
            <FileText size={12} className="text-[var(--accent)]" />
            <span>选取文档</span>
          </AppleButton>
        }
      >
        <div className="space-y-2.5">
          <label className="block space-y-1">
            <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
              粘贴文字或选择文档。结果写入当前工程的分析阶段，不加入项目资料列表。
            </span>
            <textarea
              rows={4}
              disabled={runningMarkitdown}
              value={markitdownInputText}
              onChange={(e) => setMarkitdownInputText(e.target.value)}
              className="apple-field w-full p-2.5 text-[12px] leading-relaxed"
            />
          </label>

          <AppleButton
            variant="prominent"
            className="w-full"
            onClick={() => handleRunMarkitdown(false)}
            loading={runningMarkitdown}
            disabled={!markitdownInputText.trim()}
          >
            <Sparkles size={13} />
            <span>{runningMarkitdown ? "正在提取…" : "提取粘贴的文本"}</span>
          </AppleButton>

          {runningMarkitdown && !markitdownResult && (
            <div className="ud-shimmer h-20 rounded-[10px] bg-[var(--surface-secondary)]" />
          )}

          {markitdownError && <p role="alert" className="text-xs text-[var(--status-err)]">{markitdownError}</p>}
          {markitdownResult && (
            <div className="apple-inset-group space-y-2 p-3">
              {markitdownResult.partial && <p role="status" className="text-xs">仅提取了部分文字，请核对原文。</p>}
              {!markitdownResult.keywords.length && <p className="text-xs">未匹配到规划关键词。</p>}
              <div className="flex flex-wrap items-center gap-1.5">
                {markitdownResult.keywords.map((kw, i) => (
                  <span key={i} className="apple-badge-accent">
                    {kw}
                  </span>
                ))}
              </div>
              <div className="max-h-44 overflow-y-auto rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2.5">
                <MarkdownMessage content={markitdownResult.markdown} compact />
              </div>
            </div>
          )}
        </div>
      </InspectorSection> : <InspectorSection
        title="四向照片与街景指标"
        action={
          <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--label-secondary)]">
            <span>{svHasBaiduAk ? "AK 已配置" : "离线/本地"}</span>
          </span>
        }
      >
        <div className="space-y-3">
          {effectiveSvPoints.length > 0 && (
            <label className="block space-y-1">
              <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
                采样点位
              </span>
              <select
                value={selectedSvPointId}
                onChange={(e) => setSelectedSvPointId(e.target.value)}
                className="apple-field h-8 w-full px-2.5 text-[12.5px]"
              >
                {effectiveSvPoints.map((pt) => {
                  const pid = String(pt.id || pt.point_id);
                  return (
                    <option key={pid} value={pid}>
                      {pt.name || pid}
                    </option>
                  );
                })}
              </select>
            </label>
          )}

          {/* Clean 3-column neutral tabular indicators (no rainbow tiles) */}
          <dl className="grid grid-cols-3 gap-2 ud-tabular">
            <div className="apple-stat-tile">
              <dt className="text-[10.5px] text-[var(--label-secondary)]">绿视率 GVI</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {measured(activeSvPoint?.gvi)}
              </dd>
            </div>
            <div className="apple-stat-tile">
              <dt className="text-[10.5px] text-[var(--label-secondary)]">天空开阔</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {measured(activeSvPoint?.svf)}
              </dd>
            </div>
            <div className="apple-stat-tile">
              <dt className="text-[10.5px] text-[var(--label-secondary)]">界面占比</dt>
              <dd className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
                {measured(activeSvPoint?.bvi)}
              </dd>
            </div>
          </dl>

          {/* Streetview Fetcher & Local Folder Mount */}
          <div className="apple-inset-group space-y-2 p-3">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <span className="text-[12px] font-medium text-[var(--label-primary)]">
                采集或挂载街景影像
              </span>
              <div className="flex items-center gap-1">
                {!svHasBaiduAk && (
                  <AppleButton
                    variant="plain"
                    size="sm"
                    onClick={() => setSettingsOpen(true)}
                  >
                    <KeyRound size={12} className="text-[var(--accent)]" />
                    <span>填 AK</span>
                  </AppleButton>
                )}
                <AppleButton
                  variant="bordered"
                  size="sm"
                  onClick={handleMountLocalStreetviewFolder}
                >
                  <FolderOpen size={12} />
                  <span>本地目录</span>
                </AppleButton>
              </div>
            </div>

            <input
              type="password"
              value={baiduAkInput}
              onChange={(e) => setBaiduAkInput(e.target.value)}
              placeholder={
                svHasBaiduAk
                  ? "已保存百度 AK（留空直接使用）"
                  : "粘贴百度地图服务端 AK（可选）"
              }
              className="apple-field h-8 w-full px-2.5 text-[12px]"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                type="text"
                value={svFetchLon}
                onChange={(e) => setSvFetchLon(e.target.value)}
                placeholder="经度 Lon"
                className="apple-field ud-tabular h-8 px-2.5 text-[12px]"
              />
              <input
                type="text"
                value={svFetchLat}
                onChange={(e) => setSvFetchLat(e.target.value)}
                placeholder="纬度 Lat"
                className="apple-field ud-tabular h-8 px-2.5 text-[12px]"
              />
            </div>

            <AppleButton
              variant="tinted"
              className="w-full"
              loading={svFetching}
              onClick={async () => {
                if (!svHasBaiduAk && !baiduAkInput.trim()) {
                  setSvErrorNeedsKey(true);
                  setSvFeedback("尚未配置百度地图服务端密钥（AK），请点击「填 AK」或在上方输入。");
                  return;
                }
                setSvFetching(true);
                setSvErrorNeedsKey(false);
                setSvFeedback("");
                try {
                  const r = await apiPost<any>("/api/v1/assets/streetview/fetch", {
                    ak: baiduAkInput.trim() || undefined,
                    lon: Number(svFetchLon),
                    lat: Number(svFetchLat),
                  });
                  setSvFeedback(
                    `已抓取 ${r.folder} 共 ${r.saved_files?.length || 0} 张高清街景`,
                  );
                  setBaiduAkInput("");
                  await loadAssetsCatalogAndStreetview();
                  if (r.folder) setSelectedSvPointId(r.folder);
                } catch (err: any) {
                  const raw = String(err?.message || "");
                  setSvErrorNeedsKey(true);
                  setSvFeedback(formatFriendlyStreetviewError(raw));
                } finally {
                  setSvFetching(false);
                }
              }}
            >
              <Camera size={13} />
              <span>{svFetching ? "正在抓取四向街景…" : "按坐标抓取四向街景"}</span>
            </AppleButton>

            {(svFeedback || svDirPath) && (
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--label-secondary)]">
                <span className="min-w-0 flex-1 break-words">
                  {svFeedback || `目录：${svDirPath}`}
                </span>
                {svErrorNeedsKey && (
                  <button
                    type="button"
                    onClick={() => setSettingsOpen(true)}
                    className="inline-flex items-center gap-1 font-medium text-[var(--accent)] hover:underline"
                  >
                    <Settings size={11} />
                    <span>打开设置</span>
                  </button>
                )}
              </div>
            )}
          </div>

          {loadingCatalog && streetviewPoints.length === 0 ? (
            <div className="grid grid-cols-2 gap-2">
              {[0, 1, 2, 3].map((sk) => (
                <div key={sk} className="ud-shimmer h-28 rounded-[10px] bg-[var(--surface-secondary)]" />
              ))}
            </div>
          ) : streetviewPoints.length === 0 ? (
            <div className="rounded-[10px] border border-dashed border-[var(--sep-strong)] bg-[var(--surface-canvas)] p-4 text-center">
              <Camera size={18} className="mx-auto text-[var(--label-tertiary)]" />
              <div className="mt-1.5 text-[12.5px] font-medium text-[var(--label-primary)]">
                尚未挂载四向街景
              </div>
              <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                可按坐标在线采集，或直接挂载本地实地调研照片目录。
              </p>
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                <AppleButton size="sm" variant="bordered" onClick={handleMountLocalStreetviewFolder}>
                  <FolderOpen size={12} />
                  <span>挂载本地目录</span>
                </AppleButton>
                <AppleButton size="sm" variant="plain" onClick={() => setSettingsOpen(true)}>
                  <Settings size={12} />
                  <span>配置密钥</span>
                </AppleButton>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              {streetviewDirections.map((item) => (
                <StreetviewDirectionCard
                  key={`${selectedSvPointId}-${item.code}`}
                  code={item.code}
                  label={item.label}
                  url={item.url}
                  pointId={selectedSvPointId}
                  onOpenSettings={() => setSettingsOpen(true)}
                />
              ))}
            </div>
          )}
        </div>
      </InspectorSection>}
    </div>
  );
}
