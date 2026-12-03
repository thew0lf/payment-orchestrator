"""The shared RuleFilter fixtures in contracts/rules, run against the Python evaluator."""
from __future__ import annotations

import json
import pathlib

import jsonschema
import pytest
import yaml

from risk_scoring.filter import matches, validate

RULES = pathlib.Path(__file__).resolve().parents[4] / "contracts" / "rules"
FIXTURES = yaml.safe_load((RULES / "fixtures.yaml").read_text())
SCHEMA = jsonschema.Draft202012Validator(json.loads((RULES / "filter.schema.json").read_text()))


@pytest.mark.parametrize("group", FIXTURES["valid"], ids=lambda g: g["name"])
def test_valid_filters_evaluate_as_the_fixtures_say(group):
    assert not list(SCHEMA.iter_errors(group["filter"]))
    validate(group["filter"])
    for case in group["cases"]:
        assert matches(group["filter"], case["facts"]) is case["match"], case


@pytest.mark.parametrize("bad", FIXTURES["invalid"], ids=lambda g: g["name"])
def test_invalid_filters_are_refused(bad):
    assert list(SCHEMA.iter_errors(bad["filter"]))
    with pytest.raises(ValueError):
        validate(bad["filter"])
