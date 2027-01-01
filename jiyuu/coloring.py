"""Which colour a node is drawn in because of its attributes, by rules the map holds.

The rules are under `colors` in the map's `ink:meta` (`MindMap.meta`), written by hand or by
another program: for an attribute's name, the colour for each of its values.

    colors:
      status: {blocked: red, draft: orange, ready: green}
      owner: {Jane Doe: blue}

Names and values must match exactly, and a value is compared whole. If several rules match a
node, the attribute listed first in `colors` decides. A rule colours the node that has the
attribute, and not its children.

A colour is one of `COLOR_NAMES`, and each theme says how it is drawn (`theme.Theme.named`),
so that a map stays readable in every theme. This module only finds the name.

YAML reads an unquoted `12`, `true` or `2026-10-25` as something other than text, which no
attribute is ever equal to. Such a name or value has to be quoted in the rules.
"""

from __future__ import annotations

from collections.abc import Mapping

from .model import Node

#: The `ink:meta` key the rules are under.
COLORS_KEY = "colors"

#: The colours a rule can name.
COLOR_NAMES = ("red", "orange", "yellow", "green", "blue", "purple")

#: A colour name for each value of each attribute that has rules, in the order they decide.
Rules = Mapping[str, Mapping[str, str]]


def read_rules(value: object) -> tuple[Rules, list[str]]:
    """The rules in `value`, what a map's header has under `COLORS_KEY` (`None` if nothing),
    and what is wrong with each part that is not one, which is left out."""
    if value is None:
        return {}, []
    if not isinstance(value, dict):
        return {}, [f"{COLORS_KEY} is not a mapping from attribute names to colours; ignored"]
    rules: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    for name, by_value in value.items():
        if not isinstance(name, str):
            problems.append(f"{COLORS_KEY}: the name {_as_read(name)} is not text; put it in quotes")
        elif isinstance(by_value, dict):
            rules[name], wrong = _read_attribute(name, by_value)
            problems += wrong
        elif by_value is not None:
            problems.append(f"{COLORS_KEY}: {name!r} is not a mapping from values to colours; ignored")
    return rules, problems


def _read_attribute(name: str, by_value: Mapping[object, object]) -> tuple[dict[str, str], list[str]]:
    """The rules for the attribute `name`, and what is wrong with the others."""
    rules: dict[str, str] = {}
    problems: list[str] = []
    for value, color in by_value.items():
        if not isinstance(value, str):
            problems.append(f"{COLORS_KEY}: the value {_as_read(value)} of {name!r} is not text; put it in quotes")
        elif not isinstance(color, str) or color not in COLOR_NAMES:
            names = ", ".join(COLOR_NAMES)
            problems.append(f"{COLORS_KEY}: {color!r}, for {name}: {value}, is not one of {names}; ignored")
        else:
            rules[value] = color
    return rules, problems


def _as_read(key: object) -> str:
    """`key`, which YAML did not read as text, close to how it is written in YAML."""
    return {None: "null", True: "true", False: "false"}[key] if key is None or isinstance(key, bool) else str(key)


def color_name(node: Node, rules: Rules) -> str | None:
    """The name of the colour `rules` give `node`, or `None` if none of them matches it."""
    for name, by_value in rules.items():
        if name in node.attributes and node.attributes[name] in by_value:
            return by_value[node.attributes[name]]
    return None
