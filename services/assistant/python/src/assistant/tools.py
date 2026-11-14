"""Tools the model may call. Read tools call the platform's public API with the caller's own
credential, so the assistant never sees more than the person asking. Write intents become
proposals: recorded, returned to the person, never executed here (ADR 13).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from . import redact
from .retrieval import Index

PROPOSAL_ACTIONS = [
    "block_device", "block_customer", "require_step_up", "rate_limit", "void_payment", "refund_payment",
    "hold_payout", "verify_destination", "shift_routing_weight", "change_rule", "link_cases", "require_two_person_refund",
]


@dataclass
class Caller:
    tenant_id: str
    principal_id: str
    permissions: set[str]
    headers: dict[str, str]  # the caller's own credential, forwarded as is


@dataclass
class Proposal:
    id: str
    action: str
    target: str
    reason: str
    details: dict[str, Any]
    state: str = "proposed"  # a person approves or rejects it in the console


@dataclass
class Session:
    caller: Caller
    records_read: list[str] = field(default_factory=list)
    citations: list[dict[str, str]] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)


@dataclass
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    permission: str | None
    run: Callable[[Session, dict[str, Any]], Any]

    def spec(self) -> dict[str, Any]:
        return {"toolSpec": {"name": self.name, "description": self.description, "inputSchema": {"json": self.schema}}}


class ToolError(Exception):
    pass


def obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


class Toolbox:
    def __init__(self, core_url: str, index: Index, http: httpx.Client | None = None):
        self.core_url = core_url.rstrip("/")
        self.index = index
        self.http = http or httpx.Client(timeout=5.0)
        s = {"type": "string"}
        self.tools = {t.name: t for t in [
            Tool("get_payment", "Fetch one payment: state, amounts, merchant account, decline, risk score with its drivers.",
                 obj({"payment_id": s}, ["payment_id"]), "payments:read", lambda ss, a: self._get(ss, f"/payments/{a['payment_id']}", a["payment_id"])),
            Tool("list_payment_attempts", "List a payment's authorization attempts across merchant accounts, with declines and latency.",
                 obj({"payment_id": s}, ["payment_id"]), "payments:read", lambda ss, a: self._get(ss, f"/payments/{a['payment_id']}/attempts", a["payment_id"])),
            Tool("list_payment_refunds", "List a payment's refunds.",
                 obj({"payment_id": s}, ["payment_id"]), "payments:read", lambda ss, a: self._get(ss, f"/payments/{a['payment_id']}/refunds", a["payment_id"])),
            Tool("search_payments", 'Search payments with an AIP-160 filter, for example state eq "declined".',
                 obj({"filter": s, "page_size": {"type": "integer", "minimum": 1, "maximum": 50}}, ["filter"]), "payments:read", self._search),
            Tool("search_knowledge", "Search playbooks, decline code references, ADRs and resolved cases. Cite the ids returned.",
                 obj({"query": s}, ["query"]), None, self._knowledge),
            Tool("propose_action", "Propose an action for a person to approve. Nothing is executed by proposing.",
                 obj({"action": {"type": "string", "enum": PROPOSAL_ACTIONS}, "target": s, "reason": s, "details": {"type": "object"}}, ["action", "target", "reason"]),
                 None, self._propose),
        ]}

    def available(self, caller: Caller) -> list[Tool]:
        return [t for t in self.tools.values() if t.permission is None or t.permission in caller.permissions]

    def call(self, session: Session, name: str, args: dict[str, Any]) -> Any:
        tool = self.tools.get(name)
        if tool is None or tool not in self.available(session.caller):
            raise ToolError(f"tool {name} is not available to this user")
        session.calls.append(name)
        return redact.value(tool.run(session, args))

    def _get(self, session: Session, path: str, record: str, params: dict[str, Any] | None = None) -> Any:
        r = self.http.get(f"{self.core_url}{path}", headers=session.caller.headers, params=params)
        if r.status_code == 404:
            raise ToolError("not found")
        if r.status_code in (401, 403):
            raise ToolError("not permitted for this user")
        r.raise_for_status()
        session.records_read.append(record)
        return r.json()

    def _search(self, session: Session, a: dict[str, Any]) -> Any:
        return self._get(session, "/payments", f"search:{a['filter']}", {"filter": a["filter"], "pageSize": a.get("page_size", 20)})

    def _knowledge(self, session: Session, a: dict[str, Any]) -> Any:
        hits = self.index.search(a["query"], session.caller.tenant_id)
        for h in hits:
            if not any(c["id"] == h.chunk.doc_id for c in session.citations):
                session.citations.append({"id": h.chunk.doc_id, "title": h.chunk.title})
        return [{"id": h.chunk.doc_id, "title": h.chunk.title, "text": h.chunk.text} for h in hits]

    def _propose(self, session: Session, a: dict[str, Any]) -> Any:
        p = Proposal(f"prop_{uuid.uuid4().hex[:12]}", a["action"], a["target"], a["reason"], a.get("details") or {})
        session.proposals.append(p)
        return {"proposal_id": p.id, "state": p.state, "note": "Recorded for a person to approve. Nothing was executed."}
