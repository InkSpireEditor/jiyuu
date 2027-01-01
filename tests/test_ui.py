"""Tests for the parts of jiyuu's window that can be checked without opening one: which
shapes a map is drawn with, in which colours, and what a click or a key does."""

import asyncio
import time
from collections.abc import Callable, Coroutine
from datetime import datetime
from pathlib import Path
from typing import cast

import flet as ft
import flet.canvas as cv
import pytest

from jiyuu.document import Document, open_document
from jiyuu.formats import mapfile, mm
from jiyuu.layout import CHECKBOX, CHECKBOX_DONE, LayoutSettings, Plane, Rect, layout, node_label
from jiyuu.measure import FixedMeasurer
from jiyuu import tasksync
from jiyuu.model import MindMap, Node, Task, TaskLink
from jiyuu.theme import load_theme
from jiyuu.ui.dialogs import AttributesDialog, FileNameDialog, TaskDialog
from jiyuu.ui.export import ask_export
from jiyuu.ui.app import MIN_FIELD_WIDTH, MapLayer, MapWindow, TextEdit, typed_character
from jiyuu.ui.canvas import MapDrawing, drop_target, marker_centre
from jiyuu.taskwarrior import Taskwarrior, TaskwarriorError

from .stand_ins import FakeTaskwarrior

MEASURER = FixedMeasurer(width_per_char=10.0, height=16.0)
SETTINGS = LayoutSettings()
THEME = load_theme("solarized-dark")


def _tree() -> tuple[Node, Node, Node]:
    """`Project` with an unfolded `Goals` (two children) and a folded `Risks` (one child)."""
    goals = Node(text="Goals", side="right", children=[Node(text="I/O"), Node(text="TODO")])
    risks = Node(text="Risks", side="left", folded=True, children=[Node(text="Flet performance")])
    return Node(text="Project", children=[goals, risks]), goals, risks


def _draw(drawing: MapDrawing, root: Node, selected: Node | None = None) -> None:
    """`root` laid out and drawn by `drawing`, as the window does."""
    rects, edges = layout(root, MEASURER, SETTINGS)
    plane = Plane()
    drawing.draw(root, plane.fit(rects, margin=40.0), edges, (plane.width, plane.height), selected)


def _drawn(root: Node) -> MapDrawing:
    """A drawing of `root`."""
    drawing = MapDrawing(THEME, SETTINGS)
    _draw(drawing, root)
    return drawing


def _boxes(drawing: MapDrawing) -> list[tuple[cv.Rect, cv.Rect, cv.Text]]:
    """Each box drawn, as its fill, border and text, in the order they were made."""
    shapes = drawing.boxes.shapes
    return [
        (cast(cv.Rect, shapes[i]), cast(cv.Rect, shapes[i + 1]), cast(cv.Text, shapes[i + 2]))
        for i in range(0, len(shapes), 3)
    ]


def _box(drawing: MapDrawing, text: str) -> tuple[cv.Rect, cv.Rect, cv.Text]:
    """The box drawn with `text`."""
    return next(box for box in _boxes(drawing) if box[2].value == text)


def _markers(drawing: MapDrawing) -> list[tuple[cv.Circle, cv.Text]]:
    """Each fold marker drawn, as its circle and its count, in the order they were made."""
    shapes = drawing.markers.shapes
    return [(cast(cv.Circle, shapes[i]), cast(cv.Text, shapes[i + 1])) for i in range(0, len(shapes), 2)]


def _paths_drawn(drawing: MapDrawing) -> int:
    """How many edges are drawn: the paths that have elements."""
    return sum(1 for shape in drawing.edges.shapes if cast(cv.Path, shape).elements)


def test_map_is_drawn_as_edges_then_boxes_then_fold_markers() -> None:
    """A folded node's children get no box; the root and leaves get no fold marker."""
    root, _, _ = _tree()
    drawing = _drawn(root)

    # Project to Goals and to Risks, Goals to its two children; Risks's child is hidden
    assert len(drawing.edges.shapes) == _paths_drawn(drawing) == 4
    assert [text.value for _, _, text in _boxes(drawing)] == ["Project", "Goals", "I/O", "TODO", "Risks"]
    assert len(_markers(drawing)) == 2  # Goals and Risks


def test_a_fold_marker_shows_the_hidden_count_only_while_folded() -> None:
    """Folded `Risks` shows `1`, the one node it hides; unfolded `Goals` shows nothing."""
    root, _, _ = _tree()
    (_, goals_count), (_, risks_count) = _markers(_drawn(root))

    assert goals_count.value == ""
    assert risks_count.value == "1"


def test_every_colour_drawn_comes_from_the_theme() -> None:
    """Each box is in its depth's colours, its border and every edge in the edge colour,
    and each fold marker in the edge colour with its count in the canvas colour."""
    root, _, _ = _tree()
    drawing = _drawn(root)
    project_fill, _, project_text = _box(drawing, "Project")
    goals_fill, _, _ = _box(drawing, "Goals")

    assert project_fill.paint.color == THEME.root.background
    assert cast(ft.TextStyle, project_text.style).color == THEME.root.text
    assert goals_fill.paint.color == THEME.for_depth(1).background
    assert all(border.paint.color == THEME.edge for _, border, _ in _boxes(drawing))
    assert all(cast(cv.Path, shape).paint.color == THEME.edge for shape in drawing.edges.shapes)
    for circle, count in _markers(drawing):
        assert circle.paint.color == THEME.edge
        assert cast(ft.TextStyle, count.style).color == THEME.canvas


def test_a_task_is_drawn_with_its_checkbox_and_a_done_one_greyed_and_struck_through() -> None:
    """I/O is a task not done, TODO one that is done: TODO is in the theme's `task_done`
    colours with its text struck through, also once selected, and I/O is as before."""
    root, goals, _ = _tree()
    io, todo = goals.children
    io.task, todo.task = Task(), Task(done=True)
    drawing = MapDrawing(THEME, SETTINGS)
    _draw(drawing, root)
    io_fill, _, io_text = _box(drawing, f"{CHECKBOX} I/O")
    todo_fill, _, todo_text = _box(drawing, f"{CHECKBOX_DONE} TODO")

    assert io_fill.paint.color == THEME.for_depth(2).background
    assert cast(ft.TextStyle, io_text.style).decoration is None
    assert todo_fill.paint.color == THEME.task_done.background
    style = cast(ft.TextStyle, todo_text.style)
    assert (style.color, style.decoration) == (THEME.task_done.text, ft.TextDecoration.LINE_THROUGH)

    drawing.set_selected(None, todo)
    assert todo_fill.paint.color == THEME.selection.background
    assert cast(ft.TextStyle, todo_text.style).decoration == ft.TextDecoration.LINE_THROUGH
    drawing.set_selected(todo, io)
    assert todo_fill.paint.color == THEME.task_done.background


def test_a_second_draw_keeps_every_shape() -> None:
    """Drawing the same map again changes the same shapes, rather than making new ones."""
    root, _, _ = _tree()
    drawing = _drawn(root)
    before = [list(canvas.shapes) for canvas in (drawing.edges, drawing.boxes, drawing.markers)]
    _draw(drawing, root)
    after = [canvas.shapes for canvas in (drawing.edges, drawing.boxes, drawing.markers)]
    assert all(a is b for old, new in zip(before, after, strict=True) for a, b in zip(old, new, strict=True))


def test_redrawing_and_reselecting_keep_the_same_paint_objects() -> None:
    """A redraw, or selecting a node and then the one before it again, leaves every shape
    with the very paint and text style objects it had: a different object with the same
    values would be sent to the window again."""
    root, goals, _ = _tree()
    drawing = MapDrawing(THEME, SETTINGS)
    _draw(drawing, root, selected=root)
    styles = [(box[0].paint, box[1].paint, box[2].style) for box in _boxes(drawing)]

    _draw(drawing, root, selected=root)
    drawing.set_selected(root, goals)
    drawing.set_selected(goals, root)
    after = [(box[0].paint, box[1].paint, box[2].style) for box in _boxes(drawing)]
    assert all(a is b for old, new in zip(styles, after, strict=True) for a, b in zip(old, new, strict=True))


def test_a_folded_branch_keeps_its_shapes_hidden() -> None:
    """Folding hides a node's children's boxes and edges, by giving them no size, text
    or elements, without taking their shapes out; unfolding draws the same shapes again."""
    root, goals, _ = _tree()
    drawing = _drawn(root)
    fill, border, text = _box(drawing, "I/O")
    shapes = list(drawing.boxes.shapes)

    goals.folded = True
    _draw(drawing, root)
    assert all(a is b for a, b in zip(drawing.boxes.shapes, shapes, strict=True))
    assert (fill.width, fill.height, border.width, border.height, text.value) == (0, 0, 0, 0, "")
    assert _paths_drawn(drawing) == 2

    goals.folded = False
    _draw(drawing, root)
    assert all(a is b for a, b in zip(_box(drawing, "I/O"), (fill, border, text)))
    assert fill.width > 0 and text.value == "I/O"
    assert _paths_drawn(drawing) == 4


