"""Model registry: which model is the champion and which is the challenger.

The champion's score is the one the service returns. A challenger scores the same payments in shadow:
its scores are logged beside the champion's and change nothing. Promoting the challenger takes two
people: one requests it, a different one approves it. Every request and approval is appended to
promotions.jsonl beside the registry file. The service rereads the registry when the file changes.

    python -m risk_scoring.registry status
    python -m risk_scoring.registry challenger <model-version> --by <person>
    python -m risk_scoring.registry request --by <person>
    python -m risk_scoring.registry approve --by <person>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "models" / "registry.yaml"


class RegistryError(Exception):
    pass


def load(path: pathlib.Path = DEFAULT) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text()) or {}
    if not data.get("champion"):
        raise RegistryError(f"{path}: no champion")
    return {"champion": data["champion"], "challenger": data.get("challenger"), "promotion": data.get("promotion")}


def _save(path: pathlib.Path, data: dict[str, Any]) -> None:
    body = "# Written by risk_scoring.registry. The champion scores; a challenger scores in shadow.\n" + yaml.safe_dump(data, sort_keys=False)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".registry")
    with os.fdopen(fd, "w") as fh:
        fh.write(body)
    os.replace(tmp, path)


def _log(path: pathlib.Path, entry: dict[str, Any]) -> None:
    with (path.parent / "promotions.jsonl").open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _exists(path: pathlib.Path, version: str) -> bool:
    return (path.parent / f"{version}.txt").exists() and (path.parent / f"{version}.json").exists()


def set_challenger(path: pathlib.Path, version: str | None, by: str) -> dict[str, Any]:
    data = load(path)
    if version is not None and not _exists(path, version):
        raise RegistryError(f"model {version} is not in {path.parent}")
    if version == data["champion"]:
        raise RegistryError(f"{version} is already the champion")
    if data["promotion"]:
        raise RegistryError("a promotion is waiting for approval; approve it or clear it first")
    data["challenger"] = version
    _save(path, data)
    _log(path, {"action": "challenger", "model": version, "by": by, "at": _now()})
    return data


def request(path: pathlib.Path, by: str) -> dict[str, Any]:
    data = load(path)
    if not data["challenger"]:
        raise RegistryError("there is no challenger to promote")
    if data["promotion"]:
        raise RegistryError("a promotion is already waiting for approval")
    data["promotion"] = {"model": data["challenger"], "requested_by": by, "requested_at": _now()}
    _save(path, data)
    _log(path, {"action": "request", "model": data["challenger"], "by": by, "at": data["promotion"]["requested_at"]})
    return data


def approve(path: pathlib.Path, by: str) -> dict[str, Any]:
    data = load(path)
    p = data["promotion"]
    if not p:
        raise RegistryError("no promotion is waiting for approval")
    if p["requested_by"] == by:
        raise RegistryError("the person who requested a promotion cannot approve it")
    if p["model"] != data["challenger"]:
        raise RegistryError("the challenger changed since the promotion was requested")
    previous = data["champion"]
    data = {"champion": p["model"], "challenger": None, "promotion": None}
    _save(path, data)
    _log(path, {"action": "approve", "model": p["model"], "replaces": previous, "requested_by": p["requested_by"], "by": by, "at": _now()})
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="risk_scoring.registry")
    ap.add_argument("--registry", type=pathlib.Path, default=pathlib.Path(os.environ.get("RISK_MODEL_REGISTRY", DEFAULT)))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    c = sub.add_parser("challenger")
    c.add_argument("version", nargs="?")
    c.add_argument("--by", required=True)
    for name in ("request", "approve"):
        sub.add_parser(name).add_argument("--by", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "status":
            out = load(a.registry)
        elif a.cmd == "challenger":
            out = set_challenger(a.registry, a.version, a.by)
        elif a.cmd == "request":
            out = request(a.registry, a.by)
        else:
            out = approve(a.registry, a.by)
    except RegistryError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
