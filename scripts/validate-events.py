#!/usr/bin/env python3
"""Validate every event schema and check the catalog matches the files on disk."""
import glob
import json
import os
import sys

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "contracts", "events")


def main() -> int:
    registry = Registry()
    for path in glob.glob(os.path.join(ROOT, "**", "*.json"), recursive=True):
        with open(path) as fh:
            schema = json.load(fh)
        if "$id" in schema:
            registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))

    problems = []
    files = sorted(glob.glob(os.path.join(ROOT, "*", "*.v*.json")))
    files = [f for f in files if os.path.basename(os.path.dirname(f)) != "common"]
    for path in files:
        with open(path) as fh:
            schema = json.load(fh)
        try:
            Draft202012Validator.check_schema(schema)
            validator = Draft202012Validator(schema, registry=registry)
            list(validator.iter_errors({}))  # forces every $ref to resolve
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{path}: {exc}")
        if schema.get("additionalProperties") is not False:
            problems.append(f"{path}: additionalProperties must be false")

    with open(os.path.join(ROOT, "catalog.json")) as fh:
        catalog = json.load(fh)["events"]
    on_disk = {os.path.relpath(f, ROOT) for f in files}
    in_catalog = {e["schema"] for e in catalog}
    for missing in sorted(on_disk - in_catalog):
        problems.append(f"catalog missing {missing}")
    for stale in sorted(in_catalog - on_disk):
        problems.append(f"catalog lists {stale} but file is absent")

    for problem in problems:
        print(problem)
    print(f"{len(files)} event schemas, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
