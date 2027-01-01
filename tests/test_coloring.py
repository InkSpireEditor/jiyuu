"""A map's rules for colouring nodes by their attributes."""

from __future__ import annotations

from pathlib import Path

import pytest

from jiyuu.coloring import COLORS_KEY, color_name, read_rules
from jiyuu.formats import ink, mapfile
from jiyuu.model import Node

RULES = {"status": {"blocked": "red", "ready": "green"}, "owner": {"Jane Doe": "blue"}, "labels": {"first": "purple"}}

COLORS = """colors:
  # first match wins
  status: {blocked: red,   ready: green, 12: red, other: pink}
  true: {a: red}
  cost: red
  none:
"""
BODY = "===== ink:body\n- Project\n  - Foo  {status: blocked}\n"


@pytest.mark.parametrize(
    "attributes, color",
    [
        ({"status": "blocked"}, "red"),
        ({"owner": "Jane Doe", "status": "ready"}, "green"),
        ({"owner": "Jane Doe", "status": "draft"}, "blue"),
        ({"status": "Blocked"}, None),
        ({"Status": "blocked"}, None),
        ({"labels": "first second"}, None),
        ({}, None),
    ],
)
def test_the_first_attribute_with_a_matching_rule_decides(attributes: dict[str, str], color: str | None) -> None:
    """In the order of the rules, not of the node; names and whole values match exactly."""
    rules, problems = read_rules(RULES)
    assert not problems and color_name(Node(text="Foo", attributes=attributes), rules) == color


@pytest.mark.parametrize("value", ["red", ["red"], 12])
def test_colors_of_the_wrong_shape_give_no_rule(value: object) -> None:
    """Nothing at all is not a problem."""
    rules, problems = read_rules(value)
    assert not rules and len(problems) == 1 and "not a mapping" in problems[0]
    assert read_rules(None) == ({}, [])


def test_each_rule_that_cannot_be_used_is_reported_and_the_others_apply() -> None:
    """By a check and when the map is read, once each, on the line of `colors`."""
    text = f"===== ink:meta\nkind: mindmap\nmarkers: true\n{COLORS}{BODY}"
    mindmap, problems = mapfile.read(text)
    assert mindmap is not None and problems == ink.check(text)
    assert [(p.line, p.level) for p in problems] == [(4, "warning")] * 4
    for problem, part in zip(problems, ("value 12 of 'status'", "'pink'", "name true", "'cost'"), strict=True):
        assert part in problem.message
    rules, _ = read_rules(mindmap.meta[COLORS_KEY])
    assert rules == {"status": {"blocked": "red", "ready": "green"}}


@pytest.mark.parametrize("header", ["kind: mindmap\nmarkers: true\n", "kind: mindmap\n", ""])
def test_a_save_keeps_the_rules_as_they_were_written(header: str) -> None:
    """Comments, layout and unusable rules included, also when the save adds the keys a
    header written by hand does not have."""
    mindmap, _ = mapfile.read(f"===== ink:meta\n{header}{COLORS}{BODY}")
    assert mindmap is not None
    mindmap.root.children[0].text = "Bar"
    written = mapfile.dump(mindmap)
    assert COLORS in written
    again, _ = mapfile.read(written)
    assert again is not None and again.meta == mindmap.meta and mapfile.dump(again) == written
    assert again.meta["kind"] == "mindmap" and again.meta["markers"] is True


@pytest.mark.parametrize("header", ["{title: Foo}\n", "title: Foo\n...\n"])
def test_a_header_no_line_can_be_added_to_is_still_completed(header: str) -> None:
    """It is written again as a whole instead."""
    mindmap, _ = mapfile.read(f"===== ink:meta\n{header}{BODY}")
    assert mindmap is not None
    again, _ = mapfile.read(mapfile.dump(mindmap))
    assert again is not None and again.meta == {"title": "Foo", "kind": "mindmap", "markers": True}


def test_the_example_map_has_no_problem_and_a_coloured_node() -> None:
    """It is the file the README shows."""
    mindmap, problems = mapfile.load(Path(__file__).parent.parent / "docs" / "example.ink")
    assert mindmap is not None and not problems
    rules, _ = read_rules(mindmap.meta[COLORS_KEY])
    assert rules == {"status": {"new": "green"}}
