// Offline React tests for Desktop Cloud Chat Sync UI (SettingsSheet + NanoBananaStudio).
// Run from repo root with: node --test tests/desktop/cloud_chat_sync_ui.cjs
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const repoRoot = path.resolve(__dirname, "../..");
const frontendRoot = path.join(repoRoot, "desktop/frontend");
const dep = (id) => require(path.join(frontendRoot, "node_modules", id));
const ts = dep("typescript");
const React = dep("react");
const { createRoot } = dep("react-dom/client");

const doc = {
  nodeType: 9,
  addEventListener() {},
  removeEventListener() {},
  documentElement: { nodeName: "HTML" },
};
global.document = doc;
global.window = Object.assign(new EventTarget(), {
  document: doc,
  HTMLIFrameElement: class {},
  requestAnimationFrame: (fn) => { fn(); return 1; },
  cancelAnimationFrame() {},
  setTimeout: () => 1,
  clearTimeout() {},
});
global.IS_REACT_ACT_ENVIRONMENT = true;

const act = (fn) => React.act(async () => { await fn(); });
const allNodes = (n) => (Array.isArray(n) ? n.flatMap(allNodes) : n?.props ? [n, ...allNodes(n.props.children)] : []);
const textOf = (n) =>
  Array.isArray(n)
    ? n.map(textOf).join("")
    : n?.props
      ? textOf(n.props.children)
      : typeof n === "string" || typeof n === "number"
        ? String(n)
        : "";

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

const compiled = new Map();
function loadTs(relPath, deps = {}, win = global.window, dom = doc) {
  if (!compiled.has(relPath)) {
    const src = fs.readFileSync(path.join(frontendRoot, "src", relPath), "utf8");
    const { outputText } = ts.transpileModule(src, {
      fileName: relPath,
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        jsx: ts.JsxEmit.ReactJSX,
      },
    });
    compiled.set(relPath, outputText);
  }
  const imports = {
    react: React,
    "react/jsx-runtime": dep("react/jsx-runtime"),
    "lucide-react": dep("lucide-react"),
    ...deps,
  };
  const out = {};
  new Function("require", "exports", "window", "document", compiled.get(relPath))(
    (id) => {
      assert.ok(Object.hasOwn(imports, id), "Unexpected dependency: " + id);
      return imports[id];
    },
    out,
    win,
    dom,
  );
  return out;
}

async function mountSettings(t, initialWallet) {
  const pulls = [];
  let loginCalls = 0;
  let currentWallet = initialWallet;
  const session = {
    connected: true,
    device_id: "dev_sync_1",
    device_name: "Win-Lab",
    email_masked: "u***@jiyan.ink",
    username: "student",
  };
  const win = {
    requestAnimationFrame: () => 1,
    cancelAnimationFrame() {},
    setTimeout: () => 1,
    clearTimeout() {},
    location: { hash: "" },
    udDesktop: {
      getUrbanDrawAccount: async () => session,
      startUrbanDrawLogin: async () => {
        loginCalls += 1;
        return { ok: false, canceled: true, error: "canceled" };
      },
    },
  };
  const dom = { activeElement: null, contains: () => false };
  const api = {
    apiGet: async () => ({
      status: "ok",
      image_provider: "auto",
      gemini_base_url: "https://draw.239020.xyz",
      llm_provider: "urbandraw",
      base_url: "https://draw.239020.xyz/v1/chat/completions",
      model: "deepseek-flash",
    }),
    apiPut: async () => ({ status: "ok" }),
    apiPost: async () => ({ ok: true }),
    getUrbanDrawSession: async () => session,
    getUrbanDrawWallet: async () => currentWallet,
    pullUrbanDrawChatSync: async (projectId) => {
      pulls.push(projectId);
      return {
        status: "ok",
        account_key: currentWallet.account_key,
        project_id: projectId,
        copilot_count: 1,
        studio_count: 2,
      };
    },
  };

  const storeMod = loadTs(
    "store/useStudioStore.ts",
    {
      zustand: dep("zustand"),
      "./studioRegistry": loadTs("store/studioRegistry.ts"),
      "./layoutStore": { useLayoutStore: { getState: () => ({ setAuxOpen() {}, setActiveAuxTab() {}, openAuxTab() {} }) } },
      "../services/apiClient": api,
    },
    win,
    dom,
  );
  storeMod.useStudioStore.setState({
    activeProjectId: "proj_sync_demo",
    settingsOpen: true,
    introVisible: false,
    tourActive: false,
    refreshSystemHud: async () => {},
  });

  const { SettingsSheet } = loadTs(
    "components/shell/SettingsSheet.tsx",
    {
      "../../store/useStudioStore": storeMod,
      "../../services/apiClient": api,
      "../../utils/metrics": {
        extractUrlOrigin: (url) => { try { return new URL(url).origin; } catch { return ""; } },
        trapFocusOnKeyDown() {},
      },
      "../../utils/textModelCatalog": loadTs("utils/textModelCatalog.ts"),
      "../../store/updateState": {
        useUpdateState: () => ({}),
        updateMonitor: { refresh: async () => ({}) },
      },
      "./UrbanDrawLedger": { UrbanDrawLedger: "ledger" },
      "./HarnessLedgerSection": { HarnessLedgerSection: () => null },
      "../ui": { AppleButton: "button" },
      "./settingsDraft": loadTs("components/shell/settingsDraft.ts"),
    },
    win,
    dom,
  );

  const root = createRoot({ nodeType: 1, tagName: "DIV", nodeName: "DIV", ownerDocument: doc, addEventListener() {} });
  let tree;
  function Host() { tree = SettingsSheet(); return null; }
  t.after(() => act(() => root.unmount()));
  await act(() => root.render(React.createElement(Host)));

  const find = (id) => allNodes(tree).find((n) => n.props["data-testid"] === id);
  return {
    find,
    text: () => textOf(tree),
    pulls,
    getLoginCalls: () => loginCalls,
    setWallet: async (nextWallet) => {
      currentWallet = nextWallet;
      await act(() => storeMod.useStudioStore.getState().refreshUrbanDrawState());
    },
    click: (id) => act(async () => {
      const target = find(id);
      assert.ok(target, "missing testid " + id);
      assert.ok(!target.props.disabled, id + " is disabled");
      await target.props.onClick({ stopPropagation() {} });
    }),
  };
}

