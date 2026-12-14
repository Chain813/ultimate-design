// Offline app-level regression. Run using desktop/electron/node_modules/electron/dist/electron.exe
// tests/desktop/nano_banana_ui_smoke.cjs. No user profile, live sidecar or provider is involved.
const {app, BrowserWindow, nativeImage, session} = require("electron");
const path = require("node:path");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const {pathToFileURL} = require("node:url");
const assert = require("node:assert/strict");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-studio-test-"));
app.setPath("userData", scratch);
app.disableHardwareAcceleration();

// This function is bundled with the real app components by Vite.
async function runUI() {
  const check = (v, message) => { if (!v) throw Error(message); };
  const pause = () => new Promise(resolve => setTimeout(resolve, 35));
  async function until(predicate, label) {
    for (let n = 0; n < 100; n++) {
      const result = predicate();
      if (result) return result;
      await pause();
    }
    throw Error("Timed out: " + label);
  }
  const button = text => [...document.querySelectorAll("button")].find(b => b.textContent.trim() === text);
  const dialog = () => document.querySelector('[role="dialog"]');
  const prompt = () => document.querySelector('[data-testid="nb-prompt-input"]');
  const project = "offline-project";
  const reference = mediaOrigin + "/site.png?version=1";
  const completed = {id: "old1", kind: "image", model: "mock", mode: "generate", prompt: "existing",
    image_url: reference, width: 2048, height: 1152, image_size: "2K"};
  const interrupted = {id: "old2", kind: "image", model: "mock", mode: "generate",
    prompt: "manual only", status: "interrupted"};
  const session = {id: "session1", title: "Offline", turns: [completed, interrupted]};
  const model = {id:"gemini-nano-banana-3", short_label:"mock", resolutions:["1K","2K"],
    capabilities:["generate"], thinking_levels:[], pricing:{}, max_refs:14};
  let fixture = "ok", polls = 0;
  const renders = [], jobs = [], captures = [];
  const response = data => Response.json(data);
  window.fetch = async (url, init = {}) => {
    const pathname = new URL(url, location.href).pathname;
    const body = init.body ? JSON.parse(init.body) : {};
    if (url === reference) return originalFetch(url);
    if (pathname.endsWith("/catalog")) return response({configured:true, image_models:[model],
      site_views:[{id:"birdseye_sw",label:"test"}], aspect_ratios:["16:9"]});
    if (pathname.endsWith("/sessions")) return response({sessions:[session]});
    if (pathname.endsWith("/capture-site-base")) {
      captures.push(body);
      return response({...body, project_id:project, url:reference, filename:"site.png", path:"site.png",
        kind:"image", width:2048, height:1152});
    }
    if (pathname.endsWith("/generate-image")) {
      jobs.push(body);
      await pause();
      return response({job_id:"job1"});
    }
    if (pathname.endsWith("/jobs/job1")) {
      polls++;
      return response({status:"running", progress:45});
    }
    if (pathname.endsWith("/depth-preview")) {
      if (fixture === "fail") return Response.json({detail:"mock failure"}, {status:500});
      return response({...body, file_path:fixture + ".png", preview_url:"/mock.png", bldg_count:10,
        project_id:fixture === "other" ? "wrong" : project, plot_name:body.target_plot_name,
        focus_bbox:fixture === "bbox" ? [2,3,4,5] : body.bbox,
        view_preset:fixture === "view" ? "stale" : body.view_preset});
    }
    if (pathname.endsWith("/render")) {
      renders.push(body);
      return response({image_url:"/result.png"});
    }
    if (/\/(config|before-after|profile)$/.test(pathname)) return response({});
    throw Error("Unexpected request: " + pathname);
  };
  useStudioStore.setState({activeProjectId:project, refreshUrbanDrawState:async () => {}});
  const root = createRoot(document.getElementById("root"));
  const mount = key => root.render(React.createElement(NanoBananaStudio, {tab:"image",key,
    inspectorTarget:document.getElementById("inspector")}));
  mount(1);
  (await until(() => button("截取为参考图"), "capture button")).click();
  const thumb = await until(() => document.querySelector('img[alt="site.png"]'), "GIS thumbnail");
  thumb.click();
  const img = await until(() => {
    const el = dialog()?.querySelector("img");
    return el?.naturalWidth ? el : null;
  }, "loaded preview");
  await pause();
  check(img.naturalWidth === 2048 && img.naturalHeight === 1152, "wrong image bytes");
  check(dialog().textContent.includes("2048") && dialog().textContent.includes("1152"), "missing dimensions");
  check(img.getBoundingClientRect().width < innerWidth, "preview does not initially fit");
  const actualSize = dialog().querySelector('[title="原始大小 (100%)"]');
  check(actualSize, "no true 100% control");
  actualSize.click();
  await pause();
  check(Math.abs(img.getBoundingClientRect().width - 2048) < 1, "100% is a scaled thumbnail");
  dialog().querySelector('[title="下载原图"]').click();
  await until(() => window.downloadComplete, "original download");
  check(location.pathname === "/" && dialog(), "download navigated the app");
  dialog().dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
  await until(() => !dialog(), "Escape");
  thumb.click();
  (await until(() => dialog()?.querySelector('[title="关闭 (Esc)"]'), "close button")).click();
  await until(() => !dialog(), "dismiss button");
  thumb.click();
  (await until(dialog, "backdrop")).click();
  await until(() => !dialog(), "dismiss backdrop");
  check(captures[0].project_id === project && captures[0].width === 2048, "stale or low-resolution capture");
  check(jobs.length === 0, "reload submitted a generation");
  (await until(() => button("仅回填提示词"), "safe interrupted action")).click();
  await until(() => prompt().value === "manual only", "manual draft");
  check(jobs.length === 0, "draft triggered a charge");
  const submit = () => prompt().dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",ctrlKey:true,bubbles:true}));
  submit();
  submit();
  await until(() => polls > 0, "job polling");
  check(jobs.length === 1 && /^[a-f0-9]{32}$/.test(jobs[0].request_id), "submission not idempotent");
  check(jobs[0].reference_paths[0] === "site.png", "missing GIS reference");
  session.turns.push({...interrupted, id:"old3",status:"pending",job_id:"job1"});
  const before = polls;
  mount(2);
  await until(() => polls > before, "reattach pending job after renderer reload");
  check(jobs.length === 1, "renderer remount repeated submission");
  let state;
  function Harness() { state = useVisualStudio(); return null; }
  root.render(React.createElement(Harness));
  await until(() => state?.depthPreviewPath === "ok.png", "valid preview");
  state.setAigcPrompt("GIS scene");
  await until(() => state.aigcPrompt === "GIS scene", "set prompt");
  for (fixture of ["fail","other","view"]) {
    await state.handleDispatchControlNetRender();
    await pause();
    check(!renders.length && !state.depthPreviewPath, "stale preview accepted: " + fixture);
  }
  fixture = "ok";
  state.handleSelectCustomBbox([1,2,3,4]);
  await until(() => state.baseScopeMode === "bbox" && state.depthPreviewPath === "ok.png", "bbox selected");
  fixture = "bbox";
  await state.handleDispatchControlNetRender();
  await pause();
  check(!renders.length, "mismatched bbox sent to generation");
  fixture = "fresh";
  await state.handleDispatchControlNetRender();
  check(renders.length === 1 && renders[0].base_image_path === "fresh.png" &&
    renders[0].project_id === project && renders[0].base_scope === "bbox", "fresh path not used");
  window.__smokeResult = "STUDIO_PASS";
}

