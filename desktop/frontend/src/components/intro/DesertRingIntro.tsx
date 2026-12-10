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
import { useStudioStore } from "../../store/useStudioStore";
import type { StudioId, StudioRoute } from "../../types/api";
import { PortalAudioEngine } from "./portalAudio";
import {
  computeJourneyProgress,
  getAdjacentClips,
  INTRO_PAGE_COUNT,
  isTrackpadInertiaTail,
  planPageTransition,
  stepPageIndex,
  type IntroPageIndex,
} from "./portalMath";
import { resolveIntroAssets } from "./portalMedia";

interface StudioLinkItem {
  id: StudioId;
  icon: typeof MapPin;
  name: string;
  caption: string;
}

const INTRO_VALUE_FACETS = [
  {
    id: "sense",
    icon: Compass,
    title: "读透现状底板",
    summary: "三维白模、空间句法与优先靶点，在同一画布上一目了然。",
  },
  {
    id: "simulate",
    icon: Sparkles,
    title: "多方推演与 AI 生图",
    summary: "联动协商策略、用地平衡与对话式效果图工坊，改方案立刻见效。",
  },
  {
    id: "deliver",
    icon: BookOpen,
    title: "直出法定成果",
    summary: "分期时序、九章设计导则、A3 图册与 CAD 图纸本地离线导出。",
  },
] as const;

const ALL_STUDIOS: readonly StudioLinkItem[] = [
  { id: "site", icon: MapPin, name: "基地建库", caption: "矢量路网与三维现状" },
  { id: "diagnosis", icon: Compass, name: "空间诊断", caption: "空间句法与更新靶点" },
  { id: "strategy", icon: Users, name: "博弈共识", caption: "多方协商与策略矩阵" },
  { id: "masterplan", icon: Layers, name: "空间规划", caption: "总图联动与用地平衡" },
  { id: "studio", icon: Sparkles, name: "地段生形", caption: "白模锁定与 AI 生图" },
  { id: "delivery", icon: BookOpen, name: "导则交付", caption: "图册、CAD 与法定导则" },
];

const CHAPTER_NAV: ReadonlyArray<{ page: IntroPageIndex; label: string }> = [
  { page: 0, label: "序幕" },
  { page: 1, label: "诊断" },
  { page: 2, label: "规划" },
  { page: 3, label: "生图" },
  { page: 4, label: "交付" },
  { page: 5, label: "启程" },
];

interface SecondaryPageSpec {
  page: 1 | 2 | 3 | 4;
  eyebrow: string;
  titleLine1: string;
  titleLine2: string;
  summary: string;
  nextLabel: string;
  /** True uses floating Apple Liquid Glass card (keeps framed arch/courtyard 100% veil-free). */
  floatingCard: boolean;
  studios: readonly StudioLinkItem[];
}

const SECONDARY_PAGES: Record<1 | 2 | 3 | 4, SecondaryPageSpec> = {
  1: {
    page: 1,
    eyebrow: "01 · 读透场地",
    titleLine1: "先看清现状，",
    titleLine2: "再谈更新。",
    summary:
      "导入矢量路网、建筑白模与街景资料，借助空间句法与多维评分定位每一处优先更新靶点。",
    nextLabel: "继续向下 · 穿过门廊",
    floatingCard: true,
    studios: [ALL_STUDIOS[0], ALL_STUDIOS[1]],
  },
  2: {
    page: 2,
    eyebrow: "02 · 达成共识",
    titleLine1: "多方诉求同屏，",
    titleLine2: "规划自然立得住。",
    summary:
      "围绕目标地块模拟居民、开发与管理方博弈，联动调校空间结构、用地平衡与四大城市系统。",
    nextLabel: "继续向下 · 飞越中庭",
    floatingCard: true,
    studios: [ALL_STUDIOS[2], ALL_STUDIOS[3]],
  },
  3: {
    page: 3,
    eyebrow: "03 · 地段生形",
    titleLine1: "锁定真实基底，",
    titleLine2: "对话生出效果图。",
    summary:
      "直接读取三维白模视角，像网页聊天一样描述改造想法，即时生成高清效果图并卷帘对比前后变化。",
    nextLabel: "继续向下 · 俯瞰滨水片区",
    floatingCard: false,
    studios: [ALL_STUDIOS[4]],
  },
  4: {
    page: 4,
    eyebrow: "04 · 导则与交付",
    titleLine1: "从分期到图纸，",
    titleLine2: "一键落成法定成果。",
    summary:
      "自动串联分期甘特图、九章法定设计导则与公众听证记录，本地离线导出 A3 汇报图册、CAD 与 Word 文本。",
    nextLabel: "继续向下 · 俯瞰全景启程",
    floatingCard: false,
    studios: [ALL_STUDIOS[5]],
  },
};