def test_a_node_removed_from_the_tree_loses_its_shapes() -> None:
    """A node no longer in the tree has its shapes taken out, and a new node with the same
    text gets shapes of its own."""
    root, goals, _ = _tree()
    drawing = _drawn(root)
    old = _box(drawing, "TODO")

    goals.children[1] = Node(text="TODO")
    _draw(drawing, root)
    assert len(_boxes(drawing)) == 5
    assert all(shape is not kept for shape in old for kept in drawing.boxes.shapes)


def test_node_at_and_marker_at_find_what_a_point_is_on() -> None:
    """A point inside a box finds its node, a point on a fold marker finds the marker's
    node, and a point on nothing, or on a hidden node, finds nothing."""
    root, goals, _ = _tree()
    rects, edges = layout(root, MEASURER, SETTINGS)
    rects = Plane().fit(rects, margin=40.0)
    drawing = MapDrawing(THEME, SETTINGS)
    drawing.draw(root, rects, edges, (2000.0, 2000.0))
    rect, io_rect = rects[goals], rects[goals.children[0]]

    assert drawing.node_at(rect.x + 1, rect.y + rect.height / 2) is goals
    assert drawing.marker_at(*marker_centre(rect, "right")) is goals
    assert drawing.node_at(0.0, 0.0) is None and drawing.marker_at(0.0, 0.0) is None

    goals.folded = True
    rects, edges = layout(root, MEASURER, SETTINGS)
    drawing.draw(root, Plane().fit(rects, margin=40.0), edges, (2000.0, 2000.0))
    assert drawing.node_at(io_rect.x + 1, io_rect.y + 1) is None


def _rects(root: Node) -> dict[Node, Rect]:
    rects, _ = layout(root, MEASURER, SETTINGS)
    return Plane().fit(rects, margin=40.0)


def _middle(rect: Rect) -> tuple[float, float]:
    return (rect.x + rect.width / 2, rect.y + rect.height / 2)


def test_drop_target_over_a_nodes_middle_third_makes_it_the_last_child() -> None:
    root, goals, _ = _tree()
    rects = _rects(root)
    io = goals.children[0]
    target = drop_target(*_middle(rects[goals]), dragged=io, root=root, rects=rects)
    assert target is not None
    assert (target.parent, target.index, target.side, target.as_child, target.hovered) == (
        goals, len(goals.children), None, True, goals,
    )
    assert target.highlight == rects[goals]


def test_drop_target_over_a_nodes_top_or_bottom_third_is_a_sibling_there() -> None:
    """Dropped on `Goals`'s own box, right on the side it is on: before it near the top,
    after it near the bottom."""
    root, goals, risks = _tree()
    rects = _rects(root)
    rect = rects[goals]
    before = drop_target(rect.x + 1, rect.y + 1, dragged=risks, root=root, rects=rects)
    after = drop_target(rect.x + 1, rect.y + rect.height - 1, dragged=risks, root=root, rects=rects)
    assert before is not None and (before.parent, before.index, before.side, before.as_child) == (root, 0, "right", False)
    assert after is not None and (after.parent, after.index, after.side, after.as_child) == (root, 1, "right", False)
    assert before.hovered is goals and after.hovered is goals


def test_drop_target_counts_siblings_without_the_dragged_one() -> None:
    """`Extra`, on the same side as `Goals` and before it in `root.children`, is dragged to
    just before `Goals`: its own position must not be counted, or `Goals`'s index among the
    siblings `Editor.move_to` will see would be off by one."""
    extra = Node(text="Extra", side="right")
    goals = Node(text="Goals", side="right")
    root = Node(text="Project", children=[extra, goals])
    rects = _rects(root)
    rect = rects[goals]
    target = drop_target(rect.x + 1, rect.y + 1, dragged=extra, root=root, rects=rects)
    assert target is not None and target.index == 0


def test_drop_target_over_the_root_is_the_last_child_on_the_half_dropped_in() -> None:
    root, goals, _ = _tree()
    rects = _rects(root)
    rect = rects[root]
    left = drop_target(rect.x + 1, rect.y + rect.height / 2, dragged=goals, root=root, rects=rects)
    right = drop_target(rect.x + rect.width - 1, rect.y + rect.height / 2, dragged=goals, root=root, rects=rects)
    assert left is not None and (left.parent, left.side, left.as_child) == (root, "left", True)
    assert right is not None and (right.parent, right.side, right.as_child) == (root, "right", True)


def test_drop_target_over_empty_space_near_the_root_behaves_like_the_root() -> None:
    """Only offered to a first-level node: empty space just outside the laid-out map still
    counts as the root's own area, on whichever half it is in."""
    root, goals, _ = _tree()
    rects = _rects(root)
    left = min(rect.x for rect in rects.values()) - 1
    top = min(rect.y for rect in rects.values())
    target = drop_target(left, top, dragged=goals, root=root, rects=rects)
    assert target is not None and target.parent is root


def test_drop_target_is_none_over_the_dragged_node_its_branch_or_far_away() -> None:
    root, goals, _ = _tree()
    rects = _rects(root)
    io = goals.children[0]
    assert drop_target(*_middle(rects[goals]), dragged=goals, root=root, rects=rects) is None
    assert drop_target(*_middle(rects[io]), dragged=goals, root=root, rects=rects) is None
    far = max(rect.x + rect.width for rect in rects.values()) + 10_000
    assert drop_target(far, far, dragged=io, root=root, rects=rects) is None


def test_drop_target_is_none_over_empty_space_for_a_node_not_first_level() -> None:
    """A node that is not a child of the root is never offered a side to join."""
    root, goals, _ = _tree()
    rects = _rects(root)
    io = goals.children[0]
    left = min(rect.x for rect in rects.values()) - 1
    top = min(rect.y for rect in rects.values())
    assert drop_target(left, top, dragged=io, root=root, rects=rects) is None


class _Task:
    """Stands in for a task started by `run_task`: records whether it was cancelled, and
    whether a test has run it."""

    def __init__(self, handler: object, args: tuple[object, ...] = ()) -> None:
        self.handler = handler
        self.args = args
        self.cancelled = False
        self.ran = False

    def cancel(self) -> bool:
        """Records the task as cancelled."""
        self.cancelled = True
        return True


class _Page:
    """Stands in for a page: records each call to `update`, `run_task`, `show_dialog` and
    `pop_dialog` instead of sending or running anything."""

    def __init__(self) -> None:
        self.updates: list[tuple[ft.Control, ...]] = []
        self.tasks: list[_Task] = []
        self.dialogs: list[ft.DialogControl] = []
        self.title = ""

    def update(self, *controls: ft.Control) -> None:
        """Records `controls` as one update."""
        self.updates.append(controls)

    def run_task(self, handler: object, *args: object) -> _Task:
        """Records `handler` as one task to run, without running it."""
        task = _Task(handler, args)
        self.tasks.append(task)
        return task

    def show_dialog(self, dialog: ft.DialogControl) -> None:
        """Records `dialog` as shown."""
        self.dialogs.append(dialog)

    def pop_dialog(self) -> None:
        """Records the latest dialog shown as closed."""
        self.dialogs.pop()

    def handlers(self) -> list[object]:
        """What each task recorded was started with."""
        return [task.handler for task in self.tasks]


class _FieldEvent:
    """Stands in for an event from a text field: only its `control` is read."""

    def __init__(self, control: ft.TextField | None) -> None:
        self.control = control


class _Key:
    """Stands in for a key event: only its `key` is read."""

    def __init__(self, key: str) -> None:
        self.key = key


def _window(root: Node, path: Path = Path("map.ink")) -> tuple[MapWindow, _Page]:
    """A window over `root`, saved to `path`, laid out, at a known size, and the page
    standing in for the screen it would send to. The page runs no task, so no save is ever
    made unless a test runs one itself."""
    page = _Page()
    doc = Document(source=path, path=path, mindmap=MindMap(root=root), last_io_hash=b"")
    window = MapWindow(cast(ft.Page, page), doc, THEME, cast(Taskwarrior, FakeTaskwarrior()))
    window.control()
    window.redraw()
    window.window_size = (800.0, 600.0)
    return window, page


def _press(window: MapWindow, key: str) -> None:
    window._on_key_down(cast(ft.KeyDownEvent, _Key(key)))  # pylint: disable=protected-access


def _press_with(window: MapWindow, modifiers: list[str], key: str) -> None:
    """Presses `key` while holding `modifiers` (such as `"Control Left"`), then lets them go."""
    for modifier in modifiers:
        _press(window, modifier)
    _press(window, key)
    for modifier in modifiers:
        window._on_key_up(cast(ft.KeyUpEvent, _Key(modifier)))  # pylint: disable=protected-access


def _editing(window: MapWindow) -> TextEdit:
    """The window's open text field."""
    assert window.text_edit is not None
    return window.text_edit


def _submit(window: MapWindow, text: str) -> None:
    """Types `text` into the open text field, replacing what it held, and presses Enter."""
    field = _editing(window).field
    field.value = text
    window._on_field_done(cast(ft.Event[ft.TextField], _FieldEvent(field)))  # pylint: disable=protected-access


def _fill_of(window: MapWindow, node: Node) -> cv.Rect:
    return _box(window.drawing, node_label(node, window.settings))[0]


def _colour_of(window: MapWindow, node: Node) -> str | None:
    return _fill_of(window, node).paint.color


def _click(window: MapWindow, point: tuple[float, float]) -> None:
    """A click on content point `point`, at the window position the view shows it at."""
    window.tap_at(*window.view.to_window(*point))


