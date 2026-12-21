"""L4 Harness Core Runtime: unified multi-model gateway, observability/cost ledger, and durable multi-skill orchestrator.

All durable runtime tables (`llm_usage_ledger`, `orchestrator_events`, `orchestrator_runs`,
`orchestrator_steps`) live exclusively inside `<project_dir>/harness-proposals.duckdb` using
`_DB_LOCK` and `_DB_CONFIG` from `harness_sp1.store`. This package NEVER mutates `workspace.duckdb`.
"""
from __future__ import annotations

from desktop.backend.harness_core.gateway import (
    PROVIDER_MODES,
    call_structured_llm,
    list_available_providers,
    resolve_provider,
)
from desktop.backend.harness_core.observability import (
    HARNESS_LOGGER,
    UsageLedgerStore,
    emit_structured_log,
    estimate_llm_cost_cny,
)
from desktop.backend.harness_core.orchestrator import (
    PIPELINES,
    SUPPORTED_STEP_SKILLS,
    Orchestrator,
    list_pipelines,
)

__all__ = [
    "HARNESS_LOGGER",
    "Orchestrator",
    "PIPELINES",
    "PROVIDER_MODES",
    "SUPPORTED_STEP_SKILLS",
    "UsageLedgerStore",
    "call_structured_llm",
    "emit_structured_log",
    "estimate_llm_cost_cny",
    "list_available_providers",
    "list_pipelines",
    "resolve_provider",
]
