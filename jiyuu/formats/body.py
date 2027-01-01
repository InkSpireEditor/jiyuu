"""A map's tree as the text of an `.ink` file's `ink:body` section: an indented list.

Each node is one line: two spaces per level of depth, `- `, then the node's text. The
root is the first line, at no indentation:

    - Project
      - Goals
        - I/O
        - [ ] Foo  due:2026-10-25 priority:H
        - [x] Bar
      - Risks

A node that is a task has a checkbox before its text, as in a Markdown task list: `[ ]`
when it is not done, `[x]` when it is. After the text, separated from it by two spaces, come
the task's fields, each written `name:value`: `due:` (an ISO date, or a date and a time to
the minute, `due:2026-10-25T14:00`) then `priority:` (`H`, `M` or `L`). A field that is not
set is left out.

Any node, the root included, can have named attributes (`Node.attributes`). They are written
in braces, two spaces after the text and before a task's fields:

    - Project  {owner: Jane Doe}
      - Foo  {status: draft, labels: first second}
      - [ ] Bar  {note: "one, two", "full name": Jane Doe}  due:2026-10-25 priority:H

A name made of an ASCII letter followed by ASCII letters, digits, `_` or `-` is written as it
is, and any other as a JSON string (https://www.json.org). So is a value that is empty, that
starts or ends with whitespace, or that has a comma, a brace, a double quote, a backslash or
a control character in it.

`write` always writes exactly that form. Every line starts with spaces or `-`, so a body
written here can never contain a line that reads as an `.ink` section fence (which starts
with `=====`).

`read` accepts more than `write` produces, since a body may have been edited by hand in
any text editor: `*` or `+` as the marker, any indentation width, tabs, blank lines, `[X]`
for a done task, one space or several before a task's fields, the fields in either order,
the attributes after them, and any spacing inside the braces. Braces that do not hold a whole
list of names and values, as in `Foo {bar}`, are part of the text. A line's depth comes from comparing its indentation with the lines above it — deeper
than the line above makes it a child, the same as a sibling, shallower closes back to the
nearest line at that indentation or less — so four-space or tab indentation reads into the
same tree as two-space. Reading never drops a line's text: a line it cannot place where it
belongs is still attached to the tree, and reported in the list of problems returned
alongside it. In the same way, a field whose value is not valid, and a checkbox on the root
(which cannot be a task), and attributes that name one twice, are reported and read as part
of the text.

Three escapes keep any text readable back as it was written:

- A node that is not a task, whose text starts with a checkbox or with a backslash, is
  written with a backslash in front (`- \\[ ] not a task`); reading removes one leading
  backslash from a line with no checkbox.
- On a task's line, words at the end of the text that start with `due:` or `priority:`
  would read as fields; each is written with a backslash before its colon
  (`- [ ] Foo due\\:soon`), and reading removes it.
- A text that ends with what would read as attributes is written with a backslash before the
  brace (`- Foo \\{a: b}`), and reading removes it. It is the last of the three to be
  written and the first to be removed.

In a file with markers (see inkfile's `docs/ink_format.md`,
https://github.com/InkSpireEditor/inkfile), a node that has metadata stored under its id has
the start of that id at the end of its line, after a task's fields: `- [ ] Foo  due:2026-10-25
^262f`. A text with a word that looks like a marker is then written in double quotes,
`- "Foo ^7be4"`, before the escapes above are applied, and one in an attribute has its `^`
written as `\\u005e` in a JSON string. `write` adds the markers it is
given; `read` takes a body they have already been taken out of.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import date, datetime

from .ink import ERROR, WARNING, Problem, add_marker, quote_text, split_lines, unquote_text
from ..model import PRIORITIES, Node, Task

#: What one level of depth is indented by.
INDENT = "  "
#: What comes before a node's text on its line.
MARKER = "- "
#: The characters `read` accepts as a line's marker.
MARKERS = "-*+"
#: The checkbox of a task that is not done, and of one that is.
CHECKBOX = "[ ]"
CHECKBOX_DONE = "[x]"
#: Each checkbox `read` accepts, and whether it means done.
CHECKBOXES = {CHECKBOX: False, CHECKBOX_DONE: True, "[X]": True}
#: What separates a node's text, its attributes and its task's fields.
FIELD_SEPARATOR = "  "
#: The names of a task's fields, in the order `write` writes them.
FIELDS = ("due", "priority")
#: Starts the text of a line whose text would otherwise read as something else.
ESCAPE = "\\"

#: The last field of a task line: `name:value` at the end, after a space or at the start.
_LAST_FIELD = re.compile(r"(?:^|\s+)(" + "|".join(FIELDS) + r"):(\S+)$")
#: A word of a task's text that would read as a field once its backslashes are removed:
#: the field's name, any number of backslashes, then the colon.
_FIELD_LIKE = re.compile(r"^(" + "|".join(FIELDS) + r")(\\*):")
#: A due date as `write` writes it: a date, or a date and a time to the minute.
_DUE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?$")

#: A JSON string, as far as its quotes go.
_STRING = r'"(?:[^"\\]|\\.)*"'
#: An attribute's name that needs no quotes.
_BARE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
#: What a value without quotes is made of: anything but the characters that need them.
_BARE_VALUE = re.compile(r'[^,{}"\\\x00-\x1f\x7f-\x9f]+')
#: One `name: value` of a group of attributes, and the comma or closing brace after it.
_PAIR = re.compile(
    rf"[ \t]*({_BARE_NAME.pattern}|{_STRING})[ \t]*:[ \t]*({_STRING}|{_BARE_VALUE.pattern})[ \t]*([,}}])"
)
#: The start of a group of attributes, or of one escaped: a brace with any number of
#: backslashes before it, after a space or a tab or at the start of the text.
_GROUP_START = re.compile(r"(?:^|(?<=[ \t]))(\\*)\{")


def is_due_date(value: str) -> bool:
    """Whether `value` is a due date as a task field holds it: an existing date written
    `YYYY-MM-DD`, or a date and time written `YYYY-MM-DDTHH:MM`."""
    if not _DUE.match(value):
        return False
    try:
        if "T" in value:
            datetime.fromisoformat(value)
        else:
            date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _split_line(line: str) -> tuple[str, bool, str]:
    """A line's leading whitespace, whether it has a marker, and its text.

    A marker is one of `MARKERS` followed by a space, or one of them alone on the line —
    which is how an editor that trims trailing spaces leaves a node with empty text,
    written as `- `. Anything else is all text, with no marker.
    """
    stripped = line.lstrip(" \t")
    indentation = line[: len(line) - len(stripped)]
    content = stripped.rstrip()
    if content and content[0] in MARKERS and (len(content) == 1 or content[1] == " "):
        return indentation, True, content[1:].strip()
    return indentation, False, content


def _split_checkbox(text: str) -> tuple[bool | None, str]:
    """Whether `text` starts with a checkbox meaning done (`True`) or not done (`False`),
    or `None` if it has none; and the rest of `text` after the checkbox.

    A checkbox counts only when the text ends right after it or a space follows it, so
    `[x]y` is text.
    """
    for box, done in CHECKBOXES.items():
        if text == box or text.startswith(box + " "):
            return done, text[len(box) :].strip()
    return None, text


def _change_trailing_fields(text: str, change: Callable[[re.Match[str]], str]) -> str:
    """`text` with `change` applied to the field-like start (`_FIELD_LIKE`) of each word at its
    end that has one, back to the first word that has none. Words are separated by the same
    characters as in `_LAST_FIELD`, which the text keeps as they are."""
    parts = re.split(r"(\s+)", text)  # words at even indexes, what separates them at odd ones
    for index in range(len(parts) - 1, -1, -2):
        if not _FIELD_LIKE.match(parts[index]):
            break
        parts[index] = _FIELD_LIKE.sub(change, parts[index], count=1)
    return "".join(parts)


def _escape_task_text(text: str) -> str:
    """`text` with one more backslash before the colon of each word at its end that would
    otherwise read as a field."""
    return _change_trailing_fields(text, lambda match: f"{match[1]}{match[2]}{ESCAPE}:")


def _unescape_task_text(text: str) -> str:
    """`text` with one backslash removed before the colon of each word at its end that
    `_escape_task_text` would have escaped, where there is one to remove."""
    return _change_trailing_fields(text, lambda match: f"{match[1]}{match[2][1:]}:")


def _read_string(written: str) -> str | None:
    """The name or value `written` in a group of attributes, as a JSON string or as it is;
    `None` if it is not a valid one, or cannot be written in a file as UTF-8."""
    if not written.startswith('"'):
        return written.strip() or None
    try:
        value = json.loads(written, strict=False)
        value.encode("utf-8")
    except ValueError:  # `UnicodeEncodeError`, for half of a surrogate pair, is one too
        return None
    return value


def _read_pairs(text: str, start: int) -> list[tuple[str, str]] | None:
    """The names and values of the group of attributes whose first one is at `start` in
    `text` and whose closing brace ends `text`; `None` if there is no such group."""
    pairs = []
    while (match := _PAIR.match(text, start)) is not None:
        name, value = _read_string(match[1]), _read_string(match[2])
        if name is None or value is None:
            return None
        pairs.append((name, value))
        start = match.end()
        if match[3] == "}":
            return pairs if start == len(text) else None
    return None


def _find_group(text: str) -> tuple[re.Match[str], list[tuple[str, str]]] | None:
    """The group of attributes that ends `text`, escaped or not: where it starts, as a match
    of `_GROUP_START`, and its names and values. `None` if `text` does not end with one.

    Only one place can be its start: a brace inside a group is in a JSON string, so that read
    from there, the quotes up to the end of `text` do not pair up.
    """
    if not text.endswith("}"):
        return None
    for start in _GROUP_START.finditer(text):
        pairs = _read_pairs(text, start.end())
        if pairs is not None:
            return start, pairs
    return None


def _take_group(text: str, number: int, problems: list[Problem]) -> tuple[str, dict[str, str]]:
    """`text` without the group of attributes that ends it, and those attributes; `text` as it
    is, and none, if it ends with no group, or with one that is escaped or names an attribute
    twice."""
    found = _find_group(text)
    if found is None or found[0][1]:
        return text, {}
    start, pairs = found
    attributes = dict(pairs)
    if len(attributes) < len(pairs):
        names = [name for name, _ in pairs]
        twice = next(name for name in names if names.count(name) > 1)
        problems.append(Problem(number, WARNING, f"the attribute {twice!r} is given twice; the braces are read as text"))
        return text, {}
    return text[: start.start()].rstrip(), attributes


def _escape_group(text: str) -> str:
    """`text` with one more backslash before the brace of the group that ends it, if any."""
    found = _find_group(text)
    return text if found is None else text[: found[0].start()] + ESCAPE + text[found[0].start() :]


def _unescape_group(text: str) -> str:
    """`text` with one backslash removed before the brace of the group that ends it, if there
    is one to remove."""
    found = _find_group(text)
    return text if found is None or not found[0][1] else text[: found[0].start()] + text[found[0].start() + 1 :]


def _write_string(value: str, bare: re.Pattern[str]) -> str:
    """`value`, a name or a value of an attribute, as it is written in a group: as it is if it
    matches `bare` and reads back the same, otherwise as a JSON string.

    A word that looks like a marker is written with an escape for its `^`. Quotes alone would
    not hide it: if the node's text has an unpaired double quote, they pair up with that one.
    """
    marker_like = quote_text(value) != value
    if bare.fullmatch(value) and value == value.strip() and not marker_like:
        return value
    written = json.dumps(value, ensure_ascii=False)
    return written.replace("^", "\\u005e") if marker_like else written


def _write_group(attributes: Mapping[str, str]) -> str:
    """`attributes` as a group in braces."""
    pairs = (
        f"{_write_string(name, _BARE_NAME)}: {_write_string(value, _BARE_VALUE)}"
        for name, value in attributes.items()
    )
    return "{" + ", ".join(pairs) + "}"


def _field_problem(name: str, value: str, found: dict[str, str]) -> str | None:
    """Why field `name:value` cannot be read as one, given the fields already found after
    it on the same line; `None` if it can."""
    if name in found:
        return f"{name}: is given twice; the first is read as text"
    if name == "due" and not is_due_date(value):
        return f"due:{value} is not a date written YYYY-MM-DD or YYYY-MM-DDTHH:MM; read as text"
    if name == "priority" and value not in PRIORITIES:
        return f"priority:{value} is not one of {', '.join(PRIORITIES)}; read as text"
    return None


def _read_task(done: bool, rest: str, number: int, problems: list[Problem]) -> Node:
    """The node of a task line, from what follows its checkbox.

    A group of attributes at the end is taken first, since a value in it can look like a
    field. Fields are taken from the end of `rest` one at a time, until a word is not a field or
    is not a valid one; that word, and everything before it, is the text, less a group of
    attributes at its end if there was none after the fields.
    """
    rest, attributes = _take_group(rest, number, problems)
    found: dict[str, str] = {}
    while (match := _LAST_FIELD.search(rest)) is not None:
        name, value = match[1], match[2]
        problem = _field_problem(name, value, found)
        if problem is not None:
            problems.append(Problem(number, WARNING, problem))
            break
        found[name] = value
        rest = rest[: match.start()]
    rest = rest.strip()
    if found and not attributes:
        rest, attributes = _take_group(rest, number, problems)
    task = Task(done=done, due=found.get("due"), priority=found.get("priority"))
    return Node(text=_unescape_task_text(_unescape_group(rest)), task=task, attributes=attributes)


def _read_node(content: str, number: int, is_root: bool, problems: list[Problem]) -> Node:
    """The node a line's `content`, after its marker, describes."""
    done, rest = _split_checkbox(content)
    if done is not None and not is_root:
        return _read_task(done, rest, number, problems)
    if done is not None:
        problems.append(Problem(number, WARNING, "the root cannot be a task; its checkbox is read as text"))
    content, attributes = _take_group(content, number, problems)
    text = _unescape_group(content)
    return Node(text=text[1:] if text.startswith(ESCAPE) else text, attributes=attributes)


