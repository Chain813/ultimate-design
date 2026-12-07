import type { PortalFrameState } from "./portalMath.ts";

export interface PortalCanvasRenderParams {
  ctx: CanvasRenderingContext2D;
  width: number;
  height: number;
  timeSec: number;
  pointerX: number; // -1..1
  pointerY: number; // -1..1
  velocity: number; // scroll speed magnitude
  state: PortalFrameState;
  hasBaseVisuals: boolean;
  reducedMotion: boolean;
}

interface DustParticle {
  x: number;
  y: number;
  size: number;
  speed: number;
  depth: number;
  angle: number;
  seed: number;
}

const PARTICLE_COUNT = 68;
const PARTICLES: DustParticle[] = Array.from({ length: PARTICLE_COUNT }, (_, i) => {
  const s1 = Math.sin(i * 12.9898 + 1.23) * 43758.5453;
  const s2 = Math.sin(i * 78.233 + 4.56) * 24634.6345;
  const s3 = Math.sin(i * 41.123 + 7.89) * 19384.2134;
  const r1 = s1 - Math.floor(s1);
  const r2 = s2 - Math.floor(s2);
  const r3 = s3 - Math.floor(s3);
  return {
    x: r1,
    y: r2,
    size: 1.0 + r3 * 3.1,
    speed: 0.015 + r3 * 0.045,
    depth: 0.25 + r2 * 0.75,
    angle: r1 * Math.PI * 2,
    seed: r3,
  };
});

/**
 * Fallback procedural renderer (only invoked when neither video nor layer images exist).
 */
