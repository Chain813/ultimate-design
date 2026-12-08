import type { ReactNode } from "react";

const colors = {
  idle: "var(--label-tertiary)",
  active: "var(--accent)",
  busy: "var(--accent)",
  ok: "var(--status-ok)",
  warn: "var(--status-warn)",
  err: "var(--status-err)",
};

export type StatusTone = keyof typeof colors;

export function StatusDot({
  status,
  tone,
  label,
}: {
  status?: StatusTone;
  tone?: StatusTone;
  label?: string;
}) {
  const key = status ?? tone ?? "idle";
  return (
    <span
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={!label}
      className="inline-block size-[6px] shrink-0 rounded-full"
      style={{ backgroundColor: colors[key] }}
    />
  );
}

export function MetricRow({
  label,
  value,
}: {
  label: ReactNode;
  value: ReactNode;
}) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-b border-[var(--sep-hairline)] py-2 text-sm">
      <span className="text-[var(--label-secondary)]">{label}</span>
      <span className="ud-tabular text-right">{value}</span>
    </div>
  );
}
