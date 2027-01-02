"""dsh-style ToolRegistry, AgentToolRegistry, JSON Schema validator, and catalog verifier.

Provides strict schema enforcement (`additionalProperties: False`), immutable ToolDef/ToolPack
declarations, per-session dynamic visibility with turn snapshots, and 4-tool read-only MCP parity
verification against `desktop.backend.harness_s5.readonly_mcp`.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
from typing import Any, Literal

ToolRisk = Literal["read_only", "proposal_write", "workspace_write", "external_write", "paid_media"]
ALLOWED_TOOL_RISKS: frozenset[str] = frozenset({
    "read_only",
    "proposal_write",
    "workspace_write",
    "external_write",
    "paid_media",
})

# Active per-turn visible tool cap (strictly below provider relay 48-tool cap).
MAX_ACTIVE_TURN_TOOLS: int = 36

# Default active tool windows per mode (Spec §3: 10 / 12 / 10 tools)
MODE_DEFAULT_TOOLS: dict[str, tuple[str, ...]] = {
    "general": (
        # pack_meta (2)
        "load_tool_pack",
        "search_tools",
        # pack_workspace_bootstrap (6, auto-activated when platform packs are mounted)
        "list_projects",
        "get_workspace_readiness",
        "create_project_workspace",
        "switch_project",
        "confirm_preset_redline",
        "geocode_place_and_propose_redline",
        # pack_ui_navigation (2, auto-activated when platform packs are mounted)
        "propose_ui_action",
        "query_statutory_rag",
        # pack_perception core subset (4)
        "get_authorized_project_meta",
        "query_site_features",
        "inspect_site_data_quality",
        "search_project_materials_summary",
        # pack_diagnosis core subset (4)
        "get_diagnosis_summary",
        "run_s2_quantitative_diagnosis",
        "analyze_15min_life_circle",
        "measure_urban_morphology",
    ),
    "urban_renewal": (
        "load_tool_pack",
        "search_tools",
        "get_authorized_project_meta",
        "query_site_features",
        "inspect_site_data_quality",
        "search_project_materials_summary",
        "get_diagnosis_summary",
        "run_s2_quantitative_diagnosis",
        "analyze_15min_life_circle",
        "measure_urban_morphology",
    ),
    "parcel_massing": (
        # pack_meta (2)
        "load_tool_pack",
        "search_tools",
        # pack_editing_massing (6)
        "run_spatial_op_preview",
        "evaluate_s4_massing",
        "optimize_s4_massing_params",
        "save_s4_massing_study",
        "get_adopted_proposals",
        "fork_or_rollback_proposal",
        # pack_statutory core subset (4)
        "check_sunlight_and_fire",
        "check_three_lines_compliance",
        "check_district_fabric",
        "check_planning_rules_and_rag",
    ),
    "rural_village": (
        # pack_meta (2)
        "load_tool_pack",
        "search_tools",
        # pack_perception subset (4)
        "get_authorized_project_meta",
        "query_site_features",
        "inspect_site_data_quality",
        "analyze_terrain_slope",
        # pack_statutory rural subset (4)
        "check_three_lines_compliance",
        "evaluate_rural_village_plan",
        "check_planning_rules_and_rag",
        "estimate_sponge_city_runoff",
    ),
}

_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_PACK_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")


class ToolValidationError(ValueError):
    """Structured JSON Schema validation error carrying a stable error code."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail or code
        super().__init__(f"{code}: {self.detail}" if detail else code)


@dataclass
class ToolContext:
    """Execution context passed to every tool handler and pipeline guard."""

    project_id: str
    project_dir: Path | str
    engine: Any = None
    session_id: str | None = None
    trace_id: str | None = None
    agent_tools: AgentToolRegistry | None = None
    permission_preset: str = "balanced"
    course_policy: dict[str, Any] | None = None
    allow_remote_summary: bool = False
    public_data_confirmed: bool = False
    turn_index: int = 0
    approved_call_ids: set[str] = field(default_factory=set)
    boundary_revision: str | None = None
    project_version: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.project_dir = Path(self.project_dir)
        if not isinstance(self.approved_call_ids, set):
            self.approved_call_ids = set(self.approved_call_ids or ())
        if self.extra is None:
            self.extra = {}


