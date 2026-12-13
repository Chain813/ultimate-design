import { useEffect, useMemo, useState } from "react";
import { Check, Copy, Download, Eye, EyeOff, X } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { buildApiUrl } from "../../services/apiClient";

interface SvgPreviewModalProps {
  open: boolean;
  svgUrl: string;
  onClose: () => void;
}

interface ParsedLayer {
  key: string;
  index: number;
  label: string;
}

const BLOCKED_SVG_ELEMENTS = new Set([
  "script",
  "foreignobject",
  "iframe",
  "object",
  "embed",
  "link",
  "meta",
  "base",
  "style",
  "animate",
  "set",
  "animatetransform",
  "animatemotion",
  "handler",
  "listener",
]);

const SAFE_FRAGMENT_RE = /^#[A-Za-z_][\w.-]*$/;

function sanitizeSvg(raw: string): string {
  try {
    const parser = new DOMParser();
    const doc = parser.parseFromString(raw, "image/svg+xml");
    if (doc.querySelector("parsererror")) return "";
    const root = doc.documentElement;
    if (!root || root.localName.toLowerCase() !== "svg") return "";

    const allNodes = Array.from(root.getElementsByTagName("*"));
    for (const el of allNodes) {
      if (BLOCKED_SVG_ELEMENTS.has(el.localName.toLowerCase())) {
        el.remove();
      }
    }

    for (const el of [root, ...Array.from(root.getElementsByTagName("*"))]) {
      for (const attr of Array.from(el.attributes)) {
        const lowerName = attr.name.toLowerCase();
        const localName = attr.localName.toLowerCase();
        const val = attr.value.trim();
        if (lowerName.startsWith("on")) {
          el.removeAttribute(attr.name);
          continue;
        }
        if (localName === "href" || lowerName === "xlink:href" || localName === "src") {
          if (!SAFE_FRAGMENT_RE.test(val)) {
            el.removeAttribute(attr.name);
          }
        }
      }
    }
    return new XMLSerializer().serializeToString(root);
  } catch {
    return "";
  }
}

export function SvgPreviewModal({ open, svgUrl, onClose }: SvgPreviewModalProps) {
  const [rawSvg, setRawSvg] = useState("");
  const [hiddenLayers, setHiddenLayers] = useState<Record<string, boolean>>({});
  const [copied, setCopied] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, onClose]);

  useEffect(() => {
    if (!open || !svgUrl) return;
    let cancelled = false;
    setLoading(true);
    setRawSvg("");
    setError("");
    setHiddenLayers({});
    fetch(buildApiUrl(svgUrl))
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.text();
      })
      .then((txt) => {
        if (!cancelled) setRawSvg(txt);
      })
      .catch(() => {
        if (!cancelled) {
          setRawSvg("");
          setError("加载 SVG 文件失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, svgUrl]);

  const sanitized = useMemo(() => (rawSvg ? sanitizeSvg(rawSvg) : ""), [rawSvg]);

  const layers = useMemo<ParsedLayer[]>(() => {
    if (!sanitized) return [];
    try {
      const doc = new DOMParser().parseFromString(sanitized, "image/svg+xml");
      const groups = Array.from(doc.documentElement.children).filter(
        (el) => el.localName.toLowerCase() === "g",
      );
      return groups.map((g, idx) => {
        const rawId = g.getAttribute("id") || `layer-${idx + 1}`;
        return {
          key: `${idx}:${rawId}`,
          index: idx,
          label: g.getAttribute("data-name") || rawId,
        };
      });
    } catch {
      return [];
    }
  }, [sanitized]);

  const renderedSvg = useMemo(() => {
    if (!sanitized) return "";
    if (!Object.values(hiddenLayers).some(Boolean)) return sanitized;
    try {
      const doc = new DOMParser().parseFromString(sanitized, "image/svg+xml");
      const groups = Array.from(doc.documentElement.children).filter(
        (el) => el.localName.toLowerCase() === "g",
      );
      groups.forEach((g, idx) => {
        const rawId = g.getAttribute("id") || `layer-${idx + 1}`;
        if (hiddenLayers[`${idx}:${rawId}`]) {
          g.setAttribute("display", "none");
        }
      });
      return new XMLSerializer().serializeToString(doc.documentElement);
    } catch {
      return sanitized;
    }
  }, [sanitized, hiddenLayers]);

  // Render SVG exclusively inside an isolated <img src={blobUrl}> to completely prevent script/DOM injection
  const [blobUrl, setBlobUrl] = useState("");
  useEffect(() => {
    if (!renderedSvg) {
      setBlobUrl("");
      return;
    }
    const url = URL.createObjectURL(new Blob([renderedSvg], { type: "image/svg+xml;charset=utf-8" }));
    setBlobUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [renderedSvg]);

  const handleCopy = async () => {
    if (!rawSvg) return;
    try {
      await navigator.clipboard.writeText(rawSvg);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("复制失败，请使用下载按钮保存 SVG");
    }
  };

  if (!open) return null;

  return (
    <div
      data-ud-view-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
    >
      <div className="flex max-h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--sep-hairline)] px-4 py-2.5">
          <span className="text-sm font-semibold">分层矢量 SVG</span>
          <div className="flex items-center gap-2">
            <AppleButton variant="secondary" size="sm" onClick={() => void handleCopy()} disabled={!rawSvg}>
              {copied ? <Check size={13} /> : <Copy size={13} />}
              <span>{copied ? "已复制" : "复制代码"}</span>
            </AppleButton>
            <a
              href={buildApiUrl(svgUrl)}
              download
              className="inline-flex h-7 items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 text-xs font-medium text-white hover:opacity-90"
            >
              <Download size={13} /> 下载 SVG
            </a>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭"
              className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-black/5"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="flex min-h-[380px] flex-1 overflow-hidden">
          {layers.length > 0 && (
            <div className="w-52 shrink-0 overflow-auto border-r border-[var(--sep-hairline)] p-3">
              <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-[var(--label-secondary)]">
                图层 ({layers.length})
              </div>
              <div className="space-y-1">
                {layers.map((layer) => {
                  const isHidden = Boolean(hiddenLayers[layer.key]);
                  return (
                    <button
                      key={layer.key}
                      type="button"
                      onClick={() =>
                        setHiddenLayers((prev) => ({ ...prev, [layer.key]: !prev[layer.key] }))
                      }
                      className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-black/5 ${
                        isHidden ? "text-[var(--label-tertiary)] line-through" : ""
                      }`}
                    >
                      {isHidden ? <EyeOff size={13} /> : <Eye size={13} className="text-[var(--accent)]" />}
                      <span className="truncate">{layer.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div className="flex flex-1 items-center justify-center overflow-auto bg-[radial-gradient(#d1d1d6_1px,transparent_1px)] [background-size:16px_16px] p-6">
            {loading ? (
              <span className="text-xs text-[var(--label-secondary)]">加载中…</span>
            ) : error ? (
              <span className="text-xs text-[#c92a22]">{error}</span>
            ) : blobUrl ? (
              <img
                src={blobUrl}
                alt="SVG 分层预览"
                className="max-h-[65vh] max-w-full rounded-lg bg-white object-contain p-3 shadow-md"
              />
            ) : (
              <span className="text-xs text-[var(--label-secondary)]">无法解析 SVG 内容</span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
