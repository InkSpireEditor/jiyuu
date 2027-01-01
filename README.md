# jiyuu

A mind map viewer and editor, in the style of FreeMind and Freeplane, written in Python with
[Flet](https://flet.dev). It opens FreeMind/Freeplane `.mm` files and its own `.ink` files,
draws them with the root in the middle and branches growing to the left and right, and saves
every change as it is made.

![jiyuu showing docs/example.ink](docs/screenshot.png)

The map above is [`docs/example.ink`](docs/example.ink); after installing, open it with
`jiyuu docs/example.ink`.

jiyuu is part of the [InkSpireEditor](https://github.com/InkSpireEditor) projects. It is
tested on Linux only.

## Install

jiyuu needs [uv](https://docs.astral.sh/uv/), which also provides a suitable Python (3.12 or
newer) if the system has none. From a clone of this repository:

```bash
git clone https://github.com/InkSpireEditor/jiyuu.git
cd jiyuu
scripts/install.sh              # for the current user, in ~/.local/bin
scripts/install.sh --system     # or for every user, in /usr/local/bin (uses sudo)
scripts/install.sh --uninstall  # remove it again
```

The script installs jiyuu in an environment of its own, with its dependencies at the versions
recorded in `uv.lock`, and asks no questions. Running it again updates jiyuu from the clone.

Without a clone, `uv tool install git+https://github.com/InkSpireEditor/jiyuu` installs the
latest version, with its dependencies at the newest versions allowed by `pyproject.toml`.

jiyuu's window is drawn by Flet's desktop client, which is downloaded from Flet's GitHub
releases into `~/.flet/client` (about 40 MB once unpacked) once per user: by the script, for
a user install, and otherwise the first time a map is opened.

## Use

```bash
jiyuu path/to/map.ink                                # open a map; same as `jiyuu open …`
jiyuu path/to/map.mm --theme solarized-dark          # in another colour theme
jiyuu ink check path/to/map.ink                      # list problems; fails on an error
jiyuu ink hash path/to/map.ink 'Goals/TODO#2'        # print a node's id, found by its path
jiyuu ink maintenance path/to/map.ink                # update its ids after an edit by hand
jiyuu export --mm path/to/map.ink path/to/map.mm     # write a Freeplane .mm file
jiyuu task-sync path/to/map.ink                      # sync its tasks with taskwarrior
```

A file whose name is also a command's, such as `ink`, is opened with `jiyuu ./ink`.
`jiyuu` alone, or with a first argument that is neither a command nor an existing file,
prints the help.

The bundled themes are `tokyonight-night` (the default), `nord`, `nord-frost`, `nord-aurora`
and `solarized-dark`. `--theme` also takes the path of a theme file of your own, in the
format described in [`jiyuu/assets/themes/README.md`](jiyuu/assets/themes/README.md).

### Moving around

| Action | Does |
|---|---|
| Two-finger move, or click and drag | Pan |
| Ctrl + two-finger move up or down | Zoom, around the pointer |
| Arrow keys | Move the selection. On the right side, Right goes away from the root and Left towards it; on the left side, the reverse. Up and Down move between siblings |
| Click a node | Select it |
| Space | Fold or unfold the selected node |
| Click the circle beside a node | Fold or unfold its branch; a folded branch's circle shows how many nodes it hides |
| Ctrl+H | Hide the attributes of every node, or show them again; this is not saved in the map |
| Escape | Select the root, and go back to 100% with it in the middle of the window |

### Editing

| Key | Does |
|---|---|
| F2 | Edit the selected node's text |
| Typing a character | Replace the selected node's text, starting with that character |
| Enter, while editing text | Keep the text typed; clicking outside the text does the same |
| Escape, while editing text | Leave the node's text as it was |
| Insert or Tab | Add a child to the selected node, and edit its text |
| Enter | Add a sibling after the selected node, and edit its text |
| Delete | Delete the selected node and its branch |
| Ctrl + Up or Down | Move the selected node up or down among its siblings |
| Ctrl + the arrow towards the root | Move the selected node up one level; on a node directly under the root, move it to the root's other side |
| Ctrl+T | Make the selected node a task, with a due date and a priority, or change them; on a task, "Not a task" makes it a plain node again |
| Ctrl+D, or a click on a task's checkbox | Tick the task done, or untick it |
| Ctrl+E | Change the selected node's attributes: names and values of your choice, drawn after its text |
| Ctrl+Z | Undo the latest change, folds included |
| Ctrl+Y, Ctrl+Shift+Z | Redo |

### Saving

There is no Save command: every change, folds included, is saved 1.5 seconds after the last
one, to the `.ink` file the map was opened from.

A `.mm` file is never written to. Opening one writes a `.ink` copy beside it, and changes are
saved to that copy. If the copy already exists, it may hold changes made the last time the
`.mm` was opened, so it is left untouched, and at the first change the window asks for the
name of a new file instead.

If another program changes the file while the map is open, the window reads it again within
about a second, if it has no unsaved change and no text, task or attributes dialog is open; the node
selected stays selected. Otherwise a banner appears, and nothing more is saved until you
choose to reload the file, dropping the window's unsaved changes, or to keep the window's
version, writing it over the file.

The File menu above the map exports it as a Freeplane `.mm` file, to a new file whose name
you type; an existing file is never written over. `jiyuu export` does the same from the
command line, and replaces an existing file only with `--overwrite`.

## Tasks and taskwarrior

A node becomes a task with Ctrl+T, which also sets its due date and its priority (H, M or
L). The due date is typed as `2026-10-25` or `2026-10-25T14:00`, or as anything
[taskwarrior](https://taskwarrior.org) understands, such as `tomorrow`, `friday` or `eow`,
which is turned into a date when the dialog is saved. Ctrl+D, or a click on the checkbox,
ticks a task done.

Each task is kept as a task in taskwarrior 2.6 or later, so that `task` and taskwarrior-tui
list it. Its project is the map's file name followed by the nodes above the task, the root
left out, joined with dots: a task under `Goals`, under `Risks`, in `map.ink` has the project
`map.Goals.Risks`. Taskwarrior reads each dot as a subproject, so `task project:map list`
lists every task of `map.ink`, `task project:map.Goals list` the tasks under `Goals`, and
`task projects` prints the map's branches with their task counts. A dot in a node's text is
written as `_` in the project (a node `v1.2 plan` gives `map.v1_2 plan`), so that it does
not make one more level; the node itself keeps its dot. Each task also records the map's
full path in an attribute `jiyuumap`. An open
window syncs its map with taskwarrior after each save and every minute;
`jiyuu task-sync map.ink` does the same for a map that is not open, and can be run from
cron:

```
*/10 * * * * jiyuu task-sync /home/me/maps/map.ink
```

What a sync does:

| Change | In the other place |
|---|---|
| A node made a task | The task is created in taskwarrior |
| A task's text, due date or priority changed in the map | Changed in taskwarrior |
| The same changed in taskwarrior (`task modify`, taskwarrior-tui) | Changed in the map |
| Changed in both since the last sync | The later change is kept |
| Ticked done in the map | Completed in taskwarrior, as `task done` |
| Completed in taskwarrior | Ticked done in the map, drawn greyed and struck through |
| Unticked in either | Pending again in the other |
| A task node deleted in the map, or made a plain node | Deleted in taskwarrior, as `task delete` |
| Deleted in taskwarrior | The node, and its branch, deleted from the map |

A sync changes only what the map sets in a task: its description, status, due date, priority,
project and `jiyuumap`. Tags, annotations and anything else added in taskwarrior are kept. A
project changed in taskwarrior is set back from the map at the next sync; moving or renaming
a node in the map changes the project of every task below it. A task created in taskwarrior
is not added to any map.

A task that taskwarrior finds urgent is drawn in red: one whose urgency is at least 9, the
urgency taskwarrior gives a task due today with no priority, or the value set with
`task config jiyuu.urgent 12`. The window reads that value when it opens.

A task is matched to its taskwarrior task through the `nodes` section of the map's file (see
below), so renaming or moving it keeps the same task, whether in the window, in taskwarrior or
in a text editor. A task whose line was deleted in a text editor is not deleted in
taskwarrior straight away: the window asks whether to delete it there or to keep it.

## The `.ink` format

An `.ink` map is plain text, readable and editable in any text editor: a `meta` section, the
tree as an indented list, then a `nodes` section recording which side of the root each branch
is drawn on, which nodes are folded, and which taskwarrior task each task is kept in.

```
===== ink:meta
kind: mindmap
markers: true
===== ink:body
- Project
  - Goals ^7be4
    - Foo
    - Bar
  - Risks ^32a2
===== ink:nodes
"7be48fc73f0ebe9c": {side: "right", folded: "true"}
"32a21dfedf2cf99c": {side: "left"}
```

A node can be a task. Its line then starts with a checkbox, as in a Markdown task list, and
can end with a due date and a priority, two spaces after the text:

```
  - Goals
    - [ ] Foo  due:2026-10-25 priority:H
    - [x] Bar
```

`[ ]` is a task not done, `[x]` one that is done, drawn greyed and struck through. In the
window, a task is drawn with ☐ or ☑ before its text, and its due date and priority after it:
`☐ Foo · 2026-10-25 · H`. `due:`
takes a date, `2026-10-25`, or a date and a time, `2026-10-25T14:00`; `priority:` takes `H`,
`M` or `L`. Either can be left out. A node that is not a task, but whose text starts with
`[ ]`, `[x]` or a backslash, is written with a backslash in front: `- \[ ] not a task`. On a
task's line, words at the end of the text that start with `due:` or `priority:` are written
with a backslash before the colon, `due\:soon`, so that they are not read as fields. The
root cannot be a task.

Any node can have named attributes, in braces after its text and before a task's due date and
priority:

```
- Project  {owner: Jane Doe}
  - Foo  {status: draft, cost: 12, labels: first second}
  - [ ] Bar  {note: "one, two", "full name": Jane Doe}  due:2026-10-25 priority:H
```

Names and values are text, and jiyuu gives them no meaning. A name that is not made of letters
without accents, digits, `_` and `-`, starting with a letter, goes in double quotes. So does a
value that is empty, or holds a comma, a brace, a double quote or a backslash; inside the
quotes, a double quote or a backslash has a backslash before it. Changing an attribute in a
text editor does not change the node's id. Braces that do not hold such a list, as in
`Foo {bar}`, are part of the text, and a text that does end like one is written with a
backslash, `- Foo \{a: b}`. A file from an earlier version in which a text ends this way is now
read as having attributes.

A map can colour its nodes by their attributes, with rules under `colors` in its `ink:meta`:
for an attribute, a colour for each value.

```
===== ink:meta
kind: mindmap
colors:
  status: {blocked: red, draft: orange, ready: green}
  owner: {Jane Doe: blue}
```

The colours are `red`, `orange`, `yellow`, `green`, `blue` and `purple`, and each theme has its
own shade of them. Names and values must match exactly, and a value is compared whole. If
several rules match a node, the attribute listed first decides. A rule colours that node and
not its children; the selected node, done tasks and urgent tasks keep their own colours. The
rules are written in a text editor, and an open window applies them when it reads the file
again. A name or value such as `12`, `true` or `2026-10-25` must be in double quotes there.
`jiyuu ink check` reports a rule that cannot be used, and the others still apply.

Each `nodes` line is keyed by an id computed from the node's text and the text of the nodes
above it. Renaming or moving a node in a text editor changes its id, so the line of each node
that has one ends with a marker, `^7be4`: the start of its id when the file was saved. In a
text editor:

- Leave the marker at the end of the line, and change anything before it: the node stays
  folded, on its side, and linked to its taskwarrior task. The marker can move with its line.
- Type nothing after it. A file with text after a marker is not opened, and the line is named.
- A new line needs no marker. Erase it from a line you copied.
- A text that itself holds a word like `^7be4` goes in double quotes: `- "Foo ^7be4"`.

jiyuu computes the ids and markers again when it saves the map. `jiyuu ink maintenance
map.ink` does it without opening the window. Files saved by earlier versions have no markers;
they open as they did, and get them at the next save. That save drops the comments in the
`meta` section, if there are any. With `markers: false` there, a file never gets markers.

`.ink` is a general format for plain text in named sections, read and written by the
[inkfile](https://github.com/InkSpireEditor/inkfile) library and described in its
[`docs/ink_format.md`](https://github.com/InkSpireEditor/inkfile/blob/main/docs/ink_format.md).
jiyuu adds three things to it: `kind: mindmap` in the `meta` section, which tells a map apart
from other `.ink` files; the indented list in the `body` section; and the `nodes` section.
Other keys and sections are kept as they are. The `meta` section also keeps its comments and
layout, unless jiyuu has to add a missing `kind` or `markers` to it.

## Use from Python

Another program can read, build and write maps with these, which do not need the window's
library (Flet) to be imported:

- `jiyuu.model`: `MindMap`, `Node`, `walk`, `path_of`;
- `jiyuu.formats`: `read_map`, `write_text_atomically`, and `mapfile.dump`.

```python
from pathlib import Path

from jiyuu.formats import mapfile, read_map, write_text_atomically
from jiyuu.model import MindMap, Node, walk

root = Node("Project", children=[Node("Foo", attributes={"status": "draft"})])
write_text_atomically(Path("map.ink"), mapfile.dump(MindMap(root=root)))

mindmap, problems = read_map(Path("map.ink"))
if mindmap is None:
    raise ValueError(problems)
nodes = list(walk(mindmap.root))
print([node.text for node in nodes], nodes[0].attributes["status"])
```

jiyuu ships type annotations (`py.typed`).

## Limitations

- Zooming needs a trackpad: hold Ctrl and move two fingers up or down. There is no zoom by
  mouse wheel or by keyboard yet.
- Maps are opened from the command line only. Flet's file picker needs Zenity on Linux, so
  there is no Open dialog, and the name of a file to export to or save as is typed.
- jiyuu receives the key pressed, not the character it types. The character that starts
  editing a node's text is worked out from the key's name and Shift: it is right for
  letters, and can be wrong for a key whose shifted character differs from its name, such as
  the digit row of an AZERTY keyboard. Every character after it is typed normally.
- Node text is one line. Notes, icons, links and styles from Freeplane maps are not read,
  and so are not written back by an export. Attributes are, each value as text; of several
  attributes with the same name on a node, only the first is read. An export does not hold the
  rules that colour nodes by their attributes.

## Development

```bash
uv sync
uv run jiyuu path/to/map.ink
uv run pytest
uv run pylint --rcfile=.github/workflows/pylintrc --fail-under=9.5 jiyuu
uv run ty check
```

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE). The bundled font and the colour themes' palettes
come with licences of their own: see
[`jiyuu/assets/DejaVuSans-LICENSE.txt`](jiyuu/assets/DejaVuSans-LICENSE.txt) and
[`jiyuu/assets/themes/README.md`](jiyuu/assets/themes/README.md).