@dataclass(frozen=True)
class ToolPack:
    """Logical pack grouping related professional urban planning tools."""

    pack_id: str
    title: str
    description: str
    default_loaded_for_modes: tuple[str, ...] = ()

    def to_catalog_dict(self, *, tool_names: list[str] | None = None) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "title": self.title,
            "description": self.description,
            "default_loaded_for_modes": list(self.default_loaded_for_modes),
            "tool_count": len(tool_names) if tool_names is not None else 0,
            "tools": list(tool_names) if tool_names is not None else [],
        }


@dataclass(frozen=True)
class ToolDef:
    """Immutable declarative definition of a planning tool."""

    name: str
    pack_id: str
    title: str
    description: str
    input_schema: dict[str, Any]
    risk_level: ToolRisk
    requires_approval_in_balanced: bool
    handler: Callable[[ToolContext, dict[str, Any]], dict[str, Any]]
    skill_gate: str | None = None
    optional_deps: tuple[str, ...] = ()
    risk_resolver: Callable[[dict[str, Any]], ToolRisk] | None = None
    estimated_cost_cny: float | None = None
    requires_milestones: tuple[str, ...] = ()
    async_job: bool = False

    def effective_risk(self, arguments: dict[str, Any] | None = None) -> ToolRisk:
        if self.risk_resolver is not None:
            resolved = self.risk_resolver(arguments if isinstance(arguments, dict) else {})
            if resolved in ALLOWED_TOOL_RISKS:
                return resolved
        return self.risk_level

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": deepcopy(self.input_schema),
            },
        }

    def to_catalog_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "pack_id": self.pack_id,
            "title": self.title,
            "description": self.description,
            "input_schema": deepcopy(self.input_schema),
            "risk_level": self.risk_level,
            "requires_approval_in_balanced": self.requires_approval_in_balanced,
            "skill_gate": self.skill_gate,
            "optional_deps": list(self.optional_deps),
            "has_dynamic_risk": self.risk_resolver is not None,
            "estimated_cost_cny": self.estimated_cost_cny,
            "requires_milestones": list(self.requires_milestones),
            "async_job": bool(self.async_job),
        }


def _validate_value(spec: dict[str, Any], value: Any, path: str) -> Any:
    if not isinstance(spec, dict):
        return value

    expected_type = spec.get("type")
    if isinstance(expected_type, list):
        if value is None and "null" in expected_type:
            return None
        non_null = [t for t in expected_type if t != "null"]
        last_err: ToolValidationError | None = None
        for t in non_null:
            try:
                return _validate_value({**spec, "type": t}, value, path)
            except ToolValidationError as exc:
                last_err = exc
        if last_err is not None:
            raise last_err
        raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} type mismatch")

    if value is None:
        if expected_type == "null":
            return None
        raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} cannot be null")

    if "enum" in spec and value not in spec["enum"]:
        raise ToolValidationError("INVALID_ARGUMENT_ENUM", f"{path} must be one of {spec['enum']}")

    if expected_type == "string":
        if not isinstance(value, str):
            raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} must be string")
        min_len = spec.get("minLength")
        max_len = spec.get("maxLength")
        check_s = value.strip() if (min_len is not None and int(min_len) >= 1) else value
        if min_len is not None and len(check_s) < int(min_len):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} length < {min_len}")
        if max_len is not None and len(value) > int(max_len):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} length > {max_len}")
        pattern = spec.get("pattern")
        if pattern and not re.search(pattern, value):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} does not match pattern")
        return value

    if expected_type == "integer":
        if type(value) is not int:
            raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} must be integer")
        lo = spec.get("minimum")
        hi = spec.get("maximum")
        if (lo is not None and value < int(lo)) or (hi is not None and value > int(hi)):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} out of range [{lo}, {hi}]")
        return value

    if expected_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} must be number")
        fval = float(value)
        if not math.isfinite(fval):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} must be finite")
        lo = spec.get("minimum")
        hi = spec.get("maximum")
        if (lo is not None and fval < float(lo)) or (hi is not None and fval > float(hi)):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} out of range [{lo}, {hi}]")
        return value

    if expected_type == "boolean":
        if type(value) is not bool:
            raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} must be boolean")
        return value

    if expected_type == "array":
        if not isinstance(value, list):
            raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} must be array")
        min_items = spec.get("minItems")
        max_items = spec.get("maxItems")
        if min_items is not None and len(value) < int(min_items):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} requires >= {min_items} items")
        if max_items is not None and len(value) > int(max_items):
            raise ToolValidationError("INVALID_ARGUMENT_RANGE", f"{path} allows <= {max_items} items")
        item_spec = spec.get("items")
        if isinstance(item_spec, dict):
            return [_validate_value(item_spec, item, f"{path}[{idx}]") for idx, item in enumerate(value)]
        return list(value)

    if expected_type == "object":
        if not isinstance(value, dict):
            raise ToolValidationError("INVALID_ARGUMENT_TYPE", f"{path} must be object")
        return validate_json_arguments(spec, value, _path=path)

    return value


