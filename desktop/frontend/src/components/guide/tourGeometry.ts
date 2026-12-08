export interface RectBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface ViewportSize {
  width: number;
  height: number;
}

export type PopoverSide = "right" | "left" | "bottom" | "top" | "center";

export interface PopoverPlacement {
  left: number;
  top: number;
  side: PopoverSide;
}

export function clamp(value: number, min: number, max: number): number {
  if (max < min) return min;
  return Math.max(min, Math.min(max, value));
}

export function expandSpotlightRect(
  rect: RectBox,
  viewport: ViewportSize,
  padding = 6,
): RectBox {
  const left = clamp(rect.left - padding, 4, Math.max(4, viewport.width - 8));
  const top = clamp(rect.top - padding, 4, Math.max(4, viewport.height - 8));
  const right = clamp(rect.left + rect.width + padding, left + 16, viewport.width - 4);
  const bottom = clamp(rect.top + rect.height + padding, top + 16, viewport.height - 4);
  return {
    left,
    top,
    width: right - left,
    height: bottom - top,
  };
}

export function computeTourPopoverPosition(
  target: RectBox | null,
  viewport: ViewportSize,
  preferredSide: PopoverSide,
  cardWidth: number,
  cardHeight: number,
  margin = 16,
  gap = 16,
): PopoverPlacement {
  const maxLeft = Math.max(margin, viewport.width - cardWidth - margin);
  const maxTop = Math.max(margin, viewport.height - cardHeight - margin);
  const centered: PopoverPlacement = {
    left: clamp(Math.round((viewport.width - cardWidth) / 2), margin, maxLeft),
    top: clamp(Math.round((viewport.height - cardHeight) / 2), margin, maxTop),
    side: "center",
  };

  if (!target || preferredSide === "center") {
    return centered;
  }

  const targetRight = target.left + target.width;
  const targetBottom = target.top + target.height;
  const centerX = target.left + target.width / 2 - cardWidth / 2;
  const centerY = target.top + target.height / 2 - cardHeight / 2;

  const fits: Record<Exclude<PopoverSide, "center">, boolean> = {
    right: targetRight + gap + cardWidth + margin <= viewport.width,
    left: target.left - gap - cardWidth >= margin,
    bottom: targetBottom + gap + cardHeight + margin <= viewport.height,
    top: target.top - gap - cardHeight >= margin,
  };

  const fallbackOrder: Record<Exclude<PopoverSide, "center">, Array<Exclude<PopoverSide, "center">>> = {
    right: ["right", "left", "bottom", "top"],
    left: ["left", "right", "bottom", "top"],
    bottom: ["bottom", "top", "right", "left"],
    top: ["top", "bottom", "right", "left"],
  };

  const chosen = fallbackOrder[preferredSide].find((candidate) => fits[candidate]);
  if (!chosen) {
    // If target covers most of the viewport (e.g., full 3D canvas), tuck the card cleanly
    // into the bottom-left safe area of the target without leaving the viewport.
    return {
      left: clamp(Math.round(target.left + 20), margin, maxLeft),
      top: clamp(Math.round(targetBottom - cardHeight - 20), margin, maxTop),
      side: "center",
    };
  }

  if (chosen === "right") {
    return {
      left: clamp(Math.round(targetRight + gap), margin, maxLeft),
      top: clamp(Math.round(centerY), margin, maxTop),
      side: "right",
    };
  }
  if (chosen === "left") {
    return {
      left: clamp(Math.round(target.left - gap - cardWidth), margin, maxLeft),
      top: clamp(Math.round(centerY), margin, maxTop),
      side: "left",
    };
  }
  if (chosen === "bottom") {
    return {
      left: clamp(Math.round(centerX), margin, maxLeft),
      top: clamp(Math.round(targetBottom + gap), margin, maxTop),
      side: "bottom",
    };
  }
  return {
    left: clamp(Math.round(centerX), margin, maxLeft),
    top: clamp(Math.round(target.top - gap - cardHeight), margin, maxTop),
    side: "top",
  };
}
