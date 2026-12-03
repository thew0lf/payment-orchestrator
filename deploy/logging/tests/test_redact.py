"""Runs deploy/logging/redact.lua in a LuaJIT runtime, the same engine Fluent Bit embeds."""
from __future__ import annotations

import pathlib

import pytest
from lupa.luajit21 import LuaRuntime

SCRIPT = (pathlib.Path(__file__).resolve().parents[1] / "redact.lua").read_text()


@pytest.fixture(scope="module")
def lua():
    rt = LuaRuntime(unpack_returned_tuples=True)
    rt.execute(SCRIPT)
    return rt


def run(lua, record: dict):
    table = lua.eval("function(t) return t end")(lua.table_from(record, recursive=True))
    code, _, out = lua.globals().cb_redact("kube.x", 1.0, table)
    return code, _to_py(out)


def _to_py(v):
    if hasattr(v, "items"):
        return {k: _to_py(x) for k, x in v.items()}
    return v


@pytest.mark.parametrize("card", ["4111111111111111", "4111 1111 1111 1111", "5555-5555-5555-4444", "378282246310005"])
def test_card_numbers_never_leave_the_node(lua, card):
    code, out = run(lua, {"log": f"customer wrote {card} in a note", "event": "core.audit"})
    assert code == 2
    assert out["log"] == "customer wrote [redacted] in a note"
    assert card not in str(out)


def test_nested_values_and_sensitive_field_names(lua):
    code, out = run(lua, {"req": {"pan": "anything", "note": "ref 4012888888881881"}, "cvv": "123"})
    assert code == 2
    assert out == {"req": {"pan": "[redacted]", "note": "ref [redacted]"}, "cvv": "[redacted]"}


def test_ordinary_records_pass_unchanged(lua):
    record = {"msg": "payment pay_7k2m captured", "amount_minor": 123456789012345, "order": "1234567890123456", "ts": "2026-11-14T10:00:00Z"}
    code, out = run(lua, record)
    assert code == 0
    assert out == record
