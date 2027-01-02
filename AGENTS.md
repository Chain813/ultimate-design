# UltimateDESIGN · Engineering Constitution (`AGENTS.md`)

Concise operating rules for contributors and coding agents working in `urban-platform`.
Complements [SKILLS.md](SKILLS.md) (Parts 0–11, parsed by Stage 16 — keep its heading order intact) and [CONTRIBUTING.md](CONTRIBUTING.md) (contribution workflow and pure `X.Y.Z` SemVer hot-update policy).

---

## Rule 1 — Single Source of Truth & Anti-Drift

- Model catalogs, thinking tiers, aliases, and image thinking-level prehold maps MUST match sibling `../urban-draw/schema/catalog-snapshot.json` (when present) and stay strictly synchronized across:
  - [src/engines/llm_engine.py](src/engines/llm_engine.py) (`FALLBACK_TEXT_MODELS`, `URBANDRAW_TEXT_MODELS`, `TEXT_MODEL_ALIASES`)
  - [desktop/backend/harness_r0/provider.py](desktop/backend/harness_r0/provider.py) (`_RELAY_MODELS`, `_RELAY_MODEL_ALIASES`)
  - [desktop/backend/harness_core/gateway.py](desktop/backend/harness_core/gateway.py) (`GEMINI_AGENT_MODELS`, `GEMINI_MODEL_ALIASES`)
  - [desktop/frontend/src/utils/textModelCatalog.ts](desktop/frontend/src/utils/textModelCatalog.ts) (`FALLBACK_TEXT_MODELS`, `TEXT_MODEL_ALIASES`)
  - [desktop/frontend/src/features/nanoBanana/thinkingPricing.ts](desktop/frontend/src/features/nanoBanana/thinkingPricing.ts) (thinking-level cost & dynamic prehold fallback maps)
- NEVER hardcode stale aliases (`gemini-4-hydrogen`) or hardcoded tier counts (`"4 档可选"`) in UI labels. Keep legacy aliases strictly inside explicit alias-mapping tables.
- Automated enforcement: [tests/desktop/test_contract_drift.py](tests/desktop/test_contract_drift.py).

## Rule 2 — Strict Credential & Provider Isolation

- **Zero cross-host key fallback**: NEVER fall back to `DEEPSEEK_API_KEY` or `GEMINI_API_KEY` when targeting an UrbanDraw relay endpoint (`draw.239020.xyz` / `draw.jiyan.ink`). Relay endpoints accept ONLY an active UrbanDraw device session token or explicit `ud_live_` / `ud_dev_` key.
- **Model-family-aware routing**: `resolve_agent_provider("auto", model=...)` in [desktop/backend/harness_core/gateway.py](desktop/backend/harness_core/gateway.py) MUST respect model family:
  - `deepseek-*` models MUST NEVER be routed to `gemini_direct`.
  - `gemini-*` models MUST NEVER be sent verbatim to `api.deepseek.com` (fall back to the configured DeepSeek model in both `call_tool_chat_turn` and `llm_engine._resolve_api_model`).
  - Keep `ollama_local` strictly excluded from L5-A `AGENT_PROVIDER_MODES`.
- **Transparent diagnostics**: Frontend callers (e.g. `SettingsSheet.tsx` connection tests) MUST surface backend diagnostic `message` strings and error messages instead of swallowing them behind generic error text.

## Rule 3 — Honest Accounting & Explicit `tokens` Units

- Every displayed token metric MUST include the explicit unit `tokens` (no bare numbers, no `\btok\b` abbreviations in UI strings; keep `\btok\b` solely in `normalizeLegacyTokUnit` regex normalization).
- Never fabricate `0` when a provider omits usage counters (`未统计` / omitted chip instead of fake `0 tokens`).

## Rule 4 — Safe Sandboxed Preview & Public Repo Boundary

- [ArtifactViewer.tsx](desktop/frontend/src/components/shell/ArtifactViewer.tsx) MUST keep `ARTIFACT_IFRAME_SANDBOX` from [artifactSecurity.ts](desktop/frontend/src/components/shell/artifactSecurity.ts) set to `"allow-scripts allow-forms"` — NEVER add `allow-same-origin`.
- This is a public academic repository: zero committed secrets, `.env` files, device tokens, personal absolute paths, `data/rag_embeddings_cache.*`, or unrelated personal/VPN domains.
- Protect shared retrieval data: `git diff -- data/rag_knowledge.json` MUST remain empty (see [SKILLS.md](SKILLS.md) Part 9).

## Rule 5 — Release & Rebuild Discipline

- Run the full pre-release verification gate (Rule 6) before committing or shipping.
- After frontend changes (`desktop/frontend/src/**`), always run `pnpm build` and explicitly remind users to rebuild and restart the desktop window/package (so stale bundles cannot masquerade as regressions).
- Follow pure three-part `X.Y.Z` SemVer and keep `MIN_SHELL_VERSION` decoupled as specified in [CONTRIBUTING.md](CONTRIBUTING.md).

## Rule 6 — Exact Pre-Release Gate Command Checklist

```powershell
# 1. Lint
.\.venv\Scripts\python.exe -m ruff check .

# 2. Contract-drift, parity, relay & harness tests
.\.venv\Scripts\python.exe -m pytest tests/desktop/test_contract_drift.py tests/desktop/test_embedded_ai_thinking_and_usage.py tests/desktop/test_urban_draw_account.py tests/desktop/test_harness_l4_orchestrator_gateway.py tests/desktop/test_harness_l5a_agent_loop.py -q

# 3. Frontend build & unit tests
Push-Location desktop/frontend
pnpm build
node --experimental-strip-types --test tests/*.test.ts
node --test tests/*.test.mjs src/features/delivery/*.test.mjs
Pop-Location

# 4. Desktop CJS UI & L5-A workstation checks
node --test tests/desktop/copilot_overlay.cjs tests/desktop/llm_usage_summary.cjs tests/desktop/urban_draw_identity.cjs tests/desktop/urban_draw_ledger.cjs tests/desktop/cloud_chat_sync_ui.cjs
node tests/desktop/harness_l5a_agent_workstation.cjs

# 5. Hygiene & security gates
git diff -- data/rag_knowledge.json
.\.venv\Scripts\python.exe tools/secret_scan.py --strict-handover
```

Remove any pytest-generated `data/rag_embeddings_cache.*` before staging/committing.
