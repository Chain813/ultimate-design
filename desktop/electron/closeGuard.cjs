"use strict";

/**
 * Coordinates whole-window close & app quit protection when the renderer
 * reports unsaved settings edits.
 *
 * State transitions:
 * - Clean (dirty === false): `handleWindowClose` and `handleBeforeQuit` do not
 *   prevent default; the window closes and the app quits immediately with zero prompt.
 * - Dirty (dirty === true): `handleWindowClose` prevents default, focuses the
 *   window, and notifies the renderer (`ud:window-close-requested`).
 *   `handleBeforeQuit` prevents default without stopping the sidecar and triggers
 *   the same close prompt (remembering `quitPending = true`).
 * - Confirmed (`confirmClose()`): clears `dirty`, marks `closeApproved = true`,
 *   and closes the window (or resumes `app.quit()` when `quitPending` was set).
 * - Cancelled (`cancelClose()`): clears `awaitingDecision` and `quitPending`,
 *   keeping `dirty` intact so the window stays open and remains protected.
 */
function createWindowCloseGuard(options = {}) {
  const getWindow = typeof options.getWindow === "function" ? options.getWindow : () => null;
  const onRequestRendererClose =
    typeof options.onRequestRendererClose === "function"
      ? options.onRequestRendererClose
      : (win) => {
          if (win && !win.isDestroyed?.() && win.webContents && !win.webContents.isDestroyed?.()) {
            win.webContents.send("ud:window-close-requested");
          }
        };
  const onSaveWindowBounds =
    typeof options.onSaveWindowBounds === "function" ? options.onSaveWindowBounds : () => {};
  const onQuitProceed =
    typeof options.onQuitProceed === "function" ? options.onQuitProceed : () => {};
  const onRequestAppQuit =
    typeof options.onRequestAppQuit === "function" ? options.onRequestAppQuit : () => {};
  const onFocusWindow =
    typeof options.onFocusWindow === "function"
      ? options.onFocusWindow
      : (win) => {
          if (win && !win.isDestroyed?.()) {
            if (typeof win.isMinimized === "function" && win.isMinimized()) {
              win.restore?.();
            }
            win.show?.();
            win.focus?.();
          }
        };

  let dirty = false;
  let closeApproved = false;
  let awaitingDecision = false;
  let quitPending = false;

  function canPromptRenderer(win) {
    return Boolean(
      win &&
        !win.isDestroyed?.() &&
        win.webContents &&
        !win.webContents.isDestroyed?.() &&
        !win.webContents.isCrashed?.()
    );
  }

  function setDirty(nextDirty) {
    dirty = Boolean(nextDirty);
    if (!dirty && !awaitingDecision) {
      quitPending = false;
    }
  }

  function allowImmediateExit() {
    dirty = false;
    closeApproved = true;
    awaitingDecision = false;
    quitPending = false;
  }

  function handleWindowClose(event) {
    const win = getWindow();
    if (closeApproved || !dirty || !canPromptRenderer(win)) {
      closeApproved = false;
      awaitingDecision = false;
      dirty = false;
      onSaveWindowBounds(win);
      return { prevented: false };
    }
    event?.preventDefault?.();
    awaitingDecision = true;
    onFocusWindow(win);
    onRequestRendererClose(win);
    return { prevented: true };
  }

  function handleBeforeQuit(event) {
    const win = getWindow();
    if (closeApproved || !dirty || !canPromptRenderer(win)) {
      onQuitProceed();
      return { prevented: false };
    }
    event?.preventDefault?.();
    quitPending = true;
    awaitingDecision = true;
    onFocusWindow(win);
    onRequestRendererClose(win);
    return { prevented: true };
  }

  function confirmClose() {
    const win = getWindow();
    const shouldQuitApp = quitPending;
    dirty = false;
    awaitingDecision = false;
    quitPending = false;
    closeApproved = true;
    if (shouldQuitApp) {
      onRequestAppQuit();
      return { closed: true, quitRequested: true };
    }
    if (win && !win.isDestroyed?.()) {
      win.close();
      return { closed: true, quitRequested: false };
    }
    closeApproved = false;
    return { closed: false, quitRequested: false };
  }

  function cancelClose() {
    awaitingDecision = false;
    quitPending = false;
    closeApproved = false;
  }

  function handleWindowClosed() {
    dirty = false;
    closeApproved = false;
    awaitingDecision = false;
    quitPending = false;
  }

  function getState() {
    return { dirty, closeApproved, awaitingDecision, quitPending };
  }

  return {
    setDirty,
    allowImmediateExit,
    handleWindowClose,
    handleBeforeQuit,
    confirmClose,
    cancelClose,
    handleWindowClosed,
    getState,
  };
}

module.exports = { createWindowCloseGuard };
