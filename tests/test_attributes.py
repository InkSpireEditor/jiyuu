"""Named attributes on nodes: how a body holds them, and what keeps them."""

from __future__ import annotations

import random
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from jiyuu import tasksync
from jiyuu.editing import Editor
from jiyuu.formats import body, mapfile
from jiyuu.model import MindMap, Node, Task, node_id, path_of, walk
from jiyuu.taskwarrior import Taskwarrior

from .stand_ins import FakeTaskwarrior

DUE = Task(due="2026-10-25", priority="H")


def _line(content: str) -> tuple[Node, list[str]]:
    """The node a line with `content` after its bullet is read as, and the problems found."""
    root, problems = body.read(f"- Project\n  - {content}\n")
    assert root is not None
    return root.children[0], [problem.message for problem in problems]


@pytest.mark.parametrize(
    "content, text, task, attributes",
    [
        ("Foo  {status: draft, cost: 12, labels: first second}", "Foo", None, {"status": "draft", "cost": "12", "labels": "first second"}),
        ("[ ] Bar  {owner: Jane Doe}  due:2026-10-25 priority:H", "Bar", DUE, {"owner": "Jane Doe"}),
        ('Baz  {note: "one, two", "full name": Jane Doe}', "Baz", None, {"note": "one, two", "full name": "Jane Doe"}),
        ("{a: b}", "", None, {"a": "b"}),
        ("[x]  {a: b}", "", Task(done=True), {"a": "b"}),
        ('Foo  {a: "", b: " x ", "é": ça va?}', "Foo", None, {"a": "", "b": " x ", "é": "ça va?"}),
        ('Foo  {a: "{b: c}", url: https://example.org/?x=1}', "Foo", None, {"a": "{b: c}", "url": "https://example.org/?x=1"}),
        ('Foo  {a: "x\\ny", b: "\\\\"}', "Foo", None, {"a": "x\ny", "b": "\\"}),
        ("Foo {bar}  {a: b}", "Foo {bar}", None, {"a": "b"}),
        ("Foo {a:  {b: c}", "Foo {a:", None, {"b": "c"}),
    ],
)
def test_a_line_is_read_and_written_back(content: str, text: str, task: Task | None, attributes: dict[str, str]) -> None:
    """Attributes in order, each value as text."""
    node, problems = _line(content)
    assert (node.text, node.task, list(node.attributes.items())) == (text, task, list(attributes.items()))
    assert not problems and body.line_content(node) == content


@pytest.mark.parametrize(
    "content, written",
    [
        ("Foo {a:b}", "Foo  {a: b}"),
        ("Foo\t{ a : b ,c:  d\t}", "Foo  {a: b, c: d}"),
        ("[ ] Foo due:2026-10-25 {a: b}", "[ ] Foo  {a: b}  due:2026-10-25"),
        ("[ ] Foo {note: due:soon}", "[ ] Foo  {note: due:soon}"),
        ('Foo {a: "\\u00e9"}', "Foo  {a: é}"),
    ],
)
def test_other_spacing_and_order_are_read(content: str, written: str) -> None:
    """And written in the usual form."""
    node, problems = _line(content)
    assert node.attributes and not problems and body.line_content(node) == written


@pytest.mark.parametrize(
    "text",
    ["Foo {bar}", "f{x}", "{}", "Foo{a: b}", "Foo {a: b} x", "Foo {a: }", "Foo {a: b,}", "Foo {1a: b}", "Foo {a b: c}", "Foo {a: b}}"]
    + ['Foo {a: "b}', 'Foo {a: "\\q"}', 'Foo {a: "\\ud800"}', "Foo {a: b\\}"],
)
def test_braces_that_are_not_a_list_of_pairs_are_text(text: str) -> None:
    """With nothing reported, and written back as they are."""
    node, problems = _line(text)
    assert (node.text, node.attributes, problems) == (text, {}, []) and body.line_content(node) == text


@pytest.mark.parametrize("content", ["Foo {a: 1, a: 2}", "[ ] Foo {a: 1, a: 2}  due:2026-10-25"])
def test_an_attribute_named_twice_is_reported_and_read_as_text(content: str) -> None:
    """Once, on its line. It is then written so that it reads as text without a warning."""
    root, problems = body.read(f"- Project\n  - {content}\n")
    assert root is not None
    (node,) = root.children
    assert (node.text, node.attributes) == ("Foo {a: 1, a: 2}", {})
    assert [(p.line, p.level) for p in problems] == [(2, "warning")] and "'a' is given twice" in problems[0].message
    again, messages = _line(body.line_content(node))
    assert (again.text, messages) == (node.text, [])


