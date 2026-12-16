import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  ChevronDown,
  Compass,
  Layers,
  MapPin,
  RotateCcw,
  Sparkles,
  Users,
  Volume2,
  VolumeX,
} from "lucide-react";
import { STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import type { StudioId, StudioRoute } from "../../types/api";
import { PortalAudioEngine } from "./portalAudio";
import {
  computeJourneyProgress,
  getAdjacentClips,
  planPageTransition,
  resolveWheelAction,
  stepPageIndex,
  type IntroDirection,
  type IntroPageIndex,
} from "./portalMath";
import { resolveIntroAssets } from "./portalMedia";

const STUDIO_ICONS = {
  site: MapPin,
  diagnosis: Compass,
  strategy: Users,
  masterplan: Layers,
  studio: Sparkles,
  delivery: BookOpen,
};

const SECONDARY_PAGES = {
  1: { title: "哪里最需要更新？", studios: [STUDIOS[0], STUDIOS[1]] },
  2: { title: "如何兼顾各方诉求？", studios: [STUDIOS[2], STUDIOS[3]] },
  3: { title: "改造后是什么样？", studios: [STUDIOS[4]] },
  4: { title: "方案如何落地？", studios: [STUDIOS[5]] },
} as const;

const CHAPTER_NAV = [
  { page: 0, label: "开场" },
  { page: 1, label: "场地诊断" },
  { page: 2, label: "协商与规划" },
  { page: 3, label: "改造效果" },
  { page: 4, label: "导则与交付" },
  { page: 5, label: "选择工作室" },
] as const;

const PAGE_VEIL_STYLE: Record<IntroPageIndex, string> = {
  0: "linear-gradient(90deg, rgba(246,248,251,0.74) 0%, rgba(246,248,251,0.44) 36%, rgba(246,248,251,0) 58%)",
  1: "linear-gradient(90deg, rgba(246,248,251,0.88) 0%, rgba(246,248,251,0.64) 23%, rgba(246,248,251,0) 40%)",
  2: "linear-gradient(90deg, rgba(246,248,251,0.88) 0%, rgba(246,248,251,0.68) 23%, rgba(246,248,251,0) 42%)",
  3: "linear-gradient(105deg, rgba(249,250,252,0.70) 0%, rgba(249,250,252,0.34) 34%, rgba(249,250,252,0) 54%)",
  4: "linear-gradient(90deg, rgba(246,248,251,0.72) 0%, rgba(246,248,251,0.38) 34%, rgba(246,248,251,0) 52%)",
  5: "linear-gradient(90deg, rgba(246,248,251,0.80) 0%, rgba(246,248,251,0.48) 38%, rgba(246,248,251,0) 58%)",
};

export interface DesertRingIntroProps {
  onExitStart?: () => void;
  onComplete?: (route?: StudioRoute) => void;
}

export function DesertRingIntro({ onExitStart, onComplete }: DesertRingIntroProps) {
  const skipPreference = useStudioStore((s) => s.introSkipPreference);
  const setSkipPreference = useStudioStore((s) => s.setIntroSkipPreference);
  const dismissIntro = useStudioStore((s) => s.dismissIntro);
  const navigateToStudio = useStudioStore((s) => s.navigateToStudio);
  const startTour = useStudioStore((s) => s.startTour);
  const assets = useMemo(resolveIntroAssets, []);

  const stageRef = useRef<HTMLDivElement>(null);
  const fwdVideoRef = useRef<HTMLVideoElement>(null);
  const revVideoRef = useRef<HTMLVideoElement>(null);
  const preloadedImgsRef = useRef<HTMLImageElement[]>([]);
  const soundEnabledRef = useRef(false);
  const audioRef = useRef<PortalAudioEngine>(null);

  const exitTimerRef = useRef<number | undefined>(undefined);
  const flightRafRef = useRef<number>(0);
  const flightTimeoutRef = useRef<number | undefined>(undefined);
  const crossfadeTimerRef = useRef<number | undefined>(undefined);
  const swapPlateTimerRef = useRef<number | undefined>(undefined);

  const exitingRef = useRef(false);
  const reducedMotionRef = useRef(false);
  const currentPageRef = useRef<IntroPageIndex>(0);
  const isTransitioningRef = useRef(false);
  const transitionRunIdRef = useRef(0);
  const wheelLockUntilRef = useRef(0);
  const lastWheelTsRef = useRef(0);
  const lastWheelAbsRef = useRef(0);
  const touchStartYRef = useRef<number | null>(null);

  const [sound, setSound] = useState(false);
  const [fading, setFading] = useState(false);
  const [currentPage, setCurrentPage] = useState<IntroPageIndex>(0);
  const [basePlatePage, setBasePlatePage] = useState<IntroPageIndex>(0);
  const [crossfadeFromPage, setCrossfadeFromPage] = useState<IntroPageIndex | null>(null);
  const [crossfadeFadingOut, setCrossfadeFadingOut] = useState(false);
  const [isFlying, setIsFlying] = useState(false);
  const [queuedStep, setQueuedStep] = useState<IntroDirection | null>(null);
  const [activeSlot, setActiveSlot] = useState<"fwd" | "rev" | null>(null);
  const [videoVisible, setVideoVisible] = useState(false);
  const [videoFadeMs, setVideoFadeMs] = useState(0);
  const [preloadPage, setPreloadPage] = useState<IntroPageIndex>(0);
  const [reducedMotion, setReducedMotion] = useState(
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const [platesWarmed, setPlatesWarmed] = useState(false);
  const [warmingDxva, setWarmingDxva] = useState(false);
  const dxvaWarmedRef = useRef(false);

  // Warm adjacent & remaining 2K plates gently AFTER first paint settles, keeping strong refs so VRAM cache stays hot.
  useEffect(() => {
    let disposed = false;
    const warmTimer = window.setTimeout(async () => {
      if (disposed) return;
      setPlatesWarmed(true);
      const refs: HTMLImageElement[] = [];
      for (let i = 1; i < assets.plateUrls.length; i++) {
        if (disposed) break;
        const img = new Image();
        img.decoding = "async";
        img.src = assets.plateUrls[i];
        refs.push(img);
        await img.decode?.().catch(() => undefined);
      }
      if (!disposed) {
        preloadedImgsRef.current = refs;
      }
    }, 520);

    return () => {
      disposed = true;
      window.clearTimeout(warmTimer);
      preloadedImgsRef.current = [];
    };
  }, [assets]);

  // Preload adjacent forward & reverse 120fps MP4 clips straight from unpacked local SSD via app:// 206 streams.
  const adjacentClips = useMemo(() => getAdjacentClips(preloadPage), [preloadPage]);
  const fwdSrc = adjacentClips.nextClip ? assets.getVideoUrl(adjacentClips.nextClip, 1) : undefined;
  const revSrc = adjacentClips.prevClip ? assets.getVideoUrl(adjacentClips.prevClip, -1) : undefined;

  useEffect(() => {
    if (isTransitioningRef.current) return;
    const applyPreload = () => {
      if (isTransitioningRef.current || exitingRef.current) return;
      const fwd = fwdVideoRef.current;
      if (fwd && fwdSrc && fwd.getAttribute("data-src") !== fwdSrc) {
        fwd.setAttribute("data-src", fwdSrc);
        fwd.src = fwdSrc;
        fwd.load();
      }
      const rev = revVideoRef.current;
      if (rev && revSrc && rev.getAttribute("data-src") !== revSrc) {
        rev.setAttribute("data-src", revSrc);
        rev.src = revSrc;
        rev.load();
      }
    };
    if (preloadPage === 0) {
      applyPreload();
      return;
    }
    const ric = (window as Window & { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number })
      .requestIdleCallback;
    const cic = (window as Window & { cancelIdleCallback?: (id: number) => void }).cancelIdleCallback;
    if (typeof ric === "function") {
      const idleId = ric(applyPreload, { timeout: 180 });
      return () => cic?.(idleId);
    }
    const timer = window.setTimeout(applyPreload, 40);
    return () => window.clearTimeout(timer);
  }, [fwdSrc, revSrc, preloadPage]);

  // One-time DirectComposition hardware video overlay pre-warm on Page 0 idle.
  // Windows GPU drivers incur a ~275-320ms synchronous stall in DCLayerTree::CommitAndClearPendingOverlays
  // the first time an opaque, unoccluded <video> is promoted to a DComp swapchain.
  // Making fwd-1.mp4 visible (zIndex: 3, opacity: 1) wakes Chromium's decoder without calling play(),
  // and holding frame 0 (matching plate-01) for 350ms after loadeddata lets Viz finish that one-time
  // DComp overlay promotion silently at boot so the user's first scroll has 0ms hitch.
  useEffect(() => {
    if (dxvaWarmedRef.current || reducedMotion || !fwdSrc) return;
    const fwd = fwdVideoRef.current;
    if (!fwd) return;
    let cancelled = false;
    let dwellTimer = 0;
    let safetyTimer = 0;

    const finishWarm = () => {
      if (cancelled) return;
      setWarmingDxva(false);
    };

    const scheduleRelease = () => {
      if (cancelled || isTransitioningRef.current) return;
      window.clearTimeout(dwellTimer);
      dwellTimer = window.setTimeout(finishWarm, 350);
    };

    const startTimer = window.setTimeout(() => {
      if (cancelled || dxvaWarmedRef.current || isTransitioningRef.current || exitingRef.current) return;
      dxvaWarmedRef.current = true;
      setWarmingDxva(true);
      if (fwd.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
        scheduleRelease();
      } else {
        fwd.addEventListener("loadeddata", scheduleRelease, { once: true });
        fwd.addEventListener("canplay", scheduleRelease, { once: true });
      }
      safetyTimer = window.setTimeout(finishWarm, 1800);
    }, 80);

    return () => {
      cancelled = true;
      window.clearTimeout(startTimer);
      window.clearTimeout(dwellTimer);
      window.clearTimeout(safetyTimer);
      fwd.removeEventListener("loadeddata", scheduleRelease);
      fwd.removeEventListener("canplay", scheduleRelease);
    };
  }, [fwdSrc, reducedMotion]);

  const clearFlightTimers = useCallback(() => {
    cancelAnimationFrame(flightRafRef.current);
    window.clearTimeout(flightTimeoutRef.current);
    window.clearTimeout(crossfadeTimerRef.current);
    window.clearTimeout(swapPlateTimerRef.current);
  }, []);

  const complete = useCallback(
    (targetStudio?: StudioId, launchTour = false) => {
      if (exitingRef.current) return;
      exitingRef.current = true;
      transitionRunIdRef.current += 1;
      clearFlightTimers();
      fwdVideoRef.current?.pause();
      revVideoRef.current?.pause();
      onExitStart?.();
      setFading(true);
      void audioRef.current?.setEnabled(false);
      exitTimerRef.current = window.setTimeout(
        () => {
          if (launchTour) {
            startTour(0);
          } else if (targetStudio) {
            dismissIntro();
            navigateToStudio(targetStudio);
          } else {
            dismissIntro("home");
          }
          onComplete?.("home");
        },
        reducedMotionRef.current ? 0 : 240,
      );
    },
    [clearFlightTimers, dismissIntro, navigateToStudio, onComplete, onExitStart, startTour],
  );

  /** Direct photographic crossfade between any two full-2K plates (used for multi-page jumps & reduced motion). */
  const runCrossfade = useCallback(
    (fromPage: IntroPageIndex, toPage: IntroPageIndex, durationMs: number, runId: number) => {
      isTransitioningRef.current = true;
      setIsFlying(true);
      setActiveSlot(null);
      setVideoVisible(false);

      if (durationMs <= 0) {
        currentPageRef.current = toPage;
        isTransitioningRef.current = false;
        setCurrentPage(toPage);
        setBasePlatePage(toPage);
        setCrossfadeFromPage(null);
        setCrossfadeFadingOut(false);
        setIsFlying(false);
        setPreloadPage(toPage);
        return;
      }

      setCrossfadeFromPage(fromPage);
      setCrossfadeFadingOut(false);
      setBasePlatePage(toPage);
      currentPageRef.current = toPage;
      setCurrentPage(toPage);

      requestAnimationFrame(() => {
        if (transitionRunIdRef.current !== runId) return;
        setCrossfadeFadingOut(true);
      });

      crossfadeTimerRef.current = window.setTimeout(() => {
        if (transitionRunIdRef.current !== runId) return;
        setCrossfadeFromPage(null);
        setCrossfadeFadingOut(false);
        setIsFlying(false);
        isTransitioningRef.current = false;
        setPreloadPage(toPage);
        wheelLockUntilRef.current = performance.now() + 150;
      }, durationMs + 30);
    },
    [],
  );

  /** Transition cleanly from the current 2K page to a target page (0..5). */
  const goToPage = useCallback(
    (targetPage: IntroPageIndex, allowInterrupt = false) => {
      if (exitingRef.current) return;
      const fromPage = currentPageRef.current;
      if (targetPage === fromPage && !isTransitioningRef.current) return;
      if (isTransitioningRef.current && !allowInterrupt) return;

      // A focused section button is about to become inert. Keep keyboard input in the dialog.
      if (document.activeElement?.closest("section") && stageRef.current?.contains(document.activeElement)) {
        stageRef.current.focus({ preventScroll: true });
      }
      setQueuedStep(null);
      const runId = ++transitionRunIdRef.current;
      clearFlightTimers();

      for (const video of [fwdVideoRef.current, revVideoRef.current]) {
        if (!video) continue;
        video.onended = null;
        video.onerror = null;
        video.pause();
      }

      const plan = planPageTransition(fromPage, targetPage, reducedMotionRef.current);
      if (isTransitioningRef.current || plan.kind === "none") {
        // A chapter click during playback must also remove the paused video and restore its plate.
        runCrossfade(fromPage, targetPage, 0, runId);
        return;
      }

      if (plan.kind === "crossfade" || !plan.clipIndex) {
        runCrossfade(fromPage, targetPage, plan.exitFadeMs, runId);
        return;
      }

      // Adjacent hop: play the crisp 1.5s 120fps hardware-decoded forward or reverse MP4 clip
      const slot: "fwd" | "rev" = plan.direction === 1 ? "fwd" : "rev";
      const videoEl = slot === "fwd" ? fwdVideoRef.current : revVideoRef.current;
      const expectedSrc = assets.getVideoUrl(plan.clipIndex, plan.direction);

      if (!videoEl) {
        runCrossfade(fromPage, targetPage, 320, runId);
        return;
      }

      dxvaWarmedRef.current = true;
      setWarmingDxva(false);
      isTransitioningRef.current = true;
      setIsFlying(true);
      setCrossfadeFromPage(null);
      setCrossfadeFadingOut(false);
      // Load the destination under the current still even if the user moves before idle preloading.
      setPlatesWarmed(true);
      setActiveSlot(slot);
      setVideoFadeMs(plan.enterFadeMs);

      if (videoEl.getAttribute("data-src") !== expectedSrc) {
        videoEl.setAttribute("data-src", expectedSrc);
        videoEl.src = expectedSrc;
        videoEl.load();
      }
      if (videoEl.currentTime > 0) videoEl.currentTime = 0;
      const atFirstFrame = !videoEl.seeking && videoEl.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA;
      setVideoVisible(atFirstFrame);
      videoEl.playbackRate = 1.0;

      let settled = false;

      const finishLanding = () => {
        if (settled || transitionRunIdRef.current !== runId) return;
        settled = true;
        clearFlightTimers();
        videoEl.onended = null;
        videoEl.onerror = null;
        videoEl.pause();

        currentPageRef.current = targetPage;
        setCurrentPage(targetPage);
        setBasePlatePage(targetPage);
        setVideoFadeMs(plan.exitFadeMs);
        setVideoVisible(false);
        if (soundEnabledRef.current) {
          audioRef.current?.update(computeJourneyProgress(targetPage, targetPage, 0), 0);
        }

        // Keep the last decoded frame on screen during the handoff. Changing src early flashes black.
        swapPlateTimerRef.current = window.setTimeout(() => {
          if (transitionRunIdRef.current !== runId) return;
          setActiveSlot(null);
          setPreloadPage(targetPage);
          isTransitioningRef.current = false;
          setIsFlying(false);
          wheelLockUntilRef.current = performance.now() + 150;
        }, plan.exitFadeMs + 16);
      };

      const onPlaybackStarted = () => {
        if (transitionRunIdRef.current !== runId || settled) return;
        setVideoVisible(true);
        flightRafRef.current = requestAnimationFrame(watchPlayback);
      };

      videoEl.onended = finishLanding;
      videoEl.onerror = () => {
        if (transitionRunIdRef.current !== runId || settled) return;
        settled = true;
        clearFlightTimers();
        runCrossfade(fromPage, targetPage, 320, runId);
      };

      // Safety timeout in case a headless environment stalls video playback
      flightTimeoutRef.current = window.setTimeout(finishLanding, 3200);

      const watchPlayback = () => {
        if (settled || transitionRunIdRef.current !== runId) return;
        if (soundEnabledRef.current) {
          const duration = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : 1.5;
          const frac = Math.max(0, Math.min(1, videoEl.currentTime / duration));
          const journey = computeJourneyProgress(fromPage, targetPage, frac);
          audioRef.current?.update(journey, plan.direction * 0.25);
        }

        if (videoEl.ended) {
          finishLanding();
          return;
        }
        flightRafRef.current = requestAnimationFrame(watchPlayback);
      };

      const playPromise = videoEl.play();
      if (playPromise && typeof playPromise.then === "function") {
        playPromise
          .then(onPlaybackStarted)
          .catch(() => {
            if (transitionRunIdRef.current !== runId || settled) return;
            settled = true;
            clearFlightTimers();
            runCrossfade(fromPage, targetPage, 320, runId);
          });
      } else {
        onPlaybackStarted();
      }
    },
    [assets, clearFlightTimers, runCrossfade],
  );

  // A second deliberate gesture may request one more chapter. Do not flash its controls in between.
  useEffect(() => {
    if (isFlying || queuedStep === null || exitingRef.current) return;
    setQueuedStep(null);
    goToPage(stepPageIndex(currentPageRef.current, queuedStep));
  }, [goToPage, isFlying, queuedStep]);

  // Input listeners: discrete full-page wheel snap, touch swipe, keyboard & reduced motion
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const updateMotion = () => {
      reducedMotionRef.current = motion.matches;
      setReducedMotion(motion.matches);
    };
    updateMotion();
    motion.addEventListener("change", updateMotion);
    stage.focus({ preventScroll: true });

    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const now = performance.now();
      const absY = Math.abs(event.deltaY);
      const dtWheel = now - lastWheelTsRef.current;
      const action = resolveWheelAction(absY, lastWheelAbsRef.current, dtWheel, isTransitioningRef.current);
      lastWheelTsRef.current = now;
      lastWheelAbsRef.current = absY;

      if (action === "ignore" || (now < wheelLockUntilRef.current && dtWheel < 150)) return;
      const direction: 1 | -1 = event.deltaY > 0 ? 1 : -1;
      if (action === "queue") {
        setQueuedStep(direction);
      } else {
        goToPage(stepPageIndex(currentPageRef.current, direction));
      }
    };
    stage.addEventListener("wheel", onWheel, { passive: false });

    const onTouchStart = (event: TouchEvent) => {
      touchStartYRef.current = event.touches[0]?.clientY ?? null;
    };
    const onTouchEnd = (event: TouchEvent) => {
      if (touchStartYRef.current === null || isTransitioningRef.current) return;
      const endY = event.changedTouches[0]?.clientY ?? touchStartYRef.current;
      const dy = touchStartYRef.current - endY;
      touchStartYRef.current = null;
      if (Math.abs(dy) < 42) return;
      const nextPage = stepPageIndex(currentPageRef.current, dy > 0 ? 1 : -1);
      if (nextPage !== currentPageRef.current) goToPage(nextPage);
    };
    stage.addEventListener("touchstart", onTouchStart, { passive: true });
    stage.addEventListener("touchend", onTouchEnd, { passive: true });

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        complete();
        return;
      }
      if (event.key === "ArrowDown" || event.key === "PageDown" || event.key === " ") {
        if (event.key === " " && event.target instanceof HTMLElement && event.target.matches("button, input")) {
          return;
        }
        event.preventDefault();
        if (!isTransitioningRef.current) {
          goToPage(stepPageIndex(currentPageRef.current, 1));
        }
        return;
      }
      if (event.key === "ArrowUp" || event.key === "PageUp") {
        event.preventDefault();
        if (!isTransitioningRef.current) {
          goToPage(stepPageIndex(currentPageRef.current, -1));
        }
        return;
      }
      if (event.key === "Home") {
        event.preventDefault();
        goToPage(0, true);
        return;
      }
      if (event.key === "End") {
        event.preventDefault();
        goToPage(5, true);
        return;
      }
      if (event.key !== "Tab") return;
      const controls = Array.from(stage.querySelectorAll<HTMLElement>("button, input")).filter(
        (element) => !element.closest("[inert]") && !element.matches(":disabled"),
      );
      const first = controls[0];
      const last = controls.at(-1);
      const focused = document.activeElement;
      if (event.shiftKey && (focused === first || focused === stage)) {
        event.preventDefault();
        last?.focus({ preventScroll: true });
      } else if (!event.shiftKey && focused === last) {
        event.preventDefault();
        first?.focus({ preventScroll: true });
      }
    };
    stage.addEventListener("keydown", onKeyDown);

    return () => {
      clearFlightTimers();
      window.clearTimeout(exitTimerRef.current);
      motion.removeEventListener("change", updateMotion);
      stage.removeEventListener("wheel", onWheel);
      stage.removeEventListener("touchstart", onTouchStart);
      stage.removeEventListener("touchend", onTouchEnd);
      stage.removeEventListener("keydown", onKeyDown);
      audioRef.current?.dispose();
      audioRef.current = null;
    };
  }, [clearFlightTimers, complete, goToPage]);

  const toggleSound = async () => {
    const audio = (audioRef.current ??= new PortalAudioEngine());
    const enabled = await audio.setEnabled(!sound);
    if (audio !== audioRef.current) return;
    soundEnabledRef.current = enabled;
    setSound(enabled);
    if (enabled) audio.update(computeJourneyProgress(currentPageRef.current, currentPageRef.current, 0), 0);
  };

  const iconButton =
    "grid size-9 place-items-center rounded-full text-[#1D1D1F] transition-colors hover:bg-black/[0.06] focus-visible:outline-2 focus-visible:outline-[#0071E3]";

  const showUi = !isFlying && queuedStep === null;
  const currentVeil = PAGE_VEIL_STYLE[currentPage];
  const secondarySpec = currentPage === 0 || currentPage === 5 ? null : SECONDARY_PAGES[currentPage];

  const neighborPages = useMemo(() => {
    const pages = new Set<IntroPageIndex>([basePlatePage]);
    if (platesWarmed) {
      if (basePlatePage > 0) pages.add((basePlatePage - 1) as IntroPageIndex);
      if (basePlatePage < 5) pages.add((basePlatePage + 1) as IntroPageIndex);
    }
    if (crossfadeFromPage !== null) pages.add(crossfadeFromPage);
    return Array.from(pages).sort((a, b) => a - b);
  }, [basePlatePage, crossfadeFromPage, platesWarmed]);

  return (
    <div
      ref={stageRef}
      role="dialog"
      aria-modal="true"
      aria-label="空间之门启动片头"
      tabIndex={0}
      data-testid="desert-ring-intro"
      data-page={currentPage}
      data-flying={isFlying ? "true" : "false"}
      className="fixed inset-0 z-50 isolate overflow-clip overscroll-none bg-[#EEF1F4] text-[#1D1D1F] outline-none select-none"
      style={{
        opacity: fading ? 0 : 1,
        transition: reducedMotion ? undefined : "opacity 240ms cubic-bezier(0.22, 1, 0.36, 1)",
      }}
    >
      {/* Layer 1: Keyed GPU-resident 2K plates (active on top + neighbor plates occluded beneath for 0ms handoff) */}
      {neighborPages.map((platePage) => {
        const isActive = platePage === basePlatePage;
        const isCrossfadingOut = platePage === crossfadeFromPage && crossfadeFromPage !== basePlatePage;
        const zIndex = isCrossfadingOut ? 2 : isActive ? 1 : 0;
        const opacity = isCrossfadingOut ? (crossfadeFadingOut ? 0 : 1) : 1;
        return (
          <img
            key={platePage}
            src={assets.getPlateUrl(platePage)}
            alt=""
            aria-hidden="true"
            decoding="async"
            fetchPriority={isActive ? "high" : "low"}
            draggable={false}
            data-testid={isActive ? "intro-plate-image" : undefined}
            className="pointer-events-none absolute inset-0 size-full object-cover object-center"
            style={{
              zIndex,
              opacity,
              transition:
                isCrossfadingOut && !reducedMotion
                  ? "opacity 320ms cubic-bezier(0.22, 1, 0.36, 1)"
                  : undefined,
            }}
          />
        );
      })}

      {/* Layer 2: Preloaded Hardware-Decoded 1080p 120fps Forward Transition Video */}
      <video
        ref={fwdVideoRef}
        muted
        playsInline
        preload="auto"
        disablePictureInPicture
        aria-hidden="true"
        data-testid="intro-video-fwd"
        className="pointer-events-none absolute inset-0 size-full object-cover object-center will-change-[opacity,transform]"
        style={{
          zIndex: 3,
          opacity: (activeSlot === "fwd" && videoVisible) || warmingDxva ? 1 : 0,
          visibility: activeSlot === "fwd" || warmingDxva ? "visible" : "hidden",
          transform: "translate3d(0, 0, 0)",
          transition: reducedMotion || warmingDxva ? "none" : `opacity ${videoFadeMs}ms ease-out`,
        }}
      />

      {/* Layer 3: Preloaded Hardware-Decoded 1080p 120fps Reverse Transition Video */}
      <video
        ref={revVideoRef}
        muted
        playsInline
        preload="auto"
        disablePictureInPicture
        aria-hidden="true"
        data-testid="intro-video-rev"
        className="pointer-events-none absolute inset-0 z-[3] size-full object-cover object-center will-change-[opacity,transform]"
        style={{
          opacity: activeSlot === "rev" && videoVisible ? 1 : 0,
          visibility: activeSlot === "rev" ? "visible" : "hidden",
          transform: "translate3d(0, 0, 0)",
          transition: reducedMotion ? undefined : `opacity ${videoFadeMs}ms ease-out`,
        }}
      />

      {/* Keep the text legible on stills and leave the full frame clear during transitions. */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-[4] transition-opacity duration-200"
        style={{
          background: currentVeil,
          opacity: showUi ? 1 : 0,
        }}
      />

      {/* Top-left quiet brand signature */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute left-[5vw] top-6 z-10 flex items-center gap-2.5 transition-opacity duration-300"
        style={{ opacity: showUi ? 1 : 0.35 }}
      >
        <svg width="20" height="20" viewBox="0 0 20 20" fill="none" className="shrink-0">
          <rect
            x="1.5"
            y="1.5"
            width="17"
            height="17"
            rx="4.5"
            stroke="#1D1D1F"
            strokeWidth="1.4"
            strokeOpacity="0.82"
          />
          <circle cx="11.2" cy="10.2" r="4.3" stroke="#0071E3" strokeWidth="1.5" />
        </svg>
        <div className="flex items-baseline gap-1 text-[14px] leading-none">
          <span className="font-semibold tracking-[-0.02em] text-[#1D1D1F]">Ultimate</span>
          <span className="font-light tracking-[0.08em] text-[#48484A]">DESIGN</span>
        </div>
      </div>

      {/* Top-right Floating Light Capsule controls (static surface avoids GPU backdrop-filter shader thrash over video overlay) */}
      <div className="border border-black/[0.08] bg-white/88 shadow-[0_6px_22px_rgba(15,23,42,0.08)] absolute right-5 top-5 z-20 flex items-center gap-1 rounded-full p-1 pr-2">
        <button
          type="button"
          data-testid="intro-sound-toggle"
          aria-label="环境音效"
          aria-pressed={sound}
          className={iconButton}
          onClick={() => void toggleSound()}
        >
          {sound ? <Volume2 size={16} /> : <VolumeX size={16} />}
        </button>
        <button
          type="button"
          data-testid="intro-skip-btn"
          className="min-h-9 rounded-full px-3 text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-black/[0.06] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
          onClick={() => complete()}
        >
          跳过
        </button>
      </div>

      {/* Page 1: Opening Hero over Concrete Portal & Reflecting Pool (2K Plate 1) */}
      <section
        data-testid="intro-page-0"
        inert={!(showUi && currentPage === 0)}
        aria-hidden={!(showUi && currentPage === 0)}
        className="ud-intro-section pointer-events-none absolute inset-0 z-10 flex flex-col justify-center px-[5vw]"
      >
        <div className="-mt-[3vh] w-[40vw] min-w-[300px] max-w-[440px]">
          <h1 className="text-[clamp(2.25rem,4.05vw,3.7rem)] text-[#1D1D1F]">
            <span className="ud-intro-display block font-semibold">先读懂城市，</span>
            <span className="ud-intro-display-light mt-0.5 block text-[#3A3A3C]">
              再落第一笔。
            </span>
          </h1>

          <div className="pointer-events-auto mt-7 flex flex-wrap items-center gap-3">
            <button
              type="button"
              data-testid="intro-start-design"
              onClick={() => complete()}
              className="inline-flex min-h-11 items-center gap-2 rounded-full bg-[#0071E3] px-6 text-[14px] font-medium text-white shadow-[0_6px_18px_rgba(0,113,227,0.20)] transition-colors hover:bg-[#0077ED] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0071E3]"
            >
              开始设计
              <ArrowRight size={16} />
            </button>
            <button
              type="button"
              data-testid="intro-next-btn"
              onClick={() => goToPage(1)}
              className="apple-glass-regular inline-flex min-h-11 items-center gap-2 rounded-full px-5 text-[14px] font-medium text-[#1D1D1F] transition-transform hover:scale-[1.015] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
            >
              探索空间
              <ChevronDown size={15} className="text-[#0071E3]" />
            </button>
          </div>
        </div>
      </section>

      {secondarySpec && (
        <section
          key={currentPage}
          data-testid={`intro-page-${currentPage}`}
          inert={!showUi}
          aria-hidden={!showUi}
          className="ud-intro-section pointer-events-none absolute inset-0 z-10 flex flex-col items-start justify-center px-[5vw]"
        >
          <h2 className="ud-intro-display -mt-[3vh] text-[clamp(1.75rem,3.05vw,2.7rem)] font-semibold">
            {secondarySpec.title}
          </h2>
          <div className="pointer-events-auto mt-6 flex flex-wrap gap-3">
            {secondarySpec.studios.map((studio) => (
              <button
                key={studio.id}
                type="button"
                onClick={() => complete(studio.id)}
                className="group inline-flex min-h-11 items-center gap-2 rounded-full border border-black/[0.07] bg-white/90 px-5 text-[14px] font-medium shadow-[0_3px_12px_rgba(15,23,42,0.06)] transition-colors hover:bg-white focus-visible:outline-2 focus-visible:outline-[#0071E3]"
              >
                {studio.id === "studio" ? "AI 生图" : studio.title}
                <ArrowUpRight size={15} className="text-[#0071E3] motion-safe:transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Page 6: Panoramic Metropolis Finale + Direct 6-Studio Launchpad (2K Plate 6) */}
      <section
        data-testid="intro-page-5"
        inert={!(showUi && currentPage === 5)}
        aria-hidden={!(showUi && currentPage === 5)}
        className="ud-intro-section pointer-events-none absolute inset-0 z-10 flex flex-col justify-center px-[5vw]"
      >
        <div className="-mt-[2vh] w-[36vw] min-w-[320px] max-w-[392px]">
          <h2 className="ud-intro-display text-[clamp(1.75rem,3.05vw,2.7rem)] font-semibold">
            选择工作室
          </h2>

          <div className="pointer-events-auto mt-6 grid grid-cols-2 gap-2">
            {STUDIOS.map((studio) => {
              const Icon = STUDIO_ICONS[studio.id];
              return (
                <button
                  key={studio.id}
                  type="button"
                  onClick={() => complete(studio.id)}
                  className="group flex min-h-12 items-center gap-2.5 rounded-[14px] border border-black/[0.07] bg-white/90 px-4 text-[14px] font-medium shadow-[0_2px_10px_rgba(15,23,42,0.05)] transition-colors hover:bg-white focus-visible:outline-2 focus-visible:outline-[#0071E3]"
                >
                  <Icon size={16} className="text-[#48484A] group-hover:text-[#0071E3]" />
                  {studio.title}
                  <ArrowUpRight size={14} className="ml-auto text-[#86868B] group-hover:text-[#0071E3]" />
                </button>
              );
            })}
          </div>

          <div className="pointer-events-auto mt-5 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              data-testid="intro-enter-workspace-btn"
              onClick={() => complete()}
              className="inline-flex min-h-11 items-center gap-2 rounded-full bg-[#0071E3] px-6 text-[14px] font-medium text-white shadow-[0_6px_18px_rgba(0,113,227,0.26)] transition-all hover:bg-[#0077ED] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0071E3]"
            >
              <span>开始设计</span>
              <ArrowRight size={16} />
            </button>
            <button
              type="button"
              data-testid="intro-start-tour-btn"
              onClick={() => complete(undefined, true)}
              className="apple-glass-regular inline-flex min-h-11 items-center gap-1.5 rounded-full px-4 text-[13px] font-medium text-[#1D1D1F] transition-transform hover:scale-[1.015] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
            >
              <Compass size={15} className="text-[#0071E3]" />
              <span>新手教程</span>
            </button>
            <button
              type="button"
              aria-label="重温开场"
              title="回到第一页"
              onClick={() => goToPage(0, true)}
              className="apple-glass-regular grid size-11 place-items-center rounded-full text-[#1D1D1F] transition-transform hover:scale-[1.03] active:scale-[0.97] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
            >
              <RotateCcw size={16} />
            </button>
          </div>

          <label className="pointer-events-auto mt-3.5 inline-flex cursor-pointer select-none items-center gap-2 text-[12.5px] text-[#48484A]">
            <input
              type="checkbox"
              data-testid="intro-skip-pref-toggle"
              checked={skipPreference}
              onChange={(event) => setSkipPreference(event.target.checked)}
              className="size-3.5 accent-[#0071E3]"
            />
            <span>下次跳过开场</span>
          </label>
        </div>
      </section>

      <nav
        aria-label="开场章节导航"
        data-testid="intro-chapter-nav"
        className="absolute bottom-6 right-5 z-20 flex items-center rounded-full border border-black/[0.07] bg-white/80 px-2 shadow-[0_3px_14px_rgba(15,23,42,0.06)]"
      >
        {CHAPTER_NAV.map(({ page, label }) => {
          const active = currentPage === page;
          return (
            <button
              key={page}
              type="button"
              data-testid={`intro-nav-${page}`}
              aria-label={label}
              aria-current={active ? "step" : undefined}
              onClick={() => goToPage(page, true)}
              className="group grid h-9 w-7 place-items-center rounded-full focus-visible:outline-2 focus-visible:outline-[#0071E3]"
            >
              <span
                aria-hidden="true"
                className={`h-2 rounded-full motion-safe:transition-[width,background-color] ${
                  active ? "w-5 bg-[#0071E3]" : "w-2 bg-[#86868B] group-hover:bg-[#48484A]"
                }`}
              />
            </button>
          );
        })}
      </nav>
    </div>
  );
}
