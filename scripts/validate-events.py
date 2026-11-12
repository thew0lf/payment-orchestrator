#!/usr/bin/env python3
"""Validate every event schema, resolve every $ref, and check the catalog matches the files on disk."""
import glob
import json
import os
import sys

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "contracts", "events")


def walk_refs(node, base_dir, problems, path):
    """Every $ref must point at a file that exists relative to the schema's directory."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            target = os.path.normpath(os.path.join(base_dir, ref))
            if not os.path.isfile(target):
                problems.append(f"{path}: unresolved $ref {ref}")
        for value in node.values():
            walk_refs(value, base_dir, problems, path)
    elif isinstance(node, list):
        for value in node:
            walk_refs(value, base_dir, problems, path)


def sample(prop, key):
    """A value that satisfies one property schema, for building a minimal valid instance."""
    if "enum" in prop:
        return prop["enum"][0]
    t = prop.get("type")
    if t == "integer":
        return 1
    if t == "number":
        return 0.5
    if t == "boolean":
        return True
    if t == "array":
        return []
    if t == "object":
        return {k: sample(v, k) for k, v in prop.get("properties", {}).items() if k in prop.get("required", [])}
    if prop.get("format") == "date-time":
        return "2026-01-01T00:00:00Z"
    pattern = prop.get("pattern", "")
    if pattern == "^[A-Z]{3}$" or key == "currency":
        return "USD"
    if pattern == "^R[0-9]{2}$":
        return "R01"
    if pattern == "^C[0-9]{2}$":
        return "C01"
    return "x"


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
        rel = os.path.relpath(path, ROOT)
        try:
            Draft202012Validator.check_schema(schema)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{rel}: {exc}")
        walk_refs(schema, os.path.dirname(path), problems, rel)
        if schema.get("additionalProperties") is not False:
            problems.append(f"{rel}: additionalProperties must be false")
        # validate a minimal instance that carries every required property, so nested refs are exercised
        instance = {}
        for key in schema.get("required", []):
            prop = schema["properties"].get(key, {})
            if "$ref" in prop:
                target = os.path.normpath(os.path.join(os.path.dirname(path), prop["$ref"]))
                if not os.path.isfile(target):
                    continue  # already reported by walk_refs
                with open(target) as fh:
                    sub = json.load(fh)
                instance[key] = {k: sample(sub["properties"][k], k) for k in sub.get("required", [])}
            else:
                instance[key] = sample(prop, key)
        try:
            errors = list(Draft202012Validator(schema, registry=registry).iter_errors(instance))
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{rel}: {exc}")
            errors = []
        for err in errors:
            if err.validator != "minItems":
                problems.append(f"{rel}: minimal instance failed: {err.message}")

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
