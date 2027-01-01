"""jiyuu's window: one map, drawn in one theme, that can be panned, zoomed, folded and
edited.

Gestures, as they reach this window from a trackpad on Linux:

- a two-finger move, or a click-and-drag starting on empty space, pans;
- Ctrl held during a two-finger vertical move zooms instead, around the pointer;
- Escape selects the root and puts it back in the middle of the window at 100%;
- the arrow keys move the selection (see `jiyuu.navigation`), Space folds or unfolds the
  selected node, and clicking a node selects it; the view pans just enough to keep the
  selected node in the window;
- clicking the circle beside a node folds or unfolds its branch;
- a click-and-drag starting on a node instead moves it (see `jiyuu.editing.Editor.move_to`
  and `jiyuu.ui.canvas.drop_target`): a translucent copy of its box follows the pointer,
  and where releasing it would move it to is outlined, or marked with a bar if it would
  become a sibling there rather than a child. Held near the window's edge, the view pans
  to follow; held over a folded node for about a second, that node unfolds. Escape cancels
  the drag, releasing elsewhere than a valid target does nothing, and either way the node
  stays exactly where it was.

Keys that change the map, each acting on the selected node (see `jiyuu.editing`):

- F2 opens a text field over the node, holding its text, all selected so that typing
  replaces it; typing a character opens the field holding just that character. Enter
  keeps the text typed, as does clicking anywhere outside the field; Escape closes the
  field and leaves the node's text as it was. While the field is open, every other key
  is typed into it, or edits the text in it, and does nothing else;
- Insert or Tab adds an empty child, Enter an empty sibling, and opens the text field on
  the new node;
- Delete deletes the node and its branch;
- Ctrl+Up and Ctrl+Down move the node up or down among its siblings;
- Ctrl and the arrow pointing towards the root moves the node up one level, next to its
  parent; on a node directly under the root, it moves the node to the root's other side;
- Ctrl+T opens a dialog making the node a task, or changing its due date and priority if
  it is one, or making it a plain node again (see `jiyuu.ui.dialogs.TaskDialog`);
- Ctrl+D ticks a task done, or unticks it; clicking a task's checkbox does the same;
- Ctrl+E opens a dialog changing the node's attributes (see
  `jiyuu.ui.dialogs.AttributesDialog`);
- Ctrl+Z undoes the latest change, folds included; Ctrl+Y and Ctrl+Shift+Z redo it.

Ctrl+H hides the attributes of every node, or shows them again. This changes the window
only: it is not saved in the map, and is not undone by Ctrl+Z.

Every change, folds included, is saved to the map's file shortly after it is made (see
`jiyuu.ui.saving`). The File menu above the map exports it to other formats (see
`jiyuu.ui.export`). The map's tasks are synced with taskwarrior after each save and every
minute (see `jiyuu.ui.tasks`); a task taskwarrior finds urgent is drawn in the theme's
urgent colours. A node is drawn in another colour than its depth's when a rule in the map
says so for one of its attributes (see `jiyuu.coloring`). When the map's file is changed by something else while the window has no
unsaved change, and no text field, task dialog or attributes dialog is open, the file is read again without
asking, and the node selected stays selected if it is still there.

Nodes are drawn as shapes on canvases (see `jiyuu.ui.canvas`), which cannot receive a click
of their own; a click is matched to a node by where it lands on the map.

Panning, zooming and Escape change a `View` (an offset and a scale, see `jiyuu.view`),
which is then applied to the map's drawing surface as its `left`, `top` and `scale` in a
single update. Flet's `InteractiveViewer` was used for this first; it was replaced because
it can only zoom around its content's top-left corner, so zooming around the pointer took a
zoom call and then a pan call, and the frame drawn between the two made zooming visibly
jitter.

A trackpad pinch is not offered: on the Linux desktop this runs on, it reaches Flet as a
two-finger move whose scale stays at 1, so it cannot be told apart from a pan. Ctrl is
tracked with a `KeyboardListener` because it reports key releases as well as key presses;
the page-wide keyboard event reports only presses, and so cannot tell when Ctrl is let go.
Shift is tracked the same way, since a `KeyboardListener` event carries only the key.

A `KeyboardListener` event names the key pressed, not the character it types. The
character that opens the text field is worked out from the key's name and Shift (see
`typed_character`), which gives the right character for a letter, but can give another
character than the one printed on the key for a key that types a different character with
Shift held. Every character after the first is typed into the field itself.

A one-finger drag, on this desktop's trackpad, arrives the same way panning already did:
`on_scale_start` then a run of `on_scale_update`, both with `pointer_count == 1`, then
`on_scale_end` — never `on_tap_up`, which only fires for a click with no drag at all. Its
start position is read from `on_scale_start` rather than an earlier tap, since the two can
differ by a few pixels. Nothing arrives at all while the pointer is held still mid-drag —
not even a repeated `on_scale_update` with a zero delta — which is why panning the view
near the window's edge, and unfolding a node hovered over, while held still, are each
driven by `_drag_ticker`, a timer of jiyuu's own, instead of by further gesture events.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import flet as ft

from .. import tasksync
from ..coloring import COLORS_KEY, read_rules
from ..document import Document
from ..editing import Editor
from ..layout import LayoutSettings, Plane, Rect, checkbox_right, layout, node_label
from ..measure import DEFAULT_FONT_PATH, DEFAULT_FONT_SIZE, PillowMeasurer
from ..model import MindMap, Node, node_id, path_of, walk
from ..navigation import DOWN, HOME, LEFT, RIGHT, UP, Navigator, is_inside
from ..taskwarrior import Taskwarrior
from ..theme import Theme
from ..view import View
from .canvas import CORNER_RADIUS, FONT_FAMILY, DropTarget, MapDrawing, drop_target
from .dialogs import AttributesDialog, TaskDialog
from .export import file_menu
from .saving import Saving, window_title
from .tasks import WindowSync

#: How much a Ctrl + two-finger vertical move zooms: each pixel moved multiplies the scale
#: by `1 + ZOOM_PER_PIXEL * pixels`. The sign was chosen by hand on a trackpad with natural
#: scrolling turned on, where the opposite sign zoomed the wrong way; with natural scrolling
#: off, the same gesture reports the opposite sign, and so zooms the opposite way.
ZOOM_PER_PIXEL = 0.01
#: Blank space kept around the map on its drawing surface.
MARGIN = 40.0
#: How close to the window's edge the selected node may get before the view pans to keep
#: it in, in window pixels.
REVEAL_MARGIN = 24.0
#: Keys, as Flet names them, that move the selection, and the move each one makes.
NAVIGATION_KEYS = {
    "Arrow Right": RIGHT,
    "Arrow Left": LEFT,
    "Arrow Up": UP,
    "Arrow Down": DOWN,
}
#: Keys that add a node, and the `Editor` method each one calls.
ADD_KEYS = {
    "Insert": Editor.add_child,
    "Tab": Editor.add_child,
    "Enter": Editor.add_sibling,
}
#: The narrowest the text field opened over a node is, in pixels of the drawing surface, so
#: that a node with short or no text still has room to type in.
MIN_FIELD_WIDTH = 120.0
#: The width of the border around the text field, wider than a node's own border.
FIELD_BORDER_WIDTH = 2
#: How see-through the ghost that follows a dragged node is: 1 is opaque.
DRAG_GHOST_OPACITY = 0.6
#: The width of the outline drawn around a "drop as a child" target.
DRAG_HIGHLIGHT_BORDER_WIDTH = 3
#: How close to the window's edge, in window pixels, a drag pans the view to follow it.
DRAG_EDGE_MARGIN = 40.0
#: How far `_drag_ticker` pans the view, in window pixels, each time it finds the pointer
#: within `DRAG_EDGE_MARGIN` of the window's edge.
DRAG_EDGE_PAN = 12.0
#: How often `_drag_ticker` runs while a drag is live, in seconds.
DRAG_TICK = 0.1
#: How many of the tasks no longer in the map are named in the banner asking about them.
UNMATCHED_SHOWN = 5

#: How long, in seconds, the pointer must sit over the same folded node during a drag
#: before that node unfolds.
DRAG_HOVER_UNFOLD_DELAY = 1.0


def typed_character(key: str, shift: bool) -> str | None:
    """The character typed by pressing the key Flet names `key`, with Shift held if
    `shift`, or `None` if the key does not type a character on its own.

    A letter key is named by its capital letter, and types it in lower case unless Shift is
    held. Any other key named by a single character is taken to type that character. The
    space bar is not counted: it folds the selected node.
    """
    if len(key) != 1 or key == " ":
        return None
    if key.isalpha() and not shift:
        return key.lower()
    return key


@ft.control("Stack", isolated=True)
class MapLayer(ft.Stack):
    """The `Stack` holding the canvases a map is drawn on.

    Declared isolated: when a control above it is updated, Flet does not compare this
    layer's children for changes, which on a map of several hundred nodes, with several
    shapes per node, takes tens of milliseconds even when none of them changed. Panning and zooming, which only move
    the drawing surface above this layer, therefore cost the same on any size of map. A
    change to this layer's children is sent only by updating the layer, or the changed
    controls, directly.
    """


@dataclass
class TextEdit:
    """A node whose text is being edited: the node, the field its text is edited in, and
    the container drawing the box around the field."""

    node: Node
    field: ft.TextField
    box: ft.Container


@dataclass
class Drag:
    """A node being dragged: itself, and its ghost's fixed window-space size (`MapWindow`'s
    `_drag_ghost`/`_drag_highlight` controls follow the pointer and the target found, but
    are made once and kept, not one of this drag's own — see those controls' own docstring
    for why).

    `pointer` is the latest window position reported; `target` is where `pointer` currently
    resolves to (see `jiyuu.ui.canvas.drop_target`), or `None` over no valid one. `hover`
    and `since` track whichever folded node `target.hovered` has most recently become,
    folded or not, and when, for `MapWindow._maybe_unfold_hovered`'s timer.
    """

    node: Node
    #: The ghost's own window-space size, fixed for the drag: `Container.width`/`.height`
    #: are typed as optional by Flet, since a `Container` need not have either set, but
    #: this one's are always set, from this before anything reads it back.
    size: tuple[float, float]
    pointer: tuple[float, float]
    target: DropTarget | None = None
    hover: Node | None = None
    since: float = 0.0


class MapWindow:
    """The window's state — the map, its layout, the drawing surface, the view — and its
    controls. `taskwarrior` is the `task` command the map's tasks are synced with."""

    def __init__(self, page: ft.Page, doc: Document, theme: Theme, taskwarrior: Taskwarrior | None = None) -> None:
        self.page = page
        mindmap = doc.mindmap
        self.theme = theme
        self.measurer = PillowMeasurer(DEFAULT_FONT_PATH)
        self.settings = LayoutSettings()
        self.plane = Plane()
        self.rects: dict[Node, Rect] = {}
        self.view = View()
        #: The window area the map is shown in, once its size is known.
        self.window_size: tuple[float, float] | None = None
        #: The modifier keys held down: `"Control"` and `"Shift"`, whichever side of the
        #: keyboard they are on.
        self.held: set[str] = set()
        self.editor = Editor(mindmap.root, mindmap.orphan_tasks, mindmap.unmatched_tasks)
        #: The node whose text is being edited, if any, and the field it is edited in.
        self.text_edit: TextEdit | None = None
        #: The node being dragged, if any.
        self.drag: Drag | None = None
        #: The drag's highlight (an outline or a bar) and the translucent copy of the
        #: dragged box that follows the pointer, sized to nothing and so invisible while
        #: no drag is live. Made once and kept, like `MapDrawing` keeps a node's own
        #: shapes (see its module docstring): changing `ghost_layer.controls` itself,
        #: tried first, added and removed these on every drag start and end, each a
        #: structural change to the control tree that visibly blanked the window for a
        #: frame or more while Flutter reconciled it — not merely a slow redraw, since
        #: nothing on the Python side was doing one at the time (confirmed by instrumenting
        #: every drag handler and `redraw` itself: neither fired a second time all through
        #: a drag that still blanked).
        self._drag_highlight = ft.Container(width=0, height=0, border_radius=CORNER_RADIUS)
        self._drag_ghost = ft.Container(
            content=ft.Text(),
            width=0,
            height=0,
            border_radius=CORNER_RADIUS,
            alignment=ft.Alignment.CENTER,
            opacity=DRAG_GHOST_OPACITY,
        )
        #: A sibling of `self.surface`, not inside it, so neither of the two controls
        #: above is panned or zoomed with the map: both follow the raw pointer, in window
        #: coordinates. Pinned to all four edges (`left`/`top`/`right`/`bottom`), making it
        #: a positioned child of the outer `Stack` in `control()`, the same way
        #: `self.surface` (which sets its own `left`/`top` to pan) already is — found
        #: necessary by hand: as its one *non*-positioned child, this `Stack`'s own
        #: intrinsic size, not `self.surface`'s explicit one, decided the outer `Stack`'s
        #: size, which collapsed the whole map to nothing.
        self.ghost_layer = ft.Stack(controls=[self._drag_highlight, self._drag_ghost], left=0, top=0, right=0, bottom=0)
        #: The control the window's key presses reach while no text is being edited.
        self.keyboard: ft.KeyboardListener | None = None
        self.navigator = Navigator(mindmap.root)
        self.selected = mindmap.root
        #: The map's controls, laid out on the drawing surface.
        self.layer = MapLayer()
        #: The map's drawing surface. Its `left`, `top` and `scale` are the view.
        self.surface = ft.Stack(controls=[self.layer])
        self.drawing = MapDrawing(theme, self.settings)
        self.drawing.rules, _ = read_rules(mindmap.meta.get(COLORS_KEY))
        #: The task dialog or attributes dialog shown, if any.
        self.node_dialog: TaskDialog | AttributesDialog | None = None
        self.saving = Saving(
            page,
            doc,
            theme,
            self.show_map,
            self.take_keyboard,
            on_saved=self._saved,
            can_reload=lambda: self.text_edit is None and self.node_dialog is None,
        )
        self.tasks = WindowSync(
            page,
            doc,
            taskwarrior if taskwarrior is not None else Taskwarrior(),
            version=lambda: self.editor.version,
            on_synced=self.apply_sync,
            notify=self.saving.notify,
        )

    @property
    def mindmap(self) -> MindMap:
        """The map shown: the document's."""
        return self.saving.doc.mindmap

    def _saved(self) -> None:
        # Called by `saving` after each save; `tasks` is made after `saving`.
        self.tasks.request()

    def control(self) -> ft.Control:
        """The window's whole content: the File menu, and the map below it."""
        # The Container is what fills the window: KeyboardListener is not a layout control,
        # so it cannot be made to expand itself. It also clips the map to its area.
        self.keyboard = ft.KeyboardListener(
            autofocus=True,
            on_key_down=self._on_key_down,
            on_key_repeat=self._on_key_repeat,
            on_key_up=self._on_key_up,
            content=ft.GestureDetector(
                on_scale_start=self._on_scale_start,
                on_scale_update=self._on_scale_update,
                on_scale_end=self._on_scale_end,
                on_tap_up=self._on_tap_up,
                content=ft.Stack(
                    controls=[self.surface, self.ghost_layer],
                    on_size_change=self._on_size_change,
                ),
            ),
        )
        return ft.Column(
            expand=True,
            spacing=0,
            controls=[
                ft.Container(
                    bgcolor=self.theme.root.background,
                    content=ft.Row([file_menu(self.page, self.theme, self.saving.doc, self.take_keyboard)]),
                ),
                ft.Container(
                    expand=True,
                    bgcolor=self.theme.canvas,
                    clip_behavior=ft.ClipBehavior.HARD_EDGE,
                    content=self.keyboard,
                ),
            ],
        )

    def redraw(self) -> None:
        """Lays the map out again and moves every control drawing it to its new place."""
        root = self.mindmap.root
        rects, edges = layout(root, self.measurer, self.settings)
        self.rects = self.plane.fit(rects, MARGIN)
        size = (self.plane.width, self.plane.height)
        self.surface.width, self.surface.height = size
        self.layer.width, self.layer.height = size
        self.layer.controls = self.drawing.draw(root, self.rects, edges, size, self.selected)
        self.apply_view()

    def apply_view(self) -> None:
        """Sets the drawing surface's position and scale from `view`, without sending them."""
        self.surface.left, self.surface.top = self.view.x, self.view.y
        self.surface.scale = ft.Scale(scale=self.view.scale, alignment=ft.Alignment.TOP_LEFT)

    def toggle_fold(self, node: Node) -> None:
        """Folds `node` if it is unfolded, unfolds it otherwise, and redraws the map.

        A node with no children, or the root, is left alone. Folding a node the selection
        is inside moves the selection up to that node, since the selected one is no longer
        shown.
        """
        if not node.children or node is self.mindmap.root:
            return
        self.editor.toggle_fold(node)
        selected = node if node.folded and is_inside(self.selected, node) else self.selected
        # The view stays where it is: a fold is often made by clicking a marker far from
        # the selected node, which should not pan back to it.
        self.show_change(selected, reveal=False)

    def start_editing(self, node: Node, text: str | None = None) -> None:
        """Opens a text field over `node`'s box and gives it the keyboard.

        The field is drawn hollow, in the canvas colour with a thicker border, its text and
        cursor in the edge colour, so that it looks unlike any node's box, selected or not.

        Without `text`, the field holds `node`'s text, all of it selected; with `text`, it
        holds `text` with the cursor after it. The field is on the drawing surface, so it
        moves and zooms with the map. It covers the node's box, and is at least
        `MIN_FIELD_WIDTH` wide, growing away from the root on the left side of the map.

        The field keeps its size while text is typed into it, and scrolls its text once
        the text is wider than it; the node's box is resized to the new text when the
        field closes. Changing the field's size while text is typed into it sends the field
        to the window again, and that moved the cursor back to where the field had placed
        it when it opened.
        """
        rect = self.rects[node]
        value = node.text if text is None else text
        field = ft.TextField(
            value=value,
            selection=ft.TextSelection(0 if text is None else len(value), len(value)),
            autofocus=True,
            dense=True,
            border=ft.NoInputBorder(),
            content_padding=ft.Padding.symmetric(horizontal=self.settings.pad_x),
            text_align=ft.TextAlign.CENTER,
            text_style=ft.TextStyle(font_family=FONT_FAMILY, size=DEFAULT_FONT_SIZE, color=self.theme.edge),
            cursor_color=self.theme.edge,
            on_submit=self._on_field_done,
            on_blur=self._on_field_done,
        )
        # The box around the field is drawn by a container exactly as tall as the node's
        # box, which centres the field's line in it as the canvas centres a node's text:
        # a text field on its own is as tall as the font's line, not as the node's box.
        box = ft.Container(
            content=field,
            top=rect.y,
            height=rect.height,
            alignment=ft.Alignment.CENTER,
            bgcolor=self.theme.canvas,
            border=ft.Border.all(FIELD_BORDER_WIDTH, self.theme.edge),
            border_radius=CORNER_RADIUS,
        )
        width = max(rect.width, MIN_FIELD_WIDTH)
        box.width = width
        box.left = rect.x + rect.width - width if self.navigator.side_of(node) == LEFT else rect.x
        self.text_edit = TextEdit(node, field, box)
        self.surface.controls = [self.layer, box]
        self.page.update(self.surface)
        # The field is asked for the keyboard once it is on screen: `autofocus` alone does
        # not give it the keyboard when the field is added to a page already shown.
        self.page.run_task(self._focus_field, field)

    async def _focus_field(self, field: ft.TextField) -> None:
        """Gives `field` the keyboard, unless it was closed in the meantime: a closed field
        is no longer on the page, and Flet raises when asked to focus it."""
        if self.text_edit is not None and self.text_edit.field is field:
            await field.focus()

    def finish_editing(self, keep: bool) -> None:
        """Closes the text field, if one is open, and gives the keyboard back to the window.
        If `keep`, the node's text becomes the text in the field (see `Editor.rename`), and
        the map is laid out again around it."""
        text_edit = self.text_edit
        if text_edit is None:
            return
        self.text_edit = None
        self.surface.controls = [self.layer]
        version = self.editor.version
        if keep:
            self.editor.rename(text_edit.node, text_edit.field.value or "")
        if self.editor.version != version:
            self.show_change(text_edit.node)
        else:
            self.page.update(self.surface)
        self.take_keyboard()

    def take_keyboard(self) -> None:
        """Gives the keyboard back to the window, for its own keys to work again."""
        if self.keyboard is not None:
            self.page.run_task(self.keyboard.focus)

    def show_map(self, mindmap: MindMap) -> None:
        """Shows `mindmap` instead of the map shown so far, such as the same map read again
        from its file. The node with the same id as the one selected is selected, or the
        root if there is none; the view stays where it was. The undo history of the map
        shown so far is dropped, and the new map is synced with taskwarrior."""
        if self.text_edit is not None:
            self.text_edit = None
            self.surface.controls = [self.layer]
        # The tree shown so far is the editor's: the document may already hold `mindmap`.
        shown = self.editor.root
        selected_id = None if self.selected is shown else node_id(path_of(self.selected, shown))
        self.saving.doc.mindmap = mindmap
        self.editor = Editor(mindmap.root, mindmap.orphan_tasks, mindmap.unmatched_tasks)
        self.navigator = Navigator(mindmap.root)
        same = (node for node in walk(mindmap.root) if node_id(path_of(node, mindmap.root)) == selected_id)
        self.selected = next(same, mindmap.root) if selected_id is not None else mindmap.root
        self.drawing.urgent = set()
        self.drawing.rules, _ = read_rules(mindmap.meta.get(COLORS_KEY))
        self.redraw()
        self.page.update(self.layer, self.surface)
        self._ask_unmatched()
        self.tasks.request()

    def _ask_unmatched(self) -> None:
        """Asks what to do with the tasks whose node was not found when the map was read, if
        there are any: nothing tells a line deleted in a text editor from one reworded there.
        Without an answer they stay as they are, and are asked about when the map is next
        opened or read again. Each is named with its taskwarrior project, on a line of its own."""
        links = self.mindmap.unmatched_tasks
        if not links:
            self.saving.withdraw()
            return
        names = [link.label for link in links[:UNMATCHED_SHOWN]]
        if len(links) > UNMATCHED_SHOWN:
            names.append(f"and {len(links) - UNMATCHED_SHOWN} more")
        count = "1 task is" if len(links) == 1 else f"{len(links)} tasks are"
        self.saving.ask(
            "\n".join([f"{count} no longer in the map:", *names]),
            [
                ("Delete in taskwarrior", lambda: self._settle_unmatched(delete=True)),
                ("Keep in taskwarrior", lambda: self._settle_unmatched(delete=False)),
                ("Not now", lambda: None),
            ],
        )

    def _settle_unmatched(self, delete: bool) -> None:
        """Does what the answer to `_ask_unmatched` says, as a change that can be undone."""
        version = self.editor.version
        selected = self.editor.settle_unmatched(self.selected, delete)
        if self.editor.version != version:
            self.show_change(selected, reveal=False)

    def apply_sync(self, result: tasksync.SyncResult) -> None:
        """Makes the changes a sync with taskwarrior brought to the map, and draws the
        tasks it found urgent as such. The changes are not added to the undo history; the
        selection moves to the root if the node selected was deleted."""
        changed = tasksync.apply(self.mindmap, result)
        if result.projects and self.saving.question is not None:
            self._ask_unmatched()  # again, now that it can say where the tasks were
        urgent = {node for node, urgency in result.urgency.items() if urgency >= self.tasks.threshold}
        urgent_changed = urgent != self.drawing.urgent
        self.drawing.urgent = urgent
        if changed:
            in_tree = self.selected is self.mindmap.root or self.selected in set(walk(self.mindmap.root))
            self.show_change(self.selected if in_tree else self.mindmap.root, reveal=False)
        elif urgent_changed:
            self.redraw()
            self.page.update(self.layer, self.surface)

    def _on_field_done(self, event: ft.Event[ft.TextField]) -> None:
        # Called when Enter submits the field and when the field loses the keyboard. One
        # Enter can do both, and a closed field can still report losing the keyboard; only
        # a call for the field that is still open does anything.
        if self.text_edit is not None and event.control is self.text_edit.field:
            self.finish_editing(keep=True)

    def edit(self, command: Callable[[Editor, Node], Node]) -> None:
        """Runs `command`, an `Editor` method, on the selected node, and shows the result
        with the node it returns selected. A command that changed nothing sends nothing."""
        version = self.editor.version
        selected = command(self.editor, self.selected)
        if self.editor.version != version:
            self.show_change(selected)

    def undo(self) -> None:
        """Undoes the latest change, and selects the node that was selected before it."""
        selected = self.editor.undo()
        if selected is not None:
            self.show_change(selected)

    def redo(self) -> None:
        """Makes the latest undone change again, and selects the node it selected."""
        selected = self.editor.redo()
        if selected is not None:
            self.show_change(selected)

    def show_change(self, selected: Node, reveal: bool = True) -> None:
        """Lays out and redraws the map after a change to its tree, with `selected` selected
        and, if `reveal`, panned into the window; sends the drawing and the surface."""
        self.selected = selected
        self.saving.changed()
        self.tasks.changed()
        self._show_layout(reveal)

    def _show_layout(self, reveal: bool) -> None:
        """Lays out and redraws the map, panned to the selected node if `reveal`, and sends
        the drawing and the surface."""
        self.redraw()
        if reveal and self.window_size is not None:
            self.view.reveal(self.rects[self.selected], *self.window_size, REVEAL_MARGIN)
            self.apply_view()
        self.page.update(self.layer, self.surface)

    def select(self, node: Node) -> None:
        """Selects `node`, recolours it and the node selected before, and pans just enough
        to keep it in the window. Nothing moves, so the map is not laid out again, and only
        the two recoloured boxes and the surface's position are sent."""
        recoloured = self.drawing.set_selected(self.selected, node)
        self.selected = node
        if self.window_size is not None:
            self.view.reveal(self.rects[node], *self.window_size, REVEAL_MARGIN)
            self.apply_view()
        # `Page.update` is annotated as taking `Control`s, but sends any Flet control,
        # canvas shapes included.
        self.page.update(*cast(list[ft.Control], recoloured), self.surface)

    def centre_on_root(self) -> None:
        """Back to 100%, with the root's box in the middle of the window."""
        if self.window_size is None:
            return
        self.view.centre_on(self.rects[self.mindmap.root], *self.window_size)
        self.apply_view()
        self.page.update(self.surface)

    def _on_size_change(self, event: ft.LayoutSizeChangeEvent) -> None:
        first = self.window_size is None
        self.window_size = (event.width, event.height)
        if first:
            self.centre_on_root()
            self._ask_unmatched()

    def _on_scale_start(self, event: ft.ScaleStartEvent) -> None:
        # A drag starts only on a node, with one pointer and Ctrl not held (which, held,
        # already does nothing for one pointer): on anything else — empty space, a second
        # finger — this is the start of a pan or a zoom instead, handled by
        # `_on_scale_update` finding `self.drag` still `None`.
        if event.pointer_count != 1 or self.ctrl_held:
            return
        wx, wy = event.local_focal_point.x, event.local_focal_point.y
        node = self.drawing.node_at(*self.view.to_content(wx, wy))
        if node is None or node is self.mindmap.root:
            return
        self.finish_editing(keep=True)
        self._start_drag(node, wx, wy)

    def _on_scale_update(self, event: ft.ScaleUpdateEvent) -> None:
        if self.drag is not None:
            self._move_drag(event.local_focal_point.x, event.local_focal_point.y)
            return
        if self.ctrl_held:
            if event.pointer_count != 2 or not event.focal_point_delta.y:
                return
            self.view.zoom_at(
                event.local_focal_point.x,
                event.local_focal_point.y,
                1 + event.focal_point_delta.y * ZOOM_PER_PIXEL,
            )
        else:
            self.view.pan(event.focal_point_delta.x, event.focal_point_delta.y)
        self.apply_view()
        self.page.update(self.surface)

    def _on_scale_end(self, event: ft.ScaleEndEvent) -> None:  # pylint: disable=unused-argument
        if self.drag is not None:
            self._finish_drag(drop=True)

    def _on_tap_up(self, event: ft.TapEvent) -> None:
        if event.local_position is None:
            return
        self.tap_at(event.local_position.x, event.local_position.y)

    def _start_drag(self, node: Node, wx: float, wy: float) -> None:
        """Begins dragging `node`: sizes and labels `_drag_ghost` for it, and starts
        `_drag_ticker` running for as long as the drag lasts."""
        rect = self.rects[node]
        size = (rect.width * self.view.scale, rect.height * self.view.scale)
        ghost = self._drag_ghost
        ghost.width, ghost.height = size
        ghost.bgcolor = self.theme.selection.background
        text = cast(ft.Text, ghost.content)
        text.value = node_label(node, self.settings)
        text.style = ft.TextStyle(font_family=FONT_FAMILY, size=DEFAULT_FONT_SIZE, color=self.theme.selection.text)
        self.drag = Drag(node=node, size=size, pointer=(wx, wy))
        self._move_drag(wx, wy)
        self.page.run_task(self._drag_ticker)

    def _move_drag(self, wx: float, wy: float) -> None:
        """Moves `_drag_ghost` to window position `(wx, wy)`, finds where it would now
        land (see `jiyuu.ui.canvas.drop_target`), and redraws `_drag_highlight` for it."""
        drag = self.drag
        assert drag is not None
        drag.pointer = (wx, wy)
        width, height = drag.size
        self._drag_ghost.left, self._drag_ghost.top = wx - width / 2, wy - height / 2
        cx, cy = self.view.to_content(wx, wy)
        drag.target = drop_target(cx, cy, drag.node, self.mindmap.root, self.rects)
        self._update_hover(drag)
        self._draw_drag_highlight(drag.target)
        self.page.update(self.ghost_layer)

    def _draw_drag_highlight(self, target: DropTarget | None) -> None:
        highlight = self._drag_highlight
        if target is None:
            highlight.width = highlight.height = 0
            return
        highlight.left, highlight.top = self.view.to_window(target.highlight.x, target.highlight.y)
        highlight.width = target.highlight.width * self.view.scale
        highlight.height = target.highlight.height * self.view.scale
        if target.as_child:
            highlight.border = ft.Border.all(DRAG_HIGHLIGHT_BORDER_WIDTH, self.theme.selection.text)
            highlight.bgcolor = None
        else:
            highlight.border = None
            highlight.bgcolor = self.theme.selection.text

    def _update_hover(self, drag: Drag) -> None:
        """Tracks which folded node, if any, `drag.target.hovered` has most recently become,
        and since when, for `_maybe_unfold_hovered`."""
        hovered = drag.target.hovered if drag.target is not None else None
        folded = hovered if hovered is not None and hovered.folded and hovered.children else None
        if folded is not drag.hover:
            drag.hover = folded
            drag.since = time.monotonic()

    def _finish_drag(self, drop: bool) -> None:
        """Ends the drag: if `drop` and a target was found, moves the node there (see
        `Editor.move_to`) and selects it; either way, hides the ghost and the highlight."""
        drag = self.drag
        assert drag is not None
        self.drag = None
        self._drag_ghost.width = self._drag_ghost.height = 0
        self._drag_highlight.width = self._drag_highlight.height = 0
        self.page.update(self.ghost_layer)
        if drop and drag.target is not None:
            target = drag.target
            version = self.editor.version
            moved = self.editor.move_to(drag.node, target.parent, target.index, target.side)
            if self.editor.version != version:
                self.show_change(moved)

    async def _drag_ticker(self) -> None:
        """Runs about every `DRAG_TICK` seconds for as long as `self.drag` is set: pans the
        view if the drag is held near the window's edge, and unfolds a folded node it has
        been held over for `DRAG_HOVER_UNFOLD_DELAY`. Neither depends on another gesture
        event, since Flet sends none while the pointer does not move."""
        while self.drag is not None:
            await asyncio.sleep(DRAG_TICK)
            if self.drag is None:
                break
            self._pan_for_drag_edge()
            self._maybe_unfold_hovered()

    def _pan_for_drag_edge(self) -> None:
        if self.drag is None or self.window_size is None:
            return
        wx, wy = self.drag.pointer
        width, height = self.window_size
        dx = DRAG_EDGE_PAN if wx < DRAG_EDGE_MARGIN else -DRAG_EDGE_PAN if wx > width - DRAG_EDGE_MARGIN else 0.0
        dy = DRAG_EDGE_PAN if wy < DRAG_EDGE_MARGIN else -DRAG_EDGE_PAN if wy > height - DRAG_EDGE_MARGIN else 0.0
        if not (dx or dy):
            return
        self.view.pan(dx, dy)
        self.apply_view()
        self._move_drag(wx, wy)
        self.page.update(self.surface, self.ghost_layer)

    def _maybe_unfold_hovered(self) -> None:
        drag = self.drag
        if drag is None or drag.hover is None or time.monotonic() - drag.since < DRAG_HOVER_UNFOLD_DELAY:
            return
        node = drag.hover
        drag.hover = None
        self.toggle_fold(node)
        if self.drag is not None:
            self._move_drag(*self.drag.pointer)
            self.page.update(self.ghost_layer)

    def tap_at(self, wx: float, wy: float) -> None:
        """Handles a click at window position `(wx, wy)`: folds or unfolds the node whose
        fold marker is there, or else ticks or unticks the task whose checkbox is there and
        selects it, or else selects the node whose box is there, or else does nothing. A
        text field still open is closed first, keeping its text."""
        self.finish_editing(keep=True)
        x, y = self.view.to_content(wx, wy)
        marked = self.drawing.marker_at(x, y)
        if marked is not None:
            self.toggle_fold(marked)
            return
        node = self.drawing.node_at(x, y)
        if node is None:
            return
        if node.task is not None and x <= checkbox_right(self.rects[node], self.measurer, self.settings):
            self.selected = node
            self.edit(Editor.toggle_done)
        else:
            self.select(node)

    def ask_task(self, node: Node) -> TaskDialog | None:
        """Opens the task dialog on `node`, and returns it; on the root, which cannot be a
        task, does nothing and returns `None`. Saving the dialog sets `node`'s task (see
        `Editor.set_task`), and the keyboard comes back to the window once it closes, with
        no modifier key counted as held."""
        if node is self.mindmap.root:
            return None
        dialog = self.node_dialog = TaskDialog(
            self.page,
            self.theme,
            text=node.text,
            task=node.task,
            on_chosen=lambda task: self._edit_node(node, lambda editor, _: editor.set_task(node, task)),
            on_closed=self._node_dialog_closed,
            resolve_due=self.tasks.resolve_due,
            due_hint="YYYY-MM-DD, YYYY-MM-DDTHH:MM, or a date taskwarrior understands (tomorrow, friday)",
        )
        dialog.show()
        return dialog

    def _ask_attributes(self, node: Node) -> AttributesDialog:
        """Opens the attributes dialog on `node`, and returns it. Saving the dialog sets
        `node`'s attributes (see `Editor.set_attributes`), and the keyboard comes back to the
        window once it closes, with no modifier key counted as held."""
        dialog = self.node_dialog = AttributesDialog(
            self.page,
            self.theme,
            text=node.text,
            attributes=node.attributes,
            on_chosen=lambda chosen: self._edit_node(node, lambda editor, _: editor.set_attributes(node, chosen)),
            on_closed=self._node_dialog_closed,
        )
        dialog.show()
        return dialog

    def _toggle_attributes(self) -> None:
        """Hides the attributes of every node, or shows them again, and keeps the selected
        node in the window."""
        self.settings.show_attributes = not self.settings.show_attributes
        self._show_layout(reveal=True)

    def _node_dialog_closed(self) -> None:
        # Ctrl was held to open the dialog, and is let go while the dialog has the
        # keyboard, so the window never sees it released.
        self.node_dialog = None
        self.held.clear()
        self.take_keyboard()

    def _edit_node(self, node: Node, command: Callable[[Editor, Node], Node]) -> None:
        """Selects `node` and runs `command` on it (see `edit`), for a dialog opened on it. A
        node a sync removed from the map while the dialog was open is left alone."""
        if node is self.mindmap.root or node in set(walk(self.mindmap.root)):
            self.selected = node
            self.edit(command)

    @property
    def ctrl_held(self) -> bool:
        """Whether Ctrl is held down."""
        return "Control" in self.held

    @property
    def shift_held(self) -> bool:
        """Whether Shift is held down."""
        return "Shift" in self.held

    def _on_key_down(self, event: ft.KeyDownEvent) -> None:
        modifier = _modifier(event.key)
        if modifier is not None:
            self.held.add(modifier)
        elif self.drag is not None:
            # Every other key does nothing while a drag is live: the keyboard still
            # reaches this handler mid-gesture, but only Escape has a meaning here.
            if event.key == "Escape":
                self._finish_drag(drop=False)
        elif self.text_edit is not None:
            # Every other key is the text field's own while it is open.
            if event.key == "Escape":
                self.finish_editing(keep=False)
        elif event.key == "Escape":
            self.select(self.navigator.move(self.selected, HOME))
            self.centre_on_root()
        else:
            self._on_command_key(event.key)

    def _on_key_repeat(self, event: ft.KeyRepeatEvent) -> None:
        # Holding an arrow key keeps moving the selection, or the node with Ctrl held;
        # holding any other key does not repeat its command.
        if event.key in NAVIGATION_KEYS and self.text_edit is None:
            self._on_command_key(event.key)

    def _on_command_key(self, key: str) -> None:
        if self.ctrl_held:
            self._on_ctrl_key(key)
        elif key in NAVIGATION_KEYS:
            target = self.navigator.move(self.selected, NAVIGATION_KEYS[key])
            if target is not self.selected:
                self.select(target)
        elif key == " ":
            self.toggle_fold(self.selected)
        elif key in ADD_KEYS:
            self.edit(ADD_KEYS[key])
            self.start_editing(self.selected)
        elif key == "Delete":
            self.edit(Editor.delete)
        elif key == "F2":
            self.start_editing(self.selected)
        elif (character := typed_character(key, self.shift_held)) is not None:
            self.start_editing(self.selected, character)

    def _on_ctrl_key(self, key: str) -> None:
        """Handles `key` pressed with Ctrl held."""
        if key == "Arrow Up":
            self.edit(Editor.move_up)
        elif key == "Arrow Down":
            self.edit(Editor.move_down)
        elif key in ("Arrow Left", "Arrow Right") and self.selected is not self.mindmap.root:
            side = self.navigator.side_of(self.selected)
            towards_root = LEFT if side == RIGHT else RIGHT
            if NAVIGATION_KEYS[key] != towards_root:
                return
            if self.selected in self.mindmap.root.children:
                self.edit(lambda editor, node: editor.set_side(node, towards_root))
            else:
                self.edit(Editor.promote)
        elif key == "Z" and not self.shift_held:
            self.undo()
        elif key in ("Y", "Z"):
            self.redo()
        elif key == "D":
            self.edit(Editor.toggle_done)
        elif key == "H":
            self._toggle_attributes()
        elif key in ("T", "E"):
            ask = self.ask_task if key == "T" else self._ask_attributes
            ask(self.selected)

    def _on_key_up(self, event: ft.KeyUpEvent) -> None:
        self.held.discard(_modifier(event.key) or "")


