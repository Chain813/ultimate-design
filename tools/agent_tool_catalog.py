"""Compare the published table to the runtime agent registry, or regenerate it."""

import argparse
from pathlib import Path

from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_registry import MAX_ACTIVE_TURN_TOOLS

DOC = Path(__file__).resolve().parents[1] / "docs" / "HARNESS_MODULES.md"
START = "<!-- registry:start -->"
END = "<!-- registry:end -->"
LEVELS = {
    "read_only": "只读",
    "proposal_write": "写草案",
    "workspace_write": "写工程",
    "external_write": "外部写入",
    "paid_media": "付费媒体",
}


def render_catalog() -> str:
    rows = []
    for label, extended, platform in (
        ("基础集", False, False),
        ("含专业扩展", True, False),
        ("桌面完整配置", True, True),
    ):
        registry = build_default_registry(include_extensions=extended, include_platform_packs=platform)
        packs = registry.list_packs()
        total = sum(len(registry.list_tools(pack.pack_id)) for pack in packs)
        rows.append(f"- {label}共 {len(packs)} 包、{total} 项工具。")
    rows.extend([
        f"- 单轮最多可见 {MAX_ACTIVE_TURN_TOOLS} 项工具。",
        "",
        "| 工具包 | 风险 | 工具名 |",
        "| --- | --- | --- |",
    ])
    for pack in packs:
        tools = registry.list_tools(pack.pack_id)
        if any(tool.risk_level not in LEVELS for tool in tools):
            raise ValueError(f"Unmapped risk in {pack.pack_id}")
        for risk, label in LEVELS.items():
            names = [
                f"`{tool.name}`" + ("∗" if tool.risk_resolver else "")
                for tool in tools if tool.risk_level == risk
            ]
            if names:
                rows.append(f"| {pack.title} · `{pack.pack_id}` | {label} | {'、'.join(names)} |")
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    original = DOC.read_text(encoding="utf-8")
    before, remainder = original.split(START)
    _, after = remainder.split(END)
    updated = before + START + "\n\n" + render_catalog() + "\n\n" + END + after
    if updated != original:
        if not args.write:
            raise SystemExit("Agent tool catalog changed. Run python -m tools.agent_tool_catalog --write")
        DOC.write_text(updated, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
