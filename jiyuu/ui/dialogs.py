"""Dialogs in the window's theme: one asking for the name of a new file, one making a node a
task or changing its task, and one changing a node's attributes.

Flet's own file picker needs Zenity on Linux, which is not always installed, so a file name
is typed instead, into a field prefilled with a suggestion. The file goes in a folder fixed
by whoever opens the dialog; a name typed with folders in it is taken relative to that
folder.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from ..formats.body import is_due_date
from ..model import PRIORITIES, Task
from ..theme import Theme

#: The priority dropdown's option for a task with no priority. Not one of `PRIORITIES`.
NO_PRIORITY = "none"
#: The label of each priority in the dropdown.
PRIORITY_LABELS = {NO_PRIORITY: "None", "H": "H (high)", "M": "M (medium)", "L": "L (low)"}
#: The width of the attributes dialog's content, in logical pixels.
ATTRIBUTES_WIDTH = 480.0


class _Dialog:
    """What every dialog here does: open, and close once, calling `on_closed` whichever way
    it closes. A subclass makes `dialog`."""

    dialog: ft.AlertDialog

    def __init__(self, page: ft.Page, on_closed: Callable[[], None]) -> None:
        self.page = page
        self.on_closed = on_closed
        self.open = False

    def show(self) -> None:
        """Opens the dialog."""
        self.open = True
        self.page.show_dialog(self.dialog)

    def _cancel(self, _event: ft.Event) -> None:
        self._close()

    def _close(self) -> None:
        if not self.open:
            return
        self.open = False
        self.page.pop_dialog()
        self.on_closed()

    def _on_dismiss(self, _event: ft.Event) -> None:
        # Closing the dialog through `_close` dismisses it too; only a dismissal that did
        # not come from `_close` still has anything to do.
        if self.open:
            self.open = False
            self.on_closed()


class FileNameDialog(_Dialog):
    """A modal dialog asking for a file name in `folder`, ending in `suffix`.

    `suffix` is added to a name typed without it. `on_chosen` is called with the file's
    path once a name is confirmed, and returns `None` if it used the file, which closes the
    dialog, or a message saying why not, shown under the field while the dialog stays open.
    `on_closed` is called once the dialog closes, whichever way. Without `cancellable`,
    the only way out is to choose a name.
    """

    def __init__(
        self,
        page: ft.Page,
        theme: Theme,
        *,
        title: str,
        message: str,
        folder: Path,
        suggestion: str,
        suffix: str,
        action: str,
        on_chosen: Callable[[Path], str | None],
        on_closed: Callable[[], None],
        cancellable: bool,
    ) -> None:
        super().__init__(page, on_closed)
        self.folder = folder
        self.suffix = suffix
        self.on_chosen = on_chosen
        colors = theme.root
        self.field = ft.TextField(
            value=suggestion,
            autofocus=True,
            color=colors.text,
            cursor_color=colors.text,
            border_color=theme.edge,
            on_submit=self._choose,
        )
        actions: list[ft.Control] = [
            ft.TextButton(content=ft.Text(action, color=colors.text), on_click=self._choose)
        ]
        if cancellable:
            actions.append(ft.TextButton(content=ft.Text("Cancel", color=colors.text), on_click=self._cancel))
        self.dialog = ft.AlertDialog(
            modal=True,
            bgcolor=colors.background,
            title=ft.Text(title, color=colors.text),
            content=ft.Column(tight=True, controls=[ft.Text(message, color=colors.text), self.field]),
            actions=actions,
            on_dismiss=self._on_dismiss,
        )

    def path(self) -> Path | None:
        """The file named in the field, in `folder`, with `suffix` added if it was not
        typed; `None` while the field is blank."""
        name = (self.field.value or "").strip()
        if not name:
            return None
        path = Path(name)
        if path.suffix != self.suffix:
            path = path.with_name(path.name + self.suffix)
        return self.folder / path

    def _choose(self, _event: ft.Event) -> None:
        path = self.path()
        if path is None:
            return
        error = self.on_chosen(path)
        if error is not None:
            self.field.error = error
            self.page.update(self.field)
            return
        self._close()


class TaskDialog(_Dialog):
    """A modal dialog setting a node's due date and priority, which makes the node a task if
    it is not one yet.

    `task` is the node's task, or `None` for a plain node. Save calls `on_chosen` with the
    task the fields describe, done or not as `task` was; "Not a task", shown only when
    `task` is set, calls it with `None`. The due date typed is turned into one by
    `resolve_due` on Save, which returns `None` for a value it cannot read: the field then
    shows an error, and the dialog stays open. By default only a date written `YYYY-MM-DD`
    or `YYYY-MM-DDTHH:MM` is read. `on_closed` is called once the dialog closes, whichever
    way, Cancel included.
    """

    def __init__(
        self,
        page: ft.Page,
        theme: Theme,
        *,
        text: str,
        task: Task | None,
        on_chosen: Callable[[Task | None], None],
        on_closed: Callable[[], None],
        resolve_due: Callable[[str], str | None] = lambda value: value if is_due_date(value) else None,
        due_hint: str = "YYYY-MM-DD or YYYY-MM-DDTHH:MM",
    ) -> None:
        super().__init__(page, on_closed)
        self.task = task
        self.resolve_due = resolve_due
        self.due_hint = due_hint
        self.on_chosen = on_chosen
        colors = theme.root
        self.due = ft.TextField(
            label="Due",
            label_style=ft.TextStyle(color=colors.text),
            helper=ft.Text(f"{due_hint}; empty for none", color=colors.text, size=12),
            value=task.due if task is not None and task.due else "",
            autofocus=True,
            color=colors.text,
            cursor_color=colors.text,
            border_color=theme.edge,
            on_submit=self._save,
        )
        self.priority = ft.Dropdown(
            label="Priority",
            label_style=ft.TextStyle(color=colors.text),
            value=task.priority if task is not None and task.priority else NO_PRIORITY,
            options=[ft.DropdownOption(key=key, text=label) for key, label in PRIORITY_LABELS.items()],
            color=colors.text,
            border_color=theme.edge,
        )
        actions: list[ft.Control] = [ft.TextButton(content=ft.Text("Save", color=colors.text), on_click=self._save)]
        if task is not None:
            actions.append(ft.TextButton(content=ft.Text("Not a task", color=colors.text), on_click=self._unset))
        actions.append(ft.TextButton(content=ft.Text("Cancel", color=colors.text), on_click=self._cancel))
        self.dialog = ft.AlertDialog(
            modal=True,
            bgcolor=colors.background,
            title=ft.Text("Task" if task is not None else "Make a task", color=colors.text),
            content=ft.Column(
                tight=True,
                controls=[ft.Text(text, color=colors.text), self.due, self.priority],
            ),
            actions=actions,
            on_dismiss=self._on_dismiss,
        )

    def chosen_task(self) -> Task | None:
        """The task the fields describe, or `None` while the due date cannot be read."""
        typed = (self.due.value or "").strip()
        due = self.resolve_due(typed) if typed else None
        if typed and due is None:
            return None
        priority = self.priority.value if self.priority.value in PRIORITIES else None
        done = self.task is not None and self.task.done
        return Task(done=done, due=due, priority=priority)

    def _save(self, _event: ft.Event) -> None:
        task = self.chosen_task()
        if task is None:
            self.due.error = f"not a date: {self.due_hint}"
            self.page.update(self.due)
            return
        self.on_chosen(task)
        self._close()

    def _unset(self, _event: ft.Event) -> None:
        self.on_chosen(None)
        self._close()


@dataclass(eq=False)
class AttributeRow:
    """One attribute in an `AttributesDialog`: its two fields, the row they are in, and the
    name and value they were opened with, both empty for a row added since."""

    name: ft.TextField
    value: ft.TextField
    row: ft.Row
    original: tuple[str, str]


class AttributesDialog(_Dialog):
    """A modal dialog changing a node's named attributes, one row of two fields for each.

    Save calls `on_chosen` with the attributes the rows describe, in order. A row left with
    both fields empty is not counted. An empty name, a name used twice or a line break is
    refused: the field shows why, and the dialog stays open. Spaces around what is typed are
    dropped; a name or value left as it was is kept exactly. "Add" adds a row, and the cross
    at the end of a row removes it. `on_closed` is called once the dialog closes, whichever
    way, Cancel included.
    """

    def __init__(
        self,
        page: ft.Page,
        theme: Theme,
        *,
        text: str,
        attributes: Mapping[str, str],
        on_chosen: Callable[[dict[str, str]], None],
        on_closed: Callable[[], None],
    ) -> None:
        super().__init__(page, on_closed)
        self.theme = theme
        self.on_chosen = on_chosen
        colors = theme.root
        self.rows = [self._make_row(name, value) for name, value in attributes.items()] or [self._make_row("", "")]
        self.rows[0].name.autofocus = True
        self.list = ft.Column(tight=True, controls=[row.row for row in self.rows])
        self.dialog = ft.AlertDialog(
            modal=True,
            bgcolor=colors.background,
            title=ft.Text("Attributes", color=colors.text),
            scrollable=True,
            content=ft.Column(
                tight=True,
                width=ATTRIBUTES_WIDTH,
                controls=[ft.Text(text, color=colors.text), self.list],
            ),
            actions=[
                ft.TextButton(content=ft.Text(label, color=colors.text), on_click=action)
                for label, action in (("Add", self._add), ("Save", self._save), ("Cancel", self._cancel))
            ],
            on_dismiss=self._on_dismiss,
        )

    def _make_row(self, name: str, value: str) -> AttributeRow:
        """A row holding `name` and `value`."""
        colors = self.theme.root

        def field(label: str, text: str, expand: int) -> ft.TextField:
            return ft.TextField(
                label=label,
                label_style=ft.TextStyle(color=colors.text),
                value=text,
                expand=expand,
                color=colors.text,
                cursor_color=colors.text,
                border_color=self.theme.edge,
                on_submit=self._save,
            )

        fields = field("Name", name, 2), field("Value", value, 3)
        cross = ft.IconButton(icon=ft.Icons.CLOSE, icon_color=colors.text, tooltip="Remove")
        row = AttributeRow(*fields, ft.Row(controls=[*fields, cross], vertical_alignment=ft.CrossAxisAlignment.START), (name, value))
        cross.on_click = lambda _event: self.remove(row)
        return row

    def _add(self, _event: ft.Event) -> None:
        row = self._make_row("", "")
        self.rows.append(row)
        self._show_rows()
        self.page.run_task(self._focus, row)

    async def _focus(self, row: AttributeRow) -> None:
        """Gives `row`'s name the keyboard, unless the row is gone: Flet raises when asked to
        focus a field that is not on the page."""
        if self.open and row in self.rows:
            await row.name.focus()

    def remove(self, row: AttributeRow) -> None:
        """Takes `row` out of the dialog."""
        self.rows.remove(row)
        self._show_rows()

    def _show_rows(self) -> None:
        self.list.controls = [row.row for row in self.rows]
        self.page.update(self.list)

    def chosen_attributes(self) -> dict[str, str] | None:
        """The attributes the rows describe, or `None` if one is refused; sets the error
        shown under each field, or clears it."""
        chosen: dict[str, str] = {}
        refused = False
        for row in self.rows:
            row.name.error = row.value.error = None
            typed = row.name.value or "", row.value.value or ""
            name, value = (
                new if new == old else new.strip() for new, old in zip(typed, row.original, strict=True)
            )
            if not name and not value:
                continue
            if not name:
                row.name.error = "a name is needed"
            elif name in chosen:
                row.name.error = "this name is used twice"
            for field, text, old in ((row.name, name, row.original[0]), (row.value, value, row.original[1])):
                if text != old and len(text.splitlines()) > 1:
                    field.error = "must be on one line"
            refused = refused or bool(row.name.error or row.value.error)
            chosen[name] = value
        return None if refused else chosen

    def _save(self, _event: ft.Event) -> None:
        attributes = self.chosen_attributes()
        if attributes is None:
            self.page.update(self.list)
            return
        self.on_chosen(attributes)
        self._close()
