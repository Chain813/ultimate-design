import assert from "node:assert/strict";
import test from "node:test";
import { createUpdateMonitor, requestUpdateRestart, resolveUpdate, updateMonitor } from "../src/store/updateState.ts";

const runtime = { version: "7.3.5-hot.2", shellVersion: "7.3.2" };
const active = { effectiveVersion: runtime.version, shellVersion: runtime.shellVersion, verified: true, hotUpdateActive: true };
const ready = { phase: "ready", currentVersion: runtime.version, latestVersion: runtime.version, percent: 100 };
const staged = { ...active, effectiveVersion: "7.3.5-hot.10", verified: false };
const builtin = { ...active, hotUpdateActive: false, verified: false, effectiveVersion: runtime.shellVersion };

test("a verified running overlay wins over a stale ready notification", () => {
  const view = resolveUpdate(runtime, active, ready);
  assert.equal(view.kind, "verified");
  assert.equal(view.overlay, runtime.version);
  assert.equal(view.shell, runtime.shellVersion);
  assert.equal(view.notice, null);
  assert.equal(view.restartTarget, "");
  assert.equal(view.commit, "");
  assert.equal(resolveUpdate({ ...runtime, buildCommit: "a689c2d" }, active).commit, "a689c2d");
  assert.equal(resolveUpdate({ ...runtime, buildCommit: "not-a-hash" }, active).commit, "");
});

test("the disk pointer can name a newer bundle even when auto.currentVersion also names it", () => {
  const view = resolveUpdate(runtime, staged, {
    ...ready, latestVersion: staged.effectiveVersion, currentVersion: staged.effectiveVersion,
  });
  assert.equal(view.kind, "staged");
  assert.equal(view.running, runtime.version);
  assert.equal(view.notice?.phase, "ready");
  assert.equal(view.restartTarget, staged.effectiveVersion);
  assert.equal(resolveUpdate(runtime, { ...staged, effectiveVersion: "v7.3.5+hot.2" }, ready).kind, "verifying");
  assert.equal(resolveUpdate(runtime, { ...staged, effectiveVersion: "7.3.5-hot.1" }, ready).restartTarget, "");
});

test("unknown, mismatched and missing evidence never imply success or a restart", () => {
  for (const view of [
    resolveUpdate(undefined, active, ready), resolveUpdate(runtime, undefined, ready),
    resolveUpdate(runtime, { ...active, shellVersion: "7.4.0" }, ready),
    resolveUpdate(runtime, { ...active, verified: undefined }, ready),
    resolveUpdate(runtime, { ...active, effectiveVersion: "broken" }, ready),
    resolveUpdate(runtime, { ...staged, verified: true }, ready),
  ]) {
    assert.equal(view.kind, "unknown");
    assert.equal(view.notice, null);
    assert.equal(view.restartTarget, "");
  }
});

test("disabling an overlay is not a live rollback; automatic fallback is distinct", () => {
  const disabled = { ...builtin, lastDisabledReason: "manual-user-rollback" };
  const pending = resolveUpdate(runtime, disabled, ready);
  assert.equal(pending.kind, "rollback-pending");
  assert.equal(pending.overlay, runtime.version);
  assert.equal(pending.restartTarget, runtime.shellVersion);
  assert.equal(pending.notice, null);
  const shell = { ...runtime, version: runtime.shellVersion };
  for (const reason of ["manual-user-rollback", "auto-rollback-after-boot-failure"]) {
    const after = resolveUpdate(shell, { ...builtin, lastDisabledReason: reason }, ready);
    assert.equal(after.kind, "rolled-back");
    assert.equal(after.restartTarget, "");
    assert.equal(after.overlay, null);
  }
  assert.equal(resolveUpdate(shell, { ...builtin, lastDisabledReason: "shell-too-old" }, ready).kind, "disabled");
});

test("only a fresh version can show download and full-installer prompts", () => {
  for (const phase of ["downloading", "installer-required"]) {
    assert.equal(resolveUpdate(runtime, active, { ...ready, phase }).notice, null);
    assert.equal(resolveUpdate(runtime, active, { ...ready, phase, latestVersion: "7.4.0" }).notice?.phase, phase);
  }
});

