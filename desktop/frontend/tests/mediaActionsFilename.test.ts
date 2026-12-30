import assert from "node:assert/strict";
import test from "node:test";
import { resolveDownloadFilename } from "../src/features/nanoBanana/mediaFilename.ts";

test("prefers RFC 5987 filename* over quoted filename and fallback", () => {
  const name = resolveDownloadFilename(
    `attachment; filename="legacy.zip"; filename*=UTF-8''%E5%9B%BE%E5%B1%82_%E5%AF%BC%E5%87%BA.zip`,
    "turn_1_layers.zip",
    "http://127.0.0.1:8000/api/v1/nano-banana/sessions/s1/turns/turn_1/layers.zip",
  );
  assert.equal(name, "图层_导出.zip");
});

test("uses quoted and unquoted Content-Disposition filename when filename* is absent", () => {
  assert.equal(
    resolveDownloadFilename(
      `attachment; filename="scene_layers.zip"`,
      "turn_1_layers.zip",
      "http://127.0.0.1:8000/api/v1/nano-banana/sessions/s1/turns/turn_1/layers.zip",
    ),
    "scene_layers.zip",
  );
  assert.equal(
    resolveDownloadFilename(
      `attachment; filename=plain_export.png`,
      undefined,
      "http://127.0.0.1:8000/output/ignored.png",
    ),
    "plain_export.png",
  );
});

test("explicit fallback overrides generic URL basename like layers.zip", () => {
  const name = resolveDownloadFilename(
    null,
    "turn_abc123_layers.zip",
    "http://127.0.0.1:8000/api/v1/nano-banana/sessions/s1/turns/turn_abc123/layers.zip",
  );
  assert.equal(name, "turn_abc123_layers.zip");
});

test("falls back to URL basename when header and fallback are omitted", () => {
  const name = resolveDownloadFilename(
    null,
    undefined,
    "http://127.0.0.1:8000/output/nano_banana/nb_render_01.png?v=1",
  );
  assert.equal(name, "nb_render_01.png");
});

test("sanitizes path traversal, illegal characters, and control characters while preserving extension", () => {
  assert.equal(
    resolveDownloadFilename(
      `attachment; filename="../../secret/evil:name*?.zip"`,
      undefined,
      "http://127.0.0.1:8000/layers.zip",
    ),
    "evil_name__.zip",
  );
  assert.equal(
    resolveDownloadFilename(
      `attachment; filename="..\\bad\u0000name\r\n..v2.png"`,
      undefined,
      "http://127.0.0.1:8000/a.png",
    ),
    "badname.v2.png",
  );
  assert.equal(
    resolveDownloadFilename(
      `attachment; filename=".."`,
      "safe_layers.zip",
      "http://127.0.0.1:8000/layers.zip",
    ),
    "safe_layers.zip",
  );
});
