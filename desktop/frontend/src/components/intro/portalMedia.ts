import type { IntroClipIndex, IntroPageIndex } from "./portalMath";

export interface IntroMediaAssets {
  plateUrls: readonly [string, string, string, string, string, string];
  forwardVideoUrls: readonly [string, string, string, string, string];
  reverseVideoUrls: readonly [string, string, string, string, string];
  getPlateUrl: (page: IntroPageIndex) => string;
  getVideoUrl: (clip: IntroClipIndex, direction: 1 | -1) => string;
}

export function resolveIntroAssets(): IntroMediaAssets {
  const assetUrl = (path: string) =>
    new URL(import.meta.env.BASE_URL + path, document.baseURI).href;

  const plateUrls = [
    assetUrl("intro/plates/plate-01.webp"),
    assetUrl("intro/plates/plate-02.jpg"),
    assetUrl("intro/plates/plate-03.jpg"),
    assetUrl("intro/plates/plate-04.jpg"),
    assetUrl("intro/plates/plate-05.jpg"),
    assetUrl("intro/plates/plate-06.jpg"),
  ] as const;

  const forwardVideoUrls = [
    assetUrl("intro/videos/fwd-1.mp4"),
    assetUrl("intro/videos/fwd-2.mp4"),
    assetUrl("intro/videos/fwd-3.mp4"),
    assetUrl("intro/videos/fwd-4.mp4"),
    assetUrl("intro/videos/fwd-5.mp4"),
  ] as const;

  const reverseVideoUrls = [
    assetUrl("intro/videos/rev-1.mp4"),
    assetUrl("intro/videos/rev-2.mp4"),
    assetUrl("intro/videos/rev-3.mp4"),
    assetUrl("intro/videos/rev-4.mp4"),
    assetUrl("intro/videos/rev-5.mp4"),
  ] as const;

  return {
    plateUrls,
    forwardVideoUrls,
    reverseVideoUrls,
    getPlateUrl(page: IntroPageIndex) {
      return plateUrls[page];
    },
    getVideoUrl(clip: IntroClipIndex, direction: 1 | -1) {
      return direction === 1 ? forwardVideoUrls[clip - 1] : reverseVideoUrls[clip - 1];
    },
  };
}