class _Point:
    """Stands in for an `Offset`: only `x` and `y` are read."""

    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y


class _ScaleStart:
    """Stands in for a scale gesture's start event."""

    def __init__(self, point: tuple[float, float], pointer_count: int = 1) -> None:
        self.local_focal_point = _Point(*point)
        self.pointer_count = pointer_count


class _ScaleUpdate:
    """Stands in for a scale gesture's update event."""

    def __init__(
        self, point: tuple[float, float], delta: tuple[float, float] = (0.0, 0.0), pointer_count: int = 1
    ) -> None:
        self.local_focal_point = _Point(*point)
        self.focal_point_delta = _Point(*delta)
        self.pointer_count = pointer_count


class _ScaleEnd:
    """Stands in for a scale gesture's end event: nothing on it is read."""


def _drag_start(window: MapWindow, point: tuple[float, float], pointer_count: int = 1) -> None:
    """Starts a drag (or a pan or zoom gesture, if `pointer_count` or Ctrl says otherwise)
    at content point `point`."""
    event = _ScaleStart(window.view.to_window(*point), pointer_count)
    window._on_scale_start(cast(ft.ScaleStartEvent, event))  # pylint: disable=protected-access


def _drag_update(window: MapWindow, point: tuple[float, float]) -> None:
    """Moves the pointer to content point `point`, at the window position the view shows
    it at."""
    event = _ScaleUpdate(window.view.to_window(*point))
    window._on_scale_update(cast(ft.ScaleUpdateEvent, event))  # pylint: disable=protected-access


def _drag_end(window: MapWindow) -> None:
    window._on_scale_end(cast(ft.ScaleEndEvent, _ScaleEnd()))  # pylint: disable=protected-access


def test_window_redraw_fills_the_layer_with_the_map_at_the_view() -> None:
    """`MapWindow.redraw` lays the map out, puts the canvases on the layer, sizes the
    surface, the layer and the canvases to the plane it was laid out on, and places the
    surface where the view says."""
    root, _, _ = _tree()
    window, _ = _window(root)
    window.view.pan(30.0, -10.0)
    window.view.scale = 2.0
    window.redraw()

    drawing = window.drawing
    assert window.surface.controls == [window.layer]
    assert window.layer.controls == [drawing.edges, drawing.boxes, drawing.markers]
    assert window.surface.width == window.layer.width == drawing.boxes.width == window.plane.width > 0
    assert window.surface.height == window.layer.height == drawing.boxes.height == window.plane.height > 0
    assert (window.surface.left, window.surface.top) == (30.0, -10.0)
    assert cast(ft.Scale, window.surface.scale).scale == 2.0
    assert root in window.rects


def test_the_layer_is_isolated_from_updates_to_the_surface() -> None:
    """Updating the surface does not make Flet compare every shape of the map."""
    assert MapLayer().is_isolated()


def test_arrow_keys_move_the_selection_and_its_colours() -> None:
    """Right from the root selects into the right side; the new selection is drawn in the
    theme's selection colours and the old one is not any more."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    _press(window, "Arrow Right")

    assert window.selected is goals
    assert _colour_of(window, goals) == THEME.selection.background
    assert _colour_of(window, root) == THEME.root.background


def test_selecting_sends_only_the_two_recoloured_boxes_and_the_surface() -> None:
    """Selecting a node does not lay the map out: the update sends the fill and text of the
    two recoloured boxes, and the surface."""
    root, goals, _ = _tree()
    window, page = _window(root)

    window.select(goals)

    root_fill, _, root_text = _box(window.drawing, "Project")
    goals_fill, _, goals_text = _box(window.drawing, "Goals")
    assert page.updates == [(root_fill, root_text, goals_fill, goals_text, window.surface)]


def test_folding_sends_the_layer_and_the_surface() -> None:
    """A fold moves boxes, so the layer is sent along with the surface."""
    root, goals, _ = _tree()
    window, page = _window(root)
    window.toggle_fold(goals)
    assert page.updates == [(window.layer, window.surface)]


def test_clicking_a_box_selects_its_node() -> None:
    """A click inside a node's box selects that node."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.view.pan(25.0, 40.0)
    window.view.scale = 1.5
    rect = window.rects[goals.children[1]]
    _click(window, (rect.x + 2, rect.y + 2))
    assert window.selected is goals.children[1]


def test_clicking_a_fold_marker_folds_or_unfolds_its_node() -> None:
    """A click on a node's fold marker folds it, and a second click unfolds it."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    centre = marker_centre(window.rects[goals], "right")
    _click(window, centre)
    assert goals.folded
    _click(window, centre)
    assert not goals.folded


def test_clicking_empty_space_does_nothing() -> None:
    """A click on no box and no marker leaves the selection and every fold as they were."""
    root, _, _ = _tree()
    window, page = _window(root)
    _click(window, (1.0, 1.0))
    assert window.selected is root
    assert page.updates == []


def test_dragging_a_node_onto_another_moves_it_there_as_the_last_child() -> None:
    """`I/O`, dragged onto `Risks`'s box and released, becomes `Risks`'s last child."""
    root, goals, risks = _tree()
    window, _ = _window(root)
    io = goals.children[0]
    _drag_start(window, _middle(window.rects[io]))
    assert window.drag is not None and window.drag.node is io
    _drag_update(window, _middle(window.rects[risks]))
    _drag_end(window)
    assert window.drag is None and window._drag_ghost.width == 0  # pylint: disable=protected-access
    assert io not in goals.children and risks.children[-1] is io
    assert window.selected is io


def test_dragging_to_nowhere_in_particular_changes_nothing_on_drop() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    io = goals.children[0]
    before = list(goals.children)
    _drag_start(window, _middle(window.rects[io]))
    _drag_update(window, (-100_000.0, -100_000.0))
    assert window.drag is not None and window.drag.target is None
    _drag_end(window)
    assert window.drag is None
    assert goals.children == before


def test_escape_cancels_a_drag_leaving_the_tree_and_selection_as_they_were() -> None:
    root, goals, risks = _tree()
    window, _ = _window(root)
    window.select(goals)
    io = goals.children[0]
    before = list(goals.children)
    _drag_start(window, _middle(window.rects[io]))
    _drag_update(window, _middle(window.rects[risks]))
    _press(window, "Escape")
    assert window.drag is None and window._drag_ghost.width == 0  # pylint: disable=protected-access
    assert goals.children == before
    assert window.selected is goals  # not the root: a plain Escape would have selected it


def test_a_drag_does_not_start_on_the_root_with_ctrl_held_or_with_two_pointers() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    _drag_start(window, _middle(window.rects[root]))
    assert window.drag is None
    window.held.add("Control")
    _drag_start(window, _middle(window.rects[goals]))
    assert window.drag is None
    window.held.discard("Control")
    _drag_start(window, _middle(window.rects[goals]), pointer_count=2)
    assert window.drag is None


def test_dragging_starting_on_empty_space_still_pans() -> None:
    """With no node under the pointer, a one-pointer drag is today's pan, unaffected."""
    root, _, _ = _tree()
    window, _ = _window(root)
    _drag_start(window, (-1.0, -1.0))
    assert window.drag is None
    before = (window.view.x, window.view.y)
    event = _ScaleUpdate(window.view.to_window(-1.0, -1.0), delta=(5.0, 7.0))
    window._on_scale_update(cast(ft.ScaleUpdateEvent, event))  # pylint: disable=protected-access
    assert (window.view.x, window.view.y) != before


def test_drag_pans_the_view_when_held_near_the_windows_edge() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    io = goals.children[0]
    _drag_start(window, _middle(window.rects[io]))
    assert window.drag is not None
    window.drag.pointer = (1.0, 300.0)  # window position, near the left edge
    before = window.view.x
    window._pan_for_drag_edge()  # pylint: disable=protected-access
    assert window.view.x > before


def test_drag_unfolds_a_node_hovered_over_for_long_enough() -> None:
    root, goals, risks = _tree()
    window, _ = _window(root)
    io = goals.children[0]
    _drag_start(window, _middle(window.rects[io]))
    _drag_update(window, _middle(window.rects[risks]))
    assert window.drag is not None and window.drag.hover is risks and risks.folded

    window._maybe_unfold_hovered()  # pylint: disable=protected-access
    assert risks.folded  # not long enough yet

    window.drag.since = time.monotonic() - 10
    window._maybe_unfold_hovered()  # pylint: disable=protected-access
    assert not risks.folded and window.drag.hover is None


def test_escape_selects_the_root_and_centres_on_it() -> None:
    """Escape, from anywhere, selects the root and puts it in the middle of the window at
    100%."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals.children[0])
    window.view.zoom_at(0.0, 0.0, 2.0)
    _press(window, "Escape")

    rect = window.rects[root]
    assert window.selected is root
    assert window.view.scale == 1.0
    assert window.view.to_window(rect.x + rect.width / 2, rect.y + rect.height / 2) == (400.0, 300.0)


def test_space_folds_and_unfolds_the_selected_node() -> None:
    """Space toggles the selected node's fold, and the selection stays on it."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, " ")
    assert goals.folded and window.selected is goals
    _press(window, " ")
    assert not goals.folded


