import assert from "node:assert/strict";
import test from "node:test";
import {
  countOccurrences,
  detectArtifactKind,
  replaceAllOccurrences,
  replaceNextOccurrence,
  resolveDownloadFilename,
  wrapSvgForSandbox,
} from "../src/components/shell/artifactEditorUtils.ts";

test("detectArtifactKind classifies html, svg, markdown, image, and pdf accurately", () => {
  assert.deepEqual(detectArtifactKind("text/html", "report.html"), {
    isHtml: true,
    isSvg: false,
    isMarkdown: false,
    isImage: false,
    isPdf: false,
    isEditable: true,
  });
  assert.deepEqual(detectArtifactKind("image/svg+xml", "diagram.svg"), {
    isHtml: false,
    isSvg: true,
    isMarkdown: false,
    isImage: false,
    isPdf: false,
    isEditable: true,
  });
  assert.deepEqual(detectArtifactKind("text/markdown", "notes.md"), {
    isHtml: false,
    isSvg: false,
    isMarkdown: true,
    isImage: false,
    isPdf: false,
    isEditable: true,
  });
  assert.equal(detectArtifactKind("image/png", "photo.png").isEditable, false);
  assert.equal(detectArtifactKind("application/pdf", "brief.pdf").isEditable, false);
});

test("find and replace helpers handle exact counts, wrap-around replace-next, and replace-all", () => {
  assert.equal(countOccurrences("a-b-a-b-a", "a"), 3);
  assert.equal(countOccurrences("aaa", "aa"), 1);
  assert.equal(countOccurrences("hello", ""), 0);

  const first = replaceNextOccurrence("FAR=2.5, FAR=2.8, FAR=3.0", "FAR", "容积率", 0);
  assert.equal(first.replaced, true);
  assert.equal(first.nextText, "容积率=2.5, FAR=2.8, FAR=3.0");

  const wrap = replaceNextOccurrence("foo bar baz", "foo", "qux", 8);
  assert.equal(wrap.replaced, true);
  assert.equal(wrap.nextText, "qux bar baz");

  const none = replaceNextOccurrence("foo bar", "missing", "x", 0);
  assert.equal(none.replaced, false);
  assert.equal(none.nextText, "foo bar");

  const all = replaceAllOccurrences("plot_1 plot_2 plot_1", "plot_1", "地块A");
  assert.equal(all.count, 2);
  assert.equal(all.nextText, "地块A plot_2 地块A");
});

test("wrapSvgForSandbox and resolveDownloadFilename return safe outputs", () => {
  const wrapped = wrapSvgForSandbox("<svg><circle r='10'/></svg>");
  assert.ok(wrapped.includes("<svg>"));
  assert.ok(wrapped.includes("#f5f5f7"));

  assert.equal(resolveDownloadFilename("概念方案/评审版", "text/html"), "概念方案_评审版.html");
  assert.equal(resolveDownloadFilename("layout.svg", "image/svg+xml"), "layout.svg");
  assert.equal(resolveDownloadFilename("report", "text/markdown"), "report.md");
});
