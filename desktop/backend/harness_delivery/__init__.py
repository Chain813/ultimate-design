"""UltimateDESIGN Harness L5-C Delivery Package: Unified Dossier, 27-Section DOCX, 8-Slide PPTX & Dual-Track Video."""
from __future__ import annotations

from desktop.backend.harness_delivery.dossier import (
    DEFAULT_METRIC_UNITS,
    DeliveryBundleStore,
    assemble_delivery_dossier,
)
from desktop.backend.harness_delivery.report_docx import (
    FULL_REPORT_SECTIONS,
    generate_full_report_docx,
)

__all__ = [
    "DEFAULT_METRIC_UNITS",
    "DeliveryBundleStore",
    "FULL_REPORT_SECTIONS",
    "assemble_delivery_dossier",
    "generate_full_report_docx",
]

# Optional re-exports when sibling L5-C modules (deck_pptx, video_studio) are present
try:
    from desktop.backend.harness_delivery.deck_pptx import (  # type: ignore[import-not-found]
        generate_presentation_pptx,
        render_deck_preview_sheet,
    )

    __all__.extend(["generate_presentation_pptx", "render_deck_preview_sheet"])
except ImportError:
    pass

try:
    from desktop.backend.harness_delivery.video_studio import (  # type: ignore[import-not-found]
        detect_ffmpeg,
        estimate_ai_video_cost,
        generate_ai_cinematic_video,
        render_local_flythrough_mp4,
    )

    __all__.extend([
        "detect_ffmpeg",
        "estimate_ai_video_cost",
        "generate_ai_cinematic_video",
        "render_local_flythrough_mp4",
    ])
except ImportError:
    pass