test("only confirm the running hot bundle; read the pointer again after the IPC reply", async () => {
  let disk = staged;
  let calls = 0;
  const bridge = {
    runtimeConfig: runtime, getHotUpdateStatus: async () => disk, getAutoUpdateState: async () => ready,
    confirmHotBundleBoot: async () => { calls++; disk = active; return true; },
  };
  const monitor = createUpdateMonitor(() => bridge);
  await monitor.confirmBoot();
  assert.equal(calls, 0);
  disk = { ...active, verified: false };
  await monitor.confirmBoot();
  assert.equal(calls, 1);
  assert.equal(monitor.getSnapshot().kind, "verified");
  assert.equal(monitor.getSnapshot().notice, null);
});

test("unconfirmed startup, rejected confirmation and rejected reads fail closed", async () => {
  const bridge = {
    runtimeConfig: runtime, getHotUpdateStatus: async () => ({ ...active, verified: false }),
    getAutoUpdateState: async () => ready, confirmHotBundleBoot: async () => false,
  };
  const monitor = createUpdateMonitor(() => bridge);
  await monitor.refresh();
  assert.equal(monitor.getSnapshot().kind, "verifying");
  assert.equal(monitor.getSnapshot().notice, null);
  await monitor.confirmBoot();
  assert.equal(monitor.getSnapshot().kind, "verification-failed");
  bridge.getHotUpdateStatus = async () => { throw Error("IPC unavailable"); };
  await monitor.refresh();
  assert.equal(monitor.getSnapshot().kind, "unknown");
  assert.equal(monitor.getSnapshot().notice, null);
});

test("a late initial read cannot overwrite a more recent disk state", async () => {
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  let read = 0;
  const monitor = createUpdateMonitor(() => ({
    runtimeConfig: runtime, getHotUpdateStatus: () => ++read === 1 ? delayed : Promise.resolve(active),
    getAutoUpdateState: async () => ready,
  }));
  const first = monitor.refresh();
  await monitor.refresh();
  release(staged);
  await first;
  assert.equal(monitor.getSnapshot().kind, "verified");
  assert.equal(monitor.getSnapshot().notice, null);
});

test("a same-version local replacement is not mistaken for the booted record", async () => {
  const initial = { ...active, installedAt: "2026-12-01T00:00:00Z" };
  const changed = { ...active, verified: false, installedAt: "2026-12-02T00:00:00Z" };
  let calls = 0;
  const monitor = createUpdateMonitor(() => ({
    runtimeConfig: { ...runtime, hotUpdate: initial },
    getHotUpdateStatus: async () => changed,
    confirmHotBundleBoot: async () => { calls++; return true; },
  }));
  await monitor.confirmBoot();
  assert.equal(calls, 0);
  assert.equal(monitor.getSnapshot().kind, "staged");
  assert.equal(monitor.getSnapshot().restartTarget, runtime.version);
  assert.equal(resolveUpdate({ ...runtime, hotUpdate: initial }, { ...changed, installedAt: "" }).kind, "unknown");
});

test("the shell response alone is not proof that startup was verified", async () => {
  const monitor = createUpdateMonitor(() => ({
    runtimeConfig: runtime, getHotUpdateStatus: async () => ({ ...active, verified: false }),
    confirmHotBundleBoot: async () => true,
  }));
  await monitor.confirmBoot();
  assert.equal(monitor.getSnapshot().kind, "verifying");
  assert.equal(monitor.getSnapshot().notice, null);
});

test("multiple consumers share one subscription and release it on last unmount", () => {
  let count = 0;
  const monitor = createUpdateMonitor(() => ({
    onAutoUpdateState: () => { count++; return () => { count--; }; },
  }));
  const offBanner = monitor.subscribe(() => {});
  const offToolbar = monitor.subscribe(() => {});
  assert.equal(count, 1);
  offBanner();
  assert.equal(count, 1);
  offToolbar();
  assert.equal(count, 0);
});

