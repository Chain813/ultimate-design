import type { IntroClipIndex, IntroPageIndex } from "./portalMath";

export interface IntroMediaAssets {
  plateUrls: readonly [string, string, string, string, string, string];
  forwardVideoUrls: readonly [string, string, string, string, string];
  reverseVideoUrls: readonly [string, string, string, string, string];
  getPlateUrl: (page: IntroPageIndex) => string;
  getVideoUrl: (clip: IntroClipIndex, direction: 1 | -1) => string;
}

export function resolveIntroAssets(base = new URL(import.meta.env.BASE_URL, document.baseURI)): IntroMediaAssets {
  const assetUrl = (path: string) => new URL(path, base).href;

  // The desktop protocol caches media as immutable. Version replaced files by SHA-256 prefix.
  const plateUrls = [
    assetUrl("intro/plates/plate-01.webp"),
    assetUrl("intro/plates/plate-02.jpg?v=f22ad3e18e4c"),
    assetUrl("intro/plates/plate-03.jpg"),
    assetUrl("intro/plates/plate-04.jpg"),
    assetUrl("intro/plates/plate-05.jpg?v=b3003acce545"),
    assetUrl("intro/plates/plate-06.jpg"),
  ] as const;

  const forwardVideoUrls = [
    assetUrl("intro/videos/fwd-1.mp4?v=35ca85e32995"),
    assetUrl("intro/videos/fwd-2.mp4?v=0c8662ef7bf8"),
    assetUrl("intro/videos/fwd-3.mp4?v=c5a321c95201"),
    assetUrl("intro/videos/fwd-4.mp4?v=08beb024805f"),
    assetUrl("intro/videos/fwd-5.mp4?v=79ec081ce8b7"),
  ] as const;

  const reverseVideoUrls = [
    assetUrl("intro/videos/rev-1.mp4?v=92f08610d303"),
    assetUrl("intro/videos/rev-2.mp4?v=87525d813679"),
    assetUrl("intro/videos/rev-3.mp4?v=0f4a768e41db"),
    assetUrl("intro/videos/rev-4.mp4?v=d2fb18e634b0"),
    assetUrl("intro/videos/rev-5.mp4?v=aa60b7a995d1"),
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