def read(text: str, quoted: bool = False) -> tuple[Node | None, list[Problem]]:
    """The tree in body `text`, and every problem found reading it. `quoted` says that texts
    that look like they hold a marker are in double quotes, as in a file with markers.

    Problems are numbered by line within `text`, from 1. Returns `None` for the tree only
    when `text` has no non-blank line at all.
    """
    lines = [(number, line) for number, line in enumerate(split_lines(text), start=1) if line.strip()]
    if not lines:
        return None, [Problem(1, ERROR, "the body is empty: there is no root node")]

    problems: list[Problem] = []
    open_nodes: list[tuple[int, Node]] = []  # (indentation, node), root first
    indent_kinds: set[str] = set()  # which of " " and "\t" the indentation has used so far

    for number, line in lines:
        indentation, has_marker, content = _split_line(line)
        if not has_marker:
            problems.append(Problem(number, WARNING, "this line has no '-', '*' or '+' marker"))
        if len(indent_kinds) < 2 and len(indent_kinds | set(indentation)) == 2:
            problems.append(Problem(number, WARNING, "tabs and spaces are mixed in the indentation"))
        indent_kinds |= set(indentation)
        depth = len(indentation)
        node = _read_node(content, number, not open_nodes, problems)
        if quoted:
            node.text = unquote_text(node.text)

        if not open_nodes:
            open_nodes.append((depth, node))
            continue

        while len(open_nodes) > 1 and depth <= open_nodes[-1][0]:
            open_nodes.pop()
        parent_depth, parent = open_nodes[-1]
        if depth == parent_depth:  # only the root is open, and this line is level with it
            problems.append(
                Problem(number, ERROR, "a second top-level line; read as a child of the first")
            )
        elif depth < parent_depth:  # only the root is open, and this line is left of it
            problems.append(
                Problem(
                    number,
                    WARNING,
                    "indented less than the root; read as a child of the root",
                )
            )
        parent.children.append(node)
        open_nodes.append((depth, node))

    return open_nodes[0][1], problems