const PAGE_VEIL_STYLE: Record<IntroPageIndex, string> = {
  0: "linear-gradient(90deg, rgba(246,248,251,0.74) 0%, rgba(246,248,251,0.44) 36%, rgba(246,248,251,0) 58%)",
  1: "none",
  2: "none",
  3: "linear-gradient(105deg, rgba(249,250,252,0.70) 0%, rgba(249,250,252,0.34) 34%, rgba(249,250,252,0) 54%)",
  4: "linear-gradient(90deg, rgba(246,248,251,0.72) 0%, rgba(246,248,251,0.38) 34%, rgba(246,248,251,0) 52%)",
  5: "linear-gradient(90deg, rgba(246,248,251,0.80) 0%, rgba(246,248,251,0.48) 38%, rgba(246,248,251,0) 58%)",
};

export interface DesertRingIntroProps {
  onComplete?: (route?: StudioRoute) => void;
}

export function DesertRingIntro({ onComplete }: DesertRingIntroProps) {
  const skipPreference = useStudioStore((s) => s.introSkipPreference);
  const setSkipPreference = useStudioStore((s) => s.setIntroSkipPreference);
  const dismissIntro = useStudioStore((s) => s.dismissIntro);
  const navigateToStudio = useStudioStore((s) => s.navigateToStudio);
  const startTour = useStudioStore((s) => s.startTour);
  const assets = useMemo(resolveIntroAssets, []);

  const stageRef = useRef<HTMLDivElement>(null);
  const fwdVideoRef = useRef<HTMLVideoElement>(null);
  const revVideoRef = useRef<HTMLVideoElement>(null);
  const progressBarRef = useRef<HTMLDivElement>(null);
  const videoBlobCacheRef = useRef<Map<string, string>>(new Map());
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
  const [activeSlot, setActiveSlot] = useState<"fwd" | "rev" | null>(null);
  const [videoVisible, setVideoVisible] = useState(false);
  const [videoFadeMs, setVideoFadeMs] = useState(180);
  const [preloadPage, setPreloadPage] = useState<IntroPageIndex>(0);
  const [reducedMotion, setReducedMotion] = useState(
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  // Resolve in-RAM Blob ObjectURL when cached so playback starts in <2ms with zero disk seek or IPC stall
  const resolvePlayableSrc = useCallback((url: string | undefined) => {
    if (!url) return undefined;
    return videoBlobCacheRef.current.get(url) ?? url;
  }, []);

  // Priority-warm all 10 60fps MP4 clips into RAM Blob ObjectURLs + sequentially decode plates 2..6 in idle time
  useEffect(() => {
    const controller = new AbortController();
    const cache = videoBlobCacheRef.current;
    let disposed = false;

    const prefetchVideos = async () => {
      // Wait briefly so Page 1 first paint stays instant
      await new Promise((r) => window.setTimeout(r, 80));
      const queue = [
        ...assets.forwardVideoUrls,
        ...assets.reverseVideoUrls,
      ];
      for (const url of queue) {
        if (disposed || cache.has(url)) continue;
        try {
          const resp = await fetch(url, { signal: controller.signal, cache: "force-cache" });
          if (!resp.ok || disposed) continue;
          const blob = await resp.blob();
          if (disposed) continue;
          const objectUrl = URL.createObjectURL(blob);
          cache.set(url, objectUrl);
          // Upgrade whichever standby <video> element holds this raw URL
          const fwd = fwdVideoRef.current;
          if (fwd && fwd.getAttribute("data-raw-src") === url && !isTransitioningRef.current) {
            fwd.setAttribute("data-src", objectUrl);
            fwd.src = objectUrl;
            fwd.load();
          }
          const rev = revVideoRef.current;
          if (rev && rev.getAttribute("data-raw-src") === url && !isTransitioningRef.current) {
            rev.setAttribute("data-src", objectUrl);
            rev.src = objectUrl;
            rev.load();
          }
        } catch {
          // Aborted or unavailable; falls back seamlessly to direct app:// URL
        }
      }
    };

    const decodePlatesSequentially = async () => {
      await new Promise((r) => window.setTimeout(r, 220));
      for (let i = 1; i < assets.plateUrls.length; i++) {
        if (disposed) break;
        const img = new Image();
        img.decoding = "async";
        img.src = assets.plateUrls[i];
        await img.decode?.().catch(() => undefined);
      }
    };

    void prefetchVideos();
    void decodePlatesSequentially();

    return () => {
      disposed = true;
      controller.abort();
      for (const objectUrl of cache.values()) {
        URL.revokeObjectURL(objectUrl);
      }
      cache.clear();
    };
  }, [assets]);

  // Preload adjacent forward & reverse 60fps MP4 clips whenever resting on a page
  const adjacentClips = useMemo(() => getAdjacentClips(preloadPage), [preloadPage]);
  const fwdRawSrc = adjacentClips.nextClip ? assets.getVideoUrl(adjacentClips.nextClip, 1) : undefined;
  const revRawSrc = adjacentClips.prevClip ? assets.getVideoUrl(adjacentClips.prevClip, -1) : undefined;

  useEffect(() => {
    if (isTransitioningRef.current) return;
    const fwd = fwdVideoRef.current;
    const fwdResolved = resolvePlayableSrc(fwdRawSrc);
    if (fwd && fwdRawSrc && fwdResolved && fwd.getAttribute("data-src") !== fwdResolved) {
      fwd.setAttribute("data-raw-src", fwdRawSrc);
      fwd.setAttribute("data-src", fwdResolved);
      fwd.src = fwdResolved;
      fwd.load();
    }
    const rev = revVideoRef.current;
    const revResolved = resolvePlayableSrc(revRawSrc);
    if (rev && revRawSrc && revResolved && rev.getAttribute("data-src") !== revResolved) {
      rev.setAttribute("data-raw-src", revRawSrc);
      rev.setAttribute("data-src", revResolved);
      rev.src = revResolved;
      rev.load();
    }
  }, [fwdRawSrc, revRawSrc, resolvePlayableSrc]);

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
    [clearFlightTimers, dismissIntro, navigateToStudio, onComplete, startTour],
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
        if (progressBarRef.current) {
          progressBarRef.current.style.transform = `scaleX(${computeJourneyProgress(toPage, toPage, 0).toFixed(4)})`;
        }
        return;
      }

      setCrossfadeFromPage(fromPage);
      setCrossfadeFadingOut(false);
      setBasePlatePage(toPage);
      currentPageRef.current = toPage;
      setCurrentPage(toPage);
      if (progressBarRef.current) {
        progressBarRef.current.style.transform = `scaleX(${computeJourneyProgress(toPage, toPage, 0).toFixed(4)})`;
      }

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
        wheelLockUntilRef.current = performance.now() + 220;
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

      const runId = ++transitionRunIdRef.current;
      clearFlightTimers();

      // Pause any currently active video before starting a new transition
      fwdVideoRef.current?.pause();
      revVideoRef.current?.pause();

      const plan = planPageTransition(fromPage, targetPage, reducedMotionRef.current);
      if (plan.kind === "none") {
        isTransitioningRef.current = false;
        setIsFlying(false);
        return;
      }

      if (plan.kind === "crossfade" || !plan.clipIndex) {
        runCrossfade(fromPage, targetPage, plan.exitFadeMs, runId);
        return;
      }

      // Adjacent hop: play the full native 1080p 60fps hardware-decoded forward or reverse MP4 clip (preferring RAM Blob URL)
      const slot: "fwd" | "rev" = plan.direction === 1 ? "fwd" : "rev";
      const videoEl = slot === "fwd" ? fwdVideoRef.current : revVideoRef.current;
      const rawExpectedSrc = assets.getVideoUrl(plan.clipIndex, plan.direction);
      const expectedSrc = resolvePlayableSrc(rawExpectedSrc) ?? rawExpectedSrc;

      if (!videoEl) {
        runCrossfade(fromPage, targetPage, 420, runId);
        return;
      }

      isTransitioningRef.current = true;
      setIsFlying(true);
      setCrossfadeFromPage(null);
      setCrossfadeFadingOut(false);
      setActiveSlot(slot);
      setVideoFadeMs(plan.enterFadeMs);
      setVideoVisible(false);

      if (videoEl.getAttribute("data-src") !== expectedSrc) {
        videoEl.setAttribute("data-raw-src", rawExpectedSrc);
        videoEl.setAttribute("data-src", expectedSrc);
        videoEl.src = expectedSrc;
        videoEl.load();
      }
      try {
        videoEl.currentTime = 0;
      } catch {
        // Ignore seek error before metadata loads
      }
      videoEl.playbackRate = 1.0;

      let settled = false;
      let exitFadeStarted = false;
      let plateSwapped = false;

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
        setVideoVisible(false);
        if (progressBarRef.current) {
          progressBarRef.current.style.transform = `scaleX(${computeJourneyProgress(targetPage, targetPage, 0).toFixed(4)})`;
        }
        audioRef.current?.update(computeJourneyProgress(targetPage, targetPage, 0), 0);

        // Reveal UI cleanly; ensure standby neighbor clip preloads before next wheel gesture
        setIsFlying(false);
        isTransitioningRef.current = false;
        const settleMs = Math.max(120, plan.exitFadeMs);
        wheelLockUntilRef.current = performance.now() + Math.max(260, settleMs + 20);

        swapPlateTimerRef.current = window.setTimeout(() => {
          if (transitionRunIdRef.current !== runId) return;
          setActiveSlot(null);
          setPreloadPage(targetPage);
        }, settleMs);
      };

      const startExitDissolve = () => {
        if (exitFadeStarted || transitionRunIdRef.current !== runId) return;
        exitFadeStarted = true;
        if (!plateSwapped) {
          plateSwapped = true;
          setBasePlatePage(targetPage);
        }
        setVideoFadeMs(plan.exitFadeMs);
        setVideoVisible(false);
      };

      const revealVideoWhenPainted = () => {
        if (transitionRunIdRef.current !== runId || settled) return;
        setVideoFadeMs(plan.enterFadeMs);
        setVideoVisible(true);
        // Once the video is fully opaque over the start plate, silently swap the resting plate underneath
        swapPlateTimerRef.current = window.setTimeout(() => {
          if (transitionRunIdRef.current !== runId || settled) return;
          plateSwapped = true;
          setBasePlatePage(targetPage);
        }, plan.enterFadeMs + 50);
      };

      videoEl.onended = () => {
        startExitDissolve();
        finishLanding();
      };
      videoEl.onerror = () => {
        if (transitionRunIdRef.current !== runId || settled) return;
        settled = true;
        clearFlightTimers();
        runCrossfade(fromPage, targetPage, 420, runId);
      };

      // Safety timeout in case a headless environment stalls video playback
      flightTimeoutRef.current = window.setTimeout(() => {
        if (!settled && transitionRunIdRef.current === runId) {
          startExitDissolve();
          finishLanding();
        }
      }, 6500);

      const watchPlayback = () => {
        if (settled || transitionRunIdRef.current !== runId) return;
        const duration = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : 3.92;
        const current = videoEl.currentTime || 0;
        const frac = Math.max(0, Math.min(1, current / duration));
        const journey = computeJourneyProgress(fromPage, targetPage, frac);
        if (progressBarRef.current) {
          progressBarRef.current.style.transform = `scaleX(${journey.toFixed(4)})`;
        }
        audioRef.current?.update(journey, plan.direction * 0.25);

        const remainingMs = (duration - current) * 1000;
        if (remainingMs <= plan.exitFadeMs) {
          startExitDissolve();
        }
        if (videoEl.ended || remainingMs <= 24) {
          finishLanding();
          return;
        }
        flightRafRef.current = requestAnimationFrame(watchPlayback);
      };

      const playPromise = videoEl.play();
      if (playPromise && typeof playPromise.then === "function") {
        playPromise
          .then(() => {
            if (transitionRunIdRef.current !== runId || settled) return;
            const vfc = (
              videoEl as HTMLVideoElement & {
                requestVideoFrameCallback?: (cb: () => void) => number;
              }
            ).requestVideoFrameCallback;
            if (typeof vfc === "function") {
              vfc.call(videoEl, () => revealVideoWhenPainted());
            } else {
              requestAnimationFrame(() => revealVideoWhenPainted());
            }
            flightRafRef.current = requestAnimationFrame(watchPlayback);
          })
          .catch(() => {
            if (transitionRunIdRef.current !== runId || settled) return;
            settled = true;
            clearFlightTimers();
            runCrossfade(fromPage, targetPage, 420, runId);
          });
      } else {
        revealVideoWhenPainted();
        flightRafRef.current = requestAnimationFrame(watchPlayback);
      }
    },
    [assets, clearFlightTimers, resolvePlayableSrc, runCrossfade],
  );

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
      const inertia = isTrackpadInertiaTail(absY, lastWheelAbsRef.current, dtWheel);
      lastWheelTsRef.current = now;
      lastWheelAbsRef.current = absY;

      if (absY < 10) return;
      if (isTransitioningRef.current || now < wheelLockUntilRef.current || inertia) {
        return;
      }

      const direction: 1 | -1 = event.deltaY > 0 ? 1 : -1;
      const nextPage = stepPageIndex(currentPageRef.current, direction);
      if (nextPage !== currentPageRef.current) {
        goToPage(nextPage);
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
        complete();
        return;
      }
      if (event.key === "ArrowDown" || event.key === "PageDown" || event.key === " ") {
        if (event.target instanceof HTMLElement && event.target.tagName === "BUTTON" && event.key === " ") {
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
    setSound(enabled);
    if (enabled) audio.update(computeJourneyProgress(currentPageRef.current, currentPageRef.current, 0), 0);
  };

  const iconButton =
    "grid size-9 place-items-center rounded-full text-[#1D1D1F] transition-colors hover:bg-black/[0.06] focus-visible:outline-2 focus-visible:outline-[#0071E3]";

  const showUi = !isFlying;
  const currentVeil = PAGE_VEIL_STYLE[currentPage];
  const secondarySpec =
    currentPage >= 1 && currentPage <= 4 ? SECONDARY_PAGES[currentPage as 1 | 2 | 3 | 4] : null;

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
      className="fixed inset-0 z-50 isolate overflow-hidden overscroll-none bg-[#EEF1F4] text-[#1D1D1F] outline-none select-none"
      style={{
        opacity: fading ? 0 : 1,
        transition: reducedMotion ? undefined : "opacity 240ms cubic-bezier(0.22, 1, 0.36, 1)",
      }}
    >
      {/* Layer 1: Native Full-2K (2752x1536) Resting Plate — zero canvas resampling, crisp native Retina decoding */}
      <img
        src={assets.getPlateUrl(basePlatePage)}
        alt=""
        aria-hidden="true"
        decoding="async"
        fetchPriority="high"
        draggable={false}
        data-testid="intro-plate-image"
        className="pointer-events-none absolute inset-0 size-full object-cover object-center"
      />

      {/* Layer 1b: Photographic crossfade overlay only for non-adjacent chapter jumps */}
      {crossfadeFromPage !== null && (
        <img
          src={assets.getPlateUrl(crossfadeFromPage)}
          alt=""
          aria-hidden="true"
          draggable={false}
          className="pointer-events-none absolute inset-0 size-full object-cover object-center"
          style={{
            opacity: crossfadeFadingOut ? 0 : 1,
            transition: reducedMotion ? undefined : "opacity 420ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        />
      )}

      {/* Layer 2: Preloaded Hardware-Decoded 1080p 60fps Forward Transition Video */}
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
          opacity: activeSlot === "fwd" && videoVisible ? 1 : 0,
          visibility: activeSlot === "fwd" ? "visible" : "hidden",
          transform: "translate3d(0, 0, 0)",
          transition: reducedMotion ? undefined : `opacity ${videoFadeMs}ms ease-out`,
        }}
      />

      {/* Layer 3: Preloaded Hardware-Decoded 1080p 60fps Reverse Transition Video */}
      <video
        ref={revVideoRef}
        muted
        playsInline
        preload="auto"
        disablePictureInPicture
        aria-hidden="true"
        data-testid="intro-video-rev"
        className="pointer-events-none absolute inset-0 size-full object-cover object-center will-change-[opacity,transform]"
        style={{
          opacity: activeSlot === "rev" && videoVisible ? 1 : 0,
          visibility: activeSlot === "rev" ? "visible" : "hidden",
          transform: "translate3d(0, 0, 0)",
          transition: reducedMotion ? undefined : `opacity ${videoFadeMs}ms ease-out`,
        }}
      />

      {/* Subtle per-page Light-First readability feather (hidden during flights & on veil-free framed arch pages) */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 transition-opacity duration-300"
        style={{
          background: currentVeil === "none" ? undefined : currentVeil,
          opacity: showUi && currentVeil !== "none" ? 1 : 0,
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
        <span className="ml-1 rounded-full bg-black/[0.055] px-2 py-0.5 text-[10.5px] font-medium text-[#6E6E73]">
          7.2
        </span>
      </div>

      {/* Top-right Floating Liquid Glass controls (disables GPU blur filter mid-flight for DirectComposition 60fps overlay) */}
      <div
        className={`${
          isFlying
            ? "border border-black/[0.08] bg-[#F6F8FB]/92 shadow-sm"
            : "apple-glass-regular"
        } absolute right-5 top-5 z-20 flex items-center gap-1 rounded-full p-1 pr-2`}
      >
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
        className="pointer-events-none absolute inset-0 flex flex-col justify-center px-[5vw]"
        style={{
          opacity: showUi && currentPage === 0 ? 1 : 0,
          transform:
            reducedMotion || (showUi && currentPage === 0)
              ? "translate3d(0, 0, 0)"
              : "translate3d(0, -14px, 0)",
          visibility: showUi && currentPage === 0 ? "visible" : "hidden",
          transition: reducedMotion
            ? undefined
            : "opacity 320ms cubic-bezier(0.22, 1, 0.36, 1), transform 360ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
      >
        <div className="-mt-[3vh] w-[40vw] min-w-[300px] max-w-[440px]">
          <p className="text-[13px] font-medium tracking-[0.04em] text-[#0071E3]">
            城市更新与空间设计工作台
          </p>

          <h1 className="mt-3 text-[clamp(2.25rem,4.05vw,3.7rem)] text-[#1D1D1F]">
            <span className="ud-intro-display block font-semibold">先读懂城市，</span>
            <span className="ud-intro-display-light mt-0.5 block text-[#3A3A3C]">
              再落第一笔。
            </span>
          </h1>

          <p className="mt-4 text-[14px] leading-[1.75] text-[#48484A]">
            从现状底板到多方推演、AI 生图与法定交付，放进同一张三维画布。
          </p>

          <ul className="mt-7 space-y-4">
            {INTRO_VALUE_FACETS.map((item) => {
              const Icon = item.icon;
              return (
                <li key={item.id} className="flex items-start gap-3">
                  <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-full bg-white/88 text-[#0071E3] ring-1 ring-black/[0.06]">
                    <Icon size={14} strokeWidth={1.8} />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[13.5px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
                      {item.title}
                    </div>
                    <p className="mt-0.5 text-[12.5px] leading-[1.55] text-[#5C5C60]">
                      {item.summary}
                    </p>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>

        <div className="pointer-events-auto absolute bottom-7 left-[5vw] flex items-center gap-3.5">
          <button
            type="button"
            data-testid="intro-next-btn"
            onClick={() => goToPage(1)}
            className="apple-glass-regular inline-flex min-h-10 items-center gap-2 rounded-full px-4 py-2 text-[13px] font-medium text-[#1D1D1F] transition-transform hover:scale-[1.015] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
          >
            <span>向下滚动 · 步入空间</span>
            <ChevronDown size={15} className="text-[#0071E3]" />
          </button>
          <span className="hidden text-[12px] text-[#6E6E73] sm:inline">
            1 / {INTRO_PAGE_COUNT} · 或按 Esc 直接进入
          </span>
        </div>
      </section>

      {/* Pages 2–5: Dedicated Editorial Secondary Showcase Pages over Native 2K Plates 2, 3, 4, 5 */}
      {secondarySpec && (
        <section
          key={secondarySpec.page}
          data-testid={`intro-page-${secondarySpec.page}`}
          inert={!showUi}
          aria-hidden={!showUi}
          className="pointer-events-none absolute inset-0 flex flex-col justify-center px-[5vw]"
          style={{
            opacity: showUi ? 1 : 0,
            transform: reducedMotion || showUi ? "translate3d(0, 0, 0)" : "translate3d(0, 14px, 0)",
            visibility: showUi ? "visible" : "hidden",
            transition: reducedMotion
              ? undefined
              : "opacity 320ms cubic-bezier(0.22, 1, 0.36, 1), transform 360ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        >
          <div
            className={
              secondarySpec.floatingCard
                ? "apple-glass-regular pointer-events-auto -mt-[2vh] w-[32vw] min-w-[300px] max-w-[392px] rounded-[24px] p-6 shadow-[0_14px_40px_rgba(15,23,42,0.10)]"
                : "-mt-[3vh] w-[40vw] min-w-[300px] max-w-[448px]"
            }
          >
            <p className="text-[12.5px] font-medium tracking-[0.04em] text-[#0071E3]">
              {secondarySpec.eyebrow}
            </p>

            <h2 className="mt-2.5 text-[clamp(1.75rem,3.05vw,2.7rem)] text-[#1D1D1F]">
              <span className="ud-intro-display block font-semibold">{secondarySpec.titleLine1}</span>
              <span className="ud-intro-display-light mt-0.5 block text-[#3A3A3C]">
                {secondarySpec.titleLine2}
              </span>
            </h2>

            <p className="mt-3.5 text-[13.5px] leading-[1.7] text-[#48484A]">
              {secondarySpec.summary}
            </p>

            <div className="pointer-events-auto mt-5 flex flex-col gap-2.5">
              {secondarySpec.studios.map((studio) => {
                const Icon = studio.icon;
                return (
                  <button
                    key={studio.id}
                    type="button"
                    onClick={() => complete(studio.id)}
                    className="group flex items-center gap-3 rounded-[15px] border border-black/[0.07] bg-white/90 px-4 py-3 text-left shadow-[0_2px_10px_rgba(15,23,42,0.05)] transition-all duration-150 hover:-translate-y-0.5 hover:bg-white hover:shadow-[0_8px_20px_rgba(15,23,42,0.09)] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
                  >
                    <span className="grid size-8 shrink-0 place-items-center rounded-full bg-black/[0.045] text-[#48484A] transition-colors group-hover:bg-[#0071E3]/10 group-hover:text-[#0071E3]">
                      <Icon size={15} strokeWidth={1.8} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="text-[13.5px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
                        {studio.name}
                      </div>
                      <div className="mt-0.5 truncate text-[12px] text-[#5C5C60]">
                        {studio.caption}
                      </div>
                    </div>
                    <ArrowUpRight
                      size={15}
                      className="shrink-0 text-[#86868B] opacity-60 transition-all group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-[#0071E3] group-hover:opacity-100"
                    />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="pointer-events-auto absolute bottom-7 left-[5vw] flex items-center gap-3">
            <button
              type="button"
              data-testid="intro-next-btn"
              onClick={() => goToPage((secondarySpec.page + 1) as IntroPageIndex)}
              className="apple-glass-regular inline-flex min-h-10 items-center gap-2 rounded-full px-4 py-2 text-[13px] font-medium text-[#1D1D1F] transition-transform hover:scale-[1.015] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
            >
              <span>{secondarySpec.nextLabel}</span>
              <ChevronDown size={15} className="text-[#0071E3]" />
            </button>
            <span className="apple-glass-regular hidden rounded-full px-3 py-1.5 text-[11.5px] font-medium text-[#48484A] sm:inline">
              {secondarySpec.page + 1} / {INTRO_PAGE_COUNT}
            </span>
          </div>
        </section>
      )}

      {/* Page 6: Panoramic Metropolis Finale + Direct 6-Studio Launchpad (2K Plate 6) */}
      <section
        data-testid="intro-page-5"
        inert={!(showUi && currentPage === 5)}
        aria-hidden={!(showUi && currentPage === 5)}
        className="pointer-events-none absolute inset-0 flex flex-col justify-center px-[5vw]"
        style={{
          opacity: showUi && currentPage === 5 ? 1 : 0,
          transform:
            reducedMotion || (showUi && currentPage === 5)
              ? "translate3d(0, 0, 0)"
              : "translate3d(0, 14px, 0)",
          visibility: showUi && currentPage === 5 ? "visible" : "hidden",
          transition: reducedMotion
            ? undefined
            : "opacity 320ms cubic-bezier(0.22, 1, 0.36, 1), transform 360ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
      >
        <div className="-mt-[2vh] w-[44vw] min-w-[320px] max-w-[492px]">
          <div className="inline-flex items-center gap-2 text-[12.5px] font-medium text-[#0071E3]">
            <span className="size-1.5 rounded-full bg-[#0071E3]" />
            <span>本地离线运行 · 多城市独立项目库</span>
          </div>

          <h2 className="mt-2.5 text-[clamp(2rem,3.6vw,3.3rem)] text-[#1D1D1F]">
            <span className="ud-intro-display block font-semibold">从一块场地，</span>
            <span className="ud-intro-display-light mt-0.5 block text-[#3A3A3C]">
              到一座生长的城。
            </span>
          </h2>

          <p className="mt-3 text-[13.5px] leading-[1.68] text-[#48484A]">
            点击任意工作室直接切入，或先通过 1 分钟实机教程熟悉完整流程。
          </p>

          <div className="pointer-events-auto mt-5 grid grid-cols-2 gap-2">
            {ALL_STUDIOS.map((studio) => {
              const Icon = studio.icon;
              return (
                <button
                  key={studio.id}
                  type="button"
                  onClick={() => complete(studio.id)}
                  className="group flex items-start gap-2.5 rounded-[14px] border border-black/[0.07] bg-white/92 px-3 py-2.5 text-left shadow-[0_2px_10px_rgba(15,23,42,0.05)] transition-all duration-150 hover:-translate-y-0.5 hover:bg-white hover:shadow-[0_8px_20px_rgba(15,23,42,0.09)] focus-visible:outline-2 focus-visible:outline-[#0071E3]"
                >
                  <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded-full bg-black/[0.045] text-[#48484A] transition-colors group-hover:bg-[#0071E3]/10 group-hover:text-[#0071E3]">
                    <Icon size={13} strokeWidth={1.8} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-[12.5px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
                        {studio.name}
                      </span>
                      <ArrowUpRight
                        size={12}
                        className="shrink-0 text-[#86868B] opacity-55 transition-all group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-[#0071E3] group-hover:opacity-100"
                      />
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-[#5C5C60]">
                      {studio.caption}
                    </div>
                  </div>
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
              <span>实机分步教程</span>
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
            <span>下次直接进入工作台</span>
          </label>
        </div>
      </section>

      {/* Bottom-right 6-Page Chapter Navigator (Floating Liquid Glass) */}
      <nav
        aria-label="开场章节导航"
        data-testid="intro-chapter-nav"
        className={`${
          isFlying
            ? "border border-black/[0.08] bg-[#F6F8FB]/92 shadow-sm"
            : "apple-glass-regular"
        } absolute bottom-6 right-5 z-20 flex items-center gap-0.5 rounded-full p-1`}
      >
        {CHAPTER_NAV.map((item) => {
          const active = currentPage === item.page;
          return (
            <button
              key={item.page}
              type="button"
              data-testid={`intro-nav-${item.page}`}
              aria-current={active ? "step" : undefined}
              onClick={() => goToPage(item.page, true)}
              className={`whitespace-nowrap rounded-full px-2.5 py-1.5 text-[11.5px] font-medium transition-colors ${
                active
                  ? "bg-[#0071E3] text-white"
                  : "text-[#48484A] hover:bg-black/[0.06] hover:text-[#1D1D1F]"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </nav>

      {/* Hairline Apple System Blue progress indicator */}
      <div
        ref={progressBarRef}
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 bottom-0 h-[2px] origin-left bg-[#0071E3]/80 will-change-transform"
        style={{ transform: "scaleX(0)" }}
      />
    </div>
  );
}