@pytest.mark.parametrize(
    "text, task, content",
    [
        ("Foo {a: b}", None, "Foo \\{a: b}"),
        ("Foo \\{a: b}", None, "Foo \\\\{a: b}"),
        ("{a: b}", None, "\\{a: b}"),
        ("\\{a: b}", None, "\\\\\\{a: b}"),
        ("[ ] {a: b}", None, "\\[ ] \\{a: b}"),
        ("Foo {a: b}", DUE, "[ ] Foo \\{a: b}  due:2026-10-25 priority:H"),
        ("Foo {a: due:x}", Task(), "[ ] Foo {a: due\\:x}"),
        ('Foo {a: "q due\\:x"}', Task(), '[ ] Foo \\{a: "q due\\\\:x"}'),
    ],
)
def test_a_text_ending_like_attributes_is_escaped(text: str, task: Task | None, content: str) -> None:
    """Together with the other two escapes, and with attributes of its own or none."""
    for attributes in ({}, {"c": "d"}):
        node = Node(text=text, task=task, attributes=dict(attributes))
        written = body.line_content(node)
        read, problems = _line(written)
        assert (read.text, read.task, read.attributes, problems) == (text, task, attributes, [])
    assert body.line_content(Node(text=text, task=task)) == content


def test_the_root_has_attributes() -> None:
    """Also where its text looks like a task."""
    for text in ("Project", "[ ] Project", ""):
        root, _ = body.read(body.write(Node(text=text, attributes={"owner": "Jane Doe"})))
        assert root is not None and (root.text, root.attributes) == (text, {"owner": "Jane Doe"})


@pytest.mark.parametrize("text", ["Foo", '5" disk'])
def test_a_value_that_looks_like_a_marker_does_not_make_the_file_unreadable(text: str) -> None:
    """Whatever the quotes in the node's text are."""
    node = Node(text=text, folded=True, attributes={"note": "one ^7be4 two"}, children=[Node(text="Bar")])
    written = mapfile.dump(MindMap(root=Node(text="Project", children=[node])))
    assert '{note: "one \\u005e7be4 two"} ^' in written
    mindmap, problems = mapfile.read(written)
    assert mindmap is not None and not problems
    assert (mindmap.root.children[0].attributes, mindmap.root.children[0].folded) == (node.attributes, True)


WORDS = ["Foo", "{", "}", "{a: b}", "{a:", "a: 1, a: 2}", '"}', "\\{a: b}", "\\", '"', ",", ":", "due:x", "due\\:x}", "due:2026-10-25", "priority:H"]
WORDS += ["[ ]", "[x]", "^7be4", "^7be4}", '"^7be4', '{x:', '"y', 'z"}', "é", "\u2028", "-", "{a: \"q due\\:x\"}", "\\\\{c: d}"]


@pytest.mark.parametrize("seed", range(4))
def test_any_tree_reads_back_the_same(seed: int) -> None:
    """Texts, names and values made of the pieces that could be read as something else, in a
    body alone and in a file with markers; written again, the same bytes."""
    source = random.Random(seed)

    def words(most: int) -> str:
        return source.choice([" ", " ", "", "  "]).join(source.choices(WORDS, k=source.randint(0, most))).strip()

    def node(depth: int) -> Node:
        return Node(
            text=words(4),
            task=source.choice([None, Task(), DUE]) if depth else None,
            folded=source.choice([None, True]) if depth else None,
            attributes={words(2) or "n": source.choice(["", " ", "\t"]) + words(3) for _ in range(source.randint(0, 2))},
            children=[node(depth + 1) for _ in range(2)] if depth < 2 else [],
        )

    def content(root: Node) -> list[tuple]:
        return [(n.text, n.task, list(n.attributes.items())) for n in (root, *walk(root))]

    for _ in range(300):
        root = node(0)
        text = body.write(root)
        alone, _ = body.read(text)
        assert alone is not None and content(alone) == content(root) and body.write(alone) == text
        text = mapfile.dump(MindMap(root=root))
        mindmap, _ = mapfile.read(text)
        assert mindmap is not None and content(mindmap.root) == content(root) and mapfile.dump(mindmap) == text
        assert [n.folded for n in walk(mindmap.root)] == [n.folded for n in walk(root)]


