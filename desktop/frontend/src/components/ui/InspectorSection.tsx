import { useId, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

export function InspectorSection({
  title,
  collapsible = false,
  defaultOpen = true,
  action,
  children,
}: {
  title: string;
  collapsible?: boolean;
  defaultOpen?: boolean;
  action?: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  const label = (
    <span className="text-[11px] font-semibold tracking-[0.02em] text-[var(--label-secondary)]">
      {title}
    </span>
  );
  return (
    <section className="border-t border-[var(--sep-hairline)] py-3.5 first:border-t-0 first:pt-1.5">
      <div className="flex min-w-0 items-center justify-between gap-2">
        {collapsible ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={id}
            className="flex min-w-0 flex-1 items-center justify-between gap-2 rounded text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            onClick={() => setOpen(!open)}
          >
            {label}
            {open ? (
              <ChevronDown size={14} className="shrink-0 text-[var(--label-tertiary)]" />
            ) : (
              <ChevronRight size={14} className="shrink-0 text-[var(--label-tertiary)]" />
            )}
          </button>
        ) : (
          <h3 className="min-w-0 truncate">{label}</h3>
        )}
        {action && <div className="shrink-0">{action}</div>}
      </div>
      <div id={id} className="space-y-2.5 pt-2.5" hidden={!open}>
        {children}
      </div>
    </section>
  );
}
