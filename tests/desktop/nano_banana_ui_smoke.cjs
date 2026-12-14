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
function layerConfig(project_id, revision=7, hidden=[]) {
  const ids = ["boundary","plots","buildings","syntax","landuse","roads","rails","water","gvi","poi","traffic"];
  return {project_id,revision,
    layers:ids.map((id,order)=>({id,order,visible:!hidden.includes(id),color:null,opacity:1})),
    sources:Object.fromEntries(ids.map(id=>[id,{source_key:id,status:"loaded",record_count:1}]))};
}
function replyScene(body, n) {
  const supported = {boundary:true,buildings:true,roads:true,water:body.control_mode!=="canny"};
  const available = {...supported,water:true};
  const effective = {...body.scene?.overrides,water:!!(supported.water && body.scene?.overrides.water)};
  return {...body.scene,supported,available,effective,source:{boundary:"boundary",buildings:"buildings",roads:"roads",water:"water"},
    data_revision:3,geometry_sha256:"b".repeat(64),
    sha256:"a".repeat(64),token:effective.buildings?"mock-"+n:null};
}
  const project = "offline-project";
  const reference = mediaOrigin + "/site.png?version=1";
  const completed = {id: "old1", kind: "image", model: "mock", mode: "generate", prompt: "existing",
    image_url: reference, image_path:"site.png", width: 2048, height: 1152, image_size: "2K"};
  const interrupted = {id: "old2", kind: "image", model: "mock", mode: "generate",
    prompt: "manual only", status: "interrupted"};
  const session = {id: "session1", title: "Offline", turns: [completed, interrupted]};
  const model = {id:"gemini-nano-banana-3", short_label:"mock", resolutions:["1K","2K"],
    capabilities:["generate"], thinking_levels:[], pricing:{}, max_refs:14};
  let fixture = "ok", polls = 0;
  const renders = [], jobs = [], captures = [], handoffs = [];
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
    if (pathname.endsWith("/send-to-stage10")) {
      handoffs.push(body);
      return response({status:"ok"});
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
    if (pathname.endsWith("/stage15/config")) return response({scene_spec_version:1});
    if (pathname.endsWith("/project-layers")) return response(layerConfig(project));
    if (pathname.endsWith("/depth-preview")) {
      if (fixture === "fail") return Response.json({detail:"mock failure"}, {status:500});
      return response({...body, scene:replyScene(body,1),file_path:fixture + ".png", preview_url:"/mock.png", bldg_count:10,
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
  const mount = (key, tab="image") => root.render(React.createElement(NanoBananaStudio, {tab,key,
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
  useStudioStore.setState({lockedTargetPlot:null, fusedPlots:[{plot_id:"fallback",name:"Other"}]});
  await pause();
  button("送至卷帘").click();
  await pause();
  check(!handoffs.length && document.body.textContent.includes("锁定"), "unlocked handoff");
  useStudioStore.setState({lockedTargetPlot:{plot_id:"P1",name:"North"}});
  await pause();
  button("送至卷帘").click();
  await until(() => handoffs.length,"locked handoff");
  check(handoffs[0].project_id === project && handoffs[0].plot_id === "P1" &&
    handoffs[0].plot_name === "North" && handoffs[0].slot === "after", "wrong target plot");
  useStudioStore.setState({lockedTargetPlot:null, fusedPlots:[]});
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

  // Validate the real composer with a local, fail-closed transport, including late replies.
  session.turns.pop();
  const baseFetch = window.fetch, attempts = [], failures = [];
  const other = {id:"canvas2",title:"Other",turns:[]};
  let releaseCapture, releaseUpload, created = false;
  window.fetch = async (url, init = {}) => {
    const path = new URL(url, location.href).pathname;
    if (path.endsWith("/catalog")) return response({configured:true,
      image_models:[{...model,capabilities:["generate","segment"]}],
      site_views:[{id:"birdseye_sw",label:"SW"},{id:"birdseye_se",label:"SE"}],
      video_model:{resolutions:["360p"],aspect_ratios:["16:9","9:16"],pricing_usd_per_sec:{"360p":0.02}},aspect_ratios:["16:9"]});
    if (path.endsWith("/sessions")) {
      if (init.method === "POST") { created = true; return response({session:other}); }
      return response({sessions:created ? [session,other] : [session]});
    }
    if (path.endsWith("/upload")) {
      const name = init.body.get("file").name;
      if (name === "late.png") await new Promise(done => { releaseUpload = done; });
      return response({kind:"image",filename:name,url:reference+"&file="+name,path:name});
    }
    if (path.endsWith("/capture-site-base")) await new Promise(done => { releaseCapture = done; });
    if (path.endsWith("/generate-image") || path.endsWith("/generate-video")) {
      attempts.push(JSON.parse(init.body));
      return Response.json({detail:"mock, no network"},{status:422});
    }
    return baseFetch(url,init);
  };
  const selectFiles = (...names) => {
    const input = document.querySelector('input[type="file"]'), batch = new DataTransfer();
    names.forEach(n => batch.items.add(new File(["mock"], n, {type:"image/png"})));
    input.files = batch.files;
    input.dispatchEvent(new Event("change",{bubbles:true}));
  };
  const remove = () => document.querySelector('button[aria-label="移除附件"]');
  mount(3);
  await until(() => button("主体抠图") && !button("主体抠图").disabled, "segment inspector");
  button("仅回填提示词").click();
  button("主体抠图").click();
  await pause();
  submit();
  await pause();
  if (attempts.length || !document.body.textContent.includes("主体抠图需")) failures.push("empty cutout");
  button("标准生图").click();
  await pause();
  for (const [idx,value] of [[0,"birdseye_se"],[1,"canny"]]) {
    releaseCapture = null;
    button("截取为参考图").click();
    await until(() => releaseCapture,"capture in flight");
    const select = document.querySelectorAll("#inspector select")[idx];
    select.value = value;
    select.dispatchEvent(new Event("change",{bubbles:true}));
    await pause();
    releaseCapture();
    await until(() => button("截取为参考图"),"capture returned");
    if (remove()) { failures.push("stale GIS "+idx); remove().click(); await pause(); }
  }
  selectFiles("draft.png");
  await until(remove,"draft image");
  button("新建").click();
  await until(() => button("Other"),"new canvas");
  if (prompt().value || remove()) failures.push("new canvas leak");
  selectFiles("other.png");
  await until(() => document.querySelector('img[alt="other.png"]'),"second draft");
  selectFiles("late.png");
  await until(() => releaseUpload,"upload in flight");
  button("Offline").click();
  await pause();
  releaseUpload();
  await until(() => button("上传参考图") && !button("上传参考图").disabled, "upload returned");
  if (prompt().value || remove()) failures.push("canvas switch leak");
  for (let n=0; n<4 && remove(); n++) { remove().click(); await pause(); }
  button("仅回填提示词").click();
  mount(3,"video");
  await until(() => button("多图参考"),"video modes");
  button("多图参考").click();
  await pause();
  const count = attempts.length;
  submit();
  await pause();
  if (attempts.length !== count || !document.body.textContent.includes("多图参考需")) failures.push("empty video refs");
  button("首尾帧过渡").click();
  await pause();
  selectFiles("first.png","last.png");
  await until(() => document.querySelector('img[alt="首帧"]'),"frame slots");
  await until(() => !button("上传图/MP4").disabled,"both frame uploads");
  submit();
  await pause();
  const sent = attempts.at(-1);
  if (sent?.mode !== "first_last_frame" || sent.reference_paths.join(",") !== "first.png,last.png")
    failures.push("batch frame order");
  window.fetch = baseFetch;
  check(!failures.length, "composer regressions: "+failures.join(", "));

  // Stage 15 requires an explicit parcel; zero is a valid ID, not "no selection".
  useStudioStore.setState({lockedTargetPlot:{plot_id:0,name:"Zero"}});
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
      console.log("PASS: original bytes, sizing, dismissal, single submission, reload, fresh GIS only, draft isolation, source guards, paired frames, explicit handoff");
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
