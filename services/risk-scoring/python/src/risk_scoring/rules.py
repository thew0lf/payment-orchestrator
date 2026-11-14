"""Declarative risk rules.

A rule uses the shared RuleFilter (`risk_scoring.filter`, contracts/rules): a one-level `all` / `any`
tree of typed conditions, an action, and a lifecycle `mode` (`shadow` rules are evaluated and reported but never
change the decision). Rules are data in YAML; nothing here evaluates code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from . import filter as rule_filter

SEVERITY = {"approve": 0, "review": 1, "step_up": 2, "decline": 3}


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
    try:
        rule_filter.validate(node, depth)
    except ValueError as e:
        raise ValueError(f"rule {rule_id}: {e}") from None


matches = rule_filter.matches
