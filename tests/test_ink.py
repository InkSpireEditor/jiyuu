"""Tests for what jiyuu adds to the `.ink` format: the section and the header key it knows.

The format itself is tested in inkfile (https://github.com/InkSpireEditor/inkfile).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jiyuu.formats import ink


def test_a_map_has_nothing_to_report() -> None:
    """`ink:nodes` and `kind: mindmap` are known, and a header key jiyuu does not read is
    left alone."""
    text = "===== ink:meta\nkind: mindmap\nowner: Jane Doe\n===== ink:body\n- Project\n===== ink:nodes\nh: x\n"
    assert ink.check(text) == []


def test_another_kind_is_a_warning_on_its_line() -> None:
    """A file that is not a map, whether its `kind` is text or not."""
    for kind in ("note", "3"):
        problems = ink.check(f"===== ink:meta\ntitle: Project\nkind: {kind}\n===== ink:body\n- Project\n")
        assert [(p.line, p.level) for p in problems] == [(3, ink.WARNING)]
        assert f"kind: {kind}" in problems[0].message


def test_an_empty_kind_is_not_reported() -> None:
    """It says nothing, as a missing one does."""
    assert ink.check("===== ink:meta\nkind:\n===== ink:body\n- Project\n") == []


def test_an_unknown_section_is_a_warning() -> None:
    """One that neither the format nor jiyuu gives a meaning to."""
    problems = ink.check("===== ink:body\n- Project\n===== ink:outline\nx\n")
    assert [(p.line, p.level) for p in problems] == [(3, ink.WARNING)]


INK_FIXTURES = sorted((Path(__file__).parent / "data" / "ink").glob("*.ink"))


@pytest.mark.parametrize("path", INK_FIXTURES, ids=lambda path: path.name)
def test_every_fixture_file_round_trips_byte_for_byte(path: Path) -> None:
    """Every `.ink` fixture reads and writes back to exactly the bytes it started as."""
    text = path.read_bytes().decode("utf-8")
    document = ink.parse(text)
    assert ink.render(document.metadata, document.body, document.sections, header=document.header) == text


def test_there_are_fixture_files_to_round_trip() -> None:
    """The round-trip test above is only worth something if it has files to run on."""
    assert len(INK_FIXTURES) >= 3
