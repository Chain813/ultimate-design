import assert from "node:assert/strict";
import test from "node:test";

test("buildApiUrl auto-attaches token to local /output/ URLs and never leaks token to external hosts", async (t) => {
  const originalWindow = globalThis.window;
  t.after(() => {
    if (originalWindow !== undefined) {
      globalThis.window = originalWindow;
    } else {
      Reflect.deleteProperty(globalThis, "window");
    }
  });

  Object.defineProperty(globalThis, "window", {
    configurable: true,
    writable: true,
    value: {
      location: {
        search: "",
        hash: "",
        origin: "http://127.0.0.1:5173",
        pathname: "/",
      },
      udDesktop: {
        runtimeConfig: {
          apiBaseUrl: "http://127.0.0.1:8765",
          sessionToken: "tok_sec_123+abc",
        },
      },
    },
  });

  const { buildApiUrl } = await import(
    `../src/services/apiClient.ts?case=loopback_${Date.now()}`
  );
  const encTok = encodeURIComponent("tok_sec_123+abc");

  // 1. Relative /output/* paths automatically receive ?token=
  assert.equal(
    buildApiUrl("/output/aigc/render.png"),
    `http://127.0.0.1:8765/output/aigc/render.png?token=${encTok}`
  );
  assert.equal(
    buildApiUrl("output/deliverables/plan.docx"),
    `http://127.0.0.1:8765/output/deliverables/plan.docx?token=${encTok}`
  );
  assert.equal(
    buildApiUrl("/output/aigc/render.png?v=42"),
    `http://127.0.0.1:8765/output/aigc/render.png?v=42&token=${encTok}`
  );
  assert.equal(
    buildApiUrl("/output/aigc/render.png?mytoken=1"),
    `http://127.0.0.1:8765/output/aigc/render.png?mytoken=1&token=${encTok}`
  );
  assert.equal(
    buildApiUrl("/output/aigc/render.png#section1"),
    `http://127.0.0.1:8765/output/aigc/render.png?token=${encTok}#section1`
  );

  // 2. Avoid duplicating token= if already present
  assert.equal(
    buildApiUrl("/output/aigc/render.png?token=existing_tok"),
    "http://127.0.0.1:8765/output/aigc/render.png?token=existing_tok"
  );
  assert.equal(
    buildApiUrl("/output/aigc/render.png?v=1&token=existing_tok"),
    "http://127.0.0.1:8765/output/aigc/render.png?v=1&token=existing_tok"
  );

  // 3. Only the configured sidecar origin gets the query credential.
  assert.equal(
    buildApiUrl("http://127.0.0.1:8765/output/aigc/x.png"),
    `http://127.0.0.1:8765/output/aigc/x.png?token=${encTok}`
  );
  for (const url of [
    "http://localhost:8765/output/aigc/x.png",
    "http://[::1]:8765/output/aigc/x.png",
    "http://127.0.0.1:8766/output/aigc/x.png",
    "https://127.0.0.1:8765/output/aigc/x.png",
    "http://other@127.0.0.1:8765/output/aigc/x.png",
  ]) {
    assert.equal(buildApiUrl(url, true), url);
  }

  // 4. External HTTPS/HTTP/protocol-relative URLs NEVER receive token= (even with includeQueryToken=true)
  assert.equal(
    buildApiUrl("https://draw.jiyan.ink/output/img.png"),
    "https://draw.jiyan.ink/output/img.png"
  );
  assert.equal(
    buildApiUrl("https://draw.jiyan.ink/output/img.png", true),
    "https://draw.jiyan.ink/output/img.png"
  );
  assert.equal(
    buildApiUrl("https://draw.jiyan.ink/api/v1/orders", true),
    "https://draw.jiyan.ink/api/v1/orders"
  );
  assert.equal(
    buildApiUrl("http://127.0.0.1.evil.com/output/img.png", true),
    "http://127.0.0.1.evil.com/output/img.png"
  );
  assert.equal(
    buildApiUrl("//evil.example.com/output/img.png", true),
    "//evil.example.com/output/img.png"
  );

  // 5. Non-/output local API paths only attach token when includeQueryToken=true
  assert.equal(
    buildApiUrl("/api/v1/system/health"),
    "http://127.0.0.1:8765/api/v1/system/health"
  );
  assert.equal(
    buildApiUrl("/api/v1/copilot/chat/stream", true),
    `http://127.0.0.1:8765/api/v1/copilot/chat/stream?token=${encTok}`
  );
});

test("buildApiUrl works in relative dev mode (empty apiBaseUrl) with location query token", async (t) => {
  const originalWindow = globalThis.window;
  t.after(() => {
    if (originalWindow !== undefined) {
      globalThis.window = originalWindow;
    } else {
      Reflect.deleteProperty(globalThis, "window");
    }
  });

  Object.defineProperty(globalThis, "window", {
    configurable: true,
    writable: true,
    value: {
      location: {
        search: "?token=dev_tok_999",
        hash: "",
        origin: "http://localhost:5173",
        pathname: "/",
      },
    },
  });

  const { buildApiUrl } = await import(
    `../src/services/apiClient.ts?case=dev_${Date.now()}`
  );

  assert.equal(
    buildApiUrl("/output/aigc/preview.jpg"),
    "/output/aigc/preview.jpg?token=dev_tok_999"
  );
  assert.equal(
    buildApiUrl("https://draw.jiyan.ink/output/preview.jpg", true),
    "https://draw.jiyan.ink/output/preview.jpg"
  );
});
