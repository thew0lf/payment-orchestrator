from __future__ import annotations

import json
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


def test_loader_creates_the_log_type_then_updates_or_creates_each_rule_by_title(capsys):
    sys.path.insert(0, str(ROOT))
    import load

    reqs = load.requests()
    assert len(reqs) == len(RULES)
    assert {r["category"] for r in reqs} == {"cloudtrail", "payorch_audit"}

    class Fake:
        def __init__(self, existing):
            self.existing, self.calls = existing, []

        def call(self, method, path, body=None, content_type="application/json"):
            self.calls.append((method, path.split("?")[0]))
            if path.startswith("/_plugins/_security_analytics/logtype/_search"):
                return 200, {"hits": {"hits": []}}
            if path.startswith(load.API + "/_search"):
                title = json.loads(body)["query"]["nested"]["query"]["match_phrase"]["rule.title"]
                return 200, {"hits": {"hits": [{"_id": "x1"}] if title in self.existing else []}}
            return 201, {}

    fake = Fake({reqs[0]["title"]})
    assert load.send(fake, reqs) == 0
    assert ("POST", "/_plugins/_security_analytics/logtype") in fake.calls
    assert ("PUT", load.API + "/x1") in fake.calls
    assert sum(1 for c in fake.calls if c == ("POST", load.API)) == len(reqs) - 1
    capsys.readouterr()
    assert load.main(["--dry-run"]) == 0
    assert capsys.readouterr().out.count("\n") == len(RULES)
