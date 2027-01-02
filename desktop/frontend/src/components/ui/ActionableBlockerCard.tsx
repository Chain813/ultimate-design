import type { ReactNode } from "react";
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Compass,
  Database,
  Info,
  MapPin,
  PenTool,
  Settings,
  Sparkles,
  Upload,
  XCircle,
} from "lucide-react";
import { executeUiAction, type UiAction, type UiActionKind } from "../../utils/uiActionBus";

export type BlockerSeverity = "info" | "warning" | "error" | "success";

export interface BlockerAction extends UiAction {
  onClick?: () => void;
}

export interface ActionableBlockerCardProps {
  severity?: BlockerSeverity;
  title?: string;
  message: string;
  actions?: BlockerAction[];
  compact?: boolean;
  className?: string;
  children?: ReactNode;
  testId?: string;
}

const SEVERITY_STYLES: Record<
  BlockerSeverity,
  {
    container: string;
    iconBg: string;
    iconColor: string;
    titleColor: string;
  }
> = {
  info: {
    container: "border-[var(--sep-hairline)] bg-[var(--surface-paper)]",
    iconBg: "bg-[var(--accent-tint)]",
    iconColor: "text-[var(--accent)]",
    titleColor: "text-[var(--label-primary)]",
  },
  warning: {
    container: "border-[rgba(178,80,0,0.22)] bg-[var(--surface-paper)]",
    iconBg: "bg-[var(--status-warn-tint)]",
    iconColor: "text-[var(--status-warn)]",
    titleColor: "text-[var(--label-primary)]",
  },
  error: {
    container: "border-[rgba(215,0,21,0.22)] bg-[var(--surface-paper)]",
    iconBg: "bg-[var(--status-err-tint)]",
    iconColor: "text-[var(--status-err)]",
    titleColor: "text-[var(--label-primary)]",
  },
  success: {
    container: "border-[rgba(36,138,61,0.22)] bg-[var(--surface-paper)]",
    iconBg: "bg-[var(--status-ok-tint)]",
    iconColor: "text-[var(--status-ok)]",
    titleColor: "text-[var(--label-primary)]",
  },
};

function SeverityIcon({ severity, size }: { severity: BlockerSeverity; size: number }) {
  switch (severity) {
    case "warning":
      return <AlertTriangle size={size} aria-hidden="true" />;
    case "error":
      return <XCircle size={size} aria-hidden="true" />;
    case "success":
      return <CheckCircle2 size={size} aria-hidden="true" />;
    default:
      return <Info size={size} aria-hidden="true" />;
  }
}

function ActionIcon({ kind, size }: { kind: UiActionKind; size: number }) {
  switch (kind) {
    case "open_redline_drawer":
    case "open_plot_drawer":
      return <PenTool size={size} aria-hidden="true" />;
    case "import_layer":
      return <Upload size={size} aria-hidden="true" />;
    case "fetch_base_data":
      return <Database size={size} aria-hidden="true" />;
    case "open_data_guide":
      return <BookOpen size={size} aria-hidden="true" />;
    case "load_demo_case":
    case "send_agent_prompt":
      return <Sparkles size={size} aria-hidden="true" />;
    case "open_settings":
      return <Settings size={size} aria-hidden="true" />;
    case "fly_to":
      return <Compass size={size} aria-hidden="true" />;
    case "select_target_plot":
      return <MapPin size={size} aria-hidden="true" />;
    default:
      return <ArrowRight size={size} aria-hidden="true" />;
  }
}

export function ActionableBlockerCard({
  severity = "warning",
  title,
  message,
  actions = [],
  compact = false,
  className = "",
  children,
  testId,
}: ActionableBlockerCardProps) {
  const tone = SEVERITY_STYLES[severity];
  const role = severity === "error" ? "alert" : "status";

  return (
    <div
      role={role}
      data-testid={testId ?? "actionable-blocker-card"}
      className={`rounded-[var(--radius-card)] border shadow-[0_1px_2px_rgba(0,0,0,0.03)] ${tone.container} ${
        compact ? "p-2.5" : "p-3.5"
      } ${className}`}
    >
      <div className={`flex items-start ${compact ? "gap-2" : "gap-2.5"}`}>
        <span
          className={`mt-0.5 grid shrink-0 place-items-center rounded-lg ${tone.iconBg} ${tone.iconColor} ${
            compact ? "size-6" : "size-7"
          }`}
        >
          <SeverityIcon severity={severity} size={compact ? 13 : 15} />
        </span>

        <div className="min-w-0 flex-1">
          {title && (
            <h4
              className={`font-semibold leading-snug ${tone.titleColor} ${
                compact ? "text-[12px]" : "text-[13px]"
              }`}
            >
              {title}
            </h4>
          )}
          <p
            className={`leading-relaxed text-[var(--label-secondary)] ${
              title ? "mt-0.5" : ""
            } ${compact ? "text-[11.5px]" : "text-[12.5px]"}`}
          >
            {message}
          </p>

          {children && <div className={compact ? "mt-2" : "mt-2.5"}>{children}</div>}

          {actions.length > 0 && (
            <div className={`flex flex-wrap items-center gap-1.5 ${compact ? "mt-2" : "mt-3"}`}>
              {actions.map((action, index) => {
                const isPrimary = action.primary ?? index === 0;
                return (
                  <button
                    key={action.action_id || `${action.kind}-${index}-${action.label}`}
                    type="button"
                    title={action.description || action.label}
                    onClick={() => {
                      if (action.onClick) {
                        action.onClick();
                      } else {
                        executeUiAction(action);
                      }
                    }}
                    className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/40 ${
                      compact ? "px-2.5 py-1 text-[11.5px]" : "px-3 py-1.5 text-[12px]"
                    } ${
                      isPrimary
                        ? "bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)] active:bg-[var(--accent-pressed)]"
                        : "border border-[var(--sep-strong)] bg-[var(--surface-paper)] text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                    }`}
                  >
                    <ActionIcon kind={action.kind} size={compact ? 12 : 13} />
                    <span>{action.label}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default ActionableBlockerCard;
