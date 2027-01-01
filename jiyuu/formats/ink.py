"""The `.ink` file as jiyuu uses it: the sections and header key it gives a meaning to.

The format is that of inkfile (https://github.com/InkSpireEditor/inkfile), whose
`docs/ink_format.md` describes it. What this module takes from that library is used
through here, so that the rest of jiyuu has one place to find it.
"""

from __future__ import annotations

from inkfile import (
    ERROR,
    MARKERS_KEY,
    SECTION_BODY,
    SECTION_META,
    SUFFIX,
    WARNING,
    Document,
    MarkedBody,
    MarkedItem,
    Problem,
    add_marker,
    fence_line,
    has_markers,
    make_markers,
    match_markers,
    parse,
    quote_text,
    read_keyed,
    read_markers,
    render,
    render_keyed,
    section_name,
    split_lines,
    unquote_text,
)
from inkfile import check as check_file

from ..coloring import COLORS_KEY, read_rules

__all__ = [
    "ERROR",
    "KIND",
    "KIND_KEY",
    "MARKERS_KEY",
    "SECTION_BODY",
    "SECTION_META",
    "SECTION_NODES",
    "SUFFIX",
    "WARNING",
    "Document",
    "MarkedBody",
    "MarkedItem",
    "Problem",
    "add_marker",
    "check",
    "fence_line",
    "has_markers",
    "make_markers",
    "match_markers",
    "parse",
    "quote_text",
    "read_keyed",
    "read_markers",
    "render",
    "render_keyed",
    "section_name",
    "split_lines",
    "unquote_text",
]

#: Per-node metadata, keyed by node id.
SECTION_NODES = "nodes"

#: The `ink:meta` key and value that mark a `.ink` file as a map.
KIND_KEY = "kind"
KIND = "mindmap"


def _check_kind(value: object) -> list[tuple[str, str]]:
    """A warning when a file's `kind` names something other than a map."""
    if value is None or value == KIND:
        return []
    return [(WARNING, f"ink:meta says kind: {value}, not {KIND}; read as a map anyway")]


def _check_colors(value: object) -> list[tuple[str, str]]:
    """A warning for each part of a file's `colors` that is not a rule."""
    return [(WARNING, f"ink:meta: {message}") for message in read_rules(value)[1]]


def check(text: str) -> list[Problem]:
    """Everything wrong with `text`'s sections and header, in line order. A header key
    jiyuu does not read is not reported."""
    return check_file(text, sections=(SECTION_NODES,), keys={KIND_KEY: _check_kind, COLORS_KEY: _check_colors})
