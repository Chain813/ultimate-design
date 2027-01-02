import { useEffect, useRef, useState } from "react";
import { ExternalLink, FileCode2, FileText, Image as ImageIcon, RefreshCw } from "lucide-react";
import type { ArtifactRecord } from "../../store/artifactStore";
import { MarkdownMessage } from "../ui/MarkdownMessage";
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

export function ArtifactViewer({ artifact }: { artifact: ArtifactRecord }) {
  const [renderedVersion, setRenderedVersion] = useState(artifact.version);
  const [renderedContent, setRenderedContent] = useState(artifact.content ?? "");
  const [renderedUrl, setRenderedUrl] = useState(artifact.url ?? "");
  const [iframeHeight, setIframeHeight] = useState<number | null>(null);
  const [updateNotice, setUpdateNotice] = useState(false);
  const [iframeKey, setIframeKey] = useState(0);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const savedScrollTopRef = useRef(0);

  // When a newer version arrives while the user is reading, show a non-intrusive 3s notice instead of jolting scroll.
  useEffect(() => {
    if (artifact.version === renderedVersion) return;
    setUpdateNotice(true);
    const timer = window.setTimeout(() => setUpdateNotice(false), 3000);
    return () => window.clearTimeout(timer);
  }, [artifact.version, renderedVersion]);

  // Reset when switching to a completely different artifact ID.
  useEffect(() => {
    setRenderedVersion(artifact.version);
    setRenderedContent(artifact.content ?? "");
    setRenderedUrl(artifact.url ?? "");
    setIframeHeight(null);
    setUpdateNotice(false);
    setIframeKey((k) => k + 1);
  }, [artifact.id]);

  // Strict postMessage handler bound exclusively to this iframe's contentWindow.
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const iframeWin = iframeRef.current?.contentWindow;
      const valid = validateArtifactPostMessage(Boolean(iframeWin && event.source === iframeWin), event.data);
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
    setRenderedVersion(artifact.version);
    setRenderedContent(artifact.content ?? "");
    setRenderedUrl(artifact.url ?? "");
    setIframeHeight(null);
    setUpdateNotice(false);
    setIframeKey((k) => k + 1);
    window.requestAnimationFrame(() => {
      if (scrollContainerRef.current) {
        scrollContainerRef.current.scrollTop = savedScrollTopRef.current;
      }
    });
  };

  const mime = artifact.mimeType.toLowerCase();
  const isHtml = mime.includes("html");
  const isMarkdown = mime.includes("markdown") || mime.endsWith("/md");
  const isImage = mime.startsWith("image/");
  const isPdf = mime.includes("pdf");
  const safeLinkUrl = sanitizeArtifactUrl(renderedUrl, "link");
  const safeImageSrc = sanitizeArtifactUrl(renderedUrl || renderedContent, "image");
  const safePdfUrl = sanitizeArtifactUrl(renderedUrl, "pdf");

  return (
    <div
      data-testid="artifact-viewer"
      data-artifact-id={artifact.id}
      className="relative flex h-full min-h-0 flex-col bg-[var(--surface-paper)]"
    >
      {/* 40px Artifact Header */}
      <header className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-[var(--sep-hairline)] px-3">
        <div className="flex min-w-0 items-center gap-1.5">
          {isHtml ? (
            <FileCode2 size={14} className="shrink-0 text-[var(--accent)]" />
          ) : isImage ? (
            <ImageIcon size={14} className="shrink-0 text-[var(--accent)]" />
          ) : (
            <FileText size={14} className="shrink-0 text-[var(--accent)]" />
          )}
          <span className="truncate text-xs font-semibold text-[var(--label-primary)]" title={artifact.title}>
            {artifact.title}
          </span>
          <span className="shrink-0 rounded bg-[var(--surface-muted)] px-1.5 py-0.5 text-[10px] text-[var(--label-secondary)] tabular-nums">
            v{renderedVersion}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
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
          {safeLinkUrl && !isHtml && (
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
      <div ref={scrollContainerRef} className="min-h-0 flex-1 overflow-auto">
        {isHtml ? (
          <iframe
            key={iframeKey}
            ref={iframeRef}
            title={artifact.title}
            data-testid="artifact-sandbox-iframe"
            sandbox={ARTIFACT_IFRAME_SANDBOX}
            referrerPolicy="no-referrer"
            srcDoc={buildSandboxedHtmlDoc(renderedContent)}
            style={iframeHeight ? { height: iframeHeight } : undefined}
            className="h-full min-h-[120px] w-full border-0 bg-white"
          />
        ) : isImage && safeImageSrc ? (
          <div className="flex min-h-full items-center justify-center bg-[var(--surface-canvas)] p-4">
            <img
              src={safeImageSrc}
              alt={artifact.title}
              referrerPolicy="no-referrer"
              className="max-h-full max-w-full rounded-md border border-[var(--sep-hairline)] object-contain"
            />
          </div>
        ) : isPdf && safePdfUrl ? (
          <iframe
            key={iframeKey}
            title={artifact.title}
            data-testid="artifact-pdf-iframe"
            sandbox="allow-scripts"
            referrerPolicy="no-referrer"
            src={safePdfUrl}
            className="h-full w-full border-0 bg-white"
          />
        ) : isMarkdown ? (
          <div className="p-3.5">
            <MarkdownMessage content={renderedContent || "暂无产物正文内容。"} />
          </div>
        ) : (
          <pre className="whitespace-pre-wrap break-words p-3.5 font-sans text-xs leading-relaxed text-[var(--label-primary)]">
            {isImage || isPdf ? "产物地址未通过安全校验或暂无可预览内容。" : renderedContent || "暂无产物正文内容。"}
          </pre>
        )}
      </div>
    </div>
  );
}
