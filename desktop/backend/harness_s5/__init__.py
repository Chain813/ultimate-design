"""SP5 ecosystem modules: S5 stakeholder negotiation, teacher course brief templates, and read-only MCP server."""
from desktop.backend.harness_s5.course_templates import (
    CourseTemplateStore,
    build_default_course_template,
    build_student_submission_audit,
    export_course_template,
    parse_course_template,
)
from desktop.backend.harness_s5.negotiation import (
    NegotiationStore,
    evaluate_negotiation_round,
    mediate_negotiation_with_deepseek,
)
from desktop.backend.harness_s5.readonly_mcp import (
    MCP_READONLY_TOOLS,
    ReadOnlyHarnessMCPServer,
)

__all__ = [
    "CourseTemplateStore",
    "MCP_READONLY_TOOLS",
    "NegotiationStore",
    "ReadOnlyHarnessMCPServer",
    "build_default_course_template",
    "build_student_submission_audit",
    "evaluate_negotiation_round",
    "export_course_template",
    "mediate_negotiation_with_deepseek",
    "parse_course_template",
]