def test_folding_over_the_selection_moves_it_to_the_folded_node() -> None:
    """Folding an ancestor of the selected node (by its marker) selects that ancestor,
    since the node that was selected is no longer shown."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals.children[1])
    window.toggle_fold(goals)
    assert window.selected is goals
    assert _colour_of(window, goals) == THEME.selection.background


def test_selecting_an_off_screen_node_pans_it_into_view() -> None:
    """A node outside the window is brought inside it when selected."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.view.pan(-5000.0, 0.0)
    window.select(goals)

    rect = window.rects[goals]
    left, _ = window.view.to_window(rect.x, rect.y)
    assert 0 <= left <= 800.0


def test_insert_tab_and_enter_add_a_node_and_select_it() -> None:
    """Insert and Tab add a child of the selected node, Enter a sibling; each new node is
    selected and drawn, and the layer and surface are sent."""
    root, goals, _ = _tree()
    window, page = _window(root)
    window.select(goals)
    page.updates.clear()

    _press(window, "Insert")
    child = goals.children[-1]
    assert window.selected is child and child.text == ""
    assert child in window.rects
    assert page.updates == [(window.layer, window.surface), (window.surface,)]
    assert _editing(window).node is child
    _press(window, "Escape")

    _press(window, "Enter")
    assert goals.children[-1] is window.selected is not child
    assert _editing(window).node is window.selected
    _press(window, "Escape")

    _press(window, "Tab")
    assert window.selected.text == "" and window.selected in goals.children[-1].children


def test_delete_removes_the_selected_node_and_selects_a_neighbour() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    io, todo = goals.children
    window.select(todo)
    _press(window, "Delete")
    assert goals.children == [io]
    assert window.selected is io
    assert _colour_of(window, io) == THEME.selection.background


def test_a_key_that_changes_nothing_sends_nothing() -> None:
    """Delete on the root and Ctrl+Up on a first sibling change nothing, so nothing is
    laid out or sent."""
    root, goals, _ = _tree()
    window, page = _window(root)
    _press(window, "Delete")
    window.select(goals.children[0])
    page.updates.clear()
    _press_with(window, ["Control Left"], "Arrow Up")
    assert page.updates == []
    assert window.selected is goals.children[0]


def test_ctrl_up_and_down_move_the_selected_node() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    io, todo = goals.children
    window.select(todo)
    _press_with(window, ["Control Left"], "Arrow Up")
    assert goals.children == [todo, io]
    assert window.selected is todo
    _press_with(window, ["Control Left"], "Arrow Down")
    assert goals.children == [io, todo]


def test_ctrl_and_the_arrow_towards_the_root_promotes_or_changes_side() -> None:
    """On the right side, Ctrl+Left moves a node next to its parent; on a first-level node
    it moves the node to the left side. Ctrl+Right, away from the root, does nothing."""
    root, goals, risks = _tree()
    window, _ = _window(root)
    todo = goals.children[1]
    window.select(todo)
    _press_with(window, ["Control Left"], "Arrow Right")
    assert todo in goals.children

    _press_with(window, ["Control Left"], "Arrow Left")
    assert root.children == [goals, todo, risks] and todo.side == "right"
    _press_with(window, ["Control Left"], "Arrow Left")
    assert todo.side == "left"
    assert window.selected is todo
    assert window.rects[todo].x < window.rects[root].x


def test_holding_ctrl_and_an_arrow_keeps_moving_the_node() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    io, todo = goals.children
    window.select(todo)
    _press(window, "Control Left")
    window._on_key_repeat(cast(ft.KeyRepeatEvent, _Key("Arrow Up")))  # pylint: disable=protected-access
    assert goals.children == [todo, io]


def test_ctrl_z_undoes_and_ctrl_y_and_ctrl_shift_z_redo() -> None:
    """Undo puts the deleted node back and selects it again; both redo keys delete it again."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    io, todo = goals.children
    window.select(todo)
    _press(window, "Delete")

    _press_with(window, ["Control Left"], "Z")
    assert goals.children == [io, todo] and window.selected is todo
    assert todo in window.rects
    _press_with(window, ["Control Left"], "Y")
    assert goals.children == [io] and window.selected is io

    _press_with(window, ["Control Left"], "Z")
    _press_with(window, ["Control Left", "Shift Left"], "Z")
    assert goals.children == [io]
    assert not window.shift_held and not window.ctrl_held


def test_a_fold_can_be_undone() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, " ")
    _press_with(window, ["Control Left"], "Z")
    assert not goals.folded and window.selected is goals


def test_undo_with_nothing_to_undo_sends_nothing() -> None:
    root, _, _ = _tree()
    window, page = _window(root)
    _press_with(window, ["Control Left"], "Z")
    _press_with(window, ["Control Left"], "Y")
    assert page.updates == []


@pytest.mark.parametrize(
    ("key", "shift", "character"),
    [
        ("A", False, "a"),
        ("A", True, "A"),
        ("É", False, "é"),
        ("1", False, "1"),
        ("-", True, "-"),
        (" ", False, None),
        ("F2", False, None),
        ("Arrow Up", False, None),
    ],
)
def test_typed_character(key: str, shift: bool, character: str | None) -> None:
    assert typed_character(key, shift) == character


def test_f2_opens_a_field_over_the_node_holding_its_text_selected() -> None:
    root, goals, _ = _tree()
    window, page = _window(root)
    window.select(goals)
    page.updates.clear()
    _press(window, "F2")

    text_edit = _editing(window)
    field, box = text_edit.field, text_edit.box
    assert text_edit.node is goals
    assert window.surface.controls == [window.layer, box] and box.content is field
    assert field.value == "Goals"
    assert field.selection == ft.TextSelection(0, 5)
    rect = window.rects[goals]
    assert (box.left, box.top, box.height) == (rect.x, rect.y, rect.height)
    assert box.width == max(rect.width, MIN_FIELD_WIDTH)
    assert page.updates == [(window.surface,)]
    assert page.handlers()[-1] == window._focus_field and page.tasks[-1].args == (field,)  # pylint: disable=protected-access


def test_typing_a_character_opens_the_field_holding_only_that_character() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press_with(window, ["Shift Left"], "Q")
    field = _editing(window).field
    assert field.value == "Q"
    assert field.selection == ft.TextSelection(1, 1)


def test_enter_in_the_field_renames_the_node_and_lays_the_map_out_again() -> None:
    """The node gets the field's text, without surrounding spaces; its box widens to fit;
    the field closes; and the keyboard is handed back to the window."""
    root, goals, _ = _tree()
    window, page = _window(root)
    window.select(goals)
    _press(window, "F2")
    field = _editing(window).field
    width = window.rects[goals].width
    page.updates.clear()

    _submit(window, "  Goals and more  ")

    assert goals.text == "Goals and more"
    assert window.rects[goals].width > width
    assert window.text_edit is None
    assert window.surface.controls == [window.layer]
    assert page.updates == [(window.layer, window.surface)]
    assert (field,) in [task.args for task in page.tasks]
    assert cast(ft.KeyboardListener, window.keyboard).focus in page.handlers()
    assert "Goals and more" in [text.value for _, _, text in _boxes(window.drawing)]


def test_escape_closes_the_field_and_keeps_the_text() -> None:
    root, goals, _ = _tree()
    window, page = _window(root)
    window.select(goals)
    _press(window, "F2")
    _editing(window).field.value = "Foo"
    page.updates.clear()
    _press(window, "Escape")

    assert goals.text == "Goals"
    assert window.text_edit is None and window.surface.controls == [window.layer]
    assert page.updates == [(window.surface,)]
    assert window.editor.undo_stack == []


def test_keys_do_nothing_else_while_the_field_is_open() -> None:
    """Arrows, Space, Delete, Insert, F2, letters and Ctrl+Z are left to the field."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, "F2")
    text_edit = _editing(window)
    for key in ("Arrow Right", " ", "Delete", "Insert", "Enter", "F2", "A"):
        _press(window, key)
    window._on_key_repeat(cast(ft.KeyRepeatEvent, _Key("Arrow Up")))  # pylint: disable=protected-access
    _press_with(window, ["Control Left"], "Z")

    assert window.selected is goals and window.text_edit is text_edit
    assert not goals.folded and [child.text for child in goals.children] == ["I/O", "TODO"]


def test_a_short_node_gets_a_field_wide_enough_to_type_in() -> None:
    """A new, empty node's field is `MIN_FIELD_WIDTH` wide, starting at the box's left edge."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, "Insert")
    box = _editing(window).box
    rect = window.rects[window.selected]
    assert rect.width < MIN_FIELD_WIDTH
    assert (box.left, box.width) == (rect.x, MIN_FIELD_WIDTH)


def test_the_field_widens_leftwards_on_the_left_side() -> None:
    """On the left side, the field keeps its right edge on the box's right edge."""
    root, _, risks = _tree()
    window, _ = _window(root)
    window.select(risks)
    _press(window, "Insert")
    box = _editing(window).box
    rect = window.rects[window.selected]
    assert cast(float, box.left) + cast(float, box.width) == rect.x + rect.width