test("a failed backend health check must not confirm even an already marked record", async () => {
  let calls = 0;
  const monitor = createUpdateMonitor(() => ({
    runtimeConfig: runtime, getHotUpdateStatus: async () => active,
    confirmHotBundleBoot: async () => { calls++; return true; },
  }));
  await monitor.confirmBoot(false);
  assert.equal(calls, 0);
  assert.equal(monitor.getSnapshot().kind, "verification-failed");
  assert.equal(monitor.getSnapshot().notice, null);
});

test("cancel or a changed target prevents relaunch; an unchanged confirmed target can restart", async t => {
  let disk = staged;
  let approved = false;
  let requests = 0;
  const original = globalThis.window;
  t.after(() => {
    if (original) globalThis.window = original;
    else Reflect.deleteProperty(globalThis, "window");
  });
  Object.defineProperty(globalThis, "window", { configurable: true, writable: true, value: {
    confirm: () => approved,
    udDesktop: { runtimeConfig: runtime, getHotUpdateStatus: async () => disk,
      relaunchApp: async () => { requests++; return true; } },
  } });
  await updateMonitor.refresh();
  await requestUpdateRestart();
  assert.equal(requests, 0);
  approved = true;
  disk = { ...staged, effectiveVersion: "7.3.5-hot.11" };
  await requestUpdateRestart();
  assert.equal(requests, 0);
  await requestUpdateRestart();
  assert.equal(requests, 1);
});

test("staged full installer resolves to installer-staged and requestUpdateRestart dispatches to applyStagedInstallerAndRestart", async t => {
  const stagedInstDisk = {
    ...builtin,
    stagedInstaller: {
      version: "7.5.0",
      sha256: "a".repeat(64),
      bytes: 611_633_882,
      stagedAt: "2026-12-28T16:00:00Z",
    },
  };
  const view = resolveUpdate({ version: "7.3.2", shellVersion: "7.3.2" }, stagedInstDisk);
  assert.equal(view.kind, "installer-staged");
  assert.equal(view.restartTarget, "7.5.0");
  assert.equal(view.restartMode, "installer");
  assert.equal(view.notice?.phase, "installer-ready");
  assert.equal(view.notice?.installerBytes, 611_633_882);

  // In-app full installer downloading notice preserves byte progress
  const dlView = resolveUpdate(
    { version: "7.3.2", shellVersion: "7.3.2" },
    builtin,
    {
      phase: "installer-downloading",
      currentVersion: "7.3.2",
      shellVersion: "7.3.2",
      latestVersion: "7.5.0",
      percent: 42,
      receivedBytes: 250_000_000,
      totalBytes: 600_000_000,
      notes: "",
      installerUrl: "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.5.0/setup.exe",
      installerSha256: "b".repeat(64),
      installerBytes: 600_000_000,
      hotBundleBytes: 0,
      error: "",
    }
  );
  assert.equal(dlView.notice?.phase, "installer-downloading");
  assert.equal(dlView.notice?.percent, 42);
  assert.equal(dlView.notice?.receivedBytes, 250_000_000);
  assert.equal(dlView.notice?.totalBytes, 600_000_000);

  let installerApplies = 0;
  let hotRelaunches = 0;
  const original = globalThis.window;
  t.after(() => {
    if (original) globalThis.window = original;
    else Reflect.deleteProperty(globalThis, "window");
  });
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    writable: true,
    value: {
      confirm: () => true,
      alert: () => {},
      udDesktop: {
        runtimeConfig: { version: "7.3.2", shellVersion: "7.3.2" },
        getHotUpdateStatus: async () => stagedInstDisk,
        relaunchApp: async () => { hotRelaunches++; return true; },
        applyStagedInstallerAndRestart: async () => { installerApplies++; return { ok: true, version: "7.5.0" }; },
      },
    },
  });
  await updateMonitor.refresh();
  await requestUpdateRestart();
  assert.equal(installerApplies, 1);
  assert.equal(hotRelaunches, 0);
});