test("SettingsSheet: legacy ud_dev_ upgrade banner, authorized sync pill, readonly caption, and clean copy", async (t) => {
  const baseWallet = {
    connected: true,
    available: true,
    auth_mode: "device",
    email_masked: "u***@jiyan.ink",
    username: "student",
    balance_yuan: "12.5000",
    account_key: "u_0123456789abcdef",
    chat_cloud_enabled: true,
    chat_sync_authorized: false,
    chat_storage_readonly: false,
  };
  const h = await mountSettings(t, baseWallet);

  // 1. Legacy ud_dev_ without chats scope shows upgrade row + invokes PKCE login
  assert.ok(h.find("urbandraw-chat-sync-upgrade"));
  assert.match(h.text(), /跨设备云同步需升级设备授权/);
  assert.match(h.text(), /重新授权开启云同步/);
  assert.equal(h.find("urbandraw-chat-sync-status"), undefined);
  await h.click("urbandraw-upgrade-chat-sync-btn");
  assert.equal(h.getLoginCalls(), 1);

  // 2. Authorized device shows quiet active caption + working 立即同步 button
  await h.setWallet({ ...baseWallet, chat_sync_authorized: true, chat_storage_readonly: false });
  assert.ok(h.find("urbandraw-chat-sync-status"));
  assert.match(h.text(), /云同步已开启（180天对话 \/ 30天预览）/);
  await h.click("urbandraw-sync-now-btn");
  assert.deepEqual(h.pulls, ["proj_sync_demo"]);
  assert.match(h.text(), /已同步 3 条云端记录/);

  // 3. Readonly mode switches caption cleanly
  await h.setWallet({ ...baseWallet, chat_sync_authorized: true, chat_storage_readonly: true });
  assert.match(h.text(), /云同步当前为只读模式/);

  // 4. Neutral academic copy check inside account card
  const accountText = textOf(h.find("urbandraw-device-auth-card"));
  assert.doesNotMatch(accountText, /UrbanDraw|中转站|×1\.20|旧版工坊/);
});

