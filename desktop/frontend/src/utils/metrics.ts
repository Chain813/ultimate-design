/**
 * Shared spatial metric normalization and stage-readiness helpers.
 *
 * DuckDB `fused_plots` unit conventions:
 * - `bcr`: unit ratio in `[0, 1]` (e.g. `0.3958` -> `39.6%`). Legacy values `> 1` are treated as percent points.
 * - `gvi_mean`, `svf_mean`: percentage points in `[0, 100]` (e.g. `0.8` -> `0.8%`, `3.11` -> `3.1%`, `0` -> `0.0%`).
 *   NEVER multiply `(0, 1]` percentage points by 100, and NEVER treat valid `0` as missing!
 */

export function parseFiniteMetric(value: unknown): number | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** Convert BCR (normally 0..1 ratio; >1 if already percent) into percent points [0..100]. Preserves 0. */
export function bcrToPercent(value: unknown, fallback = 0): number {
  const n = parseFiniteMetric(value);
  if (n === null) return fallback;
  if (n < 0) return 0;
  return n > 1 ? n : n * 100;
}

/** Convert BCR into a [0, 1] unit ratio for What-If numeric inputs. Preserves 0. */
export function bcrToUnitRatio(value: unknown, fallback = 0): number {
  const n = parseFiniteMetric(value);
  if (n === null) return fallback;
  if (n < 0) return 0;
  return n > 1 ? n / 100 : n;
}

/** Read GVI/SVF percentage-point values directly in [0, 100] without inflating (0, 1] or dropping 0. */
export function percentPointValue(value: unknown, fallback = 0): number {
  const n = parseFiniteMetric(value);
  if (n === null) return fallback;
  return Math.max(0, n);
}

/** Convert GVI/SVF percentage-point values [0, 100] to a [0, 1] unit ratio for What-If inputs. Preserves 0. */
export function percentPointToUnitRatio(value: unknown, fallback = 0): number {
  const n = parseFiniteMetric(value);
  if (n === null) return fallback;
  if (n < 0) return 0;
  return Number((n / 100).toFixed(4));
}

/** Single authoritative stage completion helper shared by AppShell and HomeView. */
export function isStageCodeCompleted(
  code: string,
  stageBus: Record<string, any> | null | undefined,
  enginesHud: Record<string, any> | null | undefined
): boolean {
  const completedList: unknown = enginesHud?.completed_stages;
  if (Array.isArray(completedList)) {
    if (completedList.some((c) => String(c).padStart(2, "0") === code)) {
      return true;
    }
  }

  const stagesObj = enginesHud?.stages;
  if (stagesObj && typeof stagesObj === "object") {
    const sEntry = stagesObj[code] || stagesObj[`stage_${code}`];
    if (
      sEntry &&
      (sEntry.completed === true || sEntry.done === true || sEntry.status === "completed")
    ) {
      return true;
    }
  }

  if (stageBus && typeof stageBus === "object") {
    const entry =
      stageBus[code] ||
      stageBus[`stage_${code}`] ||
      stageBus[`STAGE_${code}`];
    if (entry && typeof entry === "object") {
      if (
        entry.completed === true ||
        entry.done === true ||
        entry.ready === true ||
        entry.status === "ready" ||
        entry.status === "completed"
      ) {
        return true;
      }
    }
  }

  return false;
}

/** Extract normalized `scheme://host[:port]` origin from a URL string, or empty string if unparseable. */
export function extractUrlOrigin(rawUrl?: string | null): string {
  const trimmed = String(rawUrl || "").trim();
  if (!trimmed) return "";
  try {
    return new URL(trimmed).origin.toLowerCase();
  } catch {
    return trimmed.replace(/\/+$/, "").toLowerCase();
  }
}

/** Accessible keyboard focus-trap handler for dialogs and lightboxes. */
export function trapFocusOnKeyDown(
  e: React.KeyboardEvent<HTMLElement> | KeyboardEvent,
  container: HTMLElement | null
): void {
  if (e.key !== "Tab" || !container) return;
  const focusables = Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((el) => el.offsetParent !== null || el === document.activeElement);

  if (focusables.length === 0) {
    e.preventDefault();
    container.focus();
    return;
  }

  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement as HTMLElement | null;

  if (!active || !container.contains(active)) {
    e.preventDefault();
    (e.shiftKey ? last : first).focus();
    return;
  }

  if (e.shiftKey && active === first) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && active === last) {
    e.preventDefault();
    first.focus();
  }
}
