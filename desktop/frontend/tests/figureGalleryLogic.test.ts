import assert from "node:assert/strict";
import test from "node:test";
import {
  areAllFiguresSelected,
  canExportSelectedFigures,
  figureCategoryLabel,
  figureFolderStorageKey,
  formatBytesCompact,
  formatFigureMetricsPreview,
  pruneSelectionToExisting,
  selectAllFigures,
  toggleFigureSelection,
  type FigureRecord,
} from "../src/features/harness/figureGalleryLogic.ts";

const SAMPLE_ITEMS: FigureRecord[] = [
  {
    figure_id: "fig_aaaaaaaaaaaa",
    project_id: "demo",
    seq_no: 1,
    source_tool: "check_sunlight_and_fire",
    category: "spatial",
    title: "日照与消防校核",
    subtitle: "状态：blocked",
    width_px: 1800,
    height_px: 1125,
    png_bytes: 245760,
    svg_bytes: 32768,
    has_svg: true,
    crs: "EPSG:32651",
    metrics: { min_sunshine_hours: 0, violation_count: 3, far: null },
    created_at: "2026-12-21T00:00:00Z",
    png_url: "/api/v1/harness-figures/fig_aaaaaaaaaaaa/image?project_id=demo&fmt=png",
    svg_url: "/api/v1/harness-figures/fig_aaaaaaaaaaaa/image?project_id=demo&fmt=svg",
  },
  {
    figure_id: "fig_bbbbbbbbbbbb",
    project_id: "demo",
    seq_no: 2,
    source_tool: "map_canvas_snapshot",
    category: "canvas_snapshot",
    title: "三维地图快照",
    subtitle: "1584x940",
    width_px: 1584,
    height_px: 940,
    png_bytes: 1572864,
    svg_bytes: 0,
    has_svg: false,
    crs: "MapLibre-3D",
    metrics: { zoom: 15.2, pitch: 55 },
    created_at: "2026-12-21T00:01:00Z",
    png_url: "/api/v1/harness-figures/fig_bbbbbbbbbbbb/image?project_id=demo&fmt=png",
    svg_url: null,
  },
];

test("selection helpers support single toggle, select all, deselect all, and pruning", () => {
  const all = selectAllFigures(SAMPLE_ITEMS);
  assert.deepEqual(all, ["fig_aaaaaaaaaaaa", "fig_bbbbbbbbbbbb"]);
  assert.equal(areAllFiguresSelected(SAMPLE_ITEMS, all), true);
  assert.equal(areAllFiguresSelected([], []), false);

  const toggledOff = toggleFigureSelection(all, "fig_aaaaaaaaaaaa");
  assert.deepEqual(toggledOff, ["fig_bbbbbbbbbbbb"]);
  assert.equal(areAllFiguresSelected(SAMPLE_ITEMS, toggledOff), false);

  const toggledOn = toggleFigureSelection(toggledOff, "fig_aaaaaaaaaaaa");
  assert.equal(areAllFiguresSelected(SAMPLE_ITEMS, toggledOn), true);

  assert.deepEqual(
    pruneSelectionToExisting(SAMPLE_ITEMS, ["fig_aaaaaaaaaaaa", "fig_deleted00000"]),
    ["fig_aaaaaaaaaaaa"],
  );
});

test("canExportSelectedFigures enforces non-empty selection, target folder, and at least one format", () => {
  const base = {
    selectedIds: ["fig_aaaaaaaaaaaa"],
    targetDir: "D:\\PPT_Assets",
    includePng: true,
    includeSvg: false,
    busy: false,
  };
  assert.equal(canExportSelectedFigures(base), true);
  assert.equal(canExportSelectedFigures({ ...base, selectedIds: [] }), false);
  assert.equal(canExportSelectedFigures({ ...base, targetDir: "   " }), false);
  assert.equal(canExportSelectedFigures({ ...base, includePng: false, includeSvg: false }), false);
  assert.equal(canExportSelectedFigures({ ...base, includePng: false, includeSvg: true }), true);
  assert.equal(canExportSelectedFigures({ ...base, busy: true }), false);
});

test("category labels, honest metric preview, storage key, and size formatting", () => {
  assert.equal(figureCategoryLabel("spatial"), "空间专题图");
  assert.equal(figureCategoryLabel("chart"), "定量图表");
  assert.equal(figureCategoryLabel("modeling"), "三维与 CAD");
  assert.equal(figureCategoryLabel("canvas_snapshot"), "三维画布快照");

  const preview = formatFigureMetricsPreview(SAMPLE_ITEMS[0].metrics);
  assert.match(preview, /min_sunshine_hours: 0/);
  assert.match(preview, /far: 数据不足/);
  assert.equal(figureFolderStorageKey("changchun_default"), "ud_figure_export_dir_v1:changchun_default");
  assert.equal(formatBytesCompact(245760), "240 KB");
  assert.equal(formatBytesCompact(1572864), "1.50 MB");
});
