"""jiyuu's in-memory mind map: the node tree, and the ids its stored metadata is keyed by.

A map is a tree of `Node` objects reachable from one root. Everything a node carries beyond
its text and children — whether it is folded, which side of the root it is drawn on, whether
it is a task, and any other metadata attached to it — lives on the `Node` itself; nothing
here reads or writes a file.

Metadata kept separately from the tree, rather than inline in it, needs a key that survives
being written out and read back without depending on which Python object a node happens to
be. `node_id` computes that key from a node's `path`: the sequence of `(text, occurrence)`
pairs from the level below the root down to the node, where `occurrence` numbers same-text
siblings under one parent starting at 1. Two nodes with the same text and the same position
among same-text siblings get the same id on every read of the same tree; renaming or moving a
node changes its id, and those of the nodes under it. An id is therefore computed again each
time the map is written, and a file holds the means to find a node whose id changed since
(see `formats.mapfile`).

`parse_node_path` reads a path back from the one-line, slash-separated spelling `jiyuu ink
hash` takes it in (see its own docstring), for looking a node up by where it is rather than
by walking the tree in code.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Iterator

from inkfile import short_hash

#: A node's position among its same-text siblings, as `[text, occurrence]` pairs from the
#: level below the root down to the node. Each pair is a list, not a tuple, so a path loaded
#: straight out of JSON needs no conversion before being passed to `node_id`.
NodePath = list[list[str | int]]

#: The priorities a task can have, highest first: taskwarrior's default `priority` values
#: (https://taskwarrior.org/docs/priority/).
PRIORITIES = ("H", "M", "L")


@dataclass(frozen=True)
class Task:
    """What makes a node a task: whether it is done, when it is due, and its priority.

    `due` is an ISO date, `"2026-10-25"`, or an ISO date and time to the minute,
    `"2026-10-25T14:00"`, in local time. `priority` is one of `PRIORITIES`. Either is `None`
    when not set. Frozen, so that a recorded `Task` can be kept as it is and put back later
    without being copied.
    """

    done: bool = False
    due: str | None = None
    priority: str | None = None


@dataclass(frozen=True)
class TaskLink:
    """The task in taskwarrior (https://taskwarrior.org) that a node's task is kept in.

    `uuid` is the taskwarrior task's uuid. `synced` is the time of the last sync, as
    taskwarrior's `modified` timestamp of the task at that moment (`"20261019T211745Z"`).
    `text` and `task` are the node's text and task as they were at that sync: comparing
    them with the node's current ones tells whether the node changed since. `project` is the
    taskwarrior project the task was given then, `"example.Goals"`, which says where in the
    map the node was; it is empty if the link was written before projects were recorded.
    """

    uuid: str
    synced: str
    text: str
    task: Task
    project: str = ""

    @property
    def label(self) -> str:
        """The task as it is named to the user once its node is gone: its project, if it is
        known, and its text."""
        text = self.text or "(no text)"
        return f"{self.project}: {text}" if self.project else text


@dataclass(eq=False)
class Node:
    """One node of a mind map.

    Compared and hashed by identity, not by field values (`eq=False` leaves both as the
    default `object` behaviour). Two nodes can be entirely identical in text, folding and
    side — a second same-text sibling with no children of its own, say — and still need to
    be told apart by which object they are: by `walk`, `parent_of` and `path_of` below, and
    by any caller that keys a dictionary on a `Node`.
    """

    text: str
    children: list[Node] = field(default_factory=list)
    #: Whether the node's branch is hidden. `None` is a node that was never folded, for
    #: which nothing is stored; one folded and unfolded since is `False`, which is stored.
    folded: bool | None = None
    #: `"left"`, `"right"`, or `None`. Only meaningful on a node whose parent is the root;
    #: `None` there means its side is undecided, not that it has none.
    side: str | None = None
    #: Set when this node is a task; `None` on a plain node. Never set on the root.
    task: Task | None = None
    #: The taskwarrior task this node was last synced with, if any. Kept when `task` is set
    #: back to `None`, so that the next sync can delete the taskwarrior task.
    task_link: TaskLink | None = None
    #: The node's named attributes, in order: any names, with any values, each on one line.
    #: jiyuu gives none of them a meaning. They are part of the map's content, like the text,
    #: and are no part of the node's id.
    attributes: dict[str, str] = field(default_factory=dict)
    #: Metadata attached to this node that this module does not itself give a meaning to.
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class MindMap:
    """A loaded map: its tree, and whatever else was read alongside it.

    `meta` and `other_sections` exist so that data this module has no opinion about — a
    file's own header fields, or a part of it this module does not read — survives being
    loaded and saved again unchanged.
    """

    root: Node
    meta: dict[str, object] = field(default_factory=dict)
    other_sections: dict[str, str] = field(default_factory=dict)
    #: Links to taskwarrior tasks whose node was deleted. Kept until a sync has deleted
    #: their taskwarrior tasks.
    orphan_tasks: list[TaskLink] = field(default_factory=list)
    #: Links to taskwarrior tasks whose node was not found when the file was read: its line
    #: was removed in a text editor, or changed so much that nothing tells it is the same
    #: one. A sync leaves these tasks alone until the user says what to do with them.
    unmatched_tasks: list[TaskLink] = field(default_factory=list)
    #: The text `meta` was read from, if any, so that its comments and layout are kept
    #: when it is saved with the same values.
    header: str | None = None


def walk(root: Node) -> Iterator[Node]:
    """Every node under `root`, depth-first, in the order its children were written in.

    `root` itself is never yielded: a path is always relative to it, so `root` has no path
    of its own for `node_id` to be computed from.
    """
    for child in root.children:
        yield child
        yield from walk(child)


def depths(root: Node) -> dict[Node, int]:
    """Every node's distance from `root`: `0` for `root` itself, `1` for its children, and
    so on — folded or not."""
    result = {root: 0}
    pending = [root]
    while pending:
        node = pending.pop()
        for child in node.children:
            result[child] = result[node] + 1
            pending.append(child)
    return result


def descendant_count(node: Node) -> int:
    """How many nodes are under `node`, at any depth, not counting `node` itself."""
    return sum(1 for _ in walk(node))


def parent_of(node: Node, root: Node) -> Node | None:
    """The parent of `node` in the tree rooted at `root`, or `None` if `node` is `root`.

    Raises `ValueError` if `node` is neither `root` nor reachable from it, rather than
    answering `None` for that case too: a node that is not in the tree at all and the root
    of the tree are not the same thing, and conflating them would turn a caller's mistake
    into a wrong answer instead of an error.
    """
    if node is root:
        return None
    if node in root.children:
        return root
    for candidate in walk(root):
        if node in candidate.children:
            return candidate
    raise ValueError(f"{node!r} is not {root!r} and is not reachable from it")


def path_of(node: Node, root: Node) -> NodePath:
    """`node`'s path: `[text, occurrence]` for each ancestor from below `root` down to it.

    `occurrence` counts from 1 and is `node`'s position among its parent's children that
    share its exact text — so same-text siblings get different occurrences and so different
    ids, while a child whose text is unique among its siblings simply gets `occurrence = 1`.
    """
    chain: NodePath = []
    current = node
    while current is not root:
        parent = parent_of(current, root)
        assert parent is not None  # current is not root here, so parent_of cannot answer None
        same_text = [child for child in parent.children if child.text == current.text]
        chain.append([current.text, same_text.index(current) + 1])
        current = parent
    chain.reverse()
    return chain


def _split_unescaped(text: str, separator: str, limit: int = -1) -> list[str]:
    """`text` split on every `separator` that is not preceded by a backslash, keeping each
    escape sequence (`\\` and the character after it) intact in the pieces it falls in, up
    to `limit` splits (every one, if negative).

    Resolving the escape is left to the caller: this only has to tell a separator apart
    from one that was escaped to be kept literal, not say which other escapes are valid.
    """
    pieces = []
    current: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "\\" and index + 1 < length:
            current.append(text[index : index + 2])
            index += 2
        elif character == separator and (limit < 0 or len(pieces) < limit):
            pieces.append("".join(current))
            current = []
            index += 1
        else:
            current.append(character)
            index += 1
    pieces.append("".join(current))
    return pieces


def _unescape(text: str) -> str:
    """`text` with `\\/`, `\\#` and `\\\\` resolved to `/`, `#` and `\\`.

    Raises `ValueError` for a trailing backslash or one followed by any other character:
    `parse_node_path`'s paths have no other escape to offer, so a reader's typo is reported
    rather than silently kept as two characters.
    """
    result = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "\\":
            if index + 1 >= length or text[index + 1] not in "/#\\":
                raise ValueError(f"{text!r} has a trailing or unrecognised '\\' escape")
            result.append(text[index + 1])
            index += 2
        else:
            result.append(character)
            index += 1
    return "".join(result)


def parse_node_path(text: str) -> NodePath:
    """The inverse of printing `path_of`'s result as one string: `text`'s levels, separated
    by `/`, each an occurrence of some text below the root.

    A level is its text, optionally followed by `#` and its occurrence as a positive
    integer (`1` when left out, as `path_of` gives a child unique among its same-text
    siblings). A literal `/`, `#` or `\\` in a node's own text is written `\\/`, `\\#` or
    `\\\\`. The empty string parses as `[]`, the root's own (nonexistent) path, since an
    empty level would otherwise mean a child whose text is the empty string, which `/`
    alone cannot be told apart from.

    Raises `ValueError` for a bad escape (see `_unescape`) or a `#` suffix that is not a
    positive integer.
    """
    if text == "":
        return []
    path: NodePath = []
    for level in _split_unescaped(text, "/"):
        head, *occurrence_text = _split_unescaped(level, "#", limit=1)
        occurrence = 1
        if occurrence_text:
            if not occurrence_text[0].isdigit() or occurrence_text[0] == "0":
                raise ValueError(f"{level!r} has a '#' not followed by a positive integer")
            occurrence = int(occurrence_text[0])
        path.append([_unescape(head), occurrence])
    return path


def node_id(path: NodePath) -> str:
    """The id `path` is stored under: the first 16 hex characters of the `blake2b` digest of
    `path`, JSON-encoded.

    Encoding the whole path as one JSON value before hashing, rather than joining its parts
    with a separator, is what lets a node's text contain any character at all — a `/`, a
    `"`, a `#` — without the path needing an escaping rule of its own.
    """
    encoded = json.dumps(path, ensure_ascii=False, separators=(",", ":"))
    return short_hash(encoded)