def line_content(node: Node, is_root: bool = False, quoted: bool = False) -> str:
    """What `write` puts after a node's bullet: its text, its attributes, and its
    task's checkbox and fields if it is a task, escaped so that `read`, given the same `quoted`, gives the
    same node back. The root is written without a task, since it cannot be one."""
    task = None if is_root else node.task
    text = quote_text(node.text) if quoted else node.text
    if task is None:
        escape = text.startswith(ESCAPE) or _split_checkbox(text)[0] is not None
        content = _escape_group(ESCAPE + text if escape else text)
        if not node.attributes:
            return content
        return content + (FIELD_SEPARATOR if content else "") + _write_group(node.attributes)
    content = CHECKBOX_DONE if task.done else CHECKBOX
    if text:
        content += " " + _escape_group(_escape_task_text(text))
    if node.attributes:
        content += FIELD_SEPARATOR + _write_group(node.attributes)
    values = {"due": task.due, "priority": task.priority}
    fields = [f"{name}:{values[name]}" for name in FIELDS if values[name]]
    if fields:
        content += FIELD_SEPARATOR + " ".join(fields)
    return content


def write(root: Node, markers: Mapping[Node, str] | None = None) -> str:
    """The tree under `root`, root included, as body text: one line per node, `\\n` line
    endings, a final newline. Folded nodes' children are written too: folding hides a
    branch from view, it does not remove it from the map.

    `markers` holds the marker of each node that has one. Without it, the body is that of a
    file without markers, where no text needs quotes."""
    lines: list[str] = []

    def emit(node: Node, depth: int) -> None:
        line = f"{INDENT * depth}{MARKER}{line_content(node, depth == 0, quoted=markers is not None)}"
        if markers is not None and node in markers:
            line = add_marker(line, markers[node])
        lines.append(line + "\n")
        for child in node.children:
            emit(child, depth + 1)

    emit(root, 0)
    return "".join(lines)
