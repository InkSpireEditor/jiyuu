"""Saving the window's map as it changes, and asking what to do when it cannot be saved.

The saving itself is `jiyuu.document`'s; this module runs it from the window and shows what
it needs from the user:

- a banner when the map's file was changed by something else, offering "Reload" (read the
  file again, dropping the changes made in the window) or "Keep mine" (write the window's
  map over the file). The file is checked every `WATCH_INTERVAL` seconds, as well as
  before each save, so the banner appears soon after the change, whether or not the map
  was changed in the window since. When the window has no unsaved change, and says that
  nothing is being edited in it, the file is read again without asking: nothing would be
  lost;
- a banner when a save fails, offering "Retry";
- a dialog asking for a file name, when the map has none yet, before the first change to it
  is saved;
- a banner with a message of the window's own (`notify`), closed with "Close";
- a banner with a question of the window's own (`ask`). Any other banner or dialog is shown
  before it, and it is shown again once that one is closed, until it is answered.

Saves and checks run on the page's event loop, which is also where Flet calls the window's
own event handlers, so neither runs while a change to the map is half made.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import flet as ft

from ..document import Autosave, Document, changed_on_disk, free_path, keep_mine, reload, save_as
from ..formats import ink
from ..formats.ink import ERROR, Problem
from ..model import MindMap
from ..theme import Theme
from .dialogs import FileNameDialog

#: How often the map's file is checked for changes made by something else, in seconds.
WATCH_INTERVAL = 1.0


def window_title(doc: Document) -> str:
    """The window's title for `doc`: the name of the file it is saved to, or of the file it
    was opened from while it has none."""
    return f"{(doc.path or doc.source).name} — jiyuu"


def _reasons(problems: list[Problem]) -> str:
    """The errors among `problems`, which made a file unreadable, as one line, each with the
    line of the file it is on."""
    return "; ".join(
        f"line {problem.line}: {problem.message}" if problem.line else problem.message
        for problem in problems
        if problem.level == ERROR
    )


class Saving:
    """Saves one window's map as it changes, and shows the banner and dialog that saving
    needs.

    `on_reload` is called with the map read again from disk, for the window to show it
    instead of its own. `on_done` is called when a banner or dialog that took the keyboard
    closes, for the window to take the keyboard back. `on_saved` is called after each save
    that wrote the file. `can_reload` says whether the file may be read again without
    asking, when it changed on disk and the map has no unsaved change.
    """

    def __init__(
        self,
        page: ft.Page,
        doc: Document,
        theme: Theme,
        on_reload: Callable[[MindMap], None],
        on_done: Callable[[], None],
        *,
        on_saved: Callable[[], None] = lambda: None,
        can_reload: Callable[[], bool] = lambda: False,
    ) -> None:
        self.page = page
        self.doc = doc
        self.theme = theme
        self.on_reload = on_reload
        self.on_done = on_done
        self.on_saved = on_saved
        self.can_reload = can_reload
        self.autosave = Autosave(doc, self._schedule, self._show_conflict)
        #: The banner or the file name dialog shown, if any.
        self.shown: ft.Banner | FileNameDialog | None = None
        #: The question waiting for an answer, if any: its message, and each answer's button
        #: label and what it does.
        self.question: tuple[str, list[tuple[str, Callable[[], None]]]] | None = None
        #: Whether the banner shown is that question.
        self.asking = False
        page.run_task(self._watch)

    def changed(self) -> None:
        """Records a change to the map: it is saved shortly, or, if the map has no file yet,
        a file name is asked for first."""
        self.autosave.changed()
        if self.doc.path is None and self.shown is None:
            self._ask_name()

    def _schedule(self, delay: float, callback: Callable[[], None]) -> Callable[[], object]:
        """Runs `callback` on the page's event loop after `delay` seconds; returns a function
        that cancels it. A save that fails is reported in a banner."""

        async def later() -> None:
            await asyncio.sleep(delay)
            try:
                callback()
            except OSError as error:
                self._show_banner(f"Could not save {self.doc.path}: {error}", [("Retry", self._retry)])
                return
            if not self.doc.dirty:
                self.on_saved()

        return self.page.run_task(later).cancel

    async def _watch(self) -> None:
        """Checks the map's file every `WATCH_INTERVAL` seconds, for as long as the page runs."""
        while True:
            await asyncio.sleep(WATCH_INTERVAL)
            self.check_disk()

    def check_disk(self) -> None:
        """Reads the map's file again, or else shows the conflict banner, if the file was
        changed by something else since it was last read or written. Read again without
        asking when the map has no unsaved change and `can_reload` allows it, and the file
        can be read; otherwise the banner is shown, and any save waiting to happen is
        dropped. Does nothing while the map has no file, or the banner is already shown for
        it."""
        if self.doc.path is None or self.doc.conflicted:
            return
        if changed_on_disk(self.doc):
            if not self.doc.dirty and self.can_reload():
                reload(self.doc)
                if not changed_on_disk(self.doc):  # it was read
                    self.on_reload(self.doc.mindmap)
                    return
            self.doc.conflicted = True
            self.autosave.cancel()
            self._show_conflict()

    def _show_conflict(self) -> None:
        self._show_banner(
            f"{self.doc.path} was changed outside jiyuu. Changes made here are not saved until you choose.",
            [("Reload", self._reload), ("Keep mine", self._keep_mine)],
        )

    def notify(self, message: str) -> None:
        """Shows a banner with `message` and a "Close" button, replacing any banner shown,
        unless a dialog asking for a file name is shown."""
        if not isinstance(self.shown, FileNameDialog):
            self._show_banner(message, [("Close", lambda _event: self._close_shown())])

    def ask(self, message: str, answers: list[tuple[str, Callable[[], None]]]) -> None:
        """Asks the question `message` in a banner with one button per `(label, action)` in
        `answers`, instead of the question asked before, if any."""
        self.question = (message, answers)
        if self.shown is None or self.asking:
            self._show_question()

    def withdraw(self) -> None:
        """Drops the question waiting for an answer, if any."""
        self.question = None
        if self.asking:
            self._close_shown()

    def _show_question(self) -> None:
        """Shows the question waiting for an answer, if any."""
        if self.question is None:
            return
        message, answers = self.question

        def answer(action: Callable[[], None]) -> Callable[[ft.Event], None]:
            def clicked(_event: ft.Event) -> None:
                self.withdraw()
                action()

            return clicked

        self._show_banner(message, [(label, answer(action)) for label, action in answers])
        self.asking = True

    def _show_banner(self, message: str, actions: list[tuple[str, Callable[[ft.Event], None]]]) -> None:
        """Shows a banner with `message` and one button per `(label, handler)`, replacing
        any banner already shown."""
        if isinstance(self.shown, ft.Banner):
            self.page.pop_dialog()
        self.asking = False
        colors = self.theme.root
        self.shown = ft.Banner(
            bgcolor=colors.background,
            content=ft.Text(message, color=colors.text),
            actions=[
                ft.TextButton(content=ft.Text(label, color=colors.text), on_click=handler)
                for label, handler in actions
            ],
        )
        self.page.show_dialog(self.shown)

    def _close_shown(self) -> None:
        """Closes the banner or dialog shown, hands the keyboard back, and shows the question
        still waiting for an answer, if any."""
        self.shown = None
        self.asking = False
        self.page.pop_dialog()
        self.on_done()
        self._show_question()

    def _reload(self, _event: ft.Event) -> None:
        problems = reload(self.doc)
        if self.doc.conflicted:
            self._show_banner(
                f"{self.doc.path} could not be read: {_reasons(problems)}",
                [("Reload", self._reload), ("Keep mine", self._keep_mine)],
            )
            return
        self.question = None  # about the map shown until now
        self._close_shown()
        self.on_reload(self.doc.mindmap)

    def _keep_mine(self, _event: ft.Event) -> None:
        try:
            keep_mine(self.doc)
        except OSError as error:
            self._show_banner(
                f"Could not save {self.doc.path}: {error}",
                [("Reload", self._reload), ("Keep mine", self._keep_mine)],
            )
            return
        self._close_shown()

    def _retry(self, _event: ft.Event) -> None:
        self._close_shown()
        self.autosave.changed()

    def _ask_name(self) -> None:
        """Shows a dialog asking for the name of a new `.ink` file to save the map to, in
        the folder of the file it was opened from, suggesting the first free name."""
        existing = self.doc.source.with_suffix(ink.SUFFIX)
        self.shown = FileNameDialog(
            self.page,
            self.theme,
            title="Save changes as",
            message=f"{existing.name} already exists, and may hold changes made earlier. "
            "Choose a new file for this map's changes.",
            folder=self.doc.source.parent,
            suggestion=free_path(existing).name,
            suffix=ink.SUFFIX,
            action="Save",
            on_chosen=self._save_as,
            on_closed=self._name_dialog_closed,
            cancellable=False,
        )
        self.shown.show()

    def _save_as(self, path: Path) -> str | None:
        """Saves the map to the new file `path`; returns why not, if it could not."""
        try:
            save_as(self.doc, path)
        except FileExistsError:
            return f"{path.name} already exists"
        except OSError as error:
            return str(error)
        self.page.title = window_title(self.doc)
        self.page.update()
        return None

    def _name_dialog_closed(self) -> None:
        # Without a name chosen, the dialog is shown again at the next change.
        self.shown = None
        self.on_done()
        self._show_question()
