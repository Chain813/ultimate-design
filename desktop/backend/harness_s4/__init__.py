"""SP3 S4 parametric massing & regulatory metrics engine (isolated from Harness R0/R1 kernels)."""
from desktop.backend.harness_s4.engine import (
    S4_OPERATOR_REV,
    MassingStudyStore,
    build_default_massing_variants,
    evaluate_massing_comparison,
    evaluate_massing_variant,
    list_massing_parcels,
    propose_massing_params_with_deepseek,
    render_massing_white_model,
    repair_massing_variant,
)

__all__ = [
    "S4_OPERATOR_REV",
    "MassingStudyStore",
    "build_default_massing_variants",
    "evaluate_massing_comparison",
    "evaluate_massing_variant",
    "list_massing_parcels",
    "propose_massing_params_with_deepseek",
    "render_massing_white_model",
    "repair_massing_variant",
]
