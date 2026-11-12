"""Declarative risk rules.

A rule uses the shared rule shape from the design note: a one-level `all` / `any` tree of typed
conditions, an action, and a lifecycle `mode` (`shadow` rules are evaluated and reported but never
change the decision). Rules are data in YAML; nothing here evaluates code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

SEVERITY = {"approve": 0, "review": 1, "step_up": 2, "decline": 3}
OPS = {"equals", "not_equals", "is_any_of", "is_none_of", "is_over", "is_under", "between", "is_true"}


@dataclass(frozen=True)
class Rule:
    id: str
    version: int
    action: str
    reason: str
    when: dict[str, Any]
    mode: str = "live"


@dataclass
class RuleResult:
    rule: Rule
    shadow: bool


@dataclass
class RuleSet:
    rules: list[Rule] = field(default_factory=list)

    @classmethod
    def from_yaml(cls, text: str) -> "RuleSet":
        doc = yaml.safe_load(text) or {}
        rules = []
        for r in doc.get("rules", []):
            rule = Rule(id=r["id"], version=int(r.get("version", 1)), action=r["action"], reason=r.get("reason", ""), when=r["when"], mode=r.get("mode", "live"))
            validate(rule)
            rules.append(rule)
        return cls(rules)

    def evaluate(self, facts: dict[str, Any]) -> list[RuleResult]:
        return [RuleResult(r, r.mode == "shadow") for r in self.rules if matches(r.when, facts)]


def validate(rule: Rule) -> None:
    if rule.action not in SEVERITY:
        raise ValueError(f"rule {rule.id}: unknown action {rule.action}")
    if rule.mode not in ("live", "shadow"):
        raise ValueError(f"rule {rule.id}: unknown mode {rule.mode}")
    _validate_tree(rule.id, rule.when, depth=0)


def _validate_tree(rule_id: str, node: dict[str, Any], depth: int) -> None:
    if node.get("op") in ("all", "any"):
        if depth > 1:
            raise ValueError(f"rule {rule_id}: nesting is limited to one level")
        for child in node.get("children", []):
            _validate_tree(rule_id, child, depth + 1)
        return
    if node.get("op") not in OPS or "field" not in node:
        raise ValueError(f"rule {rule_id}: bad condition {node}")


def matches(node: dict[str, Any], facts: dict[str, Any]) -> bool:
    op = node.get("op")
    if op == "all":
        return all(matches(c, facts) for c in node.get("children", []))
    if op == "any":
        return any(matches(c, facts) for c in node.get("children", []))
    value = facts.get(node["field"])
    if value is None:
        return False
    if op == "equals":
        return value == node["value"]
    if op == "not_equals":
        return value != node["value"]
    if op == "is_any_of":
        return value in node["values"]
    if op == "is_none_of":
        return value not in node["values"]
    if op == "is_over":
        return value > node["value"]
    if op == "is_under":
        return value < node["value"]
    if op == "between":
        lo, hi = node["values"]
        return lo <= value <= hi
    if op == "is_true":
        return bool(value)
    return False