test("NanoBananaStudio: auto-pull, disconnect clear, buildApiUrl(url, true), disabled local actions, expired placeholder", async (t) => {
  const remoteSession = {
    id: "nb_remote_1",
    title: "其他设备画布",
    created_at: "2026-12-30T08:00:00Z",
    updated_at: "2026-12-30T09:00:00Z",
    cloud_synced: true,
    local_asset_available: false,
    turns: [
      {
        id: "t_live_preview",
        kind: "image",
        mode: "layer_decompose",
        model: "gemini-nano-banana-3",
        model_label: "Nano Banana 3",
        prompt: "历史红砖街区晨光效果图",
        image_size: "2K",
        image_url: "/api/urban-draw/chat-sync/attachments/att_0123456789abcdef01234567",
        source_before_url: "/api/urban-draw/chat-sync/attachments/att_fedcba9876543210fedcba98",
        image_path: "",
        layer_count: 4,
        charged_yuan: "0.4500",
        cloud_synced: true,
        local_asset_available: false,
        created_at: "2026-12-30T08:30:00Z",
      },
      {
        id: "t_expired_preview",
        kind: "image",
        mode: "generate",
        model: "gemini-nano-banana-3",
        model_label: "Nano Banana 3",
        prompt: "超过30天的远端预览记录",
        image_size: "1K",
        image_url: "",
        image_path: "",
        charged_yuan: "0.2400",
        cloud_synced: true,
        local_asset_available: false,
        created_at: "2026-11-01T08:30:00Z",
      },
    ],
  };

  let syncStatus = {
    status: "ok",
    enabled: true,
    authorized: true,
    readonly: false,
    account_key: "u_aaaa111122223333",
    device_id: "dev_2",
    last_sync_at: "",
    pending_count: 0,
    cached_copilot_threads: 0,
    cached_studio_threads: 1,
  };
  let sessionsReply = [remoteSession];
  let pullGate = null;
  const pullCalls = [];
  const sessionGets = [];
  const buildUrlCalls = [];
  const downloads = [];
  const postCalls = [];
  const patchCalls = [];

  const storeState = {
    activeStudio: "nano-banana",
    navigateToStudio() {},
    activeProjectId: "proj_a",
    lockedTargetPlot: { plot_id: "P1", name: "示范地块" },
    settingsOpen: false,
    setSettingsOpen() {},
    openUrbanDrawRecharge() {},
    refreshUrbanDrawState: async () => {},
    urbanDrawSession: { connected: true, device_id: "dev_2" },
    urbanDrawWallet: {
      connected: true,
      available: true,
      auth_mode: "device",
      chat_cloud_enabled: true,
      chat_sync_authorized: true,
      account_key: "u_aaaa111122223333",
    },
    urbanDrawLastPaidAt: 0,
    pendingStudioCapture: null,
    consumePendingStudioCapture: () => null,
    setPendingAtlasImage() {},
  };
  const useStudioStore = (sel) => (sel ? sel(storeState) : storeState);
  useStudioStore.getState = () => storeState;

  const api = {
    apiGet: async (url) => {
      if (url.endsWith("/catalog")) {
        return {
          configured: true,
          is_relay: true,
          gateway_label: "极研云端",
          studio_default_model: "gemini-nano-banana-3",
          image_models: [],
          video_model: { resolutions: ["360p"], aspect_ratios: ["16:9"], pricing_usd_per_sec: { "360p": 0.02 } },
          site_views: [],
          aspect_ratios: ["16:9"],
        };
      }
      if (url.endsWith("/sessions")) {
        sessionGets.push(storeState.activeProjectId);
        return { sessions: sessionsReply };
      }
      throw new Error("Unexpected GET " + url);
    },
    apiPost: async (url, body) => {
      postCalls.push({ url, body });
      return { status: "ok" };
    },
    apiPatch: async (url, body) => {
      patchCalls.push({ url, body });
      return { status: "ok" };
    },
    apiDelete: async () => ({ status: "ok" }),
    apiUpload: async () => ({}),
    buildApiUrl: (url, includeQueryToken = false) => {
      buildUrlCalls.push({ url, includeQueryToken });
      return includeQueryToken ? `${url}?token=mock_tok` : url;
    },
    getUrbanDrawChatSyncStatus: async () => syncStatus,
    pullUrbanDrawChatSync: async (projectId) => {
      pullCalls.push(projectId);
      if (pullGate) {
        const g = pullGate;
        pullGate = null;
        await g.promise;
      }
      return {
        status: "ok",
        account_key: syncStatus.account_key,
        project_id: projectId,
        copilot_count: 0,
        studio_count: 1,
      };
    },
  };

  const { NanoBananaStudio } = loadTs("features/nanoBanana/NanoBananaStudio.tsx", {
    "../../components/ui": { AppleButton: "button" },
    "../../services/apiClient": api,
    "../../store/useStudioStore": { useStudioStore },
    "../studioFeature": { StudioFeatureSlots: "slots" },
    "../studio/WhiteModelPickerModal": { WhiteModelPickerModal: "modal" },
    "./captureHandoff": { takePendingCaptureForProject: () => null },
    "./MaskInpaintModal": { MaskInpaintModal: "mask" },
    "./NanoBananaInspector": { NanoBananaInspector: "inspector" },
    "./SvgPreviewModal": { SvgPreviewModal: "svg" },
    "./ImageLightbox": { ImageLightbox: "lightbox" },
    "./thinkingPricing": loadTs("features/nanoBanana/thinkingPricing.ts"),
    "./mediaActions": {
      downloadMedia: async (url, name) => {
        downloads.push({ url, name });
      },
    },
    "./useSiteWhiteModelPicker": {
      useSiteWhiteModelPicker: () => ({
        capturing: false,
        activeBaseScopeLabel: "",
        setOpen() {},
        modalProps: {},
      }),
    },
  });

  const root = createRoot({ nodeType: 1, tagName: "DIV", nodeName: "DIV", ownerDocument: doc, addEventListener() {} });
  let stageTree;
  function Host() {
    stageTree = NanoBananaStudio({ tab: "image", stageTarget: {}, inspectorTarget: {} }).props.stage;
    return null;
  }
  const render = () => act(() => root.render(React.createElement(Host)));
  t.after(() => act(() => root.unmount()));

  await render();

  // 1. Auto-pull fired on mount and reloaded sessions
  assert.deepEqual(pullCalls, ["proj_a"]);
  assert.ok(sessionGets.length >= 2);

  // 2. Remote-only session badge & remote preview badge rendered
  const findByTestId = (id) => allNodes(stageTree).find((n) => n.props["data-testid"] === id);
  assert.ok(findByTestId("nb-session-cloud-badge-nb_remote_1"));
  assert.ok(findByTestId("nb-turn-cloud-preview-badge-t_live_preview"));
  assert.match(textOf(stageTree), /云端预览 · 高清原件位于原设备/);

  // 3. Preview <img> uses buildApiUrl(url, true) so ?token= passes verify_session_token
  const liveAttUrl = "/api/urban-draw/chat-sync/attachments/att_0123456789abcdef01234567";
  const liveImg = allNodes(stageTree).find((n) => n.type === "img" && n.props.src === `${liveAttUrl}?token=mock_tok`);
  assert.ok(liveImg, "Preview <img> must pass includeQueryToken=true to buildApiUrl");
  assert.ok(buildUrlCalls.some((c) => c.url === liveAttUrl && c.includeQueryToken === true));

  // 4. Expired remote preview renders muted placeholder with zero broken <img>
  const expiredBox = findByTestId("nb-remote-preview-expired-t_expired_preview");
  assert.ok(expiredBox);
  assert.match(textOf(expiredBox), /预览图已超过 30 天有效期（高清原件位于原设备）/);
  const brokenImg = allNodes(stageTree).find((n) => n.type === "img" && (!n.props.src || n.props.src === "?token=mock_tok"));
  assert.equal(brokenImg, undefined);

  // 5. All local-disk-only actions are disabled with required tooltip
  const tooltip = "高清原件位于原生成设备，可在此下载预览图";
  const buttons = allNodes(stageTree).filter((n) => n.type === "button");
  for (const label of [
    "精修",
    "蒙版重绘",
    "超分",
    "拆层导出",
    "打包全部图层 (.zip)",
    "设为风格锚点",
    "转视频",
    "现状→方案视频",
    "设为首帧",
    "设为尾帧",
    "同步前后对比",
    "送入 A3 展板",
  ]) {
    const btn = buttons.find((b) => textOf(b).includes(label));
    assert.ok(btn, "Missing button: " + label);
    assert.equal(btn.props.disabled, true, `Button ${label} must be disabled on remote-only turn`);
    assert.equal(btn.props.title, tooltip, `Button ${label} must show remote tooltip`);
    // Defensive guard check: even calling onClick directly cannot dispatch broken requests
    await act(async () => { await btn.props.onClick?.(); });
  }
  assert.equal(postCalls.length, 0);
  assert.equal(patchCalls.length, 0);

  // 6. 下载预览图 stays enabled and calls downloadMedia cleanly
  const dlBtn = findByTestId("nb-download-turn-t_live_preview");
  assert.ok(dlBtn);
  assert.match(textOf(dlBtn), /下载预览图/);
  assert.ok(!dlBtn.props.disabled);
  await act(async () => { await dlBtn.props.onClick(); });
  assert.deepEqual(downloads, [{ url: liveAttUrl, name: "t_live_preview_preview.webp" }]);

  // 7. Switching project guards stale pull; disconnecting clears remote-only sessions immediately
  pullGate = deferred();
  const slowGate = pullGate;
  storeState.activeProjectId = "proj_b";
  await render();
  assert.equal(pullCalls.at(-1), "proj_b");
  const getsBeforeDisconnect = sessionGets.length;

  // Disconnect while proj_b pull is still pending
  syncStatus = { ...syncStatus, authorized: false, account_key: "" };
  storeState.urbanDrawSession = { connected: false, device_id: "" };
  storeState.urbanDrawWallet = null;
  sessionsReply = [];
  await render();
  assert.ok(sessionGets.length > getsBeforeDisconnect, "Disconnect must immediately reload sessions");
  assert.equal(findByTestId("nb-session-cloud-badge-nb_remote_1"), undefined, "Remote-only session must vanish on disconnect");

  // Resolving stale proj_b pull afterwards must NOT re-trigger session reload
  const getsAfterDisconnect = sessionGets.length;
  await act(async () => { slowGate.resolve(); });
  assert.equal(sessionGets.length, getsAfterDisconnect);
});
