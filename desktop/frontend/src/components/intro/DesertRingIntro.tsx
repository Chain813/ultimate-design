import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  ChevronDown,
  RotateCcw,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useStudioStore } from "../../store/useStudioStore";
import type { StudioRoute } from "../../types/api";
import { PortalAudioEngine } from "./portalAudio";
import { renderPortalCanvas } from "./portalCanvas";
import {
  PORTAL_CHAPTERS,
  clampProgress,
  computePortalState,
  evaluateAutoCruise,
  stepDampedProgress,
  type PortalFrameState,
} from "./portalMath";
import { resolvePortalMedia } from "./portalMedia";

export interface DesertRingIntroProps {
  onComplete?: (route?: StudioRoute) => void;
}

interface AutoCruiseState {
  from: number;
  to: number;
  startTs: number;
  durationSec: number;
}

export const DesertRingIntro: React.FC<DesertRingIntroProps> = ({
  onComplete,
}) => {
  const {
    enginesHud,
    fusedPlots,
    introSkipPreference,
    dismissIntro,
    setIntroSkipPreference,
  } = useStudioStore();

  const media = useMemo(() => resolvePortalMedia(), []);

  const [reducedMotion, setReducedMotion] = useState<boolean>(() => {
    if (typeof window === "undefined" || !window.matchMedia) return false;
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  });

  // 01 Rust-Orange Base (#9A4326) -> 02 Desert Ring Eclipse Bloom reveal
  const [sceneRevealed, setSceneRevealed] = useState<boolean>(reducedMotion);
  const [videoReady, setVideoReady] = useState<boolean>(false);
  const [videoFailed, setVideoFailed] = useState<boolean>(false);
  const [soundOn, setSoundOn] = useState<boolean>(false);
  const [isExiting, setIsExiting] = useState<boolean>(false);
  const [autoCruising, setAutoCruising] = useState<boolean>(false);
  const [initSettled, setInitSettled] = useState<boolean>(false);

  const [frameState, setFrameState] = useState<PortalFrameState>(() =>
    computePortalState(0, { reducedMotion })
  );

  const rootRef = useRef<HTMLDivElement | null>(null);
  const stageParallaxRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const audioRef = useRef<PortalAudioEngine | null>(null);

  const targetProgressRef = useRef<number>(0);
  const currentProgressRef = useRef<number>(0);
  const autoCruiseRef = useRef<AutoCruiseState | null>(null);
  const pointerTargetRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const pointerCurrentRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const kineticZoomRef = useRef<number>(0);
  const touchLastYRef = useRef<number | null>(null);
  const exitingRef = useRef<boolean>(false);
  const videoReadyRef = useRef<boolean>(false);
  const videoFailedRef = useRef<boolean>(false);
  const reducedMotionRef = useRef<boolean>(reducedMotion);
  const lastUiSyncRef = useRef<number>(-1);

  reducedMotionRef.current = reducedMotion;
  videoReadyRef.current = videoReady;
  videoFailedRef.current = videoFailed;

  const useVideoStage =
    media.mode === "video" && Boolean(media.videoUrl) && !videoFailed;
  const hasBaseVisuals = useVideoStage || media.loadedLayerCount > 0;

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Crisp rust-orange base -> Desert Ring radial reveal (220ms beat honors video's 01 -> 02 arc)
  useEffect(() => {
    if (reducedMotion) {
      setSceneRevealed(true);
      return;
    }
    const revealTimer = window.setTimeout(() => setSceneRevealed(true), 220);
    const settleTimer = window.setTimeout(() => setInitSettled(true), 2200);
    return () => {
      window.clearTimeout(revealTimer);
      window.clearTimeout(settleTimer);
    };
  }, [reducedMotion]);

  useEffect(() => {
    return () => {
      audioRef.current?.dispose();
      audioRef.current = null;
    };
  }, []);

  const enterWorkspace = useCallback(
    (route: StudioRoute = "home") => {
      if (exitingRef.current) return;
      exitingRef.current = true;
      autoCruiseRef.current = null;
      setAutoCruising(false);
      setIsExiting(true);

      if (audioRef.current) {
        audioRef.current.setEnabled(false).catch(() => {});
      }

      const exitDelay = reducedMotionRef.current ? 40 : 420;
      window.setTimeout(() => {
        dismissIntro(route);
        onComplete?.(route);
      }, exitDelay);
    },
    [dismissIntro, onComplete]
  );

  const nudgeTarget = useCallback((delta: number) => {
    if (exitingRef.current) return;
    setSceneRevealed(true);
    autoCruiseRef.current = null;
    setAutoCruising(false);
    targetProgressRef.current = clampProgress(targetProgressRef.current + delta);
  }, []);

  const cruiseTo = useCallback((destination: number) => {
    if (exitingRef.current) return;
    setSceneRevealed(true);
    const dest = clampProgress(destination);
    if (reducedMotionRef.current) {
      autoCruiseRef.current = null;
      setAutoCruising(false);
      targetProgressRef.current = dest;
      currentProgressRef.current = dest;
      return;
    }
    const start = currentProgressRef.current;
    const distance = Math.abs(dest - start);
    if (distance < 0.003) {
      targetProgressRef.current = dest;
      return;
    }
    // Full 0 -> 1 fly-through takes ~5.0s with decisive mid-ring acceleration; chapter hops scale smoothly
    const durationSec = Math.max(1.05, Math.min(5.2, 0.85 + distance * 4.35));
    autoCruiseRef.current = {
      from: start,
      to: dest,
      startTs: performance.now(),
      durationSec,
    };
    setAutoCruising(true);
  }, []);

  const handleToggleSound = useCallback(async () => {
    if (!audioRef.current) {
      audioRef.current = new PortalAudioEngine();
    }
    const next = !soundOn;
    const active = await audioRef.current.setEnabled(next);
    setSoundOn(active);
    if (active) {
      audioRef.current.update(currentProgressRef.current, 0);
    }
  }, [soundOn]);

  // Tactile wheel, touch swipe, mouse parallax, and keyboard navigation
  useEffect(() => {
    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      let deltaY = e.deltaY;
      if (e.deltaMode === 1) deltaY *= 34;
      else if (e.deltaMode === 2) deltaY *= 520;
      const clamped = Math.max(-220, Math.min(220, deltaY));
      // ~7-8 effortless wheel notches sweep all the way through the desert ring into the future city
      nudgeTarget(clamped * 0.00118);
    };

    const handleTouchStart = (e: TouchEvent) => {
      if (e.touches.length > 0) {
        touchLastYRef.current = e.touches[0].clientY;
      }
    };

    const handleTouchMove = (e: TouchEvent) => {
      if (e.touches.length === 0 || touchLastYRef.current === null) return;
      const y = e.touches[0].clientY;
      const dy = touchLastYRef.current - y;
      touchLastYRef.current = y;
      nudgeTarget(dy * 0.0022);
    };

    const handleTouchEnd = () => {
      touchLastYRef.current = null;
    };

    const handlePointerMove = (e: PointerEvent) => {
      if (reducedMotionRef.current) return;
      const nx = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
      const ny = (e.clientY / Math.max(1, window.innerHeight)) * 2 - 1;
      pointerTargetRef.current.x = Math.max(-1, Math.min(1, nx));
      pointerTargetRef.current.y = Math.max(-1, Math.min(1, ny));
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        enterWorkspace("home");
        return;
      }
      if (e.key === "ArrowDown" || e.key === "PageDown" || e.key === " ") {
        e.preventDefault();
        nudgeTarget(0.18);
      } else if (e.key === "ArrowUp" || e.key === "PageUp") {
        e.preventDefault();
        nudgeTarget(-0.18);
      } else if (e.key === "Home") {
        e.preventDefault();
        cruiseTo(0);
      } else if (e.key === "End") {
        e.preventDefault();
        cruiseTo(1);
      } else if (e.key === "Enter" && currentProgressRef.current >= 0.86) {
        e.preventDefault();
        enterWorkspace("home");
      }
    };

    const el = rootRef.current;
    el?.addEventListener("wheel", handleWheel, { passive: false });
    el?.addEventListener("touchstart", handleTouchStart, { passive: true });
    el?.addEventListener("touchmove", handleTouchMove, { passive: true });
    el?.addEventListener("touchend", handleTouchEnd, { passive: true });
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    window.addEventListener("keydown", handleKeyDown);

    return () => {
      el?.removeEventListener("wheel", handleWheel);
      el?.removeEventListener("touchstart", handleTouchStart);
      el?.removeEventListener("touchmove", handleTouchMove);
      el?.removeEventListener("touchend", handleTouchEnd);
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [nudgeTarget, cruiseTo, enterWorkspace]);

  // All-intra zero-latency frame sync on loadeddata & seeked
  useEffect(() => {
    const vid = videoRef.current;
    if (!vid || !useVideoStage) return;

    const handleLoadedData = () => {
      vid.pause();
      try {
        const dur =
          Number.isFinite(vid.duration) && vid.duration > 0 ? vid.duration : 0;
        if (dur > 0) {
          vid.currentTime =
            clampProgress(currentProgressRef.current) * Math.max(0, dur - 0.045);
        }
      } catch {
        // Ignore before media pipeline unlocks
      }
      setVideoReady(true);
    };

    const handleSeeked = () => {
      if (!Number.isFinite(vid.duration) || vid.duration <= 0) return;
      const desired =
        clampProgress(currentProgressRef.current) *
        Math.max(0, vid.duration - 0.045);
      if (Math.abs(vid.currentTime - desired) > 0.012 && !vid.seeking) {
        try {
          vid.currentTime = desired;
        } catch {
          // Safe guard
        }
      }
    };

    const handleError = () => {
      setVideoFailed(true);
    };

    vid.addEventListener("loadeddata", handleLoadedData);
    vid.addEventListener("seeked", handleSeeked);
    vid.addEventListener("error", handleError);

    if (vid.readyState >= 2) {
      handleLoadedData();
    }

    return () => {
      vid.removeEventListener("loadeddata", handleLoadedData);
      vid.removeEventListener("seeked", handleSeeked);
      vid.removeEventListener("error", handleError);
    };
  }, [useVideoStage]);

  // Unified 60fps spring-damping, all-intra video scrub, kinetic FOV zoom & Canvas atmosphere loop
  useEffect(() => {
    let rafId = 0;
    let lastTs = performance.now();
    const startTs = lastTs;

    const tick = (now: number) => {
      const dtSec = Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000));
      lastTs = now;
      const timeSec = (now - startTs) / 1000;

      const prevProgress = currentProgressRef.current;
      let nextProgress = prevProgress;

      if (autoCruiseRef.current) {
        const cruise = autoCruiseRef.current;
        const elapsed = (now - cruise.startTs) / 1000;
        const res = evaluateAutoCruise(
          elapsed,
          cruise.durationSec,
          cruise.from,
          cruise.to
        );
        targetProgressRef.current = res.value;
        nextProgress = res.value;
        if (res.done) {
          autoCruiseRef.current = null;
          setAutoCruising(false);
        }
      } else {
        nextProgress = stepDampedProgress(
          prevProgress,
          targetProgressRef.current,
          dtSec,
          reducedMotionRef.current ? 24 : 8.6
        );
      }

      currentProgressRef.current = nextProgress;
      const velocity = (nextProgress - prevProgress) / dtSec;

      // Smooth pointer parallax + velocity-driven kinetic FOV G-force pulse
      const pAlpha = 1 - Math.exp(-5.8 * dtSec);
      pointerCurrentRef.current.x +=
        (pointerTargetRef.current.x - pointerCurrentRef.current.x) * pAlpha;
      pointerCurrentRef.current.y +=
        (pointerTargetRef.current.y - pointerCurrentRef.current.y) * pAlpha;

      const desiredKinetic = Math.min(0.058, Math.abs(velocity) * 0.085);
      kineticZoomRef.current +=
        (desiredKinetic - kineticZoomRef.current) * (1 - Math.exp(-7.5 * dtSec));

      const px = reducedMotionRef.current ? 0 : pointerCurrentRef.current.x;
      const py = reducedMotionRef.current ? 0 : pointerCurrentRef.current.y;

      if (stageParallaxRef.current) {
        if (reducedMotionRef.current) {
          stageParallaxRef.current.style.transform = "none";
        } else {
          const tx = (-px * 14).toFixed(2);
          const ty = (-py * 9).toFixed(2);
          const scale = (1.032 + kineticZoomRef.current).toFixed(4);
          stageParallaxRef.current.style.transform = `scale(${scale}) translate3d(${tx}px, ${ty}px, 0)`;
        }
      }

      // Frame-accurate all-intra video seeking
      const vid = videoRef.current;
      if (
        vid &&
        videoReadyRef.current &&
        !videoFailedRef.current &&
        vid.readyState >= 2 &&
        Number.isFinite(vid.duration) &&
        vid.duration > 0 &&
        !vid.seeking
      ) {
        const desiredTime = nextProgress * Math.max(0, vid.duration - 0.045);
        if (Math.abs(vid.currentTime - desiredTime) > 0.008) {
          try {
            vid.currentTime = desiredTime;
          } catch {
            // Safe guard
          }
        }
      }

      const computed = computePortalState(nextProgress, {
        reducedMotion: reducedMotionRef.current,
      });

      audioRef.current?.update(nextProgress, velocity);

      const canvas = canvasRef.current;
      if (canvas) {
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const cssW = canvas.clientWidth || window.innerWidth;
        const cssH = canvas.clientHeight || window.innerHeight;
        const targetW = Math.round(cssW * dpr);
        const targetH = Math.round(cssH * dpr);
        if (canvas.width !== targetW || canvas.height !== targetH) {
          canvas.width = targetW;
          canvas.height = targetH;
        }
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          renderPortalCanvas({
            ctx,
            width: cssW,
            height: cssH,
            timeSec,
            pointerX: px,
            pointerY: py,
            velocity,
            state: computed,
            hasBaseVisuals,
            reducedMotion: reducedMotionRef.current,
          });
        }
      }

      if (
        Math.abs(nextProgress - lastUiSyncRef.current) > 0.001 ||
        lastUiSyncRef.current < 0
      ) {
        lastUiSyncRef.current = nextProgress;
        setFrameState(computed);
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [hasBaseVisuals]);

  const backendReady = Boolean(enginesHud || fusedPlots.length > 0);
  const cool = frameState.coolBlend;
  // Mid-flight immersion factor (0 in hero / finale, 1 while plunging through the ring)
  const midFlightImmersion = Math.max(
    frameState.chapterOpacities[1],
    frameState.chapterOpacities[2],
    frameState.chapterOpacities[3]
  );

  return (
    <div
      ref={rootRef}
      role="dialog"
      aria-modal="true"
      aria-label="UltimateDESIGN 沙漠巨环沉浸式启动引导"
      data-testid="desert-ring-intro"
      className={`fixed inset-0 z-[120] overflow-hidden select-none transition-opacity duration-[420ms] ease-out ${
        isExiting ? "opacity-0 pointer-events-none" : "opacity-100"
      }`}
      style={{
        backgroundColor: cool > 0.55 ? "#2B3E4A" : "#9A4326",
        transitionProperty: "opacity, background-color",
        transitionDuration: isExiting ? "420ms" : "700ms",
      }}
    >
      {/* 01 Rust-Orange Base -> 02 Desert Ring Radial Eclipse Reveal */}
      <div
        className="absolute inset-0 transition-[opacity,clip-path] duration-[920ms] ease-[cubic-bezier(0.22,1,0.36,1)]"
        style={{
          opacity: sceneRevealed ? 1 : 0,
          clipPath: reducedMotion
            ? undefined
            : sceneRevealed
              ? "circle(150% at 67% 39%)"
              : "circle(8% at 67% 39%)",
        }}
      >
        <div
          ref={stageParallaxRef}
          className="absolute inset-0 will-change-transform"
        >
          {/* MODE A: All-Intra Seamless 4-Clip Scroll-Scrubbed Cinema Video */}
          {useVideoStage && media.videoUrl && (
            <>
              {media.layers[0] && (
                <img
                  src={media.layers[0]}
                  alt=""
                  aria-hidden="true"
                  className="absolute inset-0 w-full h-full object-cover pointer-events-none transition-opacity duration-500"
                  style={{ opacity: videoReady ? 0 : 1 }}
                />
              )}
              <video
                ref={videoRef}
                src={media.videoUrl}
                poster={media.layers[0] ?? undefined}
                muted
                playsInline
                preload="auto"
                className="absolute inset-0 w-full h-full object-cover pointer-events-none"
              />
            </>
          )}

          {/* MODE B: Hot-Swappable 5-Layer Image Sequence Fallback */}
          {!useVideoStage &&
            media.loadedLayerCount > 0 &&
            media.layers.map((src, idx) => {
              if (!src) return null;
              const layer = frameState.layers[idx];
              if (layer.opacity <= 0.004) return null;
              const clipPath =
                layer.clipCirclePct !== null
                  ? `circle(${layer.clipCirclePct.toFixed(1)}% at ${layer.originX}% ${layer.originY}%)`
                  : undefined;
              return (
                <img
                  key={idx}
                  src={src}
                  alt=""
                  aria-hidden="true"
                  className="absolute inset-0 w-full h-full object-cover pointer-events-none will-change-transform"
                  style={{
                    opacity: layer.opacity,
                    transformOrigin: `${layer.originX}% ${layer.originY}%`,
                    transform: `translate3d(${layer.translateX.toFixed(2)}%, ${layer.translateY.toFixed(2)}%, 0) scale(${layer.scale.toFixed(4)})`,
                    filter:
                      layer.blurPx > 0.05
                        ? `blur(${layer.blurPx.toFixed(2)}px)`
                        : undefined,
                    clipPath,
                  }}
                />
              );
            })}
        </div>

        {/* Real-Time 60fps Atmospheric Canvas Overlay */}
        <canvas
          ref={canvasRef}
          aria-hidden="true"
          className="absolute inset-0 w-full h-full pointer-events-none"
        />

        {/* Adaptive Editorial Contrast Scrim (clears dynamically during mid-flight so the ring & ribs shine 100% unobstructed!) */}
        <div
          aria-hidden="true"
          className="absolute inset-0 pointer-events-none"
          style={{
            opacity: Math.max(0.22, 1 - midFlightImmersion * 0.78),
            background:
              cool < 0.5
                ? `linear-gradient(95deg, rgba(16, 8, 4, ${(0.52 * (1 - cool * 0.35)).toFixed(3)}) 0%, rgba(16, 8, 4, 0.2) 38%, rgba(16, 8, 4, 0) 64%, rgba(16, 8, 4, 0.14) 100%)`
                : `linear-gradient(96deg, rgba(14, 27, 37, ${(0.56 * cool).toFixed(3)}) 0%, rgba(14, 27, 37, ${(0.32 * cool).toFixed(3)}) 36%, rgba(14, 27, 37, 0.04) 64%, rgba(14, 27, 37, 0.16) 100%)`,
          }}
        />
        <div
          aria-hidden="true"
          className="absolute inset-x-0 top-0 h-24 pointer-events-none"
          style={{
            background: `linear-gradient(180deg, rgba(${Math.round(16 - cool * 4)}, ${Math.round(9 + cool * 16)}, ${Math.round(5 + cool * 30)}, ${(0.38 + cool * 0.16).toFixed(2)}) 0%, rgba(0,0,0,0) 100%)`,
          }}
        />
        <div
          aria-hidden="true"
          className="absolute inset-x-0 bottom-0 h-36 pointer-events-none"
          style={{
            background: `linear-gradient(0deg, rgba(${Math.round(12 - cool * 2)}, ${Math.round(7 + cool * 14)}, ${Math.round(4 + cool * 26)}, ${(0.64 + midFlightImmersion * 0.12).toFixed(2)}) 0%, rgba(0,0,0,0) 100%)`,
          }}
        />
      </div>

      {/* Pinned Top Editorial Navigation Bar (matching UMBRA chrome) */}
      <header className="fixed top-0 inset-x-0 z-30 flex items-center justify-between px-6 sm:px-11 lg:px-14 py-6">
        <button
          type="button"
          onClick={() => cruiseTo(0)}
          className="flex items-center gap-3 text-left group cursor-pointer"
          title="回到第一幕 · 沙漠巨环"
        >
          <span className="text-[13px] sm:text-[14px] font-medium tracking-[0.32em] uppercase text-white/95 group-hover:text-white transition-colors">
            ULTIMATE DESIGN
          </span>
          <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded-full border border-white/25 bg-white/[0.06] text-[10px] tracking-[0.16em] text-white/75">
            v7.1
          </span>
        </button>

        <nav
          aria-label="快速直达工作台"
          className="hidden md:flex items-center gap-8 text-[12px] tracking-[0.12em] text-white/78"
        >
          <button
            type="button"
            onClick={() => enterWorkspace("wb1")}
            className="hover:text-white transition-colors cursor-pointer"
          >
            空间诊断
          </button>
          <button
            type="button"
            onClick={() => enterWorkspace("wb2")}
            className="hover:text-white transition-colors cursor-pointer"
          >
            博弈与 AIGC
          </button>
          <button
            type="button"
            onClick={() => enterWorkspace("wb3")}
            className="hover:text-white transition-colors cursor-pointer"
          >
            图则交付
          </button>
        </nav>

        <button
          type="button"
          data-testid="intro-skip-btn"
          onClick={() => enterWorkspace("home")}
          className="ud-btn-press inline-flex items-center gap-2 px-5 py-2 rounded-full border border-white/45 bg-white/[0.08] hover:bg-white/[0.18] backdrop-blur-md text-[12px] font-medium tracking-[0.08em] text-white/95 cursor-pointer"
        >
          <span>进入工作台</span>
          <ArrowRight className="w-3.5 h-3.5" />
        </button>
      </header>

      {/* Editorial Narrative Layer: Full Hero on Act 1 & Act 5, Unobstructed Whisper Cinema Captions on Mid-Flight Acts 2–4 */}
      <main className="relative z-20 h-full w-full pointer-events-none">
        {PORTAL_CHAPTERS.map((chapter, idx) => {
          const opacity = frameState.chapterOpacities[idx];
          if (opacity <= 0.01) return null;

          const isFirst = idx === 0;
          const isFinal = idx === PORTAL_CHAPTERS.length - 1;
          const interactive = opacity > 0.35;

          // MID-FLIGHT CHAPTERS (02, 03, 04): Sleek lower-left architectural cinema subtitle bar
          // Keeps 85%+ of the viewport completely unobstructed so the giant ring ribs & eclipse rupture shine!
          if (!isFirst && !isFinal) {
            const slideY = reducedMotion
              ? 0
              : (1 - opacity) * (frameState.progress > chapter.anchor ? -14 : 18);
            return (
              <section
                key={chapter.id}
                aria-hidden={!interactive}
                data-testid={`intro-chapter-${chapter.code}`}
                className="fixed left-6 sm:left-11 lg:left-14 bottom-[74px] max-w-[min(640px,84vw)] will-change-transform"
                style={{
                  opacity,
                  transform: `translate3d(0, ${slideY.toFixed(1)}px, 0)`,
                  pointerEvents: interactive ? "auto" : "none",
                }}
              >
                <div className="px-5 py-3.5 rounded-2xl border border-white/18 bg-black/32 backdrop-blur-md shadow-[0_12px_36px_rgba(0,0,0,0.34)]">
                  <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2 mb-1">
                        <span className="text-[10.5px] font-mono tracking-[0.2em] text-amber-300/90">
                          {chapter.code} / 05
                        </span>
                        <span className="w-4 h-[1px] bg-white/30" />
                        <span className="text-[10.5px] tracking-[0.18em] uppercase text-white/75 truncate">
                          {chapter.eyebrow}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                        <h2 className="ud-intro-display text-[26px] sm:text-[30px] text-white uppercase tracking-[0.04em]">
                          {chapter.titleLines.join(" ")}
                        </h2>
                        <span className="text-[12.5px] text-white/84 leading-snug">
                          {chapter.subtitle}
                        </span>
                      </div>
                    </div>

                    {chapter.targetRoute && (
                      <button
                        type="button"
                        onClick={() => enterWorkspace(chapter.targetRoute)}
                        className="ud-btn-press shrink-0 inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full border border-white/35 bg-white/[0.08] hover:bg-white/[0.2] text-[11.5px] font-medium tracking-[0.05em] text-white cursor-pointer"
                      >
                        <span>{chapter.ctaLabel}</span>
                        <ArrowRight className="w-3 h-3" />
                      </button>
                    )}
                  </div>
                </div>
              </section>
            );
          }

          // FULL HERO CHAPTERS (01 Desert Ring & 05 Future City): Exact UMBRA monumental left editorial block
          const driftX = reducedMotion
            ? 0
            : (1 - opacity) * (isFirst ? -26 : 22);
          const driftY = reducedMotion
            ? 0
            : (1 - opacity) * (isFirst ? -10 : 16);

          return (
            <section
              key={chapter.id}
              aria-hidden={!interactive}
              data-testid={`intro-chapter-${chapter.code}`}
              className="absolute left-6 sm:left-11 lg:left-14 top-1/2 max-w-[min(560px,84vw)] will-change-transform"
              style={{
                opacity,
                transform: `translate3d(${driftX.toFixed(1)}px, calc(-50% + ${driftY.toFixed(1)}px), 0)`,
                pointerEvents: interactive ? "auto" : "none",
              }}
            >
              <div className="flex items-center gap-2.5 mb-3.5">
                <span
                  className={`inline-block w-6 h-[1px] ${
                    isFinal ? "bg-sky-200/85" : "bg-amber-300/85"
                  }`}
                />
                <span className="text-[11px] sm:text-[11.5px] font-medium tracking-[0.24em] uppercase text-white/82 drop-shadow-[0_1px_6px_rgba(0,0,0,0.45)]">
                  {chapter.eyebrow}
                </span>
              </div>

              <h1
                className="ud-intro-display text-white uppercase select-none drop-shadow-[0_6px_28px_rgba(0,0,0,0.38)]"
                style={{
                  fontSize: isFirst
                    ? "clamp(3.2rem, 6.5vw, 6.2rem)"
                    : "clamp(3.05rem, 6.1vw, 5.8rem)",
                }}
              >
                {chapter.titleLines.map((line) => (
                  <span key={line} className="block">
                    {line}
                  </span>
                ))}
              </h1>

              <p className="mt-4 sm:mt-5 max-w-[440px] text-[14.5px] sm:text-[15.5px] leading-[1.7] text-white/88 font-normal tracking-[0.03em] drop-shadow-[0_2px_12px_rgba(0,0,0,0.45)]">
                {chapter.subtitle}
              </p>

              <div className="mt-7 flex flex-wrap items-center gap-3.5">
                {isFirst && (
                  <button
                    type="button"
                    data-testid="intro-explore-btn"
                    onClick={() => cruiseTo(1)}
                    className="ud-btn-press inline-flex items-center gap-2.5 px-6 py-2.5 rounded-full border border-white/55 bg-white/[0.08] hover:bg-white/[0.18] backdrop-blur-md text-[13px] font-medium tracking-[0.08em] text-white cursor-pointer"
                  >
                    <span>
                      {autoCruising ? "正在穿越沙漠巨环…" : "穿越巨环 · 探索未来"}
                    </span>
                    <ChevronDown className="w-4 h-4" />
                  </button>
                )}

                {isFinal && (
                  <div className="flex flex-col gap-4">
                    <div className="flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        data-testid="intro-enter-workspace-btn"
                        onClick={() => enterWorkspace("home")}
                        className="ud-btn-press inline-flex items-center gap-2.5 px-7 py-3 rounded-full bg-white text-[#10212D] hover:bg-white/92 shadow-[0_10px_34px_rgba(0,0,0,0.32)] text-[13.5px] font-semibold tracking-[0.06em] cursor-pointer"
                      >
                        <span>开启设计工作台</span>
                        <ArrowRight className="w-4 h-4" />
                      </button>

                      <button
                        type="button"
                        onClick={() => cruiseTo(0)}
                        className="ud-btn-press inline-flex items-center gap-1.5 px-5 py-3 rounded-full border border-white/40 bg-black/22 hover:bg-black/35 backdrop-blur-md text-[12.5px] font-medium tracking-[0.06em] text-white/92 cursor-pointer"
                      >
                        <RotateCcw className="w-3.5 h-3.5" />
                        <span>重看穿环</span>
                      </button>
                    </div>

                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={introSkipPreference}
                      data-testid="intro-skip-pref-toggle"
                      onClick={() =>
                        setIntroSkipPreference(!introSkipPreference)
                      }
                      className="inline-flex items-center gap-2.5 text-[12px] tracking-[0.04em] text-white/85 hover:text-white transition-colors w-fit cursor-pointer"
                    >
                      <span
                        className={`w-4 h-4 rounded flex items-center justify-center border transition-colors ${
                          introSkipPreference
                            ? "bg-white border-white text-[#10212D]"
                            : "border-white/55 bg-black/25"
                        }`}
                      >
                        {introSkipPreference && (
                          <Check className="w-3 h-3 stroke-[2.8]" />
                        )}
                      </span>
                      <span>下次启动直接进入工作台（仍可在顶栏一键重播）</span>
                    </button>
                  </div>
                )}
              </div>
            </section>
          );
        })}
      </main>

      {/* Right-Edge Ultra-Sleek 5-Layer Vertical Chapter Rail */}
      <aside
        aria-label="五层穿环章节进度"
        className="fixed right-4 sm:right-7 top-1/2 -translate-y-1/2 z-30 hidden sm:flex flex-col items-end gap-2.5"
      >
        {PORTAL_CHAPTERS.map((chapter, idx) => {
          const active = frameState.activeChapterIndex === idx;
          return (
            <button
              key={chapter.id}
              type="button"
              onClick={() => cruiseTo(chapter.anchor)}
              aria-label={`跳转到第 ${chapter.code} 层：${chapter.titleLines.join(" ")}`}
              className="group flex items-center gap-2 py-0.5 cursor-pointer"
            >
              <span
                className={`text-[10px] font-mono tracking-[0.16em] drop-shadow-[0_1px_6px_rgba(0,0,0,0.85)] transition-all duration-200 ${
                  active
                    ? "opacity-100 text-white font-semibold"
                    : "opacity-0 group-hover:opacity-90 text-white/85"
                }`}
              >
                {chapter.code}
              </span>
              <span
                className={`block rounded-full transition-all duration-300 shadow-[0_1px_6px_rgba(0,0,0,0.55)] ${
                  active
                    ? "w-5 h-1.5 bg-white ring-1 ring-black/25"
                    : "w-2 h-2 bg-white/60 ring-1 ring-black/30 group-hover:bg-white"
                }`}
              />
            </button>
          );
        })}
      </aside>

      {/* Pinned Bottom Editorial Micro-Footer */}
      <footer className="fixed bottom-0 inset-x-0 z-30 flex items-center justify-between px-6 sm:px-11 lg:px-14 py-5 text-[10.5px] sm:text-[11px] tracking-[0.2em] uppercase text-white/78">
        <div className="flex items-center gap-2.5 min-w-0">
          <span
            className={`w-1.5 h-1.5 rounded-full shrink-0 ${
              backendReady || initSettled
                ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.85)]"
                : "bg-amber-300 animate-pulse"
            }`}
          />
          <span className="truncate">
            {backendReady
              ? `ENGINE READY · ${fusedPlots.length > 0 ? `${fusedPlots.length} PLOTS LOADED` : "16 CITIES ONLINE"}`
              : initSettled
                ? "OFFLINE SHOWCASE · READY TO EXPLORE"
                : "AN URBAN EXPEDITION · INITIALIZING"}
          </span>
        </div>

        <div className="hidden sm:flex flex-col items-center gap-1.5">
          <span className="text-white/88 whitespace-nowrap">
            {frameState.footerPrompt}
          </span>
          <div className="w-40 h-[2px] rounded-full bg-white/22 overflow-hidden">
            <div
              className="h-full bg-white/92 transition-[width] duration-75"
              style={{ width: `${Math.round(frameState.progress * 100)}%` }}
            />
          </div>
        </div>

        <button
          type="button"
          data-testid="intro-sound-toggle"
          onClick={handleToggleSound}
          className="inline-flex items-center gap-2 text-white/82 hover:text-white transition-colors cursor-pointer shrink-0"
          title={soundOn ? "关闭环境音效" : "开启程序化环境音效"}
        >
          {soundOn ? (
            <Volume2 className="w-3.5 h-3.5 text-amber-200" />
          ) : (
            <VolumeX className="w-3.5 h-3.5 text-white/65" />
          )}
          <span>{soundOn ? "SOUND ON" : "SOUND OFF"}</span>
        </button>
      </footer>
    </div>
  );
};
