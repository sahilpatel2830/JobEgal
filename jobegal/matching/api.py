"""Stable v1 local API. Callers own the Session transaction except for run()."""

from .profiles import (
    Candidate,
    Preferences,
    correct,
    import_cv,
    normalize,
    parse_text,
    remove,
    text_of,
)
from .report import export, gaps, history, recommend
from .requirements import extract_requirements
from .runner import run, selection
from .score import match
from .skills import SemanticMatcher

__all__ = [
    "Candidate",
    "Preferences",
    "correct",
    "import_cv",
    "normalize",
    "parse_text",
    "remove",
    "text_of",
    "export",
    "gaps",
    "history",
    "recommend",
    "extract_requirements",
    "run",
    "selection",
    "match",
    "SemanticMatcher",
]
