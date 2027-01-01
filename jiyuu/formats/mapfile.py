"""A map stored as an `.ink` file: `ink:meta`, the tree in `ink:body`, and per-node
metadata in `ink:nodes`.

    ===== ink:meta
    kind: mindmap
    markers: true
    ===== ink:body
    - Project
      - Goals ^7be4
      - Risks ^32a2
    ===== ink:nodes
    "7be48fc73f0ebe9c": {side: "right"}
    "32a21dfedf2cf99c": {side: "left", folded: "true"}

The file's sections are read by `ink`, its body by `body`. `ink:nodes` holds one line per
node that has anything to record, keyed by the node's id (`model.node_id` of its
`model.path_of`), in body order. Two keys mean something here:

- `side`: `"left"` or `"right"`, on a child of the root only. It is written for every child
  of the root whose side is decided, so reopening a file never depends on the layout
  deciding the sides again.
- `folded`: `"true"` on a folded node, `"false"` on one that was folded and no longer is. A
  node that was never folded has no `folded` key.

A node that is a task and has been synced with taskwarrior (https://taskwarrior.org) has
eight more keys, which record that sync (`model.TaskLink`):

    "a1f35c2e9b7d4f60": {kind: "task", uuid: "0b6c4e2a-5d1f-4c3e-9a7b-2f8e6d4c1a90",
      synced: "20261019T211745Z", text: "Foo", status: "pending", due: "2026-10-25",
      priority: "H", project: "example.Goals"}

- `kind`: `"task"`.
- `uuid`: the taskwarrior task's uuid.
- `synced`: taskwarrior's `modified` timestamp of the task at the last sync.
- `text`, `status` (`"pending"` or `"done"`), `due`, `priority`: the node's text and task as
  they were at the last sync. `due` and `priority` are left out when they were not set. The
  node's current task is in the body (see `body`); these are only compared with it.
- `project`: the taskwarrior project the task had then, which tells where the node was once
  it is gone. Left out when it is not known.

Any other key in an entry is kept on the node (`Node.extra`) and written back with it.

A node's id changes when it, or a node above it, is renamed or moved in a text editor. Each
node that has an entry therefore has a marker on its line, the start of its id when the file
was written (`^7be4`), which still leads to its entry (`ink.match_markers`). The ids and the
markers are computed again at each save. Files written before markers were added have no
`markers: true` in `ink:meta`; an entry is then found by the node's id alone, and the markers
are added at the next save. A file whose header says `markers: false` is saved without any.

An entry that belongs to no node is dropped, unless it is a task's, since dropping that
would lose which taskwarrior task a node was synced with. It is attached to the first task in
the body that has no entry of its own and the same text as the entry's `text`. If there is
none, it is kept under the task's uuid, which no node id can equal (an id has 16 characters,
a uuid 36):

- in `MindMap.unmatched_tasks`, with `unmatched: "true"`, and reported as a problem;
- in `MindMap.orphan_tasks`, without it, if it was under its uuid already: that is how the
  task of a node deleted in the window is written.

Every key and value in `ink:nodes` is written quoted, and read back with
`yaml.BaseLoader`, which reads every scalar as a string whether quoted or not. Some ids are
sixteen decimal digits (`"1984891675846323"`); a YAML loader that resolves scalars would
read such a key unquoted as an integer, which would then match no node.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from pathlib import Path

from ..model import MindMap, Node, Task, TaskLink, node_id, path_of, walk
from . import body, ink
from .ink import KIND, KIND_KEY, MARKERS_KEY, WARNING, Problem

#: The `kind` of a task entry in `ink:nodes`.
TASK_KIND = "task"
#: The keys of a task entry, in the order they are written.
TASK_KEYS = ("kind", "uuid", "synced", "text", "status", "due", "priority", "project")
#: The key, `"true"`, of a task entry whose node was not found and that waits for the user.
UNMATCHED_KEY = "unmatched"

#: The line that turns markers on, in a header that cannot be read as YAML.
_MARKERS_LINE = re.compile(rf"^{MARKERS_KEY}:[ \t]*true[ \t]*\r?$", re.MULTILINE)


def _fence_line_number(text: str, name: str) -> int:
    """The line number of the last fence opening section `name` in `text`, or `0` if no
    fence opens it. The last, because a section opened twice keeps its last occurrence."""
    numbers = [
        number
        for number, line in enumerate(ink.split_lines(text), start=1)
        if ink.section_name(line) == name
    ]
    return numbers[-1] if numbers else 0


def read_nodes_section(text: str) -> tuple[dict[str, dict[str, str]], list[Problem]]:
    """The entries in an `ink:nodes` section's `text`, by node id, and every problem found.

    Problems are numbered by line within `text`, from 1. Text that is not YAML, or not a
    mapping, gives no entries at all. An entry whose value is not a mapping, or a field
    whose value is not a single string, is left out and reported.
    """
    loaded, unread = ink.read_keyed(text)
    if loaded is None:
        return {}, [Problem(p.line, p.level, f"ink:nodes: {p.message}; every node gets defaults") for p in unread]

    entries: dict[str, dict[str, str]] = {}
    problems: list[Problem] = []
    for key, fields in loaded.items():
        if not isinstance(fields, dict):
            problems.append(Problem(1, WARNING, f"the nodes entry {key!r} is not a mapping; ignored"))
            continue
        kept = {name: value for name, value in fields.items() if isinstance(value, str)}
        for name in fields.keys() - kept.keys():
            problems.append(
                Problem(1, WARNING, f"the field {name!r} of nodes entry {key!r} is not a string; ignored")
            )
        entries[key] = kept
    return entries, problems


def render_nodes_section(entries: dict[str, dict[str, str]]) -> str:
    """`entries` as the text of an `ink:nodes` section: one line per entry, in the order
    given, every key and value quoted by `json.dumps`, which YAML reads as a quoted string."""
    return ink.render_keyed(
        {
            key: "{" + ", ".join(f"{name}: {json.dumps(value)}" for name, value in fields.items()) + "}"
            for key, fields in entries.items()
        }
    )


def read_task_link(fields: dict[str, str]) -> TaskLink | None:
    """The task link an `ink:nodes` entry's `fields` record, or `None` if they are not a
    task entry, or have no `uuid` or no `synced`."""
    if fields.get("kind") != TASK_KIND or not fields.get("uuid") or not fields.get("synced"):
        return None
    task = Task(
        done=fields.get("status") == "done",
        due=fields.get("due") or None,
        priority=fields.get("priority") or None,
    )
    return TaskLink(
        uuid=fields["uuid"],
        synced=fields["synced"],
        text=fields.get("text", ""),
        task=task,
        project=fields.get("project", ""),
    )


def task_link_fields(link: TaskLink) -> dict[str, str]:
    """`link` as the fields of an `ink:nodes` entry, in `TASK_KEYS` order."""
    fields = {
        "kind": TASK_KIND,
        "uuid": link.uuid,
        "synced": link.synced,
        "text": link.text,
        "status": "done" if link.task.done else "pending",
    }
    if link.task.due:
        fields["due"] = link.task.due
    if link.task.priority:
        fields["priority"] = link.task.priority
    if link.project:
        fields["project"] = link.project
    return fields


def _apply_entry(node: Node, key: str | None, fields: dict[str, str], first_level: bool) -> list[Problem]:
    """Sets `node` from `fields`, its entry, which is under `key`; or to the defaults, from
    no fields, if it has none. `first_level` says whether it is a child of the root, the only
    nodes that have a side."""
    side = fields.get("side")
    node.side = side if first_level and side in ("left", "right") else None
    node.folded = {"true": True, "false": False}.get(fields.get("folded", ""))
    node.task_link = read_task_link(fields)
    task_keys = (*TASK_KEYS, UNMATCHED_KEY) if fields.get("kind") == TASK_KIND else ()
    node.extra = {name: value for name, value in fields.items() if name not in ("side", "folded", *task_keys)}
    if task_keys and node.task_link is None:
        return [Problem(1, WARNING, f"the task entry {key!r} has no uuid or no synced; ignored")]
    return []


def apply_nodes_section(
    root: Node, entries: dict[str, dict[str, str]], found: Collection[tuple[Node, str | None]]
) -> tuple[list[TaskLink], list[TaskLink], list[Problem]]:
    """Sets every node under `root` from its entry in `entries`, or to the defaults if it
    has none. `found` holds each of those nodes with the key of its entry, or `None`.

    Returns the task links that belong to no node: those of deleted nodes, then those whose
    node was not found (see the module's docstring), with a problem for each of the second.
    A `side` other than `"left"` or `"right"` is read as undecided, as if it were absent. A
    task entry with no `uuid` or no `synced` is reported, and its keys are dropped.
    """
    problems: list[Problem] = []
    first_level = set(root.children)
    for node, key in found:
        problems += _apply_entry(node, key, entries[key] if key is not None else {}, node in first_level)

    orphans: list[TaskLink] = []
    unmatched: list[TaskLink] = []
    applied = {key for _, key in found}
    for key, fields in entries.items():
        link = read_task_link(fields) if key not in applied else None
        if link is None:
            continue
        unlinked = (n for n, _ in found if n.task is not None and n.task_link is None and n.text == link.text)
        node = next(unlinked, None)
        if node is not None:
            node.task_link = link
        elif key == link.uuid and fields.get(UNMATCHED_KEY) != "true":
            orphans.append(link)
        else:
            unmatched.append(link)
            problems.append(Problem(1, WARNING, f"the task entry for {link.label!r} matches no task in the body"))
    return orphans, unmatched, problems


def _node_entries(root: Node) -> dict[Node, tuple[str, dict[str, str]]]:
    """The id and the entry of every node under `root` that has anything to record, in body
    order."""
    entries: dict[Node, tuple[str, dict[str, str]]] = {}
    for node in walk(root):
        fields = dict(node.extra)
        if node in root.children and node.side is not None:
            fields["side"] = node.side
        if node.folded is not None:
            fields["folded"] = "true" if node.folded else "false"
        if node.task_link is not None:
            fields.update(task_link_fields(node.task_link))
        if fields:
            entries[node] = (node_id(path_of(node, root)), fields)
    return entries


def build_nodes_section(
    root: Node, orphan_tasks: Collection[TaskLink] = (), unmatched_tasks: Collection[TaskLink] = ()
) -> dict[str, dict[str, str]]:
    """The `ink:nodes` entries for every node under `root` that has anything to record, in
    body order, keyed by node id; then one for each of `orphan_tasks` and `unmatched_tasks`,
    keyed by its uuid."""
    return _with_task_entries(_node_entries(root), orphan_tasks, unmatched_tasks)


def _with_task_entries(
    node_entries: dict[Node, tuple[str, dict[str, str]]],
    orphan_tasks: Collection[TaskLink],
    unmatched_tasks: Collection[TaskLink],
) -> dict[str, dict[str, str]]:
    """The entries of `node_entries` by id, then those of the task links with no node."""
    entries = dict(node_entries.values())
    for link in orphan_tasks:
        entries[link.uuid] = task_link_fields(link)
    for link in unmatched_tasks:
        entries[link.uuid] = {**task_link_fields(link), UNMATCHED_KEY: "true"}
    return entries


def _find_entries(
    root: Node, marked: ink.MarkedBody, entries: Collection[str]
) -> tuple[list[tuple[Node, str | None]], list[Problem]]:
    """Every node under `root`, read from `marked`, with the key of its entry or `None`, and
    a problem for each marker that leads to none, numbered by line within the body."""
    # Each node is one line of the body, in the order `walk` visits them; blank lines are none.
    numbers = [n for n, line in enumerate(ink.split_lines(marked.text), start=1) if line.strip()]
    nodes = list(walk(root))
    items = [
        ink.MarkedItem(node_id(path_of(node, root)), number, marked.markers.get(number))
        for node, number in zip(nodes, numbers[1:], strict=True)
    ]
    matches = ink.match_markers(items, entries)
    return list(zip(nodes, matches.keys)), matches.problems


def _kind_problems(text: str, document: ink.Document) -> list[Problem]:
    """A warning when `text` has no fences at all, and so no `meta` to say it is a map."""
    if document.body == text:
        return [Problem(1, WARNING, f"no ink:meta '{KIND_KEY}: {KIND}'; read as a map anyway")]
    return []


def _marked_as_map(meta: dict[str, object], header: str | None) -> dict[str, object]:
    """A copy of `meta` with `kind: mindmap` added if it has no `kind`, and `markers: true`
    if it does not say whether the file has markers.

    Nothing is added when `header`, the text `meta` was read from, holds something but no
    key could be read from it, because of a typing mistake for example. `meta` then stays
    empty, which makes `ink.render` write that text back as it is instead of replacing it.
    """
    marked = dict(meta)
    if marked or not (header or "").strip():
        marked.setdefault(KIND_KEY, KIND)
        marked.setdefault(MARKERS_KEY, True)
    return marked


def _completed_header(document: ink.Document) -> str | None:
    """The text of `document`'s header with a line at its end for each key `_marked_as_map`
    adds to it, so that its comments and its layout are kept when it is written again. The text
    as it is where such a line cannot be added, as in a header written `{kind: mindmap}`."""
    header = document.header
    if not header or not document.metadata:
        return header
    meta = _marked_as_map(document.metadata, header)
    added = [f"{key}: {json.dumps(value)}\n" for key, value in meta.items() if key not in document.metadata]
    completed = header + ("" if header.endswith("\n") else "\n") + "".join(added)
    written = f"{ink.fence_line(ink.SECTION_META)}\n{completed}{ink.fence_line(ink.SECTION_BODY)}\n"
    return completed if added and ink.parse(written).metadata == meta else header


def _uses_markers(meta: dict[str, object], header: str | None) -> bool:
    """Whether the body written with `meta`, read from the text `header`, has markers.

    A header with a typing mistake in it gives no `meta` at all. Its text is then searched
    for the line that turns markers on: the markers would otherwise be read as part of the
    nodes' texts, and saved so.
    """
    if meta:
        return ink.has_markers(meta)
    return _MARKERS_LINE.search(header or "") is not None


def _at(problems: list[Problem], offset: int) -> list[Problem]:
    """`problems`, numbered by line within a section, numbered by line in the file, where
    the section's fence is on line `offset`."""
    return [Problem(p.line + offset, p.level, p.message) for p in problems]


def _position(problem: Problem) -> tuple[int, str]:
    """What problems are sorted by: their line, then their level."""
    return problem.line, problem.level


def _read_body(document: ink.Document) -> tuple[tuple[Node, ink.MarkedBody] | None, list[Problem]]:
    """The tree in `document`'s body, with the body and the markers it was read from, and
    every problem found, numbered by line within the body. `None` instead of the tree when
    there is none, or when there is text after a marker."""
    has_markers = _uses_markers(document.metadata, document.header)
    marked = ink.MarkedBody(document.body)
    if has_markers:
        without, problems = ink.read_markers(document.body)
        if without is None:
            return None, problems
        marked = without
    root, problems = body.read(marked.text, quoted=has_markers)
    return (root, marked) if root is not None else None, problems


def read(text: str) -> tuple[MindMap | None, list[Problem]]:
    """The map in `.ink` file `text`, and every problem found reading it.

    The tree comes from the body, with each node's folding, side, task link and other
    fields from `ink:nodes`. The task links that belong to no node are in
    `MindMap.orphan_tasks` and `MindMap.unmatched_tasks`. `meta` becomes `MindMap.meta`, with
    `kind: mindmap` and `markers: true` added if missing (unless the section holds something
    that cannot be read), its text, with a line for each of these two, becomes
    `MindMap.header`, and every section other than
    `body` and `nodes` is kept as text, to be written back as it was. Problems with the
    sections, the body and `ink:nodes` are numbered by line in the whole file, in line order.

    The map is `None` when the body holds no tree, and when there is text after a marker: read
    anyway, the marker would become part of the node's text, and its entry would be lost.
    """
    document = ink.parse(text)
    problems = ink.check(text) + _kind_problems(text, document)
    body_offset = 0 if document.body == text else _fence_line_number(text, ink.SECTION_BODY)
    tree, found = _read_body(document)
    # `ink.check` has reported text after a marker too, unless the header could not be read.
    problems += [problem for problem in _at(found, body_offset) if problem not in problems]
    if tree is None:
        return None, sorted(problems, key=_position)

    root, marked = tree
    entries, nodes_problems = read_nodes_section(document.sections.get(ink.SECTION_NODES, ""))
    matched, match_problems = _find_entries(root, marked, entries)
    orphans, unmatched, apply_problems = apply_nodes_section(root, entries, matched)
    problems += _at(match_problems, body_offset)
    problems += _at(nodes_problems + apply_problems, _fence_line_number(text, ink.SECTION_NODES))
    return MindMap(
        root=root,
        meta=_marked_as_map(document.metadata, document.header),
        header=_completed_header(document),
        other_sections={name: section for name, section in document.sections.items() if name != ink.SECTION_NODES},
        orphan_tasks=orphans,
        unmatched_tasks=unmatched,
    ), sorted(problems, key=_position)


def load(path: Path) -> tuple[MindMap | None, list[Problem]]:
    """The map in the `.ink` file at `path`; see `read`. Raises `OSError` or
    `UnicodeDecodeError` if the file cannot be read as UTF-8 text."""
    return read(path.read_text(encoding="utf-8"))


def dump(mindmap: MindMap) -> str:
    """`mindmap` as the text of an `.ink` file: `meta` (with `kind: mindmap` and `markers:
    true` added if missing, and in the text it was read from if its values are the same), the
    tree as the body, with a marker on the line of each node that has an entry, every other
    section it was read with, and last `ink:nodes`, left out when there is nothing to record."""
    meta = _marked_as_map(mindmap.meta, mindmap.header)
    node_entries = _node_entries(mindmap.root)
    entries = _with_task_entries(node_entries, mindmap.orphan_tasks, mindmap.unmatched_tasks)
    markers: dict[Node, str] | None = None
    if _uses_markers(meta, mindmap.header):
        by_key = ink.make_markers(entries)
        markers = {node: by_key[key] for node, (key, _) in node_entries.items()}
    sections = dict(mindmap.other_sections)
    if entries:
        sections[ink.SECTION_NODES] = render_nodes_section(entries)
    return ink.render(meta, body.write(mindmap.root, markers), sections, header=mindmap.header)
