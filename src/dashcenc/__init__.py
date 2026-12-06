"""Public interface for the sec15-dash-cenc exercise."""

from .mpd import (
    STAGES,
    check_protection,
    check_timeline,
    expand_template,
    index_periods,
    parse_mpd,
    process_mpd,
)

__all__ = [
    "STAGES",
    "check_protection",
    "check_timeline",
    "expand_template",
    "index_periods",
    "parse_mpd",
    "process_mpd",
]