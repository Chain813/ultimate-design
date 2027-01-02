import { useEffect, useMemo, useRef, useState } from "react";
import {
  Download,
  ExternalLink,
  FileCode2,
  FileText,
  Image as ImageIcon,
  RefreshCw,
  RotateCcw,
  Search,
} from "lucide-react";
import type { ArtifactRecord } from "../../store/artifactStore";
import { MarkdownMessage } from "../ui/MarkdownMessage";
import {
  countOccurrences,
  detectArtifactKind,
  replaceAllOccurrences,
  replaceNextOccurrence,
  resolveDownloadFilename,
  wrapSvgForSandbox,
} from "./artifactEditorUtils";
import {
  ARTIFACT_IFRAME_SANDBOX,
  buildSandboxedHtmlDoc,
  sanitizeArtifactUrl,
  validateArtifactPostMessage,
} from "./artifactSecurity";

export {
  ARTIFACT_CSP,
  ARTIFACT_IFRAME_SANDBOX,
  buildSandboxedHtmlDoc,
  sanitizeArtifactUrl,
  validateArtifactPostMessage,
} from "./artifactSecurity";

type ViewMode = "preview" | "code" | "split";

export function ArtifactViewer({ artifact }: { artifact: ArtifactRecord }) {
  const [renderedVersion, setRenderedVersion] = useState(artifact.version);
  const [baselineContent, setBaselineContent] = useState(artifact.content ?? "");
  const [draftContent, setDraftContent] = useState(artifact.content ?? "");
  const [previewContent, setPreviewContent] = useState(artifact.content ?? "");
  const [renderedUrl, setRenderedUrl] = useState(artifact.url ?? "");
  const [viewMode, setViewMode] = useState<ViewMode>("preview");
  const [findQuery, setFindQuery] = useState("");
  const [replaceText, setReplaceText] = useState("");
  const [replaceStatus, setReplaceStatus] = useState("");
  const [findCursor, setFindCursor] = useState(0);
  const [iframeHeight, setIframeHeight] = useState<number | null>(null);
  const [updateNotice, setUpdateNotice] = useState(false);
  const [iframeKey, setIframeKey] = useState(0);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const savedScrollTopRef = useRef(0);
  const editorRef = useRef<HTMLTextAreaElement | null>(null);

  const kind = useMemo(
    () => detectArtifactKind(artifact.mimeType, artifact.title),
    [artifact.mimeType, artifact.title],
  );
  const isEdited = kind.isEditable && draftContent !== baselineContent;
  const matchCount = useMemo(
    () => countOccurrences(draftContent, findQuery),
    [draftContent, findQuery],
  );

  // When a newer version arrives while the user is reading, show a non-intrusive 3s notice instead of jolting scroll.
  useEffect(() => {
    if (artifact.version === renderedVersion) return;
    setUpdateNotice(true);
    const timer = window.setTimeout(() => setUpdateNotice(false), 3000);
    return () => window.clearTimeout(timer);
  }, [artifact.version, renderedVersion]);

  // Reset when switching to a completely different artifact ID.
  useEffect(() => {
    const nextContent = artifact.content ?? "";
    setRenderedVersion(artifact.version);
    setBaselineContent(nextContent);
    setDraftContent(nextContent);
    setPreviewContent(nextContent);
    setRenderedUrl(artifact.url ?? "");
    setViewMode("preview");
    setFindQuery("");
    setReplaceText("");
    setReplaceStatus("");
    setFindCursor(0);
    setIframeHeight(null);
    setUpdateNotice(false);
    setIframeKey((k) => k + 1);
  }, [artifact.id]);

  // 250ms debounced live sandbox re-render as the user edits source code.
  useEffect(() => {
    if (!kind.isEditable) return;
    if (draftContent === previewContent) return;
    const timer = window.setTimeout(() => {
      setPreviewContent(draftContent);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [draftContent, previewContent, kind.isEditable]);

  // Reset find cursor when query changes.
  useEffect(() => {
    setFindCursor(0);
    setReplaceStatus("");
  }, [findQuery]);

  // Strict postMessage handler bound exclusively to this iframe's contentWindow.
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const iframeWin = iframeRef.current?.contentWindow;
      const valid = validateArtifactPostMessage(
        Boolean(iframeWin && event.source === iframeWin),
        event.data,
      );
      if (!valid) return;
      if (valid.type === "ud:artifact:copy" && navigator.clipboard?.writeText) {
        void navigator.clipboard.writeText(valid.text).catch(() => {});
      } else if (valid.type === "ud:artifact:height") {
        setIframeHeight(valid.height > 0 ? Math.max(120, Math.min(20000, valid.height)) : null);
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  const handleRefresh = () => {
    savedScrollTopRef.current = scrollContainerRef.current?.scrollTop ?? 0;
    const nextContent = artifact.content ?? "";
    setRenderedVersion(artifact.version);
    setBaselineContent(nextContent);
    setDraftContent(nextContent);
    setPreviewContent(nextContent);
    setRenderedUrl(artifact.url ?? "");
    setReplaceStatus("");
    setFindCursor(0);
    setIframeHeight(null);
    setUpdateNotice(false);
    setIframeKey((k) => k + 1);
    window.requestAnimationFrame(() => {
      if (scrollContainerRef.current) {
        scrollContainerRef.current.scrollTop = savedScrollTopRef.current;
      }
    });
  };

  const handleResetSource = () => {
    setDraftContent(baselineContent);
    setPreviewContent(baselineContent);
    setFindCursor(0);
    setReplaceStatus("已恢复原文");
    window.setTimeout(() => setReplaceStatus((cur) => (cur === "已恢复原文" ? "" : cur)), 2000);
  };

  const handleReplaceNext = () => {
    if (!findQuery) return;
    const startIdx =
      editorRef.current && typeof editorRef.current.selectionStart === "number"
        ? Math.max(findCursor, editorRef.current.selectionStart)
        : findCursor;
    const result = replaceNextOccurrence(draftContent, findQuery, replaceText, startIdx);
    if (!result.replaced) {
      setReplaceStatus("未找到匹配项");
      return;
    }
    setDraftContent(result.nextText);
    setFindCursor(result.nextIndex);
    setReplaceStatus("已替换 1 处");
    window.requestAnimationFrame(() => {
      const el = editorRef.current;
      if (el) {
        el.focus({ preventScroll: true });
        el.setSelectionRange(result.nextIndex, result.nextIndex);
      }
    });
  };

  const handleReplaceAll = () => {
    if (!findQuery) return;
    const result = replaceAllOccurrences(draftContent, findQuery, replaceText);
    if (result.count === 0) {
      setReplaceStatus("未找到匹配项");
      return;
    }
    setDraftContent(result.nextText);
    setFindCursor(0);
    setReplaceStatus(`已替换 ${result.count} 处`);
  };

  const handleDownload = () => {
    if (!kind.isEditable) return;
    const mime = kind.isHtml
      ? "text/html;charset=utf-8"
      : kind.isSvg
        ? "image/svg+xml;charset=utf-8"
        : "text/markdown;charset=utf-8";
    const blob = new Blob([draftContent], { type: mime });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = resolveDownloadFilename(artifact.title, artifact.mimeType);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  };

  const safeLinkUrl = sanitizeArtifactUrl(renderedUrl, "link");
  const safeImageSrc = sanitizeArtifactUrl(renderedUrl || previewContent, "image");
  const safePdfUrl = sanitizeArtifactUrl(renderedUrl, "pdf");

  const renderPreviewPane = () => {
    if (kind.isHtml) {
      return (
        <iframe
          key={iframeKey}
          ref={iframeRef}
          title={artifact.title}
          data-testid="artifact-sandbox-iframe"
          sandbox={ARTIFACT_IFRAME_SANDBOX}
          referrerPolicy="no-referrer"
          srcDoc={buildSandboxedHtmlDoc(previewContent)}
          style={iframeHeight && viewMode === "preview" ? { height: iframeHeight } : undefined}
          className="h-full min-h-[120px] w-full border-0 bg-white"
        />
      );
    }
    if (kind.isSvg) {
      return (
        <iframe
          key={iframeKey}
          ref={iframeRef}
          title={artifact.title}
          data-testid="artifact-sandbox-iframe"
          sandbox={ARTIFACT_IFRAME_SANDBOX}
          referrerPolicy="no-referrer"
          srcDoc={buildSandboxedHtmlDoc(wrapSvgForSandbox(previewContent))}
          className="h-full min-h-[120px] w-full border-0 bg-[var(--surface-canvas)]"
        />
      );
    }
    if (kind.isImage && safeImageSrc) {
      return (
        <div className="flex min-h-full items-center justify-center bg-[var(--surface-canvas)] p-4">
          <img
            src={safeImageSrc}
            alt={artifact.title}
            referrerPolicy="no-referrer"
            className="max-h-full max-w-full rounded-md border border-[var(--sep-hairline)] object-contain"
          />
        </div>
      );
    }
    if (kind.isPdf && safePdfUrl) {
      return (
        <iframe
          key={iframeKey}
          title={artifact.title}
          data-testid="artifact-pdf-iframe"
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          src={safePdfUrl}
          className="h-full w-full border-0 bg-white"
        />
      );
    }
    if (kind.isMarkdown) {
      return (
        <div className="min-h-full bg-[var(--surface-paper)] p-3.5">
          <MarkdownMessage content={previewContent || "暂无产物正文内容。"} />
        </div>
      );
    }
    return (
      <pre className="whitespace-pre-wrap break-words p-3.5 font-sans text-xs leading-relaxed text-[var(--label-primary)]">
        {kind.isImage || kind.isPdf
          ? "产物地址未通过安全校验或暂无可预览内容。"
          : previewContent || "暂无产物正文内容。"}
      </pre>
    );
  };

  const renderEditorPane = () => (
    <div className="flex h-full min-h-0 flex-col bg-[var(--surface-canvas)]">
      {/* Inline Find / Replace Toolbar */}
      <div
        data-testid="artifact-find-replace-bar"
        className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 py-1.5 text-[11px]"
      >
        <div className="relative flex min-w-[110px] flex-1 items-center">
          <Search
            size={11}
            aria-hidden="true"
            className="pointer-events-none absolute left-2 text-[var(--label-tertiary)]"
          />
          <input
            type="text"
            data-testid="artifact-find-input"
            aria-label="查找"
            value={findQuery}
            onChange={(e) => setFindQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleReplaceNext();
              }
            }}
            placeholder="查找"
            className="apple-field h-7 w-full py-0 pl-6 pr-2 text-[11px]"
          />
        </div>
        <input
          type="text"
          data-testid="artifact-replace-input"
          aria-label="替换为"
          value={replaceText}
          onChange={(e) => setReplaceText(e.target.value)}
          placeholder="替换为"
          className="apple-field h-7 min-w-[110px] flex-1 py-0 px-2 text-[11px]"
        />
        <span
          data-testid="artifact-match-count"
          className="shrink-0 rounded bg-[var(--surface-secondary)] px-1.5 py-0.5 text-[10.5px] text-[var(--label-secondary)] tabular-nums"
        >
          {findQuery ? `${matchCount} 处匹配` : "0 处匹配"}
        </span>
        <button
          type="button"
          data-testid="artifact-replace-next-btn"
          disabled={!findQuery || matchCount === 0}
          onClick={handleReplaceNext}
          className="h-7 shrink-0 rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2 font-medium text-[var(--label-primary)] hover:bg-[var(--surface-secondary)] disabled:cursor-not-allowed disabled:opacity-45"
        >
          替换下一处
        </button>
        <button
          type="button"
          data-testid="artifact-replace-all-btn"
          disabled={!findQuery || matchCount === 0}
          onClick={handleReplaceAll}
          className="h-7 shrink-0 rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2 font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)] disabled:cursor-not-allowed disabled:opacity-45"
        >
          全部替换
        </button>
        <button
          type="button"
          data-testid="artifact-reset-source-btn"
          disabled={!isEdited}
          onClick={handleResetSource}
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2 font-medium text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)] disabled:cursor-not-allowed disabled:opacity-45"
        >
          <RotateCcw size={11} aria-hidden="true" />
          <span>重置原文</span>
        </button>
        {replaceStatus && (
          <span
            role="status"
            data-testid="artifact-replace-status"
            className="text-[10.5px] text-[var(--accent)]"
          >
            {replaceStatus}
          </span>
        )}
      </div>

      {/* Editable Monospace Source */}
      <textarea
        ref={editorRef}
        data-testid="artifact-code-editor"
        aria-label="编辑产物源代码"
        spellCheck={false}
        value={draftContent}
        onChange={(e) => setDraftContent(e.target.value)}
        className="min-h-0 flex-1 resize-none border-0 bg-[var(--surface-canvas)] p-3 font-mono text-[12px] leading-[1.6] text-[var(--label-primary)] outline-none"
      />
    </div>
  );

  return (
    <div
      data-testid="artifact-viewer"
      data-artifact-id={artifact.id}
      className="relative flex h-full min-h-0 flex-col bg-[var(--surface-paper)]"
    >
      {/* 40px Artifact Header */}
      <header className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-[var(--sep-hairline)] px-3">
        <div className="flex min-w-0 items-center gap-1.5">
          {kind.isHtml || kind.isSvg ? (
            <FileCode2 size={14} className="shrink-0 text-[var(--accent)]" />
          ) : kind.isImage ? (
            <ImageIcon size={14} className="shrink-0 text-[var(--accent)]" />
          ) : (
            <FileText size={14} className="shrink-0 text-[var(--accent)]" />
          )}
          <span
            className="truncate text-xs font-semibold text-[var(--label-primary)]"
            title={artifact.title}
          >
            {artifact.title}
          </span>
          <span className="shrink-0 rounded bg-[var(--surface-muted)] px-1.5 py-0.5 text-[10px] text-[var(--label-secondary)] tabular-nums">
            v{renderedVersion}
          </span>
          {isEdited && (
            <span
              data-testid="artifact-edited-pill"
              className="shrink-0 rounded-full bg-[var(--accent-tint)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--accent)]"
            >
              已编辑
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {kind.isEditable && (
            <div
              role="group"
              aria-label="视图模式"
              className="inline-flex items-center gap-0.5 rounded-[7px] border border-[var(--sep-hairline)] bg-[var(--surface-secondary)] p-0.5 text-[10.5px]"
            >
              {(
                [
                  ["preview", "预览"],
                  ["code", "代码"],
                  ["split", "分屏"],
                ] as const
              ).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  data-testid={`artifact-mode-${mode}`}
                  aria-pressed={viewMode === mode}
                  onClick={() => setViewMode(mode)}
                  className="rounded-[5px] px-2 py-0.5 font-medium text-[var(--label-secondary)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper)] aria-pressed:text-[var(--accent)] aria-pressed:shadow-2xs"
                >
                  {label}
                </button>
              ))}
            </div>
          )}

          {kind.isEditable && (
            <button
              type="button"
              data-testid="artifact-download-btn"
              aria-label="下载产物"
              title="下载当前内容"
              onClick={handleDownload}
              className="grid size-7 place-items-center rounded-md text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
            >
              <Download size={13} />
            </button>
          )}

          <button
            type="button"
            data-testid="artifact-refresh-btn"
            aria-label="刷新产物"
            title="刷新产物"
            onClick={handleRefresh}
            className="grid size-7 place-items-center rounded-md text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
          >
            <RefreshCw size={13} />
          </button>
          {safeLinkUrl && !kind.isHtml && !kind.isSvg && (
            <a
              href={safeLinkUrl}
              target="_blank"
              rel="noopener noreferrer"
              aria-label="在新窗口打开"
              title="在新窗口打开"
              className="grid size-7 place-items-center rounded-md text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
            >
              <ExternalLink size={13} />
            </a>
          )}
        </div>
      </header>

      {/* Non-intrusive update banner (3s auto-hide, explicit Refresh button, preserves scroll) */}
      {updateNotice && (
        <div
          role="status"
          data-testid="artifact-update-notice"
          className="absolute right-3 top-12 z-20 flex items-center gap-2 rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 py-1.5 text-[11px] shadow-md"
        >
          <span className="text-[var(--label-primary)]">产物已更新至 v{artifact.version}</span>
          <button
            type="button"
            onClick={handleRefresh}
            className="rounded bg-[var(--accent)] px-2 py-0.5 font-medium text-white hover:bg-[var(--accent-hover)]"
          >
            刷新
          </button>
        </div>
      )}

      {/* Body */}
      {kind.isEditable && viewMode === "code" ? (
        <div className="min-h-0 flex-1 overflow-hidden">{renderEditorPane()}</div>
      ) : kind.isEditable && viewMode === "split" ? (
        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-[var(--sep-hairline)] overflow-hidden lg:grid-cols-2 lg:divide-x lg:divide-y-0">
          <div className="min-h-[220px] min-w-0 overflow-hidden">{renderEditorPane()}</div>
          <div ref={scrollContainerRef} className="min-h-[220px] min-w-0 overflow-auto">
            {renderPreviewPane()}
          </div>
        </div>
      ) : (
        <div ref={scrollContainerRef} className="min-h-0 flex-1 overflow-auto">
          {renderPreviewPane()}
        </div>
      )}
    </div>
  );
}