def validate_json_arguments(
    schema: dict[str, Any],
    arguments: Any,
    *,
    _path: str = "$",
) -> dict[str, Any]:
    """Validate tool call arguments against a JSON Schema Draft-07 object schema."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ToolValidationError("INVALID_SCHEMA", "Tool schema must be an object schema")

    if arguments is None:
        raw: dict[str, Any] = {}
    elif isinstance(arguments, dict):
        raw = arguments
    else:
        raise ToolValidationError("INVALID_ARGUMENTS", f"{_path} must be a JSON object")

    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = list(schema.get("required") or ())
    addl = schema.get("additionalProperties", True)

    if addl is False:
        unknown = sorted(set(raw.keys()) - set(props.keys()))
        if unknown:
            raise ToolValidationError(
                "UNKNOWN_TOOL_ARGUMENT",
                f"Unknown argument(s) at {_path}: {', '.join(unknown)}",
            )

    for req_key in required:
        if req_key not in raw or raw[req_key] is None:
            raise ToolValidationError(
                "MISSING_REQUIRED_ARGUMENT",
                f"Missing required argument '{req_key}' at {_path}",
            )

    cleaned: dict[str, Any] = {}
    for key, val in raw.items():
        field_path = f"{_path}.{key}"
        if key in props:
            spec = props[key]
            if val is None:
                expected = spec.get("type") if isinstance(spec, dict) else None
                if key in required and not (isinstance(expected, list) and "null" in expected):
                    raise ToolValidationError("MISSING_REQUIRED_ARGUMENT", f"'{field_path}' cannot be null")
                if isinstance(expected, list) and "null" in expected:
                    cleaned[key] = None
                continue
            cleaned[key] = _validate_value(spec, val, field_path)
        else:
            if isinstance(addl, dict):
                cleaned[key] = _validate_value(addl, val, field_path)
            else:
                cleaned[key] = val
    return cleaned


def _validate_tool_schema_definition(tool_name: str, schema: Any) -> list[str]:
    issues: list[str] = []
    if not isinstance(schema, dict):
        return [f"{tool_name}: input_schema must be a dict"]
    if schema.get("type") != "object":
        issues.append(f"{tool_name}: input_schema.type must be 'object'")
    if schema.get("additionalProperties") is not False:
        issues.append(f"{tool_name}: input_schema must explicitly set additionalProperties=False")
    props = schema.get("properties")
    if props is not None and not isinstance(props, dict):
        issues.append(f"{tool_name}: input_schema.properties must be a dict")
    req = schema.get("required")
    if req is not None:
        if not isinstance(req, list) or not all(isinstance(k, str) for k in req):
            issues.append(f"{tool_name}: input_schema.required must be a list of strings")
        elif isinstance(props, dict):
            missing = [k for k in req if k not in props]
            if missing:
                issues.append(f"{tool_name}: required keys missing from properties: {missing}")
    return issues


class ToolRegistry:
    """Global declarative registry of tool packs and tools."""

    def __init__(self) -> None:
        self._packs: dict[str, ToolPack] = {}
        self._tools: dict[str, ToolDef] = {}
        self._pack_order: list[str] = []
        self._tool_order: list[str] = []

    def register_pack(self, pack: ToolPack) -> ToolPack:
        if not isinstance(pack, ToolPack):
            raise TypeError("pack must be a ToolPack instance")
        if not _PACK_ID_RE.fullmatch(pack.pack_id):
            raise ValueError(f"Invalid pack_id: {pack.pack_id!r}")
        if pack.pack_id in self._packs:
            raise ValueError(f"Duplicate pack_id: {pack.pack_id!r}")
        if not str(pack.title or "").strip() or not str(pack.description or "").strip():
            raise ValueError(f"Pack {pack.pack_id!r} must have non-empty title and description")
        self._packs[pack.pack_id] = pack
        self._pack_order.append(pack.pack_id)
        return pack

    def register_tool(self, tool: ToolDef) -> ToolDef:
        if not isinstance(tool, ToolDef):
            raise TypeError("tool must be a ToolDef instance")
        if not _TOOL_NAME_RE.fullmatch(tool.name):
            raise ValueError(f"Invalid tool name: {tool.name!r}")
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool name: {tool.name!r}")
        if tool.pack_id not in self._packs:
            raise ValueError(f"Tool {tool.name!r} references unregistered pack {tool.pack_id!r}")
        if tool.risk_level not in ALLOWED_TOOL_RISKS:
            raise ValueError(f"Tool {tool.name!r} has invalid risk_level: {tool.risk_level!r}")
        if not str(tool.title or "").strip() or not str(tool.description or "").strip():
            raise ValueError(f"Tool {tool.name!r} must have non-empty title and description")
        if not callable(tool.handler):
            raise ValueError(f"Tool {tool.name!r} handler must be callable")
        schema_issues = _validate_tool_schema_definition(tool.name, tool.input_schema)
        if schema_issues:
            raise ValueError("; ".join(schema_issues))
        self._tools[tool.name] = tool
        self._tool_order.append(tool.name)
        return tool

    def get(self, name: str) -> ToolDef | None:
        return self._tools.get(name)

    def get_pack(self, pack_id: str) -> ToolPack | None:
        return self._packs.get(pack_id)

    def list_packs(self) -> list[ToolPack]:
        return [self._packs[pid] for pid in self._pack_order]

    def list_tools(self, pack_id: str | None = None) -> list[ToolDef]:
        if pack_id is None:
            return [self._tools[name] for name in self._tool_order]
        return [self._tools[name] for name in self._tool_order if self._tools[name].pack_id == pack_id]

    def search(self, query: str, *, limit: int = 12) -> list[dict[str, Any]]:
        q = str(query or "").strip().lower()
        cap = max(1, min(50, int(limit)))
        if not q:
            return [
                {
                    "name": t.name,
                    "pack_id": t.pack_id,
                    "title": t.title,
                    "description": t.description,
                    "risk_level": t.risk_level,
                    "score": 1.0,
                }
                for t in self.list_tools()[:cap]
            ]
        tokens = [tok for tok in re.split(r"[\s,，、/]+", q) if tok]
        scored: list[tuple[float, ToolDef]] = []
        for t in self.list_tools():
            hay_name = t.name.lower()
            hay_title = t.title.lower()
            hay_desc = t.description.lower()
            hay_pack = t.pack_id.lower()
            score = 0.0
            if q in hay_name:
                score += 6.0
            if q in hay_title:
                score += 4.5
            if q in hay_desc:
                score += 3.0
            if q in hay_pack:
                score += 2.0
            for tok in tokens:
                if tok in hay_name:
                    score += 2.5
                if tok in hay_title:
                    score += 2.0
                if tok in hay_desc:
                    score += 1.0
                if tok in hay_pack:
                    score += 1.0
            if score > 0.0:
                scored.append((score, t))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [
            {
                "name": t.name,
                "pack_id": t.pack_id,
                "title": t.title,
                "description": t.description,
                "risk_level": t.risk_level,
                "score": round(sc, 2),
            }
            for sc, t in scored[:cap]
        ]

    def to_openai_tools(self, names: Iterable[str] | None = None) -> list[dict[str, Any]]:
        if names is None:
            selected = self.list_tools()
        else:
            selected = [self._tools[n] for n in names if n in self._tools]
        return [t.to_openai_tool() for t in selected]

    def to_catalog_payload(self) -> dict[str, Any]:
        packs_out = []
        for p in self.list_packs():
            ptools = [t.name for t in self.list_tools(p.pack_id)]
            packs_out.append(p.to_catalog_dict(tool_names=ptools))
        return {
            "total_packs": len(packs_out),
            "total_tools": len(self._tool_order),
            "packs": packs_out,
            "tools": [t.to_catalog_dict() for t in self.list_tools()],
        }

    def verify_tool_catalog(self) -> dict[str, Any]:
        return verify_tool_catalog(self)


def verify_tool_catalog(registry: ToolRegistry) -> dict[str, Any]:
    """Verify catalog integrity: unique names, valid packs, valid schemas, and 4-tool MCP parity."""
    issues: list[str] = []
    packs = registry.list_packs()
    tools = registry.list_tools()
    pack_ids = {p.pack_id for p in packs}

    seen_names: set[str] = set()
    for t in tools:
        if t.name in seen_names:
            issues.append(f"Duplicate tool name: {t.name}")
        seen_names.add(t.name)
        if t.pack_id not in pack_ids:
            issues.append(f"{t.name}: unknown pack_id {t.pack_id}")
        if not str(t.title or "").strip():
            issues.append(f"{t.name}: empty title")
        if not str(t.description or "").strip():
            issues.append(f"{t.name}: empty description")
        if t.risk_level not in ALLOWED_TOOL_RISKS:
            issues.append(f"{t.name}: invalid risk_level {t.risk_level}")
        if not callable(t.handler):
            issues.append(f"{t.name}: handler is not callable")
        issues.extend(_validate_tool_schema_definition(t.name, t.input_schema))

    # Exact 4-tool Read-Only MCP parity check
    mcp_checked: list[str] = []
    try:
        from desktop.backend.harness_s5.readonly_mcp import MCP_READONLY_TOOLS

        for mcp_spec in MCP_READONLY_TOOLS:
            mname = str(mcp_spec["name"])
            mcp_checked.append(mname)
            t = registry.get(mname)
            if t is None:
                issues.append(f"MCP parity missing tool: {mname}")
                continue
            if t.risk_level != "read_only":
                issues.append(f"MCP parity tool {mname} must have risk_level='read_only'")
            mcp_schema = mcp_spec.get("inputSchema") or {}
            mcp_props = mcp_schema.get("properties") or {}
            tool_props = (t.input_schema or {}).get("properties") or {}
            for pk, pspec in mcp_props.items():
                if pk not in tool_props:
                    issues.append(f"MCP parity tool {mname} missing property '{pk}'")
                elif tool_props[pk].get("type") != pspec.get("type"):
                    issues.append(
                        f"MCP parity tool {mname} property '{pk}' type mismatch: "
                        f"{tool_props[pk].get('type')} != {pspec.get('type')}"
                    )
            mcp_req = set(mcp_schema.get("required") or ())
            tool_req = set((t.input_schema or {}).get("required") or ())
            extra_req = tool_req - mcp_req
            if extra_req:
                issues.append(f"MCP parity tool {mname} adds incompatible required args: {sorted(extra_req)}")
    except Exception as exc:
        issues.append(f"MCP parity check import failed: {exc}")

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "pack_count": len(packs),
        "tool_count": len(tools),
        "mcp_parity_tools": sorted(mcp_checked),
    }


class AgentToolRegistry:
    """Per-session dynamic tool visibility view with immutable per-turn snapshots
    and deterministic LRU pack eviction bounded by `max_active_tools` (default 36 < 48).
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        mode: str = "general",
        initial_packs: Iterable[str] | None = None,
        initial_tools: Iterable[str] | None = None,
        max_active_tools: int = MAX_ACTIVE_TURN_TOOLS,
    ) -> None:
        if isinstance(max_active_tools, bool) or not isinstance(max_active_tools, int) or max_active_tools < 2:
            raise ValueError(f"max_active_tools must be an integer >= 2, got {max_active_tools!r}")
        self.registry = registry
        self.mode = mode if mode in MODE_DEFAULT_TOOLS else "general"
        self.max_active_tools = int(max_active_tools)
        self._visible: list[str] = []
        self._visible_set: set[str] = set()
        self._explicit_packs: list[str] = []
        self._pack_lru: list[str] = []
        self.last_turn_snapshot: frozenset[str] = frozenset()

        if initial_packs is not None or initial_tools is not None:
            for pid in (initial_packs or ()):
                if self.registry.get_pack(pid) is not None:
                    self.load_pack(pid)
            for tname in (initial_tools or ()):
                self.add_tool(tname)
        else:
            default_names = MODE_DEFAULT_TOOLS.get(self.mode, MODE_DEFAULT_TOOLS["general"])
            matched = [n for n in default_names if self.registry.get(n) is not None]
            if matched:
                for n in matched:
                    self.add_tool(n)
                self._sync_explicit_packs()
            else:
                # Fallback for custom/minimal unit-test registries
                for pack in self.registry.list_packs():
                    if self.mode in pack.default_loaded_for_modes or "*" in pack.default_loaded_for_modes:
                        self.load_pack(pack.pack_id)
                if not self._visible and self.registry.list_packs():
                    first_pack = self.registry.list_packs()[0]
                    self.load_pack(first_pack.pack_id)

    def _sync_explicit_packs(self) -> None:
        packs_seen: list[str] = []
        for tname in self._visible:
            t = self.registry.get(tname)
            if t is not None and t.pack_id not in packs_seen:
                packs_seen.append(t.pack_id)
        self._explicit_packs = packs_seen
        for pid in packs_seen:
            if pid != "pack_meta" and pid not in self._pack_lru:
                self._pack_lru.append(pid)

    def _ensure_meta_pack_visible(self) -> None:
        if self.registry.get_pack("pack_meta") is None:
            return
        meta_tools = [t.name for t in self.registry.list_tools("pack_meta")]
        missing = [n for n in meta_tools if n not in self._visible_set]
        if missing:
            self._visible = missing + self._visible
            self._visible_set.update(missing)
        if "pack_meta" not in self._explicit_packs:
            self._explicit_packs.insert(0, "pack_meta")

    def add_tool(self, name: str) -> bool:
        """Register an individual tool name into the visible list.

        Note: `add_tool` is a low-level registration helper used during `__init__`
        (mode defaults / explicit `initial_tools`) and inside `load_pack`. Active-window
        LRU eviction against `self.max_active_tools` is enforced deterministically at
        the pack boundary by `load_pack()`.
        """
        t = self.registry.get(name)
        if t is None:
            return False
        if name not in self._visible_set:
            self._visible.append(name)
            self._visible_set.add(name)
            if t.pack_id != "pack_meta" and t.pack_id not in self._pack_lru:
                self._pack_lru.append(t.pack_id)
            return True
        return False

    def is_visible(self, name: str) -> bool:
        return name in self._visible_set

    def visible_names(self) -> list[str]:
        return list(self._visible)

    def loaded_packs(self) -> list[str]:
        packs: list[str] = []
        for pid in self._explicit_packs:
            if pid not in packs and self.registry.get_pack(pid) is not None:
                packs.append(pid)
        for tname in self._visible:
            t = self.registry.get(tname)
            if t is not None and t.pack_id not in packs:
                packs.append(t.pack_id)
        return packs

    def active_lru_packs(self) -> list[str]:
        """Return currently active non-meta pack IDs in exact LRU -> MRU order."""
        visible_pack_ids = {
            t.pack_id
            for tname in self._visible
            if (t := self.registry.get(tname)) is not None and t.pack_id != "pack_meta"
        }
        ordered: list[str] = [p for p in self._pack_lru if p in visible_pack_ids]
        for pid in self._explicit_packs:
            if pid != "pack_meta" and pid in visible_pack_ids and pid not in ordered:
                ordered.append(pid)
        return ordered

    def load_pack(self, pack_id: str) -> dict[str, Any]:
        pack = self.registry.get_pack(pack_id)
        if pack is None:
            raise KeyError(f"Unknown tool pack: {pack_id}")

        self._ensure_meta_pack_visible()

        added: list[str] = []
        for t in self.registry.list_tools(pack_id):
            if self.add_tool(t.name):
                added.append(t.name)
        if pack_id not in self._explicit_packs:
            self._explicit_packs.append(pack_id)

        # Ensure all currently visible non-meta packs are tracked in LRU order,
        # then move the requested pack to the most-recently-used end.
        for tname in self._visible:
            t = self.registry.get(tname)
            if t is not None and t.pack_id != "pack_meta" and t.pack_id not in self._pack_lru:
                self._pack_lru.append(t.pack_id)
        if pack_id != "pack_meta":
            self._pack_lru = [p for p in self._pack_lru if p != pack_id]
            self._pack_lru.append(pack_id)

        evicted_packs: list[str] = []
        evicted_tools: list[str] = []
        while len(self._visible) > self.max_active_tools:
            victim = next(
                (pid for pid in self._pack_lru if pid != "pack_meta" and pid != pack_id),
                None,
            )
            if victim is None:
                break
            victim_tool_names = {t.name for t in self.registry.list_tools(victim)}
            removed = [n for n in self._visible if n in victim_tool_names]
            self._visible = [n for n in self._visible if n not in victim_tool_names]
            self._visible_set = set(self._visible)
            self._explicit_packs = [p for p in self._explicit_packs if p != victim]
            self._pack_lru = [p for p in self._pack_lru if p != victim]
            if removed:
                evicted_packs.append(victim)
                evicted_tools.extend(removed)

        self._ensure_meta_pack_visible()

        return {
            "pack_id": pack_id,
            "title": pack.title,
            "added_tools": added,
            "pack_tools": [t.name for t in self.registry.list_tools(pack_id)],
            "loaded_packs": self.loaded_packs(),
            "total_visible": len(self._visible),
            "evicted_packs": evicted_packs,
            "evicted_tools": evicted_tools,
            "max_active_tools": self.max_active_tools,
        }

    def unload_pack(self, pack_id: str) -> dict[str, Any]:
        if pack_id == "pack_meta":
            raise ValueError("CANNOT_UNLOAD_META_PACK")
        pack = self.registry.get_pack(pack_id)
        if pack is None:
            raise KeyError(f"Unknown tool pack: {pack_id}")
        pack_tool_names = {t.name for t in self.registry.list_tools(pack_id)}
        removed = [n for n in self._visible if n in pack_tool_names]
        self._visible = [n for n in self._visible if n not in pack_tool_names]
        self._visible_set = set(self._visible)
        self._explicit_packs = [p for p in self._explicit_packs if p != pack_id]
        self._pack_lru = [p for p in self._pack_lru if p != pack_id]
        return {
            "pack_id": pack_id,
            "removed_tools": removed,
            "loaded_packs": self.loaded_packs(),
            "total_visible": len(self._visible),
        }

    def capture_turn_snapshot(self) -> frozenset[str]:
        """Capture immutable set of tool names authorized for the upcoming model turn."""
        snap = frozenset(self._visible)
        self.last_turn_snapshot = snap
        return snap

    def to_openai_tools(self, snapshot: Iterable[str] | None = None) -> list[dict[str, Any]]:
        names = list(snapshot) if snapshot is not None else self._visible
        return self.registry.to_openai_tools(names)
