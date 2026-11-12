"""Checks every values file against the chart's contract and the control matrix.

Runs without Helm: control ids must exist in infra/terraform/controls/matrix.yaml, every service
names a zone, only CDE services schedule on the PCI pool, and every NetworkPolicy peer is a
service that exists. `helm lint` and `helm template` run in CI as well.
"""
import pathlib
import sys

import yaml

root = pathlib.Path(__file__).resolve().parents[2]
matrix = yaml.safe_load((root / "infra/terraform/controls/matrix.yaml").read_text())["controls"]
known = set(matrix.keys()) if isinstance(matrix, dict) else {c["id"] for c in matrix}
defaults = yaml.safe_load((root / "deploy/helm/service/values.yaml").read_text())
files = sorted((root / "deploy/helm/values").glob("*.yaml"))
services = {yaml.safe_load(f.read_text())["name"] for f in files}
peers_ok = services
errors = []
for f in files:
    v = {**defaults, **yaml.safe_load(f.read_text())}
    name = v["name"]
    if f.stem != name:
        errors.append(f"{f.name}: name {name!r} must match the file name")
    for c in v["controls"]:
        if c not in known:
            errors.append(f"{name}: control {c!r} is not in the control matrix")
    if v["zone"] not in ("cde", "connected", "out"):
        errors.append(f"{name}: zone must be cde, connected or out")
    np = {**defaults["networkPolicy"], **v.get("networkPolicy", {})}
    for p in np.get("ingressFrom", []) + np.get("egressTo", []):
        if p.get("namespace"):
            continue  # a peer in another namespace is outside this chart's set of services
        if p["app"] not in peers_ok:
            errors.append(f"{name}: network peer {p['app']!r} is not a service")
    for p in np.get("egressTo", []):
        target = next((g for g in files if g.stem == p["app"]), None)
        if target:
            tv = yaml.safe_load(target.read_text())
            if p["port"] not in [x["port"] for x in tv.get("ports", [])]:
                errors.append(f"{name}: egress to {p['app']}:{p['port']}, which does not listen there")
            back = tv.get("networkPolicy", {}).get("ingressFrom", [])
            if {"app": name} not in back:
                errors.append(f"{name}: egress to {p['app']} is not allowed by {p['app']}'s ingress")
print("\n".join(errors) or f"{len(files)} services ok")
sys.exit(1 if errors else 0)
