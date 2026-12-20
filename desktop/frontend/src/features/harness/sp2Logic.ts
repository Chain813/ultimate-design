export function formatMeasured(value: number | null | undefined, unit = "", digits = 2): string {
  if (value === null || value === undefined || typeof value !== "number" || !Number.isFinite(value)) {
    return "未实测";
  }
  const rounded = Number(value.toFixed(digits));
  return `${rounded}${unit}`;
}

export function parseOptionalNumber(raw: string): number | undefined {
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  const num = Number(trimmed);
  return Number.isFinite(num) ? num : undefined;
}

export function splitHighlightSpan(
  text: string,
  start?: number | null,
  end?: number | null,
): { before: string; match: string; after: string } | null {
  if (
    typeof text !== "string" ||
    typeof start !== "number" ||
    typeof end !== "number" ||
    !Number.isInteger(start) ||
    !Number.isInteger(end) ||
    start < 0 ||
    end <= start ||
    end > text.length
  ) {
    return null;
  }
  return {
    before: text.slice(0, start),
    match: text.slice(start, end),
    after: text.slice(end),
  };
}

export function ruleStatusLabel(status: string): string {
  if (status === "ok") return "满足阈值";
  if (status === "blocked") return "触发约束";
  return "待核验/缺数据";
}

export function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function sha256File(file: File): Promise<string> {
  const buf = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return bytesToHex(new Uint8Array(digest));
}
