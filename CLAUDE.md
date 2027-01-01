# CLAUDE.md

Guidance for Claude Code working in this repository.

## What jiyuu is

A desktop mindmap viewer and editor, similar to FreeMind and Freeplane, written in Python
with Flet. It opens Freeplane `.mm` maps and stores its own maps as `.ink` files. Each
module's docstring holds its design. Up to version 1.2 jiyuu was built from a step-by-step
plan, `ROADMAP.md`, which older commit messages refer to ("step 29"); it is no longer in the
tree, and `git show v1.2:ROADMAP.md` prints it.

## Writing style

The user's global `~/.claude/CLAUDE.md` sets writing-style rules — write literally, name
things concretely, no figurative language, no invented shorthand. Those rules apply here to
code comments, commit messages and documentation exactly as they do everywhere else; they are
not repeated in full in this file.

## Session workflow

- A change is not finished while any of these three checks fails. Run all three, and report
  their result — pass or fail, and pylint's score:

  ```bash
  uv run pytest
  uv run pylint --rcfile=.github/workflows/pylintrc --fail-under=9.5 jiyuu
  uv run ty check
  ```
  If one fails, report the failure, fix it, and re-run all three.
- Once all three pass, `git add` the result.
- **Never run `git commit`.** Stage the files, then propose a commit message for the user —
  the user commits every change in this repository, without exception. If asked to commit
  anyway, stage the change and restate this rule rather than committing.
- Work that is planned and not done goes in an issue at
  https://github.com/InkSpireEditor/jiyuu/issues, not in a file here. Create one only when
  the user asks.
- Explain a design choice where a reader of the code needs it: in the docstring or comment of
  the code it concerns, in the terms of "Documentation standard" below.
- When a change affects what the window shows, let the user try it there before calling it
  finished.

## Rules every change keeps

- Modules outside `jiyuu/ui/` never import `flet` (`tests/test_no_flet_import.py`).
- Reading never drops a node's text. What is not understood is reported as a problem, not
  raised.
- A file jiyuu writes reads back as the same map.
- A `.mm` file is only written by an export, to a path the user chose.
- Autosave never overwrites a file that changed on disk since jiyuu last read or wrote it.
- Writes are atomic (`jiyuu.formats.write_text_atomically`).
- Tests never read or write the user's own taskwarrior data (`tests/conftest.py`).

## Documentation standard

Every module, class and function gets a docstring; a non-obvious line gets a comment. All of
it is written for a reader who has only the code and its own shipped docs in front of them —
someone outside this repository's history, who has never seen this file.

- Describe what the code does and, where it is not obvious from the name, why — grounded in
  the file format, the library, or the problem being solved, never in this project's own
  planning. "Quoted because an all-digit key would otherwise read back as a YAML integer" is
  fine; "quoted per step 9 of the plan" or "because the user asked for it" is not.
- A reference to something outside this repository is fine only if a reader could actually
  find and check it themselves — a published specification, a library's own public
  documentation, a public project's own docs, named together with a real link. inkspire-api
  (https://github.com/InkSpireEditor/inkspire-api) is public and qualifies on that basis, as
  does any other public repository of the author's — but always with the link, never assumed
  as something the reader already knows. A genuinely private or unpublished project would not
  qualify, since the reader would have no way to reach it; there is no such project referenced
  in this codebase today.
- A reference to a past plan, a commit message or a past conversation is not fine either —
  none of that ships with the code.
- This applies to `README.md` and any other documentation meant to describe jiyuu itself, not
  only to code comments and docstrings. This file is the exception: it is read only by this
  project's own contributors.

## Privacy: real mindmap content

During a coding session the user may open real Freeplane/FreeMind or `.ink` maps of their
own, to check that a reader or the viewer handles them correctly. **Their content — node
text, file names, any attribute value — must never reach anything that gets committed**: not
a fixture, not a test, not a code comment or docstring, not a commit message, not this file,
not an issue, not a note written down anywhere in the repository.

- Open the user's own files from outside the repository — their existing location on disk,
  or a path under `/tmp` for the session — never by copying them into `tests/data/` or any
  other path inside the working tree, even temporarily and even if later `.gitignore`d: a
  gitignored file can still be swept in by an overly broad `git add`.
- If a real file exposes a bug, reproduce it with a new fixture built from placeholder text
  (`Project`, `Goals`, `Foo`, ...) that triggers the same code path, and describe the bug in
  terms of that placeholder fixture. Do not quote, paraphrase, or describe the real file's
  content to explain the bug — describe the shape of the problem instead (e.g. "a `<node>`
  with no `TEXT` and no `richcontent`").
- Before staging a change, check `git status` for anything under a path the user pointed
  jiyuu at for manual testing. If it is unclear whether a file is a repository fixture or one
  of the user's own maps, ask before adding it.

## Commands

```bash
uv sync
uv run jiyuu ...
uv run pytest
uv run pylint --rcfile=.github/workflows/pylintrc --fail-under=9.5 jiyuu
uv run ty check
```

## Layout

- `jiyuu/` — the core model, layout, navigation, editing and format modules. None of these
  import `flet`.
- `jiyuu/formats/` — jiyuu's use of the `.ink` format, `.mm` reading/writing, markdown export.
- `jiyuu/ui/` — the only place `flet` is imported.
- `jiyuu/assets/` — the bundled font and the colour themes (`themes/*.yaml`). Every colour
  drawn comes from a theme file; none is written as a constant in UI code.
- `tests/`, `tests/data/` — fixtures and hand-written test vectors.

## `.ink` format

The format is that of the inkfile library (https://github.com/InkSpireEditor/inkfile), a
separate public project of the author's, pinned to a tag in `pyproject.toml`. Its
`docs/ink_format.md` describes the grammar. `jiyuu/formats/ink.py` is the only module that
takes the format from it, and adds what is jiyuu's own: the `nodes` section and the `kind`
key. (`jiyuu/model.py` also imports `short_hash`.)

- A change to the grammar, to how a header is read or checked in general, or to sections
  keyed by hash belongs in inkfile, which must stay generic: nothing about maps goes there.
  Releasing one takes a new tag there, then the new tag in `pyproject.toml` and `uv lock`.
- The end of a body line can hold a marker (`^7be4`), which finds the node's `ink:nodes` entry
  after an edit by hand. Its syntax and matching are inkfile's; what has an entry, and so a
  marker, is `mapfile.py`'s. Nothing about markers is stored on `Node`.
- Split a file's text into lines with `ink.split_lines`, never `str.splitlines`, which also
  ends lines at characters the format does not.

## Fixtures and test data

Fixtures and examples use placeholder text only (`Project`, `Goals`, `Foo`, `Jane Doe` — not
invented "realistic" names). See "Privacy: real mindmap content" above for how the user's own
maps are handled during manual testing.
