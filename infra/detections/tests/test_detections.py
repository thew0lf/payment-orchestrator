from __future__ import annotations

import pathlib
import sys
import uuid

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sigma import Condition, Rule  # noqa: E402

RULES = {p.stem: Rule.load(p) for p in sorted((ROOT / "rules").glob("*.yml"))}
CASES = yaml.safe_load((ROOT / "tests" / "cases.yaml").read_text())


def test_every_rule_has_replay_cases_and_a_unique_uuid():
    assert set(RULES) == set(CASES)
    ids = [r.id for r in RULES.values()]
    assert len(ids) == len(set(ids)) and all(uuid.UUID(i) for i in ids)
    assert all(r.doc["level"] in ("low", "medium", "high", "critical") for r in RULES.values())


@pytest.mark.parametrize("name", sorted(CASES))
def test_rule_fires_on_its_cases_and_only_those(name):
    rule = RULES[name]
    for e in CASES[name]["fires"]:
        assert rule.matches(e), (name, e)
    for e in CASES[name]["quiet"]:
        assert not rule.matches(e), (name, e)


def test_condition_grammar():
    r = {"sel_a": True, "sel_b": False, "filter": False}
    assert Condition("1 of sel_* and not filter", r).parse()
    assert not Condition("all of sel_*", r).parse()
    assert Condition("(sel_b or sel_a) and not (filter or sel_b)", r).parse()
    with pytest.raises(ValueError):
        Condition("sel_c", r).parse()
