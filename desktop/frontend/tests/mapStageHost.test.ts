import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

test("map stage reserves the current visible widths of the floating overlays", async () => {
  const hostPath = "/src/components/shell/MapStageHost.tsx";
  assert.ok(existsSync(new URL(".." + hostPath, import.meta.url)), "persistent map stage is available");

  const server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  try {
    const { measureMapPadding } = await server.ssrLoadModule(hostPath);
    const overlay = (width: number, visibility = "visible") => ({
      ownerDocument: { defaultView: { getComputedStyle: () => ({ display: "block", visibility }) } },
      getBoundingClientRect: () => ({ width }),
    });

    assert.deepEqual(measureMapPadding(overlay(223.5), overlay(361)), {
      top: 64, right: 361, bottom: 72, left: 224,
    });
    assert.deepEqual(measureMapPadding(overlay(56), overlay(360, "hidden")), {
      top: 64, right: 0, bottom: 72, left: 56,
    });
    assert.deepEqual(measureMapPadding(null, null), { top: 64, right: 0, bottom: 72, left: 0 });
  } finally {
    await server.close();
  }
});
