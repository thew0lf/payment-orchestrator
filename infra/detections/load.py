#!/usr/bin/env python3
"""Installs the Sigma rules in rules/ as custom rules in OpenSearch Security Analytics.

Each rule is looked up by title among the custom rules: updated when found, created otherwise, under
the log type its logsource names, so running the loader again changes only what changed. The custom
log type for the platform's audit records is created first when missing. Requests are signed with SigV4 for the `es` service using the
caller's AWS credentials; the caller's role must be mapped to Security Analytics full access.

    python infra/detections/load.py --endpoint https://vpc-payorch-prod-siem-... --region us-east-1
    python infra/detections/load.py --dry-run     # prints the requests, sends nothing
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.error
import urllib.request

import yaml

ROOT = pathlib.Path(__file__).resolve().parent
API = "/_plugins/_security_analytics/rules"

# Security Analytics log types: AWS CloudTrail for the OCSF API activity and authentication rules,
# and a custom type for the platform's own audit records.
LOG_TYPES = {("aws", "cloudtrail"): "cloudtrail", ("payorch", None): "payorch_audit"}


def log_type(rule: dict) -> str:
    src = rule["logsource"]
    key = (src.get("product"), src.get("service") if src.get("product") == "aws" else None)
    if key not in LOG_TYPES:
        raise ValueError(f"{rule['id']}: no Security Analytics log type for logsource {src}")
    return LOG_TYPES[key]


def requests(rules_dir: pathlib.Path = ROOT / "rules") -> list[dict]:
    """One rule per Sigma file, with its log type."""
    out = []
    for path in sorted(rules_dir.glob("*.yml")):
        text = path.read_text()
        rule = yaml.safe_load(text)
        out.append({"title": rule["title"], "category": log_type(rule), "body": text})
    return out


CUSTOM_LOG_TYPE = {"name": "payorch_audit", "description": "Audit records from the payments core, console and vault", "source": "Custom", "category": "Other", "tags": {"correlation_id": 0}}


class Client:
    """SigV4-signed calls to the domain with the caller's AWS credentials."""

    def __init__(self, endpoint: str, region: str):
        import boto3

        self.endpoint, self.region = endpoint.rstrip("/"), region
        self.creds = boto3.Session().get_credentials()

    def call(self, method: str, path: str, body: str | None = None, content_type: str = "application/json") -> tuple[int, dict]:
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        url = self.endpoint + path
        aws = AWSRequest(method=method, url=url, data=(body or "").encode(), headers={"Content-Type": content_type})
        SigV4Auth(self.creds, "es", self.region).add_auth(aws)
        req = urllib.request.Request(url, data=aws.body if body is not None else None, headers=dict(aws.headers), method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, {"error": e.read()[:500].decode(errors="replace")}


def send(client: Client, reqs: list[dict]) -> int:
    status, found = client.call("POST", "/_plugins/_security_analytics/logtype/_search", json.dumps({"query": {"term": {"name": CUSTOM_LOG_TYPE["name"]}}}))
    if status == 200 and not found.get("hits", {}).get("hits"):
        status, _ = client.call("POST", "/_plugins/_security_analytics/logtype", json.dumps(CUSTOM_LOG_TYPE))
        print(f"{status} log type {CUSTOM_LOG_TYPE['name']}")
    failures = 0
    for r in reqs:
        query = {"query": {"nested": {"path": "rule", "query": {"match_phrase": {"rule.title": r["title"]}}}}}
        status, found = client.call("POST", f"{API}/_search?pre_packaged=false", json.dumps(query))
        hits = found.get("hits", {}).get("hits", []) if status == 200 else []
        if hits:
            status, out = client.call("PUT", f"{API}/{hits[0]['_id']}?category={r['category']}&forced=true", r["body"], "application/yaml")
        else:
            status, out = client.call("POST", f"{API}?category={r['category']}", r["body"], "application/yaml")
        ok = status in (200, 201)
        failures += 0 if ok else 1
        print(f"{status} {'updated' if hits else 'created'} {r['title']}" + ("" if ok else f": {out}"), file=sys.stdout if ok else sys.stderr)
    return failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    reqs = requests()
    if a.dry_run:
        for r in reqs:
            print(json.dumps({"title": r["title"], "category": r["category"]}))
        return 0
    if not a.endpoint:
        ap.error("--endpoint is required unless --dry-run")
    return 1 if send(Client(a.endpoint, a.region), reqs) else 0


if __name__ == "__main__":
    sys.exit(main())
