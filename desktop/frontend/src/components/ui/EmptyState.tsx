import type { ReactNode } from "react";

export function EmptyState({ message, action, error }: { message: string; action?: ReactNode; error?: boolean }) {
  return <div role={error ? "alert" : "status"} className="grid justify-items-center gap-2 px-4 py-8 text-center text-sm text-[var(--label-secondary)]">
    <p>{message}</p>{action}
  </div>;
}

export function InlineSkeleton({ label = "正在载入" }: { label?: string }) {
  return <div role="status" aria-label={label} className="my-2 h-8 rounded-md bg-[var(--surface-secondary)]" />;
}
