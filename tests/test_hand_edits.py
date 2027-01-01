"""Maps edited in a text editor between a save and the next read: what finds its node again."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from jiyuu.formats import mapfile
from jiyuu.model import MindMap, Node, Task, TaskLink, node_id, path_of, walk

INK_FIXTURES = Path(__file__).parent / "data" / "ink"
LINK = TaskLink("0b6c4e2a-5d1f-4c3e-9a7b-2f8e6d4c1a90", "20270101T103003Z", "Call Jane Doe", Task())

SAVED = """\
===== ink:meta
kind: mindmap
markers: true
===== ink:body
- Project
  - Goals ^7be4
    - Foo ^0026
      - Bar
    - [ ] Call Jane Doe ^262f
===== ink:nodes
"7be48fc73f0ebe9c": {side: "left"}
"002666dd1098e570": {folded: "true"}
"262f8980eef22813": {kind: "task", uuid: "0b6c4e2a-5d1f-4c3e-9a7b-2f8e6d4c1a90", synced: "20270101T103003Z", text: "Call Jane Doe", status: "pending"}
"""
EDITED_AND_SAVED = """\
===== ink:meta
kind: mindmap
markers: true
===== ink:body
- Project
  - Main goals ^943f
    - Foo ^bbdd
      - Bar
    - [ ] Call Jane Doe today ^f002
===== ink:nodes
"943fbf07182b43c3": {side: "left"}
"bbdd5fd2d27d6c06": {folded: "true"}
"f002b99c819da88a": {kind: "task", uuid: "0b6c4e2a-5d1f-4c3e-9a7b-2f8e6d4c1a90", synced: "20270101T103003Z", text: "Call Jane Doe", status: "pending"}
"""


def _map() -> MindMap:
    """The map `SAVED` holds."""
    foo = Node(text="Foo", folded=True, children=[Node(text="Bar")])
    call = Node(text="Call Jane Doe", task=Task(), task_link=LINK)
    return MindMap(root=Node(text="Project", children=[Node(text="Goals", side="left", children=[foo, call])]))


def _read(text: str) -> MindMap:
    """The map in `text`, which has nothing wrong."""
    mindmap, problems = mapfile.read(text)
    assert mindmap is not None and not problems
    return mindmap


def _edit(*changes: tuple[str, str]) -> str:
    """`SAVED` with each text replaced by another."""
    text = SAVED
    for old, new in changes:
        assert text.count(old) == 1
        text = text.replace(old, new)
    return text


def _recorded(mindmap: MindMap) -> list[tuple]:
    """Everything stored about each node, in body order, but its text."""
    return [(n.side, n.folded, n.task, n.task_link, n.extra) for n in walk(mindmap.root)]


def test_every_entry_is_found_after_the_nodes_were_reworded() -> None:
    """And written under the new ids, with the new markers."""
    assert mapfile.dump(_map()) == SAVED
    edited = _read(_edit(("- Goals", "- Main goals"), ("] Call Jane Doe", "] Call Jane Doe today")))
    assert _recorded(edited) == _recorded(_map())
    assert mapfile.dump(edited) == EDITED_AND_SAVED


def test_a_branch_moved_by_hand_keeps_its_entries() -> None:
    """Foo and its child moved to the first level, where a side is decided again."""
    edited = _read(_edit(("    - Foo ^0026\n      - Bar\n", ""), ("===== ink:nodes", "  - Foo ^0026\n    - Bar\n===== ink:nodes")))
    goals, foo = edited.root.children
    assert (goals.side, foo.side, foo.folded) == ("left", None, True)
    assert goals.children[0].task_link == LINK


def test_a_first_level_node_moved_deeper_has_no_side() -> None:
    """Only the root's children have one."""
    edited = _read(_edit(("- Project\n", "- Project\n  - New\n"), ("  - Goals ^7be4", "    - Goals ^7be4")))
    goals = edited.root.children[0].children[0]
    assert (goals.text, goals.side) == ("Goals", None)


def test_an_identical_line_above_does_not_take_the_entry() -> None:
    """Although the new node now has the id the entry is under."""
    edited = _read(_edit(("    - Foo ^0026\n", "    - Foo\n    - Foo ^0026\n")))
    first, second, _ = edited.root.children[0].children
    assert node_id(path_of(first, edited.root)) == "002666dd1098e570"
    assert (first.folded, second.folded) == (None, True)


def test_of_a_line_copied_with_its_marker_the_unchanged_one_keeps_the_entry() -> None:
    """The other is a new node."""
    edited = _read(_edit(("    - Foo ^0026\n", "    - Foo copy ^0026\n    - Foo ^0026\n")))
    first, second, _ = edited.root.children[0].children
    assert (first.folded, second.folded) == (None, True)


def test_an_erased_marker_leaves_the_id_to_find_the_entry() -> None:
    """Which works as long as the text is the same."""
    assert _recorded(_read(_edit((" ^0026", ""), (" ^7be4", "")))) == _recorded(_map())


