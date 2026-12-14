import { useRef } from "react";

type Segment<T extends string> =
  | { id: T; value?: T; label: string }
  | { id?: T; value: T; label: string };

export function SegmentedControl<T extends string>({
  label,
  ariaLabel,
  size = "md",
  fullWidth = false,
  options,
  value,
  onChange,
}: {
  label?: string;
  ariaLabel?: string;
  size?: "sm" | "md";
  fullWidth?: boolean;
  options: readonly Segment<T>[];
  value: T;
  onChange: (value: T) => void;
}) {
  const buttons = useRef<Array<HTMLButtonElement | null>>([]);
  const normalized = options.map((option) => ({
    key: (option.id ?? option.value) as T,
    label: option.label,
  }));

  return (
    <div
      role="group"
      aria-label={label ?? ariaLabel}
      className={`${fullWidth ? "flex w-full" : "inline-flex"} min-w-0 gap-px rounded-lg bg-[var(--surface-secondary)] p-0.5`}
    >
      {normalized.map((option, index) => (
        <button
          key={option.key}
          type="button"
          ref={(element) => {
            buttons.current[index] = element;
          }}
          aria-pressed={option.key === value}
          tabIndex={option.key === value ? 0 : -1}
          onClick={() => onChange(option.key)}
          onKeyDown={(event) => {
            const delta =
              event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
            if (!delta) return;
            event.preventDefault();
            const next = (index + delta + normalized.length) % normalized.length;
            onChange(normalized[next].key);
            buttons.current[next]?.focus();
          }}
          className={`${fullWidth ? "flex-1 justify-center" : ""} inline-flex items-center whitespace-nowrap rounded-md font-medium transition-colors ${
            size === "sm"
              ? "min-h-[24px] px-2 text-[11.5px]"
              : "min-h-[26px] px-2.5 text-xs"
          } ${
            option.key === value
              ? "bg-white text-[var(--label-primary)] shadow-xs"
              : "text-[var(--label-secondary)] hover:text-[var(--label-primary)]"
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
