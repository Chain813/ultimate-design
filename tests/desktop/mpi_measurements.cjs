// node tests/desktop/mpi_measurements.cjs
// Render the real panel and its unit conversions; no browser, backend or project data.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const frontend = path.resolve(__dirname, "../../desktop/frontend");
const dep = id => require(path.join(frontend, "node_modules", id));
const ts = dep("typescript");
const React = dep("react");
const { renderToStaticMarkup } = dep("react-dom/server");

function load(file, extras = {}) {
  const src = fs.readFileSync(path.join(frontend, "src", file), "utf8");
  const {outputText} = ts.transpileModule(src, {fileName: file, compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX
  }});
  const imports = {"react/jsx-runtime": dep("react/jsx-runtime"), ...extras};
  const out = {};
  new Function("require", "exports", outputText)(id => {
    assert.ok(Object.hasOwn(imports, id), "Unexpected dependency " + id);
    return imports[id];
  }, out);
  return out;
}

const Section = ({ children }) => React.createElement("section", null, children);
const { MpiTargetingPanel } = load("features/diagnosis/MpiTargetingPanel.tsx", {
  "lucide-react": {ArrowRight: "i", RotateCcw: "i", Target: "i"},
  "../../components/ui/ActionableBlockerCard": {ActionableBlockerCard: () => null},
  "../../components/ui/AppleButton": {AppleButton: Section},
  "../../components/ui/InspectorSection": {InspectorSection: Section},
  "../../utils/metrics": load("utils/metrics.ts")
});

const measured = {far: 1.25, bcr: .32, gvi_mean: 18, mpi_score: 0};
const zero = {far: 0, bcr: 0, gvi_mean: 0, mpi_score: 0};
const missing = {far: null, bcr: null, gvi_mean: null, mpi_score: null};

function view(row, previous = {}) {
  const activePlot = {plot_id: 0, name: "A", ...row};
  let overrides = previous;
  const model = {
    activePlot, activeOverride: overrides[0] ?? {}, rankedPlots: [activePlot], fusedPlots: [activePlot],
    ahpWeights: {far_gap: .25, urgency: .22, poi_vitality: .18, green_svf: .15, syntax_access: .2},
    setPlotOverrides: update => { overrides = update(overrides); }
  };
  const tree = MpiTargetingPanel({ model });
  const html = renderToStaticMarkup(tree);
  const list = html.match(/<li\b[^>]*>(.*?)<\/li>/s)[1].replace(/<[^>]+>/g, "");
  const inputs = html.match(/<input type="number"[^>]*>/g) ?? [];
  const values = inputs.map(tag => tag.match(/\bvalue="([^"]*)"/)?.[1]);
  const controls = [];
  function visit(el) {
    if (Array.isArray(el)) return el.forEach(visit);
    if (!el?.props) return;
    if (el.type === "input" && el.props.type === "number") controls.push(el.props);
    visit(el.props.children);
  }
  visit(tree);
  return { html, values, inputs, list, change(index, value) {
    controls[index].onChange({ target: {value} });
    return JSON.parse(JSON.stringify(overrides));
  }};
}

test("normal values retain ratio units and original list percentages", () => {
  const ui = view(measured);
  assert.deepEqual(ui.values, ["1.25", "0.32", "0.18"]);
  assert.match(ui.list, /FAR 1\.25 · 密度 32%/);
  assert.match(ui.html, /初始权重为预设/);
  assert.match(ui.html, /文本推估不参与排名/);
  assert.deepEqual(view({...measured, bcr: 32}).values, ui.values);
});

test("observed zero stays zero in each field, list and score", () => {
  const ui = view(zero);
  assert.deepEqual(ui.values, ["0.00", "0.00", "0.00"]);
  assert.match(ui.list, /FAR 0\.00 · 密度 0%0\.0MPI/);
});

test("missing fields are empty, never 1.80, 0% or NaN", () => {
  for (const value of [null, undefined, "", "  ", false, NaN, Infinity]) {
    const ui = view({...missing, far: value, bcr: value, gvi_mean: value});
    assert.deepEqual(ui.values, ["", "", ""]);
    assert.ok(ui.inputs.every(t => t.includes('placeholder="未测"')));
    assert.match(ui.list, /FAR 未测 · 密度 未测暂无MPI/);
  }
  assert.match(view({...zero, far: null}).list, /FAR 未测 · 密度 0%/);
});

test("clearing an assumption restores measurements without submitting a synthetic zero", () => {
  const original = {0: {far: 2, bcr: .25, gvi: .5}, 8: {far: 3}};
  const ui = view(measured, original);
  assert.deepEqual(ui.values, ["2", "0.25", "0.5"]);
  assert.match(ui.list, /FAR 1\.25 · 密度 32%/);
  assert.deepEqual(ui.change(0, ""), {0: {bcr: .25, gvi: .5}, 8: {far: 3}});
  assert.deepEqual(ui.change(1, ""), {0: {gvi: .5}, 8: {far: 3}});
  const reset = ui.change(2, "");
  assert.deepEqual(reset, {8: {far: 3}});
  assert.deepEqual(view(measured, reset).values, view(measured).values);
  assert.equal(original[0].far, 2);
  for (const [index, key] of ["far", "bcr", "gvi"].entries()) {
    const override = view(measured).change(index, "0");
    assert.deepEqual(override, {0: {[key]: 0}});
    assert.equal(view(measured, override).values[index], "0");
  }
});