function renderProceduralWorlds(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  state: PortalFrameState,
  timeSec: number,
  px: number,
  py: number
): void {
  const { progress, coolBlend, eclipseOriginX, eclipseOriginY } = state;
  const ex = w * eclipseOriginX + px * 16;
  const ey = h * eclipseOriginY + py * 10;

  // Base sky warm rust -> cool steel-blue
  const bg = ctx.createLinearGradient(0, 0, w, h);
  if (coolBlend < 0.99) {
    bg.addColorStop(0, "#241109");
    bg.addColorStop(0.45, "#74331B");
    bg.addColorStop(1, "#C57A44");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // Procedural giant ring & solar eclipse
    const zoom = 1 + progress * 2.2;
    const ringR = Math.min(w, h) * 0.34 * zoom;
    ctx.save();
    ctx.globalAlpha = Math.max(0, 1 - coolBlend * 1.25);

    const corona = ctx.createRadialGradient(ex, ey, ringR * 0.16, ex, ey, ringR * 0.92);
    corona.addColorStop(0, "rgba(255, 246, 210, 0.95)");
    corona.addColorStop(0.26, "rgba(255, 166, 62, 0.85)");
    corona.addColorStop(0.65, "rgba(180, 74, 24, 0.25)");
    corona.addColorStop(1, "rgba(20, 8, 4, 0)");
    ctx.fillStyle = corona;
    ctx.beginPath();
    ctx.arc(ex, ey, ringR * 0.92, 0, Math.PI * 2);
    ctx.fill();

    ctx.strokeStyle = "#2B1E17";
    ctx.lineWidth = Math.max(16, ringR * 0.28);
    ctx.beginPath();
    ctx.arc(ex, ey, ringR, 0, Math.PI * 2);
    ctx.stroke();

    ctx.strokeStyle = "rgba(255, 200, 120, 0.72)";
    ctx.lineWidth = Math.max(2, ringR * 0.025);
    ctx.beginPath();
    ctx.arc(ex, ey, ringR * 0.86, 0, Math.PI * 2);
    ctx.stroke();

    // Solar eclipse black disc
    ctx.fillStyle = "#080606";
    ctx.beginPath();
    ctx.arc(ex, ey, ringR * 0.27, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  // Destination cool steel-blue world fallback
  if (coolBlend > 0.01) {
    ctx.save();
    ctx.globalAlpha = coolBlend;
    const sky = ctx.createLinearGradient(0, 0, 0, h);
    sky.addColorStop(0, "#7C97A4");
    sky.addColorStop(0.55, "#B7C9D1");
    sky.addColorStop(1, "#2A3E4A");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, w, h);

    // Skyline silhouette
    ctx.fillStyle = "rgba(42, 62, 74, 0.65)";
    const towerCount = 16;
    for (let i = 0; i < towerCount; i++) {
      const tx = w * 0.34 + i * (w * 0.036);
      const th = h * (0.14 + Math.abs(Math.sin(i * 1.7 + 0.5)) * 0.28);
      const tw = w * 0.022;
      ctx.fillRect(tx, h * 0.58 - th, tw, th);
    }

    // Twin cliffs
    ctx.fillStyle = "#17232B";
    ctx.fillRect(0, h * 0.64, w * 0.38, h * 0.36);
    ctx.fillRect(w * 0.62, h * 0.64, w * 0.38, h * 0.36);

    // Animated waterfalls
    const shimmer = 0.65 + 0.2 * Math.sin(timeSec * 3.1);
    ctx.fillStyle = `rgba(228, 240, 245, ${shimmer})`;
    ctx.fillRect(w * 0.22, h * 0.65, w * 0.055, h * 0.35);
    ctx.fillRect(w * 0.72, h * 0.65, w * 0.06, h * 0.35);
    ctx.restore();
  }
}

/**
 * Renders live atmospheric particles, subtle eclipse corona breathing, dimensional warp sparks,
 * and cool waterfall cloud mist over the video/image stage at 60fps.
 */
export function renderPortalCanvas(params: PortalCanvasRenderParams): void {
  const {
    ctx,
    width: w,
    height: h,
    timeSec,
    pointerX,
    pointerY,
    velocity,
    state,
    hasBaseVisuals,
    reducedMotion,
  } = params;

  ctx.clearRect(0, 0, w, h);

  if (!hasBaseVisuals) {
    renderProceduralWorlds(ctx, w, h, state, timeSec, pointerX, pointerY);
  }

  if (reducedMotion) {
    return;
  }

  const {
    progress,
    coolBlend,
    portalFlashIntensity,
    ribTunnelIntensity,
    eclipseOriginX,
    eclipseOriginY,
  } = state;

  const ex = w * eclipseOriginX + pointerX * 12;
  const ey = h * eclipseOriginY + pointerY * 8;
  const speedBoost = Math.min(1.6, Math.abs(velocity) * 3.5);

  // 1. Living Eclipse Corona Shimmer (warm desert acts 0.0 -> 0.72)
  const warmWeight = Math.max(0, 1 - coolBlend * 1.35);
  if (warmWeight > 0.02) {
    const pulse = 0.88 + 0.12 * Math.sin(timeSec * 2.15) + speedBoost * 0.12;
    const radius = Math.min(w, h) * (0.24 + progress * 0.22) * pulse;
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    const glow = ctx.createRadialGradient(ex, ey, radius * 0.14, ex, ey, radius);
    const alphaScale = hasBaseVisuals ? 0.24 : 0.45;
    glow.addColorStop(0, `rgba(255, 240, 200, ${alphaScale * warmWeight})`);
    glow.addColorStop(0.35, `rgba(255, 165, 68, ${alphaScale * 0.65 * warmWeight})`);
    glow.addColorStop(1, "rgba(255, 120, 32, 0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(ex, ey, radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  // 2. Drifting Desert Dust Motes & Radial Warp Embers
  ctx.save();
  for (let i = 0; i < PARTICLE_COUNT; i++) {
    const pt = PARTICLES[i];
    const driftX = (pt.x + timeSec * pt.speed * (1 + speedBoost * 2.5)) % 1;
    const driftY = (pt.y + Math.sin(timeSec * 0.7 + pt.seed * 6.28) * 0.015 + 1) % 1;

    let x = driftX * w + pointerX * 18 * pt.depth;
    let y = driftY * h + pointerY * 12 * pt.depth;

    // During mid-ring tunnel rush, stretch motes radially outward from eclipse
    if (ribTunnelIntensity > 0.08 && warmWeight > 0.05) {
      const dx = x - ex;
      const dy = y - ey;
      const dist = Math.hypot(dx, dy) || 1;
      const streakLen = (14 + speedBoost * 42) * ribTunnelIntensity * pt.depth;
      ctx.strokeStyle = `rgba(255, 202, 132, ${0.32 * ribTunnelIntensity * warmWeight * pt.depth})`;
      ctx.lineWidth = Math.max(0.8, pt.size * 0.55);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + (dx / dist) * streakLen, y + (dy / dist) * streakLen);
      ctx.stroke();
    } else if (warmWeight > 0.05) {
      // Subtle ambient sunlit dust specks
      const alpha = (hasBaseVisuals ? 0.24 : 0.42) * warmWeight * pt.depth;
      ctx.fillStyle = i % 5 === 0 ? `rgba(255, 212, 148, ${alpha})` : `rgba(235, 168, 108, ${alpha * 0.75})`;
      ctx.beginPath();
      ctx.arc(x, y, pt.size * 0.68, 0, Math.PI * 2);
      ctx.fill();
    }

    // Cool destination mist & delicate aerial glints (Act 5)
    if (coolBlend > 0.12) {
      const mistX = ((pt.x * 1.3 - timeSec * pt.speed * 0.35) % 1 + 1) % 1;
      const mistY = 0.52 + pt.y * 0.46;
      const mx = mistX * w + pointerX * 14 * pt.depth;
      const my = mistY * h + pointerY * 8 * pt.depth;
      const mistAlpha = (hasBaseVisuals ? 0.16 : 0.28) * coolBlend * pt.depth;
      ctx.fillStyle = `rgba(225, 240, 248, ${mistAlpha})`;
      ctx.beginPath();
      ctx.arc(mx, my, pt.size * 0.85, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  ctx.restore();

  // 3. Dimensional Rupture Light Flash around Eclipse Crossing (0.60 -> 0.84)
  if (portalFlashIntensity > 0.03) {
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    const flashR = Math.max(w, h) * (0.34 + portalFlashIntensity * 0.26);
    const flash = ctx.createRadialGradient(ex, ey, 0, ex, ey, flashR);
    const peak = (hasBaseVisuals ? 0.22 : 0.48) * portalFlashIntensity;
    flash.addColorStop(0, `rgba(255, 250, 232, ${peak})`);
    flash.addColorStop(0.35, `rgba(215, 238, 252, ${peak * 0.55})`);
    flash.addColorStop(0.7, `rgba(255, 178, 86, ${peak * 0.25})`);
    flash.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = flash;
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
  }

  // 4. Rising Soft Mist Plumes at Waterfall Chasm (Act 5)
  if (coolBlend > 0.25) {
    ctx.save();
    const mistStrength = (hasBaseVisuals ? 0.13 : 0.24) * coolBlend;
    for (let i = 0; i < 4; i++) {
      const phase = (timeSec * 0.08 + i * 0.27) % 1;
      const cx = w * (0.28 + i * 0.16) + Math.sin(timeSec * 0.4 + i) * 28 + pointerX * 12;
      const cy = h * (0.98 - phase * 0.24);
      const r = Math.min(w, h) * (0.16 + phase * 0.12);
      const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
      const fade = Math.sin(phase * Math.PI) * mistStrength;
      g.addColorStop(0, `rgba(232, 243, 248, ${fade})`);
      g.addColorStop(1, "rgba(232, 243, 248, 0)");
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }
}
