import assert from "node:assert/strict";
import test from "node:test";
import {
  ARTIFACT_CSP,
  ARTIFACT_IFRAME_SANDBOX,
  buildSandboxedHtmlDoc,
  validateArtifactPostMessage,
} from "../src/components/shell/artifactSecurity.ts";

test("ArtifactViewer sandbox strictly forbids allow-same-origin and escape flags", () => {
  assert.equal(ARTIFACT_IFRAME_SANDBOX, "allow-scripts allow-forms");
  assert.equal(ARTIFACT_IFRAME_SANDBOX.includes("allow-same-origin"), false);
  assert.equal(ARTIFACT_IFRAME_SANDBOX.includes("allow-popups-to-escape-sandbox"), false);
  assert.ok(ARTIFACT_CSP.includes("default-src 'none'"));
});

test("buildSandboxedHtmlDoc injects strict CSP meta into full and fragment HTML", () => {
  const fragment = buildSandboxedHtmlDoc("<div>Hello</div>");
  assert.ok(fragment.includes('http-equiv="Content-Security-Policy"'));
  assert.ok(fragment.includes("default-src 'none'"));
  assert.ok(fragment.includes("<div>Hello</div>"));

  const fullDoc = buildSandboxedHtmlDoc("<!doctype html><html><head><title>T</title></head><body>OK</body></html>");
  assert.ok(fullDoc.includes('http-equiv="Content-Security-Policy"'));
  assert.ok(fullDoc.includes("<title>T</title>"));
});

test("validateArtifactPostMessage rejects mismatched source and unknown or malformed payloads", () => {
  // Wrong source is always rejected
  assert.equal(validateArtifactPostMessage(false, { type: "ud:artifact:ready" }), null);

  // Unknown types / arbitrary commands are rejected
  assert.equal(validateArtifactPostMessage(true, { type: "eval", code: "alert(1)" }), null);
  assert.equal(validateArtifactPostMessage(true, null), null);
  assert.equal(validateArtifactPostMessage(true, "raw-string"), null);

  // Out-of-range height rejected
  assert.equal(validateArtifactPostMessage(true, { type: "ud:artifact:height", height: -10 }), null);
  assert.equal(validateArtifactPostMessage(true, { type: "ud:artifact:height", height: 999999 }), null);

  // Valid whitelisted payloads pass
  assert.deepEqual(validateArtifactPostMessage(true, { type: "ud:artifact:ready" }), { type: "ud:artifact:ready" });
  assert.deepEqual(validateArtifactPostMessage(true, { type: "ud:artifact:height", height: 420.6 }), {
    type: "ud:artifact:height",
    height: 421,
  });
  assert.deepEqual(validateArtifactPostMessage(true, { type: "ud:artifact:copy", text: "copied" }), {
    type: "ud:artifact:copy",
    text: "copied",
  });
});
