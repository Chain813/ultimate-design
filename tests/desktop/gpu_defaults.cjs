/** Test only the actual Electron startup switch block. Does not launch Chromium. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const main = fs.readFileSync(path.resolve(__dirname, "../../desktop/electron/main.cjs"), "utf8");
const source = main.match(/let desktopPrefs = loadDesktopPreferences\(\);\s*([\s\S]*?)\r?\n\/\/ ={10,}\r?\n\/\/ 2\. Single-Instance Lock/);
assert.ok(source, "locate Electron graphics configuration before startup");

function switchesFor(unlockFps) {
  const names = [];
  vm.runInNewContext(source[1], {
    app: { commandLine: { appendSwitch: (name) => names.push(name) } },
    desktopPrefs: { unlockFps },
  });
  return names;
}

test("Default GPU policy leaves driver compatibility and GPU rasterization to Chromium", () => {
  assert.deepEqual(switchesFor(false), ["enable-webgl"]);
  assert.deepEqual(switchesFor(undefined), ["enable-webgl"]);
});

test("Explicit unlockFps keeps existing VSync and frame-rate controls without other GPU overrides", () => {
  assert.deepEqual(switchesFor(true), ["enable-webgl", "disable-frame-rate-limit", "disable-gpu-vsync"]);
});
