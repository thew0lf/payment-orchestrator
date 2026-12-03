"""A small Sigma evaluator for replay tests: selections of field matches with the contains,
startswith, endswith, re and exists modifiers, and conditions built from and, or, not,
parentheses, `1 of name*` and `all of name*`. Fields are dotted paths into the OCSF or audit
JSON. The same rule files load into OpenSearch Security Analytics."""
from __future__ import annotations

import fnmatch
import re
from typing import Any

import yaml


def get(event: dict[str, Any], path: str) -> Any:
    cur: Any = event
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def match_value(actual: Any, expected: Any, mods: list[str]) -> bool:
    if "exists" in mods:
        return (actual is not None) == bool(expected)
    if actual is None:
        return expected is None
    if isinstance(actual, list):
        return any(match_value(a, expected, mods) for a in actual)
    a, e = str(actual), str(expected)
    if isinstance(expected, bool) or isinstance(actual, bool):
        return str(actual).lower() == str(expected).lower()
    if "re" in mods:
        return re.search(e, a) is not None
    a, e = a.lower(), e.lower()
    if "contains" in mods:
        return e in a
    if "startswith" in mods:
        return a.startswith(e)
    if "endswith" in mods:
        return a.endswith(e)
    return a == e


def match_selection(event: dict[str, Any], sel: dict[str, Any] | list) -> bool:
    if isinstance(sel, list):  # a list of maps: any of them
        return any(match_selection(event, s) for s in sel)
    for key, expected in sel.items():
        field, *mods = key.split("|")
        values = expected if isinstance(expected, list) else [expected]
        hits = [match_value(get(event, field), v, mods) for v in values]
        if not (all(hits) if "all" in mods else any(hits)):
            return False
    return True


class Rule:
    def __init__(self, doc: dict[str, Any]):
        for k in ("title", "id", "status", "level", "logsource", "detection"):
            if k not in doc:
                raise ValueError(f"rule is missing {k}")
        self.doc = doc
        self.id = doc["id"]
        det = dict(doc["detection"])
        self.condition = det.pop("condition")
        self.selections = det

    @classmethod
    def load(cls, path) -> "Rule":
        return cls(yaml.safe_load(open(path)))

    def matches(self, event: dict[str, Any]) -> bool:
        results = {name: match_selection(event, sel) for name, sel in self.selections.items()}
        return Condition(self.condition, results).parse()


class Condition:
    TOKEN = re.compile(r"\s*(\(|\)|\band\b|\bor\b|\bnot\b|\b1 of\b|\ball of\b|[A-Za-z0-9_*]+)")

    def __init__(self, text: str, results: dict[str, bool]):
        self.tokens = [t for t in self.TOKEN.findall(text) if t.strip()]
        self.results = results
        self.i = 0

    def parse(self) -> bool:
        v = self._or()
        if self.i != len(self.tokens):
            raise ValueError(f"unexpected {self.tokens[self.i]}")
        return v

    def _peek(self) -> str | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def _or(self) -> bool:
        v = self._and()
        while self._peek() == "or":
            self.i += 1
            v = self._and() or v
        return v

    def _and(self) -> bool:
        v = self._not()
        while self._peek() == "and":
            self.i += 1
            v = self._not() and v
        return v

    def _not(self) -> bool:
        if self._peek() == "not":
            self.i += 1
            return not self._not()
        return self._atom()

    def _atom(self) -> bool:
        t = self.tokens[self.i]
        self.i += 1
        if t == "(":
            v = self._or()
            self.i += 1
            return v
        if t in ("1 of", "all of"):
            pattern = self.tokens[self.i]
            self.i += 1
            names = [n for n in self.results if fnmatch.fnmatch(n, pattern)]
            if not names:
                raise ValueError(f"no selection matches {pattern}")
            vals = [self.results[n] for n in names]
            return any(vals) if t == "1 of" else all(vals)
        if t not in self.results:
            raise ValueError(f"unknown selection {t}")
        return self.results[t]