async function main() {
  const {build} = await import(pathToFileURL(path.join(frontend,"node_modules/vite/dist/node/index.js")));
  const {default:tailwind} = await import(pathToFileURL(path.join(frontend,"node_modules/@tailwindcss/vite/dist/index.mjs")));
  const png = nativeImage.createFromBitmap(Buffer.alloc(2048 * 1152 * 4, 220), {width:2048,height:1152}).toPNG();
  const listen = async fn => {
    const server = http.createServer(fn);
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    return "http://127.0.0.1:" + server.address().port;
  };
  const media = await listen((req,res) => {
    res.writeHead(200, {"Content-Type":"image/png", "Access-Control-Allow-Origin":"*"});
    res.end(png);
  });
  const input = path.join(frontend,"studio-smoke.tsx").replaceAll("\\","/");
  const code = [
    'import React from "react"; import {createRoot} from "react-dom/client";',
    'import {NanoBananaStudio} from "./src/features/nanoBanana/NanoBananaStudio";',
    'import {useVisualStudio} from "./src/features/studio/useVisualStudio";',
    'import {useStudioStore} from "./src/store/useStudioStore"; import "./src/index.css";',
    'const originalFetch=window.fetch.bind(window); const mediaOrigin=' + JSON.stringify(media) + ';',
    '(' + runUI.toString() + ')().catch(e=>{window.__smokeResult="STUDIO_FAIL: "+e.stack});',
  ].join("\n");
  const {output} = await build({
    root:frontend, configFile:false, envFile:false, publicDir:false, logLevel:"error",
    plugins:[tailwind(), {name:"studio-fixture",resolveId:id=>id===input?input:null,load:id=>id===input?code:null}],
    build:{write:false, minify:false, rollupOptions:{input,output:{inlineDynamicImports:true}}},
  });
  const site = await listen((req,res) => {
    if (req.url === "/") {res.setHeader("Content-Type", "text/html; charset=utf-8"); return res.end('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/app.css"><div id="root"></div><div id="inspector"></div><script type="module" src="/app.js"></script>');}
    if (req.url === "/app.css") {res.setHeader("Content-Type","text/css"); return res.end(output.find(x=>x.fileName.endsWith(".css")).source);}
    if (req.url === "/app.js") {res.setHeader("Content-Type","text/javascript"); return res.end(output.find(x=>x.type==="chunk").code);}
    res.writeHead(404); res.end();
  });
  const ses = session.fromPartition("studio-test");
  ses.webRequest.onBeforeRequest((req,cb) => cb({cancel:!([site,media].includes(new URL(req.url).origin) || /^(blob|data):/.test(req.url))}));
  const win = new BrowserWindow({show:false,width:1050,height:780,webPreferences:{session:ses,backgroundThrottling:false}});
  const view = win.webContents;
  view.on("will-navigate", () => { throw Error("unexpected navigation"); });
  ses.on("will-download", (event,item) => {
    assert.equal(item.getFilename(),"site.png");
    const file = path.join(scratch,"site.png");
    item.setSavePath(file);
    item.once("done", async (_,state) => {
      assert.equal(state,"completed");
      assert.ok(fs.readFileSync(file).equals(png), "downloaded file is not the original");
      await view.executeJavaScript("window.downloadComplete=true");
    });
  });
  view.on("console-message", ({level,message}) => console.log("renderer",level,message));
  await win.loadURL(site + "/");
  for (let i=0;i<120;i++) {
    const state = await view.executeJavaScript("window.__smokeResult || ''");
    if (state) {
      assert.equal(state,"STUDIO_PASS");
      console.log("PASS: original bytes, sizing, dismissal, single submission, reload, fresh GIS only");
      return app.exit(0);
    }
    if (i === 15) console.log(await view.executeJavaScript("document.body.innerText.slice(0,200)"));
    await new Promise(resolve => setTimeout(resolve,100));
  }
  throw Error("No UI smoke result");
}
process.on("uncaughtException", e => { console.error(e); app.exit(1); });
setTimeout(() => {console.error("Smoke test timed out");app.exit(1);}, 30000);
app.whenReady().then(main).catch(e => {console.error(e); app.exit(1);});
