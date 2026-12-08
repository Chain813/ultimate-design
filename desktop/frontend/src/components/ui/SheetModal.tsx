import { useEffect,useId,useRef,type ReactNode } from "react";

export function SheetModal({ open, title, onClose, children, className = "" }:
  { open: boolean; title: string; onClose: () => void; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return <dialog ref={ref} data-ud-view-modal={open ? "true" : undefined} aria-labelledby={id}
    onCancel={(event) => { event.preventDefault(); onClose(); }}
    onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    className={`m-auto max-h-[85dvh] w-[min(94vw,560px)] overflow-auto rounded-[var(--radius-sheet)] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-0 text-[var(--label-primary)] shadow-xl backdrop:bg-black/25 ${className}`}>
    <div className="p-5"><h2 id={id} className="mb-3 text-base font-semibold">{title}</h2>{children}</div>
  </dialog>;
}
