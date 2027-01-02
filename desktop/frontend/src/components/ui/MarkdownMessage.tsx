import { useState, type ComponentPropsWithoutRef, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowUpRight, Check, Copy, Sparkles } from "lucide-react";
import { executeUiAction, parseActionHref } from "../../utils/uiActionBus";

export interface MarkdownMessageProps {
  content: string;
  compact?: boolean;
  inverse?: boolean;
  className?: string;
}

const SAFE_URL_PROTOCOLS = /^(https?:|mailto:|ud-action:|#)/i;

export function sanitizeMarkdownUrl(url: string): string {
  const trimmed = String(url ?? "").trim();
  if (!trimmed) return "";
  if (SAFE_URL_PROTOCOLS.test(trimmed)) return trimmed;
  return "";
}

function extractTextFromChildren(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractTextFromChildren).join("");
  if (node && typeof node === "object" && "props" in node) {
    const props = (node as { props?: { children?: ReactNode } }).props;
    return extractTextFromChildren(props?.children);
  }
  return "";
}

function CodeBlock({
  children,
  language,
  inverse,
}: {
  children: ReactNode;
  language?: string;
  inverse?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const rawCode = extractTextFromChildren(children).replace(/\n$/, "");

  const handleCopy = () => {
    if (!navigator.clipboard?.writeText) return;
    void navigator.clipboard
      .writeText(rawCode)
      .then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1600);
      })
      .catch(() => {});
  };

  return (
    <div
      className={`my-2 overflow-hidden rounded-[8px] border ${
        inverse
          ? "border-white/20 bg-black/20"
          : "border-[var(--sep-hairline)] bg-[var(--surface-canvas)]"
      }`}
    >
      <div
        className={`flex items-center justify-between border-b px-2.5 py-1 text-[10.5px] ${
          inverse
            ? "border-white/15 text-white/80"
            : "border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] text-[var(--label-secondary)]"
        }`}
      >
        <span className="font-mono">{language || "code"}</span>
        <button
          type="button"
          aria-label="复制代码"
          onClick={handleCopy}
          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10.5px] font-medium transition-colors ${
            inverse
              ? "hover:bg-white/15 text-white/90"
              : "hover:bg-black/[0.06] text-[var(--label-secondary)] hover:text-[var(--label-primary)]"
          }`}
        >
          {copied ? (
            <>
              <Check size={11} aria-hidden="true" />
              <span>已复制</span>
            </>
          ) : (
            <>
              <Copy size={11} aria-hidden="true" />
              <span>复制</span>
            </>
          )}
        </button>
      </div>
      <pre className="overflow-x-auto p-2.5 font-mono text-[11.5px] leading-[1.55]">
        {children}
      </pre>
    </div>
  );
}

export function MarkdownMessage({
  content,
  compact = false,
  inverse = false,
  className = "",
}: MarkdownMessageProps) {
  const text = String(content ?? "");
  if (!text) return null;

  const baseText = compact ? "text-[12px] leading-[1.6]" : "text-[12.5px] leading-[1.65]";
  const colorText = inverse ? "text-white" : "text-[var(--label-primary)]";

  return (
    <div
      data-testid="markdown-message"
      className={`min-w-0 break-words ${baseText} ${colorText} ${className}`}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        urlTransform={sanitizeMarkdownUrl}
        components={{
          h1: ({ children }) => (
            <h1
              className={`mt-3 mb-1.5 first:mt-0 font-semibold tracking-[-0.015em] ${
                compact ? "text-[14px]" : "text-[15.5px]"
              }`}
            >
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2
              className={`mt-3 mb-1.5 first:mt-0 font-semibold tracking-[-0.012em] ${
                compact ? "text-[13px]" : "text-[14px]"
              }`}
            >
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3
              className={`mt-2.5 mb-1 first:mt-0 font-semibold ${
                compact ? "text-[12.5px]" : "text-[13px]"
              }`}
            >
              {children}
            </h3>
          ),
          h4: ({ children }) => (
            <h4 className="mt-2 mb-1 first:mt-0 text-[12px] font-semibold">
              {children}
            </h4>
          ),
          p: ({ children }) => (
            <p className="my-1.5 first:mt-0 last:mb-0">{children}</p>
          ),
          ul: ({ children }) => (
            <ul className="my-1.5 list-disc space-y-0.5 pl-5 first:mt-0 last:mb-0">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="my-1.5 list-decimal space-y-0.5 pl-5 first:mt-0 last:mb-0">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="leading-[1.6]">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote
              className={`my-2 rounded-r-[8px] border-l-[3px] px-3 py-1.5 first:mt-0 last:mb-0 ${
                inverse
                  ? "border-white/50 bg-white/10 text-white/90"
                  : "border-[var(--accent)]/60 bg-[var(--surface-canvas)] text-[var(--label-secondary)]"
              }`}
            >
              {children}
            </blockquote>
          ),
          hr: () => (
            <hr
              className={`my-2.5 border-0 border-t ${
                inverse ? "border-white/20" : "border-[var(--sep-hairline)]"
              }`}
            />
          ),
          strong: ({ children }) => (
            <strong className="font-semibold">{children}</strong>
          ),
          em: ({ children }) => <em className="italic">{children}</em>,
          del: ({ children }) => <del className="line-through opacity-75">{children}</del>,
          table: ({ children }) => (
            <div
              className={`my-2 w-full overflow-x-auto rounded-[8px] border ${
                inverse
                  ? "border-white/20"
                  : "border-[var(--sep-hairline)] bg-[var(--surface-paper)]"
              }`}
            >
              <table className="w-full border-collapse text-left text-[11.5px] tabular-nums">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead
              className={
                inverse
                  ? "bg-white/10 text-white"
                  : "bg-[var(--surface-canvas)] text-[var(--label-secondary)]"
              }
            >
              {children}
            </thead>
          ),
          th: ({ children }) => (
            <th
              className={`border-b px-2.5 py-1.5 font-semibold whitespace-nowrap ${
                inverse ? "border-white/15" : "border-[var(--sep-hairline)]"
              }`}
            >
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td
              className={`border-b px-2.5 py-1.5 align-top ${
                inverse ? "border-white/10" : "border-[var(--sep-hairline)]"
              }`}
            >
              {children}
            </td>
          ),
          pre: ({ children }) => {
            const child = Array.isArray(children) ? children[0] : children;
            const childClass =
              child && typeof child === "object" && "props" in child
                ? String((child as { props?: { className?: string } }).props?.className ?? "")
                : "";
            const langMatch = /language-([a-z0-9_+-]+)/i.exec(childClass);
            return (
              <CodeBlock language={langMatch?.[1]} inverse={inverse}>
                {children}
              </CodeBlock>
            );
          },
          code: ({ className: codeClass, children, ...rest }: ComponentPropsWithoutRef<"code">) => {
            const isBlock = Boolean(codeClass && /language-/.test(codeClass));
            if (isBlock) {
              return (
                <code className={codeClass} {...rest}>
                  {children}
                </code>
              );
            }
            return (
              <code
                className={`rounded px-1 py-0.5 font-mono text-[0.92em] ${
                  inverse
                    ? "bg-white/15 text-white"
                    : "bg-[var(--surface-secondary)] text-[var(--label-primary)]"
                }`}
                {...rest}
              >
                {children}
              </code>
            );
          },
          a: ({ href, children }) => {
            const cleanHref = sanitizeMarkdownUrl(href ?? "");
            if (!cleanHref) {
              return <span>{children}</span>;
            }
            const parsedAction = parseActionHref(cleanHref);
            if (parsedAction) {
              return (
                <button
                  type="button"
                  data-testid={`md-action-${parsedAction.kind}`}
                  onClick={() => executeUiAction(parsedAction)}
                  className={`mx-0.5 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11.5px] font-medium transition-colors align-baseline ${
                    inverse
                      ? "bg-white/20 text-white hover:bg-white/30"
                      : "bg-[var(--accent-tint)] text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white"
                  }`}
                >
                  <Sparkles size={11} aria-hidden="true" className="shrink-0" />
                  <span>{children || parsedAction.label}</span>
                </button>
              );
            }
            if (/^https?:\/\//i.test(cleanHref)) {
              return (
                <a
                  href={cleanHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={(e) => {
                    if (typeof window !== "undefined" && window.udDesktop?.openExternalUrl) {
                      e.preventDefault();
                      void window.udDesktop.openExternalUrl(cleanHref);
                    }
                  }}
                  className={`inline-flex items-center gap-0.5 underline underline-offset-2 ${
                    inverse ? "text-white hover:opacity-90" : "text-[var(--accent)] hover:text-[var(--accent-hover)]"
                  }`}
                >
                  <span>{children}</span>
                  <ArrowUpRight size={11} aria-hidden="true" className="shrink-0" />
                </a>
              );
            }
            return (
              <a
                href={cleanHref}
                className={inverse ? "text-white underline" : "text-[var(--accent)] underline"}
              >
                {children}
              </a>
            );
          },
          input: ({ type, checked }) => {
            if (type === "checkbox") {
              return (
                <input
                  type="checkbox"
                  checked={Boolean(checked)}
                  disabled
                  readOnly
                  className="mr-1.5 align-middle accent-[var(--accent)]"
                />
              );
            }
            return null;
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

export default MarkdownMessage;