def test_a_field_already_closed_is_ignored() -> None:
    """A late event from a field that was closed changes nothing."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, "F2")
    old = _editing(window).field
    _press(window, "Escape")
    _press(window, "F2")
    current = window.text_edit

    window._on_field_done(cast(ft.Event[ft.TextField], _FieldEvent(old)))  # pylint: disable=protected-access
    assert window.text_edit is current and goals.text == "Goals"


def test_clicking_while_the_field_is_open_keeps_its_text_then_clicks() -> None:
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, "F2")
    _editing(window).field.value = "Plans"
    rect = window.rects[root]
    _click(window, (rect.x + 2, rect.y + 2))

    assert goals.text == "Plans"
    assert window.text_edit is None and window.selected is root


def test_a_new_node_named_then_undone_loses_its_name_then_itself() -> None:
    """Naming a new node is its own change: the first Ctrl+Z empties its text, the second
    removes it."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, "Insert")
    child = window.selected
    _submit(window, "Foo")
    assert child.text == "Foo"

    _press_with(window, ["Control Left"], "Z")
    assert child.text == "" and child in goals.children
    _press_with(window, ["Control Left"], "Z")
    assert child not in goals.children and window.selected is goals


def test_the_field_is_drawn_unlike_any_node() -> None:
    """The field is hollow: the canvas colour inside a border, text and cursor in the edge
    colour."""
    root, goals, _ = _tree()
    window, _ = _window(root)
    window.select(goals)
    _press(window, "F2")
    field, box = _editing(window).field, _editing(window).box

    assert box.bgcolor == THEME.canvas
    assert cast(ft.Border, box.border).top.color == THEME.edge
    assert cast(ft.TextStyle, field.text_style).color == field.cursor_color == THEME.edge


async def _no_wait(_seconds: float) -> None:
    """Stands in for `asyncio.sleep`, returning at once."""