def _modifier(key: str) -> str | None:
    """`"Control"` or `"Shift"` if `key`, as Flet names it, is one of those keys, on either
    side of the keyboard (`"Control Left"`, `"Shift Right"`, ...); otherwise `None`."""
    for modifier in ("Control", "Shift"):
        if key.startswith(modifier):
            return modifier
    return None


def run(doc: Document, theme: Theme) -> None:
    """Opens a window showing `doc`'s map in `theme`; returns when it closes.

    The window is started from this package's own directory, and the working directory is
    put back once it closes. On Linux, Flet's desktop client is looked for first among the
    executables in `./build/linux` of the working directory, then at `FLET_VIEW_PATH`, then
    in Flet's own download cache (`~/.flet/client`); and Flet reads `[tool.flet]` from a
    `./pyproject.toml` there. Run from inside another project, `jiyuu` could otherwise start
    that project's program as its window. `doc`'s paths must therefore be absolute.
    """

    def main(page: ft.Page) -> None:
        page.title = window_title(doc)
        page.fonts = {FONT_FAMILY: DEFAULT_FONT_PATH}
        page.bgcolor = theme.canvas
        page.padding = 0
        window = MapWindow(page, doc, theme)
        window.redraw()
        page.add(window.control())

    with contextlib.chdir(Path(__file__).parent):
        ft.run(main)
