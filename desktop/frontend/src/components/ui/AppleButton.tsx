import type { ButtonHTMLAttributes } from "react";
import { LoaderCircle } from "lucide-react";

interface AppleButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "prominent" | "tinted" | "bordered" | "secondary" | "plain" | "destructive";
  size?: "sm" | "md";
  loading?: boolean;
}

const variants = {
  prominent:
    "bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)] active:bg-[var(--accent-pressed)]",
  tinted:
    "bg-[var(--accent-tint)] text-[var(--accent)] hover:bg-[rgba(0,113,227,0.16)]",
  bordered:
    "border border-[var(--sep-strong)] bg-[var(--surface-paper)] text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]",
  secondary:
    "border border-[var(--sep-strong)] bg-[var(--surface-paper)] text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]",
  plain:
    "text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]",
  destructive:
    "text-[var(--status-err)] hover:bg-[var(--status-err-tint)]",
};

export function AppleButton({
  variant = "bordered",
  size = "md",
  loading,
  disabled,
  className = "",
  children,
  type = "button",
  ...props
}: AppleButtonProps) {
  return (
    <button
      {...props}
      type={type}
      data-primary-action={variant === "prominent" ? "true" : undefined}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={[
        "inline-flex shrink-0 select-none items-center justify-center gap-1.5 rounded-[var(--radius-control)] px-3 text-[12.5px] font-medium transition-colors active:scale-[0.985] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-1 disabled:pointer-events-none disabled:opacity-45",
        variants[variant],
        size === "sm" ? "h-[28px] px-2.5 text-[12px]" : "h-[32px]",
        className,
      ].join(" ")}
    >
      {loading && <LoaderCircle size={13} className="animate-spin" aria-hidden="true" />}
      {children}
    </button>
  );
}
