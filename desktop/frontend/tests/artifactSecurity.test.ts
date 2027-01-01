import assert from "node:assert/strict";
import test from "node:test";
import {
  ARTIFACT_CSP,
  ARTIFACT_IFRAME_SANDBOX,
  buildSandboxedHtmlDoc,
  sanitizeArtifactUrl,
  validateArtifactPostMessage,
} from "../src/components/shell/artifactSecurity.ts";

test("ArtifactViewer sandbox strictly forbids allow-same-origin and escape flags", () => {
  assert.equal(ARTIFACT_IFRAME_SANDBOX, "allow-scripts allow-forms");
  assert.equal(ARTIFACT_IFRAME_SANDBOX.includes("allow-same-origin"), false);
  assert.equal(ARTIFACT_IFRAME_SANDBOX.includes("allow-popups-to-escape-sandbox"), false);
  assert.ok(ARTIFACT_CSP.includes("default-src 'none'"));
  assert.ok(ARTIFACT_CSP.includes("base-uri 'none'"));
});

test("buildSandboxedHtmlDoc injects strict CSP meta and strips rogue CSP/base tags", () => {
  const fragment = buildSandboxedHtmlDoc("<div>Hello</div>");
  assert.ok(fragment.includes('http-equiv="Content-Security-Policy"'));
  assert.ok(fragment.includes("default-src 'none'"));
  assert.ok(fragment.includes("<div>Hello</div>"));

  const fullDoc = buildSandboxedHtmlDoc(
    '<!doctype html><html><head><base href="https://evil.example/"><meta http-equiv="Content-Security-Policy" content="default-src *"><title>T</title></head><body>OK</body></html>',
  );
  assert.ok(fullDoc.includes('http-equiv="Content-Security-Policy"'));
  assert.ok(!fullDoc.includes("evil.example"));
  assert.ok(!fullDoc.includes("default-src *"));
  assert.ok(fullDoc.includes("<title>T</title>"));
});

test("sanitizeArtifactUrl blocks unsafe schemes and permits only safe protocols", () => {
  assert.equal(sanitizeArtifactUrl("javascript:alert(1)", "link"), null);
  assert.equal(sanitizeArtifactUrl("data:text/html,<script>alert(1)</script>", "link"), null);
  assert.equal(sanitizeArtifactUrl("//evil.example/a.pdf", "pdf"), null);
  assert.equal(sanitizeArtifactUrl("data:image/svg+xml;base64,PHN2Zz4=", "image"), null);
  assert.equal(sanitizeArtifactUrl("https://example.com/report.pdf", "pdf"), "https://example.com/report.pdf");
  assert.equal(sanitizeArtifactUrl("/api/v1/artifacts/1.png", "image"), "/api/v1/artifacts/1.png");
  assert.equal(sanitizeArtifactUrl("blob:https://app.local/123", "pdf"), "blob:https://app.local/123");
  assert.equal(sanitizeArtifactUrl("data:image/png;base64,AAAA", "image"), "data:image/png;base64,AAAA");
  assert.equal(sanitizeArtifactUrl("https://example.com/doc", "link"), "https://example.com/doc");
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