def _run_saves(page: _Page, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs every save the page was asked to schedule, and that was neither cancelled nor
    run already, without waiting for its delay."""
    monkeypatch.setattr("jiyuu.ui.saving.asyncio.sleep", _no_wait)
    for task in list(page.tasks):
        if not task.cancelled and not task.ran and getattr(task.handler, "__name__", "") == "later":
            task.ran = True
            asyncio.run(cast(Callable[[], Coroutine[None, None, None]], task.handler)())


def _ink_window(tmp_path: Path) -> tuple[MapWindow, _Page, Path]:
    """A window over the map in a new `.ink` file in `tmp_path`, and that file."""
    path = tmp_path / "map.ink"
    path.write_text("- Project\n  - Goals\n  - Risks\n", encoding="utf-8")
    doc, _ = open_document(path)
    assert doc is not None
    page = _Page()
    window = MapWindow(cast(ft.Page, page), doc, THEME, cast(Taskwarrior, FakeTaskwarrior()))
    window.control()
    window.redraw()
    window.window_size = (800.0, 600.0)
    return window, page, path


def _click_button(dialog: ft.DialogControl, label: str) -> None:
    """Clicks the button labelled `label` in a banner's or dialog's actions."""
    for button in cast(ft.Banner, dialog).actions:
        button = cast(ft.TextButton, button)
        if cast(ft.Text, button.content).value == label:
            cast(Callable[[object], None], button.on_click)(None)
            return
    raise LookupError(label)


def test_a_change_is_saved_once_after_the_last_of_several(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each change cancels the save the one before it scheduled; running the one left saves
    the map."""
    window, page, path = _ink_window(tmp_path)
    _press(window, "Arrow Right")
    _press(window, "Insert")
    _submit(window, "Foo")

    saves = [task for task in page.tasks if getattr(task.handler, "__name__", "") == "later"]
    assert [task.cancelled for task in saves] == [True, False]
    _run_saves(page, monkeypatch)
    assert "    - Foo\n" in path.read_text(encoding="utf-8")


def test_a_file_changed_on_disk_shows_a_banner_and_reload_shows_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, page, path = _ink_window(tmp_path)
    path.write_text("- Edited elsewhere\n  - Foo\n", encoding="utf-8")
    _press(window, "Delete")  # the root: nothing changes, nothing is scheduled
    _press(window, "Arrow Right")
    _press(window, " ")
    _press(window, "Insert")
    _run_saves(page, monkeypatch)

    (banner,) = page.dialogs
    assert isinstance(banner, ft.Banner)
    assert "changed outside jiyuu" in cast(ft.Text, banner.content).value
    assert "Edited elsewhere" in path.read_text(encoding="utf-8")

    _click_button(banner, "Reload")
    assert page.dialogs == []
    assert window.mindmap.root.text == "Edited elsewhere"
    assert window.selected is window.mindmap.root
    assert "Edited elsewhere" in [text.value for _, _, text in _boxes(window.drawing)]


def test_keep_mine_writes_the_window_s_map_over_the_changed_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, page, path = _ink_window(tmp_path)
    path.write_text("- Edited elsewhere\n", encoding="utf-8")
    _press(window, "F2")
    _submit(window, "Plans")
    _run_saves(page, monkeypatch)

    _click_button(page.dialogs[0], "Keep mine")
    assert page.dialogs == []
    assert "- Plans\n" in path.read_text(encoding="utf-8")


def test_a_map_with_no_file_asks_for_a_name_at_its_first_change(tmp_path: Path) -> None:
    """The dialog suggests the first free name; a name already taken is refused; a free
    one is saved to, and becomes the window's title."""
    source = tmp_path / "worked-example.mm"
    source.write_text('<map><node TEXT="Project"><node TEXT="Goals"/></node></map>', encoding="utf-8")
    (tmp_path / "worked-example.ink").write_text("- Earlier\n", encoding="utf-8")
    doc, _ = open_document(source)
    assert doc is not None and doc.path is None
    page = _Page()
    window = MapWindow(cast(ft.Page, page), doc, THEME, cast(Taskwarrior, FakeTaskwarrior()))
    window.control()
    window.redraw()
    _press(window, "Insert")

    (dialog,) = page.dialogs
    field = cast(FileNameDialog, window.saving.shown).field
    assert isinstance(dialog, ft.AlertDialog)
    assert field.value == "worked-example-2.ink"

    field.value = "worked-example"
    _click_button(dialog, "Save")
    assert field.error == "worked-example.ink already exists"
    assert page.dialogs == [dialog]

    field.value = "plans"
    _click_button(dialog, "Save")
    assert page.dialogs == []
    assert doc.path == tmp_path / "plans.ink" and doc.path.exists()
    assert page.title == "plans.ink — jiyuu"
    assert (tmp_path / "worked-example.ink").read_text(encoding="utf-8") == "- Earlier\n"


def test_a_save_that_fails_shows_a_banner_offering_to_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, page, path = _ink_window(tmp_path)
    _press(window, " ")  # the root cannot fold: nothing to save
    _press(window, "Arrow Right")
    _press(window, "Insert")

    def failing(_path: Path, _text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("jiyuu.document.write_text_atomically", failing)
    _run_saves(page, monkeypatch)
    (banner,) = page.dialogs
    assert "disk full" in cast(ft.Text, cast(ft.Banner, banner).content).value

    monkeypatch.undo()
    _click_button(banner, "Retry")
    assert page.dialogs == []
    _run_saves(page, monkeypatch)
    assert path.read_text(encoding="utf-8").count("  - ") == 3


def test_a_file_changed_on_disk_is_read_again_when_the_window_has_no_unsaved_change(tmp_path: Path) -> None:
    """The check made every second finds the change; nothing was edited in the window, so
    the file is read again with no banner, the node selected stays selected, and a sync is
    asked for."""
    window, page, path = _ink_window(tmp_path)
    window.select(window.mindmap.root.children[1])  # Risks
    window.saving.check_disk()
    assert page.dialogs == []

    path.write_text("- Project\n  - Goals\n  - Risks\n    - Foo\n", encoding="utf-8")
    window.saving.check_disk()
    assert page.dialogs == [] and not window.saving.doc.conflicted
    assert [child.text for child in window.mindmap.root.children[1].children] == ["Foo"]
    assert window.selected is window.mindmap.root.children[1]
    assert page.handlers()[-1] == window.tasks._sync  # pylint: disable=protected-access


@pytest.mark.parametrize("busy", ["unsaved change", "text field", "task dialog", "unreadable"])
def test_a_file_changed_on_disk_shows_the_banner_when_it_cannot_be_read_again_quietly(
    tmp_path: Path, busy: str
) -> None:
    """With an unsaved change, a text field or a task dialog open, or a file that no longer
    reads as a map, the banner is shown instead; a second check shows nothing more."""
    window, page, path = _ink_window(tmp_path)
    if busy == "unsaved change":
        window.saving.doc.dirty = True
    elif busy == "text field":
        window.start_editing(window.mindmap.root)
    elif busy == "task dialog":
        window.ask_task(window.mindmap.root.children[0])
    path.write_text("===== ink:body\n" if busy == "unreadable" else "- Edited elsewhere\n", encoding="utf-8")
    window.saving.check_disk()
    window.saving.check_disk()
    banner = page.dialogs[-1]
    assert isinstance(banner, ft.Banner) and len(page.dialogs) == (2 if busy == "task dialog" else 1)
    assert window.saving.doc.conflicted


def test_reload_from_the_banner_reads_the_file_again(tmp_path: Path) -> None:
    window, page, path = _ink_window(tmp_path)
    window.saving.doc.dirty = True
    path.write_text("- Edited elsewhere\n", encoding="utf-8")
    window.saving.check_disk()
    _click_button(page.dialogs[-1], "Reload")
    assert window.mindmap.root.text == "Edited elsewhere"


def test_the_check_drops_a_save_waiting_to_happen(tmp_path: Path) -> None:
    window, page, path = _ink_window(tmp_path)
    _press(window, "Arrow Right")
    _press(window, "Insert")
    path.write_text("- Edited elsewhere\n", encoding="utf-8")
    window.saving.check_disk()
    saves = [task for task in page.tasks if getattr(task.handler, "__name__", "") == "later"]
    assert all(task.cancelled for task in saves)


def test_a_field_closed_before_it_gets_the_keyboard_is_not_focused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opening the field asks for the keyboard once the field is on screen; if the field
    was closed by then, nothing is asked of it."""
    root, goals, _ = _tree()
    window, page = _window(root)
    window.select(goals)
    _press(window, "F2")
    field = _editing(window).field
    focused: list[ft.TextField] = []

    async def focus(self: ft.TextField) -> None:
        focused.append(self)

    monkeypatch.setattr(ft.TextField, "focus", focus)
    asyncio.run(window._focus_field(field))  # pylint: disable=protected-access
    _press(window, "Escape")
    asyncio.run(window._focus_field(field))  # pylint: disable=protected-access
    assert focused == [field]


def test_the_file_menu_exports_the_map_as_mm_to_a_new_file(tmp_path: Path) -> None:
    """The File menu's export item asks for a name, suggesting the first free `.mm` beside
    the map's file; an existing file is refused; a new one is written and read back as
    the same tree; cancelling writes nothing."""
    window, page, path = _ink_window(tmp_path)
    before = path.read_bytes()
    (tmp_path / "map.mm").write_text("<map/>", encoding="utf-8")
    strip = cast(ft.Container, cast(ft.Column, window.control()).controls[0])
    assert strip.bgcolor == THEME.root.background
    menu = cast(ft.Row, strip.content).controls[0]
    (file_menu,) = cast(ft.MenuBar, menu).controls
    (item,) = cast(ft.SubmenuButton, file_menu).controls
    cast(Callable[[object], None], cast(ft.MenuItemButton, item).on_click)(None)

    (dialog,) = page.dialogs
    field = cast(ft.AlertDialog, dialog).content
    text_field = cast(ft.TextField, cast(ft.Column, field).controls[1])
    assert text_field.value == "map-2.mm"

    text_field.value = "map"
    _click_button(dialog, "Export")
    assert text_field.error == "map.mm already exists"
    assert (tmp_path / "map.mm").read_text(encoding="utf-8") == "<map/>"

    text_field.value = "exported"
    _click_button(dialog, "Export")
    assert page.dialogs == []
    exported, _ = mm.read((tmp_path / "exported.mm").read_text(encoding="utf-8"))
    assert exported is not None
    assert [child.text for child in exported.root.children] == ["Goals", "Risks"]
    assert path.read_bytes() == before


def test_cancelling_an_export_writes_nothing(tmp_path: Path) -> None:
    window, page, _ = _ink_window(tmp_path)
    dialog = ask_export(
        cast(ft.Page, page), THEME, window.saving.doc, suffix=".mm", writer=mm.write, on_closed=window.take_keyboard
    )
    _click_button(dialog.dialog, "Cancel")
    assert page.dialogs == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["map.ink"]


def _task_dialog(window: MapWindow, node: Node) -> TaskDialog:
    dialog = window.ask_task(node)
    assert dialog is not None
    return dialog


def test_ctrl_t_opens_the_task_dialog_on_the_selected_node_but_not_on_the_root() -> None:
    root, goals, _ = _tree()
    window, page = _window(root)
    _press_with(window, ["Control Left"], "T")
    assert page.dialogs == []
    window.select(goals)
    _press_with(window, ["Control Left"], "T")
    assert len(page.dialogs) == 1
    assert cast(ft.Text, cast(ft.AlertDialog, page.dialogs[0]).title).value == "Make a task"


def test_saving_the_task_dialog_makes_the_node_a_task_and_can_be_undone() -> None:
    """Due date and priority typed, Save: the node is a task, selected, drawn with its
    label, the dialog closed and the keyboard given back with Ctrl no longer held."""
    root, goals, _ = _tree()
    io = goals.children[0]
    window, page = _window(root)
    _press(window, "Control Left")
    dialog = _task_dialog(window, io)
    dialog.due.value = "2026-10-25"
    dialog.priority.value = "H"
    _click_button(dialog.dialog, "Save")

    assert io.task == Task(due="2026-10-25", priority="H")
    assert window.selected is io and page.dialogs == []
    assert f"{CHECKBOX} I/O · 2026-10-25 · H" in [text.value for _, _, text in _boxes(window.drawing)]
    assert not window.ctrl_held
    assert page.tasks[-1].handler == cast(ft.KeyboardListener, window.keyboard).focus
    window.undo()
    assert io.task is None


def test_the_task_dialog_refuses_a_due_date_that_is_not_a_date() -> None:
    root, goals, _ = _tree()
    io = goals.children[0]
    window, page = _window(root)
    dialog = _task_dialog(window, io)
    dialog.due.value = "tomorrow"
    _click_button(dialog.dialog, "Save")
    assert io.task is None and len(page.dialogs) == 1 and dialog.due.error
    assert page.updates[-1] == (dialog.due,)


def test_the_task_dialog_edits_a_task_keeping_it_done_and_not_a_task_unmakes_it() -> None:
    root, goals, _ = _tree()
    io = goals.children[0]
    io.task = Task(done=True, due="2026-10-25", priority="M")
    window, page = _window(root)
    dialog = _task_dialog(window, io)
    assert (dialog.due.value, dialog.priority.value) == ("2026-10-25", "M")
    dialog.due.value, dialog.priority.value = "", "none"
    _click_button(dialog.dialog, "Save")
    assert io.task == Task(done=True)

    _click_button(_task_dialog(window, io).dialog, "Not a task")
    assert io.task is None and page.dialogs == []


def test_cancel_and_a_dialog_for_a_plain_node_offer_no_not_a_task() -> None:
    root, goals, _ = _tree()
    io = goals.children[0]
    window, page = _window(root)
    dialog = _task_dialog(window, io)
    labels = [cast(ft.Text, cast(ft.TextButton, b).content).value for b in dialog.dialog.actions]
    assert labels == ["Save", "Cancel"]
    _click_button(dialog.dialog, "Cancel")
    assert io.task is None and page.dialogs == [] and window.editor.version == 0


def test_ctrl_d_and_a_click_on_the_checkbox_tick_a_task_and_can_be_undone() -> None:
    root, goals, _ = _tree()
    io = goals.children[0]
    io.task = Task()
    window, _ = _window(root)
    window.select(io)
    _press_with(window, ["Control Left"], "D")
    assert io.task == Task(done=True)
    _press_with(window, ["Control Left"], "Z")
    assert io.task == Task()

    window.select(goals)
    rect = window.rects[io]
    _click(window, (rect.x + window.settings.pad_x + 2, rect.y + rect.height / 2))
    assert io.task == Task(done=True) and window.selected is io
    _click(window, (rect.x + rect.width - 2, rect.y + rect.height / 2))  # on the text
    assert io.task == Task(done=True)


def test_ctrl_d_on_a_plain_node_does_nothing() -> None:
    root, goals, _ = _tree()
    window, page = _window(root)
    window.select(goals)
    updates = len(page.updates)
    _press_with(window, ["Control Left"], "D")
    assert goals.task is None and len(page.updates) == updates


def _task_window(tmp_path: Path) -> tuple[MapWindow, _Page, Path, FakeTaskwarrior]:
    """A window over a `.ink` file whose Goals holds the task Foo, with a stand-in
    taskwarrior."""
    path = tmp_path / "map.ink"
    path.write_text("- Project\n  - Goals\n    - [ ] Foo\n  - Risks\n", encoding="utf-8")
    doc, _ = open_document(path)
    assert doc is not None
    page, tw = _Page(), FakeTaskwarrior()
    window = MapWindow(cast(ft.Page, page), doc, THEME, cast(Taskwarrior, tw))
    window.control()
    window.redraw()
    window.window_size = (800.0, 600.0)
    return window, page, path, tw


def _foo(window: MapWindow) -> Node:
    return window.mindmap.root.children[0].children[0]


def _run_sync(window: MapWindow) -> None:
    asyncio.run(window.tasks._sync())  # pylint: disable=protected-access


def test_the_window_syncs_its_tasks_and_draws_an_urgent_one(tmp_path: Path) -> None:
    """The first sync links Foo, asks for a save, and draws Foo urgent once taskwarrior
    gives it an urgency of at least 9."""
    window, page, _, tw = _task_window(tmp_path)
    assert page.handlers()[-1] == window.tasks._every_interval  # pylint: disable=protected-access
    _run_sync(window)
    foo = _foo(window)
    assert foo.task_link is not None and window.drawing.urgent == set()
    assert any(getattr(handler, "__name__", "") == "later" for handler in page.handlers())

    tw.urgency[foo.task_link.uuid] = 9.2
    _run_sync(window)
    assert window.drawing.urgent == {foo}
    fill, border, _ = _box(window.drawing, f"{CHECKBOX} Foo")
    assert (fill.paint.color, border.paint.color, border.paint.stroke_width) == (
        THEME.urgent.background, THEME.urgent.text, 3
    )
    window.select(foo)
    assert fill.paint.color == THEME.selection.background and border.paint.color == THEME.urgent.text


def test_a_task_ticked_done_is_no_longer_drawn_urgent() -> None:
    root, goals, _ = _tree()
    io = goals.children[0]
    io.task = Task(done=True)
    drawing = MapDrawing(THEME, SETTINGS)
    drawing.urgent = {io}
    _draw(drawing, root)
    fill, border, _ = _box(drawing, f"{CHECKBOX_DONE} I/O")
    assert fill.paint.color == THEME.task_done.background and border.paint.color == THEME.edge


def test_a_change_made_in_taskwarrior_reaches_the_window(tmp_path: Path) -> None:
    window, _, _, tw = _task_window(tmp_path)
    _run_sync(window)
    tw.tick()
    tw.edit(cast(TaskLink, _foo(window).task_link).uuid, status="completed")
    _run_sync(window)
    assert cast(Task, _foo(window).task).done
    assert _box(window.drawing, f"{CHECKBOX_DONE} Foo")[0].paint.color == THEME.task_done.background


def test_a_task_deleted_in_taskwarrior_leaves_the_window_with_the_root_selected(tmp_path: Path) -> None:
    window, _, _, tw = _task_window(tmp_path)
    _run_sync(window)
    foo = _foo(window)
    window.select(foo)
    tw.tick()
    tw.edit(cast(TaskLink, foo.task_link).uuid, status="deleted")
    _run_sync(window)
    assert window.mindmap.root.children[0].children == [] and window.selected is window.mindmap.root


def test_a_result_for_a_map_changed_during_the_sync_is_dropped_and_the_sync_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _, _, tw = _task_window(tmp_path)
    real_run_sync = tasksync.run_sync
    runs: list[int] = []

    def changing_meanwhile(
        snap: tasksync.Snapshot, taskwarrior: Taskwarrior, map_path: Path, map_time: datetime
    ) -> tasksync.SyncResult:
        runs.append(1)
        if len(runs) == 1:
            window.editor.version += 1  # as an edit made while the sync ran
        return real_run_sync(snap, taskwarrior, map_path, map_time)

    monkeypatch.setattr("jiyuu.ui.tasks.tasksync.run_sync", changing_meanwhile)
    _run_sync(window)
    assert len(runs) == 2 and _foo(window).task_link is not None
    assert tw.calls.count("import") == 2


def test_without_taskwarrior_the_window_says_so_once_and_does_not_sync(tmp_path: Path) -> None:
    window, page, _, tw = _task_window(tmp_path)
    tw.missing = True
    _run_sync(window)
    _run_sync(window)
    banners = [d for d in page.dialogs if isinstance(d, ft.Banner)]
    assert len(banners) == 1 and "cannot be run" in cast(ft.Text, banners[0].content).value
    assert "export" not in tw.calls and _foo(window).task_link is None


def test_a_failing_sync_is_reported_once(tmp_path: Path) -> None:
    window, page, _, tw = _task_window(tmp_path)
    tw.failing = TaskwarriorError("task import: disk full")
    _run_sync(window)
    _run_sync(window)
    banners = [d for d in page.dialogs if isinstance(d, ft.Banner)]
    assert len(banners) == 1 and "disk full" in cast(ft.Text, banners[0].content).value
    _click_button(banners[0], "Close")
    assert page.dialogs == []


def test_a_map_with_no_task_is_not_synced(tmp_path: Path) -> None:
    window, _, path, tw = _task_window(tmp_path)
    path.write_text("- Project\n", encoding="utf-8")
    window.saving.check_disk()
    _run_sync(window)
    assert tw.calls == []


def test_a_save_asks_for_a_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    window, page, _, _ = _task_window(tmp_path)
    window.tasks.running = False
    _press(window, "Arrow Right")
    _press(window, "Insert")
    _submit(window, "Bar")
    _run_saves(page, monkeypatch)
    assert page.handlers()[-1] == window.tasks._sync  # pylint: disable=protected-access


def test_a_sync_asked_for_while_one_runs_runs_after_it() -> None:
    root, _, _ = _tree()
    window, page = _window(root)
    window.tasks.request()
    tasks = len(page.tasks)
    window.tasks.request()
    assert window.tasks.again and len(page.tasks) == tasks


def test_the_task_dialog_reads_a_date_taskwarrior_understands(tmp_path: Path) -> None:
    window, _, _, tw = _task_window(tmp_path)
    tw.dates["tomorrow"] = "2026-10-21"
    goals = window.mindmap.root.children[0]
    dialog = _task_dialog(window, goals)
    dialog.due.value = "tomorrow"
    _click_button(dialog.dialog, "Save")
    assert goals.task == Task(due="2026-10-21")


def _unmatched_window(tmp_path: Path, count: int = 1) -> tuple[MapWindow, _Page, Path]:
    """A window just shown over a file with `count` tasks whose lines were removed by hand."""
    path = tmp_path / "map.ink"
    links = [TaskLink(f"{n}" * 8, "20270101T103003Z", f"Foo {n}", Task(), "map.Goals") for n in range(count)]
    goals = Node(text="Goals", side="right")
    text = mapfile.dump(MindMap(root=Node(text="Project", children=[goals]), unmatched_tasks=links))
    path.write_text(text, encoding="utf-8")
    doc, _ = open_document(path)
    assert doc is not None
    page = _Page()
    window = MapWindow(cast(ft.Page, page), doc, THEME, cast(Taskwarrior, FakeTaskwarrior()))
    window.control()
    window.redraw()
    _resize(window)
    return window, page, path


def _resize(window: MapWindow) -> None:
    """Tells the window its size, as Flet does when it is shown and at each change."""
    event = cast(ft.LayoutSizeChangeEvent, type("Size", (), {"width": 800.0, "height": 600.0})())
    window._on_size_change(event)  # pylint: disable=protected-access


def _message(dialog: ft.DialogControl) -> str:
    """The text of a banner."""
    return cast(ft.Text, cast(ft.Banner, dialog).content).value


def test_tasks_no_longer_in_the_map_are_asked_about_once(tmp_path: Path) -> None:
    """Five of them are named; a later change of the window's size does not ask again."""
    window, page, _ = _unmatched_window(tmp_path, 7)
    (banner,) = page.dialogs
    assert _message(banner) == (
        "7 tasks are no longer in the map:\n"
        + "".join(f"map.Goals: Foo {n}\n" for n in range(5))
        + "and 2 more"
    )
    _click_button(banner, "Not now")
    _resize(window)
    assert not page.dialogs and len(window.mindmap.unmatched_tasks) == 7 and window.editor.version == 0


@pytest.mark.parametrize("label, orphans", [("Delete in taskwarrior", 1), ("Keep in taskwarrior", 0)])
def test_the_answer_about_a_task_is_saved_and_can_be_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str, orphans: int
) -> None:
    window, page, path = _unmatched_window(tmp_path)
    assert _message(page.dialogs[0]) == "1 task is no longer in the map:\nmap.Goals: Foo 0"
    _click_button(page.dialogs[0], label)
    assert not page.dialogs
    _run_saves(page, monkeypatch)
    saved, _ = mapfile.load(path)
    assert saved is not None and not saved.unmatched_tasks and len(saved.orphan_tasks) == orphans

    window.undo()
    assert len(window.mindmap.unmatched_tasks) == 1 and not window.mindmap.orphan_tasks


def test_the_question_waits_for_any_other_banner(tmp_path: Path) -> None:
    """One shown over it is closed first; the question is then shown again."""
    window, page, _ = _unmatched_window(tmp_path)
    window.saving.notify("Something else.")
    (banner,) = page.dialogs
    assert _message(banner) == "Something else."
    _click_button(banner, "Close")
    assert ["no longer in the map" in _message(dialog) for dialog in page.dialogs] == [True]


def test_reading_the_file_again_asks_about_its_own_tasks(tmp_path: Path) -> None:
    """The question about the map shown before is dropped."""
    window, page, path = _unmatched_window(tmp_path)
    text = path.read_text(encoding="utf-8")
    path.write_text("- Project\n", encoding="utf-8")
    window.saving.check_disk()
    assert not page.dialogs and window.saving.question is None
    path.write_text(text, encoding="utf-8")
    window.saving.check_disk()
    assert len(page.dialogs) == 1 and "Foo 0" in _message(page.dialogs[0])


def test_reloading_from_the_banner_drops_the_question_about_the_map_before(tmp_path: Path) -> None:
    window, page, path = _unmatched_window(tmp_path)
    window.saving.doc.dirty = True
    path.write_text("- Project\n", encoding="utf-8")
    window.saving.check_disk()
    _click_button(page.dialogs[0], "Reload")
    assert not page.dialogs and window.saving.question is None


def test_a_file_with_text_after_a_marker_says_which_line_when_reloaded(tmp_path: Path) -> None:
    """The map shown stays; once the line is corrected, the file is read."""
    window, page, path = _unmatched_window(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "  - Goals ^7be4\n" in text
    path.write_text(text.replace("^7be4", "^7be4 x"), encoding="utf-8")
    window.saving.check_disk()
    _click_button(page.dialogs[0], "Reload")
    (banner,) = page.dialogs
    assert "could not be read: line 6: there is text after the marker ^7be4" in _message(banner)
    path.write_text(text.replace("Goals", "Main goals"), encoding="utf-8")
    _click_button(banner, "Reload")
    assert (window.mindmap.root.children[0].text, window.mindmap.root.children[0].side) == ("Main goals", "right")


@pytest.mark.parametrize("dismissed", [False, True])
def test_the_question_is_shown_again_once_the_project_is_known(tmp_path: Path, dismissed: bool) -> None:
    """A sync reads it from taskwarrior. A question already answered does not come back."""
    window, page, _ = _unmatched_window(tmp_path)
    links = window.mindmap.unmatched_tasks
    links[0] = TaskLink(links[0].uuid, links[0].synced, "Foo 0", Task())
    window._ask_unmatched()  # pylint: disable=protected-access
    assert _message(page.dialogs[0]) == "1 task is no longer in the map:\nFoo 0"
    if dismissed:
        _click_button(page.dialogs[0], "Not now")
    window.apply_sync(tasksync.SyncResult(projects={links[0].uuid: "map.Goals"}))
    messages = [_message(dialog) for dialog in page.dialogs]
    assert messages == ([] if dismissed else ["1 task is no longer in the map:\nmap.Goals: Foo 0"])
    assert links[0].project == "map.Goals"


def _labels(window: MapWindow) -> list[str | None]:
    """The text drawn in every box."""
    return [text.value for _, _, text in _boxes(window.drawing)]


def _attributes_dialog(window: MapWindow, node: Node) -> AttributesDialog:
    """The dialog Ctrl+E opens on `node`."""
    window.select(node)
    _press_with(window, ["Control Left"], "E")
    assert isinstance(window.node_dialog, AttributesDialog)
    return window.node_dialog


def _type(dialog: AttributesDialog, *pairs: tuple[str, str]) -> None:
    """Types a name and a value in each of the last rows."""
    for row, (name, value) in zip(dialog.rows[-len(pairs) :], pairs, strict=True):
        row.name.value, row.value.value = name, value


def test_the_attributes_dialog_changes_them_in_one_undo_step() -> None:
    """Opened with Ctrl+E, on the root too: a value changed, a row removed and one added."""
    root, goals, _ = _tree()
    goals.attributes = {"status": "draft", "cost": "12"}
    window, page = _window(root)
    _press_with(window, ["Control Left"], "E")
    assert isinstance(window.node_dialog, AttributesDialog) and len(window.node_dialog.rows) == 1
    assert not window.saving.can_reload()
    _type(window.node_dialog, ("owner", "Jane Doe"))
    _click_button(page.dialogs[0], "Save")
    assert root.attributes == {"owner": "Jane Doe"} and page.dialogs == []
    assert window.node_dialog is None and window.saving.can_reload() and not window.ctrl_held
    assert page.tasks[-1].handler == cast(ft.KeyboardListener, window.keyboard).focus

    dialog = _attributes_dialog(window, goals)
    dialog.rows[0].value.value = "ready"
    dialog.remove(dialog.rows[1])
    _click_button(dialog.dialog, "Add")
    _type(dialog, (" full name ", " John Smith "))
    assert len(dialog.list.controls) == 2
    _click_button(dialog.dialog, "Save")
    assert goals.attributes == {"status": "ready", "full name": "John Smith"} and window.selected is goals
    assert "Goals · status: ready · full name: John Smith" in _labels(window)
    window.undo()
    assert goals.attributes == {"status": "draft", "cost": "12"}
    assert "Goals · status: draft · cost: 12" in _labels(window)


def test_the_attributes_dialog_says_why_it_refuses() -> None:
    """And stays open, until what it refused is changed."""
    root, goals, _ = _tree()
    goals.attributes = {"a": "1"}
    window, page = _window(root)
    dialog = _attributes_dialog(window, goals)
    _click_button(dialog.dialog, "Add")
    for typed, error in (
        (("", "2"), "a name is needed"),
        (("a", "2"), "this name is used twice"),
        (("b\nc", "2"), "must be on one line"),
    ):
        _type(dialog, typed)
        _click_button(dialog.dialog, "Save")
        assert dialog.rows[1].name.error == error and page.updates[-1] == (dialog.list,)
    _type(dialog, ("b", "2\n3"))
    _click_button(dialog.dialog, "Save")
    assert (dialog.rows[1].name.error, dialog.rows[1].value.error) == (None, "must be on one line")
    assert goals.attributes == {"a": "1"} and len(page.dialogs) == 1
    _type(dialog, ("", ""))
    version = window.editor.version
    _click_button(dialog.dialog, "Save")
    assert goals.attributes == {"a": "1"} and page.dialogs == [] and window.editor.version == version


def test_the_attributes_dialog_keeps_what_was_not_touched_and_cancel_changes_nothing() -> None:
    """A file can hold a value with spaces around it or with line breaks."""
    root, goals, _ = _tree()
    goals.attributes = {" a ": " x\ny "}
    window, page = _window(root)
    dialog = _attributes_dialog(window, goals)
    _click_button(dialog.dialog, "Add")
    _type(dialog, ("b", ""))
    _click_button(dialog.dialog, "Save")
    assert goals.attributes == {" a ": " x\ny ", "b": ""}
    dialog = _attributes_dialog(window, goals)
    dialog.remove(dialog.rows[0])
    _click_button(dialog.dialog, "Cancel")
    assert len(goals.attributes) == 2 and page.dialogs == []


def test_a_dialog_saved_on_a_node_removed_meanwhile_does_nothing() -> None:
    """A sync can remove a task's node while the dialog is open."""
    root, goals, _ = _tree()
    window, page = _window(root)
    dialog = _attributes_dialog(window, goals)
    _type(dialog, ("a", "1"))
    window.apply_sync(tasksync.SyncResult(removed=[goals]))
    _click_button(dialog.dialog, "Save")
    assert window.selected is root and not goals.attributes and page.dialogs == []


def test_ctrl_h_hides_and_shows_attributes_without_changing_the_map(tmp_path: Path) -> None:
    """Neither the file nor the undo history; the text field never holds the attributes."""
    window, _, _ = _ink_window(tmp_path)
    goals = window.mindmap.root.children[0]
    window.editor.set_attributes(goals, {"status": "draft"})
    window.redraw()
    version, dirty, width = window.editor.version, window.saving.doc.dirty, window.rects[goals].width
    assert "Goals · status: draft" in _labels(window)
    window.start_editing(goals)
    assert _editing(window).field.value == "Goals"
    window.finish_editing(keep=True)
    _press_with(window, ["Control Left"], "H")
    assert "Goals" in _labels(window) and window.rects[goals].width < width
    _press_with(window, ["Control Left"], "H")
    assert "Goals · status: draft" in _labels(window) and window.rects[goals].width == width
    assert (window.editor.version, window.saving.doc.dirty) == (version, dirty)


def _coloured_window(tmp_path: Path) -> tuple[MapWindow, Node, Path]:
    """A window on a map whose rules draw `status: blocked` red, with the node Foo."""
    path = tmp_path / "map.ink"
    header = "===== ink:meta\nkind: mindmap\ncolors:\n  status: {blocked: red}\n===== ink:body\n"
    path.write_text(header + "- Project\n  - Foo\n    - Bar\n", encoding="utf-8")
    doc, _ = open_document(path)
    assert doc is not None
    window = MapWindow(cast(ft.Page, _Page()), doc, THEME)
    window.control()
    window.redraw()
    return window, window.mindmap.root.children[0], path


def test_a_node_takes_the_colour_of_its_rule_at_once_and_loses_it_on_undo(tmp_path: Path) -> None:
    """Not its child, and also while attributes are hidden."""
    window, foo, _ = _coloured_window(tmp_path)
    plain, red = THEME.levels[0].background, THEME.named["red"].background
    assert _colour_of(window, foo) == plain
    _type(_attributes_dialog(window, foo), ("status", "blocked"))
    assert window.node_dialog is not None
    _click_button(window.node_dialog.dialog, "Save")
    assert _colour_of(window, foo) == THEME.selection.background
    window.select(window.mindmap.root)
    assert _colour_of(window, foo) == red and _colour_of(window, foo.children[0]) == THEME.levels[1].background
    _press_with(window, ["Control Left"], "H")
    assert _colour_of(window, foo) == red
    window.undo()
    window.select(window.mindmap.root)
    assert _colour_of(window, foo) == plain


def test_selection_done_and_urgent_come_before_a_rule(tmp_path: Path) -> None:
    window, foo, _ = _coloured_window(tmp_path)
    foo.attributes = {"status": "blocked"}
    foo.task = Task()
    window.drawing.urgent = {foo}
    window.redraw()
    assert _colour_of(window, foo) == THEME.urgent.background
    foo.task = Task(done=True)
    window.redraw()
    assert _colour_of(window, foo) == THEME.task_done.background
    window.select(foo)
    assert _colour_of(window, foo) == THEME.selection.background


def test_rules_changed_in_the_file_apply_when_it_is_read_again(tmp_path: Path) -> None:
    window, foo, path = _coloured_window(tmp_path)
    foo.attributes = {"status": "blocked"}
    text = path.read_text(encoding="utf-8").replace("blocked: red", "blocked: green")
    mindmap, _ = mapfile.read(text.replace("- Foo", "- Foo  {status: blocked}"))
    assert mindmap is not None
    window.show_map(mindmap)
    assert _colour_of(window, mindmap.root.children[0]) == THEME.named["green"].background
