export const INTRO_PAGE_COUNT = 6;
export const INTRO_CLIP_COUNT = 5;

export type IntroPageIndex = 0 | 1 | 2 | 3 | 4 | 5;
export type IntroClipIndex = 1 | 2 | 3 | 4 | 5;
export type IntroTransitionKind = "none" | "video" | "crossfade";
export type IntroDirection = 1 | -1;

export interface IntroTransitionPlan {
  kind: IntroTransitionKind;
  fromPage: IntroPageIndex;
  toPage: IntroPageIndex;
  /** 1-based clip index (`1..5`) when `kind === "video"`, otherwise `null`. */
  clipIndex: IntroClipIndex | null;
  direction: IntroDirection;
  /** Crossfade lead-in / lead-out window in milliseconds for seamless 2K <-> 1080p handoff. */
  enterFadeMs: number;
  exitFadeMs: number;
}

export function clampPageIndex(value: number): IntroPageIndex {
  if (!Number.isFinite(value) || value <= 0) return 0;
  if (value >= 5) return 5;
  return Math.round(value) as IntroPageIndex;
}

/** Step discrete page index cleanly by +1 or -1 within [0, 5]. */
export function stepPageIndex(current: IntroPageIndex, delta: IntroDirection): IntroPageIndex {
  return clampPageIndex(current + delta);
}

/**
 * Determine how to transition between any two of the 6 full-2K intro pages:
 * - Adjacent pages (`|to - from| === 1`): play the full native 1080p forward or reverse video (`clip 1..5`).
 * - Multi-page jump (`|to - from| > 1`): smooth photographic cross-dissolve directly between the two 2K plates.
 * - Reduced motion: instant cut (`kind === "crossfade"` with 0ms fade handled by caller).
 */
export function planPageTransition(
  fromPage: IntroPageIndex,
  toPage: IntroPageIndex,
  reducedMotion = false,
): IntroTransitionPlan {
  if (fromPage === toPage) {
    return {
      kind: "none",
      fromPage,
      toPage,
      clipIndex: null,
      direction: 1,
      enterFadeMs: 0,
      exitFadeMs: 0,
    };
  }

  const direction: IntroDirection = toPage > fromPage ? 1 : -1;
  const step = Math.abs(toPage - fromPage);

  if (reducedMotion) {
    return {
      kind: "crossfade",
      fromPage,
      toPage,
      clipIndex: null,
      direction,
      enterFadeMs: 0,
      exitFadeMs: 0,
    };
  }

  if (step === 1) {
    const clipIndex = (direction === 1 ? fromPage + 1 : toPage + 1) as IntroClipIndex;
    // Clip 4->Plate 5 and Plate 5->Clip 5 bridge the waterfront riverbank horizon with a gentler dissolve.
    const touchesPlate5FromClip4 = (fromPage === 3 && toPage === 4) || (fromPage === 4 && toPage === 3);
    const touchesPlate5FromClip5 = (fromPage === 4 && toPage === 5) || (fromPage === 5 && toPage === 4);
    const enterFadeMs =
      (fromPage === 4 && (touchesPlate5FromClip4 || touchesPlate5FromClip5)) ? 320 : 180;
    const exitFadeMs =
      (toPage === 4 && (touchesPlate5FromClip4 || touchesPlate5FromClip5)) ? 420 : 300;
    return {
      kind: "video",
      fromPage,
      toPage,
      clipIndex,
      direction,
      enterFadeMs,
      exitFadeMs,
    };
  }

  return {
    kind: "crossfade",
    fromPage,
    toPage,
    clipIndex: null,
    direction,
    enterFadeMs: 0,
    exitFadeMs: 420,
  };
}

/** Normalized 0..1 progress along the 6-page journey, including mid-video playback fraction. */
export function computeJourneyProgress(
  fromPage: IntroPageIndex,
  toPage: IntroPageIndex,
  flightFraction = 0,
): number {
  const f = Number.isFinite(flightFraction) ? Math.max(0, Math.min(1, flightFraction)) : 0;
  const raw = fromPage + (toPage - fromPage) * f;
  return Math.max(0, Math.min(1, raw / (INTRO_PAGE_COUNT - 1)));
}

/** Adjacent transition clips to keep preloaded in standby `<video>` elements for zero-latency wheel flips. */
export function getAdjacentClips(page: IntroPageIndex): {
  nextClip: IntroClipIndex | null;
  prevClip: IntroClipIndex | null;
} {
  return {
    nextClip: page < 5 ? ((page + 1) as IntroClipIndex) : null,
    prevClip: page > 0 ? (page as IntroClipIndex) : null,
  };
}

/** Filter out macOS/Windows trackpad kinetic inertia tail so 1 gesture advances at most 1 full page. */
export function isTrackpadInertiaTail(
  absDeltaY: number,
  prevAbsDeltaY: number,
  elapsedSinceLastWheelMs: number,
): boolean {
  return elapsedSinceLastWheelMs < 90 && absDeltaY <= prevAbsDeltaY * 0.92;
}
