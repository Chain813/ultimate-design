"""SP4 S6 full-loop delivery, GB 45438-2025 compliance, Verifier 5, camera parity, and CGCS2000 roundtrip."""
from desktop.backend.harness_s6.camera_compare import compare_camera_params, compose_camera_comparison_png
from desktop.backend.harness_s6.cartography import render_thematic_board
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_EXPLICIT_TEXT,
    GB45438_STANDARD,
    GB45438_XMP_NS,
    OSM_ODBL_NOTICE,
    build_gb45438_aigc_object,
    build_gb45438_metadata,
    build_gb45438_xmp_packet,
    read_png_gb45438_metadata,
    resolve_cgcs2000_crs,
    stamp_pdf_gb45438,
    stamp_png_gb45438,
)
from desktop.backend.harness_s6.narrative_v5 import (
    build_narrative_docx,
    draft_narrative_with_deepseek,
    verify_and_fill_narrative,
)
from desktop.backend.harness_s6.phasing_sync import build_phasing_diff, commit_phasing_sync
from desktop.backend.harness_s6.vector_export import export_vector_cgcs2000, verify_vector_roundtrip

__all__ = [
    "GB45438_EXPLICIT_SHORT",
    "GB45438_EXPLICIT_TEXT",
    "GB45438_STANDARD",
    "GB45438_XMP_NS",
    "OSM_ODBL_NOTICE",
    "build_gb45438_aigc_object",
    "build_gb45438_metadata",
    "build_gb45438_xmp_packet",
    "build_narrative_docx",
    "build_phasing_diff",
    "commit_phasing_sync",
    "compare_camera_params",
    "compose_camera_comparison_png",
    "draft_narrative_with_deepseek",
    "export_vector_cgcs2000",
    "read_png_gb45438_metadata",
    "render_thematic_board",
    "resolve_cgcs2000_crs",
    "stamp_pdf_gb45438",
    "stamp_png_gb45438",
    "verify_and_fill_narrative",
    "verify_vector_roundtrip",
]
