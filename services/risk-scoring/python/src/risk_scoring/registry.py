"""Model registry: which model is the champion and which is the challenger.

The champion's score is the one the service returns. A challenger scores the same payments in shadow:
its scores are logged beside the champion's and change nothing. A promotion is a request and an
approval under two different names; the approval is refused for the name that asked. Names are given
with --by and are not authenticated, so the registry file is changed in a reviewed commit and ships in
the image. Every step is appended to promotions.jsonl beside the registry file. The service rereads
the registry when the file changes, which happens where it is mounted writable (a local run).

    python -m risk_scoring.registry status
    python -m risk_scoring.registry challenger <model-version> --by <person>
    python -m risk_scoring.registry request --by <person>
    python -m risk_scoring.registry approve --by <person>
    python -m risk_scoring.registry cancel --by <person>
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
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
    os.fchmod(fd, 0o644)  # readable by the service user
    with os.fdopen(fd, "w") as fh:
        fh.write(body)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


@contextlib.contextmanager
def _locked(path: pathlib.Path):
    """One change at a time: read, change and write happen under an exclusive lock."""
    with (path.parent / ".registry.lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _name(by: str) -> str:
    name = by.strip().casefold()
    if not name:
        raise RegistryError("--by needs a name")
    return name


def _log(path: pathlib.Path, entry: dict[str, Any]) -> None:
    with (path.parent / "promotions.jsonl").open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _exists(path: pathlib.Path, version: str) -> bool:
    return (path.parent / f"{version}.txt").exists() and (path.parent / f"{version}.json").exists()


def set_challenger(path: pathlib.Path, version: str | None, by: str) -> dict[str, Any]:
    with _locked(path):
        return _set_challenger(path, version, _name(by))


def _set_challenger(path: pathlib.Path, version: str | None, by: str) -> dict[str, Any]:
    data = load(path)
    if version is not None and not _exists(path, version):
        raise RegistryError(f"model {version} is not in {path.parent}")
    if version == data["champion"]:
        raise RegistryError(f"{version} is already the champion")
    if data["promotion"]:
        raise RegistryError("a promotion is waiting for approval; approve or cancel it first")
    data["challenger"] = version
    _save(path, data)
    _log(path, {"action": "challenger", "model": version, "by": by, "at": _now()})
    return data


def request(path: pathlib.Path, by: str) -> dict[str, Any]:
    with _locked(path):
        return _request(path, _name(by))


def _request(path: pathlib.Path, by: str) -> dict[str, Any]:
    data = load(path)
    if not data["challenger"]:
        raise RegistryError("there is no challenger to promote")
    if data["promotion"]:
        raise RegistryError("a promotion is already waiting for approval")
    data["promotion"] = {"model": data["challenger"], "requested_by": by, "requested_at": _now()}
    _save(path, data)
    _log(path, {"action": "request", "model": data["challenger"], "by": by, "at": data["promotion"]["requested_at"]})
    return data


def cancel(path: pathlib.Path, by: str) -> dict[str, Any]:
    name = _name(by)
    with _locked(path):
        data = load(path)
        if not data["promotion"]:
            raise RegistryError("no promotion is waiting")
        model = data["promotion"]["model"]
        data["promotion"] = None
        _save(path, data)
        _log(path, {"action": "cancel", "model": model, "by": name, "at": _now()})
        return data


def approve(path: pathlib.Path, by: str) -> dict[str, Any]:
    with _locked(path):
        return _approve(path, _name(by))


def _approve(path: pathlib.Path, by: str) -> dict[str, Any]:
    data = load(path)
    p = data["promotion"]
    if not p:
        raise RegistryError("no promotion is waiting for approval")
    if p["requested_by"] == by:
        raise RegistryError("the person who requested a promotion cannot approve it")
    if p["model"] != data["challenger"]:
        raise RegistryError("the challenger changed since the promotion was requested")
    if not _exists(path, p["model"]):
        raise RegistryError(f"model {p['model']} is not in {path.parent}")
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
    for name in ("request", "approve", "cancel"):
        sub.add_parser(name).add_argument("--by", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "status":
            out = load(a.registry)
        elif a.cmd == "challenger":
            out = set_challenger(a.registry, a.version, a.by)
        elif a.cmd == "request":
            out = request(a.registry, a.by)
        elif a.cmd == "cancel":
            out = cancel(a.registry, a.by)
        else:
            out = approve(a.registry, a.by)
    except RegistryError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