def test_attributes_do_not_change_an_id_and_are_not_a_reason_for_an_entry() -> None:
    """A node's side and folding still apply after its attributes are changed in the file."""
    goals = Node(text="Goals", side="left", folded=True, children=[Node(text="Foo", attributes={"a": "b"})])
    root = Node(text="Project", children=[goals])
    before = node_id(path_of(goals, root))
    goals.attributes["status"] = "draft"
    assert node_id(path_of(goals, root)) == before == "7be48fc73f0ebe9c"
    text = mapfile.dump(MindMap(root=root))
    assert "  - Goals  {status: draft} ^7be4\n    - Foo  {a: b}\n" in text
    mindmap, _ = mapfile.read(text.replace("{status: draft} ^7be4", "{status: ready, cost: 3}"))
    assert mindmap is not None
    (read,) = mindmap.root.children
    assert (read.side, read.folded, read.attributes) == ("left", True, {"status": "ready", "cost": "3"})


def test_every_command_keeps_attributes_and_undo_gives_them_back() -> None:
    """A recorded state does not change with the node's own dictionary."""
    foo = Node(text="Foo", attributes={"a": "b"}, children=[Node(text="Bar")])
    goals, risks = Node(text="Goals", side="left", children=[foo]), Node(text="Risks", side="right")
    editor = Editor(Node(text="Project", children=[goals, risks]))
    editor.rename(foo, "Baz")
    editor.set_task(foo, Task())
    editor.toggle_done(foo)
    editor.set_task(foo, None)
    editor.toggle_fold(foo)
    editor.move_to(foo, risks, 0)
    editor.promote(foo)
    assert foo.attributes == {"a": "b"}
    foo.attributes["a"] = "changed"
    while editor.undo() is not None:
        pass
    assert (foo.text, foo.attributes, goals.children) == ("Foo", {"a": "b"}, [foo])


def test_a_sync_keeps_attributes_and_does_not_send_them() -> None:
    """Changing one is not a change to the task, and one in taskwarrior does not remove it."""
    foo = Node(text="Foo", task=Task(), attributes={"owner": "Jane Doe"})
    mindmap, tw = MindMap(root=Node(text="Project", children=[foo])), FakeTaskwarrior()

    def sync() -> tasksync.SyncResult:
        time = datetime(2026, 10, 20, tzinfo=UTC)
        return tasksync.sync(mindmap, cast(Taskwarrior, tw), Path("/maps/example.ink"), time)

    sync()
    (task,) = tw.tasks.values()
    assert "Jane Doe" not in str(task) and "owner" not in task
    foo.attributes["owner"] = "John Smith"
    assert not sync().changed
    tw.tick()
    tw.edit(task["uuid"], description="Bar")
    assert sync().changed and (foo.text, foo.attributes) == ("Bar", {"owner": "John Smith"})


def test_the_example_in_the_readme_works_without_flet(tmp_path: Path) -> None:
    """The one for other programs, run as it is written there."""
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    (example,) = [part.split("```")[0] for part in readme.split("```python\n")[1:]]
    script = f"{example}\nimport sys\nassert 'flet' not in sys.modules\n"
    done = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout, done.stderr) == (0, "['Foo'] draft\n", "")
    assert "  - Foo  {status: draft}\n" in (tmp_path / "map.ink").read_text(encoding="utf-8")


def test_setting_attributes_is_one_undo_step() -> None:
    """On the root too, and nothing when they are the same; their order counts."""
    goals = Node(text="Goals", attributes={"a": "1", "b": "2"})
    root = Node(text="Project", children=[goals])
    editor = Editor(root)
    editor.set_attributes(goals, {"a": "1", "b": "2"})
    assert editor.version == 0 and editor.undo() is None
    given = {"b": "2", "a": "1"}
    assert editor.set_attributes(goals, given) is goals
    given["c"] = "3"
    assert list(goals.attributes) == ["b", "a"]
    editor.set_attributes(root, {"owner": "Jane Doe"})
    assert editor.undo() is root and not root.attributes
    assert editor.undo() is goals and list(goals.attributes) == ["a", "b"]
    editor.redo()
    assert list(goals.attributes) == ["b", "a"]
