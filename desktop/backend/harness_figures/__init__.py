"""Harness Process Figure Gallery — automatic 300 DPI PNG + vector SVG figure capture & custom-folder export.

All metadata lives exclusively in `<project_dir>/harness-proposals.duckdb` and rendered files
in `<project_dir>/harness_figures/`. This package NEVER opens or mutates `workspace.duckdb`.
"""
from __future__ import annotations

from desktop.backend.harness_figures.exporter import (
    ExportPathError,
    export_figures_to_folder,
    validate_export_directory,
)
from desktop.backend.harness_figures.renderer import (
    VISUAL_TOOL_SPECS,
    ingest_canvas_snapshot,
    maybe_record_tool_figure,
    render_tool_figure_pair,
)
from desktop.backend.harness_figures.store import (
    FIGURES_DIR_NAME,
    MAX_FIGURES_PER_PROJECT,
    FigureGalleryStore,
)

__all__ = [
    "ExportPathError",
    "FIGURES_DIR_NAME",
    "FigureGalleryStore",
    "MAX_FIGURES_PER_PROJECT",
    "VISUAL_TOOL_SPECS",
    "export_figures_to_folder",
    "ingest_canvas_snapshot",
    "maybe_record_tool_figure",
    "render_tool_figure_pair",
    "validate_export_directory",
]
