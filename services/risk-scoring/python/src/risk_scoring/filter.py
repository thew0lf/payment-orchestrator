"""RuleFilter: the condition tree shared by routing rules, risk rules and alert subscriptions.

The shape is contracts/rules/filter.schema.json and every evaluator passes
contracts/rules/fixtures.yaml. A condition on a field the facts do not have is false, whatever the
operator. Numbers compare by value (an integer equals the same decimal); a string never equals a
number and a boolean is not a number.
"""
from __future__ import annotations

import re
from typing import Any

FIELD = re.compile(r"^[a-z][a-z0-9_]*$")

OPS = {"equals", "not_equals", "is_any_of", "is_none_of", "starts_with", "is_over", "is_under", "is_at_least", "is_at_most", "between", "is_true"}
LIST_OPS = {"is_any_of", "is_none_of", "starts_with"}
NUMBER_OPS = {"is_over", "is_under", "is_at_least", "is_at_most"}


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _same(a: Any, b: Any) -> bool:
    if _num(a) and _num(b):
        return a == b
    return type(a) is type(b) and a == b


def validate(node: dict[str, Any], depth: int = 0) -> None:
    """Raises ValueError for anything the schema refuses."""
    if not isinstance(node, dict):
        raise ValueError(f"not a filter: {node!r}")
    if node.get("op") in ("all", "any"):
        if depth > 1:
            raise ValueError("nesting is limited to one level")
        if set(node) - {"op", "children"}:
            raise ValueError("a group has only op and children")
        children = node.get("children")
        if not isinstance(children, list) or not children:
            raise ValueError("a group needs at least one condition")
        for child in children:
            validate(child, depth + 1)
        return
    if depth == 0:
        raise ValueError("a filter is a group, not a single condition")
    if set(node) - {"field", "op", "value", "values"}:
        raise ValueError(f"unknown property in {node}")
    if not isinstance(node.get("field"), str) or not FIELD.match(node["field"]):
        raise ValueError(f"field {node.get('field')!r} must be lower case letters, digits and underscores")
    op = node.get("op")
    if op not in OPS or not isinstance(node.get("field"), str):
        raise ValueError(f"bad condition {node}")
    values = node.get("values")
    if op in LIST_OPS and (not isinstance(values, list) or not values):
        raise ValueError(f"{op} needs values")
    if op == "between" and (not isinstance(values, list) or len(values) != 2 or not all(_num(v) for v in values)):
        raise ValueError("between needs two numbers")
    if op in ("equals", "not_equals") and "value" not in node:
        raise ValueError(f"{op} needs a value")
    if op in NUMBER_OPS and not _num(node.get("value")):
        raise ValueError(f"{op} needs a number")


def matches(node: dict[str, Any], facts: dict[str, Any]) -> bool:
    op = node.get("op")
    if op == "all":
        return all(matches(c, facts) for c in node["children"])
    if op == "any":
        return any(matches(c, facts) for c in node["children"])
    if node["field"] not in facts or facts[node["field"]] is None:
        return False
    v = facts[node["field"]]
    if op == "equals":
        return _same(v, node["value"])
    if op == "not_equals":
        return not _same(v, node["value"])
    if op == "is_any_of":
        return any(_same(v, x) for x in node["values"])
    if op == "is_none_of":
        return not any(_same(v, x) for x in node["values"])
    if op == "starts_with":
        return isinstance(v, str) and any(isinstance(p, str) and p and v.startswith(p) for p in node["values"])
    if op == "is_true":
        return v is True
    if not _num(v):
        return False
    if op == "is_over":
        return v > node["value"]
    if op == "is_under":
        return v < node["value"]
    if op == "is_at_least":
        return v >= node["value"]
    if op == "is_at_most":
        return v <= node["value"]
    if op == "between":
        lo, hi = node["values"]
        return lo <= v <= hi
    return False
