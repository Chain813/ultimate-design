"""Headless workflow buses, design context, and statutory section/scenario definitions."""

from .guideline_sections import GUIDELINE_SECTIONS
from .skill_scenarios import get_skill_conflict_scenarios
from .stage_keys import SK

__all__ = [
    "GUIDELINE_SECTIONS",
    "SK",
    "get_skill_conflict_scenarios",
]