def test_a_marker_that_leads_nowhere_is_reported_on_its_line() -> None:
    """The node has the defaults."""
    mindmap, problems = mapfile.read(_edit(("Foo ^0026", "Foo ^ffff"), ('"002666dd1098e570"', '"aaaa66dd1098e570"')))
    assert mindmap is not None and mindmap.root.children[0].children[0].folded is None
    assert [(p.line, p.level) for p in problems] == [(7, "warning")]


def test_text_after_a_marker_refuses_the_file() -> None:
    """Once, on its line in the file, whether or not the header can be read."""
    for kind in ("kind: mindmap", "kind: [mindmap"):
        mindmap, problems = mapfile.read(_edit(("Goals ^7be4", "Goals ^7be4 and more"), ("kind: mindmap", kind)))
        assert mindmap is None
        assert [p.line for p in problems if "after the marker" in p.message] == [6]


def test_a_typing_mistake_in_the_header_does_not_turn_markers_into_text() -> None:
    """The header is kept as it is, and the markers still work."""
    text = _edit(("kind: mindmap", "kind: [mindmap"))
    mindmap, problems = mapfile.read(text)
    assert mindmap is not None and [p.level for p in problems] == ["error"]
    assert _recorded(mindmap) == _recorded(_map()) and mapfile.dump(mindmap) == text


def test_a_file_that_wants_no_markers_gets_none() -> None:
    """`markers: false` is kept; a text that looks like a marker is then only text."""
    text = "===== ink:meta\nkind: mindmap\nmarkers: false\n===== ink:body\n- Project\n  - Goals ^7be4\n"
    mindmap = _read(text)
    assert mindmap.root.children[0].text == "Goals ^7be4"
    assert mapfile.dump(mindmap) == text


@pytest.mark.parametrize("name", ["worked-example.ink", "unknown-section.ink", "folded.ink", "tasks.ink", "body-only.ink"])
def test_a_file_without_markers_gets_them_when_saved(name: str) -> None:
    """The same map, and the same file as its `marked-` twin where it has one."""
    mindmap, _ = mapfile.read((INK_FIXTURES / name).read_text(encoding="utf-8"))
    assert mindmap is not None
    text = mapfile.dump(mindmap)
    saved = _read(text) if name != "unknown-section.ink" else mapfile.read(text)[0]
    assert saved is not None
    assert [n.text for n in walk(saved.root)] == [n.text for n in walk(mindmap.root)]
    assert _recorded(saved) == _recorded(mindmap) and saved.orphan_tasks == mindmap.orphan_tasks
    twin = INK_FIXTURES / f"marked-{name}"
    assert not twin.exists() or twin.read_text(encoding="utf-8") == text


def test_a_text_that_looks_like_a_marker_is_quoted_when_markers_are_added() -> None:
    """It was only text in a file without markers."""
    mindmap = _read("===== ink:meta\nkind: mindmap\n===== ink:body\n- Project ^7be4\n  - Goals ^7be4\n  - \"Foo\"\n")
    text = mapfile.dump(mindmap)
    assert '- "Project ^7be4"\n  - "Goals ^7be4"\n  - "Foo"\n' in text
    assert [n.text for n in (mindmap.root, *walk(mindmap.root))] == [n.text for n in (_read(text).root, *walk(_read(text).root))]


def test_folding_again_changes_no_line_of_the_body() -> None:
    """Once a node was folded, its entry and its marker stay."""
    mindmap = _read(SAVED)
    mindmap.root.children[0].children[0].folded = False
    unfolded = mapfile.dump(mindmap)
    assert unfolded == SAVED.replace('{folded: "true"}', '{folded: "false"}')
    assert _read(unfolded).root.children[0].children[0].folded is False


def test_random_maps_read_back_the_same() -> None:
    """Their texts are made of the words that could be read as something else."""
    source = random.Random(1)
    words = ["Foo", "^7be4", "^32a21dfedf2cf99c", '"^7be4', '^7be4"', '"Foo"', '"', "\\", "\\^7be4", "[ ]", "[x]"]
    words += ["due:soon", "due:2026-10-25", "priority:H", "due\\:x", "2^1024", "-"]

    def node(depth: int) -> Node:
        task = source.choice([None, Task(), Task(done=True, due="2026-10-25", priority="H")])
        text = " ".join(source.choices(words, k=source.randint(0, 4)))
        children = [node(depth + 1) for _ in range(source.randint(0, 2))] if depth < 3 else []
        return Node(text=text, task=task, folded=source.choice([None, True, False]), children=children)

    for _ in range(3000):
        root = Node(text=" ".join(source.choices(words, k=source.randint(0, 3))), children=[node(1), node(1)])
        reread, _problems = mapfile.read(mapfile.dump(MindMap(root=root)))
        assert reread is not None
        assert [(n.text, n.task, n.folded) for n in (reread.root, *walk(reread.root))] == [
            (n.text, n.task, n.folded) for n in (root, *walk(root))
        ]
