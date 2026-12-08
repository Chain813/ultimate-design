import assert from "node:assert/strict";
import test from "node:test";
import { applyGuidelineManuscript, GUIDELINE_CHAPTERS } from "./guidelineDocument.ts";

test("whole-guide output keeps each numbered chapter in its own editor", () => {
  const manuscript = "## 第1章 总则\n\n第1章正文\n\n## 第二章 片区导则\n\n第二章正文\n\n### 条文说明\n\n补充内容";
  const chapters = applyGuidelineManuscript(GUIDELINE_CHAPTERS, manuscript);
  assert.equal(chapters[0].content, "第1章正文");
  assert.equal(chapters[1].content, "第二章正文\n\n### 条文说明\n\n补充内容");
  assert.deepEqual(chapters[2], GUIDELINE_CHAPTERS[2]);
});

test("editing a whole-book stream never puts unstructured output into a chapter", () => {
  assert.deepEqual(applyGuidelineManuscript(GUIDELINE_CHAPTERS, "尚在生成目录"), GUIDELINE_CHAPTERS);
  assert.deepEqual(applyGuidelineManuscript(GUIDELINE_CHAPTERS, "## 第3章"), GUIDELINE_CHAPTERS);
});
